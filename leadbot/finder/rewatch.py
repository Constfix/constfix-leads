"""Re-watch firms set aside for a CAPTCHA or no contact form (agent 10, idea #7 in docs/IDEAS_ROUND3.md).

Sites change: a new theme, a new form plugin, a CAPTCHA switched off. Firms we set aside 60+ days ago get one cheap
static look (the stored form address, /contact and /contact-us; robots.txt respected, honest user agent, short
timeouts, the same CAPTCHA classifier the forms lane uses):

  - a plain form (a message box, no CAPTCHA) -> the firm goes back to the checker ('found', priority +0.3), which
    runs every rule again (PECR corporate only, do-not-contact, area, segment, the browser form check). A firm that
    was waiting in Ray's CAPTCHA queue (channel 'assist' / 'ray') leaves that queue the moment it is 'found' again,
    so the bot takes it over;
  - still a CAPTCHA / still no form -> only the date is stamped: looked at again in 60 days;
  - the site turned us away (401/403/429, a block page) -> never looked at again (kv rewatch:<id> = 9999-12-31);
  - couldn't fetch (timeout, DNS) -> tried again in 7 days.

Who is looked at (checked 60+ days ago, never 'contacted', never dnc/excluded, domain not suppressed):
  - rejected 'no usable form without CAPTCHA, no email (...)', except '(site says no sales approaches)';
  - verified firms in Ray's CAPTCHA queue (channel 'assist' or 'ray'), unless Ray has one open right now;
  - verified firms moved to email because their form had a CAPTCHA (Ray: forms first, sales@ email last).
At most finder.rewatch.per_day firms a day (300), each once per 60 days. Job 'rewatch' every 2 h (check lane);
the supply autopilot runs an extra small batch when it is short of firms.

BLOCKB task 13 (research R1 round 5, R6): verified firms parked on channel 'none' because their form is BROKEN on
their side - their form mail broken (CF7 mail_failed, 'could not be sent', not configured, SMTP), the form posting to
HTTP 5xx / 404 / 409 / 410 - get ONE re-look 30+ days after it was marked (sites get fixed; ~35 live, est. 15-25%
fixed within a month). A plain form now -> channel 'form' again (status verified; the old problem kept as
form_problem_before; event rewatch_broken_reopened) and the forms lane tries it once more with every rule; anything
else -> stays on 'none' for good. Never a refusal (403 / 401 / 429 / firewall / bot check / CAPTCHA / robots) and
NEVER email for these firms (Ray 16 Dec 00:13).

Read-only report (diagnostics allowlist):  python -m leadbot.finder.rewatch --report
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlparse

PER_DAY = 300
PER_RUN = 50
SPACING_DAYS = 60
UNKNOWN_RETRY_DAYS = 7
NEVER = "9999-12-31"
BONUS = 0.3
TIMEOUT_S = 8.0
WORKERS = 6
BUDGET_S = 150.0
PATHS = ("/contact", "/contact-us")
KV = "rewatch:"                     # rewatch:<firm id> = first day it may be looked at again
DAY_KEY = "rewatch_day:"            # rewatch_day:<date> = firms looked at that day
NO_FORM_REASON = "no usable form without CAPTCHA, no email"
NO_SALES = "no sales approaches"
BLOCK_TEXT = re.compile(r"(?i)access denied|verify you are human|are you a robot|cf-chl|attention required")
BROKEN = re.compile(r"(?i)mail (?:is |was )?broken|mail_failed|could ?n[o']t be sent|not configured|\bsmtp\b|"
                    r"failed to send|sending failed|server error|HTTP (?:5\d\d|404|409|410)\b|their (?:own )?form mail|"
                    r"posts? to a page that doesn't exist|page not found")
NEVER_BROKEN = re.compile(r"(?i)\b(?:403|401|429)\b|firewall|blocked|\bbot\b|captcha|human|challenge|robots|"
                          r"refus|turned (?:us|the bot) away|spam|security")
BROKEN_SPACING_DAYS = 30
BROKEN_PER_RUN = 10
BROKEN_KV = "rewatch_broken:"       # rewatch_broken:<firm id> = looked at (once ever) / retry date after 'unknown'
BROKEN_SELECT = (
    "SELECT f.id, f.name, f.domain, f.website, f.form_url, f.status, f.channel, f.reject_reason, f.form_notes "
    "FROM firms f WHERE f.status='verified' AND COALESCE(f.channel,'')='none' AND f.website IS NOT NULL "
    "AND COALESCE(json_extract(f.form_notes,'$.form_problem'),'') != '' "
    "AND COALESCE((SELECT MAX(e.ts) FROM events e WHERE e.firm_id=f.id AND e.type='form_rerouted'), f.updated_at) "
    "    <= datetime('now', ?) "
    "AND NOT EXISTS (SELECT 1 FROM kv WHERE kv.key=?||f.id AND kv.value > ?) "
    "AND NOT EXISTS (SELECT 1 FROM suppression s WHERE s.kind='domain' AND s.value=f.domain) "
    "ORDER BY COALESCE(f.score, 0) DESC, f.id LIMIT ?")

SELECT = (
    "SELECT f.id, f.name, f.domain, f.website, f.form_url, f.status, f.channel, f.reject_reason, f.form_notes "
    "FROM firms f WHERE f.website IS NOT NULL "
    "AND COALESCE(f.checked_at, f.updated_at) <= datetime('now', ?) "
    "AND ((f.status='rejected' AND f.reject_reason LIKE ? AND f.reject_reason NOT LIKE ?) "
    "  OR (f.status='verified' AND COALESCE(f.channel,'') IN ('assist','ray')) "
    "  OR (f.status='verified' AND COALESCE(f.channel,'')='email' "
    "      AND COALESCE(json_extract(f.form_notes,'$.captcha'),0)=1)) "
    "AND NOT EXISTS (SELECT 1 FROM kv WHERE kv.key=?||f.id AND kv.value > ?) "
    "AND NOT EXISTS (SELECT 1 FROM suppression s WHERE s.kind='domain' AND s.value=f.domain) "
    "AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.firm_id=f.id AND m.status IN ('drafted','sending')) "
    "ORDER BY COALESCE(f.score, 0) DESC, f.id LIMIT ?")


def _cfg(ctx, key: str, default):
    try:
        v = (ctx.tunables.get("finder", "rewatch", default={}) or {}).get(key, default)
        return type(default)(v)
    except (TypeError, ValueError):
        return default


def on(ctx) -> bool:
    return bool(_cfg(ctx, "on", True))


def done_today(ctx) -> int:
    return int(ctx.db.kv_get(DAY_KEY + ctx.now().date().isoformat(), "0") or 0)


def candidates(ctx, limit: int) -> list:
    today = ctx.now().date().isoformat()
    rows = ctx.db.all(SELECT, (f"-{int(_cfg(ctx, 'spacing_days', SPACING_DAYS))} days", NO_FORM_REASON + "%",
                               f"%{NO_SALES}%", KV, today, int(limit) * 2 + 10))
    out = []
    for r in rows:
        if r["channel"] in ("assist", "ray") and _claimed(ctx, r["id"]):
            continue                    # Ray has this one open right now: leave it with him
        out.append(r)
        if len(out) >= limit:
            break
    return out


def broken_candidates(ctx, limit: int) -> list:
    """BLOCKB task 13: broken-on-their-side forms marked 30+ days ago, never a refusal, each looked at once ever."""
    today = ctx.now().date().isoformat()
    rows = ctx.db.all(BROKEN_SELECT, (f"-{BROKEN_SPACING_DAYS} days", BROKEN_KV, today, int(limit) * 3 + 10))
    out = []
    for r in rows:
        try:
            why = str((json.loads(r["form_notes"] or "{}") or {}).get("form_problem") or "")
        except (ValueError, TypeError):
            continue
        if BROKEN.search(why) and not NEVER_BROKEN.search(why):
            out.append(r)
        if len(out) >= limit:
            break
    return out


def _reopen_broken(ctx, row) -> bool:
    """A plain form now: back on the form route (status verified; never email). The old problem is kept."""
    try:
        notes = json.loads(row["form_notes"] or "{}") or {}
    except (ValueError, TypeError):
        notes = {}
    notes["form_problem_before"] = notes.pop("form_problem", None)
    notes["usable"] = True
    notes["rewatch_reopened"] = ctx.now().date().isoformat()
    cur = ctx.db.execute("UPDATE firms SET channel='form', form_notes=?, updated_at=datetime('now') WHERE id=? "
                         "AND status='verified' AND channel='none'", (json.dumps(notes), row["id"]))
    if not cur.rowcount:
        return False
    try:                                   # the forms lane's own 'broken' filter for this firm is over (not deleted)
        from ..forms.prefilter import FILTER
        raw = ctx.db.kv_get(f"{FILTER}{row['id']}")
        if raw:
            d = json.loads(raw)
            d["until"] = (ctx.now().date() - timedelta(days=1)).isoformat()
            d["reopened"] = ctx.now().date().isoformat()
            ctx.db.kv_set(f"{FILTER}{row['id']}", json.dumps(d))
    except Exception:                      # noqa: BLE001
        pass
    ctx.db.log_event("rewatch_broken_reopened", row["id"], "rewatch", {"was": notes.get("form_problem_before")})
    return True


def _claimed(ctx, firm_id: int) -> bool:
    try:
        from ..assist.core import claim_of
        return claim_of(ctx, firm_id) is not None
    except Exception:                                            # noqa: BLE001 - no assist module: nobody has it
        return False


# ---------------------------------------------------------------- the static look
def classify_html(html: str, url: str = "") -> str | None:
    """'plain' (a form with a message box and no CAPTCHA), 'captcha' (every such form has one), 'none' (no such
    form), or None (not an HTML page). Uses the forms lane's own CAPTCHA classifier (leadbot.forms.captcha)."""
    if not html or "<" not in html:
        return None
    from bs4 import BeautifulSoup
    from ..forms import captcha as CAP
    soup = BeautifulSoup(html, "lxml")
    forms = [f for f in soup.find_all("form") if f.find("textarea") is not None]
    if not forms:
        return "none"
    for f in forms:
        try:
            res = CAP.classify(soup, f, page_url=url)
        except Exception:                                        # noqa: BLE001 - unreadable markup: not plain
            continue
        if not res.get("protected"):
            return "plain"
    return "captcha"


def _urls(row) -> list[str]:
    site = row["website"] if "://" in (row["website"] or "") else "https://" + (row["website"] or "")
    p = urlparse(site)
    base = f"{p.scheme or 'https'}://{p.netloc}"
    urls = []
    fu = row["form_url"] or ""
    if fu and urlparse(fu).netloc.lower().removeprefix("www.") == p.netloc.lower().removeprefix("www."):
        urls.append(fu)                                          # the stored form, only on the firm's own site
    urls += [base + path for path in PATHS if base + path not in urls]
    return urls


def probe(ctx, row) -> str:
    """'plain' | 'captcha' | 'none' | 'blocked' | 'unknown'."""
    from ..http import USER_AGENT
    from . import guess
    urls = _urls(row)
    p = urlparse(urls[-1])
    base = f"{p.scheme}://{p.netloc}"
    client = ctx.fetcher.client
    if not guess._robots_ok(client, base, USER_AGENT, TIMEOUT_S):
        return "blocked"                                         # robots.txt says no: same as a block, never again
    seen, fetched = [], False
    for url in urls:
        page = guess._get(client, url, TIMEOUT_S)
        if page is None:
            continue
        fetched = True
        if page.status_code in (401, 403, 429) or (page.status_code != 200 and BLOCK_TEXT.search(page.text[:20000])):
            return "blocked"
        if page.status_code != 200:
            continue
        c = classify_html(page.text, page.final_url)
        if c == "plain":
            return "plain"
        if c:
            seen.append(c)
    if "captcha" in seen:
        return "captcha"
    return "none" if fetched else "unknown"


# ---------------------------------------------------------------- acting on it
def _stamp(ctx, fid: int, outcome: str) -> None:
    if outcome == "blocked":
        until = NEVER
    else:
        days = UNKNOWN_RETRY_DAYS if outcome == "unknown" else int(_cfg(ctx, "spacing_days", SPACING_DAYS))
        until = (ctx.now().date() + timedelta(days=days)).isoformat()
    ctx.db.kv_set(f"{KV}{fid}", until)


def _back_to_checker(ctx, row) -> bool:
    cur = ctx.db.execute(
        "UPDATE firms SET status='found', reject_reason=NULL, score=COALESCE(score, 0)+?, updated_at=datetime('now') "
        "WHERE id=? AND status=? AND COALESCE(channel,'')=COALESCE(?, '')",
        (BONUS, row["id"], row["status"], row["channel"]))
    if not cur.rowcount:
        return False                                             # changed since we looked (a send, Ray, hygiene)
    ctx.db.log_event("rewatch_plain", row["id"], "rewatch",
                     {"was": row["status"], "channel": row["channel"], "reason": row["reject_reason"]})
    return True


def run(ctx, limit: int | None = None, budget_s: float = BUDGET_S) -> dict:
    out = {"looked": 0, "plain": 0, "captcha": 0, "none": 0, "blocked": 0, "unknown": 0, "requeued": 0,
           "from_ray_queue": 0, "left_today": 0}
    if ctx.paused or not on(ctx):
        return out
    per_day = int(_cfg(ctx, "per_day", PER_DAY))
    room = max(0, per_day - done_today(ctx))
    n = min(room, int(limit if limit is not None else _cfg(ctx, "per_run", PER_RUN)))
    rows = candidates(ctx, n) if n > 0 else []
    if not rows and not (room and broken_candidates(ctx, 1)):
        out["left_today"] = room
        return out
    t0 = time.monotonic()

    def look(r):
        if time.monotonic() - t0 > budget_s:
            return "skip"
        try:
            return probe(ctx, r)
        except Exception:                                        # noqa: BLE001 - one site never stops the run
            return "unknown"

    res = []
    if rows:
        with ThreadPoolExecutor(max_workers=max(1, min(WORKERS, len(rows)))) as pool:
            res = list(pool.map(look, rows))
    for r, c in zip(rows, res):
        if c == "skip":
            continue                                             # out of time: not stamped, next run takes it
        out["looked"] += 1
        out[c] += 1
        _stamp(ctx, r["id"], c)
        if c == "plain" and _back_to_checker(ctx, r):
            out["requeued"] += 1
            if r["channel"] in ("assist", "ray"):
                out["from_ray_queue"] += 1
    # BLOCKB task 13: the broken-form re-look (once ever per firm, inside the same daily budget)
    left = max(0, per_day - done_today(ctx) - out["looked"])
    brows = broken_candidates(ctx, min(BROKEN_PER_RUN, left)) if left else []
    bres = []
    if brows:
        with ThreadPoolExecutor(max_workers=max(1, min(WORKERS, len(brows)))) as pool:
            bres = list(pool.map(look, brows))
    for r, c in zip(brows, bres):
        if c == "skip":
            continue
        out["looked"] += 1
        out["broken_looked"] = out.get("broken_looked", 0) + 1
        until = (ctx.now().date() + timedelta(days=UNKNOWN_RETRY_DAYS)).isoformat() if c == "unknown" else NEVER
        ctx.db.kv_set(f"{BROKEN_KV}{r['id']}", until)
        if c == "plain" and _reopen_broken(ctx, r):
            out["broken_reopened"] = out.get("broken_reopened", 0) + 1
    day_key = DAY_KEY + ctx.now().date().isoformat()
    ctx.db.kv_set(day_key, str(done_today(ctx) + out["looked"]))
    out["left_today"] = max(0, per_day - done_today(ctx))
    out["seconds"] = round(time.monotonic() - t0, 1)
    ctx.db.log_event("rewatch_run", source="finder", data=out)
    return out


# ---------------------------------------------------------------- read-only report
DUE_SQL = ("SELECT COUNT(*) FROM firms f WHERE f.website IS NOT NULL AND COALESCE(f.checked_at, f.updated_at) <= "
           "datetime('now','-60 days') AND ((f.status='rejected' AND f.reject_reason LIKE ? AND f.reject_reason NOT "
           "LIKE ?) OR (f.status='verified' AND COALESCE(f.channel,'') IN ('assist','ray')) OR (f.status='verified' "
           "AND COALESCE(f.channel,'')='email' AND COALESCE(json_extract(f.form_notes,'$.captcha'),0)=1)) AND NOT "
           "EXISTS (SELECT 1 FROM kv WHERE kv.key='rewatch:'||f.id AND kv.value > date('now'))")


def due_count(db) -> int:
    """Firms due to be looked at again now (read-only)."""
    try:
        return int(db.scalar(DUE_SQL, (NO_FORM_REASON + "%", f"%{NO_SALES}%"), default=0) or 0)
    except Exception:                                            # noqa: BLE001
        return 0


def report(db) -> str:
    lines = ["Re-watch: firms set aside for a CAPTCHA or no form, looked at again after 60 days"]
    try:
        runs = db.all("SELECT data FROM events WHERE type='rewatch_run' AND ts >= datetime('now','-7 days')")
        tot: dict = {}
        for r in runs:
            for k, v in (json.loads(r["data"] or "{}") or {}).items():
                if isinstance(v, (int, float)) and k not in ("left_today", "seconds"):
                    tot[k] = tot.get(k, 0) + v
        if tot:
            lines.append(f"Last 7 days: looked at {tot.get('looked', 0)} · plain form now {tot.get('plain', 0)} "
                         f"(back to the checker {tot.get('requeued', 0)}, of them from Ray's CAPTCHA queue "
                         f"{tot.get('from_ray_queue', 0)}) · still CAPTCHA {tot.get('captcha', 0)} · still no form "
                         f"{tot.get('none', 0)} · turned us away {tot.get('blocked', 0)} · couldn't load "
                         f"{tot.get('unknown', 0)}")
        else:
            lines.append("Last 7 days: no runs yet (job 'rewatch' every 2 hours)")
        due = due_count(db)
        lines.append(f"Due to be looked at now: {due} (at most {PER_DAY} a day)")
        reo = db.scalar("SELECT COUNT(*) FROM events WHERE type='rewatch_broken_reopened'", default=0) or 0
        bl = db.scalar("SELECT COUNT(*) FROM kv WHERE key LIKE 'rewatch_broken:%'", default=0) or 0
        lines.append(f"Broken forms (their side) looked at once after 30 days: {bl} · plain form again, back on the "
                     f"form route {reo} (never email)")
        back = db.all("SELECT f.status, COUNT(*) n FROM events e JOIN firms f ON f.id=e.firm_id WHERE e.type="
                      "'rewatch_plain' AND e.ts >= datetime('now','-30 days') GROUP BY f.status ORDER BY n DESC")
        if back:
            lines.append("Sent back in 30 days, where they are now: " + " · ".join(f"{r['status']} {r['n']}"
                                                                                for r in back))
    except Exception as e:                                       # noqa: BLE001 - read-only: never fails
        lines.append(f"(report unavailable: {type(e).__name__})")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.rewatch",
                                 description="Read-only: re-watch of CAPTCHA / no-form firms after 60 days.")
    ap.add_argument("--report", action="store_true", help="print the report (the default; nothing is changed)")
    ap.add_argument("--db", help="database path (default: the bot's)")
    a = ap.parse_args(argv)
    from ..audit import RODB
    from ..config import load_settings
    path = Path(a.db) if a.db else load_settings().db_path
    print(report(RODB(path)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
