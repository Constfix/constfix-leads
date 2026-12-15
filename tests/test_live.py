"""Agent 4, task 7: tenders digest in the weekly report, hourly pulse (+ live-check alerts), /live, /pulse."""
import re
import sys
import types
from datetime import datetime

from leadbot.report import live_text, pulse_line, weekly_report
from tests.test_controls import bot
from tests.test_core_runtime import UK, msg
from tests.test_report import firm, msg_row, seed
from leadbot.config import ROOT as _ROOT
from leadbot.limits import Limits as _Limits
FORMS_CAP = int(_Limits(_ROOT / "config" / "limits.yaml").get("forms", "start_per_day"))  # Ray 15 Dec: 500 a day

T15 = datetime(2026, 12, 16, 15, 0, 30, tzinfo=UK)


def hour_of_activity(ctx):
    a = firm(ctx, "Acme Blocks Ltd", "acmeblocks.co.uk")
    b = firm(ctx, "Beta Homes Ltd", "betahomes.co.uk")
    for i in range(3):
        msg_row(ctx, a, "form", "first", "sent", f"2026-12-16 14:1{i}:00")
    msg_row(ctx, b, "form", "rotation", "sent", "2026-12-16 14:40:00")
    ctx.db.execute("UPDATE messages SET blocked_reason='sent_unconfirmed: no message' WHERE firm_id=? AND kind='rotation'",
                   (b,))
    msg_row(ctx, b, "email", "first", "sent", "2026-12-16 14:20:00")
    msg_row(ctx, a, "form", "first", "sent", "2026-12-16 13:59:00")                   # previous hour
    for cat in ("interested", "autoack", "keep_on_file"):
        ctx.db.insert("INSERT INTO replies(firm_id, mailbox, from_addr, category, received_at) VALUES (?,?,?,?,?)",
                      (a, "sales@constfix.co.uk", "x@acmeblocks.co.uk", cat, "2026-12-16 14:30:00"))
    return a, b


def test_weekly_has_tenders_digest_guarded(ctx, monkeypatch):
    import leadbot.finder.tenders as TD
    seed(ctx)
    monkeypatch.setattr(TD, "weekly_digest", lambda c, top=5: "📑 Tenders: 3 open · 1 close by Fri 18 Dec\n" +
                        "\n".join(f"   • Tender {i}" for i in range(12)))
    r = weekly_report(ctx)
    assert "📑 Tenders: 3 open · 1 close by Fri 18 Dec" in r and "Tender 5" in r and "Tender 6" not in r
    assert len(r.splitlines()) <= 25
    monkeypatch.setattr(TD, "weekly_digest", lambda c, top=5: 1 / 0)
    assert weekly_report(ctx).startswith("📅 Week to")


def test_pulse_line_counts_the_hour(ctx):
    ctx.settings.dry_run = False
    ctx.now = lambda: T15
    hour_of_activity(ctx)
    a, b = datetime(2026, 12, 16, 14, 0, tzinfo=UK), datetime(2026, 12, 16, 15, 0, tzinfo=UK)
    assert pulse_line(ctx, a, b) == ("⏱ 14:00-15:00: 4 forms sent (✅ 3 confirmed · 🟡 1 no thank-you · ❌ 0 failed), "
                                     f"1 emails, 2 replies (1 interested), 0 problems · today 4/{FORMS_CAP} accepted · 5 tried")
    p = pulse_line(ctx, a, b, ["forms sent outside the window = 2"])
    assert p.startswith("⚠️ ⏱ 14:00-15:00") and "1 problem ·" in p and "outside the window = 2" in p
    quiet = datetime(2026, 12, 16, 10, 0, tzinfo=UK), datetime(2026, 12, 16, 11, 0, tzinfo=UK)
    assert pulse_line(ctx, *quiet) is None                                           # silent if nothing happened


def clean_livewatch(monkeypatch):
    """The sample hour sends 3 forms to one firm, which the real livewatch rightly flags; isolate the pulse logic."""
    mod = types.ModuleType("leadbot.livewatch")
    mod.watch = lambda c, minutes=60: {"blocked_sends": [], "duplicates": [], "identity": [], "ok": True}
    monkeypatch.setitem(sys.modules, "leadbot.livewatch", mod)


def test_hourly_pulse_once_per_hour_in_the_window_and_off_switch(ctx, monkeypatch):
    clean_livewatch(monkeypatch)
    ctx.settings.dry_run = False
    ctx.now = lambda: T15
    hour_of_activity(ctx)
    b_, posts = bot(ctx)
    b_.tick()                                       # first tick also sets the queue marker; pulse runs first
    b_.tick()
    pulses = [p for p in posts if p["text"].startswith("⏱ 14:00-15:00")]
    assert len(pulses) == 1
    ctx.now = lambda: datetime(2026, 12, 16, 15, 40, tzinfo=UK)
    b_.tick()
    assert len([p for p in posts if re.match(r"⏱ \d\d:\d\d-", p["text"])]) == 1     # same hour: nothing more
    b_.handle_update(msg(111, "/pulse off"))
    assert "off" in posts[-1]["text"]
    ctx.now = lambda: datetime(2026, 12, 16, 16, 1, tzinfo=UK)
    msg_row(ctx, firm(ctx, "Late Ltd", "late.co.uk"), "form", "first", "sent", "2026-12-16 15:30:00")
    b_.tick()
    assert not any(p["text"].startswith("⏱ 15:00") for p in posts)
    b_.handle_update(msg(111, "/pulse"))
    assert posts[-1]["text"].startswith("Hourly pulse is off")
    b_.handle_update(msg(111, "/pulse on"))
    ctx.now = lambda: datetime(2026, 12, 19, 12, 0, tzinfo=UK)                # Saturday: no pulse
    b_.tick()
    assert not any(p["text"].startswith("⏱ 11:00") for p in posts)


def test_livewatch_alert_is_immediate_and_not_repeated(ctx, monkeypatch):
    ctx.settings.dry_run = False
    state = {"n": 2}
    mod = types.ModuleType("leadbot.livewatch")
    mod.must_be_zero = lambda c: {"double sends today": state["n"], "info@ used": 0}
    monkeypatch.setitem(sys.modules, "leadbot.livewatch", mod)
    ctx.now = lambda: datetime(2026, 12, 16, 14, 30, tzinfo=UK)
    b_, posts = bot(ctx)
    b_.tick()
    alerts = [p for p in posts if p["text"].startswith("⚠️ Live check")]
    assert len(alerts) == 1 and "double sends today = 2" in alerts[0]["text"] and "info@" not in alerts[0]["text"]
    ctx.now = lambda: datetime(2026, 12, 16, 14, 40, tzinfo=UK)
    b_.tick()
    assert len([p for p in posts if p["text"].startswith("⚠️ Live check")]) == 1     # same problem: not repeated
    ctx.now = lambda: datetime(2026, 12, 16, 15, 0, 5, tzinfo=UK)
    b_.tick()                                                                         # hourly pulse carries the ⚠️
    assert any(p["text"].startswith("⚠️ ⏱ 14:00-15:00") for p in posts)
    state["n"] = 0
    ctx.now = lambda: datetime(2026, 12, 16, 15, 10, tzinfo=UK)
    b_.tick()
    assert ctx.db.kv_get("pulse_watch_last") == ""
    mod.must_be_zero = lambda c: [{"name": "sends outside window", "value": 1, "detail": "17:45"}]
    ctx.now = lambda: datetime(2026, 12, 16, 15, 20, tzinfo=UK)
    b_.tick()
    assert "sends outside window = 1 (17:45)" in posts[-1]["text"]


def test_live_command_lists_last_actions(ctx, monkeypatch):
    clean_livewatch(monkeypatch)
    ctx.settings.dry_run = False
    ctx.now = lambda: T15
    hour_of_activity(ctx)
    t = live_text(ctx)
    lines = t.splitlines()
    assert lines[0] == "🔴 Live: last 9"
    assert lines[1] == "14:40 🟡 form → Beta Homes Ltd (rotation) · no thank-you (probably sent)"
    assert "14:30 💬 reply ← Acme Blocks Ltd: interested" in t
    assert "14:30 💬 reply ← Acme Blocks Ltd: autoack (ignored)" in t
    assert "14:20 ✉️ email → Beta Homes Ltd" in t and "13:59 📝 form → Acme Blocks Ltd" in t
    b_, posts = bot(ctx)
    b_.handle_update(msg(111, "/live"))
    assert posts[-1]["text"].startswith("🔴 Live: last 9")
    b_.handle_update(msg(111, "/help"))
    assert "/live" in posts[-1]["text"] and "/pulse" in posts[-1]["text"]


def test_livewatch_watch_api_is_used(ctx, monkeypatch):
    """agent 1's real module: watch(ctx, minutes) -> {'blocked_sends': [...], 'duplicates': [...], 'identity': [...]}"""
    from leadbot.report import livewatch_problems
    mod = types.ModuleType("leadbot.livewatch")
    seen = {}

    def watch(c, minutes=60):
        seen["minutes"] = minutes
        return {"blocked_sends": [{"firm": "Acme Ltd", "why": ["suppressed"]}], "duplicates": [],
                "identity": [{"firm": "Beta Ltd", "problem": "8144"}, {"firm": "Gamma Ltd", "problem": "info@"}],
                "ok": False}
    mod.watch = watch
    monkeypatch.setitem(sys.modules, "leadbot.livewatch", mod)
    p = livewatch_problems(ctx)
    assert seen["minutes"] == 60
    assert p == ["sent to a firm already blocked = 1 (Acme Ltd)", "info@ / 8144 in a sent message = 2 (Beta Ltd, Gamma Ltd)"]
    mod.watch = lambda c, minutes=60: {"blocked_sends": [], "duplicates": [], "identity": [], "ok": True}
    assert livewatch_problems(ctx) == []
    mod.watch = lambda c, minutes=60: 1 / 0
    assert livewatch_problems(ctx) == ["live check error (ZeroDivisionError)"]


def test_real_livewatch_module_runs_clean_on_an_empty_db(ctx):
    from leadbot.report import livewatch_problems
    assert livewatch_problems(ctx) == []


def test_sheet_command(ctx):
    b_, posts = bot(ctx)
    b_.handle_update(msg(111, "/sheet"))
    t = posts[-1]["text"]
    assert "12550743" in t and "ConstFix" in t
    assert "8144" not in t and "info@" not in t
    b_.handle_update(msg(111, "/help"))
    assert "/sheet" in posts[-1]["text"]


def test_real_livewatch_flags_a_duplicate_in_the_pulse(ctx):
    """With the real module: two cold forms to the same firm inside 14 days -> the pulse carries a ⚠️."""
    ctx.settings.dry_run = False
    ctx.now = lambda: T15
    hour_of_activity(ctx)
    from leadbot.report import livewatch_problems
    p = livewatch_problems(ctx)
    assert p and any(x.startswith("same firm twice within 14 days") for x in p)
