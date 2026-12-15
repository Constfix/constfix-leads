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
        k: v for k, v in ctx.limits.get("identity").items() if k != "never_use"})]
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
    assert forms_cap_today(ctx) == 250
    ctx.tunables.set(["forms", "per_day"], 1000, "test")
    assert forms_cap_today(ctx) == 300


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


# ---------------------------------------------------------------- 9. nothing outside Mon-Fri 08:00-17:30
@pytest.mark.parametrize("when", [SAT, at(2026, 12, 20, 12), at(2026, 12, 16, 7, 59), at(2026, 12, 16, 17, 31),
                                  at(2026, 12, 16, 22, 0)])
def test_nothing_outside_the_window(live, when):
    ctx, _ = live
    from leadbot.forms.submit import _not_now
    email_firm(ctx, "Window Estates", "windowestates.co.uk")
    ctx.now = lambda: when
    ctx.db.kv_set("prospects_ok", "1")
    assert send_due(ctx)["sent"] == 0
    assert _not_now(ctx) is not None
    assert send_prospect_batch(ctx) == 0
    assert FakeSMTP.sent == []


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


def test_golive_check_script_passes_after_real_sends(live):
    ctx, _ = live
    from leadbot import golive_check
    for i in range(3):
        email_firm(ctx, f"Check{i} Estates", f"check{i}estates.co.uk")
    send_due(ctx)
    assert len(FakeSMTP.sent) == 3
    res = {name.split()[0]: verdict for name, verdict, _ in golive_check.run(ctx)}
    assert all(res[k] == "PASS" for k in ("1", "5", "6", "7", "8", "9", "10")), res
    ctx.db.execute("UPDATE messages SET body = body || ' call 020 8144 8113' WHERE id = (SELECT MIN(id) FROM messages)")
    res = {name.split()[0]: verdict for name, verdict, _ in golive_check.run(ctx)}
    assert res["6"] == "FAIL"                                       # the check really looks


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
