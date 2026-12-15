"""inspect_form: find a firm's general enquiry form and note everything that stops an honest, compliant send.

Classification (`classify`) is pure Python over the dict browser.analyse() returns, so it is testable offline.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from urllib.parse import urlparse

from . import browser as B

CONTACT_LINK = re.compile(r"contact|enquir|inquir|get[\s_-]?in[\s_-]?touch", re.I)
# Any CAPTCHA or bot check (Ray, 15 Dec: we only use forms WITHOUT one; never try to pass one): reCAPTCHA v2/v3/
# invisible/Enterprise, hCaptcha, Cloudflare Turnstile, Friendly Captcha, MTCaptcha, Arkose/FunCaptcha, GeeTest,
# DataDome/PerimeterX challenges, plugin captchas, and maths / "are you human" questions.
CAPTCHA_SRC = re.compile(r"recaptcha|hcaptcha|turnstile|friendly-?captcha|friendly-?challenge|frc-captcha|mtcaptcha|"
                         r"funcaptcha|arkoselabs|arkose|geetest|captcha-delivery|perimeterx|px-captcha|captcha", re.I)
_W = r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
QUIZ = re.compile(r"captcha|anti[\s-]?spam|spam\s+(?:check|question|protection)|are\s+you\s+(?:a\s+)?human|"
                  r"not\s+a\s+(?:ro)?bot|prove\s+you(?:'re|\s+are)\s+(?:a\s+)?human|human\s+(?:check|verification)|"
                  r"security\s+(?:question|code|check)|verification\s+code|enter\s+the\s+(?:code|characters|letters)|"
                  r"type\s+the\s+(?:code|characters|letters|word)|"
                  # maths: '3 + 4 =', 'what is 7 x 2?', 'five plus two' - small numbers only, so phone numbers
                  # like '020-7946-0000' never match
                  r"\b\d{1,2}\s*(?:\+|×|\*|plus|minus|times)\s*\d{1,2}\b|"
                  r"\b\d{1,2}\s*(?:-|−|x)\s*\d{1,2}\s*(?:=|\?)|"
                  rf"\b(?:{_W}|\d{{1,2}})\s+(?:plus|minus|times|multiplied\s+by|added\s+to)\s+(?:{_W}|\d{{1,2}})\b|"
                  rf"(?:what\s+is|how\s+much\s+is|solve|calculate)\s+(?:{_W}|\d{{1,2}})\s*(?:-|−|x)\s*(?:{_W}|\d{{1,2}})\b|"
                  rf"sum\s+of\s+(?:{_W}|\d{{1,2}})\s+and\s+(?:{_W}|\d{{1,2}})", re.I)
MARKETING = re.compile(r"marketing|newsletter|mailing\s+list|subscribe|promotion|special\s+offers|offers\s+and|"
                       r"keep\s+me\s+(?:informed|updated|posted)|latest\s+news|news\s+and\s+updates|hear\s+about|third[\s-]part", re.I)
PRIVACY = re.compile(r"privacy|terms|consent|gdpr|data\s+protection|i\s+agree|i\s+accept|agree\s+to|policy|"
                     r"store\s+my|process(?:ing)?\s+my|use\s+my\s+(?:data|details|information)", re.I)
NO_SOLICIT = re.compile(
    r"\bno\s+(?:sales|solicitations?|soliciting|marketing|cold[\s-]?call\w*)\b|\bunsolicited\b|\bsolicitations?\b|"
    r"\b(?:not|never)\s+(?:for|accept\w*|welcome|want|respond\s+to|reply\s+to)\s+(?:any\s+)?(?:sales|marketing|solicit\w*|cold)|"
    r"(?:don't|do\s+not)\s+(?:use\s+this\s+form\s+)?(?:for\s+)?(?:send\s+(?:us\s+)?)?(?:sales|marketing|solicit)|"
    r"\bsales\s+(?:enquiries|inquiries|calls|emails|pitches)\s+(?:will|are|is)\s+(?:not|be\s+ignored|ignored)", re.I)
# sentences that use the words about *their own* mailings (privacy notices), not about incoming pitches
OWN_MAILINGS = re.compile(r"\bwe\s+(?:will\s+)?(?:never|not|won't|do\s+not|don't)\s+(?:send|share|sell|pass)", re.I)
RESIDENT = re.compile(
    r"report\s+(?:a|an)\s+(?:repair|fault|problem|issue|defect|maintenance)|repairs?\s+request|maintenance\s+request|"
    r"request\s+a\s+repair|repairs?\s+reporting|tenant\s+(?:portal|login|repair)|resident\s+(?:portal|login|repair)|fixflo", re.I)
RESIDENT_FIELD = re.compile(r"\b(?:flat|apartment|unit)\s*(?:no\.?|number|#)?\b|property\s+address|block\s+name|"
                            r"development\s+name|tenancy|your\s+landlord|tenant\s+(?:name|ref)", re.I)
CAREERS = re.compile(r"careers?\b|vacanc|job\s+application|apply\s+for\s+(?:this|a|the)\s+(?:job|position|role)|"
                     r"\bcv\b|curriculum\s+vitae|r[ée]sum[ée]", re.I)
ROLES = [  # checked in order against label + name + id + placeholder + autocomplete
    ("email", r"e-?mail"), ("phone", r"phone|\btel\b|mobile|contact\s*(?:no|number)"),
    ("company", r"compan|organi[sz]ation|business|\bfirm\b|employer"),
    ("first_name", r"first[\s_-]?name|\bfname|given|forename"), ("last_name", r"last[\s_-]?name|\blname|surname|family[\s_-]?name"),
    ("name", r"\bname\b|full[\s_-]?name|your[\s_-]?name"), ("subject", r"subject|topic|regarding"),
    ("job_title", r"job[\s_-]?title|\bposition\b"), ("website", r"website|\burl\b|web\s*address"),
    ("message", r"message|enquiry|inquiry|comment|details|how\s+can\s+we\s+help|question"),
]
FILLABLE = {"name", "first_name", "last_name", "company", "email", "phone", "subject", "message", "website", "job_title"}
# Enquiry-type dropdowns / radio groups (Ray 15 Dec). Best first; never a client-side option unless nothing else fits.
SELECT_PREF = [r"^general(?:\s+(?:enquiry|enquiries|inquiry|inquiries|question|query|questions))?$",
               r"\bgeneral\s+(?:enquir|inquir|query|question)",
               r"\bcontractors?\b|\bsuppliers?\b|\btrades?(?:people|person|man|men)?\b|\bpartnership|"
               r"\bbusiness\s+(?:enquir|inquir|opportunit|development)|\bnew\s+business\b|\bb2b\b|work\s+with\s+us",
               r"^other\b|\bother\b|something\s+else|not\s+listed", r"\bgeneral\b",
               r"^(?:enquiry|inquiry|question|query|contact|information|info)$", r"enquir|inquir"]
RADIO_PREF = [r"\bgeneral\b", r"\bcontractors?\b|\bsuppliers?\b", r"^other\b|\bother\b", r"enquir|inquir", r"e-?mail"]
# client-side choices: only when a required field offers nothing better (we are not a landlord, tenant or vendor)
LAST_RESORT = [r"\blandlords?\b", r"\b(?:property|home)\s*owners?\b|\bowners?\b", r"\bleaseholders?\b",
               r"\btenants?\b", r"\bapplicants?\b", r"\blettings?\b|\brent(?:al|als|ing)?\b", r"\bsales?\b",
               r"\bbuy(?:er|ers|ing)?\b|\bpurchas", r"\bsell(?:er|ers|ing)?\b|\bvendors?\b", r"valuation"]
# never: these route us somewhere wrong (repair reports, complaints, jobs, bookings, payments...)
UNFIT = re.compile(r"report\s+(?:a\s+)?(?:repair|fault|defect|issue|problem)|repair\s+request|maintenance\s+(?:request|issue)|"
                   r"\bemergenc|\bcomplain|\bcareers?\b|\bjobs?\b|vacanc|recruit|\bpress\b|\bmedia\b|\bviewings?\b|"
                   r"book(?:ing)?\s+(?:a\s+)?(?:viewing|appointment|valuation)|\bpay(?:ment|ing)?\b|\barrears\b|\brent\s+account|"
                   r"unsubscribe|\bi\s+am\s+a\s+(?:resident|tenant|leaseholder)|\bresidents?\b", re.I)
TEXT_TYPES = {"text", "email", "tel", "url", "search", "textarea", "", "input"}


def _role(f: dict) -> str:
    if f["type"] == "email":
        return "email"
    if f["type"] == "tel":
        return "phone"
    key = " ".join((f["label"], f["name"], f["id"], f["ph"], f["ac"])).lower()
    for role, pat in ROLES:
        if re.search(pat, key):
            return role
    return "unknown"


def _real_options(options: list[dict], key: str = "t") -> list[dict]:
    return [o for o in options if o.get("v", "x") != "" and (o.get(key) or "").strip()
            and not re.match(r"^\s*(?:-+|please|select|choose|pick|\(?none\)?$|n/?a$)", o[key], re.I)]


def _pick_option(options: list[dict], prefs: list[str], key: str = "t") -> str | None:
    real = _real_options(options, key)
    for pat in prefs:
        for o in real:
            if re.search(pat, o[key], re.I) and not UNFIT.search(o[key]):
                return o["v"]
    return None


def pick_choice(options: list[dict], prefs: list[str], required: bool, key: str = "t") -> tuple[str | None, str]:
    """Enquiry-type choice. -> (value or None, how): 'preferred' | 'neutral' | 'last_resort' | 'none'.
    Optional fields only ever get a preferred option (otherwise left as the site set it). Required fields fall back
    to any neutral option, then a client-side one (landlord / tenant / valuation...), never an unfitting one."""
    pick = _pick_option(options, prefs, key)
    if pick is not None:
        return pick, "preferred"
    if not required:
        return None, "none"
    real = _real_options(options, key)
    neutral = [o for o in real if not UNFIT.search(o[key]) and not any(re.search(p, o[key], re.I) for p in LAST_RESORT)]
    if neutral:
        return neutral[0]["v"], "neutral"
    for pat in LAST_RESORT:
        for o in real:
            if re.search(pat, o[key], re.I) and not UNFIT.search(o[key]):
                return o["v"], "last_resort"
    return None, "none"


def _no_fit(label: str, options: list[dict], key: str = "t") -> str:
    shown = ", ".join(o[key].strip()[:25] for o in _real_options(options, key)[:4])
    return f"{label[:50]} (no fitting option{': ' + shown if shown else ''})"


def pick_form(forms: list[dict]) -> dict | None:
    """The general enquiry form: a visible <form> with a visible textarea, not a blog comment form."""
    best, best_score = None, -99
    for f in forms:
        if not f["vis"] or not any(x["tag"] == "textarea" and x["vis"] for x in f["fields"]):
            continue
        if "wp-comments-post" in f["action"] or f["id"] == "commentform":
            continue
        meta = " ".join((f["id"], f["cls"], f["action"], f["heading"], f["text"][:300]))
        score = (2 if CONTACT_LINK.search(meta) else 0) - (3 if RESIDENT.search(meta) or CAREERS.search(meta) else 0)
        if score > best_score:
            best, best_score = f, score
    return best


def no_solicitation(text: str) -> bool:
    sentences = re.split(r"(?<=[.!?])\s+|\n", text or "")
    return any(NO_SOLICIT.search(s) and not OWN_MAILINGS.search(s) for s in sentences)


def captcha_signals(info: dict) -> list[str]:
    sig = [s[:120] for s in info["iframes"] + info["scripts"] if CAPTCHA_SRC.search(s)]
    return sig + ["node:" + n for n in info["cap_nodes"]] + ["inline:" + m[:60] for m in info["inline_captcha"]]


def classify(info: dict, form: dict, identity: dict) -> tuple[dict, list[dict]]:
    """-> (notes, fill plan). The plan lists what to type/select/tick; executing it is submit.py's job."""
    plan: list[dict] = []
    fields_out, unfillable, captcha = [], [], captcha_signals(info)
    tickbox_label, marketing, message_seen, resident_field = "", 0, False, False
    last_resort: list[str] = []
    radios: dict[str, list[dict]] = {}
    for f in form["fields"]:
        t = f["type"]
        if t in ("hidden", "submit", "button", "image", "reset") or not f["vis"]:
            continue                                   # honeypots and hidden fields stay untouched
        label = f["label"] or f["ph"] or f["name"]
        key = " ".join((f["label"], f["name"], f["id"], f["ph"], f["group"])).lower()
        step = {"i": f["i"], "frame": form["frame"], "label": label[:80]}
        if QUIZ.search(key):
            captcha.append("field:" + label[:60])
            continue
        if t == "checkbox":
            role = "marketing" if MARKETING.search(key) else "privacy" if PRIVACY.search(key) else "checkbox"
            marketing += role == "marketing"
            if f["req"] and role == "privacy":
                tickbox_label = tickbox_label or label
                plan.append({**step, "act": "tick"})
            elif f["req"]:
                unfillable.append(label)               # never tick marketing or unknown boxes
        elif t == "radio":
            radios.setdefault(f["name"] or str(f["i"]), []).append(f)
            continue
        elif t == "file":
            role = "file"
            if f["req"]:
                unfillable.append(label)
        elif f["tag"] == "select":
            role = _role(f)
            if re.search(r"title|salutation", key) and any(o["t"].lower() == "mr" for o in f["options"]):
                choice = next(o["v"] for o in f["options"] if o["t"].lower() == "mr")
            else:
                choice, how = pick_choice(f["options"], SELECT_PREF, bool(f["req"]))
                if how == "last_resort":
                    last_resort.append(label[:60])
            if choice is not None:
                plan.append({**step, "act": "select", "value": choice})
            elif f["req"]:
                unfillable.append(_no_fit(label, f["options"]))
        elif t in TEXT_TYPES:
            role = _role(f)
            if f["tag"] == "textarea":
                role = "message" if not message_seen else "unknown"
                message_seen = True
            if role == "last_name" and not identity.get("form_last_name"):
                role = "unknown"
            if f["req"] and RESIDENT_FIELD.search(key):
                resident_field = True
            if role in FILLABLE and (f["req"] or role not in ("website", "job_title")):
                plan.append({**step, "act": "fill", "role": role, "maxlen": f["maxlen"]})
            elif f["req"]:
                unfillable.append(label)
        elif t == "number" and _role(f) == "phone":
            role = "phone"
            plan.append({**step, "act": "fill", "role": "phone_digits", "maxlen": f["maxlen"]})
        else:                                          # date, number, password, ... : nothing honest to put
            role = t
            if f["req"]:
                unfillable.append(label)
        fields_out.append({"label": label[:80], "type": t, "role": role, "required": bool(f["req"])})
    for name, group in radios.items():
        opts = [{"v": str(g["i"]), "t": g["label"]} for g in group]
        if any(g["req"] for g in group):
            pick, how = pick_choice(opts, RADIO_PREF, True)
            if how == "last_resort":
                last_resort.append((group[0]["group"] or name)[:60])
            if pick is None:
                unfillable.append(_no_fit(group[0]["group"][:80] or name, opts))
            else:
                plan.append({"i": int(pick), "frame": form["frame"], "act": "radio", "label": group[0]["group"][:80]})
        fields_out.append({"label": (group[0]["group"] or name)[:80], "type": "radio", "role": "choice",
                           "required": any(g["req"] for g in group)})
    meta = " ".join((form["text"], form["heading"], form["id"], form["cls"], form["action"]))
    path = re.sub(r"[-_/]+", " ", urlparse(info["url"]).path)
    notes = {
        "has_form": True, "form_url": info["url"], "captcha": bool(captcha), "captcha_signals": captcha[:6],
        "tickbox": bool(tickbox_label), "tickbox_label": tickbox_label[:120], "marketing_optins": marketing,
        "no_solicitation": no_solicitation(info["text"]) or no_solicitation(form["text"]),
        "resident_repair_form": bool(RESIDENT.search(meta) or RESIDENT.search(path) or resident_field),
        "careers": bool(CAREERS.search(form["heading"] + " " + form["text"][:500] + " " + path + " " + info["title"])),
        "unfillable_required": sorted(set(unfillable))[:10], "fields": fields_out,
        "choice_last_resort": last_resort[:4],
    }
    notes["usable"] = not (notes["captcha"] or notes["no_solicitation"] or notes["resident_repair_form"]
                           or notes["careers"] or notes["unfillable_required"])
    return notes, plan


INSPECT_BUDGET_S = 60


def _contact_links(info: dict, here: str) -> list[str]:
    host = (urlparse(here).hostname or "").removeprefix("www.")
    out: list[str] = []
    for href, text in info["links"]:
        p = urlparse(href)
        if p.scheme not in ("http", "https") or (p.hostname or "").removeprefix("www.") != host:
            continue
        url = href.split("#")[0]
        if url and url != here.split("#")[0] and url not in out and (CONTACT_LINK.search(p.path) or CONTACT_LINK.search(text)):
            out.append(url)
    return sorted(out, key=lambda u: "contact" not in urlparse(u).path.lower())[:3]


EMBED = re.compile(r"hsforms|hubspot|typeform|jotform|wix(?:static|forms)?|formstack|cognitoforms|wufoo|zohopublic|"
                   r"forms\.zoho|paperform|tally\.so|123formbuilder|formsite|gravityforms|ninja-forms|mailchimp", re.I)
TRANSIENT_STATUS = (429, 500, 502, 503, 504, 520, 521, 522, 523, 524)


def inspect_page(ctx, firm, page, deadline: float | None = None) -> tuple[dict, dict | None, list[dict]]:
    """Leaves `page` on the chosen form. -> (notes, form, plan).
    deadline (time.monotonic()) stops trying further pages once passed. notes['transient'] = True when nothing
    loaded because of timeouts / network / 5xx / 429 (worth one more try another day), never for 'no form'."""
    start = firm["form_url"] or firm["website"] or (f"https://{firm['domain']}" if firm["domain"] else None)
    if not start:
        return {"has_form": False, "reason": "no website"}, None, []
    queue, tried, errors, loaded = [start], [], [], 0
    while queue and len(tried) < 4:
        left = (deadline - time.monotonic()) if deadline else None
        if left is not None and left < 3:
            errors.append("time budget used up")
            break
        url = queue.pop(0)
        if url in tried:
            continue
        tried.append(url)
        if not ctx.fetcher.allowed(url):
            return {"blocked": True, "has_form": False, "reason": "robots.txt disallows", "form_url": url}, None, []
        status, blocked, err = B.goto(page, url, int(left * 1000) if left is not None else B.NAV_TIMEOUT_MS)
        if blocked and status in TRANSIENT_STATUS:
            return {"blocked": True, "has_form": False, "transient": True, "reason": f"busy (HTTP {status})",
                    "form_url": url}, None, []
        if blocked:
            return {"blocked": True, "has_form": False, "reason": f"blocked (HTTP {status})", "form_url": url}, None, []
        if err or status in TRANSIENT_STATUS:
            errors.append(err or f"HTTP {status}")
            continue
        if status >= 400:
            continue
        loaded += 1
        info = B.analyse(page)
        form = pick_form(info["forms"])
        if not form and EMBED.search(" ".join(info["scripts"] + info["iframes"])) and \
                (deadline is None or deadline - time.monotonic() > 8):
            page.wait_for_timeout(3000)            # embedded form still rendering: decide in the browser
            info = B.analyse(page)
            form = pick_form(info["forms"])
        if form:
            notes, plan = classify(info, form, dict(ctx.limits.get("identity", default={}) or {}))
            return notes, form, plan
        if len(tried) == 1:
            queue += _contact_links(info, info["url"])
    if errors and not loaded:
        return {"has_form": False, "transient": True, "reason": f"site not loading ({errors[0]})", "pages": tried}, None, []
    return {"has_form": False, "reason": "no general enquiry form found", "pages": tried}, None, []


def store_notes(ctx, firm_id: int, notes: dict) -> None:
    notes = {**notes, "inspected_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")}
    ctx.db.execute("UPDATE firms SET form_notes=?, form_url=COALESCE(?, form_url), updated_at=datetime('now') WHERE id=?",
                   (json.dumps(notes), notes.get("form_url") if notes.get("has_form") else None, firm_id))


def inspect_form(ctx, firm_id: int, *, browser=None) -> dict:
    """Load the firm's contact page, find the general enquiry form, store firms.form_notes/form_url, return notes."""
    firm = ctx.db.one("SELECT * FROM firms WHERE id=?", (firm_id,))
    if firm is None:
        return {"has_form": False, "reason": "unknown firm"}
    if browser is None:              # the checker's lane: own browser, hard time limit so a hanging site can't stall it
        with B.managed_session() as sess:
            with B.Watchdog(sess, INSPECT_BUDGET_S + 15) as wd:
                try:
                    return inspect_form(ctx, firm_id, browser=sess.get())
                except Exception as e:
                    if not wd.fired:
                        raise
                    return {"has_form": False, "transient": True, "reason": f"site hung ({type(e).__name__})"}
    page = B.new_page(browser)
    try:
        notes, _, _ = inspect_page(ctx, firm, page, time.monotonic() + INSPECT_BUDGET_S)
    finally:
        B.close_page(page)
    store_notes(ctx, firm_id, notes)
    return notes
