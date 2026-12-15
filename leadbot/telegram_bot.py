"""Telegram control bot (Bot API over HTTPS long polling). Only Ray's chat is obeyed.

Ownership: Ray sends `/start <claim code>` once (code is in the server's .env as TELEGRAM_CLAIM_CODE),
or TELEGRAM_OWNER_ID is set. Everyone else is ignored.
"""
from __future__ import annotations

import html
import logging
import os
import threading
import time
from datetime import timedelta, timezone
from typing import Any

import httpx

from .context import Notifier
from .report import forms_text, queue_text, status_text

log = logging.getLogger("leadbot.telegram")

HELP = """Commands:
/status - what the bot is doing
/today - today's numbers so far
/forms - today's forms, the last 5 sent, the next rotation batch
/week - the last 7 days (also sent Mondays 08:00)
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
/mailcheck - check SPF, DKIM, DMARC and blocklists for our email now
/golive - start really sending (after the dry run looks right)
/dryrun - back to dry run (nothing really sent)"""


MAX_MSG = 4000            # under Telegram's 4096, with room to spare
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

    def send(self, text: str, **kw) -> None:
        super().send(text, **kw)
        chat = kw.get("chat_id") or self.owner
        if not chat:
            log.warning("no Telegram owner yet; message kept in log only")
            return
        # Telegram's limit is 4096 characters: HTML messages are built short (see form_item_html); plain text is
        # split on line breaks, buttons go on the last part.
        parts = [text[:MAX_MSG]] if kw.get("html") else split_text(text)
        kb = self._keyboard(kw.get("buttons"))
        try:
            for i, part in enumerate(parts):
                payload: dict[str, Any] = {"chat_id": chat, "text": part, "disable_web_page_preview": True}
                if kw.get("html"):
                    payload["parse_mode"] = "HTML"
                if kb and i == len(parts) - 1:
                    payload["reply_markup"] = kb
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

    def tick(self) -> None:
        """Every poll cycle: push newly queued CAPTCHA / tick-box forms to Ray (with buttons)."""
        if not self.n.owner:
            return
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
                                f"{MAX_PUSH_PER_DAY} a day one by one).")
                continue
            text, buttons = form_item_html(self.ctx, r)
            self.n.send(text, buttons=buttons, html=True)
            pushed += 1
            db.kv_set(key, str(pushed))
        release_skipped(self.ctx)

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
            db.execute("UPDATE messages SET status='sent', kind=?, sent_at=?, blocked_reason=NULL, variant='ray', "
                       "mailbox=COALESCE(mailbox, ?) WHERE id=?", (kind, now, row["url"], m["id"]))
            mid = m["id"]
        else:
            mid = db.insert("INSERT INTO messages(firm_id, channel, kind, mailbox, body, variant, status, sent_at, "
                            "created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                            (firm["id"], "form", kind, row["url"], _form_message_text(ctx, row) or "(sent by Ray)",
                             "ray", "sent", now, now))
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
