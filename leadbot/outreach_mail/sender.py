"""send_due: pick due firms, write, gate, send over SMTP (or record in a dry run), spread across the UK window.

Order each tick: due follow-ups (30+ days after our first message, one only, no reply, not before an
out-of-office return date), follow-ups for the Dec forms-used firms that now have a published address, then new
verified email firms by score. One tick sends at most what is due by now (tunables email.send_hours_weights).
"""
from __future__ import annotations

import logging
import smtplib
from datetime import timedelta

from .caps import daily_caps, record_bounce
from .common import (STATUS_RE, all_mailboxes, alert_once, build_email, bump, cold_sent_today, day_bounds, due_by_now,
                     email_gap_ok,
                     in_window, is_spam_block, now_uk, pick_contact, sales_address, sentlike, smtp_error_parts,
                     smtp_send, today, utc_str)
from .writer import write_message

log = logging.getLogger(__name__)


def gate(ctx, firm_id: int, kind: str) -> tuple[bool, str]:
    """leadbot.checker.send_gate, called immediately before each send. Fails closed."""
    try:
        from leadbot.checker import send_gate
    except ImportError:
        return False, "checker.send_gate not available"
    try:
        ok, reason = send_gate(ctx, firm_id, "email", kind)
        return bool(ok), str(reason)
    except Exception as e:
        return False, f"send_gate error ({type(e).__name__})"


def mark(ctx, mid: int, status: str, *, mailbox=None, sent_at=None, msgid=None, reason=None) -> None:
    ctx.db.execute("UPDATE messages SET status=?, mailbox=COALESCE(?,mailbox), sent_at=COALESCE(?,sent_at), "
                   "message_id_header=COALESCE(?,message_id_header), blocked_reason=COALESCE(?,blocked_reason) "
                   "WHERE id=?", (status, mailbox, sent_at, msgid, reason, mid))


def deliver(ctx, mb, mid: int, to_email: str, contact_id: int | None = None) -> str:
    """Send one stored message. Returns sent | dry_run | failed | mailbox_error."""
    m = ctx.db.one("SELECT * FROM messages WHERE id=?", (mid,))
    thread = None
    if m["kind"] == "followup":
        prev = ctx.db.one("SELECT message_id_header FROM messages WHERE firm_id=? AND channel='email' AND status='sent' "
                          "AND kind IN ('first','prospect') AND message_id_header IS NOT NULL ORDER BY sent_at DESC "
                          "LIMIT 1", (m["firm_id"],))
        thread = prev["message_id_header"] if prev else None
    em = build_email(ctx, mb.address, to_email, m["subject"], m["body"], in_reply_to=thread)
    ts, msgid = utc_str(now_uk(ctx)), em["Message-ID"]
    if ctx.dry_run:
        mark(ctx, mid, "dry_run", mailbox=mb.address, sent_at=ts, msgid=msgid)
        ctx.db.log_event("email_dry_run", m["firm_id"], mb.address, {"message_id": mid, "kind": m["kind"]})
        return "dry_run"
    # written down BEFORE the SMTP call: if the bot stops between the send and the result, the next run sees
    # 'sending' (counted as sent everywhere) and never emails this firm again
    ctx.db.execute("UPDATE messages SET status='sending', mailbox=?, sent_at=?, message_id_header=? WHERE id=?",
                   (mb.address, ts, msgid, mid))
    try:
        smtp_send(mb, em)
    except smtplib.SMTPRecipientsRefused as e:
        code, text = next(iter(e.recipients.values()), (0, b""))
        text = text.decode("utf-8", "ignore") if isinstance(text, bytes) else str(text)
        mark(ctx, mid, "failed", mailbox=mb.address, reason=f"recipient refused {code}")
        ctx.db.execute("UPDATE messages SET sent_at=NULL WHERE id=?", (mid,))
        if int(code) >= 500:
            st = STATUS_RE.search(text)
            record_bounce(ctx, mb.address, contact_id, spam=is_spam_block(st.group(1) if st else "", text))
        return "failed"
    except (smtplib.SMTPException, OSError) as e:
        code, status, text = smtp_error_parts(e)
        mark(ctx, mid, "failed", mailbox=mb.address, reason=f"{type(e).__name__} {code or ''} {e}"[:200].strip())
        ctx.db.execute("UPDATE messages SET sent_at=NULL WHERE id=?", (mid,))
        if code >= 500 and is_spam_block(status, text):
            record_bounce(ctx, mb.address, None, spam=True)
        alert_once(ctx, f"smtp:{mb.address}",
                   f"Email: sending from {mb.address} failed ({type(e).__name__} {code or ''}). Skipping it for now.")
        return "mailbox_error"
    mark(ctx, mid, "sent", mailbox=mb.address, sent_at=ts, msgid=msgid)
    ctx.db.execute("UPDATE firms SET status='contacted', updated_at=datetime('now') WHERE id=? "
                   "AND status IN ('found','checking','verified','contacted')", (m["firm_id"],))
    bump(ctx, mb.address, "sent")
    ctx.db.execute("UPDATE mailboxes SET first_send_on=? WHERE address=? AND first_send_on IS NULL",
                   (today(ctx).isoformat(), mb.address))
    ctx.db.log_event("email_sent", m["firm_id"], mb.address, {"message_id": mid, "kind": m["kind"]})
    return "sent"


# ENH2 16 Dec (today's 40 emails to the best leads): the email queue was ordered by firms.score, which for these firms
# is the checker's score x the predicted chance a FORM goes through (forms/prefilter.py) - nothing to do with email;
# weak firms went first and block managers with 10-30 residents' companies sat hundreds down. Now: job potential
# (checker/potential.py: portfolio, block companies care of it, repair reporting, Fixflo...) x the checker's own score
# (segment, closeness, evidence; capped at 1). Unscored potential counts as 0.5. Ordering only: same groups, caps,
# window, gates and wording; big managers stay biggest first.
EMAIL_RANK = "(COALESCE(f.potential, 0.5) * MIN(COALESCE(f.check_score, f.score, 0), 1.0))"
FIT_POOL = 3000            # first-email firms read for the client_fit order (live pool 16 Dec: 542)


def candidates(ctx, limit: int) -> list[tuple[int, str]]:
    st = sentlike(ctx)
    ph = ",".join("?" * len(st))
    days = int(ctx.limits.get("contact_rules", "followup_min_days", default=30))
    cutoff = utc_str(now_uk(ctx) - timedelta(days=days))
    cutoff_day = (today(ctx) - timedelta(days=days)).isoformat()
    day0 = day_bounds(today(ctx))[0]
    not_blocked_today = "NOT EXISTS (SELECT 1 FROM messages b WHERE b.firm_id=f.id AND b.status='blocked' AND b.created_at>=?)"
    followups = ctx.db.all(
        "SELECT f.id FROM firms f WHERE f.status IN ('contacted','verified') "
        "AND COALESCE(f.segment, '') != 'subcontract_partner' "   # SOURCES-ON: that lane is first message only
        "AND EXISTS (SELECT 1 FROM messages m WHERE m.firm_id=f.id AND m.kind IN ('first','prospect') AND m.status='sent') "
        "AND (SELECT MAX(m.sent_at) FROM messages m WHERE m.firm_id=f.id AND m.status='sent') <= ? "
        f"AND NOT EXISTS (SELECT 1 FROM messages x WHERE x.firm_id=f.id AND x.kind='followup' AND x.status IN ({ph})) "
        "AND NOT EXISTS (SELECT 1 FROM replies r WHERE r.firm_id=f.id AND r.category NOT IN ('bounce','ooo','autoack','newsletter')) "
        "AND NOT EXISTS (SELECT 1 FROM replies r WHERE r.firm_id=f.id AND r.category='ooo' AND r.return_date>?) "
        f"AND {not_blocked_today} ORDER BY {EMAIL_RANK} DESC, f.id LIMIT ?",
        (cutoff, *st, today(ctx).isoformat(), day0, limit))
    forms_used = ctx.db.all(
        "SELECT f.id FROM firms f WHERE f.status='verified' AND COALESCE(f.source,'')!='seed_prospects' "
        "AND EXISTS (SELECT 1 FROM contact_history h WHERE h.domain=f.domain "
        "  AND h.source IN ('forms_used:sent','forms_used:probably_sent')) "
        "AND NOT EXISTS (SELECT 1 FROM contact_history h WHERE h.domain=f.domain AND (h.contacted_on>? OR h.replied=1)) "
        f"AND NOT EXISTS (SELECT 1 FROM messages x WHERE x.firm_id=f.id AND x.status IN ({ph})) "
        f"AND {not_blocked_today} ORDER BY {EMAIL_RANK} DESC, f.id LIMIT ?", (cutoff_day, *st, day0, limit))
    pool = max(limit, FIT_POOL)          # BLOCKB P1: the whole first-email pool is ordered by client_fit, not its top
    big = _big_managers_due(ctx, st, day0, pool)
    new = ctx.db.all(
        "SELECT f.id FROM firms f WHERE f.status='verified' AND f.channel='email' "
        "AND COALESCE(f.source,'')!='seed_prospects' "
        "AND NOT EXISTS (SELECT 1 FROM contact_history h WHERE h.domain=f.domain) "
        f"AND NOT EXISTS (SELECT 1 FROM messages x WHERE x.firm_id=f.id AND x.status IN ({ph})) "
        f"AND {not_blocked_today} ORDER BY {EMAIL_RANK} DESC, f.id LIMIT ?", (*st, day0, pool))
    # BLOCKB P1 (research R2 round 2 Q1): the big managers / Fixflo-Dwellant users and the new firms are ONE list in
    # client_fit order (closeness to Ray's paying clients), then the old rank; the big group still sends, just not
    # blindly first. Follow-ups and Ray's December form firms keep their own place in front.
    try:
        from .client_fit import order
        first = order(ctx, list(dict.fromkeys([r["id"] for r in big] + [r["id"] for r in new])))
    except Exception as e:     # noqa: BLE001 - the order is extra: never stops sending (old order, logged)
        log.warning("client_fit order: %s", e)
        first = list(dict.fromkeys([r["id"] for r in big] + [r["id"] for r in new]))
    out, seen = [], set()
    for rows, kind in ((followups, "followup"), (forms_used, "followup"), ([{"id": i} for i in first], "first")):
        for r in rows:
            if r["id"] not in seen:
                seen.add(r["id"])
                out.append((r["id"], kind))
    return out[:limit]


def _big_managers_due(ctx, st: tuple, day0: str, limit: int) -> list:
    """IMP4 (Ray 16 Dec): big block managers (firms.big_blocks >= email.big_manager_min_blocks) and Fixflo / Dwellant
    users (firm_portals; Ray 03:34) in the email lane that have had no email from us yet, biggest first. A firm we (or Ray, Dec forms) reached by form gets its first email
    forms.big_manager_email_gap_days (14) after the last form (send_gate checks it again)."""
    try:
        from leadbot.checker.big_managers import email_gap_days, lane_portals, min_blocks
        have = {r["name"] for r in ctx.db.all("PRAGMA table_info(firms)")}
        if "big_blocks" not in have:
            return []
        portals = lane_portals(ctx) or ("-",)      # Ray 03:34: Fixflo / Dwellant users too (after the big managers)
        pp = ",".join("?" * len(portals))
        cutoff_day = (today(ctx) - timedelta(days=email_gap_days(ctx))).isoformat()   # not rotation_days (lead 16 Dec)
        ph = ",".join("?" * len(st))
        # big_blocks NULL (in the email lane before it was recorded): the firm's own Companies House count (BUG2 16 Dec)
        has_ch = bool(ctx.db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ch_agents'")) and \
            "link_how" in {c["name"] for c in ctx.db.all("PRAGMA table_info(ch_agents)")}
        from leadbot.finder.agent_relink import strict_sql             # lead 16 Dec: strict links only
        bb = (f"COALESCE(f.big_blocks, (SELECT MAX(a.blocks) FROM ch_agents a WHERE a.firm_id=f.id AND "
              f"{strict_sql('a')}), 0)" if has_ch else "COALESCE(f.big_blocks,0)")
        return ctx.db.all(
            "SELECT f.id FROM firms f WHERE f.status IN ('verified','contacted') AND f.channel='email' "
            f"AND ({bb} >= ? OR EXISTS (SELECT 1 FROM firm_portals p WHERE p.firm_id=f.id "
            f"  AND p.portal IN ({pp}))) "
            f"AND NOT EXISTS (SELECT 1 FROM messages x WHERE x.firm_id=f.id AND x.channel='email' AND x.status IN ({ph})) "
            "AND NOT EXISTS (SELECT 1 FROM messages y WHERE y.firm_id=f.id AND y.status IN ('sent','sending') "
            "  AND substr(y.sent_at,1,10) > ?) "
            "AND NOT EXISTS (SELECT 1 FROM contact_history h WHERE h.domain=f.domain AND (h.replied=1 OR "
            "  (h.contacted_on > ? AND h.source!='forms_used:worked_not_sent'))) "
            "AND NOT EXISTS (SELECT 1 FROM replies r WHERE r.firm_id=f.id AND r.category NOT IN "
            "  ('bounce','ooo','autoack','newsletter')) "
            "AND NOT EXISTS (SELECT 1 FROM messages b WHERE b.firm_id=f.id AND b.status='blocked' AND b.created_at>=?) "
            f"ORDER BY {bb} DESC, {EMAIL_RANK} DESC, f.id LIMIT ?",
            (min_blocks(ctx), *portals, *st, cutoff_day, cutoff_day, day0, limit))
    except Exception:          # noqa: BLE001 - the big-manager group is extra, never stops sending
        return []


def choose_mailbox(ctx, mbs: dict, caps: dict, room: dict, firm_id: int, contact: dict):
    """Same mailbox as the earlier email if it has room; else the outreach mailbox with most room; else sales@."""
    sales = sales_address(ctx)

    def ok(addr: str) -> bool:
        if room.get(addr, 0) <= 0:
            return False
        if addr == sales and contact.get("is_generic"):   # generic inboxes at most a third of sales@ volume
            share = float(ctx.limits.get("email", "sales_mailbox", "max_generic_share", default=0.34))
            return cold_sent_today(ctx, addr, generic=True) < int(caps.get(addr, 0) * share)
        return True

    prev = ctx.db.one("SELECT mailbox FROM messages WHERE firm_id=? AND channel='email' AND status='sent' "
                      "ORDER BY sent_at DESC LIMIT 1", (firm_id,))
    if prev and prev["mailbox"] in mbs and ok(prev["mailbox"]):
        return mbs[prev["mailbox"]]
    outreach = [a for a in room if a != sales and ok(a)]
    if outreach:
        return mbs[max(outreach, key=lambda a: room[a])]
    return mbs[sales] if sales in mbs and ok(sales) else None


def recover_unfinished(ctx, older_than_min: int = 10) -> int:
    """Emails left in 'sending' (the bot stopped during the SMTP call): they may have gone, so they are recorded as
    sent (result unknown) and the firm as contacted. Never sent again."""
    rows = ctx.db.all("SELECT id, firm_id FROM messages WHERE channel='email' AND status='sending' "
                      "AND sent_at <= datetime('now', ?)", (f"-{int(older_than_min)} minutes",))
    for r in rows:
        ctx.db.execute("UPDATE messages SET status='sent', blocked_reason='result unknown (bot stopped while sending)' "
                       "WHERE id=? AND status='sending'", (r["id"],))
        ctx.db.execute("UPDATE firms SET status='contacted', updated_at=datetime('now') WHERE id=? "
                       "AND status IN ('found','checking','verified')", (r["firm_id"],))
        ctx.db.log_event("email_result_unknown", r["firm_id"], "outreach_mail", {"message_id": r["id"]})
    return len(rows)


def send_due(ctx, max_n: int | None = None) -> dict:
    out = {"sent": 0, "dry_run": 0, "blocked": 0, "failed": 0, "skipped": 0}
    recover_unfinished(ctx)
    if ctx.paused:
        return {**out, "reason": "paused"}
    if getattr(ctx, "emails_paused", False):           # IMP5: Ray's 'Pause cold emails' in the app's Settings
        return {**out, "reason": "cold emails paused"}
    if not in_window(ctx):
        return {**out, "reason": "outside the send window"}
    caps = daily_caps(ctx)
    room = {a: max(0, due_by_now(ctx, c) - cold_sent_today(ctx, a)) for a, c in caps.items()}
    # no bursts: one email per mailbox per run, and only once its gap since the last cold email has passed
    room = {a: (min(r, 1) if r > 0 and email_gap_ok(ctx, a, caps[a]) else 0) for a, r in room.items()}
    total_left = int(ctx.limits.get("email", "total_daily_cap", default=250)) - cold_sent_today(ctx)
    left = min(sum(room.values()), total_left, max_n if max_n is not None else total_left)
    if left <= 0:
        return {**out, "reason": "daily total cap reached" if total_left <= 0 else "nothing due yet"}
    mbs = {mb.address: mb for mb in all_mailboxes(ctx)}
    # ENH2 16 Dec: firms whose addresses are held back (address_rules) are skipped, so look a little further down the
    # same queue (same order) instead of stopping at the first few.
    # (16 Dec: with the 34% generic-inbox share used up by ~09:45, 30+ general-inbox firms sit at the top of the queue
    # all day; 300 keeps the lane reaching the named-address firms below them)
    for firm_id, kind in candidates(ctx, max(left * 3 + 10, 300)):
        if left <= 0 or ctx.paused or getattr(ctx, "emails_paused", False):
            break
        contact = pick_contact(ctx, firm_id)
        mb = choose_mailbox(ctx, mbs, caps, room, firm_id, contact) if contact else None
        if mb is None:
            out["skipped"] += 1
            continue
        mid = write_message(ctx, firm_id, kind, "email", contact_id=contact["id"])
        if ctx.db.scalar("SELECT status FROM messages WHERE id=?", (mid,)) == "blocked":
            out["blocked"] += 1
            continue
        ok, reason = gate(ctx, firm_id, kind)
        if not ok:
            mark(ctx, mid, "blocked", reason=f"send_gate: {reason}")
            out["blocked"] += 1
            continue
        res = deliver(ctx, mb, mid, contact["email"], contact["id"])
        if res == "mailbox_error":
            room[mb.address] = 0
            out["failed"] += 1
            continue
        out[res] += 1
        if res in ("sent", "dry_run"):
            room[mb.address] -= 1
            left -= 1
    return out
