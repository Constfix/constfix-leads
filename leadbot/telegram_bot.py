"""Telegram control bot (Bot API over HTTPS long polling). Only Ray's chat is obeyed.

Ownership: Ray sends `/start <claim code>` once (code is in the server's .env as TELEGRAM_CLAIM_CODE),
or TELEGRAM_OWNER_ID is set. Everyone else is ignored.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any

import httpx

from .context import Notifier
from .report import forms_text, queue_text, status_text

log = logging.getLogger("leadbot.telegram")

HELP = """Commands:
/status - what the bot is doing
/today - today's numbers so far
/forms - today's forms, the last 5 sent, the next rotation batch
/queue - things only you can do
/caps - today's sending caps
/pause - stop everything (within a minute)
/resume - start again
/resume_forms - restart forms after complaints
/stop domain.co.uk - never contact this firm again
/approved domain.co.uk - they approved us: cross them off cold emails and form rotation
/unapproved domain.co.uk - undo a mistaken /approved
/budget 100 - monthly cap for paid data in USD
/hunter_on, /hunter_off - start/stop the Hunter trial
/spamcheck - send spam-check test emails now
/golive - start really sending (after the dry run looks right)
/dryrun - back to dry run (nothing really sent)"""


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

    def send(self, text: str, **kw) -> None:
        super().send(text, **kw)
        chat = kw.get("chat_id") or self.owner
        if not chat:
            log.warning("no Telegram owner yet; message kept in log only")
            return
        payload: dict[str, Any] = {"chat_id": chat, "text": text[:4000], "disable_web_page_preview": True}
        kb = self._keyboard(kw.get("buttons"))
        if kb:
            payload["reply_markup"] = kb
        try:
            self.client.post(f"{self.base}/sendMessage", json=payload)
            if kw.get("photo"):
                with open(kw["photo"], "rb") as fh:
                    self.client.post(f"{self.base}/sendPhoto", data={"chat_id": chat}, files={"photo": fh})
        except httpx.HTTPError as e:
            log.error("telegram send failed: %s", type(e).__name__)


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

    def loop(self):
        while not self._stop.is_set():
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
        if "callback_query" in upd:
            cq = upd["callback_query"]
            if cq["from"]["id"] != self.n.owner:
                return
            self.handle_callback(cq.get("data", ""))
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
                self.n.send("✅ You're now the owner of ConstFix Leads.\n\n" + HELP, chat_id=chat)
                self.ctx.db.log_event("telegram_owner_set")
            elif user == self.n.owner:
                self.n.send(HELP)
            return
        if user != self.n.owner:
            return   # ignore everyone else, silently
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
            db.kv_set("forms_paused", "0")
            db.log_event("forms_resumed")
            reply = "Forms are back on (at half volume today)."
        elif cmd == "/status":
            reply = status_text(ctx)
        elif cmd == "/today":
            import json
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
        elif cmd == "/queue":
            text_, buttons = queue_text(ctx)
            self.n.send(text_, buttons=buttons)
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
        elif cmd == "/stop":
            from .db import norm_domain
            dom = norm_domain(arg)
            if not dom:
                reply = "Send it like: /stop example.co.uk"
            else:
                db.suppress("domain", dom, "Ray: /stop", "telegram")
                db.execute("UPDATE firms SET status='dnc', updated_at=datetime('now') WHERE domain=?", (dom,))
                reply = f"🚫 {dom} is on the do-not-contact list for good."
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
            reply = ("🚀 Going LIVE: restarting in about a minute. Emails and forms will really go out, within the caps."
                     if live else "Back to DRY RUN: restarting in about a minute. Nothing will really be sent.")
        elif cmd == "/spamcheck":
            db.kv_set("placement_force", "1")
            db.kv_set("placement_report_pending", "1")
            reply = "Spam check queued: test emails go out within a few minutes; I'll report where they land."
        elif cmd == "/hunter_on":
            db.kv_set("hunter_trial", "1")
            reply = "Hunter trial on (only used for firms whose site shows no email)."
        elif cmd == "/hunter_off":
            db.kv_set("hunter_trial", "0")
            reply = "Hunter trial off."
        else:
            reply = HELP
        self.n.send(reply)
        return reply

    def handle_callback(self, data: str) -> None:
        ctx, db = self.ctx, self.ctx.db
        if data.startswith("send_draft:"):
            rid = int(data.split(":")[1])
            try:
                from .outreach_mail import send_draft_reply
                ok = send_draft_reply(ctx, rid)
                self.n.send("✉️ Reply sent." if ok else "Couldn't send that reply; it's still in sales@ Drafts.")
            except Exception as e:
                self.n.send(f"Couldn't send ({type(e).__name__}); the draft is in sales@ Drafts.")
        elif data.startswith("outcome:"):
            _, firm_id, outcome = data.split(":", 2)
            db.execute("INSERT INTO outcomes(firm_id, outcome) VALUES (?,?)", (int(firm_id), outcome))
            db.log_event("outcome", firm_id=int(firm_id), data={"outcome": outcome})
            self.n.send(f"Noted: {outcome}.")
        elif data == "prospects_ok":
            db.kv_set("prospects_ok", "1")
            db.execute("UPDATE ray_queue SET status='done' WHERE kind='prospect' AND status='open'")
            self.n.send("OK. The 30 prospects go out within your sales@ caps, after a last dedupe check each.")
        elif data.startswith("qdone:"):
            db.execute("UPDATE ray_queue SET status='done' WHERE id=?", (int(data.split(":")[1]),))
            self.n.send("Marked done.")
