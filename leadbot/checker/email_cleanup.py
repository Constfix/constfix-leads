"""Re-check every stored contact address with rules.email_problem (agent 12, after the 15 Dec bounces such as
'2300enquiries@newagelettings.co.uk') and cut_short (BLOCKB 16 Dec: 'troudgreen@davidandrew.co.uk', read from the
page without its first letter - the place word rule and the cached page read again with the fixed rule).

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


def _cached_html(ctx, *urls) -> str | None:
    """The cached copy of the page an address came from (no web request): the stored URL, http/https and with or
    without the closing '/' (the crawl caches the URL it asked for, the contact keeps the page's)."""
    fetcher = getattr(ctx, "fetcher", None)
    if fetcher is None:
        return None
    tried: set[str] = set()
    for u in urls:
        if not u:
            continue
        base = [u, u.replace("https://", "http://", 1) if u.startswith("https://") else u.replace("http://",
                                                                                                "https://", 1)]
        for v in base + [x.rstrip("/") if x.endswith("/") else x + "/" for x in base]:
            if v in tried:
                continue
            tried.add(v)
            try:
                cp: Path = fetcher._cache_path(v)
                if cp.exists():
                    text = json.loads(cp.read_text()).get("text") or ""
                    if text:
                        return text
            except Exception:                    # noqa: BLE001 - an unreadable cache file is just 'no copy'
                continue
    return None


def cut_short(ctx, email: str, source_url: str | None = None, website: str | None = None,
              _pages: dict | None = None) -> str | None:
    """BLOCKB 16 Dec (R2 round 4, 'troudgreen@davidandrew.co.uk'): why a stored address looks cut short, or None.
    - a place / branch / department word minus its first letter (rules.cut_place) - no page needed;
    - its cached page, read again with the fixed rule (an address starts where a word starts), has the longer address
      it was cut from, or shows it only as the tail of a word split by inline tags. No cached copy: no verdict."""
    e = (email or "").strip().lower()
    w = rules.cut_place(e)
    if w:
        return f"cut short: '{w}' without its first letter"
    key = source_url or website or ""
    if _pages is not None and key in _pages:
        html, found = _pages[key]
    else:
        html = _cached_html(ctx, source_url, website)
        found = None
        if html:
            from .site import page_emails
            try:
                found = page_emails(html)
            except Exception:                    # noqa: BLE001
                html = None
        if _pages is not None:
            _pages[key] = (html, found)
    if not html or found is None or e in found:
        return None
    longer = sorted(x for x in found if x != e and x.endswith(e) and x[-len(e) - 1].isalnum())
    if longer:
        return f"cut short: its page has {longer[0]}"
    from .site import split_word
    if split_word(html, e):
        return "cut short: on its page only as the end of a longer word"
    return None


def recheck_cut(ctx, apply: bool = True) -> list[dict]:
    """Every live address of a firm still in play, re-checked with cut_short (once a night from job hygiene, and
    read-only from the command line). apply: verify_status='bad' (never deleted; contact_sendable refuses it) and
    event cut_addresses."""
    db = ctx.db
    rows = db.all("SELECT c.id, c.firm_id, c.email, c.source_url, f.website FROM contacts c JOIN firms f ON "
                  "f.id=c.firm_id WHERE c.dead=0 AND COALESCE(c.verify_status,'') NOT IN ('bad','invalid') "
                  "AND f.status IN ('verified','contacted','found','checking') ORDER BY c.id")
    pages: dict = {}
    out = []
    for r in rows:
        why = cut_short(ctx, r["email"], r["source_url"], r["website"], pages)
        if why:
            out.append({"id": r["id"], "firm_id": r["firm_id"], "email": r["email"], "why": why})
    if apply and out:
        for b in out:
            db.execute("UPDATE contacts SET verify_status='bad', verified_at=datetime('now') WHERE id=? AND "
                       "COALESCE(verify_status,'') NOT IN ('bad','invalid')", (b["id"],))
        db.log_event("cut_addresses", data={"marked_bad": len(out), "items": out[:40]})
    return out


def scan(ctx) -> dict:
    db = ctx.db
    rows = db.all("SELECT c.id, c.email, c.source_url, c.source_kind, c.verify_status, f.domain, f.website "
                  "FROM contacts c LEFT JOIN firms f ON f.id = c.firm_id "
                  "WHERE c.dead=0 AND COALESCE(c.verify_status,'') NOT IN ('bad','invalid')")
    bad, mismatch = [], []
    pages: dict = {}
    for r in rows:
        why = rules.email_problem(r["email"], in_mailto=_in_cached_mailto(ctx, r["email"], r["source_url"])) \
            or cut_short(ctx, r["email"], r["source_url"], r["website"], pages)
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
