"""The firm's OWN contact form on a form-builder's host, LINKED from its own page (SUPPLY-RECHECK, 17 Dec).

Live 17 Dec (hobdays.co.uk): the contact page has no form of its own - its 'Contact us' button opens the firm's form
on its CRM's form host. The finder followed only same-site links, so such a firm was parked as 'no contact form'.
Embedded forms (an iframe / script from these hosts) were always looked at; this is only about a LINK to one.

Only form-builder hosts (never a directory, a tenants' portal - portal_hosts - or a booking tool), only a link whose
words say contact / enquiry / message, never one that says valuation / viewing / booking / repair / jobs / quote /
newsletter. The page it opens is judged like any other form page (CAPTCHA per form, wrong-purpose, required boxes).
robots.txt of the form host is respected; a refusal there never marks the FIRM's site as refusing us.

Switch: limits forms.follow_hosted_forms (false = OFF, as built): new outward place for a form send - Ray decides.
"""
from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse

HOSTED = re.compile(
    r"^(?:share(?:-eu1)?\.hsforms\.com/|(?:form|eu|www|pci)\.jotform\.com/(?:form/)?\d|jotform\.com/\d|jotfor\.ms/|"
    r"[\w-]+\.typeform\.com/to/|form\.typeform\.com/to/|docs\.google\.com/forms/|forms\.gle/|"
    r"forms\.office\.com/|forms\.microsoft\.com/|forms\.zohopublic\.(?:com|eu)/|zfrmz\.(?:com|eu)/|tally\.so/r/|"
    r"[\w-]+\.paperform\.co/|(?:forms|app)\.fillout\.com/|airtable\.com/(?:app\w+/)?shr|"
    r"(?:www\.)?cognitoforms\.com/[\w-]+/|[\w-]+\.formstack\.com/forms/|[\w-]+\.wufoo\.com/forms/|"
    r"form\.123formbuilder\.com/|(?:www\.)?123formbuilder\.com/form-|webforms\.pipedrive\.com/f/|"
    r"forms\.monday\.com/forms/|[\w-]+\.web\.lifesycle\.co\.uk/form/)", re.I)
WORDS = re.compile(r"contact|get\s+in\s+touch|enquir|inquir|message|talk\s+to|speak\s+to|send\s+us|reach\s+us|"
                   r"write\s+to|ask\s+(?:us|a\s+question)|general", re.I)
WRONG = re.compile(r"valu|apprais|viewing|book|appointment|calendar|repair|maintenance|report|tenant|resident|"
                   r"career|vacanc|\bjobs?\b|recruit|apply|application|pay|quote|register|newsletter|subscribe|"
                   r"feedback|complain|survey|review", re.I)


def on(ctx) -> bool:
    try:
        v = ctx.limits.get("forms", "follow_hosted_forms", default=False)
    except Exception:                                            # noqa: BLE001
        return False
    return v is True or str(v).strip().lower() in ("true", "on", "1", "yes")


def is_hosted(url: str) -> bool:
    try:
        p = urlparse(url)
    except ValueError:
        return False
    return p.scheme in ("http", "https") and bool(HOSTED.match(f"{(p.hostname or '').lower()}{p.path}"))


def from_links(links, base: str = "") -> list[str]:
    """[(href, text)] (the browser's info['links'] or parsed <a> tags) -> hosted general-form links, best first."""
    from leadbot.portal_hosts import portal_of
    out: list[str] = []
    for href, text in links or []:
        try:
            url = urljoin(base, str(href or "").strip()) if base else str(href or "").strip()
            p = urlparse(url)
        except ValueError:
            continue
        if not is_hosted(url) or portal_of(url):
            continue
        words = str(text or "")
        if WRONG.search(f"{words} {p.path}") or not WORDS.search(words):
            continue
        url = url.split("#")[0]
        if url not in out:
            out.append(url)
    return out[:2]


def from_html(html: str, page_url: str) -> list[str]:
    """The same from a page's HTML (the crawl cache)."""
    from bs4 import BeautifulSoup
    try:
        soup = BeautifulSoup(html or "", "lxml")
    except Exception:                                            # noqa: BLE001
        return []
    links = [(a["href"], " ".join((a.get_text(" "), str(a.get("title") or ""), str(a.get("aria-label") or ""))))
             for a in soup.find_all("a", href=True)[:800]]
    return from_links(links, page_url)
