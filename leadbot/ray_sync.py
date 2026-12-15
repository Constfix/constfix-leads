"""Ray's own emails from sales@ count as contacts.

Ray sends about 200 emails a day himself from sales@constfix.co.uk. ray_sync.run(ctx) reads the HEADERS ONLY
(To, Cc, Bcc, Date, Message-ID) of the sales@ Sent folder, read-only, and records one contact_history row per
recipient domain per day (channel 'email_ray', source 'ray_sent'). The send gate's touches() already reads
contact_history, so a firm Ray emailed gets no cold form or email from the bot for the 30-day gap.

Never reads bodies, never marks anything read (BODY.PEEK on a read-only SELECT), never moves or deletes.
Incremental by UID (kv cursor + UIDVALIDITY); the first run looks back LOOKBACK_DAYS. On any IMAP problem it logs,
alerts Ray once a day and leaves the cursor where it was (nothing is skipped).
The bot's own sends from sales@ (their Message-IDs are in messages.message_id_header) are not counted again.
"""
from __future__ import annotations

import imaplib
import re
import ssl
from datetime import datetime, timedelta, timezone
from email.parser import BytesHeaderParser
from email.utils import getaddresses, parsedate_to_datetime

from .checker.rules import FREEMAIL
from .db import norm_domain
from .finder.store import registrable

LOOKBACK_DAYS = 60
MAX_PER_RUN = 3000          # messages per run (the next run carries on from the cursor)
BATCH = 100                 # UIDs per FETCH
OWN_DOMAINS = {"constfix.co.uk"}
FIELDS = "BODY.PEEK[HEADER.FIELDS (TO CC BCC DATE MESSAGE-ID)]"
SOURCE = "ray_sent"
CHANNEL = "email_ray"
_imap_factory = None        # tests swap this for a fake; None = imaplib.IMAP4_SSL at call time
_UID_RE = re.compile(rb"UID (\d+)")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _open(mb):
    factory = _imap_factory or imaplib.IMAP4_SSL
    try:
        M = factory(mb.imap_host, int(mb.imap_port), ssl_context=ssl.create_default_context())
    except TypeError:                                   # fakes without ssl_context
        M = factory(mb.imap_host, int(mb.imap_port))
    M.login(mb.username, mb.password)
    return M


def _sent_folder(M) -> str:
    try:
        _, data = M.list()
        for line in data or []:
            s = line.decode("utf-8", "ignore") if isinstance(line, bytes) else str(line)
            if "\\sent" in s.split(")")[0].lower():
                m = re.search(r'"([^"]+)"\s*$', s) or re.search(r"(\S+)\s*$", s)
                if m:
                    return m.group(1)
    except Exception:
        pass
    return "[Gmail]/Sent Mail"


def _uidvalidity(M) -> str | None:
    try:
        typ, data = M.response("UIDVALIDITY")
        v = (data or [None])[0]
        return v.decode() if isinstance(v, bytes) else (str(v) if v is not None else None)
    except Exception:
        return None


def _imap_date(d) -> str:
    return f"{d.day:02d}-{MONTHS[d.month - 1]}-{d.year}"


def _search(M, *criteria) -> list[int]:
    typ, data = M.uid("SEARCH", None, *criteria)
    if typ != "OK":
        raise RuntimeError("SEARCH refused")
    if not data or not data[0]:
        return []
    return sorted(int(x) for x in data[0].split())


def _own_domains(ctx) -> set[str]:
    out = set(OWN_DOMAINS)
    s = ctx.settings
    for mb in [s.sales_mailbox, *(getattr(s, "outreach_mailboxes", None) or []),
               *(getattr(s, "seed_inboxes", None) or [])]:
        if mb is not None and getattr(mb, "address", None):
            out.add(norm_domain(mb.address))
    return {d for d in out if d}


def _norm_msgid(v: str | None) -> str:
    return (v or "").strip().strip("<>").lower()


def recipient_domains(header_bytes: bytes, own: set[str]) -> tuple[set[str], str | None, str]:
    """(domains to record, date 'YYYY-MM-DD' or None, message-id) from one header block."""
    h = BytesHeaderParser().parsebytes(header_bytes or b"")
    addrs = getaddresses([str(v) for k in ("To", "Cc", "Bcc") for v in (h.get_all(k) or [])])
    doms: set[str] = set()
    for _, a in addrs:
        d = norm_domain(a) if "@" in (a or "") else None
        if not d or "." not in d or d in FREEMAIL or d in own:
            continue
        doms.add(d)
        reg = registrable(d)
        if reg != d and reg not in FREEMAIL and reg not in own:
            doms.add(reg)                      # john@lettings.acme.co.uk also counts for acme.co.uk
    day = None
    try:
        dt = parsedate_to_datetime(str(h.get("Date"))) if h.get("Date") else None
        if dt is not None:
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            try:
                from zoneinfo import ZoneInfo
                dt = dt.astimezone(ZoneInfo("Europe/London"))
            except Exception:
                pass
            day = dt.date().isoformat()
    except (TypeError, ValueError, IndexError):
        day = None
    return doms, day, _norm_msgid(h.get("Message-ID"))


def _record(db, domains: set[str], day: str) -> int:
    n = 0
    for d in domains:
        if db.one("SELECT 1 FROM contact_history WHERE domain=? AND contacted_on=? AND source=?", (d, day, SOURCE)):
            continue
        db.insert("INSERT INTO contact_history(domain, firm_name, channel, contacted_on, source, replied) "
                  "VALUES (?,?,?,?,?,0)", (d, None, CHANNEL, day, SOURCE))
        n += 1
    return n


def run(ctx, max_messages: int | None = None) -> dict:
    """Sync new Sent-folder headers into contact_history. Safe to call every couple of hours."""
    db = ctx.db
    mb = ctx.settings.sales_mailbox
    out = {"messages": 0, "rows": 0, "skipped_bot": 0, "last_uid": None}
    if mb is None:
        return {**out, "note": "sales@ not configured"}
    cap = MAX_PER_RUN if max_messages is None else max_messages
    own = _own_domains(ctx)
    M = None
    try:
        M = _open(mb)
        folder = _sent_folder(M)
        typ, _ = M.select(f'"{folder}"', readonly=True)
        if typ != "OK":
            raise RuntimeError("cannot open the Sent folder")
        validity = _uidvalidity(M)
        last = int(db.kv_get("ray_sync:last_uid", "0") or 0)
        if validity and db.kv_get("ray_sync:uidvalidity") not in (None, validity):
            last = 0                                   # the folder was rebuilt: look back again (rows are deduped)
        if last == 0:
            since = (ctx.now() - timedelta(days=LOOKBACK_DAYS)).date()
            uids = _search(M, "SINCE", _imap_date(since))
        else:
            uids = [u for u in _search(M, "UID", f"{last + 1}:*") if u > last]
        uids = uids[:cap]
        bot_ids = {_norm_msgid(r["message_id_header"]) for r in
                   db.all("SELECT message_id_header FROM messages WHERE message_id_header IS NOT NULL")}
        today = ctx.now().date().isoformat()
        done_upto = last
        for i in range(0, len(uids), BATCH):
            chunk = uids[i:i + BATCH]
            typ, data = M.uid("FETCH", ",".join(map(str, chunk)), f"({FIELDS})")
            if typ != "OK":
                raise RuntimeError("FETCH refused")
            for item in data or []:
                if not (isinstance(item, tuple) and len(item) > 1):
                    continue
                m = _UID_RE.search(item[0] if isinstance(item[0], bytes) else str(item[0]).encode())
                domains, day, msgid = recipient_domains(item[1], own)
                out["messages"] += 1
                if msgid and msgid in bot_ids:
                    out["skipped_bot"] += 1                # the bot's own send: already in messages
                    continue
                out["rows"] += _record(db, domains, day or today)
                if m:
                    done_upto = max(done_upto, int(m.group(1)))
            done_upto = max(done_upto, chunk[-1])          # the whole batch was read
            db.kv_set("ray_sync:last_uid", str(done_upto))  # progress is kept even if a later batch fails
        if validity:
            db.kv_set("ray_sync:uidvalidity", validity)
        db.kv_set("ray_sync:ok_at", datetime.now(timezone.utc).isoformat())
        out["last_uid"] = done_upto
        db.log_event("ray_sync", source="sales", data=out)
        return out
    except Exception as e:     # fail closed: log, alert once; the cursor stays after the last fully read batch
        db.log_event("ray_sync_error", source="sales", data={"error": type(e).__name__})
        try:
            from .outreach_mail.common import alert_once
            alert_once(ctx, "ray_sync", "⚠️ I couldn't read the sales@ Sent folder, so your own emails from the last "
                                        "few hours aren't counted yet. I'll keep trying; nothing is skipped.")
        except Exception:
            pass
        return {**out, "error": type(e).__name__}
    finally:
        if M is not None:
            try:
                M.logout()
            except Exception:
                pass


def fresh(ctx, hours: float = 6) -> bool:
    """True if Ray's Sent folder was read successfully in the last `hours` (for a fail-closed gate check)."""
    v = ctx.db.kv_get("ray_sync:ok_at")
    if not v:
        return False
    try:
        return datetime.fromisoformat(v) > datetime.now(timezone.utc) - timedelta(hours=hours)
    except ValueError:
        return False
