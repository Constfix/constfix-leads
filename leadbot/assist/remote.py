"""Driver (b): the form opens in Ray's own browser on his PC, through the "home worker" (agent 15).

The worker connects OUT to the server (HTTPS long-poll through the dashboard, per-device key): it takes a job,
fills the form exactly as described in the job (the forms lane's identity, message and rules), sends cropped
pictures of the CAPTCHA, carries out Ray's taps and typing, and presses the form's own send button only when the
server passes on Ray's "Done". Ray uses the SAME Mini App screens as for the server browser.

The server stays in charge of everything that matters: send_gate runs before the job is offered and again before
"Done" is passed on; the message is written down as 'sending' before the click; the result is recorded exactly like
a forms-lane send. Protocol: docs/CAPTCHA_ASSIST.md, "Home worker protocol".
"""
from __future__ import annotations

import logging
import threading
import time

from . import core
from .session import TERMINAL, AssistError, BaseSession, clean_text, identity_values, tap_point

log = logging.getLogger("leadbot.assist")

PICKUP_S = 90          # the worker must take a job within this, or Ray is told to use the server
LOAD_S = 120           # ...and send its first picture within this
FRAME_WAIT_S = 12      # Ray's tap waits up to this for the new picture (the screen keeps polling after)
DONE_DELIVER_S = 45    # "Done" must reach the worker within this; if not, nothing was clicked
RESULT_S = 150         # after the worker took "Done": no answer -> probably sent (like a forms-lane crash after the click)
MAX_WAIT_S = 20        # long-poll
SUBMIT_WAIT_S = 25     # Ray's Done waits this long for the PC's answer (the screen keeps polling after)
RESULTS = ("sent", "unconfirmed", "failed", "skipped", "closed", "no_captcha", "not_solved")   # not_solved: not final


class BadRequest(AssistError):
    """A malformed worker request (HTTP 400)."""
RULES = [
    "Open form_url in a fresh window; stay on allowed_hosts until Done (never follow links off the site).",
    "Fill only the fields described: identity values exactly as given, the message (use message_fits[N] when a box "
    "holds at most N characters), subject, an enquiry-type choice of General / Other / Enquiry.",
    "Never fill hidden fields or honeypots, never tick marketing / newsletter boxes, tick a required privacy box only "
    "when privacy_tick_allowed is true, never type passwords, bank details, VAT or UTR numbers.",
    "Never solve, guess or bypass the CAPTCHA and never call a solving service: only Ray's taps and typing touch it.",
    "Send only cropped pictures of the CAPTCHA area (frames), plus one after-picture of the form page with the result.",
    "Taps are fractions (0-1) of the last frame you sent (action.frame); ignore actions for an older frame and send a "
    "new one. Never pass a tap to the form's send button, a link, a non-CAPTCHA tick box or a dropdown.",
    "Press the form's own send button exactly once, and only after a 'done' action; then report the result.",
    "If the form has no CAPTCHA any more, report no_captcha without sending (the bot's forms lane will send it).",
]


class RemoteSession(BaseSession):
    where = "pc"

    def __init__(self, mgr, firm_id: int, via: str):
        super().__init__(mgr, firm_id, via)
        self.msg = "Waiting for your PC to open the form…"
        self.device: str | None = None
        self.job: dict | None = None
        self.actions: list[dict] = []
        self.n = 0                       # last action number queued
        self.delivered = 0               # last action number handed to the worker
        self.acked = 0                   # last action number the worker says it carried out
        self.done_n: int | None = None
        self.done_at: float | None = None
        self.done_taken_at: float | None = None
        self.taken_at: float | None = None
        self.recorded = False
        self.solved: bool | None = None   # the worker's view of the last frame (state.solved); None = not said

    # ---------------------------------------------------------------- set-up (in Manager.open, outside its lock)
    def begin(self) -> None:
        try:
            self._prepare()
        except Exception as e:
            log.warning("assist pc job for firm %s: %s", self.firm_id, type(e).__name__, exc_info=True)
            self._end("failed", "Couldn't prepare that form. It stays for later.", f"prepare error: {type(e).__name__}")
        self.mgr.start_sweeper()
        with self.mgr.changed:
            self.mgr.changed.notify_all()

    def _prepare(self) -> None:
        import json
        from leadbot.checker.gate import next_form_kind
        from leadbot.forms import submit as S
        from .session import _host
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
        notes = json.loads(firm["form_notes"] or "{}")
        self.captcha = core.captcha_kind(notes)
        url = firm["form_url"]
        mid, body = core.draft(ctx, firm, kind, url)
        if mid is None:
            return self._skip(body, days=1)
        self.mid = mid
        values = identity_values(ctx, body)
        if values is None:
            return self._skip("identity would use a forbidden address or number")
        ctx.db.kv_set(f"{S._attempt_key(ctx)}{fid}", ctx.now().date().isoformat())   # the forms lane leaves it today
        fits = {}
        for n in (2000, 1000, 500, 300, 200):
            f = S.fit_message(body, n)
            if f:
                fits[str(n)] = f
        self.job = {
            "id": self.sid, "firm_id": fid, "firm": firm["name"], "form_url": url,
            "allowed_hosts": sorted({_host(url), _host(firm["website"] or ""),
                                     (firm["domain"] or "").lower().removeprefix("www.")} - {""}),
            "kind": kind, "captcha_kind": self.captcha, "subject": values["subject"], "message": body,
            "message_fits": fits,
            "identity": {k: values[k] for k in ("name", "first_name", "last_name", "company", "email", "phone",
                                                "phone_digits", "website", "job_title")},
            "privacy_tick_allowed": ctx.settings.allow_privacy_tickbox is True,
            "field_notes": notes.get("fields") or [], "tickbox_label": notes.get("tickbox_label") or "",
            "captcha_signals": (notes.get("captcha_signals") or [])[:6],
            "rules": RULES, "dry_run": bool(ctx.dry_run),
            "limits": {"max_frame_bytes": core.MAX_PNG, "idle_s": int(self.mgr.idle_s)},
        }
        ctx.db.log_event("assist_job", fid, "assist", {"sid": self.sid[:6], "message_id": mid, "kind": kind,
                                                       "captcha": self.captcha, "via": self.via})

    # ---------------------------------------------------------------- Ray's actions (Mini App / Telegram threads)
    def _queue(self, op: str, **kw) -> int:
        with self.mgr.changed:
            self.n += 1
            self.actions.append({"job": self.sid, "n": self.n, "op": op, **kw})
            self.mgr.changed.notify_all()
            return self.n

    def _wait(self, cond, timeout: float) -> None:
        end = time.monotonic() + timeout
        with self.mgr.changed:
            while not cond() and time.monotonic() < end:
                self.mgr.changed.wait(timeout=min(1.0, end - time.monotonic()))

    def call(self, op: str, arg: dict | None = None, timeout: float = 60.0) -> dict:
        arg = arg or {}
        sweep(self.mgr)
        if op == "state":
            return self.public()
        if self.state in TERMINAL:
            raise AssistError("This one is closed. Pick the next form.")
        if op == "close":
            self._queue("close")
            self._end("closed", "Closed. The form stays for later.", "closed by Ray")
            return self.public()
        if self.state != "ready":
            raise AssistError("Wait a moment: your PC is still opening the form." if self.state in ("starting", "loading")
                              else "Already submitted.")
        self.last = time.monotonic()
        seq0 = self.seq
        if op == "tap":
            if int(arg.get("seq") or -1) != self.seq or not self.clip:
                raise AssistError("The picture changed: tap the new one.")
            tap_point((0, 0, self.clip[2], self.clip[3]), arg.get("x"), arg.get("y"))     # bounds check only
            fx, fy = round(float(arg["x"]), 4), round(float(arg["y"]), 4)
            self._log("tap", x=round(fx, 3), y=round(fy, 3))
            self._queue("tap", x=fx, y=fy, frame=self.seq)
        elif op == "type":
            text = clean_text(arg.get("text"))
            self._log("type", chars=len(text))
            self._queue("type", text=text, frame=self.seq)
        elif op == "key":
            if arg.get("key") != "Backspace":
                raise AssistError("Only ⌫ is allowed.")
            self._log("key", key="Backspace")
            self._queue("key", key="Backspace", frame=self.seq)
        elif op == "refresh":
            self._log("refresh")
            self._queue("refresh", frame=self.seq)
        elif op == "submit":
            return self._submit(timeout)
        else:
            raise AssistError("Unknown action.")
        self._wait(lambda: self.seq > seq0 or self.state in TERMINAL, FRAME_WAIT_S)
        return self.public()

    def _submit(self, timeout: float) -> dict:
        from leadbot.forms.submit import _not_now
        ctx = self.ctx
        self._log("submit")
        why = _not_now(ctx)
        if why:
            raise AssistError(f"Not now: {why}. Nothing was sent.")
        ok, reason = core.gate(ctx, self.firm_id, self.kind)          # last look, right before the click
        if not ok:
            self._queue("close")
            self._end("failed", f"Not sent: {reason}.", f"send_gate: {reason}", tried_days=1, outcome="gate")
            return self.public()
        if ctx.dry_run:                                               # the worker is never told to click
            self._queue("close")
            ctx.db.execute("UPDATE messages SET status='dry_run' WHERE id=?", (self.mid,))
            ctx.db.log_event("form_dry_run", self.firm_id, "assist", {"message_id": self.mid, "kind": self.kind,
                                                                     "variant": core.VARIANT, "where": "pc"})
            core.mark_tried(ctx, self.firm_id)
            self.result = {"status": "dry_run", "detail": "dry run: filled, not submitted"}
            self._end("done", "Dry run: everything was filled in, but nothing was submitted.", "dry run",
                      outcome="dry_run")
            return self.public()
        core.mark_sending(ctx, self.mid)                              # BEFORE the click (no double sends)
        with self.mgr.changed:
            self.state, self.msg = "submitting", "Sending from your PC…"
            self.done_at = time.monotonic()
        self.done_n = self._queue("done")
        self._wait(lambda: self.state in TERMINAL, max(1.0, min(timeout - 5, SUBMIT_WAIT_S)))   # then the screen polls
        return self.public()

    # ---------------------------------------------------------------- what the worker reports
    def on_frame(self, png: bytes, ack: int, text_field: bool, note: str, solved: bool | None = None) -> int:
        w, h = core.png_size(png)
        with self.mgr.changed:
            self.png, self.clip, self.text_field = png, (0, 0, w, h), bool(text_field)
            self.solved = solved
            self.acked = max(self.acked, int(ack or 0))
            self.seq += 1
            if self.state == "loading":
                self.state, self.opened = "ready", True
                self.msg = "Solve the CAPTCHA in the picture, then tap ✅ Done — submit."
                self.last = time.monotonic()
                self.ctx.db.log_event("assist_open", self.firm_id, "assist",
                                      {"sid": self.sid[:6], "message_id": self.mid, "via": self.via, "where": "pc",
                                       "captcha": self.captcha, "kind": self.kind})
            elif note and self.state == "ready":
                self.msg = note
            self.mgr.changed.notify_all()
            return self.seq

    def on_result(self, status: str, detail: str, proof: str, after: str | None) -> dict:
        from leadbot.forms.submit import UNCONFIRMED
        ctx = self.ctx
        with self.mgr.changed:
            if self.recorded or self.state in TERMINAL:
                raise AssistError("already recorded")
            if status == "not_solved":                                # the PC refused Done: nothing was clicked
                if self.state == "submitting":
                    core.unmark_sending(ctx, self.mid)
                    self.done_n = self.done_at = self.done_taken_at = None
                    self.state = "ready"
                    self.last = time.monotonic()
                self.msg = (f"Not sent: {detail.removeprefix('not sent: ') or 'the CAPTCHA is not solved yet'}. "
                            "Finish the CAPTCHA, then tap Done again.")
                self.mgr.changed.notify_all()
                return {"ok": True, "state": self.state}
            if status in ("sent", "unconfirmed", "failed"):
                self.recorded = True
                if self.done_n is None or self.delivered < self.done_n:
                    # the form was sent without Ray's Done: record the truth (never send twice), and flag it
                    ctx.db.log_event("assist_worker_error", self.firm_id, "assist",
                                     {"sid": self.sid[:6], "error": "submitted without Done", "status": status})
                    detail = f"sent by the PC without Done: {detail}"[:200]
                st = {"unconfirmed": UNCONFIRMED}.get(status, status)
                sent_like = core.record_send(ctx, self.firm, self.mid, st, detail or status, kind=self.kind, where="pc",
                                             url=self.job["form_url"] if self.job else "", after=after, proof=proof)
                self._finish(st, detail or status, sent_like)
            elif status == "no_captcha":
                if self.firm is not None and self.firm["channel"] == "assist":
                    ctx.db.execute("UPDATE firms SET channel='form', updated_at=datetime('now') WHERE id=?",
                                   (self.firm_id,))
                self._end("closed", "This form has no CAPTCHA any more: the normal forms lane will send it.",
                          "no CAPTCHA now", tried_days=0, outcome="no_captcha")
            elif status == "skipped":
                self._end("failed", f"Skipped on your PC: {detail or 'no reason given'}.", f"pc: {detail}"[:200],
                          tried_days=0, outcome="skipped")
            else:                                                     # closed
                self._end("closed", "Your PC closed the form. It stays for later.", "closed on the PC")
            self.mgr.changed.notify_all()
        return {"ok": True, "state": self.state}

    # ---------------------------------------------------------------- timeouts (sweep)
    def tick(self, now: float) -> None:
        from leadbot.forms.submit import UNCONFIRMED
        if self.state in TERMINAL:
            return
        if self.state == "starting" and now - self.created > PICKUP_S:
            self._end("failed", "Your PC didn't pick it up. Is the home worker running? You can choose Server.",
                      "no worker", outcome="no_worker")
        elif self.state == "loading" and self.taken_at and now - self.taken_at > LOAD_S:
            self._queue("close")
            self._end("failed", "Your PC couldn't open the form. It stays for later.", "pc load timeout",
                      outcome="no_worker")
        elif self.state == "ready" and now - self.last > self.mgr.idle_s:
            self._queue("close")
            self._end("closed", "Closed after 5 minutes with no taps. The form stays for later.", "timeout")
        elif self.state == "submitting":
            if self.done_taken_at is None and now - (self.done_at or now) > DONE_DELIVER_S:
                core.unmark_sending(self.ctx, self.mid)                # never reached the PC: nothing was clicked
                self._end("failed", "Your PC went offline before sending. Nothing was sent; it stays for later.",
                          "pc offline before Done", outcome="no_worker")
            elif self.done_taken_at is not None and now - self.done_taken_at > RESULT_S and not self.recorded:
                self.recorded = True
                d = "result unknown (no answer from your PC)"
                ok = core.record_send(self.ctx, self.firm, self.mid, UNCONFIRMED, d, kind=self.kind, where="pc",
                                      url=self.job["form_url"] if self.job else "")
                self._finish(UNCONFIRMED, d, ok)
        elif now - self.created > self.mgr.max_s:
            self._queue("close")
            self._end("closed", "Closed (time limit). The form stays for later.", "time limit")


# ---------------------------------------------------------------- worker endpoints (called by server.py)
def sweep(mgr) -> None:
    now = time.monotonic()
    with mgr.changed:
        for s in list(mgr.sessions.values()):
            if isinstance(s, RemoteSession):
                try:
                    s.tick(now)
                except Exception:
                    log.exception("assist sweep")


def _owned(mgr, device: str, sid) -> RemoteSession:
    s = mgr.sessions.get(str(sid or ""))
    if not isinstance(s, RemoteSession) or s.device != device:
        raise AssistError("not your job")
    return s


def _pending(mgr, device: str) -> dict | None:
    out: dict = {"job": None, "actions": []}
    mine = [s for s in mgr.sessions.values() if isinstance(s, RemoteSession) and s.device == device]
    for s in mine:
        new = [a for a in s.actions if a["n"] > s.delivered]
        if new:
            s.delivered = new[-1]["n"]
            if s.done_n is not None and s.delivered >= s.done_n and s.done_taken_at is None:
                s.done_taken_at = time.monotonic()
            out["actions"] += new
    busy = any(s.state not in TERMINAL for s in mine)
    if not busy:
        waiting = sorted((s for s in mgr.sessions.values() if isinstance(s, RemoteSession) and s.device is None
                          and s.state == "starting" and s.job), key=lambda s: s.created)
        if waiting:
            s = waiting[0]
            s.device, s.taken_at, s.state = device, time.monotonic(), "loading"
            s.msg = "Your PC is opening the form and filling it in…"
            out["job"] = s.job
    return out if (out["job"] or out["actions"]) else None


def poll(mgr, device: str, info: dict, wait) -> dict:
    try:
        wait = max(0.0, min(float(wait or 0), MAX_WAIT_S))
    except (TypeError, ValueError):
        wait = 0.0
    end = time.monotonic() + wait
    with mgr.changed:
        while True:
            mgr.workers[device] = {"seen": time.monotonic(), "name": str(info.get("name") or "")[:40],
                                   "version": str(info.get("version") or "")[:20]}
            got = _pending(mgr, device)               # hand over what's waiting first, then the timeouts
            sweep(mgr)
            left = end - time.monotonic()
            if got or left <= 0:
                break
            mgr.changed.wait(timeout=min(1.0, left))
    return {**(got or {"job": None, "actions": []}), "server_time": int(time.time())}


def frame(mgr, device: str, body: dict) -> dict:
    s = _owned(mgr, device, body.get("job"))
    if s.state in TERMINAL:
        raise AssistError("job is closed")
    try:
        png = core.png_from_b64(body.get("png"))
    except ValueError as e:
        raise AssistError(str(e)) from None
    try:
        ack = int(body.get("ack") or 0)
    except (TypeError, ValueError):
        ack = 0
    note = str(body.get("note") or "")[:120]
    note = "".join(ch for ch in note if ch.isprintable())
    st = body.get("state") if isinstance(body.get("state"), dict) else {}
    solved = st.get("solved") if isinstance(st.get("solved"), bool) else None
    return {"ok": True, "seq": s.on_frame(png, ack, bool(body.get("text_field")), note, solved)}


def result(mgr, device: str, body: dict) -> dict:
    s = _owned(mgr, device, body.get("job"))
    status = body.get("status")
    if status not in RESULTS:
        raise BadRequest(f"status must be one of {', '.join(RESULTS)}")
    detail = "".join(ch for ch in str(body.get("detail") or "")[:200] if ch.isprintable())
    proof = "".join(ch for ch in str(body.get("proof_text") or "")[:500] if ch.isprintable() or ch == "\n")
    after = None
    if body.get("screenshot"):
        try:
            png = core.png_from_b64(body["screenshot"])
        except ValueError as e:
            raise AssistError(f"screenshot: {e}") from None
        if s.firm is not None:
            after = core.save_png(s.ctx, s.firm, "pc-after", png)
    return s.on_result(status, detail, proof, after)


def worker_status(mgr) -> dict:
    dev = mgr.worker_online()
    w = mgr.workers.get(dev or "", {})
    return {"online": bool(dev), "name": w.get("name", ""), "seen_s": int(time.monotonic() - w["seen"]) if w else None}


_SWEEPERS: set[int] = set()


def start_sweeper(mgr) -> None:
    """Timeouts happen even when nobody polls (one small thread per manager)."""
    if id(mgr) in _SWEEPERS:
        return
    _SWEEPERS.add(id(mgr))

    def loop():
        while True:
            time.sleep(2)
            try:
                sweep(mgr)
            except Exception:
                log.exception("assist sweeper")
    threading.Thread(target=loop, name="assist-sweep", daemon=True).start()
