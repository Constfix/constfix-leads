"""Free website lookup for a named firm (e.g. from Companies House), no paid search.

1. relevance(): cheap name check BEFORE any network work. Skips landlord SPVs (... PROPERTIES / INVESTMENTS /
   HOLDINGS LTD), residents' and RTM companies, numbered-address management companies and other trades
   (cleaning, plumbing, security, care, recruitment ...). Scores what is left (agent words score higher).
2. candidates(): likely domains, most likely first (.co.uk full name, .co.uk without generic words, .com ...).
3. All candidates (and www.) are resolved in DNS in parallel; at most 3 that resolve are fetched, best first,
   with short timeouts, robots.txt respected, parked/for-sale pages ignored.
4. A site is accepted only if its own homepage names this firm: company number, or the full name as words
   (the domain itself doesn't count), or postcode + distinctive name words. The checker still does the strict
   corporate check afterwards.
Each company is time-boxed (DEADLINE_S); many companies run at once (guess_many) on different hosts.
"""
from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from urllib.parse import urlparse

import dns.exception
import dns.resolver
import httpx

from ..virtual_offices import is_virtual_office
from .store import homepage, name_tokens, registrable, site_blocked

# London and the towns within about an hour, as postcode areas (Ray / agent 6).
OUR_AREAS = {"E", "EC", "N", "NW", "SE", "SW", "W", "WC", "BR", "CR", "DA", "EN", "HA", "IG", "KT", "RM", "SM",
             "TW", "UB", "WD", "AL", "CM", "SS", "ME", "TN", "GU", "RH", "SL", "HP", "LU", "SG", "RG"}
UK_POSTCODE = re.compile(r"\b([A-Z]{1,2})[0-9][A-Z0-9]? ?[0-9][ABD-HJLNP-UW-Z]{2}\b")
_UK_POSTCODE_I = re.compile(UK_POSTCODE.pattern, re.I)      # proof_of's text is lower case
DEADLINE_S = 8.0           # whole lookup for one company
DNS_LIFETIME_S = 2.0
FETCH_TIMEOUT_S = 4.0
MAX_FETCHES = 3
MAX_ALT_FETCHES = 2         # extra fetches for domains made from a previous company name
ALT_CANDIDATES = 4          # domains tried per previous name
MAX_BYTES = 400_000
TLDS = (".co.uk", ".com", ".london", ".uk", ".org.uk")
LEGAL = re.compile(r"(?i)\b(limited|ltd|llp|plc|cic|l\.?l\.?p)\b\.?")

GENERIC = {"property", "properties", "management", "managing", "estates", "estate", "lettings", "letting",
           "services", "residential", "london", "block", "agents", "agent", "homes", "solutions", "uk", "and",
           "group", "company", "holdings", "the", "of", "co"}

# ---------------------------------------------------------------- relevance (no network)
# Trades that are never buyers (or are our competitors), even under a finder SIC code.
HARD_TRADE = re.compile(
    r"(?i)\b(clean(?:ing|ers?)?|janitorial|catering|caterers|security|guarding|guards?|recruit\w*|staffing|"
    r"personnel|care (?:home|services|agency)|homecare|home care|nursing|plumb\w*|heating|gas|roof\w*|"
    r"decorat\w*|paint\w*|glaz\w*|scaffold\w*|landscap\w*|garden(?:ing|ers)|tree surgeons?|removals?|waste|"
    r"skip hire|pest|handyman|refurb\w*|renovat\w*|builders?|building contractors?|building services|"
    r"construction|contracts|contractors?|contracting|\w*build(?:ers?|ing)?(?! management| consultan| survey)|"
    r"joinery|carpentry|plastering|flooring|kitchens?|bathrooms?|windows|doors|locksmiths?|"
    r"software|digital|media|marketing|travel|logistics|transport|haulage|cars?|motors?|foods?|restaurants?|"
    r"cafe|hair|beauty|fitness|dental|pharmacy|printing|prints?|dog|pets?|walking|tutoring|education|"
    r"industria|trading|import|export|textiles?|fashion|clothing|jewell\w*|energy|solar|power|"
    r"tech|technology|technologies|telecom\w*|networks?|it(?=\s*$| (?:services|solutions|support|consult))|"
    r"computers?|games?|music|film|events?|"
    r"wellness|therapy|clinic|medical|vets?|farm\w*|agri\w*|investment|investments|wealth|"
    r"accountan\w*|bookkeep\w*|tax|legal|law|solicitors?|insurance brokers?)\b")
# Other trades that are fine when a finder/event SIC's own words are in the name (e.g. 'electrical testing',
# 'drainage CCTV survey', 'fire engineering').
SOFT_TRADE = re.compile(r"(?i)\b(electric\w*|drainage|installations?|engineering|maintenance|repairs?|interiors|"
                        r"design|architects?)\b")
# Landlord / investment vehicles and one-building companies: no website, not a managing agent.
SPV_ALWAYS = re.compile(
    r"(?i)^\d|\bno\.? ?\d|\(\d|\b(holdings?|nominees?|freeholds?|rtm|residents?|right to manage|tenants?|"
    r"leaseholders?|spv|\(management\)|management company|maintenance company|commonhold)\b")
SPV_UNLESS_AGENT = re.compile(
    r"(?i)\b(investors?|invest|developments?|developers?|capital|ventures?|assets?|portfolio|"
    r"finance|funding|equity|trust(?:ees)?|land|horizon|enterprises?)\b")
# A building/street name in front of 'management': a residents' management company.
STREET_WORDS = (r"court|house|lodge|gardens|mews|place|road|street|avenue|close|crescent|terrace|square|wharf|"
                r"quay|mansions|apartments|flats|villas|heights|towers?|buildings|grove|walk|row|hall|manor|yard|"
                r"rise|green|parade|works|studios|point|reach|view|cottages")
BUILDING = re.compile(r"(?i)\b(" + STREET_WORDS + r")\b.*\b(management|managing|maintenance|residents|freehold|rtm)\b")
# LEAD3 16 Dec (live ch_names 68320, diag lead3-chnames-1): 'CARLTON GROVE SURVEYING AND PROPERTY MANAGEMENT LTD',
# 'NORTH ROAD PROPERTY MANAGEMENT LTD' were skipped as residents' companies because a street word comes before
# 'management'. Residents' companies call themselves 'X Court Management (Company)', '(Management)', 'Freehold',
# 'Residents', 'RTM' - never 'property management', 'surveyors' or 'lettings'. Under guess.MGMT_CODES (68320, and a
# block company's care-of agent) a name whose words AFTER its last street word say what an agent does is looked up;
# the residents' / numbered / '(...)' forms stay skipped (SPV_ALWAYS runs first; a phrase inside brackets is ignored).
_STREET_WORD = re.compile(r"(?i)\b(" + STREET_WORDS + r")\b")
AGENT_AFTER_STREET = re.compile(
    r"(?i)\b(property management|block management|surveying|surveyors?|lettings?|letting agents?|estate agents?|"
    r"managing agents?)\b")


def street_agent(name: str) -> bool:
    """'NORTH ROAD PROPERTY MANAGEMENT' -> True; 'CABLE STREET MANAGEMENT', 'ELM COURT (PROPERTY MANAGEMENT)' -> False."""
    n = re.sub(r"\([^)]*\)", " ", name or "")
    last = None
    for last in _STREET_WORD.finditer(n):
        pass
    return bool(last and AGENT_AFTER_STREET.search(n[last.end():]))


AGENT_WORDS = re.compile(
    r"(?i)\b(block management|property management|building management|estate management|managing agents?|"
    r"estate agents?|letting agents?|lettings?|lets|estates|property services|leasehold|residential management|"
    r"surveyors|chartered surveyors|& co|and co|partners|realty|housing)\b")
# 'Consulting' is only a buyer when it is about property, building safety or surveying.
CONSULTING = re.compile(r"(?i)\b(consult\w*|advisory|advisers?|advisors?)\b")
CONSULTING_OK = re.compile(r"(?i)\b(property|estates?|block|leasehold|survey\w*|fire|safety|risk|compliance|"
                           r"building|asbestos|damp|housing|lettings?|management)\b")
# Per SIC code: the name must say it (docs/LEAD_STRATEGY.md section 4, agent 6).
# LEAD3 16 Dec (Companies House yield: 98% of companies fail the name rule; 68310 = estate / letting agencies, 93% of
# its names skipped, diag lead3-chnames-1/2): an estate agency's name that says what it is - 'X Estates', 'X Estate
# Agents', 'X Real Estate', 'X Property Services', 'X & Co', 'X Partners', 'X Homes' - is looked up too. Measured
# on the same name classes under 68320 (ch_bulk, 16 Dec): website found for 7-16% of them (the average lookup today:
# 1.4%) and 28-48% of the firms found pass the full checker. Plain names and bare 'X Properties' stay skipped.
AGENCY_68310 = (r"|estates?\b|estate agen|real estate|property (?:services|agen|consultan)|properties agen|homes\b|"
                r"partners\b|co\b(?<=& co)|co\b(?<=&co)|co\b(?<=and co)")
REQUIRE_NAME = {
    "68310": r"letting|lettings|lets\b|property management|block|estate management|residential|managing" + AGENCY_68310,
    "55900": r"serviced|apartment|aparthotel|student|co-?living|living\b",
    "68209": r"serviced|apartment|co-?living|hmo|student|lettings|living\b",
}
# Finders and insurance/loss: their own include/exclude rules (docs/DIRECTORY_CONFIGS.md B2, agent 6). They run
# instead of the trade lists, so 'fire engineering', 'drainage survey', 'electrical testing' are not rejected.
FINDER_CODES = {"74909", "70229", "71122", "71129", "71200", "74901", "74902"}
LOSS_CODES = {"66210", "66220", "66290"}
FINDER_WORDS = re.compile(
    r"(?i)\b(fire (?:risk|safety|engineer\w*|consult\w*)|fire door (?:inspect\w*|survey\w*)|"
    r"health (?:and|&) safety|h ?& ?s\b|safety (?:consult\w*|solutions|management|services)|risk assess\w*|"
    r"asbestos (?:survey\w*|consult\w*|management)|legionella|water hygiene|damp (?:survey\w*|specialist\w*|consult\w*)|"
    r"leak detection|building survey\w*|chartered surveyors?|building consultan\w*|surveyors?|"
    r"drain(?:age)? survey\w*|cctv survey\w*)\b")
FINDER_EXCLUDE = re.compile(
    r"(?i)\b(install\w*|contractors?|contracting|maintenance|fire protection|passive fire|"
    r"sprinkler\w*|alarms?|extinguisher\w*|security|training|academy|recruit\w*|removals?|remediation|abatement|"
    r"stripping|plumb\w*|heating|electrical (?:services|contractors?|installations?)|builders?|construction|roofing|"
    r"cleaning|land surveyors?|topograph\w*|measured building|marine|yacht|insurance)\b")
LOSS_WORDS = re.compile(
    r"(?i)\b(loss (?:adjust\w*|assess\w*)|claims? (?:management|consult\w*|assess\w*|services|solutions)|"
    r"insurance (?:claims|assess\w*)|public loss|chartered loss|block (?:insurance|of flats)|"
    r"property (?:owners )?insurance|landlord insurance|commercial insurance|insurance brokers?)\b")
LOSS_EXCLUDE = re.compile(
    r"(?i)\b(life|health insurance|pet|motor|cars?|van|taxi|fleet|travel|mortgages?|pensions?|"
    r"wealth|financial (?:advice|planning|services)|personal injury|accident|legal|solicitors?|ppi|medical|dental|marine)\b")
# LEAD3 16 Dec (R1 card A2, lane OFF): contractors that subcontract, by name - facilities / FM / property or building
# maintenance / services / reactive / M&E / multi-trade; never cleaning (unless FM too), security, recruitment,
# catering, cars, IT, holdings, investments, developments, homes, scaffolding, demolition.
SUB_CODES = {"81100", "43999", "43390", "43290"}
SUB_WORDS = re.compile(
    r"(?i)\b(facilit\w*|fm|property (?:services|maintenance|care|solutions)|building (?:services|maintenance)|"
    r"maintenance(?: services| solutions| group)?|estates? services|planned maintenance|reactive|"
    r"repairs?(?: group| services)?|contractors|construction services|m ?& ?e|technical services|asset services|"
    r"multi-?trade)\b")
SUB_EXCLUDE = re.compile(
    r"(?i)\b(security|guarding|recruit\w*|staffing|catering|cars?|motors?|vehicles?|it|computers?|holdings?|"
    r"investments?|developments?|homes|scaffold\w*|demolition|nominees?)\b")
SUB_CLEANING = re.compile(r"(?i)\bclean(?:ing|ers?)?\b")
OPERATOR_WORDS = re.compile(r"(?i)\b(" + REQUIRE_NAME["68209"] + r"|stays?|accommodation|rooms|rentals?)")
PROPERTIES_NEEDS = re.compile(r"(?i)\b(letting|lettings|management|managing|estates?)\b")
# BUG1 16 Dec (coordinator: is the name rule throwing real managers away?): under the property-management code 68320
# and for an RMC's care-of agent (code 98000 here: a block company's named agent IS its managing agent), names like
# these are real managing agents often enough to look for a website. Live test: of 500 verified / contacted core
# firms found by other sources, the rule skipped 36 - 16 'X Properties' (Fairdeal, Islington, Knight Young, Majestic,
# Yes Properties ...), 3 'X Asset Management' (Ballymore, Amanah, DeMachin) and 2 plain names (Estate Management
# London, London Estates). Elsewhere (68209 / 68201 landlords, ICO names) they stay skipped. A plain name still needs
# the company number or registered postcode on the site before it is taken (needs_proof).
MGMT_CODES = ("68320", "98000")
ASSET_MGMT = re.compile(r"(?i)\b(?:property |estate |real estate )?asset management\b")


def relevance(name: str, code: str | None = None) -> tuple[int, str]:
    """(score, reason). score 0 = skip (reason says why). 3 = name says what we look for, 1 = plain name."""
    n = " ".join(LEGAL.sub(" ", name or "").split())
    if not n or len(n) < 3:
        return 0, "no name"
    if SPV_ALWAYS.search(n):
        return 0, "landlord vehicle or residents' company"
    if code in FINDER_CODES:
        return (2, "finder") if FINDER_WORDS.search(n) and not FINDER_EXCLUDE.search(n) else (0, "not a finder name")
    if code in LOSS_CODES:
        return (2, "loss/claims") if LOSS_WORDS.search(n) and not LOSS_EXCLUDE.search(n) else (0, "not a loss/claims name")
    if code in SUB_CODES:                     # LEAD3: contractors that subcontract (lane OFF)
        fm = bool(re.search(r"(?i)\b(facilit\w*|fm)\b", n))
        ok = SUB_WORDS.search(n) and not SUB_EXCLUDE.search(n) and (fm or not SUB_CLEANING.search(n))
        return (2, "maintenance / FM contractor") if ok else (0, "not a maintenance / FM contractor name")
    need = REQUIRE_NAME.get(code or "")
    named = bool(need and re.search(r"(?i)\b(?:" + need + ")", n))
    if need and not named:
        return 0, f"SIC {code}: name doesn't say what we look for"
    if HARD_TRADE.search(n) or (SOFT_TRADE.search(n) and not named):
        return 0, "other trade / competitor"
    if CONSULTING.search(n) and not CONSULTING_OK.search(n):
        return 0, "consultancy outside property"
    agent = bool(AGENT_WORDS.search(n)) or named or (code in MGMT_CODES and bool(ASSET_MGMT.search(n)))
    building = BUILDING.search(n) and not (code in MGMT_CODES and street_agent(n))     # LEAD3: street_agent()
    if SPV_ALWAYS.search(n) or building or (SPV_UNLESS_AGENT.search(n) and not agent):
        return 0, "landlord vehicle or residents' company"
    if re.search(r"(?i)\bproperties\b", n) and not PROPERTIES_NEEDS.search(n) and code not in MGMT_CODES:
        return 0, "'... properties' landlord vehicle"
    toks = [t for t in name_tokens(n) if t != "and"]
    if not [t for t in toks if t not in GENERIC]:
        if code in MGMT_CODES and agent:
            return 1, "ok (plain agent name)"
        return 0, "only generic words"
    return (3 if agent else 1), "ok"


# LEAD3 16 Dec (R2 round 3, rule R6): a site proved only by the registered postcode + name words can be ANOTHER business
# at the same registered office (live #1859 FALCON ESTATES (AYLESBURY) LTD -> falcontaxis.co.uk, a taxi firm; #2941
# SOUTH DOWNS REAL ESTATE LIMITED -> nyetimber.com, a wine estate). Such a proof is held when the domain carries a word
# that is neither in the company's (or a previous) name nor a property / generic / place word; the company number
# on the site still proves it.
DOMAIN_OK_WORDS = {"uk", "ltd", "limited", "llp", "plc", "co", "group", "the", "and", "online", "web", "official",
                   "hq", "team", "office", "offices", "london", "property", "properties", "propertymanagement",
                   "lettings", "letting", "lets", "let", "sales", "estate", "estates", "agents", "agency", "agent",
                   "homes", "home", "housing", "management", "manage", "managers", "managing", "block", "blocks",
                   "residential", "rentals", "rental", "rent", "renting", "living", "realty", "surveyors",
                   "surveying", "survey", "partners", "partnership", "associates", "services", "service",
                   "solutions", "maintenance", "consultants", "consulting", "consultancy", "direct", "hub", "house",
                   "lettingagents", "estateagents", "leasehold", "freehold", "flats", "apartments", "lifestyle",
                   "investments", "invest", "capital", "global", "international", "company", "plus", "pm", "bm",
                   "ps", "ea", "my", "go", "get", "your", "our", "we", "now", "info", "contact", "hello", "site",
                   "shares", "share", "houseshares", "rooms", "room", "lets", "hmo", "hmos", "coliving", "stays", "stay",
                   "holiday", "holidays", "serviced", "accommodation", "student", "students", "buildings", "building"}


# Words of businesses that never are a property firm: a domain with one of these next to the firm's own name is that
# other business (live: falcontaxis.co.uk for FALCON ESTATES, zedwellhotels.com for ZEDWELL GREENWICH).
OTHER_BUSINESS = re.compile(
    r"(?i)taxi|cabs?\b|cars?\b|motors?|auto|transport|travel|tours?\b|hotels?|wines?|vineyard|winery|brew|plant|hire|"
    r"removal|storage|clean|cater|food|restaurant|cafe|kitchen|bakery|pub\b|dental|dentist|clinic|health|care\b|"
    r"nursing|pharma|legal|law\b|solicitor|accountan|insur|financ|loans?|mortgage|recruit|staffing|fashion|beauty|"
    r"salon|fitness|gym|golf|school|nursery|church|media|digital|software|print|logistic|courier|freight|shipping|"
    r"farm|florist|pets?\b|vets?\b|events|wedding|music|film|photo|gallery|sport|security|scaffold|garage")


def _cover(piece: str, words: list[str]) -> list[str]:
    """Best cover of a domain piece by known words (fewest letters left over) -> the leftover chunks."""
    return [t for t, word in _segments(piece, words) if not word]


def _segments(piece: str, words: list[str]) -> list[tuple[str, bool]]:
    """The piece split into known words and leftover chunks, in order: [(text, is_word)]."""
    n = len(piece)
    inf = n + 1
    best, back = [inf] * (n + 1), [None] * (n + 1)
    best[0] = 0
    for i in range(n):
        if best[i] == inf:
            continue
        if best[i] + 1 < best[i + 1]:
            best[i + 1], back[i + 1] = best[i] + 1, (i, False)
        for w in words:
            if piece.startswith(w, i) and best[i] <= best[i + len(w)]:
                best[i + len(w)], back[i + len(w)] = best[i], (i, True)
    segs, cur, j = [], [], n
    while j > 0:
        i, word = back[j]
        if word:
            if cur:
                segs.append(("".join(reversed(cur)), False))
                cur = []
            segs.append((piece[i:j], True))
        else:
            cur.append(piece[i])
        j = i
    if cur:
        segs.append(("".join(reversed(cur)), False))
    return list(reversed(segs))


def _name_words(names) -> set[str]:
    out: set[str] = set()
    for n in names:
        toks = [t for t in name_tokens(LEGAL.sub(" ", n or "")) if t]
        out |= set(toks)
        for t in toks:                    # 'RISE4' / 'M1LLION' / 'HOLIDAYS': the domain splits on digits, drops an 's'
            out |= {p for p in re.split(r"\d+", t) if len(p) >= 2}
            if len(t) > 3 and t.endswith("s"):
                out.add(t[:-1])
        for group in (toks, [t for t in toks if t not in GENERIC and t not in ("and", "the")]):
            if len(group) >= 2:
                out.add("".join(t[0] for t in group))         # initials: 'ndbm' for Neil Douglas Block Mgmt
    return out


def foreign_words(domain: str | None, names) -> list[str]:
    """Words of the domain's main label that none of the names (nor their initials) nor a generic / property / place
    word explains: 'falcontaxis.co.uk' for 'FALCON ESTATES (AYLESBURY) LTD' -> ['taxis']."""
    from .store import main_label
    if not domain:
        return []
    label = main_label(domain.lower().removeprefix("www."))
    allowed = set(DOMAIN_OK_WORDS) | set(GENERIC) | PLACES | _name_words(names)
    words = sorted((w for w in allowed if len(w) >= 2), key=len, reverse=True)
    out: list[str] = []
    for piece in re.split(r"[-_.0-9]+", label):
        out += [c for c in _cover(piece, words) if len(c) >= 4]
    return out


def r6_words(domain: str | None, name: str) -> list[str]:
    """R6 (current company name only, as the audit defined it): the domain words that make a postcode-only proof too
    weak. With the firm's own distinctive name word in the domain only another business's word counts ('falcontaxis');
    without it (the name's domain went to another brand: 'nyetimber.com' for SOUTH DOWNS REAL ESTATE) any word does."""
    from .store import main_label
    fw = foreign_words(domain, [name])
    if not fw:
        return []
    label = main_label((domain or "").lower().removeprefix("www."))
    plain = set(DOMAIN_OK_WORDS) | set(GENERIC) | PLACES
    own = [w for w in _name_words([name]) if len(w) >= 3 and w not in plain]
    if any(w in label for w in own):
        return [w for w in fw if OTHER_BUSINESS.search(w)]
    short = {t for t in name_tokens(LEGAL.sub(" ", name or "")) if 2 <= len(t) <= 5 and t not in plain}
    if short:                             # 'SLE MANAGEMENT' -> smartlinkestates.com: the name is the domain's initials
        words = sorted((w for w in set(DOMAIN_OK_WORDS) | set(GENERIC) | PLACES if len(w) >= 2), key=len,
                       reverse=True)
        for piece in re.split(r"[-_.0-9]+", label):
            if "".join(t[0] for t, _ in _segments(piece, words)) in short:
                return []
    return fw


def r6_hold(pf: str | None, domain: str | None, name: str) -> list[str]:
    """R6: the words that make a postcode-only proof too weak (empty: the proof stands). Company number proofs pass."""
    if pf not in ("postcode", "officer_postcode"):
        return []
    return r6_words(domain, name)


# LEAD3 16 Dec (research R1 round 3, card F1): the biggest loss of the website finder is at the PROOF step - 'names
# the firm, no proof' was 26% of a 70-company live sample (LINDSAY LETTINGS LTD -> lindsaylettings.co.uk, PURITY
# PROPERTY MANAGEMENT LTD -> puritypropertymanagement.com, EP LIVING LTD -> ep-living.co.uk ...). A strict second
# proof, 'full-name domain' (proof 'slug'), when ALL hold: (a) the domain's main label IS the firm's full name (Ltd
# dropped, '&' / 'and' and hyphens folded; or its part before ' - ' / brackets) and that name has a sector word -
# never a bare surname, initials or 'ltd' / 'uk' padding (goodall.co.uk, kksltd.co.uk, vineltd.co.uk stay out);
# (b) the home or contact page names the firm in full; (c) a postcode in our areas or a London 020 landline on them;
# (d) Companies House shows exactly one active company of that name (the caller's check, one search); (e) no other
# company number and no other legal name in the site's legal lines. Switch: guess.FIXFLAGS 'slug_proof' (OFF until
# the read-only measure - finder.guess_sample's 'slug' pass - and a 20-site spot-check show no wrong match).
SECTOR_WORDS = {"lettings", "letting", "lets", "properties", "property", "estates", "estate", "management",
                "living", "homes", "residential", "block", "blocks", "realty", "rentals", "housing", "apartments"}
_LANDLINE = re.compile(r"(?:\+44\s?\(?0?\)?\s?|\b0)20[\s-]?\d{4}[\s-]?\d{4}\b")
_CO_NO = re.compile(r"(?i)(?:company|registration|registered|reg\.?)\s*(?:no\.?|number|num\.?)?\s*[:.]?\s*"
                    r"((?:SC|OC|NI)?\d{6,8})\b")
_LEGAL_LINE = re.compile(r"(?i)(?:©|&copy;|copyright|registered in (?:england|the uk)|registered office|"
                         r"trading (?:name|as) of)")
_LEGAL_NAME = re.compile(r"([A-Z][A-Za-z0-9&'.\-]*(?:\s+[A-Z&][A-Za-z0-9&'.\-]*){0,6})\s+(?:Ltd|LTD|Limited|LIMITED|LLP)\b")
NOT_A_RIVAL = re.compile(r"(?i)wix|wordpress|squarespace|godaddy|rightmove|zoopla|onthemarket|propertymark|"
                         r"ombudsman|redress|deposit|mydeposits|safeagent|nrla|arla|naea|google|facebook|design|"
                         r"digital|media|web|studio|agency|marketing|seo|hosting")


# LEAD3 (F1 spot-check, diag lead3-r-13): GET LIVING GROUP (MIDDLEWOOD LOCKS) HOLDCO, GET LIVING (BIRMINGHAM) A & B and
# ANGLE PROPERTY (BATTERSEA PROJECT MANAGEMENT) were matched to their GROUP's site once the bracket was dropped.
HOLDING_CO = re.compile(r"(?i)\b(?:hold\s?co|holdings?|prop\s?co|op\s?co|bid\s?co|top\s?co|mid\s?co|nominees?|spv|"
                        r"trustees?)\b|\(no\.?\s*\d+\)|(?:^|\s)[a-z]\s*&\s*[a-z](?:\s|$)")
_BRACKET_OK = {"uk", "gb", "london", "england", "britain", "great", "the"}


def short_form(raw: str) -> str | None:
    """The name without its qualifier, only where that is safe: the part before ' - ' (SKR PROPERTIES - LETTINGS AND
    MANAGEMENT), or before a bracket that only names a place ('(UK)', '(LONDON)') with nothing after it. A bracket
    naming a project or entity ('(MIDDLEWOOD LOCKS) HOLDCO', '(TF)') is part of the name."""
    dash = re.split(r"\s[-\u2013]\s", raw)
    if len(dash) > 1 and "(" not in dash[0]:
        return dash[0]
    m = re.match(r"^(.*?)\s*\(([^)]*)\)\s*$", raw.strip())
    if m and m.group(1).strip():
        words = name_tokens(m.group(2))
        if words and all(w in _BRACKET_OK or w in PLACES for w in words):
            return m.group(1)
    return None


def slug_forms(name: str) -> list[tuple[str, list[str]]]:
    """(folded label, its words) the firm's own domain could be: the full name, and its safe short form
    (short_form). Never for holding / project companies (HOLDING_CO): their name alone never proves a group site."""
    out = []
    if HOLDING_CO.search(LEGAL.sub(" ", name or "")):
        return out
    raw = " ".join(LEGAL.sub(" ", name or "").split())
    for part in dict.fromkeys([p for p in (raw, short_form(raw)) if p]):
        toks = [t for t in name_tokens(part) if t]
        if len(toks) >= 2 and SECTOR_WORDS & set(toks):
            for words in (toks, [t for t in toks if t != "and"]):
                out.append(("".join(words), words))
    return out


def slug_match(domain: str | None, name: str) -> list[str] | None:
    """(a): the words of the firm's name the domain spells, or None."""
    from .store import main_label
    if not domain:
        return None
    label = main_label(domain.lower().removeprefix("www.")).replace("-", "")
    return next((words for folded, words in slug_forms(name) if label == folded), None)


def slug_candidates(name: str) -> list[str]:
    """Only the firm's full-name domains (the re-guess of rows the finder already looked up)."""
    out: list[str] = []
    for folded, words in slug_forms(name):
        for d in (folded + ".co.uk", folded + ".com", "-".join(words) + ".co.uk", folded + ".london",
                  folded + ".uk", "-".join(words) + ".com"):
            if d not in out:
                out.append(d)
    return out


def slug_evidence(texts) -> dict:
    """What the pages show that a person judging an F1 match needs (R1 round 8 spot-check): postcodes, a London
    landline, company numbers and legal lines. Trace only (read-only measuring); nothing is stored."""
    plain = [_text(t) or "" for t in texts if t]
    pcs = sorted({m.group(0) for t in plain for m in UK_POSTCODE.finditer(t)})
    return {"postcodes": pcs[:6], "landline": any(_LANDLINE.search(t) for t in plain),
            "company_numbers": sorted({m.group(1) for t in plain for m in _CO_NO.finditer(t)})[:4],
            "legal_lines": [" ".join(t[lm.start(): lm.start() + 120].split())
                            for t in plain for lm in _LEGAL_LINE.finditer(t)][:2]}


def slug_proof(texts, name: str, company_no: str | None, domain: str | None) -> str | None:
    """(a), (b), (c) and (e) on the pages read (home + contact); None when they all hold, else why not."""
    words = slug_match(domain, name)
    if not words:
        return "the domain is not the firm's full name with a sector word"
    flat = [" " + " ".join(re.sub(r"[^a-z0-9 ]", " ", (_text(t) or "").lower().replace("&", " and ")).split()) + " "
            for t in texts if t]
    want = " " + " ".join(w for w in words) + " "
    want2 = " " + " ".join(w for w in words if w != "and") + " "
    if not any(want in f or want2 in f for f in flat):
        return "no page names the firm in full"
    plain = [_text(t) or "" for t in texts if t]
    if not any(m.group(1) in OUR_AREAS for t in plain for m in UK_POSTCODE.finditer(t)) and \
            not any(_LANDLINE.search(t) for t in plain):
        return "no postcode of ours / London landline on the site"
    mine = (company_no or "").strip().upper().lstrip("0")
    for t in plain:
        for m in _CO_NO.finditer(t):
            if m.group(1).upper().lstrip("0") != mine:
                return f"another company number on the site ({m.group(1)})"
        for lm in _LEGAL_LINE.finditer(t):
            window = t[lm.start(): lm.start() + 180]
            for nm in _LEGAL_NAME.finditer(window):
                other = [x for x in name_tokens(nm.group(1)) if x not in ("and", "the")]
                if other and other != [w for w in words if w != "and"] and not NOT_A_RIVAL.search(nm.group(1)) \
                        and not set(other) <= set(words) | GENERIC:
                    return f"another legal name on the site ({nm.group(0)[:60]})"
    return None


def needs_proof(name: str) -> bool:
    """A short or plain name (MILLIGAN LIMITED, MANRIN LIMITED, J SMITH LTD) is shared by many firms, so a site
    showing it proves nothing: then only the company number or the registered postcode on the site counts."""
    n = " ".join(LEGAL.sub(" ", name or "").split())
    toks = [t for t in name_tokens(n) if t not in ("and", "the")]
    distinct = [t for t in toks if t not in GENERIC and len(t) >= 3]
    if AGENT_WORDS.search(n) and len(toks) >= 2 and distinct:
        return False
    return not (len(toks) >= 3 and len(distinct) >= 2)


# ---------------------------------------------------------------- candidates
# Place names alone make poor domains (harrow.co.uk is not Harrow Estates): only used with other words.
PLACES = {"london", "harrow", "croydon", "bromley", "enfield", "barnet", "ilford", "romford", "sutton", "kingston",
          "richmond", "twickenham", "hounslow", "uxbridge", "wembley", "ealing", "camden", "hackney", "islington",
          "chelsea", "kensington", "fulham", "hammersmith", "putney", "wimbledon", "clapham", "brixton", "greenwich",
          "lewisham", "woolwich", "stratford", "watford", "luton", "reading", "slough", "guildford", "woking",
          "crawley", "maidstone", "chelmsford", "southend", "basildon", "brentwood", "dartford", "sevenoaks",
          "city", "central", "west", "east", "north", "south", "metro", "capital", "premier", "prime", "first",
          "home", "house", "key", "united", "royal", "national", "british", "english", "global", "smart", "best"}
ABBREV = {"property management": "pm", "block management": "bm", "estate agents": "ea", "estates": "estates",
          "lettings": "lettings", "property services": "ps"}


def candidates(name: str) -> list[str]:
    """Likely domains, most likely first. The homepage must still name the firm, so this only saves time."""
    clean = LEGAL.sub(" ", name).replace("&", " and ")
    toks = [t for t in name_tokens(clean) if t != "and"]
    if not toks:
        return []
    no_the = [t for t in toks if t != "the"]
    distinct = [t for t in no_the if t not in GENERIC]
    full, hyph = "".join(no_the), "-".join(no_the)
    dist = "".join(distinct) if not (len(distinct) == 1 and distinct[0] in PLACES) else ""
    generic_tail = " ".join(t for t in no_the if t in GENERIC)
    short = ""
    for phrase, ab in ABBREV.items():
        if phrase in generic_tail and dist:
            short = dist + ab
            break
    first_gen = next((t for t in no_the if t in GENERIC), "")
    dist_gen = dist + first_gen if dist and first_gen and dist + first_gen != full else ""
    two = "".join(distinct[:2]) if len(distinct) >= 3 else ""
    # dist+ltd / dist+london / dist+uk: common when the plain name was taken (live 15 Dec: plain names hit 3%)
    extra = [(dist + suf, ".co.uk") for suf in ("ltd", "london", "uk") if dist and not dist.endswith(suf)]
    order = [(full, ".co.uk"), (dist_gen, ".co.uk"), (full, ".com"), (dist, ".co.uk"), (hyph, ".co.uk"),
             (short, ".co.uk"), (full, ".london"), (dist, ".com"), (full, ".uk"), (two, ".co.uk"),
             (dist_gen, ".com"), (full, ".org.uk")] + extra
    out: list[str] = []
    for lab, tld in order:
        if lab and len(lab.replace("-", "")) >= 5 and len(lab) <= 63 and lab + tld not in out:
            out.append(lab + tld)
    return out[:13]


# BUG1 16 Dec: more shapes small firms use for their domain, tried after candidates() (the website step finds a site
# for only ~2% of name-passing Companies House companies). Measured before / after on a live sample with
# finder/guess_sample.py; the proof rules are the same (number / registered postcode / the full name).
FILLER = {"management", "managing", "services", "solutions", "group", "company", "uk", "co", "of", "holdings"}
WIDE_TLDS = (".co.uk", ".com", ".uk", ".london", ".net")
WIDE_MAX = 30
WIDE_FETCHES, WIDE_DEADLINE_S = 5, 12.0
# BUG1 16 Dec, measured live after release-20261216-1107: Companies House lookups found a site for 1.4% (11 of 793)
# with the wide shapes against 1.7% (82 of 4,690) before, at 3.4 s per lookup instead of 1.9 s (the 50-company
# sample: +1 site). No gain worth the extra DNS look-ups and fetches to other people's sites: OFF by default.
WIDE_DEFAULT = False        # tunables finder.guess_wide: true = the wide shapes (5 fetches, 12 s)


OFFICER_PER_DAY = 1500      # tunables finder.guess_officer_per_day (0 = off): Companies House allows 600 per 5 min
OFFICER_PER_CALL = 200


class OfficerBudget:
    """Companies House officer look-ups for officer_proof, at most finder.guess_officer_per_day a day (counted in kv
    guess_officers:<day>, written once after the workers finish - they never touch the database)."""

    def __init__(self, ctx):
        self.ctx, self.used, self.lock = ctx, 0, threading.Lock()
        try:
            cap = int((ctx.tunables.get("finder", default={}) or {}).get("guess_officer_per_day", OFFICER_PER_DAY))
            done = int(ctx.db.kv_get(self._key(), "0") or 0)
            ok = bool(ctx.settings.companies_house_key)
        except Exception:                  # noqa: BLE001
            cap, done, ok = 0, 0, False
        self.room = max(0, min(OFFICER_PER_CALL, cap - done)) if ok else 0

    def _key(self) -> str:
        return f"guess_officers:{self.ctx.now().date()}"

    def postcodes(self, company_no: str) -> set:
        with self.lock:
            if self.room <= 0:
                return set()
            self.room -= 1
            self.used += 1
        from ..checker import apis
        try:
            return apis.ch_officer_postcodes(self.ctx, company_no)
        except Exception:                  # noqa: BLE001
            return set()

    def save(self) -> None:
        if self.used:
            try:
                k = self._key()
                self.ctx.db.kv_set(k, str(int(self.ctx.db.kv_get(k, "0") or 0) + self.used))
            except Exception:              # noqa: BLE001
                pass


SLUG_CH_PER_RUN = 60


def norm_co_name(name: str | None) -> str:
    return " ".join(t for t in name_tokens(LEGAL.sub(" ", name or "")) if t not in ("the",))


class SlugCheck:
    """F1 (d): Companies House shows exactly ONE active company with the firm's normalised name, and (when known) it
    is the firm's own number. One name search per full-name-domain candidate, at most SLUG_CH_PER_RUN a run
    (thread-safe; the workers never touch the database)."""

    def __init__(self, ctx, search=None):
        self.ctx, self.lock = ctx, threading.Lock()
        self.search = search
        try:
            ok = bool(ctx.settings.companies_house_key) or search is not None
        except Exception:                  # noqa: BLE001
            ok = search is not None
        self.room = SLUG_CH_PER_RUN if ok else 0

    def __call__(self, name: str, company_no: str | None) -> bool:
        with self.lock:
            if self.room <= 0:
                return False
            self.room -= 1
        try:
            if self.search is not None:
                recs = self.search(name)
            else:
                from ..checker import apis
                recs = apis.ch_search(self.ctx, name)
        except Exception:                  # noqa: BLE001 - no answer = no proof
            return False
        want = norm_co_name(name)
        same = [r for r in recs or [] if norm_co_name(r.get("name")) == want and r.get("status") == "active"]
        if len(same) != 1:
            return False
        return not company_no or (same[0].get("number") or "").lstrip("0") == company_no.strip().lstrip("0")


# The website finder's own fixflags (checker.fixflags are the checker's all-on false-reject fixes).
FIXFLAGS = {
    "slug_proof": False,    # LEAD3 16 Dec (R1 round 3 F1): the strict 'full-name domain' proof. OFF until
                            # 'leadbot finder.guess_sample' (its 'slug' pass) + a 20-site spot-check show no wrong site
}


def slug_on(ctx=None) -> bool:
    """F1's switch. Default guess.FIXFLAGS 'slug_proof' (OFF: R1 round 8's gate - 20 live matches spot-checked, <= 1
    wrong - has not run yet). Once the gate passes, tunables finder.slug_proof: true turns it on without a code change
    (and false turns it off again); absent = the default."""
    if ctx is not None:
        try:
            v = (ctx.tunables.get("finder", default={}) or {}).get("slug_proof")
        except Exception:              # noqa: BLE001
            v = None
        if v is not None:
            return bool(v)
    return bool(FIXFLAGS.get("slug_proof", False))


def wide_on(ctx) -> bool:
    try:
        v = (ctx.tunables.get("finder", default={}) or {}).get("guess_wide")
    except Exception:                  # noqa: BLE001
        v = None
    return WIDE_DEFAULT if v is None else bool(v)


def candidates_wide(name: str) -> list[str]:
    out = list(candidates(name))
    clean = LEGAL.sub(" ", name or "")
    raw = re.sub(r"[^a-z0-9& ]+", " ", clean.lower()).replace("&", " and ").split()
    toks = [t for t in name_tokens(clean) if t not in ("and", "the")]
    distinct = [t for t in toks if t not in GENERIC]
    gens = [t for t in toks if t in GENERIC and t not in FILLER]
    kept = [t for t in toks if t not in FILLER]
    labels: list[str] = []
    if "and" in raw[1:-1] and distinct:                                    # 'Smith & Jones' -> smithandjones
        w = [t for t in raw if t in distinct or t == "and"]
        while w and w[0] == "and":
            w.pop(0)
        while w and w[-1] == "and":
            w.pop()
        if "and" in w:
            labels += ["".join(w), "".join(w + gens[:1])]
    if kept and kept != toks:
        labels += ["".join(kept), "-".join(kept)]                         # 'Acme Lettings Management' -> acmelettings
    if distinct:
        labels += ["".join(distinct) + g for g in gens]                    # acme + estates / property / homes ...
        labels += ["-".join(distinct + [g]) for g in gens[:1]]
        if len(distinct) >= 2:
            labels.append("-".join(distinct))
    if len(distinct) == 1 and distinct[0] in PLACES:
        labels = [lab for lab in labels if lab.replace("-", "") != distinct[0]]
    for lab in dict.fromkeys(labels):
        for tld in WIDE_TLDS:
            d = lab + tld
            if len(lab.replace("-", "")) >= 5 and len(lab) <= 63 and d not in out:
                out.append(d)
    return out[:WIDE_MAX]


# ---------------------------------------------------------------- network (patchable in tests)
def resolves(host: str) -> bool:
    try:
        dns.resolver.resolve(host, "A", lifetime=DNS_LIFETIME_S)
        return True
    except (dns.exception.DNSException, OSError):
        return False


@dataclass
class Fetched:
    url: str
    final_url: str
    status_code: int
    text: str


def _get(client: httpx.Client, url: str, timeout: float) -> Fetched | None:
    try:
        with client.stream("GET", url, timeout=httpx.Timeout(timeout)) as r:
            chunks, size = [], 0
            for chunk in r.iter_bytes():
                size += len(chunk)
                chunks.append(chunk)
                if size > MAX_BYTES:
                    break
            return Fetched(url, str(r.url), r.status_code, b"".join(chunks).decode(r.encoding or "utf-8", "replace"))
    except (httpx.HTTPError, httpx.InvalidURL, UnicodeError, ValueError):
        # ENH1 16 Dec: a site redirecting to a malformed Location ('https:index.html') raises httpx.InvalidURL,
        # which is not an HTTPError: it escaped here and killed the whole Companies House run (33x in a day, the same
        # page each time, so the source was stuck at 0 new firms)
        return None


def _robots_ok(client: httpx.Client, base: str, ua: str, timeout: float) -> bool:
    r = _get(client, base + "/robots.txt", timeout)
    if r is None or r.status_code != 200 or "<html" in r.text[:500].lower():
        return True                 # no robots.txt (or an HTML error page) = allowed
    from ..robots import Robots                  # ENH2: '*' / '$' rules honoured (Python 3.12's parser ignores them)
    rp = Robots()
    rp.parse(r.text.splitlines())
    return rp.can_fetch(ua, base + "/")


PARKED = re.compile(r"(?i)domain (?:name )?(?:is|may be) for sale|buy this domain|this domain (?:is|has been) "
                    r"(?:parked|registered)|parked (?:free|domain)|sedoparking|hugedomains|dan\.com|afternic|"
                    r"domain has expired|account (?:has been )?suspended|future home of|website coming soon|"
                    r"under construction")


def _text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", html or "")
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def names_firm(html: str, name: str, company_no: str | None, postcode: str | None, domain: str = "",
               strict: bool | None = None) -> bool:
    """Does this page belong to this firm? strict (default: needs_proof(name)): only company number / postcode."""
    return proof_of(html, name, company_no, postcode, domain, strict) is not None


def proof_of(html: str, name: str, company_no: str | None, postcode: str | None, domain: str = "",
             strict: bool | None = None) -> str | None:
    """How this page shows it belongs to this firm: 'company_no' | 'postcode' (registered postcode + name words)
    | 'name' (the full name as words; not for strict names) | None. A registered postcode at a virtual office /
    formation agent's address (124 City Road ...) is shared by thousands of companies: never proof on its own."""
    if strict is None:
        strict = needs_proof(name)
    text = _text(html).lower()
    if domain:                                          # the domain itself doesn't prove anything
        for d in {domain, domain.removeprefix("www.")}:
            text = text.replace(d.lower(), " ")
    if PARKED.search(text[:3000]):
        return None
    if company_no:
        no = company_no.strip().upper()
        digits = no.lstrip("0") if no.isdigit() else no
        if digits and re.search(r"(?i)\b0*" + re.escape(digits) + r"\b", text):
            return "company_no"
        soc = re.fullmatch(r"(IP|SP|NP)0*(\d{3,5})R", no)        # a registered society prints 'IP28120R' as '28120R'
        if soc and re.search(r"(?i)(?<![a-z0-9])(?:" + soc.group(1) + r"\s?)?0*" + soc.group(2) + r"\s?r\b", text):
            return "company_no"
    words = re.sub(r"[^a-z0-9 ]", " ", text.replace("&", " and "))
    words = " " + " ".join(words.split()) + " "
    clean = " ".join(re.sub(r"[^a-z0-9 ]", " ", LEGAL.sub(" ", name).lower().replace("&", " and ")).split())
    distinct = [t for t in name_tokens(clean) if t not in GENERIC]
    # LEAD3: the registered postcode must be one of the page's visible postcodes (strict UK pattern), not any run of
    # characters that happens to contain it
    if postcode and distinct and not is_virtual_office(postcode) and \
            re.sub(r"\s", "", postcode.lower()) in {re.sub(r"\s", "", m.group(0).lower())
                                                    for m in _UK_POSTCODE_I.finditer(text)}:
        ok = any(f" {t} " in words for t in distinct) if strict else all(f" {t} " in words for t in distinct)
        return "postcode" if ok else None
    if strict:
        return None
    return "name" if len(clean) >= 6 and f" {clean} " in words else None


# ---------------------------------------------------------------- lookups
CAPTCHA_HINT = re.compile(r"(?i)recaptcha|hcaptcha|cf-turnstile|challenges\.cloudflare\.com/turnstile|"
                          r"friendly-?captcha|mtcaptcha|g-recaptcha")
# Estate-agency platforms (docs/LEAD_STRATEGY.md): portal-built sites, forms often CAPTCHA'd or portal-only.
AGENT_PLATFORM = re.compile(r"(?i)reapit|homeflow|starberry|expertagent|vebra|alto\.|spectre|agentaccount|"
                            r"rezi\b|rezi\.|propertyfile|jupix|dezrez|street\.co\.uk/|agentos")
FORM_HINTS = {"wordpress": re.compile(r"(?i)/wp-content/|/wp-includes/"),
              "cf7": re.compile(r"(?i)wpcf7|contact-form-7"),
              "wpforms": re.compile(r"(?i)wpforms"),
              "gravity": re.compile(r"(?i)gform_|gravityforms"),
              "elementor_form": re.compile(r"(?i)elementor-form")}


# LEAD3 16 Dec (R2 round 9 card B, lead): a bot block is never a site we keep - a challenge / interstitial page
# ('checking your browser', 'just a moment', Cloudflare / DataDome / PerimeterX / Incapsula walls). A CAPTCHA widget
# inside a form on an ordinary home page is not a block: the checker decides form / email / none.
BOT_WALL = re.compile(r"(?i)checking your browser|just a moment\.\.\.|cf-chl-|/cdn-cgi/challenge-platform|"
                      r"attention required! \| cloudflare|verify(?:ing)? (?:that )?you are (?:a )?human|"
                      r"are you a robot|captcha-delivery\.com|px-captcha|_incapsula_resource|ddos protection by|"
                      r"enable javascript and cookies to continue|access denied|request unsuccessful|"
                      # BLOCKLINE review of card B (lead 16 Dec): walls the list above missed (tests/fixtures/botwall)
                      r"performing security verification|verif(?:y|ies) (?:that )?you(?:'|\u2019| a)?re? not a (?:robot|bot)|"
                      r"\bcheck your browser|please wait while we (?:verify|check)|complete the security check|"
                      r"security check to access|sucuri_cloudproxy|sucuri website firewall|"
                      r"javascript is required\. please enable javascript before you are allowed|"
                      r"your access to this site has been limited|generated by wordfence|"
                      r"awswaf\.com|aws-waf-token|awswafintegration|/\.well-known/sgcaptcha|ddos-guard")
_CAPTCHA_WIDGET = re.compile(r"(?i)class=[\"'][^\"']*(?:g-recaptcha|h-captcha|cf-turnstile|frc-captcha|mtcaptcha)|"
                             r"data-sitekey=")
_FORM_BLOCK = re.compile(r"(?is)<form\b.*?</form>")


def captcha_kind(html: str | None) -> str | None:
    """None (no CAPTCHA) | 'challenge' (a bot wall / interstitial: never kept) | 'form_widget' (a CAPTCHA widget in a
    form on a normal page) | 'script' (a CAPTCHA script with no widget in any form)."""
    h = html or ""
    if BOT_WALL.search(h[:20000]) and len(_text(h)) < 1500:
        return "challenge"
    if not CAPTCHA_HINT.search(h):
        return None
    if any(_CAPTCHA_WIDGET.search(f) for f in _FORM_BLOCK.findall(h)):
        return "form_widget"
    return "script"


def captcha_site_ok(hints: dict | None) -> bool:
    """Card B: a site whose home page loads a CAPTCHA may be kept (the checker still decides form / email / none)
    only when it loaded as a real page - never a challenge / bot wall."""
    h = hints or {}
    return bool(h.get("captcha")) and h.get("captcha_kind") != "challenge" and not h.get("bot_wall")


def site_hints(html: str) -> dict:
    """What the homepage says about the contact form we'd get: CAPTCHA loaded site-wide (e.g. Contact Form 7 +
    reCAPTCHA) means the form has one too; WordPress / form plugins usually mean a plain enquiry form."""
    h = {k: True for k, rx in FORM_HINTS.items() if rx.search(html or "")}
    kind = captcha_kind(html)
    if kind == "challenge":
        h["bot_wall"] = True
    if kind:
        h["captcha_kind"] = kind
    if CAPTCHA_HINT.search(html or "") or kind == "challenge":
        h["captcha"] = True
    if AGENT_PLATFORM.search(html or ""):
        h["agent_platform"] = True
    areas = sorted({m.group(1) for m in UK_POSTCODE.finditer(_text(html or ""))})
    if areas:
        h["areas"] = areas[:12]
    return h


def trades_elsewhere(hints: dict | None) -> bool:
    """The site shows UK postcodes and none is in our areas: registered here (often at an accountant's) but the
    firm works somewhere else."""
    areas = (hints or {}).get("areas") or []
    return bool(areas) and not (set(areas) & OUR_AREAS)


# ---------------------------------------------------------------- cache shared by one batch of lookups
CACHE_SCHEMA = """CREATE TABLE IF NOT EXISTS guess_cache (host TEXT PRIMARY KEY, dns INTEGER, dns_at REAL, dead_at REAL)"""
DNS_YES_TTL_S = 2 * 86400       # a name that resolved: look it up again after 2 days
DNS_NO_TTL_S = 14 * 86400       # a name that didn't: 14 days (new firms register domains, but rarely within days)
DEAD_TTL_S = 3 * 86400          # resolved but no usable home page (timeout, 4xx/5xx): skipped for 3 days
DNS_PARALLEL = 64               # DNS lookups in flight at once across all workers (be kind to the resolver)
HOST_GAP_S = 1.0                # two workers never hit the same host within this (each site stays polite)


class LookupCache:
    """DNS answers and dead domains, shared by the workers of guess_many and kept in the guess_cache table between
    runs, so a domain looked up for one company (or one run) is not looked up again for the next. Thread-safe."""

    def __init__(self, rows: dict | None = None):
        self.lock = threading.Lock()
        self.dns: dict[str, tuple[int, float]] = {}
        self.dead: dict[str, float] = {}
        for h, (d, dat, dead) in (rows or {}).items():
            if d is not None and dat:
                self.dns[h] = (int(d), float(dat))
            if dead:
                self.dead[h] = float(dead)
        self.dirty: set[str] = set()
        self.sem = threading.BoundedSemaphore(DNS_PARALLEL)
        self.host_last: dict[str, float] = {}
        self.stats = {"dns_cached": 0, "dns_looked": 0, "dead_skipped": 0}

    def resolves(self, host: str) -> bool:
        now = time.time()
        with self.lock:
            hit = self.dns.get(host)
        if hit and now - hit[1] < (DNS_YES_TTL_S if hit[0] else DNS_NO_TTL_S):
            with self.lock:
                self.stats["dns_cached"] += 1
            return bool(hit[0])
        with self.sem:
            ok = resolves(host)
        with self.lock:
            self.dns[host] = (1 if ok else 0, now)
            self.dirty.add(host)
            self.stats["dns_looked"] += 1
        return ok

    def is_dead(self, host: str) -> bool:
        with self.lock:
            t = self.dead.get(host)
            if t and time.time() - t < DEAD_TTL_S:
                self.stats["dead_skipped"] += 1
                return True
        return False

    def mark_dead(self, host: str) -> None:
        with self.lock:
            self.dead[host] = time.time()
            self.dirty.add(host)

    def wait_host(self, host: str) -> None:
        with self.lock:
            last = self.host_last.get(host, 0.0)
            slot = max(time.monotonic(), last + HOST_GAP_S)
            self.host_last[host] = slot
        delay = slot - time.monotonic()
        if delay > 0:
            time.sleep(delay)

    @classmethod
    def load(cls, db, hosts) -> "LookupCache":
        db.execute(CACHE_SCHEMA)
        hosts = list(dict.fromkeys(hosts))
        rows: dict = {}
        for i in range(0, len(hosts), 500):
            part = hosts[i:i + 500]
            for r in db.all(f"SELECT host, dns, dns_at, dead_at FROM guess_cache WHERE host IN ({','.join('?' * len(part))})",
                            tuple(part)):
                rows[r["host"]] = (r["dns"], r["dns_at"], r["dead_at"])
        return cls(rows)

    def save(self, db) -> None:
        with self.lock:
            out = [(h, *(self.dns.get(h) or (None, None)), self.dead.get(h)) for h in self.dirty]
            self.dirty.clear()
        if out:
            db.conn.executemany("INSERT INTO guess_cache(host, dns, dns_at, dead_at) VALUES (?,?,?,?) ON CONFLICT(host) "
                                "DO UPDATE SET dns=COALESCE(excluded.dns, dns), dns_at=COALESCE(excluded.dns_at, dns_at), "
                                "dead_at=COALESCE(excluded.dead_at, dead_at)", out)


def prune_cache(db, days: int = 30) -> int:
    """Drop cache rows older than `days` (nightly hygiene can call this; the table stays small)."""
    db.execute(CACHE_SCHEMA)
    cut = time.time() - days * 86400
    return db.execute("DELETE FROM guess_cache WHERE COALESCE(dns_at,0) < ? AND COALESCE(dead_at,0) < ?",
                      (cut, cut)).rowcount


@dataclass
class Guess:
    site: str | None
    tried: int          # domains fetched
    seconds: float
    reason: str
    hints: dict | None = None
    proof: str | None = None     # company_no | postcode | name: how the site showed it is this firm (agent 12)


PROOF_PATHS = ("/contact-us", "/contact")
# LEAD3 16 Dec (R2 round 9 card A): UK companies must show their registered name, number and office on their website;
# small agents print them on the privacy / terms / about pages. With legal_pages=True, a home page that names the
# firm without proof gets up to LEGAL_FETCHES more fetches of its OWN footer links (same registrable domain, robots
# honoured), and only the company number or the registered name + registered postcode counts there.
LEGAL_LINK = re.compile(r"(?i)privacy|terms|legal|about|contact|company[-_ ]?info|disclaimer|imprint")
LEGAL_FALLBACK = ("/privacy-policy", "/terms-and-conditions", "/about-us")
LEGAL_FETCHES = 3
LEGAL_DEADLINE_S = 15.0
_HREF = re.compile(r"(?is)<a\b[^>]*href=[\"']([^\"'#]+)[\"'][^>]*>(.*?)</a>")


def legal_links(html: str, base: str, done: tuple = ()) -> list[str]:
    """The page's own legal / about / contact links on the same registrable domain, footer first, then the usual
    paths; at most LEGAL_FETCHES, none already fetched."""
    from urllib.parse import urljoin
    home = urlparse(base)
    reg = registrable((home.hostname or "").removeprefix("www."))
    foot = re.findall(r"(?is)<footer\b.*?</footer>", html or "")
    out: list[str] = []
    for block in foot + [html or ""]:
        for href, label in _HREF.findall(block):
            if not (LEGAL_LINK.search(href) or LEGAL_LINK.search(_text(label))):
                continue
            url = urljoin(base, href.strip())
            u = urlparse(url)
            if u.scheme not in ("http", "https") or registrable((u.hostname or "").removeprefix("www.")) != reg:
                continue
            path = u.path or "/"
            if path in ("/", "") or path.rstrip("/") in done or url in out or \
                    re.search(r"(?i)\.(?:pdf|jpe?g|png|docx?)$", path):
                continue
            out.append(url.split("#")[0])
    for p in LEGAL_FALLBACK:
        url = base.rstrip("/") + p
        if not any(urlparse(x).path.rstrip("/") == p for x in out):
            out.append(url)
    return out[:LEGAL_FETCHES]


def _robots_rules(client: httpx.Client, base: str, timeout: float):
    """The site's robots.txt rules (None = no robots.txt: everything allowed)."""
    r = _get(client, base + "/robots.txt", timeout)
    if r is None or r.status_code != 200 or "<html" in r.text[:500].lower():
        return None
    from ..robots import Robots
    rp = Robots()
    rp.parse(r.text.splitlines())
    return rp


def officer_proof(html: str, name: str, postcodes, domain: str = "") -> str | None:
    """BUG1 16 Dec (live sample: 12-15 of 50 no-site 68320 companies had a site that names the firm but shows neither
    its company number nor its registered office postcode - often an accountant's): the page shows the postcode of a
    CURRENT officer's service address at Companies House AND every distinctive word of the name -> 'officer_postcode'.
    The same evidence ENH1's checker proof uses ('name + domain + postcode'). Virtual offices never count."""
    if not postcodes:
        return None
    text = _text(html).lower()
    if domain:
        for d in {domain, domain.removeprefix("www.")}:
            text = text.replace(d.lower(), " ")
    if PARKED.search(text[:3000]):
        return None
    flat = re.sub(r"\s", "", text)
    words = " " + " ".join(re.sub(r"[^a-z0-9 ]", " ", text.replace("&", " and ")).split()) + " "
    clean = " ".join(re.sub(r"[^a-z0-9 ]", " ", LEGAL.sub(" ", name or "").lower().replace("&", " and ")).split())
    distinct = [t for t in name_tokens(clean) if t not in GENERIC]
    if not distinct or not all(f" {t} " in words for t in distinct):
        return None
    for pc in postcodes:
        p = re.sub(r"\s", "", (pc or "").lower())
        if len(p) >= 5 and not is_virtual_office(pc) and p in flat:
            return "officer_postcode"
    return None


def _mentions_name(html: str, name: str, domain: str = "") -> bool:
    """The page shows at least one distinctive word of the name (outside the domain itself)."""
    text = _text(html).lower()
    for d in {domain, domain.removeprefix("www.")} if domain else ():
        text = text.replace(d.lower(), " ")
    words = " " + " ".join(re.sub(r"[^a-z0-9 ]", " ", text.replace("&", " and ")).split()) + " "
    clean = " ".join(re.sub(r"[^a-z0-9 ]", " ", LEGAL.sub(" ", name).lower().replace("&", " and ")).split())
    distinct = [t for t in name_tokens(clean) if t not in GENERIC and len(t) >= 3]
    return bool(distinct) and any(f" {t} " in words for t in distinct)


# LEAD3 16 Dec (lead, after the relook / F1 measures: LAUDERDALE PROPERTY MANAGEMENT -> a Fort Lauderdale firm via a
# redirect, OAK & STONE LIVING -> oakandstoneliving.ca, EXECUTIVE HOMES -> an Oklahoma builder, GET LIVING holding
# companies -> the group site): a site is only taken when it is a UK firm's own site.
# - a final domain on a foreign country code (.ca, .com.au, .ie, .de ...) is never taken;
# - a page whose visible phones / addresses are all non-UK (US / Canadian / +country numbers, US state + ZIP) and
#   shows no UK postcode or UK number is taken only with the company number on it;
# - a candidate that redirects to a DIFFERENT registrable domain is taken only when that final site proves the firm
#   itself (company number, or registered postcode + name words) - never on the name alone.
UK_TLDS = {"uk", "london", "scot", "wales", "cymru", "co", "io", "me", "gg", "je", "im"}   # 2-letter ones used as
_UK_PHONE = re.compile(r"(?:\+44\s?\(?0?\)?\s?|\b0)\d{2,4}[\s-]?\d{3,4}[\s-]?\d{3,4}\b")      # generic or UK
_FOREIGN_PHONE = re.compile(r"\+(?!44)\d{1,3}[\s.-]?\(?\d{1,4}\)?[\s.-]?\d{2,4}[\s.-]?\d{3,4}\b|"
                            r"\(\d{3}\)\s?\d{3}[-.\s]\d{4}\b|\b[2-9]\d{2}[-.]\d{3}[-.]\d{4}\b")
_US_ZIP = re.compile(r"\b(?:AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|"
                     r"NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY),?\s+\d{5}(?:-\d{4})?\b")
_CA_POSTCODE = re.compile(r"\b[ABCEGHJ-NPRSTVXY]\d[ABCEGHJ-NPRSTV-Z]\s?\d[ABCEGHJ-NPRSTV-Z]\d\b")
HARD_PROOFS = ("company_no", "postcode")


def foreign_tld(domain: str | None) -> bool:
    """A final domain on another country's code (.ca, .com.au, .ie ...): not a UK firm's own site."""
    last = (domain or "").lower().rstrip(".").rsplit(".", 1)[-1]
    return len(last) == 2 and last not in UK_TLDS


def non_uk_page(html: str | None) -> bool:
    """The page's visible text shows only non-UK contact details (foreign phones / US state + ZIP / Canadian postcode)
    and no UK postcode or UK phone number."""
    text = _text(html or "")
    if UK_POSTCODE.search(text) or _UK_PHONE.search(text):
        return False
    return bool(_FOREIGN_PHONE.search(text) or _US_ZIP.search(text) or _CA_POSTCODE.search(text))


def guess(client: httpx.Client, ua: str, name: str, company_no: str | None = None, postcode: str | None = None,
          deadline_s: float = DEADLINE_S, alt_names: tuple[str, ...] | list[str] = (),
          cache: LookupCache | None = None, candidates_for=None, trace: list | None = None,
          max_fetches: int = MAX_FETCHES, officer_postcodes=None, slug=None, legal_pages: bool = False) -> Guess:
    """alt_names: previous company names. Their domains are tried after the current name's (a renamed firm often
    keeps its old domain). A page only counts for an old name with hard proof (company number, or registered
    postcode + a word of that name): someone else may use the old name now.
    candidates_for: another domain list for the current name (finder/rsh.py: .org.uk first); same proof rules.
    trace: a list that gets one dict per step (BUG1 16 Dec, finder/guess_sample.py: why no site was found).
    officer_postcodes: () -> postcodes of the company's current officers (one Companies House call, made only when a
    page names the firm without other proof; see officer_proof)."""
    note = trace.append if trace is not None else (lambda _d: None)
    ops_box: list = []

    def ops() -> set:
        if not ops_box:
            try:
                ops_box.append(set(officer_postcodes() or ()) if officer_postcodes and company_no else set())
            except Exception:              # noqa: BLE001 - a Companies House hiccup only loses this extra proof
                ops_box.append(set())
        return ops_box[0]
    t0 = time.monotonic()
    left = lambda: deadline_s - (time.monotonic() - t0)          # noqa: E731
    cands = [d for d in (candidates_for or candidates)(name) if not site_blocked(d)]
    alts = [a for a in (alt_names or ())[:2] if a and a != name]
    alt_doms: list[str] = []
    if company_no or postcode:                                     # no proof possible without them
        for a in alts:
            alt_doms += [d for d in candidates(a)[:ALT_CANDIDATES]
                         if not site_blocked(d) and d not in cands and d not in alt_doms]
    note({"step": "candidates", "n": len(cands), "alt": len(alt_doms)})
    if not cands and not alt_doms:
        return Guess(None, 0, 0.0, "no candidate domains")
    hosts = [h for d in cands + alt_doms for h in (d, "www." + d)]
    look = cache.resolves if cache is not None else resolves
    with ThreadPoolExecutor(max_workers=min(10, len(hosts))) as pool:
        ok = dict(zip(hosts, pool.map(look, hosts)))
    resolving = [d for d in cands if ok.get(d) or ok.get("www." + d)]
    live = resolving[:max_fetches]
    live += [d for d in alt_doms if ok.get(d) or ok.get("www." + d)][:MAX_ALT_FETCHES]
    note({"step": "dns", "resolving": resolving, "fetching": live})
    tried = 0
    for d in live:
        if left() < 1.0:
            note({"step": "time box", "dom": d})
            return Guess(None, tried, time.monotonic() - t0, "time box")
        host = d if ok.get(d) else "www." + d
        if cache is not None:
            if cache.is_dead(host):
                note({"step": "fetch", "dom": d, "result": "dead (cached)"})
                continue
            cache.wait_host(host)
        tried += 1
        page, robots_no = None, False
        for scheme in ("https", "http"):
            t = min(FETCH_TIMEOUT_S, max(0.5, left() - 0.5))
            if not _robots_ok(client, f"{scheme}://{host}", ua, min(t, 3.0)):
                page, robots_no = None, True
                break
            page = _get(client, f"{scheme}://{host}/", t)
            if page is not None or left() < 1.0:
                break
        if page is None or page.status_code != 200:
            note({"step": "fetch", "dom": d, "result": "robots.txt refuses" if robots_no else
                  f"HTTP {page.status_code}" if page is not None else "no answer"})
            if cache is not None and (page is None or page.status_code >= 400) and left() >= 1.0:
                cache.mark_dead(host)          # a real failure, not our own time box running out
            continue
        final = homepage(page.final_url) or f"https://{host}/"
        final_dom = (urlparse(final).hostname or "").removeprefix("www.")
        if site_blocked(final_dom):
            note({"step": "fetch", "dom": d, "result": f"goes to a blocked site ({final_dom})"})
            continue
        if foreign_tld(final_dom):                     # LEAD3: another country's site (oakandstoneliving.ca)
            note({"step": "fetch", "dom": d, "result": f"not a UK site ({final_dom})"})
            continue
        redirected = registrable(final_dom) != registrable(d.removeprefix("www."))
        nonuk = non_uk_page(page.text)

        def allowed(pf, where="the home page"):     # LEAD3: redirects / non-UK pages need a hard proof
            if pf and legal_pages and pf not in HARD_PROOFS:   # card A's pass: company number / registered postcode
                return None                                    # only - so its legal pages are read
            if pf and nonuk and pf != "company_no":
                note({"step": "fetch", "dom": d, "result": f"non-UK contact details only, '{pf}' not enough "
                                                           f"({where})"})
                return None
            if pf and redirected and pf not in HARD_PROOFS:
                note({"step": "fetch", "dom": d, "result": f"redirects to {final_dom}: '{pf}' not enough ({where})"})
                return None
            return pf
        from_alt = d in alt_doms                       # this domain only came from a previous name
        pf = allowed(proof_of(page.text, name, company_no, postcode, domain=d, strict=True if from_alt else None))
        held = r6_hold(pf, final_dom, name)  # LEAD3 R6: another business at the same registered office?
        if held:                                       # (the company number on its contact page still proves it)
            note({"step": "fetch", "dom": d, "result": f"postcode proof held: '{held[0]}' in {final_dom} (R6)"})
            pf = None
        if trace is not None and not pf:
            txt = _text(page.text).lower()[:3000]
            note({"step": "fetch", "dom": d, "result": "parked / for sale" if PARKED.search(txt) else
                  "names the firm, no proof" if _mentions_name(page.text, name, d) else "another firm's site",
                  "final": final_dom})
        if pf:
            return Guess(final, tried, time.monotonic() - t0, "previous name, proved" if from_alt else "names the firm",
                         site_hints(page.text), pf)
        pf = allowed(next((x for a in alts if (x := proof_of(page.text, a, company_no, postcode, domain=d,
                                                             strict=True))), None))
        if pf and not r6_hold(pf, final_dom, name):
            return Guess(final, tried, time.monotonic() - t0, "previous name, proved", site_hints(page.text), pf)
        # The homepage shows the name but not the proof (plain names need the company number or registered
        # postcode): small firms often print those only on the contact/about page or its footer. One or two
        # extra fetches, only for a homepage that already shows a distinctive word of the name.
        if (company_no or postcode) and any(_mentions_name(page.text, n, d) for n in (name, *alts)):
            pf = allowed(officer_proof(page.text, name, ops(), d))
            if pf and r6_hold(pf, final_dom, name):
                pf = None
            if pf:
                note({"step": "fetch", "dom": d, "result": "officer postcode on the home page"})
                return Guess(final, tried, time.monotonic() - t0, "officer's postcode", site_hints(page.text), pf)
            base = final.rstrip("/")
            subs: list[str] = []
            for path in PROOF_PATHS:
                if left() < 1.5:
                    break
                sub = _get(client, base + path, min(FETCH_TIMEOUT_S, max(0.5, left() - 0.5)))
                sub_ok = sub is not None and sub.status_code == 200
                if sub_ok:
                    subs.append(sub.text)
                pf = next((x for n in (name, *alts) if (x := proof_of(sub.text, n, company_no, postcode, domain=d,
                                                                       strict=True))), None) if sub_ok else None
                if not pf and sub_ok:
                    pf = officer_proof(sub.text, name, ops(), d)
                pf = allowed(pf, path)
                if pf and r6_hold(pf, final_dom, name):
                    note({"step": "fetch", "dom": d, "result": f"postcode proof on {path} held (R6)"})
                    break
                if pf:
                    return Guess(final, tried, time.monotonic() - t0, f"proof on {path}", site_hints(page.text), pf)
            # LEAD3 card A: the firm's own legal / about pages - company number or registered name + postcode only
            if legal_pages and left() < 1.5:
                note({"step": "legal", "dom": d, "result": "no time left for the legal pages"})
            if legal_pages and left() >= 1.5:
                rules = _robots_rules(client, base, min(3.0, max(0.5, left() - 1.0)))
                links = legal_links(page.text, final, PROOF_PATHS)
                own = sum(1 for u in links if urlparse(u).path not in LEGAL_FALLBACK)
                note({"step": "legal", "dom": d, "result": f"{own} own legal / about links, "
                                                           f"{len(links) - own} usual paths"})
                for url in links:
                    if left() < 1.5:
                        note({"step": "legal", "dom": d, "result": "time box before all legal pages"})
                        break
                    path = urlparse(url).path
                    if rules is not None and not rules.can_fetch(ua, url):
                        note({"step": "fetch", "dom": d, "result": f"robots.txt refuses {path}"})
                        note({"step": "legal", "dom": d, "result": "robots.txt refuses a legal page"})
                        continue
                    sub = _get(client, url, min(FETCH_TIMEOUT_S, max(0.5, left() - 0.5)))
                    if sub is None or sub.status_code != 200:
                        note({"step": "legal", "dom": d, "result": "legal page missing / error"})
                        continue
                    note({"step": "legal", "dom": d, "result": "legal page read, no number / registered postcode"
                          if not (_CO_NO.search(_text(sub.text)) or UK_POSTCODE.search(_text(sub.text)))
                          else "legal page read"})
                    subs.append(sub.text)
                    pf = next((x for n in (name, *alts) if (x := proof_of(sub.text, n, company_no, postcode, domain=d,
                                                                           strict=False)) in HARD_PROOFS), None)
                    if pf and r6_hold(pf, final_dom, name):
                        note({"step": "fetch", "dom": d, "result": f"postcode proof on {path} held (R6)"})
                        break
                    pf = allowed(pf, path)
                    if pf:
                        note({"step": "fetch", "dom": d, "result": f"proof on {path} (legal page)"})
                        return Guess(final, tried, time.monotonic() - t0, f"proof on {path} (legal page)",
                                     site_hints(page.text), pf)
            # LEAD3 F1: the strict 'full-name domain' proof (slug: Companies House 'exactly one company' check)
            if slug is not None and not legal_pages and not from_alt and not redirected and not nonuk and \
                    slug_match(final_dom, name):
                why = slug_proof([page.text, *subs], name, company_no, final_dom)
                if why is None and slug(name, company_no):
                    note({"step": "fetch", "dom": d, "result": "full-name domain (slug)",
                          "evidence": slug_evidence([page.text, *subs])})
                    return Guess(final, tried, time.monotonic() - t0, "full-name domain", site_hints(page.text),
                                 "slug")
                note({"step": "fetch", "dom": d, "result": f"slug: {why or 'Companies House: not exactly one'}"})
    return Guess(None, tried, time.monotonic() - t0, "no site names the firm" if live else "no domain resolves")


def guess_website(ctx, name: str, company_no: str | None = None, postcode: str | None = None) -> str | None:
    """One company (kept for callers that look up a single name)."""
    from ..http import USER_AGENT
    return guess(ctx.fetcher.client, USER_AGENT, name, company_no, postcode).site


class _Lookups:
    """What one set of lookups shares: the DNS / dead-domain cache (with its per-host gap, HOST_GAP_S - the polite
    per-host rule), the officer budget, the wide-candidates switch. Cache rows are read from the database in the
    caller's thread only (add); the workers never touch the database."""

    def __init__(self, ctx, candidates_for=None, fresh: bool = False, extra: dict | None = None):
        self.ctx, self.extra = ctx, {}
        if candidates_for is None and wide_on(ctx):      # BUG1 16 Dec: wider domain shapes (same proof rules)
            candidates_for = candidates_wide
        if candidates_for is candidates_wide:
            self.extra = {"max_fetches": WIDE_FETCHES, "deadline_s": WIDE_DEADLINE_S}
        self.extra.update(extra or {})                   # LEAD3 card A: legal_pages / a longer time box
        self.candidates_for = candidates_for
        self.officers = OfficerBudget(ctx)
        self.slug = SlugCheck(ctx) if slug_on(ctx) else None       # LEAD3 F1 (fixflags 'slug_proof')
        # fresh (LEAD3 re-look-up): no remembered dead domains / DNS answers - the rows being looked up again are
        # exactly the ones those answers turned away; the per-host gap and the DNS limit still hold, and today's
        # answers are saved as usual
        self.fresh = fresh
        try:
            self.cache = LookupCache() if fresh else LookupCache.load(ctx.db, [])
        except Exception:                                # noqa: BLE001 - the cache only saves time
            self.cache = None

    def hosts(self, it) -> list[str]:
        return [h for n in (it[0], *((it[3] or [])[:2] if len(it) > 3 else []))
                for d in (self.candidates_for or candidates)(n) for h in (d, "www." + d)]

    def add(self, items) -> None:
        """Known cache rows for these items' hosts (hosts already in memory keep their fresher answer)."""
        if self.cache is None or self.fresh:
            return
        try:
            more = LookupCache.load(self.ctx.db, [h for it in items for h in self.hosts(it)])
        except Exception:                                # noqa: BLE001
            return
        with self.cache.lock:
            for h, v in more.dns.items():
                self.cache.dns.setdefault(h, v)
            for h, v in more.dead.items():
                self.cache.dead.setdefault(h, v)

    def one(self, it) -> Guess:
        from ..http import USER_AGENT
        try:
            return guess(self.ctx.fetcher.client, USER_AGENT, it[0], it[1], it[2],
                         alt_names=tuple(it[3]) if len(it) > 3 and it[3] else (), cache=self.cache,
                         **({"candidates_for": self.candidates_for} if self.candidates_for else {}), **self.extra,
                         **({"officer_postcodes": (lambda no=it[1]: self.officers.postcodes(no))}
                            if self.officers.room and it[1] else {}),
                         **({"slug": self.slug} if self.slug is not None and self.slug.room else {}))
        except Exception as e:          # noqa: BLE001 - one odd site never stops the other lookups (ENH1)
            return Guess(None, 0, 0.0, f"lookup error ({type(e).__name__})")

    def save(self) -> None:
        self.officers.save()
        if self.cache is not None:
            try:
                self.cache.save(self.ctx.db)
                c = json.loads(self.ctx.db.kv_get("guess_cache_stats", "{}") or "{}")
                for k, v in self.cache.stats.items():
                    c[k] = c.get(k, 0) + v
                self.ctx.db.kv_set("guess_cache_stats", json.dumps(c))
            except Exception:                            # noqa: BLE001
                pass


def guess_many(ctx, items: list[tuple], workers: int = 8, candidates_for=None) -> list[Guess]:
    """Look up many (name, company_no, postcode[, previous names]) at once; results in the same order. Different
    firms are different hosts, so running them side by side stays polite to each site."""
    if not items:
        return []
    lk = _Lookups(ctx, candidates_for)
    lk.add(items)
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(items)))) as pool:
        out = list(pool.map(lk.one, items))
    lk.save()
    return out


class LookupPool:
    """LEAD3 16 Dec (BOARD BACKLOG, SOURCE1 note): a ROLLING pool of website lookups. guess_many takes a batch and
    returns when its slowest lookup is done, so each batch of 16 waits for one slow site while the other 15 workers
    sit idle (live ch_run 11:44 UTC: 351 lookups = 717 s of lookup time in a 328 s run, ~2 side by side). Here up to
    `workers` lookups are in flight, each result is handed back as soon as it arrives and a new lookup starts in its
    place. Same lookup and the same polite rules as guess_many: one shared cache with its per-host gap (no two
    workers on one host within HOST_GAP_S), robots / time box / fetch limits inside guess().

        pool = LookupPool(ctx, workers=16)
        try:
            for item, meta in work:
                if not pool.room(lambda: max_new - len(ids), handle):
                    break                       # max_new reached: no new lookups handed out
                pool.start(item, meta)
            pool.drain(handle)
        finally:
            pool.close()

    handle(meta, Guess) runs in the caller's thread (database writes stay there), inside room() / drain()."""

    def __init__(self, ctx, workers: int = 8, candidates_for=None, fresh: bool = False, extra: dict | None = None):
        self.workers = max(1, int(workers))
        self.lk = _Lookups(ctx, candidates_for, fresh, extra)
        self.exe = ThreadPoolExecutor(max_workers=self.workers)
        self.running: dict = {}             # future -> meta
        self.started = self.done = self.peak = 0
        self.t0 = time.monotonic()

    @property
    def busy(self) -> int:
        return len(self.running)

    def _collect(self, handle, block: bool) -> int:
        from concurrent.futures import FIRST_COMPLETED, wait
        if not self.running:
            return 0
        done, _ = wait(list(self.running), timeout=None if block else 0, return_when=FIRST_COMPLETED)
        for fut in done:
            meta = self.running.pop(fut)
            self.done += 1
            try:
                g = fut.result()
            except Exception as e:          # noqa: BLE001 - _Lookups.one already catches; belt and braces
                g = Guess(None, 0, 0.0, f"lookup error ({type(e).__name__})")
            handle(meta, g)
        return len(done)

    def room(self, wanted=None, handle=None) -> bool:
        """Wait until one more lookup may start: fewer than `workers` in flight AND fewer in flight than wanted()
        (the firms still wanted: never more lookups than that, as before). Finished lookups are handed to handle
        meanwhile. False when no more may start: wanted() is used up once every lookup in flight is back."""
        handle = handle or (lambda m, g: None)
        self._collect(handle, block=False)
        while True:
            want = None if wanted is None else int(wanted())
            cap = self.workers if want is None else min(self.workers, want)
            if self.busy < cap:
                return True
            if not self.running:
                return False                # nothing in flight and no firm wanted any more
            self._collect(handle, block=True)

    def start(self, item, meta=None) -> None:
        self.lk.add([item])
        self.running[self.exe.submit(self.lk.one, item)] = meta
        self.started += 1
        self.peak = max(self.peak, self.busy)

    def drain(self, handle=None) -> None:
        handle = handle or (lambda m, g: None)
        while self.running:
            self._collect(handle, block=True)

    def close(self) -> None:
        self.exe.shutdown(wait=True)
        self.lk.save()
