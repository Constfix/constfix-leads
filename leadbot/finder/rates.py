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
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import quote_plus, urljoin, urlparse

from . import guess
from .licensing import CATALOGUES, COUNCILS, PERSON_PREFIX, area_names, area_of, ours, postcode_in
from .store import Store, name_tokens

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


# ---------------------------------------------------------------- reading a ratepayer list
# (role, header test, header must NOT match) on the normalised header (lower case, words only)
RATE_ROLES = (
    ("ratepayer", r"rate ?payer|account (?:holder|name)|liable (?:party|person|name|ratepayer)|^liable|occupier|"
                  r"(?:company|organisation|organization|business|trading|customer|party|taxpayer|owner) name|"
                  r"^name(?: of .*)?$|^owner$",
     r"address|\bref|reference|number|\bno\b|date|post ?code|telephone|phone|e ?mail|type|description|value|relief|"
     r"status|code|period|amount|balance|credit"),
    ("postcode", r"post ?code", r"rate ?payer|account|owner|correspondence|billing|mailing|liable|holder"),
    ("description", r"description|property type|^use$|^usage$|category|^class\b|\bscat\b|primary use",
     r"relief|exempt|reason"),
)
ADDRESS = re.compile(r"address|^property$|premises|hereditament|location|street|^site$|^town$|^locality$")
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
    not have its first company taken for a column name - live: Barnet's list read 'All4agents Ltd' as a header)."""
    return any(guess.UK_POSTCODE.search(str(c or "").upper()) or COMPANY_END.search(str(c or "").strip())
               for c in row)


def header_row(rows: list) -> int | None:
    """The first row (of the first 15) that names a ratepayer column and is not a data row."""
    for i, r in enumerate(rows[:15]):
        if r and "ratepayer" in rate_columns(r) and not _looks_like_data(r):
            return i
    return None


def legal_name(name: str | None) -> str | None:
    """The company's legal name when the ratepayer is a company: Ltd / Limited / LLP / PLC / CIC at the end of the
    name (the part before any 't/a ...'). None for people, sole traders, partnerships, trustees, executors and
    anything without such an ending."""
    n = " ".join(str(name or "").split())
    if not n or len(n) > 200 or PERSON_PREFIX.match(n):
        return None
    legal = T_A.sub("", n).strip(" ,;-")
    if not legal or NOT_A_COMPANY.search(legal) or not COMPANY_END.search(legal):
        return None
    return legal[:160]


def trading_name(name: str | None) -> str | None:
    """The 't/a ...' part of a ratepayer's name (the name the firm's own site most likely shows), else None."""
    m = T_A.search(" ".join(str(name or "").split()))
    if not m:
        return None
    t = re.sub(r"(?i)^\s*\(?\s*(?:t\s*/\s*as?|t\.\s*a\.?|ta|trading as)\s*[:.-]?\s*", "", m.group(0)).strip(" ()-,;")
    return t[:120] or None


def property_name(legal: str | None) -> bool:
    """The finder looks this company up: a property business by its name (see PROPERTY_CORE)."""
    if not legal or not PROPERTY_CORE.search(legal):
        return False
    return guess.relevance(legal)[0] >= 3


def is_property(rec: dict) -> bool:
    """A company ratepayer the finder looks up: its legal or trading name is a property business's."""
    return property_name(rec.get("name")) or property_name(rec.get("trading"))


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


# ---------------------------------------------------------------- read-only probe
QUERIES = ("business rates", "NNDR", "non-domestic rates", "business rates accounts", "ratepayers")
RATES_TITLE = re.compile(r"(?i)business ?rates|nndr|non.?domestic rat|rate ?payers?|rateable")
RATES_PAGE = re.compile(r"(?i)business-?rates|nndr|non-?domestic")
RATES_PAGE2 = re.compile(r"(?i)foi|freedom|publish|publication|data|list|ratepayer|account|credit|transparen|open|"
                         r"information|download|propert|register|disclos")
PAGE_MINUS = re.compile(r"(?i)pay|relief|discount|exempt|grant|covid|apply|appeal|bill|direct-?debit|small-business|"
                        r"hardship|retail|revaluation|contact|moving|privacy|form")
FILE_LINK = re.compile(r"(?i)\.(csv|xlsx|xls|ods|pdf|json)(?:$|\?)")
READABLE = re.compile(r"(?i)\.(csv|xlsx)(?:$|\?)")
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
    def __init__(self, out, fetcher, db, files: int, budget_s: float, clock):
        self.out, self.f, self.files_left = out, fetcher, max(0, files)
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
        self.out(f"    FILE {label[:40]} | {urlparse(url).netloc}{urlparse(url).path[-60:]}")
        if st.get("no_header"):
            first = next((r for r in rows if r), [])
            self.out(f"      NO ratepayer column found; first row has {len(first)} cells "
                     f"(names of columns or data - not shown)")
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
        picks = [c for c in comps if c["in_area"] and is_property(c)][:6]
        for c in picks:
            label = c["name"] + (f" (t/a {c['trading']})" if c.get("trading") else "")
            self.out(f"        e.g. {label[:80]:80} {(c['postcodes'] or ['-'])[0]}")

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
            page = self.f.get(c) if self.f.allowed(c) else None
            if page is None or not page.ok:
                self.out(f"    {c[:120]}: " + ("DISALLOWED by robots.txt" if page is None else
                                                f"not readable ({page.error or page.block_why or page.status})"))
                continue
            pages += 1
            from bs4 import BeautifulSoup
            links = []
            for a in BeautifulSoup(page.text, "lxml").find_all("a", href=True):
                fu = urljoin(page.final_url, a["href"])
                if FILE_LINK.search(fu) and fu not in [x for x, _ in links]:
                    links.append((fu, " ".join(a.get_text(" ").split())[:60]))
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
            readable = sorted((x for x in links if READABLE.search(x[0])),
                              key=lambda x: 0 if (RATES_PAGE.search(x[0] + " " + x[1])
                                                  or RATES_PAGE2.search(x[0] + " " + x[1])) else 1)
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
          budget_s: float = 540.0, clock=None, councils: dict | None = None) -> int:
    if fetcher is None:
        from ..http import PoliteFetcher
        fetcher = PoliteFetcher(Path(tempfile.mkdtemp(prefix="rates_")))
    out("Council business-rates (NNDR) lists: read-only probe, nothing stored (company ratepayers only are counted; "
        "company names only are shown)")
    out("Never used: " + ", ".join(sorted(NEVER.values())) + " ('not for marketing' on their registers) - not read")
    p = _Probe(out, fetcher, db, files, budget_s, clock)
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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.rates",
                                 description="Council business-rates lists (company ratepayers): read-only probe.")
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--files", type=int, default=8, help="CSV / XLSX files to look inside (max 12)")
    ap.add_argument("--part", type=int, choices=(1, 2, 3), help="a third of the boroughs (each ~10 minutes)")
    ap.add_argument("--council", help="one borough by name, e.g. waltham_forest")
    a = ap.parse_args(argv)
    from ..audit import RODB
    from ..config import load_settings
    db = RODB(load_settings().db_path)
    if a.probe:
        return probe(db=db, files=min(max(a.files, 0), 12), part=a.part, council=a.council)
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
