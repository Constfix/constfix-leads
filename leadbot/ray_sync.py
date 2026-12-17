"""Ray's own emails from sales@ count as contacts.

Ray sends about 200 emails a day himself from sales@constfix.co.uk. ray_sync.run(ctx) reads the HEADERS ONLY
(To, Cc, Bcc, Date, Message-ID) of the sales@ Sent folder, read-only, and records one contact_history row per
recipient domain per day (channel 'email_ray', source 'ray_sent'). The send gate's touches() already reads
contact_history, so a firm Ray emailed gets no cold form or email from the bot for the 30-day gap.

Never reads bodies, never marks anything read (BODY.PEEK on a read-only SELECT), never moves or deletes.
Incremental by UID (kv cursor + UIDVALIDITY); the first run looks back LOOKBACK_DAYS. On any IMAP problem it logs,
alerts Ray once a day and leaves the cursor where it was (nothing is skipped).
The bot's own sends from sales@ (their Message-IDs are in messages.message_id_header) are not counted again.

Ray's sales@ INBOX too (run_inbox, called at the end of run()): firms that answered Ray's own emails with
'please remove us' / 'not interested' / 'stop emailing' (or complained) go on the suppression list for good
(reason 'asked Ray to stop (sales@ inbox)', source 'ray_inbox'), and any other reply written by a person is recorded
as contact_history replied=1, so the send gate treats the firm as Ray's own conversation. Read-only: one look at the
first SNIPPET_BYTES of each message (never stored), BODY.PEEK on a read-only SELECT; never marks read, moves or
deletes. Automatic mail (auto-acks, out of office, newsletters, bounces) is ignored, using the same rules as the
bot's own reply handling (outreach_mail.replies). Keyword rules only (no AI): months of mail, free.
"""
from __future__ import annotations

import imaplib
import re
import ssl
from datetime import datetime, timedelta, timezone
from email import policy
from email.parser import BytesHeaderParser, BytesParser
from email.utils import getaddresses, parseaddr, parsedate_to_datetime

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

# ---- sales@ inbox (run_inbox)
INBOX_LOOKBACK_DAYS = 180
INBOX_MAX_PER_RUN = 1500
INBOX_BATCH = 50
SNIPPET_BYTES = 16384        # the first 16 KB of each message, read in memory only (headers + start of the text)
INBOX_SOURCE = "ray_inbox"
STOP_REASON = "asked Ray to stop (sales@ inbox)"
# 'it went to my spam folder' is not a complaint
_SPAM_FOLDER = re.compile(r"(?i)\b(?:in|into|to|went to|gone to|landed in|ended up in|found (?:it |this |your \w+ )?in|"
                          r"check(?:ed)?|from)\s+(?:my |your |our |the )?(?:spam|junk)(?:\s+(?:folder|box|filter|mail))?\b"
                          r"|\b(?:spam|junk) (?:folder|box|filter)\b")
# on their own these only count in a reply to Ray (a fresh email saying 'no thanks' is not about his emails)
_WEAK_STOP = re.compile(r"(?i)^(?:no,? thanks?|no thank you|not interested)$")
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


def run(ctx, max_messages: int | None = None, inbox: bool = True) -> dict:
    """Sync new Sent-folder headers into contact_history, then the sales@ inbox (run_inbox). Safe to call every
    couple of hours."""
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
        if inbox:                                      # same connection; its own errors are its own (logged, alerted)
            out["inbox"] = run_inbox(ctx, M)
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


# ------------------------------------------------------------------ the sales@ inbox
def _all_folder(M) -> str:
    """Gmail's All Mail (\\All) holds archived replies too; else INBOX."""
    try:
        _, data = M.list()
        for line in data or []:
            s = line.decode("utf-8", "ignore") if isinstance(line, bytes) else str(line)
            if "\\all" in s.split(")")[0].lower():
                m = re.search(r'"([^"]+)"\s*$', s) or re.search(r"(\S+)\s*$", s)
                if m:
                    return m.group(1)
    except Exception:
        pass
    return "INBOX"


def _ids(value: str) -> set[str]:
    return {_norm_msgid(x) for x in re.findall(r"<[^>]+>", value or "")}


def _snippet_text(msg) -> str:
    """The start of the message as plain text (works on a message cut at SNIPPET_BYTES)."""
    from .outreach_mail.replies import body_text
    try:
        return body_text(msg) or ""
    except Exception:
        pass
    out = []
    for part in msg.walk():
        if part.get_content_maintype() != "text":
            continue
        try:
            raw = part.get_payload(decode=True) or b""
            out.append(raw.decode(part.get_content_charset() or "utf-8", "ignore"))
        except Exception:
            out.append(str(part.get_payload())[:4000])
    txt = "\n".join(out)
    if "<" in txt and ">" in txt:
        import html as _html
        txt = _html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", txt)))
    return txt


def verdict(subject: str, clean: str, is_reply: bool) -> str | None:
    """'complaint' | 'stop' | 'declined' | None, with the bot's own reply rules (outreach_mail.replies). 'declined'
    (ENH-C 17 Dec: own contractors / procurement only / 'would not be interested', asking for nothing) only in a
    reply - a fresh email's polite no is not about Ray's mail."""
    from .outreach_mail.replies import COMPLAINT_CS, COMPLAINT_RE, STOP_RE, approved_us, declined
    if approved_us(clean):
        return None
    c = _SPAM_FOLDER.sub(" ", clean)
    if COMPLAINT_RE.search(c) or COMPLAINT_CS.search(c):
        return "complaint"
    hits = [m.group(0).strip() for m in STOP_RE.finditer(f"{subject}\n{clean}")]
    if hits and (is_reply or any(not _WEAK_STOP.match(h) for h in hits)):
        return "stop"
    if is_reply and declined(clean):
        return "declined"
    return None


def _record_reply(db, domains: set[str], day: str) -> int:
    n = 0
    for d in domains:
        if db.one("SELECT 1 FROM contact_history WHERE domain=? AND contacted_on=? AND source=? AND replied=1",
                  (d, day, INBOX_SOURCE)):
            continue
        db.insert("INSERT INTO contact_history(domain, firm_name, channel, contacted_on, source, replied) "
                  "VALUES (?,?,?,?,?,1)", (d, None, CHANNEL, day, INBOX_SOURCE))
        n += 1
    return n


def _stop(db, from_addr: str, domain: str, kind: str) -> str:
    """Suppress for good. A firm's domain (and the address); freemail: only the exact address."""
    if domain in FREEMAIL:
        db.suppress("email", from_addr, STOP_REASON, INBOX_SOURCE)
        db.log_event("ray_inbox_stop", source="sales", data={"kind": kind, "address": from_addr})
        return from_addr
    reg = registrable(domain)
    db.suppress("email", from_addr, STOP_REASON, INBOX_SOURCE)
    db.suppress("domain", reg, STOP_REASON, INBOX_SOURCE)
    if reg != domain:
        db.suppress("domain", domain, STOP_REASON, INBOX_SOURCE)
    # ENH-C 17 Dec: the firm's NAME too, so every lane stops - the AI-call consent list and the forms / finder name
    # checks match on the company name, not the domain (live: a 'no thanks' left the firm callable)
    for f in db.all("SELECT name FROM firms WHERE (domain=? OR domain LIKE ?) AND name IS NOT NULL", (reg, "%." + reg)):
        db.suppress("name", f["name"], STOP_REASON, INBOX_SOURCE)
    db.execute("UPDATE firms SET status='dnc', updated_at=datetime('now') WHERE (domain=? OR domain LIKE ?) "
               "AND status IN ('found','checking','verified','contacted')", (reg, "%." + reg))
    db.log_event("ray_inbox_stop", source="sales", data={"kind": kind, "domain": reg})
    return reg


def _inbox_message(ctx, raw: bytes, own: set[str], bot_ids: set[str], today: str, out: dict) -> None:
    from .outreach_mail.replies import BOUNCE_SUBJ, automated_kind, strip_quoted
    db = ctx.db
    msg = BytesParser(policy=policy.default).parsebytes(raw or b"")
    from_addr = parseaddr(str(msg.get("From", "")))[1].lower()
    dom = norm_domain(from_addr) if "@" in from_addr else None
    out["messages"] += 1
    if not dom or "." not in dom or dom in own:
        out["own"] += 1
        return
    if dom == "fixflo.com" or dom.endswith(".fixflo.com"):
        # agent 5 (Ray, 16 Dec): a Fixflo job / works-order notification = that agency already sends ConstFix work.
        # Its name, reply-to domain and portal are marked as an existing client (never cold-pitched).
        try:
            from .finder.portal_sources import mark_client_from_fixflo_email
            marked = mark_client_from_fixflo_email(db, msg, own)
            out["fixflo_client"] = out.get("fixflo_client", 0) + 1
            try:                                    # BLOCKB P3: a job from that agency (lead_outcomes)
                from .lead_outcomes import from_fixflo
                from_fixflo(db, msg, marked or {})
            except Exception:                       # noqa: BLE001
                pass
        except Exception as e:                      # a bad notice must never stop the sync
            import logging
            logging.getLogger("leadbot").warning("fixflo client mark failed: %s", type(e).__name__)
        return
    rfc = _norm_msgid(str(msg.get("Message-ID", "")))
    thread = _ids(str(msg.get("In-Reply-To", ""))) | _ids(str(msg.get("References", "")))
    if (thread & bot_ids) or (rfc and db.one("SELECT 1 FROM replies WHERE lower(trim(rfc_message_id, '<>'))=?",
                                             (rfc,))):
        out["bot_thread"] += 1                      # a reply to the bot's own message: poll_replies handles it
        return
    subject = str(msg.get("Subject", "") or "")
    if (msg.get_content_type() == "multipart/report" or BOUNCE_SUBJ.search(subject)
            or re.match(r"(?:mailer-?daemon|postmaster|mail-daemon)@", from_addr)):
        out["bounce"] += 1
        try:
            from leadbot.bounces import scan as _ndr_scan
            _ndr_scan(ctx, msg)
        except Exception as e:                      # a bad notice must never stop the sync
            import logging
            logging.getLogger("leadbot").warning("bounce scan failed: %s", type(e).__name__)
        return
    full = _snippet_text(msg)
    clean = strip_quoted(full)[:3000]
    kind, _why = automated_kind(msg, from_addr, subject, full, clean)
    if kind:
        out[kind] = out.get(kind, 0) + 1
        return
    day = None
    try:
        dt = parsedate_to_datetime(str(msg.get("Date"))) if msg.get("Date") else None
        day = dt.date().isoformat() if dt else None
    except (TypeError, ValueError, IndexError):
        day = None
    is_reply = bool(thread) or bool(re.match(r"(?i)\s*(?:re|aw|sv|antw)\s*:", subject))
    v = verdict(subject, clean, is_reply)
    if v:
        out[v] = out.get(v, 0) + 1
        out["suppressed"].append(_stop(db, from_addr, dom, v))
    if dom in FREEMAIL:
        return                                       # no firm domain to record
    try:                                             # BLOCKB P3: the answer as an outcome (keyword rules, no AI, never
        from .lead_outcomes import from_inbox        # text; only from a domain we contacted first)
        from_inbox(db, message_id=str(msg.get("Message-ID", "")), domain=dom, subject=subject, clean=clean,
                   is_reply=is_reply, day=day or today)
    except Exception:                                # noqa: BLE001 - never stops the sync
        pass
    doms = {dom}
    reg = registrable(dom)
    if reg != dom and reg not in FREEMAIL and reg not in own:
        doms.add(reg)
    out["human"] += 1
    out["rows"] += _record_reply(db, doms, day or today)


def run_inbox(ctx, M=None, max_messages: int | None = None) -> dict:
    """Read new sales@ inbox mail (All Mail on Gmail), read-only; see the module docstring."""
    db = ctx.db
    mb = ctx.settings.sales_mailbox
    out = {"messages": 0, "own": 0, "bot_thread": 0, "bounce": 0, "human": 0, "rows": 0, "stop": 0,
           "complaint": 0, "declined": 0, "suppressed": [], "last_uid": None}
    if mb is None:
        return {**out, "note": "sales@ not configured"}
    cap = INBOX_MAX_PER_RUN if max_messages is None else max_messages
    own = _own_domains(ctx)
    opened = False
    try:
        if M is None:
            M, opened = _open(mb), True
        folder = _all_folder(M)
        typ, _ = M.select(f'"{folder}"', readonly=True)
        if typ != "OK":
            raise RuntimeError("cannot open the inbox")
        validity = _uidvalidity(M)
        last = int(db.kv_get("ray_inbox:last_uid", "0") or 0)
        if db.kv_get("ray_inbox:folder") not in (None, folder) or (
                validity and db.kv_get("ray_inbox:uidvalidity") not in (None, validity)):
            last = 0                                   # another folder / rebuilt: look back again (all idempotent)
        not_us = ("NOT", "FROM", f'"{mb.address}"')
        if last == 0:
            since = (ctx.now() - timedelta(days=INBOX_LOOKBACK_DAYS)).date()
            uids = _search(M, "SINCE", _imap_date(since), *not_us)
        else:
            uids = [u for u in _search(M, "UID", f"{last + 1}:*", *not_us) if u > last]
        uids = uids[:cap]
        _fixflo_backfill(ctx, M, own)
        bot_ids = {_norm_msgid(r["message_id_header"]) for r in
                   db.all("SELECT message_id_header FROM messages WHERE message_id_header IS NOT NULL")}
        today = ctx.now().date().isoformat()
        done_upto = last
        for i in range(0, len(uids), INBOX_BATCH):
            chunk = uids[i:i + INBOX_BATCH]
            typ, data = M.uid("FETCH", ",".join(map(str, chunk)), f"(BODY.PEEK[]<0.{SNIPPET_BYTES}>)")
            if typ != "OK":
                raise RuntimeError("FETCH refused")
            for item in data or []:
                if not (isinstance(item, tuple) and len(item) > 1):
                    continue
                _inbox_message(ctx, item[1], own, bot_ids, today, out)
            done_upto = max(done_upto, chunk[-1])
            db.kv_set("ray_inbox:last_uid", str(done_upto))
        db.kv_set("ray_inbox:folder", folder)
        if validity:
            db.kv_set("ray_inbox:uidvalidity", validity)
        db.kv_set("ray_inbox:ok_at", datetime.now(timezone.utc).isoformat())
        out["last_uid"] = done_upto
        try:                                           # BLOCKB P3: the one-off outcomes backfill, a step a run
            from .lead_outcomes import backfill_inbox
            out["outcomes_backfill"] = backfill_inbox(ctx, M)
        except Exception as e:                         # noqa: BLE001 - never stops the sync
            db.log_event("lead_outcomes_backfill_error", source="sales", data={"error": type(e).__name__})
        new = sorted(set(out["suppressed"]))
        out["suppressed"] = len(new)
        db.log_event("ray_inbox", source="sales", data={**out, "examples": new[:10]})
        if new:
            try:
                eg = ", ".join(new[:5]) + (f" and {len(new) - 5} more" if len(new) > 5 else "")
                ctx.notifier.alert(f"🚫 From your sales@ inbox: {len(new)} firm(s) asked you to stop or complained "
                                   f"({eg}). The bot will never contact them.", kind="complaint")
            except Exception:
                pass
        return out
    except Exception as e:     # fail closed: log, alert once; the cursor stays after the last fully read batch
        db.log_event("ray_inbox_error", source="sales", data={"error": type(e).__name__})
        try:
            from .outreach_mail.common import alert_once
            alert_once(ctx, "ray_inbox", "⚠️ I couldn't read the sales@ inbox to check for 'please remove us' replies "
                                         "to your own emails. I'll keep trying; nothing is skipped.")
        except Exception:
            pass
        n = out["suppressed"]
        return {**out, "suppressed": len(set(n)) if isinstance(n, list) else n, "error": type(e).__name__}
    finally:
        if opened and M is not None:
            try:
                M.logout()
            except Exception:
                pass


FIXFLO_BACKFILL_DAYS = 730


def _fixflo_backfill(ctx, M, own: set[str]) -> None:
    """Once (agent 5, 16 Dec): Fixflo job notifications already in the inbox (last 2 years) mark their agencies as
    existing clients, so the new Fixflo lead finder never cold-pitches them. Read-only, same snippet as run_inbox."""
    db = ctx.db
    if db.kv_get("ray_inbox:fixflo_backfill"):
        return
    from .finder.portal_sources import mark_client_from_fixflo_email
    marked = 0
    try:
        since = (ctx.now() - timedelta(days=FIXFLO_BACKFILL_DAYS)).date()
        uids = _search(M, "SINCE", _imap_date(since), "FROM", '"fixflo.com"')
        for i in range(0, len(uids), INBOX_BATCH):
            chunk = uids[i:i + INBOX_BATCH]
            typ, data = M.uid("FETCH", ",".join(map(str, chunk)), f"(BODY.PEEK[]<0.{SNIPPET_BYTES}>)")
            if typ != "OK":
                return                                   # try again next run
            for item in data or []:
                if not (isinstance(item, tuple) and len(item) > 1):
                    continue
                msg = BytesParser(policy=policy.default).parsebytes(item[1] or b"")
                dom = norm_domain(parseaddr(str(msg.get("From", "")))[1].lower()) or ""
                if dom == "fixflo.com" or dom.endswith(".fixflo.com"):     # only Fixflo's own notifications
                    mark_client_from_fixflo_email(db, msg, own)
                    marked += 1
    except Exception as e:                               # never stops the inbox sync; tried again next run
        db.log_event("fixflo_client_backfill_error", source="sales", data={"error": type(e).__name__})
        return
    db.kv_set("ray_inbox:fixflo_backfill", ctx.now().date().isoformat())
    db.log_event("fixflo_client_backfill", source="sales", data={"messages": len(uids), "marked": marked})


def inbox_fresh(ctx, hours: float = 6) -> bool:
    """True if the sales@ inbox was read successfully in the last `hours`."""
    v = ctx.db.kv_get("ray_inbox:ok_at")
    if not v:
        return False
    try:
        return datetime.fromisoformat(v) > datetime.now(timezone.utc) - timedelta(hours=hours)
    except ValueError:
        return False


def fresh(ctx, hours: float = 6) -> bool:
    """True if Ray's Sent folder was read successfully in the last `hours` (for a fail-closed gate check)."""
    v = ctx.db.kv_get("ray_sync:ok_at")
    if not v:
        return False
    try:
        return datetime.fromisoformat(v) > datetime.now(timezone.utc) - timedelta(hours=hours)
    except ValueError:
        return False
