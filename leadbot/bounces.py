"""Bounce notices (NDRs) for sales@ and the outreach mailboxes: parse them, act on the bot's own, and keep a list of
the dead addresses in Ray's own lists.

Ray (15 Dec): sales@ gets many notices like Office 365's "Your message to 2300enquiries@newagelettings.co.uk couldn't
be delivered ... 2300enquiries wasn't found at newagelettings.co.uk" (550 5.1.10 RESOLVER.ADR.RecipientNotFound).

- parse_ndr(msg) understands Office 365 / Exchange, Gmail, Mimecast, Postfix, Exim, qmail and standard delivery
  status reports (multipart/report). For every failed recipient: the address, the SMTP status, hard / soft / block,
  and a plain-English cause ("mailbox doesn't exist", "phone number glued to the address", ...).
- handle(): a bounce of a BOT message (it quotes one of our Message-IDs) -> the contact is marked bad and dead, that
  exact address suppressed ('bounced: <code>'), the firm moved to its contact form when it has a usable one, and the
  bounce counted for the sending mailbox's health (locked limits: halve after 2 a day, stop above 3% over 7 days).
  A spam / reputation block (5.7.x) -> immediate alert and the mailbox stopped (check_stop's locked restart rule).
- A bounce of one of RAY's OWN emails (no bot Message-ID) never counts towards the bot's health. The dead address goes
  into the ray_dead_addresses table, is suppressed for the bot too, and shows in the daily line and /bounces so Ray
  can clean his own lists.
- scan(ctx, msg): for agent 7's read-only inbox scan (ray_sync), on each notice it meets. Nothing in the mailbox is
  ever changed; everything is idempotent per notice (ndr_seen).
"""
from __future__ import annotations

import email
import html
import json
import re
from dataclasses import dataclass, field
from datetime import timedelta, timezone
from email import policy
from email.utils import parseaddr

from leadbot.db import norm_domain

STATUS_RE = re.compile(r"\b([245]\.\d{1,3}\.\d{1,3})\b")
SMTP_CODE_RE = re.compile(r"\b([245]\d\d)[ -](?:[245]\.\d{1,3}\.\d{1,3})?")
NDR_SUBJ = re.compile(
    r"undeliver|delivery status notification|delivery (?:has )?failed|delivery failure|mail delivery (?:failed|"
    r"subsystem)|returned mail|returned to sender|failure notice|could ?n[o']t be delivered|"
    r"message (?:was )?not delivered|undelivered mail|mimecast email rejection|delivery incomplete|"
    r"non-?delivery (?:report|notification)", re.I)
NDR_FROM = re.compile(r"^(?:mailer-?daemon|postmaster|mail-?daemon|microsoftexchange[0-9a-f]{20,})@", re.I)
EMAIL = r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"
EMAIL_RE = re.compile(EMAIL)
# Hosts and names that appear in notices but are never the failed recipient.
NOT_RCPT = re.compile(r"(?:^|@|\.)(?:outlook\.com|office365\.com|microsoft\.com|exchangelabs\.com|google\.com|"
                      r"googlemail\.com|gmail-smtp-in\.l\.google\.com|mail\.gmail\.com|mimecast\.com|"
                      r"messagelabs\.com|protection\.outlook\.com)$", re.I)
ROLE_WORDS = ("enquiries", "enquiry", "enquire", "info", "sales", "office", "lettings", "letting", "admin", "hello",
              "contact", "accounts", "reception", "mail", "property", "properties", "management", "team",
              "maintenance", "repairs", "lets", "rentals", "help", "support", "estates", "bookings", "general")
GLUED_RE = re.compile(r"^(?:\+?44|0)?\d{3,}(?:" + "|".join(ROLE_WORDS) + r")\b", re.I)

CAUSE_GLUED = "phone number glued to the address (copied wrongly from a website)"
CAUSE_NO_MAILBOX = "mailbox doesn't exist"
CAUSE_NO_DOMAIN = "domain has no mail server"
CAUSE_FULL = "mailbox full"
CAUSE_DISABLED = "mailbox switched off / no longer used"
CAUSE_RESTRICTED = "their server only accepts mail from approved senders"
CAUSE_BLOCK = "blocked as spam (sender reputation)"
CAUSE_TEMP = "temporary problem (the server is retrying)"


@dataclass
class Failure:
    address: str
    status: str = ""            # enhanced status, e.g. 5.1.10 ('' if the notice gives none)
    code: str = ""              # 3-digit SMTP code, e.g. 550
    diag: str = ""              # the server's own words (short)
    kind: str = "hard"          # hard | soft | block
    cause: str = CAUSE_NO_MAILBOX


@dataclass
class NDR:
    failures: list[Failure] = field(default_factory=list)
    quoted_ids: list[str] = field(default_factory=list)     # Message-IDs of the original message(s)
    fmt: str = "generic"                                     # dsn | o365 | gmail | postfix | exim | qmail | mimecast
    delayed: bool = False                                    # a 'still trying' notice, not a failure


# ------------------------------------------------------------------ detection
def is_ndr(hdr, from_addr: str = "") -> bool:
    """Headers alone: a delivery notice (multipart/report, typical subjects, mailer-daemon/postmaster senders)."""
    try:
        ctype = hdr.get_content_type()
        rtype = (hdr.get_param("report-type") or "").lower() if ctype == "multipart/report" else ""
    except Exception:
        ctype, rtype = "", ""
    if ctype == "multipart/report" and rtype in ("", "delivery-status"):
        return True
    frm = (from_addr or parseaddr(str(hdr.get("From", "")))[1]).lower()
    return bool(NDR_SUBJ.search(str(hdr.get("Subject", "")) or "") or NDR_FROM.match(frm))


def _text_of(part) -> str:
    try:
        txt = part.get_content()
    except Exception:
        txt = (part.get_payload(decode=True) or b"").decode("utf-8", "ignore")
    if not isinstance(txt, str):
        txt = str(txt)
    if part.get_content_type() == "text/html":
        txt = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", txt)
        txt = re.sub(r"<br\s*/?>|</p>|</div>|</tr>|</td>|</li>|</h\d>", "\n", txt, flags=re.I)
        txt = html.unescape(re.sub(r"<[^>]+>", " ", txt))
        txt = re.sub(r"[ \t\xa0]+", " ", txt)
    return txt


def _parts(msg) -> tuple[str, list[dict], str]:
    """(readable text of the notice, delivery-status recipient blocks, quoted original headers text)."""
    text, blocks, quoted = [], [], []
    for part in msg.walk():
        ct = part.get_content_type()
        try:
            if ct == "message/delivery-status":
                payload = part.get_payload()
                if isinstance(payload, list):
                    for b in payload:
                        blocks.append({k.lower(): str(v) for k, v in b.items()})
                else:                                   # some parsers leave it as text
                    for chunk in re.split(r"\n\s*\n", str(payload)):
                        d = dict(re.findall(r"^([A-Za-z-]+):\s*(.+)$", chunk, re.M))
                        if d:
                            blocks.append({k.lower(): v for k, v in d.items()})
            elif ct == "message/rfc822":
                inner = part.get_payload(0) if part.is_multipart() else part.get_payload()
                if hasattr(inner, "items"):
                    quoted.append("\n".join(f"{k}: {v}" for k, v in inner.items()))
            elif ct in ("text/rfc822-headers", "message/rfc822-headers"):
                quoted.append(_text_of(part))
            elif ct.startswith("text/"):
                text.append(_text_of(part))
        except Exception:
            continue
    return "\n".join(text), blocks, "\n".join(quoted)


# ------------------------------------------------------------------ classification
def _code_of(s: str) -> tuple[str, str]:
    st = STATUS_RE.search(s or "")
    cd = re.search(r"(?<![\d.\[])\b([245]\d\d)\b(?![\d.\]])", s or "")       # not inside an IP address
    return (st.group(1) if st else ""), (cd.group(1) if cd else "")


def is_glued(address: str) -> bool:
    """'2300enquiries@x.co.uk': a phone number's last digits stuck to the front of a role address."""
    local = (address or "").split("@")[0].lower()
    return bool(GLUED_RE.match(local)) or bool(re.match(r"^\d{4,}[a-z]{3,}", local))


def classify(address: str, status: str, code: str, diag: str, context: str = "") -> tuple[str, str]:
    """(kind, cause) for one failed recipient. kind: hard | soft | block."""
    from leadbot.outreach_mail.common import is_spam_block
    words = f"{diag} {context}".lower()
    # addresses and the recipient's own host names say nothing about a block ("acmeblocks.co.uk", "spam@x")
    dom = (address or "").split("@")[-1].lower()
    plain = EMAIL_RE.sub(" ", words)
    if dom:
        plain = re.sub(r"[\w.-]*" + re.escape(dom), " ", plain)
    if is_spam_block(status or ("5.7.0" if code in ("550", "554") and "5.7" in plain else status), plain) or \
            re.search(r"spamhaus|barracuda|spamcop|blacklist|blocklist|listed (?:at|on|by)|banned sending ip|"
                      r"access denied, banned|5\.7\.(?:6\d\d|7\d\d)|unsolicited mail|poor reputation|"
                      r"sender reputation|bulk mail", plain):
        return "block", CAUSE_BLOCK
    temp = status.startswith("4") or code.startswith("4") or re.search(
        r"will (?:continue to )?(?:retry|try again)|delayed|temporar|try again later|deferred", words)
    if re.search(r"5\.2\.2|4\.2\.2|mailbox (?:is )?full|over ?quota|quota exceeded|insufficient storage|"
                 r"exceeded (?:its|the) storage", words) or status in ("5.2.2", "4.2.2"):
        return "soft", CAUSE_FULL
    if temp and not status.startswith("5"):
        return "soft", CAUSE_TEMP
    if re.search(r"resolver\.rst|not authori[sz]ed to send|only accepts? (?:mail|messages) from|restricted|"
                 r"is not allowed to send|sender not allowed|delivery not authori[sz]ed|access denied\b(?!,)",
                 words) and status != "5.4.1" and not re.search(
                     r"recipientnotfound|user unknown|does not exist|recipient address rejected", words):
        return "hard", CAUSE_RESTRICTED     # (5.4.1 "Recipient address rejected: Access denied" = O365 unknown user)
    if status in ("5.1.2", "5.4.4", "5.4.310", "5.4.312", "5.4.316") or re.search(
            r"domain (?:name )?not found|host or domain name not found|no mx|nxdomain|unrouteable|"
            r"no such domain|domain .{0,30}does(?: not|n't) exist|dns (?:error|lookup|failure)|"
            r"address resolution .{0,60}failed|unable to route|name or service not known", words):
        return "hard", CAUSE_NO_DOMAIN
    if status == "5.2.1" or re.search(r"disabled|inactive|deactivated|suspended|no longer (?:in use|active|"
                                      r"valid|monitored)|account (?:has been )?(?:closed|deleted)", words):
        return "hard", CAUSE_DISABLED
    if is_glued(address):
        return "hard", CAUSE_GLUED
    return "hard", CAUSE_NO_MAILBOX


# ------------------------------------------------------------------ parsing
def _clean_addr(a: str) -> str:
    a = (a or "").strip().strip("<>\"'.,;:()[]").lower()
    if a.startswith("mailto:"):
        a = a[7:]
    return a if EMAIL_RE.fullmatch(a) else ""


def _skip(a: str, ours: set[str]) -> bool:
    if not a or a in ours:
        return True
    local, _, dom = a.partition("@")
    return bool(NDR_FROM.match(a) or NOT_RCPT.search(dom) or local.startswith(("bounce", "noreply", "no-reply")))


def _near(text: str, start: int, span: int = 600) -> str:
    return text[start:start + span]


def parse_ndr(msg, ours: set[str] | None = None) -> NDR | None:
    """Parse a delivery notice. None when it isn't one or no failed recipient can be found."""
    ours = {o.lower() for o in (ours or set())}
    text, blocks, quoted = _parts(msg)
    subj = str(msg.get("Subject", "") or "")
    frm = parseaddr(str(msg.get("From", "")))[1].lower()
    if not (is_ndr(msg, frm) or blocks):
        return None
    ndr = NDR()
    ids_src = "\n".join([str(msg.get("In-Reply-To", "") or ""), str(msg.get("References", "") or "")]
                        + re.findall(r"^\s*(?:Message-ID|In-Reply-To|References)\s*:.*$", quoted + "\n" + text,
                                     re.M | re.I))
    ndr.quoted_ids = list(dict.fromkeys(re.findall(r"<[^<>\s]+@[^<>\s]+>", ids_src)))
    found: dict[str, Failure] = {}
    waiting: set[str] = set()                                  # 'delayed' in the report: still being retried

    def add(addr: str, status: str = "", code: str = "", diag: str = "", context: str = "") -> None:
        a = _clean_addr(addr)
        if _skip(a, ours) or a in found or a in waiting:
            return
        st, cd = status, code
        if not st or not cd:
            s2, c2 = _code_of(f"{diag} {context}")
            st, cd = st or s2, cd or c2
        kind, cause = classify(a, st, cd, diag, context)
        found[a] = Failure(a, st, cd, " ".join((diag or "").split())[:240], kind, cause)

    # 1) standard delivery-status report (Gmail, Exchange, Postfix with DSN, Mimecast ...)
    for b in blocks:
        rcpt = b.get("final-recipient") or b.get("original-recipient") or ""
        action = (b.get("action") or "").lower()
        if not rcpt:
            continue
        if action in ("delayed", "relayed", "delivered", "expanded"):
            if action == "delayed":
                ndr.delayed = True
            waiting.add(_clean_addr(rcpt.split(";", 1)[-1]))
            continue
        addr = rcpt.split(";", 1)[-1]
        diag = b.get("diagnostic-code", "").split(";", 1)[-1]
        add(addr, (b.get("status") or "").strip(), _code_of(diag)[1], diag, text[:400])
        ndr.fmt = "dsn"
    t = text
    # 2) Office 365 / Exchange ("Your message to X couldn't be delivered" / "X wasn't found at dom")
    for m in re.finditer(r"Your message to\s+<?(" + EMAIL + r")>?\s+could(?:n'?t| not) be delivered", t, re.I):
        add(m.group(1), diag=_near(t, m.end()), context=_near(t, m.end(), 2500))
        ndr.fmt = "o365" if ndr.fmt == "generic" else ndr.fmt
    for m in re.finditer(r"(?m)^\s*(" + EMAIL + r")\s*\n?\s*Remote Server returned '([^']+)'", t, re.I):
        add(m.group(1), diag=m.group(2), context=m.group(2))
        ndr.fmt = "o365" if ndr.fmt == "generic" else ndr.fmt
    for m in re.finditer(r"([A-Za-z0-9._%+'-]+)\s+wasn'?t found at\s+([A-Za-z0-9.-]+\.[A-Za-z]{2,})", t, re.I):
        add(f"{m.group(1)}@{m.group(2)}", diag=_near(t, m.start(), 300), context=_near(t, m.start(), 2500))
        ndr.fmt = "o365" if ndr.fmt == "generic" else ndr.fmt
    # 3) Gmail ("Your message wasn't delivered to X because ...", "Address not found")
    for m in re.finditer(r"(?:wasn'?t|was not|couldn'?t be) delivered to\s+<?(" + EMAIL + r")>?", t, re.I):
        add(m.group(1), diag=_near(t, m.end(), 500), context=_near(t, m.start(), 1500))
        ndr.fmt = "gmail" if ndr.fmt == "generic" else ndr.fmt
    # 4) Postfix ("<x@y>: host mx[ip] said: 550 5.1.1 ... (in reply to RCPT TO command)") and qmail ("<x@y>:\nSorry")
    for m in re.finditer(r"(?m)^<(" + EMAIL + r")>:\s*(.*(?:\n(?!\s*\n|<).*){0,6})", t):
        add(m.group(1), diag=m.group(2), context=m.group(2))
        if ndr.fmt == "generic":
            ndr.fmt = "qmail" if re.search(r"#\d\.\d\.\d|sorry", m.group(2), re.I) else "postfix"
    # 5) Exim ("The following address(es) failed:\n\n  x@y\n    host ... 550 ...")
    ex = re.search(r"following address(?:\(es\)|es)? failed:\s*\n(.+?)(?:\n\s*\n\s*(?:-{3,}|Reporting-MTA|"
                   r"The following text|This message was created)|\Z)", t, re.I | re.S)
    if ex:
        chunk = ex.group(1)
        for m in re.finditer(r"(?m)^\s{0,4}<?(" + EMAIL + r")>?\s*$", chunk):
            add(m.group(1), diag=_near(chunk, m.end(), 400), context=_near(chunk, m.end(), 400))
        ndr.fmt = "exim" if ndr.fmt == "generic" else ndr.fmt
    # 6) Mimecast ("... rejected ... Recipient address: x@y" / "550 Invalid Recipient")
    if re.search(r"mimecast", t + subj + frm, re.I):
        for m in re.finditer(r"(?:recipient(?: address)?s?:?|to:)\s*<?(" + EMAIL + r")>?", t, re.I):
            add(m.group(1), diag=_near(t, m.end(), 300), context=_near(t, m.start(), 1200))
        ndr.fmt = "mimecast" if ndr.fmt == "generic" else ndr.fmt
    # 7) last resort: an address near a 5xx/4xx reply in the notice text (never from quoted header lines)
    if not found:
        body = "\n".join(l for l in t.splitlines()
                         if not re.match(r"\s*(?:From|Sender|Return-Path|Reply-To|Message-ID|References|"
                                         r"In-Reply-To|Received|DKIM-Signature|ARC-|Authentication-Results)\s*:",
                                         l, re.I))
        for m in EMAIL_RE.finditer(body):
            ctx_txt = body[max(0, m.start() - 200): m.end() + 400]
            if re.search(r"\b[45]\d\d\b|[45]\.\d\.\d|user unknown|does not exist|not found|no such|rejected|"
                         r"invalid", ctx_txt, re.I):
                add(m.group(0), diag=ctx_txt, context=ctx_txt)
    if not found and quoted:
        to = re.search(r"^To:\s*(.+)$", quoted, re.M | re.I)            # the original's To:, if nothing else
        if to:
            for a in EMAIL_RE.findall(to.group(1)):
                st, cd = _code_of(t)
                if st.startswith("5") or cd.startswith("5"):
                    add(a, st, cd, t[:300], t[:1500])
    ndr.failures = list(found.values())
    if not ndr.failures:
        return ndr if ndr.delayed else None
    return ndr


# ------------------------------------------------------------------ storage
SCHEMA = """
CREATE TABLE IF NOT EXISTS ray_dead_addresses (
  address TEXT PRIMARY KEY,
  domain TEXT,
  first_seen TEXT NOT NULL,
  last_seen TEXT NOT NULL,
  times INTEGER NOT NULL DEFAULT 1,
  status TEXT,
  kind TEXT,
  cause TEXT,
  diag TEXT
);
CREATE INDEX IF NOT EXISTS ray_dead_last ON ray_dead_addresses(last_seen);
CREATE TABLE IF NOT EXISTS ndr_seen (
  ndr_id TEXT PRIMARY KEY,
  seen_at TEXT NOT NULL,
  owner TEXT,
  failures INTEGER
);
"""


def ensure_schema(db) -> None:
    if db.kv_get("bounces_schema") != "1" or not db.one(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ray_dead_addresses'"):
        db.executescript(SCHEMA)
        db.kv_set("bounces_schema", "1")


def _now(ctx) -> str:
    from leadbot.outreach_mail.common import now_uk, utc_str
    return utc_str(now_uk(ctx))


def _since(ctx, days: int) -> str:
    """'YYYY-MM-DD HH:MM:SS' UTC, `days` before the app's clock (17 Dec: SQLite's datetime('now') made the report
    tests depend on the real date - last_seen is written with ctx.now)."""
    from datetime import timedelta

    from leadbot.outreach_mail.common import now_uk, utc_str
    return utc_str(now_uk(ctx) - timedelta(days=days))


def _seen(ctx, ndr_id: str | None) -> bool:
    return bool(ndr_id) and bool(ctx.db.one("SELECT 1 FROM ndr_seen WHERE ndr_id=?", (ndr_id,)))


def _mark_seen(ctx, ndr_id: str | None, owner: str, n: int) -> None:
    if ndr_id:
        ctx.db.execute("INSERT OR IGNORE INTO ndr_seen(ndr_id, seen_at, owner, failures) VALUES (?,?,?,?)",
                       (ndr_id, _now(ctx), owner, n))


def our_addresses(ctx) -> set[str]:
    from leadbot.outreach_mail.common import all_mailboxes
    out = {m.address.lower() for m in all_mailboxes(ctx)}
    for s in getattr(ctx.settings, "seed_inboxes", None) or []:
        out.add(str(getattr(s, "address", s)).lower())
    return out


def bot_message(ctx, ndr: NDR) -> dict | None:
    """The bot's own message this notice is about (by quoted Message-ID), else None."""
    ids = [i for i in ndr.quoted_ids if i]
    if not ids:
        return None
    r = ctx.db.one(f"SELECT * FROM messages WHERE message_id_header IN ({','.join('?' * len(ids))}) "
                   "ORDER BY id DESC LIMIT 1", ids)
    return dict(r) if r else None


BOT_RECENT_DAYS = 14


def owner_message(ctx, ndr: NDR, mailbox: str | None, kind: str | None) -> dict | None:
    """The bot message a notice is about. By quoted Message-ID first. A notice that quotes no Message-ID at all
    (some servers strip it) is still the bot's when the bot emailed that exact address: from an outreach mailbox
    at any time (only the bot uses them), from sales@ in the last 14 days. A notice that quotes other ids is Ray's."""
    orig = bot_message(ctx, ndr)
    if orig is not None or ndr.quoted_ids or not ndr.failures:
        return orig
    from leadbot.outreach_mail.common import today
    q = ("SELECT m.* FROM messages m JOIN contacts c ON c.id=m.contact_id WHERE m.channel='email' AND "
         "m.status='sent' AND lower(c.email) IN (" + ",".join("?" * len(ndr.failures)) + ")")
    args = [f.address for f in ndr.failures]
    if mailbox:
        q += " AND m.mailbox=?"
        args.append(mailbox)
    if kind == "sales" or not mailbox:
        q += " AND substr(m.sent_at,1,10) >= ?"
        args.append((today(ctx) - timedelta(days=BOT_RECENT_DAYS)).isoformat())
    r = ctx.db.one(q + " ORDER BY m.id DESC LIMIT 1", args)
    return dict(r) if r else None


# ------------------------------------------------------------------ the bot's own bounces
def _soft_strikes(ctx, address: str) -> int:
    from leadbot.outreach_mail.common import today
    k = f"soft_bounce:{address}"
    days = set(json.loads(ctx.db.kv_get(k) or "[]"))
    days.add(today(ctx).isoformat())
    ctx.db.kv_set(k, json.dumps(sorted(days)[-10:]))
    return len(days)


def _no_retry(ctx, f) -> None:
    """ENH2 16 Dec: 5.4.1 (recipient rejected / relay denied) -> the domain is not cold-emailed again."""
    try:
        from leadbot.outreach_mail.address_rules import mark_no_retry
        mark_no_retry(ctx.db, f.address, f.status, f.diag or f.cause)
    except Exception:                                            # noqa: BLE001 - never stops bounce handling
        pass


def _move_to_form(ctx, firm_id: int | None) -> bool:
    """After a hard bounce: the firm's form becomes its channel when it has a usable one and no other sendable
    address. Never touches crossed-off firms."""
    if not firm_id:
        return False
    f = ctx.db.one("SELECT * FROM firms WHERE id=?", (firm_id,))
    if not f or f["status"] not in ("verified", "contacted") or f["channel"] != "email":
        return False
    try:
        from leadbot.checker.check import contact_sendable, usable_form
    except Exception:
        return False
    if any(contact_sendable(ctx, c) for c in ctx.db.all("SELECT * FROM contacts WHERE firm_id=?", (firm_id,))):
        return False
    notes = json.loads(f["form_notes"] or "{}") if f["form_notes"] else {}
    if f["form_url"] and usable_form(notes):
        ctx.db.execute("UPDATE firms SET channel='form', updated_at=datetime('now') WHERE id=?", (firm_id,))
        ctx.db.log_event("bounce_channel_switch", firm_id, "bounces", {"to": "form"})
        return True
    return False


def handle_bot_bounce(ctx, ndr: NDR, orig: dict, mailbox: str, count_health: bool = True) -> dict:
    """A notice about the bot's own email: dead address, suppression, form channel, mailbox health.
    count_health=False (back-scan of a notice already counted, or from an earlier day): everything but health."""
    from leadbot.outreach_mail.caps import record_bounce
    from leadbot.outreach_mail.common import alert_once
    out = {"hard": 0, "soft": 0, "block": 0, "moved_to_form": 0}
    sender = orig.get("mailbox") or mailbox
    counted = not count_health
    for f in ndr.failures:
        c = ctx.db.one("SELECT * FROM contacts WHERE lower(email)=?", (f.address,))
        if c is None and orig.get("contact_id"):
            c = ctx.db.one("SELECT * FROM contacts WHERE id=?", (orig["contact_id"],))
        firm_id = (c["firm_id"] if c else None) or orig.get("firm_id")
        kind = f.kind
        if kind == "soft" and f.cause == CAUSE_FULL and _soft_strikes(ctx, f.address) >= 3:
            kind = "hard"                                    # full on 3 different days: treat as dead
        if kind == "block":
            out["block"] += 1
            if not counted:
                record_bounce(ctx, sender, None, spam=True)  # -> check_stop: mailbox stopped (locked restart rule)
                counted = True
            if count_health:
                alert_once(ctx, f"spam_block:{sender}",
                           f"⚠️ A firm's mail server refused a {sender} email as spam ({f.status or f.code}): "
                           f"{f.diag[:160]}\nCold email from {sender} is stopped. Your own emails from it may be "
                           f"affected too.")
            ctx.db.log_event("bounce_block", firm_id, "bounces", {"to": f.address, "status": f.status,
                                                                  "diag": f.diag[:200]})
            continue
        if kind == "soft":
            out["soft"] += 1
            ctx.db.log_event("bounce_soft", firm_id, "bounces", {"to": f.address, "status": f.status,
                                                                 "cause": f.cause})
            continue
        out["hard"] += 1
        if c:
            ctx.db.execute("UPDATE contacts SET verify_status='bad', dead=1, verified_at=datetime('now') "
                           "WHERE id=?", (c["id"],))
        ctx.db.suppress("email", f.address, f"bounced: {f.status or f.code or 'hard'} ({f.cause})", "bounce")
        _no_retry(ctx, f)
        if not counted:
            record_bounce(ctx, sender, c["id"] if c else None)   # health: halve after 2/day, stop above 3%
            counted = True
        if _move_to_form(ctx, firm_id):
            out["moved_to_form"] += 1
        ctx.db.log_event("bounce_hard", firm_id, "bounces", {"to": f.address, "status": f.status, "cause": f.cause,
                                                             "mailbox": sender})
    return out


# ------------------------------------------------------------------ Ray's own bounces
def handle_ray_bounce(ctx, ndr: NDR, when: str | None = None) -> dict:
    """A notice about one of Ray's own sales@ emails: never counted for the bot. Dead addresses are listed for Ray
    and suppressed for the bot."""
    from leadbot.outreach_mail.common import alert_once, today
    ensure_schema(ctx.db)
    out = {"dead": 0, "soft": 0, "block": 0}
    now = when or _now(ctx)
    for f in ndr.failures:
        kind = f.kind
        if kind == "soft" and f.cause == CAUSE_FULL and _soft_strikes(ctx, f.address) >= 3:
            kind = "hard"
        if kind == "block":
            out["block"] += 1
            alert_once(ctx, "ray_spam_block",
                       f"⚠️ One of your own sales@ emails (to {f.address}) was refused as spam "
                       f"({f.status or f.code}). If this repeats, sales@'s reputation is suffering: send fewer "
                       f"emails a day for a while. The bot keeps its own sending checks.")
            ctx.db.log_event("ray_bounce_block", data={"to": f.address, "status": f.status, "diag": f.diag[:200]})
            continue
        if kind == "soft":
            out["soft"] += 1
            continue
        out["dead"] += 1
        ctx.db.execute(
            "INSERT INTO ray_dead_addresses(address, domain, first_seen, last_seen, times, status, kind, cause, diag) "
            "VALUES (?,?,?,?,1,?,?,?,?) ON CONFLICT(address) DO UPDATE SET last_seen=MAX(last_seen, excluded.last_seen), "
            "first_seen=MIN(first_seen, excluded.first_seen), "
            "times=times+1, status=excluded.status, cause=excluded.cause, diag=excluded.diag",
            (f.address, norm_domain(f.address.split("@")[1]), now, now, f.status or f.code, kind, f.cause, f.diag))
        ctx.db.suppress("email", f.address, f"Ray's email bounced: {f.cause}", "ray_bounce")
        _no_retry(ctx, f)
        ctx.db.execute("UPDATE contacts SET verify_status='bad', dead=1 WHERE lower(email)=?", (f.address,))
    if out["dead"]:
        ctx.db.log_event("ray_bounce", data={"dead": out["dead"], "day": today(ctx).isoformat()})
    return out


# ------------------------------------------------------------------ entry points
def handle(ctx, mb, uid, rfc_id, msg, from_addr, out: dict) -> str:
    """From poll_replies: a notice that arrived in one of our mailboxes. Returns 'bot', 'ray' or 'ignored'."""
    ensure_schema(ctx.db)
    if _seen(ctx, rfc_id):
        return "ignored"
    ndr = parse_ndr(msg, our_addresses(ctx))
    orig = owner_message(ctx, ndr, mb.address, mb.kind) if ndr else None
    if ndr is None or (not ndr.failures and ndr.delayed):
        _mark_seen(ctx, rfc_id, "none", 0)
        return "ignored"
    if orig is None:
        if mb.kind == "sales":
            handle_ray_bounce(ctx, ndr)
            _mark_seen(ctx, rfc_id, "ray", len(ndr.failures))
            return "ray"
        _mark_seen(ctx, rfc_id, "none", len(ndr.failures))
        return "ignored"
    from leadbot.outreach_mail.replies import _insert_reply
    f0 = ndr.failures[0]
    _insert_reply(ctx, mb, uid, rfc_id, orig, from_addr, str(msg.get("Subject", "")),
                  f"{f0.status or f0.code} {f0.cause}: {f0.diag}".strip(), "bounce", handled=1)
    out["bounce"] = out.get("bounce", 0) + 1
    handle_bot_bounce(ctx, ndr, orig, mb.address)
    _mark_seen(ctx, rfc_id, "bot", len(ndr.failures))
    return "bot"


def scan(ctx, msg, uid=None) -> dict | None:
    """For the read-only sales@ inbox scan (ray_sync): one notice. Bot notices are left to poll_replies (it counts
    health); Ray's own become dead addresses. Idempotent per notice Message-ID. Never touches the mailbox."""
    ensure_schema(ctx.db)
    rfc = str(msg.get("Message-ID", "") or "").strip() or (f"<scan-uid{uid}>" if uid else None)
    if _seen(ctx, rfc) or (rfc and ctx.db.one("SELECT 1 FROM replies WHERE rfc_message_id=?", (rfc,))):
        return None
    ndr = parse_ndr(msg, our_addresses(ctx))
    if ndr is None or not ndr.failures:
        return None
    sales = getattr(ctx.settings, "sales_mailbox", None)
    if owner_message(ctx, ndr, sales.address if sales else None, "sales") is not None:
        return {"owner": "bot", "failures": len(ndr.failures)}          # poll_replies handles and counts it
    res = handle_ray_bounce(ctx, ndr)
    _mark_seen(ctx, rfc, "ray", len(ndr.failures))
    return {"owner": "ray", **res}


# ------------------------------------------------------------------ one-off back-scan
RESCAN_MAX_BYTES = 262144


def _notice_time(msg) -> str | None:
    from email.utils import parsedate_to_datetime
    try:
        dt = parsedate_to_datetime(str(msg.get("Date")))
    except (TypeError, ValueError, IndexError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def rescan(ctx, days: int = 2) -> dict:
    """Read the last `days` days of every bot mailbox (sales@ All Mail, the outreach inboxes) again, read-only, for
    delivery notices that came in before this code ran (or that the sync skipped). Safe to repeat: each notice is
    handled once. A bot notice the old code already counted (it has a replies row) is not counted for health again;
    nor is one from an earlier day. Ray's own notices go on the dead-address list with their real date."""
    from leadbot import ray_sync as RS
    from leadbot.outreach_mail.common import all_mailboxes, today
    ensure_schema(ctx.db)
    out = {"mailboxes": 0, "messages": 0, "notices": 0, "bot": 0, "ray": 0, "already": 0, "errors": []}
    ours = our_addresses(ctx)
    since = today(ctx) - timedelta(days=max(0, int(days)))
    for mb in all_mailboxes(ctx):
        M = None
        try:
            M = RS._open(mb)
            folder = RS._all_folder(M) if mb.kind == "sales" else "INBOX"
            typ, _ = M.select(f'"{folder}"', readonly=True)
            if typ != "OK":
                raise RuntimeError(f"cannot open {folder}")
            out["mailboxes"] += 1
            for uid in RS._search(M, "SINCE", RS._imap_date(since)):
                out["messages"] += 1
                typ, data = M.uid("FETCH", str(uid), "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT CONTENT-TYPE)])")
                head = next((it[1] for it in data or [] if isinstance(it, tuple) and len(it) > 1), b"")
                h = email.message_from_bytes(head, policy=policy.default)
                if not is_ndr(h, parseaddr(str(h.get("From", "")))[1].lower()):
                    continue
                typ, data = M.uid("FETCH", str(uid), f"(BODY.PEEK[]<0.{RESCAN_MAX_BYTES}>)")
                raw = next((it[1] for it in data or [] if isinstance(it, tuple) and len(it) > 1), b"")
                msg = email.message_from_bytes(raw, policy=policy.default)
                rfc = str(msg.get("Message-ID", "") or "").strip() or f"<rescan-{mb.address}-{uid}>"
                if _seen(ctx, rfc):
                    out["already"] += 1
                    continue
                ndr = parse_ndr(msg, ours)
                if ndr is None or not ndr.failures:
                    _mark_seen(ctx, rfc, "none", 0)
                    continue
                out["notices"] += 1
                when = _notice_time(msg)
                orig = owner_message(ctx, ndr, mb.address, mb.kind)
                if orig is not None:
                    counted = bool(ctx.db.one("SELECT 1 FROM replies WHERE rfc_message_id=?", (rfc,)))
                    if not counted:
                        from leadbot.outreach_mail.replies import _insert_reply
                        f0 = ndr.failures[0]
                        _insert_reply(ctx, mb, uid, rfc, orig, parseaddr(str(msg.get("From", "")))[1].lower(),
                                      str(msg.get("Subject", "")), f"{f0.status or f0.code} {f0.cause}: {f0.diag}".strip(),
                                      "bounce", handled=1)
                    fresh = (when or "")[:10] == today(ctx).isoformat()
                    handle_bot_bounce(ctx, ndr, orig, mb.address, count_health=fresh and not counted)
                    _mark_seen(ctx, rfc, "bot", len(ndr.failures))
                    out["bot"] += 1
                elif mb.kind == "sales":
                    handle_ray_bounce(ctx, ndr, when=when)
                    _mark_seen(ctx, rfc, "ray", len(ndr.failures))
                    out["ray"] += 1
                else:
                    _mark_seen(ctx, rfc, "none", len(ndr.failures))
        except Exception as e:                          # one mailbox failing never stops the others
            out["errors"].append(f"{mb.address}: {type(e).__name__}")
        finally:
            if M is not None:
                try:
                    M.logout()
                except Exception:
                    pass
    ctx.db.log_event("bounces_rescan", data={k: v for k, v in out.items()})
    return out


# ------------------------------------------------------------------ Ray-facing text
def summary_line(ctx, days: int = 1) -> str | None:
    """One line for the daily report (None when nothing bounced)."""
    ensure_schema(ctx.db)
    since = _since(ctx, days)                            # the app's clock (last_seen is written with it), not SQLite's
    bot = ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='bounce_hard' AND ts>=?", (since,), 0)
    rows = ctx.db.all("SELECT cause, COUNT(*) n FROM ray_dead_addresses WHERE last_seen>=? "
                      "GROUP BY cause ORDER BY n DESC", (since,))
    ray = sum(r["n"] for r in rows)
    if not bot and not ray:
        return None
    bits = []
    if bot:
        bits.append(f"bot emails {bot} (addresses blocked, firms moved to forms where possible)")
    if ray:
        top = ", ".join(f"{r['n']} {_short(r['cause'])}" for r in rows[:3])
        bits.append(f"your own emails {ray} dead addresses ({top})")
    return "📭 Bounces: " + " · ".join(bits) + " · /bounces for the list"


def _short(cause: str) -> str:
    return {CAUSE_GLUED: "phone number glued on", CAUSE_NO_MAILBOX: "no such mailbox",
            CAUSE_NO_DOMAIN: "no mail server", CAUSE_FULL: "full", CAUSE_DISABLED: "switched off",
            CAUSE_RESTRICTED: "approved senders only"}.get(cause, cause)


def bounces_text(ctx, days: int = 30, per_cause: int = 12) -> str:
    """The /bounces command: dead addresses from Ray's own emails, grouped by cause, plus the bot's count."""
    ensure_schema(ctx.db)
    since = _since(ctx, days)
    rows = ctx.db.all("SELECT address, cause, times, first_seen FROM ray_dead_addresses WHERE last_seen>=? "
                      "ORDER BY cause, first_seen DESC", (since,))
    bot = ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='bounce_hard' AND ts>=?", (since,), 0)
    if not rows and not bot:
        return f"📭 No bounced addresses in the last {days} days."
    lines = [f"📭 Bounced addresses, last {days} days"]
    if rows:
        lines.append(f"Your own sales@ emails: {len(rows)} dead addresses. Remove these from your lists "
                     "(the bot never emails them):")
        by: dict[str, list] = {}
        for r in rows:
            by.setdefault(r["cause"], []).append(r)
        for cause, items in sorted(by.items(), key=lambda kv: -len(kv[1])):
            lines.append(f"\n• {cause[:1].upper() + cause[1:]} ({len(items)})")
            for r in items[:per_cause]:
                lines.append(f"  {r['address']}" + (f" ×{r['times']}" if r["times"] > 1 else ""))
            if len(items) > per_cause:
                lines.append(f"  …and {len(items) - per_cause} more")
        if any(r["cause"] == CAUSE_GLUED for r in rows):
            lines.append("\nTip: 'phone number glued on' addresses come from websites where a phone number runs "
                         "straight into the email (…2300enquiries@). The real address is usually without the digits.")
    if bot:
        lines.append(f"\nBot emails: {bot} bounced; those addresses are blocked and the firms moved to their "
                     "contact form where they have one.")
    out = "\n".join(lines)
    return out if len(out) <= 3900 else out[:3850].rsplit("\n", 1)[0] + "\n…(list trimmed)"


def quarantine_glued(ctx) -> int:
    """One-off / nightly: contacts whose address looks like a phone number glued to a role address are never
    emailed (verify_status 'bad', suppressed). Returns how many were quarantined."""
    n = 0
    for c in ctx.db.all("SELECT id, email FROM contacts WHERE dead=0 AND (verify_status IS NULL OR "
                        "verify_status!='bad') AND email GLOB '[0-9+]*'"):
        if is_glued(c["email"]):
            ctx.db.execute("UPDATE contacts SET verify_status='bad', dead=1 WHERE id=?", (c["id"],))
            ctx.db.suppress("email", c["email"], CAUSE_GLUED, "bounces")
            n += 1
    if n:
        ctx.db.log_event("quarantine_glued", data={"contacts": n})
    return n


if __name__ == "__main__":                              # python -m leadbot.bounces --rescan-days 2
    import argparse

    from leadbot.context import build_context
    ap = argparse.ArgumentParser(description="Read recent delivery notices again (read-only) and file them.")
    ap.add_argument("--rescan-days", type=int, default=2)
    a = ap.parse_args()
    _ctx = build_context()
    r = rescan(_ctx, a.rescan_days)
    print(f"Read {r['messages']} messages in {r['mailboxes']} mailboxes: {r['notices']} new notices "
          f"({r['bot']} about the bot's emails, {r['ray']} about Ray's own), {r['already']} already handled."
          + (f" Errors: {', '.join(r['errors'])}" if r["errors"] else ""))
    print(summary_line(_ctx) or "No bounces to list.")
