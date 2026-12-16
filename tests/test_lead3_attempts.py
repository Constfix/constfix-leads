"""LEAD3 16 Dec: the daily attempts ceiling (App Settings 'Attempts ceiling', 2000 live) counts EVERY real Send click.

Live (diag lead3-evidence-1, 16 Dec 13:12 UTC): today 150 sent + 120 failed AFTER the click (+12 failed before any
click). The ceiling counted messages by sent_at, and a failed form gets no sent_at (not a contact), so it saw 150 of
270 clicks - with 6 forms side by side a day of failures could run far past the ceiling. Now messages.clicked_at is
written with the click reservation and kept for failed clicks; the accepted target is unchanged; the Live / Forms /
Telegram 'tried' numbers use the same count."""
from datetime import datetime

import pytest

import leadbot.forms.submit as S
from leadbot.forms import submit_due_forms
from leadbot.webapp import data, live
from tests.test_forms import TUESDAY_10AM, add_firm, browser, fctx, site  # noqa: F401  fixtures
from tests.test_forms_workers import _Limits


@pytest.fixture
def lctx(fctx, monkeypatch):
    fctx.settings.dry_run = False
    monkeypatch.setattr(S, "SUBMIT_BUDGET_S", 18)
    monkeypatch.setattr(S, "QUIET_GIVE_UP_S", 3.0)
    monkeypatch.setattr(S, "RESUBMIT_WAIT_S", 3.0)
    return fctx


def _limits(ctx, **forms):
    ctx.limits = _Limits(ctx.limits, **forms)


def _row(ctx, mid):
    return ctx.db.one("SELECT * FROM messages WHERE id=?", (mid,))


def test_a_failed_click_counts_toward_the_ceiling(lctx, site, browser):  # noqa: F811
    fid = add_firm(lctx, site, "patterns.html?p=cf7_invalid", key="fail1")
    c = submit_due_forms(lctx, 5, browser=browser, sleep=lambda s: None)
    assert c["failed"] == 1, c
    m = lctx.db.one("SELECT * FROM messages WHERE firm_id=? ORDER BY id DESC LIMIT 1", (fid,))
    assert m["status"] == "failed" and m["sent_at"] is None          # still not a contact (send_gate / rotation)
    assert m["clicked_at"]                                           # but a click
    assert S.attempts_today(lctx) == 1                               # old code: 0
    assert S.accepted_today(lctx) == 0 and S.done_today(lctx) == 0   # the accepted target is unchanged


def test_failed_clicks_stop_the_lane_at_the_ceiling(lctx, site, browser):  # noqa: F811
    _limits(lctx, max_attempts_per_day=1)
    a = add_firm(lctx, site, "patterns.html?p=cf7_invalid", key="faila")
    b = add_firm(lctx, site, "patterns.html?p=wpforms_error", key="failb")
    for _ in range(2):
        out = submit_due_forms(lctx, 5, browser=browser, sleep=lambda s: None)
    clicked = lctx.db.scalar("SELECT COUNT(*) FROM messages WHERE firm_id IN (?,?) AND status='failed'", (a, b), 0)
    assert clicked == 1                                              # old code: 2 (the failed click was never counted)
    assert S.room_today(lctx) == 0 and "attempts ceiling" in out.get("note", ""), out


def test_send_never_pressed_is_not_a_click(lctx, site, browser, monkeypatch):  # noqa: F811
    monkeypatch.setattr(S, "_submit", lambda *a, **k: ("failed", "their page re-drew the whole form", False))
    fid = add_firm(lctx, site, "patterns.html?p=cf7_invalid", key="noclick")
    submit_due_forms(lctx, 5, browser=browser, sleep=lambda s: None)
    m = lctx.db.one("SELECT * FROM messages WHERE firm_id=? ORDER BY id DESC LIMIT 1", (fid,))
    assert m["status"] == "failed" and m["clicked_at"] is None and S.attempts_today(lctx) == 0


def _msg(ctx, fid, status, *, sent=None, clicked=None, proof=None, reason=None, variant=None):
    return ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at, clicked_at, proof_level, "
                         "blocked_reason, variant, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                         (fid, "form", "first", "x", status, sent, clicked, proof, reason, variant,
                          "2026-12-15 09:00:00"))


def test_reserve_counts_failed_clicks_and_keeps_the_accepted_cap(fctx, monkeypatch):  # noqa: F811
    fctx.settings.dry_run = False
    _limits(fctx, max_attempts_per_day=5)
    monkeypatch.setattr(S, "forms_cap_today", lambda c: 3)
    f = fctx.db.insert("INSERT INTO firms(name, domain, source, status) VALUES ('A Ltd','a.test','t','verified')")
    t = "2026-12-15 09:30:00"
    _msg(fctx, f, "sent", sent=t, clicked=t, proof="server")         # accepted
    _msg(fctx, f, "sent", sent=t, proof="server")                     # before the column: counted by sent_at
    for _ in range(2):
        _msg(fctx, f, "failed", clicked=t, reason="error shown: x")    # failed clicks: no sent_at
    _msg(fctx, f, "failed", reason="never pressed")                    # not a click
    _msg(fctx, f, "sent", sent=t, clicked=t, proof="server", variant="assist")   # not the bot's click
    assert S.attempts_today(fctx) == 4 and S.accepted_today(fctx) == 2
    m = _msg(fctx, f, "drafted")
    assert S._reserve_send(fctx, m)                                   # 4 clicks < 5 and 2 accepted < 3
    assert _row(fctx, m)["clicked_at"] == _row(fctx, m)["sent_at"]
    assert S.attempts_today(fctx) == 5 and S.room_today(fctx) == 0
    assert not S._reserve_send(fctx, _msg(fctx, f, "drafted"))        # ceiling: the failed clicks count


def test_dashboard_and_report_show_the_ceiling_count(fctx):  # noqa: F811
    from leadbot import report
    fctx.settings.dry_run = False
    f = fctx.db.insert("INSERT INTO firms(name, domain, source, status) VALUES ('A Ltd','a.test','t','verified')")
    t = "2026-12-15 09:30:00"
    _msg(fctx, f, "sent", sent=t, clicked=t, proof="server")
    _msg(fctx, f, "sent", sent=t, clicked=t, proof="unconfirmed", reason="sent_unconfirmed: no thank-you")
    _msg(fctx, f, "failed", clicked=t, reason="error shown: x")
    _msg(fctx, f, "failed", reason="their page re-drew the whole form")   # Send never pressed
    n = S.attempts_today(fctx)
    assert n == 3
    conn = data.connect_ro(fctx.settings.db_path)
    lim = {"forms": {"start_per_day": 1000, "window": {"days": list(range(7)), "start": "00:00", "end": "24:00"}}}
    now = datetime(2026, 12, 15, 10, 0, tzinfo=TUESDAY_10AM.tzinfo)
    assert live.counters(conn, lim, now, False)["forms_tried"] == n           # old: 4 (sent + every failed row)
    assert data.forms_tab(conn, lim, now, False)["tried"] == n                # old: 4
    assert report.forms_today(fctx)["tried"] == n
