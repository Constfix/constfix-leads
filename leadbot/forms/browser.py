"""Playwright helpers: honest headless Chromium (default user agent, no stealth, no proxy settings of our own).

Executable: env CHROME_PATH if set, otherwise Playwright's bundled Chromium (official Docker image).
Call from a worker thread, never from inside an asyncio event loop (Playwright sync API).
"""
from __future__ import annotations

import os
import re
import signal
import threading
import time
import uuid
from contextlib import contextmanager

NAV_TIMEOUT_MS = 30_000
RECYCLE_EVERY = 25          # fresh Chromium after this many forms (memory stays flat over weeks)
CHALLENGE_TITLE = re.compile(
    r"just a moment|attention required|access denied|verify you are human|are you a robot|security check|"
    r"ddos-guard|pardon our interruption|request rejected|bot verification", re.I)


def _proc_tree(root: int) -> list[int]:
    """root and all its descendants (Linux /proc), children first."""
    kids: dict[int, list[int]] = {}
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            with open(f"/proc/{d}/stat", "rb") as f:
                ppid = int(f.read().rsplit(b")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            continue
        kids.setdefault(ppid, []).append(int(d))
    out: list[int] = []

    def walk(pid: int) -> None:
        for c in kids.get(pid, []):
            walk(c)
        out.append(pid)
    walk(root)
    return out


def _stat(pid: int) -> tuple[str, int] | None:
    """(state, ppid) from /proc/<pid>/stat, or None if the process is gone."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as f:
            rest = f.read().rsplit(b")", 1)[1].split()
        return rest[0].decode(), int(rest[1])
    except (OSError, ValueError, IndexError):
        return None


def _pids_with(marker: str) -> list[int]:
    found = []
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            with open(f"/proc/{d}/cmdline", "rb") as f:
                if marker.encode() in f.read():
                    found.append(int(d))
        except OSError:
            continue
    return found


class Session:
    """One Playwright driver + one Chromium that can be killed from a watchdog thread and relaunched.

    Each Chromium gets a unique marker switch on its command line, so a kill only ever hits this session's own
    browser processes (the checker's lane may be running its own browser in the same container)."""

    def __init__(self, recycle_every: int = RECYCLE_EVERY):
        self.recycle_every = recycle_every
        self._pw = None
        self.browser = None
        self.marker = ""
        self.uses = 0
        self.launches = 0
        self.killed = False
        self._dead_pids: list[int] = []

    def _launch(self) -> None:
        from playwright.sync_api import sync_playwright
        if self._pw is None:
            self._pw = sync_playwright().start()
        self.marker = f"--constfix-session={uuid.uuid4().hex}"
        kw: dict = {"headless": True, "args": [self.marker]}
        if os.environ.get("CHROME_PATH"):
            kw["executable_path"] = os.environ["CHROME_PATH"]
        self.browser = self._pw.chromium.launch(**kw)
        self.uses, self.killed = 0, False
        self.launches += 1

    def get(self):
        """A live browser: relaunched after a crash, a watchdog kill, or every recycle_every forms."""
        dead = self.browser is None or self.killed
        if not dead:
            try:
                dead = not self.browser.is_connected()
            except Exception:
                dead = True
        if dead or self.uses >= self.recycle_every:
            self._close_browser()
            self.reap()
            self._launch()
        self.uses += 1
        return self.browser

    def kill(self) -> None:
        """Watchdog: SIGKILL this session's Chromium (safe from any thread; uses no Playwright objects)."""
        self.killed = True
        for root in _pids_with(self.marker) if self.marker else []:
            for pid in _proc_tree(root):
                try:
                    os.kill(pid, signal.SIGKILL)
                    self._dead_pids.append(pid)
                except OSError:
                    pass

    def reap(self) -> None:
        """Collect killed Chromium helpers that were re-parented to us. In Docker the bot is PID 1, which would
        otherwise leave them as zombies for weeks. Only pids this session killed are touched."""
        left = []
        me = os.getpid()
        for pid in self._dead_pids:
            st = _stat(pid)
            if st is None:
                continue                      # gone (reaped by init / the driver)
            state, ppid = st
            if ppid != me or state != "Z":
                if ppid == me:
                    left.append(pid)          # our child, still exiting: try again next time
                continue                      # not our child (or the pid was reused): never wait on it
            try:
                done, _ = os.waitpid(pid, os.WNOHANG)
                if done == 0:
                    left.append(pid)          # still exiting: try again next time
            except ChildProcessError:
                pass                          # not ours (the driver reaps the browser itself) or already gone
            except OSError:
                pass
        self._dead_pids = left[-200:]

    def _close_browser(self) -> None:
        if self.browser is not None:
            try:
                self.browser.close()
            except Exception:
                pass
        self.browser = None

    def close(self) -> None:
        self._close_browser()
        self.reap()
        if self._pw is not None:
            try:
                self._pw.stop()
            except Exception:
                pass
            self._pw = None


class Watchdog:
    """Hard time limit for one step: if `seconds` pass, the session's browser is killed, so any Playwright call
    stuck on a hanging site raises instead of stalling the lane. Use as a context manager."""

    def __init__(self, session: Session | None, seconds: float):
        self.session, self.seconds, self.fired = session, seconds, False
        self._t: threading.Timer | None = None

    def _fire(self) -> None:
        self.fired = True
        if self.session is not None:
            self.session.kill()

    def __enter__(self):
        if self.session is not None and self.seconds > 0:
            self._t = threading.Timer(self.seconds, self._fire)
            self._t.daemon = True
            self._t.start()
        return self

    def __exit__(self, *exc):
        if self._t is not None:
            self._t.cancel()
        return False


@contextmanager
def browser_session():
    s = Session()
    try:
        yield s.get()
    finally:
        s.close()


@contextmanager
def managed_session():
    s = Session()
    try:
        yield s
    finally:
        s.close()


def new_page(browser, timeout_ms: int = 15_000):
    """Fresh context per firm (no shared cookies)."""
    context = browser.new_context(viewport={"width": 1280, "height": 900}, locale="en-GB")
    page = context.new_page()
    page.set_default_timeout(timeout_ms)
    return page


def close_page(page) -> None:
    try:
        page.context.close()
    except Exception:
        pass


# Reveal-on-scroll themes (WOW.js, AOS...) keep boxes invisible until scrolled past: their required 'Full name' /
# 'Email' boxes were missed and then stopped the send (live 15 Dec). A quick scroll down and back shows them.
WAKE_JS = r"""
async () => {
  const h = Math.min(document.body ? document.body.scrollHeight : 0, 40000);
  const step = Math.max((window.innerHeight || 900) * 0.8, h / 12);
  for (let y = step; y < h; y += step) { window.scrollTo(0, y); await new Promise(r => setTimeout(r, 90)); }
  window.scrollTo(0, 0);
  return true;
}
"""


def wake(page) -> None:
    try:
        page.main_frame.evaluate(WAKE_JS)
        page.wait_for_timeout(250)
    except Exception:
        pass


def settle(page, ms: int = 5000) -> None:
    try:
        page.wait_for_load_state("networkidle", timeout=ms)
    except Exception:
        pass


def goto(page, url: str, timeout_ms: int = NAV_TIMEOUT_MS) -> tuple[int, bool, str | None]:
    """Load url. Returns (http status, blocked, error)."""
    try:
        resp = page.goto(url, wait_until="domcontentloaded", timeout=max(1000, min(NAV_TIMEOUT_MS, timeout_ms)))
    except Exception as e:  # DNS, TLS, timeout
        return 0, False, type(e).__name__
    settle(page, min(5000, max(500, timeout_ms // 4)))
    status = resp.status if resp else 0
    try:
        title = page.title() or ""
    except Exception:
        title = ""
    return status, status in (401, 403, 429) or bool(CHALLENGE_TITLE.search(title)), None


NEXT_HELPER_JS = r"""
  // a form's own 'Next' / 'Continue' button (multi-step forms). A Send-type button counts only when it plainly says
  // 'Next' (CF7 multi-step, Formidable): never a 'Continue' that may be the final Send.
  const nextButton = (f, vis) => {
    const lab = b => ((b.innerText || b.value || b.getAttribute('aria-label') || b.title || '') + '').replace(/\s+/g, ' ').trim();
    const cls = b => (typeof b.className === 'string' ? b.className : '') + ' ' + (b.id || '');
    const NEXT = /^(?:next|continue|next\s+(?:step|page)|proceed|go\s+to\s+(?:the\s+)?(?:next\s+)?step(?:\s*\d+)?|step\s*\d+|continue\s+to\s+(?:step\s*\d+|the\s+next\s+step))\b|^(?:›|→|>|»)$/i;
    const NEXT_CLS = /gform_next_button|wpforms-page-next|ff-btn-next|forminator-button-next|nf-next|frm_next|(?:^|[\s_-])(?:btn-next|next-step|next-page|page-next|button-next|step-next|nextstep|next)(?:$|[\s_-])/i;
    const NOT_TXT = /\b(?:send|submit|enquire|finish|done|back|previous|prev|search|subscribe|sign\s*up|log\s*in|reading)\b/i;
    const NOT_CLS = /slick|swiper|carousel|slider|owl-|(?:^|[\s_-])prev/i;
    const isSubmit = b => (b.tagName === 'BUTTON' && (b.getAttribute('type') || 'submit').toLowerCase() === 'submit') ||
                          (b.tagName === 'INPUT' && /^(submit|image)$/i.test(b.type || ''));
    const outside = f.id ? Array.from(document.querySelectorAll('[form="' + CSS.escape(f.id) + '"]')) : [];
    for (const b of [...f.querySelectorAll('button, input[type=button], input[type=submit], a, [role=button]'), ...outside]) {
      if (!vis(b) || b.disabled) continue;
      const t = lab(b), c = cls(b);
      if (NOT_TXT.test(t) || NOT_CLS.test(c)) continue;
      const byText = NEXT.test(t), byCls = NEXT_CLS.test(c) && t.length <= 30;
      if (!byText && !byCls) continue;
      if (isSubmit(b) && !/^next(?:\s+(?:step|page))?\b|^(?:›|→|>|»)$/i.test(t) && !(byCls && !/continue|proceed/i.test(t)))
        continue;
      return {el: b, text: t.slice(0, 30), submit: isSubmit(b)};
    }
    return null;
  };
"""


ANALYSE_JS = r"""
(fi) => {
__NEXT_HELPER__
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
  // the wrapper that holds this one field only (its label, help text): for honeypot notes
  const ownWrap = el => { let w = el.parentElement, best = null;
    for (let k = 0; k < 4 && w && w.tagName !== 'FORM'; k++, w = w.parentElement) {
      if (w.querySelectorAll('input:not([type=hidden]), select, textarea').length > 1) break;
      best = w; }
    return best; };
  const HP_CLS = '.gform_validation_container, [class*="honeypot"], [id*="honeypot"], [class*="hp-field"], ' +
                 '.ohnohoney, .akismet-fields-container, .wpforms-field-hp, .nf-field-hp, [class*="-hp-"]';
  // a spam trap's wrapper sits INSIDE the form: a page-wide aria-hidden (cookie / menu overlay open) or a theme class
  // like 'section-hp-contact' around the whole form never makes every box a 'honeypot' (live 15 Dec: 'never reached
  // a message box' on one-page sites)
  const inside = (el, sel, f) => { const a = el.closest(sel); return !!a && a !== f && f.contains(a); };
  const offPage = q => q.right + (window.scrollX || 0) < 0 || q.bottom + (window.scrollY || 0) < -100 ||
                       q.left > (window.innerWidth || 1280) + 1000;
  const hpOf = (el, box, f) => {
    if (inside(el, HP_CLS, f) || inside(el, '[aria-hidden="true"]', f)) return true;
    if (box) return false;                       // styled tick boxes hide the real input on purpose
    if (el.getAttribute('tabindex') === '-1') return true;
    const r = el.getBoundingClientRect();
    if (r.width < 2 && r.height < 2) return true;
    // page coordinates (a scrolled page never makes the top boxes 'off screen'); a form in a slider is not a trap
    if (offPage(r) && !offPage(f.getBoundingClientRect())) return true;
    return false;
  };
  // the question a tick box / radio belongs to (INV1, live 15 Dec lordscover: 'Are you an overseas landlord / owner?*'
  // as two tick boxes Yes / No): the builder's group and its label, else the nearest block holding 2+ of these boxes
  const GROUP_SEL = 'fieldset, [role=radiogroup], [role=group], .form-group, .gfield, .wpforms-field, .elementor-field-group, ' +
                    '.ff-el-group, .nf-field-container, .frm_form_field, .form-field, .field-group, .wpcf7-form-control-wrap';
  const groupOf = el => { let g = el.closest(GROUP_SEL);
    if (g && g.classList && g.classList.contains('wpcf7-form-control-wrap') && g.parentElement) g = g.parentElement;
    if (!g) { let a = el.parentElement;            // only a block of short OPTIONS (Yes / No, services), never a run of
      for (let k = 0; a && a.tagName !== 'FORM' && k < 4; k++, a = a.parentElement) {     // consent / marketing sentences
        const bs = Array.from(a.querySelectorAll('input[type=' + el.type + ']'));
        if (bs.length >= 2 && bs.length <= 12) {
          const others = a.querySelectorAll('input:not([type=hidden]):not([type=' + el.type + ']), textarea, select').length;
          const short = others <= 1 && bs.every(b => { const l = (b.labels && b.labels[0]) || b.closest('label');
                                                       return txt(l || b.parentElement).length <= 30; });
          if (short) g = a;
          break; } } }
    const lg = g && g.querySelector('legend, .gfield_label, .wpforms-field-label, .elementor-field-label, ' +
                                    '.ff-el-input--label, .nf-field-label, label.frm_primary_label, .field-label');
    return (lg ? txt(lg) : (g ? txt(g) : '')).slice(0, 200); };
  const REQ = '.gfield_contains_required, .wpforms-field-required, .required, .is-required, .elementor-field-required, ' +
              '.required-field, .ff-el-is-required, .wpcf7-validates-as-required, .wpcf7-acceptance:not(.optional)';
  const headingBefore = f => { let h = '';
    for (const e of document.querySelectorAll('h1,h2,h3,h4'))
      if (e.compareDocumentPosition(f) & Node.DOCUMENT_POSITION_FOLLOWING) h = txt(e);
    return h.slice(0, 200); };
  let n = 0;
  // BUG2: markers left by an earlier read (a form their script copied or re-drew since) never point at two boxes
  document.querySelectorAll('[data-lb]').forEach(e => e.removeAttribute('data-lb'));
  document.querySelectorAll('[data-lbf]').forEach(e => e.removeAttribute('data-lbf'));
  // IMP6 16 Dec: a contact box NOT inside a <form> (a JavaScript widget posting by fetch / XHR: name / email /
  // message boxes and a Send button in a div). Taken only when one container holds a visible message textarea, a
  // visible email box and a Send-type button (button, input or a link); never around a real <form>; at most 20
  // boxes. An email-only box (a newsletter) has no textarea, so it is never one. Marked data-lbf like a form.
  const SEND_RX = /^\s*(?:send|submit|send\s+(?:a\s+|your\s+|us\s+a\s+)?(?:message|enquiry|inquiry|request|now|it)|enquire(?:\s+now)?|get\s+in\s+touch|contact\s+us|let'?s\s+talk|message\s+us|request\s+(?:a\s+)?call\s*back|go)\s*[!.>»›→]*\s*$/i;
  const sendLike = b => vis(b) && SEND_RX.test(txt(b) || b.value || b.getAttribute('aria-label') || '');
  const emailBox = e => vis(e) && e.tagName === 'INPUT' && (e.type === 'email' ||
    /e-?mail/i.test((e.name || '') + ' ' + (e.id || '') + ' ' + (e.placeholder || '') + ' ' + labelOf(e)));
  const widgets = [];
  for (const ta of document.querySelectorAll('textarea')) {
    if (ta.closest('form') || !vis(ta)) continue;
    let c = ta.parentElement;
    for (let d = 0; c && d < 7 && c !== document.body && c !== document.documentElement; d++, c = c.parentElement) {
      if (c.querySelector('form')) break;                       // never around a real form
      const boxes = Array.from(c.querySelectorAll('input, select, textarea')).filter(e => (e.type || '') !== 'hidden');
      if (boxes.length > 20) break;
      const send = Array.from(c.querySelectorAll('button, input[type=button], input[type=submit], a, [role=button]')).find(sendLike);
      if (boxes.some(emailBox) && send) {
        if (!widgets.some(w => w === c || w.contains(c) || c.contains(w))) widgets.push(c);
        break;
      }
    }
  }
  const containers = [...Array.from(document.forms), ...widgets];
  const forms = containers.map((f, k) => {
    const pseudo = f.tagName !== 'FORM';
    f.setAttribute('data-lbf', String(k));
    const c = f.cloneNode(true); c.querySelectorAll('select, script, style, noscript').forEach(x => x.remove());
    const els = pseudo ? Array.from(f.querySelectorAll('input, select, textarea')) : Array.from(f.elements);
    const fields = els.filter(e => /^(INPUT|SELECT|TEXTAREA)$/.test(e.tagName)).map(el => {
      const i = n++; el.setAttribute('data-lb', String(i));
      const type = (el.type || el.tagName).toLowerCase(), label = labelOf(el);
      const box = type === 'checkbox' || type === 'radio';
      const cls = typeof el.className === 'string' ? el.className : '';
      return { i, tag: el.tagName.toLowerCase(), type, name: el.name || '', id: el.id || '',
        ph: el.getAttribute('placeholder') || '', ac: el.getAttribute('autocomplete') || '', label,
        group: box ? groupOf(el) : '', value: el.value || '', checked: !!el.checked,
        seltext: el.tagName === 'SELECT' && el.selectedIndex >= 0 ? clean(el.options[el.selectedIndex].text) : '',
        req: !!(el.required || el.getAttribute('aria-required') === 'true' || /required/i.test(cls) ||
                el.closest(REQ) || /\*/.test(label)),
        vis: vis(el) || (box && (Array.from(el.labels || []).some(vis) || vis(el.closest('label')))),
        // drawn on the page at all (an opacity-0 box behind a styled list is; one in a display:none section isn't)
        drawn: el.getClientRects().length > 0,
        hp: hpOf(el, box, f), note: (() => { const w = ownWrap(el); return w ? txt(w).slice(0, 200) : ''; })(),
        maxlen: el.maxLength > 0 ? el.maxLength : null, minlen: el.minLength > 0 ? el.minLength : null,
        pattern: el.getAttribute('pattern') || '', inputmode: el.getAttribute('inputmode') || '',
        // INV1 15 Dec: the validator's own hints (jQuery Validate / Parsley classes and data-rule-*, CF7
        // validates-as-*, intl-tel-input, masks) so the value goes in the format the box wants first time
        hint: (cls + ' ' + Array.from(el.attributes).filter(a => /^data-(?:rule|validat|parsley|mask|inputmask|msg)/i
                 .test(a.name)).map(a => a.name + '=' + a.value).join(' ') + ' ' +
               ((el.closest('.iti, .intl-tel-input') || el.classList.contains('iti__tel-input')) ? 'iti' : '') + ' ' +
               (() => { const w = el.closest('.wpcf7-form-control-wrap, .gfield, .wpforms-field, .elementor-field-group, ' +
                          '.form-group, .ff-el-group, .nf-field-container');
                        return w && typeof w.className === 'string' ? w.className : ''; })()).slice(0, 300),
        options: el.tagName === 'SELECT' ? Array.from(el.options).map(o => ({ v: o.value, t: clean(o.text) })) : null };
    });
    return { frame: fi, index: k, id: f.id || '', cls: typeof f.className === 'string' ? f.className : '',
      action: f.getAttribute('action') || '', text: clean(c.textContent).slice(0, 3000), heading: headingBefore(f),
      vis: vis(f), fields, has_textarea: !!f.querySelector('textarea'),
      has_password: Array.from(f.querySelectorAll('input[type=password]')).some(vis),
      next_vis: !!nextButton(f, vis), widget: pseudo };
  });
  const capSel = '.g-recaptcha, .grecaptcha-badge, .h-captcha, .cf-turnstile, .frc-captcha, .mtcaptcha, #mtcaptcha, ' +
                 '[data-sitekey], [data-captcha], [id*="arkose" i], [class*="arkose" i], [id*="funcaptcha" i], ' +
                 '[class*="captcha" i], [id*="captcha" i], [name*="captcha" i], [src*="captcha" i]';
  const scripts = Array.from(document.scripts);
  const inline = scripts.filter(s => !s.src).map(s => s.textContent).join('\n');
  return {
    url: location.href, title: document.title || '', h1: txt(document.querySelector('h1')).slice(0, 200),
    text: document.body ? clean(document.body.innerText).slice(0, 30000) : '',
    links: Array.from(document.querySelectorAll('a[href]')).slice(0, 500).map(a => [a.href, txt(a).slice(0, 80)]),
    iframes: Array.from(document.querySelectorAll('iframe')).map(f => f.src || '').filter(Boolean),
    scripts: scripts.map(s => s.src).filter(Boolean),
    cap_nodes: Array.from(document.querySelectorAll(capSel)).slice(0, 10)
      .map(e => (e.tagName + ' ' + (typeof e.className === 'string' ? e.className : '') + ' ' + (e.id || '')).slice(0, 120)),
    inline_captcha: (inline.match(/grecaptcha\.(?:execute|render|ready|enterprise)|recaptcha\/(?:api|enterprise)\.js|hcaptcha\.(?:com|render)|challenges\.cloudflare\.com\/turnstile|turnstile\.render|friendlycaptcha|friendlyChallenge|mtcaptcha|arkose|funcaptcha|wpcf7_recaptcha|["']sitekey["']\s*:\s*["'][^"']+/gi) || []).slice(0, 5),
    forms };
}
"""

ANALYSE_JS = ANALYSE_JS.replace("__NEXT_HELPER__", NEXT_HELPER_JS)


def analyse(page) -> dict:
    """Read the main frame and every child frame; merge forms and captcha signals into one dict.
    CONV1 (R3 card 3): a chat provider's frame, and any box inside a chat widget's own container, is never a candidate
    form - filling it would start a live chat or a bot conversation (forms/chat.py); counted in info['chat_skipped']."""
    from . import chat as CH
    info: dict | None = None
    skipped = 0
    for fi, frame in enumerate(page.frames):
        if fi > 0 and CH.is_chat_frame(getattr(frame, "url", "")):
            skipped += 1
            continue
        try:
            part = frame.evaluate(ANALYSE_JS, fi)
        except Exception:
            if fi == 0:      # the page itself can't be read (hung, crashed, browser killed): not "no form"
                raise
            continue
        try:
            in_chat = {str(x) for x in (frame.evaluate(CH.CHAT_FORMS_JS, CH.CHAT_CONTAINER_SRC) or [])}
        except Exception:
            in_chat = set()
        if in_chat:
            before = len(part["forms"])
            part["forms"] = [f for f in part["forms"] if str(f.get("index")) not in in_chat]
            skipped += before - len(part["forms"])
        if info is None:
            info = part
            continue
        info["forms"] += part["forms"]
        for k in ("iframes", "scripts", "cap_nodes", "inline_captcha"):
            info[k] += part[k]
    info = info or {"url": page.url, "title": "", "h1": "", "text": "", "links": [], "iframes": [], "scripts": [],
                    "cap_nodes": [], "inline_captcha": [], "forms": []}
    if skipped:
        info["chat_skipped"] = skipped
    return info


# ---------------------------------------------------------------- cookie / consent banners
# Only ever the most privacy-preserving choice: reject / necessary only. Never accept, never "allow all".
REJECT = re.compile(r"\b(?:reject|decline|deny|refuse|disagree)\b|do\s*n[o']t\s+agree|\bnot\s+agree|"
                    r"(?:only|strictly)\s+(?:necessary|essential)|(?:necessary|essential)(?:\s+cookies)?\s+only|"
                    r"use\s+(?:only\s+)?necessary|without\s+accepting|continue\s+without", re.I)
ACCEPTISH = re.compile(r"^\s*(?:accept|allow|agree|ok|okay|got\s+it|i\s+understand|yes)\b|accept\s+all|allow\s+all", re.I)
CONSENT_JS = r"""
([rejectSrc, acceptSrc]) => {
  const REJ = new RegExp(rejectSrc, 'i'), ACC = new RegExp(acceptSrc, 'i');
  const box = /cookie|consent|gdpr|cmp|onetrust|cookiebot|cybot|didomi|cky|cmplz|osano|iubenda|termly|qc-cmp|sp_message|truste|usercentrics|cookiescript|moove|borlabs|privacy-banner|cn-|cookie-notice/i;
  const vis = el => { if (!el || !el.getClientRects().length) return false; const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05; };
  const inBox = el => { for (let w = el; w && w !== document.body; w = w.parentElement) {
      const id = (w.id || '') + ' ' + (typeof w.className === 'string' ? w.className : '') + ' ' + (w.getAttribute('aria-label') || '');
      if (box.test(id)) return true; } return /consent|cmp|cookie/i.test(location.href); };
  document.querySelectorAll('[data-lbc]').forEach(e => e.removeAttribute('data-lbc'));
  const els = document.querySelectorAll('button, a, [role=button], input[type=button], input[type=submit]');
  for (const el of els) {
    const t = ((el.innerText || el.value || el.getAttribute('aria-label') || '') + '').replace(/\s+/g, ' ').trim();
    if (!t || t.length > 60 || !vis(el) || !inBox(el)) continue;
    if (REJ.test(t) && !ACC.test(t)) { el.setAttribute('data-lbc', '1'); return t; }
  }
  return null;
}
"""


def dismiss_consent(page) -> str | None:
    """If a cookie/consent banner is showing, click its reject / necessary-only button. Returns the button text
    clicked, or None. Banners that only offer 'accept' are left alone (the submit falls back to requestSubmit)."""
    for fr in page.frames:
        try:
            label = fr.evaluate(CONSENT_JS, [REJECT.pattern, ACCEPTISH.pattern])
        except Exception:
            continue
        if label:
            try:
                fr.locator('[data-lbc="1"]').first.click(timeout=3000)
                page.wait_for_timeout(400)
                return label
            except Exception:
                continue
    return None


# ---------------------------------------------------------------- live CAPTCHA / bot-check probe
CAPTCHA_LIVE_JS = r"""
() => {
  const out = [];
  const w = window;
  for (const [k, v] of [['grecaptcha', w.grecaptcha], ['___grecaptcha_cfg', w.___grecaptcha_cfg], ['hcaptcha', w.hcaptcha],
                        ['turnstile', w.turnstile], ['friendlyChallenge', w.friendlyChallenge], ['mtcaptcha', w.mtcaptcha],
                        ['mtcaptchaConfig', w.mtcaptchaConfig], ['ArkoseEnforcement', w.ArkoseEnforcement],
                        ['arkoseLabsClientApi', w.arkoseLabsClientApi], ['initGeetest', w.initGeetest]])
    if (v) out.push('global:' + k);
  const rx = /recaptcha|hcaptcha|turnstile|friendly-?captcha|friendly-?challenge|frc-captcha|mtcaptcha|funcaptcha|arkoselabs|arkose|geetest|captcha-delivery|perimeterx|px-captcha|captcha/i;
  // third-party host: host + path; the firm's own host: only self-hosted CAPTCHA words in the path, after taking the
  // firm's own name out (a firm named 'Turnstile Homes' with /assets/turnstile-homes.js is fine)
  const own = location.hostname.toLowerCase().replace(/^www\./, '');
  const label = own.split('.')[0] || '';
  const toks = [label, ...label.split(/[-_]/)].filter(t => t.length >= 4).sort((a, b) => b.length - a.length);
  const strip = t => toks.reduce((acc, k) => acc.split(k).join(' '), (t || '').toLowerCase());
  const ownRx = /captcha|geetest|friendly-?challenge/i;
  const isCap = src => { if (!src) return false; let u; try { u = new URL(src, location.href); } catch (e) { return false; }
    const h = u.hostname.toLowerCase().replace(/^www\./, '');
    const same = !h || h === own || h.endsWith('.' + own) || own.endsWith('.' + h);
    return same ? ownRx.test(strip(u.pathname + u.search)) : rx.test(h + u.pathname + u.search); };
  for (const s of document.scripts) if (s.src && isCap(s.src)) out.push('script:' + s.src.slice(0, 100));
  for (const f of document.querySelectorAll('iframe')) if (isCap(f.src) || /captcha/i.test(strip(f.title))) out.push('iframe:' + (f.src || f.title).slice(0, 100));
  const sel = '.g-recaptcha, .grecaptcha-badge, .h-captcha, .cf-turnstile, .frc-captcha, .mtcaptcha, [data-sitekey], ' +
              '[class*="captcha" i], [id*="captcha" i], [name*="captcha" i], [name="cf-turnstile-response"], ' +
              '[name="g-recaptcha-response"], [name="h-captcha-response"], [name="frc-captcha-solution"]';
  for (const e of document.querySelectorAll(sel)) { out.push('node:' + (e.tagName + ' ' + (e.name || e.id || '')).slice(0, 60)); break; }
  return out.slice(0, 8);
}
"""


def captcha_live(page) -> list[str]:
    """CAPTCHA / bot-check signals on the page right now, in every frame (they can load late, e.g. on focus)."""
    found: list[str] = []
    for fr in page.frames:
        try:
            found += fr.evaluate(CAPTCHA_LIVE_JS)
        except Exception:
            continue
    return found[:8]


# ---------------------------------------------------------------- did it send? (after the click)
# Known success / error markers of the common form builders. Only VISIBLE elements with text count.
SUCCESS_SELECTORS = {
    "wpforms": ".wpforms-confirmation-container, .wpforms-confirmation-container-full",
    "gravity": ".gform_confirmation_message, [id^='gform_confirmation_message']",
    "elementor": ".elementor-message-success",
    "ninja": ".nf-response-msg",
    "formidable": ".frm_message",
    "squarespace": ".form-submission-text",
    "webflow": ".w-form-done",
    "hubspot": ".submitted-message, .hs-form__thankyou-message, .hbspt-form .submitted-message",
    "wix": "[data-testid='formSuccessMessage'], [data-hook='form-success-message'], [data-hook='success-message']",
    "generic": ".alert-success, .form-success, .success-message, .message-success, .contact-success",
}
ERROR_SELECTORS = {
    "wpforms": ".wpforms-error-container, label.wpforms-error, em.wpforms-error",
    "gravity": ".gform_validation_errors, .validation_error, .gfield_error .validation_message",
    "elementor": ".elementor-message-danger, .elementor-message.elementor-help-inline",
    "ninja": ".nf-error-msg",
    "formidable": ".frm_error_style, .frm_error",
    "webflow": ".w-form-fail",
    "hubspot": ".hs-error-msgs .hs-error-msg, .hs_error_rollup .hs-error-msgs",
    "squarespace": ".form-submission-error, .field-error",
    "generic": ".alert-danger, .form-error, .error-message, .message-error, .contact-error",
}
JUDGE_JS = r"""
([okSel, badSel, formIndex, fieldIdx]) => {
  const vis = el => { if (!el || !el.getClientRects().length) return false; const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05; };
  const txt = el => ((el.innerText || el.textContent || '') + '').replace(/\s+/g, ' ').trim();
  const hits = sels => { const out = [];
    for (const [k, sel] of Object.entries(sels)) {
      let els = []; try { els = Array.from(document.querySelectorAll(sel)); } catch (e) {}
      for (const e of els) if (vis(e) && txt(e)) { out.push(k + ':' + txt(e).slice(0, 80)); break; } }
    return out; };
  const ok = hits(okSel), bad = hits(badSel);
  // Contact Form 7: classes on the form, plus the DOM events it fires (hooked before the click)
  for (const f of document.querySelectorAll('form.wpcf7-form')) {
    if (f.classList.contains('sent')) ok.push('cf7:sent');
    for (const c of ['invalid', 'failed', 'spam', 'aborted', 'unaccepted']) if (f.classList.contains(c)) bad.push('cf7:' + c);
  }
  if (window.__lbCf7 === 'sent') ok.push('cf7:mailsent');
  else if (window.__lbCf7) bad.push('cf7:' + window.__lbCf7);
  const f = formIndex === null ? null : document.querySelector('[data-lbf="' + formIndex + '"]');
  let cleared = null;
  if (f) { const vals = (fieldIdx || []).map(i => f.querySelector('[data-lb="' + i + '"]'))
                                         .filter(Boolean).map(e => (e.value || '').trim());
           cleared = vals.length > 0 && vals.every(v => v === ''); }
  return {ok, bad, form_present: !!(f && vis(f)), cleared};
}
"""
CF7_HOOK_JS = r"""
() => { if (window.__lbCf7Hooked) return; window.__lbCf7Hooked = true; window.__lbCf7 = null;
  const on = (ev, v) => document.addEventListener(ev, () => { window.__lbCf7 = v; }, true);
  on('wpcf7mailsent', 'sent'); on('wpcf7mailfailed', 'mailfailed'); on('wpcf7invalid', 'invalid'); on('wpcf7spam', 'spam'); }
"""


def judge_state(page, form_frame: int, form_index: int, field_idx: list[int]) -> dict:
    """Success / error markers in every frame, and whether our form is still there and still filled in."""
    out = {"ok": [], "bad": [], "form_present": False, "cleared": None}
    for fi, fr in enumerate(page.frames):
        try:
            r = fr.evaluate(JUDGE_JS, [SUCCESS_SELECTORS, ERROR_SELECTORS,
                                       form_index if fi == form_frame else None, field_idx])
        except Exception:
            continue
        out["ok"] += r["ok"]
        out["bad"] += r["bad"]
        if fi == form_frame:
            out["form_present"], out["cleared"] = r["form_present"], r["cleared"]
    return out


# ---------------------------------------------------------------- the site's own hidden check fields (agent 4, 15 Dec)
# Hidden inputs a site fills itself - on the server (nonces, CSRF tokens) or with its own JavaScript once the page has
# run (Akismet's ak_js time stamp, CleanTalk's JS check / bot-detector token, time-trap stamps). Left empty, many
# anti-spam plugins quietly bin the message while still telling the browser "thank you". We never write these
# ourselves: we only wait for the site's own code to fill them, and say so when it didn't.
TOKEN_EXPECT = (r"nonce|csrf|xsrf|authenticity_token|requestverificationtoken|^_?token$|form_?token|^security$|"
                r"^ak_js$|ct_checkjs|ct_bot_detector_event_token|js_?check|js_?enabled|has_?js|^javascript$|"
                r"timestamp|form_?time|time_?start|start_?time|loaded_?at|^time$|^ts$|_ts$")
# empty on purpose (honeypots) or filled by the site's script at the moment of sending (CAPTCHA answers, CF7's hash)
TOKEN_SKIP = r"hp|honeypot|captcha|turnstile|posted_data_hash|response$|^ak_hp"

TOKENS_JS = r"""
([formIndex, expect, skip]) => {
  const f = document.querySelector('[data-lbf="' + formIndex + '"]');
  if (!f) return null;
  const ex = new RegExp(expect, 'i'), sk = new RegExp(skip, 'i'), out = [];
  for (const el of f.querySelectorAll('input[type=hidden]')) {
    const n = (el.getAttribute('name') || el.id || '') + '';
    if (!n || sk.test(n) || !ex.test(n)) continue;
    const v = ((el.value || '') + '').trim();
    // Akismet ships a small placeholder number and its script swaps in the time in milliseconds
    const stale = n === 'ak_js' ? !/^\d{12,}$/.test(v) : !v;
    out.push({name: n.slice(0, 60), empty: stale});
  }
  return out.slice(0, 20);
}
"""


def hidden_tokens(page, form: dict) -> list[dict]:
    """[{name, empty}] for the site's own hidden check fields in our form (see TOKEN_EXPECT). [] if none / unreadable."""
    try:
        return page.frames[form["frame"]].evaluate(TOKENS_JS, [form["index"], TOKEN_EXPECT, TOKEN_SKIP]) or []
    except Exception:
        return []


def hook_cf7(page) -> None:
    for fr in page.frames:
        try:
            fr.evaluate(CF7_HOOK_JS)
        except Exception:
            continue


# ---------------------------------------------------------------- forms behind a button, and multi-step forms
TRIGGER_JS = r"""
(rxSrc) => {
  const RX = new RegExp(rxSrc, 'i');
  const vis = el => { if (!el || !el.getClientRects().length) return false; const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05; };
  document.querySelectorAll('[data-lbt]').forEach(e => e.removeAttribute('data-lbt'));
  const out = [];
  for (const el of document.querySelectorAll('button, a, [role=button], [data-toggle], [data-bs-toggle], [aria-haspopup], [aria-controls]')) {
    if (el.closest('form') || el.closest('[data-lbf]') || !vis(el)) continue;   // never a widget's own Send (IMP6)
    const href = el.tagName === 'A' ? (el.getAttribute('href') || '') : '';
    if (href && !/^\s*(#|javascript:)/i.test(href)) continue;        // real links are followed as pages instead
    const t = ((el.innerText || el.value || el.getAttribute('aria-label') || '') + '').replace(/\s+/g, ' ').trim();
    if (!t || t.length > 40 || !RX.test(t)) continue;
    el.setAttribute('data-lbt', String(out.length)); out.push(t);
    if (out.length >= 3) break;
  }
  return out;
}
"""
TRIGGER = re.compile(r"^(?:contact(?:\s+us)?|enquire(?:\s+now)?|make\s+an\s+enquiry|send\s+(?:us\s+)?(?:a\s+)?message|"
                     r"get\s+in\s+touch|message\s+us|e-?mail\s+us|write\s+to\s+us|ask\s+(?:us\s+)?a\s+question|"
                     r"enquiry\s+form|contact\s+form|request\s+(?:a\s+)?quote|"
                     # Ray 16 Dec 04:30 ('no contact form found'): pop-up forms behind other words
                     r"let'?s\s+(?:talk|connect|chat)|talk\s+to\s+us|speak\s+(?:to|with)\s+us|reach\s+out|say\s+hello|"
                     r"drop\s+us\s+a\s+(?:line|message)|(?:request|book|arrange)\s+a\s+call\s*back|"
                     r"(?:get|send)\s+(?:an?\s+)?enquiry|start\s+(?:a|your)\s+enquiry|contact\s+(?:the\s+)?team)"
                     r"\s*[!.>»›→]*$", re.I)
NEXT_JS = r"""
(formIndex) => {
__NEXT_HELPER__
  const vis = el => { if (!el || !el.getClientRects().length) return false; const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05; };
  const f = document.querySelector('[data-lbf="' + formIndex + '"]');
  if (!f) return null;
  document.querySelectorAll('[data-lbn]').forEach(e => e.removeAttribute('data-lbn'));
  const n = nextButton(f, vis);
  if (!n) return null;
  n.el.setAttribute('data-lbn', '1');
  // more of the form still hidden (boxes or a Send button on a later page): then even 'Continue' is a page button
  const trap = e => /hp|honey|trap|bot|leave|website_url|url_field/i.test((e.name || '') + ' ' + (e.id || '') + ' ' +
                     (typeof e.className === 'string' ? e.className : '')) || !!e.closest('[aria-hidden="true"], ' +
                     '.gform_validation_container, [class*="honeypot" i], .wpforms-field-hp, .nf-field-hp');
  const more = Array.from(f.querySelectorAll('input, select, textarea, button, [role=button]')).some(e =>
    !vis(e) && !trap(e) && !/^(hidden|checkbox|radio|file|reset|image)$/i.test(e.type || '') &&
    !(e.tagName === 'BUTTON' && (e.getAttribute('type') || 'submit').toLowerCase() !== 'submit'));
  return {text: n.text, submit: n.submit, more};
}
""".replace("__NEXT_HELPER__", NEXT_HELPER_JS)
# what the form shows right now: its visible boxes (a new page of a multi-step form shows other boxes)
STEP_SIG_JS = r"""
(formIndex) => {
  const vis = el => { if (!el || !el.getClientRects().length) return false; const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05; };
  const f = document.querySelector('[data-lbf="' + formIndex + '"]');
  if (!f) return null;
  return Array.from(f.querySelectorAll('input, select, textarea'))
    .filter(e => !/^hidden$/i.test(e.type || '') && vis(e))
    .map(e => e.getAttribute('data-lb') || ('new:' + (e.name || e.id || e.type || e.tagName))).join(',');
}
"""


def open_form_triggers(page, try_one) -> object | None:
    """Click 'Contact us' / 'Enquire' buttons that open a form on the same page (modal, pop-up, slide-in), up to
    three, and return whatever try_one() finds after each click (None if nothing)."""
    try:
        labels = page.main_frame.evaluate(TRIGGER_JS, TRIGGER.pattern)
    except Exception:
        return None
    for k in range(len(labels or [])):
        try:
            page.main_frame.locator(f'[data-lbt="{k}"]').first.click(timeout=3000)
        except Exception:
            continue
        page.wait_for_timeout(1200)
        settle(page, 2000)
        found = try_one()
        if found:
            return found
    return None


def find_next(page, form_frame: int, form_index: int) -> dict | None:
    """Mark the form's own 'Next' / 'Continue' button ([data-lbn]). -> {text, submit} or None if there isn't one."""
    try:
        return page.frames[form_frame].evaluate(NEXT_JS, form_index) or None
    except Exception:
        return None


def click_next(page, form_frame: int, form_index: int) -> dict | None:
    """Click the form's own 'Next' / 'Continue' button (multi-step forms). -> {text, submit}, or None if there isn't
    one (or it couldn't be clicked)."""
    nxt = find_next(page, form_frame, form_index)
    if not nxt:
        return None
    loc = page.frames[form_frame].locator('[data-lbn="1"]').first
    try:
        loc.click(timeout=5000)
    except Exception:
        try:
            loc.dispatch_event("click")
        except Exception:
            return None
    page.wait_for_timeout(800)
    settle(page, 2000)
    return nxt


def step_signature(page, form_frame: int, form_index: int) -> str | None:
    """The boxes the form shows now (None: the form is gone, e.g. the next page loaded)."""
    try:
        return page.frames[form_frame].evaluate(STEP_SIG_JS, form_index)
    except Exception:
        return None


# ---------------------------------------------------------------- 'I am...' toggle buttons (Westbridge, 15 Dec)
# Some forms change with a row of buttons ('Looking for a managing agent' / 'A resident reporting an issue' /
# 'Something else'). We are a supplier: pick 'Something else' / 'Other' / 'Supplier' / 'Business', never a
# resident / tenant / landlord / buyer / seller one.
TOGGLE_BAD = (r"\b(?:residents?|tenants?|leaseholders?|landlords?|home\s*owners?|owners?|buyers?|sellers?|vendors?|"
              r"applicants?)\b|report(?:ing)?\s+(?:a|an)\s+(?:repair|issue|problem|fault|defect)|"
              r"looking\s+for\s+(?:a\s+)?(?:managing\s+agent|property|home|flat)")
TOGGLE_GOOD = r"something\s+else|\bother\b|supplier|contractor|\btrades?\b|tradesperson|business|partner|\bgeneral\b"
TOGGLE_JS = r"""
([formIndex, badSrc, goodSrc]) => {
  const BAD = new RegExp(badSrc, 'i'), GOOD = new RegExp(goodSrc, 'i');
  const vis = el => { if (!el || !el.getClientRects().length) return false; const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05; };
  const txt = el => ((el.innerText || el.textContent || el.value || '') + '').replace(/\s+/g, ' ').trim();
  const f = document.querySelector('[data-lbf="' + formIndex + '"]'); if (!f) return null;
  let scope = f;
  for (let k = 0; k < 2 && scope.parentElement && scope.parentElement !== document.body; k++) scope = scope.parentElement;
  document.querySelectorAll('[data-lbtoggle]').forEach(e => e.removeAttribute('data-lbtoggle'));
  const cands = Array.from(scope.querySelectorAll('button, [role=radio], [role=tab], [aria-pressed], a[href^="#"]'))
    .filter(e => vis(e) && !e.closest('nav, header, footer') &&
                 !(e.tagName === 'BUTTON' && (e.getAttribute('type') || 'submit').toLowerCase() === 'submit' && e.form))
    .map(e => ({e, t: txt(e)})).filter(x => x.t && x.t.length <= 50);
  const bad = cands.filter(x => BAD.test(x.t)), good = cands.filter(x => GOOD.test(x.t) && !BAD.test(x.t));
  if (!bad.length || !good.length) return null;
  const on = e => ['aria-pressed', 'aria-selected', 'aria-checked'].some(a => e.getAttribute(a) === 'true') ||
    /(?:^|\s)(?:active|selected|is-active|is-selected|checked|current|on)(?:\s|$)/i.test(typeof e.className === 'string' ? e.className : '');
  const already = good.find(x => on(x.e)); if (already) return {already: already.t};
  let pick = null;
  for (const rx of [/something\s+else|\bother\b/i, /supplier|contractor|trade|business|partner/i, /general/i]) {
    pick = good.find(x => rx.test(x.t)); if (pick) break; }
  pick = pick || good[0];
  pick.e.setAttribute('data-lbtoggle', '1');
  return {pick: pick.t, bad: bad.map(x => x.t).slice(0, 3)};
}
"""


def choose_supplier_toggle(page, form: dict) -> str | None:
    """Click 'Something else' (or 'Other' / 'Supplier'...) in an 'I am...' row of buttons next to the form, when the
    row also offers resident / tenant / landlord options. -> the button's words, or None if nothing was clicked."""
    try:
        fr = page.frames[form["frame"]]
        r = fr.evaluate(TOGGLE_JS, [form["index"], TOGGLE_BAD, TOGGLE_GOOD])
        if not r or not r.get("pick"):
            return None
        fr.locator("[data-lbtoggle]").first.click(timeout=5000)
        page.wait_for_timeout(600)
        return r["pick"]
    except Exception:
        return None

