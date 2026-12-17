"""Why didn't the form go, and what can we honestly fix? (agent 2, 15 Dec: live 'form unchanged' / 'validation')

- the right Send button: the one next to our message box (multi-button and ASP.NET forms hold a search box, a
  newsletter box...), a button outside the <form> (form="id"), or a type=button / link with a JS handler
- a Send button that stays greyed out (Wix and other JS forms keep it disabled until their own checks pass): we
  fire the input / change / blur events those frameworks listen to, try our phone number in other formats, leave
  an optional box the site won't accept empty, and only then give up - never a click on a disabled button
- after the click: the site's own error words ('Please enter a valid phone number', 'You must accept the privacy
  policy', 'reCAPTCHA verification failed') -> another phone format, the privacy tick (when Ray allows it), or
  'CAPTCHA refused' (the firm then goes to Ray's CAPTCHA queue). Marketing boxes are never ticked.
"""
from __future__ import annotations

import re

# BUG1 (live 15 Dec #327 defoelettings: the '17:00' time-slot button was pressed as Send - 27 slot buttons in the
# form - and their system booked a valuation at our address for Wed 16 Dec 17:00). A booking control is never Send:
# a time / date / day button, or 'Book ...', 'Reserve', 'Schedule', 'Confirm booking', 'Request a viewing'...
BOOK_LABEL_SRC = (r"^\W*\d{1,2}(?:[:.]\d{2})?\s*(?:am|pm|a\.m\.|p\.m\.)?\W*$|"                      # 17:00, 9am, 14
                  r"^\W*(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?(?:\W+\d{1,2}\b.*)?$|"                # Wed, Mon 21
                  r"^\W*\d{1,2}(?:st|nd|rd|th)?\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b|"
                  r"^\W*(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{1,2}\b|"
                  r"^\W*(?:morning|afternoon|evening|today|tomorrow)\W*$|"
                  r"\bbook(?:ing)?\b|\breserve\b|\bschedule\b|\bconfirm\s+(?:my\s+|the\s+|your\s+)?(?:slot|time|date|"
                  r"appointment|viewing|valuation|visit|stay)\b|\brequest\s+(?:an?\s+|my\s+)?(?:free\s+)?(?:viewing|"
                  r"valuation|appraisal|appointment)\b|\bcash\s+offer\b|\bstart\s+(?:a|my|your)\s+claim\b|"
                  r"\bapply\s+(?:now|for|to)\b")
BOOK_LABEL = re.compile(BOOK_LABEL_SRC, re.I)

SEND_WORDS = (r"\b(?:send|submit|enquire|enquiry|get\s+in\s+touch|let'?s\s+talk|contact\s+(?:us|me)|message\s+us|"
              r"request\s+(?:a\s+)?(?:call|quote|callback)|go|post|done|ok)\b|^\s*(?:➜|→|>)\s*$")
NOT_SEND = (r"\b(?:search|subscribe|sign\s*up|newsletter|log\s*in|login|sign\s*in|reset|clear|cancel|back|previous|"
            r"prev|upload|browse|attach|add\s+file|choose\s+file|next|continue|book\s+(?:a\s+)?viewing|valuation|"
            r"close|menu|accept|reject|cookie)\b|" + r"(?:" + BOOK_LABEL_SRC + r")")

FIND_SEND_JS = r"""
([formIndex, sendSrc, notSrc]) => {
  const SEND = new RegExp(sendSrc, 'i'), NOT = new RegExp(notSrc, 'i');
  const vis = el => { if (!el || !el.getClientRects().length) return false; const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05; };
  const txt = el => ((el.innerText || el.value || el.getAttribute('aria-label') || el.title || '') + '').replace(/\s+/g, ' ').trim();
  document.querySelectorAll('[data-lbsend]').forEach(e => e.removeAttribute('data-lbsend'));
  const f = document.querySelector('[data-lbf="' + formIndex + '"]'); if (!f) return null;
  const msg = f.querySelector('textarea') || f;
  const isSubmit = b => (b.tagName === 'BUTTON' && (b.getAttribute('type') || 'submit').toLowerCase() === 'submit') ||
                        (b.tagName === 'INPUT' && /^(submit|image)$/i.test(b.type));
  // + plain '#' links: a contact widget's Send is often <a href="#">Send message</a> (IMP6; it only wins on its words)
  const sel = 'button, input[type=submit], input[type=image], input[type=button], a[role=button], [role=button], a.btn, a.button, a[href^="javascript"], a[href="#"], a:not([href])';
  const inside = Array.from(f.querySelectorAll(sel));
  const outside = f.id ? Array.from(document.querySelectorAll('[form="' + CSS.escape(f.id) + '"]')).filter(b => !f.contains(b)) : [];
  let near = [];       // a JS 'Send' button just after the form (same wrapper), not in another form
  let w = f.parentElement;
  for (let k = 0; k < 2 && w && w !== document.body; k++, w = w.parentElement)
    near = near.concat(Array.from(w.querySelectorAll(sel)).filter(b => !f.contains(b) && !b.closest('form')));
  // CONV1 (live #869 bearestateagents): a map's own controls are never Send - Google Maps' 'can't load Google Maps
  // correctly' notice has an 'OK' button (class dismissButton) and 'OK' is a Send word
  const MAP = '.gm-style, .gm-err-container, .leaflet-container, .mapboxgl-map, .maplibregl-map, .ol-viewport, ' +
              '[aria-roledescription="map"]';
  const onMap = b => !!b.closest(MAP) || /(?:^|\s)dismissButton(?:\s|$)/.test(typeof b.className === 'string' ? b.className : '');
  const all = [...new Set([...inside, ...outside, ...near])].filter(b => vis(b) && !onMap(b));
  const disabled = b => !!(b.disabled || b.getAttribute('aria-disabled') === 'true' || b.closest('fieldset[disabled]') ||
    /(?:^|\s)(?:is-)?disabled(?:\s|$)/i.test(typeof b.className === 'string' ? b.className : '') ||
    getComputedStyle(b).pointerEvents === 'none');
  const after = b => !!(msg.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
  const APP = /whatsapp|\b(?:compose|prepare|draft)\b.{0,25}\b(?:e-?mail|mail)\b|\b(?:e-?mail|mail)\s+app\b/i;
  const score = b => { const t = txt(b); let s = 0;
    if (NOT.test(t)) s -= 10;
    if (APP.test(t)) s -= 3;              // BUG2: a 'Send via WhatsApp' / 'Compose the email' next to a real Send loses
    if (SEND.test(t)) s += 4;
    if (isSubmit(b)) s += 3;
    if (f.contains(b)) s += 2; else if (outside.includes(b)) s += 2;
    if (after(b)) s += 2;
    if (!t) s -= 1;
    return s; };
  let best = null, bs = -1e9, dist = 1e9;
  const order = Array.from(document.querySelectorAll('*'));
  const mi = order.indexOf(msg);
  for (const b of all) { const s = score(b), d = Math.abs(order.indexOf(b) - mi);
    if (s > bs || (s === bs && d < dist)) { best = b; bs = s; dist = d; } }
  if (!best || bs < 2) return {found: false, count: all.length};
  best.setAttribute('data-lbsend', '1');
  return {found: true, text: txt(best).slice(0, 40), inside: f.contains(best), submit: isSubmit(best),
          disabled: disabled(best), count: all.length, aspnet: !!document.querySelector('input[name="__VIEWSTATE"]')};
}
"""
DISABLED_JS = r"""
() => { const b = document.querySelector('[data-lbsend]'); if (!b) return null;
  return !!(b.disabled || b.getAttribute('aria-disabled') === 'true' || b.closest('fieldset[disabled]') ||
    /(?:^|\s)(?:is-)?disabled(?:\s|$)/i.test(typeof b.className === 'string' ? b.className : '') ||
    getComputedStyle(b).pointerEvents === 'none'); }
"""
INVALID_JS = r"""
(formIndex) => {
  const f = document.querySelector('[data-lbf="' + formIndex + '"]'); if (!f) return [];
  const vis = el => { if (!el || !el.getClientRects().length) return false; const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none'; };
  const out = [];
  for (const el of f.querySelectorAll('input, select, textarea')) {
    if (/^(hidden|submit|button|image|reset)$/i.test(el.type || '')) continue;
    const bad = (el.willValidate && el.validity && !el.validity.valid) || el.getAttribute('aria-invalid') === 'true';
    if (!bad) continue;
    if (!vis(el) && !(el.type === 'checkbox' || el.type === 'radio' || el.tagName === 'SELECT')) continue;
    const lab = ((el.labels && el.labels[0] && el.labels[0].innerText) || el.getAttribute('aria-label') ||
                 el.placeholder || el.name || el.type || '').replace(/\s+/g, ' ').trim().slice(0, 40);
    out.push({i: el.getAttribute('data-lb'), label: lab, type: (el.type || el.tagName).toLowerCase(),
              required: !!(el.required || el.getAttribute('aria-required') === 'true'),
              checked: !!el.checked, why: (el.validationMessage || '').slice(0, 80)});
  }
  return out.slice(0, 8);
}
"""
UNTICKED_JS = r"""
(formIndex) => {
  const f = document.querySelector('[data-lbf="' + formIndex + '"]'); if (!f) return [];
  const txt = el => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, ' ').trim();
  for (const c of f.querySelectorAll('input[type=checkbox]'))
    if (!c.getAttribute('data-lb')) c.setAttribute('data-lb', 'n' + (window.__lbNew = (window.__lbNew || 0) + 1));
  return Array.from(f.querySelectorAll('input[type=checkbox]')).filter(c => !c.checked && c.getAttribute('data-lb'))
    .map(c => ({i: c.getAttribute('data-lb'),
                label: (txt(c.labels && c.labels[0]) || txt(c.closest('label')) || txt(c.closest('.wpcf7-list-item')) ||
                        txt(c.parentElement) || c.name || '').slice(0, 200)}));
}
"""

EMPTY_JS = r"""
(formIndex) => {
  const f = document.querySelector('[data-lbf="' + formIndex + '"]'); if (!f) return [];
  const vis = el => { if (!el || !el.getClientRects().length) return false; const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05; };
  const out = [];
  for (const el of f.querySelectorAll('input, select, textarea')) {
    if (/^(hidden|submit|button|image|reset|checkbox|radio|file|search)$/i.test(el.type || '') || !vis(el)) continue;
    if ((el.value || '').trim()) continue;
    const r = el.getBoundingClientRect(); if (r.width < 2 || r.height < 2) continue;
    if (!el.getAttribute('data-lb')) el.setAttribute('data-lb', 'n' + (window.__lbNew = (window.__lbNew || 0) + 1));
    const lab = ((el.labels && el.labels[0] && el.labels[0].innerText) || el.getAttribute('aria-label') ||
                 el.placeholder || el.name || '').replace(/\s+/g, ' ').replace(/\*/g, '').trim().slice(0, 30);
    // BUG2: a spam trap (honeypot) the site hides from people - never answered (live 15 Dec: 'Leave this field
    // empty', '_honey' got 'a line about us' after an error, so their anti-spam binned the resend)
    const inF = (sel) => { const a = el.closest(sel); return !!a && a !== f && f.contains(a); };
    const pe = el.parentElement;               // the box's own wrapper only (never the whole form's text)
    const own = pe && pe !== f && pe.querySelectorAll('input:not([type=hidden]), select, textarea').length <= 1
      ? (pe.innerText || '') : '';
    const hp = inF('.gform_validation_container, [class*="honeypot" i], [id*="honeypot" i], [class*="hp-field"], ' +
                   '.ohnohoney, .akismet-fields-container, .wpforms-field-hp, .nf-field-hp, [class*="-hp-"]') ||
               inF('[aria-hidden="true"]') || el.getAttribute('tabindex') === '-1' ||
               r.right + (window.scrollX || 0) < 0 || r.bottom + (window.scrollY || 0) < -100 ||
               /leave\s+(?:this|it)\s+(?:field\s+|box\s+)?(?:blank|empty)|if\s+you\s+are\s+(?:a\s+)?human/i.test(own);
    if (lab && !/search/i.test(lab))
      out.push({label: lab, hp, i: el.getAttribute('data-lb'), tag: el.tagName.toLowerCase(), type: (el.type || '').toLowerCase(),
                name: el.name || '', maxlen: el.maxLength > 0 ? el.maxLength : null,
                options: el.tagName === 'SELECT' ? Array.from(el.options).map(o => ({v: o.value, t: (o.text || '').trim()})) : null});
  }
  return out.slice(0, 8);
}
"""

# the site's own error words (shown after the click). CAPTCHA words only count next to a failure word.
CAPTCHA_ERR = re.compile(
    r"(?:re-?captcha|h-?captcha|captcha|turnstile|anti-?spam|spam\s+(?:check|protection|filter)|security\s+check|"
    r"human\s+verification|bot\s+(?:check|detection))\W+(?:\w+\W+){0,6}?(?:fail\w*|invalid|error|incorrect|wrong|"
    r"could\s*n[o']t|unable|not\s+(?:verified|valid|complete)|expired|required|missing)|"
    r"(?:fail\w*|invalid|error|incorrect|could\s*n[o']t|unable|please\s+(?:complete|confirm|tick|check|verify))\W+"
    r"(?:\w+\W+){0,6}?(?:re-?captcha|h-?captcha|captcha|turnstile|spam\s+check|security\s+check|"
    r"you\s+are\s+(?:a\s+)?human|you(?:'re|\s+are)\s+not\s+a\s+robot)|"
    r"verification\s+(?:has\s+)?failed|are\s+you\s+(?:a\s+)?(?:robot|human)\??|suspected\s+spam|flagged\s+as\s+spam|"
    r"spam\s+detected|detected\s+as\s+spam|looks?\s+like\s+spam|"
    # 'Verification: Please confirm you're human.' (live 15 Dec): a hidden CAPTCHA -> Ray's CAPTCHA queue
    r"(?:confirm|verify|prove|show)\s+(?:that\s+)?you(?:'|’)?re\s+(?:a\s+)?(?:human|real|not\s+a\s+(?:ro)?bot)|"
    r"(?:confirm|verify|prove)\s+(?:that\s+)?you\s+are\s+(?:a\s+)?(?:human|real|not\s+a\s+(?:ro)?bot)|"
    r"you(?:'|’)?re\s+not\s+a\s+(?:ro)?bot|human\s+verification|"
    # CONV1 (live 16 Dec #663 stgeorgespark: 'It appears you are not Human, if you are please try again!' after Send)
    r"(?:appears|seems)\s+(?:that\s+)?you\s+are\s+not\s+(?:a\s+)?human|you\s+are\s+not\s+(?:a\s+)?human\b|"
    # CONV1 (live 16 Dec #682 goodbyeasbestos, Contact Form 7 'validation_failed'): an anti-spam plugin's own refusal
    # under the first box, 'Spamming or your Javascript is disabled !!' - a bot check, never got round
    r"spamming\W+(?:\w+\W+){0,3}?javascript|spam\w*\W+or\W+(?:your\W+)?javascript\W+is\W+(?:disabled|off)|"
    # FORMS-SPEED 17 Dec (live #824 fspm.co.uk, logged 'not sure: left the form page, the server took it'): after Send
    # their server showed a picture of letters - 'To identify this submission as a genuine enquiry, please enter the
    # above text and click proceed'. An image CAPTCHA: nothing was delivered, never typed in (the CAPTCHA route)
    r"(?:enter|type)\s+the\s+(?:above|below)\s+(?:text|code|characters|letters|words?)\b|"
    r"(?:enter|type)\s+the\s+(?:text|code|characters|letters|words?)\s+(?:shown|above|below|in\s+the\s+(?:image|picture))|"
    r"identify\s+this\s+(?:submission|enquiry|message)\s+as\s+(?:a\s+)?genuine", re.I)
# their own mail is broken: the message never reaches them (live 15 Dec: 'SMTP Error: Could not authenticate',
# CF7 mail_failed, 'Something went wrong. Please ... email us directly at x@...', 'could not be sent. Please email ...')
MAIL_BROKEN = re.compile(
    r"\bsmtp\b|mail_failed|own\s+email\s+is\s+broken|could\s*n[o']t\s+authenticate|phpmailer|"
    # INV1 (live 15 Dec, NC Safety Solutions): 'Email sending is not configured'
    r"(?:e-?mail|mail)\s+sending\s+is\s+not\s+(?:configured|set\s+up|enabled)|not\s+configured\s+to\s+send|"
    r"could\s+not\s+instantiate\s+mail|mail\(\)\s+(?:has\s+been\s+)?disabled|"
    r"mail(?:er)?\s+(?:server\s+|function\s+)?(?:error|failure|failed)|(?:failed|unable)\s+to\s+send\s+(?:the\s+)?(?:e-?mail|mail)|"
    r"(?:e-?mail|contact)\s+us\s+(?:directly\s+)?(?:at|on|via)\s+\S*@|please\s+e-?mail\s+(?:us\s+)?(?:directly\s+)?(?:at\s+|on\s+)?\S*@",
    re.I)
# a bare 'ERROR - TRY AGAIN' / 'Something went wrong, please try again' with no box named (live 15 Dec, apexairspace):
# a fresh page and one more try; the same answer again -> Ray's 'send by hand' list
TRY_AGAIN = re.compile(r"^\W*(?:error\W*)?(?:-\W*)?(?:please\s+)?try\s+again\W*$|something\s+went\s+wrong|"
                       r"an?\s+(?:unexpected\s+)?error\s+(?:has\s+)?occurred|(?:could\s*n[o']t|unable\s+to)\s+(?:submit|send)"
                       r"\s+(?:the\s+|your\s+)?(?:form|message|enquiry)\W*(?:please\s+)?try\s+again|"
                       # CONV1 (live 16 Dec #730 coverahousing 'Sorry, that didn't send. Please try again, or call ...',
                       # #780 alixproperty 'Failed to fetch', #571 'Sorry we are unable to complete your request')
                       r"\b(?:did\s*n[o']t|did\s+not)\s+send\b|\b(?:was\s*n[o']t|was\s+not)\s+sent\b|failed\s+to\s+fetch|"
                       r"networkerror\s+when\s+attempting|unable\s+to\s+complete\s+(?:your|the|this)\s+request", re.I)
# an expired page: 'Please refresh the page and try again' (live 15 Dec), expired nonce / session / token
STALE = re.compile(r"refresh\s+(?:the|this)\s+page|reload\s+(?:the|this)\s+page|page\s+(?:has\s+)?expired|"
                   r"session\s+(?:has\s+)?(?:expired|timed\s+out)|(?:invalid|expired)\s+(?:security\s+)?(?:token|nonce|key)|"
                   r"\bnonce\b|\bcsrf\b|token\s+mismatch", re.I)
# a firewall / anti-spam block page after the click: we stop there, never try to get round it
WAF = re.compile(r"you\s+have\s+been\s+blocked|access\s+(?:to\s+this\s+(?:site|page|website)\s+)?(?:has\s+been\s+)?"
                 r"(?:denied|limited|restricted|blocked)|request\s+(?:was\s+|has\s+been\s+)?(?:blocked|rejected|denied)|"
                 r"\bnot\s+acceptable!?|mod_?security|\bwordfence\b|sucuri\s+website\s+firewall|cloudflare\s+ray\s+id|"
                 r"\b403\s+forbidden\b|web\s+application\s+firewall|blocked\s+by\s+(?:the\s+)?(?:site'?s?\s+)?"
                 r"(?:firewall|security)", re.I)
BUSY_JS = r"""
(formIndex) => {
  const vis = el => { if (!el || !el.getClientRects().length) return false; const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05; };
  const f = document.querySelector('[data-lbf="' + formIndex + '"]'); if (!f) return false;
  let w = f; for (let k = 0; k < 2 && w.parentElement && w.parentElement !== document.body; k++) w = w.parentElement;
  if (f.getAttribute('aria-busy') === 'true' || w.querySelector('[aria-busy="true"]')) return true;
  for (const e of w.querySelectorAll('[class*="spinner" i], [class*="loading" i], [class*="loader" i], [class*="sending" i], ' +
                                     '[class*="submitting" i], .fa-spin, [class*="is-busy" i], [class*="processing" i]'))
    if (vis(e)) return true;
  const b = document.querySelector('[data-lbsend]');
  return !!(b && /sending|please\s+wait|submitting|processing|loading/i.test((b.innerText || b.value || '') + ''));
}
"""
# a <form>'s own check, or for a contact widget (no <form>, IMP6 16 Dec) the browser check of each of its boxes
# CONV1 (live #778 wfs.uk.com, WPForms, novalidate): required boxes their conditional logic keeps HIDDEN (whole field
# wrapper not shown: 'Organisation Name', 'Postcode', 'Which sector' until 'New Customer' is picked) made the browser's
# own check fail for ever, so Send was never pressed ('browser validation stopped the form', no box named). A form that
# switches the browser's check off (novalidate) is checked by its own script, which skips hidden fields - so a box whose
# whole field is hidden doesn't count there. A box hidden behind a drawn list still counts (its field shows); a form
# that keeps the browser's check is judged by it exactly as before.
VALID_JS = ("f => { if (f.checkValidity && !f.noValidate) return f.checkValidity();"
            " const shown = e => { if (e.getClientRects().length) return true;"
            " const w = e.closest('.wpforms-field, .gfield, .elementor-field-group, .form-group, .frm_form_field, "
            ".nf-field-container, .ff-el-group, .field, label, p, li'); return !!(w && w !== f && w.getClientRects().length); };"
            " return Array.from(f.querySelectorAll('input, select, textarea'))"
            ".every(e => !e.willValidate || e.checkValidity() || !shown(e)); }")


PHONE_ERR = re.compile(r"phone|telephone|\btel\b|mobile|contact\s+number|valid\s+number|digits", re.I)
PRIVACY_ERR = re.compile(r"privacy|consent|agree|accept|terms|gdpr|tick|check\s+(?:the\s+)?box|confirm\s+that", re.I)
# Ray 16 Dec 04:30: the form's own error says its marketing box MUST be ticked ('You must agree to receive updates')
MARKETING_ERR = re.compile(r"marketing|newsletter|subscri|opt[\s-]?in|\bupdates\b|communications?|mailing", re.I)
MUST_ERR = re.compile(r"\bmust\b|required|please\s+(?:tick|check|accept|agree|confirm|select|opt)|need\s+to|have\s+to|"
                      r"to\s+continue|to\s+proceed", re.I)


def _count(rx, s: str) -> int:
    return len(rx.findall(s or ""))


def new_captcha_refusal(before: dict, after: dict) -> str | None:
    """'reCAPTCHA verification failed' / 'Please complete the captcha' newly on the page -> those words."""
    if _count(CAPTCHA_ERR, after.get("all")) <= _count(CAPTCHA_ERR, before.get("all")):
        return None
    m = None
    for seg in (after.get("added") or "").split(" | ") + [after.get("near") or "", after.get("all") or ""]:
        m = CAPTCHA_ERR.search(seg)
        if m and seg.strip():
            s = seg if len(seg) <= 120 else seg[max(0, m.start() - 40): m.end() + 40]
            return " ".join(s.split())[:100]
    return "CAPTCHA check failed"


def new_error_words(before: dict, after: dict, rx) -> str:
    """The new error line itself (what the site said), from what appeared after the click; '' if not found."""
    seen = (before.get("all") or "")
    for seg in (after.get("added") or "").split(" | ") + (after.get("near") or "").split(" | "):
        seg = " ".join(seg.split())
        if seg and rx.search(seg) and seg not in seen and len(seg) <= 200:
            return seg[:100]
    a = after.get("all") or ""
    for m in rx.finditer(a):
        s = " ".join(a[max(0, m.start() - 50): m.end() + 50].split())
        if s and s not in seen:
            return s[:100]
    return ""


def find_send(page, form: dict) -> dict:
    """Mark the form's Send button ([data-lbsend]). -> {found, text, inside, submit, disabled, count, aspnet}."""
    try:
        r = page.frames[form["frame"]].evaluate(FIND_SEND_JS, [form["index"], SEND_WORDS, NOT_SEND])
    except Exception:
        r = None
    return r or {"found": False}


def send_disabled(page, form: dict) -> bool:
    try:
        return bool(page.frames[form["frame"]].evaluate(DISABLED_JS))
    except Exception:
        return False


def busy(page, form: dict) -> bool:
    """A spinner / 'Sending...' / aria-busy next to the form: their page is still sending it."""
    try:
        return bool(page.frames[form["frame"]].evaluate(BUSY_JS, form["index"]))
    except Exception:
        return False


def invalid_fields(page, form: dict) -> list[dict]:
    try:
        return page.frames[form["frame"]].evaluate(INVALID_JS, form["index"]) or []
    except Exception:
        return []


def nudge(page, form: dict, fields: list[int]) -> None:
    """The events JS form frameworks (React / Wix / Vue) listen to: input, change, then leaving the box (blur)."""
    fr = page.frames[form["frame"]]
    for i in fields:
        try:
            if not fr.locator(f'[data-lb="{i}"]').count():
                continue                       # APP1: re-drawn / gone - waiting 15 s for it changes nothing
            fr.locator(f'[data-lb="{i}"]').evaluate(
                "e => { for (const t of ['input', 'change']) e.dispatchEvent(new Event(t, {bubbles: true}));"
                " e.dispatchEvent(new FocusEvent('focusout', {bubbles: true})); e.dispatchEvent(new FocusEvent('blur')); }")
        except Exception:
            continue


def phone_formats(phone: str) -> list[str]:
    """Our number in the formats UK forms accept: 020 3290 8568, 02032908568, +44 20 3290 8568, +442032908568."""
    digits = re.sub(r"\D", "", phone or "")
    if not digits:
        return []
    out = [phone, digits, "+44 " + phone.lstrip("0"), "+44" + digits[1:] if digits.startswith("0") else "+" + digits]
    return list(dict.fromkeys(x for x in out if x))


def _set(page, form: dict, i, value: str) -> bool:
    try:
        loc = page.frames[form["frame"]].locator(f'[data-lb="{i}"]')
        loc.fill(value)
        if not loc.count():                    # APP1: re-drawn as we typed: not set (as before, without a 15 s wait)
            return False
        loc.evaluate("e => { e.dispatchEvent(new Event('change', {bubbles: true}));"
                     " e.dispatchEvent(new FocusEvent('focusout', {bubbles: true})); e.dispatchEvent(new FocusEvent('blur')); }")
        return True
    except Exception:
        return False


def next_phone(page, form: dict, st: dict) -> str | None:
    """Put our phone number in the next format not tried yet. -> the new value, or None when none are left."""
    tried = st.setdefault("phone_tried", [])
    for i in st.get("phone_fields") or []:
        try:
            cur = page.frames[form["frame"]].locator(f'[data-lb="{i}"]').input_value()
        except Exception:
            cur = ""
        if cur and cur not in tried:
            tried.append(cur)
    for v in phone_formats(st.get("phone") or ""):
        if v in tried:
            continue
        tried.append(v)
        if any(_set(page, form, i, v) for i in st.get("phone_fields") or []):
            return v
    return None


def tick_privacy(page, form: dict, st: dict) -> str | None:
    """Tick an unticked privacy box (when Ray allows privacy ticks) or another consent / terms box (when
    forms.tick_required_consents is on - Ray 15 Dec 23:53). Never a marketing box, never a declaration, never on a
    sign-up / account / payment form."""
    if st.get("signup"):
        return None
    kinds = ({"privacy"} if st.get("allow_tick") is True else set()) | ({"consent"} if st.get("consents") else set())
    if not kinds:
        return None
    from .inspect import tick_kind
    try:
        boxes = page.frames[form["frame"]].evaluate(UNTICKED_JS, form["index"]) or []
    except Exception:
        return None
    for b in boxes:
        if tick_kind(b["label"]) in kinds:
            loc = page.frames[form["frame"]].locator(f'[data-lb="{b["i"]}"]')
            try:
                loc.check(timeout=4000)
            except Exception:
                try:
                    loc.check(force=True, timeout=4000)
                except Exception:
                    try:
                        if not loc.evaluate("e => { if (!e.checked) e.click(); return e.checked; }"):
                            continue
                    except Exception:
                        continue
            st.setdefault("auto", []).append({"label": b["label"][:60], "as": "ticked (required consent)"})
            return b["label"][:60]
    return None


# CONV1 (R2 round 2, live #523 nriglobalservices, Contact Form 7): the consent box LOOKED ticked (a styled stand-in)
# while the real required <input type=checkbox> stayed unticked - CF7 then said 'Please fill out this field.' under it
# and its label (a sibling span, not a <label>) was never read, so no fix after the error either. Before Send: every
# REAL required tick box still unticked - required / aria-required, a CF7 acceptance box, a CF7 required group with
# nothing ticked - with the words a person reads next to it.
REAL_REQUIRED_JS = r"""
(formIndex) => {
  const f = document.querySelector('[data-lbf="' + formIndex + '"]'); if (!f) return [];
  const txt = el => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, ' ').trim();
  const labelOf = c => {
    let t = txt(c.labels && c.labels[0]) || txt(c.closest('label'));
    const li = c.closest('.wpcf7-list-item, .form-check, .checkbox, li');
    if (!t && li) t = txt(li.querySelector('.wpcf7-list-item-label, .form-check-label, label')) || txt(li);
    for (let a = c.parentElement, k = 0; !t && a && a !== f && k < 4; a = a.parentElement, k++)
      if (a.querySelectorAll('input[type=checkbox]').length === 1) t = txt(a);
    return (t || c.getAttribute('aria-label') || c.name || '').slice(0, 200);
  };
  const out = [];
  for (const c of f.querySelectorAll('input[type=checkbox]')) {
    if (c.checked || c.disabled) continue;
    const wrap = c.closest('.wpcf7-acceptance:not(.optional), .wpcf7-validates-as-required');
    if (wrap && Array.from(wrap.querySelectorAll('input[type=checkbox]')).some(x => x.checked)) continue;
    const req = c.required || c.getAttribute('aria-required') === 'true' || !!wrap ||
                !!(c.validity && c.validity.valueMissing);
    if (!req) continue;
    if (!c.getAttribute('data-lb')) c.setAttribute('data-lb', 'n' + (window.__lbNew = (window.__lbNew || 0) + 1));
    const n = wrap ? wrap.querySelectorAll('input[type=checkbox]').length
                   : (c.name ? f.querySelectorAll('input[type=checkbox][name="' + CSS.escape(c.name) + '"]').length : 1);
    const host = c.closest('.wpcf7-list-item, .form-check, .checkbox, li, label') || c.parentElement || c;
    const vis = !!(host.getClientRects().length && getComputedStyle(host).visibility !== 'hidden');
    out.push({i: c.getAttribute('data-lb'), label: labelOf(c), name: c.name || '', n: n, vis: vis});
  }
  return out.slice(0, 8);
}
"""
FORCE_TICK_JS = ("e => { if (!e.checked) { e.checked = true; for (const t of ['input', 'change'])"
                 " e.dispatchEvent(new Event(t, {bubbles: true})); } return e.checked; }")


def tick_real_required(page, form: dict, st: dict) -> list[str]:
    """Right before Send (and after their error): a REAL required tick box still unticked is ticked when it is a
    consent / privacy statement we may tick (Ray: required consent and privacy boxes are ticked; marketing only when
    the form requires it - this box is required; never a legal declaration, never an 'I am a ...' box, never on a
    sign-up / account / payment form). The box itself is clicked as a person would; when their styled stand-in keeps
    the click from reaching it, it is set ticked directly. -> the labels ticked.
    A required box on its own that is a declaration - or a consent box that also states a fact about the sender ('I
    confirm I am the property owner and accept the privacy policy', inspect.claims_about_us) - is never ticked and is
    noted in st['no_honest_answer']: the form is then skipped honestly before Send (review A4)."""
    if st.get("signup"):
        return []
    kinds = ({"privacy"} if st.get("allow_tick") is True else set()) | ({"consent"} if st.get("consents") else set())
    if st.get("req_marketing"):
        kinds |= {"marketing"}
    from .inspect import tick_kind
    try:
        boxes = page.frames[form["frame"]].evaluate(REAL_REQUIRED_JS, form["index"]) or []
    except Exception:
        return []
    out = []
    for b in boxes:
        kind = tick_kind(b["label"])
        if kind == "declaration" and (b.get("n") or 1) <= 1 and b.get("vis", True):
            no = st.setdefault("no_honest_answer", [])
            if b["label"][:60] not in no:
                no.append(b["label"][:60])
            continue
        if kind not in kinds:
            continue
        loc = page.frames[form["frame"]].locator(f'[data-lb="{b["i"]}"]').first
        ok = False
        for how in ("check", "click", "set"):
            try:
                if how == "check":
                    loc.check(timeout=2500)
                elif how == "click":
                    loc.evaluate("e => { if (!e.checked) { const l = (e.labels && e.labels[0]) || e.closest('label');"
                                 " if (l) l.click(); if (!e.checked) e.click(); } }")
                else:
                    loc.evaluate(FORCE_TICK_JS)
                ok = bool(loc.evaluate("e => e.checked"))
            except Exception:
                ok = False
            if ok:
                break
        if not ok:
            continue
        out.append(b["label"][:60])
        st.setdefault("auto", []).append({"label": b["label"][:60], "as": "ticked (required "
                                          + ("marketing" if kind == "marketing" else "consent") + ")"})
    return out


# CONV1 (lead 16 Dec, live #778 wfs.uk.com: their phone box's country picker (intl-tel-input) showed 'Germany
# (Deutschland): +49' - picked from where the visitor seems to be - so our UK number read as a German one): before our
# number goes in, a country picker in our form that isn't on the United Kingdom is set to it, the way a person does it
# (open the picker, choose 'United Kingdom') - true for us. Nothing else on the page is touched.
ITI_JS = r"""
(formIndex) => {
  const f = document.querySelector('[data-lbf="' + formIndex + '"]'); if (!f) return [];
  const out = [];
  f.querySelectorAll('.iti').forEach((w, k) => {
    const sel = w.querySelector('.iti__selected-country, .iti__selected-flag, .iti__flag-container [role=combobox]');
    const flag = w.querySelector('.iti__selected-country .iti__flag, .iti__selected-flag .iti__flag, .iti__flag');
    if (!sel || !flag) return;
    const cls = typeof flag.className === 'string' ? flag.className : '';
    const m = cls.match(/\biti__([a-z]{2})\b/);
    const cc = m ? m[1] : '';
    if (cc === 'gb') return;
    w.setAttribute('data-lbiti', String(k));
    out.push({k: String(k), country: cc, title: (sel.getAttribute('title') || sel.getAttribute('aria-label') || '').slice(0, 60)});
  });
  return out;
}
"""
ITI_GB_JS = r"""
(k) => {
  const w = document.querySelector('[data-lbiti="' + k + '"]'); if (!w) return null;
  const vis = e => !!(e && e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden' && getComputedStyle(e).display !== 'none');
  const lists = [w, ...document.querySelectorAll('.iti--container, .iti__dropdown-content')];
  for (const l of lists) for (const li of l.querySelectorAll('li[data-country-code="gb"]')) if (vis(li)) {
    li.setAttribute('data-lbgb', k); return true; }
  return false;
}
"""


def uk_phone_country(page, form: dict, st: dict | None = None) -> list[str]:
    """Country pickers of phone boxes in our form set to the United Kingdom. -> what was changed ('de -> gb')."""
    fr = page.frames[form["frame"]]
    try:
        boxes = fr.evaluate(ITI_JS, form["index"]) or []
    except Exception:
        return []
    done = []
    for b in boxes:
        w = fr.locator(f'[data-lbiti="{b["k"]}"]').first
        try:
            w.locator(".iti__selected-country, .iti__selected-flag, .iti__flag-container [role=combobox]").first \
                .click(timeout=3000)
            page.wait_for_timeout(200)
            if not fr.evaluate(ITI_GB_JS, b["k"]):
                page.keyboard.press("Escape")
                continue
            fr.locator(f'[data-lbgb="{b["k"]}"]').first.click(timeout=3000)
            page.wait_for_timeout(150)
            left = [x for x in (fr.evaluate(ITI_JS, form["index"]) or []) if x["k"] == b["k"]]
            if not left:
                done.append(f"{b['country'] or '?'} -> gb")
        except Exception:
            continue
    if done and st is not None:
        st.setdefault("auto", []).append({"label": "phone country", "as": "United Kingdom (+44)"})
    return done


# unticked boxes a person can see (the box or its label): a hidden box is never ticked for the marketing rule
SEEN_BOXES_JS = r"""
(formIndex) => {
  const f = document.querySelector('[data-lbf="' + formIndex + '"]'); if (!f) return [];
  const txt = el => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, ' ').trim();
  const vis = el => { if (!el || !el.isConnected || !el.getClientRects().length) return false; const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none'; };
  for (const c of f.querySelectorAll('input[type=checkbox]'))
    if (!c.getAttribute('data-lb')) c.setAttribute('data-lb', 'n' + (window.__lbNew = (window.__lbNew || 0) + 1));
  return Array.from(f.querySelectorAll('input[type=checkbox]')).filter(c => !c.checked)
    .filter(c => vis(c) || Array.from(c.labels || []).some(vis) || vis(c.closest('label')))
    .map(c => ({i: c.getAttribute('data-lb'),
                label: (txt(c.labels && c.labels[0]) || txt(c.closest('label')) || txt(c.parentElement) || c.name || '').slice(0, 200)}));
}
"""


def tick_required_marketing(page, form: dict, st: dict, error_words: str = "") -> str | None:
    """Ray 16 Dec 04:30: a marketing / newsletter box is ticked only when the form REQUIRES it - the browser flags it
    as a required box left unticked, or the site's own error says it must be ticked. Never on a sign-up / account /
    payment form, never with forms.tick_required_marketing off. Logged as 'required marketing'."""
    if st.get("signup") or not st.get("req_marketing"):
        return None
    from .inspect import tick_kind
    flagged = {str(b.get("i")) for b in invalid_fields(page, form) if b.get("type") == "checkbox" and not b.get("checked")}
    said = bool(MARKETING_ERR.search(error_words or "") and MUST_ERR.search(error_words or ""))
    if not flagged and not said:
        return None
    try:
        boxes = page.frames[form["frame"]].evaluate(SEEN_BOXES_JS, form["index"]) or []
    except Exception:
        return None
    for b in boxes:
        if tick_kind(b["label"]) != "marketing" or (str(b["i"]) not in flagged and not said):
            continue
        loc = page.frames[form["frame"]].locator(f'[data-lb="{b["i"]}"]')
        try:
            loc.check(timeout=4000)
        except Exception:
            try:
                if not loc.evaluate("e => { if (!e.checked) e.click(); return e.checked; }"):
                    continue
            except Exception:
                continue
        st.setdefault("auto", []).append({"label": b["label"][:60], "as": "ticked (required marketing)"})
        return b["label"][:60]
    return None


def insist_group(page, form: dict, st: dict) -> list[str]:
    """Ray 16 Dec 04:49 ('General - Please check this box if you want to proceed', 'Praise - ...'): an enquiry-type
    group of tick boxes where every box carries 'required'. We ticked the one honest fit (classify: choice_tick); if
    the page's script didn't clear the others and the browser still flags them, the other HONEST options of that
    question are ticked too (General, Other, New business, Suppliers, Contractors...) and it is logged - never Praise,
    Complaint, Feedback, a client's request or a consent / marketing box. -> labels ticked."""
    from . import answers as A
    from .inspect import tick_kind
    info = st.get("field_info") or {}
    picked_groups = {str((info.get(str(i)) or {}).get("group") or (info.get(str(i)) or {}).get("name") or "")
                     for i in st.get("choice_ticks") or []}
    out = []
    for b in invalid_fields(page, form):
        if b.get("type") != "checkbox" or b.get("checked") or b.get("i") is None:
            continue
        fi = info.get(str(b["i"])) or {}
        grp = str(fi.get("group") or fi.get("name") or "")
        lab = fi.get("label") or b.get("label") or ""
        if (picked_groups and grp not in picked_groups) or tick_kind(lab) != "other" or not A.enquiry_fit(lab):
            continue
        loc = page.frames[form["frame"]].locator(f'[data-lb="{b["i"]}"]')
        try:
            loc.check(timeout=3000)
        except Exception:
            try:
                if not loc.evaluate("e => { if (!e.checked) e.click(); return e.checked; }"):
                    continue
            except Exception:
                continue
        out.append(lab[:30])
    if out:
        st.setdefault("auto", []).append({"label": ", ".join(out)[:60],
                                          "as": "ticked too (their form insisted on more than one)"})
    return out


def clear_optional(page, form: dict, bad: list[dict], st: dict) -> list[str]:
    """Optional boxes the site won't accept as we filled them are left empty instead (honest: we skip them)."""
    out = []
    for b in bad:
        if b.get("required") or b.get("type") in ("checkbox", "radio") or b.get("i") is None:
            continue
        if b["i"] in st.get("cleared", []):
            continue
        if _set(page, form, b["i"], ""):
            st.setdefault("cleared", []).append(b["i"])
            out.append(b["label"] or b["type"])
    return out


def _empty(page, form: dict) -> list[dict]:
    try:
        return page.frames[form["frame"]].evaluate(EMPTY_JS, form["index"]) or []
    except Exception:
        return []


def left_empty(page, form: dict) -> list[str]:
    """Visible boxes still empty (labels). A site's trap box ('Leave this field empty', honeypot) is never listed:
    it's meant to stay empty and listing it confused Ray (16 Dec, fire-engineering form)."""
    from .inspect import HONEYPOT
    return [b["label"] for b in _empty(page, form) if not b.get("hp")
            and not HONEYPOT.search(" ".join(str(b.get(k) or "") for k in ("label", "name", "type")))]


def with_empty(why: str, page, form: dict) -> str:
    """Add the boxes still empty to a 'didn't go' reason, so Ray sees what the site probably wanted."""
    empty = left_empty(page, form)
    return why + (f"; left empty: {', '.join(empty[:4])}" if empty else "")


def fill_empty(page, form: dict, st: dict) -> list[str]:
    """Ray (15 Dec): the site wants a box we left empty (an 'All fields are required' validator, a box that wasn't
    marked required) -> answer it from our data like a required one (office address, 1, next working day, a line
    about us). Our own details go in a name / email / phone / company box we missed (a box that only showed up
    later: 'browser validation stopped the form: Full Name*, Email*', live 15 Dec). Never bank / tax / ID / password
    boxes, never a box we already answered. -> the labels answered."""
    from . import answers as A
    from .inspect import HONEYPOT, _role
    done = st.setdefault("filled_empty", [])
    ours = st.get("identity") or {}
    out = []
    for b in _empty(page, form):
        if b.get("i") is None or b["i"] in done:
            continue
        if b.get("hp") or HONEYPOT.search(f"{b['label']} {b.get('name') or ''}"):
            continue                           # BUG2: a spam trap stays empty, always
        key = f"{b['label']} {b.get('name') or ''}".lower()
        if A.forbidden(key) or A.is_captcha_box(key) or b.get("type") == "password":
            continue
        role = _role({"type": b.get("type") or "text", "label": b["label"], "name": b.get("name") or "", "id": "",
                      "ph": "", "ac": ""})
        loc = page.frames[form["frame"]].locator(f'[data-lb="{b["i"]}"]')
        if role in ("email", "phone", "website", "name", "first_name", "last_name", "company", "message", "subject") \
                and b.get("tag") != "select":
            v = {"website": "https://constfix.co.uk" if b.get("type") == "url" else "constfix.co.uk"}.get(role) or ours.get(role)
            if role == "name" and re.search(r"full\s*name", key) and ours.get("last_name"):
                v = f"{ours.get('first_name') or ours.get('name')} {ours['last_name']}"
            if v and (not b.get("maxlen") or len(v) <= int(b["maxlen"])) and _set(page, form, b["i"], v):
                st.setdefault("typed", {})[str(b["i"])] = v          # BUG2: read again right before Send
                done.append(b["i"])
                out.append(b["label"])
                st.setdefault("auto", []).append({"label": b["label"][:40], "as": f"our {role.replace('_', ' ')}"})
            continue
        try:
            if b.get("tag") == "select":
                v, how = A.choose(b.get("options") or [], key, age=st.get("form_age"))
                if v is None or not set_select(loc, v):    # BUG2: a choice their page snaps back
                    continue
            else:
                tk = A.text_kind(key) or "other"
                v = A.text_value(tk, {"type": b.get("type") or "text", "maxlen": b.get("maxlen"), "label": b["label"]},
                                 ident=st.get("identity_cfg"))
                if v is None or not _set(page, form, b["i"], v):
                    continue
                st.setdefault("typed", {})[str(b["i"])] = v
        except Exception:
            continue
        done.append(b["i"])
        out.append(b["label"])
        st.setdefault("auto", []).append({"label": b["label"][:40], "as": A.describe(
            "who" if b.get("tag") == "select" else (A.text_kind(key) or "other"))})
    return out


GROUPS_JS = r"""
([formIndex, all]) => {
  const f = document.querySelector('[data-lbf="' + formIndex + '"]'); if (!f) return [];
  const vis = el => { if (!el || !el.isConnected || !el.getClientRects().length) return false; const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05; };
  const txt = el => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, ' ').trim();
  const ERR = /(?:^|\s)(?:gfield_error|has-error|wpforms-has-error|is-invalid|frm_blank_field|elementor-error|error|invalid|not-valid)(?:\s|$)/i;
  const ERRTXT = /required|please\s+(?:select|choose|pick|tick|answer|make)|select\s+(?:an?|one|your)|choose\s+(?:an?|one|your)|must\s+(?:select|choose)/i;
  const GSEL = 'fieldset, .gfield, .wpforms-field, .form-group, [role=radiogroup], [role=group], [role=listbox], ' +
               '.frm_form_field, .elementor-field-group, .nf-field-container, .ff-el-group, .form-field, .field-group, .field';
  // INV1 (live 15 Dec): lordscover's Yes / No tick boxes had different names; expert's 'interest' was a row of styled
  // buttons ('Please select an interest'). A question is the block holding its options, whatever they are made of.
  const holder = (el, sel) => { let g = el.closest(GSEL);
    if (g && g !== f && g.querySelectorAll(sel).length >= 1 && g.querySelectorAll('input:not([type=hidden]), textarea, select').length <= 14) return g;
    let a = el.parentElement;
    for (let k = 0; a && a !== f && k < 4; k++, a = a.parentElement) { const n = a.querySelectorAll(sel).length;
      if (n >= 2 && n <= 14) return a; }
    return null; };
  const errNear = g => { if (!g) return '';
    for (const e of [g, ...g.querySelectorAll('*'), g.nextElementSibling].filter(Boolean)) {
      if (!vis(e) || /^(INPUT|SELECT|TEXTAREA|BUTTON|LABEL|OPTION)$/.test(e.tagName)) continue;
      const c = typeof e.className === 'string' ? e.className : '';
      const t = txt(e); if (!t || t.length > 140) continue;
      if ((ERR.test(c) || e.getAttribute('role') === 'alert') && ERRTXT.test(t)) return t; }
    return ''; };
  const labelOf = (g, opts) => { if (!g) return '';
    const lg = g.querySelector('legend, .gfield_label, .wpforms-field-label, label.frm_primary_label, .elementor-field-label, ' +
                               '.nf-field-label, .ff-el-input--label, .field-label, [class*=label i]:not(input):not(label[for])');
    let t = lg ? txt(lg) : txt(g);
    if (!lg) for (const o of opts) t = t.replace(o, ' ');
    return t.replace(/\s+/g, ' ').trim().slice(0, 120); };
  const mark = e => { if (!e.getAttribute('data-lb')) e.setAttribute('data-lb', 'n' + (window.__lbNew = (window.__lbNew || 0) + 1));
                      return e.getAttribute('data-lb'); };
  const groups = new Map();
  for (const el of f.querySelectorAll('input[type=radio], input[type=checkbox]')) {
    const g = holder(el, 'input[type=' + el.type + ']') ;
    const key = g || ('name:' + el.name);
    if (!groups.has(key)) groups.set(key, {g, type: el.type, els: [], custom: false});
    groups.get(key).els.push(el);
  }
  const CUSTOM = '[role=radio], [role=checkbox], [role=option], [aria-pressed], button[type=button][data-value], ' +
                 'button[type=button][value], .pill, .chip, .option, .choice, [class*=pill i], [class*=chip i]';
  for (const el of f.querySelectorAll(CUSTOM)) {
    if (!vis(el) || el.closest('input') || /^(submit)$/i.test(el.type || '') || el.querySelector('input[type=radio], input[type=checkbox]')) continue;
    const g = holder(el, CUSTOM); if (!g) continue;
    if (!groups.has(g)) groups.set(g, {g, type: 'custom', els: [], custom: true});
    if (groups.get(g).custom) groups.get(g).els.push(el);
  }
  const out = [];
  for (const [key, G] of groups) {
    const els = G.els;
    const on = e => G.custom ? (e.getAttribute('aria-checked') === 'true' || e.getAttribute('aria-pressed') === 'true' ||
                    e.getAttribute('aria-selected') === 'true' || /(?:^|\s)(?:active|selected|is-selected|checked|is-active)(?:\s|$)/i.test(typeof e.className === 'string' ? e.className : ''))
                               : e.checked;
    if (els.some(on)) continue;
    if (G.custom && els.length < 2) continue;
    const g = G.g;
    const cls = g && typeof g.className === 'string' ? g.className : '';
    const words = errNear(g);
    const flagged = !!words || ERR.test(cls) || els.some(e => e.getAttribute('aria-invalid') === 'true') ||
                    !!(g && g.querySelector('.validation_message, .wpforms-error, .frm_error, .elementor-message-danger'));
    const req = els.some(e => e.required || e.getAttribute('aria-required') === 'true') || /required/i.test(cls) ||
                !!(g && /\*/.test((g.querySelector('legend, label, .field-label, [class*=label i]') || {}).innerText || ''));
    const aria = !G.custom || els.every(e => /^(radio|option|checkbox)$/.test(e.getAttribute('role') || '') || e.hasAttribute('aria-pressed'));
    if (!flagged && !req && !(all && aria && labelOf(g, []))) continue;     // Ray 01:42: every question, required or not
    const opts = els.map(e => ({v: mark(e), t: (G.custom ? txt(e) : (txt(e.labels && e.labels[0]) || txt(e.closest('label')) ||
                                                     e.value || '')).slice(0, 80)}));
    out.push({name: typeof key === 'string' ? key : ('box:' + (labelOf(g, opts.map(o => o.t)) || opts.map(o => o.t).join('/'))),
              label: labelOf(g, opts.map(o => o.t)), type: G.type, flagged, words, custom: G.custom, options: opts});
  }
  return out.slice(0, 6);
}
"""


def answer_groups(page, form: dict, st: dict, words: str = "", every: bool = False) -> list[str]:
    """A required radio / check-box group nothing answered (Gravity's 'There was a problem with your submission...
    Preferred method of contact', live 15 Dec): the closest option by the same rules as everywhere (contact method ->
    Email, who-are-you -> Other / Supplier...). Never a marketing or declaration box; consent boxes are tick_privacy's.
    -> the group labels answered."""
    from . import answers as A
    from .inspect import KIND_PREF, _kind, _pick_option, tick_kind
    try:
        groups = page.frames[form["frame"]].evaluate(GROUPS_JS, [form["index"], bool(every)]) or []
    except Exception:
        return []
    done = st.setdefault("groups_answered", [])
    out = []
    for g in groups:
        if g["name"] in done:
            continue
        if g["type"] == "checkbox" and len(g["options"]) < 2:
            continue                                   # a lone tick box is never a 'choice' (consent rules decide)
        if not g.get("flagged") and not g.get("label"):
            continue                                   # no question and no complaint from the site: leave it
        opts = [o for o in g["options"] if o["t"] and tick_kind(o["t"]) not in ("marketing", "declaration")]
        if g["type"] == "checkbox" and all(tick_kind(o["t"]) in ("privacy", "consent") for o in opts):
            continue                                   # consent boxes: tick_privacy decides
        opts = [o for o in opts if tick_kind(o["t"]) == "other"]
        if not opts:
            continue
        key = f"{g['label']} {g['name']}".lower()
        kind = _kind(key)
        pick = _pick_option(opts, KIND_PREF[kind]) if kind in KIND_PREF else None
        if pick is None:
            pick, _how = A.choose(opts, key, kind)
        if pick is None:
            continue
        loc = page.frames[form["frame"]].locator(f'[data-lb="{pick}"]')
        try:
            if g.get("custom"):                    # a styled button / pill / role=radio: a real click, as a person would
                loc.first.scroll_into_view_if_needed(timeout=2000)
                loc.first.click(timeout=5000)
                ok = True
            else:
                ok = loc.evaluate("e => { if (!e.checked) { const l = (e.labels && e.labels[0]) || e.closest('label');"
                                  " if (l) l.click(); if (!e.checked) e.click(); } return e.checked; }")
        except Exception:
            ok = False
        if ok:
            done.append(g["name"])
            out.append(g["label"][:40] or g["name"])
            st.setdefault("auto", []).append({"label": (g["label"] or g["name"])[:40], "as": "closest option"})
    return out


PLACEHOLDER_SELECTS_JS = r"""
([formIndex, phSrc]) => {
  const f = document.querySelector('[data-lbf="' + formIndex + '"]'); if (!f) return [];
  const PH = new RegExp(phSrc, 'i');
  const txt = el => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, ' ').trim();
  const out = [];
  // BUG2 (live 16 Dec: regalestate, woodward, expertestateagents 'Please select an interest' x6 with INV1's fix live):
  // also a MULTIPLE select with nothing picked (a styled 'I'm interested in…' list), and a select their markup left
  // just outside the <form> tag (same wrapper, in no other form) that their script still checks
  const sels = Array.from(f.querySelectorAll('select'));
  let w = f.parentElement;
  for (let k = 0; k < 2 && w && w !== document.body; k++, w = w.parentElement) {
    if (w.querySelectorAll('form').length > 1) break;
    for (const s of w.querySelectorAll('select')) if (!s.closest('form') && !sels.includes(s)) sels.push(s);
  }
  for (const el of sels) {
    if (el.disabled) continue;
    if (el.multiple && el.selectedOptions.length) continue;
    const o = el.selectedIndex >= 0 ? el.options[el.selectedIndex] : null;
    const on = el.multiple || !o || (el.value || '') === '' || PH.test(txt(o));
    if (!on) continue;
    const lab0 = ((el.labels && el.labels[0] && txt(el.labels[0])) || el.getAttribute('aria-label') || el.name || '');
    if (!f.contains(el) && /price|bed|bath|sort|radius|min|max|currency|language/i.test(lab0 + ' ' + (el.id || ''))) continue;
    if (!el.getAttribute('data-lb')) el.setAttribute('data-lb', 'n' + (window.__lbNew = (window.__lbNew || 0) + 1));
    const lab = ((el.labels && el.labels[0] && txt(el.labels[0])) || el.getAttribute('aria-label') || el.name || '').slice(0, 80);
    const hidden = !el.getClientRects().length || getComputedStyle(el).display === 'none';
    out.push({i: el.getAttribute('data-lb'), label: lab, name: el.name || '', hidden,
              options: Array.from(el.options).map(x => ({v: x.value, t: txt(x)}))});
  }
  return out.slice(0, 10);
}
"""


def set_select(loc, value: str, hidden: bool = False) -> bool:
    """Choose an option in a <select>: the normal way first; when their page snaps it back (a script that only takes a
    real key or mouse choice - live 15 Dec fernbuildingsurveyors, Wix 'Survey Type': 'Please select an item in the
    list.' with our choice made twice) the same option with the arrow keys, as a person does. -> chosen?"""
    loc.select_option(value=value, force=hidden, timeout=8000)
    try:
        loc.evaluate("e => { for (const t of ['input', 'change']) e.dispatchEvent(new Event(t, {bubbles: true})); }")
    except Exception:
        pass
    if hidden:
        return True
    try:
        loc.page.wait_for_timeout(150)
        if loc.input_value() == value:
            return True
        target = loc.evaluate("(e, v) => Array.from(e.options).findIndex(o => o.value === v)", value)
        if target is None or target < 0:
            return False
        loc.focus()
        for _ in range(40):
            cur = loc.evaluate("e => e.selectedIndex")
            if cur == target:
                break
            loc.press("ArrowDown" if cur < target else "ArrowUp")
        loc.page.wait_for_timeout(150)
        return loc.input_value() == value
    except Exception:
        return False


def answer_placeholders(page, form: dict, st: dict) -> list[str]:
    """Ray (15 Dec 01:42, 'select random'): before Send, no select is left on its placeholder ('I'm interested in…',
    'Please select', '-- Select --', empty value) and no choice question unanswered - required or not. The true answer
    where ConstFix has one, else Ray's order (answers.choose). -> the questions answered."""
    from . import answers as A
    from .inspect import KIND_PREF, PLACEHOLDER, _kind, _pick_option
    out = []
    if st.get("tenant_form"):                  # a tenant's room / viewing form: optional tenancy questions stay empty
        return out
    try:
        sels = page.frames[form["frame"]].evaluate(PLACEHOLDER_SELECTS_JS, [form["index"], PLACEHOLDER.pattern]) or []
    except Exception:
        sels = []
    for sel in sels:
        key = f"{sel['label']} {sel['name']}".lower()
        if A.forbidden(key):
            continue
        real = [o for o in sel["options"] if o["v"] != "" and not PLACEHOLDER.search(o["t"] or "")]
        kind = _kind(key)
        pick = _pick_option(real, KIND_PREF[kind]) if kind in KIND_PREF else None
        if pick is None:
            pick, _how = A.choose(real, key, kind)
        if pick is None:
            continue
        try:
            if not set_select(page.frames[form["frame"]].locator(f'[data-lb="{sel["i"]}"]'), pick, bool(sel.get("hidden"))):
                continue
            out.append((sel["label"] or sel["name"])[:40])
            st.setdefault("auto", []).append({"label": (sel["label"] or sel["name"])[:40], "as": "closest option"})
        except Exception:
            continue
    out += answer_groups(page, form, st, every=True)
    return out


def describe(bad: list[dict]) -> str:
    parts = []
    for b in bad[:4]:
        lab = b.get("label") or b.get("type") or "a box"
        parts.append(f"{lab}" + (f" ('{b['why']}')" if b.get("why") else ""))
    return ", ".join(parts)


def unblock_before_click(page, form: dict, st: dict, fields: list[int]) -> tuple[bool, str, list[str]]:
    """The form won't submit yet (browser validation fails or the Send button is greyed out). Try honest fixes, in
    order, until it is ready. -> (ready?, why not (plain words), fixes tried)."""
    fixes: list[str] = []
    fr = page.frames[form["frame"]]
    floc = fr.locator(f'[data-lbf="{form["index"]}"]')

    def ready() -> bool:
        try:
            # a form, or a contact widget's own boxes (IMP6); APP1: never wait 15 s for a form their page re-drew
            valid = bool(floc.evaluate(VALID_JS, timeout=2500)) if floc.count() else True
        except Exception:
            valid = True
        return valid and not send_disabled(page, form)

    nudge(page, form, fields)
    page.wait_for_timeout(300)
    if ready():
        return True, "", ["fired input/change/blur events"]
    fixes.append("events")
    for _ in range(3):                                   # the phone box is the usual culprit
        bad = invalid_fields(page, form)
        phone_bad = any(str(b.get("i")) in {str(x) for x in st.get("phone_fields") or []} for b in bad)
        if not (phone_bad or (not bad and st.get("phone_fields"))):
            break
        v = next_phone(page, form, st)
        if v is None:
            break
        fixes.append(f"phone as {v}")
        page.wait_for_timeout(300)
        if ready():
            return True, "", fixes
    t = tick_privacy(page, form, st)
    if t:
        fixes.append(f"ticked '{t}'")
        page.wait_for_timeout(300)
        if ready():
            return True, "", fixes
    t = tick_required_marketing(page, form, st)
    if t:
        fixes.append(f"ticked required marketing box '{t}'")
        page.wait_for_timeout(300)
        if ready():
            return True, "", fixes
    more = insist_group(page, form, st)
    if more:
        fixes.append("their form insisted on more ticks: " + ", ".join(more[:4]))
        page.wait_for_timeout(300)
        if ready():
            return True, "", fixes
    try:                                                 # Ray 04:33: a styled list still on its placeholder
        from . import widgets as WG
        lists = [a["label"] for a in WG.answer_custom(page, form, st)]
    except Exception:
        lists = []
    if lists:
        fixes.append("answered lists: " + ", ".join(lists[:3]))
        page.wait_for_timeout(300)
        if ready():
            return True, "", fixes
    filled = fill_empty(page, form, st) + answer_groups(page, form, st)
    # BUG2 (live 15 Dec wfs.uk.com): a required list that showed up only after an earlier answer, its real <select>
    # hidden behind a styled one - answered like any choice left on its placeholder
    filled += [x for x in answer_placeholders(page, form, st) if x not in filled]
    if filled:
        fixes.append("answered: " + ", ".join(filled[:4]))
        page.wait_for_timeout(300)
        if ready():
            return True, "", fixes
    bad = invalid_fields(page, form)
    cleared = clear_optional(page, form, bad, st)
    if cleared:
        fixes.append("left empty: " + ", ".join(cleared))
        page.wait_for_timeout(300)
        if ready():
            return True, "", fixes
    bad = invalid_fields(page, form)
    dishonest = no_honest_ticks(bad, st)
    if dishonest:
        # APP1 (keystagecic, 16 Dec: General / Praise / Suggestion / 'I am a Landlord with a property to let' each
        # 'Please check this box if you want to proceed'): what still stops the form is only tick boxes no honest
        # sender would tick. Left alone quietly, like a form with no message box - never a failure of ours.
        st["no_honest_answer"] = dishonest
        return False, ("required fields we can't fill honestly: their form insists on ticking "
                       + ", ".join(f"'{x}'" for x in dishonest[:5])), fixes
    disabled = send_disabled(page, form)
    if disabled:
        why = ("the Send button stayed greyed out – their form didn't accept our entries"
               + (f" ({describe(bad)})" if bad else " (no box flagged: probably a hidden check)"))
    else:
        why = "browser validation stopped the form" + (f": {describe(bad)}" if bad else "")
    return False, with_empty(why, page, form), fixes


def no_honest_ticks(bad: list[dict], st: dict) -> list[str]:
    """The labels when EVERY box still stopping the form is an unticked tick box we can't tick honestly (an
    enquiry-type option that isn't true for us: Praise, Complaint, Feedback, 'I am a Landlord...', 'Interested in
    Joining...'), else []. Anything else left (a text box, a list, a consent / marketing box, a box we could tick) means
    the failure is still ours to fix - never hidden as a skip."""
    if not bad:
        return []
    from . import answers as A
    from .inspect import tick_kind
    info = st.get("field_info") or {}
    out = []
    for b in bad:
        if b.get("type") != "checkbox" or b.get("checked"):
            return []
        lab = ((info.get(str(b.get("i"))) or {}).get("label") or b.get("label") or "").strip()
        if not lab or tick_kind(lab) not in ("other", "declaration") or A.enquiry_fit(lab):
            return []                          # review A4: a declaration (or a claim about us) is never ticked either
        out.append(lab[:60])
    return out


def fix_after_error(page, form: dict, st: dict, error_words: str) -> str | None:
    """The site showed an error after the click (nothing accepted). One honest fix we can make, or None."""
    from . import fieldfmt as F
    real = tick_real_required(page, form, st)  # CONV1: a real required consent box their stand-in left unticked
    if real:
        return "ticked " + ", ".join(f"'{x}'" for x in real[:2])
    errs = F.field_errors(page, form)          # INV1: the flagged box itself, in its next allowed format, first
    fx = F.refit(page, form, st, errs) if errs else []
    if fx:
        return ", ".join(fx)
    bad = invalid_fields(page, form)
    phone_bad = any(str(b.get("i")) in {str(x) for x in st.get("phone_fields") or []} for b in bad)
    if st.get("phone_fields") and (phone_bad or PHONE_ERR.search(error_words or "")):
        v = next_phone(page, form, st)
        if v:
            return f"phone as {v}"
    if MARKETING_ERR.search(error_words or "") and MUST_ERR.search(error_words or ""):
        t = tick_required_marketing(page, form, st, error_words)     # their words are about the marketing box
        if t:
            return f"ticked required marketing box '{t}'"
    boxes_flagged = any(e.get("type") == "checkbox" and (e.get("words") or e.get("flagged")) for e in errs)
    if PRIVACY_ERR.search(error_words or "") or boxes_flagged or \
            any(b.get("type") == "checkbox" and b.get("required") for b in bad):
        t = tick_privacy(page, form, st)
        if t:
            return f"ticked '{t}'"
    t = tick_required_marketing(page, form, st, error_words)
    if t:
        return f"ticked required marketing box '{t}'"
    filled = fill_empty(page, form, st)       # e.g. 'All fields are required': answer the boxes we left empty
    filled += answer_groups(page, form, st, error_words, every=boxes_flagged)   # BUG2: a flagged tick-box question
    filled += answer_placeholders(page, form, st)
    try:                                       # CONV1: a styled list still on its placeholder ('Please select an
        from . import widgets as WG            # interest' after Send, live mu-property / khp.me)
        filled += [a["label"] for a in WG.answer_custom(page, form, st)]
    except Exception:
        pass
    if filled:
        return "answered: " + ", ".join(filled[:4])
    return None
