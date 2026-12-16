"""BLOCK1 (Ray 16 Dec 11:34 UK 'block directors are also good leads'): self-managed residents' block companies (RMC /
RTM) found at Companies House -> their OWN website (proved) -> the checker. Blocks run by a managing agent (care-of,
an agent's office) go to the existing agent path instead; switch + daily cap; read-only report / measure."""
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from leadbot.finder import agents, guess, rmc_self
from leadbot.finder.store import Store
from tests.test_finder_leads import day, rmc  # noqa: F401  fixtures
from tests.test_finder_supply import mock


def item(no, name, pc, sic="98000", inc="2005-03-01", **addr):
    return {"company_name": name, "company_number": no, "company_status": "active", "date_of_creation": inc,
            "company_type": "private-limited-guarant-nsc", "sic_codes": [sic] if sic else [],
            "registered_office_address": {"postal_code": pc, "locality": "London", **addr}}


# ---------------------------------------------------------------- names (no network)
def test_block_company_names():
    k = rmc_self.block_kind
    assert k("ARCHER COURT MANAGEMENT COMPANY LIMITED", ["98000"]) == "rmc"
    assert k("12 GEOFFREY ROAD RESIDENTS COMPANY LIMITED", ["98000"]) == "rmc"
    assert k("NORMAN HOUSE LIMITED", ["98000"]) == "rmc"
    assert k("KEELING HOUSE RTM COMPANY LIMITED", ["98000"]) == "rtm"
    assert k("39-55 SPURFIELD RTM CO LTD", ["99999"]) == "rtm"           # RTM by its (legally required) name, any SIC
    assert k("WATERLOO CT RTM COMPANY LIMITED", []) == "rtm"
    assert k("142 GREEN LANE PROPERTY MANAGEMENT LIMITED", ["98000"]) == "rmc"   # a house number: the building
    # 98000 is misused by trades, agents, landlords and investors: never a block
    for n in ("INDIGO RENOVATIONS LIMITED", "FABULOUS PROPERTY MANAGEMENT LTD", "UKC PROPERTY INVESTMENT LTD",
              "BEEZJAY TRADING LTD", "SELS PROPERTY MANAGEMENT LTD", "DENWELL ESTATES LTD", "LEAVE IT TO T SERVICES LIMITED"):
        assert k(n, ["98000"]) is None, n
    assert k("RTM CONSULTING LTD", ["70229"]) is None                     # 'RTM' alone outside 98000 is not one
    assert k("ARCHER COURT MANAGEMENT COMPANY LIMITED", ["68320"]) is None


def test_name_class_and_block_domains():
    assert rmc_self.name_class("ARCHER COURT MANAGEMENT COMPANY LIMITED") == "building"
    assert rmc_self.name_class("12 GEOFFREY ROAD RESIDENTS COMPANY LIMITED") == "house"
    assert rmc_self.name_class("1-9 BELVEDERE HOUSE RTM COMPANY LIMITED") == "building"
    assert rmc_self.name_class("LOUGHFIELD LIMITED") == "plain"
    assert rmc_self.building_tokens("ORMONDE COURT (HAMPSTEAD) LIMITED") == (["ormonde", "court"], ["hampstead"])
    d = rmc_self.block_candidates("ARCHER COURT (HAMPSTEAD) MANAGEMENT COMPANY LIMITED")
    assert d[:5] == ["archercourt.co.uk", "archercourt.org.uk", "archercourt.com", "archercourtresidents.co.uk",
                     "archercourtresidents.org.uk"]
    for want in ("archer-court.co.uk", "archercourtrtm.co.uk", "archercourthampstead.co.uk", "archercourt.london"):
        assert want in d
    assert len(d) <= 22 and len(set(d)) == len(d)
    assert "london.co.uk" not in rmc_self.block_candidates("LONDON RTM COMPANY LTD")   # a place alone is no block
    rtm = rmc_self.block_candidates("BATTERSEA REACH RTM COMPANY LIMITED")           # live 16 Dec: its own site
    assert rtm.index("batterseareachrtm.com") < 6
    assert rmc_self.block_candidates("THE CONIFERS (TEDDINGTON) RESIDENTS ASSOCIATION LIMITED")[3] == "theconifers.co.uk"


def test_registered_at_the_block():
    assert rmc_self.at_block("ARCHER COURT MANAGEMENT COMPANY LIMITED", {"address_line_1": "Flat 3 Archer Court"})
    assert rmc_self.at_block("12 GEOFFREY ROAD RESIDENTS COMPANY LIMITED", {"premises": "Flat B",
                                                                           "address_line_1": "12 Geoffrey Road"})
    assert not rmc_self.at_block("ARCHER COURT MANAGEMENT COMPANY LIMITED", {"address_line_1": "1 High Street"})
    assert not rmc_self.at_block("THE COURT LIMITED", {"address_line_1": "The Court House"})   # no name word left


# ---------------------------------------------------------------- where it is registered
@pytest.fixture
def known(day):
    ctx = day
    agents.ensure_table(ctx)
    for i in range(3):          # three block companies care of one agent, all at its office SW1V 1PX
        rmc(ctx, f"O{i}", f"{i} OAK COURT LTD", "OAK BLOCK MANAGEMENT LTD", area="SW")
        ctx.db.execute("UPDATE ch_bulk SET postcode='SW1V 1PX' WHERE company_no=?", (f"O{i}",))
    rmc(ctx, "R1", "ROSE COURT RTM COMPANY LIMITED", "ROSE ESTATES LTD")       # care-of only in the register file
    agents.refresh(ctx, force=True)
    return ctx


def test_classify_where_registered(known):
    ctx = known
    c = lambda it: rmc_self.classify(ctx, it)                                   # noqa: E731
    r = c(item("1", "ELM COURT RTM COMPANY LIMITED", "N1 1AA", care_of="C/O BIRCH BLOCK MANAGEMENT LTD SUITE 4"))
    assert (r["office"], r["agent"], r["via"]) == ("agent", "BIRCH BLOCK MANAGEMENT LTD", "care_of")
    r = c(item("R1", "ROSE COURT RTM COMPANY LIMITED", "N1 1AB", address_line_1="9 Low St"))
    assert (r["office"], r["agent"], r["via"]) == ("agent", "ROSE ESTATES LTD", "care_of (register file)")
    r = c(item("2", "WILLOW LODGE MANAGEMENT LIMITED", "SW1V 1PX", address_line_1="84 Eccleston Square"))
    assert r["office"] == "agent" and r["agent"] == "OAK BLOCK MANAGEMENT LTD" and r["via"].startswith("agent office")
    r = c(item("3", "ARCHER COURT MANAGEMENT COMPANY LIMITED", "NW3 1AA", address_line_1="Flat 3 Archer Court"))
    assert (r["office"], r["agent"], r["kind"], r["name_class"]) == ("block", None, "rmc", "building")
    r = c(item("4", "CEDAR HOUSE RTM COMPANY LIMITED", "EC1V 2NX", address_line_1="128 City Road"))
    assert r["office"] == "virtual"                                             # a formation agent's address
    r = c(item("5", "BIRCH MANSIONS LIMITED", "E8 1AA", address_line_1="Smith & Co Accountants, 1 High St",
               care_of="SMITH & CO ACCOUNTANTS"))
    assert r["office"] == "other" and r["agent"] is None                        # an accountant is never the agent
    assert c(item("6", "NORTHERN COURT RTM COMPANY LIMITED", "M1 1AA")) is None   # not our area
    assert c(item("7", "INDIGO RENOVATIONS LIMITED", "N1 1AA")) is None          # not a block company
    assert c({**item("8", "ASH COURT LIMITED", "N1 1AA"), "company_status": "dissolved"}) is None
    assert "address" not in json.dumps(r)                                       # no address lines kept


# ---------------------------------------------------------------- scan
@pytest.fixture
def ch(known, monkeypatch):
    ctx = known
    ctx.settings.companies_house_key = "k"
    st = {"calls": []}
    pages = {   # slice key -> items
        "London": [item("10", "ARCHER COURT MANAGEMENT COMPANY LIMITED", "NW3 1AA", address_line_1="Flat 3 Archer Court"),
                   item("11", "ELM COURT RTM COMPANY LIMITED", "N1 1AA", care_of="C/O BIRCH BLOCK MANAGEMENT LTD"),
                   item("12", "WILLOW LODGE MANAGEMENT LIMITED", "SW1V 1PX", address_line_1="84 Eccleston Square"),
                   item("13", "12 GEOFFREY ROAD RESIDENTS COMPANY LIMITED", "SE4 1NT", address_line_1="12 Geoffrey Road"),
                   item("14", "INDIGO RENOVATIONS LIMITED", "N1 1AB")],
    }

    def handler(req):
        p = dict(req.url.params)
        st["calls"].append(p)
        if req.url.path == "/advanced-search/companies":
            if p.get("sic_codes") == "98000" and p.get("location") == "London" and p.get("incorporated_from") == "2005-01-01":
                return httpx.Response(200, json={"items": pages["London"], "hits": 5})
            return httpx.Response(200, json={"items": [], "hits": 0})
        return httpx.Response(404, json={})
    mock(ctx, handler)
    return ctx, st


def _rows(ctx):
    return {r["company_no"]: r for r in ctx.db.all("SELECT * FROM rmc_self")}


def big_store(ctx):
    s = Store(ctx)
    s.caps["ch_requests"] = s.daily["ch_requests"] = 10_000
    return s


def test_scan_records_blocks_and_hands_agent_blocks_to_the_agent_path(ch):
    ctx, st = ch
    sl = rmc_self.slices(rmc_self._towns(ctx))
    assert 250 < len(sl) < 400                                                    # ~one full scan: a few hundred pages
    out = rmc_self.scan(ctx, big_store(ctx), max_requests=len(sl) + 5)
    assert out["finished"] and out["requests"] == len(sl)
    rows = _rows(ctx)
    assert set(rows) == {"10", "11", "12", "13"}                                  # the renovations firm is no block
    assert (rows["10"]["office"], rows["10"]["state"]) == ("block", "new")
    assert (rows["11"]["office"], rows["11"]["state"]) == ("agent", "agent")
    assert (rows["12"]["office"], rows["12"]["state"]) == ("agent", "agent")
    assert rows["10"]["score"] > rows["13"]["score"]                              # named building before a house
    bulk = {r["company_no"]: r for r in ctx.db.all("SELECT * FROM ch_bulk WHERE company_no IN ('11','12')")}
    assert bulk["11"]["care_of"] == "BIRCH BLOCK MANAGEMENT LTD" and bulk["11"]["sic"] == "98000"
    agents.refresh(ctx, force=True)                                               # the existing path counts it
    assert ctx.db.scalar("SELECT blocks FROM ch_agents WHERE key='birch block management'") == 1
    # at the agent's office but NOT care of it at Companies House: never counted in 'Companies House lists N block
    # companies with you as managing agent' (that line must stay true) - its agent is looked up instead
    assert "12" not in bulk and rows["12"]["via"].startswith("agent office")
    assert ctx.db.scalar("SELECT blocks FROM ch_agents WHERE key='oak block management'") == 3
    # every query asks for active companies only, 500 a page
    assert all(c["company_status"] == "active" and c["size"] == "500" for c in st["calls"])
    assert any(c.get("company_name_includes") == "rtm" for c in st["calls"])
    # the round is finished: the next run asks Companies House nothing until rescan_days have passed
    n = len(st["calls"])
    assert rmc_self.scan(ctx, big_store(ctx))["requests"] == 0 and len(st["calls"]) == n


def test_scan_is_bounded_per_run_and_goes_on_next_run(ch):
    ctx, st = ch
    out = rmc_self.scan(ctx, Store(ctx), max_requests=3)
    assert out["requests"] == 3 and not out.get("finished")
    state = json.loads(ctx.db.kv_get("rmc_self_scan"))
    assert state["i"] == 3
    rmc_self.scan(ctx, Store(ctx), max_requests=2)
    assert json.loads(ctx.db.kv_get("rmc_self_scan"))["i"] == 5 and len(st["calls"]) == 5


def test_shared_office_is_marked(known):
    ctx = known
    rmc_self.ensure_table(ctx)
    for i, n in enumerate(("ASH COURT LIMITED", "BAY HOUSE LIMITED", "CEDAR LODGE LIMITED")):
        rmc_self._record(ctx, rmc_self.classify(ctx, item(f"S{i}", n, "E1 6AN", address_line_1="1 Commercial St")), "r")
    assert rmc_self.mark_shared(ctx) == 3
    assert {r["office"] for r in _rows(ctx).values()} == {"shared"}


# ---------------------------------------------------------------- the block's own website
@pytest.fixture
def table(known, monkeypatch):
    ctx = known
    rmc_self.ensure_table(ctx)
    for it in (item("10", "ARCHER COURT MANAGEMENT COMPANY LIMITED", "NW3 1AA", address_line_1="Flat 3 Archer Court"),
               item("13", "12 GEOFFREY ROAD RESIDENTS COMPANY LIMITED", "SE4 1NT", address_line_1="12 Geoffrey Road"),
               item("15", "BRAMBLE COURT RTM COMPANY LIMITED", "N4 2AA", address_line_1="Flat 1 Bramble Court"),
               item("16", "HAZEL HOUSE MANAGEMENT LIMITED", "N5 1AA", address_line_1="Flat 2 Hazel House"),
               item("12", "WILLOW LODGE MANAGEMENT LIMITED", "SW1V 1PX", address_line_1="84 Eccleston Square")):
        rmc_self._record(ctx, rmc_self.classify(ctx, it), "r")
    seen = {"calls": []}

    def fake_many(c, items, workers=8, candidates_for=None):
        seen["calls"].append(([i[0] for i in items], candidates_for))
        sites = {"ARCHER COURT MANAGEMENT COMPANY LIMITED": guess.Guess("https://archercourt.co.uk/", 2, 1.0, "names the firm",
                                                                        {"wordpress": True, "cf7": True}, "company_no"),
                 "BRAMBLE COURT RTM COMPANY LIMITED": guess.Guess("https://bramblecourt.org.uk/", 1, 1.0, "names the firm",
                                                                  {"captcha": True}, "postcode")}
        return [sites.get(i[0], guess.Guess(None, 3, 1.0, "no site names the firm")) for i in items]
    monkeypatch.setattr(rmc_self.guess, "guess_many", fake_many)
    return ctx, seen


def test_own_website_lookups_add_firms_for_the_checker(table):
    ctx, seen = table
    ids, stats = rmc_self.discover(ctx, Store(ctx), 50)
    assert len(ids) == 1 and stats["looked_up"] == 4 and stats["captcha"] == 1
    names, cand = seen["calls"][0]
    assert cand is rmc_self.block_candidates
    assert names[0] == "BRAMBLE COURT RTM COMPANY LIMITED"                        # RTM + named building first
    assert "WILLOW LODGE MANAGEMENT LIMITED" not in names                         # agent-run: the agent is the lead
    f = ctx.db.one("SELECT * FROM firms WHERE id=?", (ids[0],))
    assert (f["name"], f["source"], f["segment"], f["firm_type"], f["company_no"], f["status"]) == (
        "ARCHER COURT MANAGEMENT COMPANY LIMITED", "rmc_self", "core", rmc_self.FIRM_TYPE, "00000010", "found")
    assert json.loads(f["corporate_evidence"])["proof"] == "company_no"
    rows = _rows(ctx)
    assert rows["10"]["firm_id"] == ids[0] and rows["10"]["state"] == "done"
    assert rows["13"]["result"] == "no website of its own found"
    assert rows["15"]["result"] == "own website loads a CAPTCHA everywhere"
    assert rows["12"]["state"] == "agent"
    assert rmc_self.discover(ctx, Store(ctx), 50)[1]["looked_up"] == 0           # each block once


def test_daily_cap_and_switch(table):
    ctx, seen = table
    ctx.tunables.set(["finder", "rmc_self"], {"enabled": True, "lookups_per_day": 2}, "test")
    _, stats = rmc_self.discover(ctx, Store(ctx), 50)
    assert stats["looked_up"] == 2 and stats["cap"] == "daily lookups used"
    assert rmc_self.lookups_left(ctx) == 0
    ctx.tunables.set(["finder", "rmc_self"], {"enabled": False}, "test")
    assert rmc_self.run(ctx) == {"enabled": False}
    assert len(seen["calls"]) == 1


def test_live_config_has_the_switch_and_cap(ctx):
    c = rmc_self.cfg(ctx)
    assert c["enabled"] is True and c["scan_requests_per_run"] == 40
    assert c["lookups_per_day"] == 200          # v21 (BLOCKLINE): live 2,153 lookups -> 1 form-capable; a small trial
    import collections.abc
    assert isinstance(ctx.tunables.get("finder", "rmc_self"), collections.abc.Mapping)


# ---------------------------------------------------------------- read-only report / measure / allowlist
def test_report_is_read_only(table, tmp_path):
    ctx, _ = table
    rmc_self.discover(ctx, Store(ctx), 50)
    from leadbot.audit import RODB
    ctx.db.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    text = rmc_self.report(RODB(ctx.settings.db_path))
    assert "Block companies in our area (London + ~1 h): 5" in text
    assert "registered at the block itself" in text and "the AGENT is the lead" in text
    assert "Own-website lookups: 4 done, 2 websites proved" in text
    assert "No website of their own" in text and "Firms added: found 1" in text


def test_measure_counts_in_memory_and_samples(known):
    ctx = known
    before = ctx.db.scalar("SELECT COUNT(*) FROM ch_bulk")
    items = [item("10", "ARCHER COURT MANAGEMENT COMPANY LIMITED", "NW3 1AA", address_line_1="Flat 3 Archer Court"),
             item("11", "ELM COURT RTM COMPANY LIMITED", "N1 1AA", care_of="C/O BIRCH BLOCK MANAGEMENT LTD"),
             item("13", "12 GEOFFREY ROAD RESIDENTS COMPANY LIMITED", "SE4 1NT", address_line_1="12 Geoffrey Road")]
    gets = []

    def get(params):
        gets.append(params)
        return {"items": items if len(gets) == 1 else [], "hits": 3}

    def look(client, ua, name, no, pc, **kw):
        assert kw["candidates_for"] is rmc_self.block_candidates
        return guess.Guess("https://archercourt.co.uk/" if "ARCHER" in name else None, 1, 0.1, "x", {}, "company_no")
    lines = []
    res = rmc_self.measure(ctx, get, pages=4, sample=5, look=look, out=lines.append, pause_s=0)
    assert len(gets) == 4 and res["blocks"] == 3 and res["office"] == {"block": 2, "agent": 1}
    assert res["sample"]["looked"] == 2 and res["sample"]["found"] == 1
    assert res["estimate"]["blocks"] > 0 and any("reachable only by post" in ln for ln in lines)
    # the same companies in another kind of slice (RTM names under 98000) still count for that kind's estimate
    gets.clear()
    res = rmc_self.measure(ctx, lambda p: (gets.append(p) or {"items": items, "hits": 3}), pages=4, out=lines.append,
                           pause_s=0)
    assert res["blocks"] == 3 and all(g["blocks"] == 3 * g["read"] for g in res["groups"].values())
    assert ctx.db.scalar("SELECT COUNT(*) FROM ch_bulk") == before                # nothing stored
    assert ctx.db.one("SELECT 1 FROM sqlite_master WHERE name='rmc_self'") is None
    assert any("1 proved" in ln for ln in lines)


def test_diagnostics_allowlist():
    p = Path(__file__).resolve().parent.parent / "deploy" / "updater" / "core.py"
    spec = importlib.util.spec_from_file_location("upd_core_block1", p)
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core_block1"] = core
    spec.loader.exec_module(core)
    cmds = core.parse_request("leadbot finder.rmc_self --report\nleadbot finder.rmc_self --measure --pages 20 --sample 40")
    assert [c.args for c in cmds] == [["finder.rmc_self", "--report"],
                                      ["finder.rmc_self", "--measure", "--pages", "20", "--sample", "40"]]
    for bad in ("leadbot finder.rmc_self --run", "leadbot finder.rmc_self --pages 41",
                "leadbot finder.rmc_self --sample 61", "leadbot finder.rmc_self --db /x"):
        with pytest.raises(core.RequestRejected):
            core.parse_request(bad)


def test_job_is_scheduled_in_the_find_lane():
    from leadbot import main
    src = Path(main.__file__).read_text()
    assert 'Job("rmc_self", job_rmc_self, every=timedelta(hours=1), lane="find")' in src
    assert "finder.rmc_self" in main.PREIMPORT and "checker.blocks" in main.PREIMPORT


def test_agents_of_blocks_not_listed_care_of_them_are_looked_up_once(table, monkeypatch):
    ctx, seen = table
    rmc_self.mark_agent_from_site(ctx, "10", "ARCHER COURT MANAGEMENT COMPANY LIMITED", "NW3 1AA", "London",
                                  "PINEWOOD BLOCK MANAGEMENT LTD")
    ctx.db.kv_set("ch_agent:oak block management", "1")                         # 12's agent: already looked up
    monkeypatch.setattr(rmc_self.guess, "guess_many", lambda c, items, workers=8, candidates_for=None: [
        guess.Guess("https://pinewoodblocks.co.uk/", 1, 0.5, "names the firm", {"cf7": True}, "name")
        if i[0].startswith("PINEWOOD") else guess.Guess(None, 1, 0.5, "no site") for i in items])
    st = rmc_self.agent_leads(ctx, Store(ctx))
    assert st == {"agents_looked_up": 1, "agents_added": 1, "agents_known": 1}
    f = ctx.db.one("SELECT * FROM firms WHERE source='rmc_agent'")
    assert (f["name"], f["firm_type"], f["segment"]) == ("PINEWOOD BLOCK MANAGEMENT LTD", rmc_self.AGENT_TYPE, "core")
    rows = _rows(ctx)
    assert rows["10"]["state"] == rows["12"]["state"] == "agent_done" and rows["10"]["firm_id"] == f["id"]
    assert ctx.db.kv_get("ch_agent:pinewood block management")                  # the agent path won't repeat it
    assert rmc_self.agent_leads(ctx, Store(ctx)) == {"agents_looked_up": 0, "agents_added": 0, "agents_known": 0}
    assert ctx.db.one("SELECT 1 FROM sqlite_master WHERE name='ch_bulk'") is None or \
        ctx.db.one("SELECT 1 FROM ch_bulk WHERE company_no='10'") is None         # never counted as CH care-of
