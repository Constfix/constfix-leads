"""Source health (Ray, 15 Dec: only no-CAPTCHA form leads count).

Every discovery run records, per source, how long it took, whether it ran into errors and how many firms it added
(kv source_runs:<date>). Once a day `daily()` writes the day's numbers per source (found, websites, checked,
verified, no-CAPTCHA form firms, runs, errors, seconds) to kv source_health:<date> and a 'source_health' event,
then:
- backs a source off (tunables weight x0.5, never below 0.1, never touching a 0 = switched off on purpose) when
  over the last 2 days it found firms that were checked but gave no form firm at all, or more than half of its
  runs hit errors; it is logged ('source_backoff') with the reason, and kept in kv source_backoff:<source>;
- puts a backed-off source back to its old weight once it yields form firms again with few errors
  ('source_recovered'). The weekly brain runs the same recovery check.
"""
from __future__ import annotations

import json
from datetime import date, timedelta

from .keywords import FORM_OK, GOOD_STATUSES

MIN_WEIGHT = 0.1


def key_of(source: str | None) -> str:
    """firms.source -> tunables sources key ('directory:tpi' -> 'directories')."""
    s = source or ""
    return "directories" if s.startswith("directory") else s.split(":")[0]


def _runs_key(day: date) -> str:
    return f"source_runs:{day.isoformat()}"


def record_run(ctx, source: str, seconds: float, error: bool, new: int) -> None:
    k = _runs_key(ctx.now().date())
    d = json.loads(ctx.db.kv_get(k, "{}") or "{}")
    s = d.setdefault(key_of(source), {"runs": 0, "errors": 0, "seconds": 0.0, "new": 0})
    s["runs"] += 1
    s["errors"] += 1 if error else 0
    s["seconds"] = round(s["seconds"] + seconds, 1)
    s["new"] += new
    ctx.db.kv_set(k, json.dumps(d))


def day_stats(ctx, day: date) -> dict[str, dict]:
    """Per source key, for firms found on `day` (their state now) plus that day's runs."""
    good = ",".join("?" * len(GOOD_STATUSES))
    rows = ctx.db.all(
        f"""SELECT f.source AS source, COUNT(*) AS found,
                   SUM(f.website IS NOT NULL AND f.website != '') AS websites,
                   SUM(f.status NOT IN ('found','checking')) AS checked,
                   SUM(f.status IN ({good})) AS verified,
                   SUM(f.status IN ({good}) AND {FORM_OK}) AS forms
            FROM firms f WHERE date(f.created_at)=? GROUP BY f.source""",
        (*GOOD_STATUSES, *GOOD_STATUSES, day.isoformat()))
    out: dict[str, dict] = {}
    for r in rows:
        s = out.setdefault(key_of(r["source"]), {"found": 0, "websites": 0, "checked": 0, "verified": 0, "forms": 0})
        for k in ("found", "websites", "checked", "verified", "forms"):
            s[k] += r[k] or 0
    runs = json.loads(ctx.db.kv_get(_runs_key(day), "{}") or "{}")
    for k, v in runs.items():
        s = out.setdefault(k, {"found": 0, "websites": 0, "checked": 0, "verified": 0, "forms": 0})
        s.update(runs=v.get("runs", 0), errors=v.get("errors", 0), seconds=v.get("seconds", 0.0))
    return out


def _two_days(ctx, today: date) -> dict[str, dict]:
    tot: dict[str, dict] = {}
    for back in (1, 2):
        for k, s in day_stats(ctx, today - timedelta(days=back)).items():
            t = tot.setdefault(k, {})
            for f, v in s.items():
                t[f] = t.get(f, 0) + (v or 0)
    return tot


def _verdict(s: dict) -> str | None:
    """Why a source should be backed off, or None."""
    runs, errors = s.get("runs", 0), s.get("errors", 0)
    if runs >= 4 and errors / runs > 0.5:
        return f"errors in {errors} of {runs} runs"
    found, checked, forms = s.get("found", 0), s.get("checked", 0), s.get("forms", 0)
    if found >= 10 and checked >= 0.8 * found and forms == 0:
        return f"0 no-CAPTCHA form firms from {found} found ({checked} checked) in 2 days"
    return None


def _recovered(s: dict) -> bool:
    runs, errors = s.get("runs", 0), s.get("errors", 0)
    return s.get("forms", 0) >= 1 and (not runs or errors / runs < 0.2)


def backoff(ctx, today: date | None = None) -> list[str]:
    today = today or ctx.now().date()
    weights = ctx.tunables.get("sources", default={}) or {}
    stats = _two_days(ctx, today)
    changes = []
    for key, w in weights.items():
        if not isinstance(w, (int, float)) or w <= 0 or key not in stats:
            continue                                    # switched off on purpose, or nothing to judge
        rec = json.loads(ctx.db.kv_get(f"source_backoff:{key}", "{}") or "{}")
        if rec and rec.get("last") and date.fromisoformat(rec["last"]) > today - timedelta(days=2):
            continue                                    # backed off less than 2 days ago: give it time
        why = _verdict(stats[key])
        if not why:
            continue
        new = max(MIN_WEIGHT, round(w * 0.5, 3))
        if new >= w:
            continue
        ctx.tunables.set(["sources", key], new, f"source health: {key} backed off ({why})")
        rec = {"from": rec.get("from", w), "to": new, "since": rec.get("since", today.isoformat()),
               "last": today.isoformat(), "why": why}
        ctx.db.kv_set(f"source_backoff:{key}", json.dumps(rec))
        ctx.db.log_event("source_backoff", source=key, data=rec)
        changes.append(f"{key} {w}->{new}: {why}")
    return changes


def recover(ctx, today: date | None = None) -> list[str]:
    """Put backed-off sources back when they yield form firms again (also called by the weekly brain)."""
    today = today or ctx.now().date()
    stats = _two_days(ctx, today)
    changes = []
    for r in ctx.db.all("SELECT key, value FROM kv WHERE key LIKE 'source_backoff:%' AND value != ''"):
        key = r["key"].split(":", 1)[1]
        rec = json.loads(r["value"] or "{}")
        if not rec or not _recovered(stats.get(key, {})):
            continue
        cur = ctx.tunables.get("sources", key, default=None)
        if isinstance(cur, (int, float)) and cur > 0 and abs(cur - rec.get("to", cur)) < 1e-9:
            ctx.tunables.set(["sources", key], rec["from"], f"source health: {key} recovered")
            changes.append(f"{key} {cur}->{rec['from']}: recovered")
        ctx.db.kv_set(f"source_backoff:{key}", "")
        ctx.db.log_event("source_recovered", source=key, data={**rec, "now": cur})
    return changes


def daily(ctx) -> dict | None:
    """Once a day: yesterday's numbers per source, then back-off / recovery. Returns the numbers or None."""
    today = ctx.now().date()
    if ctx.db.kv_get("source_health_day") == today.isoformat():
        return None
    ctx.db.kv_set("source_health_day", today.isoformat())
    yday = today - timedelta(days=1)
    stats = day_stats(ctx, yday)
    ctx.db.kv_set(f"source_health:{yday.isoformat()}", json.dumps(stats))
    changes = recover(ctx, today) + backoff(ctx, today)
    ctx.db.log_event("source_health", data={"day": yday.isoformat(), "sources": stats, "changes": changes})
    return stats
