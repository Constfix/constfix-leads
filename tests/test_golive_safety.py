"""Go-live safety (DRY_RUN off): every path that can send or submit something, proven with fakes.

Fake SMTP/IMAP and a fake Gmail for the sales@ check; real send_gate, real caps, real writer and phrase checker."""
import imaplib
import json
import smtplib
import threading
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

import pytest

import leadbot.outreach_mail.sender as sender_mod
from leadbot import main as M
from leadbot.checker import check, gate, send_gate
from leadbot.facts import OPT_OUT_LINE, SIGN_OFF, SIGNATURE, check_form_message, check_text, identity_problem
from leadbot.outreach_mail import send_due, send_prospect_batch
from leadbot.outreach_mail.caps import clip_total, daily_caps, mailbox_row
from leadbot.outreach_mail.common import ForbiddenContent, smtp_send
from leadbot.outreach_mail.writer import FORM_SIGN, write_message
from tests.test_checker_gate import fake_imap, mk, sent
from tests.test_mail import SALES, FakeIMAP, FakeSMTP, at, mbox

WED_LATE = at(2026, 12, 16, 17, 20)          # late in the window: almost all of today's cap is due by now
SAT = at(2026, 12, 19, 10, 0)
FORBIDDEN_STRINGS = ("info@constfix", "8144 8113", "81448113")


@pytest.fixture
def live(ctx, monkeypatch):
    """DRY_RUN off, sales@ only (Ray's set-up), fake SMTP, fake Gmail for the sales@ check (fail-closed path real)."""
    FakeSMTP.sent, FakeSMTP.route, FakeIMAP.store = [], {}, {}
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeIMAP)
    gmail = {"sent_to": set(), "received_from": set(), "recent_sent_to": set(), "human_from": set()}
    gate._conns.clear()
    fake_imap(ctx, monkeypatch, sent_to=gmail["sent_to"], received_from=gmail["received_from"],
              recent_sent_to=gmail["recent_sent_to"], human_from=gmail["human_from"])
    ctx.settings.sales_mailbox = mbox(SALES, "sales")
    ctx.settings.outreach_mailboxes = []
    ctx.settings.seed_inboxes = []
    ctx.settings.dry_run = False
    ctx.now = lambda: WED_LATE
    yield ctx, gmail
    gate._conns.clear()


def email_firm(ctx, name, domain, **kw):
    kw.setdefault("fact_text", f"{name.split()[0]} manages 40 blocks in Hackney")
    return mk(ctx, name, domain, email=kw.pop("email", f"jane@{domain}"), **kw)


def sent_to():
    return [m["To"] for m in FakeSMTP.sent]


def send_paced(ctx, n: int, start=None, step_min: int = 10, max_runs: int = 30) -> int:
    """Email pacing sends one per mailbox per run with a gap: run the 2-minute job forward in time until n went."""
    t = start or at(2026, 12, 16, 15, 0)
    for _ in range(max_runs):
        ctx.now = (lambda x: (lambda: x))(t)
        send_due(ctx)
        if len(FakeSMTP.sent) >= n:
            break
        t += timedelta(minutes=step_min)
    return len(FakeSMTP.sent)


# ---------------------------------------------------------------- 1. every cold email passes send_gate
def test_every_cold_email_passes_the_gate(live, monkeypatch):
    ctx, gmail = live
    db = ctx.db
    calls = []
    real_gate = sender_mod.gate
    monkeypatch.setattr(sender_mod, "gate", lambda c, f, k: calls.append((f, real_gate(c, f, k))) or calls[-1][1])
    clean = email_firm(ctx, "Clean Estates", "cleanestates.co.uk")
    bad = {}
    bad["domain"] = email_firm(ctx, "Domain Estates", "baddomain.co.uk")
    db.suppress("domain", "baddomain.co.uk", "asked us to stop", "test")
    bad["email"] = email_firm(ctx, "Mail Estates", "badmail.co.uk")
    db.suppress("email", "jane@badmail.co.uk", "asked us to stop", "test")
    bad["name"] = email_firm(ctx, "Named Stop Estates", "namedstop.co.uk")
    db.suppress("name", "Named Stop Estates", "asked us to stop", "test")
    bad["phone"] = email_firm(ctx, "Phone Estates", "phoneestates.co.uk")
    db.suppress("phone", "02071234567", "said no on WhatsApp", "test")
    db.log_event("verified", bad["phone"], "checker", {"phones": ["442071234567"]})
    bad["not_corporate"] = email_firm(ctx, "Sole Trader Estates", "soletrader.co.uk", is_corporate=0)
    bad["gmail_seen"] = email_firm(ctx, "Seen Estates", "seenestates.co.uk")
    gmail["sent_to"].add("seenestates.co.uk")
    gmail["recent_sent_to"].add("seenestates.co.uk")         # Ray emailed them in the last 30 days
    bad["gmail_talking"] = email_firm(ctx, "Talking Estates", "talkingestates.co.uk")
    gmail["received_from"].add("talkingestates.co.uk")
    gmail["human_from"].add("talkingestates.co.uk")           # they wrote to sales@: Ray's conversation
    bad["replied"] = email_firm(ctx, "Replied Estates", "repliedestates.co.uk")
    db.insert("INSERT INTO replies(firm_id, mailbox, from_addr, category) VALUES (?,?,?,?)",
              (bad["replied"], SALES, "jo@repliedestates.co.uk", "interested"))
    bad["client"] = email_firm(ctx, "Urang Property Management", "urang.co.uk")          # exclude list (client)
    out_of_pipeline = {
        "approved": email_firm(ctx, "Approved Estates", "approvedestates.co.uk", status="approved"),
        "dup": email_firm(ctx, "Dup Estates", "dupestates.co.uk", status="dup"),
        "excluded": email_firm(ctx, "Excluded Estates", "excludedestates.co.uk", status="excluded"),
        "dnc": email_firm(ctx, "Stopped Estates", "stoppedestates.co.uk", status="dnc"),
    }
    recent = email_firm(ctx, "Recent Estates", "recentestates.co.uk", status="contacted")
    sent(ctx, recent, (WED_LATE - timedelta(days=10)).date().isoformat(), mailbox=SALES)  # 10 days ago: 30-day rule
    out = send_due(ctx)
    assert sent_to() == ["jane@cleanestates.co.uk"], (sent_to(), out)
    ok_firms = {f for f, (ok, _) in calls if ok}
    assert ok_firms == {clean}                                     # the gate said yes to the one we sent, only
    for why, fid in {**bad, **out_of_pipeline, "recent": recent}.items():
        for kind in ("first", "followup"):
            ok, reason = send_gate(ctx, fid, "email", kind)
            assert not ok, (why, kind, reason)
    msg = FakeSMTP.sent[0]
    body = msg.get_content()
    assert body.rstrip().endswith(SIGNATURE) and OPT_OUT_LINE in body and SIGN_OFF in body   # exact signature
    assert msg["From"].endswith(f"<{SALES}>") and msg["Reply-To"] == SALES
    assert not any(s in msg.as_string() for s in FORBIDDEN_STRINGS)


def test_gmail_check_fails_closed_live(live, monkeypatch):
    ctx, _ = live
    fid = email_firm(ctx, "Clean Estates", "cleanestates.co.uk")
    fake_imap(ctx, monkeypatch, fail=True)
    ctx.settings.sales_mailbox = mbox(SALES, "sales")
    gate._conns.clear()
    ok, why = send_gate(ctx, fid, "email", "first")
    assert not ok and why.startswith("gmail check failed")
    assert send_due(ctx)["sent"] == 0 and FakeSMTP.sent == []
    ctx.settings.sales_mailbox = None                               # no sales@ at all in live: nothing goes
    ok, why = send_gate(ctx, fid, "email", "first")
    assert not ok and "not configured" in why


# ---------------------------------------------------------------- 2. every form passes send_gate (before any browser)
def test_forms_gate_runs_before_the_browser(live, monkeypatch):
    ctx, gmail = live
    import leadbot.forms.submit as S
    from leadbot import checker
    fid = mk(ctx, "Form Estates", "formestates.co.uk", channel="form", form_url="https://formestates.co.uk/contact",
             form_notes='{"has_form": true, "form_kind": "general", "captcha": false}')
    monkeypatch.setattr(checker, "send_gate", lambda c, f, ch, k="first": (False, "suppressed domain x"))

    class NoBrowser:
        def new_context(self, *a, **k):
            raise AssertionError("the browser must not be used when the gate says no")
        new_page = new_context
    out = S._process(ctx, None, NoBrowser(), ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,)), lambda s: None)
    assert out == "skipped"


@pytest.mark.parametrize("case", ["captcha", "suppressed", "not_corporate", "replied", "approved", "rotation_too_soon",
                                  "repair_form", "no_sales"])
def test_forms_gate_blocks(live, case):
    ctx, _ = live
    db = ctx.db
    notes = {"has_form": True, "form_kind": "general", "captcha": False}
    kw = {}
    if case == "captcha":
        notes.update(captcha=True, captcha_kind=["recaptcha"])
    if case == "repair_form":
        notes.update(form_kind="repair", resident_repair_form=True)
    if case == "no_sales":
        notes.update(no_solicitation=True)
    if case == "not_corporate":
        kw["is_corporate"] = 0
    if case == "approved":
        kw["status"] = "approved"
    fid = mk(ctx, f"Case {case} Estates", f"case{case.replace('_', '')}.co.uk", channel="form",
             form_url=f"https://case{case}.co.uk/contact", form_notes=json.dumps(notes), **kw)
    kind = "first"
    if case == "suppressed":
        db.suppress("domain", f"case{case}.co.uk", "client", "test")
    if case == "replied":
        db.insert("INSERT INTO replies(firm_id, mailbox, from_addr, category) VALUES (?,?,?,?)",
                  (fid, SALES, f"x@case{case}.co.uk", "keep_on_file"))
    if case == "rotation_too_soon":
        sent(ctx, fid, (WED_LATE - timedelta(days=9)).date().isoformat(), channel="form")
        kind = "rotation"
    ok, why = send_gate(ctx, fid, "form", kind)
    assert not ok, (case, why)


# ---------------------------------------------------------------- 3. info@ and 020 8144 8113 never go out
@pytest.mark.parametrize("text", ["info@constfix.co.uk", "INFO@ConstFix.co.uk", "info [at] constfix.co.uk",
                                  "020 8144 8113", "02081448113", "+44 (0)20 8144 8113", "+44 20 8144 8113",
                                  "0208 144 8113", "(020) 8144-8113"])
def test_forbidden_identity_in_every_spelling(text):
    assert identity_problem(f"Call us on {text} today") is not None
    assert not check_text(f"Hello,\n\nCall {text}.\n\n{OPT_OUT_LINE}\n\n{SIGN_OFF}\n{SIGNATURE}", "Hi").ok
    assert not check_form_message(f"Hello,\n\nCall {text}.\n\n{OPT_OUT_LINE}\n\n{SIGN_OFF}\n{FORM_SIGN}").ok
    em = EmailMessage()
    em["From"], em["To"], em["Subject"] = SALES, "x@y.co.uk", "Hi"
    em.set_content(f"Hello {text}")
    with pytest.raises(ForbiddenContent):
        smtp_send(mbox(SALES, "sales"), em)                         # last line of defence, every email path


def test_nothing_we_write_holds_them(live):
    ctx, _ = live
    from leadbot.outreach_mail.replies import TEMPLATES
    texts = [SIGNATURE, FORM_SIGN, OPT_OUT_LINE, SIGN_OFF, json.dumps(ctx.limits.get("identity", default={}) and {
        k: v for k, v in ctx.limits.get("identity").items() if k != "never_use"}, default=dict)]   # form_address: a block
    texts += [" ".join(t) for t in TEMPLATES.values()]
    fid = email_firm(ctx, "Writer Estates", "writerestates.co.uk", channel="form",
                     form_url="https://writerestates.co.uk/contact")
    for kind, channel in (("first", "email"), ("first", "form"), ("followup", "email"), ("rotation", "form"),
                          ("apology", "email")):
        mid = write_message(ctx, fid, kind, channel)
        texts.append(ctx.db.scalar("SELECT body FROM messages WHERE id=?", (mid,)))
        texts.append(ctx.db.scalar("SELECT subject FROM messages WHERE id=?", (mid,)) or "")
    for t in texts:
        assert identity_problem(t) is None and not any(s in t for s in FORBIDDEN_STRINGS), t[:80]
    ident = ctx.limits.get("identity")
    assert ident["form_email"] == "sales@constfix.co.uk" and ident["form_phone"] == "020 3290 8568"
    assert ident["reply_to"] == "sales@constfix.co.uk"


def test_every_cold_message_has_signature_and_opt_out(live):
    ctx, _ = live
    fid = email_firm(ctx, "Sig Estates", "sigestates.co.uk", channel="form", form_url="https://sigestates.co.uk/c")
    sent(ctx, fid, "2026-11-01", channel="form")
    for kind, channel in (("first", "email"), ("followup", "email"), ("first", "form"), ("rotation", "form")):
        mid = write_message(ctx, fid, kind, channel)
        m = ctx.db.one("SELECT * FROM messages WHERE id=?", (mid,))
        assert m["status"] == "drafted", (kind, channel, m["blocked_reason"])
        assert OPT_OUT_LINE in m["body"], (kind, channel)
        end = SIGNATURE if channel == "email" else FORM_SIGN
        assert m["body"].rstrip().endswith(f"{SIGN_OFF}\n{end}"), (kind, channel)


# ---------------------------------------------------------------- 4. caps
def test_email_caps_sales_ramp_weekend_and_total(live):
    ctx, _ = live
    assert daily_caps(ctx)[SALES] == 50                            # first day: 50
    ctx.db.execute("UPDATE mailboxes SET daily_cap=100 WHERE address=?", (SALES,))
    assert daily_caps(ctx)[SALES] == 70                            # never above 70
    ctx.now = lambda: SAT
    assert daily_caps(ctx)[SALES] == 0                             # weekends: none
    assert sum(clip_total(ctx, {"a@x": 200, "b@x": 200, SALES: 70}).values()) == 250   # total cap


def test_send_due_never_exceeds_the_cap(live):
    ctx, _ = live
    for i in range(75):
        email_firm(ctx, f"Cap{i} Estates", f"cap{i}estates.co.uk")
    send_due(ctx)
    send_due(ctx)
    assert 0 < len(FakeSMTP.sent) <= 50
    assert len(set(sent_to())) == len(FakeSMTP.sent)               # nobody twice


def test_forms_caps(live):
    ctx, _ = live
    from leadbot.forms.caps import forms_cap_today
    start, hard = int(ctx.limits.get("forms", "start_per_day")), int(ctx.limits.get("forms", "hard_cap_per_day"))
    assert (start, hard) == (500, 550)                              # Ray 15 Dec 17:35: 500 forms a day
    assert forms_cap_today(ctx) == start
    ctx.tunables.set(["forms", "per_day"], 1000, "test")
    assert forms_cap_today(ctx) == hard                             # the brain can never go past the hard cap


# ---------------------------------------------------------------- 5. /pause stops everything within a minute
def test_pause_stops_email_forms_prospects(live, monkeypatch):
    ctx, _ = live
    from leadbot.forms import submit_due_forms
    for i in range(5):
        email_firm(ctx, f"Pause{i} Estates", f"pause{i}estates.co.uk")
    real = sender_mod.deliver

    def deliver_then_pause(c, mb, mid, to, cid=None):
        r = real(c, mb, mid, to, cid)
        c.db.kv_set("paused", "1")                                 # Ray taps /pause during the batch
        return r
    monkeypatch.setattr(sender_mod, "deliver", deliver_then_pause)
    send_due(ctx)
    assert len(FakeSMTP.sent) == 1                                  # stops after the email in flight
    assert send_due(ctx).get("reason") == "paused"
    assert submit_due_forms(ctx, 5)["note"] == "paused"
    ctx.db.kv_set("prospects_ok", "1")
    assert send_prospect_batch(ctx) == 0
    assert M.TICK_SECONDS <= 30                                     # every lane looks at least every 30 s


def test_lane_and_main_contexts_read_paused_on_stop(live):
    ctx, _ = live
    stop = threading.Event()
    lc = M.LaneCtx(ctx, stop)
    assert not lc.paused
    stop.set()
    assert lc.paused and ctx.db.kv_get("paused") != "1"


# ---------------------------------------------------------------- 6. prospects: only after Ray's OK, one per firm
def test_prospects_wait_for_ok_and_go_once(live, monkeypatch):
    ctx, _ = live
    import leadbot.checker as chk

    def fake_check(c, fid):     # what the real check does when it finds the address on their own site
        c.db.execute("UPDATE firms SET status='verified', is_corporate=1, channel='email', fact_quote='q', "
                     "fact_url='https://x' WHERE id=?", (fid,))
        c.db.execute("UPDATE contacts SET published_on_own_site=1, mx_ok=1 WHERE firm_id=?", (fid,))
        return "verified"
    monkeypatch.setattr(chk, "check_firm", fake_check)
    assert send_prospect_batch(ctx) == 0 and FakeSMTP.sent == []   # no OK yet
    ctx.db.kv_set("prospects_ok", "1")
    n1 = send_prospect_batch(ctx)
    assert 0 < n1 <= 10 and len(FakeSMTP.sent) == n1
    ctx.now = lambda: WED_LATE + timedelta(days=1)
    n2 = send_prospect_batch(ctx)
    assert len(set(sent_to())) == len(FakeSMTP.sent) == n1 + n2   # never the same firm twice
    firms = [r["firm_id"] for r in ctx.db.all("SELECT firm_id FROM messages WHERE kind='prospect' AND status='sent'")]
    assert len(firms) == len(set(firms))


# ---------------------------------------------------------------- 7. one apology per 'stop', even across a restart
@pytest.mark.replies_on
def test_apology_goes_once(live, monkeypatch):
    ctx, _ = live
    import leadbot.outreach_mail.replies as R
    fid = email_firm(ctx, "Sorry Estates", "sorryestates.co.uk", status="dnc")
    r1 = ctx.db.insert("INSERT INTO replies(firm_id, mailbox, from_addr, subject, category, rfc_message_id, handled) "
                       "VALUES (?,?,?,?,?,?,0)", (fid, SALES, "jane@sorryestates.co.uk", "Re: x", "stop", "<a@b>"))
    calls = []

    def crash(mb, em):
        calls.append(em["To"])
        raise KeyboardInterrupt                                     # the bot is killed right after the SMTP call
    monkeypatch.setattr(R, "smtp_send", crash)
    with pytest.raises(KeyboardInterrupt):
        R._send_pending_apologies(ctx)
    monkeypatch.setattr(R, "smtp_send", lambda mb, em: calls.append(em["To"]))
    R._send_pending_apologies(ctx)                                  # after the restart: not again
    ctx.db.insert("INSERT INTO replies(firm_id, mailbox, from_addr, subject, category, rfc_message_id, handled) "
                  "VALUES (?,?,?,?,?,?,0)", (fid, SALES, "jane@sorryestates.co.uk", "Re: x", "stop", "<c@d>"))
    R._send_pending_apologies(ctx)                                  # a second 'stop' from them: still once
    assert calls == ["jane@sorryestates.co.uk"]
    assert r1


# ---------------------------------------------------------------- 8. spam placement stops the mailbox
def test_spam_placement_stops_sales(live):
    ctx, _ = live
    from leadbot.outreach_mail import placement
    email_firm(ctx, "After Spam Estates", "afterspam.co.uk")
    mailbox_row(ctx, SALES, "sales")
    placement._on_spam(ctx, SALES, "seed1@gmail.com")
    assert daily_caps(ctx)[SALES] == 0
    assert send_due(ctx)["sent"] == 0 and FakeSMTP.sent == []


# ---------------------------------------------------------------- 9. no email outside Mon-Fri 08:00-17:30
# (forms have their own window, forms.window: 24/7 since Ray's 15 Dec 17:40 message - email keeps send_window)
@pytest.mark.parametrize("when", [SAT, at(2026, 12, 20, 12), at(2026, 12, 16, 7, 59), at(2026, 12, 16, 17, 31),
                                  at(2026, 12, 16, 22, 0)])
def test_nothing_outside_the_window(live, when):
    ctx, _ = live
    from leadbot.forms.submit import _not_now, forms_window
    email_firm(ctx, "Window Estates", "windowestates.co.uk")
    ctx.now = lambda: when
    ctx.db.kv_set("prospects_ok", "1")
    sw = ctx.limits.get("send_window")
    assert when.weekday() not in sw["days"] or not sw["start"] <= f"{when:%H:%M}" < sw["end"]
    assert send_due(ctx)["sent"] == 0
    assert send_prospect_batch(ctx) == 0
    assert FakeSMTP.sent == []
    fw = forms_window(ctx)
    in_forms = when.weekday() in fw["days"] and fw["start"] <= f"{when:%H:%M}" < fw["end"]
    assert (_not_now(ctx) is None) == in_forms


# ---------------------------------------------------------------- 10. /golive restart can't double-send
def test_restart_mid_send_never_sends_twice(live, monkeypatch):
    ctx, _ = live
    fid = email_firm(ctx, "Inflight Estates", "inflight.co.uk")
    real = sender_mod.smtp_send

    def killed(mb, em):
        real(mb, em)                                                # it went...
        raise KeyboardInterrupt                                     # ...and the bot died before writing it down
    monkeypatch.setattr(sender_mod, "smtp_send", killed)
    with pytest.raises(KeyboardInterrupt):
        send_due(ctx)
    assert ctx.db.scalar("SELECT status FROM messages WHERE firm_id=?", (fid,)) == "sending"
    monkeypatch.setattr(sender_mod, "smtp_send", real)
    send_due(ctx)                                                   # the restarted bot
    assert sent_to() == ["jane@inflight.co.uk"]                    # once
    assert not send_gate(ctx, fid, "email", "first")[0]            # counts as contacted
    ctx.db.execute("UPDATE messages SET sent_at=datetime('now','-20 minutes') WHERE firm_id=?", (fid,))
    send_due(ctx)
    assert ctx.db.scalar("SELECT status FROM messages WHERE firm_id=?", (fid,)) == "sent"
    assert ctx.db.scalar("SELECT status FROM firms WHERE id=?", (fid,)) == "contacted"


def test_sigterm_asks_everything_to_stop(live):
    ctx, _ = live
    import signal
    stop = threading.Event()
    term = M.install_sigterm(stop)
    signal.raise_signal(signal.SIGTERM)
    assert term.is_set() and stop.is_set() and M.LaneCtx(ctx, stop).paused
    signal.signal(signal.SIGTERM, signal.SIG_DFL)


# ---------------------------------------------------------------- checker race (status changed during a check)
def test_check_never_overwrites_a_status_set_meanwhile(live, monkeypatch):
    ctx, _ = live
    fid = email_firm(ctx, "Race Estates", "raceestates.co.uk", status="found")

    def meanwhile(c, firm, ev):
        c.db.execute("UPDATE firms SET status='dup' WHERE id=?", (firm["id"],))   # nightly hygiene marks it dup
        return {"channel": "email", "score": 1.0}
    monkeypatch.setattr(check, "_check", meanwhile)
    assert check.check_firm(ctx, fid) == "dup"
    assert ctx.db.scalar("SELECT status FROM firms WHERE id=?", (fid,)) == "dup"


def test_crawl_marks_a_prospect_address_as_published(live):
    """Live bug found by this review: Ray's prospect addresses were stored from his file (not 'published'), and the
    crawl finding the same address on the firm's own site didn't upgrade it, so in live (free mode) the gate
    refused every prospect and they were parked for good."""
    ctx, _ = live
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status) VALUES "
                        "('Girdlers Ltd','girdlers.co.uk','https://girdlers.co.uk','seed_prospects','found')")
    ctx.db.insert("INSERT INTO contacts(firm_id, email, is_generic, source_url, source_kind) VALUES "
                  "(?,?,?,?,?)", (fid, "sarah@girdlers.co.uk", 0, "seed:prospects#5", "seed"))
    check._store(ctx.db, fid, "sarah@girdlers.co.uk", "https://girdlers.co.uk/contact", "own_site", True)
    row = ctx.db.one("SELECT * FROM contacts WHERE email='sarah@girdlers.co.uk'")
    assert row["published_on_own_site"] == 1 and row["source_url"] == "https://girdlers.co.uk/contact"
    other = ctx.db.insert("INSERT INTO firms(name, domain, source, status) VALUES ('X','x.co.uk','t','found')")
    check._store(ctx.db, other, "sarah@girdlers.co.uk", "https://x.co.uk/", "own_site", True)  # never re-homed
    assert ctx.db.scalar("SELECT firm_id FROM contacts WHERE email='sarah@girdlers.co.uk'") == fid


def test_golive_check_script_passes_after_real_sends(live, monkeypatch):
    ctx, _ = live
    from leadbot import golive_check
    # B6 (16 Dec): one clock, as live. The sends happen on the test's clock (Wed 16 Dec 15:00-15:20 UK) but the
    # database stamped events with the REAL time (datetime('now')), so check 5 ('a send_gate OK before every send':
    # event ts <= sent_at) failed whenever the test ran after 15:20 UTC on 16 Dec - every day since. Events now carry
    # the test's clock too; a send with no gate OK before it still fails check 5.
    def log_event(type_, firm_id=None, source=None, data=None):
        ctx.db.execute("INSERT INTO events(ts, type, firm_id, source, data) VALUES (?,?,?,?,?)",
                       (ctx.now().astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"), type_, firm_id, source,
                        json.dumps(data) if data is not None else None))
    monkeypatch.setattr(ctx.db, "log_event", log_event)
    for i in range(3):
        email_firm(ctx, f"Check{i} Estates", f"check{i}estates.co.uk")
    assert send_paced(ctx, 3) == 3
    res = {name.split()[0]: verdict for name, verdict, _ in golive_check.run(ctx)}
    assert all(res[k] == "PASS" for k in ("1", "5", "6", "7", "8", "9", "10")), res
    ctx.db.execute("UPDATE messages SET body = body || ' call 020 8144 8113' WHERE id = (SELECT MIN(id) FROM messages)")
    res = {name.split()[0]: verdict for name, verdict, _ in golive_check.run(ctx)}
    assert res["6"] == "FAIL"                                       # the check really looks
    ctx.db.execute("UPDATE events SET ts = '2099-01-01 00:00:00' WHERE type='send_gate' AND firm_id = "
                   "(SELECT MIN(firm_id) FROM messages)")             # a gate OK only AFTER the send
    res = {name.split()[0]: verdict for name, verdict, _ in golive_check.run(ctx)}
    assert res["5"] == "FAIL"                                       # check 5 really looks too


def test_ray_emailed_long_ago_may_get_a_first_message(live):
    """Coordinator decision (15 Dec): Ray's own sales@ emails block only for the 30-day gap."""
    ctx, gmail = live
    fid = email_firm(ctx, "Old Contact Estates", "oldcontact.co.uk")
    gmail["sent_to"].add("oldcontact.co.uk")                  # Ray emailed them, but not in the last 30 days
    assert send_gate(ctx, fid, "email", "first")[0]


def test_gate_reads_phones_from_the_firm_row(live):
    ctx, _ = live
    db = ctx.db
    fid = email_firm(ctx, "Phone Row Estates", "phonerow.co.uk", phones='["442079460000"]')
    assert send_gate(ctx, fid, "email", "first")[0]
    db.suppress("phone", "020 7946 0000", "said no", "test")
    ok, why = send_gate(ctx, fid, "email", "first")
    assert not ok and "phone" in why
    old = email_firm(ctx, "Phone Event Estates", "phoneevent.co.uk")            # older firm: number only in the event
    db.log_event("verified", old, "checker", {"phones": ["442079460000"]})
    assert not send_gate(ctx, old, "email", "first")[0]


def test_checker_stores_phones(ctx):
    import httpx as _h
    import sys as _sys
    from pathlib import Path as _P
    from leadbot.checker import apis
    from leadbot.http import PoliteFetcher as _PF
    from tests.test_checker import ACME, CH_ACME
    saved = _sys.modules.get("leadbot.forms", "missing")
    _sys.modules["leadbot.forms"] = None                       # no Playwright here

    def handler(req):
        if req.url.host == "api.company-information.service.gov.uk":
            return _h.Response(200, json=CH_ACME if req.url.path.startswith("/company/") else {"items": []})
        p = ACME.get(req.url.path)
        return _h.Response(200, html=p) if p else _h.Response(404)
    ctx.fetcher = _PF(_P(f"/tmp/cf-phones-{id(ctx)}"), per_host_delay=0, cache_days=0,
                      client=_h.Client(transport=_h.MockTransport(handler), follow_redirects=True))
    ctx.settings.companies_house_key = "k"
    orig = apis.mx_lookup
    apis.mx_lookup = lambda d: True
    try:
        fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source) VALUES "
                            "('Acme Block Management','acmeblocks.co.uk','https://acmeblocks.co.uk/','test')")
        assert check.check_firm(ctx, fid) == "verified"
        assert json.loads(ctx.db.scalar("SELECT phones FROM firms WHERE id=?", (fid,))) == ["442071234567"]
    finally:
        apis.mx_lookup = orig
        if saved == "missing":
            _sys.modules.pop("leadbot.forms", None)
        else:
            _sys.modules["leadbot.forms"] = saved


# ================================================================ round 3 (after going live, 15 Dec)
# ---------------------------------------------------------------- email pacing: no bursts
def _sent_times(ctx):
    from leadbot.outreach_mail.common import parse_utc
    return [parse_utc(r["sent_at"]) for r in ctx.db.all(
        "SELECT sent_at FROM messages WHERE channel='email' AND status IN ('sent','sending') AND sent_at IS NOT NULL "
        "ORDER BY sent_at")]


def test_late_start_never_bursts(live):
    """Live 15 Dec: going live at 14:33 made ~35 of the day's 50 emails 'due' at once; they went 14:51 x3, 14:53 x3.
    Now one email per mailbox per run, the rest of the allowance spread over the rest of the window, >= 5 min apart."""
    ctx, _ = live
    for i in range(40):
        email_firm(ctx, f"Pace{i} Estates", f"pace{i}estates.co.uk")
    t0 = at(2026, 12, 16, 14, 33)
    ctx.now = lambda: t0
    for _ in range(5):                                             # the 2-minute job firing repeatedly at once
        send_due(ctx)
    assert len(FakeSMTP.sent) == 1
    ctx.now = lambda: t0 + timedelta(minutes=3)
    send_due(ctx)
    assert len(FakeSMTP.sent) == 1                                 # still inside the gap
    t = t0
    while t < at(2026, 12, 16, 17, 30):                            # the rest of the day, job every 2 minutes
        t += timedelta(minutes=2)
        ctx.now = (lambda x: (lambda: x))(t)
        send_due(ctx)
    times = _sent_times(ctx)
    gaps = [(b - a).total_seconds() for a, b in zip(times, times[1:])]
    assert len(times) >= 10 and min(gaps) >= 300, (len(times), min(gaps))    # never two within 5 minutes
    assert len(times) <= 36                                        # 177 minutes left / 5-minute floor


def test_full_day_still_reaches_the_cap_without_bursts(live):
    ctx, _ = live
    for i in range(60):
        email_firm(ctx, f"Day{i} Estates", f"day{i}estates.co.uk")
    t = at(2026, 12, 16, 8, 0)
    while t < at(2026, 12, 16, 17, 30):
        ctx.now = (lambda x: (lambda: x))(t)
        send_due(ctx)
        t += timedelta(minutes=2)
    times = _sent_times(ctx)
    gaps = [(b - a).total_seconds() for a, b in zip(times, times[1:])]
    assert 44 <= len(times) <= 50 and min(gaps) >= 300, (len(times), min(gaps))
    mean = sum(gaps) / len(gaps)
    assert 500 <= mean <= 800, mean                                # ~11 minutes apart on average (34,200 s / 50)
    assert len({m["To"] for m in FakeSMTP.sent}) == len(FakeSMTP.sent)


def test_prospects_and_new_emails_share_the_gap(live, monkeypatch):
    ctx, _ = live
    import leadbot.checker as chk

    def fake_check(c, fid):
        c.db.execute("UPDATE firms SET status='verified', is_corporate=1, channel='email', fact_quote='q', "
                     "fact_url='https://x' WHERE id=?", (fid,))
        c.db.execute("UPDATE contacts SET published_on_own_site=1, mx_ok=1 WHERE firm_id=?", (fid,))
        return "verified"
    monkeypatch.setattr(chk, "check_firm", fake_check)
    for i in range(5):
        email_firm(ctx, f"Share{i} Estates", f"share{i}estates.co.uk")
    ctx.db.kv_set("prospects_ok", "1")
    t0 = at(2026, 12, 16, 11, 0)
    ctx.now = lambda: t0
    n = send_prospect_batch(ctx) + send_due(ctx)["sent"]
    assert n == 1 and len(FakeSMTP.sent) == 1                      # one cold email from sales@, not one of each


# ---------------------------------------------------------------- directory firms still need a live company
def test_directory_firm_with_dissolved_company_is_never_verified(live, monkeypatch):
    from types import SimpleNamespace

    from leadbot.checker import apis
    ctx, _ = live
    ctx.settings.companies_house_key = "k"
    monkeypatch.setattr(apis, "ch_profile", lambda c, no: {"number": no, "name": "OLD BLOCKS LTD",
                                                          "status": "dissolved", "type": "ltd", "postcode": None})
    monkeypatch.setattr(apis, "ch_search", lambda c, name: [])
    firm = {"name": "Old Blocks", "company_no": "07000001", "source": "directory:tpi",
            "corporate_evidence": "TPI member listing: Old Blocks Ltd (07000001)"}
    site = SimpleNamespace(text="Old Blocks manages 40 blocks.", scan="Old Blocks manages 40 blocks.", statements={}, company_numbers=[])
    with pytest.raises(check.Reject) as e:
        check._corporate(ctx, firm, site, "oldblocks.co.uk")
    assert "not confirmed corporate" in str(e.value)
    fid = email_firm(ctx, "Old Blocks", "oldblocks.co.uk", is_corporate=0, source="directory:tpi")
    ok, why = send_gate(ctx, fid, "email", "first")
    assert not ok and "corporate" in why


# ---------------------------------------------------------------- warm leads: nothing is sent without Ray's tap
@pytest.mark.replies_on
def test_warm_leads_never_send_by_themselves(live):
    from leadbot import warm
    from leadbot.outreach_mail.common import utc_str
    ctx, _ = live
    fids = []
    for i, (cat, day, answered) in enumerate((("interested", 7, True), ("certs", 14, False))):
        fid = email_firm(ctx, f"Warm{i} Estates", f"warm{i}estates.co.uk", status="contacted")
        ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES (?,?,?,?,?,?)",
                      (fid, "form", "first", "x", "sent", utc_str(at(2026, 12, 1, 11))))
        ctx.db.insert("INSERT INTO replies(firm_id, mailbox, rfc_message_id, from_addr, subject, snippet, category, "
                      "received_at) VALUES (?,?,?,?,?,?,?,?)",
                      (fid, SALES, f"<w{i}@x>", f"jane@warm{i}estates.co.uk", "Re: Contractor enquiry",
                       "Thanks, please send your insurance", cat, utc_str(at(2026, 12, day, 10))))
        if answered:
            ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES (?,?,?,?,?,?)",
                          (fid, "email", "reply", "answer", "sent", utc_str(at(2026, 12, 8, 10))))
        fids.append(fid)
    ctx.now = lambda: at(2026, 12, 16, 11, 0)
    before = ctx.db.scalar("SELECT COUNT(*) FROM messages WHERE status IN ('sent','sending')")
    warm.run(ctx)
    warm.run(ctx)
    assert FakeSMTP.sent == []
    assert ctx.db.scalar("SELECT COUNT(*) FROM messages WHERE status IN ('sent','sending')") == before
    offered = [kw for _t, kw in ctx.notifier.sent if "warm_draft:" in json.dumps(kw)]
    assert offered                                                  # Ray was offered a draft button: that's all
    # Ray taps 'Make follow-up draft': a DRAFT (sales@ Drafts), never an SMTP send
    warm.handle_callback(ctx, f"warm_draft:{fids[0]}")
    assert FakeSMTP.sent == []
    assert ctx.db.scalar("SELECT COUNT(*) FROM messages WHERE kind='warm_followup' AND status IN ('sent','sending')") == 0
    send_due(ctx)                                                    # the cold sender never picks drafts up
    assert all(m["To"] not in ("jane@warm0estates.co.uk", "jane@warm1estates.co.uk") for m in FakeSMTP.sent)


# ---------------------------------------------------------------- slow-query log never holds values
def test_slow_query_log_never_records_values(ctx, monkeypatch):
    import leadbot.db as dbm
    monkeypatch.setattr(dbm, "SLOW_MS", 0.0)                         # count every query as slow
    db = ctx.db
    db.flush_slow_queries()
    db.all("SELECT * FROM contacts WHERE email=? OR email='jane.doe@acmeblocks.co.uk' OR first_name='Jane'",
           ("secret.person@example.co.uk",))
    db.all("SELECT * FROM firms WHERE phones LIKE '%020 7123 4567%' OR id IN (1,2,3)")
    out = db.flush_slow_queries() or {}
    blob = json.dumps(out) + " ".join(r["data"] or "" for r in db.all(
        "SELECT data FROM events WHERE type='slow_queries'"))
    assert out.get("queries"), out
    for bad in ("@", "secret.person", "jane.doe", "Jane", "020 7123", "acmeblocks"):
        assert bad not in blob, bad


# ---------------------------------------------------------------- reply drafts: one price, nothing 'attached'
def test_reply_templates_only_quote_the_callout_and_attach_nothing():
    import re

    from leadbot.outreach_mail import replies
    for key, tpl in replies.TEMPLATES.items():
        text = tpl if isinstance(tpl, str) else json.dumps(tpl)
        prices = re.findall(r"£\s?[\d,.]+", text)
        assert all(p.replace(" ", "") == "£120" for p in prices), (key, prices)
        if prices:
            assert "£120 + VAT" in text, key
        assert not re.search(r"(?i)\battach(ed|ment)\b", text), key
        assert not identity_problem(text), key
        assert "!" not in text, key


# ---------------------------------------------------------------- portal sheets: never bank/VAT/UTR/password values
def test_portal_sheets_hold_no_secret_values(ctx):
    import re

    from leadbot import portals
    keys = [None] + [p.key for p in portals.PORTALS]
    for k in keys:
        s = portals.registration_sheet(ctx, k)
        assert s and len(s) < 4096, k
        assert not identity_problem(s), k
        assert not re.search(r"\b\d{2}-\d{2}-\d{2}\b", s), k                 # sort code
        assert not re.search(r"(?i)\b(account (no|number)|sort code)\s*[:#]?\s*\d", s), k
        assert not re.search(r"(?i)\bGB\s?\d{9}\b|\bVAT( reg(istration)?)?( no| number)?\s*[:#]?\s*\d{6,}", s), k
        assert not re.search(r"(?i)\bUTR\s*[:#]?\s*\d{6,}", s), k
        assert not re.search(r"(?i)password\s*[:=]\s*\S", s), k
        assert not re.search(r"\b[A-Z]{2}\d{2}[A-Z]{4}\d{14}\b", s), k        # IBAN


# ---------------------------------------------------------------- client guard: phones catch clients, never cascade
def test_client_guard_phone_rule_does_not_cascade(live):
    from leadbot import hygiene
    ctx, _ = live
    db = ctx.db
    db.suppress("phone", "02071110000", "client's number", "test")
    client_like = email_firm(ctx, "Quiet Block Services", "quietblocks.co.uk", phones='["020 7111 0000"]',
                             company_no="09000001")
    guarded = email_firm(ctx, "Guarded Ltd", "guardedltd.co.uk", phones='["020 7222 0000"]', status="excluded",
                         reject_reason="client guard: Urang matches the exclude list", company_no="09000002")
    sister = email_firm(ctx, "Sister Lettings", "sisterlettings.co.uk", phones='["020 7222 0000"]',
                        company_no="09000003")
    switchboard = [email_firm(ctx, f"Hub{i} Estates", f"hub{i}estates.co.uk", phones='["0333 000 1111"]',
                              company_no=f"0910000{i}") for i in range(6)]
    db.execute("UPDATE firms SET phones='[\"0333 000 1111\"]', status='excluded', "
               "reject_reason='client guard: Crabtree matches the exclude list' WHERE id=?", (switchboard[0],))
    hygiene.client_guard(ctx, pages=0)
    st = {r["id"]: r["status"] for r in db.all("SELECT id, status FROM firms")}
    assert st[client_like] == "excluded"                          # a do-not-contact number always counts
    assert st[sister] == "excluded"                               # a guarded firm's own (unshared) number counts
    assert all(st[f] == "verified" for f in switchboard[1:]), st  # a number 6 firms share is a switchboard
    hygiene.client_guard(ctx, pages=0)                            # a second night: still no cascade
    assert all(db.scalar("SELECT status FROM firms WHERE id=?", (f,)) == "verified" for f in switchboard[1:])
    assert guarded and not send_gate(ctx, sister, "email", "first")[0]


def test_gap_spreads_the_rest_of_the_allowance_over_the_rest_of_the_day(live):
    from leadbot.outreach_mail.common import email_gap_seconds
    ctx, _ = live
    ctx.now = lambda: at(2026, 12, 16, 8, 0)
    g = email_gap_seconds(ctx, SALES, 50)                          # 9.5 h / 50 = 684 s, +-30%
    assert 684 * 0.7 - 1 <= g <= 684 * 1.3 + 1, g
    ctx.now = lambda: at(2026, 12, 16, 14, 33)                     # late start: 177 min / 50 = 212 s -> 5-min floor
    assert email_gap_seconds(ctx, SALES, 50) == 300
    ctx.now = lambda: at(2026, 12, 16, 16, 0)                      # 90 min left, 5 left -> ~18 min, +-30%
    fid = email_firm(ctx, "Busy Estates", "busyestates.co.uk")
    for i in range(45):
        ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, mailbox, body, status, sent_at) "
                      "VALUES (?, 'email', 'first', ?, 'x', 'sent', ?)", (fid, SALES, f"2026-12-16 0{8 + i // 10}:{(i % 10) * 5:02d}:00"))
    g = email_gap_seconds(ctx, SALES, 50)
    assert 1080 * 0.7 - 1 <= g <= 1080 * 1.3 + 1, g


# ---------------------------------------------------------------- live audit (15 Dec, step 30)
from tests.test_checker import ACME, CH_ACME, web  # noqa: E402,F401  (the offline-web fixture)

LIVE_BAD_FACTS = ["Cosyhome Consulting Ltd was originally founded by Max in 1993",
                  "CB Buildings and Claims Limited.Registered Address: 13-17 High Beech Road",
                  "Gardiner Resi Ltd is covered by the Propertymark Client Money Protection scheme",
                  "Kravens Limited has traded from 19b Craven Road since 1990",
                  "Locus Estates may only charge tenants a default fee as set out in the Tenant Fees Act"]
GODADDY_PARKED = ("<html><head><title>vxblockmanagement.co.uk</title></head><body><div>vxblockmanagement.co.uk</div>"
                  "<p>This domain is registered, but may still be available.</p><a href='#'>Get this domain</a>"
                  "<footer>Copyright 1999-2026 GoDaddy Operating Company, LLC. All rights reserved.</footer>"
                  "</body></html>")
GODADDY_LANDER = ("<html><head><title>vxblockmanagement.co.uk</title><script src='https://img1.wsimg.com/"
                  "parking-lander/static/js/main.js'></script></head><body><div id='root'>vxblockmanagement.co.uk"
                  "</div><span>GoDaddy</span></body></html>")


def _form_firm(ctx, name, domain, captcha=True, **kw):
    notes = {"has_form": True, "form_kind": "general", "captcha": captcha, "captcha_kind": ["recaptcha"] if captcha
             else [], "inspected": True, "usable": not captcha}
    return mk(ctx, name, domain, channel="form", form_url=f"https://{domain}/contact",
              form_notes=json.dumps(notes), **kw)


def test_captcha_form_leads_leave_the_form_queue(live):
    """Audit: 4 form-ready firms with a CAPTCHA noted still had channel 'form'. Now: email if sendable, else none;
    form_notes kept; a contacted firm's channel untouched; the forms lane does the same when it finds a CAPTCHA."""
    from leadbot import audit
    from leadbot.checker import recheck
    from leadbot.forms import submit
    ctx, _ = live
    db = ctx.db
    to_email = _form_firm(ctx, "Merlin Estates", "merlinestates.co.uk")
    to_none = _form_firm(ctx, "Este Management", "estemanagement.co.uk")
    db.execute("UPDATE contacts SET verify_status='invalid' WHERE firm_id=?", (to_none,))
    contacted = _form_firm(ctx, "Glide Property Management", "glidepm.co.uk", status="contacted")
    clean = _form_firm(ctx, "Auris Lettings", "aurislettings.co.uk", captcha=False)
    before = db.scalar("SELECT form_notes FROM firms WHERE id=?", (to_email,))
    out = recheck.requeue_captcha_forms(ctx)
    ch = {r["id"]: r["channel"] for r in db.all("SELECT id, channel FROM firms")}
    # coordinator (Ray 15 Dec 15:35): CAPTCHA forms go to Ray's CAPTCHA queue (channel 'assist'), not email/none
    assert (ch[to_email], ch[to_none], ch[contacted], ch[clean]) == ("assist", "assist", "form", "form")
    assert out["assist"] == 2 and out["email"] == 0 and out["none"] == 0
    assert db.scalar("SELECT form_notes FROM firms WHERE id=?", (to_email,)) == before
    assert audit.check_form_ready(db).count == 0
    assert recheck.requeue_captcha_forms(ctx)["firms"] == []                  # idempotent
    # the forms lane finds a CAPTCHA at send time
    firm = db.one("SELECT * FROM firms WHERE id=?", (clean,))
    assert submit._skip_captcha(ctx, firm, json.loads(firm["form_notes"]), ["recaptcha"], None, "before submit") \
        == "skipped_captcha"
    row = db.one("SELECT channel, form_notes FROM firms WHERE id=?", (clean,))
    assert row["channel"] == "assist" and json.loads(row["form_notes"])["captcha"] is True
    assert not send_gate(ctx, to_none, "form", "first")[0]


def test_bad_facts_are_never_sent(live):
    """Audit: 14 verified facts that are boilerplate/people/addresses. The writer refuses them (first messages
    blocked, rotation as if no fact) and the email lane sends nothing for them."""
    from leadbot.outreach_mail.writer import rotation_pick
    ctx, _ = live
    db = ctx.db
    assert all(check.rules.bad_fact(f) for f in LIVE_BAD_FACTS)
    fids = [email_firm(ctx, f"{f.split()[0]} Estates", f"badfact{i}.co.uk", fact_text=f, fact_quote=f + ".")
            for i, f in enumerate(LIVE_BAD_FACTS)]
    for fid in fids:
        for channel in ("email", "form"):
            mid = write_message(ctx, fid, "first", channel)
            m = db.one("SELECT status, blocked_reason, body FROM messages WHERE id=?", (mid,))
            assert m["status"] == "blocked" and "needs re-check" in m["blocked_reason"]
    send_paced(ctx, 1, max_runs=6)
    assert FakeSMTP.sent == []
    firm = db.one("SELECT * FROM firms WHERE id=?", (fids[0],))
    for _ in range(4):
        label, body = rotation_pick(ctx, firm, None, "a couple of weeks ago")
        assert label != "rot-2" and "Max" not in body and "founded" not in body


def test_refact_repicks_fixes_or_rejects_bad_facts(live, web):
    from leadbot import main as main_mod
    from leadbot.checker import recheck
    from leadbot.finder import second_chance as sc
    ctx, _ = live
    db = ctx.db
    web["sites"]["acmeblocks.co.uk"] = ACME
    thin_html = ("<html><head><title>Thin Lettings</title></head><body><h1>Thin Lettings</h1><p>Lettings and "
                 "management in Hackney, London E8 1AA.</p><p>Registered office: 1 Mare Street, London E8 1AA.</p>"
                 "</body></html>")
    for d in ("thinsite.co.uk", "thinsite2.co.uk", "thinsite3.co.uk"):
        web["sites"][d] = {"/": thin_html}
    web["sites"]["vxblockmanagement.co.uk"] = {"/": GODADDY_PARKED}
    bad = LIVE_BAD_FACTS[1]
    acme = email_firm(ctx, "Acme Block Management", "acmeblocks.co.uk", fact_text=bad, fact_quote=bad)
    thin = email_firm(ctx, "Thin Lettings", "thinsite.co.uk", fact_text=bad, fact_quote=bad)
    ray = email_firm(ctx, "Thin Lettings Two", "thinsite2.co.uk", fact_text=bad, fact_quote=bad, source="forms_used")
    sent_one = email_firm(ctx, "Thin Lettings Three", "thinsite3.co.uk", fact_text=bad, fact_quote=bad,
                          status="contacted")
    parked = email_firm(ctx, "VX Block Management", "vxblockmanagement.co.uk", fact_text=bad, fact_quote=bad)
    good = email_firm(ctx, "Good Estates", "goodestates.co.uk")
    dry = recheck.refact_bad_facts(ctx, limit=None, apply=False)              # read-only: nothing changes
    assert dry["checked"] == 5 and db.scalar("SELECT COUNT(*) FROM firms WHERE fact_text=?", (bad,)) == 5
    ctx.db.execute("DELETE FROM kv WHERE key LIKE 'refact:%'")
    calls = []
    import leadbot.finder.second_chance as _sc_mod
    orig = _sc_mod.second_chance
    _sc_mod.second_chance = lambda c: calls.append(1)
    try:
        main_mod.job_recheck(ctx)                                             # hourly job runs it
    finally:
        _sc_mod.second_chance = orig
    f = {r["id"]: r for r in db.all("SELECT * FROM firms")}
    assert f[acme]["status"] == "verified" and not check.rules.bad_fact(f[acme]["fact_text"])
    assert "140 blocks" in f[acme]["fact_text"] and "140 blocks" in f[acme]["fact_quote"], f[acme]["fact_text"]
    # agent 13 (fact fallback, limits contact_rules.fact_fallback): no good fact -> cleared, no-fact wording
    assert (f[thin]["status"], f[thin]["fact_text"], f[thin]["fact_fallback"]) == ("verified", None, 1)
    assert f[ray]["status"] == "verified" and f[ray]["fact_text"] is None              # Ray's past form firm
    assert f[sent_one]["status"] == "contacted" and f[sent_one]["fact_text"] == bad    # kept; writer won't use it
    assert (f[parked]["status"], f[parked]["reject_reason"]) == ("rejected", check.PARKED)
    assert f[good]["fact_text"] == "Good manages 40 blocks in Hackney"                # good facts untouched
    old = db.one("SELECT data FROM events WHERE type='refact' AND firm_id=?", (acme,))
    assert json.loads(old["data"])["old"]["fact_text"] == bad                          # nothing lost
    n = len(web["calls"])
    assert recheck.refact_bad_facts(ctx)["checked"] == 0                               # contacted one waits 7 days
    assert len(web["calls"]) == n


@pytest.mark.parametrize("html,host", [(GODADDY_PARKED, None), (GODADDY_LANDER, None),
                                       ("<html><body><p>example.co.uk</p></body></html>", "www.hugedomains.com"),
                                       ("<html><body><h1>example.co.uk is for sale!</h1><p>Buy this domain</p>"
                                        "</body></html>", None)],
                         ids=["godaddy-parked", "godaddy-lander", "hugedomains-redirect", "for-sale"])
def test_parked_or_for_sale_sites_are_rejected(live, web, html, host):
    from leadbot.checker import check_firm
    ctx, _ = live
    domain = "vxblockmanagement.co.uk"
    if host:
        web["sites"][host.removeprefix("www.")] = {"/": html}
        import httpx as _h
        real = ctx.fetcher.client._transport.handler

        def handler(req):
            if req.url.host == domain:
                return _h.Response(302, headers={"location": f"https://{host}/domain_profile.cfm"})
            if req.url.host == host:
                return _h.Response(200, html=html)
            return real(req)
        ctx.fetcher.client._transport = _h.MockTransport(handler)
    else:
        web["sites"][domain] = {"/": html}
    web["ch"]["08123456"] = CH_ACME
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, segment) VALUES "
                        "('VX Block Management', ?, ?, 'directory', 'block')",
                        (domain, f"https://{domain}/"))
    assert check_firm(ctx, fid) == "rejected"
    assert ctx.db.scalar("SELECT reject_reason FROM firms WHERE id=?", (fid,)) == check.PARKED


def test_real_small_sites_are_not_parked():
    r = check.rules.parked_reason
    assert r(" ".join(ACME.values())) is None
    assert r("Smith Lettings, lettings in Hackney. Call 020 7946 0000. Website by GoDaddy") is None
    assert r("Smith Lettings. New website coming soon. Call us on 020 7946 0000, E8 1AA") is None
    assert r("Smith Lettings Powered by GoDaddy") is None
    assert r("vxblockmanagement.co.uk GoDaddy") is not None


# ---------------------------------------------------------------- re-fact round 2 (16 Dec): listings and fluff
TODAY_POOR_FACTS = [
    "MFS Estate Agents are delighted to present this beautifully maintained three bedroom semi",   # a listing
    "Neil Douglas was built to provide a more satisfying experience for those needing help and advice",   # fluff
]
LISTINGS_AND_FLUFF = [
    "Acme Lettings is pleased to offer this spacious two bed flat with a private garden",
    "Acme Lettings has a 3 bedroom terraced house to let in Leyton for 1,950 pcm",
    "Acme Estates is marketing this detached family home, offered chain free",
    "Acme Estates has properties for sale and to let in Enfield",
    "Acme Estates invites offers in excess of 450k for this semi-detached house",
    "Acme Lettings is passionate about property",
    "Acme Lettings is dedicated to providing a professional service",
    "Acme Estates prides itself on a personal touch and a second to none service",
    "Acme Estates is proud to be different",
    "Acme Lettings strives to exceed expectations",
]
GOOD_FACTS = [
    "Zuplex proudly serves landlords across Enfield, Barnet and Haringey",       # coordinator: borderline ok
    "Acme Block Management now manages 140 blocks across Hackney, Islington and Haringey",
    "Acme looks after cleaning, communal gardens and repairs for 60 blocks",
    "Acme is a family-run lettings agency covering Walthamstow since 1998",
    "Acme is dedicated to block management across North London",
    "Acme manages over 2,000 homes for housing associations",
    "Acme manages semi-commercial buildings in Croydon",
    "Acme helps landlords to let their properties in Bath",
    "Good manages 40 blocks in Hackney",
]


@pytest.mark.parametrize("fact", LIVE_BAD_FACTS + TODAY_POOR_FACTS + LISTINGS_AND_FLUFF)
def test_listings_fluff_and_boilerplate_are_never_facts(fact):
    assert check.rules.bad_fact(fact) and check.rules.why_bad_fact(fact)
    assert not check.fact_ok(fact, fact.split()[0])


@pytest.mark.parametrize("fact", GOOD_FACTS)
def test_concrete_facts_still_pass(fact):
    assert not check.rules.bad_fact(fact), check.rules.why_bad_fact(fact)


def test_writer_blocks_a_listing_or_fluff_fact(live):
    ctx, _ = live
    for i, f in enumerate(TODAY_POOR_FACTS):
        fid = email_firm(ctx, f"{f.split()[0]} Estates", f"poor{i}.co.uk", fact_text=f, fact_quote=f + ".")
        m = ctx.db.one("SELECT status, blocked_reason FROM messages WHERE id=?", (write_message(ctx, fid, "first", "form"),))
        assert m["status"] == "blocked" and ("listing" in m["blocked_reason"] or "fluff" in m["blocked_reason"]), m


REFACT_SITE = {
    "/": "<html><head><title>Riverside Estates | Lettings and block management</title></head><body>"
         "<h1>Riverside Estates</h1>"
         "<p>Riverside Estates are delighted to present this beautifully maintained three bedroom semi in Leyton.</p>"
         "<p>We were built to provide a more satisfying experience for those needing help with property.</p>"
         "<p>We are passionate about property and dedicated to great service for every landlord.</p>"
         "<p>We manage 85 blocks and 1,200 homes across Waltham Forest, Redbridge and Newham.</p>"
         "<p>Contact us on 020 8500 0000, E17 4AA.</p></body></html>"}


def test_refact_all_repicks_a_concrete_fact_and_is_read_only_by_default(live, web, capsys):
    from leadbot.checker import recheck
    ctx, _ = live
    db = ctx.db
    web["sites"]["riversideestates.co.uk"] = REFACT_SITE
    listing = TODAY_POOR_FACTS[0].replace("MFS Estate Agents are", "Riverside Estates is")
    fid = email_firm(ctx, "Riverside Estates", "riversideestates.co.uk", fact_text=listing, fact_quote=listing)
    db.kv_set(f"refact:{fid}", datetime.now(timezone.utc).date().isoformat())     # tried today by the hourly job
    assert recheck.refact_bad_facts(ctx)["checked"] == 0                            # hourly: waits 7 days
    assert recheck.main(["--refact-all"], ctx=ctx) == 0                             # read-only
    out = capsys.readouterr().out
    assert "Riverside Estates" in out and "[a property listing]" in out and "read-only run" in out
    assert db.scalar("SELECT fact_text FROM firms WHERE id=?", (fid,)) == listing
    assert recheck.main(["--refact-all", "--apply"], ctx=ctx) == 0
    row = db.one("SELECT * FROM firms WHERE id=?", (fid,))
    assert row["status"] == "verified" and not check.rules.bad_fact(row["fact_text"]), row["fact_text"]
    assert "85 blocks" in row["fact_text"] and "Waltham Forest" in row["fact_text"], row["fact_text"]
    assert "85 blocks" in row["fact_quote"]


def test_fallback_prefers_what_they_manage_and_where():
    from leadbot.checker.site import SitePage
    blocks = ["Riverside Estates was founded in 1990 and has offices and branches throughout the region.",
              "We manage 85 blocks and 1,200 homes across Waltham Forest, Redbridge and Newham."]
    page = SitePage(url="https://r.co.uk/about", kind="about", text=" ".join(blocks), blocks=blocks)
    assert "85 blocks" in check.rules.pick_facts([page], [])[0][0]
