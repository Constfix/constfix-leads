"""Honest form tracking (INV3, 15 Dec investigation: "91 confirmed forms, hardly any automatic replies").

The old dashboard counted every form row with status 'sent' that wasn't 'sent_unconfirmed' as "confirmed" - including
33 rows sent before proof levels existed (proof_level NULL, which proof_words.level_of shows as 'page') - and Ray
compared that with the number of
automatic "thanks for your enquiry" emails. Those measure different things: a site can accept a form and never send an
acknowledgement (most contact-form plugins only email the site owner unless someone adds an autoresponder).

This module keeps the two questions apart, per form message (additive columns on `messages`, never deletes anything):

  track_state     how far the form got
                  skipped     - stopped before the browser tried (message checks, pacing, superseded, Ray's CAPTCHA
                                lane not used ...): not a form attempt at all
                  attempted   - we opened the form but couldn't fill it (nothing typed, nothing sent)
                  populated   - filled in, but not sent (browser validation, cap, CAPTCHA seen at the last moment ...)
                  submitted   - Send clicked, the site gave no clear answer either way (old 'unconfirmed')
                  no_effect   - Send clicked but nothing happened: no request, form unchanged (it didn't go)
                  unknown     - Send clicked, then the bot stopped / the page hung: we can't know
                  accepted    - the site said yes: its form server, a thank-you page / message, or an email from them
                  rejected    - Send clicked and the site said no (error, refused, their own mail broken)
  accept_by       how acceptance was shown: email | server | redirect | page_text (None unless accepted)
  provider        the form tool, when the evidence names it (Contact Form 7, Elementor, Ninja Forms ...)
  ack_predict     the PRE-SEND prediction stored right before the click (leadbot.forms.ack_predict: form tool,
                  page promise, 'send me a copy' box, this firm's history) - yes | likely | unlikely | unknown
  ack_expect      the final expectation: the prediction, upgraded to 'yes' when the thank-you itself promised an
                  email or the firm auto-replied before; 'no' when nothing was sent. Rows sent before predictions
                  existed get the form tool's expectation (measured rate once known, else the default)
  ack_expect_why  one short line
  ack_state       received        - mail from the firm (or the system acting for them) after this form
                  waiting         - accepted/submitted less than ACK_WAIT_H hours ago, nothing yet
                  none            - accepted/submitted, ACK_WAIT_H hours passed, nothing came
                  delivery_failed - the site itself said its email failed (CF7 mail_failed, "SMTP Error" ...)
                  n/a             - nothing was sent
  ack_kind        the reply's category (autoack, ooo, interested, ...) when received
  ack_reply_id / ack_at

refresh() recomputes all of it from what is already stored (messages + their form events + replies), so it is safe to
run again and again (job every 15 minutes) and it backfills old rows. Only the forms lane's own evidence decides
`accepted`; INV1 owns how that evidence is read (leadbot/forms/proof.py), INV2 owns how replies get firm_id/category.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

COLUMNS = ("track_state", "accept_by", "provider", "ack_expect", "ack_expect_why", "ack_state", "ack_kind",
           "ack_reply_id", "ack_at", "tracked_at")
PRESEND_COLUMNS = ("form_tool", "ack_predict", "ack_predict_why")   # written before the click (forms.ack_predict)
TRACK_STATES = ("skipped", "attempted", "populated", "submitted", "no_effect", "unknown", "accepted", "rejected")
ACK_WAIT_H = 72
NOT_A_RESPONSE = ("bounce", "newsletter")     # mail that isn't the firm answering (our own email bouncing, marketing)

PROVIDERS = (
    (r"contact form 7|\bcf7\b|wpcf7", "Contact Form 7"),
    (r"elementor", "Elementor"),
    (r"wpforms", "WPForms"),
    (r"fluent ?forms", "Fluent Forms"),
    (r"gravity ?forms|\bgform", "Gravity Forms"),
    (r"ninja ?forms", "Ninja Forms"),
    (r"formidable", "Formidable"),
    (r"formspree", "Formspree"),
    (r"hubspot|hsforms", "HubSpot"),
    (r"\bwix\b", "Wix"),
    (r"squarespace", "Squarespace"),
    (r"jotform", "Jotform"),
    (r"formstack", "Formstack"),
    (r"typeform", "Typeform"),
    (r"my-webform", "my-webform"),
    (r"zoho", "Zoho Forms"),
    (r"pipedrive", "Pipedrive"),
    (r"homeflow", "Homeflow"),
    (r"estateapps", "EstateApps"),
    (r"agentplus", "AgentPlus"),
    (r"reapit", "Reapit"),
    (r"formidable", "Formidable"),
    # BUG1: the services that take the message, as proof_net's 'carrier: ...' names them
    (r"getform", "Getform"), (r"\bbasin\b", "Basin"), (r"formsubmit", "FormSubmit"), (r"netlify", "Netlify Forms"),
    (r"google forms", "Google Forms"), (r"web3forms", "Web3Forms"), (r"emailjs", "EmailJS"), (r"webflow", "Webflow"),
    (r"cognito forms|cognitoforms", "Cognito Forms"), (r"formspark", "Formspark"),
    (r"wordpress form", "WordPress (other plugin)"),
)

# the site's own words promising an email back to us (on the thank-you message)
PROMISES_EMAIL = re.compile(
    r"confirmation (?:e-?mail|message)\b[^.]{0,40}\b(?:sent|on its way|will be sent)|"
    r"(?:we(?:'|’)?ve|we have|we will|we'll|we’ll) (?:also )?(?:sent|send|emailed|email) you (?:a |an )?(?:copy|confirmation|"
    r"acknowledg|receipt|email)|"
    r"you (?:will|should|'ll|’ll) (?:shortly |soon )?(?:receive|get) (?:a |an )?(?:confirmation|copy|acknowledg|"
    r"receipt|automated|automatic)[^.]{0,30}(?:e-?mail|message)|"
    r"check your (?:inbox|e-?mail)|a copy of your (?:message|enquiry|inquiry|submission) (?:has been|was|will be) "
    r"(?:sent|emailed)", re.I)

MAIL_BROKEN = re.compile(r"mail_failed|smtp error|could not authenticate|message could not be sent|"
                         r"failed to send (?:your )?(?:message|email)|own email is broken|"
                         r"please (?:try again or )?email us (?:directly|instead)|"
                         r"there was an error trying to send your message", re.I)

NEVER_SENT = re.compile(r"^(?:not sent|daily forms cap|send_gate|stopped|skipped)", re.I)
SKIPPED = re.compile(r"^(?:superseded|sample for ray|stopped while pacing|fact looks like|body:|assist: not sent|"
                     r"send_gate|skipped)", re.I)
NO_EFFECT = re.compile(r"^no confirmation and the form is unchanged", re.I)
POPULATED = re.compile(r"browser validation|daily forms cap|before submit|before the click|hidden check field|"
                       r"captcha (?:appeared|seen|found)|disabled|greyed|grey", re.I)
UNKNOWN = re.compile(r"result unknown|time limit hit|the bot stopped", re.I)


def _utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _parse(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.strptime(str(s)[:19].replace("T", " "), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def ensure_columns(db) -> None:
    """Additive migration (called from DB._migrate). Safe on a live database; never drops or rewrites data."""
    have = {r["name"] for r in db.all("PRAGMA table_info(messages)")}
    for col in COLUMNS + PRESEND_COLUMNS:
        if col not in have:
            db.execute(f"ALTER TABLE messages ADD COLUMN {col} {'INTEGER' if col == 'ack_reply_id' else 'TEXT'}")
    db.execute("CREATE INDEX IF NOT EXISTS messages_track ON messages(channel, track_state, sent_at)")


def provider_of(*texts: str | None) -> str | None:
    blob = " ".join(t for t in texts if t)
    for rx, name in PROVIDERS:
        if re.search(rx, blob, re.I):
            return name
    return None


def evidence_from_detail(detail: str | None) -> tuple[str | None, str | None]:
    """Rows sent before proof levels existed (15 Dec before ~16:44 UTC) only kept the forms lane's own words in the
    form_sent event. -> (proof level, accept_by) read from them, or (None, None) when they say nothing."""
    d = (detail or "").strip()
    if not d:
        return None, None
    low = d.lower()
    if low.startswith("sent_unconfirmed") or "no confirmation and no error" in low or UNKNOWN.search(d):
        return "unconfirmed", None
    if low.startswith("server accepted"):
        return "server", "server"
    if low.startswith("confirmation shown:"):
        what = d.split(":", 1)[1].strip()
        return ("page", "page_text") if what.startswith("generic:") else ("server", "server")
    if low.startswith("redirected to"):
        return "page", "redirect"
    if low.startswith("success message seen"):
        return "page", "page_text"
    return None, None


def _accept_by(level: str | None, net: str | None, text: str | None, detail: str | None) -> str | None:
    if level == "email":
        return "email"
    if level == "server":
        return "server"
    if level == "page":
        blob = " ".join(x for x in (net, detail) if x)
        if re.search(r"redirect|→ ?/[\w-]*(?:thank|thanks|success|sent|confirm)", blob, re.I):
            return "redirect"
        return "page_text"
    return None


def classify(m: dict, ev: dict | None, now: datetime, acks: list[dict], prior_ack: bool,
             learned: dict | None = None) -> dict:
    """One form message -> its tracking columns. `m`: the messages row (dict). `ev`: its latest form_* event data.
    `acks`: replies from this firm after the send (oldest first). `prior_ack`: the firm auto-acknowledged an earlier
    form or email from us."""
    ev = ev or {}
    status = m.get("status") or ""
    reason = m.get("blocked_reason") or ""
    level = m.get("proof_level")
    detail = ev.get("detail") or ""
    net = m.get("proof_net") or ev.get("net") or ""
    text = m.get("proof_text") or ""
    submitted = ev.get("submitted")
    accept_by = None
    if level is None and status == "sent":                 # legacy rows: read the event's own words
        lv, ab = evidence_from_detail(reason or detail)
        if lv is None:
            lv, ab = evidence_from_detail(detail)
        level, accept_by = lv, ab
    # ---- how far it got
    if status == "sent":
        if level in ("email", "server", "page"):
            state = "accepted"
        elif UNKNOWN.search(reason) or UNKNOWN.search(detail):
            state = "unknown"
        else:
            state = "submitted"                            # clicked, no clear answer (or no evidence stored)
    elif status == "failed":
        clicked = submitted if submitted is not None else not bool(NEVER_SENT.search(reason))
        if clicked:
            state = "no_effect" if NO_EFFECT.search(reason or detail) else "rejected"
        else:
            state = "populated" if POPULATED.search(reason or detail) else "attempted"
    elif status == "blocked":
        state = ("skipped" if SKIPPED.search(reason) else "populated" if POPULATED.search(reason) else "attempted")
    elif status == "sending":
        state = "unknown"
    else:                                                  # drafted / queued: not tried yet
        state = None
    if state == "accepted" and accept_by is None:
        accept_by = _accept_by(level, net, text, detail)
    blob = " ".join(x for x in (reason, detail, text, net) if x)
    mail_broken = bool(MAIL_BROKEN.search(blob))
    # ---- will they write back automatically?
    sent_like = state in ("accepted", "submitted", "unknown")
    if not sent_like:
        expect, why = "no", ("their site said its email failed" if mail_broken and state == "rejected"
                             else "the site said no" if state == "rejected"
                             else "Send did nothing" if state == "no_effect" else "not sent")
    elif PROMISES_EMAIL.search(text) or PROMISES_EMAIL.search(detail):
        expect, why = "yes", "their thank-you said a confirmation email is sent"
    elif prior_ack:
        expect, why = "yes", "they auto-replied to us before"
    elif m.get("ack_predict"):                             # the prediction made right before the click
        expect, why = m["ack_predict"], (m.get("ack_predict_why") or "predicted before sending")
    else:                                                  # sent before predictions existed: by form tool
        from .ack_predict import by_tool
        expect, why = by_tool(m.get("form_tool") or provider_of(net, detail, text), learned)
    # ---- did they?
    sent_at = _parse(m.get("sent_at"))
    ack = acks[0] if acks else None
    if ack is None and level == "email" and sent_like:     # upgraded by replies.confirm_form_by_email, reply not linked
        ack = {"id": None, "category": "email", "received_at": None}
    if mail_broken and state == "rejected":
        ack_state = "delivery_failed"
    elif not sent_like:
        ack_state = "n/a"
    elif ack is not None:
        ack_state = "received"
    elif sent_at and now - sent_at < timedelta(hours=ACK_WAIT_H):
        ack_state = "waiting"
    else:
        ack_state = "none"
    return {
        "track_state": state, "accept_by": accept_by if state == "accepted" else None,
        "provider": m.get("form_tool") or provider_of(net, detail, text), "ack_expect": expect,
        "ack_expect_why": why[:80],
        "ack_state": ack_state, "ack_kind": (ack or {}).get("category") if ack_state == "received" else None,
        "ack_reply_id": (ack or {}).get("id") if ack_state == "received" else None,
        "ack_at": (ack or {}).get("received_at") if ack_state == "received" else None,
        # legacy rows (no stored level): the level their own event proved; a 'sent' row with no evidence at all is
        # 'unconfirmed' - proof_words.level_of would otherwise show it as 'page' (confirmed) with nothing behind it
        "proof_level_backfill": (level if level in ("server", "page", "unconfirmed") else
                                 "unconfirmed" if status == "sent" else None) if m.get("proof_level") is None else None,
    }


def _events_by_message(db, since: str) -> dict[int, dict]:
    out: dict[int, dict] = {}
    for r in db.all("SELECT data FROM events WHERE type IN ('form_sent','form_sent_unconfirmed','form_failed',"
                    "'form_error','form_result_unknown') AND ts >= ? ORDER BY id", (since,)):
        try:
            d = json.loads(r["data"] or "{}")
        except ValueError:
            continue
        mid = d.get("message_id")
        if isinstance(mid, int):
            prev = out.get(mid, {})
            out[mid] = {**prev, **{k: v for k, v in d.items() if v is not None}}
    return out


def refresh(ctx, since: str | None = None, now: datetime | None = None, write: bool = True) -> dict:
    """Recompute the tracking columns for every real form message created since `since` (UTC 'YYYY-MM-DD ...';
    default: 7 days ago). write=False -> nothing is changed, only the counts are returned (dry run)."""
    db = ctx.db
    now = now or ctx.now()
    since = since or _utc(now - timedelta(days=7))
    if write:
        ensure_columns(db)
    msgs = [dict(r) for r in db.all(
        "SELECT m.*, f.domain AS firm_domain FROM messages m JOIN firms f ON f.id=m.firm_id "
        "WHERE m.channel='form' AND m.status IN ('sent','failed','blocked','sending') AND m.created_at >= ? "
        "ORDER BY m.id", (since,))]
    events = _events_by_message(db, since)
    replies: dict[int, list[dict]] = {}
    for r in db.all("SELECT id, firm_id, message_id, category, received_at FROM replies "
                    "WHERE firm_id IS NOT NULL ORDER BY received_at, id"):
        replies.setdefault(r["firm_id"], []).append(dict(r))
    from .ack_predict import rates as _rates
    learned = _rates(db)
    counts: dict[str, int] = {}
    updates = []
    for m in msgs:
        sent_at = m.get("sent_at") or m.get("created_at")
        firm_replies = replies.get(m["firm_id"], [])
        later = [r for r in firm_replies if (r["received_at"] or "") >= (sent_at or "")
                 and (r["category"] or "") not in NOT_A_RESPONSE
                 and _parse(r["received_at"]) and _parse(sent_at)
                 and _parse(r["received_at"]) - _parse(sent_at) <= timedelta(days=7)]
        later.sort(key=lambda r: (r.get("message_id") != m["id"], r["received_at"] or ""))   # linked reply first
        prior = any((r["category"] == "autoack") and (r["received_at"] or "") < (sent_at or "") for r in firm_replies)
        c = classify(m, events.get(m["id"]), now, later, prior, learned)
        if c["track_state"] is None:
            continue
        for k in ("track_state", "ack_expect", "ack_state"):
            counts[f"{k}:{c[k]}"] = counts.get(f"{k}:{c[k]}", 0) + 1
        if c["accept_by"]:
            counts[f"accept_by:{c['accept_by']}"] = counts.get(f"accept_by:{c['accept_by']}", 0) + 1
        if c["proof_level_backfill"]:
            counts["proof_level_backfilled"] = counts.get("proof_level_backfilled", 0) + 1
        counts["messages"] = counts.get("messages", 0) + 1
        same = all(m.get(k) == c[k] for k in COLUMNS if k != "tracked_at") and not c["proof_level_backfill"]
        if not same:                                       # only rows whose tracking changed: short write transactions
            updates.append((c, m["id"]))
    counts.setdefault("messages", 0)
    counts["changed"] = len(updates)
    if write and updates:
        stamp = _utc(now)
        with db.transaction():
            for c, mid in updates:
                db.execute("UPDATE messages SET track_state=?, accept_by=?, provider=?, ack_expect=?, ack_expect_why=?, "
                           "ack_state=?, ack_kind=?, ack_reply_id=?, ack_at=?, tracked_at=? WHERE id=?",
                           (c["track_state"], c["accept_by"], c["provider"], c["ack_expect"], c["ack_expect_why"],
                            c["ack_state"], c["ack_kind"], c["ack_reply_id"], c["ack_at"], stamp, mid))
                if c["proof_level_backfill"]:            # legacy rows: the level their own event already proved
                    db.execute("UPDATE messages SET proof_level=? WHERE id=? AND proof_level IS NULL",
                               (c["proof_level_backfill"], mid))
        db.log_event("forms_tracking_refresh", source="forms", data={"since": since, **counts})
    return counts


def summary(db, since: str, until: str | None = None) -> dict:
    """Counts for reports, from the stored columns (refresh() must have run). By send time (created_at for rows that
    were never sent)."""
    until = until or "9999"
    sql = ("SELECT track_state, accept_by, provider, ack_expect, ack_state, ack_kind FROM messages "
           "WHERE channel='form' AND track_state IS NOT NULL AND COALESCE(sent_at, created_at) >= ? "
           "AND COALESCE(sent_at, created_at) < ?")
    try:                       # the bot's DB wrapper, or a plain sqlite3 connection (the dashboard's read-only one)
        rows = db.all(sql, (since, until)) if hasattr(db, "all") else db.execute(sql, (since, until)).fetchall()
    except Exception:          # columns not there yet (dashboard started before the bot upgraded the database)
        rows = []
    s = {"states": {k: 0 for k in TRACK_STATES}, "accept_by": {"email": 0, "server": 0, "redirect": 0, "page_text": 0},
         "ack": {"expected": 0, "received": 0, "received_when_expected": 0, "waiting": 0, "none": 0,
                 "delivery_failed": 0, "autoack": 0, "real_reply": 0},
         "by_provider": {}}
    for r in rows:
        st = r["track_state"]
        s["states"][st] = s["states"].get(st, 0) + 1
        if st == "accepted" and r["accept_by"]:
            s["accept_by"][r["accept_by"]] = s["accept_by"].get(r["accept_by"], 0) + 1
        a = s["ack"]
        if r["ack_expect"] in ("yes", "likely") and st == "accepted":
            a["expected"] += 1
        if r["ack_state"] in ("received", "waiting", "none", "delivery_failed"):
            a[r["ack_state"]] += 1
        if r["ack_state"] == "received":
            a["received_when_expected"] += r["ack_expect"] in ("yes", "likely") and st == "accepted"
            if r["ack_kind"] in ("autoack", "email", "ooo"):
                a["autoack"] += 1
            else:
                a["real_reply"] += 1
        if st in ("accepted", "submitted", "unknown"):
            p = s["by_provider"].setdefault(r["provider"] or "unknown", {"sent": 0, "acks": 0})
            p["sent"] += 1
            p["acks"] += r["ack_state"] == "received"
    s["sent"] = s["states"]["accepted"] + s["states"]["submitted"] + s["states"]["unknown"]
    s["accepted"] = s["states"]["accepted"]
    return s


def report_lines(db, since: str, until: str | None = None) -> list[str]:
    """Two or three plain lines for Ray (Telegram report, /forms)."""
    s = summary(db, since, until)
    if not s["sent"] and not s["states"]["rejected"]:
        return []
    ab = s["accept_by"]
    how = ", ".join(f"{n} {w}" for n, w in ((ab["server"], "by their form server"), (ab["email"], "by email"),
                                             (ab["redirect"], "by a thank-you page"),
                                             (ab["page_text"], "by thank-you wording only")) if n)
    lines = [f"🔎 Accepted by the site: {s['accepted']} of {s['sent']} sent" + (f" ({how})" if how else "")
             + (f" · no clear answer: {s['states']['submitted'] + s['states']['unknown']}"
                if s['states']['submitted'] + s['states']['unknown'] else "")
             + (f" · refused: {s['states']['rejected']}" if s["states"]["rejected"] else "")
             + (f" · Send did nothing: {s['states']['no_effect']}" if s["states"]["no_effect"] else "")]
    a = s["ack"]
    other = a["received"] - a["received_when_expected"]
    lines.append(f"✉️ Auto-reply expected for {a['expected']} of {s['accepted']} accepted forms "
                 f"(received {a['received_when_expected']})"
                 + (f" · {other} more from sites we didn't expect" if other > 0 else "")
                 + (f" · {a['waiting']} still within 3 days" if a["waiting"] else "")
                 + (f" · {a['delivery_failed']} sites' own email broken" if a["delivery_failed"] else ""))
    lines.append("   Judge the reply rate against the expected ones only: most contact forms just email the site "
                 "owner, so silence from the rest is normal.")
    return lines


def main(argv: list[str] | None = None) -> int:
    """python -m leadbot.forms.tracking [--since YYYY-MM-DD] [--apply]  (default: dry run, prints the counts)."""
    import argparse
    ap = argparse.ArgumentParser(description="Recompute honest form tracking states (dry run unless --apply)")
    ap.add_argument("--since", default=None)
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    from ..context import build_context
    ctx = build_context()
    since = a.since and (a.since if len(a.since) > 10 else a.since + " 00:00:00")
    counts = refresh(ctx, since=since, write=a.apply)
    print(("APPLIED" if a.apply else "DRY RUN (nothing changed)") + f" since {since or '7 days ago'}")
    for k in sorted(counts):
        print(f"  {k}: {counts[k]}")
    if a.apply:
        for line in report_lines(ctx.db, since or _utc(ctx.now() - timedelta(days=7))):
            print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
