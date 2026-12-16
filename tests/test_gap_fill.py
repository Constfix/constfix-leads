"""ENH1 (16 Dec): while the Companies House register file is used up (live: all 33,119 rows looked at; 135 block agents
with 5+ blocks never became firms), fill the gap from free block-manager sources. Offline."""
import json

import pytest

from leadbot.finder import agents, brave, gap, new_companies
from leadbot.finder import companies_house as chm
from leadbot.finder.store import Store
from tests.test_finder_leads import day, rmc  # noqa: F401  fixtures


def agent(ctx, key, label, blocks, state="done", firm_id=None, site=None):
    agents.ensure_table(ctx)
    ctx.db.execute("INSERT INTO ch_agents(key, label, blocks, state, firm_id, site, areas) VALUES (?,?,?,?,?,?,?)",
                   (key, label, blocks, state, firm_id, site, json.dumps(["SE"])))


@pytest.fixture
def brave_ok(monkeypatch):
    found = {"CHANEYS LIMITED": "https://www.chaneys-example.co.uk/", "AXE BLOCK MANAGEMENT LTD": "https://axe-blocks-example.co.uk/"}
    calls = []

    def find(ctx, store, name, town, note=None):
        calls.append(name)
        return found.get(name)
    monkeypatch.setattr(brave, "find_website", find)
    monkeypatch.setattr(chm, "_brave_ready", lambda ctx, store: True)
    monkeypatch.setattr(brave, "ready", lambda ctx, store, note="search": True)     # LEAD3: gap uses brave.ready
    return calls


def test_gap_is_on_only_when_the_register_queue_is_empty(day):
    ctx = day
    assert gap.active(ctx)
    for i in range(60):
        rmc(ctx, f"N{i}", f"{i} NEW COURT RTM LTD", "ACME BLOCK MANAGEMENT")
    assert not gap.active(ctx)
    ctx.db.execute("UPDATE ch_bulk SET state='done'")
    assert gap.active(ctx)
    ctx.tunables.set(["finder", "gap_fill"], {"enabled": False}, "test")
    assert not gap.active(ctx)


def test_biggest_agents_without_a_website_get_a_brave_lookup_once(day, brave_ok):
    ctx = day
    agent(ctx, "chaneys", "CHANEYS LIMITED", 143)
    agent(ctx, "axe block management", "AXE BLOCK MANAGEMENT LTD", 83)
    agent(ctx, "small", "SMALL ESTATES LTD", 3)                               # under 5 blocks: not now
    agent(ctx, "found", "FOUND PM LTD", 60, firm_id=7)                        # already a firm
    agent(ctx, "acct", "SMITH ACCOUNTANTS LTD", 50)                           # not an agent
    agent(ctx, "nosite", "NOWHERE BLOCK MANAGEMENT", 40)
    ids = gap.agent_websites(ctx, Store(ctx), 50)
    assert brave_ok == ["CHANEYS LIMITED", "AXE BLOCK MANAGEMENT LTD", "NOWHERE BLOCK MANAGEMENT"]
    assert len(ids) == 2
    f = ctx.db.one("SELECT * FROM firms WHERE domain='chaneys-example.co.uk'")
    assert (f["source"], f["segment"]) == ("ch_bulk", "core") and "143 block companies" in f["firm_type"]
    assert ctx.db.one("SELECT firm_id FROM ch_agents WHERE key='chaneys'")["firm_id"] == f["id"]
    brave_ok.clear()
    assert gap.agent_websites(ctx, Store(ctx), 50) == [] and brave_ok == []          # each agent once


def test_daily_brave_allowance(day, brave_ok):
    ctx = day
    ctx.tunables.set(["finder", "gap_fill"], {"agent_brave_per_day": 2}, "test")
    for i in range(5):
        agent(ctx, f"a{i}", f"AGENT {i} BLOCK MANAGEMENT", 50 - i)
    gap.agent_websites(ctx, Store(ctx), 50)
    assert len(brave_ok) == 2
    gap.agent_websites(ctx, Store(ctx), 50)
    assert len(brave_ok) == 2                                                        # nothing more today


def test_no_brave_now_means_try_again_later(day, brave_ok, monkeypatch):
    ctx = day
    monkeypatch.setattr(chm, "_brave_ready", lambda ctx, store: False)
    monkeypatch.setattr(brave, "ready", lambda ctx, store, note="search": False)
    agent(ctx, "chaneys", "CHANEYS LIMITED", 143)
    assert gap.agent_websites(ctx, Store(ctx), 50) == [] and brave_ok == []
    assert not ctx.db.kv_get("gap_agent:chaneys")                                    # not marked: tried later


def test_backfill_once_per_snapshot_one_query_per_code(day, monkeypatch):
    ctx = day
    ctx.settings.companies_house_key = "chkey"
    ctx.db.kv_set("ch_bulk_snapshot", "2026-12-15")
    calls = []
    monkeypatch.setattr(new_companies, "run", lambda c, days, only=None: calls.append((days, tuple(only))) or
                        {"seen": 10, "queued": 1, "blocks": 0, "pages": 1})
    res = gap.backfill(ctx)
    assert res["codes"] == len(calls) > 3 and all(d == 21 and len(o) == 1 for d, o in calls)
    assert gap.backfill(ctx) is None                                                 # once per snapshot
    ctx.db.kv_set("ch_bulk_snapshot", "2027-01-05")
    assert gap.backfill(ctx) is not None


def test_new_companies_query_for_one_code(day, monkeypatch):
    ctx = day
    ctx.settings.companies_house_key = "chkey"
    seen = []

    class R:
        status_code = 200

        def json(self):
            return {"items": []}
    monkeypatch.setattr(ctx.fetcher.client, "get", lambda url, params=None, **kw: seen.append(params) or R())
    new_companies.run(ctx, days=21, only=["98000"])
    assert seen[0]["sic_codes"] == "98000" and seen[0]["incorporated_from"] == "2026-11-25"
    assert not ctx.db.kv_get("new_companies_last")                  # the regular run's own record is untouched


def test_new_blocks_daily_in_the_gap_weekly_otherwise(day, monkeypatch):
    from datetime import timedelta
    ctx = day
    assert gap.new_blocks_due(ctx) and not gap.new_blocks_due(ctx)
    base = ctx.now()
    monkeypatch.setattr(ctx, "now", lambda: base + timedelta(days=1))
    assert gap.new_blocks_due(ctx)                                    # gap on: daily
    for i in range(60):
        rmc(ctx, f"N{i}", f"{i} NEW COURT RTM LTD", "ACME BLOCK MANAGEMENT")
    monkeypatch.setattr(ctx, "now", lambda: base + timedelta(days=2))
    assert not gap.new_blocks_due(ctx)                                # register rows waiting: weekly again
    monkeypatch.setattr(ctx, "now", lambda: base + timedelta(days=8))
    assert gap.new_blocks_due(ctx)


def test_agent_already_a_firm_by_name_costs_no_brave_call(day, brave_ok):
    ctx = day
    ctx.db.insert("INSERT INTO firms(name, domain, website, source, status) VALUES (?,?,?,?,?)",
                  ("Neil Douglas Block Management Ltd", "nd-example.co.uk", "https://nd-example.co.uk/", "forms_used",
                   "contacted"))
    agent(ctx, "neil douglas block management", "NEIL DOUGLAS BLOCK MANAGEMENT LIMITED", 131)
    assert gap.agent_websites(ctx, Store(ctx), 50) == [] and brave_ok == []
