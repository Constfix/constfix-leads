"""B4 16 Dec (BOARD backlog #5; research R3 round 3 section 4): the rotation watch alert. Rotation (repeat) forms vs
first contacts, counted by the supply watch's own functions (B6), per firm: W1 any complaint after a rotation form,
W2 >= 3 stops per 100 once 300 rotation forms were accepted, W3 >= 2x the first-contact stop rate with >= 5 stops.
Each alert once (W2 / W3 per 100-form bucket, W1 per complaint); an event + ONE Telegram message to Ray (lead 17 Dec,
BOARD #2), at most one a UK day per cause; NO setting changed."""
import importlib.util
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from leadbot import rotation_watch as RW
from leadbot.context import UK

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UK)              # two days after the 16 Dec 15:20 rotation change
T0 = datetime(2026, 12, 17, 9, 0)


def _ts(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _firm(ctx, name):
    return ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel) VALUES (?,?,?,?,?,?)",
                         (name, f"{name}.co.uk", f"https://www.{name}.co.uk/", "companies_house", "contacted", "form"))


def _form(ctx, fid, kind, t, proof="server", variant="rot-pro-1"):
    ctx.db.execute("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at, clicked_at, proof_level, "
                   "variant, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (fid, "form", kind, "hello", "sent", t, t, proof, variant, t))


def _reply(ctx, fid, cat, t):
    ctx.db.execute("INSERT INTO replies(firm_id, mailbox, from_addr, subject, category, received_at) "
                   "VALUES (?,?,?,?,?,?)", (fid, "sales@constfix.co.uk", f"info@f{fid}.co.uk", "Re: hello", cat, t))


def build(ctx, rot, rot_stops=0, first=0, first_stops=0, complaints=0, tag="r", start=0):
    """`rot` accepted rotation forms (the first `rot_stops` firms reply 'stop' 3 hours later, the next `complaints`
    complain), and `first` accepted first-contact forms (`first_stops` of them stop)."""
    for i in range(start, start + rot):
        t = T0 + timedelta(seconds=30 * i)
        fid = _firm(ctx, f"{tag}{i}")
        _form(ctx, fid, "rotation", _ts(t), variant=f"rot-pro-{i % 2 + 1}")
        if i - start < rot_stops:
            _reply(ctx, fid, "stop", _ts(t + timedelta(hours=3)))
        elif i - start < rot_stops + complaints:
            _reply(ctx, fid, "complaint", _ts(t + timedelta(hours=3)))
    for i in range(first):
        t = T0 + timedelta(seconds=30 * i + 7)
        fid = _firm(ctx, f"{tag}f{i}")
        _form(ctx, fid, "first", _ts(t), variant="pro-1")
        if i < first_stops:
            _reply(ctx, fid, "stop", _ts(t + timedelta(hours=3)))


@pytest.fixture
def wctx(ctx):
    ctx.now = lambda: NOW
    return ctx


# ---------------------------------------------------------------- W2: stops per 100 once 300 are accepted
def test_299_accepted_is_still_collecting_even_with_many_stops(wctx):
    build(wctx, 299, rot_stops=10)
    m = RW.measure(wctx)
    assert (m["a_r"], m["s_r"]) == (299, 10) and RW.rules(m) == []
    assert "collecting 299/300" in RW.line(m)
    assert RW.run(wctx)["fired"] == [] and not wctx.db.one("SELECT 1 FROM events WHERE type='rotation_watch'")


def test_w2_fires_at_exactly_3_per_100_and_not_below(wctx):
    build(wctx, 300, rot_stops=8)
    assert RW.measure(wctx)["stop_r"] == 2.67 and RW.rules(RW.measure(wctx)) == []
    _reply(wctx, wctx.db.scalar("SELECT id FROM firms WHERE name='r8'"), "stop", _ts(T0 + timedelta(hours=5)))
    m = RW.measure(wctx)
    assert (m["a_r"], m["s_r"], m["stop_r"]) == (300, 9, 3.0) and RW.rules(m) == [("W2:3", "W2")]


# ---------------------------------------------------------------- W3: against the first-contact rate
def test_w3_twice_the_first_contact_rate_needs_5_stops_and_300_first_contacts(wctx):
    build(wctx, 300, rot_stops=6, first=300, first_stops=3)          # 2.0 vs 1.0 per 100: x2
    m = RW.measure(wctx)
    assert (m["a_f"], m["s_f"], m["ratio"]) == (300, 3, 2.0) and RW.rules(m) == [("W3:3", "W3")]


def test_w3_not_with_4_stops_even_at_a_high_ratio(wctx):
    build(wctx, 300, rot_stops=4, first=300, first_stops=1)          # 1.33 vs 0.33: x4, but only 4 stops
    m = RW.measure(wctx)
    assert m["ratio"] == 4.0 and RW.rules(m) == []


def test_w3_not_below_twice_the_first_contact_rate(wctx):
    build(wctx, 300, rot_stops=5, first=333, first_stops=3)          # 1.67 vs 0.9 per 100: x1.85
    m = RW.measure(wctx)
    assert m["s_r"] == 5 and m["ratio"] < 2 and RW.rules(m) == []


def test_w3_not_without_300_first_contacts(wctx):
    build(wctx, 300, rot_stops=6, first=299, first_stops=0)
    m = RW.measure(wctx)
    assert m["a_f"] == 299 and m["first_window"] == "7 days" and RW.rules(m) == []


# ---------------------------------------------------------------- W1: complaints
def test_w1_any_complaint_after_a_rotation_form_once_per_complaint(wctx):
    build(wctx, 10, complaints=1)
    out = RW.run(wctx)
    assert out["a_r"] == 10 and out["c_r"] == 1 and out["fired"] == ["W1"]
    assert RW.run(wctx)["fired"] == []                                # the same complaint: once
    fid = _firm(wctx, "late")
    _form(wctx, fid, "rotation", _ts(T0 + timedelta(hours=8)))
    _reply(wctx, fid, "complaint", _ts(T0 + timedelta(hours=9)))
    assert RW.run(wctx)["fired"] == []                                # lead 17 Dec: one W1 message a UK day
    wctx.now = lambda: NOW + timedelta(days=1)
    assert RW.run(wctx)["fired"] == ["W1"]                            # a new complaint: alerted again (next day)


def test_a_stop_after_something_else_or_after_7_days_is_not_counted(wctx):
    build(wctx, 3)
    a, b, c = (wctx.db.scalar("SELECT id FROM firms WHERE name=?", (n,)) for n in ("r0", "r1", "r2"))
    wctx.db.execute("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at, created_at) VALUES "
                    "(?,?,?,?,?,?,?)", (a, "email", "first", "hi", "sent", _ts(T0 + timedelta(hours=1)),
                                        _ts(T0 + timedelta(hours=1))))
    _reply(wctx, a, "stop", _ts(T0 + timedelta(hours=2)))             # after an email, not the rotation form
    _reply(wctx, b, "stop", _ts(T0 - timedelta(hours=1)))             # before the form
    wctx.now = lambda: NOW + timedelta(days=9)
    _reply(wctx, c, "stop", _ts(T0 + timedelta(days=8)))              # more than 7 days after
    assert RW.measure(wctx)["s_r"] == 0


def test_a_complaint_on_a_first_contact_is_not_a_rotation_alert(wctx):
    build(wctx, 0, first=5)
    _reply(wctx, wctx.db.scalar("SELECT id FROM firms WHERE name='rf0'"), "complaint", _ts(T0 + timedelta(hours=1)))
    assert RW.run(wctx)["fired"] == []


# ---------------------------------------------------------------- dedupe, reset, no setting changed
def _settings_snapshot(ctx):
    kv = {r["key"]: r["value"] for r in ctx.db.all("SELECT key, value FROM kv")
          if not r["key"].startswith("rotation_watch")}
    tun = ctx.db.scalar("SELECT value FROM tunables WHERE key='all'")
    app = [tuple(r) for r in ctx.db.all("SELECT * FROM app_settings")] if ctx.db.one(
        "SELECT 1 FROM sqlite_master WHERE name='app_settings'") else []
    sup = [tuple(r) for r in ctx.db.all("SELECT * FROM suppression ORDER BY id")]
    return kv, tun, app, sup, ctx.limits.get("forms", "rotation_days"), (ROOT / "config" / "limits.yaml").read_bytes()


def test_alerts_once_per_100_bucket_a_telegram_message_and_no_setting_changed(wctx):
    build(wctx, 300, rot_stops=10)                                    # 3.33 per 100
    before = _settings_snapshot(wctx)
    sent_before = len(wctx.notifier.sent)
    out = RW.run(wctx)
    assert out["fired"] == ["W2"]
    ev = json.loads(wctx.db.scalar("SELECT data FROM events WHERE type='rotation_watch'"))
    assert ev["rules"] == ["W2"] and ev["a_r"] == 300 and ev["s_r"] == 10 and set(ev["by_variant"]) == \
        {"rot-pro-1", "rot-pro-2"}
    assert len(wctx.notifier.sent) == sent_before + 1                 # lead 17 Dec: ONE Telegram message to Ray
    text, kw = wctx.notifier.sent[-1]
    assert kw["kind"] == "rotation" and "Rotation watch ALERT: W2" in text and "Nothing was changed" in text
    assert RW.run(wctx)["fired"] == []                                # same bucket: once
    build(wctx, 50, rot_stops=2, tag="s", start=300)                  # 350: still bucket 3
    assert RW.run(wctx)["fired"] == []
    build(wctx, 50, rot_stops=2, tag="t", start=350)                  # 400: bucket 4, still >= 3 per 100
    assert RW.run(wctx)["fired"] == []                                # ... but W2 was reported today already
    wctx.now = lambda: NOW + timedelta(days=1)                        # the next day's run reports it
    assert RW.run(wctx)["fired"] == ["W2"]
    assert _settings_snapshot(wctx) == before                         # NO setting changed
    assert wctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='rotation_watch'") == 2


class _Lim:
    def __init__(self, base, days):
        self.base, self.days = base, days

    def get(self, *keys, default=None):
        if keys == ("forms", "rotation_days"):
            return self.days
        return self.base.get(*keys, default=default)

    def __getattr__(self, name):
        return getattr(self.base, name)


def test_a_rotation_days_change_restarts_the_window(wctx):
    build(wctx, 300, rot_stops=10)
    wctx.limits = _Lim(wctx.limits, 7)
    assert RW.run(wctx)["since"] == RW.SINCE_DEFAULT
    wctx.limits = _Lim(wctx.limits.base, 14)                         # Ray goes back to 14 days
    out = RW.run(wctx)
    assert out["since"] == "2026-12-18 12:00:00" and out["a_r"] == 0 and out["fired"] == []
    ev = json.loads(wctx.db.scalar("SELECT data FROM events WHERE type='rotation_watch_reset'"))
    assert ev["rotation_days"] == ["7", "14"]


def test_report_is_read_only_and_allowlisted_and_the_job_is_wired(wctx):
    build(wctx, 300, rot_stops=10)
    text = RW.report(wctx)
    assert "would alert now: W2" in text and not wctx.db.one("SELECT 1 FROM kv WHERE key LIKE 'rotation_watch%'")
    import leadbot.main as m
    j = next(j for j in m.jobs() if j.name == "rotation_watch")
    assert j.at == "03:35" and j.every is None and j.pausable is False      # read-only: runs while paused too
    spec = importlib.util.spec_from_file_location("upd_core_b4rw", ROOT / "deploy/updater/core.py")
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core_b4rw"] = core
    spec.loader.exec_module(core)
    assert core.parse_request("leadbot rotation_watch --report\n")


# ---------------------------------------------------------------- lead 17 Dec (BOARD #2): Telegram, one a day per cause
def test_no_rule_no_message(wctx):
    build(wctx, 300, rot_stops=2)                                     # 0.67 per 100, no complaint
    n = len(wctx.notifier.sent)
    assert RW.run(wctx)["fired"] == [] and len(wctx.notifier.sent) == n
    assert json.loads(wctx.db.kv_get("rotation_watch_checked"))["a_r"] == 300     # the daily check still ran
    assert "last daily check" in RW.report(wctx)


def test_two_complaints_one_message_a_third_the_same_day_waits_for_tomorrow(wctx):
    build(wctx, 10, complaints=2)
    n = len(wctx.notifier.sent)
    assert RW.run(wctx)["fired"] == ["W1"] and len(wctx.notifier.sent) == n + 1
    text, kw = wctx.notifier.sent[-1]
    assert text.count("Someone complained after a repeat (rotation) form.") == 1 and "complaints 2" in text
    assert kw["kind"] == "rotation" and kw["short"].startswith("Rotation watch: Someone complained")
    fid = _firm(wctx, "late")
    _form(wctx, fid, "rotation", _ts(T0 + timedelta(hours=8)))
    _reply(wctx, fid, "complaint", _ts(T0 + timedelta(hours=9)))
    assert RW.run(wctx)["fired"] == [] and len(wctx.notifier.sent) == n + 1    # W1 already reported today
    wctx.now = lambda: NOW + timedelta(days=1)
    assert RW.run(wctx)["fired"] == ["W1"] and len(wctx.notifier.sent) == n + 2   # not lost: the next day
    assert RW.run(wctx)["fired"] == []


def test_different_causes_the_same_day_each_get_reported_in_one_message(wctx):
    build(wctx, 300, rot_stops=10, complaints=1)
    n = len(wctx.notifier.sent)
    out = RW.run(wctx)
    assert out["fired"] == ["W1", "W2"] and len(wctx.notifier.sent) == n + 1
    text, kw = wctx.notifier.sent[-1]
    assert "Someone complained" in text and "3 or more in every 100 repeat forms" in text and "(+1 more)" in kw["short"]


def test_the_message_carries_the_supply_watch_lines_and_falls_back_to_the_app(wctx, monkeypatch):
    build(wctx, 10, complaints=1)
    out = RW.run(wctx)
    text = wctx.notifier.sent[-1][0]
    assert out["fired"] == ["W1"] and "Supply watch, last 7 days:" in text and "7 days: new form-ready" in text

    def boom(*a, **k):
        raise RuntimeError("telegram down")
    monkeypatch.setattr(wctx.notifier, "alert", boom)
    wctx.now = lambda: NOW + timedelta(days=1)
    fid = _firm(wctx, "late")
    _form(wctx, fid, "rotation", _ts(T0 + timedelta(days=1)))
    _reply(wctx, fid, "complaint", _ts(T0 + timedelta(days=1, hours=1)))
    assert RW.run(wctx)["fired"] == ["W1"]
    box = wctx.db.one("SELECT * FROM app_inbox ORDER BY id DESC LIMIT 1")
    assert box["kind"] == "rotation" and box["mode"] == "app" and "Rotation watch ALERT: W1" in box["body"]


def test_the_rotation_notice_kind_pings_by_default_and_ray_can_change_it(wctx):
    from leadbot import appsettings
    label, mode, page = appsettings.NOTIFY_KINDS["rotation"]
    assert mode == "ping" and page == "reports:supply" and "Rotation watch" in label
    assert appsettings.notify_mode(wctx.db, "rotation") == "ping"
