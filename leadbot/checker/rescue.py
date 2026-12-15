"""Put recent 'no verifiable fact' and 'not confirmed corporate (PECR)' rejects back through the checker, now that it
has the fact fallback and reads the firm's legal pages (agent 13, 15 Dec; docs/IDEAS_ROUND3.md #1 and #2).

    python -m leadbot.checker.rescue                  # dry run: counts and a sample, changes nothing
    python -m leadbot.checker.rescue --apply          # puts them back to 'found' for the checker
    python -m leadbot.checker.rescue --days 14 --apply

It also runs by itself, once, the first time a release with a new RESCUE_VERSION starts (main.run ->
startup(); kv rescue_requeue_version). Bump RESCUE_VERSION when the checks change again.

Safe by design:
- only firms in status 'rejected' whose reason is exactly one of the two, checked in the last N days;
- never 'retry later' rejects (requeue_retryable handles those) or 'no Companies House key';
- each firm at most once per RESCUE_VERSION (kv rescue:<id>);
- a 'no fact' firm is re-checked without the AI fact search (it found nothing days ago; kv fact_nollm:<id>), so
  the re-run costs no AI money;
- a part whose switch is off is left alone (limits contact_rules.fact_fallback / fixflags legal_pages).
"""
from __future__ import annotations

import argparse
from datetime import date
import json

from . import fixflags, legal, rules
from .check import NOT_CORPORATE

RESCUE_VERSION = "1"
FACT = "no verifiable fact"
KV_VERSION = "rescue_requeue_version"


def kind_of(reason: str | None) -> str | None:
    """'fact' / 'pecr' for the rejects the new checks may change, else None."""
    r = reason or ""
    if r == FACT:
        return "fact"
    if legal.rescuable(r):
        return "pecr"
    return None


def candidates(ctx, days: int = 7) -> list[dict]:
    on = {"fact": rules.fact_fallback_on(ctx), "pecr": bool(fixflags.ON.get("legal_pages"))}
    rows = ctx.db.all("SELECT id, name, domain, reject_reason, checked_at FROM firms WHERE status='rejected' "
                      "AND checked_at >= datetime('now', ?) AND (reject_reason=? OR reject_reason LIKE ?) "
                      "ORDER BY checked_at DESC", (f"-{int(days)} days", FACT, NOT_CORPORATE + "%"))
    done = {r["key"] for r in ctx.db.all("SELECT key FROM kv WHERE key LIKE 'rescue:%' AND value=?",
                                         (RESCUE_VERSION,))}
    out = []
    for r in rows:
        k = kind_of(r["reject_reason"])
        if k and on[k]:
            out.append({**dict(r), "kind": k, "done": f"rescue:{r['id']}" in done})
    return out


def requeue(ctx, days: int = 7, apply: bool = False, limit: int | None = None) -> dict:
    """Counts per kind; with apply=True the firms go back to 'found' (the checker picks them up)."""
    cands = candidates(ctx, days)
    todo = sorted((c for c in cands if not c["done"]), key=lambda c: c["kind"] != "fact")   # no-fact first: cheap
    left = max(0, len(todo) - limit) if limit is not None else 0
    todo = todo[: limit if limit is not None else None]
    out = {"days": days, "apply": apply, "fact": sum(c["kind"] == "fact" for c in todo),
           "pecr": sum(c["kind"] == "pecr" for c in todo), "already_done": sum(c["done"] for c in cands),
           "requeued": 0, "left": left, "sample": [f"{c['kind']}: {c['name']} ({c['domain']}) - {c['reject_reason']}"
                                     for c in todo[:10]]}
    if not apply:
        return out
    for i in range(0, len(todo), 500):          # a few thousand firms: short write transactions, not one per row
        with ctx.db.transaction():
            for c in todo[i:i + 500]:
                cur = ctx.db.execute("UPDATE firms SET status='found', updated_at=datetime('now') WHERE id=? AND "
                                     "status='rejected' AND reject_reason=?", (c["id"], c["reject_reason"]))
                if not cur.rowcount:
                    continue            # changed since we looked (a reply, Ray, hygiene): leave it
                ctx.db.kv_set(f"rescue:{c['id']}", RESCUE_VERSION)
                if c["kind"] == "fact":
                    ctx.db.kv_set(f"fact_nollm:{c['id']}", "1")
                out["requeued"] += 1
    ctx.db.log_event("rescue_requeued", source="checker",
                     data={k: v for k, v in out.items() if k != "sample"} | {"version": RESCUE_VERSION})
    return out


DAILY_LIMIT = 2500     # 15 Dec: a week of rejects can be ~17,000 firms - a trickle keeps the checker (and Fixflo /
                       # fresh firms) moving instead of one huge backlog


def startup(ctx) -> dict | None:
    """Per RESCUE_VERSION, once a day (bot start + the nightly job): up to DAILY_LIMIT of the 7 days before the first run's no-fact /
    PECR rejects back to the checker, no-fact first, until none are left for this version."""
    if ctx.db.kv_get(KV_VERSION) == RESCUE_VERSION:
        return None
    day_key = f"rescue_day:{RESCUE_VERSION}"
    today = ctx.now().date().isoformat()
    if ctx.db.kv_get(day_key) == today:
        return None
    start_key = f"rescue_start:{RESCUE_VERSION}"          # the 7-day window is anchored at the first run, so a
    start = ctx.db.kv_get(start_key) or today              # multi-day trickle still covers that week's rejects
    ctx.db.kv_set(start_key, start)
    days = 7 + (ctx.now().date() - date.fromisoformat(start)).days
    res = requeue(ctx, days=days, apply=True, limit=DAILY_LIMIT)
    ctx.db.kv_set(day_key, today)
    if not res["left"]:
        ctx.db.kv_set(KV_VERSION, RESCUE_VERSION)
    return res


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--days", type=int, default=7, help="rejects checked in the last N days (default 7)")
    ap.add_argument("--apply", action="store_true", help="put them back to 'found' (default: dry run)")
    ap.add_argument("--limit", type=int, default=None, help="at most this many firms")
    a = ap.parse_args(argv)
    from ..context import build_context
    res = requeue(build_context(), days=a.days, apply=a.apply, limit=a.limit)
    print(json.dumps(res, indent=1, default=str))
    if not a.apply:
        print("dry run: nothing changed (add --apply)")


if __name__ == "__main__":
    main()
