"""Re-check every stored contact address with rules.email_problem (agent 12, after the 15 Dec bounces such as
'2300enquiries@newagelettings.co.uk').

    python -m leadbot.checker.email_cleanup            read-only: list the bad addresses and why
    python -m leadbot.checker.email_cleanup --apply    also mark them verify_status='bad' (never deletes)

A 'bad' contact is never emailed (contact_sendable refuses it). Domain mismatches are only listed, never applied:
some come from Ray's own prospect list on purpose.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import rules


def _in_cached_mailto(ctx, email: str, url: str | None) -> bool:
    """True when the cached copy of the page the address came from has it as a mailto: link (no web request)."""
    if not url or not getattr(ctx, "fetcher", None):
        return False
    try:
        cp: Path = ctx.fetcher._cache_path(url)
        if not cp.exists():
            return False
        html = (json.loads(cp.read_text()).get("text") or "").lower()
        return f"mailto:{email.lower()}" in html
    except Exception:
        return False


def scan(ctx) -> dict:
    db = ctx.db
    rows = db.all("SELECT c.id, c.email, c.source_url, c.source_kind, c.verify_status, f.domain, f.website "
                  "FROM contacts c LEFT JOIN firms f ON f.id = c.firm_id "
                  "WHERE c.dead=0 AND COALESCE(c.verify_status,'') NOT IN ('bad','invalid')")
    bad, mismatch = [], []
    for r in rows:
        why = rules.email_problem(r["email"], in_mailto=_in_cached_mailto(ctx, r["email"], r["source_url"]))
        if why:
            bad.append({"id": r["id"], "email": r["email"], "why": why, "source": r["source_kind"]})
            continue
        own = {d for d in (r["domain"], (r["website"] or "").split("//")[-1].split("/")[0].removeprefix("www."))
               if d}
        dom = r["email"].split("@")[1].lower()
        if own and dom not in rules.FREEMAIL and not any(dom == d or dom.endswith("." + d) for d in own):
            mismatch.append({"id": r["id"], "email": r["email"], "firm_domain": r["domain"], "source": r["source_kind"]})
    return {"checked": len(rows), "bad": bad, "domain_mismatch": mismatch}


def apply(ctx, bad: list[dict]) -> int:
    for b in bad:
        ctx.db.execute("UPDATE contacts SET verify_status='bad', verified_at=datetime('now') WHERE id=?", (b["id"],))
    ctx.db.log_event("email_cleanup", data={"marked_bad": len(bad),
                                            "reasons": {w: sum(1 for b in bad if b["why"] == w)
                                                        for w in {b["why"] for b in bad}}})
    return len(bad)


def main(argv: list[str] | None = None, ctx=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true", help="mark bad addresses verify_status='bad' (never deletes)")
    a = ap.parse_args(argv)
    if ctx is None:
        from ..context import build_context
        ctx = build_context()
    res = scan(ctx)
    print(f"checked {res['checked']} contact addresses: {len(res['bad'])} bad, "
          f"{len(res['domain_mismatch'])} on another domain (listed only)")
    for b in res["bad"][:200]:
        print(f"  BAD  {b['email']:45} {b['why']}  [{b['source']}]")
    for m in res["domain_mismatch"][:30]:
        print(f"  INFO {m['email']:45} firm domain {m['firm_domain']}  [{m['source']}]")
    if a.apply and res["bad"]:
        n = apply(ctx, res["bad"])
        print(f"marked {n} address(es) as bad: they will never be emailed")
    elif res["bad"]:
        print("read-only run: add --apply to mark them as bad")
    return 0


if __name__ == "__main__":
    sys.exit(main())
