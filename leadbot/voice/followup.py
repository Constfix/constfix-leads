"""The details email after an AI call (FOLLOWUP 17 Dec; Ray approved the idea 16:42 UK: "when someone gives an email
on a call, the bot sends Ray's approved intro plus the insurance certificate and capability statement within a
minute, while they still remember Sarah").

Trigger (decide()): a REAL call (never a robot / simulated call; a test call only to Ray's own test phone, and then
only to his own test address - VOICE_TEST_EMAIL on the Settings page or limits voice.followup.test_to - else skipped)
that ended ('done', outcome 'talked') with:
  - the contractors' address the caller gave, read back by Sarah and CONFIRMED (voice_calls.email_confirmed_at, set
    by the session only on a clear 'yes' to the read-back; cleared when a new address is given);
  - their agreement to get our details (that confirmed address IS the call flow's 'send details' step: Sarah asks
    where to email our details, reads it back, and says "Thank you, we'll email the details to that address.");
  - no opt-out ('don't call' / 'remove us' / consent withdrawn), no 'not interested', no 'don't email', and the 'yes'
    to the read-back was not marked unsure by the hearing.
The address then goes through the email lane's own rules (fail closed): never free-mail, never Ray's never_use list
(info@, 020 8144 8113), the do-not-contact / suppression lists (address, domain and its twins, company name, the
number called), bounced-before and 5.4.1 domains, MX now, the company matched to a checked firm that is a corporate
subscriber (PECR; firms.is_corporate = 1), Ray's hold list, the director check for a named address
(checker/officers.director_hold), and at most one details email a firm in voice.followup.repeat_days.

Sending: from sales@constfix.co.uk only (never info@), the same SMTP sender and checks as the email lane
(outreach_mail.common.build_email / smtp_send: plain text, List-Unsubscribe, identity check), counted in sales@'s
health (bounces / complaints), held while sales@ is stopped. Not a cold email: not counted in the cold caps, its own
cap voice.followup.per_day. A messages row (kind 'call_followup') carries the Message-ID so a bounce or a reply is
matched to the firm. One email per call, idempotent: the call row is claimed ('sending') before the SMTP call; a crash
or a retry never sends twice ('sending' older than 10 minutes = sent, result unknown).

Wording (Ray approved 17 Dec 16:54 UK): his own first line "Thanks for speaking with Sarah just now.", then his
approved big-manager email (outreach_mail.writer BIG_MANAGER_VARIANTS 'email-big-1'; the 'properties' ask for firms
that don't manage blocks) without its last sentence ("I'm happy to send our insurance and accreditation documents."
- they are attached), the opt-out line and his signature; subject: his approved 'Approved contractor enquiry –
ConstFix Ltd'. No other new words. An edit changes draft_sha() and nothing is sent until FOLLOWUP_APPROVED_SHA is
re-pinned on Ray's approval. The email never calls Sarah a person (checked in code).

Attachments: config/company_profile.yaml documents (shipped in the image under docs/company/): the insurance
certificate and the capability statement (Ray 16:54: its '£120 + VAT call-out' is right; switch
voice.followup.attach_capability), never the SafeContractor certificate (attach: false), never the CHAS certificate
here. A missing file holds the email.

When: the job voice_followup runs every 30 s in its own lane, so the email goes about a minute after the call,
inside voice.followup.send_hours (default 08:00-20:00 UK, any day: a requested follow-up, not a cold email - OPEN
DECISION). 'just now' must stay true: an email not sent within NOW_MINUTES (30) of the call's end is never sent
(Ray approved no other timing words). Recorded on the call: voice_calls.details_state / details_why /
details_emailed_at / details_msg_id (the Mini App's call list: 'details emailed at 14:02').
Read-only report: python -m leadbot.voice.followup --report
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import smtplib
import socket
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

UK = ZoneInfo("Europe/London")

# ---------------------------------------------------------------- the wording (Ray's decision)
# Ray approved 17 Dec 16:54 UK (via the lead): the first line, his own version, word for word; everything else in the
# email is his already-approved big-manager email and subject. Any edit changes draft_sha(): nothing is sent until he
# approves the new text and FOLLOWUP_APPROVED_SHA is re-pinned (tests/test_followup.py fails until then).
FOLLOWUP_WORDING_APPROVED = True           # APPROVED by Ray 17 Dec 16:54 UK (only Ray's approval changes this)
FIRST_LINE = "Thanks for speaking with Sarah just now."     # Ray's version (he dropped 'our assistant')
SUBJECT_LABEL = "bm-B"                     # Ray's approved subject (writer.BIG_MANAGER_SUBJECTS)
RAY_VARIANT = "email-big-1"                # Ray's approved big-manager email (writer.BIG_MANAGER_VARIANTS)
DROPPED = "I'm happy to send our insurance and accreditation documents."   # taken out: they are attached
FOLLOWUP_APPROVED_SHA = "7d7c086bdc8df197dcd1e9d617b2b9e98e41e8d8bb40cc8b45b4d767c6c04f03"   # Ray, 16:54 UK
FROM_ADDRESS = "sales@constfix.co.uk"      # never info@
# 'just now' is true only this soon after the call ended: later than this the email is not sent (Ray approved no
# other timing words)
NOW_MINUTES = 30
MAX_WORDS = 140                            # before the sign-off (Ray's email ~110 + the call line)
DOC_KEYS = ("insurance", "capability")     # the only documents this email may carry
NEVER_DOCS = ("safecontractor", "chas")

DEFAULTS = {"enabled": True, "send_hours": {"days": [0, 1, 2, 3, 4, 5, 6], "start": "08:00", "end": "20:00"},
            "per_day": 30, "repeat_days": 14, "attach_capability": True, "test_to": "",
            "test_before_approval": False}
OK_OUTCOMES = ("talked",)
NO_FIRM_STATUS = ("dnc", "excluded", "client")
SENDING_STALE_MIN = 10
MAX_TRIES = 3
ROBOT_TOKENS = ("rb-", "sim-")
ROBOT_TRANSPORTS = ("sim", "loopback", "robot")
DONT_EMAIL = re.compile(r"(?i)\b(?:don'?t|do not|please don'?t|no need to|no point|not worth)\s+(?:\w+\s+){0,2}"
                        r"(?:send(?:ing)?|email(?:ing)?|e-mail(?:ing)?)\b|\b(?:no|not by) emails?\b")
STATE_WORDS = {"sent": "details emailed", "dry_run": "details email (dry run, not sent)", "held": "details email waiting",
               "sending": "details email sending", "skipped": "details not emailed", "failed": "details email failed"}


def subject() -> str:
    from ..outreach_mail.writer import BIG_MANAGER_SUBJECTS
    return BIG_MANAGER_SUBJECTS[SUBJECT_LABEL]


def draft_texts() -> list[str]:
    """The texts Ray approved for this email (the new line; which of his subjects; the sentence taken out)."""
    return [FIRST_LINE, "subject: " + subject(), "dropped: " + DROPPED]


def draft_sha() -> str:
    return hashlib.sha256("\n".join(draft_texts()).encode()).hexdigest()


def wording_approved() -> bool:
    """FOLLOWUP_WORDING_APPROVED and the draft is still exactly the one Ray approved."""
    return bool(FOLLOWUP_WORDING_APPROVED) and bool(FOLLOWUP_APPROVED_SHA) and draft_sha() == FOLLOWUP_APPROVED_SHA


class WordingError(ValueError):
    pass


# ---------------------------------------------------------------- settings
def cfg(ctx) -> dict:
    from collections.abc import Mapping

    from ..limits import thaw
    try:
        v = ctx.limits.get("voice", "followup", default=None)
    except Exception:                                    # noqa: BLE001 - a bare test context
        v = None
    return {**DEFAULTS, **(thaw(v) if isinstance(v, Mapping) else {})}


def _on(v) -> bool:
    return v is True or str(v).strip().lower() in ("1", "true", "on", "yes")


def _hm(s) -> int:
    h, m = str(s).split(":")
    return int(h) * 60 + int(m)


def ensure(db) -> None:
    """voice_calls with the follow-up columns (calls.FOLLOWUP_COLS, added to old tables by calls.ensure)."""
    from .calls import ensure as calls_ensure
    calls_ensure(db)


def _utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _parse(s) -> datetime | None:
    try:
        return datetime.strptime(str(s)[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _now(ctx, now: datetime | None) -> datetime:
    n = now or ctx.now()
    return n.replace(tzinfo=UK) if n.tzinfo is None else n


# ---------------------------------------------------------------- timing
def send_at(ctx, now: datetime) -> datetime | None:
    """None = may send now; else the UK time the send window next opens."""
    w = cfg(ctx).get("send_hours") or DEFAULTS["send_hours"]
    days, start, end = list(w.get("days", range(7))), _hm(w.get("start", "08:00")), _hm(w.get("end", "20:00"))
    local = now.astimezone(UK)
    t = local.hour * 60 + local.minute
    if local.weekday() in days and start <= t < end:
        return None
    for add in range(0, 8):
        d = (local + timedelta(days=add)).date()
        cand = datetime(d.year, d.month, d.day, start // 60, start % 60, tzinfo=UK)
        if cand.weekday() in days and cand > local:
            return cand
    return None


def just_now(ended: datetime | None, now: datetime) -> bool:
    """Ray's approved line says 'just now': true only within NOW_MINUTES of the call's end."""
    return ended is not None and timedelta(0) <= now - ended <= timedelta(minutes=NOW_MINUTES)


# ---------------------------------------------------------------- documents
def documents(ctx) -> tuple[list[dict], str | None]:
    """([{key, path, label}], why held). The insurance certificate always; the capability statement only with
    voice.followup.attach_capability; never the SafeContractor or CHAS certificate."""
    from ..registrations import profile
    want = ["insurance"] + (["capability"] if _on(cfg(ctx).get("attach_capability")) else [])
    have = profile.documents()
    out = []
    for key in want:
        d = have.get(key)
        if d is None:
            raw = ((profile._load_file().get("documents") or {}).get(key) or {})
            return [], f"the {raw.get('label') or key} is missing on the server ({profile.DOCS_DIR / str(raw.get('file', '?'))})"
        name = Path(d["path"]).name.lower()
        if key not in DOC_KEYS or any(n in name for n in NEVER_DOCS):
            return [], f"refused document {name}"
        out.append({"key": key, **d})
    return out, None


# ---------------------------------------------------------------- the email
def body_for(ctx, firm) -> str:
    """The email body: Ray's approved first line, then his approved big-manager email without its documents offer
    (they are attached), the opt-out line and his signature. Never a person's name ('Hello,')."""
    from ..outreach_mail import writer as W
    p1, p2 = W.BIG_MANAGER_VARIANTS[RAY_VARIANT]
    if DROPPED not in p2:
        raise WordingError("Ray's email changed: the documents offer to take out is not in it")
    p2 = " ".join(p2.replace(DROPPED, "").split())
    blocks = bool(firm is not None and W._manages_blocks(ctx, firm))
    if not blocks:
        p2 = p2.replace(W.BLOCKS_ASK, W.PROPERTIES_ASK)
    return W.compose(None, [FIRST_LINE, " ".join(p1.split()), p2], "email")


def check(body: str, subj: str | None = None) -> list[str]:
    from ..facts import check_text
    probs = list(check_text(body, subj if subj is not None else subject(), first_email=True,
                            max_words=MAX_WORDS).problems)
    # Sarah is an AI: the email never calls her a person, staff or a colleague (house rule, in code)
    if re.search(r"(?i)\b(?:she|her|herself|colleague|our (?:team member|receptionist|manager|secretary|staff)|"
                 r"Sarah (?:from|in|at) (?:our|the) (?:office|team))\b", body):
        probs.append("body: words that make Sarah sound like a person")
    if FIRST_LINE not in body:
        probs.append("body: Ray's approved call line is missing")
    return probs


def build(ctx, mb_address: str, to: str, subject: str, body: str, docs: list[dict]):
    from ..outreach_mail.common import build_email
    em = build_email(ctx, mb_address, to, subject, body)
    for d in docs:
        em.add_attachment(Path(d["path"]).read_bytes(), maintype="application", subtype="pdf",
                          filename=Path(d["path"]).name)
    return em


# ---------------------------------------------------------------- who it may go to
def _row(ctx, call):
    return ctx.db.one("SELECT * FROM call_consent WHERE id=?", (call["consent_id"],))


def is_robot(call) -> bool:
    keys = call.keys()
    tok = str(call["token"] or "") if "token" in keys else ""
    return (tok.startswith(ROBOT_TOKENS) or str(call["transport"] or "").lower() in ROBOT_TRANSPORTS
            or str((call["provider_ref"] if "provider_ref" in keys else "") or "").lower() == "robot")


def ray_test_phone(ctx, row) -> bool:
    if row is None:
        return False
    if row["line"] == "test":
        return True
    from .calls import _settings_phone
    return bool(row["number"]) and row["number"] == _settings_phone()


def test_address(ctx) -> str | None:
    """Ray's own address for test calls: Settings VOICE_TEST_EMAIL, else limits voice.followup.test_to."""
    v = (os.environ.get("VOICE_TEST_EMAIL") or str(cfg(ctx).get("test_to") or "")).strip().lower()
    return v if re.fullmatch(r"[a-z0-9._%+'-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}", v) else None


def never_use(ctx, address: str) -> str | None:
    from ..facts import identity_problem
    try:
        never = [str(n).lower().replace(" ", "") for n in (ctx.limits.get("identity", "never_use", default=()) or ())]
    except Exception:                                    # noqa: BLE001
        never = []
    a = (address or "").lower().replace(" ", "")
    if a in never or identity_problem(a):
        return "on Ray's never-use list"
    return None


def link_firm(ctx, row, email: str | None):
    """The checked firm the company is: its name (the hand-off's own match), else the address's domain."""
    from .handoff import _link_firm
    fid = _link_firm(ctx, row)
    if fid is None and email and "@" in email:
        from ..db import norm_domain
        dom = norm_domain(email.split("@", 1)[1]) or email.split("@", 1)[1]
        ids = [r["id"] for r in ctx.db.all("SELECT id FROM firms WHERE domain=?", (dom,))]
        fid = ids[0] if len(ids) == 1 else None
    return ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,)) if fid else None


def _confirm_unsure(tx: list[dict]) -> bool:
    """The caller's 'yes' to the read-back (the turn before 'Thank you, we'll email the details ...') was marked
    unsure by the hearing."""
    from . import script
    for i in range(len(tx) - 1, 0, -1):
        t = tx[i]
        if t.get("who") == "ai" and str(t.get("text") or "").startswith(script.EMAIL_THANKS):
            prev = next((x for x in reversed(tx[:i]) if x.get("who") == "them"), None)
            return bool(prev and "unsure" in str(prev.get("note") or ""))
    return False


def _address_rules(ctx, email: str, firm) -> tuple[str, str] | None:
    """('skip' | 'hold', why) from the email lane's own rules on the address and the firm, else None."""
    from ..checker import gate, rules
    from ..outreach_mail import address_rules as AR
    from . import script
    kind = script.email_kind(email)
    if kind == "freemail":
        return "skip", "a free personal mailbox (PECR: never)"
    if kind == "bad":
        return "skip", "not a usable address"
    why = never_use(ctx, email)
    if why:
        return "skip", f"the address is {why}"
    local, _, dom = email.partition("@")
    if AR.GLUED.match(local) or not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", dom) or dom.startswith("www."):
        return "skip", "malformed address"
    db = ctx.db
    if db.is_suppressed("email", email):
        return "skip", "the address is on the do-not-contact / bounce list"
    hit = rules.suppressed_domain(db, dom)
    if hit:
        return "skip", f"suppressed domain {hit}"
    twin = AR.bounced_twin(db, email)
    if twin:
        return "skip", f"the same mailbox bounced at a twin domain ({twin})"
    if dom in AR.no_retry_domains(db):
        return "skip", "their mail server rejected us before (5.4.1)"
    if firm is None:
        return "skip", "the company is not matched to a checked firm: corporate status unknown (PECR, fail closed)"
    if (firm["status"] or "") in NO_FIRM_STATUS:
        return "skip", f"firm status is {firm['status']}"
    contacts = db.all("SELECT * FROM contacts WHERE firm_id=?", (firm["id"],))
    why = gate._suppression(ctx, firm, contacts) or gate.held_for_ray(ctx, firm)
    if why:
        return "skip", why
    if firm["is_corporate"] != 1:
        return "skip", "not confirmed corporate (PECR)"
    if kind == "person":
        try:
            from ..checker.officers import director_hold
            why = director_hold(ctx, {"email": email}, firm)
        except Exception as e:                           # noqa: BLE001 - fail closed
            why = f"the director check failed ({type(e).__name__})"
        if why:
            return "skip", f"named address held: {why}"
    mx = AR.MX_LOOKUP(AR.domain_of(email))
    if mx is False:
        return "skip", "no mail server (MX) for the domain"
    if mx is None:
        return "hold", "mail server lookup failed just now (tried again)"
    return None


def decide(ctx, call, now: datetime) -> dict:
    """{'action': send | hold | skip | wait, 'why', 'to', 'firm', 'row', 'test'} for one ended call."""
    c = cfg(ctx)
    out = {"action": "skip", "why": "", "to": None, "firm": None, "row": None, "test": bool(call["test"])}

    def res(action, why, **kw):
        return {**out, "action": action, "why": why, **kw}
    if is_robot(call):
        return res("skip", "robot / simulated call: never emailed")
    if call["state"] != "done":
        return res("wait", "call not ended")
    email = (call["email_given"] or "").strip().lower()
    if not email:
        return res("skip", "no email given")
    if not call["email_confirmed_at"]:
        return res("skip", "address not confirmed on the call (read-back)")
    if call["outcome"] == "opted_out":
        return res("skip", "asked not to be contacted")
    if call["outcome"] not in OK_OUTCOMES:
        return res("skip", f"call outcome {call['outcome']}")
    row = _row(ctx, call)
    if row is None or row["state"] == "withdrawn" or row["withdrawn_at"]:
        return res("skip", "consent withdrawn")
    try:
        tx = json.loads(call["transcript"] or "[]") or []
    except (TypeError, ValueError):
        tx = []
    them = [str(t.get("text") or "") for t in tx if t.get("who") == "them"]
    from .quality import NOT_INTERESTED
    if any(NOT_INTERESTED.search(t) for t in them):
        return res("skip", "they said they're not interested")
    if any(DONT_EMAIL.search(t) for t in them):
        return res("skip", "they asked us not to email")
    if _confirm_unsure(tx):
        return res("skip", "their 'yes' to the read-back was unclear on the line")
    if not _on(c.get("enabled")):
        return res("skip", "switched off (limits voice.followup.enabled)")
    ended = _parse(call["ended_at"])
    if not just_now(ended, now):
        return res("skip", f"too late for Ray's 'just now' line (over {NOW_MINUTES} min after the call)")
    test = bool(call["test"])
    if test:
        if not ray_test_phone(ctx, row):
            return res("skip", "a test call to a firm's row: never emailed")
        to = test_address(ctx)
        if not to:
            return res("skip", "test call: no test address set (Settings: VOICE_TEST_EMAIL)")
        if never_use(ctx, to):
            return res("skip", "test address is on Ray's never-use list")
        if not wording_approved() and not _on(c.get("test_before_approval")):
            return res("skip", "the email wording waits for Ray's approval (voice/followup.py)")
        firm = None
    else:
        if not wording_approved():
            return res("skip", "the email wording waits for Ray's approval (voice/followup.py)")
        if row["state"] != "ok":
            return res("skip", f"consent row {row['state']}")
        from .consent import suppressed
        why = suppressed(ctx, row)
        if why:
            return res("skip", why)
        firm = link_firm(ctx, row, email)
        got = _address_rules(ctx, email, firm)
        if got:
            return res(got[0], got[1], firm=firm, row=row)
        to = email
        days = int(c.get("repeat_days") or 14)
        since = _utc(now - timedelta(days=days))
        prev = ctx.db.one("SELECT v.details_emailed_at FROM voice_calls v LEFT JOIN call_consent r ON r.id=v.consent_id "
                          "WHERE v.id!=? AND v.details_state='sent' AND v.details_emailed_at>=? AND v.test=0 AND "
                          "(lower(v.email_given)=? OR v.consent_id=?) LIMIT 1", (call["id"], since, email,
                                                                                call["consent_id"]))
        if prev is None and firm is not None:
            prev = ctx.db.one("SELECT sent_at AS details_emailed_at FROM messages WHERE firm_id=? AND "
                              "kind='call_followup' AND status IN ('sent','sending') AND sent_at>=? LIMIT 1",
                              (firm["id"], since))
        if prev is not None:
            return res("skip", f"details already emailed to this firm on {str(prev['details_emailed_at'])[:10]}")
    # ---- what may wait (tried again on the next run, until NOW_MINUTES after the call)
    if ctx.paused:
        return res("hold", "the bot is paused", to=to, firm=firm, row=row)
    mb = getattr(ctx.settings, "sales_mailbox", None)
    if mb is None:
        return res("hold", "sales@ is not set up", to=to, firm=firm, row=row)
    if str(mb.address).lower() != FROM_ADDRESS:
        return res("hold", "the sending mailbox is not sales@constfix.co.uk", to=to, firm=firm, row=row)
    from ..outreach_mail.caps import day_state, mailbox_row
    if mailbox_row(ctx, mb.address)["state"] == "stopped" or day_state(ctx, mb.address) == "stopped":
        return res("hold", "sales@ is stopped by the email health rules", to=to, firm=firm, row=row)
    docs, why = documents(ctx)
    if why:
        return res("hold", why, to=to, firm=firm, row=row)
    at = send_at(ctx, now)
    if at is not None:
        return res("hold", f"outside the send hours: at {at:%a %H:%M} UK", to=to, firm=firm, row=row)
    sent_today = ctx.db.scalar("SELECT COUNT(*) FROM voice_calls WHERE details_state IN ('sent','sending') AND "
                               "details_emailed_at>=?", (_utc(now - timedelta(hours=24)),), 0)
    if sent_today >= int(c.get("per_day") or 0):
        return res("hold", "today's details-email cap reached (voice.followup.per_day)", to=to, firm=firm, row=row)
    return res("send", "", to=to, firm=firm, row=row, docs=docs)


# ---------------------------------------------------------------- recording
def _mark(ctx, call_id: int, state: str, why: str = "", **cols) -> None:
    sets = ", ".join(["details_state=?", "details_why=?"] + [f"{k}=?" for k in cols])
    ctx.db.execute(f"UPDATE voice_calls SET {sets} WHERE id=?", (state, why[:200] or None, *cols.values(), call_id))


def _retryable(e: BaseException) -> bool:
    """Errors that happen before the message is handed over: never delivered, safe to try again."""
    if isinstance(e, (smtplib.SMTPConnectError, smtplib.SMTPAuthenticationError, smtplib.SMTPHeloError,
                      smtplib.SMTPSenderRefused, ConnectionRefusedError, socket.gaierror)):
        return True
    return isinstance(e, smtplib.SMTPDataError) and 400 <= int(getattr(e, "smtp_code", 0) or 0) < 500


def recover(ctx, now: datetime) -> int:
    """'sending' older than SENDING_STALE_MIN: the bot stopped during the SMTP call - it may have gone, so it counts
    as sent (result unknown) and is never sent again."""
    cut = _utc(now - timedelta(minutes=SENDING_STALE_MIN))
    rows = ctx.db.all("SELECT id, details_msg_id FROM voice_calls WHERE details_state='sending' AND "
                      "COALESCE(details_emailed_at, '')<=?", (cut,))
    for r in rows:
        ctx.db.execute("UPDATE voice_calls SET details_state='sent', details_why='result unknown (bot stopped while "
                       "sending)' WHERE id=? AND details_state='sending'", (r["id"],))
        if r["details_msg_id"]:
            ctx.db.execute("UPDATE messages SET status='sent', blocked_reason='result unknown (bot stopped while "
                           "sending)' WHERE id=? AND status='sending'", (r["details_msg_id"],))
    return len(rows)


def send_one(ctx, call, plan: dict, now: datetime, send=None) -> str:
    """Claim the call, write, send once. -> sent | dry_run | held | failed | skipped | lost (claimed elsewhere)."""
    from ..outreach_mail.common import bump, smtp_send, utc_str
    mb = ctx.settings.sales_mailbox
    ts = utc_str(now)
    cur = ctx.db.execute("UPDATE voice_calls SET details_state='sending', details_why=NULL, details_emailed_at=?, "
                         "details_tries=COALESCE(details_tries,0)+1 WHERE id=? AND COALESCE(details_state,'') IN "
                         "('','held')", (ts, call["id"]))
    if not cur.rowcount:
        return "lost"
    firm = plan.get("firm")
    try:
        body = body_for(ctx, firm)
        probs = check(body)
        if probs:
            raise WordingError("; ".join(probs)[:180])
        em = build(ctx, mb.address, plan["to"], subject(), body, plan["docs"])
    except Exception as e:                               # noqa: BLE001 - never sent: a wording / file problem
        _mark(ctx, call["id"], "skipped", f"not written: {type(e).__name__}: {e}"[:200], details_emailed_at=None)
        ctx.db.log_event("voice_followup_blocked", firm["id"] if firm else None, "voice",
                         {"call": call["id"], "why": str(e)[:160]})
        return "skipped"
    msgid = em["Message-ID"]
    mid = None
    if firm is not None:
        mid = ctx.db.insert(
            "INSERT INTO messages(firm_id, contact_id, channel, kind, mailbox, subject, body, variant, body_variant, "
            "status, created_at, sent_at, message_id_header) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (firm["id"], None, "email", "call_followup", mb.address, subject(), body, "call-fu-1", RAY_VARIANT,
             "dry_run" if ctx.dry_run else "sending", ts, ts, msgid))
        ctx.db.execute("UPDATE voice_calls SET details_msg_id=? WHERE id=?", (mid, call["id"]))
    if ctx.dry_run:
        _mark(ctx, call["id"], "dry_run", "dry run: nothing emailed")
        ctx.db.log_event("voice_followup_dry_run", firm["id"] if firm else None, "voice", {"call": call["id"]})
        return "dry_run"
    try:
        (send or smtp_send)(mb, em)
    except Exception as e:                               # noqa: BLE001
        code = int(getattr(e, "smtp_code", 0) or 0)
        if isinstance(e, smtplib.SMTPRecipientsRefused):
            code, _txt = next(iter(e.recipients.values()), (0, b""))
            code = int(code or 0)
        retry = _retryable(e) and int(call["details_tries"] or 0) + 1 < MAX_TRIES
        why = f"{type(e).__name__} {code or ''}".strip()
        if mid:
            ctx.db.execute("UPDATE messages SET status='failed', sent_at=NULL, blocked_reason=? WHERE id=?",
                           (why[:200], mid))
        if isinstance(e, smtplib.SMTPRecipientsRefused) and code >= 500:
            ctx.db.suppress("email", plan["to"], f"refused {code} (call details email)", "bounce")
            from ..outreach_mail.caps import record_bounce
            record_bounce(ctx, mb.address, None)
        _mark(ctx, call["id"], "held" if retry else "failed", why, details_emailed_at=None)
        ctx.db.log_event("voice_followup_failed", firm["id"] if firm else None, "voice",
                         {"call": call["id"], "why": why[:120], "retry": retry})
        if not retry:
            from ..outreach_mail.common import alert_once
            alert_once(ctx, f"followup_fail:{call['id']}", f"AI call: the details email after the call failed ({why}). "
                       "Not tried again (it may have gone).", kind="problem")
        return "held" if retry else "failed"
    _mark(ctx, call["id"], "sent", "", details_emailed_at=ts)
    if mid:
        ctx.db.execute("UPDATE messages SET status='sent' WHERE id=?", (mid,))
    bump(ctx, mb.address, "sent")
    ctx.db.log_event("voice_followup_sent", firm["id"] if firm else None, "voice",
                     {"call": call["id"], "docs": [d["key"] for d in plan["docs"]], "test": bool(call["test"])})
    return "sent"


def run(ctx, now: datetime | None = None, send=None, limit: int = 10) -> dict:
    """Job voice_followup (every 30 s): every ended call with an address not decided yet (or held)."""
    out = {"sent": 0, "dry_run": 0, "held": 0, "skipped": 0, "failed": 0}
    try:
        ensure(ctx.db)
    except Exception:                                    # noqa: BLE001 - no voice tables yet: nothing to do
        return out
    now = _now(ctx, now)
    recover(ctx, now)
    since = _utc(now - timedelta(days=2))
    rows = ctx.db.all("SELECT * FROM voice_calls WHERE state='done' AND email_given IS NOT NULL AND "
                      "COALESCE(details_state,'') IN ('','held') AND COALESCE(ended_at, started_at)>=? ORDER BY id "
                      "LIMIT ?", (since, int(limit)))
    for call in rows:
        plan = decide(ctx, call, now)
        act = plan["action"]
        if act == "wait":
            continue
        if act in ("skip", "hold"):
            if call["details_state"] != act or (call["details_why"] or "") != plan["why"][:200]:
                _mark(ctx, call["id"], "skipped" if act == "skip" else "held", plan["why"])
                ctx.db.log_event(f"voice_followup_{'skipped' if act == 'skip' else 'held'}", None, "voice",
                                 {"call": call["id"], "why": plan["why"][:160]})
            out["skipped" if act == "skip" else "held"] += 1
            continue
        res = send_one(ctx, call, plan, now, send)
        if res in out:
            out[res] += 1
    return out


# ---------------------------------------------------------------- what the app / hand-off show
def words(call) -> str:
    """'details emailed at 14:02' / 'details not emailed: why' / '' (nothing to say)."""
    keys = call.keys() if hasattr(call, "keys") else ()
    st = call["details_state"] if "details_state" in keys else None
    if not st:
        return ""
    if st == "sent":
        t = _parse(call["details_emailed_at"])
        return f"details emailed at {t.astimezone(UK):%H:%M}" if t else "details emailed"
    why = (call["details_why"] if "details_why" in keys else "") or ""
    return f"{STATE_WORDS.get(st, st)}" + (f": {why}" if why else "")


def report(db) -> str:
    from ..registrations import profile
    lines = [f"Details email after AI calls (wording approved by Ray: {'yes' if wording_approved() else 'NO'}; "
             f"draft sha {draft_sha()[:12]}; first line '{FIRST_LINE}'; subject '{subject()}')"]
    for key in DOC_KEYS:
        raw = ((profile._load_file().get("documents") or {}).get(key) or {})
        p = profile.DOCS_DIR / str(raw.get("file", "?"))
        lines.append(f"  {key}: {p} - " + (f"{p.stat().st_size // 1024} KB" if p.is_file() else "MISSING"))
    try:
        for r in db.all("SELECT COALESCE(details_state,'not looked at') s, COUNT(*) n FROM voice_calls WHERE "
                        "email_given IS NOT NULL GROUP BY s"):
            lines.append(f"  calls with an address: {r['s']} {r['n']}")
        for r in db.all("SELECT id, test, details_state, details_why, details_emailed_at FROM voice_calls WHERE "
                        "details_state IS NOT NULL ORDER BY id DESC LIMIT 10"):
            lines.append(f"  call {r['id']}{' (test)' if r['test'] else ''}: {words(r)}")
    except Exception:                                    # noqa: BLE001 - columns not there yet
        lines.append("  no details emails yet (columns not created)")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.voice.followup",
                                 description="Details emails after AI calls: read-only report.")
    ap.add_argument("--report", action="store_true")
    ap.parse_args(argv)
    from ..audit import RODB
    from ..config import load_settings
    print(report(RODB(load_settings().db_path)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
