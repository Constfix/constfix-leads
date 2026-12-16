"""Before / after for 'No contact form found' (Ray 16 Dec 04:30), on real sites, READ-ONLY.

Takes the firms the forms lane recently skipped with 'no general enquiry form found' and looks at their sites again
with the current finder (inspect.inspect_page: robots.txt, honest user agent, the normal page time limit, one site
at a time). Nothing is typed, ticked, pressed or stored - it only says what the finder sees now:
  found      a form (and where: page address, how: link words / pop-up / embedded / one-line message box;
             'widget': a contact box with no <form> around it, posting by JavaScript)
  details    a form with no box for a message (call-back / details only): skipped quietly from now on
  none       still no form
  down       the site didn't load this time

    python -m leadbot.forms.formfind --days 2 --limit 20      (on the diagnostics allowlist)

FIND1 16 Dec: the sample also holds the CHECKER's 'no form' firms (rejected 'no usable form without CAPTCHA, no
email', or put on email with no form found) - most recent first, either kind - and each re-look is given the contact
pages the firm's last crawl read (inspect.crawl_hints), like the checker now does. The whole run stops after
TOTAL_BUDGET_S so the diagnostics runner (600 s per command) always gets its answer.
"""
from __future__ import annotations

import json
import time


TOTAL_BUDGET_S = 480
PER_SITE_S = 45


def sample(ctx, days: int = 2, limit: int = 20) -> list:
    since = f"-{int(days)} days"
    return ctx.db.all(
        "SELECT f.*, x.why AS sample_why FROM firms f JOIN (SELECT e.firm_id, MAX(e.id) last_id, "
        "  CASE WHEN e.type='form_skipped' THEN 'forms lane' ELSE 'checker' END why FROM events e WHERE e.ts >= "
        "  datetime('now', ?) AND ((e.type='form_skipped' AND json_extract(e.data,'$.reason') LIKE "
        "  '%no general enquiry form%') OR (e.source='checker' AND e.type='rejected' AND "
        "  json_extract(e.data,'$.reason')='no usable form without CAPTCHA, no email') OR (e.source='checker' AND "
        "  e.type='verified' AND json_extract(e.data,'$.channel')='email' AND (json_extract(e.data,'$.form') IS NULL "
        "  OR json_extract(e.data,'$.form.found')=0))) GROUP BY e.firm_id) x ON x.firm_id=f.id "
        "WHERE f.status IN ('verified','rejected') AND NOT (f.status='verified' AND f.channel='form') "
        "AND (x.why='forms lane' OR f.form_url IS NULL OR f.status='rejected') "
        "ORDER BY x.last_id DESC LIMIT ?", (since, int(limit)))


def recheck(ctx, firms: list, browser, budget_s: float = TOTAL_BUDGET_S) -> list[dict]:
    from . import browser as B
    from .inspect import crawl_hints, inspect_page
    out = []
    t0 = time.monotonic()
    for firm in firms:
        if time.monotonic() - t0 > budget_s - PER_SITE_S:
            break                               # the diagnostics runner allows 600 s per command
        page = B.new_page(browser)
        try:
            notes, form, _ = inspect_page(ctx, firm, page, time.monotonic() + PER_SITE_S,
                                          hints=crawl_hints(ctx, firm["id"]))
        except Exception as e:                  # noqa: BLE001 - one site's trouble never stops the sample
            notes, form = {"has_form": False, "transient": True, "reason": type(e).__name__}, None
        finally:
            B.close_page(page)
        if notes.get("has_form"):
            verdict = "found"
        elif notes.get("no_message_form"):
            verdict = "details"
        elif notes.get("transient") or notes.get("blocked"):
            verdict = "down"
        else:
            verdict = "none"
        out.append({"firm": firm["id"], "site": firm["domain"], "verdict": verdict,
                    "from": firm["sample_why"] if "sample_why" in firm.keys() else None,
                    "via_hint": bool(notes.get("via_hint")) if verdict == "found" else None,
                    "form_url": notes.get("form_url") if verdict == "found" else None,
                    "widget": bool(notes.get("widget")) if verdict == "found" else None,   # no <form>: a JS widget
                    "usable": notes.get("usable") if verdict == "found" else None,
                    "why_not_usable": (notes.get("unfillable_required") or [])[:2] + (
                        ["captcha"] if notes.get("captcha") else []) if verdict == "found" else None,
                    "pages": (notes.get("pages") or [])[:5], "reason": (notes.get("reason") or "")[:80],
                    "seen": (notes.get("seen") or [])[:3]})
    return out


def main(argv=None) -> int:
    import argparse
    from collections import Counter

    from ..context import build_context
    from . import browser as B
    ap = argparse.ArgumentParser(prog="python -m leadbot.forms.formfind")
    ap.add_argument("--days", type=int, default=2)
    ap.add_argument("--limit", type=int, default=20)
    a = ap.parse_args(argv)
    ctx = build_context()
    firms = sample(ctx, a.days, min(max(a.limit, 1), 30))
    with B.managed_session() as sess:
        rows = recheck(ctx, firms, sess.get())
    c = Counter(r["verdict"] for r in rows)
    print(f"'no form' (forms lane + checker) in the last {a.days} day(s): {len(rows)} of {len(firms)} sites re-checked -> "
          f"found {c['found']} (usable {sum(1 for r in rows if r['usable'])}, contact widgets without a <form> "
          f"{sum(1 for r in rows if r['widget'])}), details-only {c['details']}, "
          f"still none {c['none']}, didn't load {c['down']}")
    for r in rows:
        print(json.dumps(r, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
