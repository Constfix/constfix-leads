"""One second chance for firms the checker couldn't reach.

Firms rejected 'site unreachable or blocks bots (<network error / HTTP 404 / 5xx>)' or 'no website' get ONE more
try, 7 days after the check: the site is tried as https/http and with/without www (short timeouts, 8 sites at a
time), and a firm with no website goes through the free website finder. If something answers, the firm's website
is set to what worked and it goes back to 'found' for the checker. 'blocks bots (blocked ...)' (HTTP 401/403, a
challenge page) is a site saying no: not retried - unless finder.second_chance_blocked is switched on (tunables;
off by default, BACKLOG 16 Dec: then ONE polite look 7+ days later, same identity, for a plain 403 only - never a
challenge page or a 401). Each firm is tried once (kv second_chance:<id>).
Call it from the hourly recheck job:  from .finder.second_chance import second_chance; second_chance(ctx)
"""
from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor

from . import guess
from .store import homepage

RETRY = re.compile(r"^no website|^site unreachable or blocks bots \((?:\w*(?:Timeout|Error)|HTTP (?:404|410|5\d\d)|"
                   r"blocked HTTP 429)\)$")
# a plain refusal (not a challenge page, not a password): one later look only when the switch is on
BLOCKED_403 = re.compile(r"^site unreachable or blocks bots \(blocked(?: HTTP 403)?\)$")


def blocked_retry_on(ctx) -> bool:
    try:
        return bool(ctx.tunables.get("finder", "second_chance_blocked", default=False))
    except Exception:
        return False
PROBE_TIMEOUT_S = 6.0


def _variants(website: str | None, domain: str | None) -> list[str]:
    host = (domain or "").removeprefix("www.")
    if not host and website:
        host = re.sub(r"^https?://", "", website).split("/")[0].removeprefix("www.")
    if not host:
        return []
    return [f"{s}://{h}/" for s in ("https", "http") for h in ("www." + host, host)]


def _probe(ctx, firm) -> str | None:
    """A working homepage URL for this firm, or None."""
    from ..http import USER_AGENT
    if (firm["reject_reason"] or "").startswith("no website"):
        if not firm["name"]:
            return None
        return guess.guess(ctx.fetcher.client, USER_AGENT, firm["name"], firm["company_no"], firm["postcode"]).site
    for url in _variants(firm["website"], firm["domain"]):
        page = guess._get(ctx.fetcher.client, url, PROBE_TIMEOUT_S)
        if page is not None and page.status_code == 200 and len(page.text) > 200:
            return homepage(page.final_url) or url
    return None


def second_chance(ctx, days: int = 7, limit: int = 60, budget_s: float = 120.0, workers: int = 8) -> dict:
    out = {"tried": 0, "back": 0}
    rows = ctx.db.all(
        "SELECT f.* FROM firms f WHERE f.status='rejected' AND f.checked_at <= datetime('now', ?) "
        "AND (f.reject_reason LIKE 'site unreachable%' OR f.reject_reason LIKE 'no website%') "
        "AND NOT EXISTS (SELECT 1 FROM kv WHERE kv.key='second_chance:'||f.id) ORDER BY f.checked_at LIMIT ?",
        (f"-{int(days)} days", limit * 3))
    also_403 = blocked_retry_on(ctx)
    rows = [r for r in rows if RETRY.search(r["reject_reason"] or "")
            or (also_403 and BLOCKED_403.search(r["reject_reason"] or ""))][:limit]
    if not rows:
        return out
    t0 = time.monotonic()
    today = ctx.now().date().isoformat()
    for r in rows:
        ctx.db.kv_set(f"second_chance:{r['id']}", today)          # once per firm, whatever happens
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(rows)))) as pool:
        found = list(pool.map(lambda r: None if time.monotonic() - t0 > budget_s else _probe(ctx, r), rows))
    for r, site in zip(rows, found):
        out["tried"] += 1
        if not site:
            continue
        cur = ctx.db.execute("UPDATE firms SET website=?, status='found', reject_reason=NULL, "
                             "updated_at=datetime('now') WHERE id=? AND status='rejected'", (site, r["id"]))
        if cur.rowcount:
            out["back"] += 1
            ctx.db.log_event("second_chance", r["id"], "finder", {"was": r["reject_reason"], "website": site})
    ctx.db.log_event("second_chance_run", source="finder", data=out)
    return out
