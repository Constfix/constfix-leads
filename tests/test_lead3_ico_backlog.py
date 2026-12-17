"""LEAD3 16 Dec (research R1 round 3, F3): the ICO register's waiting rows (live 4,581, ~740 looked at per 8-minute
run) drain faster: a run lasts finder.ico_minutes_backlog (20 minutes, tunables v18) while rows wait, the usual
finder.ico_minutes_per_run (8) otherwise. The job already runs every 2 h instead of 6 while rows wait (SOURCE1)."""
import yaml
from pathlib import Path

from leadbot.finder import ico
from tests.test_ico import _load


def test_twenty_minutes_while_rows_wait_eight_otherwise(ctx, tmp_path):
    ico.ensure_table(ctx)
    assert not ico.pending(ctx) and ico.minutes_per_run(ctx) == 8
    _load(ctx, tmp_path)
    assert ico.pending(ctx) and ico.minutes_per_run(ctx) == 20                # old: 8 whatever waited
    calls = []
    real = ico.minutes_per_run
    ico.minutes_per_run = lambda ctx: calls.append(1) or 0.0               # discover's time box comes from it
    try:
        from leadbot.finder.store import Store
        ico.discover(ctx, Store(ctx), 5)
    finally:
        ico.minutes_per_run = real
    assert calls
    ctx.db.execute("UPDATE ico_orgs SET state='done'")
    assert ico.minutes_per_run(ctx) == 8
    ctx.tunables.set(["finder", "ico_minutes_backlog"], 4, "test")             # never below the usual run
    ctx.db.execute("UPDATE ico_orgs SET state='new'")
    assert ico.minutes_per_run(ctx) == 8


def test_v19_file_sets_the_backlog_run():
    tun = yaml.safe_load((Path(__file__).resolve().parents[1] / "config" / "tunable.yaml").read_text())
    assert tun["finder"]["ico_minutes_backlog"] == 20 and tun["finder"]["ico_minutes_per_run"] == 8


def test_a_backlog_run_may_ask_companies_house_more_often(ctx, tmp_path, monkeypatch):
    """Live 16 Dec: ICO runs ended after ~4 minutes with ~290 Companies House searches - the per-run allowance
    (finder.ch_requests_per_run 300), not the time box, was the limit. While rows wait: 900 (the day's 8,000 stays)."""
    ico.ensure_table(ctx)
    seen = []
    monkeypatch.setattr(ico, "refresh", lambda ctx: None)
    monkeypatch.setattr(ico, "discover", lambda ctx, store, max_new: seen.append(store.caps["ch_requests"]) or ([], {}))
    ico.run(ctx)
    _load(ctx, tmp_path)
    ico.run(ctx)
    tun = yaml.safe_load((Path(__file__).resolve().parents[1] / "config" / "tunable.yaml").read_text())
    backlog = tun["finder"]["ico_ch_requests_backlog"]          # v19: 900; v22 (VALUE1): 400
    assert seen == [300, backlog] and backlog > 300                              # old: 300 both times
