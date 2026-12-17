"""DAILY1 17 Dec: Ray's morning digest - one Telegram message at 09:00 Tbilisi about YESTERDAY (the UK day) plus the
decisions waiting for him (leadbot/morning.py). Fake firms only; nothing leaves the machine."""
from datetime import datetime, timedelta, timezone

import pytest

from leadbot import appsettings, morning
from leadbot.context import UK

# Thu 17 Dec 2026: 09:00 in Tbilisi (UTC+4) is 05:00 in London (UTC+0 in winter)
BEFORE = datetime(2026, 12, 17, 4, 59, tzinfo=UK)
AT = datetime(2026, 12, 17, 5, 0, tzinfo=UK)
Y = datetime(2026, 12, 16, 12, 0, tzinfo=UK)            # yesterday, UK day


def _ts(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _firm(ctx, name):
    return ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel) VALUES (?,?,?,?,?,?)",
                         (name, f"{name.split()[0].lower()}.co.uk", "https://x.example/", "test", "contacted", "form"))


def _msg(ctx, fid, channel, kind, status, t):
    ctx.db.execute("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at, proof_level, created_at) "
                   "VALUES (?,?,?,?,?,?,?,?)", (fid, channel, kind, "hello", status, _ts(t), "server", _ts(t)))


def _reply(ctx, fid, cat, t, frm="info@oak.co.uk"):
    ctx.db.execute("INSERT INTO replies(firm_id, mailbox, from_addr, subject, category, received_at) "
                   "VALUES (?,?,?,?,?,?)", (fid, "sales@constfix.co.uk", frm, "Re: hello", cat, _ts(t)))


@pytest.fixture
def live(ctx, monkeypatch):
    monkeypatch.setattr(ctx.settings, "dry_run", False)
    ctx.now = lambda: AT
    return ctx


def test_due_at_nine_tbilisi_once_a_day(live):
    live.now = lambda: BEFORE
    assert morning.due(live) is False                                # 08:59 Tbilisi
    live.now = lambda: AT
    assert morning.due(live) is True                                 # 09:00 Tbilisi
    assert morning.run(live) is True and morning.run(live) is False  # once
    text, kw = live.notifier.sent[-1]
    assert kw["kind"] == "morning" and text.startswith("☀️ Morning digest · Wed 16 Dec")
    live.now = lambda: AT + timedelta(hours=12)
    assert morning.due(live) is False                                # same Tbilisi day
    live.now = lambda: AT + timedelta(days=1)
    assert morning.due(live) is True                                 # next morning


def test_time_and_switch_come_from_config(live, monkeypatch):
    vals = {("morning_digest", "on"): True, ("morning_digest", "time"): "10:30", ("morning_digest", "tz"): "Asia/Tbilisi"}

    class FakeLimits:                                                # the live Limits view is read-only
        def get(self, *k, default=None):
            return vals.get(k, default)
    monkeypatch.setattr(live, "limits", FakeLimits())
    assert morning.settings(live) == (True, "10:30", "Asia/Tbilisi") and morning.due(live) is False
    live.now = lambda: AT + timedelta(hours=1, minutes=30)           # 10:30 Tbilisi
    assert morning.due(live) is True
    vals[("morning_digest", "on")] = False
    assert morning.due(live) is False
    vals.update({("morning_digest", "on"): True, ("morning_digest", "time"): "9am", ("morning_digest", "tz"): "Nowhere/X"})
    assert morning.settings(live) == (True, "09:00", "Asia/Tbilisi")  # bad values -> the defaults


def test_yesterdays_numbers_no_addresses_or_numbers_and_the_decisions(live):
    db = live.db
    oak, elm, ash, fir = (_firm(live, n) for n in ("Oak Block Management Ltd", "Elm Estates Ltd",
                                                   "Ash Lettings Ltd", "Fir Property Ltd"))
    for i in range(3):
        _msg(live, oak, "form", "first", "sent", Y + timedelta(minutes=i))
    _msg(live, elm, "form", "rotation", "sent", Y)
    _msg(live, ash, "form", "first", "failed", Y)
    _msg(live, oak, "form", "first", "sent", AT - timedelta(minutes=30))       # today: not yesterday
    _msg(live, oak, "form", "first", "sent", Y - timedelta(days=1))            # the day before: not yesterday
    for i in range(2):
        _msg(live, fir, "email", "first", "sent", Y + timedelta(hours=i))
    db.log_event("form_skipped", None, "forms", {"reason": "captcha on the form"})
    db.log_event("form_skipped", None, "forms", {"reason": "no usable contact form"})
    db.execute("UPDATE events SET ts=? WHERE type='form_skipped'", (_ts(Y),))
    _reply(live, oak, "job", Y, "jane.example@oak.co.uk")
    _reply(live, oak, "price", Y + timedelta(hours=1), "jane.example@oak.co.uk")   # same firm: listed once
    _reply(live, None, "interested", Y, "someone.example@gmail.com")             # no firm, free-mail
    _reply(live, elm, "declined", Y)
    _reply(live, ash, "stop", Y)
    _reply(live, ash, "autoack", Y)
    _reply(live, fir, "bounce", Y)
    _reply(live, elm, "job", AT - timedelta(minutes=10))                         # today: not in the digest
    from leadbot.voice import calls, consent
    consent.ensure(db)
    calls.ensure(db)
    cid = db.insert("INSERT INTO call_consent(number, company, consent_source, line, state, imported_at) VALUES "
                    "(?,?,?,?,?,?)", ("+442079460000", "Oak Block Management Ltd", "test", "landline", "ok", _ts(Y)))
    for i, (out, test) in enumerate((("talked", 1), ("voicemail", 0), ("no_answer", 0))):
        db.execute("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at, outcome) VALUES "
                   "(?,?,?,?,?,?,?)", (cid, f"t{i}", "sip", test, "done", _ts(Y), out))
    n = morning.numbers(live)
    assert (n["forms_done"], n["forms_new"], n["forms_rotation"], n["forms_failed"]) == (4, 3, 1, 1)
    assert n["forms_skipped"] == 2 and n["captcha"] == 1 and n["emails"] == 2
    assert n["replies"] == {"leads": 3, "declined": 1, "stop": 1, "automatic": 1, "bounces": 1, "other": 0}
    assert n["warm"] == ["Oak Block Management Ltd (job)", "a free-mail sender (interested)"]
    assert n["calls"]["placed"] == 3 and n["calls"]["test"] == 1
    text = morning.render(live, n)
    assert "📝 Forms accepted: 4 of" in text and "1 failed · 2 skipped (CAPTCHA 1; no form 1)" in text
    assert "✉️ Emails sent: 2" in text
    assert "💬 Replies: 3 leads · 1 declined · 1 stop · 1 automatic · 1 bounced" in text
    assert "🔥 New warm leads: Oak Block Management Ltd (job), a free-mail sender (interested)" in text
    assert "📞 AI calls: 3 placed (1 test): 1 talked, 1 voicemail, 1 no answer" in text
    assert morning._EMAIL.search(text) is None and "jane" not in text.lower() and "7946" not in text   # no address / number
    assert "🧭 Waiting for your decision:" in text
    for i, (_k, line) in enumerate(morning.OPEN_DECISIONS, 1):
        assert f"{i}. {line}" in text
    assert len(text) < 3000                                          # one phone message


def test_a_quiet_day_still_says_so_plainly(live):
    text = morning.render(live)
    assert "📝 Forms accepted: 0 of" in text and "🔥 New warm leads: none" in text and "📞 AI calls: none placed" in text
    assert "✉️ Emails sent: 0" in text


def test_the_job_and_the_notification_kind_exist():
    from leadbot import main as M
    job = next(j for j in M.jobs() if j.name == "morning_digest")
    assert job.pausable is False and job.every == timedelta(minutes=10)
    label, mode, page = appsettings.NOTIFY_KINDS["morning"]
    assert mode == "ping" and "Morning digest" in label
    keys = [k for k, _ in morning.OPEN_DECISIONS]
    assert len(keys) == len(set(keys)) and {"surveyors", "register_proof", "email_pace", "quote_forms",
                                            "prs_members", "rotation_pause"} <= set(keys)
