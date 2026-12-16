"""Live tab: what the bot is doing right now, newest first (read-only, never cached).

Light queries only, each with a time filter on an indexed column and a LIMIT:
- messages(status, sent_at) / messages(status, created_at): forms and emails sent (dry run: filled)
- replies(received_at): replies received (automatic ones greyed)
- events(type, ts): firm verified, crossed off (approved / asked to stop / complaint), pauses and resumes,
  go-live / dry run, spam-check alarms, mailbox stopped/restarted
- placement_tests (a few rows a day): spam-check results
plus today's big counters: forms sent / target and emails sent / cap.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from ..proof_words import OLD_UNCONF
from ..report import UNCONF_SQL

OLD_UNCONF_SQL = " OR ".join(f"COALESCE(blocked_reason,'') LIKE '{x}%'" for x in OLD_UNCONF)

UK = ZoneInfo("Europe/London")
MAX_ITEMS = 60
WINDOW_HOURS = 24
AUTO_REPLY = ("autoack", "newsletter", "ooo", "bounce")
REPLY_WORDS = {"approved": ("✅", "approved us"), "job": ("🔧", "job request"), "interested": ("💬", "interested"),
               "price": ("💷", "asked about price"), "certs": ("📄", "asked for certificates"),
               "call": ("📞", "asked for a call"), "keep_on_file": ("🗂️", "will keep us on file"),
               "question": ("❓", "asked a question"), "other": ("💬", "replied"), "stop": ("🚫", "asked us to stop"),
               "complaint": ("⛔", "complained"), "autoack": ("🤖", "automatic reply"),
               "newsletter": ("🤖", "newsletter"), "ooo": ("🤖", "out of office"), "bounce": ("↩️", "email bounced")}
EVENT_TYPES = ("verified", "approved", "opt_out", "form_complaint", "paused", "resumed", "forms_paused",
               "forms_resumed", "golive", "dryrun", "placement_spam", "mailbox_stopped", "mailbox_restarted",
               "unapproved")
UNCONFIRMED = ("sent_unconfirmed",)    # blocked_reason prefix on a 'sent' form row (report.py UNCONF_SQL)


def _utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _uk(utc: str | None) -> datetime | None:
    try:
        return datetime.strptime(utc[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone(UK)
    except (TypeError, ValueError):
        return None


def _day_start(now: datetime) -> str:
    return _utc(now.replace(hour=0, minute=0, second=0, microsecond=0))


def _site(website: str | None, domain: str | None) -> str:
    if (website or "").startswith(("https://", "http://")):
        return website
    return f"https://{domain}/" if domain else ""


def _mask(addr: str | None) -> str:
    if not addr or "@" not in addr:
        return addr or ""
    a, d = addr.split("@", 1)
    return f"{a[:3]}***@{d}"


def _lim(limits: dict, *keys, default=None):
    v = limits
    for k in keys:
        if not isinstance(v, dict) or k not in v:
            return default
        v = v[k]
    return v


def proof_cols(conn) -> str:
    from .data import proof_cols as pc
    return pc(conn)


def proof_info(r, data_dir: Path | None) -> dict:
    from .data import proof_info as pi
    return pi(r, data_dir)


def _shot_ok(path: str | None, data_dir: Path | None) -> bool:
    if not path or data_dir is None:
        return False
    from .data import safe_shot
    return safe_shot(path, data_dir) is not None


def _item(t: str, icon: str, text: str, sub: str = "", *, kind: str, grey: bool = False, **extra) -> dict:
    return {"t": t, "icon": icon, "text": text, "sub": sub, "kind": kind, "grey": grey, **extra}


def counters(conn, limits: dict, now: datetime, dry_run: bool) -> dict:
    a = _day_start(now)
    target = int(_lim(limits, "forms", "start_per_day", default=250))
    try:                                   # APP1: a complaint halves today's cap (forms/caps.py), as Today shows
        r = conn.execute("SELECT value FROM kv WHERE key='forms_cap_halved_on'").fetchone()
        halved = bool(r) and r[0] == now.date().isoformat()
    except sqlite3.Error:
        halved = False
    target = target // 2 if halved else target
    if dry_run:
        forms = conn.execute("SELECT COUNT(*) FROM messages WHERE status='dry_run' AND created_at>=? "
                             "AND channel='form'", (a,)).fetchone()[0]
        emails = conn.execute("SELECT COUNT(*) FROM messages WHERE status='dry_run' AND created_at>=? "
                              "AND channel='email'", (a,)).fetchone()[0]
    else:
        r = conn.execute(f"SELECT COUNT(*), SUM(CASE WHEN {UNCONF_SQL} THEN 1 ELSE 0 END) FROM messages "
                         "WHERE status='sent' AND sent_at>=? AND channel='form'", (a,)).fetchone()
        forms, unconfirmed = int(r[0] or 0), int(r[1] or 0)
        old = conn.execute(f"SELECT COUNT(*) FROM messages WHERE status='failed' AND sent_at>=? AND channel='form' "
                           f"AND ({OLD_UNCONF_SQL})", (a,)).fetchone()[0]      # older builds' 'probably sent'
        forms, unconfirmed = forms + old, unconfirmed + old
        from leadbot.proof_words import side as _side          # Ray: red = only what the bot got wrong
        reasons = [x[0] for x in conn.execute("SELECT blocked_reason FROM messages WHERE status='failed' AND channel='form' "
                                              f"AND created_at>=? AND NOT ({OLD_UNCONF_SQL})", (a,)).fetchall()]
        failed = sum(1 for x in reasons if _side(x) == "ours")
        failed_all = len(reasons)
        emails = conn.execute("SELECT COUNT(*) FROM messages WHERE status='sent' AND sent_at>=? AND channel='email' "
                              "AND kind IN ('first','followup','rotation','prospect')", (a,)).fetchone()[0]
    per_wd = _lim(limits, "email", "sales_mailbox", "per_weekday", default={}) or {}
    cap = int(per_wd.get(now.weekday(), per_wd.get(str(now.weekday()), 0)) or 0)
    try:
        cap += int(conn.execute("SELECT COALESCE(SUM(daily_cap),0) FROM mailboxes WHERE kind='outreach' "
                                "AND state!='stopped'").fetchone()[0] or 0)
    except sqlite3.Error:
        pass
    days = _lim(limits, "send_window", "days", default=[0, 1, 2, 3, 4]) or []
    start = _lim(limits, "send_window", "start", default="08:00") or "08:00"
    end = _lim(limits, "send_window", "end", default="17:30") or "17:30"
    hm = now.strftime("%H:%M")
    ew = _lim(limits, "email", "cold_window") or {}          # IMP4: Ray's cold-email window (08:00-12:00 weekdays)
    e_start, e_end = ew.get("start") or start, ew.get("end") or end
    e_days = list(ew.get("days") or days)
    email_open = now.weekday() in e_days and e_start <= hm < e_end
    window_open = now.weekday() in days and start <= hm < end
    # APP1: forms keep their own hours (forms.window, 24/7 since 15 Dec), as on the Forms tab. The Live line said
    # 'Sending window 08:00-17:30: closed now' in the evening while forms were going out.
    fw = _lim(limits, "forms", "window", default=None)
    fw = fw if isinstance(fw, dict) and fw else {"days": days, "start": start, "end": end}
    f_days, f_start, f_end = list(fw.get("days", days) or []), str(fw.get("start") or start), str(fw.get("end") or end)
    forms_open = now.weekday() in f_days and f_start <= hm < f_end
    forms_window = "round the clock" if (f_start, f_end) == ("00:00", "24:00") and len(set(f_days)) == 7 \
        else f"{f_start}–{f_end} {_days_words(f_days)}"
    try:            # IMP4: big block managers waiting in the email lane (firms.big_blocks >= the limit)
        need = int(_lim(limits, "email", "big_manager_min_blocks", default=20) or 20)
        big_lane = int(conn.execute("SELECT COUNT(*) FROM firms WHERE channel='email' AND status IN "
                                    "('verified','contacted') AND COALESCE(big_blocks,0) >= ?", (need,)).fetchone()[0])
    except sqlite3.Error:
        big_lane = 0
    try:            # Ray 03:34: Fixflo / Dwellant users in the email lane (not counted again if also big managers)
        pv = _lim(limits, "email", "portal_users_to_email", default=None)
        portals = ["fixflo", "dwellant"] if pv is None else list(pv)
        ph = ",".join("?" * len(portals))
        portal_lane = 0 if not portals else int(conn.execute(
            "SELECT COUNT(DISTINCT f.id) FROM firms f JOIN firm_portals p ON p.firm_id=f.id "
            f"WHERE p.portal IN ({ph}) AND f.channel='email' AND f.status IN ('verified','contacted') "
            "AND COALESCE(f.big_blocks,0) < ?", (*portals, need)).fetchone()[0])
    except (sqlite3.Error, UnboundLocalError):
        portal_lane = 0
    if dry_run:
        unconfirmed = failed = failed_all = 0
        tried = int(forms)
    else:                          # LEAD3: the same count as the attempts ceiling (forms/clicks.py)
        from leadbot.forms.clicks import clicks_between
        try:
            tried = clicks_between(conn, a, _day_start(now + timedelta(days=1)))
        except sqlite3.Error:
            tried = int(forms) + int(failed_all)
    return {"forms": int(forms), "forms_target": target, "forms_halved": halved, "forms_confirmed": int(forms) - unconfirmed,
            "forms_tried": tried,          # Ray 02:41: '500 accepted / N tried' - every real Send click (LEAD3)
            "forms_unconfirmed": unconfirmed, "forms_failed": int(failed), "emails": int(emails), "emails_cap": cap,
            "window_open": window_open, "window": f"{start}–{end}", "dry_run": dry_run, "big_managers_email": big_lane,
            "portal_users_email": portal_lane,
            "email_window": f"{e_start}–{e_end}", "email_window_open": email_open, "email_days": _days_words(e_days),
            "forms_open": forms_open, "forms_window": forms_window}


def _days_words(days) -> str:
    """'on weekdays' / 'every day' / 'on Mon, Tue, Sat' (Ray can change the email days in Settings)."""
    try:
        d = sorted({int(x) for x in days})
    except (TypeError, ValueError):
        return ""
    if d == [0, 1, 2, 3, 4]:
        return "on weekdays"
    if d == list(range(7)):
        return "every day"
    names = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    return "on " + ", ".join(names[i] for i in d if 0 <= i <= 6)


def feed(conn, limits: dict, now: datetime, dry_run: bool, data_dir: Path | None = None,
         hours: int = WINDOW_HOURS, limit: int = MAX_ITEMS) -> list[dict]:
    since = _utc(now - timedelta(hours=hours))
    items: list[dict] = []
    # forms and emails we sent (dry run: what would have gone)
    if dry_run:
        msgs = conn.execute(
            "SELECT m.id, m.channel, m.kind, m.status, m.blocked_reason, m.subject, m.screenshot_path, m.created_at AS t, "
            "f.name, f.domain, f.website FROM messages m JOIN firms f ON f.id=m.firm_id "
            "WHERE m.status='dry_run' AND m.created_at>=? ORDER BY m.created_at DESC LIMIT ?", (since, limit)).fetchall()
    else:
        pc = proof_cols(conn)
        msgs = conn.execute(
            "SELECT m.id, m.channel, m.kind, m.status, m.blocked_reason, m.subject, m.screenshot_path, "
            f"COALESCE(m.sent_at, m.created_at) AS t, {pc}, f.name, f.domain, f.website FROM messages m "
            "JOIN firms f ON f.id=m.firm_id WHERE (m.status='sent' AND m.sent_at>=?) OR "
            "(m.status='failed' AND m.channel='form' AND COALESCE(m.sent_at, m.created_at)>=?) ORDER BY t DESC LIMIT ?",
            (since, since, limit)).fetchall()
    for m in msgs:
        site = _site(m["website"], m["domain"])
        if m["channel"] == "form":
            rot = "2-week rotation" if m["kind"] == "rotation" else "new firm"
            if m["status"] == "dry_run":
                items.append(_item(m["t"], "🧪", f"Form filled (dry run): {m['name']}", rot, kind="form",
                                   site=site, proof_id=m["id"] if _shot_ok(m["screenshot_path"], data_dir) else None))
            else:
                pi = proof_info(m, data_dir)
                pid = m["id"] if _shot_ok(m["screenshot_path"], data_dir) else None
                extra = {"proof_tone": pi["tone"], "proof_caption": pi["caption"], "proof_full": pi["full"]}
                if pi["level"] != "failed":
                    unconf = pi["level"] == "unconfirmed"
                    sub = rot + (" · not confirmed by their site (no thank-you)" if unconf else
                                 "" if pi["legacy"] else " · " + pi["caption"][:110])
                    items.append(_item(m["t"], "🟡" if unconf else ("📝" if pi["legacy"] else pi["icon"] or "📝"),
                                       f"Form sent: {m['name']}", sub, kind="form", site=site, proof_id=pid, **extra))
                else:
                    items.append(_item(m["t"], "❌", f"Form failed: {m['name']}", pi["caption"][:110],
                                       kind="form_failed", grey=True, site=site, proof_id=pid, **extra))
        elif m["channel"] == "email" and m["status"] in ("sent", "dry_run") and m["kind"] != "apology":
            what = "Email (dry run)" if m["status"] == "dry_run" else "Email sent"
            items.append(_item(m["t"], "✉️", f"{what}: {m['name']}", (m["subject"] or "")[:90], kind="email", site=site))
    # replies
    for r in conn.execute(
            "SELECT r.category, r.snippet, r.subject, r.from_addr, r.received_at AS t, f.name, f.domain, f.website "
            "FROM replies r LEFT JOIN firms f ON f.id=r.firm_id WHERE r.received_at>=? "
            "ORDER BY r.received_at DESC LIMIT ?", (since, limit)):
        cat = r["category"] or "other"
        icon, words = REPLY_WORDS.get(cat, ("💬", "replied"))
        who = r["name"] or (r["from_addr"] or "").split("@")[-1] or "someone"
        items.append(_item(r["t"], icon, f"Reply: {who} {words}", " ".join((r["snippet"] or r["subject"] or "")
                                                                         .split())[:100],
                           kind="reply", grey=cat in AUTO_REPLY, site=_site(r["website"], r["domain"])))
    # firm and bot events
    marks = ",".join("?" * len(EVENT_TYPES))
    for e in conn.execute(
            f"SELECT e.type, e.ts AS t, e.source, e.data, f.name, f.domain, f.website FROM events e "
            f"LEFT JOIN firms f ON f.id=e.firm_id WHERE e.type IN ({marks}) AND e.ts>=? ORDER BY e.ts DESC LIMIT ?",
            (*EVENT_TYPES, since, limit)):
        try:
            d = json.loads(e["data"] or "{}")
        except ValueError:
            d = {}
        name = e["name"] or ""
        site = _site(e["website"], e["domain"])
        typ = e["type"]
        if typ == "verified":
            ch = d.get("channel")
            if ch == "form":
                items.append(_item(e["t"], "🔍", f"Ready for a form: {name}", "checked: company, fit and a no-CAPTCHA form",
                                   kind="verified", site=site))
            elif ch == "email":
                items.append(_item(e["t"], "🔍", f"Ready for email: {name}", "checked: company, fit and a published address",
                                   kind="verified", site=site))
        elif typ == "approved":
            items.append(_item(e["t"], "✅", f"Crossed off: {name} approved us", "no more cold forms or emails",
                               kind="crossed_off", site=site))
        elif typ == "unapproved":
            items.append(_item(e["t"], "↩️", f"Approval undone: {name}", "", kind="crossed_off", site=site))
        elif typ == "opt_out":
            items.append(_item(e["t"], "🚫", f"Crossed off: {name or 'a firm'} asked us to stop",
                               "on the do-not-contact list", kind="crossed_off", site=site))
        elif typ == "form_complaint":
            items.append(_item(e["t"], "⛔", f"Complaint: {name or 'a firm'}", "do-not-contact; today's forms halved",
                               kind="crossed_off", site=site))
        elif typ in ("paused", "forms_paused"):
            what = "Forms paused" if typ == "forms_paused" else "Bot paused"
            why = "after complaints" if d.get("complaints") else ("by you" if typ == "paused" or d.get("by") else "")
            items.append(_item(e["t"], "⏸️", what, why, kind="pause"))
        elif typ in ("resumed", "forms_resumed"):
            items.append(_item(e["t"], "▶️", "Forms resumed" if typ == "forms_resumed" else "Bot resumed", "",
                               kind="pause"))
        elif typ == "golive":
            items.append(_item(e["t"], "🚀", "Went live: forms and emails really go out", "", kind="pause"))
        elif typ == "dryrun":
            items.append(_item(e["t"], "🧪", "Back to dry run: nothing really sent", "", kind="pause"))
        elif typ == "placement_spam":
            items.append(_item(e["t"], "🚨", f"Spam alarm: a test email from {e['source'] or 'sales@'} landed in spam",
                               "cold email from that mailbox stops until checks are clean", kind="spam"))
        elif typ == "mailbox_stopped":
            items.append(_item(e["t"], "🛑", f"Mailbox stopped: {e['source'] or ''}", (d.get("reason") or "")[:90],
                               kind="spam"))
        elif typ == "mailbox_restarted":
            items.append(_item(e["t"], "▶️", f"Mailbox restarted: {e['source'] or ''}", "", kind="spam"))
    # spam-check results
    try:
        for p in conn.execute("SELECT mailbox, seed, checked_at AS t, result FROM placement_tests "
                              "WHERE checked_at>=? AND result IS NOT NULL ORDER BY checked_at DESC LIMIT ?",
                              (since, limit)):
            res = p["result"]
            icon = {"inbox": "📬", "spam": "🚨"}.get(res, "❔")
            items.append(_item(p["t"], icon, f"Spam check: {res}", f"{p['mailbox']} → {_mask(p['seed'])}",
                               kind="spam", grey=res not in ("inbox", "spam")))
    except sqlite3.Error:
        pass
    items = [i for i in items if i["t"]]
    items.sort(key=lambda i: i["t"], reverse=True)
    out = items[: max(1, min(int(limit), MAX_ITEMS))]
    today = now.date()
    for i in out:
        dt = _uk(i["t"])
        i["time"] = (dt.strftime("%H:%M") if dt and dt.date() == today else dt.strftime("%d %b %H:%M")) if dt else ""
        del i["t"]
    return out


def live(conn, limits: dict, now: datetime, dry_run: bool, data_dir: Path | None = None) -> dict:
    now = now.astimezone(UK) if now.tzinfo else now.replace(tzinfo=UK)
    return {"counters": counters(conn, limits, now, dry_run), "items": feed(conn, limits, now, dry_run, data_dir),
            "generated": now.strftime("%H:%M:%S")}
