"""Which CAPTCHA protects THE form we would send, and what Ray has to do to clear it (agent 5, 15 Dec).

Ray (15 Dec): the bot only sends forms WITHOUT a CAPTCHA; forms with one go to Ray (CAPTCHA assist), who solves every
CAPTCHA himself. The old check flagged a whole page as soon as a CAPTCHA script was anywhere on it - a newsletter box
in the footer, a login box, a cookie banner listing "Google reCAPTCHA" - and threw good bot leads away.

classify(page_or_html, form) judges the form itself:
  * a CAPTCHA inside the form (widget, iframe, response / token field, plugin field, picture code, sum)  -> ours;
  * a site-wide CAPTCHA tied to the form by its plugin (Contact Form 7's reCAPTCHA v3 covers every CF7 form; the
    Gravity Forms v3 add-on every Gravity form), by grecaptcha.render('<something inside the form>') or by a script
    that names the form                                                                                     -> ours;
  * a CAPTCHA on the page that belongs to ANOTHER form (its widget / token sits in that form)             -> not ours;
  * a CAPTCHA script / call / widget on the page that no other form explains -> ours ('ambiguous'): when in doubt it
    is a CAPTCHA form, never a bot send;
  * a cookie / consent banner's list of services, plugin settings that are switched off or that load nothing, and
    the firm's own name (captcha-lettings.co.uk)                                                           -> nothing.
Pure Python over HTML (BeautifulSoup): the checker (static HTML) and the forms lane (the live DOM, classify_live) decide
the same way. Nothing here solves, clicks, fills or reads a CAPTCHA (a response field's NAME is evidence; its value is
never read).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urljoin, urlparse

from bs4 import BeautifulSoup, Tag

# ------------------------------------------------------------------------------------------------ vocabulary
KINDS = ("recaptcha_v2_checkbox", "recaptcha_v2_invisible", "recaptcha_v3", "hcaptcha", "turnstile",
         "friendly_captcha", "text_image", "math_quiz", "cf7_quiz", "other", "none")
# most demanding first: when a form has two (a tick box AND a sum), the primary kind is what costs Ray most
DEMAND = ("text_image", "math_quiz", "cf7_quiz", "other", "hcaptcha", "recaptcha_v2_checkbox", "turnstile",
          "recaptcha_v2_invisible", "recaptcha_v3", "friendly_captcha")
EFFORT = {"recaptcha_v2_checkbox": "tick", "hcaptcha": "tick", "turnstile": "tick",
          "recaptcha_v2_invisible": "press_send", "recaptcha_v3": "press_send", "friendly_captcha": "press_send",
          "text_image": "type", "math_quiz": "type", "cf7_quiz": "type", "other": "unknown"}
EFFORT_RANK = {"press_send": 0, "tick": 1, "type": 2, "unknown": 3}
EFFORT_LABEL = {"press_send": "just press Send", "tick": "one tick (sometimes a picture puzzle)",
                "type": "type the letters or the answer", "unknown": "a CAPTCHA we can't name"}
KIND_LABEL = {"recaptcha_v2_checkbox": "reCAPTCHA tick box", "recaptcha_v2_invisible": "invisible reCAPTCHA",
              "recaptcha_v3": "reCAPTCHA v3 (no box)", "hcaptcha": "hCaptcha", "turnstile": "Cloudflare check",
              "friendly_captcha": "Friendly Captcha", "text_image": "picture code", "math_quiz": "maths question",
              "cf7_quiz": "quiz question", "other": "other CAPTCHA", "none": "no CAPTCHA"}
# families = the checker's old names (flags['captcha_kind'], gate reasons, tests): kept so nothing else changes
FAMILY_LABEL = {"recaptcha": "reCAPTCHA", "hcaptcha": "hCaptcha", "turnstile": "Cloudflare Turnstile",
                "friendly_captcha": "Friendly Captcha", "mtcaptcha": "MTCaptcha", "arkose": "Arkose",
                "aws_waf": "AWS WAF CAPTCHA", "geetest": "GeeTest", "captcha": "CAPTCHA", "question": "question"}

# third-party script / iframe hosts (host + path)
SRC_VENDOR = [
    ("recaptcha", re.compile(r"google\.com/recaptcha|gstatic\.com/recaptcha|recaptcha\.net|/recaptcha/(?:api|enterprise)", re.I)),
    ("hcaptcha", re.compile(r"hcaptcha\.com|hcaptcha", re.I)),
    ("turnstile", re.compile(r"challenges\.cloudflare\.com/turnstile|turnstile/v0", re.I)),
    ("friendly_captcha", re.compile(r"friendlycaptcha|friendly-?challenge|frc-captcha", re.I)),
    ("mtcaptcha", re.compile(r"mtcaptcha", re.I)),
    ("arkose", re.compile(r"arkoselabs|funcaptcha", re.I)),
    ("aws_waf", re.compile(r"awswaf", re.I)),
    ("geetest", re.compile(r"geetest", re.I)),
    ("captcha", re.compile(r"captcha-delivery|px-captcha|captcha|securimage", re.I)),
]
# the firm's own host: path only, after the firm's own name is taken out (CF7's /modules/recaptcha/, a turnstile plugin)
OWN_VENDOR = [
    ("recaptcha", re.compile(r"recaptcha", re.I)), ("hcaptcha", re.compile(r"hcaptcha", re.I)),
    ("turnstile", re.compile(r"turnstile", re.I)), ("friendly_captcha", re.compile(r"friendly-?(?:captcha|challenge)", re.I)),
    ("geetest", re.compile(r"geetest", re.I)), ("captcha", re.compile(r"captcha|securimage", re.I)),
]
# element markup (class / id / name / data-*): order matters, first hit wins
ELEM_VENDOR = [
    ("recaptcha", re.compile(r"recaptcha|gglcptch|anr_captcha|frm-g-recaptcha", re.I)),
    ("hcaptcha", re.compile(r"h-captcha|hcaptcha", re.I)),
    ("turnstile", re.compile(r"cf-turnstile|turnstile", re.I)),
    ("friendly_captcha", re.compile(r"frc-captcha|friendly-?challenge|friendly-?captcha", re.I)),
    ("mtcaptcha", re.compile(r"mtcaptcha", re.I)),
    ("arkose", re.compile(r"funcaptcha|arkose", re.I)),
    ("aws_waf", re.compile(r"awswaf|aws-waf", re.I)),
    ("geetest", re.compile(r"geetest", re.I)),
]
CF7_QUIZ = re.compile(r"wpcf7-quiz|_wpcf7_quiz_answer", re.I)
IMAGE_CODE = re.compile(r"captcha|securimage|siimage|wpcf7-captcha", re.I)
GENERIC = re.compile(r"captcha", re.I)
# plugin settings that say it is OFF ("recaptcha":false, "captcha_enabled":"0", "hcaptcha_site_key":"")
OFF = re.compile(r"""["']?[\w-]*captcha[\w-]*["']?\s*[:=]\s*(?:false|0|null|["'](?:0|no|off|false)?["'])""", re.I)
# cookie / consent managers: their settings list services (incl. reCAPTCHA) without loading anything
CONSENT = re.compile(r"cookiebot|cybotcookiebot|cookieconsent|cookieyes|\bcky-|complianz|cmplz|iubenda|onetrust|optanon|"
                     r"otsdk|osano|termly|cookie-law-info|cookielawinfo|moove_gdpr|gdpr[-_]cookie|borlabs|usercentrics|"
                     r"quantcast|didomi|klaro|tarteaucitron|cookie-notice|cookie[-_]consent|cookie[-_]banner|cookiefirst|"
                     r"cookiehub|civic-cookie|ccm19|consentmanager", re.I)
EXEC = re.compile(r"grecaptcha\s*(?:\.\s*enterprise)?\s*\.\s*execute\s*\(", re.I)
V3_EXEC = re.compile(r"grecaptcha\s*(?:\.\s*enterprise)?\s*\.\s*execute\s*\(\s*[^)]{0,120}?,\s*\{\s*['\"]?action", re.I)
READY = re.compile(r"grecaptcha\s*(?:\.\s*enterprise)?\s*\.\s*ready\s*\(", re.I)
RENDER = re.compile(r"\b(grecaptcha(?:\s*\.\s*enterprise)?|hcaptcha|turnstile)\s*\.\s*render\s*\(\s*(?:(['\"])\s*([#.]?)"
                    r"([\w:-]+)\s*\2)?", re.I)
OTHER_CALL = [("friendly_captcha", re.compile(r"friendlyChallenge\s*\.|new\s+WidgetInstance\s*\(", re.I)),
              ("mtcaptcha", re.compile(r"mtcaptchaConfig\s*=", re.I)),
              ("arkose", re.compile(r"ArkoseEnforcement|arkoseLabsClientApi|setupEnforcement", re.I)),
              ("geetest", re.compile(r"initGeetest\s*\(", re.I))]
CF7_V3 = re.compile(r"\bwpcf7_recaptcha\s*=\s*\{[^}]*sitekey", re.I)
SEL_REF = re.compile(r"""getElementById\(\s*['"]([\w:-]+)['"]|querySelector(?:All)?\(\s*['"]([^'"]{1,80})['"]|"""
                     r"""(?:\$|jQuery)\(\s*['"]([^'"]{1,80})['"]|document\.forms\s*(?:\[\s*['"]([\w:-]+)['"]\s*\]|\.([A-Za-z_]\w*))""",
                     re.I)
# a question a person must answer (the checker's own rule, unchanged), and the maths part of it
QUIZ = re.compile(
    r"\b(?:what\s+is|what's|solve|calculate|sum\s+of|please\s+add)\s*:?\s*\d+\s*(?:\+|plus|-|−|minus|x|×|\*|times)"
    r"\s*\d+|\b\d+\s*(?:\+|plus|minus|×|x)\s*\d+\s*=|\b(?:one|two|three|four|five|six|seven|eight|nine|ten)\s+"
    r"(?:plus|add|minus|times)\s+(?:one|two|three|four|five|six|seven|eight|nine|ten)\b|anti[\s-]?spam\s+question|"
    r"security\s+question|are\s+you\s+(?:a\s+)?human|not\s+a\s+robot|prove\s+you(?:'re|\s+are)\s+(?:a\s+)?human|"
    r"human\s+verification|enter\s+the\s+(?:code|characters|letters)\s+(?:shown|above|below|in\s+the\s+image)", re.I)
MATH = re.compile(r"\d+\s*(?:\+|plus|-|−|minus|x|×|\*|times)\s*\d+|\b(?:one|two|three|four|five|six|seven|eight|"
                  r"nine|ten)\s+(?:plus|add|minus|times)\s+(?:one|two|three|four|five|six|seven|eight|nine|ten)\b", re.I)
CODE_Q = re.compile(r"enter\s+the\s+(?:code|characters|letters)|type\s+the\s+(?:code|characters|letters)", re.I)
TEXTY = {"href", "src", "action", "content", "alt", "title", "value", "placeholder", "aria-label", "srcset", "style",
         "data-src", "data-href", "for", "type", "method", "role", "tabindex", "aria-hidden", "autocomplete"}
OTHER_FORM = [("newsletter", re.compile(r"newsletter|subscribe|mailing|mc4wp|mailchimp|sign[\s-]?up", re.I)),
              ("login", re.compile(r"log[\s-]?in|sign[\s-]?in|password|wp-login|account", re.I)),
              ("search", re.compile(r"search", re.I)), ("comment", re.compile(r"comment", re.I)),
              ("valuation", re.compile(r"valuation", re.I))]


@dataclass
class Ev:
    family: str           # recaptcha | hcaptcha | ... | captcha | question
    hint: str             # checkbox | invisible | v3 | token | widget | badge | image | math | quiz | question | generic
    #                       | script | call | render | global
    desc: str
    el: Tag | None = None


@dataclass
class PageCaptcha:
    forms: list[Tag] = field(default_factory=list)
    in_form: dict[int, list[Ev]] = field(default_factory=dict)        # id(form) -> evidence inside / bound to it
    loose: list[Ev] = field(default_factory=list)                     # page activity no form explains by markup
    widgets_out: list[Ev] = field(default_factory=list)               # widgets / render targets outside every form
    consent: set[str] = field(default_factory=set)                    # families only a cookie banner mentions
    weak: set[str] = field(default_factory=set)                       # families only plugin settings mention
    v3_mode: bool = False
    invisible_mode: bool = False
    cf7_v3: bool = False
    gf_v3: bool = False
    live_rc_clients: int | None = None    # live DOM only: reCAPTCHA clients the page has made (widgets / v3 badge)


# ------------------------------------------------------------------------------------------------ helpers
def _own_tokens(own_domains) -> list[str]:
    toks: set[str] = set()
    for d in own_domains or ():
        d = (d or "").lower().removeprefix("www.")
        if not d:
            continue
        label = d.split(".")[0]
        toks.add(d)
        toks.add(label)
        toks.update(t for t in re.split(r"[-_]", label) if len(t) >= 4)
    return sorted((t for t in toks if len(t) >= 4 and t not in KEYWORDS), key=len, reverse=True)


KEYWORDS = {"captcha", "recaptcha", "hcaptcha", "turnstile", "geetest", "mtcaptcha", "funcaptcha", "arkose", "securimage"}
# the same families with separators squeezed out: 'captcha-lettings-logo.png' must not count for captchalettings.co.uk
SQUASH = {"recaptcha": re.compile(r"recaptcha|gglcptch|anrcaptcha"), "hcaptcha": re.compile(r"hcaptcha"),
          "turnstile": re.compile(r"turnstile"), "friendly_captcha": re.compile(r"frccaptcha|friendly(?:challenge|captcha)"),
          "mtcaptcha": re.compile(r"mtcaptcha"), "arkose": re.compile(r"funcaptcha|arkose"),
          "aws_waf": re.compile(r"awswaf"), "geetest": re.compile(r"geetest"),
          "captcha": re.compile(r"captcha|securimage|siimage")}


def _strip(text: str, toks: list[str]) -> str:
    for t in toks:
        text = re.sub(re.escape(t), " ", text, flags=re.I)
    return text


def _squash_ok(fam: str, text: str, toks: list[str]) -> bool:
    """The family still shows once separators are squeezed out and the firm's own name (squeezed) is removed."""
    sq = re.sub(r"[^a-z0-9]", "", (text or "").lower())
    for t in toks:
        tt = re.sub(r"[^a-z0-9]", "", t.lower())
        if len(tt) >= 6 and tt not in KEYWORDS:
            sq = sq.replace(tt, "|")
    rx = SQUASH.get(fam, SQUASH["captcha"])
    return bool(rx.search(sq))


def _host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower().removeprefix("www.")
    except ValueError:                 # a template address like 'https://[portal]/x': no host (BUG2 16 Dec)
        return ""


def _src_family(src: str, page_url: str, toks: list[str]) -> str | None:
    if not src or src.startswith(("data:", "blob:", "javascript:")):
        return None
    try:
        u = urlparse(urljoin(page_url or "https://x.invalid/", src))
    except ValueError:                 # BUG2 (16 Dec, #3412): a link Python can't read is skipped, never the check
        return None
    host, own = _host(u.geturl()), _host(page_url or "")
    ownish = not host or host == "x.invalid" or (own and (host == own or host.endswith("." + own) or own.endswith("." + host)))
    ownish = ownish or any(t in host for t in toks if "." in t)
    target = (u.path or "") + ("?" + u.query if u.query else "")
    if ownish:
        stripped = _strip(target, toks)
        for fam, rx in OWN_VENDOR:
            if rx.search(stripped) and _squash_ok(fam, target, toks):
                return fam
        return None
    for fam, rx in SRC_VENDOR:
        if rx.search(f"{host}{target}"):
            return fam
    return None


def _recaptcha_mode(src: str) -> str | None:
    try:
        q = parse_qs(urlparse(src).query)
    except ValueError:
        return None
    r = (q.get("render") or [""])[0].strip().lower()
    if r and r not in ("explicit", "onload"):
        return "v3"
    return None


def _blob(tag: Tag) -> str:
    bits = [tag.name or ""]
    for k, v in (tag.attrs or {}).items():
        if k in TEXTY:
            continue
        v = " ".join(v) if isinstance(v, list) else str(v)
        bits.append(f"{k}={v}")
    return " ".join(bits)


def _form_of(el: Tag | None) -> Tag | None:
    if el is None:
        return None
    if el.name == "form":
        return el
    return el.find_parent("form")


def _in_consent(el: Tag) -> bool:
    for p in [el, *el.parents]:
        if not isinstance(p, Tag) or p.name in ("body", "html", "[document]"):
            break
        if CONSENT.search(" ".join(p.get("class") or []) + " " + str(p.get("id") or "")):
            return True
    return False


def _label_form(f: Tag) -> str:
    meta = " ".join((str(f.get("id") or ""), " ".join(f.get("class") or []), str(f.get("action") or ""),
                     str(f.get("name") or ""), " ".join(f.get_text(" ").split())[:200]))
    for name, rx in OTHER_FORM:
        if rx.search(meta):
            return f"the {name} form"
    return "another form"


def _is_cf7(f: Tag) -> bool:
    return ("wpcf7-form" in (f.get("class") or [])) or bool(f.find("input", attrs={"name": "_wpcf7"})) \
        or bool(f.find_parent(class_="wpcf7"))


def _is_gform(f: Tag) -> bool:
    return str(f.get("id") or "").startswith("gform_") or any("gform" in c for c in (f.get("class") or []))


def _elem_ev(tag: Tag, toks: list[str], page_url: str) -> Ev | None:
    """One element's CAPTCHA evidence (markup only; never visible text, never a field's value)."""
    if tag.name in ("script", "style", "link", "meta", "a", "title", "noscript", "head", "html", "body", "option"):
        return None
    if tag.name == "iframe":
        src = str(tag.get("src") or tag.get("data-src") or "")
        fam = _src_family(src, page_url, toks)
        raw_title = str(tag.get("title") or "")
        title = _strip(raw_title, toks)
        if fam is None and re.search(r"recaptcha", title, re.I) and _squash_ok("recaptcha", raw_title, toks):
            fam = "recaptcha"
        if fam is None and GENERIC.search(title) and _squash_ok("captcha", raw_title, toks):
            fam = "captcha"
        if fam is None:
            return None
        hint = "widget"
        if fam == "recaptcha":
            hint = "invisible" if "size=invisible" in src else ("checkbox" if "/anchor" in src else "widget")
            if "/bframe" in src or tag.find_parent(class_="grecaptcha-badge"):
                hint = "badge"                  # the picture pop-up / v3 badge: page plumbing, not a form's box
        elif fam == "hcaptcha" and "frame=challenge" in src:
            hint = "badge"
        return Ev(fam, hint, f"{FAMILY_LABEL[fam]} frame", tag)
    if tag.name == "img":
        raw = " ".join(str(tag.get(a) or "") for a in ("src", "class", "id", "alt"))
        ok = IMAGE_CODE.search(_strip(raw, toks)) and _squash_ok("captcha", raw, toks)
        return Ev("captcha", "image", "picture code", tag) if ok else None
    raw = _blob(tag)
    if raw == (tag.name or ""):
        return None
    blob = OFF.sub(" ", _strip(raw, toks))
    if CF7_QUIZ.search(blob):
        return Ev("question", "quiz", "quiz question (Contact Form 7)", tag)
    if re.search(r"wpcf7-captcha|captchac\b|captchar\b|siimage|securimage", blob, re.I) and _squash_ok("captcha", raw, toks):
        return Ev("captcha", "image", "picture code", tag)
    name = str(tag.get("name") or "").lower()
    for fam, rx in ELEM_VENDOR:
        if not rx.search(blob) or not _squash_ok(fam, OFF.sub(" ", raw), toks):
            continue
        if fam == "recaptcha":
            cls = " ".join(tag.get("class") or [])
            if "grecaptcha-badge" in cls or tag.find_parent(class_="grecaptcha-badge"):
                return Ev(fam, "badge", "reCAPTCHA badge", tag)
            if name.startswith("g-recaptcha-response"):
                if tag.find_parent(class_="g-recaptcha"):
                    return None                       # the tick box's own answer box: the widget counts once
                return Ev(fam, "token", "reCAPTCHA answer field", tag)
            size = str(tag.get("data-size") or "").lower()
            if size == "invisible" or re.search(r"invisible", blob, re.I):
                return Ev(fam, "invisible", "invisible reCAPTCHA", tag)
            if re.search(r"v3\b|recaptchav3|recaptcha_v3|recaptcha-v3|_v3|-v3", blob, re.I):
                return Ev(fam, "v3", "reCAPTCHA v3", tag)
            if tag.name == "input" and (str(tag.get("type") or "").lower() == "hidden" or
                                        re.search(r"token|response", name)):
                return Ev(fam, "token", "reCAPTCHA token field", tag)
            if "g-recaptcha" in cls.split() or re.search(r"\bg-recaptcha\b", cls):
                return Ev(fam, "checkbox", "reCAPTCHA tick box", tag)
            return Ev(fam, "widget", "reCAPTCHA box", tag)
        if fam == "hcaptcha" and name.startswith("h-captcha-response") and tag.find_parent(class_="h-captcha"):
            return None
        if fam == "turnstile" and name.startswith("cf-turnstile-response") and tag.find_parent(class_="cf-turnstile"):
            return None
        hint = "invisible" if str(tag.get("data-size") or "").lower() == "invisible" else "widget"
        return Ev(fam, hint, FAMILY_LABEL[fam] + " box", tag)
    if GENERIC.search(blob) and _squash_ok("captcha", OFF.sub(" ", raw), toks):
        return Ev("captcha", "generic", "CAPTCHA field", tag)
    return None


# SUPPLY-RECHECK 17 Dec: a spam trap (honeypot) talks to people too - 'Are you human? Leave this field blank' - but it
# asks nothing of a person: no answer, no tick, nothing to solve. Its wrapper / label is not a question (the forms
# lane's own trap rule: inspect.HONEYPOT). A real 'are you human? type yes' / maths question still counts.
TRAP_CLS = re.compile(r"gform_validation_container|honeypot|ohnohoney|akismet-fields-container|wpforms-field-hp|"
                      r"nf-field-hp|hp-container|frm_verify|(?:^|[\s_-])hp(?:[\s_-]|$)", re.I)
TRAP_WORDS = re.compile(r"leave\s+(?:this|it|the\s+\w+)\s+(?:field\s+|box\s+)?(?:blank|empty|unchanged)|"
                        r"(?:keep|left)\s+(?:this\s+|it\s+)?(?:field\s+)?(?:blank|empty|unchanged)|"
                        r"\b(?:do\s+not|don'?t)\s+fill\b|validation\s+purposes|humans?\s+(?:should|must)\s+leave", re.I)


def _drop_traps(clone) -> None:
    for el in list(clone.find_all(True)):
        if getattr(el, "decomposed", False):
            continue
        cls = " ".join(el.get("class") or []) + " " + str(el.get("id") or "")
        if TRAP_CLS.search(cls):
            el.decompose()
            continue
        if el.name in ("label", "p", "span", "div", "small", "legend") and len(el.get_text(" ")) <= 160 and \
                TRAP_WORDS.search(el.get_text(" ")):
            el.decompose()


def _question_ev(form: Tag) -> Ev | None:
    clone = BeautifulSoup(str(form), "lxml")
    for x in clone.find_all(["select", "script", "style", "noscript", "option"]):
        x.decompose()
    _drop_traps(clone)
    txt = " ".join(clone.get_text(" ").split())
    attrs = " ".join(str(el.get(a) or "") for el in clone.find_all(["input", "label", "img", "textarea"])
                     for a in ("placeholder", "aria-label", "alt", "title"))
    m = QUIZ.search(txt + " " + attrs)
    if not m:
        return None
    q = m.group(0)[:60]
    if MATH.search(q):
        return Ev("question", "math", f"maths question: '{q}'")
    if CODE_Q.search(q):
        return Ev("captcha", "image", f"code to type: '{q}'")
    return Ev("question", "question", f"question to answer: '{q}'")


def _refs(script: str) -> tuple[set[str], set[str]]:
    """ids / classes a script names (getElementById, querySelector, $('#x'), document.forms['x'])."""
    ids, classes = set(), set()
    for m in SEL_REF.finditer(script):
        g = [x for x in m.groups() if x]
        if not g:
            continue
        s = g[0].strip()
        if m.group(1) or m.group(4) or m.group(5):
            ids.add(s)
            continue
        for part in re.findall(r"#([\w:-]+)|\.([\w-]+)|\[name=['\"]?([\w:-]+)", s):
            if part[0] or part[2]:
                ids.add(part[0] or part[2])
            elif part[1]:
                classes.add(part[1])
    return ids, classes


def _forms_named(forms: list[Tag], soup, ids: set[str], classes: set[str]) -> list[Tag]:
    out: list[Tag] = []
    for f in forms:
        fid, fname = str(f.get("id") or ""), str(f.get("name") or "")
        fcls = set(f.get("class") or [])
        hit = (fid and fid in ids) or (fname and fname in ids) or bool(fcls & classes)
        if not hit:
            for i in ids:
                el = soup.find(id=i)
                if el is not None and _form_of(el) is f:
                    hit = True
                    break
        if hit:
            out.append(f)
    return out


# ------------------------------------------------------------------------------------------------ the analysis
def analyse_page(html_or_soup, own_domains=None, page_url: str = "", live_globals=None) -> PageCaptcha:
    """Everything CAPTCHA-like on one page, attributed to the form it belongs to where the markup says so."""
    soup = html_or_soup if isinstance(html_or_soup, BeautifulSoup) else BeautifulSoup(html_or_soup or "", "lxml")
    toks = _own_tokens(set(own_domains or ()) | ({_host(page_url)} if page_url else set()))
    pa = PageCaptcha(forms=soup.find_all("form"))
    for f in pa.forms:
        pa.in_form[id(f)] = []

    def add(ev: Ev, el: Tag | None) -> None:
        f = _form_of(el)
        if f is not None and id(f) in pa.in_form:
            pa.in_form[id(f)].append(ev)
        elif ev.hint in ("script", "script_explicit", "call", "global", "badge", "token"):
            pa.loose.append(ev)
        elif el is not None and _in_consent(el):
            pa.consent.add(ev.family)
        else:
            pa.widgets_out.append(ev)

    # scripts (incl. ones a cookie tool holds back until consent: type="text/plain" data-src=...)
    for s in soup.find_all("script"):
        src = str(s.get("src") or s.get("data-src") or "")
        if src:
            fam = _src_family(src, page_url, toks)
            if fam:
                if fam == "recaptcha":
                    if _recaptcha_mode(src) == "v3":
                        pa.v3_mode = True
                    low = src.lower()
                    if "contact-form-7/modules/recaptcha" in low or "wpcf7-recaptcha" in low:
                        pa.cf7_v3 = True
                    if "gravityformsrecaptcha" in low:
                        pa.gf_v3 = True
                held = " (waits for cookie consent)" if (s.get("type") or "").lower() == "text/plain" else ""
                # CONV1: 'render=explicit' / an onload callback = the site draws it itself, maybe only later (on
                # focus, on Send): never taken for 'nothing uses it' (decide)
                explicit = fam == "recaptcha" and bool(re.search(r"[?&](?:render=explicit|onload=)", src, re.I))
                add(Ev(fam, "script_explicit" if explicit else "script", f"{FAMILY_LABEL[fam]} script{held}"), s)
            continue
        body = s.string or s.get_text() or ""
        if not body or (s.get("type") or "").lower() in ("application/ld+json",):
            continue
        calls = EXEC.search(body) or READY.search(body) or RENDER.search(body) or any(rx.search(body) for _, rx in OTHER_CALL)
        if CONSENT.search(body[:4000] + " " + str(s.get("id") or "") + " " + " ".join(s.get("class") or [])) and not calls:
            for fam, rx in ELEM_VENDOR:
                if rx.search(body):
                    pa.consent.add(fam)
            continue
        body_c = OFF.sub(" ", _strip(body, toks))
        if CF7_V3.search(body_c):
            pa.cf7_v3 = True
        if EXEC.search(body_c) or READY.search(body_c):
            v3 = bool(V3_EXEC.search(body_c))
            inv = bool(EXEC.search(body_c)) and not v3
            pa.v3_mode = pa.v3_mode or v3
            pa.invisible_mode = pa.invisible_mode or inv
            hint = "v3" if v3 else ("invisible" if inv else "call")
            ids, classes = _refs(body_c)
            named = _forms_named(pa.forms, soup, ids, classes) if (ids or classes) else []
            inside = _form_of(s)
            if inside is not None:
                named = [inside]
            if named:
                for f in named:
                    pa.in_form[id(f)].append(Ev("recaptcha", hint, "script runs reCAPTCHA for this form", s))
            else:
                pa.loose.append(Ev("recaptcha", "call", "reCAPTCHA started by a page script"))
        for m in RENDER.finditer(body_c):
            fam = "recaptcha" if "grecaptcha" in m.group(1).lower() else m.group(1).lower()
            tail = body_c[m.end():m.end() + 300]
            inv = bool(re.search(r"size['\"]?\s*:\s*['\"]invisible", tail, re.I))
            pa.invisible_mode = pa.invisible_mode or (inv and fam == "recaptcha")
            target = m.group(4)
            el = None
            if target:
                el = soup.find(id=target) if m.group(3) != "." else soup.find(class_=target)
            hint = "invisible" if inv else ("checkbox" if fam == "recaptcha" else "widget")
            ev = Ev(fam, hint, f"{FAMILY_LABEL[fam]} drawn by a page script", el)
            f = _form_of(el)
            if f is not None and id(f) in pa.in_form:
                pa.in_form[id(f)].append(ev)
            else:
                pa.widgets_out.append(ev)
        for fam, rx in OTHER_CALL:
            if rx.search(body_c):
                pa.loose.append(Ev(fam, "call", f"{FAMILY_LABEL[fam]} started by a page script"))
        if not calls and not CF7_V3.search(body_c):
            for fam, rx in ELEM_VENDOR:
                if rx.search(body_c):
                    pa.weak.add(fam)          # settings only: nothing on the page loads or draws it
    # preload links to CAPTCHA scripts
    for ln in soup.find_all("link"):
        rel = set(ln.get("rel") or [])
        if rel & {"preload", "modulepreload", "prefetch"}:
            fam = _src_family(str(ln.get("href") or ""), page_url, toks)
            if fam:
                add(Ev(fam, "script", f"{FAMILY_LABEL[fam]} script (preloaded)"), ln)
    # noscript fallbacks parsed as text (e.g. reCAPTCHA's <iframe src=.../fallback>)
    for ns in soup.find_all("noscript"):
        if ns.find(True):
            continue
        for src in re.findall(r"""src=["']([^"']+)""", ns.get_text(" ")):
            fam = _src_family(src, page_url, toks)
            if fam:
                add(Ev(fam, "widget", f"{FAMILY_LABEL[fam]} fallback frame"), ns)
    # markup: widgets, frames, answer / token fields, picture codes
    for tag in soup.find_all(True):
        ev = _elem_ev(tag, toks, page_url)
        if ev is not None:
            ev.el = tag
            add(ev, tag)
    # questions inside forms (maths / are you human / type the code)
    for f in pa.forms:
        q = _question_ev(f)
        if q is not None:
            pa.in_form[id(f)].append(q)
    # plugin-wide bindings
    for f in pa.forms:
        if pa.cf7_v3 and _is_cf7(f):
            pa.in_form[id(f)].append(Ev("recaptcha", "v3", "Contact Form 7 reCAPTCHA v3 (covers every CF7 form)"))
        if pa.gf_v3 and _is_gform(f):
            pa.in_form[id(f)].append(Ev("recaptcha", "v3", "Gravity Forms reCAPTCHA v3 (covers every Gravity form)"))
    if pa.cf7_v3 and not any(_is_cf7(f) for f in pa.forms):
        pa.loose.append(Ev("recaptcha", "call", "Contact Form 7 reCAPTCHA v3 switched on"))
    for g in live_globals or ():
        fam = {"grecaptcha": "recaptcha", "___grecaptcha_cfg": "recaptcha", "hcaptcha": "hcaptcha",
               "turnstile": "turnstile", "friendlyChallenge": "friendly_captcha", "mtcaptcha": "mtcaptcha",
               "mtcaptchaConfig": "mtcaptcha", "ArkoseEnforcement": "arkose", "arkoseLabsClientApi": "arkose",
               "initGeetest": "geetest"}.get(str(g).removeprefix("global:"))
        if fam:
            pa.loose.append(Ev(fam, "global", f"{FAMILY_LABEL[fam]} loaded in the browser"))
    return pa


def _fine(evs: list[Ev], pa: PageCaptcha) -> list[str]:
    """Evidence -> fine kinds (most demanding first)."""
    out: set[str] = set()
    rc = {e.hint for e in evs if e.family == "recaptcha"}
    if rc:
        if "checkbox" in rc or ("widget" in rc and "invisible" not in rc):
            out.add("recaptcha_v2_checkbox")
        elif "invisible" in rc:
            out.add("recaptcha_v2_invisible")
        elif rc & {"v3", "token"}:
            out.add("recaptcha_v2_invisible" if ("token" in rc and "v3" not in rc and pa.invisible_mode) else "recaptcha_v3")
        else:
            out.add("recaptcha_v3" if pa.v3_mode or pa.cf7_v3 or pa.gf_v3 else
                    "recaptcha_v2_invisible" if pa.invisible_mode else "recaptcha_v2_checkbox")
    for e in evs:
        if e.family == "hcaptcha":
            out.add("hcaptcha")
        elif e.family == "turnstile":
            out.add("turnstile")
        elif e.family == "friendly_captcha":
            out.add("friendly_captcha")
        elif e.family == "mtcaptcha" or (e.family == "captcha" and e.hint == "image"):
            out.add("text_image")
        elif e.family == "question":
            out.add({"math": "math_quiz", "quiz": "cf7_quiz"}.get(e.hint, "other"))
        elif e.family in ("arkose", "aws_waf", "geetest", "captcha"):
            out.add("other")
    return [k for k in DEMAND if k in out]


def effort_of(kind: str, families=()) -> str:
    if kind == "other" and set(families or ()) == {"question"}:
        return "type"                  # 'are you human? type yes' style question
    return EFFORT.get(kind, "unknown")


def decide(pa: PageCaptcha, form: Tag | None) -> dict:
    """-> {protected, kind, kinds, families, effort, ambiguous, evidence, elsewhere} for `form` (None: the whole page,
    for JS-only embeds the static HTML can't show)."""
    active = {e.family for lst in pa.in_form.values() for e in lst} | {e.family for e in pa.loose + pa.widgets_out}
    elsewhere: list[str] = [f"cookie banner lists {FAMILY_LABEL[f]} (not loaded)" for f in sorted(pa.consent - active)]
    elsewhere += [f"plugin settings mention {FAMILY_LABEL[f]}, nothing loads it"
                  for f in sorted(pa.weak - pa.consent - active)]
    if form is None:
        evs = [e for lst in pa.in_form.values() for e in lst] + pa.loose + pa.widgets_out
        return _result(evs, [], pa, elsewhere, ambiguous=False)
    ours = list(pa.in_form.get(id(form), []))
    others: dict[str, list[str]] = {}
    for f in pa.forms:
        if f is form:
            continue
        for e in pa.in_form.get(id(f), []):
            others.setdefault(e.family, [])
            lab = _label_form(f)
            if lab not in others[e.family]:
                others[e.family].append(lab)
    have = {e.family for e in ours}
    amb: list[Ev] = []
    for e in pa.widgets_out:                 # a widget outside every form: can't tell whose it is
        if e.family not in have and e.hint != "badge":
            amb.append(Ev(e.family, e.hint, f"{e.desc} outside the forms on the page"))
            have.add(e.family)
    for e in pa.loose:
        if e.family in have:
            continue
        if e.family in others:
            continue                          # explained: it belongs to another form
        amb.append(Ev(e.family, e.hint, f"{e.desc}, no other form on the page uses it"))
        have.add(e.family)
    if amb and not ours and pa.live_rc_clients == 0 and \
            all(e.family == "recaptcha" and e.hint in ("script", "global") for e in amb):
        # CONV1 (R1 round 5 R3, ~68 firms parked as 'reCAPTCHA script, no other form on the page uses it'): in the
        # LIVE page the script is only loaded - nothing calls it, draws it, adds its token field or badge, and Google's
        # own registry holds no reCAPTCHA client: it protects nothing on this page, so it isn't our form's CAPTCHA.
        # Anything more (a call, a widget, a badge, a token, an explicit / onload render the site may do later,
        # another vendor) stays a CAPTCHA, as before.
        elsewhere.insert(0, "reCAPTCHA script loaded, but nothing on this page uses it (no reCAPTCHA client)")
        amb = []
    for fam, labs in sorted(others.items()):
        if fam not in {e.family for e in ours + amb}:
            elsewhere.append(f"{FAMILY_LABEL.get(fam, fam)} belongs to {', '.join(labs[:2])}")
    return _result(ours + amb, ours, pa, elsewhere, ambiguous=bool(amb) and not ours)


def _result(evs: list[Ev], ours: list[Ev], pa: PageCaptcha, elsewhere: list[str], ambiguous: bool) -> dict:
    kinds = _fine(evs, pa)
    fams = sorted({e.family for e in evs})
    kind = kinds[0] if kinds else "none"
    mine = {id(e) for e in ours}
    ev_txt: list[str] = []
    for e in evs:
        t = e.desc if (id(e) not in mine or "form" in e.desc) else f"{e.desc} in the form"
        if t[:110] not in ev_txt:
            ev_txt.append(t[:110])
    return {"protected": bool(kinds), "kind": kind, "kinds": kinds, "families": fams if kinds else [],
            "effort": effort_of(kind, fams) if kinds else None, "ambiguous": bool(kinds) and ambiguous,
            "evidence": ev_txt[:8], "elsewhere": [x[:110] for x in elsewhere[:6]]}


def _pick(soup: BeautifulSoup, form) -> Tag | None:
    if form is None or isinstance(form, Tag):
        return form
    marked = soup.find(attrs={"data-lbcap": "1"})
    if marked is not None:
        return marked
    idx = form.get("index") if isinstance(form, dict) else form
    if idx is None:
        return None
    hit = soup.find(attrs={"data-lbf": str(idx)})
    if hit is not None:
        return hit
    forms = soup.find_all("form")
    return forms[int(idx)] if 0 <= int(idx) < len(forms) else None


def classify(page_or_html, form=None, own_domains=None, page_url: str = "", live_globals=None) -> dict:
    """page_or_html: HTML text, a BeautifulSoup, or a Playwright page (then `form` is the forms lane's form dict and
    the live DOM is read). form: a <form> Tag, the form's index on the page, the forms lane's form dict, or None
    (whole page). -> {protected, kind, kinds, families, effort, ambiguous, evidence, elsewhere}."""
    if not isinstance(page_or_html, (str, bytes, BeautifulSoup, Tag, type(None))) and hasattr(page_or_html, "frames"):
        return classify_live(page_or_html, form or {"frame": 0, "index": 0})
    soup = page_or_html if isinstance(page_or_html, BeautifulSoup) else BeautifulSoup(page_or_html or "", "lxml")
    f = _pick(soup, form)
    pa = analyse_page(soup, own_domains, page_url, live_globals)
    if f is not None and id(f) not in pa.in_form:       # a Tag from another parse of the same HTML
        f = None
    return decide(pa, f)


# ------------------------------------------------------------------------------------------------ the live DOM
SERIALIZE_JS = r"""
(idx) => {
  const KW = /captcha|recaptcha|turnstile|hcaptcha|frc-|friendly|wpcf7|sitekey|geetest|arkose|cookie|consent/i;
  const root = document.documentElement.cloneNode(true);
  const forms = root.querySelectorAll('form');
  const mine = idx !== null ? root.querySelector('[data-lbf="' + idx + '"]') : null;  // a form or a contact widget
  if (mine) mine.setAttribute('data-lbcap', '1');
  else if (idx !== null && idx >= 0 && idx < forms.length) forms[idx].setAttribute('data-lbcap', '1');
  root.querySelectorAll('style, svg, video, audio, picture, source, canvas').forEach(e => e.remove());
  root.querySelectorAll('img').forEach(e => {
    const s = (e.getAttribute('src') || '') + ' ' + (e.getAttribute('alt') || '') + ' ' +
              (typeof e.className === 'string' ? e.className : '') + ' ' + (e.id || '');
    if (!/captcha|securimage|siimage/i.test(s)) e.remove(); });
  root.querySelectorAll('script:not([src])').forEach(s => {
    const t = s.textContent || ''; if (!KW.test(t)) s.textContent = ''; else if (t.length > 40000) s.textContent = t.slice(0, 40000); });
  root.querySelectorAll('[style]').forEach(e => e.removeAttribute('style'));
  let html = root.outerHTML; if (html.length > 2500000) html = html.slice(0, 2500000);
  const w = window, globals = [];
  for (const k of ['grecaptcha', '___grecaptcha_cfg', 'hcaptcha', 'turnstile', 'friendlyChallenge', 'mtcaptcha',
                   'mtcaptchaConfig', 'ArkoseEnforcement', 'arkoseLabsClientApi', 'initGeetest'])
    try { if (w[k]) globals.push(k); } catch (e) {}
  let rc = null;                         // CONV1: reCAPTCHA clients Google's script has made on this page
  // only once Google's script has really run (a script held back or not loaded yet tells us nothing: stays a CAPTCHA)
  try { const cfg = w.___grecaptcha_cfg; rc = (cfg && w.grecaptcha) ? Object.keys(cfg.clients || {}).length : null; } catch (e) {}
  if (rc !== null && document.querySelector('.grecaptcha-badge, textarea[name="g-recaptcha-response"], iframe[src*="recaptcha"]'))
    rc = Math.max(rc, 1);
  return { html, url: location.href, globals, rc };
}
"""


def classify_live(page, form: dict) -> dict:
    """The live DOM of the form's own frame (widgets drawn by JavaScript, late scripts, window globals)."""
    frames = page.frames
    fi = int(form.get("frame", 0) or 0)
    fr = frames[fi] if 0 <= fi < len(frames) else page.main_frame
    r = fr.evaluate(SERIALIZE_JS, int(form.get("index", 0) or 0))
    soup = BeautifulSoup(r.get("html") or "", "lxml")
    f = soup.find(attrs={"data-lbcap": "1"})        # a <form>, or a contact widget's container (IMP6)
    pa = analyse_page(soup, {_host(r.get("url") or "")}, r.get("url") or "", r.get("globals") or [])
    rc = r.get("rc")
    pa.live_rc_clients = int(rc) if isinstance(rc, (int, float)) else None
    return decide(pa, f)


# CONV1 (review A3, 16 Dec): decide()'s 'reCAPTCHA script loaded, nothing on this page uses it' judges the page BEFORE
# Send. A site whose own external script makes an invisible reCAPTCHA in its submit handler (grecaptcha.render(...,
# {size: 'invisible'}) + execute()) shows nothing until Send is pressed. So while we press Send we watch, read-only: a
# reCAPTCHA client that appears, or a request a CAPTCHA makes for a token or a challenge (reCAPTCHA reload /
# userverify / anchor / bframe, hCaptcha getcaptcha / checkcaptcha, Turnstile's challenge platform). Either one: the
# form IS a CAPTCHA form - never counted as accepted, never pressed again, never retried (submit._submit / _process).
CAPTCHA_REQ = re.compile(r"/recaptcha/(?:api2|enterprise)/(?:reload|userverify|anchor|bframe|clr)\b|"
                         r"hcaptcha\.com/(?:getcaptcha|checkcaptcha|checksiteconfig)|"
                         r"challenges\.cloudflare\.com/cdn-cgi/challenge-platform", re.I)
RC_CLIENTS_JS = ("() => { try { const c = window.___grecaptcha_cfg; return c && c.clients ? "
                 "Object.keys(c.clients).length : 0; } catch (e) { return 0; } }")


class SendWatch:
    """Armed right before Send: what CAPTCHA, if any, ran on the page from the first press on (ran()).
    CONV1 (review S4): 'their page moved on' means a NEW DOCUMENT in the main frame or the form's frame - never a
    same-document navigation (a #hash change or history.pushState, which Playwright also reports as framenavigated):
    a submit handler that does either before its reCAPTCHA would otherwise hide that CAPTCHA. Each watched frame's
    document carries a mark set at arming; a frame still holding it never moved. A frame that lost it moved at its
    navigation that committed the new document (in the main frame: the last navigation before the new document's
    DOMContentLoaded)."""

    MARK_JS = "t => { window.__lbSendDoc = t; return true; }"
    SAME_JS = "t => window.__lbSendDoc === t"

    def __init__(self, page, form: dict):
        import time as _t
        self._now = _t.monotonic
        self.page, self.form = page, form
        self.hits: list[tuple[float, str]] = []
        self.navs: list[tuple[float, str]] = []      # (when, 'main' | 'form') every framenavigated of those frames
        self.dcls: list[float] = []                  # the main frame's new documents (DOMContentLoaded)
        self.token = f"lb{id(self)}-{int(self._now() * 1000)}"
        self.rc0 = self._clients()
        try:
            fi = int(form.get("frame", 0) or 0)
            self._form_frame = page.frames[fi] if 0 <= fi < len(page.frames) else page.main_frame
        except Exception:
            self._form_frame = None
        for fr in self._frames():
            try:
                fr.evaluate(self.MARK_JS, self.token)
            except Exception:
                pass
        self._fn, self._nav, self._dcl = self._on_request, self._on_nav, self._on_dcl
        try:
            page.on("request", self._fn)
            page.on("framenavigated", self._nav)
            page.on("domcontentloaded", self._dcl)
        except Exception:
            self._fn = self._nav = self._dcl = None

    def _frames(self) -> list:
        try:
            out = [self.page.main_frame]
            fi = int(self.form.get("frame", 0) or 0)
            if 0 <= fi < len(self.page.frames) and self.page.frames[fi] is not self.page.main_frame:
                out.append(self.page.frames[fi])
            return out
        except Exception:
            return []

    def _clients(self) -> int:
        n = 0
        for fr in self._frames():
            try:
                n += int(fr.evaluate(RC_CLIENTS_JS) or 0)
            except Exception:
                continue
        return n

    def _on_request(self, req) -> None:
        try:
            u = req.url or ""
        except Exception:
            return
        if CAPTCHA_REQ.search(u):
            self.hits.append((self._now(), urlparse(u).netloc + urlparse(u).path[-60:]))

    def _on_nav(self, frame) -> None:
        try:
            if frame is self.page.main_frame:
                self.navs.append((self._now(), "main"))
            elif frame is self._form_frame:
                self.navs.append((self._now(), "form"))
        except Exception:
            return

    def _on_dcl(self, *_a) -> None:
        self.dcls.append(self._now())

    def moved(self, since: float) -> float | None:
        """When the page we pressed Send on gave way to another document (None: it never did)."""
        out = None
        frames = [("main", self.page.main_frame)]
        if self._form_frame is not None and self._form_frame is not self.page.main_frame:
            frames.append(("form", self._form_frame))
        for which, fr in frames:
            try:
                same = bool(fr.evaluate(self.SAME_JS, self.token))
            except Exception:
                same = False                         # detached / mid-navigation: not the document we armed
            if same:
                continue                             # only same-document navigations (#hash, pushState), if any
            navs = [t for t, w in self.navs if w == which and t >= since]
            if not navs:
                continue
            t = navs[-1]
            if which == "main":
                dcl = min((d for d in self.dcls if d >= navs[0]), default=None)
                before = [n for n in navs if dcl is None or n <= dcl]
                t = before[-1] if before else navs[0]
            out = t if out is None else min(out, t)
        return out

    def ran(self, since: float | None) -> str:
        """'' when no CAPTCHA ran from `since` (the first press of Send) on; else what ran, in plain words. Only on
        the page we pressed Send on: once it has moved on to another document (their thank-you page), what that next
        page loads - say a newsletter box with its own reCAPTCHA - is not our form's."""
        if since is None:
            return ""
        moved = self.moved(since)
        out = []
        hits = [u for t, u in self.hits if t >= since and (moved is None or t < moved)]
        if hits:
            out.append(f"a CAPTCHA request went out ({hits[0]})")
        if moved is None:
            rc1 = self._clients()
            if rc1 > self.rc0:
                out.append(f"a reCAPTCHA client appeared ({self.rc0} -> {rc1})")
        return "; ".join(out)

    def stop(self) -> None:
        for ev, fn in (("request", self._fn), ("framenavigated", self._nav), ("domcontentloaded", self._dcl)):
            if fn is not None:
                try:
                    self.page.remove_listener(ev, fn)
                except Exception:
                    pass
        self._fn = self._nav = self._dcl = None


def live_signals(page, form: dict) -> list[str]:
    """Drop-in for browser.captcha_live(page) in the forms lane: only CAPTCHAs that protect OUR form (or that no other
    form explains) count. On any error, falls back to the page-wide check (conservative)."""
    try:
        r = classify_live(page, form)
    except Exception:
        from . import browser as B
        return B.captcha_live(page)
    return [("page:" if r.get("ambiguous") else "form:") + e for e in r["evidence"]] if r["protected"] else []


# ------------------------------------------------------------------------------------------------ notes helpers
def note_fields(res: dict | None) -> dict:
    """The keys stored in firms.form_notes (next to the old 'captcha' / 'captcha_kind' / 'captcha_signals')."""
    if not res:
        return {}
    out = {"captcha_type": res["kind"], "captcha_effort": res.get("effort"),
           "captcha_evidence": list(res.get("evidence") or [])[:4]}
    if res.get("elsewhere"):
        out["captcha_elsewhere"] = list(res["elsewhere"])[:3]
    if res.get("ambiguous"):
        out["captcha_ambiguous"] = True
    return out


def kind_from_signals(signals) -> str:
    """Old notes (no captcha_type): best guess from the stored signals / family names."""
    s = " ".join(str(x) for x in (signals or [])).lower()
    if not s:
        return "other"
    if "field:" in s or "question" in s:
        return "math_quiz" if MATH.search(s) else ("text_image" if CODE_Q.search(s) or "captcha" in s.split("field:")[-1]
                                                   else "other")
    if "hcaptcha" in s or "h-captcha" in s:
        return "hcaptcha"
    if "turnstile" in s:
        return "turnstile"
    if "friendly" in s or "frc-" in s:
        return "friendly_captcha"
    if "recaptcha" in s:
        if "invisible" in s:
            return "recaptcha_v2_invisible"
        if "render=" in s and "render=explicit" not in s and "render=onload" not in s or "execute" in s or "v3" in s:
            return "recaptcha_v3"
        return "recaptcha_v2_checkbox"       # api.js without render=<key>: a tick box (the common case)
    if "mtcaptcha" in s or "securimage" in s or "wpcf7-captcha" in s:
        return "text_image"
    return "other"


def notes_kind(notes: dict | None) -> tuple[str, str]:
    """(kind, effort) for a firm's form notes - for the assist queue (agent 14) and the PC helper (agent 15)."""
    n = notes or {}
    if not n.get("captcha"):
        return "none", ""
    k = n.get("captcha_type")
    if not k or k == "none":
        k = kind_from_signals(list(n.get("captcha_signals") or []) + list(n.get("captcha_kind") or []))
    fams = n.get("captcha_kind") or []
    return k, n.get("captcha_effort") or effort_of(k, fams)


def easiest_first(notes: dict | None) -> tuple[int, int]:
    """Sort key: 'just press Send' first, then one tick, then typing, then unknown."""
    k, eff = notes_kind(notes)
    return EFFORT_RANK.get(eff, 3), DEMAND.index(k) * -1 if k in DEMAND else 0
