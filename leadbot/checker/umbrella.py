"""Umbrella and membership bodies, directories and redress schemes are not leads (ENH1, 16 Dec; the open half of
IMP6's BACKLOG item; coordinator-approved).

They don't order repairs: trade associations and professional bodies (ARMA, Propertymark, RICS, NRLA, The Property
Institute, the Fire Industry Association ...), charities' umbrella associations (The Almshouse Association: live,
verified 15 Dec as 'almshouse'), directories and listing sites (GoodHub, Checkatrade ...), ombudsman / redress schemes
(TPO, PRS, the Housing Ombudsman) and advice services (LEASE). A firm whose website IS one of those sites (a member
charity's profile page on almshouses.org or goodhub.com) can't be reached there either: its form goes to the umbrella.

Each firm is judged on its own signals:
  - its website is a known umbrella body / directory / redress scheme (by domain) -> not a lead;
  - its name or headline says association / federation / institute / society / chamber / guild / alliance /
    ombudsman / redress / council / forum / network / directory, AND its pages speak of members (become a member,
    membership fees, our members, find a member, trade association, professional body ...), AND nothing on them says
    it runs homes or property itself -> not a lead;
  - a member body that also runs its own homes stays a lead: housing associations / societies / trusts / co-ops,
    almshouse charities, residents' / tenants' associations, and any site that speaks of its own almshouses,
    residents, tenants or homes, repair reporting, vacancies or the blocks / property it manages.
A Fixflo user keeps its pass (it manages property), as with the firm-type drops.

Checker: reject 'UMBRELLA' (checker/check.py, after the firm-type and finance-only drops). Switch:
fixflags.ON['umbrella'] (off = no reject, no sweep).
Once: verified firms nobody has contacted are judged once each (job umbrella_sweep, kv umb1:<id>) and a clear one is
taken out (status 'rejected' + UMBRELLA, a 'rejected' event from 'umbrella_sweep' with what the firm was). Nothing is
deleted. Reversible: python -m leadbot.checker.umbrella --undo --apply (firms the sweep took out that are still
rejected for this reason go back to 'verified'). BUG1's re-judge (checker/rejudge.py) applies the same rule as
'umbrella'. Read-only report: python -m leadbot.checker.umbrella --report [--days 9] [--n 1500] [--examples 15].
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter

from . import fixflags

UMBRELLA = "not a firm that orders repairs (membership / umbrella body, directory or redress scheme)"
SWEEP_VERSION = "1"
SWEEP_PER_RUN = 80
SOURCE = "umbrella_sweep"

KNOWN = {
    "almshouses.org", "arma.org.uk", "tpos.co.uk", "theprs.co.uk", "housing-ombudsman.org.uk", "propertymark.co.uk",
    "rics.org", "nrla.org.uk", "lease-advice.org", "fpra.org.uk", "cih.org", "housing.org.uk",
    "thepropertyinstitute.org.uk", "tpi.org.uk", "fia.uk.com", "legionellacontrol.org.uk", "wmsoc.org.uk",
    "safeagent.co.uk", "ukala.org.uk", "arla.co.uk", "naea.co.uk", "leaseholdknowledge.com", "goodhub.com",
    "thefpa.co.uk", "bafe.org.uk", "asfp.org.uk", "fmb.org.uk", "chas.co.uk", "constructionline.co.uk",
    "safecontractor.com", "yell.com", "checkatrade.com", "trustatrader.com", "ratedpeople.com", "mybuilder.com",
    "nationalhousing.org.uk", "londoncouncils.gov.uk", "lawsociety.org.uk", "charitycommission.gov.uk",
    "rla.org.uk", "nla.org.uk", "propertyombudsman.co.uk", "ombudsman-services.org", "leaseholdadvice.org",
    "mutualhomeexchange.co.uk",
}
NAME_RX = re.compile(r"(?i)\b(?:association|federation|institute|institution|society|chamber|guild|alliance|"
                     r"confederation|ombudsman|redress|council|forum|network|directory|trade body)\b")
# names of member bodies that run homes themselves
HOME_PROVIDER_NAME = re.compile(r"(?i)\bhousing (?:association|society|trust|co-?op\w*)\b|\balms-?houses?\b(?!\s+"
                                r"association)|\b(?:residents?|tenants?|leaseholders?)'?s?\s+association\b|"
                                r"\bhomes? trust\b|\bbuilding society\b|\btenant management\b")
MEMBER_RX = re.compile(r"(?i)\bbecome a member\b|\bmembership (?:benefits|fees?|categories|application|scheme|"
                       r"options|types|enquiries)\b|\bour members\b|\bmember (?:firms|companies|organisations|"
                       r"organizations|charities|directory|benefits|login|area|services)\b|\bfind a member\b|"
                       r"\bjoin (?:the|our) (?:association|federation|institute|society|network|alliance)\b|"
                       r"\btrade (?:association|body)\b|\bprofessional body\b|\brepresent(?:s|ing)? (?:over |more "
                       r"than |some )?\d[\d,]* (?:members|member)\b|\bmembers'? (?:area|directory|login)\b|"
                       r"\blist your (?:business|company|firm|charity)\b|\bclaim your (?:listing|profile)\b|"
                       r"\badd your (?:business|listing|charity)\b")
KEEP_RX = re.compile(r"(?i)\bour (?:almshouses|residents|tenants|homes|flats|properties|estates?|schemes|blocks|"
                     r"developments|landlords)\b|\bapply for (?:an? )?(?:almshouse|home|flat|tenancy|place)\b|"
                     r"\breport (?:a|your) repair\b|\brepairs? (?:request|reporting)\b|\bwe (?:own|manage|provide|run|"
                     r"look after) (?:over |more than |some |around )?(?:\d[\d,]* )?(?:homes|almshouses|flats|"
                     r"properties|blocks|developments|buildings|estates|sheltered)\b|\bcurrent vacancies\b|"
                     r"\b(?:block|property|estate|residential) management services?\b|\bour (?:lettings?|block "
                     r"management|property management) (?:service|team)\b|\bfully managed\b|\brent collection\b|"
                     r"\btenant find\b|\bproperties to (?:let|rent)\b|\b(?:book a|free|instant) (?:rental )?"
                     r"valuation\b")


def enabled() -> bool:
    return bool(fixflags.ON.get("umbrella", True))


def known_site(domains) -> str | None:
    for d in domains or ():
        d = (d or "").lower().removeprefix("www.")
        hit = next((k for k in KNOWN if d == k or d.endswith("." + k)), None)
        if hit:
            return hit
    return None


def judge(name: str | None, strong: str | None, text: str | None, domains=()) -> tuple[bool, str | None]:
    """(True, why) for a membership / umbrella body, directory or redress scheme that doesn't run homes itself."""
    hit = known_site(domains)
    if hit:
        return True, f"its site is {hit} (a membership / umbrella body, directory or redress scheme)"
    name, strong, text = name or "", strong or "", (text or "")[:80000]
    m = NAME_RX.search(name)
    where = name if m else strong[:160]             # the home-provider test reads where the umbrella word was
    m = m or NAME_RX.search(where)
    if not m or HOME_PROVIDER_NAME.search(where):
        return False, None
    mem = MEMBER_RX.search(text) or MEMBER_RX.search(strong)
    if not mem or KEEP_RX.search(text) or KEEP_RX.search(strong):
        return False, None
    return True, (f"'{m.group(0)}' and its pages speak of members ('{' '.join(mem.group(0).split())}'), "
                  "nothing about homes or property of its own")


def near_miss(name: str | None, strong: str | None, text: str | None) -> str | None:
    """For the report: why a firm with an umbrella-sounding name stays (None when the name doesn't sound like one)."""
    name, strong, text = name or "", strong or "", (text or "")[:80000]
    where = name if NAME_RX.search(name) else strong[:160]
    if not NAME_RX.search(where):
        return None
    h = HOME_PROVIDER_NAME.search(where)
    if h:
        return f"runs homes by its name ('{h.group(0)}')"
    k = KEEP_RX.search(text) or KEEP_RX.search(strong)
    if k:
        return f"runs homes / property ('{' '.join(k.group(0).split())}')"
    return "no members talk on its pages"


def _on_fixflo(db, firm) -> bool:
    try:
        from .rejudge import _on_fixflo as f
        return f(db, firm)
    except Exception:                 # noqa: BLE001
        return False


def firm_verdict(ctx, firm, site) -> tuple[bool, str | None]:
    from ..db import norm_domain
    if _on_fixflo(ctx.db, firm):
        return False, None
    domains = set(getattr(site, "domains", None) or ()) | {firm["domain"] or norm_domain(firm["website"]) or ""}
    if not site.pages and not known_site(domains):
        return False, None
    return judge(firm["name"], site.strong, site.scan, domains)


# ---------------------------------------------------------------- once: verified firms nobody has contacted
def candidates(ctx, skip_done: bool = True) -> list:
    from .activity import _NOT_ENGAGED
    rows = ctx.db.all(f"SELECT f.* FROM firms f WHERE f.status='verified' AND {_NOT_ENGAGED} ORDER BY f.id")
    if skip_done:
        done = {r["key"] for r in ctx.db.all("SELECT key FROM kv WHERE key LIKE 'umb1:%'")}
        rows = [r for r in rows if f"umb1:{r['id']}" not in done]
    return rows


def sweep(ctx, apply: bool = True, limit: int = SWEEP_PER_RUN) -> dict | None:
    """One batch of the once-per-firm re-check. None when switched off or finished."""
    if not enabled():
        return None
    db = ctx.db
    done_key = f"umbrella_sweep_done:{SWEEP_VERSION}"
    if apply and db.kv_get(done_key):
        return None
    rows = candidates(ctx)[:limit]
    if apply and not rows:
        db.kv_set(done_key, db.scalar("SELECT datetime('now')"))
        return None
    from .activity import _NOT_ENGAGED
    from .site import crawl
    out = {"looked": 0, "out": 0, "sample": []}
    for f in rows:
        out["looked"] += 1
        try:
            site = crawl(ctx.fetcher, f["website"], f["domain"] or "", name=f["name"])
            hit, why = firm_verdict(ctx, f, site)
        except Exception:                 # noqa: BLE001 - one odd site never stops the batch
            hit, why = False, None
        if apply:
            db.kv_set(f"umb1:{f['id']}", "out" if hit else "kept")
        if not hit:
            continue
        if len(out["sample"]) < 10:
            out["sample"].append(f"{f['name']} ({f['domain']}): {why}")
        if apply:
            cur = db.execute("UPDATE firms SET status='rejected', reject_reason=?, updated_at=datetime('now') WHERE "
                             f"id=? AND status='verified' AND id IN (SELECT f.id FROM firms f WHERE f.id=? AND "
                             f"{_NOT_ENGAGED})", (UMBRELLA, f["id"], f["id"]))
            if cur.rowcount:
                out["out"] += 1
                db.log_event("rejected", f["id"], SOURCE, {"reason": UMBRELLA, "why": why, "version": SWEEP_VERSION,
                                                          "was": {k: f[k] for k in ("status", "segment", "firm_type",
                                                                                    "score", "channel")}})
    if apply and out["looked"]:
        db.log_event("umbrella_sweep", source="checker", data={k: v for k, v in out.items() if k != "sample"})
    return out


def undo(ctx, apply: bool = False) -> dict:
    """Firms the sweep took out that are still rejected for this reason go back to 'verified' (dry run unless apply)."""
    db = ctx.db
    out = {"found": 0, "restored": 0, "firms": []}
    for ev in db.all("SELECT firm_id, data FROM events WHERE type='rejected' AND source=? ORDER BY id", (SOURCE,)):
        f = db.one("SELECT id, name, status, reject_reason FROM firms WHERE id=?", (ev["firm_id"],))
        if not f or f["status"] != "rejected" or f["reject_reason"] != UMBRELLA:
            continue
        out["found"] += 1
        out["firms"].append(f"{f['id']} {f['name']}")
        if apply:
            cur = db.execute("UPDATE firms SET status='verified', reject_reason=NULL, updated_at=datetime('now') "
                             "WHERE id=? AND status='rejected' AND reject_reason=?", (f["id"], UMBRELLA))
            if cur.rowcount:
                out["restored"] += 1
                db.log_event("umbrella_undo", f["id"], "checker", {"reason": UMBRELLA})
    return out


# ---------------------------------------------------------------- read-only report (diagnostics)
def report(a) -> str:
    """Verified-not-contacted firms and the last N days' rejects judged by the rule from the crawl cache (no AI, no
    Companies House, database read-only)."""
    from ..tools.reject_sample import _setup, build_site, mask
    a.ch, a.ch_max = False, 0
    db, fetcher, ctx, _places, _segs = _setup(a)
    c = Counter()
    drops, kept, rej_hits = [], [], []

    def look(f, kind):
        site = build_site(fetcher, f)
        if site is None or not site.pages:
            from types import SimpleNamespace
            if not known_site({f["domain"] or ""}):
                c[f"{kind}: no pages in the crawl cache"] += 1
                return None, None, None
            site = SimpleNamespace(pages=[], strong="", scan="", domains={f["domain"]})
        hit, why = firm_verdict(ctx, f, site)
        return site, hit, why

    for f in candidates(ctx, skip_done=False):
        c["verified, not contacted: looked at"] += 1
        try:
            site, hit, why = look(f, "verified, not contacted")
        except Exception as e:            # noqa: BLE001
            c[f"verified, not contacted: could not replay ({type(e).__name__})"] += 1
            continue
        if site is None:
            continue
        if hit:
            c["verified, not contacted: WOULD BE TAKEN OUT"] += 1
            drops.append((f, why))
        else:
            nm = near_miss(f["name"], site.strong, site.scan)
            if nm:
                c["verified, not contacted: umbrella-sounding name, stays"] += 1
                kept.append((f, nm))
    c["contacted already (not touched): umbrella by site"] = sum(
        1 for f in db.all("SELECT domain FROM firms WHERE status='contacted'")
        if known_site({f["domain"] or ""}))
    rows = db.all("SELECT * FROM firms WHERE status='rejected' AND checked_at >= datetime('now', ?) "
                  "ORDER BY checked_at DESC LIMIT ?", (f"-{int(a.days)} days", int(a.n)))
    for f in rows:
        c[f"rejects, last {a.days} days: looked at"] += 1
        try:
            site, hit, why = look(f, f"rejects, last {a.days} days")
        except Exception as e:            # noqa: BLE001
            c[f"rejects, last {a.days} days: could not replay ({type(e).__name__})"] += 1
            continue
        if hit:
            c[f"rejects, last {a.days} days: umbrella too (already out for another reason)"] += 1
            rej_hits.append((f, why))
    out = [f"Umbrella / membership bodies, directories, redress schemes: verified firms nobody has contacted and the "
           f"{a.n} latest rejects of the last {a.days} days, judged from the crawl cache (no AI). Nothing comes back: "
           "this rule only takes firms out.", ""]
    out += [f"  {n:4}  {k}" for k, n in sorted(c.items())]
    out += ["", "Would be taken out (verified, not contacted):"]
    out += [f"  - {mask(f['name'], 50)}  {f['domain']}  [{f['segment']}/{f['firm_type']}, source {f['source'] or '-'}, "
            f"firm {f['id']}]: {why}" for f, why in drops[: a.examples * 2]] or ["  none"]
    out += ["", f"Umbrella-sounding names that stay (up to {a.examples}):"]
    out += [f"  - {mask(f['name'], 50)}  {f['domain']}  [{f['firm_type']}]: {why}" for f, why in kept[: a.examples]] \
        or ["  none"]
    out += ["", f"Rejects that are umbrella bodies too (up to {a.examples}):"]
    out += [f"  - {mask(f['name'], 45)}  {f['domain']}  (was: {mask(f['reject_reason'], 60)}): {why}"
            for f, why in rej_hits[: a.examples]] or ["  none"]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.checker.umbrella",
                                 description="Umbrella / membership bodies: read-only report, or undo the sweep.")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--undo", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--days", type=int, default=9)
    ap.add_argument("--n", type=int, default=1500)
    ap.add_argument("--examples", type=int, default=15)
    ap.add_argument("--db")
    ap.add_argument("--cache")
    a = ap.parse_args(argv)
    if a.undo:
        from ..context import build_context
        print(json.dumps(undo(build_context(), a.apply)))
        return 0
    if not a.report:
        ap.error("give --report (read-only) or --undo [--apply]")
    print(report(a))
    return 0


if __name__ == "__main__":
    sys.exit(main())
