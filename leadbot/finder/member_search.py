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
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qsl, quote, quote_plus, urljoin, urlparse

from bs4 import BeautifulSoup

from . import guess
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


def _record(d: dict, own_hosts: tuple[str, ...]) -> dict | None:
    flat = _flat(d)
    names = [(k, str(v)) for k, v in flat if NAME_KEY.match(k.split(".")[-1]) and isinstance(v, str) and v.strip()]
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
    return {"mid": (rid or f"{name.lower()}|{pc}")[:80], "name": name,
            "legal_name": " ".join(legal[0].split())[:200] if legal and legal[0] != name else None,
            "postcode": pc, "url": site}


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
        for el in card.find_all(["h1", "h2", "h3", "h4", "h5", "strong", "b", "a", "span", "div", "p"]):
            t = " ".join(el.get_text(" ").split())
            if 3 <= len(t) <= 120 and not UK_PC.search(t.upper()) and not re.search(r"(?i)^(?:view|more|details|"
                                                                                     r"website|visit|email|call|tel|"
                                                                                     r"phone|show on map)\b", t):
                name = t
                break
        if not name:
            continue
        site = None
        for a in card.find_all("a", href=True):
            u = urljoin(base, a["href"])
            if urlparse(u).scheme in ("http", "https") and (site := website_of(u, own)):
                break
        out.append({"mid": f"{name.lower()}|{pc}"[:80], "name": name[:200], "legal_name": None, "postcode": pc,
                    "url": site})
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
        req = resp.request
        if req.resource_type not in ("xhr", "fetch"):
            return
        ctype = (resp.headers.get("content-type") or "").split(";")[0]
        body = ""
        if "json" in ctype or "html" in ctype or "text" in ctype:
            try:
                body = resp.text()[:JSON_MAX]
            except Exception:                            # noqa: BLE001
                body = ""
        calls.append({"method": req.method, "status": resp.status, "ctype": ctype, "url": req.url,
                      "post": (req.post_data or "")[:400], "body": body})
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
  const words = /postcode|post code|location|town|city|area|search|member|agent|business|company|name|find/i;
  const label = e => [e.name, e.id, e.placeholder, e.getAttribute('aria-label')].join(' ');
  ins.sort((a, b) => (words.test(label(b)) ? 1 : 0) - (words.test(label(a)) ? 1 : 0));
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
            utpl, btpl = template_of(c["url"], c["post"], t)
            if utpl:
                out(f"      search template: {utpl[:200]}" + (f"  body: {btpl[:200]}" if btpl else ""))
            if c["body"]:
                kind, recs = records_of(c["body"], c["url"], own)
                if recs:
                    out(f"      answer: {kind}")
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
    try:
        for r in db.all("SELECT register, state, COUNT(*) n FROM member_search_members GROUP BY register, state"):
            lines.append(f"  {r['register']}: {r['state']} {r['n']}")
    except Exception:                                    # noqa: BLE001 - tables not created yet
        lines.append("  nothing yet")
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
        return probe(a.register, a.term.title() if a.term else None, browser=not a.no_browser, db=db)
    print(report(db))
    return 0


if __name__ == "__main__":
    sys.exit(main())
