"""CAPTCHA assist sessions. One session model (Ray's actions in, cropped CAPTCHA frames and a result out), two
drivers: ServerSession below (headless Chromium on the server) and remote.RemoteSession (Ray's home worker).
The Manager at the bottom owns both, so the Mini App, the API and Telegram never care which one runs a form.

Driver (a), ServerSession: one headless page per CAPTCHA form, driven by Ray's taps and typing.

Each session runs in its own thread with its own Chromium (Playwright's sync API is single-threaded), at most
MAX_SESSIONS at a time. A session:
  1. runs send_gate (assist hook), loads the firm's form and fills it exactly like the forms lane (same identity,
     same message, privacy-only tick boxes when Ray allows them, honeypots and hidden fields never touched);
  2. finds the CAPTCHA and screenshots ONLY that area (clip), which is all Ray ever sees;
  3. forwards Ray's taps (fractions of that picture, bounded to it) and typed text (<= 64 printable characters);
  4. on "Done - submit": send_gate again, then the form's own submit button is clicked ONCE and the result is
     judged and written down exactly like the forms lane (sent / sent_unconfirmed / failed, after-screenshot).
The bot never solves, guesses or bypasses the CAPTCHA, and never calls a solving service. Fresh browser context per
session (no cookies or storage kept), top-level navigation off the firm's site is blocked until the submit click,
pop-ups are closed, downloads refused, and every input is logged as an event. Idle 5 minutes -> closed; the form
stays for later.
"""
from __future__ import annotations

import logging
import math
import queue
import re
import secrets
import threading
import time
from collections import deque
from concurrent.futures import Future
from urllib.parse import urlparse

from . import core

log = logging.getLogger("leadbot.assist")

MAX_SESSIONS = 2
IDLE_S = 300                 # Ray's 5-minute timeout (no tap / typing / refresh)
MAX_S = 900                  # hard limit per session, whatever happens
LOAD_BUDGET_S = 75           # load + find the form + gate + write + fill + first picture
SUBMIT_WAIT_S = 20.0
MAX_TEXT = 64
ACTIONS_PER_MIN = 40
VIEWPORT = {"width": 1280, "height": 900}
PAD = 16
MIN_W, MIN_H = 160, 60
TERMINAL = ("done", "failed", "closed")
ALLOWED_KEYS = ("Backspace",)
SKIP_DAYS = 14               # a form that can't be done (no form, 'no sales', unfillable...): not offered for 2 weeks


class AssistError(Exception):
    """A refused action: the message is shown to Ray as it is."""


REGION_JS = r"""
([idx, formIndex, scroll]) => {
  const vis = el => { if (!el || !el.getClientRects().length) return false; const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05; };
  const fieldsIn = e => e.querySelectorAll('input:not([type=hidden]), textarea, select').length;
  const LEAF = /^(IMG|INPUT|IFRAME|CANVAS|SVG|VIDEO|SELECT|BUTTON|TEXTAREA|OBJECT|EMBED)$/i;
  // a CAPTCHA widget is small: its own box. A wide block (a <p> or <div> row) only by what's inside it.
  const tight = e => {
    const r = e.getBoundingClientRect();
    if (LEAF.test(e.tagName) || r.width <= innerWidth * 0.6) return [r];
    const out = [], w = document.createTreeWalker(e, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
    for (let n = w.nextNode(); n; n = w.nextNode()) {
      if (n.nodeType === 3) { if (!n.textContent.trim()) continue; const g = document.createRange(); g.selectNodeContents(n);
        out.push(g.getBoundingClientRect()); }
      else if (LEAF.test(n.tagName) && vis(n)) out.push(n.getBoundingClientRect());
    }
    return out;
  };
  const els = [];
  const sel = '.g-recaptcha, .h-captcha, .cf-turnstile, .frc-captcha, .mtcaptcha, #mtcaptcha, [data-sitekey], ' +
              '[class*="captcha" i], [id*="captcha" i], [name*="captcha" i], img[src*="captcha" i]';
  for (const e of document.querySelectorAll(sel)) {
    if (/^(SCRIPT|STYLE|FORM|BODY|HTML|NOSCRIPT|LINK|META|TEXTAREA)$/.test(e.tagName) || !vis(e)) continue;
    if (e.classList.contains('grecaptcha-badge')) continue;          // invisible v3 badge: nothing to solve
    if (e.querySelector('textarea') || fieldsIn(e) > 2) continue;     // a wrapper round the whole form: too much
    els.push(e);
  }
  for (const f of document.querySelectorAll('iframe')) {
    if (/captcha|challenge|turnstile/i.test((f.src || '') + ' ' + (f.title || '')) && vis(f)) els.push(f);
  }
  for (const i of idx) {
    const el = document.querySelector('[data-lb="' + i + '"]');
    if (!el || !vis(el)) continue;
    els.push(el);
    for (const l of (el.labels || [])) if (vis(l)) els.push(l);
    const w = el.parentElement;                                       // '3 + 4 = [  ]' written next to the box
    if (w && w.tagName !== 'FORM' && !w.querySelector('textarea') && fieldsIn(w) <= 1 && vis(w)) els.push(w);
  }
  let what = 'captcha';
  if (!els.length) {                                                // nothing marked: the form itself (form area)
    const f = formIndex === null ? null : document.querySelector('form[data-lbf="' + formIndex + '"]');
    if (!f || !vis(f)) return null;
    els.push(f); what = 'form';
  }
  if (scroll) els[0].scrollIntoView({block: 'center', inline: 'nearest'});
  const boxes = els.flatMap(e => what === 'form' ? [e.getBoundingClientRect()] : tight(e))
                   .filter(r => r.width >= 2 && r.height >= 2);
  if (!boxes.length) return null;
  let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
  for (const r of boxes) { x0 = Math.min(x0, r.left); y0 = Math.min(y0, r.top); x1 = Math.max(x1, r.right); y1 = Math.max(y1, r.bottom); }
  return {box: [x0, y0, x1, y1], vw: innerWidth, vh: innerHeight, what};
}
"""
# Where a tap would land. Never: the form's submit button, a link, a tick box / radio that isn't the CAPTCHA's own,
# a dropdown. CAPTCHA widgets live in iframes (allowed); simple CAPTCHA inputs and fake 'checkbox' widgets are fine.
GUARD_JS = r"""
([x, y]) => {
  const el = document.elementFromPoint(x, y);
  if (!el) return 'none';
  if (el.tagName === 'IFRAME') return 'iframe';
  if (el.closest('a[href]')) return 'link';
  const b = el.closest('button, input');
  if (b && b.form && (b.type === 'submit' || b.type === 'image')) return 'submit';
  if (el.closest('select')) return 'select';
  const lab = el.closest('label');
  const box = el.tagName === 'INPUT' ? el : (lab ? lab.control : null);
  if (box && (box.type === 'checkbox' || box.type === 'radio')) {
    const key = [box.name, box.id, typeof box.className === 'string' ? box.className : '',
                 ...Array.from(box.labels || []).map(l => l.innerText || '')].join(' ');
    if (!/captcha|robot|human/i.test(key)) return 'tickbox';
  }
  return 'ok';
}
"""
# Text boxes that belong to the CAPTCHA itself (maths question, 'type the characters'): marked data-lbcap.
TEXT_TARGETS_JS = r"""
(idx) => {
  const vis = el => { if (!el || !el.getClientRects().length) return false; const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05; };
  const ok = e => e && e.tagName === 'INPUT' && /^(text|number|tel|search|)$/.test(e.type) && vis(e) && !e.readOnly && !e.disabled;
  const out = [];
  for (const i of idx) { const e = document.querySelector('[data-lb="' + i + '"]'); if (ok(e) && !out.includes(e)) out.push(e); }
  for (const e of document.querySelectorAll('input[name*="captcha" i], input[id*="captcha" i], input[class*="captcha" i]'))
    if (ok(e) && !out.includes(e)) out.push(e);
  document.querySelectorAll('[data-lbcap]').forEach(e => e.removeAttribute('data-lbcap'));
  out.forEach((e, k) => e.setAttribute('data-lbcap', String(k)));
  const a = document.activeElement;
  return {n: out.length, focused: out.indexOf(a), iframe: !!(a && a.tagName === 'IFRAME' &&
          /captcha|challenge|turnstile/i.test((a.src || '') + ' ' + (a.title || '')))};
}
"""


def _host(url: str) -> str:
    h = (urlparse(url or "").hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def same_site(url: str, allowed: set[str]) -> bool:
    if (urlparse(url or "").scheme or "") in ("about", "data", "blob"):
        return True
    h = _host(url)
    return bool(h) and any(h == a or h.endswith("." + a) or a.endswith("." + h) for a in allowed if a)


def clean_text(text) -> str:
    """Ray's typed answer: 1-64 printable characters, one line. Anything else is refused (not trimmed)."""
    if not isinstance(text, str):
        raise AssistError("Type the characters you see.")
    t = text.strip()
    if not t or len(t) > MAX_TEXT or any(not ch.isprintable() for ch in t):
        raise AssistError(f"Type 1 to {MAX_TEXT} characters on one line.")
    return t


def tap_point(clip: tuple[float, float, float, float], x, y) -> tuple[float, float]:
    """A tap on the picture, as fractions of its width / height (0..1), into page coordinates inside the clip.
    Outside the picture (or not a number) -> refused: a tap can never reach the rest of the page."""
    try:
        fx, fy = float(x), float(y)
    except (TypeError, ValueError):
        raise AssistError("That tap was outside the picture.") from None
    if not (math.isfinite(fx) and math.isfinite(fy) and 0.0 <= fx <= 1.0 and 0.0 <= fy <= 1.0):
        raise AssistError("That tap was outside the picture.")
    cx, cy, cw, ch = clip
    return cx + min(fx * cw, cw - 1), cy + min(fy * ch, ch - 1)


class BaseSession:
    """What both drivers share: the screens Ray sees (state, picture, message), the rules on his actions, and how a
    session ends. Drivers: ServerSession (headless Chromium here) and remote.RemoteSession (Ray's home worker)."""
    where = "server"

    def __init__(self, mgr: "Manager", firm_id: int, via: str):
        self.mgr, self.ctx, self.firm_id, self.via = mgr, mgr.ctx, int(firm_id), via
        self.sid = secrets.token_urlsafe(18)
        self.state, self.msg, self.seq = "starting", "Opening the form and filling it in…", 0
        self.png, self.clip, self.what = b"", None, "captcha"
        self.firm = None
        self.name, self.domain, self.kind, self.captcha, self.text_field = "", "", None, "", False
        self.result: dict | None = None
        self.mid: int | None = None
        self.opened = False          # the CAPTCHA reached Ray's screen (for the pass-rate numbers)
        self.outcome = ""
        self._acts: deque = deque()
        self.created = self.last = time.monotonic()

    def public(self) -> dict:
        return {"sid": self.sid, "state": self.state, "msg": self.msg, "seq": self.seq, "firm": self.name,
                "domain": self.domain, "captcha": self.captcha, "text_field": self.text_field, "what": self.what,
                "where": self.where, "solved": getattr(self, "solved", None),
                "w": int(self.clip[2]) if self.clip else 0, "h": int(self.clip[3]) if self.clip else 0,
                "result": self.result, "idle_left": max(0, int(self.mgr.idle_s - (time.monotonic() - self.last)))}

    def rate_ok(self) -> bool:
        now = time.monotonic()
        while self._acts and now - self._acts[0] > 60:
            self._acts.popleft()
        if len(self._acts) >= ACTIONS_PER_MIN:
            return False
        self._acts.append(now)
        return True

    def _end(self, state: str, msg: str, reason: str, *, tried_days: int | None = None, outcome: str = "") -> None:
        if self.state in TERMINAL:
            return
        self.state, self.msg = state, msg
        self.outcome = outcome or (reason if reason in ("timeout", "time limit") else
                                   "abandoned" if reason == "closed by Ray" else "skipped")
        if state != "done":
            core.close_message(self.ctx, self.mid, reason)
        try:
            core.release(self.ctx, self.firm_id, self.sid)
        except Exception:
            pass
        if tried_days is not None:
            core.mark_tried(self.ctx, self.firm_id, tried_days)
        try:
            self.ctx.db.log_event("assist_closed", self.firm_id, "assist",
                                  {"sid": self.sid[:6], "state": state, "reason": reason[:200], "via": self.via,
                                   "where": self.where, "captcha": self.captcha or "other", "opened": self.opened,
                                   "outcome": self.outcome, "blocked_navigations": getattr(self, "blocked_nav", 0)})
        except Exception:
            pass

    def _skip(self, reason: str, days: int = SKIP_DAYS) -> None:
        self._end("failed", f"Skipped: {reason}.", reason, tried_days=days)

    def _finish(self, status: str, detail: str, sent_like: bool) -> None:
        from leadbot.forms.submit import UNCONFIRMED
        self.result = {"status": status, "detail": detail}
        text = {"sent": "✅ Sent: the site confirmed it.",
                UNCONFIRMED: "✅ Probably sent: the form cleared but the site showed no thank-you."}.get(
            status, f"❌ Not sent: {detail}. It can be tried again another day.")
        self._end("done" if sent_like else "failed", text, status, outcome=status)

    def _log(self, op: str, **data) -> None:
        self.ctx.db.log_event("assist_input", self.firm_id, "assist",
                              {"sid": self.sid[:6], "op": op, "where": self.where, **data})


class ServerSession(BaseSession):
    """Driver (a): the form in a headless Chromium on the server."""
    where = "server"

    def __init__(self, mgr: "Manager", firm_id: int, via: str):
        super().__init__(mgr, firm_id, via)
        self.page = None
        self.form: dict | None = None
        self.plan: list[dict] = []
        self.cap_idx: list[int] = []
        self.allowed: set[str] = set()
        self.nav_open = False        # top-level navigation off the firm's site: only during the submit click
        self.blocked_nav = 0
        self.filled_shot = None
        self.refused = False
        self._bsess = None
        self._popups: list = []
        self._q: queue.Queue = queue.Queue()
        self.thread = threading.Thread(target=self._run, name=f"assist-{self.sid[:6]}", daemon=True)

    def begin(self) -> None:
        self.thread.start()

    # ---------------------------------------------------------------- called from other threads
    def call(self, op: str, arg: dict | None = None, timeout: float = 60.0) -> dict:
        if self.state in TERMINAL:
            if op == "state":
                return self.public()
            raise AssistError("This one is closed. Pick the next form.")
        fut: Future = Future()
        self._q.put((op, arg or {}, fut))
        return fut.result(timeout=timeout)

    # ---------------------------------------------------------------- the session's own thread
    def _run(self) -> None:
        try:
            self._start()
        except Exception as e:
            log.warning("assist session for firm %s failed to start: %s", self.firm_id, type(e).__name__, exc_info=True)
            self._end("failed", "The form didn't load properly. Skipped for today.", f"start error: {type(e).__name__}",
                      tried_days=0)                          # QA B5: never offered again the same day
        try:
            while self.state not in TERMINAL:
                try:
                    op, arg, fut = self._q.get(timeout=0.25)
                except queue.Empty:
                    now = time.monotonic()
                    if now - self.last > self.mgr.idle_s:
                        self._end("closed", "Closed after 5 minutes with no taps. The form stays for later.", "timeout")
                    elif now - self.created > self.mgr.max_s:
                        self._end("closed", "Closed (time limit). The form stays for later.", "time limit")
                    continue
                if op != "state":
                    self.last = time.monotonic()
                try:
                    fut.set_result(self._do(op, arg))
                except Exception as e:                      # refused or failed action: answer it, keep the session
                    if not isinstance(e, AssistError):
                        log.warning("assist action %s failed: %s", op, type(e).__name__, exc_info=True)
                    fut.set_exception(e if isinstance(e, AssistError)
                                      else AssistError(f"That didn't work ({type(e).__name__}). Tap 🔄 and try again."))
        finally:
            self._cleanup()
            while True:                                     # anyone still waiting gets the final state
                try:
                    _, _, fut = self._q.get_nowait()
                except queue.Empty:
                    break
                if not fut.done():
                    fut.set_result(self.public())

    def _cleanup(self) -> None:
        if self.page is not None:
            try:
                self.page.context.close()               # nothing kept: cookies and storage go with the context
            except Exception:
                pass
            self.page = None
        if self._bsess is not None:
            try:
                self._bsess.close()
            except Exception:
                pass
            self._bsess = None
        self.mgr._finished(self)

    # ---------------------------------------------------------------- browser guards
    def _route(self, route, request) -> None:
        try:
            main = request.is_navigation_request() and request.frame.parent_frame is None
            if main and not self.nav_open and not same_site(request.url, self.allowed):
                self.blocked_nav += 1
                route.fulfill(status=204, body="")    # 204: the browser stays on the form (an abort shows an error page)
                return
        except Exception:
            pass
        try:
            route.continue_()
        except Exception:
            pass

    def _popup(self, page) -> None:
        if page is not self.page:
            self._popups.append(page)

    def _close_popups(self) -> None:
        while self._popups:
            p = self._popups.pop()
            try:
                p.close()
            except Exception:
                pass

    # ---------------------------------------------------------------- start: gate, load, fill, first picture
    def _start(self) -> None:
        from leadbot.checker.gate import next_form_kind
        from leadbot.forms import browser as B
        from leadbot.forms import submit as S
        from leadbot.forms.inspect import QUIZ, inspect_page, store_notes

        ctx, fid = self.ctx, self.firm_id
        firm = ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))
        if firm is None:
            return self._end("failed", "That firm isn't in the list any more.", "unknown firm")
        self.firm, self.name, self.domain = firm, firm["name"], firm["domain"] or ""
        kind = next_form_kind(ctx, firm)
        if kind is None:
            return self._skip("they replied before, or it isn't a form lead")
        ok, why = core.gate(ctx, fid, kind)
        if not ok:
            return self._skip(f"send_gate says no ({why})", days=1)
        self.kind = kind
        ctx.db.kv_set(f"{S._attempt_key(ctx)}{fid}", ctx.now().date().isoformat())   # the forms lane leaves it today
        self.allowed = {_host(firm["form_url"] or ""), _host(firm["website"] or ""),
                        (firm["domain"] or "").lower().removeprefix("www.")} - {""}
        self._bsess = B.Session(recycle_every=10**6)
        browser = self._bsess.get()
        t0 = time.monotonic()
        with B.Watchdog(self._bsess, LOAD_BUDGET_S + 15) as wd:
            context = browser.new_context(viewport=VIEWPORT, locale="en-GB", accept_downloads=False,
                                          service_workers="block")
            context.route("**/*", self._route)
            page = context.new_page()
            page.set_default_timeout(15_000)
            self.page = page
            context.on("page", self._popup)             # new tabs / windows: closed before the next picture
            notes, form, plan = inspect_page(ctx, firm, page, t0 + LOAD_BUDGET_S - 15)
            if wd.fired:
                raise TimeoutError("site hung")
            if notes.get("transient"):
                return self._end("failed", f"The site isn't loading right now ({notes.get('reason', '')}). "
                                           "It stays for later.", "site not loading", tried_days=0)
            if notes.get("has_form"):
                store_notes(ctx, fid, notes)
            if form is None or not notes.get("has_form"):
                return self._skip(notes.get("reason") or "no contact form found")
            if not same_site(page.url, self.allowed):
                return self._skip("the form is on another website")
            if not notes.get("captcha"):
                if firm["channel"] == "assist":
                    ctx.db.execute("UPDATE firms SET channel='form', updated_at=datetime('now') WHERE id=?", (fid,))
                return self._end("closed", "This form has no CAPTCHA any more: the normal forms lane will send it.",
                                 "no CAPTCHA now", tried_days=0)
            skip = S._skip_reason(notes)
            if skip:
                return self._skip(skip)
            if notes.get("multi_step"):
                return self._skip("multi-step form")
            allow = ctx.settings.allow_privacy_tickbox
            if notes.get("tickbox") and allow is not True:
                return self._end("failed", "Skipped: it needs a privacy tick box and ticking is off.",
                                 "privacy tick not allowed", tried_days=0)
            if not any(st.get("role") == "message" for st in plan):
                return self._skip("no message box to fill")
            self.captcha = core.captcha_kind(notes)

            url = notes["form_url"]
            mid, body = core.draft(ctx, firm, kind, url)
            if mid is None:
                return self._skip(body, days=1)
            self.mid = mid
            values = identity_values(ctx, body)
            if values is None:
                return self._skip("identity would use a forbidden address or number")
            fitted, why2 = S._fit_fields(values, plan)
            if fitted is None:
                ctx.db.execute("UPDATE messages SET status='blocked', blocked_reason=? WHERE id=?", (why2, mid))
                return self._skip(why2)
            consent = B.dismiss_consent(page)                          # reject / necessary only, never accept
            if consent:
                ctx.db.log_event("form_cookie_banner", fid, "assist", {"clicked": consent[:60]})
            S._fill(page, plan, fitted, tick=allow is True)
            if fitted["message"] != body:
                ctx.db.execute("UPDATE messages SET body=? WHERE id=?", (fitted["message"], mid))
            self.form, self.plan = form, plan
            # the CAPTCHA's own question boxes (maths, 'type the letters'): never filled by the bot
            self.cap_idx = [f["i"] for f in form["fields"] if f.get("vis") and QUIZ.search(
                " ".join((f.get("label") or "", f.get("name") or "", f.get("id") or "", f.get("ph") or "")).lower())]
            self.filled_shot = S._shot(ctx, page, firm, "assist-filled")
            ctx.db.execute("UPDATE messages SET screenshot_path=? WHERE id=?", (self.filled_shot, mid))
            if wd.fired:
                raise TimeoutError("site hung")
        try:
            self._snap(scroll=True)
        except AssistError:          # live 15 Dec: some CAPTCHAs only appear when sending - skip fast, say why
            return self._skip("the CAPTCHA doesn't show on the page until you send, so there's no picture: "
                              "do this one in Edge", days=1)
        self.state, self.msg = "ready", "Solve the CAPTCHA in the picture, then tap ✅ Done — submit."
        self.opened = True
        ctx.db.log_event("assist_open", fid, "assist", {"sid": self.sid[:6], "message_id": mid, "via": self.via,
                                                         "captcha": self.captcha, "kind": kind,
                                                         "secs": round(time.monotonic() - t0, 1)})

    # ---------------------------------------------------------------- the picture
    def _frame(self):
        return self.page.frames[self.form["frame"]] if self.form else self.page.main_frame

    def _offset(self) -> tuple[float, float]:
        fr = self._frame()
        if fr is self.page.main_frame:
            return 0.0, 0.0
        el = fr.frame_element()
        el.scroll_into_view_if_needed(timeout=3000)
        bb = el.bounding_box() or {"x": 0, "y": 0}
        return float(bb["x"]), float(bb["y"])

    def _snap(self, scroll: bool = False) -> None:
        self._close_popups()
        page = self.page
        if page is None or not same_site(page.url, self.allowed):
            raise AssistError("The page left the firm's website. Close this one.")
        fr = self._frame()
        r = fr.evaluate(REGION_JS, [self.cap_idx, self.form["index"] if self.form else None, scroll])
        if not r:
            raise AssistError("I can't see the CAPTCHA on the page. Close this one.")
        ox, oy = self._offset()
        x0, y0, x1, y1 = r["box"]
        vw, vh = VIEWPORT["width"], VIEWPORT["height"]
        x0, y0, x1, y1 = x0 + ox - PAD, y0 + oy - PAD, x1 + ox + PAD, y1 + oy + PAD
        if x1 - x0 < MIN_W:
            c = (x0 + x1) / 2
            x0, x1 = c - MIN_W / 2, c + MIN_W / 2
        if y1 - y0 < MIN_H:
            c = (y0 + y1) / 2
            y0, y1 = c - MIN_H / 2, c + MIN_H / 2
        x0, y0, x1, y1 = max(0.0, x0), max(0.0, y0), min(float(vw), x1), min(float(vh), y1)
        if x1 - x0 < 8 or y1 - y0 < 8:
            if not scroll:
                return self._snap(scroll=True)
            raise AssistError("The CAPTCHA is off the screen. Tap 🔄.")
        clip = (round(x0), round(y0), round(x1 - x0), round(y1 - y0))
        self.png = page.screenshot(clip={"x": clip[0], "y": clip[1], "width": clip[2], "height": clip[3]},
                                   type="png", timeout=10_000)
        self.clip, self.what = clip, r["what"]
        self.refused = self._google_refused()
        try:
            t = fr.evaluate(TEXT_TARGETS_JS, self.cap_idx)
            self.text_field = bool(t and t["n"])
        except Exception:
            self.text_field = False
        self.seq += 1

    def _google_refused(self) -> bool:
        """reCAPTCHA / hCaptcha telling the server's browser 'automated queries' / 'try again later' (QA B5)."""
        for fr in self.page.frames:
            if not re.search(r"recaptcha|hcaptcha", fr.url or "", re.I):
                continue
            try:
                txt = fr.evaluate("() => document.body ? document.body.innerText.slice(0, 2000) : ''")
            except Exception:
                continue
            if re.search(r"automated queries|try again later|unusual traffic", txt or "", re.I):
                return True
        return False

    def _refused_end(self) -> dict:
        self._skip("the CAPTCHA service won't show its puzzle to the server's browser: do this one in Edge", days=0)
        return self.public()

    # ---------------------------------------------------------------- Ray's actions
    def _do(self, op: str, arg: dict) -> dict:
        if op == "state":
            return self.public()
        if op == "close":
            self._end("closed", "Closed. The form stays for later.", "closed by Ray")
            return self.public()
        if self.state != "ready":
            raise AssistError("Wait a moment: the form isn't ready." if self.state == "starting"
                              else "Already submitted." if self.state == "submitting" else "This one is closed.")
        if op == "refresh":
            self._log("refresh")
            self._snap()
            return self._refused_end() if self.refused else self.public()
        if op == "tap":
            return self._tap(arg)
        if op == "type":
            return self._type(arg)
        if op == "key":
            return self._key(arg)
        if op == "submit":
            return self._submit()
        raise AssistError("Unknown action.")

    def _tap(self, arg: dict) -> dict:
        if int(arg.get("seq") or -1) != self.seq or self.clip is None:
            self._snap()
            raise AssistError("The picture changed: here's the new one. Tap again.")
        px, py = tap_point(self.clip, arg.get("x"), arg.get("y"))
        where = self._guard(px, py)
        self._log("tap", x=round(float(arg["x"]), 3), y=round(float(arg["y"]), 3), on=where)
        if where not in ("ok", "iframe"):
            raise AssistError({"submit": "That's the form's own send button: use ✅ Done — submit instead.",
                               "link": "That's a link: only the CAPTCHA can be tapped.",
                               "tickbox": "That's not the CAPTCHA's tick box: I never tick other boxes.",
                               "select": "Only the CAPTCHA can be tapped."}.get(where, "Nothing to tap there."))
        self.page.mouse.click(px, py)
        self.page.wait_for_timeout(700)
        try:                                             # picture puzzles load their images after the tap
            self.page.wait_for_load_state("networkidle", timeout=2500)
        except Exception:
            pass
        self._snap()
        return self._refused_end() if self.refused else self.public()

    def _guard(self, px: float, py: float) -> str:
        where = self.page.main_frame.evaluate(GUARD_JS, [px, py])
        fr = self._frame()
        if where == "iframe" and fr is not self.page.main_frame:
            bb = fr.frame_element().bounding_box()
            if bb and bb["x"] <= px <= bb["x"] + bb["width"] and bb["y"] <= py <= bb["y"] + bb["height"]:
                where = fr.evaluate(GUARD_JS, [px - bb["x"], py - bb["y"]])
        return where

    def _type(self, arg: dict) -> dict:
        text = clean_text(arg.get("text"))
        fr = self._frame()
        t = fr.evaluate(TEXT_TARGETS_JS, self.cap_idx)
        self._log("type", chars=len(text))
        if t and t["n"]:
            k = t["focused"] if t["focused"] >= 0 else 0
            fr.locator(f'[data-lbcap="{k}"]').fill(text)               # only ever the CAPTCHA's own box
        elif t and t["iframe"]:
            self.page.keyboard.type(text, delay=40)                     # a CAPTCHA widget Ray tapped into
        else:
            raise AssistError("Tap the CAPTCHA's answer box first.")
        self.page.wait_for_timeout(300)
        self._snap()
        return self.public()

    def _key(self, arg: dict) -> dict:
        key = arg.get("key")
        if key not in ALLOWED_KEYS:
            raise AssistError("Only ⌫ is allowed.")
        t = self._frame().evaluate(TEXT_TARGETS_JS, self.cap_idx)
        if not t or not (t["focused"] >= 0 or t["iframe"]):
            raise AssistError("Tap the CAPTCHA's answer box first.")
        self._log("key", key=key)
        self.page.keyboard.press(key)
        self._snap()
        return self.public()

    # ---------------------------------------------------------------- the one submit
    def _submit(self) -> dict:
        from leadbot.forms import submit as S
        ctx, fid, mid, firm = self.ctx, self.firm_id, self.mid, self.firm
        self.state, self.msg = "submitting", "Sending…"
        self._log("submit")
        why = S._not_now(ctx)
        if why:
            self.state, self.msg = "ready", f"Not now: {why}."
            raise AssistError(f"Not now: {why}. Nothing was sent.")
        ok, reason = core.gate(ctx, fid, self.kind)          # last look, right before the click
        if not ok:
            self._end("failed", f"Not sent: {reason}.", f"send_gate: {reason}", tried_days=1, outcome="gate")
            return self.public()
        url = self.form and (ctx.db.scalar("SELECT mailbox FROM messages WHERE id=?", (mid,)) or "")
        if ctx.dry_run:
            ctx.db.execute("UPDATE messages SET status='dry_run' WHERE id=?", (mid,))
            ctx.db.log_event("form_dry_run", fid, "assist", {"message_id": mid, "url": url, "kind": self.kind,
                                                            "variant": core.VARIANT})
            core.mark_tried(ctx, fid)
            self.result = {"status": "dry_run", "detail": "dry run: filled, not submitted"}
            self._end("done", "Dry run: everything was filled in, but nothing was submitted.", "dry run",
                      outcome="dry_run")
            return self.public()
        fields = [st["i"] for st in self.plan if st["act"] == "fill" and st["frame"] == self.form["frame"]]
        state = {"clicked": False}
        core.mark_sending(ctx, mid)                          # BEFORE the click (no double sends)
        try:
            self.nav_open = True                            # the form's own submit may go anywhere it likes
            status, detail, submitted = S._submit(self.page, self.form, wait_s=SUBMIT_WAIT_S, state=state,
                                                  fields=fields)
        except Exception as e:
            self.nav_open = False
            if not state["clicked"]:
                core.unmark_sending(ctx, mid)
                self.state = "ready"
                raise AssistError(f"Couldn't press the send button ({type(e).__name__}). Nothing was sent.") from None
            status, detail, submitted = S.UNCONFIRMED, f"result unknown ({type(e).__name__})", True
        if not submitted:                                   # the browser's own checks stopped it: nothing clicked
            self.nav_open = False
            core.unmark_sending(ctx, mid)
            self.state = "ready"
            self._snap()
            self.msg = "The form says something is missing (often the CAPTCHA answer). Check it and tap Done again."
            return self.public()
        after = None
        try:
            if self.page is not None and not self.page.is_closed():
                after = S._shot(ctx, self.page, firm, "assist-after")
        except Exception:
            pass
        sent_like = core.record_send(ctx, firm, mid, status, detail, kind=self.kind, where=self.where, url=url or "",
                                     after=after, filled=self.filled_shot)
        self._finish(status, detail, sent_like)
        return self.public()


def identity_values(ctx, body: str) -> dict | None:
    """The forms lane's identity (limits.yaml identity) - same values, same never_use check."""
    import re
    from leadbot.forms.submit import SUBJECT
    ident = ctx.limits.get("identity", default={}) or {}
    values = {"name": ident["form_name"], "first_name": ident["form_name"], "last_name": ident.get("form_last_name", ""),
              "company": ident["form_company"], "email": ident["form_email"], "phone": ident["form_phone"],
              "phone_digits": re.sub(r"\D", "", ident["form_phone"]), "subject": SUBJECT, "message": body,
              "website": "https://constfix.co.uk", "job_title": "Manager"}
    never = [n.lower().replace(" ", "") for n in ident.get("never_use", ())]
    if any(n in v.lower().replace(" ", "") for v in values.values() for n in never):
        return None
    return values


class Manager:
    """All assist sessions of this process (the leadbot container), whichever browser drives them: ServerSession
    (headless Chromium here) or remote.RemoteSession (Ray's home worker). Owner checks happen before this
    (Telegram callbacks are owner-only; the HTTP API checks Telegram's signed initData or a device key)."""

    def __init__(self, ctx, *, idle_s: float = IDLE_S, max_s: float = MAX_S, max_sessions: int = MAX_SESSIONS):
        self.ctx, self.idle_s, self.max_s, self.max_sessions = ctx, idle_s, max_s, max_sessions
        self.sessions: dict[str, BaseSession] = {}
        self.lock = threading.RLock()
        self.changed = threading.Condition(self.lock)        # home worker long-poll wakes on new jobs / actions
        self.workers: dict[str, dict] = {}                   # device id -> {"seen": monotonic, "name": ...}

    # ---------------------------------------------------------------- sessions
    def running(self) -> list[BaseSession]:
        return [s for s in self.sessions.values() if s.state not in TERMINAL]

    def _finished(self, s: BaseSession) -> None:
        with self.lock:                                  # keep finished ones briefly so Ray sees the result
            done = [k for k, v in self.sessions.items() if v.state in TERMINAL and v is not s]
            for k in done[:-10]:
                self.sessions.pop(k, None)
            self.changed.notify_all()

    def worker_online(self, within_s: float = 45.0) -> str | None:
        """The device id of a home worker that polled in the last `within_s` seconds, else None."""
        now = time.monotonic()
        live = [(w["seen"], k) for k, w in self.workers.items() if now - w["seen"] <= within_s]
        return max(live)[1] if live else None

    def resolve_where(self, where: str | None) -> str:
        """Where a picture-flow form opens. 'extension' (Ray's Edge, the default) has no picture flow here: if Ray
        opens one on his phone anyway, it runs like 'auto'."""
        where = where if where in ("auto", "server", "pc") else core.get_where(self.ctx)
        if where in ("auto", "extension"):
            return "pc" if self.worker_online() else "server"
        return where

    def open(self, firm_id: int, via: str = "webapp", where: str | None = None) -> BaseSession:
        from leadbot.forms.submit import _not_now
        ctx = self.ctx
        if not core.is_on(ctx):
            raise AssistError("CAPTCHA help is off. Turn it on with /assist on.")
        if not core.gate_hooked():
            raise AssistError("CAPTCHA help isn't switched on in the send gate yet.")
        why = _not_now(ctx)
        if why:
            raise AssistError(f"Not now: {why}.")
        where = self.resolve_where(where)
        if where == "pc" and not self.worker_online():
            raise AssistError("Your PC isn't connected right now: start the home worker, or choose Server.")
        with self.lock:
            live = self.running()
            if any(s.firm_id == int(firm_id) for s in live):
                raise AssistError("That form is already open.")
            if sum(1 for s in live if s.where == where) >= self.max_sessions:
                raise AssistError(f"{self.max_sessions} forms are open already: finish or close one first.")
            if core.room_today(ctx, running=len(live)) <= 0:
                raise AssistError("Today's CAPTCHA limit is reached.")
            if core.candidate(ctx, int(firm_id), running=len(live)) is None:
                raise AssistError("That form isn't in today's list any more.")
            if where == "pc":
                from .remote import RemoteSession
                s = RemoteSession(self, firm_id, via)
            else:
                s = ServerSession(self, firm_id, via)
            if not core.claim(ctx, int(firm_id), f"{where}:{s.sid}", s.sid, seconds=int(self.max_s) + 60):
                raise AssistError("That form is being done in Edge right now.")
            self.sessions[s.sid] = s
        s.begin()
        return s

    def get(self, sid) -> BaseSession:
        s = self.sessions.get(str(sid or ""))
        if s is None:
            raise AssistError("That form isn't open any more.")
        return s

    def action(self, sid, op: str, arg: dict | None = None, timeout: float = 60.0) -> dict:
        s = self.get(sid)
        if op not in ("state",) and not s.rate_ok():
            raise AssistError("Too many taps: wait a few seconds.")
        if op == "type":
            clean_text((arg or {}).get("text"))
        return s.call(op, arg, timeout=timeout)

    def wait(self, sid, timeout: float = 100.0) -> dict:
        s = self.get(sid)
        end = time.monotonic() + timeout
        while s.state in ("starting", "loading") and time.monotonic() < end:
            time.sleep(0.25)
        return s.public()

    def close_all(self) -> None:
        for s in list(self.sessions.values()):
            if s.state not in TERMINAL:
                try:
                    s.call("close", timeout=10)
                except Exception:
                    pass

    # ---------------------------------------------------------------- home worker (see remote.py)
    def start_sweeper(self) -> None:
        from . import remote
        remote.start_sweeper(self)

    def worker_poll(self, device: str, info: dict | None, wait: float) -> dict:
        from . import remote
        return remote.poll(self, device, info or {}, wait)

    def worker_frame(self, device: str, body: dict) -> dict:
        from . import remote
        return remote.frame(self, device, body)

    def worker_result(self, device: str, body: dict) -> dict:
        from . import remote
        return remote.result(self, device, body)


_MANAGER: Manager | None = None
_MLOCK = threading.Lock()


def manager(ctx) -> Manager:
    global _MANAGER
    with _MLOCK:
        if _MANAGER is None or _MANAGER.ctx is not ctx:
            _MANAGER = Manager(ctx)
        return _MANAGER


AssistSession = ServerSession          # older name
