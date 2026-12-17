"""Telegram control bot (Bot API over HTTPS long polling). Only Ray's chat is obeyed.

Ownership: Ray sends `/start <claim code>` once (code is in the server's .env as TELEGRAM_CLAIM_CODE),
or TELEGRAM_OWNER_ID is set. Everyone else is ignored.
"""
from __future__ import annotations

import html
import json
import logging
import re
import secrets
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from pathlib import Path

from . import notify
from .context import Notifier
from .report import forms_text, queue_text, status_text

log = logging.getLogger("leadbot.telegram")

# TG1 17 Dec (Ray: 'enhance the Telegram bot'): every command, one plain-English line each. A test keeps this list
# and the commands handle_command() understands the same.
HELP = """Daily
/today - today's numbers so far
/forms - today's contact forms
/week - the last 7 days
/replies - replies today and yesterday, by type
/calls - the AI-call list and the last calls
/voices - hear Sarah's voice options, as on a phone · /voice grace confirm - change her voice for good
/decisions - decisions waiting for you: tap Yes / No / Later
/live - the last 10 things the bot did
/bounces - emails that bounced, and why
/warm - warm leads waiting for you
/queue - things only you can do
/status - mode, caps and supply
/pulse on|off - one line an hour while sending

Controls (I ask you to confirm the big ones)
/pause - stop everything · /resume - start again
/pause_forms - stop contact forms · /resume_forms - start them again
/forms_cap 250 - contact forms per day
/source osm off - switch a lead source off (or on)
/budget 100 - the monthly paid-data budget in $
/golive - really send · /dryrun - back to dry run
/spamcheck - test emails: do they land in the inbox?
/mailcheck - the mailboxes' health check now
/hunter_on, /hunter_off - the Hunter email look-up trial
/assist on|off - CAPTCHA forms for you to do yourself
/designvoices - three new Sarah voices to listen to (nothing saved)
/voice design-A confirm - make that design Sarah's voice for good (A, B or C)

Lookups
/firm site.co.uk - everything about one firm
/caps - today's email and form caps
/top_keywords, /worst_keywords - best and weakest searches
/dups - possible duplicate firms (last 7 days)
/quote site.co.uk £1250 leak - log your own quote
/won site.co.uk, /lost site.co.uk - its result · /quotes - your win rate
/portal_done key - you registered on a supplier portal
/sheet key - answers for a supplier portal's form
/profile - company details for supplier forms
/registrations - supplier forms waiting for you
/regdoc 12 - the filled copy · /reg_done 12 - mark it done

Crossing off
/stop site.co.uk other.com - never contact again (sites or company names, several at once)
/approved site.co.uk - they approved us: no more cold outreach
/unapproved site.co.uk - undo /approved
/help - this list"""


MAX_MSG = 4000            # under Telegram's 4096, with room to spare
OUTCOMES = {"interested": "interested", "job": "job", "approved": "approved us (crossed off)",
            "not_interested": "not interested", "wrong_contact": "wrong contact"}
CONFIRM_MINUTES = 10
ANSWERED_NOTE = "✅ I've answered"
WATCH_MINUTES = 5              # how often the live 'must be zero' checks run
BOOT = secrets.token_hex(4)    # this process; the go-live check runs in the process started by /golive's restart
MAX_PUSH_PER_DAY = 20     # new CAPTCHA / tick-box forms pushed to Ray one by one; the rest wait in /queue
FORM_KINDS = ("captcha_form", "tickbox_form")   # plus any other '<something>_form' kind: same three buttons


def is_form_kind(kind: str | None) -> bool:
    return bool(kind) and (kind in FORM_KINDS or kind.endswith("_form"))


def split_text(text: str, limit: int = MAX_MSG) -> list[str]:
    """Split on line breaks into parts of at most `limit` characters (hard-cut a single over-long line)."""
    parts, cur = [], ""
    for line in text.split("\n"):
        while len(line) > limit:
            if cur:
                parts.append(cur)
                cur = ""
            parts.append(line[:limit])
            line = line[limit:]
        if cur and len(cur) + 1 + len(line) > limit:
            parts.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    if cur or not parts:
        parts.append(cur)
    return parts


def _form_message_text(ctx, row) -> str:
    """The text Ray pastes: the drafted form message if there is one, else the body saved in the queue item."""
    if row["firm_id"]:
        m = ctx.db.one("SELECT body FROM messages WHERE firm_id=? AND channel='form' AND status IN ('drafted','dry_run') "
                       "ORDER BY id DESC LIMIT 1", (row["firm_id"],))
        if m and m["body"]:
            return m["body"]
    detail = row["detail"] or ""
    return detail.split("\n\n", 1)[1] if "\n\n" in detail else detail


def form_item_html(ctx, row) -> tuple[str, list]:
    """One CAPTCHA / tick-box form for Ray: firm, link, the message in a copy-friendly block, three buttons."""
    firm = ctx.db.one("SELECT name FROM firms WHERE id=?", (row["firm_id"],)) if row["firm_id"] else None
    name = firm["name"] if firm else row["title"].split(": ", 1)[-1]
    kind = {"captcha_form": "CAPTCHA form", "tickbox_form": "Tick-box form"}.get(row["kind"], "Form")
    body = _form_message_text(ctx, row)
    if len(body) > 2500:
        body = body[:2500] + "…"
    text = (f"📝 <b>{html.escape(kind)}: {html.escape(name[:80])}</b> (#{row['id']})\n"
            + (f"{html.escape((row['url'] or '')[:300])}\n" if row["url"] else "")
            + "Paste this in the message box (name Ray, sales@constfix.co.uk, 020 3290 8568):\n"
            + f"<pre>{html.escape(body)}</pre>")
    buttons = [[("✅ I sent it", f"qsent:{row['id']}"), ("⏭ Skip this time", f"qskip:{row['id']}"),
                ("🚫 Not a fit", f"qnofit:{row['id']}")]]
    return text[:MAX_MSG], buttons


class TelegramNotifier(Notifier):
    def __init__(self, token: str, db, client: httpx.Client | None = None):
        super().__init__()
        self.token = token
        self.db = db
        self.client = client or httpx.Client(timeout=40.0)
        self.base = f"https://api.telegram.org/bot{token}"

    @property
    def owner(self) -> int | None:
        v = self.db.kv_get("telegram_owner_id")
        return int(v) if v else None

    def _keyboard(self, buttons) -> dict | None:
        if not buttons:
            return None
        return {"inline_keyboard": [[{"text": t, "callback_data": d[:64]} for t, d in row] for row in buttons]}

    def alert(self, text: str, **kw) -> None:
        kw.setdefault("kind", "alert")              # IMP5: alerts ping unless a kind says otherwise
        super().alert(text, **kw)

    def send(self, text: str, **kw) -> None:
        super().send(text, **kw)
        # IMP5: the chat is a launcher for the Mini App. Messages the bot sends on its own become one short line +
        # an Open button (full text in the app's Messages); answers to Ray's own commands stay in full (direct).
        if not kw.get("chat_id") and not notify.is_direct():
            try:
                if notify.route(self, text, kw):
                    return
            except Exception as e:
                log.warning("app routing failed, sending in full: %s", type(e).__name__)
        chat = kw.get("chat_id") or self.owner
        if not chat:
            log.warning("no Telegram owner yet; message kept in log only")
            return
        # Telegram's limit is 4096 characters: split on whole lines (HTML keeps <pre> blocks closed per part);
        # buttons go on the last part.
        is_html = bool(kw.get("html"))
        parts = split_html(text) if is_html else split_text(text)
        kb = self._keyboard(kw.get("buttons"))
        try:
            for i, part in enumerate(parts):
                payload: dict[str, Any] = {"chat_id": chat, "text": part, "disable_web_page_preview": True}
                if is_html:
                    payload["parse_mode"] = "HTML"
                if kb and i == len(parts) - 1:
                    payload["reply_markup"] = kb
                r = self.client.post(f"{self.base}/sendMessage", json=payload)
                if not _ok(r):
                    log.warning("telegram refused a message (%s): %s", r.status_code, _why(r))
                    if is_html and r.status_code == 400:      # bad HTML: send the same words as plain text
                        payload.pop("parse_mode", None)
                        payload["text"] = html_to_text(part)
                        r2 = self.client.post(f"{self.base}/sendMessage", json=payload)
                        if not _ok(r2):
                            log.error("telegram refused the plain-text retry too (%s)", r2.status_code)
            if kw.get("photo"):
                with open(kw["photo"], "rb") as fh:
                    self.client.post(f"{self.base}/sendPhoto", data={"chat_id": chat}, files={"photo": fh})
        except httpx.HTTPError as e:
            log.error("telegram send failed: %s", type(e).__name__)


    def edit(self, chat_id, message_id, text: str) -> bool:
        """DECIDE1: replace a message's text (and drop its buttons) - Ray's answer shown where he tapped. False if
        Telegram refused it (the caller then sends the text as a new message)."""
        if not chat_id or not message_id:
            return False
        try:
            r = self.client.post(f"{self.base}/editMessageText", json={
                "chat_id": chat_id, "message_id": message_id, "text": text[:MAX_MSG],
                "disable_web_page_preview": True, "reply_markup": {"inline_keyboard": []}})
            return _ok(r)
        except httpx.HTTPError as e:
            log.warning("telegram edit failed: %s", type(e).__name__)
            return False

    def send_file(self, path: str, caption: str = "") -> bool:
        """A document to Ray's own chat only (the owner); IMP2c reply kit. False if there's no owner or it failed."""
        super().send_file(path, caption)
        chat = self.owner
        if not chat:
            return False
        try:
            with open(path, "rb") as fh:
                r = self.client.post(f"{self.base}/sendDocument", data={"chat_id": str(chat), "caption": caption[:900]},
                                     files={"document": (Path(path).name, fh)}, timeout=60)
            return _ok(r)
        except (OSError, httpx.HTTPError) as e:
            log.error("telegram file send failed: %s", type(e).__name__)
            return False


    def send_audio(self, path: str, caption: str = "") -> bool:
        """VOICE-DESIGN: a sound file to Ray's own chat only - as audio (plays in Telegram), else as a document."""
        super().send_audio(path, caption)
        chat = self.owner
        if not chat:
            return False
        for method, field in (("sendAudio", "audio"), ("sendDocument", "document")):
            try:
                with open(path, "rb") as fh:
                    r = self.client.post(f"{self.base}/{method}", data={"chat_id": str(chat), "caption": caption[:900]},
                                         files={field: (Path(path).name, fh)}, timeout=60)
                if _ok(r):
                    return True
            except (OSError, httpx.HTTPError) as e:
                log.warning("telegram %s failed: %s", method, type(e).__name__)
        return False


def _ok(r) -> bool:
    try:
        return r.status_code == 200 and bool(r.json().get("ok", False))
    except ValueError:
        return False


def _why(r) -> str:
    try:
        return str(r.json().get("description", ""))[:200]
    except ValueError:
        return ""


def html_to_text(part: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", part))


def split_html(text: str, limit: int = MAX_MSG) -> list[str]:
    """Split HTML on whole lines; a <pre> block cut between parts is closed and reopened, and an over-long line is
    cut only between entities and tags (our HTML is escaped text plus <b>/<pre>)."""
    lines: list[str] = []
    for line in text.split("\n"):
        while len(line) > limit - 20:
            cut = limit - 20
            amp, lt = line.rfind("&", 0, cut), line.rfind("<", 0, cut)
            for pos in (amp, lt):                     # never cut inside &amp; or <tag>
                if pos != -1 and (line.find(";" if pos == amp else ">", pos) >= cut):
                    cut = pos
            cut = max(cut, 1)
            lines.append(line[:cut])
            line = line[cut:]
        lines.append(line)
    parts, cur = [], ""
    for line in lines:
        if cur and len(cur) + 1 + len(line) > limit - 20:
            parts.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    parts.append(cur)
    out, carry = [], False
    for part in parts:
        if carry:
            part = "<pre>" + part
        opens, closes = part.count("<pre>"), part.count("</pre>")
        carry = opens > closes
        if carry:
            part += "</pre>"
        out.append(part)
    return out


class TelegramBot:
    def __init__(self, ctx, notifier: TelegramNotifier, claim_code: str | None = None):
        self.ctx = ctx
        self.n = notifier
        self.claim_code = claim_code or os.environ.get("TELEGRAM_CLAIM_CODE")
        self.offset = int(ctx.db.kv_get("telegram_offset", "0") or 0)
        self._stop = threading.Event()
        env_owner = ctx.settings.telegram_owner_id
        if env_owner and not ctx.db.kv_get("telegram_owner_id"):
            ctx.db.kv_set("telegram_owner_id", str(env_owner))

    # ---------- polling ----------
    def start_thread(self) -> threading.Thread:
        t = threading.Thread(target=self.loop, name="telegram", daemon=True)
        t.start()
        return t

    def stop(self):
        self._stop.set()

    def tick(self) -> None:
        """Every poll cycle: push newly queued CAPTCHA / tick-box forms to Ray (with buttons)."""
        if not self.n.owner:
            return
        self._golive_check()
        try:
            self._pulse()
        except Exception:
            log.exception("pulse failed")
        try:                                  # CREDITS: ElevenLabs usage every 30 min; 80% / 95% told once a month
            from .voice.credits import bot_tick as credits_tick
            credits_tick(self.ctx, self.n.send)
        except Exception:
            log.exception("ElevenLabs credits check failed")
        try:
            from .assist.telegram import maybe_prompt as assist_prompt
            assist_prompt(self.ctx, self.n)
        except Exception:
            log.exception("assist prompt failed")
        db = self.ctx.db
        last = int(db.kv_get("queue_pushed_max_id") or 0)
        if not last:          # first run: don't flood Ray with the backlog; it's all in /queue
            db.kv_set("queue_pushed_max_id", str(db.scalar("SELECT MAX(id) FROM ray_queue", (), 0) or -1))
            return
        day = self.ctx.now().date().isoformat()
        key = f"queue_pushed:{day}"
        pushed = int(db.kv_get(key) or 0)
        rows = db.all("SELECT * FROM ray_queue WHERE id>? AND status='open' AND kind LIKE '%\\_form' ESCAPE '\\' "
                      "ORDER BY id LIMIT 3", (last,))
        for r in rows:
            db.kv_set("queue_pushed_max_id", str(r["id"]))
            if pushed >= MAX_PUSH_PER_DAY:
                if db.kv_get(f"queue_push_capped:{day}") != "1":
                    db.kv_set(f"queue_push_capped:{day}", "1")
                    self.n.send(f"More forms need you today: they're waiting in /queue (I only send "
                                f"{MAX_PUSH_PER_DAY} a day one by one).", kind="byhand")
                continue
            text, buttons = form_item_html(self.ctx, r)
            self.n.send(text, buttons=buttons, html=True, kind="byhand")
            pushed += 1
            db.kv_set(key, str(pushed))
        release_skipped(self.ctx)
        self._midday()

    def _pulse(self) -> None:
        """Hourly line in the send window (Ray: live updates) and an immediate ⚠️ when a live check fails."""
        from .report import livewatch_problems, pulse_line
        ctx, db = self.ctx, self.ctx.db
        now = ctx.now()
        win = ctx.limits.get("send_window", default={}) or {}
        days = tuple(win.get("days", (0, 1, 2, 3, 4)))
        start_h = int(str(win.get("start", "08:00"))[:2])
        end_h = int(str(win.get("end", "17:30"))[:2]) + 1            # the last pulse covers the closing hour
        problems = None
        last_watch = db.kv_get("pulse_watch_at")
        if not last_watch or now - datetime.fromisoformat(last_watch) >= timedelta(minutes=WATCH_MINUTES):
            db.kv_set("pulse_watch_at", now.isoformat())
            problems = livewatch_problems(ctx)
            if problems is not None:
                sig = json.dumps(sorted(problems))
                if problems and db.kv_get("pulse_watch_last") != sig:
                    self.n.send("⚠️ Live check: " + "; ".join(problems)[:600], kind="problem")
                db.kv_set("pulse_watch_last", sig if problems else "")
        if not pulse_on(ctx) or now.weekday() not in days or not (start_h + 1 <= now.hour <= end_h):
            return
        key = now.strftime("%Y-%m-%dT%H")
        if db.kv_get("pulse_last_hour") == key:
            return
        db.kv_set("pulse_last_hour", key)
        b = now.replace(minute=0, second=0, microsecond=0)
        if problems is None:
            raw = db.kv_get("pulse_watch_last")
            problems = json.loads(raw) if raw else []
        line = pulse_line(ctx, b - timedelta(hours=1), b, problems)
        if line:
            self.n.send(line, kind="pulse")

    def _golive_check(self) -> None:
        """Once, in the process started by /golive's restart: run leadbot.golive_check and send the results."""
        db = self.ctx.db
        raw = db.kv_get("golive_check_pending")
        if not raw:
            return
        try:
            req = json.loads(raw)
        except ValueError:
            req = {}
        if req.get("boot") == BOOT:          # still the old process (before the restart): wait
            return
        db.kv_set("golive_check_pending", "")
        try:
            from .golive_check import run as golive_run
            rows = golive_run(self.ctx)
        except Exception as e:
            self.n.send(f"🚀 Go-live check couldn't run ({type(e).__name__}). Please look at the dashboard.",
                        kind="problem")
            return
        fails = sum(v == "FAIL" for _, v, _ in rows)
        icon = {"PASS": "✅", "WARN": "⚠️", "FAIL": "❌"}
        text = "🚀 Go-live check:\n" + "\n".join(f"{icon.get(v, v)} {v} {name}: {detail[:160]}" for name, v, detail in rows)
        text += "\n" + ("ALL GOOD" if not fails else f"{fails} FAIL(S): send /pause and look before going on")
        db.log_event("golive_check", data={"fails": fails, "rows": [[n, v] for n, v, _ in rows]})
        self.n.send(text, kind="alert" if fails else "info")

    def _midday(self) -> None:
        """13:00 on send days: one ping, only if forms are behind pace."""
        ctx, db = self.ctx, self.ctx.db
        now = ctx.now()
        # 13:00-13:59 only: forms now run 24/7, so a restart in the evening must not send a late "midday" ping
        if not "13:00" <= now.strftime("%H:%M") < "14:00" or db.kv_get("midday_ping_on") == now.date().isoformat():
            return
        db.kv_set("midday_ping_on", now.date().isoformat())
        from .report import midday_ping
        text = midday_ping(ctx)
        if text:
            self.n.send(text, kind="pulse")

    def loop(self):
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("telegram tick failed")
            try:
                r = self.n.client.get(f"{self.n.base}/getUpdates",
                                      params={"timeout": 30, "offset": self.offset + 1})
                for upd in r.json().get("result", []):
                    self.offset = max(self.offset, upd["update_id"])
                    self.ctx.db.kv_set("telegram_offset", str(self.offset))
                    try:
                        self.handle_update(upd)
                    except Exception:  # never let one bad update kill the bot
                        log.exception("update failed")
            except Exception as e:
                log.error("telegram poll error: %s", type(e).__name__)
                time.sleep(5)

    # ---------- handling ----------
    def handle_update(self, upd: dict) -> None:
        with notify.direct():          # IMP5: answers to Ray's own messages and taps go out in full
            self._handle_update(upd)

    def _handle_update(self, upd: dict) -> None:
        if "callback_query" in upd:
            cq = upd["callback_query"]
            if cq["from"]["id"] != self.n.owner:
                return
            if str(cq.get("data", "")).startswith("dec:"):          # DECIDE1: Ray's answer, shown where he tapped
                self.handle_decision(cq)
            else:
                self.handle_callback(cq.get("data", ""))
            if str(cq.get("data", "")).startswith("warm_done:"):     # "I've answered" tapped in the chat: the
                try:                                                  # app's copy of the alert is done too
                    notify.done_by_button(self.ctx.db, cq["data"], f"{ANSWERED_NOTE} (in the chat)")
                except Exception as e:                                # noqa: BLE001
                    log.warning("app inbox not marked: %s", type(e).__name__)
            try:
                self.n.client.post(f"{self.n.base}/answerCallbackQuery", json={"callback_query_id": cq["id"]})
            except httpx.HTTPError:
                pass
            return
        msg = upd.get("message") or {}
        text = (msg.get("text") or "").strip()
        user = (msg.get("from") or {}).get("id")
        chat = (msg.get("chat") or {}).get("id")
        if not text or not user:
            return
        if text.startswith("/start"):
            parts = text.split(maxsplit=1)
            if self.n.owner is None and self.claim_code and len(parts) == 2 and parts[1].strip() == self.claim_code:
                self.ctx.db.kv_set("telegram_owner_id", str(user))
                if not notify.launcher(self.n, "✅ You're now the owner of ConstFix Leads. " + notify.LAUNCH_TEXT,
                                       chat_id=chat):
                    self.n.send("✅ You're now the owner of ConstFix Leads.\n\n" + HELP, chat_id=chat)
                self.ctx.db.log_event("telegram_owner_set")
            elif user == self.n.owner:
                if not notify.launcher(self.n):
                    self.n.send(HELP)
            return
        if user != self.n.owner:
            return   # ignore everyone else, silently
        from .assist.telegram import handle_text as assist_text
        if assist_text(self.ctx, self.n, text):
            return
        from .registrations.telegram import handle_text as reg_text     # /profile questionnaire answers
        if reg_text(self.ctx, self.n, text):
            return
        # IMP5: the chat is a launcher. Plain text gets one short reply with the app button; the old /commands
        # still work (not advertised any more: the dashboard clears the command list).
        if not text.startswith("/") and notify.launcher(self.n):
            return
        self.handle_command(text)

    def handle_command(self, text: str) -> str:
        ctx, db = self.ctx, self.ctx.db
        cmd, _, arg = text.partition(" ")
        cmd = cmd.split("@")[0].lower()
        arg = arg.strip()
        reply = None
        if cmd == "/pause":
            db.kv_set("paused", "1")
            db.log_event("paused")
            reply = "⏸ Paused. Nothing will be sent or submitted. /resume to start again."
        elif cmd == "/resume":
            db.kv_set("paused", "0")
            db.log_event("resumed")
            reply = "▶️ Running again."
        elif cmd == "/resume_forms":
            return self._ask("Restart contact forms? (After complaints they restart at half volume today.)",
                             "resume_forms")
        elif cmd == "/pause_forms":
            return self._ask("Pause all contact forms until you send /resume_forms?", "pause_forms")
        elif cmd == "/forms_cap":
            lo = int(ctx.limits.get("forms", "start_per_day", default=0))
            hi = int(ctx.limits.get("forms", "hard_cap_per_day", default=300))
            try:
                n = int(arg)
            except ValueError:
                n = -1
            if not 0 <= n <= 5000:
                reply = f"Send it like: /forms_cap 250 (the locked limits keep it between {lo} and {hi})"
            else:
                eff = min(hi, max(lo, n))
                note = f" The locked limits make that {eff}." if eff != n else ""
                return self._ask(f"Set forms per day to {n}?{note}", "forms_cap", n=n)
        elif cmd == "/source":
            name, _, state = arg.partition(" ")
            name, state = name.strip().lower(), state.strip().lower()
            sources = ctx.tunables.get("sources", default={}) or {}
            if name not in sources or state not in ("on", "off"):
                reply = "Send it like: /source osm off\nSources: " + ", ".join(
                    f"{k} ({'on' if float(v or 0) > 0 else 'off'})" for k, v in sources.items())
            else:
                return self._ask(f"Switch the lead source '{name}' {state}?", "source", name=name, state=state)
        elif cmd in ("/top_keywords", "/worst_keywords"):
            from .report import keywords_text
            reply = keywords_text(ctx, best=cmd == "/top_keywords")
        elif cmd == "/sheet":
            from .portals import registration_sheet
            reply = registration_sheet(ctx, arg.strip() or None)
        elif cmd == "/live":
            from .report import live_text
            reply = live_text(ctx)
        elif cmd == "/bounces":
            from .bounces import bounces_text
            reply = bounces_text(ctx)
        elif cmd == "/pulse":
            if arg.strip().lower() in ("on", "off"):
                db.kv_set("pulse_on", "1" if arg.strip().lower() == "on" else "0")
                reply = ("⏱ Hourly pulse on: one line an hour in the send window (silent if nothing happened)."
                         if arg.strip().lower() == "on" else "Hourly pulse off. Problems still come straight away.")
            else:
                reply = f"Hourly pulse is {'on' if pulse_on(ctx) else 'off'}. Send /pulse on or /pulse off."
        elif cmd == "/warm":
            from .report import warm_text
            text_, cards = warm_text(ctx)
            self.n.send(text_)
            for card, buttons in cards:
                self.n.send(card, buttons=buttons)
            return text_
        elif cmd == "/portal_done":
            try:
                from . import portals
                keys = [p.key for p in portals.PORTALS]
                if arg.strip().lower() in keys and portals.mark_done(ctx, arg.strip().lower()):
                    name = next(p.name for p in portals.PORTALS if p.key == arg.strip().lower())
                    reply = f"✅ {name}: marked as registered. I won't ask about it again."
                else:
                    reply = "Send it like: /portal_done " + (keys[0] if keys else "key") + "\nKeys: " + ", ".join(keys)
            except Exception as e:
                reply = f"Portals not available ({type(e).__name__})."
        elif cmd == "/dups":
            try:
                from .hygiene import summary as dup_summary
                reply = dup_summary(ctx, days=7)
            except Exception as e:
                reply = f"Duplicate summary not available ({type(e).__name__})."
        elif cmd == "/firm":
            from .report import firm_text
            reply = firm_text(ctx, arg)
        elif cmd == "/status":
            reply = status_text(ctx)
        elif cmd == "/today":
            from .report import daily_report
            caps = None
            try:
                from .outreach_mail import daily_caps
                caps = daily_caps(ctx)
            except Exception:
                pass
            try:
                health = json.loads(db.kv_get("last_health") or "{}") or None
            except ValueError:
                health = None
            reply = daily_report(ctx, health, caps, so_far=True)
        elif cmd == "/forms":
            reply = forms_text(ctx)
        elif cmd in ("/quote", "/won", "/lost", "/quotes"):     # IMP2d: Ray's own quotes -> win rate (never sent)
            from . import quotes as Q
            if cmd == "/quote":
                reply = Q.log_quote(db, arg)
            elif cmd == "/quotes":
                reply = Q.report(db)
            else:
                reply = Q.set_outcome(db, arg, cmd[1:])
        elif cmd == "/week":
            from .report import weekly_report
            reply = weekly_report(ctx)
        elif cmd == "/queue":
            text_, buttons = queue_text(ctx, kinds_out=FORM_KINDS)
            forms = db.all("SELECT * FROM ray_queue WHERE status='open' AND kind LIKE '%\\_form' ESCAPE '\\' "
                           "ORDER BY id")
            if forms:
                text_ = (text_ if buttons else "") + ("\n\n" if buttons else "") + \
                    f"Forms only you can send: {len(forms)}" + (" (first 5 below; /queue again for more)"
                                                                 if len(forms) > 5 else "")
            self.n.send(text_, buttons=buttons)
            for r in forms[:5]:
                t, b = form_item_html(ctx, r)
                self.n.send(t, buttons=b, html=True)
            return text_
        elif cmd == "/caps":
            try:
                from .outreach_mail import daily_caps
                caps = daily_caps(ctx)
                reply = "Today's email caps:\n" + "\n".join(f"{k}: {v}" for k, v in caps.items()) + \
                        f"\nTotal: {sum(caps.values())}"
            except Exception as e:  # module not ready / not configured
                reply = f"Caps not available yet ({type(e).__name__})."
            try:
                from .forms import forms_cap_today
                reply += f"\nForms today: {forms_cap_today(ctx)}"
            except Exception:
                pass
        elif cmd == "/stop":                  # TG1: several sites / company names at once, one line back each
            from .tg_lookups import stop as stop_items
            reply = stop_items(ctx, arg)
        elif cmd == "/replies":               # TG1: read-only
            from .tg_lookups import replies_text
            reply = replies_text(ctx)
        elif cmd == "/calls":                 # TG1: read-only; never a number or a person's name
            from .tg_lookups import calls_text
            try:
                reply = calls_text(ctx)
            except Exception as e:            # noqa: BLE001
                reply = f"AI-call summary not available ({type(e).__name__})."
        elif cmd == "/designvoices":          # VOICE-DESIGN: three bespoke Sarah voices to listen to (nothing saved)
            from .voice.design import design_previews
            try:
                reply = design_previews(ctx, self.n)
            except Exception as e:            # noqa: BLE001
                reply = f"🎙 Voice designs failed ({type(e).__name__})."
        elif cmd == "/voice" and arg.lower().startswith("design-"):   # VOICE-DESIGN: save the one Ray chose
            from .voice.design import save_design
            try:
                reply = save_design(ctx, arg.split("-", 1)[1])
            except Exception as e:            # noqa: BLE001
                reply = f"🎙 Couldn't save that design ({type(e).__name__})."
        elif cmd == "/voices":                # VOICE-SAMPLES: phone-line samples of each voice, Ray's chat only
            from .voice.samples import voices_command
            reply = voices_command(ctx)
        elif cmd == "/voice":                 # VOICE-SAMPLES: Ray picks the voice the samples played
            from .voice.samples import voice_command
            reply = voice_command(ctx, arg)
        elif cmd == "/decisions":             # DECIDE1: one message per open decision, Yes / No / Later buttons
            reply = self.send_decisions()
        elif cmd == "/help":
            reply = HELP
        elif cmd == "/approved":
            from .db import norm_domain
            from .outreach_mail.replies import cross_off_approved
            dom = norm_domain(arg)
            rows = db.all("SELECT id FROM firms WHERE domain=?", (dom,)) if dom else []
            if not dom:
                reply = "Send it like: /approved example.co.uk"
            else:
                for r in rows:
                    cross_off_approved(self.ctx, r["id"], "Ray: /approved")
                if not rows:
                    db.suppress("domain", dom, "approved ConstFix as contractor (Ray: /approved): no cold outreach", "approved")
                reply = f"✅ {dom} marked as approved us. No more cold emails or rotation forms to them."
        elif cmd == "/unapproved":
            from .db import norm_domain
            dom = norm_domain(arg)
            if not dom:
                reply = "Send it like: /unapproved example.co.uk"
            else:
                names = [r["name"].strip().lower() for r in db.all("SELECT name FROM firms WHERE domain=?", (dom,))]
                n = db.execute("DELETE FROM suppression WHERE source='approved' AND kind='domain' AND value=?",
                               (dom,)).rowcount
                for nm in names:     # only the rows /approved or an approval reply added; stops/DNC are never touched
                    n += db.execute("DELETE FROM suppression WHERE source='approved' AND kind='name' AND value=?",
                                    (nm,)).rowcount
                db.execute("UPDATE firms SET status='contacted', updated_at=datetime('now') "
                           "WHERE domain=? AND status='approved'", (dom,))
                db.log_event("unapproved", data={"domain": dom, "rows": n})
                reply = (f"↩️ {dom} is no longer marked as approved. Normal contact rules apply again."
                         if n else f"{dom} wasn't marked as approved.")
        elif cmd == "/budget":
            try:
                usd = ctx.budget.set_cap(float(arg.replace("$", "")))
                reply = f"Paid-data budget set to ${usd:.0f} a month."
            except ValueError:
                reply = f"Budget is ${ctx.budget.cap_usd:.0f} a month. Change it like: /budget 100"
        elif cmd in ("/golive", "/dryrun"):
            from .config import secrets_path
            live = cmd == "/golive"
            sp = secrets_path(ctx.settings.data_dir)
            lines = [l for l in (sp.read_text().splitlines() if sp.exists() else []) if not l.startswith("DRY_RUN=")]
            lines.append("DRY_RUN=" + ("0" if live else "1"))
            sp.write_text("\n".join(lines) + "\n")
            os.chmod(sp, 0o600)
            db.log_event("golive" if live else "dryrun")
            db.kv_set("golive_check_pending", json.dumps({"boot": BOOT, "at": ctx.now().isoformat()}) if live else "")
            reply = ("🚀 Going LIVE: restarting in about a minute. Emails and forms will really go out, within the caps."
                     if live else "Back to DRY RUN: restarting in about a minute. Nothing will really be sent.")
        elif cmd == "/spamcheck":
            db.kv_set("placement_force", "1")
            db.kv_set("placement_report_pending", "1")
            reply = "Spam check queued: test emails go out within a few minutes; I'll report where they land."
        elif cmd == "/mailcheck":
            try:
                from .deliverability import report_line, run_daily
                run_daily(ctx)
                reply = report_line(ctx)
            except Exception as e:
                reply = f"Mail check couldn't run ({type(e).__name__}). I'll try again at 07:15."
        elif cmd == "/hunter_on":
            db.kv_set("hunter_trial", "1")
            reply = "Hunter trial on (only used for firms whose site shows no email)."
        elif cmd == "/hunter_off":
            db.kv_set("hunter_trial", "0")
            reply = "Hunter trial off."
        elif cmd in ("/profile", "/registrations", "/regdoc", "/reg_done"):
            from .registrations.telegram import command as reg_command
            reply = reg_command(ctx, self.n, cmd, arg)
        elif cmd == "/assist":
            from .assist.telegram import command as assist_command
            reply = assist_command(ctx, arg)
        else:
            reply = HELP
        self.n.send(reply)
        return reply

    # ---------- confirm-before-applying controls ----------
    def _ask(self, question: str, action: str, **args) -> str:
        token = secrets.token_hex(4)
        self.ctx.db.kv_set(f"confirm:{token}", json.dumps({"action": action, "args": args,
                                                           "at": self.ctx.now().isoformat()}))
        self.n.send(question, buttons=[[("✅ Yes", f"cfm:{token}"), ("✖️ Cancel", f"cfx:{token}")]])
        return question

    def _confirmed(self, kind: str, token: str) -> str:
        db = self.ctx.db
        raw = db.kv_get(f"confirm:{token}")
        db.execute("DELETE FROM kv WHERE key=?", (f"confirm:{token}",))
        if not raw:
            return "That button has already been used."
        if kind == "cfx":
            return "Cancelled. Nothing changed."
        req = json.loads(raw)
        if self.ctx.now() - datetime.fromisoformat(req["at"]) > timedelta(minutes=CONFIRM_MINUTES):
            return f"That button is older than {CONFIRM_MINUTES} minutes. Send the command again."
        return self._apply(req["action"], req.get("args") or {})

    def _apply(self, action: str, args: dict) -> str:
        ctx, db = self.ctx, self.ctx.db
        if action == "pause_forms":
            db.kv_set("forms_paused", "1")
            db.log_event("forms_paused", source="telegram", data={"by": "Ray"})
            return "⏸ Contact forms paused. /resume_forms to restart."
        if action == "resume_forms":
            db.kv_set("forms_paused", "0")
            db.log_event("forms_resumed", source="telegram")
            return "▶️ Contact forms are back on."
        if action == "forms_cap":
            ctx.tunables.set(["forms", "per_day"], int(args["n"]), "Ray: /forms_cap")
            try:
                from .forms.caps import forms_cap_today
                eff = forms_cap_today(ctx)
            except Exception:
                eff = args["n"]
            return f"✅ Forms per day set to {args['n']}. Today's cap is now {eff}."
        if action == "source":
            name, on = args["name"], args["state"] == "on"
            cur = float(ctx.tunables.get("sources", name, default=0) or 0)
            if not on:
                if cur > 0:
                    db.kv_set(f"source_last:{name}", str(cur))
                ctx.tunables.set(["sources", name], 0, "Ray: /source off")
                return f"⏹ Lead source '{name}' is off."
            if cur > 0:
                return f"Lead source '{name}' is already on ({cur:g})."
            back = float(db.kv_get(f"source_last:{name}") or 0) or _file_weight(ctx, name) or 1.0
            ctx.tunables.set(["sources", name], back, "Ray: /source on")
            paid = name in ("places", "hunter") and ctx.budget.cap_usd <= 0
            return (f"▶️ Lead source '{name}' is on ({back:g})."
                    + (" It's a paid source and the budget is $0, so it won't spend anything." if paid else ""))
        return "Unknown action."

    def send_decisions(self) -> str:
        """/decisions and the digest's 'Answer decisions' button: each open decision as its own message with
        Yes / No / Later; returns the header line. A tap only records the answer (leadbot/decisions.py)."""
        from . import decisions
        for text, buttons in decisions.items(self.ctx):
            self.n.send(text, buttons=buttons)
        return decisions.header(self.ctx)

    def handle_decision(self, cq: dict) -> None:
        """A Yes / No / Later tap: recorded (kv + event) and the decision's message is edited to show the answer.
        Never changes a setting, a switch or a tunable."""
        from . import decisions
        text = decisions.handle(self.ctx, cq.get("data", ""))
        if not text:
            return
        msg = cq.get("message") or {}
        edit = getattr(self.n, "edit", None)
        if not (edit and edit((msg.get("chat") or {}).get("id"), msg.get("message_id"), text)):
            self.n.send(text)

    def handle_callback(self, data: str) -> None:
        ctx, db = self.ctx, self.ctx.db
        from .assist.telegram import handle_callback as assist_cb
        if assist_cb(ctx, self.n, data):
            return
        if data == "dec_list":                             # DECIDE1: the digest's 'Answer decisions' button
            self.n.send(self.send_decisions())
            return
        if data.startswith(("vcall_list:", "vcall_job:")):    # HUMAN-D2: Ray's taps on an AI-call alert
            from .voice.quality import mark
            self.n.send(mark(ctx, data))
            return
        if data.startswith("warm_"):                       # warm-lead buttons (leadbot/warm.py)
            from .warm import handle_callback as warm_cb
            self.n.send(warm_cb(ctx, data))
            return
        if data.startswith("send_draft:"):
            rid = int(data.split(":")[1])
            try:
                from .outreach_mail import send_draft_reply
                ok = send_draft_reply(ctx, rid)
                self.n.send("✉️ Reply sent." if ok else "Couldn't send that reply; it's still in sales@ Drafts.")
            except Exception as e:
                self.n.send(f"Couldn't send ({type(e).__name__}); the draft is in sales@ Drafts.")
        elif data.startswith("outcome:"):
            try:
                _, firm_id_s, outcome = data.split(":", 2)
                firm_id = int(firm_id_s)
            except ValueError:
                return
            if outcome not in OUTCOMES or not db.one("SELECT 1 FROM firms WHERE id=?", (firm_id,)):
                log.warning("ignored outcome button %r", data[:64])
                return
            db.execute("INSERT INTO outcomes(firm_id, outcome) VALUES (?,?)", (firm_id, outcome))
            db.log_event("outcome", firm_id=firm_id, data={"outcome": outcome})
            if outcome == "approved":
                from .outreach_mail.replies import cross_off_approved
                cross_off_approved(ctx, firm_id, "Ray: Approved button")
            self.n.send(f"Noted: {OUTCOMES[outcome]}.")
        elif data.startswith(("cfm:", "cfx:")):
            self.n.send(self._confirmed(data[:3], data[4:]))
        elif data == "prospects_ok":
            db.kv_set("prospects_ok", "1")
            db.execute("UPDATE ray_queue SET status='done' WHERE kind='prospect' AND status='open'")
            self.n.send("OK. The 30 prospects go out within your sales@ caps, after a last dedupe check each.")
        elif data.startswith(("qsent:", "qskip:", "qnofit:")):
            action, qid = data.split(":", 1)
            self.n.send(form_item_action(ctx, action, int(qid)))
        elif data.startswith("qdone:"):
            db.execute("UPDATE ray_queue SET status='done' WHERE id=?", (int(data.split(":")[1]),))
            self.n.send("Marked done.")


def _contacted_before(ctx, firm) -> bool:
    try:
        from .checker.gate import touches
        past, _ = touches(ctx, firm)
        return bool(past)
    except Exception:       # checker missing: plain database check
        return bool(ctx.db.one("SELECT 1 FROM messages WHERE firm_id=? AND status='sent'", (firm["id"],)) or
                    ctx.db.one("SELECT 1 FROM contact_history WHERE domain=? AND source!='forms_used:worked_not_sent'",
                               (firm["domain"],)))


def form_item_action(ctx, action: str, qid: int) -> str:
    """Ray's tap on a CAPTCHA / tick-box form item: qsent (he sent it), qskip (not this time), qnofit (never)."""
    db = ctx.db
    row = db.one("SELECT * FROM ray_queue WHERE id=?", (qid,))
    if row is None or not is_form_kind(row["kind"]):
        return "That item isn't in your queue any more."
    if row["status"] != "open":
        return f"#{qid} was already dealt with."
    firm = db.one("SELECT * FROM firms WHERE id=?", (row["firm_id"],)) if row["firm_id"] else None
    name = firm["name"] if firm else row["title"]
    now = ctx.now().astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    if action == "qsent":
        if firm is None:
            db.execute("UPDATE ray_queue SET status='done' WHERE id=?", (qid,))
            return "Marked done."
        kind = "rotation" if _contacted_before(ctx, firm) else "first"
        m = db.one("SELECT id FROM messages WHERE firm_id=? AND channel='form' AND status IN ('drafted','dry_run') "
                   "ORDER BY id DESC LIMIT 1", (firm["id"],))
        if m:
            db.execute("UPDATE messages SET status='sent', kind=?, sent_at=?, blocked_reason='submitted by Ray', "
                       "variant='ray', proof_level='unconfirmed', mailbox=COALESCE(mailbox, ?) WHERE id=?",
                       (kind, now, row["url"], m["id"]))          # BUG1: Ray's own send - no bot proof, never 'confirmed'
            mid = m["id"]
        else:
            mid = db.insert("INSERT INTO messages(firm_id, channel, kind, mailbox, body, variant, status, sent_at, "
                            "created_at, blocked_reason, proof_level) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                            (firm["id"], "form", kind, row["url"], _form_message_text(ctx, row) or "(sent by Ray)",
                             "ray", "sent", now, now, "submitted by Ray", "unconfirmed"))
        db.execute("UPDATE firms SET status='contacted', updated_at=datetime('now') WHERE id=? "
                   "AND status NOT IN ('dnc','approved','replied')", (firm["id"],))
        db.execute("UPDATE ray_queue SET status='done' WHERE id=?", (qid,))
        db.log_event("form_sent_by_ray", firm["id"], "telegram", {"queue_id": qid, "message_id": mid, "kind": kind,
                                                                  "note": "submitted by Ray"})
        return f"✅ Recorded: you sent the form to {name}. Next one in 2 weeks (rotation)."
    if action == "qskip":
        db.execute("UPDATE ray_queue SET status='done' WHERE id=?", (qid,))
        if firm is not None:
            db.kv_set(f"ray_skip:{firm['id']}", ctx.now().date().isoformat())
            db.log_event("form_skipped_by_ray", firm["id"], "telegram", {"queue_id": qid})
        return f"⏭ Skipped {name} this time. It comes back at the next rotation."
    if action == "qnofit":
        from .db import norm_domain
        dom = (firm["domain"] if firm else None) or (norm_domain(row["url"]) if row["url"] else None)
        if dom:
            db.suppress("domain", dom, "Ray: not a fit", "telegram")
        if firm is not None:
            db.execute("UPDATE firms SET status='dnc', updated_at=datetime('now') WHERE id=?", (firm["id"],))
            db.log_event("not_a_fit", firm["id"], "telegram", {"queue_id": qid})
        db.execute("UPDATE ray_queue SET status='done' WHERE id=?", (qid,))
        return f"🚫 {name} is off the list for good."
    return "Unknown action."


def release_skipped(ctx) -> int:
    """A first-time CAPTCHA firm Ray skipped has no send to count from, so the rotation would never bring it back:
    after forms.rotation_days, hand it back to the forms job (channel 'form'), which will queue it for Ray again."""
    db = ctx.db
    rot = int(ctx.limits.get("forms", "rotation_days", default=14))
    cutoff = (ctx.now().date() - timedelta(days=rot)).isoformat()
    n = 0
    for r in db.all("SELECT key, value FROM kv WHERE key LIKE 'ray_skip:%' AND value<=?", (cutoff,)):
        fid = int(r["key"].split(":", 1)[1])
        db.execute("UPDATE firms SET channel='form', updated_at=datetime('now') WHERE id=? AND channel='ray' "
                   "AND status='verified'", (fid,))
        db.execute("DELETE FROM kv WHERE key=?", (r["key"],))
        n += 1
    return n


def _file_weight(ctx, name: str) -> float:
    """The source's weight in config/tunable.yaml (the starting point), if it was on there."""
    try:
        import yaml
        return float(((yaml.safe_load(ctx.tunables.path.read_text()) or {}).get("sources") or {}).get(name) or 0)
    except Exception:
        return 0.0


def pulse_on(ctx) -> bool:
    """Ray asked for live updates (15 Dec): on unless he sent /pulse off."""
    return ctx.db.kv_get("pulse_on") != "0"
