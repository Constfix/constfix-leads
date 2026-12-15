"""IMP3 (16 Dec): AI spend guard - pace, the date the monthly cap runs out, one warning per level per month."""
from datetime import datetime, timedelta

import pytest

from deploy.updater import core
from leadbot import ai_guard as G


def _spend(ctx, when: datetime, usd: float, note="checker:segment", n=1):
    for _ in range(n):
        ctx.db.execute("INSERT INTO spend(ts, provider, units, cost_usd, note) VALUES (?, 'llm', 100, ?, ?)",
                       (when.strftime("%Y-%m-%d %H:%M:%S"), usd / n, note))


class N:
    def __init__(self):
        self.sent = []

    def send(self, text, **kw):
        self.sent.append(text)


def _cap(ctx, monkeypatch, cap):
    real = ctx.limits.get

    class L:
        def get(self, *k, default=None):
            return cap if k == ("llm", "monthly_cap_usd") else real(*k, default=default)
    monkeypatch.setattr(ctx, "limits", L(), raising=False)


def test_pace_from_last_24h_and_runout_date(ctx):
    now = datetime(2026, 12, 16, 12, 0)
    _spend(ctx, datetime(2026, 12, 14, 12, 0), 10.0)                 # older than 24 h: counts for the month only
    _spend(ctx, datetime(2026, 12, 16, 6, 0), 4.0, "checker:segment", n=4)
    _spend(ctx, datetime(2026, 12, 16, 7, 0), 1.0, "reply_classify")
    st = G.status(ctx.db, 50, now)
    assert (st["spent"], st["last24"], st["pace"]) == (15.0, 5.0, 5.0)
    assert st["runs_out"].date() == datetime(2026, 12, 23).date()      # 35 left / 5 a day = 7 days
    assert st["by_use"][0][0] == "checker:segment" and st["by_use"][0][1] == 4
    line = G.report_line(st)
    assert line == "🤖 AI $15.00 of $50 this month · ⚠️ at $5.00/day it runs out Wed 23 Dec"


def test_young_month_uses_the_average_so_far(ctx):
    now = datetime(2026, 12, 15, 22, 0)
    _spend(ctx, datetime(2026, 12, 15, 11, 0), 7.0, "checker:fact")     # 11 h of data, like the live 15 Dec
    st = G.status(ctx.db, 50, now)
    assert st["pace"] == pytest.approx(15.27, abs=0.01)
    assert st["runs_out"].date() == datetime(2026, 12, 18).date()


def test_lasts_the_month_and_no_cap(ctx):
    now = datetime(2026, 12, 16, 12, 0)
    _spend(ctx, datetime(2026, 12, 15, 0, 0), 1.0)
    _spend(ctx, datetime(2026, 12, 16, 6, 0), 1.0)
    st = G.status(ctx.db, 300, now)
    assert st["runs_out"] is None and G.report_line(st).endswith("$1.00/day, lasts the month")
    assert G.report_line(G.status(ctx.db, 0, now)) == "🤖 AI $2.00 of $0 this month"


def test_warnings_once_per_level_per_month(ctx, monkeypatch):
    _cap(ctx, monkeypatch, 50)
    ctx.notifier = N()
    t = datetime(2026, 12, 20, 12, 0)
    _spend(ctx, datetime(2026, 12, 2, 0, 0), 20.0)
    assert G.check(ctx, t) == [] and ctx.notifier.sent == []            # 40%, lasts: nothing
    _spend(ctx, datetime(2026, 12, 20, 6, 0), 16.0)                     # 72%, $16/day -> runs out 21 Dec
    sent = G.check(ctx, t)
    assert len(ctx.notifier.sent) == 1 and "AI spend at 72%" in sent[0] and "runs out Mon 21 Dec" in sent[0]
    assert "will run out early" in ctx.notifier.sent[0]                 # >= 3 days before 31 Dec: said once, together
    assert G.check(ctx, t + timedelta(hours=1)) == []                   # same levels: quiet
    _spend(ctx, datetime(2026, 12, 20, 12, 30), 10.0)                   # 92%
    assert "AI spend at 92%" in G.check(ctx, t + timedelta(hours=2))[0]
    _spend(ctx, datetime(2026, 12, 20, 13, 0), 5.0)                     # over the cap
    msg = G.check(ctx, t + timedelta(hours=3))
    assert msg and msg[0].startswith("🛑 AI cap reached") and "llm.monthly_cap_usd" in msg[0]
    assert G.check(ctx, t + timedelta(hours=4)) == []
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='ai_guard'") == 4


def test_first_run_above_90_sends_one_message_not_two(ctx, monkeypatch):
    _cap(ctx, monkeypatch, 10)
    ctx.notifier = N()
    _spend(ctx, datetime(2026, 12, 3, 0, 0), 9.5)
    sent = G.check(ctx, datetime(2026, 12, 28, 12, 0))
    assert len(ctx.notifier.sent) == 1 and "95%" in sent[0] and "70%" not in sent[0]
    assert ctx.db.kv_get("aiguard:pct70:2026-12") and ctx.db.kv_get("aiguard:pct90:2026-12")


def test_new_month_starts_fresh(ctx, monkeypatch):
    _cap(ctx, monkeypatch, 10)
    ctx.notifier = N()
    _spend(ctx, datetime(2026, 12, 3, 0, 0), 8.0)
    assert G.check(ctx, datetime(2026, 12, 20, 0, 0))
    assert G.check(ctx, datetime(2027, 1, 2, 0, 0)) == []              # January: nothing spent yet


def test_daily_report_uses_the_guard_line(ctx, monkeypatch):
    from leadbot import report
    _cap(ctx, monkeypatch, 50)
    monkeypatch.setattr(report, "ai_spend", lambda c: (0.0, 50.0))
    text = report.daily_report(ctx, None, None, so_far=True)
    assert "🤖 AI $0.00 of $50 this month" in text


def test_cli_and_diagnostics_are_read_only(ctx, capsys):
    db_file = [r[2] for r in ctx.db.all("PRAGMA database_list")][0]
    _spend(ctx, datetime.utcnow() - timedelta(hours=2), 1.0, "checker:segment")
    assert G.main(["--report", "--db", db_file]) == 0
    out = capsys.readouterr().out
    assert "🤖 AI $" in out and "deciding what kind of firm" in out
    assert core.parse_request("leadbot ai_guard --report\n")[0].args == ["ai_guard", "--report"]
    for bad in ("leadbot ai_guard --db /data/x", "leadbot ai_guard check", "leadbot ai_guard --report --send"):
        with pytest.raises(core.RequestRejected):
            core.parse_request(bad)


def test_job_scheduled_hourly():
    from leadbot import main
    src = open(main.__file__).read()
    assert 'Job("ai_guard", job_ai_guard, every=timedelta(hours=1), pausable=False)' in src
    assert "ai_guard" in main.PREIMPORT
