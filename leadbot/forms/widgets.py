"""Styled drop-down lists a contact form draws itself (Ray 16 Dec 04:33: "why you not choosing region?").

Many forms hide the real box (an opacity-0 <input required> or a <select>) behind their own list widget: a div that
opens a list of options when clicked (nice-select, select2, Choices.js, react-select, Webflow / Wix / theme
dropdowns, [role=combobox] / [role=listbox]). The browser still checks the hidden box on Send ('region - Please fill
out this field.') and the bot used to leave it empty. Here, inside OUR form only:

  find()    the list widgets, their question (label), whether they still show a placeholder, the box behind them;
  options() opens one (a normal click, like a person's) and reads its options;
  pick()    clicks the chosen option, then checks the box behind it now holds a value.

The option is chosen by Ray's rules (answers.choose): the true answer where ConstFix has one (London, then South East
/ England / UK for a region or location; Yes / No by what is true for us; the age band holding identity.form_age),
else the closest to a contractor, else the first real option ('select random', Ray 15 Dec 01:42). A required box with
no readable list gets our town (London) typed in directly. Never: phone country pickers, title / salutation lists,
anything answers.forbidden or a CAPTCHA question. Nothing here waits to look human or hides the bot.
"""
from __future__ import annotations

import re

from . import answers as A

FIND_JS = r"""
(formIndex) => {
  const f = document.querySelector('[data-lbf="' + formIndex + '"]'); if (!f) return [];
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const txt = el => el ? clean(el.innerText || el.textContent) : '';
  const vis = el => { if (!el || !el.isConnected || !el.getClientRects().length) return false; const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05; };
  const SEL = '[role=combobox], [aria-haspopup=listbox], .nice-select, .select2-selection, .choices__inner, ' +
              '[class*="select__control"], .vs__dropdown-toggle, .dropdown-toggle, [class*="dropdown" i][tabindex], ' +
              '[class*="select" i][tabindex], [class*="selectbox" i], button[class*="select" i], [data-dropdown]';
  const SKIP = /\biti\b|flag|dial|country-?code|phone|tel\b|lang/i;
  const WRAP = '.form-group, .field, .form-field, .elementor-field-group, .wpforms-field, .gfield, .ff-el-group, ' +
               '.nf-field-container, .frm_form_field, fieldset, [class*="field" i], [class*="form-item" i], [class*="input" i]';
  const all = Array.from(f.querySelectorAll(SEL)).filter(el => el.tagName !== 'SELECT' && el.tagName !== 'OPTION' &&
    !(el.tagName === 'INPUT' && el.getAttribute('role') !== 'combobox') && vis(el));
  // the outermost widget only (react-select's control holds an <input role=combobox>)
  const tops = all.filter(el => !all.some(o => o !== el && o.contains(el)));
  const out = [];
  tops.forEach((el, k) => {
    const cls = (typeof el.className === 'string' ? el.className : '') + ' ' + (el.id || '');
    const w = el.closest(WRAP) || el.parentElement;
    let lab = clean(el.getAttribute('aria-label'));
    if (!lab && el.getAttribute('aria-labelledby'))
      lab = el.getAttribute('aria-labelledby').split(/\s+/).map(i => txt(document.getElementById(i))).join(' ');
    if (!lab && w) { const l = w.querySelector('label, legend, .label, [class*="label" i]'); if (l && !el.contains(l)) lab = txt(l); }
    if (!lab) { let p = el.previousElementSibling;
      for (let n = 0; p && n < 3 && !lab; n++, p = p.previousElementSibling) if (vis(p) && p.tagName !== 'SELECT') lab = txt(p); }
    // the box behind it: a hidden <select> or required input in the same wrapper
    let back = null;
    if (w) back = w.querySelector('select') || w.querySelector('input[required]:not([type=checkbox]):not([type=radio])') ||
                  w.querySelector('input[type=hidden]');
    // what it shows now: its own text without the option list it carries inside (nice-select keeps it in the DOM)
    const c = el.cloneNode(true);
    c.querySelectorAll('ul, [role=listbox], .list, [class*="option" i], [class*="menu" i]').forEach(x => x.remove());
    const shown = (clean(c.textContent) || txt(el)).slice(0, 80);
    const backVal = back ? (back.value || '').trim() : '';
    const req = !!((back && (back.required || back.getAttribute('aria-required') === 'true')) ||
                   el.getAttribute('aria-required') === 'true' || /\*/.test(lab));
    el.setAttribute('data-lbdd', String(k));
    out.push({k, label: lab.slice(0, 120), shown, cls: cls.slice(0, 120), required: req,
              backing: back ? (back.getAttribute('data-lb') || '') : '', back_tag: back ? back.tagName.toLowerCase() : '',
              back_value: backVal.slice(0, 60), skip: SKIP.test(cls) || SKIP.test(lab) || !!el.closest('.iti, .intl-tel-input')});
  });
  return out.slice(0, 12);
}
"""

OPTIONS_JS = r"""
(k) => {
  const el = document.querySelector('[data-lbdd="' + k + '"]'); if (!el) return [];
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const vis = e => { if (!e || !e.isConnected || !e.getClientRects().length) return false; const s = getComputedStyle(e);
    return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05; };
  const lists = [];
  for (const a of ['aria-controls', 'aria-owns']) {
    const id = el.getAttribute(a) || (el.querySelector('[' + a + ']') || {getAttribute: () => null}).getAttribute(a);
    if (id) { const l = document.getElementById(id); if (l) lists.push(l); } }
  let w = el.parentElement;
  for (let n = 0; w && n < 3 && !lists.length; n++, w = w.parentElement)
    w.querySelectorAll('[role=listbox], ul.list, .select2-results__options, .choices__list--dropdown, [class*="menu" i], ' +
                       '[class*="options" i], [class*="dropdown-menu" i], ul').forEach(l => { if (vis(l) && !l.contains(el)) lists.push(l); });
  if (!lists.length)                    // lists drawn at the end of the page (select2, react portals)
    document.querySelectorAll('[role=listbox], .select2-results__options, [class*="menu-list" i]').forEach(l => { if (vis(l)) lists.push(l); });
  const out = []; let j = 0;
  for (const l of lists) {
    const items = l.querySelectorAll('[role=option], li, .option, [class*="option" i]');
    for (const o of items) {
      if (!vis(o) || o.querySelector('[role=option], li')) continue;
      const t = clean(o.innerText || o.textContent); if (!t || t.length > 80) continue;
      if (o.getAttribute('aria-disabled') === 'true' || /disabled/i.test(typeof o.className === 'string' ? o.className : '')) continue;
      o.setAttribute('data-lbo', String(j));
      out.push({v: String(j), t}); j++;
      if (j >= 80) break;
    }
    if (out.length) break;
  }
  return out;
}
"""

# CONV1 (live 16 Dec mu-property / khp.me 'Please select an interest', read with forms.outline): the 'I'm interested
# in...' list is a plain <button> that draws its options as plain buttons / divs (no role, no 'option' / 'menu' class),
# so no list was found and the question stayed unanswered. Before the click every element showing is marked; after it,
# the elements that appeared - the biggest group of short texts side by side - are its options.
PRE_JS = r"""() => { let n = 0;
  for (const e of document.querySelectorAll('li, [role=option], button, a, div, span, label, p')) {
    if (e.getClientRects().length) { e.setAttribute('data-lbpre', '1'); n++; } if (n > 8000) break; }
  return n; }"""
NEW_ITEMS_JS = r"""
(k) => {
  const el = document.querySelector('[data-lbdd="' + k + '"]'); if (!el) return [];
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const vis = e => { if (!e || !e.isConnected || !e.getClientRects().length) return false; const s = getComputedStyle(e);
    return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05; };
  // review A5: never a link that leaves the page, never a submit button (a pop-up's 'Book a call' is no option)
  const away = e => { const a = e.closest('a[href]'); const h = a ? (a.getAttribute('href') || '').trim() : '#';
    return !!a && !/^(?:#|javascript:)/i.test(h); };
  const cands = Array.from(document.querySelectorAll('li, [role=option], button, a, div, span, label, p'))
    .filter(e => !e.hasAttribute('data-lbpre') && !el.contains(e) && !e.contains(el) && vis(e) && !away(e) &&
                 !e.closest('[type=submit], form:not([data-lbf]) button:not([type=button])'));
  const set = new Set(cands);
  const leaf = cands.filter(e => !Array.from(e.querySelectorAll('*')).some(c => set.has(c) && clean(c.innerText)));
  const groups = new Map();
  for (const e of leaf) {
    const t = clean(e.innerText || e.textContent); if (!t || t.length > 80) continue;
    let p = e.parentElement;
    for (let u = 0; u < 2 && p && p.children.length === 1; u++) p = p.parentElement;
    if (!groups.has(p)) groups.set(p, []); groups.get(p).push(e);
  }
  // review A5: only a group the control owns (aria-controls / aria-owns) or one drawn right next to it
  const ownId = el.getAttribute('aria-controls') || el.getAttribute('aria-owns');
  const own = ownId ? document.getElementById(ownId) : null;
  const r0 = el.getBoundingClientRect();
  const near = g => { if (own && g.every(o => own.contains(o))) return true;
    const r = g[0].getBoundingClientRect();
    return r.top < r0.bottom + 450 && r.bottom > r0.top - 450 && r.left < r0.right + 500 && r.right > r0.left - 500; };
  let best = []; for (const g of groups.values()) if (g.length > best.length && near(g)) best = g;
  if (best.length < 2) return [];
  return best.slice(0, 80).map((o, j) => { o.setAttribute('data-lbo', 'x' + j);
    return {v: 'x' + j, t: clean(o.innerText || o.textContent)}; });
}
"""

STATE_JS = r"""
([k, backing]) => {
  const el = document.querySelector('[data-lbdd="' + k + '"]');
  const b = backing ? document.querySelector('[data-lb="' + backing + '"]') : null;
  return {shown: el ? (el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 80) : '',
          back: b ? (b.value || '').trim().slice(0, 60) : null};
}
"""

SET_JS = ("(e, v) => { const d = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value');"
          " if (d && d.set) d.set.call(e, v); else e.value = v;"
          " for (const t of ['input', 'change']) e.dispatchEvent(new Event(t, {bubbles: true})); return e.value; }")

PLACEHOLDER = re.compile(r"^\s*$|^\s*(?:-+\s*)?(?:please\s+)?(?:select|choose|pick)\b|^\s*-+\s*$|(?:\.\.\.|…)\s*$|"
                         r"^\s*\(?none\)?\s*$|^\s*(?:select|choose)\s+(?:one|an?\s+option)", re.I)
NOT_A_LIST = re.compile(r"title|salutation|\bprefix\b", re.I)


def _frame(page, form: dict):
    return page.frames[form["frame"]]


def find(page, form: dict) -> list[dict]:
    try:
        return _frame(page, form).evaluate(FIND_JS, form["index"]) or []
    except Exception:
        return []


def _close(page) -> None:
    try:
        page.keyboard.press("Escape")
    except Exception:
        pass


def options(page, form: dict, k: int) -> list[dict]:
    """Open widget k (one click, like a person's) and read its options [{v, t}]."""
    fr = _frame(page, form)
    loc = fr.locator(f'[data-lbdd="{k}"]').first
    try:
        loc.scroll_into_view_if_needed(timeout=2000)
    except Exception:
        pass
    try:
        fr.evaluate(PRE_JS)                    # what shows before the click (CONV1: lists drawn as plain buttons)
    except Exception:
        pass
    try:
        loc.click(timeout=3000)
    except Exception:
        try:
            loc.evaluate("e => e.click()")
        except Exception:
            return []
    page.wait_for_timeout(400)
    try:
        opts = fr.evaluate(OPTIONS_JS, k) or []
        if opts:
            return opts
        opts = fr.evaluate(NEW_ITEMS_JS, k) or []
    except Exception:
        return []
    # review A5: whatever appeared after the click is no list when any of it books or arranges something ('Book a call',
    # 'Arrange a viewing', a time slot): a pop-up, never clicked (Ray: the bot never books anything)
    from .inspect import BOOKING_FORM
    from .unblock import BOOK_LABEL
    if any(BOOK_LABEL.search(o.get("t") or "") or BOOKING_FORM.search(o.get("t") or "") for o in opts):
        return []
    return opts


def pick(page, form: dict, j: str) -> bool:
    loc = _frame(page, form).locator(f'[data-lbo="{j}"]').first
    try:
        loc.click(timeout=3000)
    except Exception:
        try:
            loc.evaluate("e => e.click()")
        except Exception:
            return False
    page.wait_for_timeout(250)
    return True


def _is_placeholder(d: dict) -> bool:
    shown = re.sub(r"[\u200b-\u200d\u2060\ufeff]", "", d.get("shown") or "")     # Material UI shows a zero-width space
    return bool(PLACEHOLDER.search(shown)) or shown.strip().endswith("?") or (bool(d.get("label")) and shown.strip("* ").lower() ==
                                               (d.get("label") or "").strip("* ").lower())


def answer_custom(page, form: dict, st: dict, plan: list[dict] | None = None) -> list[dict]:
    """Answer the styled lists of our form still on their placeholder (and the hidden boxes plan steps 'custom_choice'
    point at). -> auto-answer records [{'label', 'as'}] (also added to st['auto'])."""
    plan = plan or []
    hidden = {str(s["i"]): s for s in plan if s.get("act") == "custom_choice" and s.get("frame") == form.get("frame")}
    age = (st.get("identity") or {}).get("age") or st.get("form_age")
    done: list[dict] = []
    answered_backing: set[str] = set()
    for d in find(page, form):
        back = str(d.get("backing") or "")
        # CONV1 (live mu-property / khp.me): a 1px native <select> beside the list shows its FIRST option by default, so
        # 'the box behind it has a value' is no answer while the list itself still shows its placeholder
        if d.get("skip") or not _is_placeholder(d):
            if back and d.get("back_value"):
                answered_backing.add(back)
            continue
        req = d.get("required") or back in hidden
        if st.get("tenant_form") and not req:
            continue                           # a tenant's room form: its optional questions stay empty
        # no label (live 16 Dec Regal Estates: only 'I'm interested in…' inside the list): its own placeholder text
        key = (d.get("label") or (hidden.get(back) or {}).get("key") or d.get("shown") or "").lower()
        if not key or NOT_A_LIST.search(key) or A.forbidden(key) or A.is_captcha_box(key):
            continue
        opts = options(page, form, d["k"])
        v, how = A.choose(opts, key, None, age=age) if opts else (None, "none")
        if v is None:
            _close(page)
            continue
        text = next((o["t"] for o in opts if o["v"] == v), "")
        if not pick(page, form, v):
            _close(page)
            continue
        try:
            now = _frame(page, form).evaluate(STATE_JS, [d["k"], back])
        except Exception:
            now = {}
        if back and now.get("back") is not None and not now.get("back"):
            continue                           # the widget didn't take it: the hidden box is tried below
        if back:
            answered_backing.add(back)
        rec = {"label": (d.get("label") or d.get("shown") or key)[:40], "as": f"{A.describe('custom_choice')}: {text[:30]}"}
        done.append(rec)
    for i, stp in hidden.items():               # a required hidden box with no list we could read: our town
        if i in answered_backing:
            continue
        loc = _frame(page, form).locator(f'[data-lb="{i}"]').first
        try:
            if (loc.input_value(timeout=2000) or "").strip():
                continue
            town = A.office_for(st.get("identity_cfg")).get("town") or "London"
            if loc.evaluate(SET_JS, town):
                done.append({"label": (stp.get("label") or "")[:40], "as": f"our town ({town})"})
        except Exception:
            continue
    if done:
        st.setdefault("auto", []).extend(done)
    return done
