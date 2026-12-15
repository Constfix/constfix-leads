"""Re-check the firms wrongly rejected as 'no target segment fit' while the AI segment check was failing (IMP1, 16 Dec).

Live evidence (diag 20261216-0310-imp1-segai, 15 Dec): 918 paid 'checker:segment' AI calls, ~20 firms verified by
the AI, 862 'no target segment fit' rejects - every one with keyword-rule score 0, i.e. the AI was asked and its
answer was lost (same cause as INV3's 1,460 failed fact calls: answers cut off / no JSON; fixed in
release-20261215-2235, which also raised the segment limit). Until then any AI error silently became a reject.

Candidates: status 'rejected', reason 'no target segment fit…', checked before AI_FIXED_AT and within WINDOW_DAYS of
it, and the keyword rules found nothing (segment_score 0 or missing in the 'rejected' event) - so the decision was
the AI's. Each firm goes back to 'found' once (kv segresc:<id>), at most DAILY_LIMIT a day (bot start + nightly job),
so the checker isn't flooded. Everything else (area, PECR, firm type, still-alive...) is checked again as normal.

    python -m leadbot.checker.segment_rescue            # dry run: how many, a sample
    python -m leadbot.checker.segment_rescue --apply    # do one day's batch now
"""
from __future__ import annotations

import argparse
import json

AI_FIXED_AT = "2026-12-15 22:40:00"      # release-20261215-2235 live (UTC); rejects after this are real AI answers
WINDOW_DAYS = 10
DAILY_LIMIT = 500
REASON = "no target segment fit%"
KV_DONE = "segresc:"
KV_DAY = "segment_rescue_day"
KV_FINISHED = "segment_rescue_finished"


def candidates(ctx) -> list[dict]:
    db = ctx.db
    rows = db.all("SELECT id, name, domain, reject_reason, checked_at FROM firms WHERE status='rejected' "
                  "AND reject_reason LIKE ? AND checked_at < ? AND checked_at >= datetime(?, ?) "
                  "ORDER BY COALESCE(score, 0) DESC, checked_at DESC",
                  (REASON, AI_FIXED_AT, AI_FIXED_AT, f"-{WINDOW_DAYS} days"))
    done = {r["key"][len(KV_DONE):] for r in db.all("SELECT key FROM kv WHERE key LIKE ?", (KV_DONE + "%",))}
    out = []
    for r in rows:
        if str(r["id"]) in done:
            continue
        ev = db.scalar("SELECT data FROM events WHERE type='rejected' AND firm_id=? ORDER BY id DESC LIMIT 1",
                       (r["id"],))
        try:
            score = (json.loads(ev) if ev else {}).get("segment_score") or 0
        except (TypeError, ValueError):
            score = 0
        if score:                # the keyword rules saw something and still found no fit: not the AI's decision
            continue
        out.append(dict(r))
    return out


def requeue(ctx, apply: bool = False, limit: int | None = None) -> dict:
    cands = candidates(ctx)
    todo = cands[: limit if limit is not None else None]
    out = {"apply": apply, "candidates": len(cands), "requeued": 0, "left": max(0, len(cands) - len(todo)),
           "sample": [f"{c['name']} ({c['domain']})" for c in todo[:10]]}
    if not apply:
        return out
    db = ctx.db
    for i in range(0, len(todo), 200):
        with db.transaction():
            for c in todo[i:i + 200]:
                cur = db.execute("UPDATE firms SET status='found', updated_at=datetime('now') WHERE id=? "
                                 "AND status='rejected' AND reject_reason=?", (c["id"], c["reject_reason"]))
                db.kv_set(f"{KV_DONE}{c['id']}", "1")
                if cur.rowcount:
                    out["requeued"] += 1
    db.log_event("segment_rescue", source="checker", data={k: v for k, v in out.items() if k != "sample"})
    return out


def daily(ctx) -> dict | None:
    """Bot start and the nightly job: one batch a day until none are left."""
    db = ctx.db
    if db.kv_get(KV_FINISHED) == "1":
        return None
    today = ctx.now().date().isoformat()
    if db.kv_get(KV_DAY) == today:
        return None
    res = requeue(ctx, apply=True, limit=DAILY_LIMIT)
    db.kv_set(KV_DAY, today)
    if not res["left"]:
        db.kv_set(KV_FINISHED, "1")
    return res


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--apply", action="store_true", help="put one day's batch back to the checker (default: dry run)")
    ap.add_argument("--limit", type=int, default=DAILY_LIMIT)
    a = ap.parse_args(argv)
    from ..context import build_context
    res = requeue(build_context(), apply=a.apply, limit=max(1, min(a.limit, 2000)))
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
