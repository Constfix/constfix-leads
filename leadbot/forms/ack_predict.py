"""Will this site send us an automatic "thanks for your enquiry" email? (INV3, Ray 15 Dec 01:48 Tbilisi: "before
submitting, can you tell whether the site will send an automated email?")

A PRE-SEND prediction, stored on the form message right before the click, from what the page shows:
  (a) the form tool: WordPress plugins (Contact Form 7, Elementor, WPForms, Gravity, plain WordPress) only email the
      site owner unless someone adds an autoresponder -> unlikely; hosted tools and estate-agent website platforms
      (Fluent, Ninja, Formstack, HubSpot, Wix, Jotform, Typeform, Zoho, Pipedrive, Homeflow, EstateApps, AgentPlus,
      Reapit, Alto, Street) often send one -> likely. Once a tool has >= MIN_SENDS sends with a known outcome, its
      MEASURED rate (learn_rates, daily job) replaces the default, so the prediction improves itself;
  (b) the page promising one ("you will receive a confirmation email", "we'll email you a copy", "check your inbox");
  (c) a "send me a copy" tick box that our plan ticks -> yes;
  (d) this firm's earlier result: it auto-replied before -> yes; an accepted form got nothing in 3 days -> unlikely.
-> (verdict, reason): yes | likely | unlikely | unknown, reason <= 80 chars.

The prediction never changes who gets a form or whether it is sent: it is written down and reported, nothing else.
"""
from __future__ import annotations

import json
import re

MIN_SENDS = 10            # a tool's measured rate is used once this many of its sends have a known outcome
LIKELY_AT, UNLIKELY_AT = 0.5, 0.2
KV_RATES = "ack_tool_rates"

# tool -> default expectation (before we have our own numbers)
DEFAULTS = {
    "Contact Form 7": "unlikely", "Elementor": "unlikely", "WPForms": "unlikely", "Gravity Forms": "unlikely",
    "WordPress (other plugin)": "unlikely", "Formspree": "unlikely",
    "Fluent Forms": "likely", "Ninja Forms": "likely", "Formstack": "likely", "HubSpot": "likely", "Wix": "likely",
    "Jotform": "likely", "Typeform": "likely", "Zoho Forms": "likely", "Pipedrive": "likely", "Homeflow": "likely",
    "EstateApps": "likely", "AgentPlus": "likely", "Reapit": "likely", "Alto": "likely", "Street": "likely",
}
WHY_DEFAULT = {"unlikely": "{t} usually only emails the site owner",
               "likely": "{t} sites often send an automatic reply"}

# (regex, tool). Checked on the FORM first (class / id / action / its frame's URL), then the page's iframes and
# scripts: a HubSpot iframe on a WordPress page is a HubSpot form.
TOOLS = (
    (r"hsforms|hs-form|hbspt|hubspot", "HubSpot"),
    (r"jotform", "Jotform"),
    (r"typeform", "Typeform"),
    (r"zohopublic|forms\.zoho|zfweb|zoho\.(?:com|eu)/.*form", "Zoho Forms"),
    (r"pipedrive", "Pipedrive"),
    (r"formstack", "Formstack"),
    (r"homeflow", "Homeflow"),
    (r"estateapps", "EstateApps"),
    (r"agentplus|agent-plus", "AgentPlus"),
    (r"reapit", "Reapit"),
    (r"vebra|altoagent|alto\.zoopla|zoopla\.co\.uk/alto", "Alto"),
    (r"\bstreet\.co\.uk", "Street"),
    (r"wpcf7", "Contact Form 7"),
    (r"elementor-form|elementor_form", "Elementor"),
    (r"wpforms", "WPForms"),
    (r"\bgform|gravityforms|gravity-forms", "Gravity Forms"),
    (r"fluentform|fluent_form|fluent-form|frm-fluent", "Fluent Forms"),
    (r"\bnf-form|ninja-forms|ninja_forms", "Ninja Forms"),
    (r"formidable|frm-show-form", "Formidable"),
    (r"formspree", "Formspree"),
    (r"parastorage|wixstatic|\bwix\b|wix-forms", "Wix"),
    (r"squarespace", "Squarespace"),
    (r"wp-content|wp-json|admin-ajax\.php|wp-includes", "WordPress (other plugin)"),
)

PROMISE = re.compile(
    r"(?:you|we)(?:'ll|’ll| will| should)? (?:also )?(?:receive|get|be sent|send you|email you) (?:a |an )?"
    r"(?:confirmation|copy|acknowledg|receipt|automated|automatic)[^.]{0,30}(?:e-?mail|message)?|"
    r"(?:we(?:'ll|’ll| will) )?e-?mail you a copy|confirmation (?:e-?mail|message) will be sent|"
    r"check your (?:inbox|e-?mail)", re.I)
COPY_BOX = re.compile(r"(?:send|email|e-mail|cc) (?:me |myself )?a copy|copy (?:of (?:this|my|the) "
                      r"(?:message|enquiry|inquiry|form|submission) )?to (?:me|myself|my (?:e-?mail|inbox))|"
                      r"\bcc (?:me|myself)\b|receive a copy", re.I)

SIGNALS_JS = r"""(fi) => {
  const scripts = Array.from(document.scripts).map(s => s.src).filter(Boolean).slice(0, 80);
  const iframes = Array.from(document.querySelectorAll('iframe')).map(f => f.src || '').filter(Boolean).slice(0, 20);
  const gen = (document.querySelector('meta[name=generator]') || {}).content || '';
  return { scripts, iframes, generator: gen, url: location.href };
}"""


def detect_tool(form: dict | None, sig: dict | None) -> str | None:
    """The form tool from the chosen form and the page's iframes / scripts, or None."""
    form, sig = form or {}, sig or {}
    own = " ".join(str(form.get(k) or "") for k in ("cls", "id", "action")) + " " + str(sig.get("frame_url") or "")
    page = " ".join([*(sig.get("iframes") or []), *(sig.get("scripts") or []), str(sig.get("generator") or "")])
    for blob in (own, page):
        for rx, name in TOOLS:
            if re.search(rx, blob, re.I):
                return name
    return None


def copy_box(form: dict | None, plan: list[dict] | None) -> str | None:
    """'ticked' (a 'send me a copy' box our plan ticks), 'present' (there, not ticked by us) or None."""
    boxes = [f for f in (form or {}).get("fields") or [] if (f.get("type") or "").lower() == "checkbox"
             and COPY_BOX.search(" ".join(str(f.get(k) or "") for k in ("label", "name", "id", "note")))]
    if not boxes:
        return None
    ticked = {st.get("i") for st in plan or [] if st.get("act") in ("tick", "check", "copy")}
    return "ticked" if any(b.get("i") in ticked for b in boxes) else "present"


def rates(db) -> dict:
    try:
        return json.loads(db.kv_get(KV_RATES) or "{}")
    except (ValueError, TypeError):
        return {}


def by_tool(tool: str | None, learned: dict | None = None) -> tuple[str, str]:
    """The expectation for a form tool: its measured rate once it has MIN_SENDS known outcomes, else the default."""
    if not tool:
        return "unknown", "form tool not recognised"
    got = (learned or {}).get(tool)
    if got and int(got[0]) >= MIN_SENDS:
        n, acks = int(got[0]), int(got[1])
        r = acks / n
        verdict = "likely" if r >= LIKELY_AT else "unlikely" if r <= UNLIKELY_AT else "unknown"
        return verdict, f"{acks} of {n} {tool} sites auto-replied"[:80]
    d = DEFAULTS.get(tool)
    if d:
        return d, WHY_DEFAULT[d].format(t=tool)[:80]
    return "unknown", f"{tool}: no data yet"[:80]


def history(db, firm_id: int | None, domain: str | None, before: str | None = None) -> str | None:
    """'acked' (the firm auto-replied to us before), 'silent' (an accepted form got nothing in 3 days), or None."""
    if not firm_id:
        return None
    try:
        if db.scalar("SELECT 1 FROM replies WHERE firm_id=? AND category='autoack' AND received_at < ? LIMIT 1",
                     (firm_id, before or "9999")):
            return "acked"
        if db.scalar("SELECT 1 FROM messages WHERE firm_id=? AND channel='form' AND ack_state='none' LIMIT 1",
                     (firm_id,)):
            return "silent"
    except Exception:          # tracking columns not there yet
        return None
    return None


def predict(tool: str | None, page_text: str = "", copy: str | None = None, hist: str | None = None,
            learned: dict | None = None) -> tuple[str, str]:
    """-> (yes | likely | unlikely | unknown, reason). Strongest signal first."""
    if copy == "ticked":
        return "yes", "we tick their 'send me a copy' box"
    m = PROMISE.search(page_text or "")
    if m:
        return "yes", f"the page says: '{m.group(0)[:50]}'"[:80]
    if hist == "acked":
        return "yes", "they auto-replied to us before"
    if hist == "silent":
        return "unlikely", "no automatic reply to our last form"
    return by_tool(tool, learned)


def before_click(ctx, page, form: dict, plan: list[dict], firm, mid: int) -> tuple[str, str] | None:
    """Called right before Send. Reads the page, stores form_tool / ack_predict / ack_predict_why on the message.
    Never raises and never changes what happens next."""
    try:
        sig = {}
        try:
            sig = page.frames[0].evaluate(SIGNALS_JS, 0) or {}
            sig["frame_url"] = page.frames[form["frame"]].url if form.get("frame") else ""
        except Exception:
            pass
        tool = detect_tool(form, sig)
        text = " ".join([str(form.get("text") or ""), str(form.get("heading") or "")])
        hist = history(ctx.db, firm["id"], firm["domain"] if "domain" in firm.keys() else None)
        verdict, why = predict(tool, text, copy_box(form, plan), hist, rates(ctx.db))
        ctx.db.execute("UPDATE messages SET form_tool=?, ack_predict=?, ack_predict_why=? WHERE id=?",
                       (tool, verdict, why, mid))
        return verdict, why
    except Exception:
        return None


def learn_rates(ctx, days: int = 30) -> dict:
    """Daily: each tool's real automatic-reply rate from our own sends (accepted forms whose 3-day wait is over or
    that got a reply). Stored for predict(); tools under MIN_SENDS keep their defaults."""
    from datetime import timedelta, timezone
    out: dict[str, list[int]] = {}
    since = (ctx.now() - timedelta(days=int(days))).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    try:
        rows = ctx.db.all("SELECT COALESCE(form_tool, provider) tool, ack_state FROM messages WHERE channel='form' "
                          "AND track_state='accepted' AND ack_state IN ('received','none') AND sent_at >= ?", (since,))
    except Exception:
        rows = []
    for r in rows:
        if not r["tool"]:
            continue
        n = out.setdefault(r["tool"], [0, 0])
        n[0] += 1
        n[1] += r["ack_state"] == "received"
    ctx.db.kv_set(KV_RATES, json.dumps(out, sort_keys=True))
    ctx.db.log_event("ack_rates_learned", source="forms", data={"days": days, "tools": out})
    return out
