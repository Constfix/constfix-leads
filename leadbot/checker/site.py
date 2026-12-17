"""Polite crawl of a firm's own site (max ~6 pages) and extraction of text, emails, phones, legal statements,
postcodes and the contact form. Uses ctx.fetcher (robots.txt, per-host delay, cache)."""
from __future__ import annotations

import html as _html
import re
from dataclasses import dataclass, field
from urllib.parse import unquote, unquote_plus, urljoin, urlparse

from bs4 import BeautifulSoup

from ..db import norm_domain
from . import fixflags, rules

MAX_PAGES = 7      # home + contact + about pages; the extra form pages only when no usable form yet
HINTS = {
    "contact": re.compile(r"contact|get-?in-?touch|find-us|reach-us|enquir|inquir|talk-?to-?us|speak-?to-?us", re.I),
    # pages that sometimes carry the general enquiry form (only used when no usable form was found yet)
    "contact2": re.compile(r"landlords?\b|request-?a-?call|call-?back|book-?a-?valuation|free-?valuation", re.I),
    "about": re.compile(r"about|who-?we-?are|our-?story|our-?company|history|team|people|meet-", re.I),
    # what the firm does (read only when the home / about / contact pages don't show a target type)
    "services": re.compile(r"services?|what[\s_-]?we[\s_-]?do|block[\s_-]?manag|property[\s_-]?manag|estate[\s_-]?manag|"
                           r"leasehold|lettings?|letting[\s_-]?agen|managing[\s_-]?agen|residential[\s_-]?manag|"
                           r"\brtm\b|\brmc\b|right[\s_-]?to[\s_-]?manage|housing|freehold|surveys?|surveying|"
                           r"fire[\s_-]?(?:risk|safety)|eicr|loss[\s_-]?(?:adjust|assess)", re.I),
}
FALLBACK = {"contact": ["/contact-us", "/contact", "/get-in-touch"], "about": ["/about-us", "/about"]}
# The firm's legal pages (agent 13, 15 Dec): read only when the corporate (PECR) check found nothing on the usual
# pages. Letting / managing agents publish a complaints procedure, and a privacy notice names the data controller,
# so the firm's own 'X Ltd' or company number is often only there. Best first; at most 3 fetches per firm.
LEGAL_KINDS = (
    ("privacy", re.compile(r"privacy|data[\s_-]?protection|gdpr", re.I)),
    ("terms", re.compile(r"terms|t\s*&\s*c|t-and-c|conditions|disclaimer", re.I)),
    ("complaints", re.compile(r"complain", re.I)),
    ("legal", re.compile(r"legal|imprint|company[\s_-]?(?:info|details|information)|regulatory", re.I)),
    ("cookies", re.compile(r"cookie", re.I)),
)
LEGAL_FALLBACK = ["/privacy-policy", "/privacy", "/terms-and-conditions", "/terms", "/complaints-procedure",
                  "/cookie-policy"]
LEGAL_MAX_FETCHES = 3
SKIP_EXT = (".pdf", ".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".zip", ".doc", ".docx", ".mp4", ".xml")
BLOCK_TAGS = ["p", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "td", "th", "table",
              "section", "article", "header", "footer", "nav", "aside", "main", "blockquote", "address",
              "dd", "dt", "figcaption", "form", "label", "option", "button"]
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
# plain-text addresses need a clean left edge (start, space or punctuation other than address characters)
# BLOCKB 16 Dec (R2 round 4: 'troudgreen@davidandrew.co.uk' stored for the Stroud Green branch): an address in page
# text must start where a word starts - at the start, after a space or after punctuation that ends a word - never in
# the middle of a word, after an HTML entity ('&#115;troudgreen@') or a backslash escape ('\nstroudgreen@'). Such a
# match is dropped (text_emails), never cut down to the part that happened to look like an address.
EMAIL_LEFT = "\\s\u200b\u200c\u200d\u2060\ufeff()\\[\\]{}<>\"'\u2018\u2019\u201c\u201d\u00ab\u00bb:,;|*\u2022\u00b7/\u2013\u2014"
EMAIL_TEXT_RE = re.compile(r"(?<![^" + EMAIL_LEFT + r"])([A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*"
                           r"\.[A-Za-z]{2,})")
_ENTITY_BEFORE = re.compile(r"&#?[0-9A-Za-z]{1,10};$")
PHONE_RE = re.compile(r"(?:\+44\s?(?:\(0\)\s?)?|\b0)\d(?:[\s-]?\d){8,9}\b")
POSTCODE_RE = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?)\s?(\d[A-Z]{2})\b")
CO_NO_RE = re.compile(
    r"(?:company|registered|registration|reg\.?)\s*(?:in\s+(?:england(?:\s*(?:and|&)\s*wales)?|wales|scotland))?"
    r"\s*[,:]?\s*(?:company\s*)?(?:registration\s*)?(?:no\.?|number|num\.?|#)\s*[:.]?\s*"
    r"((?:SC|NI|OC|SO|NC|R0|CE|CS|FC)?\s?\d{6,8})\b", re.I)
_NATION = r"(?:england(?:\s*(?:and|&)\s*wales)?|wales|scotland|northern\s+ireland|the\s+uk|the\s+united\s+kingdom)"
_CO_NO_DIGITS = r"((?:SC|NI|OC|SO|NC|R0|CE|CS|FC)?\s?\d{6,8})\b"
# wordings the old pattern missed (live footers): 'Registered in England and Wales: 08123456', 'Registered in
# England & Wales 08123456', '... with company number 08123456', 'Co. No. 08123456', 'Company Number - 08123456',
# 'CRN: 08123456'. Every number is still confirmed with Companies House before it counts.
CO_NO_RE2 = re.compile(
    r"\b(?:(?:company|registered|registration|reg\.?|co\.?)\s*(?:in\s+" + _NATION + r"\s*)?[,:.]?\s*"
    r"(?:(?:with|under)\s+)?(?:company\s*)?(?:registration\s*|reg\.?\s*)?(?:no\.?|number|num\.?|#)\s*[:.#\-\u2013]*\s*"
    r"|registered\s+in\s+" + _NATION + r"\s*[,:.\-\u2013]?\s*(?:(?:with|under)\s+)?(?:company\s+)?"
    r"(?:registration\s+)?(?:(?:no\.?|number)\s*[:.#\-\u2013]*\s*)?"
    r"|crn\s*[:.#\-\u2013]*\s*)" + _CO_NO_DIGITS, re.I)
NOT_CO_NO = re.compile(r"charit|vat|society|fca|financial conduct|\bico\b|data protection|redress|ombudsman|"
                       r"propertymark|arla|naea|rics|membership|licen[cs]e", re.I)
_CO_NO_CUT = re.compile(r"[.|\u2022\u00b7;]\s")
SOCIETY_RE = re.compile(r"registered\s+society|co-?operative\s+and\s+community\s+benefit\s+societ|"
                        r"industrial\s+and\s+provident\s+societ", re.I)
# (IMP6 16 Dec: a society's FCA number / 'community benefit society' now count only through checker/society.py -
# the number must be an active registered society at Companies House with the firm's name)
CIO_RE = re.compile(r"charitable\s+incorporated\s+organi[sz]ation", re.I)
CHARTER_RE = re.compile(r"incorporated\s+by\s+royal\s+charter", re.I)
CHARITY_RE = re.compile(r"charity\s*(?:reg(?:istration|istered)?\.?\s*)?(?:no\.?|number)\s*[:.]?\s*\d{6,7}", re.I)
# ---- CAPTCHA (conservative: any of these on the form's page = a CAPTCHA form; Ray only wants forms without one)
CAPTCHA_KINDS = [
    ("recaptcha", re.compile(r"g-recaptcha|grecaptcha|recaptcha/(?:api|enterprise)\.js|google\.com/recaptcha|"
                             r"gstatic\.com/recaptcha|recaptcha\.net|wpcf7-recaptcha|wpforms-recaptcha|"
                             r"gform_recaptcha|ginput_recaptcha|recaptcha", re.I)),
    ("hcaptcha", re.compile(r"h-captcha|hcaptcha", re.I)),
    ("turnstile", re.compile(r"cf-turnstile|challenges\.cloudflare\.com/turnstile|turnstile/v0", re.I)),
    ("friendly_captcha", re.compile(r"frc-captcha|friendlycaptcha|friendly-challenge|friendly-captcha", re.I)),
    ("mtcaptcha", re.compile(r"mtcaptcha", re.I)),
    ("arkose", re.compile(r"funcaptcha|arkoselabs", re.I)),
    ("aws_waf", re.compile(r"awswaf|aws-waf-token|captcha\.awswaf", re.I)),
    ("geetest", re.compile(r"geetest", re.I)),
    ("captcha", re.compile(r"captcha|securimage", re.I)),       # anything else that calls itself a captcha
]
# per-form CAPTCHA details stored with the form flags (leadbot/forms/captcha.py note_fields)
CAPTCHA_NOTE_KEYS = ("captcha_type", "captcha_effort", "captcha_evidence", "captcha_elsewhere", "captcha_ambiguous")
# plugin settings that say the captcha is OFF ("recaptcha":false, "captcha_enabled":"0") are not a captcha
CAPTCHA_OFF_RE = re.compile(r"""["']?[\w-]*captcha[\w-]*["']?\s*[:=]\s*(?:false|0|null|["'](?:0|no|off|false)?["'])""", re.I)
# a question a person has to answer: "What is 3 + 4?", "anti-spam question", "are you human"
QUIZ_RE = re.compile(
    r"\b(?:what\s+is|what's|solve|calculate|sum\s+of|please\s+add)\s*:?\s*\d+\s*(?:\+|plus|-|\u2212|minus|x|\u00d7|\*|times)"
    r"\s*\d+|\b\d+\s*(?:\+|plus|minus|\u00d7|x)\s*\d+\s*=|\b(?:one|two|three|four|five|six|seven|eight|nine|ten)\s+"
    r"(?:plus|add|minus|times)\s+(?:one|two|three|four|five|six|seven|eight|nine|ten)\b|anti[\s-]?spam\s+question|"
    r"security\s+question|are\s+you\s+(?:a\s+)?human|not\s+a\s+robot|prove\s+you(?:'re|\s+are)\s+(?:a\s+)?human|"
    r"human\s+verification|enter\s+the\s+(?:code|characters|letters)\s+(?:shown|above|below|in\s+the\s+image)", re.I)
# forms that only exist after JavaScript runs (or in an iframe): the browser decides
JS_FORM_RE = [
    ("hubspot", re.compile(r"js(?:-eu1)?\.hsforms\.net|hbspt\.forms\.create|hs-form-iframe|forms\.hsforms\.com", re.I)),
    ("typeform", re.compile(r"embed\.typeform\.com|typeform\.com/to/|data-tf-widget", re.I)),
    ("jotform", re.compile(r"jotform\.com|jotfor\.ms", re.I)),
    ("wix", re.compile(r"wix-forms|wixforms|static\.parastorage\.com|_wixCIDX|wix-warmup-data", re.I)),
    ("google_forms", re.compile(r"docs\.google\.com/forms|forms\.gle/", re.I)),
    ("microsoft_forms", re.compile(r"forms\.office\.com", re.I)),
    ("cognito", re.compile(r"cognitoforms\.com", re.I)),
    ("formstack", re.compile(r"formstack\.com", re.I)),
    ("zoho", re.compile(r"forms\.zoho|zohopublic\.", re.I)),
    ("tally", re.compile(r"tally\.so/", re.I)),
    ("wufoo", re.compile(r"wufoo\.com", re.I)),
    ("123formbuilder", re.compile(r"123formbuilder\.com", re.I)),
    ("paperform", re.compile(r"paperform\.co", re.I)),
]
# Estate-agency website platforms (Agent 6: these have the most CAPTCHAs, and their forms are usually a property
# valuation / viewing widget wired into the agent's CRM rather than a general enquiry form).
AGENT_PLATFORM_RE = re.compile(r"(?i)reapit|homeflow|starberry|expertagent|expert-agent|vebra|alto\.|agentaccount|"
                               r"\brezi\b|rezi\.|propertyfile|jupix|dezrez|street\.co\.uk/|agentos|"
                               r"powered by (?:alto|reapit|homeflow|starberry|vebra|jupix|street)")
PROPERTY_WIDGET_RE = re.compile(r"(?i)bedrooms?|min(?:imum)? price|max(?:imum)? price|price range|property type|"
                                r"department|viewing|valuation|instruct|asking price|sales or lettings|"
                                r"buying|selling|looking to (?:buy|sell|let|rent)")
MESSAGE_FIELD_RE = re.compile(r"message|comment|enquir|inquir|details|how can we help|your question|tell us", re.I)
GENERAL_RE = re.compile(r"enquir|inquir|message|get in touch|contact|question|how can we help|talk to us|"
                        r"speak to us|send us", re.I)
VALUATION_RE = re.compile(r"valuation|value my|market appraisal|what'?s my (?:home|property) worth|instant valu", re.I)
NEWSLETTER_RE = re.compile(r"newsletter|subscribe|mailing list|sign up for|keep up to date|latest news", re.I)
PAGE_PRIORITY = {"contact": 0, "contact2": 1, "home": 2, "about": 3, "contact_link": 1, "sitemap_contact": 1}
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
    scan: str = ""       # the same text with a space between every element: for pattern searches only (agent 12)
    body: str = ""       # text without menus / header / footer / cookie banners: what the AI reads for a fact


@dataclass
class Site:
    domain: str
    pages: list[SitePage] = field(default_factory=list)
    domains: set[str] = field(default_factory=set)       # firm domain + where the home page landed
    strong: str = ""                                       # home title + meta description + h1 (lowercase)
    emails: dict[str, str] = field(default_factory=dict)  # email -> source url
    email_kinds: dict[str, str] = field(default_factory=dict)  # email -> mailto | cloudflare | text (agent 12)
    phones: dict[str, str] = field(default_factory=dict)  # 44xxxxxxxxxx -> source url
    postcodes: dict[str, str] = field(default_factory=dict)
    company_numbers: list[tuple[str, str, str]] = field(default_factory=list)   # (number, quote, url)
    statements: dict[str, tuple[str, str]] = field(default_factory=dict)        # society/cio/charter/charity
    form_url: str | None = None
    form_flags: dict = field(default_factory=dict)
    forms: list[dict] = field(default_factory=list)        # every <form> seen, analysed (see analyse_form)
    js_forms: list[dict] = field(default_factory=list)     # pages whose form only exists in a JS embed / iframe
    page_captcha: dict = field(default_factory=dict)       # url -> CAPTCHA kinds found anywhere on that page
    page_no_solicit: dict = field(default_factory=dict)    # url -> page says no sales/marketing approaches
    platform: str | None = None                            # estate-agency website platform, if any
    portals: dict = field(default_factory=dict)            # repair portal it links to / embeds -> url (agent 5)
    error: str | None = None
    alt_from: tuple | None = None    # NET1: (stored address, why it failed) when another spelling answered
    legal_links: list[str] = field(default_factory=list)  # the home page's privacy / terms / complaints / cookie links
    site_name: str = ""                                    # home page og:site_name, as written (IMP6: junk names)
    # ENH1 (16 Dec): the home page's own names, as written: og:site_name, <title>, first two h1, schema.org
    # Organization 'name' (heads) and schema.org 'legalName' (ld_legal) - for the 'name+domain+postcode' PECR proof
    heads: list[str] = field(default_factory=list)
    ld_legal: list[str] = field(default_factory=list)
    # ENH1 (16 Dec, 2nd step): postcodes only the wider reading finds (lower case / odd spacing, schema.org
    # PostalAddress, map embeds, data-*address attributes) -> url; and the home page's 'find us' / 'contact' /
    # 'about' links in order of preference. Both for the PECR proof only (site.postcodes, used for the area, is as before)
    pc_more: dict[str, str] = field(default_factory=dict)
    # LEAD3 16 Dec: postcodes only inside the page's own inline scripts (sites built in Wix / Squarespace and the like
    # draw the footer address from them) -> url. For the AREA only, and only towards 'in our area' (area.decide):
    # never PECR proof, never a reason to call a firm 'outside'
    pc_script: dict[str, str] = field(default_factory=dict)
    more_links: list[str] = field(default_factory=list)
    more_read: tuple | None = None                         # fetch_more's result, so the page is read once per check

    @property
    def text(self) -> str:
        return "\n".join(p.text for p in self.pages)

    @property
    def scan(self) -> str:
        """Pattern searches (segment words, place names, 'Name Ltd') on this: '<a>Lettings</a><a>RTM</a>' stays two
        words instead of 'LettingsRTM'. Falls back to .text when the fix is off."""
        if not fixflags.ON["sep_text"]:
            return self.text
        return "\n".join(p.scan or p.text for p in self.pages)


def fact_pages(site: Site) -> list[SitePage]:
    """Pages in the order the AI should read them for a fact: about, services, home, the rest (contact pages have
    little to say). Before 15 Dec it read the first three crawled, usually home + two contact pages."""
    if not fixflags.ON["fact_pages"]:
        return list(site.pages)
    order = {"about": 0, "services": 1, "home": 2}
    return sorted(site.pages, key=lambda p: order.get(p.kind, 3))


def safe_join(base: str, href: str | None) -> str | None:
    """urljoin + a parse check; None for a link Python can't read (BUG2 16 Dec, #3412 primeresidentialpm.com: a
    template link 'https://[your-domain]/contact' / 'http://[object Object]' raised ValueError and aborted the whole
    check as 'checker error (ValueError)'). One bad link is skipped, never the firm."""
    try:
        url = urljoin(base, str(href or "").strip())
        p = urlparse(url)
        p.hostname, p.port                         # both raise ValueError on '[x]' hosts / 'host:abc' ports
        return url
    except ValueError:
        return None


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


# ---------------------------------------------------------------- wider postcode reading (ENH1, PECR proof only)
# A real UK postcode shape (outward code letters / incode letters as Royal Mail uses them), any case, the two halves
# with no space, one or two spaces or a non-breaking space between them: 'se1 1aa', 'SE11AA', 'SE1\u00a01AA'.
_PC_OUT = (r"(?:[A-PR-UWYZ][0-9][0-9]?|[A-PR-UWYZ][A-HK-Y][0-9][0-9]?|[A-PR-UWYZ][0-9][A-HJKPSTUW]|"
           r"[A-PR-UWYZ][A-HK-Y][0-9][ABEHMNPRVWXY])")
_PC_IN = r"[0-9][ABD-HJLNP-UW-Z]{2}"
LOOSE_PC_RE = re.compile(r"(?<![A-Za-z0-9])(" + _PC_OUT + r")[\s\u00a0]{0,3}(" + _PC_IN + r")(?![A-Za-z0-9])", re.I)
MAP_RE = re.compile(r"(?i)google\.[a-z.]+/maps|maps\.google\.|maps\.app\.goo\.gl|maps\.apple\.com|bing\.com/maps|"
                    r"openstreetmap\.org")
_ADDR_ATTR = re.compile(r"(?i)^data-.*(?:address|postcode|postal|location)")
# one more page for the PECR proof: 'find us' / 'visit us' / offices / branches first, then contact, then about
MORE_FIND_RE = re.compile(r"(?i)find[\s_-]?us|visit[\s_-]?us|where[\s_-]?(?:we[\s_-]?are|to[\s_-]?find)|how[\s_-]?to[\s_-]?find|"
                          r"our[\s_-]?offices?|\boffices?\b|\blocations?\b|\bbranch(?:es)?\b|directions|\bmaps?\b")
MORE_CONTACT_RE = re.compile(r"(?i)contact|get[\s_-]?in[\s_-]?touch|enquir|talk[\s_-]?to[\s_-]?us|speak[\s_-]?to[\s_-]?us")
MORE_ABOUT_RE = re.compile(r"(?i)about|who[\s_-]?we[\s_-]?are|our[\s_-]?(?:story|company|team|people|history)|meet[\s_-]")


def loose_postcodes(text: str | None) -> list[str]:
    """'se1 1aa', 'SE11AA', 'Se1  1Aa' -> ['SE1 1AA'] (shape-checked, so 'b2 3rd' style noise is rare)."""
    return list(dict.fromkeys(f"{m.group(1).upper()} {m.group(2).upper()}" for m in LOOSE_PC_RE.finditer(text or "")))


def more_postcodes(soup, scan: str) -> list[str]:
    """Postcodes the usual (upper case) reading misses on a page: lower case / odd spacing in the text (header and
    footer included), schema.org PostalAddress postalCode in JSON-LD, a Google / Apple / Bing / OpenStreetMap map
    embed or link that carries the address, data-*address / data-*postcode attributes. Call before scripts and
    iframes are removed from the soup."""
    import json as _json
    out = loose_postcodes(scan)
    for s in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)})[:8]:
        try:
            stack = [_json.loads(s.string or s.get_text() or "")]
        except ValueError:
            continue
        seen = 0
        while stack and seen < 400:
            d = stack.pop()
            seen += 1
            if isinstance(d, list):
                stack.extend(d[:80])
            elif isinstance(d, dict):
                for k, v in d.items():
                    if isinstance(v, str) and k.lower() in ("postalcode", "postcode", "streetaddress"):
                        out += loose_postcodes(v)
                    elif isinstance(v, (dict, list)):
                        stack.append(v)
    for el in soup.find_all(["iframe", "a"])[:400]:
        u = str(el.get("src") or el.get("data-src") or el.get("href") or "")
        if MAP_RE.search(u):
            out += loose_postcodes(unquote_plus(u))
    for el in soup.find_all(attrs=lambda a: bool(a))[:3000]:
        for k, v in (el.attrs or {}).items():
            if _ADDR_ATTR.match(k) and isinstance(v, str):
                out += loose_postcodes(unquote_plus(v))
    return list(dict.fromkeys(out))


# strict in scripts: capitals, one space (or a non-breaking one, raw or JSON-escaped) between the halves, a real
# outward / inward shape, nothing alphanumeric either side - so minified code rarely looks like a postcode
SCRIPT_PC_RE = re.compile(r"(?<![A-Za-z0-9])(" + _PC_OUT + r")(?: |\u00a0|\\u00a0|&nbsp;)(" + _PC_IN
                          + r")(?![A-Za-z0-9])")
SCRIPT_MAX_CHARS = 400_000


def script_postcodes(soup) -> list[str]:
    """Postcodes in the page's own inline scripts (not JSON-LD, read by more_postcodes; not scripts loaded from
    elsewhere). Call before scripts are removed from the soup."""
    out: list[str] = []
    budget = SCRIPT_MAX_CHARS
    for sc in soup.find_all("script")[:80]:
        if sc.get("src") or re.search(r"ld\+json", str(sc.get("type") or ""), re.I):
            continue
        txt = (sc.string or sc.get_text() or "")[:budget]
        budget -= len(txt)
        out += [f"{m.group(1)} {m.group(2)}" for m in SCRIPT_PC_RE.finditer(txt)]
        if budget <= 0:
            break
    return list(dict.fromkeys(out))


def more_links(html: str, base: str, domains: set[str]) -> list[str]:
    """The home page's same-site 'find us' / 'visit us' / offices links, then contact, then about links: where one
    more page may show the firm's address (PECR proof)."""
    ranked: dict[str, int] = {}
    for a in BeautifulSoup(html or "", "lxml").find_all("a", href=True):
        url = safe_join(base, a["href"])
        if url is None:
            continue
        url = url.split("#")[0]
        p = urlparse(url)
        if p.scheme not in ("http", "https") or not _same_site(url, domains) or p.path.lower().endswith(SKIP_EXT) \
                or p.path in ("", "/"):
            continue
        label = unquote(p.path) + " " + a.get_text(" ")
        if any(rx.search(label) for _k, rx in LEGAL_KINDS):
            continue
        rank = 0 if MORE_FIND_RE.search(label) else 1 if MORE_CONTACT_RE.search(label) else \
            2 if MORE_ABOUT_RE.search(label) else None
        if rank is not None and (url not in ranked or rank < ranked[url]):
            ranked[url] = rank
    return sorted(ranked, key=lambda u: (ranked[u], len(u)))[:12]


def fetch_more(fetcher, site: Site) -> tuple[SitePage | None, list[str], str | None]:
    """ONE more page of the firm's own site for the PECR proof / area check (a 'find us' / contact / about link from the home page
    that wasn't read), through the same polite fetcher (robots.txt, per-host delay, cache). Only a GET: no form is
    touched. -> (page or None, postcodes on it, url tried or None). Adds nothing to the Site's pages; the result is
    kept on site.more_read so the area check and the PECR proof read the same page once."""
    if site.more_read is not None:
        return site.more_read
    site.more_read = res = _fetch_more(fetcher, site)
    return res


def _fetch_more(fetcher, site: Site) -> tuple[SitePage | None, list[str], str | None]:
    done = {p.url.rstrip("/") for p in site.pages}
    url = next((u for u in site.more_links if u.rstrip("/") not in done), None)
    if url is None or not site.pages:
        return None, [], None
    page = fetcher.get(url)
    if not page.ok or not _same_site(page.final_url, site.domains) or page.final_url.rstrip("/") in done:
        return None, [], url
    soup = BeautifulSoup(page.text, "lxml")
    try:
        pcs = more_postcodes(soup, "")
    except Exception:           # noqa: BLE001
        pcs = []
    text, blocks = _visible(soup)
    scan = " ".join(soup.get_text(" ").split())
    pcs = list(dict.fromkeys(loose_postcodes(scan) + pcs))
    return SitePage(url=page.final_url, kind="more", text=text, blocks=blocks, scan=scan, body=""), pcs, url


LD_ORG_TYPES = {"organization", "corporation", "localbusiness", "realestateagent", "professionalservice",
                "homeandconstructionbusiness", "generalcontractor", "legalservice", "insuranceagency"}


def ld_org_names(soup) -> tuple[list[str], list[str]]:
    """schema.org JSON-LD on the page: Organization-type 'name's and 'legalName's -> (names, legal names)."""
    import json as _json
    names: list[str] = []
    legal: list[str] = []
    for s in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)})[:8]:
        try:
            stack = [_json.loads(s.string or s.get_text() or "")]
        except ValueError:
            continue
        seen = 0
        while stack and seen < 300:
            d = stack.pop()
            seen += 1
            if isinstance(d, list):
                stack.extend(d[:60])
                continue
            if not isinstance(d, dict):
                continue
            t = d.get("@type")
            if any(isinstance(x, str) and x.lower() in LD_ORG_TYPES for x in (t if isinstance(t, list) else [t])):
                if isinstance(d.get("name"), str) and d["name"].strip():
                    names.append(" ".join(d["name"].split())[:150])
                if isinstance(d.get("legalName"), str) and d["legalName"].strip():
                    legal.append(" ".join(d["legalName"].split())[:150])
            stack.extend(v for v in d.values() if isinstance(v, (dict, list)))
    return list(dict.fromkeys(names))[:5], list(dict.fromkeys(legal))[:5]


def _parse(site: Site, url: str, html: str, kind: str) -> SitePage:
    soup = BeautifulSoup(html, "lxml")
    if kind == "home":
        bits = [soup.title.get_text(" ") if soup.title else ""]
        for m in soup.find_all("meta", attrs={"name": "description"}) + soup.find_all("meta", property="og:site_name"):
            bits.append(m.get("content") or "")
        bits += [h.get_text(" ") for h in soup.find_all("h1")[:2]]
        site.strong = " ".join(" ".join(bits).split()).lower()
        og = soup.find("meta", property="og:site_name") or soup.find("meta", attrs={"name": "application-name"})
        site.site_name = " ".join(str((og.get("content") if og else "") or "").split())[:120]
        try:                        # ENH1: the site's own names, as written (checker/namepostcode.py)
            heads = [m.get("content") or "" for m in soup.find_all("meta", property="og:site_name")]
            heads += [soup.title.get_text(" ") if soup.title else ""] + [h.get_text(" ") for h in soup.find_all("h1")[:2]]
            ld_names, site.ld_legal = ld_org_names(soup)
            site.heads = [h for h in dict.fromkeys(" ".join(x.split())[:150] for x in heads + ld_names) if h]
        except Exception:           # noqa: BLE001 - names are extra, never stop the crawl
            pass
    # repair-reporting portals the firm links to or embeds (Fixflo, Dwellant: leadbot/portal_hosts.py): a strong-lead
    # signal (agent 5, Ray 16 Dec 00:15). Only recorded here; the portal itself is never used for our message.
    from leadbot.portal_hosts import portal_of                              # no dependencies: no import cycle
    for el, attr in ((e, a) for a, tags in (("href", ("a",)), ("src", ("iframe", "script")), ("action", ("form",)))
                     for e in soup.find_all(list(tags), attrs={a: True})):
        link = safe_join(url, el.get(attr)) or ""
        name = portal_of(link) if link.startswith(("http://", "https://")) else None
        if name and name not in site.portals:
            site.portals[name] = link.split("#")[0][:300]
    # emails: mailto, Cloudflare, plain text
    for f in soup.find_all("form", action=True):    # a 'form' that only opens an email program names its address
        act = (f.get("action") or "").strip()      # in action="mailto:..." - published on their own page like a link
        if act.lower().startswith("mailto:"):
            for addr in unquote(act[7:].split("?")[0]).split(","):
                _add_email(site, addr, url, "mailto")
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.lower().startswith("mailto:"):
            for addr in unquote(href[7:].split("?")[0]).split(","):
                _add_email(site, addr, url, "mailto")
        elif "email-protection#" in href:
            _add_email(site, cf_decode(href.split("#", 1)[1]), url, "cloudflare")
        elif href.lower().startswith("tel:"):
            p = norm_phone(unquote(href[4:]))
            if p:
                site.phones.setdefault(p, url)
    for el in soup.select("[data-cfemail]"):
        dec = cf_decode(el["data-cfemail"])
        el.replace_with(dec)
        _add_email(site, dec, url, "cloudflare")
    # forms: every <form> on the page, plus JS-only form embeds; the best one is chosen after the crawl.
    # CAPTCHA per form (agent 5, 15 Dec): only a CAPTCHA that protects THAT form counts - one in the footer's
    # newsletter box, a cookie banner's service list or switched-off plugin settings don't (leadbot/forms/captcha.py)
    from leadbot.forms.captcha import analyse_page, decide, note_fields     # lazy: no import cycle
    cap_page = analyse_page(soup, site.domains | {norm_domain(url) or ""}, url)
    whole = decide(cap_page, None)
    caps = whole["families"]                        # page-wide: for JS-only embeds the HTML can't show
    plat = AGENT_PLATFORM_RE.search(html or "")
    if plat and not site.platform:
        site.platform = plat.group(0).lower().rstrip("./")
    title = soup.title.get_text(" ") if soup.title else ""
    general_caps = None
    for i, form in enumerate(soup.find_all("form")):
        cap = decide(cap_page, form)
        f = {**analyse_form(form, url, title), "page_kind": kind, "index": i,
             "captcha_kinds": cap["families"], **note_fields(cap)}
        try:                        # agent 10 (Ray 16 Dec 02:11): what the page tells us before we send
            from leadbot.forms.signals import form_signals
            f["signals"] = form_signals(soup, form, url, html=html)
        except Exception:           # noqa: BLE001 - signals are extra, never stop the crawl
            pass
        if f["kind"] == "general" and general_caps is None:
            general_caps = cap["families"]
        if plat:
            own = " ".join((str(form.get("action") or ""), str(form.get("id") or ""), " ".join(form.get("class") or []),
                            " ".join(str(el.get("name") or "") for el in form.find_all(["input", "select"]))))
            f["platform_widget"] = bool(AGENT_PLATFORM_RE.search(own) or f["kind"] == "valuation"
                                        or PROPERTY_WIDGET_RE.search(form.get_text(" ") + " " + own))
        site.forms.append(f)
    # what protects this page's (first) general enquiry form; no such form -> the page-wide view (conservative)
    site.page_captcha[url] = caps if general_caps is None else general_caps
    vendors = [name for name, rx in JS_FORM_RE if rx.search(html)]
    if vendors:
        site.js_forms.append({"url": url, "vendors": vendors, "page_kind": kind, "captcha_kinds": caps,
                              **note_fields(whole)})
    try:                            # ENH1: JSON-LD / map embeds / data attributes, before scripts and iframes go
        for pc in more_postcodes(soup, ""):
            site.pc_more.setdefault(pc, url)
    except Exception:               # noqa: BLE001 - extra, never stops the crawl
        pass
    try:                            # LEAD3: inline-script postcodes (area only, towards 'in area' only)
        for pc in script_postcodes(soup):
            site.pc_script.setdefault(pc, url)
    except Exception:               # noqa: BLE001 - extra, never stops the crawl
        pass
    text, blocks = _visible(soup)
    site.page_no_solicit[url] = bool(NO_SOLICIT_RE.search(text))
    # pattern searches run on a copy joined WITH a space between elements: '<span>020 8123 2300</span><span>
    # enquiries@x.co.uk</span>' can't become '2300enquiries@x.co.uk' (bounces, 15 Dec), and 'No. 08123456</span>
    # <span>VAT' / 'SE1 7PB</span><span>Tel' still end on a word boundary (missed company numbers / postcodes)
    scan = " ".join(soup.get_text(" ").split())
    deob = re.sub(r"\s*[\[(]\s*at\s*[\])]\s*", "@", _unescape_text(scan), flags=re.I)
    deob = re.sub(r"\s*[\[(]\s*dot\s*[\])]\s*", ".", deob, flags=re.I)
    for e in text_emails(deob):
        if not split_word(html, e):           # '<span>S</span>troudgreen@': the rest of a word, not an address
            _add_email(site, e, url, "text")
    hay = scan if fixflags.ON["sep_text"] else text
    for m in PHONE_RE.finditer(hay):
        p = norm_phone(m.group(0))
        if p:
            site.phones.setdefault(p, url)
    for m in POSTCODE_RE.finditer(hay):
        site.postcodes.setdefault(f"{m.group(1)} {m.group(2)}", url)
    for pc in loose_postcodes(scan):            # ENH1: lower case / odd spacing (visible text, header and footer)
        site.pc_more.setdefault(pc, url)
    for no, quote in company_numbers(hay):
        if no not in [c[0] for c in site.company_numbers]:
            site.company_numbers.append((no, quote, url))
    for key, rx in (("society", SOCIETY_RE), ("cio", CIO_RE), ("charter", CHARTER_RE), ("charity", CHARITY_RE)):
        m = rx.search(hay)
        if m and key not in site.statements:
            site.statements[key] = (_sentence_around(hay, m.start(), m.end()), url)
    # last (it changes the soup): the page without menus, header, footer and cookie banners, joined like .text
    for t in soup.find_all(["nav", "header", "footer", "aside", "form"]):
        t.decompose()
    for t in soup.find_all(attrs={"class": re.compile(r"cookie|consent|gdpr|menu|navbar|breadcrumb", re.I)}):
        t.decompose()
    for t in soup.find_all(attrs={"id": re.compile(r"cookie|consent|gdpr|menu|navbar", re.I)}):
        t.decompose()
    body = " ".join(soup.get_text("").split())
    return SitePage(url=url, kind=kind, text=text, blocks=blocks, scan=scan, body=body)


def company_numbers(text: str) -> list[tuple[str, str]]:
    """Company numbers written on a page -> [(normalised number, the sentence around it)]. A number right after
    a VAT / charity / FCA / ICO / membership / licence label is not a company number."""
    out: list[tuple[str, str]] = []
    pats = (CO_NO_RE, CO_NO_RE2) if fixflags.ON["co_no"] else (CO_NO_RE,)
    for rx in pats:
        for m in rx.finditer(text):
            if fixflags.ON["co_no"]:
                # only what is written just before the number counts: 'Propertymark member. Registered in England
                # No. 1234567' is a company number; 'VAT Registration No. 123456789' / 'Charity No ...' are not
                before = text[max(0, m.start() - 30):m.start()]
                cut = list(_CO_NO_CUT.finditer(before))
                window = (before[cut[-1].end():] if cut else before) + m.group(0)
            else:
                window = text[max(0, m.start() - 40):m.end()]
            if NOT_CO_NO.search(window):
                continue
            no = norm_company_no(m.group(1))
            if no not in [o[0] for o in out]:
                out.append((no, _sentence_around(text, m.start(), m.end())))
    return out


_TEXTY_ATTRS = {"href", "src", "action", "content", "alt", "title", "value", "placeholder", "aria-label", "srcset",
                "data-src", "data-href"}


def captcha_signals(html_or_soup, own_domains: set[str] | None = None) -> str:
    """Only what can load or draw a CAPTCHA: script / iframe / preload sources, inline scripts, noscript blocks and
    element markup (classes, ids, names, data-* keys). Never visible text or links, and never the firm's own domain
    (nocaptcha-lettings.co.uk is not a CAPTCHA)."""
    soup = html_or_soup if isinstance(html_or_soup, BeautifulSoup) else BeautifulSoup(html_or_soup or "", "lxml")
    own = {d.lower().removeprefix("www.") for d in (own_domains or set()) if d}
    labels = {d.split(".")[0] for d in own if d}
    bits: list[str] = []

    def src_part(url: str) -> str:
        p = urlparse(url if "//" in url else "https://x.invalid" + (url if url.startswith("/") else "/" + url))
        host = (p.hostname or "").removeprefix("www.")
        if host == "x.invalid" or host in own or any(host.endswith("." + d) for d in own):
            return f"{p.path} {p.query}"          # our own site: the path only (e.g. CF7's /recaptcha/ module)
        return f"{host}{p.path} {p.query}"
    for tag in soup.find_all(["script", "iframe", "link", "img", "embed", "object"]):
        if tag.name == "link" and not set(tag.get("rel") or []) & {"preload", "modulepreload", "prefetch", "dns-prefetch",
                                                                   "preconnect"}:
            continue
        for attr in ("src", "data-src", "href", "data"):
            if tag.get(attr):
                bits.append(src_part(str(tag.get(attr))))
        if tag.name == "script" and not tag.get("src") and tag.string:
            bits.append(tag.string)
    for ns in soup.find_all("noscript"):
        bits.append(ns.decode_contents() if hasattr(ns, "decode_contents") else ns.get_text(" "))
    for tag in soup.find_all(True):
        if tag.name in ("a", "meta", "title"):
            continue
        for k, v in tag.attrs.items():
            if k in _TEXTY_ATTRS:
                continue
            v = " ".join(v) if isinstance(v, list) else str(v)
            bits.append(f"{k}={v}" if not k.startswith("data-") else f"{k} {v}")
    text = "\n".join(bits)
    for d in sorted(own | labels, key=len, reverse=True):
        text = re.sub(re.escape(d), " ", text, flags=re.I)
    return text


def page_captcha_kinds(html, own_domains: set[str] | None = None) -> list[str]:
    """CAPTCHA kinds the page loads or draws (scripts, iframes, widget markup, inline config). Conservative on
    purpose, but only from those signals (see captcha_signals)."""
    h = CAPTCHA_OFF_RE.sub(" ", captcha_signals(html, own_domains))
    found = []
    for name, rx in CAPTCHA_KINDS:
        if rx.search(h):
            found.append(name)
            h = rx.sub(" ", h)          # 'captcha' (generic) only counts if a named kind didn't explain it
    return found


def form_captcha_kinds(form) -> list[str]:
    """A question the visitor must answer inside the form (maths / 'are you human')."""
    txt = " ".join(form.get_text(" ").split())
    attrs = " ".join(str(el.get(a) or "") for el in form.find_all(["input", "label", "img"])
                     for a in ("placeholder", "aria-label", "alt", "title"))
    return ["question"] if QUIZ_RE.search(txt + " " + attrs) else []


def analyse_form(form, url: str, title: str = "") -> dict:
    """-> {'url', 'kind': general|repair|careers|newsletter|valuation|login|search|other, 'message_field'}."""
    inputs = form.find_all("input")
    types = [(i.get("type") or "text").lower() for i in inputs]
    names = " ".join(" ".join(str(el.get(a) or "") for a in ("name", "id", "placeholder", "aria-label", "value"))
                     for el in form.find_all(["input", "textarea", "select", "button", "label"]))
    heading_el = form.find_previous(["h1", "h2", "h3", "h4"])
    heading = heading_el.get_text(" ") if heading_el else ""
    own = " ".join((form.get_text(" "), names, " ".join(form.get("class") or []), str(form.get("id") or ""),
                    str(form.get("action") or "")))
    ctx_text = " ".join((own, heading, urlparse(url).path.replace("-", " ").replace("/", " "), title))
    message = form.find("textarea") is not None or any(
        MESSAGE_FIELD_RE.search(" ".join(str(i.get(a) or "") for a in ("name", "id", "placeholder", "aria-label")))
        for i in inputs if (i.get("type") or "text").lower() in ("text", ""))
    from leadbot.portal_hosts import portal_of
    if "password" in types:
        kind = "login"
    elif portal_of(safe_join(url, form.get("action")) or ""):
        kind = "repair"                 # posts into a tenants' repair portal (Fixflo / Dwellant): never ours to use
    elif CAREERS_RE.search(ctx_text) or any(t == "file" for t in types) and re.search(r"\bcv\b|resume|career", ctx_text, re.I):
        kind = "careers"
    elif REPAIR_FORM_RE.search(ctx_text):
        kind = "repair"
    elif not message and (NEWSLETTER_RE.search(own) or (types.count("email") == 1 and len(inputs) <= 3
                                                         and re.search(r"sign ?up|subscribe", own, re.I))):
        kind = "newsletter"
    elif not message and (form.get("role") == "search" or "search" in types
                          or re.search(r"search", str(form.get("action") or "") + " " + str(form.get("id") or ""), re.I)):
        kind = "search"
    elif VALUATION_RE.search(heading + " " + own + " " + urlparse(url).path) and not GENERAL_RE.search(heading + " " + title):
        kind = "valuation"
    elif message:
        kind = "general"
    else:
        kind = "other"                  # e.g. a call-back form with no message box: nowhere to put our message
    return {"url": url, "kind": kind, "message_field": message}


# REVIEW1 S1 (16 Dec): the pages whose 'no sales approaches' notice speaks for the whole firm - never legal / privacy /
# terms pages, which say 'we never send unsolicited email' for other reasons
NOTICE_KINDS = ("home", "contact", "contact2", "contact_link", "sitemap_contact", "about")


def site_no_solicit(site: Site) -> str | None:
    """The first home / contact / about page that says no sales or marketing approaches (its URL), else None."""
    for p in site.pages:
        if p.kind in NOTICE_KINDS and site.page_no_solicit.get(p.url):
            return p.url
    return None


def choose_form(site: Site) -> tuple[str | None, dict]:
    """Best form for us: a general enquiry form with no CAPTCHA on its page, contact pages first. Then a JS-only
    embed (the browser decides). Then a general form that has a CAPTCHA (recorded, not usable). -> (url, flags)
    REVIEW1 S1: a 'no sales approaches' notice on the home / contact / about page makes EVERY form on the site
    unusable (never another page's form instead)."""
    nos = site_no_solicit(site)

    def flags(f: dict, **extra) -> dict:
        caps = f.get("captcha_kinds") or []
        cap_info = {k: f[k] for k in CAPTCHA_NOTE_KEYS if k in f and (caps or k == "captcha_elsewhere")}
        return {"has_form": True, "form_kind": f.get("kind", "general"), "captcha": bool(caps), "captcha_kind": caps,
                **cap_info, **({"signals": f["signals"]} if f.get("signals") else {}),
                "unknown_js": False, "resident_repair_form": f.get("kind") == "repair",
                "careers": f.get("kind") == "careers",
                "no_solicitation": bool(site.page_no_solicit.get(f["url"])) or bool(nos),
                **({"no_solicitation_site": nos} if nos else {}),
                "platform": site.platform, "platform_widget": bool(f.get("platform_widget")), **extra}
    # a tenant-only / room / viewing form is used only when the site has no other general form (agent 10)
    general = sorted((f for f in site.forms if f["kind"] == "general"),
                     key=lambda f: (bool((f.get("signals") or {}).get("tenant_only")),
                                    PAGE_PRIORITY.get(f["page_kind"], 4), f["index"]))
    usable = [f for f in general if not f["captcha_kinds"] and not site.page_no_solicit.get(f["url"]) and not nos]
    if usable:
        return usable[0]["url"], flags(usable[0])
    js = sorted(site.js_forms, key=lambda j: (bool(j["captcha_kinds"]), PAGE_PRIORITY.get(j["page_kind"], 4)))
    if js and not js[0]["captcha_kinds"] and not site.page_no_solicit.get(js[0]["url"]) and not nos:
        j = js[0]
        return j["url"], {"has_form": True, "form_kind": "unknown", "captcha": False, "captcha_kind": [],
                          "unknown_js": True, "js_vendors": j["vendors"], "resident_repair_form": False,
                          "careers": False, "no_solicitation": False}
    if general:
        return general[0]["url"], flags(general[0])
    if js:
        j = js[0]
        return j["url"], {"has_form": True, "form_kind": "unknown", "captcha": bool(j["captcha_kinds"]),
                          "captcha_kind": j["captcha_kinds"], "unknown_js": True, "js_vendors": j["vendors"],
                          **{k: j[k] for k in CAPTCHA_NOTE_KEYS if k in j and j["captcha_kinds"]},
                          "resident_repair_form": False, "careers": False,
                          "no_solicitation": bool(site.page_no_solicit.get(j["url"])) or bool(nos),
                          **({"no_solicitation_site": nos} if nos else {})}
    other = sorted((f for f in site.forms if f["kind"] in ("repair", "careers", "valuation")),
                   key=lambda f: PAGE_PRIORITY.get(f["page_kind"], 4))
    if other:                       # recorded so the reason is clear; never usable
        return other[0]["url"], flags(other[0])
    return None, {}


def has_usable_form(site: Site) -> bool:
    url, fl = choose_form(site)
    return bool(url) and fl.get("form_kind") == "general" and not fl.get("captcha") and not fl.get("no_solicitation")


_KNOWN_END = ("co.uk", "org.uk", "ltd.uk", "plc.uk", "me.uk", "com", "org", "net", "london", "uk", "info", "co")
_GLUE_TAIL = re.compile(r"^(?P<keep>.*?\.(?:co\.uk|org\.uk|ltd\.uk|plc\.uk|me\.uk|com|org|net|london|uk|info))"
                        r"(?P<glue>[A-Z][A-Za-z]*|tel|t|phone|fax|mob|mobile|call|web|www|office|address)$")


def _unescape_text(text: str) -> str:
    """Entities left in page text after one HTML decoding ('&#115;troudgreen@': a page that escaped them twice) and
    literal script escapes ('\\n', '\\/') - so an address reads whole, or not at all."""
    t = _html.unescape(text or "") if "&" in (text or "") else (text or "")
    return re.sub(r"\\[nrt]", " ", t.replace("\\/", "/")) if "\\" in t else t


_INLINE = r"(?:span|b|strong|em|i|u|font|small|big|sup|sub|a|abbr|mark|s|strike|code|label|cite|q|tt|var|ins|del)"


def split_word(raw_html: str | None, email: str) -> bool:
    """The page text puts a space between elements, so a word whose first letter sits in its own inline element
    ('<span class=dropcap>S</span>troudgreen@...') reads as 'S troudgreen@'. True when, in the page source, a letter
    runs straight into the address's first part across inline tags only (no space): the address is not whole."""
    local = (email or "").split("@")[0]
    if not raw_html or not local:
        return False
    tags = rf"(?:</?{_INLINE}\b[^>]*>)"
    return bool(re.search(rf"[A-Za-z]{tags}+{re.escape(local)}{tags}*@", raw_html, re.I))


def page_emails(html_text: str) -> set[str]:
    """Every address the crawl reads from one page (mailto / form mailto, Cloudflare, page text), lower case - the
    same rules as the crawl, for re-checking a stored address against the cached page (checker.email_cleanup)."""
    soup = BeautifulSoup(html_text or "", "lxml")
    site = Site(domain="")
    for f in soup.find_all("form", action=True):
        act = (f.get("action") or "").strip()
        if act.lower().startswith("mailto:"):
            for addr in unquote(act[7:].split("?")[0]).split(","):
                _add_email(site, addr, "", "mailto")
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.lower().startswith("mailto:"):
            for addr in unquote(href[7:].split("?")[0]).split(","):
                _add_email(site, addr, "", "mailto")
        elif "email-protection#" in href:
            _add_email(site, cf_decode(href.split("#", 1)[1]), "", "cloudflare")
    for el in soup.select("[data-cfemail]"):
        dec = cf_decode(el["data-cfemail"])
        el.replace_with(dec)
        _add_email(site, dec, "", "cloudflare")
    scan = " ".join(soup.get_text(" ").split())
    deob = re.sub(r"\s*[\[(]\s*at\s*[\])]\s*", "@", _unescape_text(scan), flags=re.I)
    deob = re.sub(r"\s*[\[(]\s*dot\s*[\])]\s*", ".", deob, flags=re.I)
    for e in text_emails(deob):
        if not split_word(html_text, e):
            _add_email(site, e, "", "text")
    return set(site.emails)


def text_emails(text: str) -> list[str]:
    """Addresses written in page text. Repairs the two ways page text glues words onto an address:
    a phone number in front ('...2300enquiries@x.co.uk' -> 'enquiries@x.co.uk', only for common role addresses)
    and a label behind ('info@x.co.ukTel' -> 'info@x.co.uk'). Anything still odd is left to rules.email_problem."""
    out: list[str] = []
    for m in EMAIL_TEXT_RE.finditer(text):
        if _ENTITY_BEFORE.search(text[max(0, m.start() - 12):m.start()]):
            continue                          # '&#115;troudgreen@': the first letter is in the entity - not whole
        e = m.group(1).strip(".")
        local, _, dom = e.partition("@")
        g = _GLUE_TAIL.match(dom)
        if g and dom.rsplit(".", 1)[-1].lower() not in rules.KNOWN_TLDS:
            dom = g.group("keep")
        lead = re.match(r"^(\d[\d\s().-]*?)(?=[A-Za-z])", local)
        if lead:
            before = text[max(0, m.start() - 16):m.start()]
            rest = local[lead.end():]
            # digits glued on the front: keep only when what's left is a common role address (info, enquiries ...)
            if rest.lower() in rules.GENERIC_LOCAL and (len(re.sub(r"\D", "", lead.group(1))) >= 3
                                                       or re.search(r"\d[\s-]*$", before)):
                local = rest
            elif len(re.sub(r"\D", "", lead.group(1))) >= 3:
                continue                      # '0207123enquiries2@' or a name with a number glued on: drop it
        out.append(f"{local}@{dom}")
    return out


def _add_email(site: Site, email: str, url: str, kind: str = "text") -> None:
    e = _html.unescape(email or "").strip().strip(".,;:!?()<>[]'\"").lower()   # 'mailto:&#115;troudgreen@' whole
    if not (EMAIL_RE.fullmatch(e) and not e.endswith(SKIP_EXT) and len(e) <= 80):
        return
    published = kind in ("mailto", "cloudflare")
    if rules.email_problem(e, in_mailto=published):
        return
    if published:
        # a deliberate address beats a text match that is the same address with something glued in front
        for other in [x for x, k in site.email_kinds.items() if k == "text" and x != e and x.endswith(e)]:
            site.emails.pop(other, None)
            site.email_kinds.pop(other, None)
    elif any(x != e and e.endswith(x) and k != "text" for x, k in site.email_kinds.items()):
        return
    site.emails.setdefault(e, url)
    if site.email_kinds.get(e) != "mailto":
        site.email_kinds[e] = kind if kind != "text" or e not in site.email_kinds else site.email_kinds[e]


def _links(html: str, base: str, domains: set[str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {"contact": [], "contact2": [], "about": [], "services": []}
    soup = BeautifulSoup(html, "lxml")
    for a in soup.find_all("a", href=True):
        url = safe_join(base, a["href"])
        if url is None:
            continue
        url = url.split("#")[0]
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


def legal_links(html: str, base: str, domains: set[str]) -> list[str]:
    """Same-site links to the firm's privacy / terms / complaints / legal / cookie pages, best first (no PDFs)."""
    found: dict[str, int] = {}
    for a in BeautifulSoup(html or "", "lxml").find_all("a", href=True):
        url = safe_join(base, a["href"])
        if url is None:
            continue
        url = url.split("#")[0]
        p = urlparse(url)
        if p.scheme not in ("http", "https") or not _same_site(url, domains) or p.path.lower().endswith(SKIP_EXT) \
                or p.path in ("", "/"):
            continue
        label = unquote(p.path) + " " + a.get_text(" ")
        rank = next((i for i, (_k, rx) in enumerate(LEGAL_KINDS) if rx.search(label)), None)
        if rank is not None and (url not in found or rank < found[url]):
            found[url] = rank
    return sorted(found, key=lambda u: (found[u], len(u)))


def _legal_page(url: str, html: str) -> SitePage:
    """A legal page as text only. Unlike _parse it adds nothing to the Site (no emails, phones, forms, numbers):
    the corporate check reads it on its own (checker/legal.py)."""
    soup = BeautifulSoup(html, "lxml")
    text, blocks = _visible(soup)
    scan = " ".join(soup.get_text(" ").split())
    return SitePage(url=url, kind="legal", text=text, blocks=blocks, scan=scan, body="")


def fetch_legal(fetcher, site: Site, most: int = LEGAL_MAX_FETCHES) -> tuple[list[SitePage], list[str]]:
    """Up to `most` (never more than 3) fetches of the firm's legal pages through the same polite fetcher as the
    crawl (robots.txt, per-host delay, cache): the linked pages first, then the usual addresses. A page that blocks
    us ends it (the site said no). -> (pages read, urls tried)."""
    most = max(0, min(int(most), LEGAL_MAX_FETCHES))
    if not site.pages or most == 0:
        return [], []
    home = next((p for p in site.pages if p.kind == "home"), site.pages[0])
    base = f"{urlparse(home.url).scheme}://{urlparse(home.url).netloc}"
    done = {p.url.rstrip("/") for p in site.pages}
    want = [u for u in site.legal_links if u.rstrip("/") not in done]
    if len(want) < most:
        want += [base + path for path in LEGAL_FALLBACK if (base + path).rstrip("/") not in done]
    pages: list[SitePage] = []
    tried: list[str] = []
    for url in dict.fromkeys(want):
        if len(tried) >= most:
            break
        tried.append(url)
        page = fetcher.get(url)
        if page.blocked:
            break
        if page.ok and _same_site(page.final_url, site.domains) and page.final_url.rstrip("/") not in done:
            done.add(page.final_url.rstrip("/"))
            pages.append(_legal_page(page.final_url, page.text))
    return pages, tried


CONTACT_KINDS = ("contact", "contact2", "contact_link", "sitemap_contact")
SITEMAP_MAX_FETCHES = 2
LOC_RE = re.compile(r"<loc>\s*(?:<!\[CDATA\[)?\s*([^<\s\]]+)", re.I)
# a sitemap's contact-type address that is for someone else (residents' repairs, jobs, valuations, viewings)
SITEMAP_WRONG = re.compile(r"report|repair|maintenance|tenant|resident|career|vacanc|\bjobs?\b|recruit|valuation|"
                           r"viewing|book|appointment|pay", re.I)


def sitemap_contacts(fetcher, site: Site, most: int = SITEMAP_MAX_FETCHES) -> list[str]:
    """FIND1 16 Dec: no contact page was found by link words or the usual addresses (live: ~45% of the sites where no
    form was found had only their home page read). The site's own /sitemap.xml lists its pages: contact-type
    addresses in it, shortest first (at most 2). Same polite fetcher (robots.txt, per-host delay, honest user agent,
    cache); at most `most` reads (a sitemap index -> its pages sitemap); a refusal ends it."""
    if not site.pages:
        return []
    home = next((p for p in site.pages if p.kind == "home"), site.pages[0])
    base = f"{urlparse(home.url).scheme}://{urlparse(home.url).netloc}"
    want, found, reads = [base + "/sitemap.xml"], [], 0
    while want and reads < max(0, min(int(most), SITEMAP_MAX_FETCHES)):
        page = fetcher.get(want.pop(0))
        reads += 1
        if page.blocked:
            break
        if not page.ok:
            continue
        locs = [unquote(x.replace("&amp;", "&")) for x in LOC_RE.findall(page.text or "")[:5000]]
        if "<sitemapindex" in (page.text or "")[:3000].lower():
            kids = [u for u in locs if _same_site(u, site.domains)]
            # the pages sitemap first (WordPress page-sitemap.xml / wp-sitemap-posts-page-1.xml, Wix pages-sitemap.xml)
            want = sorted(kids, key=lambda u: (not re.search(r"page", urlparse(u).path, re.I), len(u)))[:1]
            continue
        for u in locs:
            p = urlparse(u)
            if p.scheme in ("http", "https") and _same_site(u, site.domains) and p.path not in ("", "/") \
                    and not p.path.lower().endswith(SKIP_EXT) and HINTS["contact"].search(p.path) \
                    and not SITEMAP_WRONG.search(p.path + " " + p.query):
                found.append(u.split("#")[0])
        break
    return sorted(dict.fromkeys(found), key=len)[:2]


def read_sitemap_contact(fetcher, site: Site) -> list[str]:
    """No contact page among the pages read: the sitemap's contact page (sitemap_contacts) is read like a contact page
    (its forms count), and the form is chosen again. -> the sitemap's contact addresses (also browser hints)."""
    if any(p.kind in CONTACT_KINDS for p in site.pages):
        return []
    urls = sitemap_contacts(fetcher, site)
    done = {p.url.rstrip("/") for p in site.pages}
    for u in urls[:1]:
        if u.rstrip("/") in done:
            continue
        page = fetcher.get(u)
        if page.ok and _same_site(page.final_url, site.domains):
            site.pages.append(_parse(site, page.final_url, page.text, "sitemap_contact"))
            site.form_url, site.form_flags = choose_form(site)
        break
    return urls


ABOUT_FIRST = re.compile(r"about|who-?we-?are|our-?story|our-?company|history", re.I)


def has_usable_fact(site: Site, name: str | None) -> bool:
    """Cheap, no AI: is there already a sentence the no-AI fact fallback could use?"""
    from .check import fact_ok, short_firm          # lazy: check imports this module
    short = short_firm(name) if name else "Firm"
    for quote, _url in rules.pick_facts(site.pages, [])[:12]:
        sent = rules.ws(quote).rstrip(" .")
        clause = sent if name and fact_ok(sent, short) else rules.third_person(quote, short)
        if clause and fact_ok(clause, short):
            return True
    return False


# NET1 17 Dec (live 15-16 Dec: 159 firms rejected 'ConnectError' / 'ConnectTimeout' and 20 'HTTP 404 / 5xx' in 2 days;
# the site's other spellings were only tried by the 7-day second chance): when the STORED address fails for a reason
# that says nothing about the firm - a network error (DNS name not found, connection refused / reset, a TLS name
# mismatch, a connect timeout) or HTTP 404 / 410 / 5xx - the same site is tried at once under its other spellings: the
# home page of a deep address, www <-> no www, then plain http. Same honest client and identity (robots.txt, the
# per-site delay), each address once, at most ALT_TRIES more. A refusal (401 / 403 / 429 / a challenge page /
# robots.txt) is never retried this way: the site said no. Switch: fixflags.ON['home_alternates'].
ALT_TRIES = 3
_NET_ERR = re.compile(r"^(?:ConnectError|ConnectTimeout|RemoteProtocolError|ReadError|ProtocolError|"
                      r"UnsupportedProtocol|LocalProtocolError)$")


def _alt_worthy(page) -> bool:
    """A failure that says nothing about the firm (never a refusal)."""
    if getattr(page, "blocked", False):
        return False
    err = getattr(page, "error", None)
    if err:
        return bool(_NET_ERR.match(err))
    return page.status in (404, 410) or 500 <= page.status <= 599


def home_alternates(start: str, domain: str | None) -> list[str]:
    """The site's other spellings, most likely first: its home page (a deep address), www <-> no www, then the other
    scheme (https for an 'http://' address - live: 35 of 159 network-error rejects were directories' 'http://www').
    Never another site: the same registrable host with or without 'www.' only."""
    p = urlparse(start)
    host = (p.hostname or domain or "").lower().strip(".")
    if not host or not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", host):
        return []
    scheme = p.scheme if p.scheme in ("http", "https") else "https"
    other = host.removeprefix("www.") if host.startswith("www.") else "www." + host
    out = []
    if p.path not in ("", "/") or p.query:
        out.append(f"{scheme}://{host}/")
    if scheme == "http":                     # directories store 'http://www...': many sites answer on https only
        out += [f"https://{host}/", f"https://{other}/", f"http://{other}/"]
    else:
        out += [f"https://{other}/", f"http://{host}/", f"http://{other}/"]
    seen, keep = {start.rstrip("/")}, []
    for u in out:
        if u.rstrip("/") not in seen:
            seen.add(u.rstrip("/"))
            keep.append(u)
    return keep[:ALT_TRIES]


def crawl(fetcher, website: str | None, domain: str, max_pages: int = MAX_PAGES, name: str | None = None) -> Site:
    site = Site(domain=domain, domains={domain})
    start = website if website and website.startswith("http") else f"https://{domain}/"
    home = fetcher.get(start)
    if not home.ok and _alt_worthy(home) and fixflags.ON.get("home_alternates", True):
        first = home
        for alt in home_alternates(start, domain):
            page = fetcher.get(alt)
            if page.ok:
                home = page
                site.alt_from = (start, first.error or f"HTTP {first.status}")
                break
            if not _alt_worthy(page):        # the other spelling refused (403 / challenge / robots): stop there
                break
    if not home.ok:
        # 16 Dec: which refusal it was ('blocked HTTP 403' / 'blocked HTTP 429' / 'blocked challenge page')
        why = getattr(home, "block_why", None)
        site.error = home.error or ((f"blocked {why}" if why else "blocked") if home.blocked else
                                    # STARTUP1 (NET1 17 Dec): an empty 202 home page is the host's bot check (25 / 40
                                    # sampled were Cloudflare / nginx challenge pages) - the label says so; the outcome
                                    # is unchanged (no retry, no second chance, as for 'HTTP 202' before)
                                    "blocked challenge page" if home.status == 202 else f"HTTP {home.status}")
        return site
    final = norm_domain(home.final_url)
    if final:
        site.domains.add(final)
    links = _links(home.text, home.final_url, site.domains)
    site.legal_links = legal_links(home.text, home.final_url, site.domains)
    try:
        site.more_links = more_links(home.text, home.final_url, site.domains)
    except Exception:               # noqa: BLE001
        pass
    site.pages.append(_parse(site, home.final_url, home.text, "home"))
    base = f"{urlparse(home.final_url).scheme}://{urlparse(home.final_url).netloc}"
    seen = {home.final_url.rstrip("/")}
    contact_html: list[tuple[str, str]] = []

    def visit(kind: str, url: str) -> bool:
        if len(site.pages) >= max_pages or url.rstrip("/") in seen:
            return False
        seen.add(url.rstrip("/"))
        page = fetcher.get(url)
        if page.ok and _same_site(page.final_url, site.domains):
            site.pages.append(_parse(site, page.final_url, page.text, kind))
            if kind in ("contact", "contact2", "contact_link"):
                contact_html.append((page.final_url, page.text))
            return True
        return False

    extra = {"n": 0}

    def visit_extra(kind: str, url: str) -> bool:
        if extra["n"] >= 2 or url.rstrip("/") in seen:
            return False
        extra["n"] += 1
        seen.add(url.rstrip("/"))
        page = fetcher.get(url)
        if page.ok and _same_site(page.final_url, site.domains):
            site.pages.append(_parse(site, page.final_url, page.text, kind))
            return True
        return False

    # 1) contact pages (links from the home page, else the usual addresses until one exists); stop at a usable form.
    # REVIEW1 S1: the first contact page is always read, even when the home page has a usable form - its 'no sales
    # approaches' notice speaks for the whole firm
    for i, url in enumerate(links["contact"][:2]):
        if i > 0 and has_usable_form(site):
            break
        visit("contact", url)
    if not links["contact"]:
        for path in FALLBACK["contact"]:
            if visit("contact", base + path):
                break
    # 2) still no usable form: landlords / call-back / valuation pages (a general form is sometimes only there)
    if not has_usable_form(site):
        for url in links["contact2"][:2]:
            visit("contact2", url)
    # 3) about pages (facts, people, company number); 'About us' before 'Meet the team' (facts, not people)
    if fixflags.ON["fact_more"]:
        links["about"].sort(key=lambda u: not ABOUT_FIRST.search(urlparse(u).path))
    for url in links["about"][:2]:
        visit("about", url)
    if not links["about"]:
        visit("about", base + FALLBACK["about"][0])
    # 4) still nothing: one more level, links on the contact pages that say contact / enquire / get in touch
    if not has_usable_form(site):
        more: list[str] = []
        for page_url, html in contact_html:
            for u in _links(html, page_url, site.domains)["contact"]:
                if u.rstrip("/") not in seen and u not in more:
                    more.append(u)
        for url in more[:2]:
            visit("contact_link", url)
    # 5) the pages read so far don't show a target type: one or two 'what we do' pages (block management, lettings,
    #    services ...). Up to two pages over the usual limit, only for these firms.
    if fixflags.ON["services_page"] and links["services"] and rules.classify(site.strong, site.scan)[0] is None:
        ranked = sorted(links["services"], key=lambda u: (not rules.SERVICE_LINK_RE.search(u), len(u)))
        for url in ranked[:3]:
            if visit_extra("services", url) and rules.classify(site.strong, site.scan)[0] is not None:
                break
    # 6) nothing the fact picker can use on the pages read: another about page or a 'what we do' page (areas,
    #    years, units, services are usually there). Same two-page allowance as step 5.
    if fixflags.ON["fact_more"] and extra["n"] < 2 and not has_usable_fact(site, name):
        more = [("about", u) for u in links["about"][2:]] + [
            ("services", u) for u in sorted(links["services"], key=lambda u: (not rules.SERVICE_LINK_RE.search(u), len(u)))]
        for kind, url in more:
            if extra["n"] >= 2:
                break
            if visit_extra(kind, url) and has_usable_fact(site, name):
                break
    site.form_url, site.form_flags = choose_form(site)
    return site
