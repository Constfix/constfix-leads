"""FOLLOWUP 17 Dec (Ray approved the idea 16:42 UK, his first line + both PDFs 16:54 UK): the details email after an AI
call (leadbot/voice/followup.py). Trigger rules (a confirmed address only; never after an opt-out, 'not interested',
'don't email' or an unclear 'yes'; never a robot / simulated call; a test call only to Ray's own test address),
the email lane's rules (free-mail, never-use, suppression, PECR corporate fail-closed, the director check, MX),
idempotency (one email per call, a crash or a retry never sends twice), the wording gate (Ray's exact text, SHA
pinned), the attachments (insurance + capability, never SafeContractor / CHAS), timing, and what Ray sees (the call
row, the Mini App line, the hand-off). Fake SMTP only: nothing leaves the machine."""
import json
import smtplib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from leadbot.config import Mailbox
from leadbot.voice import calls, consent, followup, handoff, script
from leadbot.voice.session import CallSession

ROOT = Path(__file__).resolve().parents[1]
UK = ZoneInfo("Europe/London")
NOW = datetime(2027, 1, 6, 10, 0, tzinfo=UK)              # a Wednesday morning
LIST = ("Number,What they do,Company,Who to call,consent\n"
        "020 7946 0000,Block management,Oak Block Management Ltd,Jane,yes\n"
        "020 7946 0003,Lettings,Ash Lettings Ltd,Office,y\n")
ADDR = "contractors@oakblock.co.uk"
_TOK = iter(range(10 ** 6))


def _utc(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def setup(ctx, corporate=1, dry=False):
    consent.import_rows(ctx, consent.rows_from_upload("list.csv", LIST.encode()))
    calls.ensure(ctx.db)
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, is_corporate) VALUES (?,?,?,?,?,?)",
                        ("Oak Block Management Ltd", "oakblock.co.uk", "https://oakblock.co.uk/", "tpo", "verified",
                         corporate))
    ctx.settings.sales_mailbox = Mailbox("sales@constfix.co.uk", "smtp.test", 587, "imap.test", 993,
                                         "sales@constfix.co.uk", "pw", "sales")
    ctx.settings.dry_run = dry
    ctx.now = lambda: NOW
    return fid


def talk(ctx, lines=("Yes, that could be of interest.", "Send it to contractors at oak block dot co dot uk please",
                     "Yes, that's right.", "Lovely, thanks."), company="Oak Block Management Ltd", ended=NOW,
         unsure_at=None):
    """A real call through the session: the address given, read back and confirmed, then the goodbye."""
    calls.ensure(ctx.db)
    cid = ctx.db.scalar("SELECT id FROM call_consent WHERE company=?", (company,))
    call_id = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, state, started_at) VALUES "
                            "(?,?,?,?,?)", (cid, f"tok{cid}-{next(_TOK)}", "sip", "dialing",
                                            _utc(ended - timedelta(minutes=3))))
    s = CallSession(ctx, call_id, llm=lambda *a: "Great - who looks after your contractors?")
    s.opening()
    for i, line in enumerate(lines):
        if s.done:
            break
        s.hear(line, unsure=(i == unsure_at))
    s.hung_up()
    ctx.db.execute("UPDATE voice_calls SET ended_at=? WHERE id=?", (_utc(ended - timedelta(seconds=20)), call_id))
    return call_id


class Smtp:
    def __init__(self, fail=None):
        self.sent, self.fail = [], list(fail or [])

    def __call__(self, mb, em):
        if self.fail:
            raise self.fail.pop(0)
        self.sent.append((mb.address, em))


def row(ctx, cid):
    return ctx.db.one("SELECT * FROM voice_calls WHERE id=?", (cid,))


# ---------------------------------------------------------------- the confirmed address (session)
def test_only_a_clear_yes_to_the_read_back_confirms_the_address(ctx):
    setup(ctx)
    cid = talk(ctx, lines=("Yes, that could be of interest.", "Send it to contractors at oak block dot co dot uk"))
    assert row(ctx, cid)["email_given"] == ADDR and row(ctx, cid)["email_confirmed_at"] is None   # read back only
    cid2 = talk(ctx, lines=("Yes, that could be of interest.", "Send it to contractors at oak block dot co dot uk",
                            "No, that's wrong."))
    assert row(ctx, cid2)["email_confirmed_at"] is None                          # denied: never confirmed
    cid3 = talk(ctx)
    assert row(ctx, cid3)["email_confirmed_at"] and row(ctx, cid3)["outcome"] == "talked"
    # a new address after the confirmation clears it until its own read-back is confirmed
    s = CallSession(ctx, cid3, llm=lambda *a: "Okay.")
    s._email("actually use repairs at oak block dot co dot uk")
    r = row(ctx, cid3)
    assert r["email_given"] == "repairs@oakblock.co.uk" and r["email_confirmed_at"] is None


# ---------------------------------------------------------------- the happy path
def test_a_confirmed_address_gets_rays_email_with_both_pdfs_from_sales_within_a_minute(ctx):
    fid = setup(ctx)
    cid = talk(ctx)
    smtp = Smtp()
    out = followup.run(ctx, now=NOW, send=smtp)
    assert out["sent"] == 1 and len(smtp.sent) == 1
    frm, em = smtp.sent[0]
    assert frm == "sales@constfix.co.uk" and em["To"] == ADDR and "sales@constfix.co.uk" in em["From"]
    assert "info@" not in em.as_string()
    assert em["Subject"] == "Approved contractor enquiry – ConstFix Ltd"         # Ray's own approved subject
    body = em.get_body(preferencelist=("plain",)).get_content()
    assert body.startswith("Hello,\n\nThanks for speaking with Sarah just now.\n\nI'm Ray, Manager at ConstFix Ltd")
    assert "Could we be added to your approved contractor list for the properties you manage?" in body
    assert followup.DROPPED not in body and "AI" not in body.split("Kind regards")[0].replace("CHAS", "")
    assert "If you'd rather not hear from us, just reply 'no thanks' and we won't contact you again." in body
    assert "£" not in body and "Ray\nManager, ConstFix Ltd" in body
    names = [p.get_filename() for p in em.iter_attachments()]
    assert names == ["insurance_certificate_2026-27.pdf", "capability_statement.pdf"]
    assert not any("safecontractor" in n or "chas" in n for n in names)
    r = row(ctx, cid)
    assert r["details_state"] == "sent" and r["details_emailed_at"] == _utc(NOW)
    m = ctx.db.one("SELECT * FROM messages WHERE id=?", (r["details_msg_id"],))
    assert m["firm_id"] == fid and m["kind"] == "call_followup" and m["status"] == "sent"
    assert m["message_id_header"] == em["Message-ID"]                             # bounces / replies match the firm
    assert followup.words(r) == "details emailed at 10:00"
    dump = " ".join(e["data"] or "" for e in ctx.db.all("SELECT data FROM events"))
    assert "oakblock" not in dump                                                 # never the address in an event
    assert ctx.db.scalar("SELECT sent FROM health_daily WHERE mailbox='sales@constfix.co.uk'") == 1
    from leadbot.outreach_mail.common import cold_sent_today
    assert cold_sent_today(ctx) == 0                                              # not a cold email


def test_job_runs_every_30_s_in_its_own_lane(ctx):
    import leadbot.main as m
    j = {x.name: x for x in m.jobs(ctx)}["voice_followup"]
    assert j.lane == "voice" and j.every == timedelta(seconds=30) and "voice" in m.LANES
    assert m.TICK_SECONDS <= 30                                                   # ~60 s after the call at worst


# ---------------------------------------------------------------- trigger rules: never these
@pytest.mark.parametrize("lines,why", [
    (("Yes, that could be of interest.", "Send it to contractors at oak block dot co dot uk", "No, it's wrong."),
     "not confirmed"),
    (("Yes, maybe.", "Send it to contractors at oak block dot co dot uk", "Yes, that's right.",
      "Actually don't send anything, thanks."), "not to email"),
    (("Yes, that could be of interest.", "Send it to contractors at oak block dot co dot uk", "Yes, that's right.",
      "Please don't call again."), "not to be contacted"),
])
def test_no_email_after_an_unconfirmed_address_not_interested_dont_email_or_an_opt_out(ctx, lines, why):
    setup(ctx)
    cid = talk(ctx, lines=lines)
    smtp = Smtp()
    followup.run(ctx, now=NOW, send=smtp)
    r = row(ctx, cid)
    assert smtp.sent == [] and r["details_state"] == "skipped" and why in r["details_why"], r["details_why"]


def test_not_interested_anywhere_in_the_call_means_no_email(ctx):
    setup(ctx)
    cid = talk(ctx)
    tx = json.loads(row(ctx, cid)["transcript"])
    tx.insert(2, {"who": "them", "text": "To be honest we're not interested."})
    ctx.db.execute("UPDATE voice_calls SET transcript=? WHERE id=?", (json.dumps(tx), cid))
    smtp = Smtp()
    followup.run(ctx, now=NOW, send=smtp)
    assert smtp.sent == [] and "not interested" in row(ctx, cid)["details_why"]


def test_an_unclear_yes_to_the_read_back_is_not_enough(ctx):
    setup(ctx)
    cid = talk(ctx, unsure_at=2)                                   # the hearing doubted the 'Yes, that's right.'
    smtp = Smtp()
    followup.run(ctx, now=NOW, send=smtp)
    assert smtp.sent == [] and "unclear" in row(ctx, cid)["details_why"]


@pytest.mark.parametrize("col,val", [("token", "rb-abc123"), ("transport", "sim"), ("provider_ref", "robot")])
def test_never_a_robot_or_simulated_call(ctx, col, val):
    setup(ctx)
    cid = talk(ctx)
    ctx.db.execute(f"UPDATE voice_calls SET {col}=? WHERE id=?", (val, cid))
    smtp = Smtp()
    followup.run(ctx, now=NOW, send=smtp)
    assert smtp.sent == [] and "robot" in row(ctx, cid)["details_why"]


def test_test_calls_only_to_rays_own_test_address(ctx, monkeypatch):
    setup(ctx)
    oak = ctx.db.scalar("SELECT id FROM call_consent WHERE company='Oak Block Management Ltd'")
    consent.mark(ctx, oak, "test", True)                           # a firm's row marked test: never emailed
    cid = talk(ctx)
    ctx.db.execute("UPDATE voice_calls SET test=1 WHERE id=?", (cid,))
    smtp = Smtp()
    followup.run(ctx, now=NOW, send=smtp)
    assert smtp.sent == [] and "firm's row" in row(ctx, cid)["details_why"]
    ctx.db.execute("UPDATE call_consent SET line='test' WHERE id=?", (oak,))     # Ray's own test phone
    monkeypatch.delenv("VOICE_TEST_EMAIL", raising=False)
    cid2 = talk(ctx)
    ctx.db.execute("UPDATE voice_calls SET test=1 WHERE id=?", (cid2,))
    followup.run(ctx, now=NOW, send=smtp)
    assert smtp.sent == [] and "no test address" in row(ctx, cid2)["details_why"]
    monkeypatch.setenv("VOICE_TEST_EMAIL", "ray.test@example.org")
    cid3 = talk(ctx)
    ctx.db.execute("UPDATE voice_calls SET test=1 WHERE id=?", (cid3,))
    followup.run(ctx, now=NOW, send=smtp)
    assert [em["To"] for _, em in smtp.sent] == ["ray.test@example.org"]          # never the address said on the call
    assert row(ctx, cid3)["details_state"] == "sent"
    monkeypatch.setenv("VOICE_TEST_EMAIL", "info@constfix.co.uk")                 # Ray's never-use list
    cid4 = talk(ctx)
    ctx.db.execute("UPDATE voice_calls SET test=1 WHERE id=?", (cid4,))
    followup.run(ctx, now=NOW, send=smtp)
    assert len(smtp.sent) == 1 and "never-use" in row(ctx, cid4)["details_why"]


# ---------------------------------------------------------------- the email lane's rules
def test_pecr_corporate_check_fails_closed(ctx):
    setup(ctx, corporate=None)                                     # the firm isn't confirmed corporate
    cid = talk(ctx)
    smtp = Smtp()
    followup.run(ctx, now=NOW, send=smtp)
    assert smtp.sent == [] and "corporate" in row(ctx, cid)["details_why"]
    cid2 = talk(ctx, company="Ash Lettings Ltd", lines=(           # no checked firm record at all
        "Yes, that could be of interest.", "Send it to contractors at ash lettings dot co dot uk", "Yes, that's right.",
        "Thanks."))
    followup.run(ctx, now=NOW, send=smtp)
    assert smtp.sent == [] and "not matched to a checked firm" in row(ctx, cid2)["details_why"]


def test_suppressed_address_domain_and_free_mail_never(ctx):
    setup(ctx)
    ctx.db.suppress("email", ADDR, "asked to stop", "test")
    cid = talk(ctx)
    smtp = Smtp()
    followup.run(ctx, now=NOW, send=smtp)
    assert smtp.sent == [] and "do-not-contact" in row(ctx, cid)["details_why"]
    # free-mail never reaches the database from the call; even if it did, it is never emailed
    ctx.db.execute("UPDATE voice_calls SET email_given='oakblock@gmail.com', details_state=NULL WHERE id=?", (cid,))
    followup.run(ctx, now=NOW, send=smtp)
    assert smtp.sent == [] and "free personal mailbox" in row(ctx, cid)["details_why"]


def test_a_directors_named_address_is_never_emailed(ctx, monkeypatch):
    setup(ctx)
    ctx.db.execute("UPDATE firms SET company_no='12345678' WHERE name='Oak Block Management Ltd'")
    from leadbot.checker import officers
    monkeypatch.setattr(officers, "officers", lambda c, no, lookup=True: [{"name": "SMITH, Jane", "role": "director"}])
    cid = talk(ctx, lines=("Yes, that could be of interest.", "Email jane dot smith at oakblock dot co dot uk",
                           "No, just use jane dot smith at oakblock dot co dot uk", "Yep.", "Thanks."))
    assert row(ctx, cid)["email_kind"] == "person" and row(ctx, cid)["email_confirmed_at"]
    smtp = Smtp()
    followup.run(ctx, now=NOW, send=smtp)
    assert smtp.sent == [] and "named address held" in row(ctx, cid)["details_why"]


def test_no_mail_server_skips_and_a_failed_lookup_waits(ctx, monkeypatch):
    from leadbot.outreach_mail import address_rules as AR
    setup(ctx)
    cid = talk(ctx)
    monkeypatch.setattr(AR, "MX_LOOKUP", lambda d: None)
    smtp = Smtp()
    followup.run(ctx, now=NOW, send=smtp)
    assert smtp.sent == [] and row(ctx, cid)["details_state"] == "held"
    monkeypatch.setattr(AR, "MX_LOOKUP", lambda d: True)
    followup.run(ctx, now=NOW + timedelta(seconds=30), send=smtp)
    assert len(smtp.sent) == 1 and row(ctx, cid)["details_state"] == "sent"


def test_sales_must_be_the_sender_and_a_stopped_sales_waits(ctx):
    setup(ctx)
    cid = talk(ctx)
    ctx.settings.sales_mailbox = Mailbox("info@constfix.co.uk", "s", 587, "i", 993, "u", "p", "sales")
    smtp = Smtp()
    followup.run(ctx, now=NOW, send=smtp)
    assert smtp.sent == [] and "not sales@" in row(ctx, cid)["details_why"]
    setup_mb = Mailbox("sales@constfix.co.uk", "s", 587, "i", 993, "u", "p", "sales")
    ctx.settings.sales_mailbox = setup_mb
    from leadbot.outreach_mail.caps import mailbox_row
    mailbox_row(ctx, "sales@constfix.co.uk")
    ctx.db.execute("UPDATE mailboxes SET state='stopped' WHERE address='sales@constfix.co.uk'")
    followup.run(ctx, now=NOW, send=smtp)
    assert smtp.sent == [] and "stopped" in row(ctx, cid)["details_why"]


def test_one_details_email_a_firm_in_repeat_days(ctx):
    setup(ctx)
    smtp = Smtp()
    talk(ctx)
    followup.run(ctx, now=NOW, send=smtp)
    cid2 = talk(ctx)
    followup.run(ctx, now=NOW, send=smtp)
    assert len(smtp.sent) == 1 and "already emailed" in row(ctx, cid2)["details_why"]


# ---------------------------------------------------------------- idempotency
def test_run_twice_and_a_crash_mid_send_never_send_twice(ctx):
    setup(ctx)
    cid = talk(ctx)
    smtp = Smtp()
    followup.run(ctx, now=NOW, send=smtp)
    followup.run(ctx, now=NOW + timedelta(seconds=30), send=smtp)
    assert len(smtp.sent) == 1
    # a crash between the claim and the result: 'sending' is never sent again, and counts as sent after 10 min
    cid2 = talk(ctx, company="Oak Block Management Ltd")
    ctx.db.execute("UPDATE voice_calls SET details_state='sending', details_emailed_at=? WHERE id=?", (_utc(NOW), cid2))
    followup.run(ctx, now=NOW + timedelta(minutes=1), send=smtp)
    assert len(smtp.sent) == 1 and row(ctx, cid2)["details_state"] == "sending"
    followup.run(ctx, now=NOW + timedelta(minutes=11), send=smtp)
    assert len(smtp.sent) == 1 and row(ctx, cid2)["details_state"] == "sent"
    assert "result unknown" in row(ctx, cid2)["details_why"]
    # two runs racing for the same call: only the one that claims it sends
    r = row(ctx, cid)
    assert followup.send_one(ctx, r, {"to": ADDR, "firm": None, "docs": []}, NOW, smtp) == "lost"


def test_an_error_before_the_hand_over_is_retried(ctx):
    setup(ctx)
    cid = talk(ctx)
    smtp = Smtp(fail=[smtplib.SMTPConnectError(421, b"busy")])
    followup.run(ctx, now=NOW, send=smtp)
    assert smtp.sent == [] and row(ctx, cid)["details_state"] == "held"
    followup.run(ctx, now=NOW + timedelta(seconds=30), send=smtp)
    followup.run(ctx, now=NOW + timedelta(seconds=60), send=smtp)
    assert len(smtp.sent) == 1 and row(ctx, cid)["details_state"] == "sent"


def test_an_unclear_smtp_error_is_never_retried(ctx):
    setup(ctx)
    cid = talk(ctx)
    smtp = Smtp(fail=[smtplib.SMTPServerDisconnected("gone")])      # it may have gone: never sent again
    followup.run(ctx, now=NOW, send=smtp)
    followup.run(ctx, now=NOW + timedelta(seconds=30), send=smtp)
    r = row(ctx, cid)
    assert smtp.sent == [] and r["details_state"] == "failed"
    assert ctx.db.scalar("SELECT status FROM messages WHERE id=?", (r["details_msg_id"],)) == "failed"
    assert any("details email" in t for t, _ in ctx.notifier.sent)


def test_a_refused_recipient_is_suppressed_and_not_retried(ctx):
    setup(ctx)
    cid = talk(ctx)
    smtp = Smtp(fail=[smtplib.SMTPRecipientsRefused({ADDR: (550, b"5.1.1 no such user")})])
    followup.run(ctx, now=NOW, send=smtp)
    assert row(ctx, cid)["details_state"] == "failed" and ctx.db.is_suppressed("email", ADDR)


def test_dry_run_records_but_never_sends(ctx):
    setup(ctx, dry=True)
    cid = talk(ctx)
    smtp = Smtp()
    followup.run(ctx, now=NOW, send=smtp)
    assert smtp.sent == [] and row(ctx, cid)["details_state"] == "dry_run"


# ---------------------------------------------------------------- timing
def test_send_hours_and_just_now_stay_true(ctx):
    setup(ctx)
    late = datetime(2027, 1, 6, 20, 5, tzinfo=UK)
    cid = talk(ctx, ended=late)
    smtp = Smtp()
    ctx.now = lambda: late
    followup.run(ctx, now=late, send=smtp)
    assert smtp.sent == [] and row(ctx, cid)["details_state"] == "held" and "08:00" in row(ctx, cid)["details_why"]
    nxt = datetime(2027, 1, 7, 8, 0, tzinfo=UK)                     # next morning: 'just now' would be false
    followup.run(ctx, now=nxt, send=smtp)
    assert smtp.sent == [] and "too late" in row(ctx, cid)["details_why"]
    assert followup.just_now(datetime(2027, 1, 6, 9, 59, 40, tzinfo=UK), NOW)
    assert not followup.just_now(NOW - timedelta(minutes=31), NOW)


# ---------------------------------------------------------------- the wording gate
def test_rays_approved_wording_is_pinned_and_any_edit_stops_sending(ctx, monkeypatch):
    assert followup.FIRST_LINE == "Thanks for speaking with Sarah just now."     # Ray 16:54 UK, word for word
    assert followup.draft_sha() == followup.FOLLOWUP_APPROVED_SHA == \
        "7d7c086bdc8df197dcd1e9d617b2b9e98e41e8d8bb40cc8b45b4d767c6c04f03"
    assert followup.wording_approved() is True
    setup(ctx)
    monkeypatch.setattr(followup, "FIRST_LINE", "Thanks for speaking with our Sarah just now.")
    assert followup.wording_approved() is False                    # an edit = not approved
    cid = talk(ctx)
    smtp = Smtp()
    followup.run(ctx, now=NOW, send=smtp)
    assert smtp.sent == [] and "waits for Ray's approval" in row(ctx, cid)["details_why"]
    monkeypatch.setattr(followup, "FIRST_LINE", "Thanks for speaking with Sarah just now.")
    monkeypatch.setattr(followup, "FOLLOWUP_WORDING_APPROVED", False)
    cid2 = talk(ctx)
    followup.run(ctx, now=NOW, send=smtp)
    assert smtp.sent == [] and "approval" in row(ctx, cid2)["details_why"]


def test_the_email_never_calls_sarah_a_person():
    body = "Hello,\n\nThanks for speaking with Sarah just now. She is our office manager.\n"
    assert any("person" in p for p in followup.check(body))


# ---------------------------------------------------------------- attachments
def test_attachments_insurance_always_capability_by_switch_never_safecontractor(ctx, monkeypatch):
    docs, why = followup.documents(ctx)
    assert why is None and [d["key"] for d in docs] == ["insurance", "capability"]
    monkeypatch.setattr(followup, "cfg", lambda c: {**followup.DEFAULTS, "attach_capability": False})
    docs, _ = followup.documents(ctx)
    assert [d["key"] for d in docs] == ["insurance"]
    from leadbot.registrations import profile
    monkeypatch.setattr(profile, "documents", lambda: {})          # the file is missing on the server: held
    docs, why = followup.documents(ctx)
    assert docs == [] and "missing" in why
    monkeypatch.setattr(profile, "documents", lambda: {"insurance": {"path": "/x/safecontractor_certificate.pdf",
                                                                     "label": "x"}})
    assert "refused" in followup.documents(ctx)[1]


def test_live_config_and_documents_shipped():
    from leadbot.limits import Limits
    fu = Limits(ROOT / "config" / "limits.yaml").get("voice", "followup")
    assert fu["enabled"] is True and fu["attach_capability"] is True and fu["test_to"] == ""
    assert fu["send_hours"]["start"] == "08:00" and fu["send_hours"]["end"] == "20:00"
    for f in ("insurance_certificate_2026-27.pdf", "capability_statement.pdf"):
        assert (ROOT / "docs" / "company" / f).stat().st_size > 10_000
    import yaml
    docs = yaml.safe_load((ROOT / "config" / "company_profile.yaml").read_text())["documents"]
    assert docs["safecontractor"]["attach"] is False


# ---------------------------------------------------------------- what Ray sees
def test_the_call_view_and_the_hand_off_show_it(ctx):
    setup(ctx)
    cid = talk(ctx)
    followup.run(ctx, now=NOW, send=Smtp())
    from leadbot import app_api
    rec = app_api.calls_summary(ctx)["recent"]
    assert rec[0]["details"] == "details emailed at 10:00" and "oakblock" not in json.dumps(rec)
    mails = []
    handoff.hand_off(ctx, cid, llm=lambda *a: {"interested": "yes"},
                     send=lambda c, subj, body: mails.append(body) or True)
    assert "Details email from the bot: details emailed at 10:00" in mails[0]


def test_settings_and_diag_allowlist(ctx):
    from leadbot.app_api import VOICE_KEYS, voice_keys_save
    from leadbot.settings_page import FIELDS
    assert "VOICE_TEST_EMAIL" in {f[0] for f in FIELDS} and "VOICE_TEST_EMAIL" in VOICE_KEYS
    code, out = voice_keys_save(ctx, {"values": {"VOICE_TEST_EMAIL": "info@constfix.co.uk"}}, "Ray")
    assert code == 400 and "info@" in out["error"]
    from deploy.updater import core
    assert core.MODULES["voice.followup"]["flags"] == {"--report": None}
    assert "voice.followup" not in str(script.close())                    # (sanity: nothing leaks into Sarah's close)


def test_report_shows_the_gate_the_documents_and_the_states(ctx):
    setup(ctx)
    talk(ctx)
    followup.run(ctx, now=NOW, send=Smtp())
    text = followup.report(ctx.db)
    assert "approved by Ray: yes" in text and "Thanks for speaking with Sarah just now." in text
    assert "insurance_certificate_2026-27.pdf - 243 KB" in text and "capability_statement.pdf - 134 KB" in text
    assert "calls with an address: sent 1" in text and "details emailed at 10:00" in text
    assert "oakblock" not in text                                         # never the address
