"""What a failed form is really made of, READ-ONLY (CONV1 16 Dec: the biggest our-side failures can't be fixed blind).

    python -m leadbot.forms.outline --message 808          (on the diagnostics allowlist; one form per line)

Live 16 Dec: 'Please select an interest' failed 9 times in 48 h on one estate-agent theme (mu-property, Prime London,
LREO, Regal, Woodward, Expert) with BOTH fixes for it live - each fix was built on a guessed test page, and the
stored notes list only name / email / phone / message: the 'I'm interested in...' control is not seen at all. This
loads the form page the way the forms lane does (forms.inspect.inspect_page: robots.txt, the bot's honest identity,
its own pages only, the normal time limit) and prints:
  - every control inside our form and in the wrapper around it (tag, type, name, id, classes, label, required,
    visible, placeholder text, a list's first options) and the elements that look like a drawn list (select-like
    classes, role=combobox/listbox, tabindex), with the option texts they carry;
  - what the bot's own finders return on that page: lists still on a placeholder (unblock.PLACEHOLDER_SELECTS_JS),
    styled lists (widgets.FIND_JS), choice groups (unblock.GROUPS_JS).
Nothing is typed, ticked or sent and nothing is stored (at most the 'Contact us' / 'I am...' button the checker
itself opens to show a pop-up form; the finders only mark elements with data- attributes in the throw-away page). A refusal (robots.txt, 403, challenge) is reported, never worked around.
"""
from __future__ import annotations

import json
import time

PER_SITE_S = 60

OUTLINE_JS = r"""
([formIndex]) => {
  const f = document.querySelector('[data-lbf="' + formIndex + '"]'); if (!f) return {error: 'form not found'};
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const txt = el => el ? clean(el.innerText || el.textContent) : '';
  const vis = el => { if (!el || !el.isConnected || !el.getClientRects().length) return false; const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05; };
  // the wrapper: up to two levels out while it holds no other form (where a theme leaves a list outside <form>)
  let w = f;
  for (let k = 0; k < 2 && w.parentElement && w.parentElement !== document.body; k++) {
    if (w.parentElement.querySelectorAll('form').length > 1) break;
    w = w.parentElement;
  }
  const label = el => {
    let l = (el.labels && el.labels[0] && txt(el.labels[0])) || clean(el.getAttribute('aria-label'));
    if (!l && el.id) { const x = document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); if (x) l = txt(x); }
    if (!l) { const g = el.closest('.form-group, .field, [class*="field" i], fieldset, p, li');
              const x = g && g.querySelector('label, legend, .label, [class*="label" i]'); if (x && !el.contains(x)) l = txt(x); }
    return l.slice(0, 70);
  };
  const SEL = 'input, select, textarea, button, [role=combobox], [role=listbox], [role=radio], [role=checkbox], ' +
              '[role=option], [aria-haspopup], [contenteditable=true], [class*="select" i], [class*="dropdown" i], ' +
              '[class*="choice" i], [class*="pill" i], [tabindex]';
  const out = [];
  for (const el of w.querySelectorAll(SEL)) {
    if (out.length >= 60) break;
    if (el.tagName === 'OPTION') continue;
    const cls = typeof el.className === 'string' ? el.className : (el.getAttribute('class') || '');
    const row = {in_form: f.contains(el), tag: el.tagName.toLowerCase(), type: el.type || el.getAttribute('role') || '',
                 name: (el.name || el.getAttribute('name') || '').slice(0, 40), id: (el.id || '').slice(0, 40),
                 cls: cls.slice(0, 90), label: label(el), vis: vis(el),
                 req: !!(el.required || el.getAttribute('aria-required') === 'true'),
                 ph: clean(el.getAttribute('placeholder') || el.getAttribute('title') || el.getAttribute('data-placeholder')).slice(0, 50)};
    if (el.tagName === 'SELECT') {
      row.multiple = el.multiple;
      row.value = (el.value || '').slice(0, 30);
      row.options = Array.from(el.options).slice(0, 10).map(o => clean(o.text).slice(0, 30) + (o.value === '' ? ' [empty]' : ''));
    } else if (!/^(INPUT|TEXTAREA)$/.test(el.tagName)) {
      row.text = txt(el).slice(0, 80);
      const items = el.querySelectorAll('li, [role=option], .option, [class*="option" i]');
      if (items.length) row.items = Array.from(items).slice(0, 10).map(i => txt(i).slice(0, 30));
    } else if (el.type === 'hidden') {
      row.value_set = !!el.value;
    }
    out.push(row);
  }
  return {form_tag: f.tagName.toLowerCase(), form_cls: (typeof f.className === 'string' ? f.className : '').slice(0, 90),
          action: (f.getAttribute('action') || '').slice(0, 90), novalidate: f.hasAttribute('novalidate'),
          wrapper_levels: w === f ? 0 : (w === f.parentElement ? 1 : 2), forms_on_page: document.querySelectorAll('form').length,
          controls: out};
}
"""


def _firm_for(ctx, message_id: int):
    m = ctx.db.one("SELECT id, firm_id, mailbox, blocked_reason FROM messages WHERE id=? AND channel='form'",
                   (int(message_id),))
    if not m:
        return None, None
    return m, ctx.db.one("SELECT * FROM firms WHERE id=?", (m["firm_id"],))


def outline(ctx, browser, message_id: int) -> dict:
    from . import browser as B
    from . import unblock as U
    from . import widgets as WG
    from .inspect import PLACEHOLDER, inspect_page
    m, firm = _firm_for(ctx, message_id)
    if not firm:
        return {"message": message_id, "error": "no form message with that id"}
    view = dict(firm)          # the page the message went to first
    if m["mailbox"] and str(m["mailbox"]).startswith("http"):
        view["form_url"] = m["mailbox"]
    page = B.new_page(browser)
    try:
        notes, form, _plan = inspect_page(ctx, view, page, time.monotonic() + PER_SITE_S)
        out = {"message": message_id, "site": firm["domain"], "reason": (m["blocked_reason"] or "")[:160],
               "page": page.url[:120],
               "notes": {k: notes.get(k) for k in ("has_form", "usable", "widget", "unfillable_required", "captcha",
                                                    "blocked", "transient", "reason") if notes.get(k) is not None}}
        if not form:
            return out
        fr = page.frames[form["frame"]]
        out["fields_seen"] = [{k: f.get(k) for k in ("label", "type", "tag", "name", "required", "vis")}
                              for f in (form.get("fields") or [])][:20]
        for key, call in (("outline", lambda: fr.evaluate(OUTLINE_JS, [form["index"]])),
                          ("placeholder_lists", lambda: fr.evaluate(U.PLACEHOLDER_SELECTS_JS,
                                                                    [form["index"], PLACEHOLDER.pattern])),
                          ("styled_lists", lambda: fr.evaluate(WG.FIND_JS, form["index"])),
                          ("choice_groups", lambda: fr.evaluate(U.GROUPS_JS, [form["index"], True]))):
            try:
                out[key] = call()
            except Exception as e:              # noqa: BLE001 - one finder's trouble never hides the others
                out[key] = f"error: {type(e).__name__}: {str(e)[:80]}"
        return out
    except Exception as e:                      # noqa: BLE001
        return {"message": message_id, "site": firm["domain"], "error": f"{type(e).__name__}: {str(e)[:120]}"}
    finally:
        B.close_page(page)


def main(argv=None) -> int:
    import argparse

    from ..context import build_context
    from . import browser as B
    ap = argparse.ArgumentParser(prog="python -m leadbot.forms.outline")
    ap.add_argument("--message", type=int, required=True)
    a = ap.parse_args(argv)
    ctx = build_context()
    with B.managed_session() as sess:
        r = outline(ctx, sess.get(), a.message)
    print(json.dumps(r, default=str, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
