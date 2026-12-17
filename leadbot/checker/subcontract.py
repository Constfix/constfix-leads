"""CONTRACTOR LEAD TYPE: repairs / maintenance / FM firms that SUBCONTRACT (LEAD3 16 Dec; research R1 card A1).

Ray approved the lead type on 16 Dec ('yes target' 17 Dec 14:26 UK: contact_rules.subcontract_lane on) and his
message wording (writer.SUBCONTRACT_DRAFT, exactly as written) on 17 Dec 14:28 UK. First messages only.

Today the checker drops every site it reads as a 'repair contractor that competes with us' (live: 47 in the last
7 days). Some of them give work out: maintenance / facilities companies with their own clients that take
subcontractors - the kind of firm that has sent Ray real jobs (Reactik, FISco, Damp and Mould Solutions: 'we need
subcontractors'). judge() tells those apart from one-man and consumer traders, from the pages the checker already
read (no extra fetch; their raw HTML comes from the crawl cache) and, when a company number is known, the Companies
House accounts type (one profile call the corporate check then reuses):
  for:     a subcontractor / supply-chain / 'work with us' page or link (registrations.discover.find_reg_links) or
           wording ('subcontractors wanted', 'join our supply chain', 'our network of trades'); own clients named
           (managing agents, housing associations, local authorities, PPM, reactive maintenance contracts, SLA,
           helpdesk ...); several trades (4+); CHAS / SafeContractor / Constructionline / SMAS / Acclaim / Achilles /
           ISO 9001 / 14001 / 45001; more than one office; case studies; accounts larger than micro.
  against: never - 'no job too small', 'sole trader', a one-man 'I am a plumber', Checkatrade / MyBuilder / Rated
           People / TrustATrader / Bark badges, one trade only; minus - micro-entity / dormant / no accounts, 'family
           run', a mobile as the only phone, free quotes for homeowners.
  lead:    score >= LEAD_SCORE and at least one anchor (subcontract page / wording, 2+ client signs, accounts larger
           than micro). Never a firm on the exclude / never-cold / competitor lists, never the big FM / main
           contractors (registrations only).

Switch: limits contact_rules.subcontract_lane (false). While it is off nothing changes anywhere: the competitor reject
stays and no firm gets segment 'subcontract_partner'. On: a firm that passes becomes segment 'subcontract_partner'
(firm_type FIRM_TYPE) and goes through every other check as usual (area, PECR, still alive, contact form).
Sending to the lane needs the switch AND outreach_mail.writer.SUBCONTRACT_WORDING_APPROVED with the text unchanged
(writer.SUBCONTRACT_APPROVED_SHA; approved by Ray 17 Dec 14:28 UK); first messages only (rotations / follow-ups need
Ray's OK); only a general contact form - never their subcontractor APPLICATION / supply-chain registration form
(checker, send gate and registrations lane). Every other rule is the normal one (PECR corporate only, area,
do-not-contact, caps, opt-out line, CAPTCHA never solved).
Read-only dry run (allowlisted): python -m leadbot.checker.subcontract --report [--days 7] [--ch-max 0..60]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from urllib.parse import urlparse

SEGMENT = "subcontract_partner"
FIRM_TYPE = "maintenance / FM contractor that subcontracts"
COMPETITOR_REASON = "repair contractor that competes with us"
LEAD_SCORE = 5

# Never in this lane, whatever their site says (MEMORY: the biggest competitors; Ray's client and job-giver). The
# exclude / never-cold lists (suppression) apply on top, here and again at the send gate.
NEVER = ("Xtra Maintenance", "Dayco", "Damp and Mould Solutions")
# Big FM companies and main contractors: their supply chains are paid pre-qualification - registrations only.
BIG_FM = re.compile(r"(?i)\b(?:mitie|ocs|cbre|jll|jones lang|cushman|wakefield|iss facility|sodexo|amey|equans|engie|"
                    r"mears|wates|ian williams|fortem|united living|osborne|rydon|mulalley|axis europe|kier|"
                    r"morgan sindall|bouygues|serco|compass group|churchill group|churchill services|g4s|"
                    r"homeserve|sedgwick|plentific|rightio)\b")

SUB_TEXT = re.compile(
    r"(?i)\b(?:sub-?contractors?\s+(?:wanted|required|needed|welcome|opportunities)|"
    r"become\s+(?:a|an|our)\s+(?:approved\s+)?sub-?contractor|"
    r"join\s+our\s+(?:supply\s+chain|sub-?contractor\s+(?:network|list|panel|team)|"
    r"network\s+of\s+(?:sub-?contractors|trades\w*|specialists))|"
    r"sub-?contractor\s+(?:application|registration|enquir\w*|form|pack)|"
    r"supply\s+chain\s+(?:partners?|application|registration)|trade\s+partners?\s+(?:wanted|application|programme)|"
    r"(?:our|a)\s+(?:trusted\s+|approved\s+|vetted\s+|national\s+)?network\s+of\s+"
    r"(?:sub-?contractors|trades(?:people|men)?|specialist\s+contractors)|"
    r"work\s+with\s+(?:a\s+)?(?:trusted\s+|approved\s+|vetted\s+)?(?:specialist\s+)?sub-?contractors)\b")
SUB_LINK = re.compile(r"(?i)sub-?contract|supply[\s_-]?chain|supplier|trade[\s_-]?partner|work[\s_-]?with[\s_-]?us|"
                      r"partner[\s_-]?with[\s_-]?us|\bpqq\b|pre-?qualif")
# SOURCES-ON2 17 Dec (live dry run after release 1849): a 'Supplier Code of Conduct' link counted as a subcontractor
# page (a law firm and an FM firm had one). A policy page about the firm's own suppliers is no invitation to work.
POLICY_LINK = re.compile(r"(?i)code[\s_-]?of[\s_-]?conduct|polic(?:y|ies)|\bterms\b|conditions|modern[\s_-]?slavery|"
                         r"statement|charter|privacy|cookies?|sustainab|anti-?bribery|ethic")
CLIENTS = [("our clients include", r"our clients include"), ("managing agents", r"managing agents"),
           ("housing associations", r"housing associations?"), ("local authorities", r"local authorit(?:y|ies)|councils"),
           ("commercial clients", r"commercial (?:clients|customers|property owners)"),
           ("FM contracts", r"facilities management contracts?"),
           ("planned maintenance", r"planned (?:preventative |preventive )?maintenance|\bppm\b"),
           ("reactive maintenance contracts", r"reactive maintenance (?:contracts?|services)"),
           ("frameworks", r"\bframeworks?\b"), ("SLA", r"\bsla\b|service level agreements?"),
           ("helpdesk", r"help-?desk"), ("nationwide", r"nationwide|across the uk"),
           ("block / estate managers", r"block managers|property managers|estate managers"),
           ("schools / healthcare / retail estates", r"schools?,|retail (?:estates|portfolios)|healthcare estates")]
TRADES = {"plumbing": r"plumb\w*", "electrical": r"electric(?:al|ians?)", "roofing": r"roof\w*",
          "carpentry": r"carpent\w*|joiner\w*", "decorating": r"decorat\w*|painting", "plastering": r"plaster\w*",
          "tiling": r"tiling|tilers?", "flooring": r"flooring", "HVAC": r"hvac|air[- ]conditioning|m&e|mechanical",
          "drainage": r"drain(?:age|s)\b", "glazing": r"glaz\w*|windows", "locks": r"locksmith\w*|locks\b",
          "damp": r"damp\b|mould", "fire doors": r"fire doors?|fire stopping|compartmentation",
          "cleaning": r"cleaning", "grounds": r"grounds maintenance|landscap\w*|gardening",
          "brickwork": r"brickwork|bricklay\w*|masonry|pointing", "heating": r"heating|boilers?|gas safe",
          "kitchens / bathrooms": r"kitchens?|bathrooms?", "groundworks": r"groundworks?",
          "general building": r"general building|building works|refurbishment"}
ACCRED = {"CHAS": r"\bchas\b", "SafeContractor": r"safe ?contractor", "Constructionline": r"constructionline",
          "SMAS": r"\bsmas\b", "Acclaim": r"\bacclaim\b", "Achilles": r"\bachilles\b",
          "ISO 9001": r"iso ?9001", "ISO 14001": r"iso ?14001", "ISO 45001": r"iso ?45001"}
OFFICES = re.compile(r"(?i)\b(?:head office|regional offices?|offices in|branches in|our offices|depots?)\b")
CASES = re.compile(r"(?i)\b(?:case stud(?:y|ies)|our projects|recent projects|project portfolio)\b")
VETO = [("'no job too small'", re.compile(r"(?i)\bno\s+job\s+(?:is\s+)?too\s+small\b")),
        ("sole trader", re.compile(r"(?i)\bsole\s+trader\b")),
        ("one-man trader ('I am a ...')", re.compile(
            r"(?i)\b(?:i\s+am|i'm)\s+an?\s+(?:local\s+|qualified\s+|experienced\s+|fully\s+insured\s+|reliable\s+)*"
            r"(?:plumber|electrician|builder|handyman|decorator|carpenter|joiner|roofer|tradesman|gas\s+engineer|"
            r"plasterer|tiler|locksmith)\b|\bmy\s+name\s+is\b")),
        ("consumer trade-directory badge", re.compile(
            r"(?i)checkatrade|my\s?builder|rated\s?people|trust\s?a\s?trader|bark\.com|which\?\s*trusted\s+trader|"
            r"myjobquote|householdquotes"))]
MINUS = [("family run", re.compile(r"(?i)\bfamily[\s-]+(?:run|owned)\b"), 1),
         ("free quotes for homeowners", re.compile(r"(?i)free\s+(?:no[\s-]obligation\s+)?quotes?\b.{0,80}\bhomeowners?\b|"
                                                   r"\bhomeowners?\b.{0,80}free\s+quotes?"), 1)]
BIG_ACCOUNTS = ("full", "small", "medium", "group", "audit exemption subsidiary", "audited abridged")
MICRO_ACCOUNTS = ("micro entity", "dormant", "no accounts filed", "null")
# A subcontractor application / supply-chain / jobs page is never the form we use (general contact form only).
APPLICATION = re.compile(r"(?i)sub-?contract|supplier|supply-?chain|trade-?partner|work-?with-?us|partner-?with-?us|"
                         r"join-?(?:us|our|the)|apply|application|register|registration|pqq|prequal|vendor|tender|"
                         r"onboard|careers?|vacanc|jobs?\b|recruit")


@dataclass
class Verdict:
    lead: bool
    score: int = 0
    why: str = ""
    signals: list[str] = field(default_factory=list)

    def as_ev(self) -> dict:
        return {"lead": self.lead, "score": self.score, "why": self.why, "signals": self.signals[:12]}


def lane_on(ctx) -> bool:
    """limits contact_rules.subcontract_lane (default false: the lane is OFF)."""
    try:
        return bool(ctx.limits.get("contact_rules", "subcontract_lane", default=False))
    except Exception:                    # noqa: BLE001 - no limits: off
        return False


def sending_allowed(ctx) -> bool:
    """The lane is on AND Ray's wording is approved, byte-for-byte (writer.subcontract_text_approved: Ray approved
    SUBCONTRACT_DRAFT as written on 17 Dec 14:28 UK; an edited text is not approved until he reads it again)."""
    from leadbot.outreach_mail.writer import subcontract_text_approved
    return lane_on(ctx) and subcontract_text_approved()


def application_form(url: str | None) -> bool:
    """A subcontractor application / supply-chain registration / jobs form (never filled)."""
    if not url:
        return False
    p = urlparse(url)
    return bool(APPLICATION.search(p.path + " " + p.query))


def accounts_kind(accounts: str | None) -> str | None:
    """'big' | 'micro' | None (in between, or unknown). CH API 'micro-entity' and bulk 'MICRO ENTITY' alike."""
    a = re.sub(r"[-_]+", " ", (accounts or "").strip().lower())
    if not a:
        return None
    if a in BIG_ACCOUNTS:
        return "big"
    if a in MICRO_ACCOUNTS:
        return "micro"
    return None


def never_name(db, name: str | None) -> str | None:
    """A firm this lane never contacts: exclude / never-cold lists, the named competitors, big FM / main contractors."""
    from .rules import matches_name, suppressed_name
    if not name:
        return None
    for n in NEVER:
        if matches_name(name, n):
            return f"never contacted ({n})"
    if BIG_FM.search(name):
        return "big FM / main contractor (registrations only)"
    hit = suppressed_name(db, name) if db is not None else None
    return f"suppressed name '{hit}'" if hit else None


def _reg_links(htmls) -> list[tuple[str, str]]:
    from leadbot.registrations.discover import find_reg_links
    out = []
    for url, html in htmls:
        try:
            out += [(u, t) for u, t in find_reg_links(html, url)
                    if (SUB_LINK.search(t) or SUB_LINK.search(urlparse(u).path))
                    and not POLICY_LINK.search(t + " " + urlparse(u).path)]
        except Exception:                # noqa: BLE001 - a page we can't parse just adds nothing
            continue
    return out


def judge(name: str, strong: str, text: str, htmls=(), accounts: str | None = None, phones=(),
          db=None) -> Verdict:
    """Does this 'competitor' give work out? htmls: [(url, raw html)] of pages already read (crawl cache)."""
    no = never_name(db, name)
    if no:
        return Verdict(False, 0, no)
    hay = f"{strong} {text}"
    for label, rx in VETO:
        m = rx.search(hay)
        if m:
            return Verdict(False, 0, f"consumer / one-man trader: {label}", [f"veto: '{m.group(0)[:60]}'"])
    low = hay.lower()
    trades = [t for t, rx in TRADES.items() if re.search(r"\b(?:" + rx + r")", low)]
    if len(trades) == 1:
        return Verdict(False, 0, f"one trade only ({trades[0]})", [f"trades: {trades[0]}"])
    score, sig, anchors = 0, [], 0
    links = _reg_links(htmls)
    m = SUB_TEXT.search(hay)
    if links or m:
        score += 3
        anchors += 1
        sig.append("subcontract page: " + (f"{links[0][1] or urlparse(links[0][0]).path}" if links
                                            else f"'{m.group(0)[:60]}'"))
    clients = [lab for lab, rx in CLIENTS if re.search(r"\b(?:" + rx + r")", low)]
    if clients:
        score += min(3, len(clients))
        sig.append("own clients: " + ", ".join(clients[:5]))
        if len(clients) >= 2:
            anchors += 1
    if len(trades) >= 4:
        score += 2
        sig.append(f"{len(trades)} trades")
    acc = [a for a, rx in ACCRED.items() if re.search(rx, low)]
    if acc:
        score += min(2, len(acc))
        sig.append("accredited: " + ", ".join(acc))
    if OFFICES.search(hay):
        score += 1
        sig.append("offices")
    if CASES.search(hay):
        score += 1
        sig.append("case studies / projects")
    kind = accounts_kind(accounts)
    if kind == "big":
        score += 2
        anchors += 1
        sig.append(f"accounts: {accounts}")
    elif kind == "micro":
        score -= 3
        sig.append(f"accounts: {accounts} (-3)")
    for label, rx, pts in MINUS:
        if rx.search(hay):
            score -= pts
            sig.append(f"{label} (-{pts})")
    if phones and all(str(p).startswith("447") for p in phones):
        score -= 1
        sig.append("mobile only (-1)")
    if score >= LEAD_SCORE and anchors:
        return Verdict(True, score, "gives work out (subcontracts)", sig)
    why = f"score {score} < {LEAD_SCORE}" if score < LEAD_SCORE else "no subcontract page, clients or accounts sign"
    return Verdict(False, score, why, sig)


# ---------------------------------------------------------------- inside the checker
def cached_htmls(fetcher, site, start: str | None = None) -> list[tuple[str, str]]:
    """Raw HTML of the pages the checker just read, from the crawl cache only (never a new request)."""
    out, seen = [], set()
    urls = ([start] if start else []) + [p.url for p in site.pages]
    path_of = getattr(fetcher, "_cache_path", None)
    if path_of is None:
        return out
    for u in urls:
        for v in dict.fromkeys([u, u.rstrip("/"), u.rstrip("/") + "/"]):
            if not v or v in seen:
                continue
            seen.add(v)
            try:
                cp = path_of(v)
                if cp.exists():
                    d = json.loads(cp.read_text())
                    out.append((d.get("final_url") or v, d.get("text") or ""))
                    break
            except Exception:            # noqa: BLE001
                continue
    return out


def accounts_of(ctx, firm, site, calls: bool = True) -> str | None:
    """The firm's last accounts type: our register table (A2's column) first, else one Companies House profile call
    (remembered for the corporate check) when its number is known - the firm's, or the only one on its site."""
    no = (firm["company_no"] if "company_no" in firm.keys() else None) or None
    if not no:
        nums = {n.upper().lstrip("0") for n, _q, _u in (site.company_numbers or [])}
        if len(nums) == 1:
            no = next(n for n, _q, _u in site.company_numbers)
    if not no:
        return None
    no = no.strip().upper()
    try:
        cols = {r["name"] for r in ctx.db.all("PRAGMA table_info(ch_bulk)")}
        if "accounts" in cols:
            row = ctx.db.one("SELECT accounts FROM ch_bulk WHERE company_no=?", (no.zfill(8) if no.isdigit() else no,))
            if row and row["accounts"]:
                return row["accounts"]
    except Exception:                    # noqa: BLE001 - no register table
        pass
    if not calls or not getattr(ctx.settings, "companies_house_key", None):
        return None
    from . import apis
    try:
        d = apis.ch_profile_raw(ctx, no.zfill(8) if no.isdigit() else no) or {}
    except apis.APIError:
        return None
    return ((d.get("accounts") or {}).get("last_accounts") or {}).get("type")


def at_check(ctx, firm, site, text: str) -> Verdict | None:
    """check._segment_rules_after, at the competitor reject: None while the lane is off (nothing changes)."""
    if not lane_on(ctx):
        return None
    htmls = cached_htmls(ctx.fetcher, site, firm["website"] if "website" in firm.keys() else None)
    return judge(firm["name"], site.strong, text, htmls, accounts_of(ctx, firm, site), list(site.phones), ctx.db)


def gate_block(ctx, firm, channel: str, kind: str) -> str | None:
    """send_gate for segment 'subcontract_partner' firms. -> why it may not be sent, or None."""
    if not sending_allowed(ctx):
        return "subcontract lane is off (switch off, or the wording is not the text Ray approved)"
    if kind != "first":
        return "subcontract lane: first message only"
    if channel == "form" and application_form(firm["form_url"]):
        return "subcontract lane: never a subcontractor application / supply-chain form"
    return never_name(ctx.db, firm["name"])


# ---------------------------------------------------------------- read-only dry run
def report(db, fetcher, ctx, days: int = 7, top: int = 40) -> list[str]:
    from leadbot.db import norm_domain
    from .site import crawl
    rows = db.all("SELECT * FROM firms WHERE status='rejected' AND reject_reason=? AND checked_at >= datetime('now', ?) "
                  "ORDER BY checked_at DESC, id DESC", (COMPETITOR_REASON, f"-{int(days)} days"))
    passed, failed, uncached = [], [], 0
    for f in rows:
        domain = f["domain"] or norm_domain(f["website"])
        site = crawl(fetcher, f["website"], domain, name=f["name"]) if domain else None
        if site is None or not site.pages:
            uncached += 1
            continue
        v = judge(f["name"], site.strong, site.scan, cached_htmls(fetcher, site, f["website"]),
                  accounts_of(ctx, f, site, calls=fetcher.ch_calls < fetcher.ch_max), list(site.phones), db)
        (passed if v.lead else failed).append((f, v))
    out = [f"Subcontract judge, dry run (read-only: crawl cache, no AI; lane "
           f"{'ON' if lane_on(ctx) else 'OFF'}): last {days} days' '{COMPETITOR_REASON}' rejects: {len(rows)}.",
           f"  would pass as '{SEGMENT}': {len(passed)}; stay rejected: {len(failed)}; "
           f"not in the crawl cache: {uncached}. Companies House accounts look-ups: {fetcher.ch_calls}.",
           "  (Passing is only the segment: area, PECR, still-alive and a general contact form still decide; "
           "sending also needs Ray's wording approved.)", "", "Would pass:"]
    for f, v in passed[:top]:
        out.append(f"  + {f['name'][:46]:46} {f['domain'] or '':32} score {v.score}: {'; '.join(v.signals)[:150]}")
    out += ["", "Stay rejected:"]
    for f, v in failed[:top]:
        out.append(f"  - {f['name'][:46]:46} {f['domain'] or '':32} {v.why[:60]}"
                   + (f" | {'; '.join(v.signals)[:90]}" if v.signals else ""))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.checker.subcontract",
                                 description="Read-only: which competitor rejects the subcontract judge would pass.")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--top", type=int, default=40)
    ap.add_argument("--ch-max", type=int, default=0, help="Companies House profile look-ups for the accounts type")
    a = ap.parse_args(argv)
    if not a.report:
        ap.error("give --report (this command never changes anything)")
    from types import SimpleNamespace
    from leadbot.tools.reject_sample import _setup
    db, fetcher, _ctx, _places, _segs = _setup(SimpleNamespace(db=None, cache=None, ch=a.ch_max > 0,
                                                              ch_max=max(0, min(a.ch_max, 60))))
    from leadbot.config import load_settings
    from leadbot.limits import Limits
    st = load_settings()
    key = getattr(st, "companies_house_key", None) if a.ch_max > 0 else None
    ctx = SimpleNamespace(db=db, fetcher=fetcher, settings=SimpleNamespace(companies_house_key=key),
                          limits=Limits(st.limits_path))
    for line in report(db, fetcher, ctx, max(1, min(a.days, 30)), max(1, min(a.top, 100))):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
