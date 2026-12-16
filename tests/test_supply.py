"""Agent 10, 15 Dec: supply autopilot (leadbot.supply) - measure form supply every 15 min, forecast today's forms
to midnight UK, and fix shortfalls inside Ray's rules (discovery boost, given-up bulk groups, retryable rejects,
loosened-rule rejects, rotation firms the spread pushed back); pulse line, alerts, read-only report."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from leadbot import main as M
from leadbot import supply as S
from leadbot.context import UK
from leadbot.finder import pipeline


def at(h, m=0, day=16):
    return datetime(2026, 12, day, h, m, tzinfo=UK)


def base(**kw):
    m = {"cap": 500, "done": 100, "tried": 150, "new": 200, "rotation": 50, "pace": 91.1, "actual": 40.0,
         "inflow": 20.0, "checked_per_h": 900.0, "in_check": 100, "backlog_limit": 6480, "finder_3h": {},
         "hours_left": 10.0, "send_yield": 0.6, "form_rate": 0.2, "deferred": 0, "paused": False,
         "at": at(14).isoformat(), "window_end": "24:00"}
    m.update(kw)
    return m


def add(ctx, name, status="rejected", reason=None, checked_at=None, score=None, source="ch_bulk"):
    ctx.db.execute("INSERT INTO firms(name, domain, website, source, status, reject_reason, checked_at, score) "
                   "VALUES (?,?,?,?,?,?,?,?)", (name, f"{name}.co.uk", f"https://{name}.co.uk/", source, status,
                                                reason, checked_at, score))
    return ctx.db.scalar("SELECT id FROM firms WHERE domain=?", (f"{name}.co.uk",))


# ---------------------------------------------------------------- forecast
def test_forecast_verdicts():
    f = S.forecast(base())                                       # 100 + min(911, (250 + 200) x 0.6 = 270) = 370
    assert f["expected"] == 370 and f["verdict"] == "short of firms" and f["level"] == 2
    f = S.forecast(base(new=600))                                # 100 + min(911, 1020 x 0.6) = 500
    assert f["verdict"] == "on track" and f["level"] == 0
    f = S.forecast(base(new=500))                                # 100 + 450 x 0.6... = 100 + 450 = 550 -> capped
    assert f["expected"] <= 500
    f = S.forecast(base(new=420, rotation=0, inflow=0))          # 100 + 252 = 352 -> level 2; 100+ 0.6*600=460 lvl 1
    assert f["level"] == 2
    f = S.forecast(base(new=600, rotation=0, inflow=0))          # 100 + 360 = 460: between 80% and 98%
    assert f["level"] == 1 and f["verdict"] == "short of firms"
    f = S.forecast(base(new=5000, hours_left=2.0))               # plenty of firms, 2 h x 91 = 182 -> lane too slow
    assert f["verdict"] == "lane too slow" and f["expected"] == 282
    f = S.forecast(base(in_check=7000))                          # short, and the checker queue is over ~6 h
    assert f["verdict"] == "checker behind" and f["checker_behind"]
    assert S.forecast(base(done=500))["verdict"] == "cap reached"
    assert S.forecast(base(hours_left=0.0))["verdict"] == "no forms window left today"
    assert S.forecast(base(paused=True))["verdict"] == "paused"


def test_hours_left_and_lane_pace(ctx, monkeypatch):
    from leadbot.forms import submit
    ctx.now = lambda: at(22, 30)
    assert S.hours_left(ctx) == 1.5                             # 24/7 forms: until midnight
    win = {"days": [0, 1, 2, 3, 4, 5, 6], "start": "07:00", "end": "22:00", "skip_bank_holidays": False}
    monkeypatch.setattr(submit, "forms_window", lambda c: win)
    ctx.now = lambda: at(6)
    assert S.hours_left(ctx) == 15.0                             # before the start: the whole window
    win["days"] = [0, 1, 2, 3, 4]
    ctx.now = lambda: at(10, day=19)                             # Saturday
    assert S.hours_left(ctx) == 0.0
    gap = float(ctx.limits.get("forms", "min_seconds_between"))
    workers = int(ctx.limits.get("forms", "workers"))
    assert S.lane_pace(ctx) == round(workers * 3600 / (gap * 1.2 + 25), 1)     # 25 s a form until measured


def test_forms_per_hour_is_the_supply_lane_pace(ctx):
    """SPEED1 (16 Dec): the finder's pace is the autopilot's (workers / seconds per form); the lane no longer
    spreads the cap over the window, so the cap no longer cuts the pace."""
    pace, _ = pipeline.forms_per_hour(ctx)
    assert pace == S.lane_pace(ctx) > pipeline.forms_cap(ctx) / 24


# ---------------------------------------------------------------- fixes
def test_short_of_firms_boosts_widens_requeues_rechecks_and_releases(ctx, monkeypatch):
    ctx.now = lambda: at(14)
    monkeypatch.setattr(S, "measure", lambda c: base(at=at(14).isoformat()))
    before = add(ctx, "oldseg", reason="no target segment fit (letting agent?)", checked_at="2026-12-15 10:00:00",
                 score=0.9)
    before2 = add(ctx, "oldpecr", reason="not confirmed corporate (PECR)", checked_at="2026-12-15 11:00:00")
    after = add(ctx, "newseg", reason="no target segment fit", checked_at="2026-12-15 20:00:00")
    dnc = add(ctx, "dncfirm", reason="suppressed domain dncfirm.co.uk (exclude/DNC list)",
              checked_at="2026-12-15 09:00:00")
    retry = add(ctx, "timeout", reason="site unreachable or blocks bots (ConnectTimeout)",
                checked_at=(datetime.now(timezone.utc) - timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S"))
    ctx.db.kv_set("rot_defer:901", "2026-12-18")                 # pushed to a later day by the spread: released
    ctx.db.kv_set("rot_defer:902", "2026-12-16")                 # due today anyway: left alone
    q0 = pipeline.topup_need(ctx)
    rec = S.run(ctx)
    done = rec["done"]
    assert rec["f"]["level"] == 2 and done["discovery_boost"] == 2 and done["bulk_widened"]
    assert S.boost_level(ctx) == 2 and S.widen_on(ctx)
    waiting = ctx.db.scalar("SELECT COUNT(*) FROM firms WHERE status='found'")
    assert q0 == 300 and pipeline.topup_need(ctx) == 900 - waiting  # top-up target x3 while well behind
    status = {r["id"]: r["status"] for r in ctx.db.all("SELECT id, status FROM firms WHERE id IN (?,?,?,?,?)",
                                                         (before, before2, after, dnc, retry))}
    assert status == {before: "found", before2: "found", after: "rejected", dnc: "rejected", retry: "found"}
    assert done["loosened_rechecked"] == 2 and done["retryable_requeued"] == 1
    assert done["rotation_released"] == 1
    assert ctx.db.kv_get("rot_defer:901") is None and ctx.db.kv_get("rot_defer:902") == "2026-12-16"
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='supply' ORDER BY id DESC LIMIT 1"))
    assert ev["verdict"] == "short of firms" and ev["done"]["loosened_rechecked"] == 2
    # once per firm: rejected again by the checker -> not picked again
    ctx.db.execute("UPDATE firms SET status='rejected' WHERE id IN (?,?)", (before, before2))
    assert S.recheck_loosened(ctx) == 0
    # boosts run out on their own
    ctx.now = lambda: at(15)
    waiting = ctx.db.scalar("SELECT COUNT(*) FROM firms WHERE status='found'")
    assert S.boost_level(ctx) == 0 and not S.widen_on(ctx) and pipeline.topup_need(ctx) == 300 - waiting


def test_recheck_daily_cap_and_read_only_count(ctx, monkeypatch):
    ctx.now = lambda: at(9)
    for i in range(12):
        add(ctx, f"r{i}", reason="no verifiable fact on the site", checked_at="2026-12-15 08:00:00")
    assert S.recheck_loosened(ctx, limit=50, apply=False) == 12
    assert ctx.db.scalar("SELECT COUNT(*) FROM firms WHERE status='found' AND name LIKE 'r%'") == 0
    monkeypatch.setattr(S, "RECHECK_PER_DAY", 5)
    assert S.recheck_loosened(ctx, limit=50) == 5
    assert S.recheck_loosened(ctx, limit=50) == 0                 # day's cap used
    ctx.now = lambda: at(9, day=17)
    assert S.recheck_loosened(ctx, limit=50) == 5                 # next day: the next 5


def test_on_track_does_nothing(ctx, monkeypatch):
    ctx.now = lambda: at(14)
    monkeypatch.setattr(S, "measure", lambda c: base(new=900, at=at(14).isoformat()))
    add(ctx, "oldseg", reason="no target segment fit", checked_at="2026-12-15 10:00:00")
    ctx.db.kv_set("rot_defer:901", "2026-12-18")
    rec = S.run(ctx)
    assert rec["f"]["verdict"] == "on track" and rec["done"] == {}
    assert S.boost_level(ctx) == 0 and ctx.db.kv_get("rot_defer:901") == "2026-12-18"
    assert ctx.db.scalar("SELECT status FROM firms WHERE name='oldseg'") == "rejected"
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='supply'") == 0


def test_checker_behind_releases_rotation_only(ctx, monkeypatch):
    ctx.now = lambda: at(14)
    monkeypatch.setattr(S, "measure", lambda c: base(in_check=9000, at=at(14).isoformat()))
    add(ctx, "oldseg", reason="no target segment fit", checked_at="2026-12-15 10:00:00")
    ctx.db.kv_set("rot_defer:901", "2026-12-18")
    rec = S.run(ctx)
    assert rec["f"]["verdict"] == "checker behind"
    assert rec["done"] == {"rotation_released": 1}
    assert S.boost_level(ctx) == 0 and not S.widen_on(ctx)
    assert ctx.db.scalar("SELECT status FROM firms WHERE name='oldseg'") == "rejected"


# ---------------------------------------------------------------- Telegram
def test_pulse_line_and_alerts(ctx, monkeypatch):
    ctx.now = lambda: at(14)
    state = {"m": base(new=5000, hours_left=2.0, at=at(14).isoformat())}
    monkeypatch.setattr(S, "measure", lambda c: dict(state["m"]))
    S.run(ctx)
    line = S.pulse_line(ctx)
    assert line.startswith("📦 Supply: 5000 new + 50 rotation ready") and "lane too slow" in line
    assert "forecast 282/500 by midnight" in line
    assert ctx.notifier.sent == []                               # first run at level 2: no alert yet
    ctx.now = lambda: at(14, 15)
    state["m"]["at"] = at(14, 15).isoformat()
    S.run(ctx)
    assert len(ctx.notifier.sent) == 1 and "can't catch up today" in ctx.notifier.sent[0][0]
    ctx.now = lambda: at(14, 30)
    state["m"]["at"] = at(14, 30).isoformat()
    S.run(ctx)
    assert len(ctx.notifier.sent) == 1                           # at most every 6 h
    ctx.db.kv_set("supply_alert_at", None)
    ctx.now = lambda: at(23)
    state["m"]["at"] = at(23).isoformat()
    S.run(ctx)
    assert len(ctx.notifier.sent) == 1                           # not at night
    ctx.now = lambda: at(23, 50)
    assert S.pulse_line(ctx) is None                             # last run older than 40 min: no line


def test_pulse_line_in_hourly_pulse(ctx, monkeypatch):
    from leadbot import report
    ctx.now = lambda: at(14)
    monkeypatch.setattr(S, "measure", lambda c: base(new=900, at=at(14).isoformat()))
    S.run(ctx)
    monkeypatch.setattr(report, "window_counts", lambda c, a, b: {
        "forms": 30, "emails": 2, "replies": 0, "positive": 0, "complaints": 0, "confirmed": 20, "unconfirmed": 8,
        "failed": 2})
    monkeypatch.setattr(report, "forms_today", lambda c: {"done": 130, "target": 500, "confirmed": 90})
    line = report.pulse_line(ctx, at(13), at(14))
    assert line.splitlines()[0].startswith("⏱ 13:00-14:00: 30 forms")
    assert line.splitlines()[-1].strip().startswith("📦 Supply: 900 new") and line.endswith("✅")


# ---------------------------------------------------------------- wiring
def test_supply_job_runs_before_discovery_in_find_lane():
    names = [j.name for j in M.jobs() if j.lane == "find"]
    assert names.index("supply") < names.index("discovery")
    job = next(j for j in M.jobs() if j.name == "supply")
    assert job.every == timedelta(minutes=15)
    assert "supply" in M.PREIMPORT


def test_widen_brings_given_up_bulk_groups_back_last(ctx, monkeypatch):
    from leadbot.finder import agents, ch_bulk
    from leadbot.finder.store import Store
    seen = {}
    monkeypatch.setattr(ch_bulk, "group_factors", lambda c: {"98000 SE": 0.0, "74909 E": 1.5})
    monkeypatch.setattr(agents, "discover", lambda *a, **k: [])
    monkeypatch.setattr(ch_bulk, "rescore", lambda c: 0)

    def nb(db, off, limit, factors=None):
        seen["f"] = dict(factors or {})
        return []
    monkeypatch.setattr(ch_bulk, "next_batch", nb)
    ctx.db.kv_set("ch_bulk_job_at", ctx.now().isoformat())        # no load step here
    store = Store(ctx)
    ch_bulk.discover(ctx, store, 10)
    assert seen["f"] == {"98000 SE": 0.0, "74909 E": 1.5}
    ctx.db.kv_set(S.WIDEN_KEY, json.dumps({"until": (ctx.now() + timedelta(minutes=30)).isoformat()}))
    ch_bulk.discover(ctx, store, 10)
    assert seen["f"] == {"98000 SE": S.WIDEN_FLOOR, "74909 E": 1.5}


def test_measure_and_read_only_report(ctx):
    add(ctx, "v1", status="verified")
    m = S.measure(ctx)
    for k in ("cap", "done", "tried", "new", "rotation", "pace", "inflow", "in_check", "hours_left", "send_yield"):
        assert k in m
    from leadbot.audit import RODB
    from leadbot.tools.forms_rate import RoCtx
    ro = RoCtx(RODB(ctx.settings.db_path), ctx.limits, ctx.settings)
    text = S.report(ro)                                           # any write would raise (query_only)
    assert text.startswith("Supply report") and "Forecast: " in text and "Lane: top pace" in text


def test_diagnostics_allowlist():
    import importlib.util
    import sys
    from pathlib import Path
    p = Path(__file__).resolve().parent.parent / "deploy" / "updater" / "core.py"
    spec = importlib.util.spec_from_file_location("upd_core_supply", p)
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core_supply"] = core
    spec.loader.exec_module(core)
    cmds = core.parse_request("leadbot supply --report\ndocker compose exec -T leadbot python -m leadbot.supply")
    assert [c.args for c in cmds] == [["supply", "--report"], ["supply"]]
    for bad in ("leadbot supply --apply", "leadbot supply --db /data/x.sqlite3", "leadbot supply run"):
        with pytest.raises(core.RequestRejected):
            core.parse_request(bad)


def test_sourcing_and_inventory_rejects_are_checked_once_more_after_the_lettings_name_rule(ctx):
    """BUG1 16 Dec (caf7a57): a firm whose name says Lettings / Property Management is no longer dropped by the page
    words of the 'property sourcing' / 'inventory clerk' rules - their old rejects go back to the checker once."""
    ctx.now = lambda: at(9)
    src = add(ctx, "vmlet", reason="not a firm type that hires contractors (property sourcing / investment deals)",
              checked_at="2026-12-15 21:27:03")
    inv = add(ctx, "croylet", reason="not a firm type that hires contractors (inventory clerk / referencing / "
                                     "relocation)", checked_at="2026-12-15 20:00:00")
    other = add(ctx, "auct", reason="not a firm type that hires contractors (property auction house)",
                checked_at="2026-12-15 20:00:00")
    assert S.recheck_loosened(ctx, limit=50) == 2
    status = {r["id"]: r["status"] for r in ctx.db.all("SELECT id, status FROM firms WHERE id IN (?,?,?)",
                                                         (src, inv, other))}
    assert status == {src: "found", inv: "found", other: "rejected"}
    assert ctx.db.kv_get(f"supply_recheck:{src}") == "lettings_name_16dec"
    ctx.db.execute("UPDATE firms SET status='rejected' WHERE id IN (?,?)", (src, inv))   # the checker said no again
    assert S.recheck_loosened(ctx, limit=50) == 0                                       # once per firm
