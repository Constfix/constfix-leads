"""Warm leads (agent 9): stages, nudges for Ray, follow-up drafts only on his tap, onboarding tasks, checklist."""
from datetime import datetime

import pytest

from leadbot import warm
from leadbot.context import UK
from leadbot.facts import check_text
from leadbot.outreach_mail.common import utc_str

# Mon 7 Dec 2026 is a Monday
MON = datetime(2026, 12, 7, 10, 0, tzinfo=UK)


def at(d, h, m=0):
    return datetime(2026, 12, d, h, m, tzinfo=UK)


@pytest.fixture
def wctx(ctx):
    ctx.now = lambda: MON
    return ctx


def set_now(ctx, dt):
    ctx.now = lambda: dt


def firm(ctx, name="Acme Block Management Ltd", domain="acmeblocks.co.uk", email="jane@acmeblocks.co.uk",
         status="contacted"):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, is_corporate) "
                        "VALUES (?,?,?,?,?,?,1)", (name, domain, f"https://{domain}/", "test", status, "form"))
    ctx.db.insert("INSERT INTO contacts(firm_id, email, first_name, source_url, source_kind) VALUES (?,?,?,?,?)",
                  (fid, email, "Jane", f"https://{domain}/contact", "own_site"))
    ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES (?,?,?,?,?,?)",
                  (fid, "form", "first", "x", "sent", utc_str(at(1, 11))))
    return fid


_N = [0]


def reply(ctx, fid, when, category, snippet, subject="Re: Contractor enquiry", sender="jane@acmeblocks.co.uk",
          draft=False):
    _N[0] += 1
    rid = ctx.db.insert(
        "INSERT INTO replies(firm_id, mailbox, rfc_message_id, from_addr, subject, snippet, category, received_at) "
        "VALUES (?,?,?,?,?,?,?,?)", (fid, "sales@constfix.co.uk", f"<r{_N[0]}.{when.timestamp()}@x>", sender, subject,
                                     snippet, category, utc_str(when)))
    if draft:
        mid = ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, subject, body, status) VALUES (?,?,?,?,?,?)",
                            (fid, "email", "reply", "Re: x", "draft", "drafted"))
        ctx.db.execute("UPDATE replies SET draft_ref=? WHERE id=?", (str(mid), rid))
    return rid


def we_answered(ctx, fid, when):
    ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES (?,?,?,?,?,?)",
                  (fid, "email", "reply", "answer", "sent", utc_str(when)))


def texts(ctx):
    return [t for t, _ in ctx.notifier.sent]


# ------------------------------------------------------------------ time
def test_working_time_skips_weekends_and_nights():
    # UK working hours: Mon-Fri 08:00-18:00 (10 a day)
    assert warm.working_hours_between(at(4, 16), at(7, 16)) == pytest.approx(10)       # Fri 16-18 + Mon 08-16
    assert warm.working_hours_between(at(7, 10), at(8, 11)) == pytest.approx(11)       # Mon 10-18 + Tue 08-11
    assert warm.working_hours_between(at(7, 19), at(8, 7)) == 0                         # overnight
    assert warm.working_days_between(at(4, 12), at(11, 12)) == 5                      # Fri -> next Fri
    assert warm.working_days_between(at(7, 9), at(7, 18)) == 0
    assert warm.in_working_hours(at(7, 8)) and warm.in_working_hours(at(7, 17))
    assert not warm.in_working_hours(at(7, 18)) and not warm.in_working_hours(at(7, 7))
    assert not warm.in_working_hours(at(5, 12))                                       # Saturday


def test_bank_holidays_are_not_working_time():
    from datetime import date
    hols = frozenset({date(2026, 12, 25), date(2026, 12, 28)})       # Christmas, Boxing Day (substitute Monday)
    t = lambda d, h: datetime(2026, 12, d, h, 0, tzinfo=UK)          # noqa: E731
    assert not warm.in_working_hours(t(25, 10), hols) and not warm.in_working_hours(t(28, 10), hols)
    assert warm.in_working_hours(t(29, 10), hols) and warm.in_working_hours(t(25, 10))   # no list -> weekday
    # Thu 24 10:00 -> Tue 29 10:00: Thu 8 h + Tue 2 h (Fri 25 and Mon 28 are holidays)
    assert warm.working_hours_between(t(24, 10), t(29, 10), hols) == pytest.approx(10)
    assert warm.working_hours_between(t(24, 10), t(29, 10)) == pytest.approx(30)
    assert warm.working_days_between(t(24, 12), t(29, 12), hols) == 1
    assert warm.working_days_between(t(24, 12), t(29, 12)) == 3


# ------------------------------------------------------------------ the main path
@pytest.mark.replies_on
def test_reply_to_followup_to_onboarding_to_approved(wctx, monkeypatch):
    ctx = wctx
    monkeypatch.setattr(warm, "HOT_NUDGE_HOURS", warm.NUDGE_US_HOURS)    # this test is about the one-day timing
    fid = firm(ctx)
    rid = reply(ctx, fid, at(7, 10), "interested", "Thanks Ray, sounds good. Can you tell me more?", draft=True)
    s = warm.stage_of(ctx, fid)
    assert s["stage"] == "new" and s["waiting_on"] == "us"
    set_now(ctx, at(8, 9))                                          # 23 working hours: no nudge yet
    assert warm.run(ctx)["nudged_us"] == 0
    set_now(ctx, at(8, 11))                                         # 25 working hours
    assert warm.run(ctx)["nudged_us"] == 1
    nudge = [(t, kw) for t, kw in ctx.notifier.sent if t.startswith("⏰")][-1]
    assert "Acme Block Management" in nudge[0] and "sales@ Drafts" in nudge[0]
    labels = [b[1] for row in nudge[1]["buttons"] for b in row]
    assert f"send_draft:{rid}" in labels and f"warm_done:{rid}" in labels
    assert warm.run(ctx)["nudged_us"] == 0                          # once only

    we_answered(ctx, fid, at(8, 12))
    s = warm.stage_of(ctx, fid)
    assert s["stage"] == "waiting_on_them" and s["waiting_days"] == 0
    set_now(ctx, at(14, 12))                                        # Tue 8 -> Mon 14 = 4 working days
    assert warm.run(ctx)["offered_followup"] == 0
    set_now(ctx, at(15, 12))                                        # 5 working days
    assert warm.run(ctx)["offered_followup"] == 1
    assert warm.run(ctx)["offered_followup"] == 0                   # offered once
    offer = [kw for t, kw in ctx.notifier.sent if t.startswith("🤝")][-1]
    assert [b[1] for b in offer["buttons"][0]] == [f"warm_draft:{fid}", f"warm_skip:{fid}"]

    sent_before = ctx.db.scalar("SELECT COUNT(*) FROM messages WHERE status='sent'")
    msg = warm.handle_callback(ctx, f"warm_draft:{fid}")             # Ray taps: a DRAFT, never a send
    assert "Follow-up draft to jane@acmeblocks.co.uk" in msg
    d = ctx.db.one("SELECT * FROM messages WHERE kind='warm_followup'")
    assert d["status"] == "drafted" and d["subject"] == "Re: Contractor enquiry"
    assert d["body"].startswith("Hi Jane,") and "approved contractor list" in d["body"]
    assert check_text(d["body"], "", first_email=False, require_opt_out=False, max_words=None).ok
    assert ctx.db.scalar("SELECT COUNT(*) FROM messages WHERE status='sent'") == sent_before

    # they come back with a supplier form + Fixflo link
    rid2 = reply(ctx, fid, at(16, 9), "certs", "Hi Ray, please complete our supplier registration form and send "
                 "your insurance and CHAS certificates. Jobs come through https://acme.fixflo.com/ once set up.")
    out = warm.on_reply(ctx, rid2, ctx.db.one("SELECT snippet FROM replies WHERE id=?", (rid2,))["snippet"])
    assert [p["name"] for p in out["portals"]] == ["Fixflo"] and out["checklist"]
    tasks = ctx.db.all("SELECT * FROM ray_queue WHERE kind='portal' AND firm_id=?", (fid,))
    assert len(tasks) == 1 and tasks[0]["url"] == "https://acme.fixflo.com/" and "Fixflo" in tasks[0]["title"]
    cl = [t for t in texts(ctx) if t.startswith("📎")][-1]
    assert "☑ Insurance certificate" in cl and "☑ CHAS certificate: CHAS (CHAS-29025871)" in cl
    assert "12550743" in cl and "8144" not in cl and "info@" not in cl
    assert warm.stage_of(ctx, fid)["stage"] == "onboarding"
    assert warm.on_reply(ctx, rid2, "")["checklist"] is False       # checklist once per reply

    set_now(ctx, at(21, 10))                                        # 3 working days: one reminder
    assert warm.run(ctx)["onboarding_reminders"] == 1
    assert warm.run(ctx)["onboarding_reminders"] == 0
    assert warm.handle_callback(ctx, f"warm_onb_done:{tasks[0]['id']}").startswith("Noted")
    assert ctx.db.scalar("SELECT status FROM ray_queue WHERE id=?", (tasks[0]["id"],)) == "done"

    reply(ctx, fid, at(22, 9), "approved", "Thanks, we've added you to our approved contractor list.")
    s = warm.stage_of(ctx, fid)
    assert s["stage"] == "approved" and s["waiting_on"] is None
    assert warm.make_followup_draft(ctx, fid)[0] is None            # no follow-ups once approved


def test_weekend_wait_not_counted(wctx, monkeypatch):
    ctx = wctx
    monkeypatch.setattr(warm, "HOT_NUDGE_HOURS", warm.NUDGE_US_HOURS)    # this test is about the one-day timing
    fid = firm(ctx)
    reply(ctx, fid, at(4, 16), "price", "What are your rates?")
    set_now(ctx, at(7, 15))
    assert warm.run(ctx)["nudged_us"] == 0                          # 23 h counting Fri + Mon only
    set_now(ctx, at(7, 16, 30))
    assert warm.run(ctx)["nudged_us"] == 1


def test_answered_already_button_and_ray_own_mail(wctx):
    ctx = wctx
    fid = firm(ctx)
    rid = reply(ctx, fid, at(7, 10), "call", "Can you give me a ring?")
    set_now(ctx, at(8, 11))
    assert warm.handle_callback(ctx, f"warm_done:{rid}") == "Noted: answered."
    assert warm.stage_of(ctx, fid)["waiting_on"] == "them"
    assert warm.run(ctx)["nudged_us"] == 0
    # Ray's own sales@ mail (ray_sync rows) also counts as an answer
    fid2 = firm(ctx, "Beta Lettings Ltd", "betalettings.co.uk", "tom@betalettings.co.uk")
    reply(ctx, fid2, at(7, 10), "interested", "Yes please send details", sender="tom@betalettings.co.uk")
    ctx.db.insert("INSERT INTO contact_history(domain, channel, contacted_on, source) VALUES (?,?,?,?)",
                  ("betalettings.co.uk", "email_ray", "2026-12-07", "ray_sent"))
    assert warm.stage_of(ctx, fid2)["stage"] == "waiting_on_them"


def test_automatic_mail_is_not_a_warm_lead(wctx):
    ctx = wctx
    fid = firm(ctx)
    for cat, text in (("autoack", "Thank you for contacting us, we have received your enquiry"),
                      ("newsletter", "Our December property market update"), ("ooo", "I'm away until Monday"),
                      ("bounce", "Delivery failed")):
        reply(ctx, fid, at(7, 10), cat, text)
    assert warm.stage_of(ctx, fid) is None and warm.leads(ctx) == []
    assert warm.summary(ctx) == "🤝 Warm leads: none yet"
    set_now(ctx, at(9, 10))
    assert warm.run(ctx)["nudged_us"] == 0 and not texts(ctx)


@pytest.mark.replies_on
def test_lost_and_never_drafted_for_do_not_contact(wctx):
    ctx = wctx
    a = firm(ctx)
    reply(ctx, a, at(7, 10), "interested", "Tell me more")
    reply(ctx, a, at(7, 12), "stop", "Actually please remove us")
    assert warm.stage_of(ctx, a)["stage"] == "lost"
    b = firm(ctx, "Gamma Estates Ltd", "gammaestates.co.uk", "sam@gammaestates.co.uk")
    reply(ctx, b, at(7, 10), "interested", "Interested", sender="sam@gammaestates.co.uk")
    we_answered(ctx, b, at(7, 11))
    ctx.db.suppress("email", "sam@gammaestates.co.uk", "asked us to stop", "reply")
    assert warm.stage_of(ctx, b)["stage"] == "waiting_on_them"      # email-level stop: tracker keeps the label...
    mid, msg = warm.make_followup_draft(ctx, b)
    assert mid is None and "do-not-contact" in msg                  # ...but never drafts to them
    c = firm(ctx, "Delta Homes Ltd", "deltahomes.co.uk", "kim@deltahomes.co.uk")
    reply(ctx, c, at(7, 10), "keep_on_file", "We'll keep your details on file", sender="kim@deltahomes.co.uk")
    ctx.db.insert("INSERT INTO outcomes(firm_id, outcome) VALUES (?,?)", (c, "not_interested"))
    assert warm.stage_of(ctx, c)["stage"] == "lost"


@pytest.mark.replies_on
def test_quiet_after_followup_becomes_lost(wctx):
    ctx = wctx
    fid = firm(ctx)
    reply(ctx, fid, at(7, 10), "certs", "Please send your insurance")
    we_answered(ctx, fid, at(7, 11))
    set_now(ctx, at(14, 12))
    warm.run(ctx)
    assert ctx.db.kv_get(f"warm_offer:{fid}")
    set_now(ctx, datetime(2027, 1, 15, 12, 0, tzinfo=UK))          # 20+ working days later (bank holidays skipped)
    s = warm.stage_of(ctx, fid)
    assert s["stage"] == "lost" and "20+" in s["reason"]


def test_ray_marks_approved_crosses_off(wctx):
    ctx = wctx
    fid = firm(ctx)
    reply(ctx, fid, at(7, 10), "interested", "Yes, send your details")
    assert warm.handle_callback(ctx, f"warm_stage:{fid}:approved") == "Marked approved us."
    assert warm.stage_of(ctx, fid)["stage"] == "approved"
    assert ctx.db.scalar("SELECT status FROM firms WHERE id=?", (fid,)) == "approved"
    assert ctx.db.is_suppressed("domain", "acmeblocks.co.uk")       # no more cold outreach to them
    assert warm.handle_callback(ctx, "warm_stage:999999:approved") == "That firm isn't known."
    assert warm.handle_callback(ctx, "warm_draft:notanumber") == "That button has expired."


def test_summary_and_list_order(wctx):
    ctx = wctx
    a = firm(ctx)
    reply(ctx, a, at(3, 10), "price", "Rates?")                     # waiting on us since Thu 3 Dec
    b = firm(ctx, "Beta Lettings Ltd", "betalettings.co.uk", "tom@betalettings.co.uk")
    reply(ctx, b, at(4, 10), "interested", "Interested", sender="tom@betalettings.co.uk")
    we_answered(ctx, b, at(4, 12))
    c = firm(ctx, "Gamma Estates Ltd", "gammaestates.co.uk", "sam@gammaestates.co.uk")
    reply(ctx, c, at(5, 10), "approved", "You have been approved, welcome on board.", sender="sam@gammaestates.co.uk")
    rows = warm.list_leads(ctx)
    assert [r["firm_id"] for r in rows] == [a, b, c]
    assert [r["stage"] for r in rows] == ["new", "waiting_on_them", "approved"]
    line = warm.summary(ctx)
    assert line.startswith("🤝 Warm leads: 1 new · 1 waiting on them · 1 approved us")
    assert "oldest waiting on us: Acme Block Management Ltd" in line
    assert all(k in rows[0] for k in ("name", "domain", "last_in", "next_action", "snippet", "portals"))


# ------------------------------------------------------------------ text detection
@pytest.mark.parametrize("text, names", [
    ("Please register via https://www.delta-esourcing.com/respond/ABC123 so we can add you.", ["Delta eSourcing"]),
    ("Our new supplier form is here: https://forms.office.com/r/AbC12 - please complete the form.",
     ["supplier sign-up form"]),
    ("Please fill in https://acmehomes.co.uk/supplier-registration/ and return it.", ["supplier registration page"]),
    ("We manage jobs on Fixflo; please register on Fixflo and we'll send you an invite.", ["Fixflo"]),
    ("All our contractors are on https://intendhost.co.uk/acme/aspx/Home", ["In-Tend"]),
    ("Constructionline gold is required, register at www.constructionline.co.uk", ["Constructionline"]),
    ("Thanks, we'll keep your details on file.", []),
    ("We noticed you're CHAS and SafeContractor accredited, great.", []),          # our own facts, not a portal ask
    ("Have a look at https://www.acmehomes.co.uk/about-us for our story.", []),
])
def test_detect_portals(text, names):
    assert [p["name"] for p in warm.detect_portals(text)] == names


def test_onboarding_signals_and_checklist():
    sig = warm.onboarding_signals("Please complete our PQQ and the attached supplier questionnaire.")
    assert "pqq" in sig and "supplier questionnaire" in sig
    assert warm.onboarding_signals("Thanks for your email, we'll be in touch.") == []
    cl = warm.checklist("Can you send RAMS, a waste carrier licence, H&S policy and your bank details?", "Acme")
    assert "☑ Waste carrier licence" in cl and "☑ H&S Policy" in cl
    assert "Only you:" in cl and "RAMS" in cl and "bank, VAT or UTR details" in cl
    assert "☐ Capability statement" in cl


def test_followup_wordings_pass_checker():
    for cat in ("certs", "keep_on_file", "interested", "price", "other"):
        lead = {"stage": "waiting_on_them", "last_category": cat}
        body = warm.followup_body(lead, "Jane")
        r = check_text(body, "", first_email=False, require_opt_out=False, max_words=None)
        assert r.ok, (cat, r.problems)
        assert "£" not in body and "8144" not in body and "info@" not in body
    onb = warm.followup_body({"stage": "onboarding", "last_category": "certs"})
    assert onb.startswith("Hello,") and "supplier set-up" in onb


@pytest.mark.replies_on
def test_run_never_emails_anyone(wctx, monkeypatch):
    import smtplib
    monkeypatch.setattr(smtplib, "SMTP", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no SMTP")))
    monkeypatch.setattr(smtplib, "SMTP_SSL", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no SMTP")))
    ctx = wctx
    fid = firm(ctx)
    reply(ctx, fid, at(1, 10), "interested", "Yes please")
    we_answered(ctx, fid, at(1, 12))
    set_now(ctx, at(9, 12))
    out = warm.run(ctx)
    assert out["offered_followup"] == 1
    assert ctx.db.scalar("SELECT COUNT(*) FROM messages WHERE kind='warm_followup'") == 0   # nothing until Ray taps


@pytest.mark.replies_on
def test_live_followup_goes_to_gmail_drafts_only(wctx, monkeypatch):
    from leadbot.config import Mailbox
    ctx = wctx
    ctx.settings.dry_run = False
    ctx.settings.sales_mailbox = Mailbox("sales@constfix.co.uk", "smtp.gmail.com", 587, "imap.gmail.com", 993,
                                         "sales@constfix.co.uk", "pw", "sales")
    appended = []

    class FakeM:
        def append(self, folder, flags, when, raw):
            appended.append((folder, flags, raw))
            return "OK", [b""]

    monkeypatch.setattr(warm, "imap_open", lambda mb: FakeM())
    monkeypatch.setattr(warm, "find_folder", lambda M, flag, default: "[Gmail]/Drafts")
    monkeypatch.setattr(warm, "imap_close", lambda M: None)
    fid = firm(ctx)
    rid = reply(ctx, fid, at(1, 10), "certs", "Please send your insurance certificate")
    we_answered(ctx, fid, at(1, 12))
    set_now(ctx, at(9, 12))
    mid, msg = warm.make_followup_draft(ctx, fid)
    assert mid and "in sales@ Drafts" in msg
    folder, flags, raw = appended[0]
    assert folder == '"[Gmail]/Drafts"' and flags == "(\\Draft)"
    rfc = ctx.db.scalar("SELECT rfc_message_id FROM replies WHERE id=?", (rid,))
    assert f"In-Reply-To: {rfc}".encode() in raw and b"List-Unsubscribe" not in raw
    assert b"documents reached you" in raw
    assert ctx.db.scalar("SELECT status FROM messages WHERE id=?", (mid,)) == "drafted"


# ------------------------------------------------------------------ checklist facts (word for word from MEMORY)
def test_checklist_facts_are_word_for_word_in_memory(ctx):
    from pathlib import Path
    memory = Path(__file__).resolve().parents[1].joinpath("docs", "MEMORY.md").read_text()
    for key, fact in warm.DOC_FACTS.items():
        assert fact in memory, (key, fact)
    for key, (y, m, d) in warm.EXPIRIES.items():                   # expiry dates are the ones MEMORY states
        assert f"{d:02d}/{m:02d}/{y}" in memory
    from datetime import date
    cl = warm.checklist("Please send insurance, CHAS and SafeContractor certificates", "Acme", date(2026, 12, 15))
    for line in cl.splitlines():
        if any(k in line for k in ("Insurance certificate", "CHAS certificate", "SafeContractor certificate")):
            assert "check this is still current" in line, line
    assert "Zurich" in cl and "PI is £100k" in cl and "UP0952" in cl and "CHAS-29025871" in cl


def test_checklist_never_carries_bank_vat_utr_details():
    from datetime import date
    ask = ("Please send your bank details (sort code and account number), VAT number and UTR. For reference ours is "
           "VAT GB123456789, sort code 12-34-56, account 12345678.")
    cl = warm.checklist(ask, "Acme", date(2026, 12, 15))
    assert "you fill these in yourself" in cl
    for bad in ("GB123456789", "12-34-56", "12345678", "sort code 1", "IBAN"):
        assert bad not in cl
    import re
    assert set(re.findall(r"\d{6,}", cl)) <= {"12550743", "29025871"}   # only the company and CHAS numbers


def test_expiry_warnings():
    from datetime import date
    soon = warm.checklist("insurance", "Acme", date(2027, 5, 20))
    assert "⚠️ expires 04/07/2027: check this is still current" in soon
    assert "⚠️ EXPIRED 01/04/2027: renew before sending" in soon
    assert soon.count("EXPIRED") == 2                             # CHAS and SafeContractor


# ------------------------------------------------------------------ dashboard card (read-only connection)
def test_warm_card_on_read_only_connection(wctx):
    from leadbot.webapp.data import connect_ro
    from leadbot.webapp.warm_card import card_data
    ctx = wctx
    a = firm(ctx)
    reply(ctx, a, at(3, 10), "price", "What do you charge? https://acme.fixflo.com/ for jobs once registered")
    b = firm(ctx, "Beta Lettings Ltd", "betalettings.co.uk", "tom@betalettings.co.uk")
    reply(ctx, b, at(4, 10), "interested", "Interested", sender="tom@betalettings.co.uk")
    we_answered(ctx, b, at(4, 12))
    c = firm(ctx, "Gamma Estates Ltd", "gammaestates.co.uk", "sam@gammaestates.co.uk")
    reply(ctx, c, at(5, 10), "approved", "You have been approved, welcome on board.", sender="sam@gammaestates.co.uk")
    conn = connect_ro(ctx.db.path)
    try:
        d = card_data(conn, at(7, 12))
    finally:
        conn.close()
    assert d["total"] == 3 and d["counts"]["onboarding"] == 1 and d["counts"]["approved"] == 1
    assert d["urgent"] == 1 and d["won_this_week"] == 1
    first = d["rows"][0]
    assert first["firm"] == "Acme Block Management Ltd" and first["urgent"] and first["waiting"].startswith("waiting on us")
    assert first["portals"] == [{"name": "Fixflo", "url": "https://acme.fixflo.com/"}]
    assert all("from_addr" not in r and "@" not in r["text"] for r in d["rows"])
    stages = [r["stage"] for r in d["rows"]]
    assert stages == [r["stage"] for r in warm.leads(ctx)]          # same logic as the nudges


def test_warm_card_adapter_refuses_writes(wctx):
    from leadbot.webapp.warm_card import _ReadOnlyDB
    from leadbot.webapp.data import connect_ro
    conn = connect_ro(wctx.db.path)
    try:
        db = _ReadOnlyDB(conn)
        for fn in (db.execute, db.insert, db.kv_set, db.log_event, db.suppress, db.queue_for_ray):
            with pytest.raises(PermissionError):
                fn("x")
        with pytest.raises(Exception):
            conn.execute("INSERT INTO kv(key, value) VALUES ('a','b')")
    finally:
        conn.close()


# ------------------------------------------------------------------ weekly win report
def test_win_report(wctx):
    ctx = wctx
    set_now(ctx, at(14, 8))                                        # Monday 14 Dec, 08:00
    a = firm(ctx)                                                  # source 'test'
    ctx.db.execute("UPDATE firms SET source='ch_bulk' WHERE id=?", (a,))
    ctx.db.execute("UPDATE messages SET variant='form-approved-2' WHERE firm_id=?", (a,))
    reply(ctx, a, at(9, 10), "approved", "We've added you to our approved contractor list.")
    b = firm(ctx, "Beta Lettings Ltd", "betalettings.co.uk", "tom@betalettings.co.uk")
    ctx.db.execute("UPDATE firms SET source='directories:tpi' WHERE id=?", (b,))
    ctx.db.execute("UPDATE messages SET channel='email', body_variant='email-approved-1' WHERE firm_id=?", (b,))
    reply(ctx, b, at(2, 10), "interested", "Interested", sender="tom@betalettings.co.uk")
    c = firm(ctx, "Gamma Estates Ltd", "gammaestates.co.uk", "sam@gammaestates.co.uk")
    ctx.db.execute("UPDATE firms SET source='forms_used' WHERE id=?", (c,))
    ctx.db.execute("DELETE FROM messages WHERE firm_id=?", (c,))    # reached by Ray's 8-10 Dec forms only
    reply(ctx, c, at(1, 10), "certs", "Send insurance", sender="sam@gammaestates.co.uk")
    ctx.db.execute("INSERT INTO outcomes(firm_id, outcome, ts) VALUES (?,?,?)", (c, "added_to_list", "2026-12-03 10:00:00"))
    st = warm.win_stats(ctx)
    assert [w["name"] for w in st["wins"]] == ["Acme Block Management Ltd"]
    assert st["replied"] == 3 and st["approved"] == 2
    assert st["by_source"]["Companies House"] == {"replied": 1, "approved": 1}
    assert st["by_source"]["directories"] == {"replied": 1, "approved": 0}
    assert st["by_source"]["8-10 Dec forms"] == {"replied": 1, "approved": 1}
    assert st["by_wording"]["form-approved-2"] == {"replied": 1, "approved": 1}
    assert st["by_wording"]["email-approved-1"] == {"replied": 1, "approved": 0}
    assert st["by_wording"]["before the bot"] == {"replied": 1, "approved": 1}
    full = warm.win_report(ctx)
    assert full.splitlines()[0] == "🏆 Approved us this week: 1 (Acme Block Management Ltd)"
    assert "2 of 3 (67%)" in full and "By source:" in full and "By wording:" in full
    assert len(warm.win_report(ctx, compact=True).splitlines()) == 2


def test_no_nudges_on_bank_holidays(wctx):
    """Ray only hears from warm.py Mon-Fri 08:00-18:00 and never on a bank holiday (built-in list: 25 + 28 Dec)."""
    ctx = wctx
    fid = firm(ctx)
    reply(ctx, fid, at(24, 10), "interested", "Thanks Ray, sounds good. Can you tell me more?", draft=True)
    set_now(ctx, at(28, 11))                                       # Mon 28 Dec: substitute Boxing Day
    out = warm.run(ctx)
    assert out["nudged_us"] == 0 and out.get("note") == "outside working hours"
    assert not [t for t in texts(ctx) if t.startswith("⏰")]
    set_now(ctx, at(29, 11))                                       # Tue 29 Dec: Thu 8 h + Tue 3 h = 11 working h
    assert warm.run(ctx)["nudged_us"] == 1


def test_hot_reply_nudges_after_two_working_hours_others_after_a_day(wctx):
    """IMP2 (16 Dec): an interested / job / call / price reply reminds Ray after 2 working hours, not a whole day;
    'question'/'other' replies keep the one-working-day reminder. Still Telegram to Ray only, never to the lead."""
    ctx = wctx
    hot = firm(ctx)
    cool = firm(ctx, name="Bravo Lettings Ltd", domain="bravolets.co.uk", email="tom@bravolets.co.uk")
    reply(ctx, hot, at(7, 10), "interested", "Happy to include you in our contractor network.")
    reply(ctx, cool, at(7, 10), "question", "Which areas do you cover?")
    set_now(ctx, at(7, 11, 30))
    assert warm.run(ctx)["nudged_us"] == 0                          # 1.5 working hours: too soon for both
    set_now(ctx, at(7, 12, 30))
    assert warm.run(ctx)["nudged_us"] == 1                          # 2.5 h: the hot one only
    assert any("Acme Block Management" in t for t, _ in ctx.notifier.sent)
    assert not any("Bravo Lettings" in t for t, _ in ctx.notifier.sent)
    assert warm.run(ctx)["nudged_us"] == 0                          # once only
    ctx.tunables.set(["warm", "hot_nudge_hours"], 4, "test")
    assert warm._nudge_after(ctx, {"last_category": "job"}) == 4.0
    assert warm._nudge_after(ctx, {"last_category": "question"}) == float(warm.NUDGE_US_HOURS)
