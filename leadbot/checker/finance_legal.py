"""The 'mortgage broker / conveyancer' drop, judged on the firm's own signals (ENH1, 16 Dec; coordinator-approved;
Ray 02:58 "its about the lead, not the category of lead").

firm_types' finance_legal rule fires on any page that says 'mortgage advice' / 'remortgage' / 'conveyancing
services', so it also threw out surveyors (their pages offer valuations for remortgages) and estate / letting agents
(an in-house mortgage adviser). Live, all time, 7 firms: DANIEL JAMES SURVEYING, GOLDLAND SURVEYORS, JAMIESON
ALEXANDER, ASCOT SINCLAIR ASSOCIATES, MATCHESPROPERTY, AWB CHARLESWORTH SOLICITORS, reallymoving.com.

Now the rule only stands when the firm's business IS mortgages, conveyancing or law:
  - its name or headline says property business (lettings, property / block management, estate agency, sales,
    surveying, RICS / Propertymark / ARLA / TPO) -> judged as that: the other firm-type rules and the segment
    decide (surveyors are 'finders', the referral segment; sales-only agents still go by the sales-only rule);
  - its name or headline says mortgages / conveyancing / solicitors / law / finance -> stays rejected, unless its
    pages show two different kinds of property business (a firm with a real lettings or survey side);
  - neither (the rule fired on page words only) -> judged as a property firm if its pages show one kind;
  - a quotes / comparison site ('compare conveyancing quotes') always stays rejected.
Switch: fixflags.ON['finance_legal_judge'].

sweep(): the 9 days of these rejects before the release, once per firm: those now judged property firms go back to
the checker (which checks area, PECR, segment ... in full). Read-only report (crawl cache, no AI):
    python -m leadbot.checker.finance_legal --report [--days 9]
"""
from __future__ import annotations

import argparse
import re
import sys

from . import fixflags

KEY = "finance_legal"
REJECT = "not a firm type that hires contractors (mortgage broker / conveyancer)"

PROPERTY = [
    (r"\blettings?\b|\bletting agents?\b|\b(?:properties|homes|flats) to (?:let|rent)\b|\bto let\b|\bfully managed\b|"
     r"\brent collection\b|\btenant find\b", "lets property"),
    (r"\bproperty management\b|\bblock management\b|\bmanaging agents?\b|\bestate management\b|"
     r"\bleasehold management\b|\bresidential management\b|\bservice charges?\b|\breport (?:a|your) repair\b",
     "manages property"),
    (r"\bestate agents?\b|\bestate agency\b|\bproperties for sale\b|\bhomes for sale\b|\bsold stc\b|"
     r"\b(?:book|free|request|instant) (?:a |an |your )?(?:property |home )?valuation\b|\bsales (?:and|&) lettings\b|"
     r"\bproperty sales\b", "sells property"),
    (r"\bsurveyors?\b|\bsurveying\b|\bhomebuyer (?:reports?|surveys?)\b|\bbuilding surveys?\b|\blevel [23] "
     r"(?:surveys?|reports?)\b|\bstructural surveys?\b|\bparty wall\b|\bdilapidations?\b|\bschedule of condition\b",
     "surveys property"),
    (r"\brics\b|\bpropertymark\b|\barla\b|\bnaea\b|\bthe property ombudsman\b|\bsafeagent\b|\bukala\b",
     "member of a property body (RICS / Propertymark / TPO)"),
]
FIN_NAME = re.compile(r"(?i)\b(?:mortgages?|conveyancing|conveyancers?|solicitors?|law|lawyers?|legal|"
                      r"financial services|finance|financial)\b")
FIN_HEAD = re.compile(r"\b(?:mortgages?|remortgag\w*|conveyancing|conveyancers?|solicitors?|lawyers?|law firm|"
                      r"legal services|financial advi[cs]\w*|independent financial)\b")
MARKETPLACE = re.compile(r"\bcompare (?:\w+ ){0,3}quotes?\b|\b(?:instant|free|online) (?:conveyancing|survey|removals?) "
                         r"quotes?\b|\bquotes? from (?:\w+ ){0,3}(?:conveyancers|surveyors|solicitors|removal firms)\b|"
                         r"\bcomparison (?:site|service|website)\b")


def enabled() -> bool:
    return bool(fixflags.ON.get("finance_legal_judge", True))


def _groups(text: str) -> list[str]:
    return [label for pat, label in PROPERTY if re.search(pat, text)]


def judge(name: str | None, strong: str | None, text: str | None) -> tuple[bool, str]:
    """(True, why) when the firm is really a property firm the mortgage / conveyancer rule shouldn't drop;
    (False, why) when its business is mortgages, conveyancing or law (the rule stands)."""
    name_l, head = (name or "").lower(), (strong or "").lower()
    body = (text or "").lower()[:80000]
    if MARKETPLACE.search(f"{name_l}\n{head}") or MARKETPLACE.search(body[:6000]):
        return False, "a quotes / comparison site"
    head_prop = _groups(f"{name_l}\n{head}")
    page_prop = _groups(body)
    fin_head = bool(FIN_NAME.search(name or "") or FIN_HEAD.search(head))
    if head_prop:
        return True, f"its name / headline says it {head_prop[0]}"
    if fin_head:
        if len(page_prop) >= 2:
            return True, "its pages show " + " and ".join(page_prop[:2])
        return False, "its name / headline says mortgages, conveyancing or law"
    if page_prop:
        return True, f"its pages show it {page_prop[0]}"
    return False, "no sign of a property business"


# ---------------------------------------------------------------- one-off re-run (9 days before the release)
SWEEP_VERSION = "1"
SWEEP_DAYS = 9
SWEEP_PER_RUN = 100


def candidates(ctx, start: str | None = None, days: int = SWEEP_DAYS, skip_done: bool = True) -> list:
    rows = ctx.db.all("SELECT * FROM firms WHERE status='rejected' AND reject_reason=? AND checked_at >= "
                      "datetime(COALESCE(?, 'now'), ?) AND checked_at <= COALESCE(?, datetime('now')) "
                      "ORDER BY checked_at DESC, id DESC", (REJECT, start, f"-{int(days)} days", start))
    done = {r["key"] for r in ctx.db.all("SELECT key FROM kv WHERE key LIKE 'finlegal:%'")} if skip_done else set()
    return [r for r in rows if f"finlegal:{r['id']}" not in done]


def sweep(ctx, apply: bool = True, limit: int = SWEEP_PER_RUN) -> dict | None:
    """One batch: past mortgage / conveyancer rejects that are property firms go back to the checker, once each."""
    if not enabled():
        return None
    db = ctx.db
    done_key, start_key = f"finlegal_sweep_done:{SWEEP_VERSION}", f"finlegal_sweep_start:{SWEEP_VERSION}"
    if apply and db.kv_get(done_key):
        return None
    start = db.kv_get(start_key)
    if apply and not start:
        start = db.scalar("SELECT datetime('now')")
        db.kv_set(start_key, start)
    rows = candidates(ctx, start)[:limit]
    if apply and not rows:
        db.kv_set(done_key, db.scalar("SELECT datetime('now')"))
        return None
    from .site import crawl
    out = {"looked": 0, "property_firms": 0, "requeued": 0, "sample": []}
    for f in rows:
        out["looked"] += 1
        try:
            site = crawl(ctx.fetcher, f["website"], f["domain"] or "", name=f["name"])
            keep, why = judge(f["name"], site.strong, site.scan) if site.pages else (False, "no pages")
        except Exception:                 # noqa: BLE001 - one odd site never stops the batch
            keep, why = False, "error"
        if apply:
            db.kv_set(f"finlegal:{f['id']}", "property" if keep else "no")
        if not keep:
            continue
        out["property_firms"] += 1
        if len(out["sample"]) < 10:
            out["sample"].append(f"{f['name']} ({f['domain']}): {why}")
        if apply:
            cur = db.execute("UPDATE firms SET status='found', updated_at=datetime('now') WHERE id=? AND "
                             "status='rejected' AND reject_reason=?", (f["id"], REJECT))
            if cur.rowcount:
                out["requeued"] += 1
                db.log_event("finance_legal_requeued", f["id"], "checker", {"why": why})
    if apply and out["looked"]:
        db.log_event("finance_legal_sweep", source="checker", data={k: v for k, v in out.items() if k != "sample"})
    return out


def report(a) -> str:
    """Read-only: the last N days of mortgage / conveyancer rejects judged again from the crawl cache (no AI, no
    Companies House, database read-only)."""
    from ..tools.reject_sample import _setup, build_site, mask
    a.ch, a.ch_max = False, 0
    db, fetcher, ctx, _places, _segs = _setup(a)
    rows = candidates(ctx, None, days=a.days, skip_done=False)
    out = [f"{len(rows)} 'mortgage broker / conveyancer' rejects in the last {a.days} days, judged again on their own "
           "pages (crawl cache). A property firm still has to pass segment, area, PECR, still-alive and the form "
           "checks when the checker looks at it again.", ""]
    n = 0
    for f in rows:
        site = build_site(fetcher, f)
        if site is None or not site.pages:
            out.append(f"  -    {mask(f['name'], 50)}  {f['domain']}: no pages in the crawl cache")
            continue
        keep, why = judge(f["name"], site.strong, site.scan)
        n += keep
        out.append(f"  {'PROPERTY FIRM' if keep else 'stays rejected':14}  {mask(f['name'], 50)}  {f['domain']}: {why}")
    out.insert(1, f"Judged property firms now: {n}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.checker.finance_legal",
                                 description="Read-only: past 'mortgage broker / conveyancer' rejects judged on their "
                                             "own pages (crawl cache, no AI).")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--days", type=int, default=SWEEP_DAYS)
    ap.add_argument("--db")
    ap.add_argument("--cache")
    a = ap.parse_args(argv)
    if not a.report:
        ap.error("give --report (this command never changes anything)")
    print(report(a))
    return 0


if __name__ == "__main__":
    sys.exit(main())
