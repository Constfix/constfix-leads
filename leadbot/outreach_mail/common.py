"""Shared helpers for outreach_mail: UK clock, send window, mailboxes, counters, contacts, SMTP/IMAP transport."""
from __future__ import annotations

import imaplib
import json
import math
import random
import re
import smtplib
import ssl
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import format_datetime, formataddr, make_msgid
from zoneinfo import ZoneInfo

UK = ZoneInfo("Europe/London")
COLD_KINDS = ("first", "followup", "prospect", "rotation")
HEALTH_FIELDS = ("sent", "bounces", "spam_blocks", "complaints", "optouts", "replies", "blocklisted")
FREEMAIL = {"gmail.com", "googlemail.com", "hotmail.com", "hotmail.co.uk", "outlook.com", "live.com", "live.co.uk",
            "yahoo.com", "yahoo.co.uk", "btinternet.com", "icloud.com", "me.com", "aol.com", "msn.com", "sky.com",
            "virginmedia.com", "talktalk.net", "protonmail.com", "mail.com", "gmx.com", "ymail.com"}
STATUS_RE = re.compile(r"\b([245]\.\d{1,3}\.\d{1,3})\b")


# ------------------------------------------------------------------ clock and window
def now_uk(ctx) -> datetime:
    n = ctx.now()
    return n.replace(tzinfo=UK) if n.tzinfo is None else n.astimezone(UK)


def today(ctx) -> date:
    return now_uk(ctx).date()


def utc_str(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def parse_utc(s: str) -> datetime:
    return datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)


def day_bounds(day: date) -> tuple[str, str]:
    """UTC timestamps for the start and end of a UK calendar day."""
    nxt = day + timedelta(days=1)
    return (utc_str(datetime(day.year, day.month, day.day, tzinfo=UK)),
            utc_str(datetime(nxt.year, nxt.month, nxt.day, tzinfo=UK)))


def _hm(s: str) -> int:
    h, m = str(s).split(":")
    return int(h) * 60 + int(m)


def window_cfg(ctx) -> dict:
    """The cold-email window: email.cold_window (Ray 16 Dec 03:14: 08:00-12:00 weekdays), else send_window."""
    w = ctx.limits.get("email", "cold_window", default=None) or ctx.limits.get("send_window", default={}) or {}
    return dict(w)


def window(ctx) -> tuple[list[int], int, int]:
    w = window_cfg(ctx)
    return list(w.get("days", (0, 1, 2, 3, 4))), _hm(w.get("start", "08:00")), _hm(w.get("end", "17:30"))


def send_day(ctx, day: date) -> bool:
    return day.weekday() in window(ctx)[0]


def in_window(ctx, now: datetime | None = None) -> bool:
    now = now or now_uk(ctx)
    days, start, end = window(ctx)
    return now.weekday() in days and start <= now.hour * 60 + now.minute < end


def window_fraction(ctx, now: datetime) -> float:
    """Share of today's volume that may have gone by `now`, following tunables email.send_hours_weights."""
    _, start, end = window(ctx)
    raw = ctx.tunables.get("email", "send_hours_weights", default=None) or {}
    weights = {int(k): float(v) for k, v in raw.items()} or {h: 1.0 for h in range(24)}

    def mass(upto: float) -> float:
        total = 0.0
        for h, w in weights.items():
            lo, hi = max(h * 60, start), min(h * 60 + 60, end, upto)
            if hi > lo:
                total += w * (hi - lo) / 60
        return total

    full = mass(end)
    if full <= 0:
        return 1.0
    return max(0.0, min(1.0, mass(now.hour * 60 + now.minute + now.second / 60) / full))


def due_by_now(ctx, cap: int) -> int:
    return min(cap, math.ceil(cap * window_fraction(ctx, now_uk(ctx)) - 1e-9))


# ------------------------------------------------------------------ pacing (no bursts)
# due_by_now() alone let a late start (going live at 14:33, a restart, a /resume) catch up everything 'due' since
# 08:00 at once: live on 15 Dec, emails went 14:51 x3, 14:53 x3. Now every cold email from a mailbox waits a gap:
# what is left of today's allowance spread evenly over what is left of the send window (cap 50 over 08:00-17:30 =
# one every ~11 min), +-30% jitter, never closer than email.min_seconds_between (default 300 s = 5 min), and at
# most one per mailbox per run.
COLD_EMAIL_KINDS = ("first", "followup", "prospect")


def last_cold_send(ctx, address: str) -> datetime | None:
    st = sentlike(ctx)
    a, b = day_bounds(today(ctx))
    v = ctx.db.scalar(f"SELECT MAX(sent_at) FROM messages WHERE channel='email' AND mailbox=? "
                      f"AND kind IN ({','.join('?' * len(COLD_EMAIL_KINDS))}) "
                      f"AND status IN ({','.join('?' * len(st))}) AND sent_at >= ? AND sent_at < ?",
                      (address, *COLD_EMAIL_KINDS, *st, a, b))
    return parse_utc(v) if v else None


def email_gap_seconds(ctx, address: str, cap: int) -> float:
    """Seconds to wait after the last cold email from this mailbox before the next one."""
    now = now_uk(ctx)
    _, start, end = window(ctx)
    minute = now.hour * 60 + now.minute + now.second / 60
    left_s = max(60.0, (end - max(minute, start)) * 60)                     # what's left of today's window
    remaining = max(1, cap - cold_sent_today(ctx, address))                  # what's left of today's allowance
    floor = float(ctx.limits.get("email", "min_seconds_between", default=300))
    n = cold_sent_today(ctx, address)
    jitter = random.Random(f"{address}:{today(ctx)}:{n}").uniform(0.7, 1.3)  # stable per send (testable)
    return max(floor, (left_s / remaining) * jitter)


def email_gap_ok(ctx, address: str, cap: int) -> bool:
    last = last_cold_send(ctx, address)
    return last is None or (now_uk(ctx) - last).total_seconds() >= email_gap_seconds(ctx, address, cap)


# ------------------------------------------------------------------ mailboxes and counters
def all_mailboxes(ctx) -> list:
    out = list(ctx.settings.outreach_mailboxes or [])
    if ctx.settings.sales_mailbox:
        out.append(ctx.settings.sales_mailbox)
    return out


def sales_address(ctx) -> str | None:
    mb = ctx.settings.sales_mailbox
    return mb.address if mb else None


def kind_of(ctx, address: str) -> str:
    return "sales" if address == sales_address(ctx) else "outreach"


def sentlike(ctx) -> tuple[str, ...]:
    """Statuses that count as 'sent' for caps and dedupe (dry runs count against themselves only)."""
    return ("sent", "sending", "dry_run") if ctx.dry_run else ("sent", "sending")      # 'sending' = may have gone


def cold_sent_today(ctx, mailbox: str | None = None, generic: bool | None = None, kind: str | None = None) -> int:
    st = sentlike(ctx)
    a, b = day_bounds(today(ctx))
    sql = ("SELECT COUNT(*) FROM messages m LEFT JOIN contacts c ON c.id=m.contact_id WHERE m.channel='email' "
           f"AND m.kind IN ('first','followup','prospect') AND m.status IN ({','.join('?' * len(st))}) "
           "AND m.sent_at>=? AND m.sent_at<?")
    params: list = [*st, a, b]
    if mailbox:
        sql += " AND m.mailbox=?"
        params.append(mailbox)
    if generic is not None:
        sql += " AND COALESCE(c.is_generic,0)=?"
        params.append(int(generic))
    if kind:
        sql += " AND m.kind=?"
        params.append(kind)
    return int(ctx.db.scalar(sql, params, 0))


def bump(ctx, mailbox: str, field: str, n: int = 1, day: date | None = None) -> None:
    if field not in HEALTH_FIELDS:
        raise ValueError(field)
    d = (day or today(ctx)).isoformat()
    ctx.db.execute(f"INSERT INTO health_daily(day, mailbox, {field}) VALUES (?,?,?) "
                   f"ON CONFLICT(day, mailbox) DO UPDATE SET {field}={field}+excluded.{field}", (d, mailbox, n))


def health_row(ctx, mailbox: str, day: date) -> dict:
    r = ctx.db.one("SELECT * FROM health_daily WHERE day=? AND mailbox=?", (day.isoformat(), mailbox))
    return dict(r) if r else {f: 0 for f in HEALTH_FIELDS}


def alert_once(ctx, key: str, text: str, **kw) -> None:
    """One Telegram alert per key per day."""
    k, d = f"alerted:{key}", today(ctx).isoformat()
    if ctx.db.kv_get(k) != d:
        ctx.db.kv_set(k, d)
        # IMP5: email health stops / holds ping (spam_stop); a sales@ read failure is a bot problem
        kw.setdefault("kind", "problem" if key.startswith("ray_") else "spam_stop")
        ctx.notifier.alert(text, **kw)


def dns_state(ctx, domain: str) -> dict | None:
    v = ctx.db.kv_get(f"dns:{domain.lower()}")
    return json.loads(v) if v else None


def is_spam_block(status: str, text: str) -> bool:
    """Bounce/SMTP error that means 'blocked as spam / reputation / auth', not a dead address."""
    if re.search(r"spamhaus|barracuda|spamcop|black ?list|block ?list|listed (?:at|on|by)", text or "", re.I):
        return True
    return (status or "").startswith("5.7") and bool(
        re.search(r"spam|block|reputation|abuse|unauthenticated|dmarc|5\.7\.2[5-7]", text or "", re.I))


# ------------------------------------------------------------------ contacts
def _sendable(ctx, c) -> bool:
    try:
        from leadbot.checker import contact_sendable
        return bool(contact_sendable(ctx, c))
    except ImportError:   # same rule as the checker: good; catch_all only if published; unverified only in dry run
        if c["dead"] or c["mx_ok"] != 1 or ctx.db.is_suppressed("email", c["email"]):
            return False
        v = ctx.limits.get("email", "verification", default={}) or {}
        if c["verify_status"] in (v.get("send") or ("good",)):
            return True
        if c["verify_status"] in (v.get("send_if_published_on_own_site") or ()) and c["published_on_own_site"]:
            return True
        return c["verify_status"] is None and ctx.dry_run


def contact_rank(c, places=()) -> int:
    """BUG2 (16 Dec email pre-flight, coordinator): 0 a real named person, 1 the firm's general inbox (info@ /
    enquiries@ / hello@ of THEIR domain), 2 another address, 3 a branch / department inbox named after a place or a team
    (castles.london tottenham@ was picked 'as a person' -> 'Hi Tottenham,'): never chosen while a better one exists.
    B4 (R2 round 5, #335 Mylako valuations@ stored as 'Valuations'): 4 a valuations / sales / new-homes / careers /
    accounts inbox (rules.wrong_department) - below every other address whatever name was stored with it (and held
    from cold email by address_rules, so a firm with only such an inbox waits)."""
    from leadbot.checker.rules import branch_inbox, person_first_name, wrong_department
    if wrong_department(c["email"]):
        return 4
    if person_first_name(c["first_name"], c["email"], places):
        return 0
    if c["is_generic"]:
        return 1
    return 3 if branch_inbox(c["email"], places) else 2


def pick_contact(ctx, firm_id: int, for_send: bool = True) -> dict | None:
    """Best published address for a firm: a real named person, else their general inbox, else another address; a
    branch / department inbox last."""
    from leadbot.checker.rules import place_names
    places = place_names(ctx)
    rows = ctx.db.all("SELECT * FROM contacts WHERE firm_id=? AND dead=0 ORDER BY id", (firm_id,))
    for c in sorted(rows, key=lambda r: (contact_rank(r, places), r["id"])):
        if not for_send or (_sendable(ctx, c) and _send_hold(ctx, c) is None):
            return dict(c)
    return None


def _send_hold(ctx, c) -> str | None:
    """ENH2 16 Dec: MX resolves now + the firm's site checked recently (outreach_mail/address_rules.send_hold)."""
    try:
        from leadbot.outreach_mail.address_rules import send_hold
        why = send_hold(ctx, c)
    except Exception as e:                                       # noqa: BLE001 - a rule error never sends: hold
        why = f"address rule error {type(e).__name__}"
    if why:
        try:
            k = f"email_held:{c['id']}:{why[:40]}"
            if not ctx.db.kv_get(k):
                ctx.db.kv_set(k, today(ctx).isoformat())
                ctx.db.log_event("email_held", c["firm_id"], "outreach_mail", {"to": c["email"], "why": why[:200]})
        except Exception:                                        # noqa: BLE001
            pass
    return why


# ------------------------------------------------------------------ transport
def build_email(ctx, from_addr: str, to: str, subject: str, body: str, *, msgid: str | None = None,
                in_reply_to: str | None = None, references: str | None = None, cold: bool = True) -> EmailMessage:
    m = EmailMessage()
    m["From"] = formataddr((ctx.limits.get("identity", "from_name", default="Ray, ConstFix Ltd"), from_addr))
    m["To"] = to
    reply_to = ctx.limits.get("identity", "reply_to", default=None)
    if reply_to:
        m["Reply-To"] = reply_to
    m["Subject"] = subject
    m["Date"] = format_datetime(now_uk(ctx))
    m["Message-ID"] = msgid or make_msgid(domain=from_addr.split("@")[-1])
    if in_reply_to:
        m["In-Reply-To"] = in_reply_to
        m["References"] = references or in_reply_to
    if cold:
        m["List-Unsubscribe"] = f"<mailto:{from_addr}?subject=unsubscribe>"
    m.set_content(body, subtype="plain", charset="utf-8")   # plain text only, no tracking
    return m


class ForbiddenContent(smtplib.SMTPException):
    """The message holds info@ or the website emergency number: never sent, whatever path built it."""
    smtp_code = 0
    smtp_error = b""


def smtp_send(mb, msg: EmailMessage) -> None:
    from leadbot.facts import identity_problem
    probe = msg.as_string()
    why = identity_problem(probe) or (identity_problem(str(msg.get("From", ""))) if msg.get("From") else None)
    if why:
        raise ForbiddenContent(why)
    tls = ssl.create_default_context()
    if int(mb.smtp_port) == 465:
        s = smtplib.SMTP_SSL(mb.smtp_host, int(mb.smtp_port), timeout=30, context=tls)
    else:
        s = smtplib.SMTP(mb.smtp_host, int(mb.smtp_port), timeout=30)
    try:
        if int(mb.smtp_port) != 465:
            s.ehlo()
            s.starttls(context=tls)
            s.ehlo()
        s.login(mb.username, mb.password)
        s.send_message(msg)
    finally:
        try:
            s.quit()
        except Exception:
            pass


def smtp_error_parts(e: Exception) -> tuple[int, str, str]:
    """(smtp code, enhanced status, text) from an smtplib exception."""
    code = getattr(e, "smtp_code", 0) or 0
    text = getattr(e, "smtp_error", b"") or b""
    text = text.decode("utf-8", "ignore") if isinstance(text, bytes) else str(text)
    m = STATUS_RE.search(text)
    return int(code), (m.group(1) if m else ""), text


def imap_open(mb):
    M = imaplib.IMAP4_SSL(mb.imap_host, int(mb.imap_port), ssl_context=ssl.create_default_context())
    M.login(mb.username, mb.password)
    return M


def imap_close(M) -> None:
    try:
        M.logout()
    except Exception:
        pass


def imap_fetch(M, uid, what: str) -> bytes | None:
    typ, data = M.uid("FETCH", str(uid), f"({what})")
    if typ != "OK":
        return None
    for item in data or []:
        if isinstance(item, tuple) and len(item) > 1:
            return item[1]
    return None


def imap_search(M, *criteria) -> list[int]:
    typ, data = M.uid("SEARCH", None, *criteria)
    if typ != "OK" or not data or not data[0]:
        return []
    return [int(x) for x in data[0].split()]


def find_folder(M, flag: str, default: str | None) -> str | None:
    """Folder with a special-use flag (\\Drafts, \\Sent, \\Junk) from LIST, else the default."""
    try:
        _, data = M.list()
        for line in data or []:
            s = line.decode("utf-8", "ignore") if isinstance(line, bytes) else str(line)
            if flag.lower() in s.split(")")[0].lower():
                m = re.search(r'"([^"]+)"\s*$', s) or re.search(r"(\S+)\s*$", s)
                if m:
                    return m.group(1)
    except Exception:
        pass
    return default
