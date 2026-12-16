"""python -m leadbot.livewatch: read-only hourly watch on go-live day. Must-be-0 checks really catch problems."""
from datetime import timedelta, timezone

import pytest

from leadbot import livewatch
from leadbot.outreach_mail import send_due
from tests.test_golive_safety import WED_LATE, FakeSMTP, email_firm, live  # noqa: F401

NOW_UTC = WED_LATE.astimezone(timezone.utc)


def ts(minutes_ago=0, days_ago=0):
    return (NOW_UTC - timedelta(minutes=minutes_ago, days=days_ago)).strftime("%Y-%m-%d %H:%M:%S")


def put(ctx, fid, sent_at, channel="form", kind="first", body="Hello", status="sent", contact=None):
    return ctx.db.insert("INSERT INTO messages(firm_id, contact_id, channel, kind, body, status, sent_at, variant) "
                         "VALUES (?,?,?,?,?,?,?,?)", (fid, contact, channel, kind, body, status, sent_at, "A"))


def test_clean_hour_passes_and_lists_sends(live):
    ctx, _ = live
    for i in range(3):
        email_firm(ctx, f"Watch{i} Estates", f"watch{i}.co.uk")
    from tests.test_golive_safety import send_paced
    assert send_paced(ctx, 3, step_min=7) == 3                     # paced: one per run, a gap between sends
    r = livewatch.watch(ctx, 60)
    assert r["ok"] and len(r["sends"]) == 3 and r["rates"]["emails"] == 3
    assert {s["domain"] for s in r["sends"]} == {"watch0.co.uk", "watch1.co.uk", "watch2.co.uk"}
    text = livewatch.render(r)
    assert "ALL MUST-BE-0 CHECKS PASS" in text and "watch1.co.uk" in text


def test_send_to_an_already_blocked_firm_fails(live):
    ctx, _ = live
    db = ctx.db
    a = email_firm(ctx, "Blocked Domain Estates", "blockeddomain.co.uk")
    db.suppress("domain", "blockeddomain.co.uk", "client", "test")               # before the send
    db.execute("UPDATE suppression SET created_at=? WHERE value='blockeddomain.co.uk'", (ts(20),))  # fixed clock
    put(ctx, a, ts(10))
    b = email_firm(ctx, "Stopped Later Estates", "stoppedlater.co.uk")
    put(ctx, b, ts(30))
    db.suppress("domain", "stoppedlater.co.uk", "asked us to stop", "reply")      # after the send: fine
    db.execute("UPDATE suppression SET created_at=? WHERE value='stoppedlater.co.uk'", (ts(5),))
    c = email_firm(ctx, "Approved Before Estates", "approvedbefore.co.uk", status="approved")
    db.log_event("approved", c, "reply", {})
    db.execute("UPDATE events SET ts=? WHERE type='approved' AND firm_id=?", (ts(50), c))
    put(ctx, c, ts(20))
    d = email_firm(ctx, "Approved After Estates", "approvedafter.co.uk", status="approved")   # approved us after
    put(ctx, d, ts(40))
    db.log_event("approved", d, "reply", {})
    db.execute("UPDATE events SET ts=? WHERE type='approved' AND firm_id=?", (ts(2), d))
    r = livewatch.watch(ctx, 60)
    flagged = {x["firm"] for x in r["blocked_sends"]}
    assert flagged == {"Blocked Domain Estates", "Approved Before Estates"} and not r["ok"]


def test_duplicate_within_14_days_fails(live):
    ctx, _ = live
    a = email_firm(ctx, "Twice Estates", "twice.co.uk")
    put(ctx, a, ts(days_ago=5), channel="email")
    put(ctx, a, ts(10))
    b = email_firm(ctx, "Rotation Estates", "rotationok.co.uk")
    put(ctx, b, ts(days_ago=14, minutes_ago=20))
    put(ctx, b, ts(15), kind="rotation")                                          # 14 days apart: fine
    r = livewatch.watch(ctx, 60)
    assert [x["firm"] for x in r["duplicates"]] == ["Twice Estates"] and not r["ok"]


def test_forbidden_identity_in_a_sent_message_fails_and_exits_1(live, monkeypatch):
    ctx, _ = live
    a = email_firm(ctx, "Number Estates", "number.co.uk")
    put(ctx, a, ts(5), body="Call us on +44 (0)20 8144 8113")
    ctx.db.log_event("send_gate", a, "checker", {"ok": False, "reason": "suppressed domain x.co.uk"})
    ctx.db.log_event("send_gate", a, "checker", {"ok": False, "reason": "suppressed domain y.co.uk"})
    ctx.db.execute("UPDATE events SET ts=? WHERE type='send_gate'", (ts(3),))
    r = livewatch.watch(ctx, 60)
    assert len(r["identity"]) == 1 and not r["ok"]
    assert r["refusals"][0] == ("suppressed domain <domain>", 2)
    monkeypatch.setattr(livewatch, "build_context", lambda: ctx)
    assert livewatch.main(["--minutes", "60"]) == 1


def test_main_exits_0_when_clean(live, monkeypatch, capsys):
    ctx, _ = live
    monkeypatch.setattr(livewatch, "build_context", lambda: ctx)
    assert livewatch.main([]) == 0
    assert "ALL MUST-BE-0 CHECKS PASS" in capsys.readouterr().out


def test_livewatch_changes_nothing(live):
    ctx, _ = live
    email_firm(ctx, "Quiet Estates", "quiet.co.uk")
    before = {t: ctx.db.scalar(f"SELECT COUNT(*) FROM {t}") for t in ("messages", "events", "firms", "kv", "suppression")}
    livewatch.watch(ctx, 600)
    after = {t: ctx.db.scalar(f"SELECT COUNT(*) FROM {t}") for t in before}
    assert before == after
