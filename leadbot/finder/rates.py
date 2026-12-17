"""Council business-rates (NNDR) lists of COMPANY ratepayers (B4, 16 Dec; research R1 round 9 card 2).

Many London councils publish their business-rates accounts under their FOI publication scheme ('updated quarterly';
'names of private individuals and sole traders are not included'): the ratepayer's name and the rated property's
address. A company that pays rates on an office or shop in our area is a trading firm there, and the rated address
is strong proof for the website finder (the firm's own site shows that office's postcode).

COMPANY RATEPAYERS ONLY: a row is used only when the ratepayer is a company (Ltd / Limited / LLP / PLC / CIC, the
legal name before any 't/a'); people, sole traders, partnerships, trustees / executors and bodies without such a
name are never kept or printed. Of a rated address only the postcode is used.

TERMS: each council's own page decides. A page that says the list is not for marketing = never. Barnet and Camden
already say 'not for marketing' on their registers (docs/LEAD_STRATEGY.md 5a #5): never, whatever a file says.

Read-only probe (nothing stored: throw-away cache and files, database opened read-only):
    python -m leadbot.finder.rates --probe [--files 8] [--part 1..3] [--council waltham_forest]
  1. data.gov.uk + London Datastore catalogue searches (robots.txt checked) for business-rates datasets: publisher,
     licence, the description's lines about marketing / re-use / personal data, files (our-area councils in full);
  2. each London borough's own site (Barnet and Camden never): robots.txt -> sitemaps -> business-rates / NNDR
     data or FOI pages -> on the best pages: the files linked and the page's re-use / licence / marketing sentences
     ('!!' = a possible marketing ban: never use that council);
  3. inside up to --files CSV / XLSX files (councils without a ban sentence only): the columns, rows, ratepayers
     named, company ratepayers, how many are rated in our area, how many company names carry property / estate /
     management words or repair / maintenance words, how many the finder would look up, how many we already know,
     and a few company names (companies only, never a person).
--part splits the boroughs into three runs of ~10 minutes each (the diag channel's time limit per command).

SOURCE (reads only the files a person listed after reading the council's page and re-use terms, and only for the
councils in CLEARED - Brent, Sutton, Hounslow: Open Government Licence v3.0 (R3 round 6). Each firm it gives carries
the OGL attribution line naming the council (corporate_evidence 'licence', shown with the firm in the app); 'leadbot
finder.rates --check' reads each listed file and prints what it gives, nothing stored):
  limits.yaml
    finder:
      rates:
        files:
          - {council: "<council>", url: "https://<host>/<list>.csv"}     # CSV or XLSX, <= 25 MB
          - {council: "<council>", page: "https://<host>/<foi page>", match: "all-accounts"}
            (a council with a new file each quarter: the page's current file is read)
Empty list = off. Barnet / Camden, councils not in CLEARED and non-https URLs are ignored even when listed. A row
that names a person (a title anywhere, a person beside a company, sole-trader words) is never kept (individual()). Each file is fetched
at most every 28 days (robots.txt checked, only when it changed). Kept (table rates_companies): company ratepayers
whose legal or 't/a' name is a property business's (is_property) and that pay rates in our area - the legal name, the
't/a' name and up to 3 rated postcodes; nothing else of the row. Lookups (job 'rates', find lane): Companies House
(bulk table first, then one exact-name search within the usual allowance) - ACTIVE and a corporate body, rated or
registered in London + ~1 h - then the free website finder with the RATED office postcode as its postcode proof (the
company number still counts; the 't/a' name's domains are tried too, hard proof only) -> Store.add(source='rates',
keyword 'rates:<council>') -> the normal checker (PECR, area, firm type on the firm's own site).
'leadbot finder.rates --report' (allowlisted) shows what was loaded and why rows were left.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tempfile
import time
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from urllib.parse import quote_plus, urljoin, urlparse

from . import agents, guess, keywords
from .licensing import (CATALOGUES, COUNCILS, PERSON_PREFIX, area_names, area_of, looks_like_data, ours,
                        postcode_in)
from .store import Store, name_tokens
from ..virtual_offices import is_virtual_office

SOURCE = "rates"

# ---------------------------------------------------------------- councils that are never used
# Barnet / Camden: 'not intended for marketing purposes' on their registers (lead decision, docs/LEAD_STRATEGY 5a #5).
NEVER = {"barnet": "Barnet", "camden": "Camden"}


def never(council_or_url: str | None) -> str | None:
    """'Barnet' / 'Camden' when the council name, publisher or the file's host is theirs, else None."""
    s = (council_or_url or "").lower()
    host = urlparse(s).netloc if "://" in s else ""
    for k, name in NEVER.items():
        if re.search(rf"\b{k}\b", s if not host else host.replace(".", " ")):
            return name
    return None


# ---------------------------------------------------------------- the only councils whose lists are ever read
# R3 round 6 (research/R3-round6-rates-licences.md; lead 16 Dec): these three publish their business-rates list under
# the Open Government Licence v3.0 (attribution required; Sutton: name the London Borough of Sutton). Only they are
# ever fetched - a council listed in limits finder.rates.files but not here is ignored (Waltham Forest, Croydon,
# Lewisham, Merton, Islington ...: licence unclear, not used; Barnet / Camden: never). Adding one = read its licence
# first, then add it here AND list its file in limits. 'hosts': where its listed file / page may be.
OGL = "Contains public sector information licensed under the Open Government Licence v3.0"
CLEARED = {
    "brent": {"council": "Brent", "source": "London Borough of Brent", "hosts": ("data.brent.gov.uk",)},
    "sutton": {"council": "Sutton", "source": "London Borough of Sutton", "hosts": ("www.sutton.gov.uk",)},
    "hounslow": {"council": "Hounslow", "source": "London Borough of Hounslow",
                 "hosts": ("blob.datopian.com", "data.hounslow.gov.uk")},
}


# RATES1 17 Dec: councils whose lists were looked at and NOT cleared (evidence: diag b4-rates-p1/p2/p3, b4-r6-*, b4-r8-a,
# 16 Dec). 'No ban sentence found' is not a re-use licence: a council is cleared only on an explicit OGL / re-use
# statement from the council itself. Kept here so nobody re-checks them blind; a person reads the page to change one.
NOT_CLEARED = {
    "chelmsford": "OGL on data.gov.uk, but its NDR files are http:// only (no_relief, empties) or about money owed / "
                  "owing (arrears, write-backs, credits: never used, DISTRESS) - OPEN DECISION",
    "basildon": "OGL on data.gov.uk but last published 2015, http:// links only - stale",
    "windsor and maidenhead": "OGL, but 'Business Rates Retention Update' is totals, not a ratepayer list",
    "lambeth": "data hub page is an FOI request answered 'exempt under section 31(1)' - no list, no licence",
    "waltham forest": "list readable (4,171 rows) but no licence / re-use statement found - unclear",
    "croydon": "FOI lists readable but no licence / re-use statement found - unclear",
    "islington": "publication-scheme page, no licence / re-use statement found - unclear",
    "lewisham": "no licence / re-use statement found - unclear", "merton": "no licence / re-use statement found",
    "kingston upon thames": "no list or licence found (privacy notice only)",
}
# lists about money owed or owing (arrears, write-offs / write-backs, credits, debts, insolvency): never read, whatever
# the licence - a firm's financial trouble is not a reason to contact it (RATES1 17 Dec)
DISTRESS = re.compile(r"(?i)arrear|write[\s_%20-]*(?:off|back)|\bcredits?\b|credit[\s_%20-]*(?:account|balance|data)|"
                      r"\bdebts?\b|insolven|liquidat|bailiff|enforcement|summons|liability[\s_%20-]*order")


def distress(url_or_name: str | None) -> bool:
    """True for a business-rates file / page about money owed or owing (arrears, write-backs, credits, debts ...)."""
    return bool(DISTRESS.search(str(url_or_name or "")))


def cleared(council: str | None) -> dict | None:
    """The CLEARED entry for 'Brent' / 'London Borough of Brent' / 'Brent Council', else None (any other council)."""
    k = re.sub(r"(?i)\b(?:the|london|royal|borough|of|council)\b", " ", str(council or ""))
    k = " ".join(re.sub(r"[^a-z ]+", " ", k.lower()).split())
    return CLEARED.get(k)


def attribution(council: str | None) -> str | None:
    """The OGL attribution line for a cleared council's list (stored with each firm it gave us and shown with it)."""
    c = cleared(council)
    return f"{OGL}. Source: {c['source']} (business-rates list)." if c else None


# ---------------------------------------------------------------- reading a ratepayer list
# (role, header test, header must NOT match) on the normalised header (lower case, words only)
RATE_ROLES = (
    ("ratepayer", r"rate ?payer|account (?:holder|name)|liable (?:party|person|name|ratepayer)|^liable|occupier|"
                  r"(?:company|organisation|organization|business|trading|customer|party|taxpayer|owner) name|"
                  r"^name(?: of .*)?$|^owner$",
     r"address|\bref|reference|number|\bno\b|date|post ?code|telephone|phone|e ?mail|type|description|value|relief|"
     r"status|code|period|amount|balance|credit"),
    ("postcode", r"post ?code|\bp ?code\b|\bpcode\b", r"rate ?payer|account|owner|correspondence|billing|mailing|"
                                                       r"liable|holder"),
    ("description", r"description|property type|^use$|^usage$|category|^class\b|\bscat\b|primary use",
     r"relief|exempt|reason"),
)
ADDRESS = re.compile(r"address|\baddr|^property$|premises|hereditament|location|street|^site$|^town$|^locality$")
ADDRESS_NOT = re.compile(r"rate ?payer|account|owner|correspondence|billing|mailing|liable|holder|e ?mail|web|\bref|"
                         r"reference|number|\bno\b|post ?code|description")
T_A = re.compile(r"(?i)\s*\(?\s*\b(?:t\s*/\s*as?|t\.\s*a\.?|ta|trading as)(?![a-z0-9]).*$")
COMPANY_END = re.compile(r"(?i)\b(?:ltd|limited|llp|plc|l\.l\.p\.?|cic|c\.i\.c\.?)\b\.?\s*(?:\(.*\))?\s*$")
NOT_A_COMPANY = re.compile(r"(?i)\b(?:limited partnership|executors?|trustees?|personal representatives?|"
                           r"administrators?|receivers?|liquidators?|in liquidation|in administration|"
                           r"the estate of|deceased)\b")
# words in a company's name (probe counts; the source's own filter is property_name())
PROPERTY_WORDS = re.compile(r"(?i)\b(propert(?:y|ies)|estates?|lettings?|lets|letting agents?|block|management|"
                            r"managing|residential|homes|housing|realty|real estate|leasehold|landlords?|rentals?|"
                            r"apartments?)\b")
REPAIR_WORDS = re.compile(r"(?i)\b(repairs?|maintenance|building services|facilit(?:y|ies)|fm|plumb\w*|heating|"
                          r"electric\w*|roof\w*|damp|drain\w*|glaz\w*|carpentry|joinery|decorat\w*|construction|"
                          r"builders?|refurb\w*|renovat\w*|handyman|property services|fire (?:safety|protection|"
                          r"doors?)|surveyors?)\b")
# The source's name rule: the finder's own relevance test says 'agent words' (score 3) AND the name is about
# property (letting / estate agency / property or block management ...). Plain 'X Management' / 'X Properties' /
# 'X & Co' and trades (builders, plumbers ...) are left out.
PROPERTY_CORE = re.compile(r"(?i)\b(lettings?|lets|letting agents?|estate agents?|estates|property management|"
                           r"block management|estate management|residential management|managing agents?|"
                           r"property services|leasehold|realty|real estate|housing)\b")


def norm_header(h) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", str(h or "").lower()).split())


def rate_columns(header: list) -> dict:
    """Column index per role: ratepayer, postcode, description (one each) and address (every address-like one)."""
    hs = [norm_header(h) for h in header]
    cols: dict = {}
    for role, want, avoid in RATE_ROLES:
        for i, h in enumerate(hs):
            if not h or i in cols.values():
                continue
            if re.search(want, h) and not re.search(avoid, h):
                cols[role] = i
                break
    cols["address"] = [i for i, h in enumerate(hs) if h and i not in cols.values() and ADDRESS.search(h)
                       and not ADDRESS_NOT.search(h)]
    return cols


def _looks_like_data(row: list) -> bool:
    """A row holding a postcode or a company name is a data row, never the header (a CSV with no header row must
    not have its first company taken for a column name - live: Barnet's list read 'All4agents Ltd' as a header).
    The licence-register reader uses the same test (licensing.looks_like_data)."""
    return looks_like_data(row) or any(COMPANY_END.search(str(c or "").strip()) for c in row)


def header_row(rows: list) -> int | None:
    """The first row (of the first 15) that names a ratepayer column and is not a data row."""
    for i, r in enumerate(rows[:15]):
        if r and "ratepayer" in rate_columns(r) and not _looks_like_data(r):
            return i
    return None


# Lead 16 Dec (OGL lists): 'never a person's name - drop any row that looks like an individual even if the council left
# it in'. Beyond 'Mr J Smith' at the start: a title anywhere ('Acme Ltd (Mr J Smith)'), a person joined to a company
# ('John Smith & Acme Ltd', 'Smith, John and Acme Ltd'), sole-trader words. A company named after a person ('John Smith
# Ltd', 'J Smith & Sons Ltd') is a company and stays.
PERSON_ANYWHERE = re.compile(r"(?i)(?:^|[\s(\[,&/;+-])(?:mr|mrs|ms|miss|mx|dr|prof|sir|dame|lady|lord|rev|revd)\b\.?\s+"
                             r"[a-z]")
PERSON_WORDS = re.compile(r"(?i)\b(?:sole ?traders?|self[- ]?employed|private individuals?|in (?:his|her) own right|"
                          r"and others|& others|n[eé]e)\b")
JOINT = re.compile(r"(?i)\s+(?:&|and|\+)\s+|\s*[,;/]\s*")
FIRM_TAIL = {"co", "company", "son", "sons", "daughter", "daughters", "partner", "partners", "associates", "brothers",
             "bros", "family", "colleagues"}
NAME_NOT_PERSON = agents._BUSINESS | FIRM_TAIL | {"ltd", "limited", "llp", "plc", "cic", "l", "p", "c", "i", "uk",
                                                   "london", "group", "holdings", "the", "of", "international",
                                                   "services", "trading", "enterprises", "solutions"}


def person_like(part: str | None) -> bool:
    """Two to four plain words and nothing that makes it a business ('John Smith', 'Smith, J', 'J A Smith'; not
    'Fixit Repairs' - a trade / property / agency word)."""
    p = str(part or "")
    if re.search(r"\d", p):
        return False
    toks = re.sub(r"[^a-z ]", " ", p.lower()).split()
    if not 2 <= len(toks) <= 4 or set(toks) & NAME_NOT_PERSON:
        return False
    # guess.relevance: 1 = a neutral name; 0 = another trade, 2+ = property / agency words (a business either way)
    return not (PROPERTY_WORDS.search(p) or REPAIR_WORDS.search(p) or guess.relevance(p)[0] != 1)


def individual(name: str | None) -> bool:
    """The row names a person (alone or beside a company): never kept, never printed."""
    n = " ".join(str(name or "").split())
    if not n or PERSON_PREFIX.match(n) or PERSON_ANYWHERE.search(n) or PERSON_WORDS.search(n):
        return True
    legal = T_A.sub("", n).strip(" ,;-")
    parts = JOINT.split(legal)
    if len(parts) >= 2:
        right = COMPANY_END.sub("", parts[-1]).strip(" ,;-")
        rtoks = re.sub(r"[^a-z ]", " ", right.lower()).split()
        left = legal[:legal.rfind(parts[-1])].strip(" ,;&+/-")
        left = re.sub(r"(?i)\s+(?:and)$", "", left)
        if rtoks and not set(rtoks) <= FIRM_TAIL and person_like(left):
            return True                                  # 'John Smith & Acme Ltd': a person beside a company
    return False


def legal_name(name: str | None) -> str | None:
    """The company's legal name when the ratepayer is a company: Ltd / Limited / LLP / PLC / CIC at the end of the
    name (the part before any 't/a ...'). None for people, sole traders, partnerships, trustees, executors, a row
    naming a person beside a company (individual()) and anything without such an ending."""
    n = " ".join(str(name or "").split())
    if not n or len(n) > 200 or individual(n):
        return None
    legal = T_A.sub("", n).strip(" ,;-")
    if not legal or NOT_A_COMPANY.search(legal) or not COMPANY_END.search(legal):
        return None
    return legal[:160]


def trading_name(name: str | None) -> str | None:
    """The 't/a ...' part of a ratepayer's name (the name the firm's own site most likely shows), else None - and None
    when it reads like a person's name ('Acme Ltd t/a John Smith': the company is kept, the person's name never)."""
    m = T_A.search(" ".join(str(name or "").split()))
    if not m:
        return None
    t = re.sub(r"(?i)^\s*\(?\s*(?:t\s*/\s*as?|t\.\s*a\.?|ta|trading as)\s*[:.-]?\s*", "", m.group(0)).strip(" ()-,;")
    if not t or person_like(t) or individual(t):
        return None
    return t[:120]


def property_name(legal: str | None) -> bool:
    """The finder looks this company up: a property business by its name (see PROPERTY_CORE)."""
    if not legal or not PROPERTY_CORE.search(legal):
        return False
    return guess.relevance(legal)[0] >= 3


# Lead 16 Dec (task 3): measured before shipping - names the rule above leaves out that may still be property firms.
#   'property_agency'   'X Property Consultants / Solutions / Partners / Link / First / HQ Ltd'
#   'property'          'X Property Ltd' / 'X Property Group Ltd' (singular 'property', a plain name otherwise;
#                       listing it includes property_agency)
#   'properties_mgmt'   'X Properties' + a management word ('X Properties Management Ltd')
# Never: holding / investment / development / finance vehicles, numbered SPVs, other trades. OFF unless listed in limits
# finder.rates.loose_names (the probe's --names shows how many each adds and sample names first).
LOOSE_PROPERTY = re.compile(r"(?i)\bproperty\b")
LOOSE_PROPERTIES = re.compile(r"(?i)\bproperties\b")
LOOSE_MGMT = re.compile(r"(?i)\b(?:management|managing|manage|managed|lettings?|block)\b")
LOOSE_NOT = re.compile(r"(?i)\b(?:holdings?|investments?|investors?|nominees?|developments?|developers?|capital|"
                       r"finance|financial|ventures?|trading|spv|assets?|portfolio|fund|trust|no\.? ?\d+|\d+)\b")
# Measured 16 Dec (diag b4-r6-c, Waltham Forest + Croydon): 'property' adds ~20 names a council, about a third of them
# agencies / consultancies (Property First, Property HQ, Property Link (E17), Sterling Property Consultants, Portland
# Property Solutions ...), the rest street-named landlord vehicles (Grove Road Property), FM, deal sourcing or unclear
# -> the narrower 'property_agency' (property + an agency / consultancy word) is the one worth switching on.
AGENCY_WORDS = re.compile(r"(?i)\b(?:consultan\w*|solutions|partners?|link|first|hq|agents?|agency|centre|center|"
                          r"hub|shop|direct|plus|network|experts?|specialists?|professionals?)\b")
LOOSE_KINDS = ("property_agency", "property", "properties_mgmt")


def loose_kind(name: str | None) -> str | None:
    """'property' / 'properties_mgmt' for a name the strict rule leaves out but a looser one would take, else None."""
    n = " ".join(str(name or "").split())
    if not n or property_name(n) or LOOSE_NOT.search(n) or guess.HARD_TRADE.search(guess.LEGAL.sub(" ", n)):
        return None
    if guess.SPV_ALWAYS.search(guess.LEGAL.sub(" ", n)) and not LOOSE_MGMT.search(n):
        return None
    if LOOSE_PROPERTIES.search(n):
        return "properties_mgmt" if LOOSE_MGMT.search(n) else None
    if LOOSE_PROPERTY.search(n) and guess.relevance(n)[0] > 0:
        if re.search(r"(?i)\b(?:sourcing|facilit\w*|photo\w*|pictures?)\b", n) or guess._STREET_WORD.search(n):
            return None                                  # deal sourcers, FM, photographers, street-named vehicles
        return "property_agency" if AGENCY_WORDS.search(n) else "property"
    return None


def is_property(rec: dict, loose=()) -> bool:
    """A company ratepayer the finder looks up: its legal or trading name is a property business's (plus the loose
    kinds a person switched on in limits finder.rates.loose_names)."""
    if property_name(rec.get("name")) or property_name(rec.get("trading")):
        return True
    if not loose:
        return False
    for n in (rec.get("name"), rec.get("trading")):
        k = loose_kind(n) if n else None
        if k and (k in loose or (k == "property_agency" and "property" in loose)):     # 'property' includes agencies
            return True
    return False


def loose_names(ctx) -> tuple:
    try:
        v = ctx.limits.get("finder", "rates", "loose_names", default=()) or ()
    except Exception:                                    # noqa: BLE001
        v = ()
    return tuple(x for x in v if x in LOOSE_KINDS) if isinstance(v, (list, tuple)) else ()


def sheets_of(rows) -> list[list]:
    """rsh.rows_of yields None between the sheets of a workbook: one list of rows per sheet."""
    out, cur = [], []
    for r in rows:
        if r is None:
            if cur:
                out.append(cur)
            cur = []
        else:
            cur.append(r)
    if cur:
        out.append(cur)
    return out


def ratepayers_in(rows, known=None) -> tuple[list[dict], dict]:
    """Rows of a business-rates list -> [{name, postcodes, desc}] for every COMPANY ratepayer (one per legal name, up
    to 3 rated postcodes) and counts. People / sole traders are counted as 'not companies' and nothing else.
    known: normalised names we already have (Store.norm_name) for the 'already known' count."""
    st = {"rows": 0, "named": 0, "companies": 0, "not_companies": 0, "in_area": 0, "no_postcode": 0,
          "property_words": 0, "property_words_in_area": 0, "repair_words": 0, "repair_words_in_area": 0,
          "finder_names": 0, "finder_names_in_area": 0, "known": 0, "sheets": 0, "columns": None, "header": None}
    out: dict[str, dict] = {}
    for sheet in sheets_of(rows):
        h = header_row(sheet)
        if h is None:
            continue
        st["sheets"] += 1
        cols = rate_columns(sheet[h])
        if st["columns"] is None:
            st["header"] = [str(x or "")[:40] for x in sheet[h] if str(x or "").strip()][:20]
            st["columns"] = {k: (sheet[h][v] if not isinstance(v, list) else [sheet[h][i] for i in v][:4])
                             for k, v in cols.items() if v or v == 0}

        def cell(r, i):
            v = r[i] if i is not None and i < len(r) else ""
            return str(v if v is not None else "").strip()
        for r in sheet[h + 1:]:
            if not r or not any(str(x or "").strip() for x in r):
                continue
            st["rows"] += 1
            name = " ".join(cell(r, cols.get("ratepayer")).split())
            if not name:
                continue
            st["named"] += 1
            legal = legal_name(name)
            if not legal:
                st["not_companies"] += 1
                continue
            st["companies"] += 1
            pc = postcode_in(cell(r, cols.get("postcode"))) or \
                postcode_in(" ".join(cell(r, i) for i in cols.get("address") or []))
            inside = area_of(pc) in guess.OUR_AREAS
            st["in_area"] += inside
            st["no_postcode"] += pc is None
            key = " ".join(name_tokens(legal))
            if not key:
                continue
            first = key not in out
            if first:
                out[key] = {"name": legal, "trading": trading_name(name), "postcodes": [],
                            "desc": cell(r, cols.get("description"))[:60] or None, "in_area": False}
            rec = out[key]
            both = " ".join(x for x in (legal, rec["trading"]) if x)
            if pc and pc not in rec["postcodes"] and len(rec["postcodes"]) < 3:
                rec["postcodes"].append(pc)
            if inside and not rec["in_area"]:
                rec["in_area"] = True
                for k, test in (("property_words", PROPERTY_WORDS.search(both)),
                                ("repair_words", REPAIR_WORDS.search(both)), ("finder_names", is_property(rec))):
                    st[f"{k}_in_area"] += bool(test)
            if first:
                for k, test in (("property_words", PROPERTY_WORDS.search(both)),
                                ("repair_words", REPAIR_WORDS.search(both)), ("finder_names", is_property(rec))):
                    st[k] += bool(test)
                if known is not None and (Store.norm_name(legal) or "") in known:
                    st["known"] += 1
    if not st["sheets"]:
        st["no_header"] = 1
    return list(out.values()), st


# ---------------------------------------------------------------- the source (OFF: no file listed)
MAX_FILE = 25_000_000
EVERY_DAYS = 28
BATCH = 24
FIRM_TYPE = "letting / estate / property firm (council business-rates list)"
SCHEMA = """
CREATE TABLE IF NOT EXISTS rates_companies (
  council TEXT NOT NULL,
  name_key TEXT NOT NULL,           -- the legal name's tokens (Companies House bulk table key)
  name TEXT NOT NULL,               -- the company's legal name as the list gives it (companies only, never a person)
  trading TEXT,                     -- its 't/a' name, if the list gives one
  postcodes TEXT,                   -- json: up to 3 postcodes of the properties it pays rates on (nothing else of them)
  first_seen TEXT,
  last_seen TEXT,
  state TEXT NOT NULL DEFAULT 'new', -- new | done | out
  result TEXT,
  company_no TEXT,
  firm_id INTEGER,
  done_at TEXT,
  PRIMARY KEY (council, name_key)
);
"""


def ensure_table(ctx) -> None:
    ctx.db.executescript(SCHEMA)


def files(ctx) -> list[dict]:
    """The council files a person cleared after reading the council's page and re-use terms: limits
    finder.rates.files [{council, url (https CSV / XLSX)}] or [{council, page (https), match}] - a council that
    publishes a new file every quarter under a new address (Croydon: .../2026-06/all-accounts-...-q1.xlsx) is listed
    by its page, and each refresh reads the page's current file (the first link matching `match`, else the best-ranked
    CSV / XLSX). Empty = the source is OFF. Only the CLEARED councils (OGL v3.0), each on its own hosts; Barnet /
    Camden (by council name, file or page host), any other council and anything that is not https are ignored."""
    try:
        listed = ctx.limits.get("finder", "rates", "files", default=()) or ()
    except Exception:                                    # noqa: BLE001 - no limits: off
        listed = ()
    out = []
    for f in listed if isinstance(listed, (list, tuple)) else ():
        if not isinstance(f, Mapping) or not f.get("council"):
            continue
        url, page = str(f.get("url") or ""), str(f.get("page") or "")
        where = url or page
        if not where.lower().startswith("https://") or never(str(f["council"])) or never(where) or distress(where):
            continue
        c = cleared(str(f["council"]))
        if not c or urlparse(where).hostname not in c["hosts"]:
            continue                                     # not a cleared council, or not its own file / page
        out.append({"council": c["council"], "url": url, "page": "" if url else page,
                    "match": str(f.get("match") or "")[:80] or None, "attribution": attribution(c["council"])})
    return out


def _pace(fetcher, url: str) -> None:
    """The polite fetcher's per-host gap before a file download too (page and file are often on one host)."""
    wait = getattr(fetcher, "_wait", None)
    if callable(wait):
        wait(urlparse(url).netloc)


def page_file(fetcher, f: dict) -> tuple[str | None, str | None, list]:
    """(the file's address, why not, the page's file links): as listed, or the current one on the council's page
    (polite fetcher: robots, delay)."""
    if f["url"]:
        return f["url"], None, []
    if not fetcher.allowed(f["page"]):
        return None, "robots.txt disallows the page", []
    pg = fetcher.get(f["page"], use_cache=False)
    if not pg.ok:
        return None, f"page {pg.error or pg.block_why or pg.status}", []
    links = links_on(pg.text, pg.final_url)
    u = pick_file([(a, t) for a, t in links if not distress(a) and not distress(t)], f["match"])
    if not u or never(u) or not u.lower().startswith("https://") or distress(u):
        return None, "no matching file on the page", links
    return u, None, links


def _resolve(ctx, f: dict) -> str | None:
    u, why, _ = page_file(ctx.fetcher, f)
    if why:
        ctx.db.log_event("source_error", source=SOURCE, data={"error": why, "council": f["council"]})
    return u


def enabled(ctx) -> bool:
    return bool(files(ctx))


def _key(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()[:16]


def load_rows(ctx, council: str, rows, today: date | None = None) -> dict:
    """A list's rows -> rates_companies: company ratepayers whose legal or trading name is a property business's
    (is_property) and that pay rates on a property in our area (or the list gives no postcode). Counts back."""
    ensure_table(ctx)
    comps, st = ratepayers_in(rows)
    loose = loose_names(ctx)
    stamp = (today or ctx.now().date()).isoformat()
    kept = new = 0
    with ctx.db.transaction():
        for c in comps:
            if not is_property(c, loose) or (c["postcodes"] and not c["in_area"]):
                continue
            key = " ".join(name_tokens(c["name"]))
            if not key:
                continue
            kept += 1
            if not ctx.db.one("SELECT 1 FROM rates_companies WHERE council=? AND name_key=?", (council, key)):
                new += 1
            pcs = [p for p in c["postcodes"] if area_of(p) in guess.OUR_AREAS] or c["postcodes"]
            ctx.db.execute("INSERT INTO rates_companies(council, name_key, name, trading, postcodes, first_seen, "
                           "last_seen) VALUES (?,?,?,?,?,?,?) ON CONFLICT(council, name_key) DO UPDATE SET "
                           "last_seen=excluded.last_seen, postcodes=excluded.postcodes, "
                           "trading=COALESCE(rates_companies.trading, excluded.trading)",
                           (council, key, c["name"], c.get("trading"), json.dumps(pcs[:3]), stamp, stamp))
    out = {"council": council, "rows": st.get("rows", 0), "companies": len(comps), "kept": kept, "new": new}
    if st.get("no_header"):
        out["error"] = "no ratepayer column found"
    return out


def _follow(ctx, f: dict, url: str, dest: Path) -> str | None:
    """A download that is a data-portal page (Datopian / CKAN resource page), not the file: the file it links (the
    newest matching `match`, else the best-ranked CSV / XLSX) - one level only, never Barnet / Camden, https only."""
    inner = [x for x in links_on(dest.read_text(errors="replace"), url) if x[0] != url]
    nxt = pick_file(inner, f["match"]) or pick_file(inner)
    if not nxt or never(nxt) or not nxt.lower().startswith("https://"):
        return None
    return nxt


def refresh(ctx, force: bool = False) -> list[dict]:
    """Each cleared file at most every EVERY_DAYS days (robots.txt checked), loaded only when it changed."""
    from .rsh import fetch_file, rows_of
    today = ctx.now().date()
    done = []
    work = Path(ctx.settings.data_dir) / "rates"
    work.mkdir(parents=True, exist_ok=True)
    for f in files(ctx):
        k = _key(f["url"] or f["page"])
        last = ctx.db.kv_get(f"rates_checked:{k}")
        if not force and last:
            try:
                if (today - date.fromisoformat(last)).days < EVERY_DAYS:
                    continue
            except ValueError:
                pass
        ctx.db.kv_set(f"rates_checked:{k}", today.isoformat())
        url = _resolve(ctx, f)
        dest = work / f"{k}.dat"
        kind = res = None
        for step in range(2):                            # the file, or a portal page and the file it links
            if not url:
                break
            if not ctx.fetcher.allowed(url):
                ctx.db.log_event("source_error", source=SOURCE, data={"error": "robots.txt disallows",
                                                                      "council": f["council"]})
                url = None
                break
            headers = {}
            if ctx.db.kv_get(f"rates_etag:{k}") and ctx.db.kv_get(f"rates_file:{k}") == url:
                headers["If-None-Match"] = ctx.db.kv_get(f"rates_etag:{k}")
            _pace(ctx.fetcher, url)
            res, hdr = fetch_file(ctx.fetcher.client, url, dest, headers)
            if res != "ok":
                break
            kind = file_kind(dest.read_bytes()[:1024])
            if kind != "html" or step:
                break
            nxt = _follow(ctx, f, url, dest)
            if not nxt:
                break
            url = nxt
        if not url or res == "same":
            continue
        if res != "ok":
            ctx.db.log_event("source_error", source=SOURCE, data={"error": res, "council": f["council"]})
            continue
        ctx.db.kv_set(f"rates_etag:{k}", hdr.get("etag", ""))
        ctx.db.kv_set(f"rates_file:{k}", url)
        if kind not in ("csv", "xlsx"):
            ctx.db.log_event("source_error", source=SOURCE, data={"error": f"not a CSV / XLSX file ({kind})",
                                                                  "council": f["council"]})
            continue
        if kind == "csv":
            plain_text(dest)
        try:
            rows = list(rows_of(dest))
        except Exception as e:                           # noqa: BLE001 - an odd file never stops the others
            ctx.db.log_event("source_error", source=SOURCE, data={"error": f"not readable ({type(e).__name__})",
                                                                  "council": f["council"]})
            continue
        st = load_rows(ctx, f["council"], rows, today)
        ctx.db.log_event("rates_load", source=SOURCE, data={**st, "file": url[:300], "attribution": f["attribution"]})
        done.append(st)
    return done


def _done(ctx, r, result: str, state: str = "done", company_no: str | None = None, firm_id: int | None = None):
    ctx.db.execute("UPDATE rates_companies SET state=?, result=?, company_no=COALESCE(?, company_no), "
                   "firm_id=COALESCE(?, firm_id), done_at=datetime('now') WHERE council=? AND name_key=?",
                   (state, result, company_no, firm_id, r["council"], r["name_key"]))


def proof_postcode(rated: list[str], registered: str | None) -> str | None:
    """The postcode the website finder looks for on the firm's own site: the office it pays rates on (in our area,
    not a virtual office), else its registered office."""
    for pc in rated or []:
        if area_of(pc) in guess.OUR_AREAS and not is_virtual_office(pc):
            return pc
    return registered


def discover(ctx, store: Store, max_new: int, budget_s: float = 300.0) -> tuple[list[int], dict]:
    """Bounded by max_new firms and budget_s seconds. Rows stay 'new' when Companies House can't be asked."""
    from ..checker import apis
    from .rsh import _bulk, ch_exact
    ensure_table(ctx)
    t0 = time.monotonic()
    workers = int(ctx.tunables.get("finder", "guess_workers", default=8) or 8)
    ids: list[int] = []
    stats = {"looked_at": 0, "bulk": 0, "ch_matched": 0, "outside_area": 0, "guessed": 0, "added": 0}
    stop = False
    while not stop and len(ids) < max_new and not store.halt and time.monotonic() - t0 < budget_s:
        rows = ctx.db.all("SELECT * FROM rates_companies WHERE state='new' ORDER BY first_seen, council, name_key "
                          "LIMIT ?", (BATCH,))
        if not rows:
            break
        todo = []
        for r in rows:
            stats["looked_at"] += 1
            if not cleared(r["council"]):
                _done(ctx, r, "council's list not cleared for re-use (licence)", "out")
                continue
            names = [n for n in (r["name"], r["trading"]) if n]
            if any(store.name_blocked(n) for n in names):
                _done(ctx, r, "name on the do-not-contact / client / chain list")
                continue
            if any(store.known_name(n) for n in names):
                _done(ctx, r, "already a firm we know (same name)")
                continue
            try:
                rated = [p for p in json.loads(r["postcodes"] or "[]") if p]
            except ValueError:
                rated = []
            hit = _bulk(ctx, r["name_key"])
            if hit is not None:
                rec = {"name": hit["name"], "no": hit["company_no"], "postcode": hit["postcode"]}
                stats["bulk"] += 1
            else:
                co = ch_exact(ctx, store, r["name"])
                if co is None:                            # no key / allowance used: the rest waits for the next run
                    stop = True
                    break
                if not co:
                    _done(ctx, r, "no Companies House company with this exact name")
                    continue
                if (co.get("company_status") or "") != "active":
                    _done(ctx, r, f"Companies House: {co.get('company_status') or 'not active'}",
                          company_no=co.get("company_number"))
                    continue
                if (co.get("company_type") or "") not in apis.CORPORATE_TYPES:
                    _done(ctx, r, f"not a corporate body at Companies House ({co.get('company_type')})",
                          company_no=co.get("company_number"))
                    continue
                addr = co.get("address") or {}
                rec = {"name": co.get("title") or r["name"], "no": co.get("company_number"),
                       "postcode": (addr.get("postal_code") or "").upper() or None}
                stats["ch_matched"] += 1
            if not any(area_of(p) in guess.OUR_AREAS for p in rated + [rec["postcode"]]):
                _done(ctx, r, f"rated and registered outside our area ({area_of(rec['postcode']) or 'no postcode'})",
                      "out", rec["no"])
                stats["outside_area"] += 1
                continue
            if rec["no"] and ctx.db.one("SELECT 1 FROM firms WHERE company_no=?", (rec["no"],)):
                _done(ctx, r, "already a firm we know (same company number)", company_no=rec["no"])
                continue
            rec["proof_pc"] = proof_postcode(rated, rec["postcode"])
            todo.append((r, rec))
        if not todo:
            continue
        items = [(rec["name"], rec["no"], rec["proof_pc"], [r["trading"]] if r["trading"] else [])
                 for r, rec in todo]
        results = guess.guess_many(ctx, items, workers=workers)
        for (r, rec), g in zip(todo, results):
            if not g.site:
                _done(ctx, r, f"no website found ({g.reason})", company_no=rec["no"])
                continue
            if (g.hints or {}).get("captcha"):
                _done(ctx, r, "website loads a CAPTCHA everywhere", company_no=rec["no"])
                continue
            stats["guessed"] += 1
            kw = f"rates:{r['council']}"
            kw_id = keywords.ensure(ctx, kw, SOURCE, "core", area_of(rec["proof_pc"]))
            fid = store.add(name=rec["name"], website=g.site, source=SOURCE, keyword=kw, segment="core",
                            firm_type=FIRM_TYPE, postcode=rec["postcode"], company_no=rec["no"],
                            hints=dict(g.hints or {}),
                            evidence={"proof": g.proof, "how": g.reason, "rated_postcode": rec["proof_pc"],
                                      "register": f"{r['council']} business-rates list (company ratepayer)",
                                      "licence": attribution(r["council"])})
            if fid:
                ids.append(fid)
                stats["added"] += 1
                ctx.db.execute("UPDATE keywords SET found=found+1 WHERE id=?", (kw_id,))
                _done(ctx, r, "added as a firm (checker next)", company_no=rec["no"], firm_id=fid)
            else:
                _done(ctx, r, "website already known / in contact history / duplicate name", company_no=rec["no"])
    stats["seconds"] = round(time.monotonic() - t0, 1)
    stats["left"] = ctx.db.scalar("SELECT COUNT(*) FROM rates_companies WHERE state='new'", default=0)
    ctx.db.log_event("rates_run", source=SOURCE, data=stats)
    return ids, stats


def run(ctx, max_new: int = 80) -> dict:
    out: dict = {"enabled": enabled(ctx)}
    if ctx.paused or not out["enabled"]:
        return out
    try:
        out["loaded"] = refresh(ctx)
    except Exception as e:                               # a failed download never stops the lookups
        ctx.db.log_event("source_error", source=SOURCE, data={"error": type(e).__name__, "msg": str(e)[:200]})
    _, out["lookups"] = discover(ctx, Store(ctx), max_new)
    return out


def pending(ctx) -> bool:
    if not enabled(ctx):
        return False
    try:
        return bool(ctx.db.scalar("SELECT COUNT(*) FROM rates_companies WHERE state='new'", default=0))
    except Exception:                                    # noqa: BLE001 - no table yet: the first run loads it
        return True


def report(db) -> str:
    lines = ["Council business-rates lists (company ratepayers with property names)"]
    try:
        seen = set()
        for r in db.all("SELECT council, state, COUNT(*) n FROM rates_companies GROUP BY council, state "
                        "ORDER BY council"):
            if r["council"] not in seen and attribution(r["council"]):
                seen.add(r["council"])
                lines.append(f"  {r['council']} - {attribution(r['council'])}")
            lines.append(f"  {r['council']}: {r['state']} {r['n']}")
        for r in db.all("SELECT result, COUNT(*) n FROM rates_companies WHERE result IS NOT NULL GROUP BY result "
                        "ORDER BY n DESC LIMIT 8"):
            lines.append(f"    {r['result']}: {r['n']}")
        st = db.all("SELECT status, COUNT(*) n FROM firms WHERE source=? GROUP BY status ORDER BY n DESC", (SOURCE,))
        lines.append("  firms added: " + (" · ".join(f"{r['status']} {r['n']}" for r in st) or "none"))
    except Exception:                                    # noqa: BLE001 - table not created yet
        lines.append("  nothing yet (OFF until a council's file is listed in limits finder.rates.files)")
    return "\n".join(lines)


# ---------------------------------------------------------------- read-only probe
QUERIES =("business rates", "NNDR", "non-domestic rates", "business rates accounts", "ratepayers")
RATES_TITLE = re.compile(r"(?i)business ?rates|nndr|non.?domestic rat|rate ?payers?|rateable")
RATES_PAGE = re.compile(r"(?i)business-?rates|nndr|non-?domestic")
RATES_PAGE2 = re.compile(r"(?i)foi|freedom|publish|publication|data|list|ratepayer|account|credit|transparen|open|"
                         r"information|download|propert|register|disclos")
PAGE_MINUS = re.compile(r"(?i)pay|relief|discount|exempt|grant|covid|apply|appeal|bill|direct-?debit|small-business|"
                        r"hardship|retail|revaluation|contact|moving|privacy|form")
FILE_LINK = re.compile(r"(?i)\.(csv|xlsx|xls|ods|pdf|json)(?:$|\?)")
READABLE = re.compile(r"(?i)\.(csv|xlsx)(?:$|\?)")
# B4 live (diag b4-rates-p1): Brent's FOI page publishes quarterly reports but no link ends in .csv / .xlsx - links
# like /media/123/download with 'Business rates accounts (XLSX, 1MB)' as their text count too
FILE_TEXT = re.compile(r"(?i)\b(?:csv|xlsx|excel|spreadsheet)\b")
FILE_PATH = re.compile(r"(?i)/(?:media|download|downloads|documents?|files?|asset)s?/|/download(?:$|\?)")
# Croydon publishes 'all accounts', 'new accounts' and 'empty properties': the whole list first
FILE_RANK = (re.compile(r"(?i)\ball\b.*account|account.*\ball\b|ratepayers?|full list|nndr list|rates list"),
             re.compile(r"(?i)account|list|occupied|business rates|nndr"),
             re.compile(r"(?i)new\b|credit|empty|empties|relief"))


# Havering / Harrow (live b4-rates-p2): councils on the Jadu CMS link a download page /downloads/download/<n>/... and
# the file itself /downloads/file/<n>/... - no file ending, and the link text rarely says 'CSV'
JADU = re.compile(r"(?i)/downloads/(?:download|file)/\d+")


def file_link(url: str, text: str) -> bool:
    """A link to a data file: a file ending, a council download path, or a download path whose text names a
    spreadsheet."""
    return bool(FILE_LINK.search(url)) or bool(JADU.search(url)) or \
        (bool(FILE_TEXT.search(text or "")) and bool(FILE_PATH.search(url)))


def readable_link(url: str, text: str) -> bool:
    """A file we can look inside (CSV / XLSX): by its ending, else by the link text saying so (not XLS / PDF)."""
    if READABLE.search(url):
        return True
    if FILE_LINK.search(url):
        return False
    t = text or ""
    if re.search(r"(?i)\b(?:pdf|xls)\b(?!x)", t):
        return False
    return bool(re.search(r"(?i)\b(?:csv|xlsx)\b", t)) or (bool(JADU.search(url)) and bool(
        re.search(r"(?i)rates|nndr|liabilit|account|ratepayer", url + " " + t)))


MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov",
                                      "dec"), 1)}


def recency(url: str, text: str) -> tuple[int, int]:
    """(year, month) of the newest date a link's address or text names - quarterly / monthly lists: newest first
    (live b4-r6-c: Islington's 2022 'business rates list' was read before its June 2026 file)."""
    from urllib.parse import unquote
    both = unquote(f"{url} {text}").lower()
    best = (0, 0)
    for m in re.finditer(r"(?<!\d)(20[1-3]\d)[-_/ .]?(0[1-9]|1[0-2])(?!\d)", both):          # 2026-06, 202606
        best = max(best, (int(m.group(1)), int(m.group(2))))
    for m in re.finditer(r"(?<!\d)(\d{1,2})[./_-](\d{1,2})[./_-](20[1-3]\d)(?!\d)", both):   # 30.09.2024, 31_10_2026
        if 1 <= int(m.group(2)) <= 12:
            best = max(best, (int(m.group(3)), int(m.group(2))))
    for m in re.finditer(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?[\s_%20-]*(?:\d{1,2}[\s_-]*)?"
                         r"(20[1-3]\d)\b", both):
        best = max(best, (int(m.group(2)), MONTHS[m.group(1)]))
    for m in re.finditer(r"\bq([1-4])[\s_-]*(20[1-3]\d)\b|\b(20[1-3]\d)[\s_-]*q([1-4])\b", both):
        y, q = (m.group(2), m.group(1)) if m.group(1) else (m.group(3), m.group(4))
        best = max(best, (int(y), int(q) * 3))
    if best == (0, 0):
        years = [int(y) for y in re.findall(r"(?<!\d)(20[1-3]\d)(?!\d)", both)]
        best = (max(years), 0) if years else best
    return best


def order_files(links: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Readable links, newest first, then the whole list before new accounts / empties."""
    ok = [x for x in links if readable_link(x[0], x[1])]
    return sorted(ok, key=lambda x: (tuple(-v for v in recency(x[0], x[1])), link_rank(x[0], x[1])))


def link_rank(url: str, text: str) -> int:
    both = f"{url} {text}"
    for i, rx in enumerate(FILE_RANK):
        if rx.search(both):
            return i
    return len(FILE_RANK)


def links_on(html: str, base: str) -> list[tuple[str, str]]:
    """(url, link text) of every data-file link on a page."""
    from bs4 import BeautifulSoup
    out: list[tuple[str, str]] = []
    for a in BeautifulSoup(html or "", "lxml").find_all("a", href=True):
        fu = urljoin(base, a["href"])
        t = " ".join(a.get_text(" ").split())[:80]
        if fu.startswith("http") and file_link(fu, t) and fu not in [x for x, _ in out]:
            out.append((fu, t))
    return out


def pick_file(links: list[tuple[str, str]], match: str | None = None) -> str | None:
    """The file to read from a council page: the NEWEST link matching `match` (a person's pattern, e.g.
    'all-accounts'; Brent's dataset keeps every quarter: NNDR_Brent_31_10_2026.xlsx before ..._31_07_2026), CSV /
    XLSX before other files, else the best-ranked readable one (the whole list before new accounts / empties)."""
    from urllib.parse import unquote
    if match:
        try:
            rx = re.compile(match, re.I)
        except re.error:
            return None
        hits = [(i, u, t) for i, (u, t) in enumerate(links) if rx.search(u) or rx.search(unquote(u)) or rx.search(t)]
        hits.sort(key=lambda x: (tuple(-v for v in recency(x[1], x[2])), not readable_link(x[1], x[2]), x[0]))
        return hits[0][1] if hits else None
    ok = order_files(links)
    return ok[0][0] if ok else None


HINT = re.compile(r"(?i)report|data|download|quarter|list|spreadsheet|published|foi")


def hint_links(html: str, base: str) -> list[tuple[str, str]]:
    """Same-site links (not files) whose text suggests the reports are behind them - shown when a business-rates page
    links no file (live: Brent says it publishes quarterly reports; release 6 found no file link on its page)."""
    from bs4 import BeautifulSoup
    host = urlparse(base).netloc
    out: list[tuple[str, str]] = []
    for a in BeautifulSoup(html or "", "lxml").find_all("a", href=True):
        u = urljoin(base, a["href"])
        t = " ".join(a.get_text(" ").split())[:80]
        if urlparse(u).netloc == host and HINT.search(t) and RATES_PAGE2.search(u + " " + t) and u != base \
                and u not in [x for x, _ in out]:
            out.append((u, t))
    return out


def file_kind(head: bytes) -> str:
    """What a download really is: xlsx | xls (old binary Excel) | html (a portal page, not the file) | pdf | csv."""
    h = head.lstrip()[:600].lower()
    if head[:2] == b"PK":
        return "xlsx"
    if head[:4] == b"\xd0\xcf\x11\xe0":
        return "xls"
    if head[:4] == b"%PDF":
        return "pdf"
    if h.startswith((b"<!doctype html", b"<html")) or b"<html" in h[:200]:
        return "html"
    return "csv"


def plain_text(dest: Path) -> None:
    """A CSV saved as UTF-16 (SharePoint / Excel 'Unicode text') is rewritten as UTF-8 so the columns can be read (live
    b4-rates-p2: Islington's quarterly CSVs showed no recognisable column)."""
    head = dest.read_bytes()[:4000]
    if head[:2] in (b"\xff\xfe", b"\xfe\xff") or (head and head.count(b"\x00") > len(head) // 4):
        enc = "utf-16" if head[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-16-le" if head[1:2] == b"\x00"
                                                                         else "utf-16-be")
        dest.write_text(dest.read_bytes().decode(enc, errors="replace"), encoding="utf-8")


def header_like(row: list) -> list[str] | None:
    """A first row that can only be column names (no digit, no postcode, no company name): shown when no ratepayer
    column was recognised, so the lead can see what the file calls it. A row that could be data is never shown."""
    cells = [str(c or "").strip() for c in row or []]
    if not cells or any(re.search(r"\d", c) or len(c) > 40 for c in cells) or _looks_like_data(cells):
        return None
    return [c for c in cells if c][:30]
# a sentence that may forbid marketing use (shown with '!!': that council is never used unless a person reading the
# whole page finds otherwise)
BAN = re.compile(r"(?i)(?:\bnot\b|\bnever\b)[^.]{0,60}\b(?:for|in|to)\b[^.]{0,30}\b(?:marketing|commercial|sales|"
                 r"unsolicited)\b|\bmarketing purposes?\b[^.]{0,40}\b(?:not|prohibited|forbidden)\b|"
                 r"\b(?:must|may|should|cannot|can't) not be used\b[^.]{0,80}\b(?:market|sell|solicit|contact|"
                 r"commercial)|\bunsolicited\b")


def _slug(council: str) -> str:
    return re.sub(r"[^a-z]+", "_", council.lower()).strip("_")


def councils_for(part: int | None = None, council: str | None = None) -> dict[str, str]:
    """The boroughs this run reads: one (--council, by slug), a third of them (--part 1..3) or all; never Barnet /
    Camden."""
    allc = {c: h for c, h in sorted(COUNCILS.items()) if not never(c)}
    if council:
        return {c: h for c, h in allc.items() if _slug(c) == _slug(council) or _slug(council) in _slug(c)}
    if part:
        names = list(allc)
        size = -(-len(names) // 3)
        names = names[(part - 1) * size: part * size]
        return {c: allc[c] for c in names}
    return allc


def page_score(url: str) -> tuple:
    path = urlparse(url).path
    return (-len(RATES_PAGE2.findall(path)) + 2 * len(PAGE_MINUS.findall(path)), len(url))


PAGE_NOTE = re.compile(r"(?i)individual|sole trader|personal|marketing|commercial|re-?use|licen[cs]ed under|"
                       r"open government|copyright|must not|not (?:be )?used|not intended|updated|quarterly|monthly|"
                       r"freedom of information|publication scheme")


def page_lines(html: str) -> list[str]:
    """The page's sentences a person needs before using its list: re-use / licence / marketing / personal data /
    individuals left out / how often it is updated."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html or "", "lxml")
    for t in soup(["script", "style", "noscript", "nav", "header", "footer"]):
        t.decompose()
    blocks = [el.get_text(" ") for el in soup.find_all(["p", "li", "td", "th", "dd", "dt", "caption", "h1", "h2",
                                                          "h3", "h4", "summary"])]
    sents = []
    for block in blocks or soup.get_text("\n").split("\n"):
        block = " ".join(block.split())
        sents += [x.strip() for x in re.split(r"(?<=[.;:!?])\s+(?=[A-Z(0-9])", block) if x.strip()]
    return list(dict.fromkeys(x for x in sents if (PAGE_NOTE.search(x) or BAN.search(x)) and len(x) <= 600))


def ban_lines(html: str) -> list[str]:
    return [x for x in page_lines(html) if BAN.search(x)]


def _known_names(db) -> set[str] | None:
    if db is None:
        return None
    try:
        names = {Store.norm_name(r["name"]) for r in db.all("SELECT name FROM firms")}
        names |= {Store.norm_name(r["value"]) for r in db.all("SELECT value FROM suppression WHERE kind='name'")}
        return {n for n in names if n}
    except Exception:                                    # noqa: BLE001 - a probe reports, never crashes
        return None


class _Probe:
    def __init__(self, out, fetcher, db, files: int, budget_s: float, clock, names: bool = False):
        self.out, self.f, self.files_left = out, fetcher, max(0, files)
        self.names = names
        self.clock = clock or time.monotonic
        self.t0, self.budget_s = self.clock(), budget_s
        self.known = _known_names(db)
        self.tmp = tempfile.TemporaryDirectory(prefix="rates_files_")
        self.n = 0

    def late(self) -> bool:
        return self.clock() - self.t0 > self.budget_s

    def look_inside(self, label: str, url: str) -> None:
        from .licensing import _download
        from .rsh import rows_of
        if self.files_left <= 0:
            self.out(f"    file not read (--files used up): {url[:150]}")
            return
        if who := never(url):
            self.out(f"    {who}: NEVER (not for marketing) - file not read")
            return
        self.files_left -= 1
        self.n += 1
        dest = Path(self.tmp.name) / (f"f{self.n}.xlsx" if url.lower().split("?")[0].endswith(".xlsx")
                                       else f"f{self.n}.csv")
        res = _download(self.f, url, dest)
        if res != "ok":
            self.out(f"    {label[:40]} {url[:140]}: {res}")
            return
        kind = file_kind(dest.read_bytes()[:1024])
        if kind != "csv" and kind != "xlsx":
            what = {"html": "a web page, not the file (a data-portal page: its download link is on it)",
                    "xls": "old Excel .xls (not readable here: CSV / XLSX only)", "pdf": "a PDF (not readable here)"}
            if kind == "html":
                inner = self._links_on(dest.read_text(errors="replace"), url)
                dest.unlink(missing_ok=True)
                cut = 400 if getattr(self, "full", False) else 110
                self.out(f"    {label[:40]} {url[:cut + 10]}: {what[kind]}"
                         + (f"; its file links: {', '.join(u[:cut] for u, _ in inner[:3])}" if inner else ""))
                others = [x for x in inner if x[0] != url]
                nxt = pick_file(others, getattr(self, "match", None)) or pick_file(others)
                if nxt and self.files_left > 0 and not getattr(self, "_inner", False):
                    self._inner = True
                    try:
                        self.look_inside(label, nxt)
                    finally:
                        self._inner = False
                return
            dest.unlink(missing_ok=True)
            self.out(f"    {label[:40]} {url[:140]}: {what[kind]}")
            return
        if kind == "csv":
            plain_text(dest)
        try:
            rows = []
            for r in rows_of(dest):
                rows.append(r)
                if len(rows) >= 400_000:
                    break
        except Exception as e:                           # noqa: BLE001 - an odd file never stops the probe
            self.out(f"    {label[:40]} {url[:140]}: not readable ({type(e).__name__})")
            return
        finally:
            dest.unlink(missing_ok=True)
        comps, st = ratepayers_in(rows, self.known)
        self.out(f"    FILE {label[:40]} | " + (url[:400] if getattr(self, "full", False) else
                                                f"{urlparse(url).netloc}{urlparse(url).path[-60:]}"))
        if st.get("no_header"):
            first = next((r for r in rows if r), [])
            names = next((h for h in (header_like(r) for r in rows[:15] if r) if h), None)
            self.out(f"      NO ratepayer column found; first row has {len(first)} cells; "
                     + ("column names: " + " | ".join(names) if names else "no row that can only be column names "
                                                                         "(not shown)"))
            return
        self.out(f"      columns ({len(st['header'] or [])}): {' | '.join(st['header'] or [])}")
        self.out(f"      read as: {st['columns']}")
        self.out(f"      rows {st['rows']}; ratepayers named {st['named']}; companies (Ltd/LLP/PLC/CIC) "
                 f"{st['companies']} = {len(comps)} distinct; not companies (people / sole traders / others, never "
                 f"used) {st['not_companies']}; company rows rated in our area {st['in_area']} (no postcode "
                 f"{st['no_postcode']})")
        self.out(f"      distinct company names: property / estate / management words {st['property_words']} (in our "
                 f"area {st['property_words_in_area']}); repair / maintenance words {st['repair_words']} (in our "
                 f"area {st['repair_words_in_area']}); the finder would look up {st['finder_names']} (in our area "
                 f"{st['finder_names_in_area']})"
                 + (f"; already known to us {st['known']}" if self.known is not None else ""))
        loose = getattr(self, "loose", None)
        if loose is not None:                            # --check: exactly what the source's load keeps
            kept = [c for c in comps if is_property(c, loose) and (not c["postcodes"] or c["in_area"])]
            known = sum(1 for c in kept if self.known is not None and (Store.norm_name(c["name"]) or "") in self.known)
            self.out(f"      the source would keep {len(kept)} company names (property names, loose_names "
                     f"{list(loose) or 'none'}; rated in our area {sum(1 for c in kept if c['in_area'])}, no "
                     f"postcode given {sum(1 for c in kept if not c['postcodes'])})"
                     + (f"; already known to us {known}" if self.known is not None else ""))
        picks = [c for c in comps if c["in_area"] and is_property(c)][:6]
        for c in picks:
            label = c["name"] + (f" (t/a {c['trading']})" if c.get("trading") else "")
            self.out(f"        e.g. {label[:80]:80} {(c['postcodes'] or ['-'])[0]}")
        if self.names:
            self.name_rules(comps)

    def name_rules(self, comps: list[dict]) -> None:
        """--names: how many more company names each looser rule would take (in our area), with samples - company
        names only - so a person can judge whether they are property firms before switching a rule on."""
        inside = [c for c in comps if c["in_area"]]
        now = sum(1 for c in inside if is_property(c))
        self.out(f"      NAME RULES (in our area): now {now}")
        for kind in LOOSE_KINDS:
            extra = [c for c in inside if not is_property(c) and any(loose_kind(n) == kind for n in
                                                                      (c["name"], c.get("trading")) if n)]
            known = sum(1 for c in extra if self.known is not None and (Store.norm_name(c["name"]) or "") in self.known)
            self.out(f"        + {kind}: {len(extra)} more (already known {known})")
            for c in extra[:25]:
                self.out(f"            {c['name'][:70]}" + (f" (t/a {c['trading'][:40]})" if c.get("trading") else ""))

    @staticmethod
    def _links_on(html: str, base: str) -> list[tuple[str, str]]:
        return links_on(html, base)

    def catalogue(self, places: list[str]) -> None:
        seen: dict[str, dict] = {}
        for label, tpl in CATALOGUES:
            for q in QUERIES:
                url = tpl.replace("{q}", quote_plus(q))
                if not self.f.allowed(url):
                    self.out(f"{label} '{q}': DISALLOWED by robots.txt (not read)")
                    break
                pg = self.f.get(url)
                if not pg.ok:
                    self.out(f"{label} '{q}': {pg.error or pg.block_why or pg.status}")
                    break
                try:
                    res = (json.loads(pg.text).get("result") or {}).get("results") or []
                except (ValueError, AttributeError):
                    self.out(f"{label} '{q}': not a catalogue answer")
                    break
                for d in res:
                    key = d.get("id") or d.get("name") or d.get("title")
                    if key and key not in seen:
                        seen[key] = {**d, "_catalogue": label}
        elsewhere, files = 0, []
        for d in seen.values():
            title = d.get("title") or d.get("name") or ""
            if not RATES_TITLE.search(title + " " + (d.get("notes") or "")[:300]):
                continue
            org = (d.get("organization") or {}).get("title") or d.get("maintainer") or d.get("author") or "?"
            if not ours(org, title, places):
                elsewhere += 1
                continue
            lic = d.get("license_title") or d.get("license_id") or "?"
            who = never(org) or never(title)
            self.out(f"OUR AREA | {title[:80]} | {org[:60]} | licence {lic} | modified "
                     f"{(d.get('metadata_modified') or '')[:10]} | {d['_catalogue']}"
                     + (f" | {who}: NEVER (not for marketing)" if who else ""))
            notes = " ".join(re.sub(r"<[^>]+>", " ", d.get("notes") or "").split())
            sents = [s for s in re.split(r"(?<=[.;:!?])\s+", notes) if s]
            for s in [s for s in sents if BAN.search(s) or re.search(
                    r"(?i)marketing|commercial|re-?use|personal|licen[cs]|individual|sole trader", s)][:5]:
                self.out(f"    {'!!' if BAN.search(s) else 'note:'} {s.strip()[:240]}")
            res = [r for r in d.get("resources") or [] if r.get("url")]
            for r in res[:6]:
                self.out(f"    file {(r.get('format') or '?')[:8]:8} {r['url'][:160]}")
            if not who and not [s for s in sents if BAN.search(s)]:
                files += [(org, r["url"]) for r in res if READABLE.search(r["url"])
                          or (r.get("format") or "").lower() in ("csv", "xlsx")]
        self.out(f"(catalogues: {elsewhere} business-rates datasets of councils outside our area not shown)")
        cap = max(1, self.files_left // 2) if files else 0
        for org, url in files[:cap]:
            if self.late():
                self.out("time box reached: catalogue files not read")
                break
            self.look_inside(org, url)

    def council(self, council: str, host: str) -> None:
        base = f"https://{host}"
        try:
            r = self.f.client.get(base + "/robots.txt", timeout=20)
            sms = re.findall(r"(?im)^\s*sitemap\s*:\s*(\S+)", r.text) if r.status_code == 200 else []
        except Exception as e:                           # noqa: BLE001
            self.out(f"{council} ({host}): robots.txt not readable ({type(e).__name__})")
            return
        from .directories import sitemap_urls
        todo, read, cands = (sms or [base + "/sitemap.xml"])[:6], 0, []
        while todo and read < 6 and not self.late():
            u = todo.pop(0)
            if not self.f.allowed(u) or u.endswith(".gz"):
                continue
            pg = self.f.get(u)
            read += 1
            locs = sitemap_urls(pg.text) if pg.ok else []
            todo += [x for x in locs if re.search(r"(?i)sitemap|\.xml(?:$|\?)", x) and x != u][:10]
            cands += [x for x in locs if RATES_PAGE.search(urlparse(x).path) and RATES_PAGE2.search(urlparse(x).path)]
        cands = sorted(dict.fromkeys(cands), key=page_score)
        if not cands and self.f.allowed(base + "/business-rates"):
            cands = [base + "/business-rates"]               # the usual LocalGov page, when the sitemaps name none
        self.out(f"{council} ({host}): sitemaps read {read}; business-rates data pages {len(cands)}")
        for c in cands[:5]:
            self.out(f"    {c[:160]}")
        banned, pages = False, 0
        for c in cands[:3]:
            if self.late():
                self.out("    time box reached")
                return
            if JADU.search(c) or FILE_LINK.search(c):            # the sitemap names the file itself
                if self.f.allowed(c):
                    self.look_inside(council, c)
                continue
            page = self.f.get(c) if self.f.allowed(c) else None
            if page is None or not page.ok:
                self.out(f"    {c[:120]}: " + ("DISALLOWED by robots.txt" if page is None else
                                                f"not readable ({page.error or page.block_why or page.status})"))
                continue
            pages += 1
            links = self._links_on(page.text, page.final_url)
            self.out(f"    page {page.final_url[:120]}: files linked {len(links)}")
            for fu, t in links[:8]:
                self.out(f"      {t[:50]:50} {fu[:150]}")
            for line in page_lines(page.text)[:8]:
                hit = bool(BAN.search(line))
                banned |= hit
                self.out(f"    {'!!' if hit else 'note:'} {line[:240]}")
            if banned:
                self.out(f"    {council}: possible marketing ban (!!) - files not read; never used unless a person "
                         f"reading the whole page finds otherwise")
                return
            taken = 0
            readable = order_files(links)
            if not links:
                for hu, ht in hint_links(page.text, page.final_url)[:5]:
                    self.out(f"      (no file link; a link that may lead to the reports: {ht[:50]} {hu[:120]})")
            for fu, t in readable:
                if taken < 2:
                    if self.late():
                        self.out("    time box reached")
                        return
                    self.look_inside(council, fu)
                    taken += 1
        if pages:
            self.out(f"    {council}: no ban sentence found on {pages} page(s) - a person must still read the page "
                     f"and its re-use / licence terms before the file is listed")


def probe(out=print, fetcher=None, db=None, files: int = 8, part: int | None = None, council: str | None = None,
          budget_s: float = 540.0, clock=None, councils: dict | None = None, names: bool = False) -> int:
    if fetcher is None:
        from ..http import PoliteFetcher
        fetcher = PoliteFetcher(Path(tempfile.mkdtemp(prefix="rates_")))
    out("Council business-rates (NNDR) lists: read-only probe, nothing stored (company ratepayers only are counted; "
        "company names only are shown)")
    out("Never used: " + ", ".join(sorted(NEVER.values())) + " ('not for marketing' on their registers) - not read")
    p = _Probe(out, fetcher, db, files, budget_s, clock, names)
    try:
        if not council and part in (None, 1):
            p.catalogue(area_names(db))
        chosen = {c: h for c, h in councils.items() if not never(c)} if councils is not None else \
            councils_for(part, council)
        out(f"London boroughs' own sites this run: {len(chosen)}" + (f" (part {part} of 3)" if part else ""))
        for c, host in chosen.items():
            if p.late():
                out(f"time box reached ({int(budget_s)} s): {c} and the rest not read")
                break
            p.council(c, host)
    finally:
        p.tmp.cleanup()
    out("Verdict: a council's file is used only after a person has read its page and re-use terms and listed it in "
        "limits finder.rates.files; '!!' (not for marketing) = never; Barnet and Camden = never.")
    return 0


def check(out=print, limits=None, fetcher=None, db=None, budget_s: float = 540.0, clock=None) -> int:
    """'--check' (read-only, nothing stored): each file listed in limits finder.rates.files as the source reads it -
    the page's matching files with their dates, the file picked (newest), a portal page's file - and what is inside
    (company ratepayers only are counted, company names only shown): each council's yield before the first run."""
    from types import SimpleNamespace
    from urllib.parse import unquote
    if fetcher is None:
        from ..http import PoliteFetcher
        fetcher = PoliteFetcher(Path(tempfile.mkdtemp(prefix="rates_check_")))
    ctx = SimpleNamespace(limits=limits)
    listed = files(ctx)
    out("Business-rates files listed in limits finder.rates.files: read-only check, nothing stored (company "
        "ratepayers only are counted, company names only are shown)")
    out("Only ever read: " + ", ".join(c["council"] for c in CLEARED.values()) + " (Open Government Licence v3.0); "
        "any other council listed is ignored; Barnet / Camden never")
    if not listed:
        out("none listed: the source is OFF")
        return 0
    p = _Probe(out, fetcher, db, 2 * len(listed), budget_s, clock, names=True)
    p.full, p.loose = True, loose_names(ctx)
    try:
        for f in listed:
            if p.late():
                out(f"time box reached ({int(budget_s)} s): {f['council']} and the rest not read")
                break
            out(f"{f['council']}: {f['url'] or f['page']}" + (f" (match '{f['match']}')" if f["match"] else ""))
            out(f"    {f['attribution']}")
            u, why, links = page_file(fetcher, f)
            if f["page"]:
                try:
                    rx = re.compile(f["match"], re.I) if f["match"] else None
                except re.error:
                    rx = None
                on = [(lu, lt) for lu, lt in links if rx is None or rx.search(lu) or rx.search(unquote(lu))
                      or rx.search(lt)]
                out(f"    files on the page: {len(links)}" + (f", matching {len(on)}" if rx else ""))
                for lu, lt in sorted(on, key=lambda x: tuple(-v for v in recency(*x)))[:8]:
                    y, m = recency(lu, lt)
                    out(f"      {y or '?'}-{m:02d} {lu[:300]}" + (f"  [{lt[:60]}]" if lt else ""))
            if why:
                out(f"    NOT READ: {why}")
                continue
            out(f"    file picked: {u[:400]}")
            p.match = f["match"]
            p.look_inside(f["council"], u)
    finally:
        p.tmp.cleanup()
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.rates",
                                 description="Council business-rates lists (company ratepayers): read-only probe "
                                             "or report.")
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--check", action="store_true", help="read each listed file (nothing stored): what it gives")
    ap.add_argument("--files", type=int, default=8, help="CSV / XLSX files to look inside (max 12)")
    ap.add_argument("--part", type=int, choices=(1, 2, 3), help="a third of the boroughs (each ~10 minutes)")
    ap.add_argument("--council", help="one borough by name, e.g. waltham_forest")
    ap.add_argument("--names", action="store_true", help="also: what looser name rules would add (sample names)")
    a = ap.parse_args(argv)
    from ..audit import RODB
    from ..config import load_settings
    db = RODB(load_settings().db_path)
    if a.probe:
        return probe(db=db, files=min(max(a.files, 0), 12), part=a.part, council=a.council, names=a.names)
    if a.check:
        from ..limits import Limits
        st = load_settings()
        try:
            from ..appsettings import attach_ro
            limits = attach_ro(Limits(st.limits_path), st.db_path)
        except Exception:                                # noqa: BLE001
            limits = Limits(st.limits_path)
        return check(limits=limits, db=db)
    print(report(db))
    return 0


if __name__ == "__main__":
    sys.exit(main())
