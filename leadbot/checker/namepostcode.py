"""PECR corporate proof 'name+domain+postcode' (ENH1, 16 Dec; approved 03:08 by the coordinator for Ray: STRICT).

Many good firms show no company number and no 'Name Ltd' on their pages, so the usual checks can't prove they are a
company (407 'not confirmed corporate (PECR)' rejects in 2 days, 185 of them on Ray's own past form firms). This is
one more way to prove it, tried only after every other corporate check (and the legal pages) found nothing. ALL
THREE must hold, and exactly one company may pass:
  1. name - the website's own name is EXACTLY the name of an ACTIVE corporate Companies House company: its domain
     label ('archmarkabodes.co.uk') or its headline / legal name (og:site_name, a part of the <title>, the first h1,
     schema.org name / legalName, a 'Name Ltd' legal line). Only Ltd / Limited / LLP / PLC / CIC, a leading 'The',
     '&' = 'and' (which a domain may leave out), punctuation and case are ignored. A name made only of trade words
     ('Property Management') never counts;
  2. postcode - a postcode on the site (its pages or legal pages) is that company's registered office postcode, or
     the service address of one of its CURRENT officers at Companies House. A virtual office / formation-agent
     postcode (virtual_offices.py + tunable checker.virtual_office_postcodes) never counts;
  3. nothing on the site names another legal entity or a sole trader / partnership: no other 'X Ltd / LLP / PLC'
     (deposit schemes, property portals, redress schemes, banks, web designers and the like excepted), no company
     number that isn't this company, no schema.org legalName that isn't it, no 'trading name of' / 't/a' /
     'trading as' / 'operated by' / 'owned by' unless it is this company's own name on the legal side of it, no 'sole trader' /
     'partnership' / 'self-employed' wording, and a company number the finder already had for the firm must be
     this one.
Anything unsure stays rejected. Evidence (event 'verified' -> corporate_evidence): {'proof': 'name+domain+postcode',
'companies_house': <name>, 'company_no': <no>, 'name': how the name matched, 'postcode', 'postcode_is', ...}.

The one-off re-run of the 7 days of 'not confirmed corporate' rejects before this release is sweep(): it runs this
proof first (a dry run) and puts back to the checker ONLY the firms it passes, each firm once, in batches
(job 'pecr_name_sweep', every 2 h). Read-only report (crawl cache only, read-only Companies House look-ups):
    python -m leadbot.checker.namepostcode --report [--days 7] [--n 500] [--ch-max 1500] [--examples 10]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass, field

from ..virtual_offices import is_virtual_office, norm_pc
from . import apis, corpname, fixflags, rules
from .site import POSTCODE_RE, company_numbers, fetch_more, loose_postcodes

PROOF = "name+domain+postcode"
FLAG = "name_domain_postcode"
MORE_FLAG = "ndp_more_page"     # ENH1 2nd step: one more page of the firm's own site when only the postcode is missing
FORM_WORDS = {"ltd", "limited", "llp", "plc", "cic"}
MAX_SEARCHES = 3            # Companies House name searches per firm
MAX_OFFICER_CALLS = 2       # officer-list look-ups per firm (only when the registered office isn't on the site)
MIN_LABEL = 4               # a domain label shorter than this ('abc.co.uk') proves nothing
PLAIN_WORDS = rules.GENERIC_WORDS | {
    "the", "and", "uk", "co", "company", "real", "west", "east", "north", "south", "central", "my", "in", "a", "for",
    "service", "facilities", "asset", "assets", "surveyors", "surveying", "chartered", "investments", "investment",
    "holdings", "lets", "let", "rentals", "rental", "sales", "rent", "flats", "apartments", "maintenance", "repairs",
    "welcome", "official", "website", "site", "page", "contact", "us", "about", "local", "your", "best", "agents"}

# 3. what may not be on the site
SOLE = re.compile(r"(?i)\bsole[\s-]+(?:trader|proprietor(?:ship)?)\b|"
                  r"\b(?:i\s+am|i'm|we\s+are|we're)\s+(?:a\s+)?self[\s-]+employed\b|"
                  r"\b(?:is|are)\s+an?\s+(?:ordinary\s+|general\s+|unincorporated\s+)?partnership\b|"
                  r"\bunincorporated\s+(?:business|firm|partnership)\b")
# 'X is a trading name of Y' / 'a subsidiary of Y' (Y after) and 'Y t/a X' / 'Y trading as X' (Y before): another
# legal entity unless Y is this company
REL_OF = re.compile(r"(?i)\btrading\s+(?:name|style|division|brand)s?\s+of\b|\b(?:division|brand|subsidiary)\s+of\b")
REL_AS = re.compile(r"(?i)\btrading\s+as\b|(?<![\w/])t/a\b")
# 'owned by' / 'operated by': only when it isn't about a deposit scheme, the firm's clients or its team
OWNED = re.compile(r"(?i)\b(?:owned\s+and\s+)?operated\s+by\b|\bowned\s+by\b")
OWNED_OK_AFTER = re.compile(
    r"(?i)^\W*(?:(?:our|the|its|their|your|a|an)\s+)?(?:landlords?|clients?|investors?|you|tenants?|leaseholders?|"
    r"residents?|freeholders?|owners?|members?|customers?|team|staff|people|experienced|qualified|local|private|"
    r"individual|independent|famil(?:y|ies)|professionals?|partners?|councils?|housing\s+associations?|us)\b")
LTD_NAME = re.compile(corpname.NAME + r"\s*,?\s+" + corpname.SUFFIX + r"(?![\w])")
THIRD = re.compile(
    r"(?i)dispute service|computershare|hamilton fraser|mydeposits|deposit|tenancy|ombudsman|redress|propertymark|"
    r"safe ?agent|client money|\bcmp\b|\bukala\b|\bnals\b|\barla\b|\bnaea\b|\brics\b|rightmove|zoopla|onthemarket|"
    r"on the market|primelocation|fixflo|goodlord|reapit|jupix|vebra|\balto\b|expert agent|street group|homelet|"
    r"let alliance|rent4sure|openrent|experian|equifax|trustpilot|google|microsoft|apple|amazon|facebook|\bmeta\b|"
    r"linkedin|twitter|cloudflare|mailchimp|hubspot|stripe|paypal|zurich|aviva|hiscox|\baxa\b|allianz|barclays|"
    r"hsbc|natwest|santander|nationwide|information commissioner|financial conduct|trading standards|creative|"
    r"studio|marketing|\bseo\b|photograph|software|systems|technolog|association\s+of|scheme|institute|federation|"
    r"guild|chamber\s+of|\bcouncil\b")
SCHEMES = re.compile(r"(?i)deposit|scheme|ombudsman|redress|client money|insur|protect")
MADE_BY = re.compile(r"(?i)(?:web\s*site|site|designed|design|developed|built|powered|hosted|created|made|"
                     r"maintained|seo|marketing|photography|photos?|branding)\s+(?:and\s+\w+\s+)?by\s*[:\-–]?\s*$")
WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9'’]*|&")
HEAD_SPLIT = re.compile(r"\s+[|–—·•:\-]\s+|\s*[|–—·•]\s*")


def _get(firm, key):
    try:
        return firm[key]
    except (KeyError, IndexError, TypeError):
        return getattr(firm, key, None)


# ---------------------------------------------------------------- 1. names
def tokens(name: str | None) -> list[str]:
    """'The Smith & Jones Lettings Ltd.' -> ['smith', 'and', 'jones', 'lettings']: lower case, '&' = 'and',
    punctuation out, legal-form words (Ltd / Limited / LLP / PLC / CIC) out, a leading 'The' out. Nothing else."""
    n = (name or "").lower().replace("&", " and ").replace("'", "").replace("’", "")
    toks = [t for t in re.sub(r"[^a-z0-9]+", " ", n).split() if t not in FORM_WORDS]
    return toks[1:] if toks[:1] == ["the"] else toks


def keys(name: str | None) -> set[str]:
    """Spaced comparison keys: the name, and the name with 'and' left out ('&' is ignored)."""
    t = tokens(name)
    return {" ".join(t), " ".join(x for x in t if x != "and")} - {""}


def flats(name: str | None) -> set[str]:
    """Domain comparison keys (no spaces): 'Smith & Jones Ltd' -> {'smithandjones', 'smithjones'}."""
    t = tokens(name)
    return {"".join(t), "".join(x for x in t if x != "and")} - {""}


def plain(name: str | None) -> bool:
    """Only trade words ('Property Management Ltd', 'London Lettings'): never a name that tells firms apart."""
    t = tokens(name)
    distinct = [x for x in t if x not in PLAIN_WORDS and len(x) >= 3]
    return not distinct or len("".join(t)) < MIN_LABEL


def labels(domain: str | None, domains=()) -> list[str]:
    """The firm's domain labels: 'www.archmark-abodes.co.uk' -> 'archmarkabodes' (the firm's domain and the one its
    home page landed on)."""
    out: list[str] = []
    for d in [domain or "", *sorted(domains or ())]:
        d = d.lower().strip().removeprefix("www.")
        lab = re.sub(r"[-_]", "", d.split(".")[0]) if "." in d else ""
        if len(lab) >= MIN_LABEL and lab.isalnum() and lab not in out:
            out.append(lab)
    return out


def headline_names(site) -> list[str]:
    """The site's own names as written: og:site_name, title parts, first h1s, schema.org names / legalName, and a
    'Name Ltd' given in a legal line ('(c) 2025 Acme Lettings Ltd')."""
    out: list[str] = []
    raw = list(getattr(site, "heads", None) or []) + list(getattr(site, "ld_legal", None) or [])
    raw += [n for n, before in corpname.legal_names(site.scan) if before]
    for h in raw:
        for part in HEAD_SPLIT.split(h or ""):
            part = re.sub(r"(?i)^(?:welcome\s+to|home\s*page|home)\b\s*[-:]?\s*", "", " ".join(part.split()))
            part = part.strip(" ,.-")
            if part and 1 <= len(tokens(part)) <= 8 and not plain(part) and part not in out:
                out.append(part)
    return out


def spaced(label: str, texts) -> str | None:
    """The words on the site that make up the domain label ('archmarkabodes' -> 'Archmark Abodes'): the best query
    for the Companies House search, which works on words."""
    for text in texts:
        words = WORD.findall((text or "")[:30000])
        low = [re.sub(r"[^a-z0-9]", "", w.lower()) if w != "&" else "and" for w in words]
        for i, w in enumerate(low):
            if not w or not (label.startswith(w) or w == "the"):
                continue
            for j in range(i, min(i + 8, len(words))):
                phrase = " ".join(words[i:j + 1])
                if label in flats(phrase):
                    return phrase
                if len("".join(low[i:j + 1])) > len(label) + 12:
                    break
    return None


def name_match(ch_name: str, labs: list[str], heads: list[str]) -> str | None:
    """How the company's name is exactly the website's own name, or None."""
    if plain(ch_name):
        return None
    fl = flats(ch_name)
    for lab in labs:
        if lab in fl:
            return f"domain label '{lab}'"
    ks = keys(ch_name)
    for h in heads:
        if keys(h) & ks:
            return f"site name '{h}'"
    return None


def queries(firm, site, labs: list[str], heads: list[str], most: int = MAX_SEARCHES) -> list[str]:
    """What to search Companies House for, best first: the domain label as words, site names that share a word with
    the domain, the finder's name, the other site names."""
    texts = list(getattr(site, "heads", None) or []) + [_get(firm, "name") or ""] + list(site.ld_legal or []) + [site.scan]
    qs: list[str] = [spaced(lab, texts) or lab for lab in labs]
    related = [h for h in heads if any(len(t) >= 3 and any(t in lab for lab in labs) for t in tokens(h))]
    qs += related + [_get(firm, "name") or ""] + [h for h in heads if h not in related]
    out, seen = [], set()
    for q in qs:
        k = " ".join(tokens(q))
        if k and k not in seen and not plain(q):
            seen.add(k)
            out.append(q)
    return out[:most]


# ---------------------------------------------------------------- 2. postcodes
def site_postcodes(site, pages=()) -> dict[str, str]:
    """Postcodes on the firm's pages and legal pages -> {'SE8 4RL': url}: the usual reading, then the wider one
    (lower case / odd spacing, schema.org PostalAddress, map embeds, data-*address attributes)."""
    out = {norm_pc(pc): url for pc, url in (site.postcodes or {}).items()}
    for pc, url in (getattr(site, "pc_more", None) or {}).items():
        out.setdefault(norm_pc(pc), url)
    for p in pages or ():
        for m in POSTCODE_RE.finditer(p.scan or p.text or ""):
            out.setdefault(norm_pc(f"{m.group(1)} {m.group(2)}"), p.url)
        for pc in loose_postcodes(p.scan or p.text or ""):
            out.setdefault(norm_pc(pc), p.url)
    return out


# ---------------------------------------------------------------- 3. other entities on the site
def _texts(site, pages=()) -> list[tuple[str, str]]:
    return [(p.url, p.scan or p.text or "") for p in list(site.pages) + list(pages or ())]


def _same(name: str, mine: set[str]) -> bool:
    """A name written on the site is this company: the name, or its last words ('Contact Acme Lettings')."""
    t = tokens(name)
    for i in range(len(t)):
        if keys(" ".join(t[i:])) & mine:
            return True
    return False


def _names_near(window: str, mine: set[str]) -> bool:
    """This company's name is written in `window` (whole words; '&' / 'and' either way)."""
    t = tokens(window)
    flat, flat_noand = f" {' '.join(t)} ", f" {' '.join(x for x in t if x != 'and')} "
    return any(f" {k} " in flat or f" {k} " in flat_noand for k in mine)


def pre_conflict(site, pages=()) -> str | None:
    """What rules a firm out whichever company matches: sole trader / partnership wording, or a company number on
    its pages (this proof only runs when no number there is an active company)."""
    for _url, t in _texts(site, pages):
        m = SOLE.search(t)
        if m:
            return f"the site says '{' '.join(m.group(0).split())}'"
    if site.company_numbers:
        return f"company number {site.company_numbers[0][0]} on the site is not an active company"
    return None


def conflict(firm, site, pages, rec: dict) -> str | None:
    """Anything on the site that names a legal entity other than `rec`, or None."""
    for _url, t in _texts(site, pages):
        m = SOLE.search(t)
        if m:
            return f"the site says '{' '.join(m.group(0).split())}'"
    mine = keys(rec["name"])
    no = str(rec.get("number") or "").upper().lstrip("0")
    own = (_get(firm, "company_no") or "").strip().upper().lstrip("0")
    if own and own != no:
        return f"the finder had company {_get(firm, 'company_no')} for this firm, not {rec.get('number')}"
    for n in getattr(site, "ld_legal", None) or []:
        if not _same(n, mine):
            return f"the site's schema.org legal name is '{n}'"
    for url, t in _texts(site, pages):
        for num, _q in company_numbers(t):
            if num.upper().lstrip("0") != no:
                return f"company number {num} on {url}"
        for m in REL_OF.finditer(t):            # the legal entity is named AFTER 'trading name of' ...
            if not _names_near(t[m.end(): m.end() + 90], mine):
                return f"'{' '.join(m.group(0).split())}' on {url}"
        for m in REL_AS.finditer(t):            # ... and BEFORE 't/a' / 'trading as'
            if not _names_near(t[max(0, m.start() - 90): m.start()], mine):
                return f"'{' '.join(m.group(0).split())}' on {url}"
        for m in OWNED.finditer(t):
            after = t[m.end(): m.end() + 90]
            if OWNED_OK_AFTER.search(after) or THIRD.search(after) or SCHEMES.search(t[max(0, m.start() - 90): m.end()]):
                continue
            if not _names_near(after, mine):
                return f"'{' '.join(m.group(0).split())}' on {url}"
        for m in LTD_NAME.finditer(t):
            name = m.group(1)
            if _same(name, mine) or not tokens(name):
                continue
            last = " ".join(name.split()[-4:])
            if THIRD.search(last) or corpname.THIRD_PARTY.search(last) or MADE_BY.search(t[max(0, m.start() - 60): m.start()]):
                continue
            return f"'{' '.join(m.group(0).split())}' on {url}"
    return None


# ---------------------------------------------------------------- the proof
@dataclass
class Verdict:
    ok: bool
    why: str                       # how it passed, or where it stopped (the report groups these)
    rec: dict | None = None
    evidence: dict = field(default_factory=dict)
    calls: int = 0
    named: bool = False            # an active company has exactly the website's name
    pc_before: bool = False        # a usable postcode on the pages already read (before the one more page)
    more: dict | None = None       # the one more page: {'url', 'postcodes'} when it was tried


def enabled() -> bool:
    return bool(fixflags.ON.get(FLAG, True))


def _virtual(ctx) -> list:
    return corpname._extra_virtual(ctx)


def more_page_on(ctx) -> bool:
    return bool(fixflags.ON.get(MORE_FLAG, True))


def decide(ctx, firm, site, pages=(), pace=None, more_fetcher=None) -> Verdict:
    """The three tests. Raises apis.APIError when Companies House can't be asked (the caller says 'retry later').
    When the name test passes and the ONLY thing missing is a usable postcode on the pages read, ONE more page of
    the firm's own site is read (site.fetch_more: a 'find us' / contact / about link from the home page, polite
    fetcher) and the same tests run again; that page counts for the 'nothing naming another entity' test too."""
    if not enabled():
        return Verdict(False, "switched off")
    if not getattr(ctx.settings, "companies_house_key", None):
        return Verdict(False, "no Companies House key")
    if site is None or not site.pages:
        return Verdict(False, "no pages")
    pages = list(pages or ())
    pcs = site_postcodes(site, pages)
    virtual = _virtual(ctx)
    real = {pc: url for pc, url in pcs.items() if not is_virtual_office(pc, virtual)}
    pc_before = bool(real)
    why = pre_conflict(site, pages)
    if why:
        return Verdict(False, f"another entity / sole trader: {why}", pc_before=pc_before)
    labs = labels(_get(firm, "domain"), site.domains)
    heads = headline_names(site)
    if not labs and not heads:
        return Verdict(False, "no website name to match", pc_before=pc_before)
    calls = 0

    def ask(fn, *a):
        nonlocal calls
        if pace:
            pace()
        calls += 1
        return fn(ctx, *a)

    named: dict[str, tuple[dict, str]] = {}
    for q in queries(firm, site, labs, heads, _max_searches(ctx)):
        for r in ask(apis.ch_search, q):
            if not r.get("number") or r["number"] in named or not apis.is_corporate_record(r):
                continue
            how = name_match(r["name"], labs, heads)
            if how:
                named[r["number"]] = (r, how)
    if not named:
        return Verdict(False, "no active company with exactly the website's name", calls=calls, pc_before=pc_before)
    more = None
    if not real and more_page_on(ctx):      # the only thing missing: a postcode -> ONE more page of its own site
        fetcher = more_fetcher or getattr(ctx, "fetcher", None)
        page, more_pcs, tried = fetch_more(fetcher, site) if fetcher is not None else (None, [], None)
        if tried:
            more = {"url": tried, "read": page is not None, "postcodes": more_pcs[:5]}
        if page is not None:
            pages.append(page)
            for pc in more_pcs:
                pcs.setdefault(norm_pc(pc), page.url)
            real = {pc: url for pc, url in pcs.items() if not is_virtual_office(pc, virtual)}
    if not real:
        return Verdict(False, ("no postcode on the site" if not pcs else "only a virtual-office postcode on the site")
                       + (" (one more page read)" if more and more.get("read") else
                          " (one more page could not be read)" if more else " (no other page to read)"),
                       rec=next(iter(named.values()))[0], calls=calls, named=True, more=more)
    passing: dict[str, tuple] = {}
    officer_calls = 0
    vo_only = False
    for no, (r, how) in named.items():
        pc = norm_pc(r.get("postcode"))
        if not pc:
            prof = ask(apis.ch_profile, no)
            pc = norm_pc((prof or {}).get("postcode"))
        if pc and pc in real:
            passing[no] = (r, how, "registered office", pc, real[pc])
            continue
        vo_only = vo_only or (pc in pcs)
        if officer_calls < MAX_OFFICER_CALLS:
            officer_calls += 1
            for opc in sorted(ask(apis.ch_officer_postcodes, no)):
                o = norm_pc(opc)
                if o in real:
                    passing[no] = (r, how, "a current officer's address at Companies House", o, real[o])
                    break
    if not passing:
        r0 = next(iter(named.values()))[0]
        return Verdict(False, "name matches, but its registered office is a virtual office" if vo_only else
                       "name matches, but no postcode on the site is its registered office / officer address",
                       rec=r0, calls=calls, named=True, pc_before=pc_before, more=more)
    if len(passing) > 1:
        return Verdict(False, "several companies pass", calls=calls, named=True, pc_before=pc_before, more=more)
    r, how, pc_is, pc, url = next(iter(passing.values()))
    why = conflict(firm, site, pages, r)
    if why:
        return Verdict(False, f"another entity / sole trader: {why}", rec=r, calls=calls, named=True,
                       pc_before=pc_before, more=more)
    ev = {"proof": PROOF, "match": PROOF, "companies_house": r["name"], "company_no": r["number"], "name": how,
          "postcode": pc, "postcode_is": pc_is, "postcode_url": url}
    if more:
        ev["more_page"] = more["url"]
    return Verdict(True, PROOF, rec=r, evidence=ev, calls=calls, named=True, pc_before=pc_before, more=more)


def _max_searches(ctx) -> int:
    try:
        return max(1, min(5, int((ctx.tunables.get("checker", "ndp_max_searches", default=MAX_SEARCHES)
                                  if getattr(ctx, "tunables", None) else MAX_SEARCHES) or MAX_SEARCHES)))
    except Exception:          # noqa: BLE001
        return MAX_SEARCHES


def prove(ctx, firm, site, pages=(), ev: dict | None = None) -> dict | None:
    """check._corporate-shaped result, or None. Companies House down -> check.Reject('... retry later').
    `ev` (the check's event data) gets where the proof stopped ('ndp') and the one more page read ('ndp_more')."""
    from .check import NOT_CORPORATE, Reject
    try:
        v = decide(ctx, firm, site, pages)
    except apis.APIError as e:
        raise Reject(f"{NOT_CORPORATE}: {e}, retry later")
    if ev is not None:
        ev["ndp"] = v.why[:120]
        if v.more:
            ev["ndp_more"] = v.more
    if not v.ok:
        return None
    r = v.rec
    return {"company_no": r["number"], "company_type": r["type"], "company_status": "active", "strong": False,
            "evidence": v.evidence, "ch_name": r["name"]}


# ---------------------------------------------------------------- one-off re-run of the 7 days before the release
# Version 2 (16 Dec, 2nd step: one more page + the wider postcode reading) looks again at every firm version 1 left
# rejected. The window is the 7 days before version 1's first run (or this one's, if version 1 never ran) up to
# this version's first run; later rejects were checked by code that already has the proof.
SWEEP_VERSION = "2"
SWEEP_DAYS = 7
SWEEP_PER_RUN = 60          # firms per 2-hourly run: <= ~360 Companies House calls (paced 0.5 s), <= 60 extra pages
CH_PACE = 0.5


def _done_prefix(version: str = SWEEP_VERSION) -> str:
    return "ndp:" if version == "1" else f"ndp{version}:"


def sweep_candidates(ctx, start: str | None = None, days: int = SWEEP_DAYS, limit: int | None = None,
                     skip_done: bool = True, anchor: str | None = None) -> list:
    """PECR rejects the proof might change: reason 'not confirmed corporate (PECR)...' (not 'retry later' /
    'no key'), checked from `days` before `anchor` (default `start`; None = now) up to `start`, each firm once per
    sweep version (kv ndp<version>:<id>)."""
    from . import legal
    from .check import NOT_CORPORATE
    db = ctx.db
    q = ("SELECT * FROM firms WHERE status='rejected' AND reject_reason LIKE ? AND checked_at >= datetime(COALESCE(?, "
         "'now'), ?) AND checked_at <= COALESCE(?, datetime('now')) ORDER BY checked_at DESC, id DESC")
    rows = db.all(q, (NOT_CORPORATE + "%", anchor or start, f"-{int(days)} days", start))
    pre = _done_prefix()
    done = {r["key"] for r in db.all("SELECT key FROM kv WHERE key LIKE ?", (pre + "%",))} if skip_done else set()
    out = [r for r in rows if legal.rescuable(r["reject_reason"] or "") and f"{pre}{r['id']}" not in done]
    return out[:limit] if limit is not None else out


def sweep(ctx, apply: bool = True, limit: int = SWEEP_PER_RUN) -> dict | None:
    """One batch: run the proof on past PECR rejects (the dry run); with apply, the ones it passes go back to the
    checker ('found'), which checks them again in full. Each firm's result is kept in kv ndp<version>:<id> as JSON
    {r: pass|no, why, more: the one more page read, pc: a postcode on the pages read before it} for measuring.
    None when this version's sweep is finished."""
    if not enabled():
        return None
    db = ctx.db
    done_key, start_key = f"ndp_sweep_done:{SWEEP_VERSION}", f"ndp_sweep_start:{SWEEP_VERSION}"
    if apply and db.kv_get(done_key):
        return None
    start = db.kv_get(start_key)
    if apply and not start:
        start = db.scalar("SELECT datetime('now')")
        db.kv_set(start_key, start)
    anchor = db.kv_get("ndp_sweep_start:1") or start
    from .site import crawl, fetch_legal
    rows = sweep_candidates(ctx, start, limit=limit, anchor=anchor)
    out = {"looked": 0, "passed": 0, "requeued": 0, "calls": 0, "more_pages": 0, "stops": Counter(), "sample": []}
    for f in rows:
        out["looked"] += 1
        try:
            site = crawl(ctx.fetcher, f["website"], f["domain"] or "", name=f["name"])
            pages, _tried = fetch_legal(ctx.fetcher, site, 3) if site.pages else ([], [])
            v = decide(ctx, f, site, pages, pace=lambda: time.sleep(CH_PACE))
        except apis.APIError:
            out["looked"] -= 1
            break                                    # Companies House down: try again next run (not marked done)
        except Exception as e:                       # noqa: BLE001 - one odd site never stops the batch
            v = Verdict(False, f"error ({type(e).__name__})")
        out["calls"] += v.calls
        out["more_pages"] += bool(v.more)
        if apply:
            db.kv_set(f"{_done_prefix()}{f['id']}", json.dumps(
                {"r": "pass" if v.ok else "no", "why": v.why[:100], "more": (v.more or {}).get("url"),
                 "pc": v.pc_before, "named": v.named}))
        if not v.ok:
            out["stops"][v.why.split(":")[0]] += 1
            continue
        out["passed"] += 1
        if len(out["sample"]) < 10:
            out["sample"].append(f"{f['name']} ({f['domain']}) -> {v.rec['name']} {v.rec['number']}, "
                                 f"{v.evidence['postcode']} = {v.evidence['postcode_is']}")
        if apply:
            cur = db.execute("UPDATE firms SET status='found', updated_at=datetime('now') WHERE id=? AND "
                             "status='rejected' AND reject_reason=?", (f["id"], f["reject_reason"]))
            if cur.rowcount:
                out["requeued"] += 1
                db.log_event("ndp_requeued", f["id"], "checker", v.evidence)
    if apply and len(rows) < limit and out["looked"] == len(rows):
        db.kv_set(done_key, db.scalar("SELECT datetime('now')"))
    out["stops"] = dict(out["stops"].most_common(8))
    if apply and out["looked"]:
        db.log_event("ndp_sweep", source="checker", data={k: v for k, v in out.items() if k != "sample"})
    return out


# ---------------------------------------------------------------- read-only report (diagnostics)
class _CacheThenPolite:
    """--fetch-extra: the crawl cache first; a page that isn't cached is fetched politely (robots.txt, 3 s per host,
    the bot's user agent) into a throw-away cache - the bot's own cache and database are never written."""

    def __init__(self, cache, most: int = 200):
        import tempfile
        from pathlib import Path
        from ..http import PoliteFetcher
        self.cache, self.most, self.fetched = cache, most, 0
        self.polite = PoliteFetcher(Path(tempfile.mkdtemp(prefix="ndp-report-")), per_host_delay=3.0)

    def get(self, url, use_cache=True):
        page = self.cache.get(url)
        if page.ok or self.fetched >= self.most:
            return page
        self.fetched += 1
        return self.polite.get(url)


def report(a) -> str:
    """Replays the proof on recent PECR rejects from the crawl cache (no web requests unless --fetch-extra: then at
    most one more page per firm, politely; read-only Companies House look-ups, at most --ch-max; the database is
    opened read-only and nothing is written)."""
    from ..tools.reject_sample import _setup, build_site, mask
    from ..virtual_offices import is_virtual_office as _vo
    from .check import usable_form
    from .site import fetch_legal
    a.ch = True
    db, fetcher, ctx, _places, _segs = _setup(a)
    more_fetcher = _CacheThenPolite(fetcher) if getattr(a, "fetch_extra", False) else fetcher
    rows = sweep_candidates(ctx, None, days=a.days, skip_done=False)[: a.n]
    stops, passed, form_ready, cached = Counter(), [], 0, 0
    nopc = Counter()          # firms with no postcode in the usual reading of the pages read (the old rule's view)
    for f in rows:
        if fetcher.ch_calls >= a.ch_max:
            stops["not looked at (Companies House look-up cap reached)"] += 1
            continue
        try:
            site = build_site(fetcher, f)
            if site is None or not site.pages:
                stops["no pages in the crawl cache"] += 1
                continue
            old_pc = any(not _vo(pc) for pc in site.postcodes)
            if getattr(a, "no_postcode_only", False) and old_pc:
                continue
            cached += 1
            pages, _tried = fetch_legal(fetcher, site, 3)
            v = decide(ctx, f, site, pages, more_fetcher=more_fetcher)
        except apis.APIError:
            stops["Companies House look-up failed / cap reached"] += 1
            continue
        except Exception as e:                       # noqa: BLE001
            stops[f"could not replay ({type(e).__name__})"] += 1
            continue
        if not old_pc:
            nopc["firms"] += 1
            nopc["a postcode with the wider reading (pages already read)"] += v.pc_before
            nopc["company with exactly the website's name"] += v.named
            nopc["one more page tried"] += bool(v.more)
            nopc["one more page read"] += bool(v.more and v.more.get("read"))
            nopc["a postcode on the one more page"] += bool(v.more and v.more.get("postcodes"))
            nopc["PASS"] += v.ok
        if not v.ok:
            stops[re.sub(r"'[^']*'|\b[A-Z0-9]{8}\b|https?://\S+", "…", v.why)[:90]] += 1
            continue
        ready = bool(site.form_url and usable_form({**(site.form_flags or {}), "inspected": False}))
        form_ready += ready
        passed.append((f, v, ready))
    out = [f"{len(rows)} 'not confirmed corporate (PECR)' rejects in the last {a.days} days (newest checks), {cached} "
           f"looked at with pages in the crawl cache" + (" (only those with no postcode in the usual reading)"
                                                       if getattr(a, "no_postcode_only", False) else "")
           + f". Companies House look-ups: {fetcher.ch_calls}."
           + (f" Pages fetched politely (--fetch-extra): {more_fetcher.fetched}." if more_fetcher is not fetcher else
              " One more page: crawl cache only (add --fetch-extra to read it)."),
           f"PASS the 'name+domain+postcode' proof: {len(passed)}  (of those, a usable no-CAPTCHA form on the pages "
           f"read: {form_ready})"]
    if nopc["firms"]:
        out += ["", f"Firms with NO postcode in the usual reading: {nopc['firms']}"]
        out += [f"  {nopc[k]:4}  {k}" for k in ("a postcode with the wider reading (pages already read)",
                                                 "company with exactly the website's name", "one more page tried",
                                                 "one more page read",
                                                 "a postcode on the one more page", "PASS")]
    out += ["", "Where the others stop:"]
    out += [f"  {n:4}  {why}" for why, n in stops.most_common()]
    out += ["", f"Examples (up to {a.examples}) for a sanity check:"]
    by_src = Counter(_get(f, "source") or "-" for f, _v, _r in passed)
    for i, (f, v, ready) in enumerate(passed[: a.examples], 1):
        e = v.evidence
        out.append(f"  {i:2}. {mask(f['name'], 60)}  {f['domain']}  (source {f['source'] or '-'}, firm {f['id']})")
        out.append(f"      Companies House: {e['companies_house']} {e['company_no']} ({v.rec.get('type')}, active)")
        out.append(f"      name: {e['name']}; postcode {e['postcode']} = {e['postcode_is']}, on {e['postcode_url']}"
                   + ("; form ready" if ready else ""))
    if passed:
        out += ["", "Passed by finder source: " + ", ".join(f"{s} {n}" for s, n in by_src.most_common())]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.checker.namepostcode",
                                 description="Read-only: how many past PECR rejects the 'name+domain+postcode' proof "
                                             "passes, with examples (crawl cache; read-only Companies House look-ups).")
    ap.add_argument("--report", action="store_true", help="replay the proof on recent PECR rejects (read-only)")
    ap.add_argument("--days", type=int, default=SWEEP_DAYS, help="rejects checked in the last N days (default 7)")
    ap.add_argument("--n", type=int, default=500, help="at most this many rejects (newest first)")
    ap.add_argument("--ch-max", type=int, default=1500, help="at most this many Companies House look-ups")
    ap.add_argument("--examples", type=int, default=10, help="examples to print")
    ap.add_argument("--no-postcode-only", action="store_true",
                    help="only firms whose pages show no postcode in the usual reading")
    ap.add_argument("--fetch-extra", action="store_true",
                    help="read the one more page politely when it isn't cached (max 200; nothing stored)")
    ap.add_argument("--db", help="database path (default: the bot's)")
    ap.add_argument("--cache", help="crawl cache directory (default: the bot's)")
    a = ap.parse_args(argv)
    if not a.report:
        ap.error("give --report (this command never changes anything)")
    print(report(a))
    return 0


if __name__ == "__main__":
    sys.exit(main())
