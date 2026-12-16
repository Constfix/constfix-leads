"""Fields in the format each box wants, and the site's own words when a box is refused (INV1, 15 Dec).

Live 15 Dec (crownlets4u.co.uk, Ray 01:28): we typed the phone as "020 3290 8568"; the site's jQuery Validate rule
'number' showed "Please enter a valid number." under the box as soon as we left it, blocked the Send, and our proof
said "no confirmation and the form is unchanged" - the error was already on the page BEFORE the click, so it wasn't
'new' and nobody read it. Two fixes live here:

1. Before typing: read every hint a box gives - type, pattern, min/max length, placeholder, inputmode, the validator's
   classes and data-rule attributes (jQuery Validate 'number' / 'digits', Parsley, CF7 'validates-as-number',
   intl-tel-input, input masks) - and try our value in the formats that satisfy them, best first (candidates()).
2. Before AND after pressing Send: read the field-level errors the site shows (text under / next to a box,
   aria-invalid, error classes, the browser's validationMessage) with the box they belong to (field_errors()); put
   that box's value in its next format (refit()) and only press Send when no box is flagged.

Nothing here touches CAPTCHA, honeypot or hidden check fields: only boxes we filled ourselves are ever changed.
"""
from __future__ import annotations

import re

# ---------------------------------------------------------------- hints a box gives about its format
DIGITS_HINT = re.compile(r"(?:^|[\s_-])(?:digits|number|numeric|numbers?only|integer|int)(?:$|[\s_-])|"
                         r"data-rule-(?:digits|number)|validates-as-number|parsley-type=(?:digits|number|integer)|"
                         r"inputmode=numeric|data-validation=(?:number|digits)", re.I)
INTL_HINT = re.compile(r"\biti\b|intl-tel|iti__|international|e\.?164|country\s*code|flag-container", re.I)
SPACES_PH = re.compile(r"\d[\d]*\s+\d")                     # a placeholder that shows spaces: '020 1234 5678'


# BUG2 (live 15 Dec, perfectstaymanagement 'Message | Max 120 characters': our full message went into it and their
# script refused it without a word): a length limit written in words - label, placeholder, help text, a '0/120'
# counter, or the site's own error after Send ('Please enter no more than 120 characters.') - counts like maxlength
CHAR_LIMIT = re.compile(
    r"(?P<lt>less\s+than|fewer\s+than|under)\s*(?P<n1>\d{2,5})\s*(?:characters?|chars?|letters?)\b|"
    r"(?:max(?:imum)?\.?|up\s+to|no\s+more\s+than|not\s+(?:be\s+)?(?:more|longer)\s+than|at\s+most|"
    r"limit(?:ed)?\s+(?:of|to)|cannot\s+exceed|must\s+not\s+exceed|exceed)\s*:?\s*(?P<n2>\d{2,5})\s*"
    r"(?:characters?|chars?|letters?)\b|"
    r"(?P<n3>\d{2,5})\s*(?:characters?|chars?)\s*(?:max(?:imum)?|limit|or\s+(?:less|fewer)|allowed|remaining|left)\b|"
    r"(?<![\d/])0\s*/\s*(?P<n4>\d{2,5})\b", re.I)


def text_limit(text: str) -> int | None:
    """The smallest character limit a box's words state ('Max 120 characters', 'up to 500 characters', '0/250',
    'Please enter no more than 120 characters.', 'less than 300 characters' -> 299), or None."""
    best = None
    for m in CHAR_LIMIT.finditer(text or ""):
        n = next(int(m.group(k)) for k in ("n1", "n2", "n3", "n4") if m.group(k))
        n = n - 1 if m.group("lt") else n
        if n >= 20 and (best is None or n < best):           # never a tiny number read out of context
            best = n
    return best


def _rx(pattern: str):
    if not pattern:
        return None
    try:
        return re.compile(f"(?:{pattern})")
    except re.error:
        return None                                  # a JS-only pattern: the browser's own check decides


def fits(v: str, f: dict) -> bool:
    """Does this value satisfy the box's own rules we can read (length, pattern, number type)?"""
    if f.get("maxlen") and len(v) > int(f["maxlen"]):
        return False
    if f.get("minlen") and len(v) < int(f["minlen"]):
        return False
    rx = _rx(f.get("pattern") or "")
    if rx and not rx.fullmatch(v):
        return False
    if (f.get("type") or "") == "number" and not re.fullmatch(r"-?\d+(?:\.\d+)?", v):
        return False
    return True


def hints(f: dict) -> str:
    return " ".join(str(f.get(k) or "") for k in ("hint", "cls", "ph", "pattern", "type", "inputmode"))


def phone_candidates(uk: str, f: dict, error_words: str = "") -> list[str]:
    """Our phone number in every honest format, the ones this box's hints (and the site's error words) point to
    first, then filtered by the box's own rules: '020 3290 8568', '02032908568', '+44 20 3290 8568', '+442032908568'."""
    digits = re.sub(r"\D", "", uk or "")
    if not digits:
        return []
    national, intl_sp = uk, "+44 " + (uk or "").lstrip("0")
    intl = "+44" + digits[1:] if digits.startswith("0") else "+" + digits
    h, ph, w = hints(f), (f.get("ph") or "").strip(), error_words or ""
    if (f.get("type") or "") == "number":
        order = [digits[1:] if digits.startswith("0") else digits, digits]    # number boxes drop a leading 0
    elif ph.startswith("+") or "+44" in ph:
        order = [intl_sp, intl, national, digits] if " " in ph else [intl, intl_sp, national, digits]
    elif INTL_HINT.search(h) or re.search(r"international|country\s+code", w, re.I):
        order = [intl, intl_sp, digits, national]
    elif DIGITS_HINT.search(h) or re.search(r"valid\s+number|digits|numbers?\s+only|only\s+numbers|numeric", w, re.I) \
            or re.fullmatch(r"0\d{9,}", ph) or re.fullmatch(r"\d{9,}", ph):
        order = [digits, intl, national, intl_sp]
    elif SPACES_PH.search(ph):
        order = [national, digits, intl_sp, intl]
    else:
        order = [national, digits, intl_sp, intl, "44" + digits[1:]]
    out = [v for v in dict.fromkeys(order) if v and fits(v, f)]
    return out


def postcode_candidates(pc: str, f: dict, error_words: str = "") -> list[str]:
    tight = pc.replace(" ", "")
    order = [tight, pc] if (re.search(r"[A-Z]{1,2}\d", f.get("ph") or "") and " " not in (f.get("ph") or "")) \
        else [pc, tight]
    return [v for v in dict.fromkeys(order) if fits(v, f)]


def url_candidates(f: dict) -> list[str]:
    # docs/MEMORY.md: 'Web constfix.co.uk' - only that address, with https:// where the box wants a full web address
    order = ["https://constfix.co.uk", "constfix.co.uk"]
    if (f.get("type") or "") != "url" and not re.search(r"https?://|url", (f.get("ph") or "") + " " + (f.get("pattern") or ""),
                                                        re.I):
        order = order[::-1]
    return [v for v in order if fits(v, f)]


def date_candidates(day, f: dict) -> list[str]:
    """The next working day in the format the box shows (placeholder 'dd/mm/yyyy', 'yyyy-mm-dd', 'mm/dd/yyyy')."""
    ph = (f.get("ph") or "").lower()
    uk, iso, us = day.strftime("%d/%m/%Y"), day.isoformat(), day.strftime("%m/%d/%Y")
    if re.search(r"y{4}-m{2}-d{2}", ph):
        order = [iso, uk]
    elif re.search(r"m{2}/d{2}", ph):
        order = [us, uk, iso]
    elif re.search(r"d{2}-m{2}-y{2,4}", ph):
        order = [day.strftime("%d-%m-%Y"), uk, iso]
    elif (f.get("type") or "") == "date":
        order = [iso]
    else:
        order = [uk, day.strftime("%d/%m/%y"), iso]
    return [v for v in dict.fromkeys(order) if fits(v, f)]


def number_candidates(n: str, f: dict) -> list[str]:
    return [v for v in dict.fromkeys([n, re.sub(r"\D", "", n) or "1", "1"]) if fits(v, f)]


# ---------------------------------------------------------------- the site's field-level errors
ERR_CLS = (r"(?:^|\s)(?:error|errors|invalid|is-invalid|not-valid|wpcf7-not-valid|has-error|input-error|field-error|"
           r"parsley-error|gfield_error|wpforms-error|nf-error|ff-el-is-error|elementor-error|form-invalid|"
           r"user-invalid|validation-error|text-danger)(?:\s|$)")
FIELD_ERRORS_JS = r"""
([formIndex, errCls]) => {
  const f = document.querySelector('[data-lbf="' + formIndex + '"]'); if (!f) return [];
  const ERR = new RegExp(errCls, 'i');
  const vis = el => { if (!el || !el.isConnected || !el.getClientRects().length) return false; const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05; };
  const txt = el => ((el && el.innerText) || '').replace(/\s+/g, ' ').trim();
  const cls = el => (el && typeof el.className === 'string') ? el.className : '';
  const isCtl = el => /^(INPUT|SELECT|TEXTAREA|BUTTON|OPTION|LABEL)$/.test(el.tagName) && !ERR.test(cls(el));
  const errText = el => {           // a short visible text element that is an error message, not a label / control
    if (!el || !vis(el) || isCtl(el)) return '';
    const t = txt(el); if (!t || t.length > 160) return '';
    return (ERR.test(cls(el)) || el.getAttribute('role') === 'alert' || /\berror\b|invalid|not-valid|tip/i.test(el.id || '')) ? t : '';
  };
  const out = [];
  for (const el of f.querySelectorAll('input, select, textarea')) {
    if (/^(hidden|submit|button|image|reset)$/i.test(el.type || '')) continue;
    if (!vis(el) && !/^(checkbox|radio)$/i.test(el.type || '')) continue;
    const words = [];
    // jQuery Validate / similar: <label class="error" for="id">
    if (el.id) for (const l of document.querySelectorAll('label[for="' + CSS.escape(el.id) + '"]'))
      if (ERR.test(cls(l)) && vis(l) && txt(l)) words.push(txt(l));
    // aria-describedby / aria-errormessage targets
    for (const a of ['aria-describedby', 'aria-errormessage'])
      for (const id of (el.getAttribute(a) || '').split(/\s+/).filter(Boolean)) {
        const t = errText(document.getElementById(id)); if (t) words.push(t); }
    // the next few siblings and the box's own small wrapper
    let s = el.nextElementSibling;
    for (let k = 0; s && k < 4; k++, s = s.nextElementSibling) { const t = errText(s); if (t) { words.push(t); break; }
      for (const c of s.querySelectorAll ? s.querySelectorAll('*') : []) { const t2 = errText(c); if (t2) { words.push(t2); break; } } }
    // BUG2: Contact Form 7 puts its words in <span class="wpcf7-not-valid-tip"> inside the box's wrap - for a tick box
    // group several levels up from the box itself (live 16 Dec nriglobalservices: 'Please fill out this field.')
    const cf7 = el.closest('.wpcf7-form-control-wrap');
    if (cf7 && !words.length) for (const t of cf7.querySelectorAll('.wpcf7-not-valid-tip'))
      if (vis(t) && txt(t)) { words.push(txt(t)); break; }
    let w = el.parentElement;
    for (let k = 0; w && w !== f && k < 3 && !words.length; k++, w = w.parentElement) {
      if (w.querySelectorAll('input, select, textarea').length > 3) break;
      for (const c of w.querySelectorAll('*')) { if (c === el) continue; const t = errText(c); if (t) { words.push(t); break; } } }
    const flagged = el.getAttribute('aria-invalid') === 'true' || ERR.test(cls(el)) ||
                    (el.willValidate && el.validity && !el.validity.valid && (el.value || '') !== '');
    if (!words.length && el.willValidate && el.validity && !el.validity.valid && (el.value || '') !== '' && el.validationMessage)
      words.push(el.validationMessage);
    if (!words.length && !flagged) continue;
    let lab = ((el.labels && el.labels[0] && txt(el.labels[0])) || el.getAttribute('aria-label') || el.placeholder ||
               el.name || el.type || '');
    if (/^(checkbox|radio)$/i.test(el.type || '')) {       // a tick box / radio: the QUESTION it belongs to
      const g = el.closest('fieldset, .form-group, .gfield, .wpforms-field, .elementor-field-group, .field, [role=group], [role=radiogroup]');
      const q = g && g.querySelector('legend, .gfield_label, .wpforms-field-label, .elementor-field-label, .field-label');
      if (q && txt(q)) lab = txt(q);
    }
    lab = lab.replace(/\*/g, '').trim().slice(0, 60);
    const said = Array.from(new Set(words)).join(' / ').slice(0, 160);
    if (out.some(o => o.label === lab && o.words === said)) continue;
    out.push({i: el.getAttribute('data-lb'), label: lab, type: (el.type || el.tagName).toLowerCase(),
              value: (el.value || '').slice(0, 60), words: said, flagged});
  }
  return out.slice(0, 10);
}
"""


def field_errors(page, form: dict) -> list[dict]:
    """Boxes in our form the site flags right now, with the site's own words. [] when none / unreadable."""
    try:
        return page.frames[form["frame"]].evaluate(FIELD_ERRORS_JS, [form["index"], ERR_CLS]) or []
    except Exception:
        return []


def say(errs: list[dict]) -> str:
    """'the site said: Please enter a valid number (Phone)' - the site's exact words, box by box."""
    parts = []
    for e in errs[:3]:
        lab = e.get("label") or e.get("type") or "a box"
        parts.append(f"{e['words']} ({lab})" if e.get("words") else f"{lab} flagged")
    return "the site said: " + "; ".join(parts) if parts else ""


def kind_of(err: dict, roles: dict) -> str | None:
    """What a flagged box holds: our plan's role for it, else guessed from its label / words."""
    r = roles.get(str(err.get("i")))
    if r:
        return r
    s = f"{err.get('label', '')} {err.get('words', '')}".lower()
    for k, rx in (("phone", r"phone|tel|mobile|contact\s*(?:no|number)"), ("postcode", r"post\s*code|postal|zip"),
                  ("email", r"e-?mail"), ("website", r"website|url|web\s*address"), ("date", r"date|dd/mm")):
        if re.search(rx, s):
            return k
    return None


def _set(page, form: dict, i, value: str) -> bool:
    try:
        loc = page.frames[form["frame"]].locator(f'[data-lb="{i}"]')
        loc.fill(value)
        loc.evaluate("e => { for (const t of ['input', 'change']) e.dispatchEvent(new Event(t, {bubbles: true}));"
                     " e.dispatchEvent(new FocusEvent('focusout', {bubbles: true})); e.dispatchEvent(new FocusEvent('blur')); }")
        return True
    except Exception:
        return False


def candidates_for(kind: str, f: dict, st: dict, words: str = "") -> list[str]:
    """Every honest value for a box of this kind, best format first (our own details only)."""
    from datetime import date as _d
    from . import answers as A
    if kind == "phone":
        return phone_candidates(st.get("phone") or "", f, words)
    if kind == "postcode":
        return postcode_candidates(A.office()["postcode"], f, words)
    if kind == "website":
        return url_candidates(f)
    if kind == "date":
        return date_candidates(A.next_working_day(_d.today()), f)
    if kind in ("count", "number", "budget", "house_number"):
        return number_candidates(str(f.get("value") or "1"), f)
    return []


def refit_message(page, form: dict, st: dict, i: str, words: str) -> str | None:
    """Their error names a length limit on OUR message box: our message in its whole-sentence shorter version that fits
    (submit.fit_message - never cut mid-sentence). -> what changed, or None (no limit / nothing honest fits)."""
    limit = text_limit(words)
    ours = (st.get("identity") or {}).get("message") or ""
    if not limit or not ours or st.get("message_refit_limit") == limit:
        return None
    from .submit import fit_message
    st["message_refit_limit"] = limit
    fitted = fit_message(ours, limit)
    if not fitted:
        st["message_too_long"] = limit
        return None
    if not _set(page, form, i, fitted):
        return None
    st["message_refit"] = fitted
    st.setdefault("typed", {})[i] = fitted
    return f"message shortened to their {limit}-character limit (whole sentences)"


def refit(page, form: dict, st: dict, errs: list[dict]) -> list[str]:
    """Put each flagged box we filled in its next format that its rules allow. -> what changed ('phone as 0203...')."""
    info, roles = st.get("field_info") or {}, st.get("roles") or {}
    tried = st.setdefault("fmt_tried", {})
    done = []
    for e in errs:
        i = str(e.get("i"))
        kind = kind_of(e, roles)
        if not kind or i == "None":
            continue
        if kind == "message":
            fx = refit_message(page, form, st, i, e.get("words") or "")
            if fx:
                done.append(fx)
            continue
        f = info.get(i) or {"type": e.get("type")}
        seen = tried.setdefault(i, [])
        if e.get("value") and e["value"] not in seen:
            seen.append(e["value"])
        for v in candidates_for(kind, f, st, e.get("words") or ""):
            if v in seen:
                continue
            seen.append(v)
            if _set(page, form, i, v):
                done.append(f"{kind} as {v}")
                break
    return done


# ---------------------------------------------------------------- evidence: which boxes their page flagged (CONV1)
# Lead 16 Dec (open groups stall for lack of evidence: berkleys / lease-extension 'error shown: gravity: There was a
# problem with your submission. Please review the fields below.', southeastbml 'Required fields are marked with *'):
# when a failure leaves their form flagging boxes, record WHICH ones - the box's label and type, their own message for
# it, and our answer (never anything of theirs: a value we didn't put there is only described). Gravity Forms (the
# .gfield_error wrapper and its validation message), Contact Form 7 (.wpcf7-not-valid / its tip), ASP.NET validators
# (data-val-controltovalidate / Page_Validators, MVC field-validation-error), aria-invalid, error classes, and the
# browser's own :invalid. Read-only: nothing is typed, ticked or pressed.
# A form their page drew again after Send (Gravity's AJAX answer, a server round trip) has lost our marks: it is found
# again as the form on the page holding most of our boxes' names.
SNAPSHOT_JS = r"""
(formIndex) => {
  const f = document.querySelector('[data-lbf="' + formIndex + '"]'); if (!f) return [];
  const out = [];
  for (const el of f.querySelectorAll('input, select, textarea')) {
    if (/^(submit|button|image|reset|file)$/i.test(el.type || '')) continue;
    const box = /^(checkbox|radio)$/i.test(el.type || '');
    out.push({i: el.getAttribute('data-lb'), name: el.name || '', v: box ? (el.checked ? 'on' : '') : (el.value || '')});
    if (out.length >= 200) break;
  }
  return out;
}
"""
EVIDENCE_JS = r"""
([formIndex, errCls, names]) => {
  let f = document.querySelector('[data-lbf="' + formIndex + '"]'), refound = false;
  if (!f) {
    let best = null, bn = 0;
    for (const c of document.querySelectorAll('form')) {
      const n = names.filter(x => x && c.querySelector('[name="' + CSS.escape(x) + '"]')).length;
      if (n > bn) { best = c; bn = n; }
    }
    if (!best || bn < Math.min(2, names.length || 2)) return {refound: false, items: []};
    f = best; refound = true;
  }
  const ERR = new RegExp(errCls, 'i');
  const vis = el => { if (!el || !el.isConnected || !el.getClientRects().length) return false; const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05; };
  const txt = el => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, ' ').trim();
  const cls = el => (el && typeof el.className === 'string') ? el.className : '';
  const WRAP = '.gfield, .form-group, .form-field, .wpforms-field, .elementor-field-group, .wpcf7-form-control-wrap, ' +
               '.nf-field-container, .ff-el-group, .frm_form_field, .field, li, p, fieldset, tr';
  const MSG = '.gfield_validation_message, .validation_message, .wpcf7-not-valid-tip, .field-validation-error, ' +
              '.invalid-feedback, .help-block, .error-message, .errorMessage, .form-error, .parsley-errors-list, ' +
              '.wpforms-error, .nf-error-msg, .text-danger, label.error, span.error, div.error, [role=alert]';
  const aspFor = {};
  for (const v of document.querySelectorAll('span[data-val-controltovalidate], span[controltovalidate]')) {
    const id = v.getAttribute('data-val-controltovalidate') || v.getAttribute('controltovalidate');
    if (id && vis(v) && txt(v)) (aspFor[id] = aspFor[id] || []).push(txt(v));
  }
  try { for (const v of (window.Page_Validators || []))
    if (v && v.isvalid === false && v.controltovalidate)
      (aspFor[v.controltovalidate] = aspFor[v.controltovalidate] || []).push(String(v.errormessage || txt(v) || '').trim());
  } catch (e) {}
  const mvcFor = {};
  for (const v of document.querySelectorAll('[data-valmsg-for].field-validation-error'))
    if (txt(v)) mvcFor[v.getAttribute('data-valmsg-for')] = txt(v);
  const out = [], groups = new Set();
  for (const el of f.querySelectorAll('input, select, textarea')) {
    const type = (el.type || el.tagName).toLowerCase();
    if (/^(hidden|submit|button|image|reset)$/.test(type)) continue;
    const box = /^(checkbox|radio)$/.test(type);
    const wrap = el.closest(WRAP);
    const small = wrap && wrap !== f && !wrap.contains(f) && wrap.querySelectorAll('input, select, textarea').length <= 8;
    if (!vis(el) && !box && !(small && vis(wrap))) continue;
    const why = [];
    let words = '';
    if (el.getAttribute('aria-invalid') === 'true') why.push('aria-invalid');
    if (ERR.test(cls(el))) why.push('error class');
    if (small && ERR.test(cls(wrap))) why.push('field marked');
    const asp = (el.id && aspFor[el.id]) || null;
    if (asp) { why.push('asp.net validator'); words = asp.filter(Boolean)[0] || ''; }
    if (el.name && mvcFor[el.name]) { why.push('asp.net validator'); words = words || mvcFor[el.name]; }
    if (el.willValidate && el.validity && !el.validity.valid) why.push('browser :invalid');
    if (!why.length) continue;
    if (box) { const g = el.name || (wrap && txt(wrap).slice(0, 40)) || ''; if (groups.has(g)) continue; groups.add(g); }
    if (!words) for (const a of ['aria-describedby', 'aria-errormessage'])
      for (const id of (el.getAttribute(a) || '').split(/\s+/).filter(Boolean)) {
        const m = document.getElementById(id);
        if (!words && m && vis(m) && txt(m) && (m.matches(MSG) || ERR.test(cls(m)) || /error|valid/i.test(m.id || ''))) words = txt(m); }
    if (!words && small) { const m = Array.from(wrap.querySelectorAll(MSG)).find(x => vis(x) && !x.contains(el) && txt(x) && txt(x).length < 200);
      if (m) words = txt(m); }
    if (!words && why.includes('browser :invalid')) words = el.validationMessage || '';
    let lab = (el.labels && el.labels[0]) ? txt(el.labels[0]) : '';
    const q = small ? wrap.querySelector('.gfield_label, legend, .wpforms-field-label, .elementor-field-label, .field-label, label') : null;
    if ((box || !lab) && q && txt(q)) lab = txt(q);
    if (!lab) lab = el.getAttribute('aria-label') || el.placeholder || el.name || type;
    if (words && lab.indexOf(words) > 0) lab = lab.replace(words, '');
    let value = '', empty = false;
    if (el.tagName === 'SELECT') {
      const o = el.selectedOptions && el.selectedOptions[0]; value = o ? (txt(o) || o.value || '') : ''; empty = !el.value;
    } else if (box) {
      const grp = el.name ? Array.from(f.querySelectorAll('input[name="' + CSS.escape(el.name) + '"]')) : [el];
      const on = grp.filter(x => x.checked);
      value = on.map(x => (x.labels && x.labels[0] ? txt(x.labels[0]) : x.value)).join(', '); empty = !on.length;
    } else { value = el.value || ''; empty = !value; }
    out.push({i: el.getAttribute('data-lb'), name: el.name || '', label: lab.replace(/\*/g, '').replace(/\s+/g, ' ').trim().slice(0, 60),
              type, why, words: words.slice(0, 120), value: value.slice(0, 80), empty,
              req: !!(el.required || el.getAttribute('aria-required') === 'true')});
    if (out.length >= 10) break;
  }
  return {refound, items: out};
}
"""


def snapshot(page, form: dict) -> list[dict]:
    """The values every box of our form holds BEFORE we answer anything (theirs: defaults, prefilled values)."""
    try:
        return page.frames[form["frame"]].evaluate(SNAPSHOT_JS, form["index"]) or []
    except Exception:
        return []


def flagged(page, form: dict, names: list[str]) -> dict:
    """{'refound': bool, 'items': [...]} - the boxes their form flags right now (see EVIDENCE_JS)."""
    try:
        r = page.frames[form["frame"]].evaluate(EVIDENCE_JS, [form["index"], ERR_CLS, [n for n in names if n][:60]])
    except Exception:
        return {"refound": False, "items": []}
    return r if isinstance(r, dict) else {"refound": False, "items": []}


def ours_of(item: dict, initial: list[dict], answered: set, answered_names: set) -> str:
    """Our answer in a flagged box, in plain words. A value we didn't put there is never shown, only described."""
    t, v = item.get("type") or "", item.get("value") or ""
    if t in ("checkbox", "radio"):
        return f"ticked: '{v}'" if not item.get("empty") else "not ticked"
    if item.get("empty"):
        return "not answered" if t.startswith("select") else "left empty"
    i, name = item.get("i"), item.get("name") or ""
    before = next((x for x in initial if i is not None and x.get("i") == i), None) or \
        next((x for x in initial if name and x.get("name") == name), None)
    mine = (i is not None and str(i) in answered) or (name and name in answered_names) or \
        (before is not None and (before.get("v") or "") != v)
    if not mine:
        return "their default left as is" if t.startswith("select") else "their own value (not shown)"
    return f"'{v[:60]}'"


def evidence_line(items: list[dict], ours: list[str], limit: int = 4) -> str:
    """'flagged: How Did You Find Us? (select-one; ours: not answered; they said: This field is required.); ...'"""
    parts = []
    for it, o in list(zip(items, ours))[:limit]:
        said = f"; they said: {it['words']}" if it.get("words") else ""
        parts.append(f"{it.get('label') or it.get('type')} ({it.get('type')}; ours: {o}{said}; {'/'.join(it.get('why') or [])})")
    more = f" (+{len(items) - limit} more)" if len(items) > limit else ""
    return ("flagged: " + "; ".join(parts) + more) if parts else ""
