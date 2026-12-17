"""send_gate: the last check right before any cold send (email or form). Fails closed.
gmail_seen_domain: read-only IMAP search of sales@ (All Mail) for any mail involving a domain."""
from __future__ import annotations

import imaplib
import json
import re
import threading
from datetime import date

from ..db import norm_domain
from . import rules
from .check import contact_sendable

_imap_factory = imaplib.IMAP4_SSL          # tests swap this for a fake
_conns: dict[tuple[str, str], object] = {}
_lock = threading.Lock()                    # one IMAP connection is shared: never interleave commands
TERM_RE = re.compile(r"(?:[a-z0-9._%+-]+@)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}")
COLD_KINDS = ("first", "followup", "prospect", "rotation")
NOT_REAL_REPLY = ("bounce", "ooo", "autoack", "newsletter")   # automatic mail is never a reply
WA_NOT_TOUCH = ("not_on_whatsapp", "auto_reply")
# Ray's own emails from sales@ (ray_sync, source 'ray_sent'). Coordinator decision (15 Dec): they block bot contact
# for the 30-day gap only, and never count as one of the bot's cold messages: after 30 days a FIRST form or email is
# allowed, they don't use up the cold follow-up, and rotation still needs an earlier form from the bot.
RAY_CHANNEL = "email_ray"


def bot_touches(past: list[tuple[date, str]]) -> list[tuple[date, str]]:
    """The touches that were cold messages from the bot / Ray's form runs (not Ray's own day-to-day emails)."""
    return [p for p in past if p[1] != RAY_CHANNEL]


class GmailError(RuntimeError):
    pass


# ---------------------------------------------------------------- Gmail (read-only)
def _all_mail(conn) -> str:
    try:
        typ, rows = conn.list()
        for r in rows or []:
            line = r.decode() if isinstance(r, bytes) else str(r)
            if "\\All" in line:
                m = re.search(r'"([^"]+)"\s*$', line)
                if m:
                    return f'"{m.group(1)}"'
    except imaplib.IMAP4.error:
        pass
    return '"[Gmail]/All Mail"'


def _connect(mb):
    conn = _imap_factory(mb.imap_host, mb.imap_port)
    conn.login(mb.username, mb.password)
    typ, _ = conn.select(_all_mail(conn), readonly=True)     # EXAMINE: the mailbox is never changed
    if typ != "OK":
        raise GmailError("cannot open All Mail")
    return conn


def _count(conn, query: str) -> int:
    typ, data = conn.search(None, "X-GM-RAW", '"' + query.replace("\\", "").replace('"', "") + '"')
    if typ != "OK":
        raise GmailError("search failed")
    return len((data[0] or b"").split()) if data else 0


def gmail_hits(ctx, term: str) -> dict[str, int]:
    """term = domain or full address. -> {'total', 'received', 'sent'}. Raises GmailError (callers fail closed)."""
    mb = ctx.settings.sales_mailbox
    if mb is None:
        raise GmailError("sales mailbox not configured")
    term = term.strip().lower()
    if not TERM_RE.fullmatch(term):
        raise GmailError("bad search term")
    q = term if "@" in term else "@" + term
    queries = [f"from:{q} OR to:{q} OR cc:{q} OR bcc:{q}", f"from:{q}", f"from:me (to:{q} OR cc:{q} OR bcc:{q})"]
    key = (mb.imap_host, mb.username)
    with _lock:
        return _hits_locked(mb, key, queries)


# Subject words of automatic mail (form acknowledgements, auto-replies, out of office). Gmail X-GM-RAW can't take
# quoted phrases here (quotes are stripped), so single words only.
AUTO_SUBJECT_WORDS = ("automatic", "autoreply", "auto", "thank", "thanks", "received", "receipt", "confirmation",
                      "confirmed", "submission", "submitted", "acknowledgement", "acknowledgment", "notification",
                      "office", "copy", "noreply")


def gmail_rotation_hits(ctx, term: str, days: int) -> dict[str, int]:
    """For the 2-week form rotation. -> {'recent_sent': mail from sales@ to them in the last `days` days,
    'human_received': mail from them whose subject doesn't look automatic}. Raises GmailError (fail closed)."""
    mb = ctx.settings.sales_mailbox
    if mb is None:
        raise GmailError("sales mailbox not configured")
    term = term.strip().lower()
    if not TERM_RE.fullmatch(term):
        raise GmailError("bad search term")
    q = term if "@" in term else "@" + term
    queries = [f"from:me (to:{q} OR cc:{q} OR bcc:{q}) newer_than:{int(days)}d",
               f"from:{q} -from:noreply -subject:({' OR '.join(AUTO_SUBJECT_WORDS)})"]
    with _lock:
        recent, human = _counts_locked(mb, (mb.imap_host, mb.username), queries)
    return {"recent_sent": recent, "human_received": human}


def _counts_locked(mb, key, queries) -> list[int]:
    for attempt in (1, 2):
        try:
            conn = _conns.get(key) or _connect(mb)
            _conns[key] = conn
            return [_count(conn, x) for x in queries]
        except (imaplib.IMAP4.error, OSError, GmailError) as e:
            old = _conns.pop(key, None)
            try:
                old and old.logout()
            except Exception:
                pass
            if attempt == 2:
                raise GmailError(f"gmail {type(e).__name__}") from None
    raise GmailError("unreachable")


def _hits_locked(mb, key, queries) -> dict[str, int]:
    for attempt in (1, 2):
        try:
            conn = _conns.get(key) or _connect(mb)
            _conns[key] = conn
            total, received, sent = (_count(conn, x) for x in queries)
            return {"total": total, "received": received, "sent": sent}
        except (imaplib.IMAP4.error, OSError, GmailError) as e:
            old = _conns.pop(key, None)
            try:
                old and old.logout()
            except Exception:
                pass
            if attempt == 2:
                raise GmailError(f"gmail {type(e).__name__}") from None
    raise GmailError("unreachable")


def gmail_seen_domain(ctx, domain: str) -> bool:
    """True if sales@ has any sent or received mail involving the domain. Raises GmailError if it cannot tell."""
    return gmail_hits(ctx, norm_domain(domain) or domain)["total"] > 0


# ---------------------------------------------------------------- history
def _day(s: str | None) -> date | None:
    try:
        return date.fromisoformat((s or "")[:10])
    except ValueError:
        return None


_TWIN_IDX: dict = {}           # (id(db), path) -> ((max contact_history rowid, max replies id), {label: {domains}})


def _twin_index(db) -> dict[str, set[str]]:
    """Review A7: one label -> domains map of Ray's history and the reply senders, rebuilt only when a row was added
    (two cheap MAX lookups per call) - not two full-table LIKE scans for every touches() call."""
    try:
        mark = (db.scalar("SELECT MAX(rowid) FROM contact_history", (), 0),
                db.scalar("SELECT MAX(id) FROM replies", (), 0))
    except Exception:                                # noqa: BLE001
        return {}
    key = (id(db), str(getattr(db, "path", "")))
    hit = _TWIN_IDX.get(key)
    if hit and hit[0] == mark:
        return hit[1]
    idx: dict[str, set[str]] = {}
    for sql in ("SELECT DISTINCT domain AS d FROM contact_history WHERE domain IS NOT NULL",
                "SELECT DISTINCT from_domain AS d FROM replies WHERE from_domain IS NOT NULL"):
        try:
            rows = db.all(sql)
        except Exception:                            # noqa: BLE001 - an old table without from_domain
            rows = []
        for r in rows:
            lab = rules._label(r["d"])
            if len(lab) >= 5:
                idx.setdefault(lab, set()).add(r["d"])
    _TWIN_IDX[key] = (mark, idx)
    return idx


def twin_domains(db, domains) -> set[str]:
    """BLOCKB R10 (live 16 Dec: #2658 BRINPAT MANAGEMENT LTD is brinpat.com; a person wrote to sales@ from brinpat.co.uk
    - contact_history ray_inbox replied=1 on the twin - and the gate never saw it): other domains in Ray's history or
    the replies with the same name on another ending, or a hyphen twin (labels of 5+ letters, as for exclusions)."""
    idx = _twin_index(db)
    out: set[str] = set()
    for d in domains:
        lab = rules._label(d)
        if len(lab) >= 5:
            out |= idx.get(lab, set())
    return out - set(domains)


def touches(ctx, firm) -> tuple[list[tuple[date, str]], bool]:
    """All earlier outbound touches (our messages + forms-used + WhatsApp log) and whether they ever replied."""
    db, fid = ctx.db, firm["id"]
    domains = {d for d in (firm["domain"], norm_domain(firm["website"])) if d}
    out: set[tuple[date, str]] = set()
    # 'sent', plus forms that were submitted (sent_at is only set once the button was clicked) but showed no
    # confirmation, or whose result is unknown: they may well have arrived, so they count as a contact.
    for m in db.all("SELECT channel, sent_at, created_at FROM messages WHERE firm_id=? AND (status IN ('sent','sending') "
                    "OR (channel='form' AND status='failed' AND sent_at IS NOT NULL))", (fid,)):
        out.add((_day(m["sent_at"] or m["created_at"]) or date.min, m["channel"]))
    replied = False
    twins = twin_domains(db, domains)             # BLOCKB R10: the same firm on another ending / hyphen spelling
    hist = list(db.history_for(domains, firm["name"]))
    if twins:
        seen_ids = {h["id"] for h in hist}
        hist += [h for h in db.all(f"SELECT * FROM contact_history WHERE domain IN ({','.join('?' * len(twins))})",
                                   tuple(twins)) if h["id"] not in seen_ids]
    # by index (domain, or a shared name variant): same rows as scanning the table with same_firm_name
    for h in hist:
        replied |= bool(h["replied"])
        if h["source"] == "forms_used:worked_not_sent":     # skipped / CAPTCHA / failed: nothing reached them
            continue
        if h["source"].startswith("whatsapp_log:") and h["source"].split(":", 1)[1] in WA_NOT_TOUCH:
            continue
        out.add((_day(h["contacted_on"]) or date.min, h["channel"] or "?"))
    doms = sorted(domains | twins)
    cats = db.all("SELECT category FROM replies WHERE firm_id=?"
                  + (f" OR from_domain IN ({','.join('?' * len(doms))})" if doms else ""), (fid, *doms))
    replied |= any(r["category"] not in NOT_REAL_REPLY for r in cats)
    return sorted(out), replied


def next_touch(ctx, firm_id: int) -> str | None:
    """Which cold message a firm could get next: 'first', 'followup' (one earlier touch, e.g. the forms-used firms)
    or None. send_gate still decides; this only tells Agents 4/5 which kind to ask for."""
    firm = ctx.db.one("SELECT * FROM firms WHERE id=?", (firm_id,))
    if firm is None:
        return None
    past, replied = touches(ctx, firm)
    bot = bot_touches(past)
    return None if replied else "first" if not bot else "followup" if len(bot) == 1 else None


def next_form_kind(ctx, firm) -> str | None:
    """Forms: 'first' if nothing has reached them yet, else 'rotation' (every forms.rotation_days, Ray 15 Dec)."""
    past, replied = touches(ctx, firm)
    if replied:
        return None
    if not bot_touches(past):
        return "first"            # nothing from the bot yet (Ray's own emails only block the 30-day gap)
    return "rotation" if any(ch == "form" for _, ch in past) else None   # emailed only: email rules apply


# ---------------------------------------------------------------- the gate
def send_gate(ctx, firm_id: int, channel: str, kind: str = "first", *, assist: bool = False) -> tuple[bool, str]:
    """assist=True (agent 14, CAPTCHA assist): the same rules, except that a CAPTCHA on the form is allowed,
    because Ray solves it himself. Only leadbot.assist passes it."""
    try:
        ok, reason = _gate(ctx, firm_id, channel, kind, assist)
    except Exception as e:
        ok, reason = False, f"gate error ({type(e).__name__}): blocked"
    try:
        ctx.db.log_event("send_gate", firm_id, "checker", {"ok": ok, "reason": reason, "channel": channel, "kind": kind,
                                                            **({"assist": True} if assist else {})})
    except Exception:
        pass
    return ok, reason


def held_for_ray(ctx, firm) -> str | None:
    """contact_rules.hold_for_ray {domain: reason}: the firm's own domain (www or not) is held -> reason. Exact
    domains only: a hold never reaches another firm (twins of EXCLUDED domains are rules.suppressed_domain's job)."""
    try:
        hold = ctx.limits.get("contact_rules", "hold_for_ray", default={}) or {}
    except Exception:          # noqa: BLE001
        return None
    if not hold:
        return None
    mine = {d for d in (norm_domain(firm["domain"]), norm_domain(firm["website"])) if d}
    for dom, why in dict(hold).items():
        if (norm_domain(str(dom)) or str(dom)) in mine:
            return str(why or "held for Ray")
    return None


def out_of_area_hold(ctx, firm) -> str | None:
    """EMAIL1 17 Dec (live: Collins Residential, RG21 Basingstoke, 16th in the 17 Dec 08:00 cold-email order): the checker's
    out-of-area districts (rules.OUT_DISTRICTS - Hampshire GU / RG, RG9 Henley, CO10 Sudbury; switch
    fixflags area_county_districts) reach firms verified before 17 Dec only through the one-time re-judge, 200 an hour,
    oldest first - after the send lanes would reach some of them. So a firm whose stored postcode is in one of those
    districts is held at send time (every cold kind, forms and email) until the re-judge of this version KEPT it (it
    found an in-area postcode on the firm's own site). Fail closed; nothing is changed on the firm."""
    d = rules.out_district(firm["postcode"] if "postcode" in firm.keys() else None)
    if not d:
        return None
    try:
        from .rejudge import KV
        if ctx.db.kv_get(f"{KV}{firm['id']}") == "kept":
            return None
    except Exception:                                    # noqa: BLE001 - no re-judge record: held
        pass
    where = rules.OUT_DISTRICTS_WORDS.get(d, "outside our area")
    return f"postcode district {d} ({where}) is outside our area - held until the re-check"


def trade_name_hold(ctx, firm) -> str | None:
    """TRADES1 17 Dec (live: Primelectrics Limited, verified as a 'managing agent', in the 17 Dec cold-email order): a
    firm whose NAME is a trade contractor's (oddities.trade_name: electrician, plumber, builder, maintenance /
    installation firm ...; no lets / manages word in it; never a finder / seller) is held at send time (every cold kind)
    until the one-time re-judge of this version KEPT it (its own headline says it lets / manages property). Ray's own
    past form firms (source forms_used) are his choice and never held here. Fail closed; nothing is changed on the
    firm."""
    if (firm["source"] if "source" in firm.keys() else "") == "forms_used":
        return None
    from . import oddities
    word = oddities.trade_name(firm["name"], firm["segment"] if "segment" in firm.keys() else None)
    if not word:
        return None
    try:
        from .rejudge import KV
        if ctx.db.kv_get(f"{KV}{firm['id']}") == "kept":
            return None
    except Exception:                                    # noqa: BLE001 - no re-judge record: held
        pass
    return f"name looks like a trade contractor ('{word}') - held until the re-check reads its own site"


def _suppression(ctx, firm, contacts) -> str | None:
    db = ctx.db
    hit = rules.suppressed_domain(db, firm["domain"], firm["website"])
    if hit:
        return f"suppressed domain {hit}"
    for c in contacts:
        dom = c["email"].split("@")[1]
        if db.is_suppressed("email", c["email"]) or (dom not in rules.FREEMAIL and rules.suppressed_domain(db, dom)):
            return f"suppressed address {c['email']}"
    hit = rules.suppressed_name(db, firm["name"])
    if hit:
        return f"suppressed name '{hit}'"
    for p in firm_phones(db, firm):
        if rules.suppressed_phone(db, p):
            return "suppressed phone number"
    return None


def firm_phones(db, firm) -> list[str]:
    """The firm's phone numbers: firms.phones (written by the checker), else the last 'verified' event (older firms),
    """
    try:
        if "phones" in firm.keys() and firm["phones"]:
            return list(json.loads(firm["phones"]) or [])
    except (ValueError, TypeError):
        pass
    ev = db.one("SELECT data FROM events WHERE firm_id=? AND type='verified' ORDER BY id DESC LIMIT 1", (firm["id"],))
    try:
        return list(json.loads(ev["data"] or "{}").get("phones", [])) if ev else []
    except (ValueError, TypeError):
        return []


def _gate(ctx, firm_id: int, channel: str, kind: str, assist: bool = False) -> tuple[bool, str]:
    db = ctx.db
    if ctx.paused:
        return False, "paused"
    if kind == "registration":                # agent 7: a firm's own supplier / contractor registration form
        return _registration_gate(ctx, firm_id)
    if kind not in COLD_KINDS:
        return False, f"send_gate clears cold messages only (kind={kind})"
    if channel not in ("email", "form"):
        return False, f"unknown channel {channel}"
    firm = db.one("SELECT * FROM firms WHERE id=?", (firm_id,))
    if firm is None:
        return False, "unknown firm"
    from . import subcontract           # LEAD3: contractors that subcontract - OFF until Ray approves the wording
    if (firm["segment"] or "") == subcontract.SEGMENT:
        why = subcontract.gate_block(ctx, firm, channel, kind)
        if why:
            return False, why
    # agent 5 (16 Dec): a tenants' repair portal (Fixflo / Dwellant) is never a place for our message
    from leadbot.portal_hosts import portal_of
    if channel == "form" and portal_of(firm["form_url"]):
        return False, "form is on a tenants' repair portal (never ours to use)"
    if channel == "form":           # agent 10: filtered before sending (human check / mailto / broken / 404)
        from leadbot.forms.prefilter import gate_block
        why = gate_block(ctx, firm_id, assist=assist)
        if why:
            return False, why
    if firm["status"] not in ("verified", "contacted"):
        return False, f"firm status is {firm['status']}"
    why = out_of_area_hold(ctx, firm)              # EMAIL1 17 Dec: never contacted before the re-check reaches it
    if why:
        return False, why
    from .records import verified_on_sic_only        # BLOCKB R8: never contacted on the SIC 68320 label alone
    if (firm["source"] or "") != "forms_used" and verified_on_sic_only(db, firm_id):
        return False, "verified only on its SIC code (its own site shows no target type): checked again first"
    held = held_for_ray(ctx, firm)                 # BUG2 (16 Dec pre-flight): Ray decides first; held, never deleted
    if held:
        return False, held
    from . import big_managers           # IMP4 (Ray 16 Dec): big block managers and Fixflo / Dwellant users get
    lane = big_managers.lane(ctx, firm) if firm["channel"] == "email" else None   # emails instead of forms
    big, who = bool(lane), big_managers.lane_label(lane)
    rules_cfg = ctx.limits.get("contact_rules", default={}) or {}
    if rules_cfg.get("corporate_only", True) and firm["is_corporate"] != 1:
        return False, "not confirmed corporate (PECR)"
    if rules_cfg.get("require_fact_quote", True) and kind != "rotation" and \
            not (firm["fact_quote"] and firm["fact_url"]) and not rules.is_fact_fallback(ctx, firm) and \
            not (big and channel == "email"):
        return False, "no fact quote (no quote, no send)"
    if kind == "rotation" and channel != "form":
        return False, "rotation is for contact forms only"
    if big and kind == "rotation":
        return False, f"{who}: moved to the email lane (no more forms)"
    if assist and channel != "form":
        return False, "CAPTCHA assist is for contact forms only"
    if kind not in ("followup", "rotation") and channel != firm["channel"] and \
            not (assist and firm["channel"] in ("form", "assist")):
        return False, f"channel {channel} but the checker chose {firm['channel']}"
    contacts = db.all("SELECT * FROM contacts WHERE firm_id=?", (firm_id,))
    why = _suppression(ctx, firm, contacts)
    if why:
        return False, why
    why = trade_name_hold(ctx, firm)               # TRADES1 17 Dec: a trade contractor's name, until the re-check
    if why:                                        # (after the do-not-contact lists: their reason wins)
        return False, why
    from . import firm_types        # agent 13 (after the suppression lists): a council / NHS / police / Royal Parks firm verified before the rule
    pb = firm_types.early(ctx, firm["name"], {firm["domain"] or norm_domain(firm["website"]) or ""})
    if pb.drop:                     # existed (THE ROYAL PARKS LIMITED, 15 Dec) gets no rotation form either
        return False, pb.reason

    # ---- history: 30-day rule, max unanswered, one cold follow-up, never after a reply
    past, replied = touches(ctx, firm)
    if replied:
        return False, "they replied before: never cold-message"
    bot = bot_touches(past)       # Ray's own emails count for the gaps below, not as the bot's cold messages
    today = ctx.now().date()
    gap = int(rules_cfg.get("min_days_between_messages", 30))
    if kind == "rotation":                    # Ray's 2-week form rotation (locked limits: forms.rotation_*)
        fl = ctx.limits.get("forms", default={}) or {}
        rot, most = int(fl.get("rotation_days", 14)), int(fl.get("rotation_max", 0))
        if not past:
            return False, "nothing sent before: use a first message"
        if not any(ch == "form" for _, ch in past):
            return False, "never had a form from us: rotation is only for firms we've used forms on"
        if (today - past[-1][0]).days < rot:
            return False, f"contacted on {past[-1][0]} by {past[-1][1]} ({rot}-day form rotation)"
        if past[-1][1] != "form" and (today - past[-1][0]).days < gap:
            return False, f"emailed/messaged on {past[-1][0]} by {past[-1][1]} ({gap}-day rule after a non-form touch)"
        if most and len(bot) >= most:
            return False, f"rotation limit reached ({len(bot)} sends)"
    elif len(bot) >= int(rules_cfg.get("max_unanswered_messages", 3)):
        return False, f"{len(bot)} unanswered messages already"
    # IMP4: a big block manager / Fixflo / Dwellant user we only reached by FORM so far (the bot's or Ray's own) gets its
    # first email forms.big_manager_email_gap_days (14) after the last form - not the 30-day rule, and not
    # forms.rotation_days (7 since 16 Dec; lead: decoupled). Never a second first email: once an email has gone, only
    # the usual single follow-up applies.
    switch = big and kind == "first" and channel == "email" and past and all(ch == "form" for _, ch in past)
    if switch:
        from .big_managers import email_gap_days
        egap = email_gap_days(ctx)
        if (today - past[-1][0]).days < egap:
            return False, f"{who}: last form on {past[-1][0]}, email after the {egap}-day form gap"
    elif kind != "rotation" and past and (today - past[-1][0]).days < gap:
        return False, f"contacted on {past[-1][0]} by {past[-1][1]} ({gap}-day rule)"
    if kind not in ("followup", "rotation") and bot and not switch:
        return False, "contacted before: only a cold follow-up is possible"
    if kind == "followup":
        if not bot:
            return False, "nothing to follow up"
        if len(bot) - 1 >= int(rules_cfg.get("max_cold_followups", 1)):
            return False, "cold follow-up already used"
        if (today - bot[0][0]).days < int(rules_cfg.get("followup_min_days", 30)):
            return False, "follow-up too soon after the first message"
    if db.one("SELECT 1 FROM messages WHERE firm_id=? AND status='queued' AND channel!=?", (firm_id, channel)):
        return False, "another channel is already queued (one channel per touch)"

    # ---- channel readiness
    if channel == "email" and not any(contact_sendable(ctx, c) for c in contacts):
        return False, "no sendable published address"
    from .check import firm_stop        # R3 round 4 / REVIEW1 S1: their own site says no sales / blocks all bots
    stop = firm_stop(db, firm)
    if stop:
        return False, stop
    if channel == "form":
        notes = json.loads(firm["form_notes"] or "{}")
        if ctx.forms_paused:
            return False, "forms paused"
        if (firm["source"] or "") == "rmc_self":   # review A8: a residents' block - only a form on its OWN website,
            from .blocks import own_host            # whatever later re-look (refind / requeue) set form_url to
            if not own_host(firm["form_url"], {firm["domain"], norm_domain(firm["website"] or "")}):
                return False, "residents' block company: only a form on its own website"
        if notes.get("captcha") and not assist:   # Ray (15 Dec): only forms without a CAPTCHA, rotation included
            return False, f"form has a CAPTCHA ({', '.join(notes.get('captcha_kind') or ['yes'])})"
        from .check import usable_form
        if assist:                                 # Ray solves the CAPTCHA himself (leadbot.assist); all else applies
            from leadbot.assist.core import form_ok_but_captcha
            if not firm["form_url"] or not form_ok_but_captcha(notes):
                return False, "no usable contact form for CAPTCHA assist"
        elif not firm["form_url"] or not usable_form(notes):
            return False, "no usable contact form without CAPTCHA"

    # ---- live Gmail search of sales@ (last: slowest)
    if ctx.settings.sales_mailbox is None:
        return (True, "ok; gmail not checked (dry run)") if ctx.dry_run else (False, "sales@ not configured: gmail check impossible")
    terms = {firm["domain"] or norm_domain(firm["website"])}
    for c in contacts:
        dom = c["email"].split("@")[1]
        terms.add(c["email"] if dom in rules.FREEMAIL else dom)
    mb = ctx.settings.sales_mailbox.address.lower()
    ours = db.scalar("SELECT COUNT(*) FROM messages WHERE firm_id=? AND status='sent' AND channel='email' AND "
                     "lower(mailbox)=?", (firm_id, mb), 0)
    if kind == "rotation":
        rot = int((ctx.limits.get("forms", default={}) or {}).get("rotation_days", 14))
        for t in sorted(x for x in terms if x):
            try:
                h = gmail_rotation_hits(ctx, t, rot)
            except GmailError as e:
                return False, f"gmail check failed ({e})"
            if h["recent_sent"]:
                return False, f"sales@ emailed {t} in the last {rot} days"
            if h["human_received"]:
                return False, f"{t} wrote to sales@ ({h['human_received']} non-automatic emails): Ray's conversation"
        return True, "ok"
    if kind != "followup":
        # First message: Ray's own sales@ emails block only for the 30-day gap; anything they wrote to sales@ (not
        # automatic) is Ray's conversation and blocks for good.
        for t in sorted(x for x in terms if x):
            try:
                h = gmail_rotation_hits(ctx, t, gap)
            except GmailError as e:
                return False, f"gmail check failed ({e})"
            if h["recent_sent"]:
                return False, f"sales@ emailed {t} in the last {gap} days"
            if h["human_received"]:
                return False, f"{t} wrote to sales@ ({h['human_received']} non-automatic emails): Ray's conversation"
        return True, "ok"
    for t in sorted(x for x in terms if x):
        try:
            h = gmail_hits(ctx, t)
        except GmailError as e:
            return False, f"gmail check failed ({e})"
        if kind == "followup" and h["total"] > h["sent"]:
            return False, f"mail from or involving {t} in sales@ Gmail"
        if kind == "followup" and h["sent"] > ours:      # sent from sales@ outside the bot = an extra touch
            return False, f"sales@ already emailed {t} outside the bot (no second cold follow-up)"
        if kind != "followup" and h["total"]:
            return False, f"{t} found in sales@ Gmail ({h['sent']} sent, {h['received']} received)"
    return True, "ok"


def _registration_gate(ctx, firm_id: int) -> tuple[bool, str]:
    """kind 'registration' (agent 7): sending a firm's own 'become a supplier' form. Not cold marketing, so no fact
    quote / channel / corporate rule, but: once per firm, never a do-not-contact / excluded / suppressed firm, never
    after they replied (Ray's conversation), never within 30 days of any touch (ours or Ray's), forms not paused,
    and the live sales@ Gmail check (Ray emailed them recently, or they wrote to him)."""
    db = ctx.db
    if ctx.paused:
        return False, "paused"
    if ctx.forms_paused:
        return False, "forms paused"
    firm = db.one("SELECT * FROM firms WHERE id=?", (firm_id,))
    if firm is None:
        return False, "unknown firm"
    if firm["status"] == "dnc":
        return False, "do not contact"
    from . import subcontract           # LEAD3: never a subcontract firm's own application / supply-chain form
    if (firm["segment"] or "") == subcontract.SEGMENT:
        return False, "subcontract lane: never their subcontractor application / supply-chain registration"
    if db.one("SELECT 1 FROM messages WHERE firm_id=? AND kind='registration' AND status IN ('sent','sending')",
              (firm_id,)):
        return False, "already registered with this firm (once per firm)"
    contacts = db.all("SELECT * FROM contacts WHERE firm_id=?", (firm_id,))
    why = _suppression(ctx, firm, contacts)
    if why:
        return False, why
    from .check import firm_stop        # REVIEW1 N2: 'no sales approaches' / blocks all bots - no registration either
    why = firm_stop(db, firm)
    if why:
        return False, why
    past, replied = touches(ctx, firm)
    if replied:
        return False, "they replied before: Ray's conversation"
    gap = int((ctx.limits.get("contact_rules", default={}) or {}).get("min_days_between_messages", 30))
    today = ctx.now().date()
    if past and (today - past[-1][0]).days < gap:
        return False, f"contacted on {past[-1][0]} by {past[-1][1]} ({gap}-day rule)"
    if ctx.settings.sales_mailbox is None:
        return (True, "ok; gmail not checked (dry run)") if ctx.dry_run else (False, "sales@ not configured: gmail check impossible")
    terms = {firm["domain"] or norm_domain(firm["website"])}
    for t in sorted(x for x in terms if x):
        try:
            h = gmail_rotation_hits(ctx, t, gap)
        except GmailError as e:
            return False, f"gmail check failed ({e})"
        if h["recent_sent"]:
            return False, f"sales@ emailed {t} in the last {gap} days"
        if h["human_received"]:
            return False, f"{t} wrote to sales@ ({h['human_received']} non-automatic emails): Ray's conversation"
    return True, "ok"
