"""📮 'Send by hand': forms the bot must not send itself, for Ray to send from his phone (Ray, 16 Dec 00:13).

Their firewall / anti-spam turned the bot away (a 403 block, a block page), or their own mail is broken, or a fresh
page was refused again. The bot never tries to get round any of that (no other IP, user agent or fingerprint, no
retries meant to slip past a block) and moves nobody to email on its own (sales@ SMTP load). Instead the firm goes
on this list: firm name, form link, the ready message to copy, and why the bot couldn't send it.

- at most forms.by_hand_per_day (30) a day, best firms first (firms.score)
- Ray taps 'Sent' (Mini App 'Send by hand' card, or /assist hand in Telegram): the queue item is done, the send is
  recorded as a form contact (messages.variant 'by_hand', which never counts toward the bot's daily forms cap)
- 'Skip' drops it; nothing is ever sent automatically

Items live in ray_queue (kind 'form_by_hand'); detail is JSON {why, message_id, emails}.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from ..proof_words import dedupe_reason

KIND = "form_by_hand"
DEFAULT_PER_DAY = 30


def _rows(conn, sql: str, params=()) -> list:
    return list(conn.execute(sql, tuple(params)).fetchall())


def enabled(limits) -> bool:
    """forms.by_hand_list. Ray (16 Dec 04:04 Tbilisi): OFF live - "i never asked for this". Off: nothing is added,
    the list is empty, open items are closed by close_open(). Missing key (older test stubs) = on."""
    try:
        v = limits.get("forms", "by_hand_list", default=True) if limits is not None else True
    except (TypeError, AttributeError):
        return True
    if isinstance(v, str):
        return v.strip().lower() not in ("false", "no", "off", "0", "")
    return bool(v)


def per_day(limits) -> int:
    try:
        v = limits.get("forms", "by_hand_per_day", default=DEFAULT_PER_DAY) if limits else None
        return max(0, int(DEFAULT_PER_DAY if v is None else v))       # 0 now means 0 (was turned back into 30)
    except (TypeError, ValueError, AttributeError):
        return DEFAULT_PER_DAY


def _uk_day_start_utc(now: datetime) -> str:
    from leadbot.context import UK
    local = (now.astimezone(UK) if now.tzinfo else now.replace(tzinfo=UK)).replace(hour=0, minute=0, second=0,
                                                                                 microsecond=0)
    return local.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def add(ctx, firm, why: str, url: str | None, message_id: int | None, emails=()) -> int:
    """Put a firm on Ray's 'send by hand' list (once: an open item for the firm is kept, its reason updated)."""
    if not enabled(getattr(ctx, "limits", None)):
        ctx.db.log_event("form_by_hand_off", firm["id"], "forms", {"why": (why or "")[:120]})
        return 0
    why = dedupe_reason(why)                       # BUG 16 Dec: never the same phrase twice in Ray's list
    d = {"why": why[:240], "message_id": message_id, "emails": list(emails)[:3]}
    old = ctx.db.one("SELECT id, detail FROM ray_queue WHERE kind=? AND firm_id=? AND status='open'", (KIND, firm["id"]))
    if old:
        try:
            prev = json.loads(old["detail"] or "{}")
        except ValueError:
            prev = {}
        d = {"why": d["why"], "message_id": message_id or prev.get("message_id"),
             "emails": d["emails"] or prev.get("emails") or []}
        ctx.db.execute("UPDATE ray_queue SET detail=?, url=COALESCE(?, url) WHERE id=?", (json.dumps(d), url, old["id"]))
        return old["id"]
    detail = json.dumps(d)
    qid = ctx.db.insert("INSERT INTO ray_queue(kind, firm_id, title, detail, url) VALUES (?,?,?,?,?)",
                        (KIND, firm["id"], f"Send by hand: {firm['name']}", detail, url))
    ctx.db.log_event("form_by_hand_added", firm["id"], "forms", {"why": why[:120], "queue_id": qid})
    return qid


def done_today(conn, now: datetime) -> int:
    """Items Ray dealt with (sent or skipped) since UK midnight."""
    since = _uk_day_start_utc(now)
    return int(_rows(conn, "SELECT COUNT(*) AS n FROM events WHERE type IN ('form_sent_by_hand','form_by_hand_skipped') "
                           "AND ts >= ?", (since,))[0]["n"] or 0)


def todays(conn, limits, now: datetime) -> dict:
    """{'items': [...], 'waiting': all open, 'cap': per day, 'done_today': n}. Items: best firms first, at most what is
    left of today's cap. Read-only: works on the dashboard's read-only connection too."""
    if not enabled(limits):
        return {"items": [], "waiting": 0, "cap": 0, "done_today": 0, "off": True}
    cap = per_day(limits)
    left = max(0, cap - done_today(conn, now))
    rows = _rows(conn, "SELECT q.id, q.firm_id, q.detail, q.url, q.created_at, f.name, f.score, f.domain "
                       "FROM ray_queue q LEFT JOIN firms f ON f.id=q.firm_id WHERE q.kind=? AND q.status='open' "
                       "ORDER BY f.score IS NULL, f.score DESC, q.id", (KIND,))
    items = []
    for r in rows[:left]:
        try:
            d = json.loads(r["detail"] or "{}")
        except ValueError:
            d = {}
        body = None
        if d.get("message_id"):
            m = _rows(conn, "SELECT body FROM messages WHERE id=?", (int(d["message_id"]),))
            body = m[0]["body"] if m else None
        items.append({"id": r["id"], "firm_id": r["firm_id"], "firm": r["name"] or "?", "url": r["url"] or "",
                      "why": dedupe_reason(d.get("why")), "message": body or "", "emails": d.get("emails") or [],
                      "added": r["created_at"]})
    return {"items": items, "waiting": len(rows), "cap": cap, "done_today": cap - left}


def mark(ctx, qid: int, sent: bool) -> dict:
    """Ray tapped 'Sent' (sent=True) or 'Skip'. Sent: recorded as a form contact he made by hand. Never sends."""
    q = ctx.db.one("SELECT * FROM ray_queue WHERE id=? AND kind=?", (int(qid), KIND))
    if q is None:
        return {"ok": False, "error": "Not on the list any more."}
    if q["status"] != "open":
        return {"ok": True, "already": q["status"]}
    ctx.db.execute("UPDATE ray_queue SET status=? WHERE id=? AND status='open'", ("done" if sent else "dismissed", q["id"]))
    try:
        d = json.loads(q["detail"] or "{}")
    except ValueError:
        d = {}
    fid = q["firm_id"]
    if sent and fid:
        body = ctx.db.scalar("SELECT body FROM messages WHERE id=?", (d.get("message_id"),)) if d.get("message_id") else None
        now = ctx.now().astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at, mailbox, variant, blocked_reason, "
                      "proof_level) VALUES (?,?,?,?,?,?,?,?,?,?)",           # BUG1: no bot proof -> never 'confirmed'
                      (fid, "form", "first", body or "(sent by hand by Ray)", "sent", now, q["url"], "by_hand",
                       "sent by hand by Ray", "unconfirmed"))
        ctx.db.execute("UPDATE firms SET status='contacted', updated_at=datetime('now') WHERE id=? "
                       "AND status IN ('verified','checking','found')", (fid,))
        ctx.db.log_event("form_sent_by_hand", fid, "forms", {"queue_id": q["id"]})
    else:
        ctx.db.log_event("form_by_hand_skipped", fid, "forms", {"queue_id": q["id"]})
    return {"ok": True, "status": "done" if sent else "dismissed"}


def summary_line(ctx) -> str | None:
    t = todays(ctx.db.conn, ctx.limits, ctx.now())
    if not t["waiting"]:
        return None
    return (f"📮 {t['waiting']} form{'s' if t['waiting'] != 1 else ''} to send by hand "
            f"({len(t['items'])} for today) – /assist hand")


def expire_old(ctx, days: int = 14) -> int:
    """Open items older than `days` are dismissed (the firm stays as it is). Kept, never deleted."""
    cut = (ctx.now().astimezone(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    return ctx.db.execute("UPDATE ray_queue SET status='dismissed' WHERE kind=? AND status='open' AND created_at < ?",
                          (KIND, cut)).rowcount


def close_open(ctx) -> int:
    """List switched off (forms.by_hand_list false): open items are closed ('dismissed' - kept, never deleted) and
    their firms, parked on channel 'ray' for the list, are marked 'form doesn't work' (channel 'none'). -> items."""
    if enabled(getattr(ctx, "limits", None)):
        return 0
    rows = ctx.db.all("SELECT id, firm_id FROM ray_queue WHERE kind=? AND status='open'", (KIND,))
    for r in rows:
        ctx.db.execute("UPDATE ray_queue SET status='dismissed' WHERE id=? AND status='open'", (r["id"],))
        if r["firm_id"]:
            ctx.db.execute("UPDATE firms SET channel='none', updated_at=datetime('now') WHERE id=? AND channel='ray'",
                           (r["firm_id"],))
    if rows:
        ctx.db.log_event("form_by_hand_closed", source="forms", data={"items": len(rows), "why": "list switched off"})
    return len(rows)
