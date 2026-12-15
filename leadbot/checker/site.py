"""Polite crawl of a firm's own site (max ~6 pages) and extraction of text, emails, phones, legal statements,
postcodes and the contact form. Uses ctx.fetcher (robots.txt, per-host delay, cache)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import unquote, urljoin, urlparse

from bs4 import BeautifulSoup

from ..db import norm_domain

MAX_PAGES = 6
HINTS = {
    "contact": re.compile(r"contact|get-?in-?touch|find-us|reach-us|enquir", re.I),
    "about": re.compile(r"about|who-?we-?are|our-?story|our-?company|history|team|people|meet-", re.I),
}
FALLBACK = {"contact": ["/contact-us", "/contact"], "about": ["/about-us", "/about"]}
SKIP_EXT = (".pdf", ".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".zip", ".doc", ".docx", ".mp4", ".xml")
BLOCK_TAGS = ["p", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "td", "th", "table",
              "section", "article", "header", "footer", "nav", "aside", "main", "blockquote", "address",
              "dd", "dt", "figcaption", "form", "label", "option", "button"]
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?:\+44\s?(?:\(0\)\s?)?|\b0)\d(?:[\s-]?\d){8,9}\b")
POSTCODE_RE = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?)\s?(\d[A-Z]{2})\b")
CO_NO_RE = re.compile(
    r"(?:company|registered|registration|reg\.?)\s*(?:in\s+(?:england(?:\s*(?:and|&)\s*wales)?|wales|scotland))?"
    r"\s*[,:]?\s*(?:company\s*)?(?:registration\s*)?(?:no\.?|number|num\.?|#)\s*[:.]?\s*"
    r"((?:SC|NI|OC|SO|NC|R0|CE|CS|FC)?\s?\d{6,8})\b", re.I)
NOT_CO_NO = re.compile(r"charit|vat|society|fca|financial conduct|\bico\b|data protection|redress|ombudsman|"
                       r"propertymark|arla|naea|rics|membership|licen[cs]e", re.I)
SOCIETY_RE = re.compile(r"registered\s+society|co-?operative\s+and\s+community\s+benefit\s+societ|"
                        r"industrial\s+and\s+provident\s+societ", re.I)
CIO_RE = re.compile(r"charitable\s+incorporated\s+organi[sz]ation", re.I)
CHARTER_RE = re.compile(r"incorporated\s+by\s+royal\s+charter", re.I)
CHARITY_RE = re.compile(r"charity\s*(?:reg(?:istration|istered)?\.?\s*)?(?:no\.?|number)\s*[:.]?\s*\d{6,7}", re.I)
CAPTCHA_RE = re.compile(r"g-recaptcha|recaptcha|h-captcha|hcaptcha|cf-turnstile|frc-captcha|captcha", re.I)
NO_SOLICIT_RE = re.compile(r"no (?:sales|marketing|solicitation)|unsolicited|not (?:accept|welcome)\w* (?:sales|"
                           r"marketing)|(?:sales|marketing) (?:calls|emails|enquiries) (?:are )?not", re.I)
REPAIR_FORM_RE = re.compile(r"report (?:a )?repair|repair request|maintenance request|reporting (?:a )?(?:repair|fault)",
                            re.I)
CAREERS_RE = re.compile(r"careers?|vacanc|job application|upload (?:your )?cv|apply for (?:a|this) (?:job|role)", re.I)


@dataclass
class SitePage:
    url: str
    kind: str            # home | contact | about
    text: str            # visible text, whitespace normalised (quotes are verified against this)
    blocks: list[str]    # block-level pieces of the same text


@dataclass
class Site:
    domain: str
    pages: list[SitePage] = field(default_factory=list)
    domains: set[str] = field(default_factory=set)       # firm domain + where the home page landed
    strong: str = ""                                       # home title + meta description + h1 (lowercase)
    emails: dict[str, str] = field(default_factory=dict)  # email -> source url
    phones: dict[str, str] = field(default_factory=dict)  # 44xxxxxxxxxx -> source url
    postcodes: dict[str, str] = field(default_factory=dict)
    company_numbers: list[tuple[str, str, str]] = field(default_factory=list)   # (number, quote, url)
    statements: dict[str, tuple[str, str]] = field(default_factory=dict)        # society/cio/charter/charity
    form_url: str | None = None
    form_flags: dict = field(default_factory=dict)
    error: str | None = None

    @property
    def text(self) -> str:
        return "\n".join(p.text for p in self.pages)


def cf_decode(hexstr: str) -> str:
    """Cloudflare email protection (data-cfemail / #hex)."""
    try:
        key = int(hexstr[:2], 16)
        return "".join(chr(int(hexstr[i:i + 2], 16) ^ key) for i in range(2, len(hexstr) - 1, 2))
    except ValueError:
        return ""


def norm_phone(p: str) -> str | None:
    d = re.sub(r"\D", "", p)
    if d.startswith("440"):
        d = "44" + d[3:]
    elif d.startswith("0"):
        d = "44" + d[1:]
    return d if d.startswith("44") and 11 <= len(d) <= 13 else None


def norm_company_no(raw: str) -> str:
    raw = raw.replace(" ", "").upper()
    m = re.match(r"([A-Z]{2})?(\d+)$", raw)
    if not m:
        return raw
    return (m.group(1) + m.group(2).zfill(6)) if m.group(1) else m.group(2).zfill(8)


def _visible(soup: BeautifulSoup) -> tuple[str, list[str]]:
    for t in soup(["script", "style", "noscript", "svg", "template", "iframe", "head"]):
        t.decompose()
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for t in soup.find_all(BLOCK_TAGS):
        t.insert_before("\n")
        t.insert_after("\n")
    raw = soup.get_text("")
    blocks = [" ".join(b.split()) for b in raw.split("\n")]
    return " ".join(raw.split()), [b for b in blocks if b]


def _sentence_around(text: str, start: int, end: int) -> str:
    a = max(text.rfind(". ", 0, start) + 2, start - 200, 0)
    b = text.find(". ", end + 25)            # skip 'No. 1234R' right after the match
    b = min(b + 1 if b != -1 else len(text), end + 200)
    return text[a:b].strip()


def _same_site(url: str, domains: set[str]) -> bool:
    d = norm_domain(url) or ""
    return any(d == x or d.endswith("." + x) for x in domains)


def _parse(site: Site, url: str, html: str, kind: str) -> SitePage:
    soup = BeautifulSoup(html, "lxml")
    if kind == "home":
        bits = [soup.title.get_text(" ") if soup.title else ""]
        for m in soup.find_all("meta", attrs={"name": "description"}) + soup.find_all("meta", property="og:site_name"):
            bits.append(m.get("content") or "")
        bits += [h.get_text(" ") for h in soup.find_all("h1")[:2]]
        site.strong = " ".join(" ".join(bits).split()).lower()
    # emails: mailto, Cloudflare, plain text
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.lower().startswith("mailto:"):
            _add_email(site, unquote(href[7:].split("?")[0]), url)
        elif "email-protection#" in href:
            _add_email(site, cf_decode(href.split("#", 1)[1]), url)
        elif href.lower().startswith("tel:"):
            p = norm_phone(unquote(href[4:]))
            if p:
                site.phones.setdefault(p, url)
    for el in soup.select("[data-cfemail]"):
        dec = cf_decode(el["data-cfemail"])
        el.replace_with(dec)
        _add_email(site, dec, url)
    # contact form: a <form> with a <textarea>
    if site.form_url is None:
        for form in soup.find_all("form"):
            if form.find("textarea") is None:
                continue
            ftext = form.get_text(" ") + " " + url
            flags = {"has_form": True, "captcha": bool(CAPTCHA_RE.search(str(form)) or CAPTCHA_RE.search(html)),
                     "resident_repair_form": bool(REPAIR_FORM_RE.search(ftext)),
                     "careers": bool(CAREERS_RE.search(ftext))}
            if not (flags["resident_repair_form"] or flags["careers"]):
                site.form_url, site.form_flags = url, flags
                break
    text, blocks = _visible(soup)
    if site.form_url == url:
        site.form_flags["no_solicitation"] = bool(NO_SOLICIT_RE.search(text))
    deob = re.sub(r"\s*[\[(]\s*at\s*[\])]\s*", "@", text, flags=re.I)
    deob = re.sub(r"\s*[\[(]\s*dot\s*[\])]\s*", ".", deob, flags=re.I)
    for e in EMAIL_RE.findall(deob):
        _add_email(site, e, url)
    for m in PHONE_RE.finditer(text):
        p = norm_phone(m.group(0))
        if p:
            site.phones.setdefault(p, url)
    for m in POSTCODE_RE.finditer(text):
        site.postcodes.setdefault(f"{m.group(1)} {m.group(2)}", url)
    for m in CO_NO_RE.finditer(text):
        if NOT_CO_NO.search(text[max(0, m.start() - 40):m.end()]):
            continue
        no = norm_company_no(m.group(1))
        if no not in [c[0] for c in site.company_numbers]:
            site.company_numbers.append((no, _sentence_around(text, m.start(), m.end()), url))
    for key, rx in (("society", SOCIETY_RE), ("cio", CIO_RE), ("charter", CHARTER_RE), ("charity", CHARITY_RE)):
        m = rx.search(text)
        if m and key not in site.statements:
            site.statements[key] = (_sentence_around(text, m.start(), m.end()), url)
    return SitePage(url=url, kind=kind, text=text, blocks=blocks)


def _add_email(site: Site, email: str, url: str) -> None:
    e = email.strip().strip(".").lower()
    if EMAIL_RE.fullmatch(e) and not e.endswith(SKIP_EXT) and len(e) <= 80:
        site.emails.setdefault(e, url)


def _links(html: str, base: str, domains: set[str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {"contact": [], "about": []}
    soup = BeautifulSoup(html, "lxml")
    for a in soup.find_all("a", href=True):
        url = urljoin(base, a["href"].strip()).split("#")[0]
        p = urlparse(url)
        if p.scheme not in ("http", "https") or not _same_site(url, domains) or p.path.lower().endswith(SKIP_EXT):
            continue
        if p.path in ("", "/"):
            continue
        label = p.path + " " + a.get_text(" ")
        for kind, rx in HINTS.items():
            if rx.search(label) and url not in out[kind]:
                out[kind].append(url)
                break
    return out


def crawl(fetcher, website: str | None, domain: str, max_pages: int = MAX_PAGES) -> Site:
    site = Site(domain=domain, domains={domain})
    start = website if website and website.startswith("http") else f"https://{domain}/"
    home = fetcher.get(start)
    if not home.ok:
        site.error = home.error or ("blocked" if home.blocked else f"HTTP {home.status}")
        return site
    final = norm_domain(home.final_url)
    if final:
        site.domains.add(final)
    links = _links(home.text, home.final_url, site.domains)
    site.pages.append(_parse(site, home.final_url, home.text, "home"))
    base = f"{urlparse(home.final_url).scheme}://{urlparse(home.final_url).netloc}"
    plan = [("contact", u) for u in links["contact"][:2]] + [("about", u) for u in links["about"][:3]]
    for kind in ("contact", "about"):
        if not links[kind]:
            plan += [(kind, base + FALLBACK[kind][0])]
    seen = {home.final_url.rstrip("/")}
    for kind, url in plan:
        if len(site.pages) >= max_pages:
            break
        if url.rstrip("/") in seen:
            continue
        seen.add(url.rstrip("/"))
        page = fetcher.get(url)
        if page.ok and _same_site(page.final_url, site.domains):
            site.pages.append(_parse(site, page.final_url, page.text, kind))
    return site
