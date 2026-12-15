"""Playwright helpers: honest headless Chromium (default user agent, no stealth, no proxy settings of our own).

Executable: env CHROME_PATH if set, otherwise Playwright's bundled Chromium (official Docker image).
Call from a worker thread, never from inside an asyncio event loop (Playwright sync API).
"""
from __future__ import annotations

import os
import re
from contextlib import contextmanager

NAV_TIMEOUT_MS = 30_000
CHALLENGE_TITLE = re.compile(
    r"just a moment|attention required|access denied|verify you are human|are you a robot|security check|"
    r"ddos-guard|pardon our interruption|request rejected|bot verification", re.I)


@contextmanager
def browser_session():
    from playwright.sync_api import sync_playwright
    kw: dict = {"headless": True}
    if os.environ.get("CHROME_PATH"):
        kw["executable_path"] = os.environ["CHROME_PATH"]
    with sync_playwright() as p:
        b = p.chromium.launch(**kw)
        try:
            yield b
        finally:
            b.close()


def new_page(browser):
    """Fresh context per firm (no shared cookies)."""
    context = browser.new_context(viewport={"width": 1280, "height": 900}, locale="en-GB")
    page = context.new_page()
    page.set_default_timeout(15_000)
    return page


def settle(page, ms: int = 5000) -> None:
    try:
        page.wait_for_load_state("networkidle", timeout=ms)
    except Exception:
        pass


def goto(page, url: str) -> tuple[int, bool, str | None]:
    """Load url. Returns (http status, blocked, error)."""
    try:
        resp = page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
    except Exception as e:  # DNS, TLS, timeout
        return 0, False, type(e).__name__
    settle(page)
    status = resp.status if resp else 0
    try:
        title = page.title() or ""
    except Exception:
        title = ""
    return status, status in (401, 403, 429) or bool(CHALLENGE_TITLE.search(title)), None


ANALYSE_JS = r"""
(fi) => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const txt = el => el ? clean(el.innerText || el.textContent) : '';
  const vis = el => { if (!el || !el.getClientRects().length) return false; const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05; };
  const labelOf = el => {
    let t = el.labels && el.labels.length ? Array.from(el.labels).map(txt).join(' ') : '';
    if (!t && el.closest('label')) t = txt(el.closest('label'));
    if (!t) t = clean(el.getAttribute('aria-label'));
    if (!t && el.getAttribute('aria-labelledby'))
      t = el.getAttribute('aria-labelledby').split(/\s+/).map(i => txt(document.getElementById(i))).join(' ');
    if (!t) { let w = el.parentElement;
      for (let k = 0; k < 3 && w && w.tagName !== 'FORM'; k++, w = w.parentElement) {
        if (w.querySelectorAll('input:not([type=hidden]), select, textarea').length > 1) break;
        t = txt(w); if (t) break; } }
    return t.slice(0, 200);
  };
  const groupOf = el => { const g = el.closest('fieldset, [role=radiogroup], .form-group, .gfield, .wpforms-field');
    const lg = g && g.querySelector('legend, .gfield_label, .wpforms-field-label');
    return (lg ? txt(lg) : (g ? txt(g) : '')).slice(0, 200); };
  const REQ = '.gfield_contains_required, .wpforms-field-required, .required, .is-required, ' +
              '.wpcf7-validates-as-required, .wpcf7-acceptance:not(.optional)';
  const headingBefore = f => { let h = '';
    for (const e of document.querySelectorAll('h1,h2,h3,h4'))
      if (e.compareDocumentPosition(f) & Node.DOCUMENT_POSITION_FOLLOWING) h = txt(e);
    return h.slice(0, 200); };
  let n = 0;
  const forms = Array.from(document.forms).map((f, k) => {
    f.setAttribute('data-lbf', String(k));
    const c = f.cloneNode(true); c.querySelectorAll('select, script, style, noscript').forEach(x => x.remove());
    const fields = Array.from(f.elements).filter(e => /^(INPUT|SELECT|TEXTAREA)$/.test(e.tagName)).map(el => {
      const i = n++; el.setAttribute('data-lb', String(i));
      const type = (el.type || el.tagName).toLowerCase(), label = labelOf(el);
      const box = type === 'checkbox' || type === 'radio';
      const cls = typeof el.className === 'string' ? el.className : '';
      return { i, tag: el.tagName.toLowerCase(), type, name: el.name || '', id: el.id || '',
        ph: el.getAttribute('placeholder') || '', ac: el.getAttribute('autocomplete') || '', label,
        group: box ? groupOf(el) : '', value: el.value || '',
        req: !!(el.required || el.getAttribute('aria-required') === 'true' || /required/i.test(cls) ||
                el.closest(REQ) || /\*/.test(label)),
        vis: vis(el) || (box && (Array.from(el.labels || []).some(vis) || vis(el.closest('label')))),
        maxlen: el.maxLength > 0 ? el.maxLength : null,
        options: el.tagName === 'SELECT' ? Array.from(el.options).map(o => ({ v: o.value, t: clean(o.text) })) : null };
    });
    return { frame: fi, index: k, id: f.id || '', cls: typeof f.className === 'string' ? f.className : '',
      action: f.getAttribute('action') || '', text: clean(c.textContent).slice(0, 3000), heading: headingBefore(f),
      vis: vis(f), fields };
  });
  const capSel = '.g-recaptcha, .grecaptcha-badge, .h-captcha, .cf-turnstile, .frc-captcha, [data-sitekey], ' +
                 '[class*="captcha" i], [id*="captcha" i], [name*="captcha" i], [src*="captcha" i]';
  const scripts = Array.from(document.scripts);
  const inline = scripts.filter(s => !s.src).map(s => s.textContent).join('\n');
  return {
    url: location.href, title: document.title || '',
    text: document.body ? clean(document.body.innerText).slice(0, 30000) : '',
    links: Array.from(document.querySelectorAll('a[href]')).slice(0, 500).map(a => [a.href, txt(a).slice(0, 80)]),
    iframes: Array.from(document.querySelectorAll('iframe')).map(f => f.src || '').filter(Boolean),
    scripts: scripts.map(s => s.src).filter(Boolean),
    cap_nodes: Array.from(document.querySelectorAll(capSel)).slice(0, 10)
      .map(e => (e.tagName + ' ' + (typeof e.className === 'string' ? e.className : '') + ' ' + (e.id || '')).slice(0, 120)),
    inline_captcha: (inline.match(/grecaptcha\.(?:execute|render|ready)|recaptcha\/api\.js|hcaptcha\.com|challenges\.cloudflare\.com\/turnstile|friendlycaptcha|wpcf7_recaptcha|["']sitekey["']\s*:\s*["'][^"']+/gi) || []).slice(0, 5),
    forms };
}
"""


def analyse(page) -> dict:
    """Read the main frame and every child frame; merge forms and captcha signals into one dict."""
    info: dict | None = None
    for fi, frame in enumerate(page.frames):
        try:
            part = frame.evaluate(ANALYSE_JS, fi)
        except Exception:
            continue
        if info is None:
            info = part
            continue
        info["forms"] += part["forms"]
        for k in ("iframes", "scripts", "cap_nodes", "inline_captcha"):
            info[k] += part[k]
    return info or {"url": page.url, "title": "", "text": "", "links": [], "iframes": [], "scripts": [],
                    "cap_nodes": [], "inline_captcha": [], "forms": []}
