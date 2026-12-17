"""Member-search registers as firm sources (SOURCE1, 16 Dec; Ray 11:41 UK 'find more good leads faster').

Every letting / managing agent in England must belong to a redress scheme - The Property Ombudsman (already read:
directories.py 'tpo') or the Property Redress Scheme - and most hold client money protection with one of a few
schemes (SafeAgent is read by safeagent.py; Propertymark / UKALA / RICS are dead ends or read elsewhere). This module
reads the OTHER schemes' public 'find / check a member' search, the way a visitor's browser does:
  prs          Property Redress Scheme (propertyredress.co.uk; theprs.co.uk now sends every page to its home page,
               which states ~20,000 members - diag 20261216-src1-a)
  cmp          Client Money Protect (clientmoneyprotect.co.uk)
  moneyshield  Money Shield (client money protection)

HOW (same rules as safeagent.py): the polite fetcher only (robots.txt on every request, honest user agent
'ConstFixLeadBot/1.0', per-host delay, cache); a refusal (HTTP 401 / 403 / 429, a challenge page, robots.txt) stops
that register for 30 days and is logged - never another identity, header, browser, proxy or challenge solving, never
the register's own contact form. Only a member's NAME, POSTCODE and WEBSITE are kept; emails, phone numbers and
people in an answer are never stored. Members outside London + ~1 h (guess.OUR_AREAS) are dropped while reading.

SWITCHED OFF until a person has read the register's terms and the read-only probe:
    python -m leadbot.finder.member_search --probe --register prs [--term croydon] [--no-browser]
        robots.txt (as served), the home page's search / legal links, the terms' lines on automated use, the search
        page's forms (contact forms are named and never used) and script endpoints, then ONE test search in a headless
        browser (type a place into the public search box, press Enter) listing the calls the page makes, whether
        robots.txt allows each, and the members each answer holds (in our area / with a website / new to us).
        Nothing is stored (throw-away cache, database opened read-only).
    python -m leadbot.finder.member_search --report

Switch one on with tunables (version bump; nothing is on by default):
  finder:
    member_search:
      prs:
        enabled: true
        search: "https://<host>/<path>?<param>={q}"     # the GET call the probe showed ('search template'); {q} = a
                                                       # place, {page} = page number (with max_pages), or {lat}/{lng}
        # post: {url: "https://<host>/<path>", json: {"postcode": "{q}"}}   (a POST the page itself makes)
        calls_per_run: 30                              # searches per run (polite fetcher pacing per request)
        max_pages: 1                                   # pages per place when the template has {page}
        page_size: 10                                  # optional: an answer with fewer items is a place's last page
        places: postcode_districts                     # optional: every postcode district of guess.OUR_AREAS
Places = London boroughs + towns (tunables areas) + inner London postcode districts, each searched once per sweep
(28 days); a {lat}/{lng} template walks SafeAgent's grid of London + ~1 h instead; places 'postcode_districts' = every
outward code in our postcode areas (postcode_districts()), for a search whose box filters on the postcode. A place cut
off by the run's call limit goes on from its next page in the next run (member_search_terms.pages).
SOURCES-ON 17 Dec (Ray 14:26 UK 'switch on'): PRS is ON with its agent-finder page's own member API (tunables v23):
  GET https://www.portal.propertyredress.co.uk/propertyagent/GetMemberByAPI?companyName=&postcode={q}%20&status=
      &page={page}   - 10 members a page; 'postcode' matches anywhere in the member's postcode, so the district is
      sent with a trailing space ('SE1 ' = SE1 only, not SE10-SE19; checked 17 Dec). The answer has no website field:
      each member's site comes from the free website finder, with the member's Companies House number (fdRegisteredCoNo,
      about half of them) as proof when it is there. A record whose company name IS the person's own name (a sole
      trader) is skipped; person fields are only compared, never stored. Each member -> its listing website,
else the free website finder (same proof rules) -> Store.add(source='directory:<register>') -> the normal checker
(PECR, area, do-not-contact, CAPTCHA ...). Job 'member_search' (find lane, every 6 h; every 30 min while a switched-on
register still has places to search or members waiting for a lookup).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import time
from collections.abc import Mapping
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, quote, quote_plus, urljoin, urlparse

from bs4 import BeautifulSoup

from . import guess, keywords
from .store import Store, homepage, site_blocked

REGISTERS: dict[str, dict] = {
    "prs": {"label": "Property Redress Scheme", "source": "directory:prs",
            "bases": ("https://www.propertyredress.co.uk", "https://www.theprs.co.uk"),
            "pages": ("/agent-finder", "/find-a-member", "/check-a-member", "/member-search", "/find-an-agent"),
            "firm_type": "letting / managing agent (PRS member)"},
    "cmp": {"label": "Client Money Protect", "source": "directory:cmp",
            "bases": ("https://www.clientmoneyprotect.co.uk",),
            "pages": ("/check-a-member", "/find-a-member", "/member-search", "/check-an-agent", "/find-an-agent"),
            "firm_type": "letting / managing agent (Client Money Protect member)"},
    "moneyshield": {"label": "Money Shield", "source": "directory:moneyshield",
                    "bases": ("https://www.moneyshield.co.uk", "https://www.moneyshield.org.uk"),
                    "pages": ("/check-a-member", "/find-a-member", "/member-search", "/find-an-agent"),
                    "firm_type": "letting / managing agent (Money Shield member)"},
}
PROBE_TERMS = ("Croydon", "SE1")          # one town, one inner-London district
PROBE_DISTRICTS = ("SE1", "CR0")          # places 'postcode_districts': one inner, one outer London district
SEARCH_LINK = re.compile(r"(?i)agent ?finder|find (?:a|an|your) (?:member|agent|business|firm|company)|check (?:a|an|"
                         r"your) (?:member|agent|business|firm|company)|member(?:ship)? (?:search|check|directory|"
                         r"finder|look-?up)|search (?:our |for )?(?:a )?members?|members? directory|is your agent|"
                         r"verify (?:a|an|your) (?:member|agent)|agent-?finder|find-?a-?member|check-?a-?member|"
                         r"member-?search|find-?an-?agent|check-?an?-?agent|members?-?directory|member-?check")
LEGAL_LINK = re.compile(r"(?i)\bterms\b|conditions|legal|website use|acceptable use|disclaimer|copyright|privacy|"
                        r"cookie")
READ_LINK = re.compile(r"(?i)\bterms\b|conditions|legal|website use|acceptable use|disclaimer|copyright")
CONTACT_FIELDS = ("textarea", "email", "password", "tel", "file")
UK_PC = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?)\s*(\d[ABD-HJLNP-UW-Z]{2})\b")
NAME_KEY = re.compile(r"(?i)^(?:(?:company|business|trading|member|organi[sz]ation|firm|agent|agency|display|legal|"
                      r"registered|office|branch)_?name|name|title|store|tradingas|trading_?as|organi[sz]ation|company|"
                      r"business|firm|agency|member)$")
LEGAL_KEY = re.compile(r"(?i)legal|registered|company_?name|companyname")
PC_KEY = re.compile(r"(?i)post_?code|postal_?code|^zip$|^pcode$")
WEB_KEY = re.compile(r"(?i)web|^url$|site|homepage|domain")
ID_KEY = re.compile(r"(?i)^(?:id|_id|member_?id|membership_?(?:no|number|id)|member_?no|ref(?:erence)?|uid|"
                    r"registration_?(?:no|number))$")
JSON_MAX = 400_000
NOT_NAME = re.compile(r"(?i)^(?:view|more|details|website|visit|email|call|tel|phone|show on map|member since|"
                      r"membership|address|distance|\d+(?:\.\d+)? ?(?:miles?|km))\b")
TOKEN_FIELD = re.compile(r"(?i)captcha|turnstile|g-recaptcha|h-captcha|cf-chl")
DEFAULTS = {"enabled": False, "search": None, "post": None, "calls_per_run": 30, "max_pages": 1, "sweep_days": 28,
            "page_size": 0, "places": "names"}
CO_KEY = re.compile(r"(?i)^(?:registered_?co(?:mpany)?_?(?:no|number)|company_?(?:no|number)|"
                    r"company_?reg(?:istration)?_?(?:no|number)|crn)$")
# Postcode districts of guess.OUR_AREAS (places 'postcode_districts'): area -> numbers (a district that does not exist
# costs one empty answer per sweep), + central London's lettered districts (W1A, SW1A, EC1A ... - no plain 'W1').
DISTRICT_NUMBERS = {
    "E": [*range(1, 19), 20], "N": range(1, 23), "NW": range(1, 12), "SE": range(1, 29), "SW": range(2, 21),
    "W": range(2, 15), "BR": range(1, 9), "CR": range(0, 10), "DA": range(1, 19), "EN": range(1, 12),
    "HA": range(0, 10), "IG": range(1, 12), "KT": range(1, 25), "RM": range(1, 21), "SM": range(1, 8),
    "TW": range(1, 21), "UB": range(1, 12), "WD": [*range(3, 8), *range(17, 26)], "AL": range(1, 11),
    "CM": range(0, 25), "SS": range(0, 18), "ME": range(1, 21), "TN": range(1, 41), "GU": [*range(1, 36),
                                                                                           *range(46, 53)],
    "RH": range(1, 21), "SL": range(0, 10), "HP": range(1, 28), "LU": range(1, 8), "SG": range(1, 20),
    "RG": [*range(1, 32), *range(40, 46)]}
LETTERED_DISTRICTS = (
    "E1W N1C N1P NW1W SE1P "
    "W1A W1B W1C W1D W1F W1G W1H W1J W1K W1S W1T W1U W1W SW1A SW1E SW1H SW1P SW1V SW1W SW1X SW1Y "
    "EC1A EC1M EC1N EC1R EC1V EC1Y EC2A EC2M EC2N EC2R EC2V EC2Y EC3A EC3M EC3N EC3R EC3V "
    "EC4A EC4M EC4N EC4R EC4V EC4Y WC1A WC1B WC1E WC1H WC1N WC1R WC1V WC1X WC2A WC2B WC2E WC2H WC2N WC2R").split()
BLOCK_DAYS = 30
BATCH = 24
EMPTY_ALARM = 8                    # this many searches in one run, no member in any: the answer's shape changed?

SCHEMA = """
CREATE TABLE IF NOT EXISTS member_search_members (
  register TEXT NOT NULL,
  mid TEXT NOT NULL,                 -- the register's own id, else 'name|postcode'
  name TEXT NOT NULL,
  legal_name TEXT,
  postcode TEXT,
  area TEXT,
  url TEXT,
  company_no TEXT,                   -- the member's Companies House number when the register gives it
  first_seen TEXT,
  last_seen TEXT,
  state TEXT NOT NULL DEFAULT 'new',  -- new | done
  result TEXT,
  firm_id INTEGER,
  done_at TEXT,
  PRIMARY KEY (register, mid)
);
CREATE TABLE IF NOT EXISTS member_search_terms (
  register TEXT NOT NULL,
  term TEXT NOT NULL,                -- a place, or 'lat,lng'
  sweep TEXT,
  done INTEGER NOT NULL DEFAULT 0,
  pages INTEGER, found INTEGER, kept INTEGER, at TEXT,
  PRIMARY KEY (register, term)
);
"""


# ---------------------------------------------------------------- reading an answer (pure)
def norm_pc(text: str | None) -> str | None:
    """The first UK postcode in text, normalised ('se11aa' / 'SE1 1AA' -> 'SE1 1AA')."""
    m = UK_PC.search((text or "").upper())
    return f"{m.group(1)} {m.group(2)}" if m else None


def area_of(pc: str | None) -> str | None:
    m = re.match(r"^([A-Z]{1,2})\d", (pc or "").upper())
    return m.group(1) if m else None


def in_area(pc: str | None) -> bool:
    return area_of(pc) in guess.OUR_AREAS


def website_of(value, own_hosts: tuple[str, ...] = ()) -> str | None:
    """'www.acme.co.uk' / 'https://acme.co.uk/about' -> 'https://acme.co.uk/' (the firm's own site only)."""
    s = str(value or "").strip()
    if not s or " " in s or "@" in s or len(s) > 300:
        return None
    if not re.match(r"(?i)^https?://", s):
        if not re.match(r"(?i)^(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/\S*)?$", s):
            return None
        s = "https://" + s
    site = homepage(s)
    host = (urlparse(site or "").hostname or "").removeprefix("www.")
    if not site or site_blocked(host) or any(host == h or host.endswith("." + h) for h in own_hosts):
        return None
    return site


def _flat(d: dict, depth: int = 0) -> list[tuple[str, object]]:
    out = []
    for k, v in d.items():
        if isinstance(v, dict) and depth < 2:
            out += [(f"{k}.{k2}", v2) for k2, v2 in _flat(v, depth + 1)]
        elif isinstance(v, (str, int, float)) and v is not None:
            out.append((str(k), v))
    return out


# PRS1 17 Dec: the Property Redress Scheme's own member API (www.portal.propertyredress.co.uk/propertyagent/
# GetMemberByAPI, the call its agent-finder page makes) names every field with an 'fd' prefix (fdCompanyName,
# fdPostCode, fdId ...): the prefix is dropped before the name / postcode / website / id keys are matched. Its person
# fields (fdTitle, fdFirstName, fdLastName) and address lines are never read (no key test matches them).
_KEY_PREFIX = re.compile(r"^fd(?=[A-Z])")
PERSON_KEY = re.compile(r"(?i)^(?:first_?name|last_?name|sur_?name|fore_?names?|given_?name|family_?name)$")


def _key(k: str) -> str:
    return _KEY_PREFIX.sub("", k.split(".")[-1])


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", (text or "").lower())


def persons_own_name(name: str, flat: list[tuple[str, object]]) -> bool:
    """SOURCES-ON 17 Dec: the firm name IS the record's person (a sole trader trading as 'Jane Smith' / 'Mrs J Smith'):
    every word of the name is a title / initial / the person's first or last name. The person fields are only
    compared here, never returned or stored (the record is then skipped altogether)."""
    person = {w for k, v in flat if PERSON_KEY.match(k) and isinstance(v, str) for w in _words(v)}
    words = _words(name)
    if not person or not words:
        return False
    titles = {"mr", "mrs", "ms", "miss", "dr", "mx", "sir", "and", "&"}
    return any(w in person for w in words) and all(w in person or w in titles or len(w) == 1 for w in words)


def _record(d: dict, own_hosts: tuple[str, ...]) -> dict | None:
    flat = [(_key(k), v) for k, v in _flat(d)]
    names = [(k, str(v)) for k, v in flat if NAME_KEY.match(k.split(".")[-1]) and isinstance(v, str) and v.strip()]
    if any(PERSON_KEY.match(k) for k, _ in flat):        # a record with a person's name: 'title' is Mr / Mrs, never
        names = [(k, v) for k, v in names if k.lower() != "title"]          # the firm (the person is never read)
        names = [(k, v) for k, v in names if not persons_own_name(v, flat)]  # nor the person's own name
    if not names:
        return None
    pc = next((norm_pc(str(v)) for k, v in flat if PC_KEY.search(k.split(".")[-1]) and norm_pc(str(v))), None)
    if pc is None:
        pc = next((norm_pc(str(v)) for k, v in flat if re.search(r"(?i)addr|location|town|city|line", k)
                   and norm_pc(str(v))), None)
    if pc is None:
        return None
    trading = [v for k, v in names if not LEGAL_KEY.search(k.split(".")[-1])]
    legal = [v for k, v in names if LEGAL_KEY.search(k.split(".")[-1])
             and re.search(r"(?i)\b(ltd|limited|llp|plc)\b", v)]
    name = " ".join((trading or [v for _, v in names])[0].split())[:200]
    site = next((s for k, v in flat if WEB_KEY.search(k.split(".")[-1]) and (s := website_of(v, own_hosts))), None)
    rid = next((str(v) for k, v in flat if ID_KEY.match(k.split(".")[-1]) and str(v).strip()), None)
    co = next((n for k, v in flat if CO_KEY.match(k.split(".")[-1]) and (n := _company_no(v))), None)
    return {"mid": (rid or f"{name.lower()}|{pc}")[:80], "name": name,
            "legal_name": " ".join(legal[0].split())[:200] if legal and legal[0] != name else None,
            "postcode": pc, "url": site, "company_no": co}


def _company_no(v) -> str | None:
    """A Companies House number ('8994516' / 'SC123456' / 'OC301234') -> its normal form; anything else None."""
    from .store import norm_company_no
    s = str(v or "").strip()
    if not re.fullmatch(r"(?i)(?:[A-Z]{2}\s?)?\d{5,8}", s):
        return None
    return norm_company_no(s)


def items_in(text: str) -> int | None:
    """How many items a JSON answer's list holds (top level, else its first list); None for anything else."""
    try:
        data = json.loads(text or "")
    except ValueError:
        return None
    if isinstance(data, list):
        return len(data)
    if isinstance(data, dict):
        return next((len(v) for v in data.values() if isinstance(v, list)), None)
    return None


def records_from_json(data, own_hosts: tuple[str, ...] = ()) -> list[dict]:
    """Every object in a JSON answer that names a firm and a UK postcode -> {mid, name, legal_name, postcode, url}.
    Emails, phones and people are never read out (only name / postcode / website / id fields are looked at)."""
    out: list[dict] = []
    seen: set = set()

    def walk(x, depth: int) -> None:
        if depth > 8:
            return
        if isinstance(x, dict):
            rec = _record(x, own_hosts)
            if rec:
                if rec["mid"] not in seen:
                    seen.add(rec["mid"])
                    out.append(rec)
                return
            for v in x.values():
                walk(v, depth + 1)
        elif isinstance(x, list):
            for v in x:
                walk(v, depth + 1)
    walk(data, 0)
    return out


def records_from_html(html: str, base: str, own_hosts: tuple[str, ...] = ()) -> list[dict]:
    """Result cards in a page: the largest element around a UK postcode that holds no other postcode; its name is
    the first heading / strong / link text that is not the address, its website the card's external link."""
    soup = BeautifulSoup(html or "", "lxml")
    for t in soup(["script", "style", "noscript", "template", "header", "footer", "nav"]):
        t.decompose()
    own = tuple(own_hosts) + ((urlparse(base).hostname or "").removeprefix("www."),)
    out, cards = [], []
    for s in soup.find_all(string=UK_PC):
        card = s.parent
        while card is not None and card.parent is not None and card.parent.name not in ("body", "html", "[document]"):
            pcs = {f"{a}{b}" for a, b in UK_PC.findall(card.parent.get_text(" ").upper())}
            if len(pcs) > 1:
                break
            card = card.parent
        if card is None or any(card is c for c in cards):
            continue
        cards.append(card)
    for card in cards:
        pc = norm_pc(card.get_text(" "))
        name = None
        for tags in (["h1", "h2", "h3", "h4", "h5", "h6"], ["strong", "b"], ["a"], ["span", "div", "p"]):
            for el in card.find_all(tags):
                t = " ".join(el.get_text(" ").split())
                if 3 <= len(t) <= 120 and not UK_PC.search(t.upper()) and not NOT_NAME.search(t):
                    name = t
                    break
            if name:
                break
        if not name:
            continue
        site = None
        for a in card.find_all("a", href=True):
            u = urljoin(base, a["href"])
            if urlparse(u).scheme in ("http", "https") and (site := website_of(u, own)):
                break
        out.append({"mid": f"{name.lower()}|{pc}"[:80], "name": name[:200], "legal_name": None, "postcode": pc,
                    "url": site, "company_no": None})
    return out


def records_of(text: str, base: str, own_hosts: tuple[str, ...] = ()) -> tuple[str, list[dict]]:
    """('json' | 'html', records) for one answer."""
    s = (text or "").lstrip()
    if s[:1] in ("[", "{"):
        try:
            return "json", records_from_json(json.loads(s[:JSON_MAX * 10]), own_hosts)
        except ValueError:
            pass
    return "html", records_from_html(text, base, own_hosts)


def shape(text: str) -> str:
    """The field names of a JSON answer (top level, and of the first item of its first list) - never the values."""
    try:
        data = json.loads(text)
    except ValueError:
        return "-"
    top = sorted(data)[:12] if isinstance(data, dict) else []
    items = data if isinstance(data, list) else next((v for v in (data.values() if isinstance(data, dict) else [])
                                                      if isinstance(v, list) and v), [])
    first = sorted(items[0])[:25] if items and isinstance(items[0], dict) else []
    return f"top {top or '-'}, item {first or '-'}"


# ---------------------------------------------------------------- page analysis (pure)
def forms_of(html: str, base: str) -> list[dict]:
    """Every <form>: method, action, visible fields (name / type / hint), hidden field names, and whether it is a
    CONTACT form (message box, email, phone, password, upload) - those are never used."""
    out = []
    for f in BeautifulSoup(html or "", "lxml").find_all("form"):
        fields, hidden = [], []
        for el in f.find_all(["input", "select", "textarea"]):
            typ = (el.get("type") or ("text" if el.name == "input" else el.name)).lower()
            nm = el.get("name") or el.get("id") or ""
            if typ == "hidden":
                hidden.append(nm)
                continue
            if typ in ("submit", "button", "image", "reset"):
                continue
            val = el.get("value") or ""
            if el.name == "select":
                opt = el.find("option", selected=True) or el.find("option")
                val = (opt.get("value") if opt is not None and opt.get("value") is not None
                       else opt.get_text(" ").strip() if opt is not None else "")
            fields.append({"name": nm, "type": typ, "value": val[:60],
                           "hint": (el.get("placeholder") or el.get("aria-label") or "")[:60]})
        out.append({"method": (f.get("method") or "get").lower(), "action": urljoin(base, f.get("action") or base),
                    "fields": fields, "hidden": hidden,
                    "contact": any(x["type"] in CONTACT_FIELDS for x in fields)})
    return out


def search_form_url(form: dict, term: str) -> str | None:
    """A plain GET search form (no contact fields, at most 4 visible fields) -> its URL with the term typed into the
    first text field (the others keep the value the page gives them). None for anything else."""
    if form["contact"] or form["method"] != "get" or not form["fields"] or len(form["fields"]) > 4:
        return None
    texts = [x for x in form["fields"] if x["type"] in ("text", "search") and x["name"]]
    if not texts:
        return None
    first = texts[0]["name"]
    parts = [f"{quote_plus(x['name'])}=" + quote_plus(term if x['name'] == first else (x.get('value') or ''))
             for x in form["fields"] if x["name"] and x["type"] not in ("checkbox", "radio")]
    act = form["action"]
    return act + ("&" if "?" in act else "?") + "&".join(parts)


def links_of(html: str, base: str, rx: re.Pattern) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for a in BeautifulSoup(html or "", "lxml").find_all("a", href=True):
        u = urljoin(base, a["href"]).split("#")[0]
        text = " ".join(a.get_text(" ").split())[:60]
        if urlparse(u).scheme in ("http", "https") and rx.search(text + " " + urlparse(u).path) \
                and u not in [x for x, _ in out]:
            out.append((u, text))
    return out


def page_assets(html: str, base: str) -> dict:
    """iframes and other hosts' scripts on a search page (an embedded search app shows up here)."""
    soup = BeautifulSoup(html or "", "lxml")
    host = urlparse(base).hostname or ""
    frames = [urljoin(base, f.get("src")) for f in soup.find_all("iframe") if f.get("src")]
    scripts = sorted({urlparse(urljoin(base, s.get("src"))).hostname or "" for s in soup.find_all("script", src=True)}
                     - {host, ""})
    return {"iframes": frames[:8], "script_hosts": scripts[:15]}


def template_of(url: str, post: str | None, term: str) -> tuple[str | None, str | None]:
    """A search call that carries the typed term -> (URL template, body template) with the term as {q}."""
    forms = {term, term.lower(), term.upper(), quote(term), quote_plus(term), quote(term.upper())}
    p = urlparse(url)
    q = parse_qsl(p.query, keep_blank_values=True)
    utpl = None
    if any(v in forms or v.lower() == term.lower() for _, v in q):
        utpl = url.split("?")[0] + "?" + "&".join(f"{k}={'{q}' if v.lower() == term.lower() else quote_plus(v)}"
                                                  for k, v in q)
    elif any(f in p.path for f in forms if f):
        f = next(f for f in forms if f and f in p.path)
        utpl = url.replace(f, "{q}", 1)
    btpl = None
    if post and any(f in post for f in forms if f):
        f = next(f for f in sorted(forms, key=len, reverse=True) if f and f in post)
        btpl = post.replace(f, "{q}")
    return (utpl or (url if btpl else None)), btpl


# ---------------------------------------------------------------- switches
def ensure_tables(ctx) -> None:
    ctx.db.executescript(SCHEMA)
    cols = {r["name"] for r in ctx.db.all("PRAGMA table_info(member_search_members)")}
    if "company_no" not in cols:                         # SOURCES-ON: a table made before the column
        ctx.db.execute("ALTER TABLE member_search_members ADD COLUMN company_no TEXT")


def cfg(ctx, name: str) -> dict:
    """tunables finder.member_search.<name> over DEFAULTS (live values come back read-only: Mapping, not dict)."""
    try:
        allv = ctx.tunables.get("finder", "member_search", default=None)
    except Exception:                                    # noqa: BLE001
        allv = None
    mine = allv.get(name) if isinstance(allv, Mapping) else None
    return {**DEFAULTS, **(dict(mine) if isinstance(mine, Mapping) else {})}


def _true(v) -> bool:
    return v is True or str(v).lower() in ("true", "on", "1", "yes")


def enabled(ctx, name: str) -> bool:
    """On only when a person switched it on (after reading the terms + the probe) AND gave the search call."""
    c = cfg(ctx, name)
    return name in REGISTERS and _true(c.get("enabled")) and bool(c.get("search") or c.get("post"))


def _own_hosts(name: str) -> tuple[str, ...]:
    return tuple((urlparse(b).hostname or "").removeprefix("www.") for b in REGISTERS[name]["bases"])


# ---------------------------------------------------------------- the places searched
def _geo(c: dict) -> bool:
    return "{lat}" in json.dumps({"s": c.get("search"), "p": c.get("post")}, default=str)


def postcode_districts() -> list[str]:
    """Every postcode district (outward code) of guess.OUR_AREAS: 'AL1' ... 'WC2R'."""
    out = [f"{a}{n}" for a in sorted(guess.OUR_AREAS) for n in DISTRICT_NUMBERS.get(a, ())]
    out += [d for d in LETTERED_DISTRICTS if re.match(r"^[A-Z]+", d).group(0) in guess.OUR_AREAS]
    return list(dict.fromkeys(out))


def places(ctx, c: dict) -> list[str]:
    if str(c.get("places") or "names") == "postcode_districts":
        return postcode_districts()
    if _geo(c):
        from .safeagent import grid
        return [f"{lat},{lng}" for lat, lng in grid()]
    towns = list(ctx.tunables.get("areas", "towns", default=[]) or [])
    boroughs = list(ctx.tunables.get("areas", "boroughs", default=[]) or [])
    return list(dict.fromkeys(boroughs + towns + list(keywords.LONDON_DISTRICTS)))


def start_sweep(ctx, name: str, c: dict, today: date) -> str | None:
    """A new sweep (every place once) when none is running and the last one started sweep_days+ ago."""
    key = f"member_search_sweep:{name}"
    cur = ctx.db.kv_get(key)
    if cur and ctx.db.scalar("SELECT COUNT(*) FROM member_search_terms WHERE register=? AND sweep=? AND done=0",
                             (name, cur), default=0):
        return cur
    if cur:
        try:
            if (today - date.fromisoformat(cur)).days < int(c.get("sweep_days") or 28):
                return None
        except ValueError:
            pass
    sweep = today.isoformat()
    with ctx.db.transaction():
        for t in places(ctx, c):
            ctx.db.execute("INSERT OR REPLACE INTO member_search_terms(register, term, sweep, done) VALUES (?,?,?,0)",
                           (name, t, sweep))
    ctx.db.kv_set(key, sweep)
    return sweep


# ---------------------------------------------------------------- one search
def _fill(v, term: str, page: int, enc=quote_plus):
    if isinstance(v, str):
        lat, _, lng = term.partition(",")
        return (v.replace("{q}", enc(term)).replace("{page}", str(page)).replace("{lat}", lat)
                .replace("{lng}", lng))
    if isinstance(v, Mapping):
        return {k: _fill(x, term, page, enc) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_fill(x, term, page, enc) for x in v]
    return v


def _post(ctx, url: str, body: str, ctype: str):
    """A POST search the register's own page makes: robots.txt and the per-host delay first, same refusal rules."""
    import httpx
    from ..http import STRONG_MARKERS, Page
    if not ctx.fetcher.allowed(url):
        return Page(url, url, 0, "", error="robots.txt disallows")
    ctx.fetcher._wait(urlparse(url).netloc)
    try:
        r = ctx.fetcher.client.post(url, content=body.encode(), headers={"Content-Type": ctype})
    except (httpx.HTTPError, httpx.InvalidURL) as e:
        return Page(url, url, 0, "", error=type(e).__name__)
    text = r.text[:2_000_000]
    low = text[:20000].lower()
    why = f"HTTP {r.status_code}" if r.status_code in (401, 403, 429) else \
        "challenge page" if r.status_code != 200 and any(m in low for m in STRONG_MARKERS) else None
    return Page(url, str(r.url), r.status_code, text, blocked=why is not None, block_why=why)


def search(ctx, c: dict, term: str, page: int = 1):
    """The configured search call for one place (GET through the polite fetcher, or the page's own POST)."""
    if c.get("search"):
        return ctx.fetcher.get(_fill(str(c["search"]), term, page))
    post = c.get("post") if isinstance(c.get("post"), Mapping) else {}
    url = _fill(str(post.get("url") or ""), term, page, enc=lambda x: quote_plus(x))
    if post.get("json") is not None:
        body = json.dumps(_fill(post["json"], term, page, enc=lambda x: x))
        return _post(ctx, url, body, "application/json")
    return _post(ctx, url, _fill(str(post.get("body") or ""), term, page), "application/x-www-form-urlencoded")


def _blocked_until(ctx, name: str) -> str | None:
    until = ctx.db.kv_get(f"member_search_blocked_until:{name}")
    return until if until and until > ctx.now().date().isoformat() else None


def crawl(ctx, name: str, calls: int | None = None) -> dict:
    """Up to `calls` searches of the running sweep. A refusal stops this register for BLOCK_DAYS (logged)."""
    ensure_tables(ctx)
    c = cfg(ctx, name)
    calls = int(calls if calls is not None else c.get("calls_per_run") or 30)
    stats = {"calls": 0, "found": 0, "kept": 0, "new": 0}
    today = ctx.now().date()
    if _blocked_until(ctx, name):
        stats["stopped"] = "refused earlier - waiting"
        return stats
    sweep = start_sweep(ctx, name, c, today)
    if not sweep:
        return stats
    own = _own_hosts(name)
    paged = "{page}" in json.dumps({"s": c.get("search"), "p": c.get("post")}, default=str)
    max_pages = max(1, int(c.get("max_pages") or 1)) if paged else 1
    while stats["calls"] < calls and "stopped" not in stats:
        t = ctx.db.one("SELECT * FROM member_search_terms WHERE register=? AND sweep=? AND done=0 ORDER BY term "
                       "LIMIT 1", (name, sweep))
        if t is None:
            break
        start = int(t["pages"] or 0) if paged else 0   # pages read in an earlier run (cut off by its call limit)
        found0, kept0 = int(t["found"] or 0), int(t["kept"] or 0)
        found, kept, pages = found0, kept0, start
        mids: set = set()
        finished = False
        page_size = int(c.get("page_size") or 0)
        for page_no in range(start + 1, max_pages + 1):
            if stats["calls"] >= calls:
                break
            pg = search(ctx, c, t["term"], page_no)
            stats["calls"] += 1
            pages += 1
            if pg.blocked or pg.status in (401, 403, 429) or pg.error == "robots.txt disallows":
                why = pg.error or pg.block_why or f"HTTP {pg.status}"
                ctx.db.kv_set(f"member_search_blocked_until:{name}", (today + timedelta(days=BLOCK_DAYS)).isoformat())
                ctx.db.log_event("source_error", source=f"member_search:{name}",
                                 data={"error": f"refused ({why}) - stopped for {BLOCK_DAYS} days, no retry around it"})
                stats["stopped"] = why
                break
            if pg.status != 200 or pg.error:
                ctx.db.log_event("source_error", source=f"member_search:{name}",
                                 data={"error": pg.error or f"HTTP {pg.status}", "term": t["term"]})
                stats["stopped"] = pg.error or f"HTTP {pg.status}"
                break
            _, recs = records_of(pg.text, pg.final_url, own)
            fresh = [r for r in recs if r["mid"] not in mids]
            mids |= {r["mid"] for r in recs}
            found += len(recs)
            stamp = today.isoformat()
            with ctx.db.transaction():
                for r in fresh:
                    a = area_of(r["postcode"])
                    if a not in guess.OUR_AREAS:
                        continue
                    kept += 1
                    if not ctx.db.one("SELECT 1 FROM member_search_members WHERE register=? AND mid=?",
                                      (name, r["mid"])):
                        stats["new"] += 1
                    ctx.db.execute(
                        "INSERT INTO member_search_members(register, mid, name, legal_name, postcode, area, url, "
                        "company_no, first_seen, last_seen) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(register, mid) "
                        "DO UPDATE SET name=excluded.name, legal_name=excluded.legal_name, postcode=excluded.postcode, "
                        "area=excluded.area, url=COALESCE(excluded.url, url), "
                        "company_no=COALESCE(excluded.company_no, company_no), last_seen=excluded.last_seen",
                        (name, r["mid"], r["name"], r["legal_name"], r["postcode"], a, r["url"],
                         r.get("company_no"), stamp, stamp))
            if not fresh:
                finished = True
                break                                    # an empty / repeated page: this place is done
            n_items = items_in(pg.text) if page_size else None
            if n_items is not None and n_items < page_size:
                finished = True
                break                                    # a short page is the last one (no empty call after it)
        else:
            finished = True                              # max_pages read
        if "stopped" in stats:
            break
        ctx.db.execute("UPDATE member_search_terms SET done=?, pages=?, found=?, kept=?, at=datetime('now') "
                       "WHERE register=? AND term=?", (1 if finished else 0, pages, found, kept, name, t["term"]))
        stats["found"] += found - found0
        stats["kept"] += kept - kept0
        if not finished:
            break                                        # the run's calls are used up: this place goes on next run
    if stats["calls"] >= EMPTY_ALARM and not stats["found"]:
        ctx.db.log_event("source_error", source=f"member_search:{name}",
                         data={"error": f"no member in {stats['calls']} answers - has the search call changed? "
                                        "(run the probe)"})
    ctx.db.log_event("member_search_crawl", source=f"member_search:{name}", data=stats)
    return stats


# ---------------------------------------------------------------- website + store
def _done(ctx, name: str, mid: str, result: str, firm_id: int | None = None) -> None:
    ctx.db.execute("UPDATE member_search_members SET state='done', result=?, firm_id=COALESCE(?, firm_id), "
                   "done_at=datetime('now') WHERE register=? AND mid=?", (result, firm_id, name, mid))


def discover(ctx, name: str, store: Store, max_new: int, budget_s: float = 300.0) -> tuple[list[int], dict]:
    ensure_tables(ctx)
    reg = REGISTERS[name]
    t0 = time.monotonic()
    workers = int(ctx.tunables.get("finder", "guess_workers", default=8) or 8)
    ids: list[int] = []
    stats = {"looked_at": 0, "listing_site": 0, "guessed": 0, "added": 0}
    while len(ids) < max_new and not store.halt and time.monotonic() - t0 < budget_s:
        rows = ctx.db.all("SELECT * FROM member_search_members WHERE register=? AND state='new' "
                          "ORDER BY first_seen, mid LIMIT ?", (name, BATCH))
        if not rows:
            break
        todo = []
        for r in rows:
            stats["looked_at"] += 1
            names = [r["name"]] + ([r["legal_name"]] if r["legal_name"] else [])
            if any(store.name_blocked(n) for n in names):
                _done(ctx, name, r["mid"], "name on the do-not-contact / client / chain list")
                continue
            if store.known_name(r["name"]) or (r["legal_name"] and store.known_name(r["legal_name"])):
                _done(ctx, name, r["mid"], "already a firm we know (same name)")
                continue
            site = homepage(r["url"]) if r["url"] else None
            if site:
                stats["listing_site"] += 1
            todo.append((r, site))
        need = [(r["legal_name"] or r["name"], r["company_no"], r["postcode"], [r["name"]] if r["legal_name"] else [])
                for r, site in todo if not site]
        guesses = iter(guess.guess_many(ctx, need, workers=workers)) if need else iter(())
        for r, site in todo:
            how, proof = "listing link", None
            if not site:
                g = next(guesses)
                if not g.site:
                    _done(ctx, name, r["mid"], f"no website found ({g.reason})")
                    continue
                if (g.hints or {}).get("captcha"):
                    _done(ctx, name, r["mid"], "website loads a CAPTCHA everywhere")
                    continue
                site, how, proof = g.site, g.reason, g.proof
                stats["guessed"] += 1
            kw = f"{name}:{r['area']}"
            kw_id = keywords.ensure(ctx, kw, reg["source"], "core", r["area"])
            fid = store.add(name=r["legal_name"] or r["name"], website=site, source=reg["source"], keyword=kw,
                            segment="core", firm_type=reg["firm_type"], postcode=r["postcode"],
                            company_no=r["company_no"],
                            evidence={"listing": reg["label"], "how": how, "proof": proof})
            if fid:
                ids.append(fid)
                stats["added"] += 1
                ctx.db.execute("UPDATE keywords SET found=found+1 WHERE id=?", (kw_id,))
                _done(ctx, name, r["mid"], "added as a firm (checker next)", fid)
            else:
                _done(ctx, name, r["mid"], "website already known / in contact history / duplicate name")
    stats["seconds"] = round(time.monotonic() - t0, 1)
    stats["left"] = ctx.db.scalar("SELECT COUNT(*) FROM member_search_members WHERE register=? AND state='new'",
                                  (name,), default=0)
    ctx.db.log_event("member_search_run", source=f"member_search:{name}", data=stats)
    return ids, stats


def run(ctx, max_new: int = 80) -> dict:
    out: dict = {}
    for name in REGISTERS:
        if ctx.paused or not enabled(ctx, name):
            continue
        res: dict = {}
        try:
            res["crawl"] = crawl(ctx, name)
        except Exception as e:                           # a failed search never stops the lookups
            ctx.db.log_event("source_error", source=f"member_search:{name}",
                             data={"error": type(e).__name__, "msg": str(e)[:200]})
        _, res["lookups"] = discover(ctx, name, Store(ctx), max_new)
        out[name] = res
    return out


def pending(ctx) -> bool:
    """A switched-on register with places left in its sweep (or never swept) or members waiting for a lookup."""
    for name in REGISTERS:
        if not enabled(ctx, name):
            continue
        sweep = ctx.db.kv_get(f"member_search_sweep:{name}")
        if not sweep:
            return not _blocked_until(ctx, name)
        try:
            if ctx.db.scalar("SELECT COUNT(*) FROM member_search_members WHERE register=? AND state='new'", (name,),
                             default=0):
                return True
            if not _blocked_until(ctx, name) and ctx.db.scalar(
                    "SELECT COUNT(*) FROM member_search_terms WHERE register=? AND sweep=? AND done=0",
                    (name, sweep), default=0):
                return True
        except Exception:                                # noqa: BLE001 - no tables yet
            return True
    return False


# ---------------------------------------------------------------- the read-only probe
def _live_cfg(db, name: str) -> dict:
    """tunables finder.member_search.<name> from the live copy (read-only), {} when none."""
    try:
        row = db.one("SELECT value FROM tunables WHERE key='all'") if db is not None else None
        v = (json.loads(row["value"]).get("finder") or {}).get("member_search", {}).get(name) if row else None
        return v if isinstance(v, dict) else {}
    except Exception:                                    # noqa: BLE001 - no table (tests) / odd value
        return {}


def _known(db) -> tuple[set, set]:
    """(normalised firm names, domains) the bot already has, for 'new to us' counts."""
    names, doms = set(), set()
    try:
        for r in db.all("SELECT name, domain FROM firms"):
            k = Store.norm_name(r["name"])
            if k:
                names.add(k)
            if r["domain"]:
                doms.add(r["domain"])
        for r in db.all("SELECT DISTINCT domain FROM contact_history WHERE domain IS NOT NULL"):
            doms.add(r["domain"])
    except Exception:                                    # noqa: BLE001
        pass
    return names, doms


def summarise(recs: list[dict], known: tuple[set, set], out, show: int = 10) -> None:
    names, doms = known
    inside = [r for r in recs if in_area(r["postcode"])]
    new = [r for r in inside if Store.norm_name(r["name"]) not in names
           and (not r["url"] or (urlparse(r["url"]).hostname or "").removeprefix("www.") not in doms)]
    out(f"      members: {len(recs)}; in London + ~1 h {len(inside)}; with a website {sum(1 for r in recs if r['url'])}"
        f"; in area and new to us {len(new)}")
    for r in inside[:show]:
        out(f"        {r['name'][:50]:50} {r['postcode'] or '-':9} {r['url'] or '-'}"
            f"{'' if r in new else '  (known)'}")


def _browser_search(fetcher, url: str, term: str, out, renderer_factory=None, frames=()) -> list[dict]:
    """Open the search page in the headless browser (robots.txt checked, honest user agent), type the term into the
    public search box (never a box inside a contact form), press Enter, and return the XHR / fetch calls made. A page
    whose search sits in an embedded app (iframe) gets the iframe's own page opened the same way."""
    from types import SimpleNamespace
    if renderer_factory is None:
        from .render import Renderer
        renderer_factory = Renderer
    r = renderer_factory(SimpleNamespace(fetcher=fetcher))
    calls: list[dict] = []

    def on_response(resp):
        try:
            req = resp.request
            if req.resource_type not in ("xhr", "fetch"):
                return
            ctype = (resp.headers.get("content-type") or "").split(";")[0]
            body = ""
            if "json" in ctype or "html" in ctype or "text" in ctype:
                try:
                    body = resp.text()[:JSON_MAX]
                except Exception:                        # noqa: BLE001
                    body = ""
            try:
                post = (req.post_data or "")[:400]
            except Exception:                            # noqa: BLE001 - a binary body
                post = "(binary)"
            calls.append({"method": req.method, "status": resp.status, "ctype": ctype, "url": req.url, "post": post,
                          "body": body})
        except Exception:                                # noqa: BLE001 - one odd response never stops the probe
            pass
    try:
        r._start()
        r._page.on("response", on_response)
        page = r.get(url)
        out(f"    browser: status {page.status} blocked={page.blocked} error={page.error} final={page.final_url}")
        if not page.ok:
            return []
        picked = r._page.evaluate(PICK_JS)
        for fu in ([] if picked else list(frames)[:2]):
            fp = r.get(fu)
            out(f"    browser: embedded app {fu[:120]} -> status {fp.status} blocked={fp.blocked} error={fp.error}")
            if fp.ok and (picked := r._page.evaluate(PICK_JS)):
                break
        if not picked:
            out("    browser: no public search box found (only boxes inside contact forms, or none)")
            return []
        out(f"    browser: typing {term!r} into {picked}")
        n0 = len(calls)
        r._page.fill('[data-cf-probe="1"]', term)
        r._page.keyboard.press("Enter")
        try:
            r._page.wait_for_load_state("networkidle", timeout=15_000)
        except Exception:                                # noqa: BLE001
            pass
        if len(calls) == n0:
            clicked = r._page.evaluate(CLICK_JS)
            if clicked:
                out(f"    browser: Enter made no call; pressed the search button {clicked!r}")
                try:
                    r._page.wait_for_load_state("networkidle", timeout=15_000)
                except Exception:                        # noqa: BLE001
                    pass
        try:
            calls.append({"method": "DOM", "status": 200, "ctype": "text/html", "url": r._page.url, "post": "",
                          "body": r._page.content()[:2_000_000]})
        except Exception:                                # noqa: BLE001
            pass
    except Exception as e:                               # noqa: BLE001 - a probe reports, never crashes
        out(f"    browser: failed ({type(e).__name__}: {str(e)[:120]})")
    finally:
        r.close()
    return calls


PICK_JS = """() => {
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
                     return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const contact = e => { const f = e.form || e.closest('form');
    return !!(f && f.querySelector(
        'textarea, input[type=email], input[type=password], input[type=tel], input[type=file]')); };
  const ins = [...document.querySelectorAll('input[type=search], input[type=text], input:not([type])')]
      .filter(e => vis(e) && !contact(e) && !e.disabled && !e.readOnly);
  const strong = /postcode|post code|location|town|city|area|member|agent|business|company|firm/i;
  const weak = /search|name|find|query/i;
  const label = e => [e.name, e.id, e.placeholder, e.getAttribute('aria-label')].join(' ');
  const score = e => (strong.test(label(e)) ? 2 : 0) + (weak.test(label(e)) ? 1 : 0);
  ins.sort((a, b) => score(b) - score(a));
  if (!ins.length) return null;
  ins[0].setAttribute('data-cf-probe', '1');
  return label(ins[0]).trim().slice(0, 80) || 'the only text box';
}"""
CLICK_JS = """() => {
  const box = document.querySelector('[data-cf-probe="1"]');
  if (!box) return null;
  const scope = box.form || box.closest('section, div') || document;
  const b = [...scope.querySelectorAll('button, input[type=submit], a')]
      .find(e => /^\\s*(search|find|check|go|submit|look ?up)\\b/i.test(e.innerText || e.value || ''));
  if (!b) return null;
  b.click();
  return (b.innerText || b.value || '').trim().slice(0, 30);
}"""


def probe(name: str, term: str | None = None, browser: bool = True, out=print, fetcher=None, db=None,
          renderer_factory=None) -> int:
    """Read-only: what a person needs to decide on a register, and what the source would need. Nothing stored."""
    from ..tools.sitepolicy import FORBID, terms_passages
    reg = REGISTERS[name]
    if fetcher is None:
        from ..http import PoliteFetcher
        fetcher = PoliteFetcher(Path(tempfile.mkdtemp(prefix="member_search_")))
    known = _known(db)
    terms = [term] if term else list(PROBE_TERMS)
    own = tuple((urlparse(b).hostname or "").removeprefix("www.") for b in reg["bases"])
    out(f"{reg['label']} ({name}): read-only probe, nothing stored")
    home_html, home_url, legal = "", None, []
    for base in reg["bases"]:
        try:
            r = fetcher.client.get(base + "/robots.txt", timeout=30)
            body, ctype, final = r.text, r.headers.get("content-type", ""), str(r.url)
            agents = len(re.findall(r"(?im)^\s*user-agent\s*:", body))
            out(f"robots.txt {base}/robots.txt -> HTTP {r.status_code} {ctype.split(';')[0]} final={final}")
            if r.status_code == 200 and agents:
                for ln in [x.strip() for x in body.splitlines() if x.strip() and not x.strip().startswith("#")][:30]:
                    out(f"    {ln[:160]}")
            elif r.status_code == 200:
                out("    (not a robots file: an HTML page or no User-agent line -> no rules -> everything allowed)")
            else:
                out("    (no robots.txt -> everything allowed)")
        except Exception as e:                           # noqa: BLE001
            out(f"robots.txt {base}/robots.txt -> not readable ({type(e).__name__}); this host may not exist")
            continue
        home = fetcher.get(base + "/")
        out(f"home {base}/ -> status {home.status} blocked={home.blocked} error={home.error} final={home.final_url}")
        if home.ok and not home_html:
            home_html, home_url = home.text, home.final_url
    if not home_html:
        out("=> STOP: no home page readable")
        return 1
    hb = f"{urlparse(home_url).scheme}://{urlparse(home_url).netloc}"
    found = links_of(home_html, home_url, SEARCH_LINK)
    legal = links_of(home_html, home_url, LEGAL_LINK)
    out(f"search links on the home page ({hb}): " + (", ".join(f"{u} [{t}]" for u, t in found[:8]) or "none"))
    out("legal / policy links (a person reads these before switching on): "
        + (", ".join(u for u, _ in legal[:10]) or "none"))
    pages = [u for u, _ in found] + [hb + p for p in reg["pages"] if hb + p not in [u for u, _ in found]]
    forbid_n, read_n = 0, 0
    for u, _ in [x for x in legal if READ_LINK.search(x[1] + " " + urlparse(x[0]).path)][:3]:
        t = fetcher.get(u)
        if not t.ok:
            out(f"  terms {u}: not readable ({t.error or t.block_why or t.status})")
            continue
        read_n += 1
        keep, forbid = terms_passages(t.text)
        forbid_n += len(forbid)
        out(f"  terms {u}: {len(keep)} passages on automated use / reuse, {len(forbid)} that look like a ban (!!)")
        for s in keep[:12]:
            out(f"    {'!! ' if FORBID.search(s) else '> '}{s[:300]}")
    search_pages, tried = [], 0
    for u in pages:
        if tried >= 5:
            break
        if not fetcher.allowed(u):
            out(f"  page {u}: DISALLOWED by robots.txt (not read)")
            continue
        pg = fetcher.get(u)
        tried += 1
        if not pg.ok:
            out(f"  page {u}: {pg.error or pg.block_why or pg.status}")
            continue
        if pg.final_url.rstrip("/") == home_url.rstrip("/") and u.rstrip("/") != home_url.rstrip("/"):
            out(f"  page {u}: sends us to the home page (no such page)")
            continue
        fs = forms_of(pg.text, pg.final_url)
        assets = page_assets(pg.text, pg.final_url)
        kind, recs = records_of(pg.text, pg.final_url, own)
        out(f"  page {pg.final_url}: {len(fs)} form(s), {len(recs)} member cards as served, iframes "
            f"{assets['iframes'] or '-'}, other script hosts {assets['script_hosts'] or '-'}")
        heads = [" ".join(h.get_text(" ").split())[:80] for h in BeautifulSoup(pg.text, "lxml").find_all(
            ["h1", "h2", "h3", "label"])][:8]
        if heads:
            out(f"    headings / labels: {' | '.join(h for h in heads if h)}")
        if TOKEN_FIELD.search(pg.text):
            out("    note: the page loads a CAPTCHA / challenge script (the search may need a token: then NOT usable)")
        for f in fs[:4]:
            out(f"    form {f['method'].upper()} {f['action'][:120]} fields "
                + ", ".join(f"{x['name'] or '?'}:{x['type']}{('(' + x['hint'] + ')') if x['hint'] else ''}"
                            for x in f['fields'][:8])
                + (f" hidden {f['hidden'][:6]}" if f['hidden'] else "")
                + ("  -> CONTACT FORM: never used" if f["contact"] else ""))
        from ..tools.sitepolicy import listing_candidates
        for k, cu in listing_candidates(pg.text, pg.final_url)[:8]:
            out(f"    endpoint in page ({k}): {cu[:150]} -> {'ALLOWED' if fetcher.allowed(cu) else 'DISALLOWED'}")
        search_pages.append((pg.final_url, fs, assets["iframes"]))
    if not search_pages:
        out("  no member-search page found among the home page's links / the usual addresses")
    cfg = _live_cfg(db, name)
    if not term and str(cfg.get("places") or "") == "postcode_districts":
        terms = list(PROBE_DISTRICTS)                    # SOURCES-ON: a postcode search is tried with districts
    for t in terms:
        out(f"test search {t!r}:")
        if cfg.get("search"):
            u = str(cfg["search"]).replace("{q}", quote_plus(t)).replace("{page}", "1")
            pg = fetcher.get(u, use_cache=False)
            out(f"    configured search {u[:150]} -> status {pg.status} blocked={pg.blocked} error={pg.error}")
            if pg.ok:
                kind, recs = records_of(pg.text, pg.final_url, own)
                out(f"      answer: {kind}")
                summarise(recs, known, out)
            continue
        get_urls = [x for x in (search_form_url(f, t) for _, fs, _ in search_pages for f in fs) if x]
        for u in get_urls[:1]:
            pg = fetcher.get(u, use_cache=False)
            out(f"    GET search form {u[:150]} -> status {pg.status} blocked={pg.blocked} error={pg.error}")
            if pg.ok:
                kind, recs = records_of(pg.text, pg.final_url, own)
                summarise(recs, known, out)
        if not browser or not search_pages:
            continue
        calls = _browser_search(fetcher, search_pages[0][0], t, out, renderer_factory, search_pages[0][2])
        for c in calls:
            if c["method"] == "DOM":
                kind, recs = records_of(c["body"], c["url"], own)
                out(f"    page after the search ({c['url'][:120]}): member cards in the page")
                summarise(recs, known, out)
                continue
            ok = fetcher.allowed(c["url"])
            out(f"    call {c['method']} {c['status']} {c['ctype']} {c['url'][:160]} -> robots "
                f"{'ALLOWED' if ok else 'DISALLOWED'}")
            if c["post"]:
                out(f"      post: {c['post'][:200]}")
            if TOKEN_FIELD.search(c["url"] + " " + (c["post"] or "")):
                out("      !! this call carries a CAPTCHA / challenge token: NOT usable (no CAPTCHA solving)")
            utpl, btpl = template_of(c["url"], c["post"], t)
            if utpl:
                out(f"      search template: {utpl[:200]}" + (f"  body: {btpl[:200]}" if btpl else ""))
            if c["body"]:
                kind, recs = records_of(c["body"], c["url"], own)
                if recs:
                    out(f"      answer: {kind}" + (f"; fields {shape(c['body'])}" if kind == "json" else ""))
                    summarise(recs, known, out)
                elif kind == "json":
                    out(f"      json (no member records found): {c['body'][:240]}")
        if not [c for c in calls if c["method"] != "DOM"]:
            out("    no XHR / fetch calls seen")
    out("Verdict: robots lines + terms passages above are for a person to read; terms pages read "
        f"{read_n}, passages that look like a ban {forbid_n}. Switch on only after that (tunables "
        f"finder.member_search.{name}: enabled true + the search template).")
    return 0


def report(db) -> str:
    lines = ["Member-search registers (PRS / client money protection)"]
    for name, reg in REGISTERS.items():
        try:
            sweep = db.kv_get(f"member_search_sweep:{name}")
            if not sweep:
                lines.append(f"{reg['label']} ({name}): never searched")
                continue
            lines.append(f"{reg['label']} ({name}): sweep {sweep}; refused until "
                         f"{db.kv_get(f'member_search_blocked_until:{name}') or '-'}")
            t = db.one("SELECT COUNT(*) n, SUM(done) d, SUM(found) f, SUM(kept) k FROM member_search_terms WHERE "
                       "register=? AND sweep=?", (name, sweep))
            lines.append(f"  places {t['d'] or 0}/{t['n']} searched, {t['f'] or 0} members in answers, "
                         f"{t['k'] or 0} in area")
            by = db.all("SELECT state, COUNT(*) n FROM member_search_members WHERE register=? GROUP BY state", (name,))
            lines.append("  members: " + (" · ".join(f"{r['state']} {r['n']}" for r in by) or "none"))
            for r in db.all("SELECT result, COUNT(*) n FROM member_search_members WHERE register=? AND result IS NOT "
                            "NULL GROUP BY result ORDER BY n DESC LIMIT 6", (name,)):
                lines.append(f"    {r['result']}: {r['n']}")
            st = db.all("SELECT status, COUNT(*) n FROM firms WHERE source=? GROUP BY status ORDER BY n DESC",
                        (reg["source"],))
            lines.append("  firms added: " + (" · ".join(f"{r['status']} {r['n']}" for r in st) or "none"))
        except Exception:                                # noqa: BLE001 - tables not created yet
            lines.append(f"{reg['label']} ({name}): nothing yet")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.member_search",
                                 description="Read-only: member-search register probe / report.")
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--register", choices=sorted(REGISTERS), default="prs")
    ap.add_argument("--term", help="a place to search for (default: Croydon, then SE1)")
    ap.add_argument("--no-browser", action="store_true", help="skip the headless-browser test search")
    a = ap.parse_args(argv)
    from ..audit import RODB
    from ..config import load_settings
    db = RODB(load_settings().db_path)
    if a.probe:
        t = a.term.strip() if a.term else None
        if t:                                            # 'se1' -> 'SE1' (a postcode district), 'croydon' -> 'Croydon'
            t = t.upper() if re.fullmatch(r"(?i)[a-z]{1,2}\d[a-z\d]?", t) else t.title()
        return probe(a.register, t, browser=not a.no_browser, db=db)
    print(report(db))
    return 0


if __name__ == "__main__":
    sys.exit(main())
