"""Limited-company landlords as leads; finance-only firms out (ENH1, 16 Dec; Ray 03:00 "its about lead not category
of lead" / "yes like that"; BUG QUEUE: ATLAS CAPITAL PARTNERS / PHOENIX PROPERTY INTERNATIONAL).

Each firm is judged on its OWN signals, whatever its label:
  - a company that OWNS residential homes and LETS or LOOKS AFTER them itself (its own portfolio, homes to let, its
    tenants, repair reporting / maintenance) is a lead: segment core, firm type 'landlord company (lets and looks
    after its own homes)', ranked by its job potential (checker/potential.py: big portfolio high, 2-home company low);
    a firm that lets homes AND looks after them (tenants + repair reporting) is one too, whatever it calls itself;
  - a firm whose name or headline says finance (capital partners, finance, lending, asset / wealth management,
    private equity, ventures, family office, bridging / development finance ...) and that shows no sign of managing
    residential property is not a lead: 'not a firm type that hires contractors (finance / investment / advisory
    only)';
  - the 'property sourcing / investment deals' drop no longer drops a firm that manages homes (letting agents and
    rent-to-rent firms that mention 'investment deals' / 'rent to rent' / 'guaranteed rent').
PECR, area, do-not-contact, still-alive and every other rule are unchanged. Companies House SIC 68209 / 68100 /
68201 / 68320 only supports a judgement the site already points to; it never decides on its own.
Switch: fixflags.ON['landlords'].

sweep(): once per firm, the last 7 days' 'no target segment fit' rejects and 'property sourcing' drops whose pages
(crawl cache first) now pass go back to the checker; verified firms nobody has contacted yet that are finance-only
are taken out (never a firm anyone engaged with). Read-only report for diagnostics (crawl cache, no AI):
    python -m leadbot.checker.landlords --report [--days 7] [--examples 10]
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from dataclasses import dataclass, field

from . import fixflags

LABEL = "landlord company (lets and looks after its own homes)"
FINANCE_REASON = "not a firm type that hires contractors (finance / investment / advisory only)"
SOURCING_KEY = "sourcing"
LANDLORD_SICS = {"68209", "68100", "68201", "68320"}

_N = r"(?:over |more than |around |about |some |nearly |almost )?(?:\d[\d,]* )?"
OWN = [
    (r"\bour (?:own )?(?:residential |rental |property |housing |buy[- ]to[- ]let )?portfolio\b", "its own portfolio"),
    (r"\bportfolio of " + _N + r"(?:residential |rental |buy[- ]to[- ]let |private rented |family )?"
     r"(?:properties|homes|flats|apartments|houses|units|hmos?|rental properties)\b", "a portfolio of homes"),
    (r"\b(?:we|the company|the business|the group|the family|our family)\s+(?:own|owns|have owned|has owned|hold|"
     r"holds|have built up|has built up|have acquired|has acquired)\s+(?:and (?:manage|let|maintain|run)s?\s+)?"
     r"(?:a |an |our |" + _N + r")?(?:portfolio|residential|propert|homes|flats|apartments|houses|buildings|blocks)",
     "owns residential property"),
    (r"\bfamily[- ](?:owned|run)\s+(?:property|landlord|investment|real estate|lettings?|housing)\s+"
     r"(?:company|business|firm)\b", "family property company"),
    (r"\b(?:we are|as) (?:a |an |your )?(?:professional |private |residential |responsible |family |local |"
     r"independent )?landlords?\b|\blandlord direct\b|\bdirect(?:ly)? from the landlord\b|\bno agency fees?\b|"
     r"\bwe are the landlord\b", "is the landlord itself"),
    (r"\bwe (?:let|rent) (?:out )?(?:our own |our )(?:properties|homes|flats|apartments|houses|rooms)\b|"
     r"\b(?:owned|managed) and (?:managed|maintained|let) by us\b", "lets its own homes"),
]
LET = [
    (r"\b(?:properties|homes|flats|apartments|houses|rooms|studios)\s+(?:currently\s+)?(?:available\s+)?"
     r"(?:to (?:let|rent)|for rent)\b", "homes to let"),
    (r"\bavailable (?:to (?:let|rent)|properties|homes|flats|lettings|rooms)\b|\bcurrent (?:vacancies|availability|"
     r"lettings)\b", "homes available now"),
    (r"\b(?:our|current|existing|prospective) tenants?\b|\bfor tenants\b", "its tenants"),
    (r"\btenan(?:cy|cies) (?:agreements?|applications?|enquir\w*)\b|\bapply to rent\b", "tenancy applications"),
    (r"\bpcm\b|\bper calendar month\b", "rents (pcm)"),
]
CARE = [
    (r"\breport (?:a|your) (?:repair|maintenance|fault|defect|issue|problem)\b", "repair reporting"),
    (r"\b(?:maintenance|repairs?)\s+(?:requests?|reporting|line|enquir\w*|forms?)\b", "maintenance requests"),
    (r"\b(?:we|our team)\s+(?:maintain|look after|manage|refurbish|renovate)s?\b[^.]{0,60}?\b"
     r"(?:properties|homes|flats|buildings|portfolio)\b", "looks after its homes"),
    (r"\b(?:emergency|out[- ]of[- ]hours)\s+(?:repairs?|maintenance)\b", "emergency repairs"),
    (r"\b(?:maintenance|repairs?) (?:team|department)\b", "maintenance team"),
    (r"\btenant (?:portal|area|login|handbook|information)\b", "tenant area"),
]
RESIDENTIAL = re.compile(r"\b(?:residential|homes?|flats?|apartments?|houses?|bedrooms?|tenants?|studios?|hmos?|"
                         r"renters?|rooms?)\b")
# a firm that manages homes (for the 'property sourcing' drop and the finance-only test)
MANAGES_HOMES = re.compile(
    r"\b(?:lettings? (?:management|service|department)|property management|block management|estate management|"
    r"managing agents?|leasehold management|residential management|fully managed|rent collection|service charges?|"
    r"report (?:a|your) (?:repair|maintenance)|maintenance requests?|our tenants|tenant (?:portal|login)|"
    r"guaranteed rent|housing associations?|housing co-?op\w*|almshouses?|supported (?:housing|accommodation|living)|"
    r"rtm|rmc)\b")
# names that say finance (not 'Capital' alone: London firms use it for 'the capital' - Capital Fire Safety)
# for the 'property sourcing' drop the evidence must be about running homes, not a generic 'property management
# service' line next to the deals (agent 8's rule: a sourcer that mentions management is still a sourcer)
MANAGES_HOMES_STRICT = re.compile(
    r"\b(?:lettings? (?:management|service|department)|block management|leasehold management|residential management|"
    r"fully managed|rent collection|service charges?|report (?:a|your) (?:repair|maintenance)|maintenance requests?|"
    r"our tenants|tenant (?:portal|login)|guaranteed rent|housing associations?|supported (?:housing|accommodation))\b")
FIN_NAME = re.compile(r"(?i)\b(?:capital (?:partners|management|group|markets|advisors|advisers)|finance|financial|"
                      r"lending|lenders?|loans?|asset management|wealth|investment management|private equity|"
                      r"equity partners|ventures?|family office|bridging|funding)\b")
FIN_PAGE = re.compile(r"\b(?:bridging (?:loans?|finance)|development finance|mezzanine|preferred equity|private (?:equity|"
                      r"credit)|venture capital|fund management|asset management|wealth management|investment "
                      r"(?:management|banking|strategies|advisory)|capital (?:raising|markets)|real estate (?:finance|"
                      r"debt|credit)|corporate finance|financial advi[cs]\w*|family office|insurance[- ]linked|"
                      r"reinsurance)\b")


def enabled() -> bool:
    return bool(fixflags.ON.get("landlords", True))


@dataclass
class Judgement:
    lead: bool = False
    signals: list[str] = field(default_factory=list)
    why: str = ""


def _hits(rules, text: str) -> list[str]:
    return [label for pat, label in rules if re.search(pat, text)]


def judge(name: str | None, strong: str | None, text: str | None, sic: str | None = None) -> Judgement:
    """Does the firm own and let / look after residential homes itself? On its own name, headline and pages."""
    t = f"{(strong or '').lower()}\n{(text or '').lower()}"[:80000]
    own, let, care = _hits(OWN, t), _hits(LET, t), _hits(CARE, t)
    sig = own + let + care + ([f"Companies House SIC {sic}"] if sic in LANDLORD_SICS and (own or let or care) else [])
    if not RESIDENTIAL.search(t):
        return Judgement(False, sig, "no residential homes on its pages")
    if own and (let or care):
        return Judgement(True, sig, "owns homes and " + ("lets" if let else "looks after") + " them itself")
    if let and care:
        return Judgement(True, sig, "lets homes and looks after them (tenants + repairs)")
    return Judgement(False, sig, "no sign it owns and lets / looks after homes itself")


def manages_homes(name: str | None, strong: str | None, text: str | None, sic: str | None = None,
                  strict: bool = False) -> bool:
    """Its pages say it runs homes (lettings management, tenants, repair reporting ...), or judge() says landlord.
    strict (the 'property sourcing' drop): a generic 'property management' line doesn't count."""
    t = f"{(strong or '').lower()}\n{(text or '').lower()}"[:80000]
    rx = MANAGES_HOMES_STRICT if strict else MANAGES_HOMES
    return bool(rx.search(t)) or judge(name, strong, text, sic).lead


def finance_only(name: str | None, strong: str | None, text: str | None, sic: str | None = None) -> bool:
    """Name or headline says finance / investment / advisory, and nothing on its pages says it manages homes."""
    if not (FIN_NAME.search(name or "") or FIN_PAGE.search((strong or "").lower())):
        return False
    return not manages_homes(name, strong, text, sic)


def sic_of(db, firm) -> str | None:
    """The firm's SIC code from our Companies House register table (register firms only), or None."""
    try:
        no = (firm["company_no"] or "").strip().upper()
        if not no:
            return None
        row = db.one("SELECT sic FROM ch_bulk WHERE company_no=?", (no,))
        return row["sic"] if row else None
    except Exception:                 # noqa: BLE001 - no ch_bulk table (tests, fresh install)
        return None


# ---------------------------------------------------------------- one-off re-run of the 7 days before the release
SEGMENT_REJECT = "no target segment fit (site doesn't show a target type)"
SOURCING_REJECT = "not a firm type that hires contractors (property sourcing / investment deals)"
SWEEP_VERSION = "1"
SWEEP_DAYS = 7
SWEEP_PER_RUN = 150


def candidates(ctx, start: str | None = None, days: int = SWEEP_DAYS, skip_done: bool = True) -> list:
    """Segment rejects and 'property sourcing' drops checked in the `days` before `start` (None = now), once each."""
    db = ctx.db
    rows = db.all("SELECT * FROM firms WHERE status='rejected' AND reject_reason IN (?, ?) AND checked_at >= "
                  "datetime(COALESCE(?, 'now'), ?) AND checked_at <= COALESCE(?, datetime('now')) "
                  "ORDER BY checked_at DESC, id DESC", (SEGMENT_REJECT, SOURCING_REJECT, start, f"-{int(days)} days",
                                                         start))
    done = {r["key"] for r in db.all("SELECT key FROM kv WHERE key LIKE 'llord:%'")} if skip_done else set()
    return [r for r in rows if f"llord:{r['id']}" not in done]


def finance_candidates(ctx, skip_done: bool = True) -> list:
    """Verified firms nobody has contacted yet whose NAME says finance (the page test decides after the crawl)."""
    from .activity import _NOT_ENGAGED
    rows = ctx.db.all(f"SELECT f.* FROM firms f WHERE f.status='verified' AND {_NOT_ENGAGED}")
    done = {r["key"] for r in ctx.db.all("SELECT key FROM kv WHERE key LIKE 'llfin:%'")} if skip_done else set()
    return [r for r in rows if FIN_NAME.search(r["name"] or "") and f"llfin:{r['id']}" not in done]


def evaluate(ctx, firm, site) -> tuple[str, Judgement | None]:
    """What the new rules make of a past reject: 'lead' (back to the checker) | 'no'."""
    sic = sic_of(ctx.db, firm)
    j = judge(firm["name"], site.strong, site.scan, sic)
    if (firm["reject_reason"] or "") == SOURCING_REJECT:
        return ("lead" if manages_homes(firm["name"], site.strong, site.scan, sic, strict=True) else "no"), j
    if finance_only(firm["name"], site.strong, site.scan, sic):
        return "no", j
    return ("lead" if j.lead else "no"), j


def sweep(ctx, apply: bool = True, limit: int = SWEEP_PER_RUN) -> dict | None:
    """One batch of the once-per-version re-run. None when finished."""
    if not enabled():
        return None
    db = ctx.db
    done_key, start_key = f"llord_sweep_done:{SWEEP_VERSION}", f"llord_sweep_start:{SWEEP_VERSION}"
    if apply and db.kv_get(done_key):
        return None
    start = db.kv_get(start_key)
    if apply and not start:
        start = db.scalar("SELECT datetime('now')")
        db.kv_set(start_key, start)
    from .site import crawl
    out = {"looked": 0, "leads": 0, "requeued": 0, "finance_out": 0, "sample": []}
    rows = candidates(ctx, start)[:limit]
    fin = finance_candidates(ctx)[: max(0, limit - len(rows))]
    if apply and not rows and not fin:
        db.kv_set(done_key, db.scalar("SELECT datetime('now')"))
        return None
    for f in rows:
        out["looked"] += 1
        try:
            site = crawl(ctx.fetcher, f["website"], f["domain"] or "", name=f["name"])
            verdict, j = evaluate(ctx, f, site) if site.pages else ("no", None)
        except Exception:                 # noqa: BLE001 - one odd site never stops the batch
            verdict, j = "no", None
        if apply:
            db.kv_set(f"llord:{f['id']}", verdict)
        if verdict != "lead":
            continue
        out["leads"] += 1
        if len(out["sample"]) < 10:
            out["sample"].append(f"{f['name']} ({f['domain']}): {', '.join((j.signals if j else [])[:4])}")
        if apply:
            cur = db.execute("UPDATE firms SET status='found', updated_at=datetime('now') WHERE id=? AND "
                             "status='rejected' AND reject_reason=?", (f["id"], f["reject_reason"]))
            if cur.rowcount:
                out["requeued"] += 1
                db.log_event("landlord_requeued", f["id"], "checker", {"signals": j.signals if j else [],
                                                                         "was": f["reject_reason"]})
    from .activity import _NOT_ENGAGED
    for f in fin:
        out["looked"] += 1
        try:
            site = crawl(ctx.fetcher, f["website"], f["domain"] or "", name=f["name"])
            out_now = bool(site.pages) and finance_only(f["name"], site.strong, site.scan, sic_of(db, f))
        except Exception:                 # noqa: BLE001
            out_now = False
        if apply:
            db.kv_set(f"llfin:{f['id']}", "out" if out_now else "kept")
        if out_now:
            out["finance_out"] += 1
            if apply:
                cur = db.execute("UPDATE firms SET status='rejected', reject_reason=?, updated_at=datetime('now') "
                                 f"WHERE id=? AND status='verified' AND id IN (SELECT f.id FROM firms f WHERE "
                                 f"f.id=? AND {_NOT_ENGAGED})", (FINANCE_REASON, f["id"], f["id"]))
                if cur.rowcount:
                    db.log_event("rejected", f["id"], "landlord_sweep", {"reason": FINANCE_REASON})
    if apply and out["looked"]:
        db.log_event("landlord_sweep", source="checker", data={k: v for k, v in out.items() if k != "sample"})
    return out


# ---------------------------------------------------------------- read-only report (diagnostics)
def report(a) -> str:
    """The new rules on the last N days' segment rejects, 'property sourcing' drops and not-yet-contacted
    finance-named verified firms - crawl cache only, no AI, no Companies House, database read-only."""
    from ..tools.reject_sample import _setup, build_site, mask
    a.ch = False
    a.ch_max = 0
    db, fetcher, ctx, _places, _segs = _setup(a)
    rows = candidates(ctx, None, days=a.days, skip_done=False)
    c = Counter()
    leads, fin_out = [], []
    for f in rows:
        kind = "property sourcing drop" if f["reject_reason"] == SOURCING_REJECT else "segment reject"
        c[f"{kind}: looked at"] += 1
        try:
            site = build_site(fetcher, f)
            if site is None or not site.pages:
                c[f"{kind}: no pages in the crawl cache"] += 1
                continue
            verdict, j = evaluate(ctx, f, site)
        except Exception as e:            # noqa: BLE001
            c[f"{kind}: could not replay ({type(e).__name__})"] += 1
            continue
        if verdict == "lead":
            c[f"{kind}: NOW A TARGET TYPE"] += 1
            leads.append((f, j, kind))
    for f in finance_candidates(ctx, skip_done=False):
        c["verified, not contacted, finance name: looked at"] += 1
        try:
            site = build_site(fetcher, f)
            if site is not None and site.pages and finance_only(f["name"], site.strong, site.scan, sic_of(db, f)):
                c["verified, not contacted, finance name: FINANCE ONLY (would be taken out)"] += 1
                fin_out.append((f, site.strong))
        except Exception:                 # noqa: BLE001
            continue
    out = [f"Landlord companies / finance-only firms: last {a.days} days of 'no target segment fit' rejects and "
           "'property sourcing' drops, from the crawl cache (no AI). A firm that is now a target type still has to "
           "pass area, PECR, still-alive, do-not-contact and the form checks when the checker looks at it again.", ""]
    out += [f"  {n:4}  {k}" for k, n in sorted(c.items())]
    out += ["", f"Now a target type (up to {a.examples}):"]
    for i, (f, j, kind) in enumerate(leads[: a.examples], 1):
        out.append(f"  {i:2}. {mask(f['name'], 50)}  {f['domain']}  ({kind}, source {f['source'] or '-'}, firm "
                   f"{f['id']}): {j.why if j and kind == 'segment reject' else 'manages homes'}; "
                   f"{', '.join((j.signals if j else [])[:5])}")
    if fin_out:
        out += ["", "Finance-only (verified, not contacted):"]
        out += [f"  - {mask(f['name'], 50)}  {f['domain']}: '{mask(s, 100)}'" for f, s in fin_out[:20]]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.checker.landlords",
                                 description="Read-only: past rejects the landlord-company rule makes target types, "
                                             "and finance-only firms (crawl cache, no AI).")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--days", type=int, default=SWEEP_DAYS)
    ap.add_argument("--examples", type=int, default=10)
    ap.add_argument("--db")
    ap.add_argument("--cache")
    a = ap.parse_args(argv)
    if not a.report:
        ap.error("give --report (this command never changes anything)")
    print(report(a))
    return 0


if __name__ == "__main__":
    sys.exit(main())
