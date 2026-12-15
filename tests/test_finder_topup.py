"""Agent 3, 15 Dec (live: checker starved, 0 new form-ready firms for the forms lane): discovery tops the checker
queue up at once in the day, previous company names as extra domain guesses, dead bulk groups skipped, sources /
directories / bulk SICs ranked by no-CAPTCHA form-ready yield, doctor lines for supply hours and yield."""
import json
from datetime import datetime, timedelta

import httpx
import pytest

from leadbot import main as M
from leadbot.context import UK
from leadbot.finder import ch_bulk, guess, pipeline, priority
from leadbot.finder.doctor import report
from leadbot.finder.store import Store
from tests.test_finder_supply import Web, mock, page


@pytest.fixture(autouse=True)
def _no_overpass_pause(monkeypatch):
    from leadbot.finder import osm as _osm
    monkeypatch.setattr(_osm, "PAUSE_S", 0)


def at(h, m=0, day=16):
    return datetime(2026, 12, day, h, m, tzinfo=UK)


def add_firms(ctx, n, status="found", source="ch_bulk", keyword=None, channel=None, prefix="q"):
    for i in range(n):
        ctx.db.execute("INSERT INTO firms(name, domain, website, source, keyword, status, channel, checked_at) "
                       "VALUES (?,?,?,?,?,?,?, CASE WHEN ?='found' THEN NULL ELSE datetime('now') END)",
                       (f"F{prefix}{i}", f"{prefix}{i}.co.uk", f"https://{prefix}{i}.co.uk/", source, keyword, status,
                        channel, status))


# ---------------------------------------------------------------- 1. checker never starves in the day
def test_discovery_tops_up_at_once_when_checker_queue_is_short(ctx, monkeypatch):
    disc = next(j for j in M.jobs() if j.name == "discovery")
    ctx.now = lambda: at(10)
    ctx.db.kv_set("job_last:discovery", (at(10) - timedelta(minutes=3)).isoformat())
    assert pipeline.topup_need(ctx) == 300 - ctx.db.scalar("SELECT COUNT(*) FROM firms WHERE status='found'")
    assert disc.due(ctx)                                             # 3 min after the last run, not 20
    ctx.db.kv_set("job_last:discovery", (at(10) - timedelta(minutes=1)).isoformat())
    assert not disc.due(ctx)                                         # at most every 2 minutes
    ctx.db.kv_set("job_last:discovery", (at(10) - timedelta(minutes=3)).isoformat())
    ctx.now = lambda: at(3)
    ctx.db.kv_set("job_last:discovery", (at(3) - timedelta(minutes=3)).isoformat())
    assert pipeline.topup_need(ctx) > 0 and disc.due(ctx)          # forms run 24/7: so does the top-up
    ctx.tunables.set(["finder", "topup_hours"], "06:30-19:00", "test")
    assert pipeline.topup_need(ctx) == 0 and not disc.due(ctx)       # hours still tunable
    ctx.tunables.set(["finder", "topup_hours"], "00:00-24:00", "test")
    ctx.now = lambda: at(10)
    ctx.db.kv_set("job_last:discovery", (at(10) - timedelta(minutes=3)).isoformat())
    add_firms(ctx, 300)
    assert pipeline.topup_need(ctx) == 0 and not disc.due(ctx)       # enough waiting
    ctx.tunables.set(["finder", "topup_queue"], 500, "test")
    assert pipeline.topup_need(ctx) > 0                              # tunable


def test_topup_runs_use_free_sources_only_between_regular_runs(ctx, monkeypatch):
    import leadbot.finder as F
    calls = []
    monkeypatch.setattr(F, "run_discovery", lambda c, max_new, topup=False, free_only=False:
                        calls.append((max_new, topup, free_only)) or [])
    now = {"t": at(10)}
    ctx.now = lambda: now["t"]
    M.job_discovery(ctx)                                             # first run: regular (paid allowed)
    now["t"] = at(10, 4)
    M.job_discovery(ctx)                                             # top-up: free only
    now["t"] = at(10, 21)
    M.job_discovery(ctx)                                             # 20 min since the regular one: regular
    assert [c[2] for c in calls] == [False, True, False]
    assert all(c[1] for c in calls) and all(c[0] >= 150 for c in calls)

    order = []
    monkeypatch.undo()
    monkeypatch.setattr(F, "_available", lambda c, s: True)
    monkeypatch.setattr(F.pipeline, "plan", lambda c, n: (40, {"why": "below target"}))
    monkeypatch.setattr(F.health, "daily", lambda c: None)
    for k in F.RUNNERS:
        monkeypatch.setitem(F.RUNNERS, k, lambda c, st, q, k=k: order.append((k, st.topup)) or [])
    F.run_discovery(ctx, 150, topup=True, free_only=True)
    assert order and {k for k, _ in order} <= set(F.FREE) and all(t for _, t in order)
    order.clear()
    F.run_discovery(ctx, 150)
    assert {"brave", "places"} & {k for k, _ in order}               # regular runs still use paid (own caps)


def test_bulk_load_hurries_only_when_the_queue_is_nearly_empty(ctx):
    job = next(j for j in M.jobs() if j.name == "bulk_load")
    ch_bulk.ensure_table(ctx)
    ctx.now = lambda: at(10)
    ctx.db.kv_set("job_last:bulk_load", (at(10) - timedelta(minutes=3)).isoformat())
    assert not job.due(ctx)                                          # no load running
    ctx.db.kv_set(ch_bulk.LOAD_KEY, json.dumps({"snapshot": "2026-12-01", "urls": ["u"], "part": 0, "row": 0}))
    assert job.due(ctx)                                              # load part-way, queue empty, checker short
    ctx.db.conn.executemany("INSERT INTO ch_bulk(company_no, name, sic, area, score, state) VALUES (?,?,?,?,?,?)",
                            [(f"{i:08d}", f"N{i}", "68320", "E", 3, "new") for i in range(1000)])
    assert not job.due(ctx)                                          # plenty waiting: no hurry


# ---------------------------------------------------------------- 2. previous names, dead groups
def test_previous_names_kept_from_the_bulk_file():
    codes = ch_bulk.wanted_codes()
    r = {"CompanyStatus": "Active", "RegAddress.PostCode": "E8 1AA", "SICCode.SicText_1": "68320 - Management",
         "CompanyName": "NEWCO LETTINGS LTD", "CompanyNumber": "07123456", "IncorporationDate": "01/01/2015",
         "PreviousName_1.CompanyName": "OLD BRAND LETTINGS LTD", "PreviousName_1.CONDATE": "01/01/2022",
         "PreviousName_2.CompanyName": "NEWCO LETTINGS LIMITED", "PreviousName_3.CompanyName": "FIRST NAME LTD"}
    rec = ch_bulk.keep(r, codes)
    assert json.loads(rec["prev_names"]) == ["OLD BRAND LETTINGS LTD", "FIRST NAME LTD"]   # same name dropped


def test_guess_tries_previous_name_domains_with_hard_proof(ctx, monkeypatch):
    from leadbot.http import USER_AGENT
    web = Web({"oldbrandlettings.co.uk": (200, page("<h1>Old Brand Lettings</h1><p>Co. No. 07123456</p>"), 0),
               "otherbrandlettings.co.uk": (200, page("<h1>Other Brand Lettings</h1><p>Lettings in Leeds</p>"), 0)})
    monkeypatch.setattr(guess, "resolves", web.resolves)
    mock(ctx, web.handler)
    c = ctx.fetcher.client
    g = guess.guess(c, USER_AGENT, "QZXV PROPERTY HOLDINGS LTD", "07123456", "E8 1AA",
                    alt_names=["OLD BRAND LETTINGS LTD"])
    assert g.site == "https://oldbrandlettings.co.uk/" and g.reason == "previous name, proved"
    g = guess.guess(c, USER_AGENT, "QZXV PROPERTY HOLDINGS LTD", "07999999", "E8 1AA",
                    alt_names=["OTHER BRAND LETTINGS LTD"])
    assert g.site is None                                            # old name shown, but no proof: someone else
    web.dns.clear()
    g = guess.guess(c, USER_AGENT, "QZXV PROPERTY HOLDINGS LTD", None, None, alt_names=["OLD BRAND LETTINGS LTD"])
    assert g.site is None and not any("oldbrand" in h for h in web.dns)   # no proof possible: not even looked up


def test_bulk_discovery_finds_a_renamed_firm(ctx, monkeypatch):
    web = Web({"oldbrandlettings.co.uk": (200, page("<p>Old Brand Lettings Ltd · Company No. 07123456</p>"), 0)})
    monkeypatch.setattr(guess, "resolves", web.resolves)
    mock(ctx, web.handler)
    ch_bulk.ensure_table(ctx)
    ctx.db.kv_set("ch_bulk_job_at", ctx.now().isoformat())          # no load step
    ctx.db.execute("INSERT INTO ch_bulk(company_no, name, name_norm, sic, segment, postcode, area, score, state, "
                   "prev_names) VALUES ('07123456','QZXV PROPERTY HOLDINGS LTD','qzxv property holdings','68320',"
                   "'core','E8 1AA','E',3,'new',?)", (json.dumps(["OLD BRAND LETTINGS LTD"]),))
    ids = ch_bulk.discover(ctx, Store(ctx), 5)
    assert len(ids) == 1
    assert ctx.db.scalar("SELECT website FROM firms WHERE id=?", (ids[0],)) == "https://oldbrandlettings.co.uk/"
    run = json.loads(ctx.db.one("SELECT data FROM events WHERE type='ch_bulk_run' ORDER BY id DESC")["data"])
    assert run["guessed_prev_name"] == 1


def test_old_table_migrates_counts_one_row_per_agent_and_reloads_for_previous_names(ctx):
    ctx.db.executescript("""CREATE TABLE ch_bulk (company_no TEXT PRIMARY KEY, name TEXT NOT NULL, name_norm TEXT,
        sic TEXT, segment TEXT, postcode TEXT, area TEXT, post_town TEXT, care_of TEXT, category TEXT,
        incorporated TEXT, score INTEGER, snapshot TEXT, state TEXT NOT NULL DEFAULT 'new', site TEXT, done_at TEXT)""")
    rows = [("R1", "1 ELM COURT RTM", "98000", "E", "ALDER BLOCK MANAGEMENT", "done", None, "2026-12-15 09:00:00"),
            ("R2", "2 ELM COURT RTM", "98000", "E", "ALDER BLOCK MANAGEMENT", "done", None, "2026-12-15 09:05:00"),
            ("R3", "3 ELM COURT RTM", "98000", "E", "ALDER BLOCK MANAGEMENT", "done", None, "2026-12-15 09:06:00"),
            ("R4", "4 OAK COURT RTM", "98000", "E", "BIRCH ESTATES", "done", "https://birch.co.uk/",
             "2026-12-15 09:07:00")]
    ctx.db.conn.executemany("INSERT INTO ch_bulk(company_no, name, sic, area, care_of, state, site, done_at) "
                            "VALUES (?,?,?,?,?,?,?,?)", rows)
    ctx.db.kv_set("ch_bulk_snapshot", "2026-12-01")
    ctx.db.kv_set("ch_bulk_checked", "2026-12-16")
    ch_bulk.ensure_table(ctx)
    sk = {r["company_no"]: r["skipped"] for r in ctx.db.all("SELECT company_no, skipped FROM ch_bulk")}
    assert sk == {"R1": None, "R2": "agent seen", "R3": "agent seen", "R4": None}
    assert ch_bulk.hit_rates(ctx)["overall"] == [2, 1]               # one lookup per agent, not per RMC
    assert ctx.db.kv_get("ch_bulk_snapshot") == "" and ctx.db.kv_get("ch_bulk_checked") == ""   # re-read once
    ctx.db.kv_set("ch_bulk_snapshot", "2026-12-01")
    ch_bulk.ensure_table(ctx)
    assert ctx.db.kv_get("ch_bulk_snapshot") == "2026-12-01"         # only once


def _bulk_rows(prefix, sic, area, n, hits, state="done"):
    return [(f"{prefix}{i:06d}", f"Firm {prefix}{i} Lettings", sic, "core", area, 3, state,
             "https://x.co.uk/" if i < hits else None) for i in range(n)]


def test_dead_groups_skipped_and_form_yield_ranks_sics(ctx):
    ch_bulk.ensure_table(ctx)
    rows = (_bulk_rows("A", "98000", "SE", 300, 1) + _bulk_rows("B", "68209", "NW", 300, 4)      # 0.3% / 1.3%
            + _bulk_rows("C", "68320", "E", 400, 40) + _bulk_rows("D", "68310", "W", 400, 40)  # same 10% hit rate
            + _bulk_rows("WA", "98000", "SE", 5, 0, "new") + _bulk_rows("WB", "68209", "NW", 5, 0, "new")
            + _bulk_rows("WC", "68320", "E", 5, 0, "new") + _bulk_rows("WD", "68310", "W", 5, 0, "new"))
    ctx.db.conn.executemany("INSERT INTO ch_bulk(company_no, name, sic, segment, area, score, state, site) "
                            "VALUES (?,?,?,?,?,?,?,?)", rows)
    # checker outcomes: 68320 firms mostly form-ready, 68310 mostly email
    add_firms(ctx, 30, "verified", keyword="bulk:68320 E", channel="form", prefix="c")
    add_firms(ctx, 10, "verified", keyword="bulk:68320 E", channel="email", prefix="cc")
    add_firms(ctx, 5, "verified", keyword="bulk:68310 W", channel="form", prefix="d")
    add_firms(ctx, 35, "verified", keyword="bulk:68310 W", channel="email", prefix="dd")
    f = ch_bulk.group_factors(ctx)
    assert f["98000 SE"] == 0.0 and f["68209 NW"] > 0               # under 1% after 300: skipped; 1.3% kept
    assert f["68320 E"] > 1.5 * f["68310 W"]                         # same website rate, more form leads
    picked = [r["company_no"][:2] for r in ch_bulk.next_batch(ctx.db, [], 50, f)]
    assert "WA" not in picked and picked[:5] == ["WC"] * 5
    assert "skipped groups (under 1% after 300 lookups): 98000 SE" in report(ctx)


# ---------------------------------------------------------------- 3. form yield ranks what the checker sees first
def test_measured_form_yield_orders_the_checker_queue(ctx):
    add_firms(ctx, 30, "verified", source="directory:tpo", channel="form", prefix="t")
    add_firms(ctx, 30, "verified", source="osm", channel="email", prefix="o")
    add_firms(ctx, 30, "rejected", source="osm", prefix="or")
    y = pipeline.yields(ctx)
    assert y["dir:tpo"] == [30, 30] and y["source:directories"] == [30, 30] and y["source:osm"] == [60, 0]
    hi = priority.found_priority(ctx, "directory:tpo", "core")
    lo = priority.found_priority(ctx, "osm", "core")
    assert hi > lo                                                    # static guess had osm first
    assert priority.found_priority(ctx, "forms_used", "core") >= 0.9   # Ray's own form firms stay first
    fx = pipeline.source_factors(ctx, ["directories", "osm", "ch_bulk"])
    assert fx["directories"] > 1.0 > fx["osm"] and fx["ch_bulk"] == 1.0
    text = report(ctx)
    assert "Form-ready yield (14 d" in text and "by directory: tpo 30/30 = 100%" in text
    assert "by source: directories 30/30 = 100% x" in text


# ---------------------------------------------------------------- 4. supply hours; form-ready = what the lane can use
def test_form_ready_counts_what_the_lane_can_use_and_supply_hours(ctx):
    ctx.now = lambda: at(10)
    add_firms(ctx, 6, "verified", channel="form", prefix="r")
    ids = [r["id"] for r in ctx.db.all("SELECT id FROM firms WHERE domain LIKE 'r%.co.uk' ORDER BY id")]
    from leadbot.forms.submit import _attempt_key
    for fid in ids[:4]:
        ctx.db.kv_set(f"{_attempt_key(ctx)}{fid}", "2026-12-16")    # tried today (live: 57 of 103)
    assert pipeline.form_ready_plain(ctx) >= 6
    assert pipeline.form_ready(ctx) == pipeline.form_ready_plain(ctx) - 4
    sh = pipeline.supply_hours(ctx)
    assert sh["pace"] > 0 and sh["hours"] == round((sh["new"] + sh["rotation"]) / sh["pace"], 1)
    text = report(ctx)
    assert "Form supply left: " in text and "forms per hour (lane pace" in text
    assert "Checker queue: " in text and "top-up ON" in text
