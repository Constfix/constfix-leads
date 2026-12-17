"""Which firms became real work - recorded automatically, safely (BLOCKB P3; research R2 round 2 Q2).

`outcomes` is Ray's Telegram-tap table: warm.py reads it to move warm leads and time Ray's nudges, so nothing automatic
ever goes there. This module keeps its own table, `lead_outcomes`, one row per classified human answer:

    kind     job | approved | positive | neutral | stop | complaint
    source   bot_reply (a reply to the bot's own message) | ray_inbox (a reply in sales@ to Ray's own mail / forms)
             | fixflo_jobs (a Fixflo job / works order: that agency already sends ConstFix work)
    first_touch  bot_form | bot_email | ray_form_dec | ray_email | unknown   (the earliest contact before it)
    ref      'reply:<replies.id>' | 'ray:<sha1 of Message-ID>' | 'fixflo:<sha1 of Message-ID>'  (unique: idempotent)

Never stored: message text, names, addresses. Never written: outcomes, suppression, firms.status (ray_sync keeps its own
stop handling; a stop here is counted, never acted on). Automatic mail (acknowledgements, booking confirmations, form
copies) is never an outcome.
Writers: replies._insert_reply (bot replies, as they are classified), ray_sync._inbox_message (keyword rules only, no
AI - and only from a domain we contacted first, so vendors / services never count), the Fixflo notices, and a one-off
read-only backfill (replies table + the sales@ inbox over ray_sync's 180-day look-back; BODY.PEEK, read-only folder).
Readers: finder/source_score (positives), the report line.
Read-only (diagnostics allowlist):  python -m leadbot.lead_outcomes --report [--days 30]
"""
from __future__ import annotations

import argparse
import hashlib
import re
import sys
from email.utils import parseaddr

from .db import norm_domain

SCHEMA = """
CREATE TABLE IF NOT EXISTS lead_outcomes (
  id INTEGER PRIMARY KEY,
  domain TEXT NOT NULL,
  firm_id INTEGER,
  kind TEXT NOT NULL,              -- job | approved | positive | neutral | stop | complaint
  category TEXT,                   -- the reply category / keyword rule that matched (never text)
  source TEXT NOT NULL,            -- bot_reply | ray_inbox | fixflo_jobs
  first_touch TEXT,                -- bot_form | bot_email | ray_form_dec | ray_email | unknown
  ref TEXT UNIQUE NOT NULL,
  seen_at TEXT,
  created_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS lead_outcomes_domain ON lead_outcomes(domain);
"""
KIND = {"job": "job", "approved": "approved", "interested": "positive", "price": "positive", "certs": "positive",
        "call": "positive", "question": "positive", "keep_on_file": "neutral", "other": "neutral", "stop": "stop",
        "complaint": "complaint", "declined": "stop"}     # ENH-C 17 Dec: a polite no counts as a stop
GOOD = ("job", "approved", "positive")
BACKFILL_KEY = "lead_outcomes:inbox_backfill"
BACKFILL_UID = "lead_outcomes:inbox_backfill_uid"
BACKFILL_PER_RUN = 1500


def ensure_table(db) -> None:
    db.executescript(SCHEMA)


def _sha(s: str) -> str:
    return hashlib.sha1((s or "").strip().lower().encode()).hexdigest()[:20]


def _firm_of(db, domain: str | None):
    if not domain:
        return None
    return db.one("SELECT id FROM firms WHERE domain=? ORDER BY id LIMIT 1", (domain,))


def first_touch(db, domain: str | None, firm_id: int | None, before: str | None) -> str:
    """The earliest contact we made before `before` (ISO date/time): the bot's form / email, Ray's December forms,
    Ray's own email; 'unknown' when none."""
    cut = (before or "9999")[:10]
    best: tuple[str, str] | None = None
    if firm_id:
        r = db.one("SELECT channel, MIN(substr(sent_at,1,10)) d FROM messages WHERE firm_id=? AND status='sent' AND "
                   "sent_at IS NOT NULL AND substr(sent_at,1,10) <= ? GROUP BY channel ORDER BY d LIMIT 1",
                   (firm_id, cut))
        if r and r["d"]:
            best = (r["d"], "bot_form" if r["channel"] == "form" else "bot_email")
    if domain:
        for r in db.all("SELECT source, contacted_on FROM contact_history WHERE domain=? AND replied=0 AND "
                        "contacted_on <= ? AND (source LIKE 'forms_used:%' OR source='ray_sent') AND "
                        "source != 'forms_used:worked_not_sent'", (domain, cut)):
            kind = "ray_form_dec" if r["source"].startswith("forms_used:") else "ray_email"
            if best is None or (r["contacted_on"] or "") < best[0]:
                best = (r["contacted_on"] or "", kind)
    return best[1] if best else "unknown"


def contacted_first(db, domain: str | None, before: str | None) -> bool:
    """We reached this domain before its mail (Ray's forms / sent mail, or the bot's message to its firm)."""
    if not domain:
        return False
    cut = (before or "9999")[:10]
    if db.one("SELECT 1 FROM contact_history WHERE domain=? AND contacted_on <= ? AND (source LIKE 'forms_used:%' OR "
              "source='ray_sent' OR source LIKE 'whatsapp_log:%') AND source != 'forms_used:worked_not_sent' LIMIT 1",
              (domain, cut)):
        return True
    return db.one("SELECT 1 FROM messages m JOIN firms f ON f.id=m.firm_id WHERE f.domain=? AND m.status='sent' AND "
                  "substr(m.sent_at,1,10) <= ? LIMIT 1", (domain, cut)) is not None


def record(db, *, domain: str, firm_id: int | None, kind: str, category: str | None, source: str, ref: str,
           seen_at: str | None, first: str | None = None) -> bool:
    ensure_table(db)
    if not domain or kind not in KIND.values():
        return False
    cur = db.execute("INSERT OR IGNORE INTO lead_outcomes(domain, firm_id, kind, category, source, first_touch, ref, "
                     "seen_at) VALUES (?,?,?,?,?,?,?,?)",
                     (domain, firm_id, kind, category, source,
                      first or first_touch(db, domain, firm_id, seen_at), ref, seen_at))
    return bool(cur.rowcount)


# ---------------------------------------------------------------- writer 1: the bot's own replies
def from_reply(db, reply_id: int) -> bool:
    from .checker.rules import FREEMAIL
    from .finder.source_score import automated
    r = db.one("SELECT * FROM replies WHERE id=?", (reply_id,))
    if r is None or r["category"] not in KIND or automated(r):
        return False                                       # bounce / ooo / acknowledgement / form copy: no outcome
    dom = None
    if r["firm_id"]:
        f = db.one("SELECT domain FROM firms WHERE id=?", (r["firm_id"],))
        dom = f["domain"] if f else None
    if not dom:
        a = parseaddr(r["from_addr"] or "")[1].lower()
        d = norm_domain(a) if "@" in a else None
        dom = d if d and d not in FREEMAIL else None
    return record(db, domain=dom, firm_id=r["firm_id"], kind=KIND[r["category"]], category=r["category"],
                  source="bot_reply", ref=f"reply:{reply_id}", seen_at=r["received_at"])


def backfill_replies(db) -> int:
    ensure_table(db)
    return sum(1 for r in db.all("SELECT id FROM replies WHERE category IS NOT NULL ORDER BY id") if from_reply(db, r["id"]))


# ---------------------------------------------------------------- writer 2: Ray's inbox (keyword rules only)
def classify_text(subject: str, clean: str, is_reply: bool) -> str:
    """The bot's own keyword rules, no AI: an approval statement, then stop / complaint, then the reply rules, else
    question / other."""
    from .outreach_mail.replies import RULES, approved_us
    from .ray_sync import verdict
    if approved_us(clean):
        return "approved"
    v = verdict(subject, clean, is_reply)
    if v:
        return v
    for cat, rx in RULES:
        if re.search(rx, clean or "", re.I):
            return cat
    return "question" if "?" in (clean or "") else "other"


def from_inbox(db, *, message_id: str, domain: str, subject: str, clean: str, is_reply: bool,
               day: str | None) -> bool:
    if not contacted_first(db, domain, day):
        return False                                       # a vendor / service / stranger: never an outcome
    cat = classify_text(subject, clean, is_reply)
    f = _firm_of(db, domain)
    return record(db, domain=domain, firm_id=f["id"] if f else None, kind=KIND[cat], category=cat, source="ray_inbox",
                  ref="ray:" + _sha(message_id or f"{domain}|{day}|{subject}"), seen_at=day)


# ---------------------------------------------------------------- writer 3: Fixflo job notices
def from_fixflo(db, msg, marked: dict) -> int:
    """A Fixflo job / works order: the agency already sends ConstFix work - kind job for the domains it named."""
    mid = str(msg.get("Message-ID", "") or "")
    n = 0
    for dom in marked.get("domains") or []:
        f = _firm_of(db, dom)
        n += record(db, domain=dom, firm_id=f["id"] if f else None, kind="job", category="fixflo job notice",
                    source="fixflo_jobs", ref="fixflo:" + _sha(f"{mid}|{dom}"), seen_at=None, first="unknown")
    return n


# ---------------------------------------------------------------- one-off read-only inbox backfill
def backfill_inbox(ctx, M) -> dict:
    """Ray's inbox over ray_sync's look-back (180 days), read-only, in steps of BACKFILL_PER_RUN messages (cursor in
    kv), only writer 2's rows - nothing else ray_sync does is repeated (no stops, no alerts, no history rows)."""
    from email import policy
    from email.parser import BytesParser
    from email.utils import parsedate_to_datetime
    from datetime import timedelta
    from . import ray_sync as RS
    from .checker.rules import FREEMAIL
    from .outreach_mail.replies import BOUNCE_SUBJ, automated_kind, strip_quoted
    db = ctx.db
    out = {"messages": 0, "rows": 0}
    if db.kv_get(BACKFILL_KEY) == "done":
        return {**out, "done": True}
    ensure_table(db)
    backfill_replies(db)
    own = RS._own_domains(ctx)
    since = (ctx.now() - timedelta(days=RS.INBOX_LOOKBACK_DAYS)).date()
    last = int(db.kv_get(BACKFILL_UID, "0") or 0)
    mb = ctx.settings.sales_mailbox
    uids = [u for u in RS._search(M, "SINCE", RS._imap_date(since), "NOT", "FROM", f'"{mb.address}"') if u > last]
    todo = uids[:BACKFILL_PER_RUN]
    bot_ids = {RS._norm_msgid(r["message_id_header"]) for r in
               db.all("SELECT message_id_header FROM messages WHERE message_id_header IS NOT NULL")}
    for i in range(0, len(todo), RS.INBOX_BATCH):
        chunk = todo[i:i + RS.INBOX_BATCH]
        typ, data = M.uid("FETCH", ",".join(map(str, chunk)), f"(BODY.PEEK[]<0.{RS.SNIPPET_BYTES}>)")
        if typ != "OK":
            break
        for item in data or []:
            if not (isinstance(item, tuple) and len(item) > 1):
                continue
            out["messages"] += 1
            msg = BytesParser(policy=policy.default).parsebytes(item[1] or b"")
            frm = parseaddr(str(msg.get("From", "")))[1].lower()
            dom = norm_domain(frm) if "@" in frm else None
            if not dom or "." not in dom or dom in own or dom in FREEMAIL or "fixflo" in dom:
                continue
            thread = RS._ids(str(msg.get("In-Reply-To", ""))) | RS._ids(str(msg.get("References", "")))
            subject = str(msg.get("Subject", "") or "")
            if thread & bot_ids or msg.get_content_type() == "multipart/report" or BOUNCE_SUBJ.search(subject):
                continue
            full = RS._snippet_text(msg)
            clean = strip_quoted(full)[:3000]
            if automated_kind(msg, frm, subject, full, clean)[0]:
                continue
            try:
                dt = parsedate_to_datetime(str(msg.get("Date"))) if msg.get("Date") else None
                day = dt.date().isoformat() if dt else None
            except (TypeError, ValueError, IndexError):
                day = None
            is_reply = bool(thread) or bool(re.match(r"(?i)\s*(?:re|aw|sv|antw)\s*:", subject))
            out["rows"] += from_inbox(db, message_id=str(msg.get("Message-ID", "")), domain=dom, subject=subject,
                                      clean=clean, is_reply=is_reply, day=day)
        db.kv_set(BACKFILL_UID, str(chunk[-1]))
    if len(uids) <= BACKFILL_PER_RUN:
        db.kv_set(BACKFILL_KEY, "done")
    db.log_event("lead_outcomes_backfill", source="sales", data=out)
    return out


# ---------------------------------------------------------------- read-only report
def report_line(db, days: int = 30) -> str | None:
    try:
        rows = db.all("SELECT kind, COUNT(*) n FROM lead_outcomes WHERE COALESCE(seen_at, created_at) >= "
                      "date('now', ?) GROUP BY kind", (f"-{int(days)} days",))
    except Exception:                                    # noqa: BLE001 - no table yet
        return None
    k = {r["kind"]: r["n"] for r in rows}
    if not k:
        return None
    touch = db.all("SELECT first_touch, COUNT(*) n FROM lead_outcomes WHERE kind IN ('job','approved','positive') "
                   "AND COALESCE(seen_at, created_at) >= date('now', ?) GROUP BY first_touch ORDER BY n DESC",
                   (f"-{int(days)} days",))
    return (f"Outcomes, last {days} days: jobs {k.get('job', 0)} · approved {k.get('approved', 0)} · positive "
            f"{k.get('positive', 0)} · neutral {k.get('neutral', 0)} · stops {k.get('stop', 0)}"
            + (f" · complaints {k['complaint']}" if k.get("complaint") else "")
            + ("; good ones by first touch: " + ", ".join(f"{r['first_touch']} {r['n']}" for r in touch) if touch else ""))


def report(db, days: int = 30) -> str:
    line = report_line(db, days) or f"Outcomes, last {days} days: none recorded yet"
    lines = [line]
    try:
        for r in db.all("SELECT source, kind, COUNT(*) n FROM lead_outcomes GROUP BY source, kind ORDER BY source, n DESC"):
            lines.append(f"  {r['source']}: {r['kind']} {r['n']}")
        lines.append(f"  inbox backfill: {db.kv_get(BACKFILL_KEY) or 'not finished'}")
    except Exception:                                    # noqa: BLE001
        pass
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.lead_outcomes", description="Read-only outcomes report.")
    ap.add_argument("--report", action="store_true", help="the report (default)")
    ap.add_argument("--days", type=int, default=30)
    a = ap.parse_args(argv)
    from .audit import RODB
    from .config import load_settings
    print(report(RODB(load_settings().db_path), max(1, min(a.days, 365))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
