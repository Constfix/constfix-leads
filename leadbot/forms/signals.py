"""What a contact form page tells us BEFORE we send (agent 10, 16 Dec; Ray 02:11: "why are we finding leads that have
problems, can you not make filters for this?").

form_signals(soup, form, page_url) reads the crawled page (the checker already has it; no extra request) and returns a
small JSON-safe dict stored in firms.form_notes['signals']:

  tool          the form tool (Contact Form 7, Elementor, WPForms, Gravity, Fluent, Ninja, Formspree, HubSpot, Wix ...;
                leadbot.forms.ack_predict.detect_tool) or 'custom' for a plain <form> we can't name
  builder       wordpress | wix | squarespace | webflow | shopify | godaddy | weebly | duda | joomla | drupal |
                static_php (a .php/.asp form handler, no CMS) | static | other
  action_host   'own' (the form posts to the firm's own site) | the third-party host it posts to | 'js' (no action)
  human_check   background / after-Send human checks on the page that the visible-CAPTCHA classifier lets through:
                turnstile, hcaptcha, recaptcha_v3, recaptcha_invisible, cleantalk, friendlycaptcha, altcha,
                captchafox, vaptcha, mcaptcha, mtcaptcha, plus WordPress plugin slugs learned from real failures
                (leadbot.forms.prefilter.learned_human_slugs)
  plugins       the WordPress plugin slugs the page loads (wp-content/plugins/<slug>/), at most 40 - so the nightly
                learner can find which plugin goes with "Verification - Please confirm you're human" after Send
  mailto        the form only opens the visitor's email app (action="mailto:...")
  tenant_only   a form for tenants / residents / room or viewing requests (not a general enquiry form)

Nothing here fills, ticks or answers anything: it only reads the page.
"""
from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse

# (key, pattern) - searched in the page's script src / inline script / markup. Visible reCAPTCHA v2 is NOT here: the
# CAPTCHA classifier (leadbot.forms.captcha) already keeps those forms out of the bot's lane.
HUMAN_CHECKS = (
    ("turnstile", r"challenges\.cloudflare\.com/turnstile|\bcf-turnstile\b"),
    ("hcaptcha", r"js\.hcaptcha\.com|\bh-captcha\b|hcaptcha-for-forms"),
    ("recaptcha_v3", r"recaptcha/(?:api|enterprise)\.js\?[^\"'<>\s]*render=(?!explicit\b)[\w-]{20,}|"
                     r"grecaptcha(?:\s*\.\s*enterprise)?\s*\.\s*execute\s*\(|wpcf7_recaptcha|recaptcha_v3"),
    ("recaptcha_invisible", r"data-size\s*=\s*[\"']invisible[\"']|g-recaptcha[^>]{0,200}invisible"),
    ("cleantalk", r"cleantalk|\bapbct|ct_bot_detector|ct_checkjs|fd\.cleantalk\.org"),
    ("friendlycaptcha", r"friendlycaptcha|frc-captcha|friendly-challenge"),
    ("altcha", r"\baltcha\b|altcha-widget|altcha\.js"),
    ("captchafox", r"captchafox"),
    ("vaptcha", r"vaptcha"),
    ("mcaptcha", r"\bmcaptcha\b"),
    ("mtcaptcha", r"mtcaptcha"),
)
_HC = [(k, re.compile(p, re.I)) for k, p in HUMAN_CHECKS]

BUILDERS = (
    ("wix", r"static\.wixstatic\.com|parastorage\.com|wix-code|_wixCIDX|X-Wix"),
    ("squarespace", r"squarespace(?:-cdn)?\.com|static1\.squarespace"),
    ("webflow", r"webflow\.(?:com|io|js)|data-wf-site"),
    ("shopify", r"cdn\.shopify\.com|Shopify\.theme"),
    ("godaddy", r"img1\.wsimg\.com|godaddy(?:sites)?\.com"),
    ("weebly", r"weebly\.com|editmysite\.com"),
    ("duda", r"dudaone|multiscreensite|irp\.cdn-website\.com"),
    ("wordpress", r"/wp-content/|/wp-includes/|wp-json|name=[\"']generator[\"'][^>]*WordPress"),
    ("joomla", r"/media/jui/|Joomla!|/components/com_"),
    ("drupal", r"Drupal\.settings|/sites/default/files/|drupal\.js"),
)
_BUILD = [(k, re.compile(p, re.I)) for k, p in BUILDERS]
PLUGIN = re.compile(r"/wp-content/plugins/([a-z0-9][a-z0-9_-]{1,60})/", re.I)
TENANT = re.compile(
    r"(?:\b(?:for|existing|current) (?:tenants|residents|leaseholders) only\b|\btenants? only\b|\bresidents? only\b|"
    r"\b(?:room|viewing|tenancy|rental) (?:enquiry|request|booking|application)\b|\bbook (?:a|your) viewing\b|"
    r"\bwhich room\b|\broom (?:type|number)\b|\bmove[- ]in date\b|\bproperty (?:reference|ref)\b|"
    r"\bapply (?:for|to rent) (?:this|a) (?:property|room)\b)", re.I)
MAX_PLUGINS = 40


def _text(el) -> str:
    try:
        return " ".join(el.get_text(" ").split())
    except Exception:                                            # noqa: BLE001
        return ""


def builder_of(html: str, form_action: str = "") -> str:
    for k, rx in _BUILD:
        if rx.search(html or ""):
            return k
    if re.search(r"\.(?:php|asp|aspx|cgi|pl)(?:[?#]|$)", form_action or "", re.I):
        return "static_php"
    return "static" if html else "other"


def human_checks(blob: str, learned: tuple = ()) -> list[str]:
    found = [k for k, rx in _HC if rx.search(blob or "")]
    for slug in learned or ():
        if slug and re.search(r"/wp-content/plugins/" + re.escape(slug) + r"/", blob or "", re.I):
            found.append(f"plugin:{slug}")
    return found


def _host(u: str) -> str:
    try:
        h = (urlparse(u).netloc or "").lower()
    except ValueError:
        return ""
    return h[4:] if h.startswith("www.") else h


def form_signals(soup, form, page_url: str = "", learned: tuple = (), html: str | None = None) -> dict:
    """soup: the page (BeautifulSoup); form: the chosen <form> Tag or None (a JS-only embed); html: the raw page
    (saves re-serialising the soup)."""
    from .ack_predict import detect_tool
    if html is None:
        html = str(soup) if soup is not None else ""
    scripts = [str(s.get("src") or "") for s in soup.find_all("script", src=True)] if soup is not None else []
    iframes = [str(f.get("src") or "") for f in soup.find_all("iframe", src=True)] if soup is not None else []
    gen = ""
    if soup is not None:
        m = soup.find("meta", attrs={"name": re.compile("^generator$", re.I)})
        gen = str(m.get("content") or "") if m else ""
    action = str(form.get("action") or "").strip() if form is not None else ""
    fdict = {"cls": " ".join(form.get("class") or []) if form is not None else "",
             "id": str(form.get("id") or "") if form is not None else "", "action": action}
    tool = detect_tool(fdict, {"iframes": iframes, "scripts": scripts, "generator": gen})
    mailto = action.lower().startswith("mailto:")
    if mailto:
        ah = "mailto"
    elif form is None or action.lower().startswith("javascript:"):
        ah = "js"
    elif not action or action.startswith("#"):
        ah = "own"                                               # posts back to the page itself
    else:
        try:
            target = _host(urljoin(page_url or "", action))
        except ValueError:             # BUG2 (16 Dec, #3412): an action address Python can't read
            target = ""
        page_host = _host(page_url or "")
        ah = "own" if not target or not page_host or target == page_host or target.endswith("." + page_host) \
            else target[:80]
    ftext = _text(form) if form is not None else ""
    plugins = sorted({m.group(1).lower() for m in PLUGIN.finditer(html)})[:MAX_PLUGINS]
    return {
        "tool": tool or ("custom" if form is not None else None),
        "builder": builder_of(html, action),
        "action_host": ah,
        "human_check": human_checks(html, learned),
        "plugins": plugins,
        "mailto": mailto,
        "tenant_only": bool(TENANT.search(ftext)),
    }


def from_html(html: str, page_url: str = "", form_index: int | None = 0, learned: tuple = ()) -> dict:
    """The same from raw HTML (tests, the nightly back-fill from cached pages)."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html or "", "lxml")
    forms = soup.find_all("form")
    form = forms[form_index] if form_index is not None and 0 <= form_index < len(forms) else None
    return form_signals(soup, form, page_url, learned)
