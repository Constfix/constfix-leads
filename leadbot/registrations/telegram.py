"""Telegram: /profile (one-time questionnaire), /registrations (status list), /regdoc <id>, /reg_done <id>.

Hooks (telegram_bot.py):
    handle_update, before handle_command:  from .registrations.telegram import handle_text as reg_text
                                           if reg_text(self.ctx, self.n, text): return
    handle_command:  elif cmd in ("/profile", "/registrations", "/regdoc", "/reg_done"):
                         from .registrations.telegram import command as reg_command
                         reply = reg_command(ctx, self.n, cmd, arg)
"""
from __future__ import annotations

import json
from pathlib import Path

from .profile import QKEYS, QUESTIONS, missing_questions, save_answer, summary_lines
from .store import ensure_table

KV_PENDING = "profile_q_pending"


def _ask(db, key: str) -> str:
    q = next(x for x in QUESTIONS if x.key == key)
    db.kv_set(KV_PENDING, key)
    left = len(missing_questions(db))
    hint = f"\n({q.hint})" if q.hint else ""
    opt = " Reply 'skip' to leave it." if q.optional else ""
    return f"❓ {q.ask}{hint}{opt}\n{left} question{'s' if left != 1 else ''} left · /profile stop to pause"


def handle_text(ctx, notifier, text: str) -> bool:
    """A plain reply while a profile question is open = the answer. Commands are never taken as answers."""
    db = ctx.db
    key = db.kv_get(KV_PENDING)
    if not key or text.startswith("/"):
        return False
    ok, msg = save_answer(db, key, text)
    if not ok:
        notifier.send(f"⚠️ {msg} Try again, or /profile stop.")
        return True
    nxt = missing_questions(db)
    if nxt:
        notifier.send(f"✅ {msg}\n\n" + _ask(db, nxt[0].key))
    else:
        db.kv_set(KV_PENDING, "")
        notifier.send("✅ Profile complete. Registration forms will use it from now on.\n\n" + "\n".join(summary_lines(db)))
    return True


def profile_command(ctx, arg: str) -> str:
    db = ctx.db
    a = (arg or "").strip().lower()
    if a == "stop":
        db.kv_set(KV_PENDING, "")
        return "⏸ Questions paused. Send /profile to carry on."
    if a in QKEYS:
        return _ask(db, a)
    miss = missing_questions(db)
    head = "\n".join(summary_lines(db))
    if not miss:
        db.kv_set(KV_PENDING, "")
        return head + "\n\nChange an answer: /profile " + " | ".join(QKEYS[:4]) + " …"
    return head + "\n\n" + _ask(db, miss[0].key)


def registrations_text(ctx) -> str:
    db = ctx.db
    ensure_table(db)
    rows = db.all("SELECT r.id, r.status, r.kind, r.detail, r.url, r.left_json, r.updated_at, f.name "
                  "FROM registrations r JOIN firms f ON f.id=r.firm_id ORDER BY r.updated_at DESC LIMIT 200")
    hint = _job_keys_hint(ctx)
    if not rows:
        return "🏗 Supplier registrations: none found yet. The bot looks on firms' sites twice a day." + hint
    sent = [r for r in rows if r["status"] in ("sent", "unconfirmed")]
    wait = [r for r in rows if r["status"] in ("waiting_ray", "prepared")]
    found = [r for r in rows if r["status"] == "found"]
    lines = [f"🏗 Supplier registrations: {len(sent)} sent · {len(wait)} waiting for you · {len(found)} found, not started"]
    if wait:
        lines.append("\nWAITING FOR YOU")
        for r in wait[:10]:
            left = [x.get("label") or "box" for x in json.loads(r["left_json"] or "[]")][:4]
            extra = f" · /regdoc {r['id']}" if r["status"] == "prepared" and r["kind"] == "document" else ""
            lines.append(f"• #{r['id']} {r['name']}: {(r['detail'] or '')[:90]}" + (f" · you fill: {', '.join(left)}"
                                                                                  if left else "") + extra)
            lines.append(f"  {r['url']}")
        lines.append("Done one? /reg_done <#>")
    if sent:
        lines.append("\nSENT BY THE BOT")
        lines += [f"• {r['name']} ({'✅' if r['status'] == 'sent' else '🟡 no thank-you'}) {r['updated_at'][:10]}"
                  for r in sent[:8]]
    if found:
        lines.append("\nFOUND, NOT STARTED: " + "; ".join(r["name"] for r in found[:8]) + (" …" if len(found) > 8 else ""))
    return "\n".join(lines) + hint


def _job_keys_hint(ctx) -> str:
    """Agent 5: Fixflo job-ad leads stay off until Ray adds a free key (settings page)."""
    s = ctx.settings
    missing = [label for label, ok in (
        ("Reed: reed.co.uk/developers/jobseeker (register; key by email) -> REED_API_KEY",
         bool(getattr(s, "reed_key", None))),
        ("Adzuna: developer.adzuna.com (sign up; dashboard) -> ADZUNA_APP_ID + ADZUNA_APP_KEY",
         bool(getattr(s, "adzuna_app_id", None) and getattr(s, "adzuna_app_key", None)))) if not ok]
    if not missing:
        return ""
    return ("\n\n🔑 Fixflo job-ad leads are off until you add a free key on the settings page:\n• "
            + "\n• ".join(missing))


def send_document(notifier, path: str, caption: str) -> bool:
    try:
        with open(path, "rb") as fh:
            r = notifier.client.post(f"{notifier.base}/sendDocument", data={"chat_id": str(notifier.owner),
                                                                            "caption": caption[:900]},
                                     files={"document": (Path(path).name, fh)}, timeout=60)
        return r.status_code == 200
    except Exception:
        return False


def command(ctx, notifier, cmd: str, arg: str) -> str:
    db = ctx.db
    if cmd == "/profile":
        return profile_command(ctx, arg)
    if cmd == "/registrations":
        return registrations_text(ctx)
    ensure_table(db)
    try:
        rid = int((arg or "").strip().lstrip("#"))
    except ValueError:
        return f"Send {cmd} <number> (from /registrations)."
    r = db.one("SELECT r.*, f.name FROM registrations r JOIN firms f ON f.id=r.firm_id WHERE r.id=?", (rid,))
    if r is None:
        return "No such registration."
    if cmd == "/regdoc":
        if not r["file_path"] or not Path(r["file_path"]).is_file():
            return "No prepared document for that one."
        ok = send_document(notifier, r["file_path"], f"{r['name']}: filled copy. Check it, add bank details / "
                                                     "signature yourself, then send it.")
        return "📎 Sent above." if ok else f"Couldn't send the file. It's on the server: {r['file_path']}"
    if cmd == "/reg_done":
        db.execute("UPDATE registrations SET status='done', detail='Ray finished it', updated_at=datetime('now') "
                   "WHERE id=?", (rid,))
        db.execute("UPDATE ray_queue SET status='done' WHERE kind='registration' AND firm_id=? AND status='open'",
                   (r["firm_id"],))
        db.log_event("registration_done_by_ray", r["firm_id"], "registrations", {"reg": rid})
        return f"✅ {r['name']}: marked as done."
    return "Unknown command."
