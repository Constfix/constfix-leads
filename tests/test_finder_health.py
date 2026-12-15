"""Source health back-off/recovery, pipeline target controller, second chances, bulk speed numbers."""
import json
from datetime import timedelta

import httpx
import pytest

from leadbot import brain
from leadbot.finder import guess, health, pipeline, run_discovery
from leadbot.finder.second_chance import second_chance
from tests.test_finder_supply import Web, mock, page


@pytest.fixture(autouse=True)
def _no_overpass_pause(monkeypatch):
    from leadbot.finder import osm
    monkeypatch.setattr(osm, "PAUSE_S", 0)


def firms(ctx, source, n, days_ago, form=0, status="rejected"):
    for i in range(n):
        ok = i < form
        ctx.db.execute(
            "INSERT INTO firms(name, domain, website, source, status, channel, form_notes, created_at, checked_at) "
            "VALUES (?,?,?,?,?,?,?, datetime('now', ?), datetime('now', ?))",
            (f"{source} firm {days_ago} {i}", f"{source.replace(':', '-')}-{days_ago}-{i}.co.uk",
             f"https://{source.replace(':', '-')}-{days_ago}-{i}.co.uk/", source,
             "verified" if ok else status, "form" if ok else None, '{"captcha": false}' if ok else None,
             f"-{days_ago} days", f"-{days_ago} days"))


def test_health_backs_off_a_source_with_no_form_firms_and_recovers(ctx):
    ctx.tunables.set(["sources"], {"ch_bulk": 1.5, "osm": 0.6, "brave": 1.0, "directories": 0}, "test")
    firms(ctx, "osm", 8, 1)
    firms(ctx, "osm", 8, 2)                         # 16 found, all checked, 0 form firms
    firms(ctx, "ch_bulk", 10, 1, form=3)            # fine
    firms(ctx, "directory:tpi", 12, 1)              # weight 0: never touched
    health.record_run(ctx, "brave", 1.0, True, 0)
    stats = health.daily(ctx)
    assert stats["osm"]["found"] == 8 and stats["ch_bulk"]["forms"] == 3
    w = ctx.tunables.get("sources")
    assert w["osm"] == 0.3 and w["ch_bulk"] == 1.5 and w["directories"] == 0
    rec = json.loads(ctx.db.kv_get("source_backoff:osm"))
    assert rec["from"] == 0.6 and "0 no-CAPTCHA form firms" in rec["why"]
    assert ctx.db.one("SELECT 1 FROM events WHERE type='source_backoff' AND source='osm'")
    assert json.loads(ctx.db.kv_get(f"source_health:{(ctx.now().date() - timedelta(days=1)).isoformat()}"))
    assert health.daily(ctx) is None                # once a day
    assert health.backoff(ctx) == []                # not halved again within 2 days
    # OSM comes good: its new firms turn into form firms -> the brain (or the daily check) puts it back
    ctx.db.execute("UPDATE firms SET status='verified', channel='form', form_notes='{}' WHERE source='osm' "
                   "AND date(created_at)=date('now','-1 day')")
    assert "osm" in " ".join(brain.weekly(ctx).split("Changes:")[1:])
    assert ctx.tunables.get("sources", "osm") == 0.6 and ctx.db.kv_get("source_backoff:osm") == ""


def test_health_backs_off_on_errors_never_below_min(ctx):
    ctx.tunables.set(["sources"], {"companies_house": 0.15}, "test")
    day = ctx.now().date() - timedelta(days=1)
    ctx.db.kv_set(f"source_runs:{day.isoformat()}", json.dumps({"companies_house": {"runs": 6, "errors": 5,
                                                                                    "seconds": 10, "new": 0}}))
    changes = health.backoff(ctx)
    assert changes and "errors in 5 of 6 runs" in changes[0]
    assert ctx.tunables.get("sources", "companies_house") == health.MIN_WEIGHT


def test_pipeline_controller(ctx, monkeypatch):
    monkeypatch.setattr(pipeline, "forms_cap", lambda c: 100)
    n, info = pipeline.plan(ctx, 150)
    assert info["target"] == 150 and n == 150 and info["why"] == "below target"   # empty: pull hard
    firms(ctx, "ch_bulk", 160, 1, form=160)                                       # plenty form-ready waiting
    n, info = pipeline.plan(ctx, 150)
    assert n == 0 and info["why"] == "enough form-ready firms" and info["form_ready"] == 160
    assert run_discovery(ctx, 50) == []
    assert ctx.db.one("SELECT 1 FROM events WHERE type='discovery_rest'")
    ctx.db.execute("DELETE FROM firms")
    firms(ctx, "osm", 30, 1, status="found")                                      # 30 waiting for the checker
    n, info = pipeline.plan(ctx, 5000)
    assert n == 750 and info["in_check"] == 30          # only what's needed: 150 short / 0.2 form rate
    assert info["backlog_limit"] == 18 * 60 * 6          # ~6 h of checker work at the measured pace
    monkeypatch.setattr(pipeline, "BACKLOG_HOURS", 0.02)                          # 21 firms = 1.2 min of checks
    n, info = pipeline.plan(ctx, 500)
    assert n == 0 and "backlog" in info["why"]                                    # checker far behind


def test_source_factors_favour_form_yield(ctx):
    firms(ctx, "ch_bulk", 40, 3, form=16)
    firms(ctx, "osm", 40, 3, form=0)
    f = pipeline.source_factors(ctx, ["ch_bulk", "osm", "brave"])
    assert f["ch_bulk"] > 1.0 > f["osm"] and f["brave"] == 1.0


def test_second_chance(ctx, monkeypatch):
    db = ctx.db

    def rejected(name, domain, reason, days):
        return db.insert("INSERT INTO firms(name, domain, website, source, status, reject_reason, checked_at) "
                         "VALUES (?,?,?,?,?,?, datetime('now', ?))",
                         (name, domain, f"https://{domain}/" if domain else None, "ch_bulk", "rejected", reason,
                          f"-{days} days"))

    a = rejected("Alder Lettings", "alderlettings.co.uk", "site unreachable or blocks bots (ConnectError)", 8)
    b = rejected("Birch Lettings", "birchlettings.co.uk", "site unreachable or blocks bots (blocked)", 8)
    c = rejected("Cedar Lettings", "cedarlettings.co.uk", "site unreachable or blocks bots (ConnectTimeout)", 3)
    d = rejected("DOVE BLOCK MANAGEMENT LTD", None, "no website", 9)
    e = rejected("Elm Lettings", "elmlettings.co.uk", "site unreachable or blocks bots (HTTP 403)", 8)
    web = Web({"doveblockmanagement.co.uk": (200, page("<h1>Dove Block Management</h1>"), 0)})
    monkeypatch.setattr(guess, "resolves", web.resolves)

    def handler(req):
        if req.url.host == "alderlettings.co.uk" and req.url.scheme == "http":
            return httpx.Response(200, html=page("<h1>Alder Lettings</h1>" + "x" * 300))
        if req.url.host in ("www.alderlettings.co.uk", "alderlettings.co.uk"):
            raise httpx.ConnectError("refused")
        return web.handler(req)

    mock(ctx, handler)
    out = second_chance(ctx)
    assert out == {"tried": 2, "back": 2}
    fa = db.one("SELECT * FROM firms WHERE id=?", (a,))
    assert fa["status"] == "found" and fa["website"] == "http://alderlettings.co.uk/" and fa["reject_reason"] is None
    assert db.scalar("SELECT website FROM firms WHERE id=?", (d,)) == "https://doveblockmanagement.co.uk/"
    for fid in (b, c, e):
        assert db.scalar("SELECT status FROM firms WHERE id=?", (fid,)) == "rejected"   # blocked / too soon / 403
    db.execute("UPDATE firms SET status='rejected', reject_reason='site unreachable or blocks bots (ConnectError)' "
               "WHERE id=?", (a,))
    assert second_chance(ctx)["tried"] == 0                                              # only one second chance


def test_bulk_load_job_runs_whatever_the_target(ctx, monkeypatch):
    from leadbot.finder import ch_bulk
    from tests.test_finder_bulk import KEPT, bulk_site
    bulk_site(ctx, monkeypatch)
    monkeypatch.setattr(pipeline, "forms_cap", lambda c: 1)
    firms(ctx, "ch_bulk", 5, 1, form=5)                       # target met: discovery rests ...
    assert run_discovery(ctx, 50) == []
    st = ch_bulk.load_job(ctx)                                # ... but the monthly load still fills the table
    assert st and st.get("done")
    assert {r["company_no"] for r in ctx.db.all("SELECT company_no FROM ch_bulk")} == KEPT
    assert ctx.db.kv_get("ch_bulk_job_at")
