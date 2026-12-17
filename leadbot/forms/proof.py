"""Did the form really reach them? Hard evidence per form send, and proof pictures Ray can read on a phone.

Evidence, best first (messages.proof_level):
  email       - their system emailed us back (auto-reply / out-of-office / a real reply) within 72 h (replies.py)
  server      - the site's server or form plugin said it was accepted: Contact Form 7 'mail_sent', Elementor /
                WPForms / Ninja Forms {success: true}, HubSpot / Formspree / Wix / Squarespace 2xx, any JSON
                {success|ok: true}; or a form builder's own confirmation box (it only shows on the server's yes)
  page        - new thank-you wording next to the form (or a thank-you page after a redirect)
  unconfirmed - only weak signs: the form emptied, we left the page, it disappeared, or the server took the POST
                (HTTP 200) without saying more. Counts and rotates like a send, but may not have arrived.
  failed      - the site said no (CF7 spam / mail_failed / validation_failed, {success: false}, HTTP 4xx/5xx...)

Network evidence comes from the responses the browser saw after the click (all frames). Only a short summary is
kept (endpoint kind, HTTP status, parsed status). Request bodies (our message) and cookies are never stored.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from urllib.parse import parse_qs, unquote_plus, urlparse

from ..proof_words import ICON, LEVELS, RANK, caption, level_of  # noqa: F401  (one place for Ray's words)

# 'thank you' and friends count wherever they newly appear on the page; the weak words only next to the form
STRONG = re.compile(r"thank\s*(?:you|s)\b|has\s+been\s+(?:sent|received|submitted)|was\s+(?:sent|received)|"
                    r"message\s+sent|be\s+in\s+touch|get\s+back\s+to\s+you|we(?:'ve|\s+have)\s+received|"
                    r"received\s+your", re.I)
WEAK = re.compile(r"\breceived\b|successful(?:ly)?|\bsuccess\b|\bsubmitted\b|\bsent\b", re.I)
ERROR = re.compile(r"\berror\b|\binvalid\b|is\s+required|required\s+field|please\s+(?:fill|complete|enter|check|correct|"
                   r"accept|agree|tick|select|choose|provide|confirm)|enter\s+a\s+valid|(?:is\s+)?not\s+(?:a\s+)?valid|"
                   r"you\s+must\s+(?:accept|agree|enter|provide|complete|select|tick)|must\s+be\s+(?:a\s+)?valid|"
                   r"failed\s+to\s+send|could\s+not\s+be\s+sent|couldn't\s+be\s+sent|was\s+a\s+problem|try\s+again|"
                   # INV1 (live 15 Dec, aeonproperty): 'Online enquiries are not available yet. No message has been sent.'
                   r"(?:enquiries|submissions|messages|forms?|this\s+form)\s+(?:are|is)\s+(?:currently\s+)?(?:not|no\s+longer)\s+"
                   r"(?:yet\s+)?(?:available|accepted|active|enabled|working)|no\s+message\s+(?:has\s+been|was)\s+sent|"
                   r"(?:has|have|was|were)\s+not\s+been\s+sent|wasn't\s+sent|not\s+(?:been\s+)?(?:sent|submitted|delivered)\b|"
                   # BUG1 (live 16 Dec #403): FormSubmit's 'This form needs Activation' page - nothing was delivered
                   r"form\s+needs\s+activation|activate\s+form",
                   re.I)

# cookie / consent banners: their text never counts, and they are hidden for the proof picture
CONSENT_SEL = ", ".join((
    "[id*='cookie' i]", "[class*='cookie' i]", "[id*='consent' i]", "[class*='consent' i]", "[id*='gdpr' i]",
    "[class*='gdpr' i]", "#onetrust-banner-sdk", "#onetrust-consent-sdk", "#CybotCookiebotDialog", "[id^='cmplz-']",
    "[class*='cmplz-cookiebanner' i]", ".cky-consent-container", ".cc-window", "#cookie-law-info-bar", "#moove_gdpr_cookie_info_bar",
    "[aria-label*='cookie' i]", "[class*='iubenda' i]", "#usercentrics-root", "[class*='osano' i]", "[id*='didomi' i]",
    "[class*='termly' i]", "#truste-consent-track", "[class*='qc-cmp' i]", "[id*='borlabs' i]"))

# BUG2 (live 15-16 Dec: boxfreshliving, nesteggrentals, brenroseproperty, seekerestates, norvex): their form's own
# failure words, missed before -> reported as 'Send did nothing / form unchanged' (kept apart from the list above)
ERROR = re.compile(ERROR.pattern + r"|something\s+went\s+wrong|please\s+fix\s+the\s+following|"
                   r"(?:did\s*n[o']t|did\s+not)\s+(?:send|go\s+through)|"
                   r"(?:could\s*n[o']t|could\s+not|unable\s+to)\s+send\s+(?:your|the|this)\s+(?:message|enquiry|form|request)|"
                   # noorfire tiles: "Choose what you need, or 'Advice required'."
                   r"choose\s+(?:at\s+least\s+one|one\s+or\s+more|what\s+you\s+need)|select\s+at\s+least\s+one|"
                   # CONV1 (live 16 Dec #780 alixproperty 'Failed to fetch' under the form, #571 mosslondonlettings
                   # 'Sorry we are unable to complete your request'): their page saying its own request failed
                   r"failed\s+to\s+fetch|networkerror\s+when\s+attempting|"
                   # FORMS-SPEED 17 Dec (live #914 lion-insurance: their server sent the form back with 'Please
                   # indicate the type of cover you are looking for.' - logged 'not sure: form disappeared')
                   r"please\s+indicate\b|"
                   r"unable\s+to\s+(?:complete|process|submit)\s+(?:your|the|this)\s+(?:request|enquiry|message|form|submission)",
                   re.I)

# ---------------------------------------------------------------- the network side
# hosts/paths that are never the form: analytics, ads, chat, consent tools, CAPTCHA scripts, WordPress noise
NOT_FORM = re.compile(
    r"google-analytics|googletagmanager|doubleclick|googlesyndication|googleadservices|google\.[a-z.]+/(?:pagead|ccm|"
    r"g/collect|ads)|facebook\.(?:com|net)|fbcdn|connect\.facebook|hotjar|clarity\.ms|segment\.(?:io|com)|mixpanel|"
    r"sentry|newrelic|nr-data|cloudflareinsights|/cdn-cgi/(?:rum|challenge)|stats\.wp\.com|pixel|bat\.bing|"
    r"linkedin\.com/(?:px|li)|snap\.licdn|matomo|piwik|plausible|fullstory|heapanalytics|intercom|tawk\.to|livechat|"
    r"zendesk|zopim|crisp\.chat|drift\.com|tiktok|pinterest|twitter\.com/i|analytics|cookie|consent|onetrust|cookiebot|"
    r"usercentrics|recaptcha|hcaptcha|turnstile|gstatic|/collect\b|/track(?:ing)?\b|/beacon\b|/log(?:s|ging)?\b|"
    r"/events?\b|/metrics\b|/rum\b|heartbeat|wc-ajax=get_refreshed_fragments|wp-json/wp/v2|/wp-cron\.php|"
    # BUG1: click/page-view trackers that POST on every click - never our message leaving for their form
    r"posthog|amplitude|umami|vercel-insights|/_vercel/(?:insights|speed-insights)|statsig|featuregates|"
    r"logrocket|smartlook|mouseflow|luckyorange|crazyegg|browser-intake|bugsnag|datadoghq|m\.stripe\.com|"
    r"r\.stripe\.com|firestore\.googleapis\.com/.*/listen/channel|/web-vitals|/vitals\b|"
    # ENH-B3 17 Dec (live resadore.com, a Framer site): Framer's own page-view counter, never the form
    r"events\.framer\.com", re.I)
# resource types that are never a form's own request (sendBeacon pings, images, scripts ...): BUG1
QUIET_TYPES = ("ping", "image", "stylesheet", "font", "script", "media", "manifest", "texttrack")
# third-party form services (other hosts are ignored unless they are one of these)
FORM_HOSTS = re.compile(r"hsforms\.(?:com|net)|hubspot\.com|hubapi\.com|formspree\.io|jotform\.com|wix(?:apps|site)?\.|"
                        r"docs\.google\.com|forms\.office\.com|forms\.microsoft\.com|"
                        r"squarespace\.com|netlify|typeform\.com|zoho(?:public)?\.|forms\.zoho|123formbuilder|"
                        r"cognitoforms|formstack|paperform|tally\.so|basin\.|getform\.io|formsubmit\.co|formcarry|"
                        r"web3forms|staticforms|kwesforms|formbold|(?:^|\.)webflow\.com|"
                        # ENH-B3 17 Dec: Framer's form endpoint (live resadore.com: HTTP 201 not seen -> 'failed' ->
                        # sent again), EmailJS (live 412s ignored -> 'form unchanged'), Formspark
                        r"(?:^|\.)api\.framer\.com|(?:^|\.)emailjs\.com|submit-form\.com|"
                        # FORMRATE1 17 Dec (live krisleakdetection.co.uk: a thank-you, then a POST to LeadConnector /
                        # GoHighLevel answered 200 - judged 'nothing left' and tried again): GoHighLevel's forms
                        r"(?:^|\.)leadconnectorhq\.com|(?:^|\.)msgsndr\.com", re.I)
# BUG1 (16 Dec: 13 of 45 'thank-you on the page' proofs didn't say WHAT took the message): what our details look like
# in a request body - our email (net.email) or 'constfix' (our name, company, website and signature all carry it)
OUR_MARK = "constfix"
# who answered the request that carried our message: a form service by its host (or path / server name), else the
# firm's own site, else the other host itself
CARRIERS = (
    (r"(?:^|\.)api\.framer\.com", "Framer forms"),
    (r"formspree\.io", "Formspree"), (r"getform\.io", "Getform"), (r"hsforms\.|hubspot\.com|hubapi\.com", "HubSpot"),
    (r"jotform", "Jotform"), (r"usebasin\.com|(?:^|\.)basin\.", "Basin"), (r"formsubmit\.co", "FormSubmit"),
    (r"docs\.google\.com", "Google Forms"), (r"script\.google\.com", "Google Apps Script"),
    (r"web3forms", "Web3Forms"), (r"emailjs", "EmailJS"), (r"formcarry", "Formcarry"), (r"staticforms", "Static Forms"),
    (r"kwesforms", "KwesForms"), (r"formbold", "FormBold"), (r"cognitoforms", "Cognito Forms"),
    (r"typeform", "Typeform"), (r"(?:^|\.)webflow\.com", "Webflow"), (r"squarespace", "Squarespace"),
    (r"zoho", "Zoho Forms"), (r"123formbuilder", "123FormBuilder"), (r"formstack", "Formstack"),
    (r"paperform", "Paperform"), (r"tally\.so", "Tally"), (r"submit-form\.com", "Formspark"),
    (r"hooks\.zapier\.com", "Zapier"), (r"hook\.[\w.]*make\.com|integromat", "Make"), (r"supabase\.co", "Supabase"),
    (r"airtable", "Airtable"), (r"forms\.office\.com|forms\.microsoft", "Microsoft Forms"),
    (r"wix(?:apps|site)?\.|/_api/(?:wix-forms|form-submission-service|forms-submission)/", "Wix forms"),
    (r"/api/form/formsubmission|/api/form-submission", "Squarespace"))


def carrier_name(url: str, page_host: str, server: str = "") -> str:
    """'Formspree' / 'Netlify Forms' / 'Wix forms' ... / 'their site' / the other host."""
    p = urlparse(url or "")
    host, path = (p.hostname or "").lower(), (p.path or "").lower()
    for rx, name in CARRIERS:
        if re.search(rx, host) or (name in ("Wix forms", "Squarespace") and re.search(rx, path)):
            return name
    if page_host and base_domain(host) == base_domain(page_host):
        return "Netlify Forms" if "netlify" in (server or "").lower() else "their site"
    return host.removeprefix("www.") or "another site"


STATIC_PAGE = re.compile(r"\.(?:s?html?|txt)$", re.I)
AJAX_FORM_ACTION = re.compile(r"form|submit|send|contact|enquir|inquir|entr(?:y|ies)|message|lead", re.I)
KNOWN_AJAX = {"elementor_pro_forms_send_form": "Elementor", "wpforms_submit": "WPForms", "nf_ajax_submit": "Ninja Forms",
              "frm_entries_create": "Formidable", "fluentform_submit": "Fluent Forms",
              "forminator_submit_form_custom-forms": "Forminator", "happyforms_message": "HappyForms",
              "everest_forms_ajax_form_submission": "Everest Forms", "wpcf7_submit": "Contact Form 7"}
CF7_PATH = re.compile(r"contact-form-7/v\d+/contact-forms/\d+/feedback", re.I)
GF_PATH = re.compile(r"/gf/v2/forms/\d+/submissions", re.I)
CF7_REJECT = {"spam": "the site's spam filter rejected it",
              "mail_failed": "the site's own email is broken – they never got it",
              "validation_failed": "the site said a field was wrong",
              "acceptance_missing": "a required tick box wasn't ticked",
              "aborted": "the site stopped it"}
SECOND_LEVEL = {"co", "org", "ac", "gov", "ltd", "plc", "net", "me", "sch", "nhs", "police", "com"}


def base_domain(host: str) -> str:
    parts = (host or "").lower().removeprefix("www.").split(".")
    if len(parts) >= 3 and parts[-2] in SECOND_LEVEL and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def _short(s, n: int = 60) -> str:
    return " ".join(str(s or "").split())[:n]


def _msg_of(d) -> str:
    """A short human message out of a JSON error answer."""
    if isinstance(d, dict):
        for k in ("message", "msg", "error", "errors", "data", "detail", "response"):
            v = d.get(k)
            if isinstance(v, str) and v.strip():
                return re.sub(r"<[^>]+>", " ", v)
            if isinstance(v, (dict, list)) and v:
                m = _msg_of(v)
                if m:
                    return m
    if isinstance(d, list):
        for x in d:
            m = _msg_of(x) if isinstance(x, (dict, list)) else (x if isinstance(x, str) else "")
            if m:
                return m
    return ""


def _yes(v) -> bool:
    """A JSON 'true' - some services answer the string "true" (FormSubmit's AJAX endpoint does)."""
    return v is True or (isinstance(v, str) and v.strip().lower() == "true")


def _no(v) -> bool:
    return v is False or (isinstance(v, str) and v.strip().lower() == "false")


# BUG1 (live 16 Dec #403 leawayservices, FormSubmit 'Check Your Email - This form needs Activation'): a form service
# that holds the message until the site owner activates the form, or asks a human check first, has NOT delivered it
SVC_HOLD = re.compile(r"needs?\s+activation|activate\s+(?:this\s+|your\s+|the\s+)?form|not\s+(?:yet\s+)?(?:been\s+)?"
                      r"activated|form\s+(?:is\s+)?(?:not\s+active|inactive|disabled|suspended)|"
                      r"confirm\s+(?:this|your)\s+form\b", re.I)
SVC_CAPTCHA = re.compile(r"captcha|verify\s+(?:that\s+)?you(?:'re|\s+are)\s+(?:a\s+)?human|not\s+a\s+robot", re.I)
SVC_THANKS = re.compile(r"thank|success|submitted|received|has\s+been\s+sent", re.I)


def _plain(body: str | None) -> str:
    """Visible words of an HTML answer (scripts / styles / tags dropped), short."""
    s = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", body or "")
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    return " ".join(s.split())[:3000]


def _json(body: str | None):
    if not body:
        return None
    s = body.strip()
    if not s or s[0] not in "{[":
        return None
    try:
        return json.loads(s[:200_000])
    except ValueError:
        return None


def cf7_invalid_fields(items, echo: str = "") -> list[dict]:
    """Contact Form 7's REST 'invalid_fields' -> [{'field': box name, 'message': CF7's own words}]. Newer CF7 gives
    'field'; older ones only 'into' ('span.wpcf7-form-control-wrap.your-email' or '...[data-name="your-email"]')."""
    out = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        name = str(it.get("field") or "")
        if not name:
            m = re.search(r'data-name=["\']?([\w-]+)|wpcf7-form-control-wrap\.([\w-]+)', str(it.get("into") or ""))
            name = (m.group(1) or m.group(2)) if m else ""
        msg = _no_echo(_short(str(it.get("message") or ""), 60), echo)
        if name or msg:
            out.append({"field": name[:40], "message": msg})
    return out


def _ajax_action(post_data: str | None) -> str:
    """The admin-ajax 'action' name only (the rest of the request - our message - is never kept)."""
    if not post_data:
        return ""
    m = re.search(r"(?:^|&)action=([\w-]{1,80})", post_data) or \
        re.search(r'name="action"\r?\n\r?\n([\w-]{1,80})', post_data)
    return m.group(1) if m else ""


def _no_echo(m: str, echo: str) -> str:
    """A site's message that repeats what we typed (our message, name...) is dropped: request bodies are never kept."""
    if not m or not echo:
        return m
    low = " ".join(echo.lower().split())
    probe = " ".join(m.lower().split())
    return "" if (probe[:25] in low or any(w in low for w in re.findall(r"\S{12,}", probe))) else m


def classify_response(url: str, method: str, status: int, ctype: str, body: str | None, *, action: str = "",
                      page_host: str = "", rtype: str = "xhr", location: str = "", echo: str = "") -> dict | None:
    """One response seen after the click -> {kind, verdict: accept|reject|posted, strong: bool, note} or None when it
    is not the form (analytics, a GET, another site). 'strong' rejects come from a recognised form endpoint and
    override anything the page shows; weak ones (a bare HTTP error) only count when nothing else says 'sent'."""
    if (method or "").upper() not in ("POST", "PUT", "PATCH"):
        return None
    p = urlparse(url)
    host = (p.hostname or "").lower()
    if NOT_FORM.search(host + p.path + "?" + p.query):
        return None
    same = bool(page_host) and base_domain(host) == base_domain(page_host)
    if not same and not FORM_HOSTS.search(host):
        return None
    full = p.path + "?" + p.query
    d = _json(body) if ("json" in (ctype or "") or (body or "").lstrip()[:1] in ("{", "[")) else None
    http_bad = status >= 400
    code = _short(d.get("code"), 40) if isinstance(d, dict) and isinstance(d.get("code"), str) else ""

    def out(kind, verdict, note, strong=False):
        return {"kind": kind, "verdict": verdict, "strong": strong, "status": status, "note": _short(note, 90),
                **({"code": code} if code else {})}

    def said(x) -> str:                       # the site's own words from a JSON answer, never an echo of ours
        return _no_echo(_short(_msg_of(x), 60), echo)

    if CF7_PATH.search(full) or "contact-form-7" in full and "feedback" in full:
        st = str((d or {}).get("status") or "") if isinstance(d, dict) else ""
        if st == "mail_sent":
            return out("cf7", "accept", "Contact Form 7: mail_sent")
        if st == "validation_failed" and isinstance(d, dict) and d.get("invalid_fields"):
            # BUG2 (live 16 Dec nriglobalservices, avanton: 'a field was wrong' - but which?): CF7 names each box
            fields = cf7_invalid_fields(d.get("invalid_fields"), echo)
            if fields:
                f0 = fields[0]
                r = out("cf7", "reject", "", True)
                r["note"] = (f"{CF7_REJECT[st]} (Contact Form 7: {f0['field'] or 'a box'}"
                             + (f" '{f0['message']}'" if f0["message"] else "") + ")")[:160]   # whole words, for Ray
                r["fields"] = fields[:5]
                return r
        if st in CF7_REJECT:
            return out("cf7", "reject", f"{CF7_REJECT[st]} (Contact Form 7: {st})", True)
        if http_bad:
            return out("cf7", "reject", f"the site's server refused it (Contact Form 7, HTTP {status})", True)
        return out("cf7", "posted", f"Contact Form 7: HTTP {status} {st or 'no status'}")
    if p.path.endswith("admin-ajax.php") or "wc-ajax=" in p.query:
        if not action or not AJAX_FORM_ACTION.search(action):
            return None                                    # some other WordPress call
        name = KNOWN_AJAX.get(action, "WordPress form")
        if isinstance(d, dict):
            if d.get("success") is True:
                return out("ajax", "accept", f"{name}: success")
            if d.get("success") is False:
                m = said(d.get("data")) or said(d)
                return out("ajax", "reject", f"the site said no ({name}" + (f": '{m}')" if m else ")"), True)
            errs = d.get("errors")
            if name == "Ninja Forms" and "errors" in d:
                if errs:
                    return out("ajax", "reject", f"the site said no (Ninja Forms: '{said(errs)}')", True)
                return out("ajax", "accept", "Ninja Forms: accepted")
            if errs:
                return out("ajax", "reject", f"the site said no ({name}: '{said(errs)}')", True)
        if http_bad:
            return out("ajax", "reject", f"the site's server refused it ({name}, HTTP {status})", True)
        return out("ajax", "posted", f"{name}: HTTP {status}")
    if GF_PATH.search(full):
        if isinstance(d, dict) and d.get("is_valid") is True:
            return out("gravity", "accept", "Gravity Forms: accepted")
        if isinstance(d, dict) and d.get("is_valid") is False:
            return out("gravity", "reject", "the site said a field was wrong (Gravity Forms)", True)
        return out("gravity", "reject" if http_bad else "posted", f"Gravity Forms: HTTP {status}", http_bad)
    for rx, name in ((r"hsforms\.|hubspot\.com|hubapi\.com", "HubSpot"), (r"formspree\.io", "Formspree"),
                     (r"formsubmit\.co", "FormSubmit"),
                     (r"getform\.io|formcarry|web3forms|staticforms|basin\.|kwesforms|formbold|submit-form\.com",
                      "form service")):
        if re.search(rx, host):
            words = (_msg_of(d) if d is not None else _plain(body)) or ""
            if SVC_HOLD.search(words):        # BUG1: held until the owner activates it - never reached them
                return out("formsvc", "reject", f"their form service ({name}) isn't switched on yet: it holds messages "
                                                "until the site owner activates it, so it never reached them", True)
            if d is None and body and SVC_CAPTCHA.search(words) and not SVC_THANKS.search(words):
                return out("formsvc", "reject", f"CAPTCHA refused: their form service ({name}) asks a human check "
                                                "before it passes the message on", True)
            if http_bad or (isinstance(d, dict) and (_no(d.get("ok")) or _no(d.get("success")) or d.get("errors"))):
                m = said(d) if d else ""
                return out(name.lower(), "reject", f"{name} refused it (HTTP {status}" + (f": '{m}')" if m else ")"), True)
            return out(name.lower(), "accept", f"{name}: accepted (HTTP {status})")
    if host == "api.framer.com" or host.endswith(".api.framer.com"):   # ENH-B3: Framer's own form endpoint
        if not re.search(r"form|submit", p.path, re.I):
            return None                                    # another Framer call, not the form
        if http_bad or (isinstance(d, dict) and (_no(d.get("success")) or _no(d.get("ok")) or d.get("errors")
                                                 or d.get("error") not in (None, False, "", 0))):
            m = said(d) if d else ""
            return out("framer", "reject", f"Framer forms refused it (HTTP {status}" + (f": '{m}')" if m else ")"),
                       True)
        return out("framer", "accept", f"Framer forms: accepted (HTTP {status})")
    if host.endswith("emailjs.com"):                       # ENH-B3: EmailJS answers 'OK' (200) or its refusal (4xx)
        if http_bad:
            m = _no_echo(_short(_plain(body) or "", 60), echo) if body else ""
            return out("emailjs", "reject", f"EmailJS refused it (HTTP {status}" + (f": '{m}')" if m else ")"), True)
        return out("emailjs", "accept", f"EmailJS: accepted (HTTP {status})")
    if host.endswith("webflow.com") and "/form" in p.path:      # BUG1: Webflow's own form endpoint (its sites post here)
        if isinstance(d, dict) and not http_bad and d.get("code") in (200, "200"):    # what webflow.js itself checks
            return out("webflow", "accept", "Webflow forms: accepted")
        if http_bad or isinstance(d, dict):
            return out("webflow", "reject", f"Webflow forms refused it (HTTP {status})", True)
        return out("webflow", "posted", f"Webflow forms: HTTP {status}")
    if "/_api/wix-forms/" in p.path or "/_api/form-submission-service/" in p.path or "/_api/forms-submission" in p.path:
        return out("wix", "reject" if http_bad else "accept", f"Wix forms: HTTP {status}", http_bad)
    if re.search(r"/api/form/FormSubmission|/api/form-submission", p.path, re.I) or "squarespace.com" in host:
        return out("squarespace", "reject" if http_bad else "accept", f"Squarespace: HTTP {status}", http_bad)
    if "jotform.com" in host:
        return out("jotform", "reject" if http_bad else "posted", f"Jotform: HTTP {status}")
    if isinstance(d, dict):                                 # any JSON answer that says yes or no
        st = str(d.get("status") or d.get("result") or "").lower()
        if SVC_HOLD.search(said(d) or ""):
            return out("json", "reject", f"the site said no: '{said(d)}'", True)
        if (_yes(d.get("success")) or _yes(d.get("ok")) or _yes(d.get("sent")) or
                st in ("success", "ok", "sent", "mail_sent", "submitted", "received")) and not http_bad:
            return out("json", "accept", f"server said OK (HTTP {status})")
        if _no(d.get("success")) or _no(d.get("ok")) or st in ("error", "fail", "failed", "spam", "invalid") \
                or d.get("errors") or (d.get("error") not in (None, False, "", 0)):
            m = said(d)
            return out("json", "reject", "the site said no" + (f": '{m}'" if m else f" (HTTP {status})"), True)
    if http_bad:
        if status >= 500:
            return out("http", "reject", f"their site had an error (HTTP {status})")
        return out("http", "reject", f"the site's server refused it (HTTP {status})")
    where = f" → {urlparse(location).path or '/'}" if location else ""
    what = "the page" if rtype == "document" else "the site"
    return out("http", "posted", f"{what} took the form (HTTP {status}{where})")


# BUG2 (live 15-16 Dec, 13 of ~45 'Send did nothing' failures: dreamsupportsolutions, crestgrovelennox, lysara,
# pulat, tuxestates, anpfire, safetyvaultsolutions, nationalbuildingconsultants, mcrosesolutions...): a 'form' whose
# Send only opens the visitor's own email program (mailto:) or WhatsApp. Nothing goes to their website, so it can
# never be sent by a browser - it was pressed, waited on for 35-75 s, retyped and reported as 'form unchanged'.
WHATSAPP_HOST = re.compile(r"(?:^|\.)(?:wa\.me|whatsapp\.com|whatsapp\.net)$", re.I)


def composer_of(url: str) -> tuple[str, str] | None:
    """A navigation that only opens an app on the visitor's device -> ('email', their address) | ('whatsapp', '')."""
    try:
        u = urlparse(url or "")
    except Exception:
        return None
    scheme = (u.scheme or "").lower()
    if scheme == "mailto":
        addr = unquote_plus(u.path or "").split(",")[0].strip().lower()
        return "email", addr if re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", addr) else ""
    if scheme == "whatsapp" or (scheme in ("http", "https") and WHATSAPP_HOST.search(u.hostname or "")):
        return "whatsapp", ""
    return None


def _email_forms(email: str) -> tuple[str, ...]:
    e = (email or "").lower()
    return (e, e.replace("@", "%40"), e.replace("@", "\\u0040")) if e else ()


_VALUE_START = ("", "=", '"', "'", "\n", ">", ":", "[")
_VALUE_END = ("", "&", '"', "'", "\r", "\n", "<", ",", ";", "}", "]", "\\")
# the same marks URL-encoded (a JSON object sent inside one form field: data=%7B%22email%22%3A%22...%22%7D)
_PCT_START = ("%22", "%27", "%3a", "%3d", "%0a", "%3e", "%5b")
_PCT_END = ("%22", "%27", "%26", "%2c", "%0d", "%0a", "%7d", "%5d", "%3c")


def email_as_value(body_low: str, email: str) -> bool:
    """Our email address as a value of its OWN in a request body - a form field (email=sales%40...&), a JSON value
    ("sales@..."), a multipart part - not only inside our message text. Since 16 Dec every form message ends with
    Ray's signature line '... · sales@constfix.co.uk · ...', so 'the body holds our email' no longer says their app
    took our email box (BUG2, live 16 Dec doganpropertycompliance #664: 'user.email is required' - the request held
    our message and its signature but not the email box, and the key-by-key retype never ran)."""
    for v in _email_forms(email):
        for m in re.finditer(re.escape(v), body_low):
            a, b = m.start(), m.end()
            starts = (body_low[a - 1] if a else "") in _VALUE_START or body_low[max(0, a - 3):a] in _PCT_START
            ends = (body_low[b] if b < len(body_low) else "") in _VALUE_END or body_low[b:b + 3] in _PCT_END
            if starts and ends:
                return True
    return False


class NetLog:
    """Responses the browser saw after the click, in every frame. Armed just before the click."""

    def __init__(self, page):
        self.page = page
        self.page_host = urlparse(page.url).hostname or ""
        self.items: list[dict] = []
        self._reqs: set[int] = set()
        self._done: set[int] = set()
        self._posts: dict[int, str] = {}         # POST / PUT / PATCH requests seen (url only, never the body)
        self._carry: dict[int, bool] = {}        # per POST: did it carry our email address? (INV1, samsonhousing)
        self._rtype: dict[int, str] = {}         # per POST: the browser's resource type (fetch, xhr, document, ping ...)
        self._status: dict[int, int] = {}        # per POST: the HTTP status it got (0 = failed in the browser)
        self._ours: dict[int, bool] = {}         # per POST with a readable body: did it carry our details? (BUG1)
        self._server: dict[int, str] = {}        # per POST: the answering server's own name header (Netlify ...)
        self._noise: set[int] = set()            # ENH-B3: a WordPress call that isn't a form (heartbeat ...)
        self.email = ""
        self._answered: set[int] = set()
        self._handlers: list = []
        self._ctx_handlers: list = []
        self.composer: tuple[str, str] | None = None    # BUG2: Send only opened an email app / WhatsApp (composer_of)
        # CONV1 (lead 16 Dec, evidence for 'nothing left the browser, busy 30-50 s': abelsresidential / vvproperties):
        # every request after the click - host, method, kind and how it ended - never a path, query or body
        self._tail: dict[int, list] = {}

    def _relevant(self, url: str) -> bool:
        u = urlparse(url)
        host = (u.hostname or "").lower()
        if NOT_FORM.search(host + u.path + "?" + u.query):
            return False
        return base_domain(host) == base_domain(self.page_host) or bool(FORM_HOSTS.search(host))

    def _loud(self, i: int) -> bool:
        """Not a sendBeacon ping / image / script request (BUG1: a tracker's ping is never our message)."""
        return self._rtype.get(i) not in QUIET_TYPES

    def posts(self) -> int:
        """How many form-like requests (POST to their site or a form service) left the browser since the click."""
        return sum(1 for i, u in self._posts.items() if self._loud(i) and self._relevant(u))

    def any_posts(self) -> int:
        """POSTs to ANY host since the click except analytics / consent / CAPTCHA noise (a CRM or webhook counts)."""
        n = 0
        for i, u in self._posts.items():
            p = urlparse(u)
            if self._loud(i) and not NOT_FORM.search((p.hostname or "") + p.path + "?" + p.query):
                n += 1
        return n

    def answers(self) -> dict:
        """BUG1: how the requests that left after the click were answered, any host, noise and plain web pages left
        out: {'ok': 2xx/3xx count, 'refused': [4xx], 'error': [5xx], 'failed': n (no answer: blocked / CORS),
        'pending': n}."""
        out = {"ok": 0, "refused": [], "error": [], "failed": 0, "pending": 0}
        for i, u in self._posts.items():
            p = urlparse(u)
            if not self._loud(i) or NOT_FORM.search((p.hostname or "") + p.path + "?" + p.query):
                continue
            st = self._status.get(i)
            if st is None:
                out["pending"] += 1
            elif st == 0:
                out["failed"] += 1
            elif st >= 500:
                out["error"].append(st)
            elif st >= 400:
                out["refused"].append(st)
            elif not (STATIC_PAGE.search(p.path) and not FORM_HOSTS.search(p.hostname or "")):
                out["ok"] += 1                    # a plain web page answering 200 proves nothing (static_posts)
        return out

    def _real(self, i: int) -> bool:
        p = urlparse(self._posts.get(i, ""))
        return self._loud(i) and i not in self._noise and not NOT_FORM.search((p.hostname or "") + p.path + "?" + p.query)

    def carried(self) -> bool | None:
        """BUG1: did a request after the click carry our details? None when no request body could be read."""
        seen = [ok for i, ok in self._ours.items() if self._real(i)]
        return any(seen) if seen else None

    def carrier(self) -> dict | None:
        """The request that carried our message and who answered it: {'who', 'status'} (status None = no answer
        yet, 0 = failed in the browser). Answered ones first. Never the request body."""
        ids = [i for i, ok in self._ours.items() if ok and self._real(i)]
        if not ids:
            return None
        rank = {True: 0, None: 1, False: 2}
        ids.sort(key=lambda i: rank[(lambda s: None if s is None else 0 < s < 400)(self._status.get(i))])
        i = ids[0]
        p = urlparse(self._posts[i])
        # ENH-B3: a plain web page (thank-you.html) can't read a message - never proof on its own ('static': True)
        static = bool(STATIC_PAGE.search(p.path or "") and not FORM_HOSTS.search(p.hostname or ""))
        return {"who": carrier_name(self._posts[i], self.page_host, self._server.get(i, "")),
                "status": self._status.get(i), **({"static": True} if static else {})}

    def refusal(self) -> tuple[str, int] | None:
        """BUG1 (live 16 Dec #432 ecolionhousing: 'Success!' on the page, the only request refused with HTTP 405):
        when every request that left was turned away and none was taken, a thank-you drawn by their page is not
        proof. -> ('refused', 4xx) | ('error', 5xx) | ('failed', 0), or None when something was taken / still out."""
        a = self.answers()
        if a["ok"] or a["pending"]:
            return None
        if a["refused"] and not a["error"] and not a["failed"]:
            return "refused", a["refused"][0]
        if a["error"]:
            return "error", a["error"][0]
        if a["failed"]:
            return "failed", 0
        return None

    def missing_ours(self) -> int:
        """Form requests to their site that went out WITHOUT our email in them (an app that never took our typing into
        its own state - live 15 Dec samsonhousing: 'user.email or user.mobile is required')."""
        if not self.email:
            return 0
        return sum(1 for i, ok in self._carry.items() if not ok and self._loud(i) and self._relevant(self._posts.get(i, "")))

    def static_posts(self) -> int:
        """POSTs that went only to a plain web page on their site (thank-you.html): a static page can't read a
        message, so on its own that is no proof anything arrived (INV1, 15 Dec)."""
        n = 0
        for i, u in self._posts.items():
            p = urlparse(u)
            if self._loud(i) and self._relevant(u) and STATIC_PAGE.search(p.path) and not FORM_HOSTS.search(p.hostname or ""):
                n += 1
        return n

    def pending(self) -> int:
        """Form-like requests sent that have no answer yet (their server is still working on it)."""
        return sum(1 for i, u in self._posts.items() if i not in self._answered and self._loud(i) and self._relevant(u))

    def arm(self) -> "NetLog":
        def on_request(req):
            self._reqs.add(id(req))
            try:
                if len(self._tail) < 400:
                    self._tail[id(req)] = [urlparse(req.url).hostname or req.url[:20], req.method.upper(),
                                           req.resource_type or "", None]
            except Exception:
                pass
            try:
                if req.method.upper() in ("POST", "PUT", "PATCH"):
                    self._posts[id(req)] = req.url
                    try:
                        self._rtype[id(req)] = req.resource_type or ""
                    except Exception:
                        pass
                    body = req.post_data or ""    # read-only, in memory: did OUR details go out in it? (never stored)
                    if body:
                        low = body.lower()
                        if self.email:
                            # BUG2: our email as a value of its own (their email box), not just inside our message
                            self._carry[id(req)] = email_as_value(low, self.email)
                        # BUG1: our message, name, company or address in it ('constfix' is in all of them)
                        self._ours[id(req)] = bool(self._carry.get(id(req))) or OUR_MARK in low or \
                            any(v in low for v in _email_forms(self.email))
                    u = urlparse(req.url)        # ENH-B3: WordPress's own calls (heartbeat ...) are never the form
                    if u.path.endswith("admin-ajax.php") or "wc-ajax=" in u.query:
                        act = _ajax_action(body) or (parse_qs(u.query).get("action") or [""])[0]
                        if act and not AJAX_FORM_ACTION.search(act):
                            self._noise.add(id(req))
            except Exception:
                pass

        def on_response(resp):
            try:
                req = resp.request
                self._answered.add(id(req))
                if id(req) in self._tail:
                    self._tail[id(req)][3] = int(resp.status)
                if id(req) in self._posts:
                    self._status[id(req)] = int(resp.status)
                    try:
                        self._server[id(req)] = str((resp.headers or {}).get("server") or "")[:40]
                    except Exception:
                        pass
                if id(req) in self._reqs:
                    self.items.append({"resp": resp, "req": req, "read": False, "res": None, "t": time.monotonic()})
            except Exception:
                pass

        def on_finished(req):
            self._done.add(id(req))

        def on_nav(req):                  # every page of the context: window.open('mailto:' / wa.me) is a new tab
            if self.composer is None:
                try:
                    c = composer_of(req.url)
                    if c and req.is_navigation_request():
                        self.composer = c
                except Exception:
                    pass

        try:
            self.page.context.on("request", on_nav)
            self._ctx_handlers.append(("request", on_nav))
        except Exception:
            pass

        def on_failed(req):
            self._answered.add(id(req))
            if id(req) in self._tail:
                self._tail[id(req)][3] = "failed"
                try:
                    self._tail[id(req)][3] = "failed: " + _short(req.failure or "network error", 30)
                except Exception:
                    pass
            if id(req) in self._posts:
                self._status.setdefault(id(req), 0)
            try:
                if id(req) in self._reqs and req.method.upper() in ("POST", "PUT", "PATCH"):
                    self.items.append({"resp": None, "req": req, "read": True, "res": None,
                                       "failed": _short(req.failure or "network error", 40)})
            except Exception:
                pass
        for ev, fn in (("request", on_request), ("response", on_response), ("requestfinished", on_finished),
                       ("requestfailed", on_failed)):
            try:
                self.page.on(ev, fn)
                self._handlers.append((ev, fn))
            except Exception:
                pass
        return self

    def tail(self, hosts: int = 8) -> list[dict]:
        """The requests that left after the click, host by host (newest host first): how many, which methods and
        kinds, how they ended (HTTP status, 'failed: ...', or still pending). Hosts only - never a path or a body."""
        by: dict[str, dict] = {}
        for host, method, rtype, res in self._tail.values():
            h = by.pop(host, None) or {"host": host, "n": 0, "methods": [], "kinds": [], "ended": []}
            h["n"] += 1
            for k, x in (("methods", method), ("kinds", rtype)):
                if x and x not in h[k]:
                    h[k].append(x)
            r = "pending" if res is None else str(res)
            if r not in h["ended"]:
                h["ended"].append(r)
            by[host] = h                        # re-inserted: the most recent host ends up last
        return list(reversed(list(by.values())))[:hosts]

    def detach(self) -> None:
        for ev, fn in self._handlers:
            try:
                self.page.remove_listener(ev, fn)
            except Exception:
                pass
        self._handlers = []
        for ev, fn in self._ctx_handlers:
            try:
                self.page.context.remove_listener(ev, fn)
            except Exception:
                pass
        self._ctx_handlers = []

    def _read(self, it: dict) -> None:
        resp, req = it["resp"], it["req"]
        if resp is None:              # the request failed in the browser (blocked, offline, CORS...)
            u = urlparse(req.url)
            if NOT_FORM.search((u.hostname or "") + u.path) or not (
                    base_domain(u.hostname or "") == base_domain(self.page_host) or FORM_HOSTS.search(u.hostname or "")):
                it["res"] = None
            else:
                it["res"] = {"kind": "network", "verdict": "reject", "strong": False, "status": 0,
                             "note": f"the form's request failed in the browser ({it.get('failed')})"}
            return
        try:
            method, url, rtype = req.method, req.url, req.resource_type
        except Exception:
            it["res"] = None
            return
        if rtype in ("ping", "image", "stylesheet", "font", "script", "media"):
            it["res"] = None
            return
        try:
            status = int(resp.status)
            headers = resp.headers or {}
        except Exception:
            it["res"] = None
            return
        ctype = (headers.get("content-type") or "").lower()
        body, action = None, ""
        u = urlparse(url)
        if u.path.endswith("admin-ajax.php") or "wc-ajax=" in u.query:
            try:
                action = _ajax_action(req.post_data)
            except Exception:
                action = ""
            if not action:                       # action in the URL (?action=...)
                action = (parse_qs(u.query).get("action") or [""])[0][:80]
        refused = method.upper() in ("POST", "PUT", "PATCH") and status >= 400    # INV4: read who refused it, any type
        svc = bool(FORM_HOSTS.search(u.hostname or ""))     # BUG1: a form service's own page is read too (FormSubmit)
        if method.upper() in ("POST", "PUT", "PATCH") and not (300 <= status < 400) and (refused or svc or (
                ("json" in ctype or "javascript" in ctype or "text/plain" in ctype or ctype == "" or
                 "contact-form-7" in url or "admin-ajax" in url) and "html" not in ctype)):
            try:
                n = int(headers.get("content-length") or 0)
            except ValueError:
                n = 0
            if n <= 300_000 and (id(req) in self._done or time.monotonic() - it.get("t", 0) > 3):
                try:
                    body = resp.text()[:200_000]
                except Exception:
                    body = None
            elif n <= 300_000:
                return                           # not finished yet: look again on the next poll
        try:
            echo = unquote_plus(req.post_data or "")[:20_000]       # in memory only, to drop echoes of what we typed
        except Exception:
            echo = ""
        it["res"] = classify_response(url, method, status, ctype, (body or "")[:200_000] if not refused or "html" not in ctype
                                      else None, action=action, page_host=self.page_host,
                                      rtype=rtype, location=headers.get("location") or "", echo=echo)
        if refused and it["res"] and it["res"].get("verdict") == "reject":
            try:                                  # INV4 blockinfo: who refused it and why (redacted, <=160 chars)
                from . import blockinfo
                bi = blockinfo.describe(status, headers, (body or "")[:20_000], echo)
                it["res"]["cls"] = bi.get("cls")
                if bi.get("note") and bi.get("cls") != "unknown":
                    it["res"]["note"] = _short(bi["note"], 90)
            except Exception:
                pass
        it["read"] = True

    def evaluate(self) -> dict:
        """-> {'accepted': [...], 'rejected': [...] (strong), 'weak_rejected': [...], 'posted': [...], 'summary'}"""
        for it in self.items:
            if not it["read"]:
                try:
                    self._read(it)
                except Exception:
                    it["read"], it["res"] = True, None
        res = [it["res"] for it in self.items if it["res"]]
        out = {"accepted": [r for r in res if r["verdict"] == "accept"],
               "rejected": [r for r in res if r["verdict"] == "reject" and r["strong"]],
               "weak_rejected": [r for r in res if r["verdict"] == "reject" and not r["strong"]],
               "posted": [r for r in res if r["verdict"] == "posted"]}
        out["summary"] = summary(res)
        return out


NO_CARRIER = "carrier: none (no request carried our message)"


def carrier_note(c: dict | None) -> str:
    """'carrier: their site (HTTP 200)' / 'carrier: Formspree (no answer yet)' - the first part of proof_net."""
    if not c:
        return NO_CARRIER
    st = c.get("status")
    how = "no answer yet" if st is None else "failed in the browser" if st == 0 else f"HTTP {st}"
    return f"carrier: {c['who']} ({how})"


def with_carrier(level: str, summary_text: str, nl) -> tuple[str, str]:
    """BUG1: a thank-you proof names what took our message (proof_net starts 'carrier: ...'). A thank-you on the page
    with requests whose bodies we could read but none carrying our details is no proof: 'unconfirmed' (not sure),
    never accepted. -> (level, proof_net)."""
    try:
        if level not in ("page", "server") or nl is None or not hasattr(nl, "carrier"):
            return level, summary_text
        carried, c = nl.carried(), nl.carrier()
        if c:
            note = carrier_note(c)
        elif carried is False:
            note = NO_CARRIER
            if level == "page":
                level = "unconfirmed"
        else:
            note = "carrier: unknown (the requests' contents couldn't be read)"
        return level, "; ".join(x for x in (note, summary_text) if x)[:200]
    except Exception:                  # noqa: BLE001 - a proof note never stops a send being recorded
        return level, summary_text


def summary(res: list[dict]) -> str:
    seen, parts = set(), []
    for r in res:
        k = (r["kind"], r["verdict"], r["note"])
        if k not in seen:
            seen.add(k)
            parts.append(r["note"])
    return "; ".join(parts)[:200]


NONCE = re.compile(r"nonce|cookie_invalid|csrf|xsrf|token|expired|session", re.I)


def http_case(net: dict) -> tuple[str, int, str] | None:
    """What a refused send means, from the form's own HTTP answers (nothing the server accepted):
    ('stale', status, code)  - an expired page: WordPress 'rest_cookie_invalid_nonce' / CSRF token (401 / 403 / 419),
                               or 404 / 409 from the form's endpoint -> one more try on a freshly loaded page
    ('firewall', status, '') - 403 / 406 / 429 / 401 otherwise: their firewall or anti-spam -> we stop (never evade)
    ('server_error', status, '') - 5xx: their site crashed (often its mail plugin, after saving the message) ->
                               we can't tell whether it arrived."""
    if net.get("accepted"):
        return None
    items = list(net.get("rejected") or []) + list(net.get("weak_rejected") or [])
    for r in items:                           # INV4 blockinfo classes first, where the answer said who it was
        cls, st, code = r.get("cls"), int(r.get("status") or 0), r.get("code") or ""
        if cls == "site_config" and NONCE.search(code):
            return "stale", st, code
        if cls in ("bot_block", "server_rule", "waf_rule"):
            return "firewall", st, code
        if cls == "site_error" and st >= 500:
            return "server_error", st, ""
    for r in items:
        st, code = int(r.get("status") or 0), r.get("code") or ""
        if st in (401, 403, 419) and NONCE.search(code) or st == 419:
            return "stale", st, code
    for r in items:
        if int(r.get("status") or 0) in (404, 409):
            return "stale", int(r["status"]), r.get("code") or ""
    for r in items:
        if int(r.get("status") or 0) in (401, 403, 406, 429):
            return "firewall", int(r["status"]), r.get("code") or ""
    for r in items:
        if int(r.get("status") or 0) >= 500:
            return "server_error", int(r["status"]), ""
    return None


def empty_net() -> dict:
    return {"accepted": [], "rejected": [], "weak_rejected": [], "posted": [], "summary": ""}


# ---------------------------------------------------------------- the page side
PREP_JS = r"""
([formIndex]) => {
  window.__lbAdded = []; window.__lbAddedSet = new Set();
  const add = e => { if (!e || e.nodeType !== 1 || window.__lbAddedSet.has(e) || window.__lbAdded.length > 400) return;
                     window.__lbAddedSet.add(e); window.__lbAdded.push(e); };
  if (window.__lbObs) window.__lbObs.disconnect();
  window.__lbObs = new MutationObserver(ms => { for (const m of ms) {
    if (m.type === 'childList') m.addedNodes.forEach(n => add(n.nodeType === 1 ? n : n.parentElement));
    else if (m.type === 'characterData') add(m.target.parentElement);
    else if (m.type === 'attributes') { const zone = document.querySelector('[data-lbzone]');
      if (zone && zone.contains(m.target)) add(m.target); } } });   // shown by a class/style change: near the form only
  window.__lbObs.observe(document.documentElement, {childList: true, subtree: true, characterData: true,
    attributes: true, attributeFilter: ['class', 'style', 'hidden', 'aria-hidden']});
  if (formIndex !== null) { const f = document.querySelector('[data-lbf="' + formIndex + '"]');
    if (f) { let w = f;
      for (let k = 0; k < 4; k++) { const p = w.parentElement;
        if (!p || p === document.body || ((p.innerText || '').length > 4000)) break; w = p; }
      document.querySelectorAll('[data-lbwrap], [data-lbzone]').forEach(e => {
        e.removeAttribute('data-lbwrap'); e.removeAttribute('data-lbzone'); });
      w.setAttribute('data-lbwrap', '1');
      const z = w.parentElement;            // 'next to the form': the wrapper's parent, unless that is most of the page
      (z && z !== document.body && (z.innerText || '').length <= 6000 ? z : w).setAttribute('data-lbzone', '1'); } }
  return true;
}
"""
TEXT_JS = r"""
([consentSel]) => {
  // INV1 (15 Dec): buttons are hidden while we read, so a Send button relabelled 'Thank you' (live: featfactory) is
  // never read as their thank-you; form boxes never count either (a redrawn textarea holds OUR 'no thanks')
  const hideBtn = document.createElement('style'); hideBtn.setAttribute('data-lbtmp', '1');
  // BUG1 (live 16 Dec #432 ecolionhousing): the Send element we pressed may be a <div>/<a> ([data-lbsend]) whose own
  // label turned 'Success!' - its text (and anything inside a button) is never their answer either
  hideBtn.textContent = 'button, button *, [role=button], [role=button] *, input[type=submit], input[type=button], ' +
                        '[data-lbsend], [data-lbsend] * {visibility: hidden !important}';
  (document.head || document.documentElement).appendChild(hideBtn);
  try {
  const vis = el => { if (!el || !el.isConnected || !el.getClientRects().length) return false; const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05; };
  const CTL = /^(TEXTAREA|INPUT|SELECT|OPTION|BUTTON|SCRIPT|STYLE|NOSCRIPT)$/;
  const txt = el => { if (!el || CTL.test(el.tagName) || (el.getAttribute && /^button$/i.test(el.getAttribute('role') || ''))) return '';
    let t = el.innerText || '';
    if (!t && !(el.querySelector && el.querySelector('textarea, input, select, button'))) t = el.textContent || '';
    return (t + '').replace(/\s+/g, ' ').trim(); };
  let consent = []; try { consent = Array.from(document.querySelectorAll(consentSel)); } catch (e) {}
  consent = consent.filter(e => !e.closest('form') && !consent.some(o => o !== e && o.contains(e)));   // banners only
  const inConsent = el => consent.some(c => c.contains(el));
  let all = document.body ? (document.body.innerText || '') : '';
  for (const c of consent) { const t = c.innerText || ''; if (t.trim().length > 3) all = all.split(t).join(' '); }
  const w = document.querySelector('[data-lbwrap]'), z = document.querySelector('[data-lbzone]');
  const near = [w && vis(w) && !inConsent(w) ? txt(w) : ''];
  const added = []; let n = 0;
  for (const e of (window.__lbAdded || [])) {
    if (n > 4000) break;
    if (!vis(e) || inConsent(e) || (w && e.contains(w)) || e === document.body) continue;
    const t = txt(e).slice(0, 400); if (!t) continue;
    added.push(t); n += t.length;
    if (z && z.contains(e) && !(w && w.contains(e))) near.push(t);
  }
  return {all: all.replace(/\s+/g, ' ').slice(0, 40000), near: near.filter(Boolean).join(' | ').slice(0, 6000),
          added: added.join(' | ')};
  } finally { hideBtn.remove(); }
}
"""
MARK_JS = r"""
([okSel, consentSel, strongSrc, weakSrc, beforeNear, beforeAll]) => {
  const STRONG = new RegExp(strongSrc, 'i'), WEAK = new RegExp(weakSrc, 'i');
  const vis = el => { if (!el || !el.isConnected || !el.getClientRects().length) return false; const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05; };
  const CTL = /^(TEXTAREA|INPUT|SELECT|OPTION|BUTTON|SCRIPT|STYLE|NOSCRIPT)$/;   // INV1: never a box's own text
  const txt = el => { if (!el || CTL.test(el.tagName) || (el.getAttribute && /^(button|submit)$/i.test(el.getAttribute('role') || el.type || ''))) return '';
    if (el.closest && el.closest('button, [role=button], [data-lbsend]')) return '';     // BUG1: the Send button's own label
    let t = el.innerText || '';
    if (!t && !(el.querySelector && el.querySelector('textarea, input, select, button'))) t = el.textContent || '';
    return (t + '').replace(/\s+/g, ' ').trim(); };
  let consent = []; try { consent = Array.from(document.querySelectorAll(consentSel)); } catch (e) {}
  consent = consent.filter(e => !e.closest('form'));
  const inConsent = el => consent.some(c => c.contains(el));
  document.querySelectorAll('[data-lbconfirm]').forEach(e => e.removeAttribute('data-lbconfirm'));
  const ok = el => el && vis(el) && !inConsent(el) && txt(el).length > 2;
  const smallest = (els, rx, skip) => { let best = null, bl = 1e9;
    for (const e of els) { if (!ok(e)) continue; const t = txt(e); if (t.length > 400 || !rx.test(t)) continue;
      if (skip && skip.includes(t)) continue; if (t.length < bl) { best = e; bl = t.length; } }
    return best; };
  let pick = null;
  for (const sel of Object.values(okSel)) { let els = []; try { els = Array.from(document.querySelectorAll(sel)); } catch (e) {}
    pick = els.find(ok); if (pick) break; }
  if (!pick) { const o = Array.from(document.querySelectorAll('form.wpcf7-form.sent .wpcf7-response-output, .wpcf7-response-output'));
    pick = o.find(e => ok(e) && !/error|invalid|fail|problem/i.test(txt(e))) || null; }
  const added = (window.__lbAdded || []).filter(e => e.isConnected);
  const inside = el => { const a = [el]; for (const x of el.querySelectorAll('*')) { if (a.length > 3000) break; a.push(x); }
                         return a; };
  const w = document.querySelector('[data-lbwrap]'), z = document.querySelector('[data-lbzone]');
  const pool = [], near = [];
  for (const a of added) { if (pool.length > 3000) break; const els = inside(a); pool.push(...els);
                           if (z && z.contains(a)) near.push(...els); }
  if (w) near.push(...inside(w));
  if (!pick) pick = smallest(near, STRONG, beforeNear) || smallest(pool, STRONG, beforeNear) ||
                    smallest(near, WEAK, beforeNear);
  if (!pick && document.body) pick = smallest(document.body.querySelectorAll('h1,h2,h3,h4,p,div,span,li,strong,section'),
                                             STRONG, beforeAll);
  if (!pick) return null;
  pick.setAttribute('data-lbconfirm', '1');
  return txt(pick).slice(0, 140);
}
"""
SHOT_JS = r"""
([consentSel, formIndex]) => {
  const keepers = Array.from(document.querySelectorAll('[data-lbconfirm], [data-lbwrap], [data-lbframe]'));
  if (formIndex !== null) { const f = document.querySelector('[data-lbf="' + formIndex + '"]'); if (f) keepers.push(f); }
  const keeps = e => keepers.some(k => e.contains(k) || k.contains(e)) || !!e.closest('form');   // never our form
  let n = 0;
  const hide = e => { if (keeps(e)) return; e.setAttribute('data-lbhide', '1'); n++; };
  try { document.querySelectorAll(consentSel).forEach(hide); } catch (e) {}
  for (const e of document.querySelectorAll('body *')) {
    const p = getComputedStyle(e).position;
    if ((p === 'fixed' || p === 'sticky') && e.getClientRects().length) hide(e);
  }
  if (!document.getElementById('lb-shot-css')) { const s = document.createElement('style'); s.id = 'lb-shot-css';
    s.textContent = '[data-lbhide]{visibility:hidden!important}' +
      '[data-lbconfirm]{outline:4px solid #e00!important;outline-offset:3px!important}' +
      'html,body{overflow:auto!important}';
    (document.head || document.documentElement).appendChild(s); }
  let t = document.querySelector('[data-lbconfirm]');
  if (!t && formIndex !== null) t = document.querySelector('[data-lbf="' + formIndex + '"]');
  if (!t) t = document.querySelector('[data-lbwrap]');
  if (t) t.scrollIntoView({block: 'center', inline: 'nearest'});
  return {hidden: n, target: !!t};
}
"""


def prepare(page, form: dict) -> None:
    """Before the click: mark the form's surroundings and start noting what changes on the page."""
    for fi, fr in enumerate(page.frames):
        try:
            fr.evaluate(PREP_JS, [form["index"] if fi == form["frame"] else None])
        except Exception:
            continue


VENDOR_FRAME = re.compile(r"recaptcha|hcaptcha|challenges\.cloudflare\.com|turnstile|google\.com/recaptcha", re.I)


# CONV1 (live 16 Dec #730 coverahousing 'Sorry, that didn’t send', hcspropertymanagement 'We couldn’t send your
# message'): sites write typographic apostrophes / quotes. Every word list here (ERROR, NEGATED, STRONG/WEAK, the
# CAPTCHA refusals) is written with plain ones, so "didn’t send" was no error and "wasn’t sent" next to the form
# was even read as a success word ('sent') with no denial. Page text is read with plain apostrophes and quotes.
TYPO_QUOTES = str.maketrans({"’": "'", "‘": "'", "ʼ": "'", "′": "'", "“": '"', "”": '"'})


def plain_quotes(s: str | None) -> str:
    return (s or "").translate(TYPO_QUOTES)


# FORMS-SPEED 17 Dec (live #985 / #1031 hatterspropertyservices: 'Your enquiry has been sent successfully. We'll get
# back to you as soon as possible.' was logged FAILED - "error or validation message: '... Map data ©2026 Google Terms
# Report a map error ...'" - and the same enquiry was sent a second time the next day; #886 / #1037 southeastbml the
# same): a Google map drawn after Send (lazy loading, or on the page their server sent us to) carries the map's own
# 'Report a map error' link. That is the map's furniture, never the site answering our form.
WIDGET_NOISE = re.compile(r"report\s+a\s+map\s+error", re.I)


def _quiet(s: str) -> str:
    return WIDGET_NOISE.sub(" ", plain_quotes(s))


def texts(page) -> dict:
    """{'all': page text without cookie banners, 'near': text around our form, 'added': text that appeared since
    prepare()} over every frame (typographic apostrophes / quotes read as plain ones, CONV1; a map's 'Report a map
    error' link left out, FORMS-SPEED)."""
    out = {"all": [], "near": [], "added": []}
    for fr in page.frames:
        if VENDOR_FRAME.search(getattr(fr, "url", "") or ""):
            continue                           # the CAPTCHA widget's own frame ('protected by reCAPTCHA')
        try:
            r = fr.evaluate(TEXT_JS, [CONSENT_SEL])
        except Exception:
            continue
        for k in out:
            if r.get(k):
                out[k].append(_quiet(r[k]))
    return {k: "\n".join(v) for k, v in out.items()}


# FORMS-SPEED 17 Dec (live #1097 divinewillestates, a Netlify form: their server answered our POST with its own page
# 'Thank you! Your form submission has been received. Back to our site' - logged only 'not sure: form disappeared,
# no confirmation'): when Send REPLACES the page (a classic form post answered with a new page, same address or
# another), 'more thank-you words than before' compares two different pages - a contact page that already says
# "we'll get back to you" can hide the new page's thank-you. On a NEW page (the page we pressed Send on is gone - our
# own marks with it), a confirmation sentence that was nowhere on the form's page counts - on a short page (a
# confirmation page) or as a heading / alert / status line. Pleasantries ('Thanks for visiting') never do.
NEW_DOC_JS = r"""
([consentSel]) => {
  if (window.__lbAdded !== undefined || !document.body) return null;    // still the page we pressed Send on
  const vis = el => { if (!el || !el.isConnected || !el.getClientRects().length) return false; const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05; };
  let consent = []; try { consent = Array.from(document.querySelectorAll(consentSel)); } catch (e) {}
  consent = consent.filter(e => !e.closest('form'));
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  let all = document.body.innerText || '';
  for (const c of consent) { const t = c.innerText || ''; if (t.trim().length > 3) all = all.split(t).join(' '); }
  const heads = [];
  for (const e of document.querySelectorAll('h1, h2, h3, h4, [role=alert], [role=status], .alert, [class*="success" i], ' +
                                            '[class*="thank" i], [class*="confirm" i]')) {
    if (heads.length >= 25) break;
    if (!vis(e) || consent.some(c => c.contains(e)) || e.closest('button, [role=button], nav, footer')) continue;
    const t = clean(e.innerText); if (t && t.length <= 200) heads.push(t);
  }
  return {all: clean(all).slice(0, 20000), raw: (document.body.innerText || '').slice(0, 400), heads: heads};
}
"""
SHORT_PAGE = 1200            # visible characters: a page this short that says thank you is a confirmation page
PLEASANTRY = re.compile(r"thank(?:s|\s+you)\s+for\s+(?:visiting|your\s+visit|stopping\s+by|reading|watching|shopping|"
                        r"choosing|subscribing|your\s+(?:patience|support|custom|business|loyalty)|"
                        r"being\s+(?:a\s+)?(?:customer|client|patient))", re.I)
SCRIPT_SOURCE = re.compile(r"<\?php\b|^\s*<%@?\s*(?:page|import)\b", re.I)


def new_page_says(page, before: dict, ours: str = "") -> tuple[str, str] | None:
    """After Send replaced the page (main frame or the form's own frame): ('thanks', their words) for a new
    confirmation sentence, ('broken', what) when their server showed its program's source instead of running it
    (live #1093 askestates: '<?php require ... smtp_send(...)' as plain text - nothing was sent), else None. A frame
    that only appeared after Send (a map, a chat window) is never read: only frames we had marked before the click."""
    old = " ".join(strip_ours(plain_quotes((before.get("texts") or {}).get("all") or ""), ours).split()).lower()
    frames = []
    for fr in (page.main_frame, before.get("form_frame")):
        if fr is not None and fr not in frames:
            try:
                if fr.is_detached():
                    continue
            except Exception:
                continue
            frames.append(fr)
    for fr in frames:
        try:
            r = fr.evaluate(NEW_DOC_JS, [CONSENT_SEL])
        except Exception:
            continue
        if not r:
            continue
        if SCRIPT_SOURCE.search(r.get("raw") or "") and not SCRIPT_SOURCE.search(old):
            return "broken", " ".join((r.get("raw") or "").split())[:80]
        allt = _quiet(r.get("all") or "")
        cands = [_quiet(h) for h in r.get("heads") or []]
        if len(allt) <= SHORT_PAGE:
            cands += re.split(r"(?<=[.!?])\s+|\s+\|\s+", allt)
        for c in cands:
            c = " ".join(strip_ours(c, ours).split())
            if not 2 < len(c) <= 200 or c.lower() in old or PLEASANTRY.search(c) or ERROR.search(c):
                continue
            if _hits(STRONG, c):
                return "thanks", c[:80]
    return None


def _count(rx, s: str) -> int:
    return len(rx.findall(s or ""))


# a success word in a denied sentence ('No message has been sent', 'was not sent', 'unable to send') is no success
NEGATED = re.compile(r"\b(?:no|not|never|unable|cannot|can't|couldn't|failed|unavailable|isn't|aren't|wasn't|haven't|"
                     r"hasn't|didn't|nothing)\b", re.I)


def _hits(rx, s: str) -> int:
    """Matches of rx that aren't denied in the same short clause (up to 6 words before them)."""
    n = 0
    for m in rx.finditer(s or ""):
        lead = re.split(r"[.!?\n|]", (s or "")[max(0, m.start() - 60):m.start()])[-1]
        if NEGATED.search(" ".join(lead.split()[-6:])) and not re.match(r"thank", m.group(0), re.I):
            continue
        n += 1
    return n


def strip_ours(text: str, ours: str) -> str:
    """Drop every sentence of OUR message from page text: a site that redraws the form or shows 'you wrote: ...' must
    not make our own 'no thanks' (facts.OPT_OUT_LINE) look like their thank-you (INV1, 15 Dec)."""
    if not text or not ours:
        return text or ""
    out = " ".join(text.split())
    ours = plain_quotes(ours)                  # CONV1: page text is read with plain quotes (texts())
    for part in re.split(r"(?<=[.!?])\s+|\n+", ours):
        p = " ".join(part.split())
        if len(p) >= 12:
            out = out.replace(p, " ")
    for frag in ("no thanks", "Kind regards"):          # our opt-out line and sign-off, even when cut by a box limit
        if frag.lower() in (ours or "").lower():
            out = re.sub(r"reply\s+'?no\s+thanks'?[^.]*\.?", " ", out, flags=re.I)
    return out


def new_success(before: dict, after: dict, ours: str = "") -> bool:
    """New thank-you wording: 'thank you'-type words new anywhere on the page or in what appeared after the click
    (cookie banners, form boxes, buttons and our own message left out; denied sentences don't count); the weak words
    ('received', 'successfully', 'submitted'...) only when new next to the form."""
    def t(d, k):
        return strip_ours(d.get(k) or "", ours)
    if _hits(STRONG, t(after, "all")) > _hits(STRONG, t(before, "all")):
        return True
    if _hits(STRONG, t(after, "near") + "\n" + t(after, "added")) > _hits(STRONG, t(before, "near")):
        return True
    return _hits(WEAK, t(after, "near")) > _hits(WEAK, t(before, "near"))


# BUG1 (live 16 Dec #502 'Your email app should open with the enquiry ready to send', #451 'Sending opens your email
# app with your enquiry ready', #394 'This opens a draft in your email app'; buttons 'Prepare email enquiry'): forms
# that only compose an email in the visitor's own mail program - nothing ever reaches their website
MAIL_APP = re.compile(
    r"(?:opens?|launch(?:es)?|starts?)\s+(?:up\s+)?(?:a\s+(?:new\s+)?(?:draft|message|e-?mail)\s+in\s+)?your\s+(?:own\s+)?"
    r"(?:e-?mail|mail)\s*(?:app|application|client|program(?:me)?|software)|"
    r"your\s+(?:e-?mail|mail)\s*(?:app|application|client|program(?:me)?)\s+(?:should|will|may)\s+open|"
    r"(?:draft|e-?mail)\s+(?:is\s+)?ready\s+(?:to\s+send\s+)?in\s+your\s+(?:e-?mail|mail)|"
    r"opens?\s+(?:a|an|the)\s+(?:e-?mail\s+)?draft\b", re.I)
MAIL_BTN = re.compile(r"^\W*(?:prepare|compose|draft)\b.{0,25}\b(?:e-?mail|enquiry|inquiry|message|note)\b|"
                      r"\b(?:open|compose)\s+(?:an?\s+|my\s+)?e-?mail\b|\bvia\s+(?:your\s+)?e-?mail\s+app\b", re.I)


def mail_app_words(texts: dict, send_text: str = "") -> str:
    """The site's own words (or its Send button's label) saying the form only opens a draft in a mail program."""
    for k in ("near", "added"):              # next to the form or shown after the click - not a far 'email us' link
        m = MAIL_APP.search(texts.get(k) or "")
        if m:
            s = texts[k]
            a = max(s.rfind(".", 0, m.start()), s.rfind("|", 0, m.start()), s.rfind("\n", 0, m.start())) + 1
            e = min([x for x in (s.find(".", m.end()), s.find("|", m.end()), s.find("\n", m.end())) if x >= 0] or [len(s)])
            return "their words: '" + " ".join(s[a:e].split())[:90] + "'"
    if send_text and MAIL_BTN.search(send_text.strip()):
        return f"its button says '{' '.join(send_text.split())[:40]}'"
    return ""


def thanks_words(before: dict, after: dict, ours: str = "") -> str:
    """The new thank-you words themselves (short), for a reason line - '' when none can be singled out."""
    old = " ".join(strip_ours(before.get(k) or "", ours) for k in ("near", "all"))
    for k in ("near", "added", "all"):
        for part in re.split(r"[.!?\n|]+", strip_ours(after.get(k) or "", ours)):
            p = " ".join(part.split())
            if 2 < len(p) <= 160 and p not in old and (_hits(STRONG, p) or (k == "near" and _hits(WEAK, p))):
                return p[:80]
    return ""


def new_error(before: dict, after: dict) -> bool:
    return _count(ERROR, after.get("all")) > _count(ERROR, before.get("all"))


def mark_confirmation(page, ok_selectors: dict, before: dict | None = None) -> tuple[int, str] | None:
    """Find the confirmation on the page (any frame), outline it for the picture. -> (frame index, its words)."""
    b = before or {}
    for fi, fr in enumerate(page.frames):
        try:
            t = fr.evaluate(MARK_JS, [ok_selectors, CONSENT_SEL, STRONG.pattern, WEAK.pattern,
                                      (b.get("near") or "")[:4000], (b.get("all") or "")[:40000]])
        except Exception:
            continue
        if t:
            return fi, t
    return None


def _stage_paths(shots_dir: Path, firm, stage: str) -> tuple[Path, Path]:
    shots_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{firm['id']}-{re.sub(r'[^a-z0-9.-]', '_', (firm['domain'] or 'firm').lower())}-{stage}"
    return shots_dir / f"{stem}-proof.jpg", shots_dir / f"{stem}.png"


UNHIDE_JS = ("() => { document.querySelectorAll('[data-lbhide]').forEach(e => e.removeAttribute('data-lbhide'));"
             " const s = document.getElementById('lb-shot-css'); if (s) s.remove(); }")


def unhide(page) -> None:
    """Put the page back as the site drew it (after the picture taken before the click)."""
    for fr in page.frames:
        try:
            fr.evaluate(UNHIDE_JS)
        except Exception:
            continue


def full_path_of(crop: str | None) -> str | None:
    """The full-page picture that sits next to a proof crop ('...-after-proof.jpg' -> '...-after.png')."""
    if not crop:
        return None
    if crop.endswith("-proof.jpg"):
        full = crop[: -len("-proof.jpg")] + ".png"
        return full if Path(full).exists() else None
    return crop


def proof_shots(page, shots_dir: Path, firm, stage: str, form: dict | None = None,
                confirm_frame: int | None = None) -> tuple[str | None, str | None]:
    """Two pictures: a phone-sized crop (1280x900 JPEG) centred on the confirmation - outlined in red - or on the
    form, with cookie banners and fixed/sticky overlays hidden (never clicked); and the full page (PNG).
    -> (crop path, full path); either may be None if the browser couldn't take it."""
    crop_p, full_p = _stage_paths(shots_dir, firm, stage)
    f_frame = form["frame"] if form else None
    f_index = form["index"] if form else None
    for fi, fr in enumerate(page.frames):            # an iframe that holds the form / confirmation is never hidden
        if fi and fi in (f_frame, confirm_frame):
            try:
                fr.frame_element().evaluate("e => e.setAttribute('data-lbframe', '1')")
            except Exception:
                pass
    order = list(range(len(page.frames)))
    target = confirm_frame if confirm_frame is not None else f_frame
    if target is not None and target in order:       # scroll the frame with the target last, so it wins
        order.remove(target)
        order.append(target)
    hidden = 0
    for fi in order:
        try:
            r = page.frames[fi].evaluate(SHOT_JS, [CONSENT_SEL, f_index if fi == f_frame else None])
            hidden += int((r or {}).get("hidden") or 0)
        except Exception:
            continue
    if target:                                       # inside an iframe: bring the iframe itself to the middle too
        try:
            page.frames[target].frame_element().evaluate("e => e.scrollIntoView({block: 'center'})")
            page.frames[target].evaluate(
                "() => { const t = document.querySelector('[data-lbconfirm]') || document.querySelector('[data-lbwrap]');"
                " if (t) t.scrollIntoView({block: 'center'}); }")
        except Exception:
            pass
    try:
        page.wait_for_timeout(250)
        settle_view(page, target, hidden)
    except Exception:
        pass
    crop = full = None
    try:
        page.screenshot(path=str(crop_p), type="jpeg", quality=75, timeout=10_000)
        crop = str(crop_p)
    except Exception:
        crop = None
    try:
        page.screenshot(path=str(full_p), full_page=True, timeout=10_000)
        full = str(full_p)
    except Exception:
        try:
            page.screenshot(path=str(full_p), timeout=10_000)
            full = str(full_p)
        except Exception:
            full = None
    return crop or full, full


# BUG1 (live 16 Dec #441 / #445: pure white proof pictures; #463 / #410: the thank-you caught half-way through its
# fade-in): before the picture, wait for the thank-you to be fully drawn, and never leave the view empty
OPACITY_JS = r"""
() => { const t = document.querySelector('[data-lbconfirm]') || document.querySelector('[data-lbwrap]');
  if (!t || !t.isConnected) return 1;
  let op = getComputedStyle(t).visibility === 'hidden' ? 0 : 1;
  for (let e = t; e && e.nodeType === 1; e = e.parentElement) op *= parseFloat(getComputedStyle(e).opacity || '1');
  return op; }
"""
VIEW_JS = r"""
() => { let seen = 0;
  for (let i = 1; i <= 6; i++) for (let j = 1; j <= 4; j++) {
    const e = document.elementFromPoint(innerWidth * i / 7, innerHeight * j / 5);
    if (!e || e === document.body || e === document.documentElement) continue;
    let o = 1; for (let a = e; a && a.nodeType === 1; a = a.parentElement) o *= parseFloat(getComputedStyle(a).opacity || '1');
    if (o > 0.2) seen++; }
  return seen; }
"""
RESCROLL_JS = ("() => { const t = document.querySelector('[data-lbconfirm]') || document.querySelector('[data-lbwrap]');"
               " if (t) t.scrollIntoView({block: 'center', inline: 'nearest'}); }")


def settle_view(page, target: int | None, hidden: int = 0, max_ms: int = 2500) -> dict:
    """Wait (up to max_ms) until the outlined thank-you - with everything around it - is fully opaque, then make sure
    the view isn't empty: if hiding cookie banners / fixed layers left nothing to see (a site whose whole page sits in
    a fixed layer), show the page as the site drew it. -> {'opacity', 'seen', 'unhid'} for tests."""
    fr = page.frames[target] if target is not None and 0 <= target < len(page.frames) else page.main_frame
    op, waited = 1.0, 0
    while waited < max_ms:
        try:
            op = float(fr.evaluate(OPACITY_JS))
        except Exception:
            break
        if op >= 0.95:
            break
        page.wait_for_timeout(250)
        waited += 250
    out = {"opacity": op, "seen": None, "unhid": False}
    try:
        out["seen"] = int(page.main_frame.evaluate(VIEW_JS))
    except Exception:
        return out
    if out["seen"] < 2 and hidden:
        unhide(page)                          # rather the site's own overlays than a blank picture
        for f in page.frames:
            try:
                f.evaluate(RESCROLL_JS)
            except Exception:
                continue
        page.wait_for_timeout(600)
        out["unhid"] = True
        try:
            out["seen"] = int(page.main_frame.evaluate(VIEW_JS))
        except Exception:
            pass
    return out


MARK_WORDS_JS = r"""
([words]) => {
  // CONV1: texts() reads typographic apostrophes / quotes as plain ones, so the words we look for may differ there
  const norm = s => (s || '').replace(/[’‘ʼ′]/g, "'").replace(/[“”]/g, '"')
    .replace(/\s+/g, ' ').trim().toLowerCase();
  const w = norm(words).replace(/^['"]|['"]$/g, '').slice(0, 60);
  if (w.length < 4 || !document.body) return null;
  if (!norm(document.body.innerText).includes(w)) return null;
  let best = null, bl = 1e9, n = 0;
  for (const e of document.body.querySelectorAll('*')) {
    if (++n > 6000) break;
    if (/^(SCRIPT|STYLE|NOSCRIPT|TEXTAREA|INPUT|SELECT|OPTION|svg)$/i.test(e.tagName)) continue;
    if (!norm(e.textContent).includes(w) || !e.getClientRects().length) continue;
    const s = getComputedStyle(e); if (s.visibility === 'hidden' || s.display === 'none') continue;
    const t = norm(e.innerText); if (t.length > 600 || !t.includes(w)) continue;
    if (t.length <= bl) { best = e; bl = t.length; }          // the innermost one when a wrapper says the same
  }
  if (!best) return null;
  document.querySelectorAll('[data-lbconfirm]').forEach(e => e.removeAttribute('data-lbconfirm'));
  best.setAttribute('data-lbconfirm', '1');
  return (best.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 140);
}
"""


def mark_words(page, words: str | None) -> tuple[int, str] | None:
    """BUG1 (live 16 Dec #515 / #513 / #459: the 'didn't go' picture showed the filled form, not the site's error):
    outline the site's own error words so the picture of a failed send shows why. -> (frame index, its words)."""
    w = re.sub(r"^(?:error shown: )?(?:generic|wpforms|gravity|elementor|ninja|formidable|webflow|hubspot|squarespace|"
               r"wix|cf7):", "", " ".join(str(words or "").split()))
    w = re.sub(r"^boxes flagged:.*", "", w).strip(" '\"")
    if len(w) < 4:
        return None
    for fi, fr in enumerate(page.frames):
        if VENDOR_FRAME.search(getattr(fr, "url", "") or ""):
            continue
        try:
            t = fr.evaluate(MARK_WORDS_JS, [w[:60]])
        except Exception:
            continue
        if t:
            return fi, t
    return None


def wait_s(budget_s: float) -> tuple[float, float]:
    """(main wait, extra grey-zone wait) for a submit budget: 20 s + up to 10 s more before 'unconfirmed'."""
    main = min(20.0, max(1.0, budget_s - 15))
    extra = min(10.0, max(0.0, budget_s - 30))
    return main, extra


def now_mono() -> float:
    return time.monotonic()


# ---------------------------------------------------------------- old PHP / FormMail / static scripts (INV1, Quillo)
SUCCESS_TARGETS_JS = r"""
(formIndex) => {
  const f = document.querySelector('[data-lbf="' + formIndex + '"]'); if (!f) return [];
  const NAME = /^(?:_?redirect(?:_?(?:to|url|page))?|_?next|success(?:_?(?:url|page|redirect))?|thank(?:s|you|_you)(?:_?(?:url|page))?|return(?:_?url)?|goto|redirect_on_success|_success|ok_?url|_after)$/i;
  const out = [];
  for (const el of f.querySelectorAll('input[type=hidden]')) if (NAME.test(el.name || '') && (el.value || '').trim()) out.push(el.value.trim());
  for (const a of ['data-redirect', 'data-success', 'data-success-url', 'data-thankyou', 'data-redirect-url'])
    if (f.getAttribute(a)) out.push(f.getAttribute(a));
  return out.slice(0, 6).map(u => { try { return new URL(u, location.href).href; } catch (e) { return ''; } }).filter(Boolean);
}
"""
ERR_URL = re.compile(r"\b(?:error|err|fail(?:ed|ure)?|invalid|captcha|denied|rejected)\b", re.I)


def success_targets(page, form: dict) -> list[str]:
    """The success page the form itself names (a hidden 'redirect' / '_next' / 'success_url' / 'thankyou' field or a
    data-redirect attribute): when their server sends us exactly there, it accepted the form."""
    try:
        return page.frames[form["frame"]].evaluate(SUCCESS_TARGETS_JS, form["index"]) or []
    except Exception:
        return []


def same_target(url: str, targets: list[str]) -> bool:
    u = urlparse(url or "")
    for t in targets or []:
        v = urlparse(t)
        if (u.hostname or "").removeprefix("www.") == (v.hostname or "").removeprefix("www.") and \
                (u.path.rstrip("/") or "/") == (v.path.rstrip("/") or "/"):
            return True
    return False


def error_url(url: str) -> bool:
    """A redirect to an error page: 'error' / 'failed' / 'invalid' in the query string or fragment."""
    u = urlparse(url or "")
    return bool(ERR_URL.search(f"{u.query} {u.fragment}"))
