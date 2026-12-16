"""IMP6 (16 Dec): weekly new residents' block companies -> their managing agent (care-of line, company profile,
firm-named address line or a shared registered-office postcode) -> a 'new block' boost for that agent."""
import json

import httpx
import pytest

from leadbot.finder import agents, new_blocks, priority
from tests.test_finder_leads import day, rmc  # noqa: F401  fixtures
from tests.test_finder_supply import mock


def item(no, name, pc, sic="98000", inc="2026-12-10", **addr):
    return {"company_name": name, "company_number": no, "company_status": "active", "date_of_creation": inc,
            "company_type": "ltd", "sic_codes": [sic],
            "registered_office_address": {"postal_code": pc, "locality": "London", **addr}}


SIC_ITEMS = [
    item("17000001", "3 ROSE COURT RTM COMPANY LIMITED", "N1 1AA", care_of="ACME BLOCK MANAGEMENT LTD THOMAS HOUSE",
         address_line_1="2 Low St"),                                                       # care-of in the result
    item("17000002", "1 ELM HOUSE MANAGEMENT LIMITED", "E8 1AA", address_line_1="Suite 4"),  # care-of in the profile
    item("17000003", "WILLOW LODGE MANAGEMENT LIMITED", "SW1V 1PX", address_line_1="84 Eccleston Square"),  # postcode
    item("17000004", "9 ASH MANSIONS LIMITED", "W2 1AA", care_of="GLENN REYNOLDS"),       # a person: never the agent
    item("17000005", "BEECH COURT RTM LIMITED", "SE1 1AA", care_of="ELCO ACCOUNTING"),    # an accountant
    item("17000006", "NORTHERN COURT RTM LIMITED", "M1 1AA", care_of="ACME BLOCK MANAGEMENT LTD"),  # not our area
    item("17000007", "15 PARK ROAD LIMITED", "E1 1AA",
         address_line_1="Pine Estates Ltd, 12 High Street"),                                # the address line is a firm
]
NAME_ITEMS = [   # names that say block company, whatever the SIC
    item("17000008", "PARKVIEW RTM COMPANY LIMITED", "N4 1AA", sic="68320", care_of="C/O ACME BLOCK MANAGEMENT LTD"),
    item("17000009", "ZED LETTINGS LIMITED", "N4 1AB", sic="68310", care_of="ACME BLOCK MANAGEMENT LTD"),  # an agent
]
PROFILES = {
    "17000002": {"registered_office_address": {"care_of": "C/O BIRCH ESTATES LIMITED SUITE 4", "postal_code": "E8 1AA"}},
    "17000003": {"registered_office_address": {"address_line_1": "84 Eccleston Square", "postal_code": "SW1V 1PX"}},
    "17000007": {"registered_office_address": {"address_line_1": "Pine Estates Ltd, 12 High Street",
                                               "postal_code": "E1 1AA"}},
}


@pytest.fixture
def ch(day, monkeypatch):
    ctx = day
    ctx.settings.companies_house_key = "k"
    monkeypatch.setattr(new_blocks, "DELAY", 0)
    st = {"calls": [], "status": 200}

    def handler(req):
        p = dict(req.url.params)
        st["calls"].append((req.url.path, p))
        if st["status"] != 200:
            return httpx.Response(st["status"], json={})
        if req.url.path == "/advanced-search/companies":
            assert p["incorporated_from"] == "2026-12-02" and p["incorporated_to"] == "2026-12-16"
            if p.get("sic_codes") == "98000":
                return httpx.Response(200, json={"items": SIC_ITEMS})
            if p.get("company_name_includes") == "rtm":
                return httpx.Response(200, json={"items": NAME_ITEMS})
            return httpx.Response(200, json={"items": []})
        if req.url.path.startswith("/company/"):
            no = req.url.path.rsplit("/", 1)[1]
            return httpx.Response(200, json=PROFILES[no]) if no in PROFILES else httpx.Response(404, json={})
        return httpx.Response(404, json={})
    mock(ctx, handler)
    for i in range(3):          # three older block companies at SW1V 1PX, all care of one agent
        rmc(ctx, f"O{i}", f"{i} OAK COURT LTD", "OAK BLOCK MANAGEMENT LTD", area="SW")
        ctx.db.execute("UPDATE ch_bulk SET postcode='SW1V 1PX' WHERE company_no=?", (f"O{i}",))
    agents.refresh(ctx, force=True)
    return ctx, st


def nb(ctx):
    return {r["company_no"]: r for r in ctx.db.all("SELECT * FROM new_blocks")}


def test_block_companies_are_recognised():
    assert new_blocks.is_block_company("3 ROSE COURT RTM COMPANY LIMITED")
    assert new_blocks.is_block_company("14 ALBERT ROAD FREEHOLD LIMITED")
    assert new_blocks.is_block_company("KINGS COURT RESIDENTS ASSOCIATION LIMITED")
    assert new_blocks.is_block_company("ELM HOUSE MANAGEMENT COMPANY LIMITED")
    assert new_blocks.is_block_company("ANY NAME LTD", ["98000"])
    assert not new_blocks.is_block_company("ACME BLOCK MANAGEMENT LTD")
    assert not new_blocks.is_block_company("ZED LETTINGS LIMITED")
    assert new_blocks.looks_like_person("GLENN REYNOLDS") and new_blocks.looks_like_person("MR. PETER J HAZZARD")
    assert not new_blocks.looks_like_person("BIRCH ESTATES LIMITED")


def test_weekly_scan_attributes_new_blocks_to_their_agents(ch):
    ctx, st = ch
    out = new_blocks.run(ctx)
    assert out["stopped"] is None
    rows = nb(ctx)
    assert "17000006" not in rows and "17000009" not in rows          # outside our areas / an agent, not a block
    assert (rows["17000001"]["agent_label"], rows["17000001"]["via"]) == ("ACME BLOCK MANAGEMENT LTD", "care_of")
    assert (rows["17000002"]["agent_label"], rows["17000002"]["via"]) == ("BIRCH ESTATES LIMITED", "care_of_profile")
    assert rows["17000003"]["agent_label"] == "OAK BLOCK MANAGEMENT LTD" and rows["17000003"]["via"].startswith("postcode")
    assert (rows["17000007"]["agent_label"], rows["17000007"]["via"]) == ("Pine Estates Ltd", "address_line")
    assert rows["17000008"]["agent_label"] == "ACME BLOCK MANAGEMENT LTD"   # name says RTM, SIC 68320
    assert rows["17000004"]["agent_key"] is None and rows["17000004"]["via"] == "looks like a person"
    assert rows["17000004"]["agent_label"] is None                    # the person's name is not stored as an agent
    assert rows["17000005"]["agent_key"] is None and "accountant" in rows["17000005"]["via"]
    assert out["attributed"] == 5 and out["agents"] == 4
    # profiles only for block companies whose search result had no care-of line
    prof = sorted(p.rsplit("/", 1)[1] for p, _ in st["calls"] if p.startswith("/company/"))
    assert prof == ["17000002", "17000003", "17000007"]
    # counted for the agents: fresh blocks first in the agent queue (after takeovers), with the evidence
    a = {r["key"]: r for r in ctx.db.all("SELECT * FROM ch_agents")}
    acme = a["acme block management"]
    assert acme["fresh_blocks"] == 2 and acme["new_blocks"] == 2
    assert {x[1] for x in json.loads(acme["fresh_names"])} == {"17000001", "17000008"}
    assert a["oak block management"]["fresh_blocks"] == 1 and a["oak block management"]["blocks"] == 4
    assert agents.queue(ctx, 10)[0]["key"] == "acme block management"
    assert agents.hints_of(acme)["new_block"][0] in ("3 ROSE COURT RTM COMPANY LIMITED", "PARKVIEW RTM COMPANY LIMITED")
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='new_blocks'"))
    assert ev["attributed"] == 5 and ev["skipped"] == {"looks like a person": 1,
                                                       "accountant / formation or office service": 1}
    # next week: the same companies are not looked at again (no profile calls)
    st["calls"].clear()
    again = new_blocks.run(ctx)
    assert again["new"] == 0 and not [c for c in st["calls"] if c[0].startswith("/company/")]
    assert "ACME BLOCK MANAGEMENT LTD" in new_blocks.report(ctx)


def test_fresh_block_boosts_a_verified_agent_and_signals_it(ch):
    ctx, _ = ch
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, score, checked_at, company_no) "
                        "VALUES ('Acme Block Management Ltd', 'acmeblocks.co.uk', 'https://acmeblocks.co.uk/', 'ch_bulk', "
                        "'verified', 1.0, '2026-12-15 10:00:00', '08123456')")
    rmc(ctx, "OLD1", "1 OLD COURT LTD", "ACME BLOCK MANAGEMENT LTD")
    ctx.db.execute("INSERT INTO ch_bulk(company_no, name, name_norm, sic, segment, state) VALUES ('08123456', "
                   "'ACME BLOCK MANAGEMENT LTD', 'acme block management', '68320', 'core', 'done')")   # its own row:
    # BLOCKLINE (lead 16 Dec): the agents job links an agent to a firm only by strict proof (here its company number)
    agents.refresh(ctx, force=True)
    assert ctx.db.scalar("SELECT firm_id FROM ch_agents WHERE key='acme block management'") == fid
    agents.boost_verified(ctx)
    before = ctx.db.scalar("SELECT score FROM firms WHERE id=?", (fid,))
    new_blocks.run(ctx)
    agents.boost_verified(ctx)
    after = ctx.db.scalar("SELECT score FROM firms WHERE id=?", (fid,))
    assert before == 1.151                                            # 1 block, nothing new
    import math
    assert abs(after - (1 + math.log10(1 + 3) / 2) * 1.5) < 0.002     # 3 blocks, x1.5: a block in the last 14 days
    sig = [json.loads(r["data"]) for r in ctx.db.all("SELECT data FROM events WHERE type='lead_signal' AND firm_id=?",
                                                     (fid,))]
    assert any(s["kind"] == "new_block" and s["blocks"][0]["no"] in ("17000001", "17000008") for s in sig)
    assert priority.found_priority(ctx, "ch_bulk", "core", {"new_block": ["X"]}, "bulk:98000 N") > \
        priority.found_priority(ctx, "ch_bulk", "core", {}, "bulk:98000 N")


def test_agent_without_a_website_gets_one_more_lookup(ch):
    ctx, _ = ch
    ctx.db.execute("UPDATE ch_agents SET state='done' WHERE key='oak block management'")
    new_blocks.run(ctx)
    assert ctx.db.scalar("SELECT state FROM ch_agents WHERE key='oak block management'") == "new"
    assert ctx.db.kv_get("ch_agent_retry:oak block management") == "open"


def test_fresh_wears_off_after_two_weeks(ch):
    ctx, _ = ch
    new_blocks.run(ctx)
    from datetime import datetime
    from leadbot.context import UK
    ctx.now = lambda: datetime(2027, 1, 5, 10, 0, tzinfo=UK)
    agents.refresh(ctx, force=True)
    assert ctx.db.scalar("SELECT MAX(fresh_blocks) FROM ch_agents") == 0
    assert ctx.db.scalar("SELECT COUNT(*) FROM new_blocks") == 7      # the evidence stays


def test_profile_budget_and_rate_limit_stop(ch, monkeypatch):
    ctx, st = ch
    monkeypatch.setattr(new_blocks, "MAX_PROFILES", 1)
    out = new_blocks.run(ctx)
    assert out["profiles"] == 1
    ctx.db.execute("DELETE FROM new_blocks")        # test only: run the scan again from scratch
    st["status"] = 429
    out = new_blocks.run(ctx)
    assert out["stopped"] == "Companies House 429" and out["new"] == 0
    ctx.settings.companies_house_key = None
    assert new_blocks.run(ctx)["seen"] == 0
