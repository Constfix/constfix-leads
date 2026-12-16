"""R2 round 7 card C (live 16 Dec: 425 empty Companies House runs in 12 h, every 2-3 minutes): when the bulk file has
no row waiting and every search slice is in its cooldown, the two Companies House finders rest for 6 hours - sooner
when a new bulk snapshot lands or a row is waiting again. The other sources run as before."""
from datetime import datetime, timedelta

import pytest

import leadbot.finder as F
from leadbot.context import UK
from leadbot.finder import ch_bulk


def at(h, m=0):
    return datetime(2026, 12, 16, h, m, tzinfo=UK)


@pytest.fixture
def disc(ctx, monkeypatch):
    calls = []
    now = {"t": at(15)}
    ctx.now = lambda: now["t"]
    ch_bulk.ensure_table(ctx)
    ctx.db.execute("INSERT INTO ch_bulk(company_no, name, sic, area, score, state) VALUES ('00000001','A','68320',"
                   "'E',3,'done')")
    ctx.db.kv_set("ch_bulk_snapshot", "2026-12-16")
    monkeypatch.setattr(F, "_available", lambda c, s: True)
    monkeypatch.setattr(F.pipeline, "plan", lambda c, n: (40, {"why": "below target"}))
    monkeypatch.setattr(F.health, "daily", lambda c: None)
    monkeypatch.setattr(F.keywords, "pick", lambda c, source, n, **k: [])          # every slice in its cooldown
    for k in F.RUNNERS:
        monkeypatch.setitem(F.RUNNERS, k, lambda c, st, q, k=k: calls.append(k) or [])
    return ctx, calls, now


def test_companies_house_rests_after_an_empty_run(disc):
    ctx, calls, now = disc
    F.run_discovery(ctx, 150, free_only=True)
    assert {"ch_bulk", "companies_house"} <= set(calls)                      # the first run tries it
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='ch_resting'") == 1
    calls.clear()
    now["t"] = at(15, 3)
    F.run_discovery(ctx, 150, free_only=True)
    assert "ch_bulk" not in calls and "companies_house" not in calls       # old code: every 2-3 minutes
    assert "directories" in calls                                          # the rest still run
    calls.clear()
    now["t"] = at(21, 1)                                                    # 6 h later: one more look
    F.run_discovery(ctx, 150, free_only=True)
    assert "companies_house" in calls


def test_a_new_snapshot_or_a_waiting_row_wakes_it_at_once(disc):
    ctx, calls, now = disc
    F.run_discovery(ctx, 150, free_only=True)
    calls.clear()
    now["t"] = at(15, 5)
    ctx.db.kv_set("ch_bulk_snapshot", "2026-12-17")                        # the daily file landed
    F.run_discovery(ctx, 150, free_only=True)
    assert "ch_bulk" in calls
    calls.clear()
    now["t"] = at(15, 8)
    F.run_discovery(ctx, 150, free_only=True)                              # resting again (same snapshot)
    assert "ch_bulk" not in calls
    ctx.db.execute("INSERT INTO ch_bulk(company_no, name, sic, area, score, state) VALUES ('00000002','B','68320',"
                   "'E',3,'new')")
    F.run_discovery(ctx, 150, free_only=True)
    assert "ch_bulk" in calls                                              # a row is waiting


def test_no_rest_while_slices_are_ready(disc, monkeypatch):
    ctx, calls, now = disc
    monkeypatch.setattr(F.keywords, "pick", lambda c, source, n, **k: [{"id": 1}])
    F.run_discovery(ctx, 150, free_only=True)
    assert not ctx.db.kv_get(F.CH_IDLE_KEY)
