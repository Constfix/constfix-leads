"""Corporate (PECR) proof from the firm's own legal pages (agent 13, 15 Dec; docs/IDEAS_ROUND3.md #2).

When the usual pages (home, contact, about) don't show the firm is a company, check._check reads up to 3 of its
privacy / terms / complaints / legal / cookie pages (site.fetch_legal) and calls prove() on them.

Ray's rule does not change: a firm counts as corporate only when its OWN site names its Ltd / LLP / PLC, or gives a
company number, and Companies House shows exactly that company as active and corporate. Legal pages also name other
companies (deposit schemes, redress schemes, client money protection, payment and e-mail providers, the web
designer), so a company found on a legal page must also be tied to the firm, by one of:
  a) it is the company number the register / directory already gave for this firm;
  b) it is exactly the firm's name, or its name carries all of the firm's own distinctive words or its domain
     ('Acme Lettings' -> ACME PROPERTY SERVICES LTD);
  c) the page says so in one phrase: '<firm> is a trading name of <company>', '<firm> is operated by <company>',
     '<company> t/a <firm>' / '<company> trading as <firm>';
  d) the page speaks for itself in one phrase: 'this website is operated by <company>', 'the data controller is
     <company>', 'we are <company>', '<company> ("we", "us")'.
Anything else ('deposits are protected by The Dispute Service Ltd, company 04419809') proves nothing, and Companies
House is only asked about names / numbers that could pass this test.
"""
from __future__ import annotations

import re

from . import apis, corpname, rules
from .site import company_numbers

MAX_PROFILES = 4         # Companies House profile look-ups per firm (company numbers on the legal pages)
MAX_SEARCHES = 3         # Companies House name searches per firm
_LEGAL = r"(?:ltd|limited|llp|plc|co|company|uk|the|cic|inc)"
_SEP = r"\W+(?:" + _LEGAL + r"\W+)*"                       # between two words of a name: 'acme (the) lettings'
_SUFFIX = r"(?:\W+(?:ltd|limited|llp|plc|cic))?"
_ASIDE = r"(?:\s*\([^)]{0,80}\))?"                         # 'Acme Lettings (acmelettings.co.uk) is ...'
_REL_FIRM_FIRST = (_SUFFIX + _ASIDE + r"(?:\W+(?:web\s*)?site)?\W+(?:(?:is|are)\s+)?(?:(?:a|the)\s+)?"
                   r"(?:trading\s+(?:name|style|division)\s+of|(?:owned\s+and\s+)?operated\s+by|owned\s+by)\s+"
                   r"(?:the\s+)?")
_REL_COMPANY_FIRST = _SUFFIX + r"\W{0,3}\s*(?:\(\s*)?(?:t/a|trading\s+as)\s+(?:the\s+)?"
_SELF = (r"\b(?:(?:this|our)\s+(?:web\s*)?site\s+is\s+(?:owned|operated|run|managed|provided)(?:\s+and\s+(?:owned|"
         r"operated|run|managed))?\s+by|the\s+data\s+controller\s+(?:is|will\s+be)|data\s+controller\s*[:\-–]|"
         r"we\s+are)\s+(?:the\s+)?")
_DEFINES_US = _SUFFIX + r"\W*\(\s*(?:together\s+)?\"?(?:we|us|our)\b"
_SOLE = r"\W+(?:is|are)\s+(?:a\s+)?(?:sole\s+trader|(?:an?\s+)?(?:ordinary\s+)?partnership)\b"


def rescuable(reason: str) -> bool:
    """A corporate reject the legal pages might change: not proven, but not 'Companies House down' or 'no key'."""
    from .check import NOT_CORPORATE
    return reason.startswith(NOT_CORPORATE) and not reason.endswith("retry later") \
        and "no Companies House key" not in reason


def _short(name: str) -> str:
    from .check import short_firm
    return short_firm(name or "")


def _words_rx(name: str) -> str | None:
    words = rules.norm_name(name).split()
    return r"\b" + _SEP.join(re.escape(w) for w in words) + r"\b" if words else None


def _low(text: str) -> str:
    t = (text or "").lower().replace("&", " and ").replace("’", "").replace("'", "")
    t = t.replace("“", '"').replace("”", '"')
    return " ".join(t.split())


def _distinctive(firm_name: str) -> list[str]:
    return [w for w in rules.norm_name(_short(firm_name) or firm_name).split()
            if w not in rules.GENERIC_WORDS and len(w) >= 3]


def _firm_refs(firm_name: str, domains: set[str]) -> list[str]:
    """Regexes for how a page names the firm: its short name, its full name (not if only generic words), its domain."""
    out = []
    for n in dict.fromkeys([_short(firm_name), firm_name]):
        rx = _words_rx(n or "")
        if rx and not set(rules.norm_name(n).split()) <= rules.GENERIC_WORDS:
            out.append(rx)
    for d in sorted(d for d in domains if d):
        out.append(r"\b" + re.escape(d.lower()) + r"\b")
        stem = d.split(".")[0].lower()
        if len(stem) >= 4:
            out.append(r"\b" + re.escape(stem) + r"\b")
    return out


def _by_name(firm, site, ch_name: str, ch_no: str | None) -> str | None:
    """Tests a) and b): the company is the firm's by number or by name alone."""
    own_no = (firm["company_no"] or "").strip().upper().lstrip("0")
    if own_no and ch_no and own_no == str(ch_no).strip().upper().lstrip("0"):
        return "the firm's own company number"
    cn = rules.norm_name(ch_name)
    if not cn:
        return None
    if cn in {rules.norm_name(firm["name"]), rules.norm_name(_short(firm["name"]))}:
        return "the firm's own name"
    dist = _distinctive(firm["name"])
    if dist and all(w in cn.split() for w in dist):
        return "the firm's name is in the company name"
    flat = cn.replace(" ", "")
    for d in site.domains:
        stem = (d or "").split(".")[0].replace("-", "").lower()
        if len(stem) >= 6 and (stem == flat or stem in flat):
            return "the firm's domain is in the company name"
    return None


def tie(firm, site, ch_name: str, ch_no: str | None, unit: str) -> str | None:
    """How the company is tied to THIS firm on its own legal page (tests a-d in the module doc), or None."""
    how = _by_name(firm, site, ch_name, ch_no)
    if how:
        return how
    crx = _words_rx(ch_name)
    if not crx:
        return None
    low = _low(unit)
    for frx in _firm_refs(firm["name"], site.domains):
        if re.search(frx + _REL_FIRM_FIRST + crx, low) or re.search(crx + _REL_COMPANY_FIRST + frx, low):
            return "the page says it is the firm's company (trading name / operated by)"
    if re.search(_SELF + crx, low) or re.search(crx + _DEFINES_US, low):
        return "the page says it is its own company (operated by / data controller / 'we')"
    return None


def _may_tie(firm, site, unit: str) -> bool:
    """Worth asking Companies House about a number in this piece: it names the firm or speaks for itself."""
    low = _low(unit)
    own_no = (firm["company_no"] or "").strip().lstrip("0")
    return bool((own_no and own_no in re.sub(r"\D", "", unit)) or re.search(_SELF, low)
                or any(re.search(frx, low) for frx in _firm_refs(firm["name"], site.domains)))


def _units(pages) -> list[tuple[str, str]]:
    """(url, text) pieces to read: each block, and each block with the next one (a footer line is often split)."""
    out: list[tuple[str, str]] = []
    for p in pages:
        bl = p.blocks or [p.text]
        for i, b in enumerate(bl):
            out.append((p.url, b))
            if i + 1 < len(bl):
                out.append((p.url, b + " " + bl[i + 1]))
    return out


def prove(ctx, firm, site, pages) -> dict | None:
    """The corporate result (same shape as check._corporate) from the legal pages, or None. Raises check.Reject for
    'retry later' (Companies House down) and for a sole trader / partnership the page says the firm is."""
    from .check import NOT_CORPORATE, Reject
    if not pages or not getattr(ctx.settings, "companies_house_key", None):
        return None
    units = _units(pages)
    refs = _firm_refs(firm["name"], site.domains)
    if any(re.search(frx + _SOLE, _low(u)) for frx in refs for _url, u in units):
        raise Reject("sole trader / ordinary partnership (PECR)")

    def result(rec, url, unit, how, strong):
        return {"company_no": rec["number"], "company_type": rec["type"], "company_status": "active", "strong": strong,
                "evidence": {"legal_page": url, "quote": " ".join(unit.split())[:300],
                             "companies_house": rec["name"], "match": how}, "ch_name": rec["name"]}

    # 1) a company number in a piece that names the firm (or speaks for itself), confirmed active and tied
    seen: set[str] = set()
    for url, unit in units:
        if not _may_tie(firm, site, unit):
            continue
        for no, _quote in company_numbers(unit):
            if no in seen or len(seen) >= MAX_PROFILES:
                continue
            seen.add(no)
            try:
                rec = apis.ch_profile(ctx, no)
            except apis.APIError as e:
                raise Reject(f"{NOT_CORPORATE}: {e}, retry later")
            if not apis.is_corporate_record(rec):
                continue
            rec = {**rec, "number": rec["number"] or no}
            how = tie(firm, site, rec["name"], rec["number"], unit)
            if how:
                return result(rec, url, unit, how + "; company number on the page", True)
    # 2) a company name with Ltd / LLP / PLC: the firm's own name, or a legal line ('trading name of ...'), searched
    #    only if the page ties that name to the firm; exactly one active corporate record with that exact name
    short = _short(firm["name"])
    cands: list[tuple[str, str, str]] = []
    for url, unit in units:
        flat = " ".join(unit.split())
        found = ([short] if short and corpname._named_on_site(short, flat) else []) + \
            [n for n, _before in corpname.legal_names(flat)]
        for n in found:
            if tie(firm, site, n, None, flat):
                cands.append((n, url, flat))
    searched: dict[str, list] = {}
    for name, url, unit in cands:
        key = rules.norm_name(name)
        if not key:
            continue
        if key not in searched:
            if len(searched) >= MAX_SEARCHES:
                continue
            try:
                searched[key] = [r for r in apis.ch_search(ctx, name)
                                 if apis.is_corporate_record(r) and rules.norm_name(r["name"]) == key]
            except apis.APIError as e:
                raise Reject(f"{NOT_CORPORATE}: {e}, retry later")
        recs = searched[key]
        if len(recs) == 1:
            how = tie(firm, site, recs[0]["name"], recs[0]["number"], unit)
            if how:
                return result(recs[0], url, unit, how + "; name with Ltd / LLP / PLC on the page", False)
    return None
