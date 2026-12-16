"""Finder time goes where leads come from (ENH1, 16 Dec; BACKLOG 'Low-yield directories').

Once a week (and on first use) every source is measured over the last 7 days: firms checked -> verified -> form
leads (verified with a usable no-CAPTCHA form, the leads Ray wants). Groups: each tunables source ('source:brave',
'source:osm' ...), each member directory ('dir:lca', 'dir:tpo' ...) and each bulk-file SIC ('sic:68320' ...).
A group with at least `min_checked` (50) firms checked whose form-lead yield is under `min_yield` (5%) is 'low':
  - a tunables source: its run weight x low_factor (0.25), so its share of each discovery run goes to the others
    (pipeline.source_factors already shifts shares by form yield; this is the hard floor for a proven poor source);
  - a member directory: it runs after the others, at most once every `low_every_hours` (6), and takes at most
    low_factor of the run's firms - its pages and the checker's time go to TPI / TPO / the rest first.
Nothing is switched off: the next weekly measurement can give a source its quota back (a 'low' source still runs,
so it keeps being measured). Settings: tunables finder.yield_quota {enabled, days, min_checked, min_yield, metric
(form | verified), low_factor, low_every_hours, remeasure_days}; enabled: false = everything as before.

Read-only report:  python -m leadbot.finder.quota --report   (allowlisted for live diagnostics)
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta

from .keywords import FORM_OK, GOOD_STATUSES

KV = "yield_quota"
DEFAULTS = {"enabled": True, "days": 7, "min_checked": 50, "min_yield": 0.05, "metric": "form", "low_factor": 0.25,
            "low_every_hours": 6, "remeasure_days": 7}


def settings(ctx) -> dict:
    out = dict(DEFAULTS)
    try:
        cfg = ctx.tunables.get("finder", "yield_quota", default=None) if getattr(ctx, "tunables", None) else None
    except Exception:                  # noqa: BLE001
        cfg = None
    if isinstance(cfg, dict):
        if True in cfg and "enabled" not in cfg:      # 'on:' in YAML reads as the boolean True
            cfg = {**cfg, "enabled": cfg[True]}
        out.update({k: v for k, v in cfg.items() if k in DEFAULTS})
    elif cfg is False:
        out["enabled"] = False
    return out


def measure(ctx, days: int = 7) -> dict[str, dict]:
    """{group: {checked, verified, form}} over firms found in the last `days` days and already checked."""
    from .health import key_of
    good = ",".join("?" * len(GOOD_STATUSES))
    out: dict[str, dict] = {}

    def add(k, r):
        c = out.setdefault(k, {"checked": 0, "verified": 0, "form": 0})
        c["checked"] += r["n"] or 0
        c["verified"] += r["verified"] or 0
        c["form"] += r["form"] or 0
    for r in ctx.db.all(
            f"SELECT f.source AS source, f.keyword AS keyword, COUNT(*) AS n, SUM(f.status IN ({good})) AS verified, "
            f"SUM(f.status IN ({good}) AND {FORM_OK}) AS form FROM firms f "
            "WHERE f.created_at >= datetime('now', ?) AND f.status NOT IN ('found','checking') "
            "GROUP BY f.source, CASE WHEN f.source='ch_bulk' THEN f.keyword END",
            (*GOOD_STATUSES, *GOOD_STATUSES, f"-{int(days)} days")):
        src = r["source"] or "-"
        if src == "forms_used":              # Ray's own past form firms: not a finder source
            continue
        add("source:" + key_of(src), r)
        if src.startswith("directory:"):
            add("dir:" + src.split(":", 1)[1], r)
        kw = r["keyword"] or ""
        if src == "ch_bulk" and kw.startswith("bulk:"):
            add("sic:" + kw[5:].split(" ")[0], r)
    return out


def decide(measured: dict[str, dict], s: dict) -> dict[str, float]:
    """{group: factor} for the 'low' groups only (everything else is 1.0)."""
    out = {}
    for k, c in measured.items():
        if c["checked"] < int(s["min_checked"]):
            continue
        y = (c["verified"] if s["metric"] == "verified" else c["form"]) / c["checked"]
        if y < float(s["min_yield"]):
            out[k] = float(s["low_factor"])
    return out


def review(ctx, force: bool = False) -> dict:
    """The current quota decision; measured again when older than remeasure_days (or forced)."""
    s = settings(ctx)
    raw = ctx.db.kv_get(KV)
    cur = json.loads(raw) if raw else None
    now = ctx.now().replace(tzinfo=None)
    fresh = cur and datetime.fromisoformat(cur["at"]) > now - timedelta(days=float(s["remeasure_days"]))
    if fresh and not force:
        return cur
    m = measure(ctx, int(s["days"]))
    factors = decide(m, s)
    new = {"at": now.isoformat(timespec="seconds"), "factors": factors, "measured": m, "settings": s}
    ctx.db.kv_set(KV, json.dumps(new))
    before = (cur or {}).get("factors", {})
    ctx.db.log_event("yield_quota", source="finder", data={"low": factors, "was_low": before,
                                                         "back": sorted(set(before) - set(factors))})
    return new


def factor(ctx, group: str) -> float:
    """Multiplier for one group's quota: low_factor for a proven poor source, else 1.0 (and 1.0 when off)."""
    s = settings(ctx)
    if not s["enabled"]:
        return 1.0
    try:
        return float(review(ctx)["factors"].get(group, 1.0))
    except Exception:                  # noqa: BLE001 - quotas are a refinement, never stop discovery
        return 1.0


def low_due(ctx, group: str) -> bool:
    """A 'low' group may run now (at most once every low_every_hours); always True for the others."""
    if factor(ctx, group) >= 1.0:
        return True
    hours = float(settings(ctx)["low_every_hours"])
    last = ctx.db.kv_get(f"yield_quota_ran:{group}")
    now = ctx.now().replace(tzinfo=None)
    if last and datetime.fromisoformat(last) > now - timedelta(hours=hours):
        return False
    ctx.db.kv_set(f"yield_quota_ran:{group}", now.isoformat(timespec="seconds"))
    return True


def report_lines(ctx, days: int = 7) -> list[str]:
    s = settings(ctx)
    m = measure(ctx, days)
    low = decide(m, s)
    metric = "form leads" if s["metric"] != "verified" else "verified"
    out = [f"Source yield, last {days} days (checked -> verified -> form leads); 'low' = {metric} under "
           f"{float(s['min_yield']):.0%} over {s['min_checked']}+ checked -> quota x{s['low_factor']}"
           + ("" if s["enabled"] else "  [switched OFF: no quota changes]")]
    for k, c in sorted(m.items(), key=lambda kv: (-kv[1]["checked"], kv[0])):
        v = c["verified"] / c["checked"] if c["checked"] else 0
        f = c["form"] / c["checked"] if c["checked"] else 0
        tag = f"LOW x{low[k]}" if k in low else ("too few to judge" if c["checked"] < int(s["min_checked"]) else "ok")
        out.append(f"  {k:22} {c['checked']:5} -> {c['verified']:4} ({v:4.0%}) -> {c['form']:4} ({f:4.0%})  {tag}")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.quota",
                                 description="Read-only: source yield and which sources the quota rule would lower.")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--days", type=int, default=7)
    a = ap.parse_args(argv)
    if not a.report:
        ap.error("give --report (this command never changes anything)")
    from ..audit import RODB
    from ..config import load_settings
    from types import SimpleNamespace
    st = load_settings()
    ctx = SimpleNamespace(db=RODB(st.db_path), tunables=None)
    for line in report_lines(ctx, max(1, min(a.days, 30))):
        print(line)
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
