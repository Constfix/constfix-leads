"""B4 16 Dec (research R1 round 9 card 3): Mojeek Search API finder, modelled on Brave - OFF. Only the Business plan's
terms allow keeping results, so not one query goes out unless limits finder.mojeek.plan is 'business' AND a key is
present AND the paid budget allows it (Ray has not signed up; the bot never signs up). Same templates as Brave after
LEAD3's tuning, source 'mojeek'. Offline: a fake Mojeek API (httpx MockTransport)."""
from pathlib import Path

import httpx
import pytest

from leadbot import finder
from leadbot.finder import keywords, mojeek as MJ
from leadbot.finder.store import Store
from leadbot.http import PoliteFetcher
from leadbot.limits import Limits

ROOT = Path(__file__).resolve().parents[1]


class _Lim:
    def __init__(self, base, **mojeek):
        self.base, self.mojeek = base, mojeek

    def get(self, *keys, default=None):
        if keys[:2] == ("finder", "mojeek") and len(keys) == 3:
            return self.mojeek.get(keys[2], default)
        return self.base.get(*keys, default=default)

    def __getattr__(self, name):
        return getattr(self.base, name)


@pytest.fixture
def api(ctx, tmp_path):
    state = {"calls": [], "status": 200, "results": [
        {"url": "https://www.oaklettings.co.uk/about", "title": "Oak Lettings | Letting agent in Croydon",
         "desc": "..."},
        {"url": "https://www.rightmove.co.uk/estate-agents/x", "title": "Rightmove", "desc": "..."},
        {"url": "https://birchblock.co.uk/", "title": "Birch Block Management - Home", "desc": "..."}]}

    def handler(req):
        state["calls"].append(req.url)
        if req.url.host == "api.mojeek.com":
            if state["status"] != 200:
                return httpx.Response(state["status"], json={"response": {"status": "ERROR"}})
            return httpx.Response(200, json={"response": {"status": "OK", "head": {"results": 3},
                                                          "results": state["results"]}})
        return httpx.Response(404)
    ctx.fetcher = PoliteFetcher(tmp_path / "cache", per_host_delay=0,
                                client=httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True))
    return state


def business(ctx, key="MKEY-test", budget="5"):
    ctx.limits = _Lim(ctx.limits, plan="business", results=40)
    ctx.settings.mojeek_key = key
    if budget is not None:
        ctx.db.kv_set("budget_override_usd", budget)


def test_off_in_the_live_config_and_never_sends(ctx, api):
    assert Limits(ROOT / "config" / "limits.yaml").get("finder", "mojeek", "plan") == ""
    assert "mojeek" not in (ctx.tunables.get("sources", default={}) or {})     # no discovery share either
    ctx.settings.mojeek_key = "MKEY-test"                                    # even with a key
    ctx.db.kv_set("budget_override_usd", "5")                                # and a budget
    store = Store(ctx)
    assert MJ.allowed(ctx)[0] is False and "Business plan" in MJ.allowed(ctx)[1]
    assert MJ.search(ctx, store, "letting agent Croydon") is None
    assert MJ.discover(ctx, store, 20) == [] and finder._available(ctx, "mojeek") is False
    assert api["calls"] == [] and not ctx.db.scalar("SELECT COUNT(*) FROM keywords WHERE source='mojeek'")


@pytest.mark.parametrize("plan,key", [("startup", "MKEY-test"), ("Startup", "MKEY-test"), ("enterprise", "K"),
                                      ("business", None), ("business", "")])
def test_refuses_any_other_plan_or_no_key(ctx, api, plan, key):
    ctx.limits = _Lim(ctx.limits, plan=plan)
    ctx.settings.mojeek_key = key
    ctx.db.kv_set("budget_override_usd", "5")
    assert MJ.allowed(ctx)[0] is False and finder._available(ctx, "mojeek") is False
    assert MJ.search(ctx, Store(ctx), "q") is None and api["calls"] == []


def test_no_paid_budget_means_no_query(ctx, api):
    business(ctx, budget=None)                                   # Ray's budget today: $0, and Mojeek has no free tier
    assert MJ.allowed(ctx)[0] is True and finder._available(ctx, "mojeek") is True
    assert MJ.search(ctx, Store(ctx), "q") is None and api["calls"] == []


def test_business_plan_sends_one_query_and_records_the_spend(ctx, api):
    business(ctx)
    store = Store(ctx)
    res = MJ.search(ctx, store, "letting agent Croydon")
    assert [r["url"] for r in res] == ["https://www.oaklettings.co.uk/about",
                                       "https://www.rightmove.co.uk/estate-agents/x", "https://birchblock.co.uk/"]
    (u,) = api["calls"]
    assert u.host == "api.mojeek.com" and u.params["q"] == "letting agent Croydon" and u.params["fmt"] == "json"
    assert u.params["t"] == "40" and u.params["rb"] == "GB" and u.params["api_key"] == "MKEY-test"
    sp = ctx.db.one("SELECT * FROM spend WHERE provider='mojeek'")
    assert sp["units"] == 1 and sp["cost_usd"] > 0
    assert not ctx.db.scalar("SELECT COUNT(*) FROM events WHERE data LIKE '%MKEY-test%'")     # key never logged
    api["status"] = 401
    assert MJ.search(ctx, store, "q2") is None and "mojeek" in store.dead
    assert MJ.search(ctx, store, "q3") is None and len(api["calls"]) == 2                 # stops for the run


def test_discover_runs_braves_templates_after_tuning_and_adds_firms(ctx, api):
    keywords.seed(ctx)
    n_brave = ctx.db.scalar("SELECT COUNT(*) FROM keywords WHERE source='brave' AND retired=0 AND weight>0 "
                            "AND segment != 'portals'")
    assert n_brave > 0
    dead = ctx.db.one("SELECT query FROM keywords WHERE source='brave' AND weight>0 AND segment != 'portals' "
                      "LIMIT 1")["query"]
    ctx.db.execute("UPDATE keywords SET weight=0 WHERE source='brave' AND query=?", (dead,))   # a template switched off
    ctx.db.execute("INSERT INTO keywords(query, segment, area, source, weight) VALUES "
                   "('supplier portal housing', 'portals', NULL, 'brave', 1.0)")
    business(ctx)
    store = Store(ctx)
    ids = MJ.discover(ctx, store, 2)
    assert MJ.sync_keywords(ctx) == 0                                        # copied once
    rows = ctx.db.all("SELECT * FROM keywords WHERE source='mojeek'")
    assert len(rows) == n_brave - 1                                          # same set, minus the switched-off one
    assert not [r for r in rows if r["segment"] == "portals" or r["query"] == dead]
    assert len(ids) == 2 and len(api["calls"]) == 1                          # stops at max_new
    firms = ctx.db.all("SELECT * FROM firms WHERE source='mojeek' ORDER BY id")
    assert [f["domain"] for f in firms] == ["oaklettings.co.uk", "birchblock.co.uk"]      # portal site skipped
    assert firms[0]["website"] == "https://www.oaklettings.co.uk/" and firms[0]["status"] == "found"
    ran = ctx.db.one("SELECT * FROM keywords WHERE source='mojeek' AND runs=1")
    assert ran["query"] == firms[0]["keyword"] and ran["found"] == 2
    # a Brave template switched off later is switched off here too (never deleted)
    ctx.db.execute("UPDATE keywords SET weight=0 WHERE source='brave' AND query=?", (ran["query"],))
    MJ.sync_keywords(ctx)
    assert ctx.db.scalar("SELECT weight FROM keywords WHERE source='mojeek' AND query=?", (ran["query"],)) == 0


def test_wired_as_a_paid_source_only(ctx):
    assert "mojeek" in finder.PAID and finder.RUNNERS["mojeek"] is MJ.discover
    assert "mojeek" not in finder.FREE
