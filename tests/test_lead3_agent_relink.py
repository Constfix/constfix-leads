"""LEAD3 16 Dec (research R2 card A1): lost managing agents of 3+ residents' block companies.

Live (diag lead3-r-1): 212 agents with 3+ block companies were looked up, only 56 are linked to a firm; some of the
others ARE firms (Neil Douglas Block Management 131 blocks, Common Ground 125: verified form leads with the same
company number), the rest never got a website. finder/agent_relink.py links each one to a firm we have (company
number / website / name + office postcode - never a name alone, never an excluded name), else looks its website up
ONCE with the normal free finder (proof: company number or the office postcode its block companies are registered
at), at most finder.agent_relink_per_day lookups a day, into the normal checker as source 'agent_relink'."""
import json
from datetime import datetime

import pytest

from leadbot.finder import agent_relink as R
from leadbot.finder import agents, ch_bulk, guess
from leadbot.finder.store import Store
from tests.test_finder_leads import day  # noqa: F401  fixture


def rmcs(ctx, agent, n, postcode, prefix=None):
    for i in range(n):
        no = f"{prefix or agent[:3].upper()}{i:04d}"
        ctx.db.execute("INSERT INTO ch_bulk(company_no, name, name_norm, sic, segment, postcode, area, care_of, "
                       "incorporated, score, state, snapshot) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                       (no, f"{i} {agent[:5]} COURT RTM LTD", f"{i} court rtm", "98000", "core", postcode,
                        postcode[:2].rstrip("0123456789"), agent, "2012-01-01", 3, "done", "2026-12-01"))


def company(ctx, no, name, postcode, town="LONDON", sic="68320"):
    ctx.db.execute("INSERT INTO ch_bulk(company_no, name, name_norm, sic, segment, postcode, area, post_town, "
                   "incorporated, score, state, snapshot) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                   (no, name, agents.akey(name), sic, "core", postcode, postcode[:2], town, "2010-01-01", 3, "done",
                    "2026-12-01"))


def agent(ctx, label, blocks, state="done", site=None):
    agents.ensure_table(ctx)
    ctx.db.execute("INSERT INTO ch_agents(key, label, blocks, state, site, areas) VALUES (?,?,?,?,?,?)",
                   (agents.akey(label), label, blocks, state, site, json.dumps(["N"])))
    return agents.akey(label)


def firm(ctx, name, domain, status="verified", channel="form", company_no=None, postcode=None):
    cur = ctx.db.execute("INSERT INTO firms(name, domain, website, source, status, channel, company_no, postcode) "
                         "VALUES (?,?,?,?,?,?,?,?)", (name, domain, f"https://{domain}/", "directory:tpo", status,
                                                      channel, company_no, postcode))
    return cur.lastrowid


@pytest.fixture
def web(monkeypatch):
    """The website finder, faked: name -> site; records what it was asked."""
    sites, calls = {}, []

    def fake_guess(client, ua, name, no=None, postcode=None, alt_names=(), **kw):
        calls.append({"name": name, "no": no, "postcode": postcode, "alts": tuple(alt_names)})
        s = sites.get(name)
        return guess.Guess(s, 1, 0.1, "names the firm" if s else "no site names the firm", {}, "postcode" if s else None)
    monkeypatch.setattr(guess, "guess", fake_guess)
    return sites, calls


def relink(ctx, n=50):
    ctx.db.kv_set("agent_relink_at", "")
    return R.run(ctx, Store(ctx), n, 4)


def test_unlinked_firm_is_linked_by_company_number_without_a_lookup(day, web):
    ctx = day
    rmcs(ctx, "NEIL DOUGLAS BLOCK MANAGEMENT LIMITED PORTLAND HOUSE", 5, "LU7 9GU")
    company(ctx, "07283365", "NEIL DOUGLAS BLOCK MANAGEMENT LIMITED", "LU7 9GU", "LEIGHTON BUZZARD")
    key = agent(ctx, "NEIL DOUGLAS BLOCK MANAGEMENT LIMITED", 131)
    fid = firm(ctx, "Neil Douglas", "neildouglas.co.uk", company_no="7283365")     # its number, written short
    assert relink(ctx) == [] and web[1] == []                                     # no lookup needed
    a = ctx.db.one("SELECT firm_id, relink FROM ch_agents WHERE key=?", (key,))
    assert (a["firm_id"], a["relink"]) == (fid, "linked: company number")         # old: never linked
    ev = ctx.db.one("SELECT firm_id, data FROM events WHERE type='agent_relinked'")
    assert ev["firm_id"] == fid and json.loads(ev["data"])["blocks"] == 131
    # linked -> the block boost now applies to the verified firm (agents.boost_verified)
    ctx.db.execute("UPDATE firms SET score=0.5, checked_at='2026-12-16 09:00:00' WHERE id=?", (fid,))
    assert agents.boost_verified(ctx) == 1
    assert ctx.db.scalar("SELECT score FROM firms WHERE id=?", (fid,)) > 0.5


def test_name_needs_the_office_postcode_and_never_links_an_excluded_name(day, web):
    ctx = day
    rmcs(ctx, "SORRELL", 9, "N1 7GU", prefix="SOR")
    rmcs(ctx, "STREETS", 18, "E1 6AN", prefix="STR")
    rmcs(ctx, "MANAGED PARTNERSHIP", 3, "SW1A 1AA", prefix="MAN")
    s = agent(ctx, "SORRELL", 9)
    st = agent(ctx, "STREETS", 18)
    m = agent(ctx, "MANAGED PARTNERSHIP", 3)
    f_sorrell = firm(ctx, "Sorrell (HVG Sorrell)", "sorrell-example.co.uk", "verified", "email", postcode="N1 7GU")
    firm(ctx, "Streets Ahead", "streetsahead-example.co.uk", "rejected", None, postcode="SE5 9ZZ")   # another firm
    firm(ctx, "Managed Partnerships", "managed-example.co.uk", "rejected", None, postcode="SW1A 1AA")
    ctx.db.suppress("name", "Managed Partnerships", "client", "test")      # (importer.NEVER_COLD_NAMES has it too)
    relink(ctx)
    rows = {r["key"]: r for r in ctx.db.all("SELECT * FROM ch_agents")}
    assert (rows[s]["firm_id"], rows[s]["relink"]) == (f_sorrell, "linked: name + postcode")
    assert rows[st]["firm_id"] is None                     # 'Streets Ahead' is not STREETS: name alone never links
    assert rows[m]["firm_id"] is None and rows[m]["relink"] == "skip: excluded name"
    assert [c["name"] for c in web[1]] == ["STREETS"]      # the lost one gets its one website lookup


def test_lost_agent_gets_one_lookup_with_office_postcode_proof_into_the_checker(day, web):
    ctx = day
    ctx.settings.companies_house_key = None
    rmcs(ctx, "CHANEYS LIMITED ROOM 4", 143, "RG1 1AA", prefix="CHA")
    rmcs(ctx, "STERLING ESTATES MANAGEMENT", 43, "HA7 4AR", prefix="STE")
    company(ctx, "05424444", "STERLING ESTATES MANAGEMENT LIMITED", "WC2H 9JQ")          # an accountant's address
    company(ctx, "07399899", "STERLING ESTATES MANAGEMENT LTD", "HA7 4AR", "STANMORE")   # at the office
    ch = agent(ctx, "CHANEYS LIMITED", 143)
    sem = agent(ctx, "STERLING ESTATES MANAGEMENT", 43)
    web[0]["CHANEYS LIMITED"] = "https://www.chaneys-example.co.uk/"
    ids = relink(ctx)
    asked = {c["name"]: c for c in web[1]}
    assert asked["CHANEYS LIMITED"]["postcode"] == "RG1 1AA" and asked["CHANEYS LIMITED"]["no"] is None
    st = asked["STERLING ESTATES MANAGEMENT LTD"]                  # its own register row at the office
    assert (st["no"], st["postcode"]) == ("07399899", "HA7 4AR") and st["alts"] == ()     # same name: no alias
    assert len(ids) == 1
    f = ctx.db.one("SELECT * FROM firms WHERE id=?", (ids[0],))
    assert (f["source"], f["segment"], f["status"]) == ("agent_relink", "core", "found")
    assert f["firm_type"] == "managing agent (143 block companies care of it)"     # the checker's agent proof reads it
    rows = {r["key"]: r for r in ctx.db.all("SELECT * FROM ch_agents")}
    assert (rows[ch]["firm_id"], rows[ch]["relink"]) == (ids[0], "found")
    assert rows[sem]["firm_id"] is None and rows[sem]["relink"].startswith("looked: no site")
    web[1].clear()
    assert relink(ctx) == [] and web[1] == []                       # once: never looked up again


def test_not_agents_skipped_and_daily_allowance(day, web):
    ctx = day
    ctx.settings.companies_house_key = None
    ctx.tunables.set(["finder", "agent_relink_per_day"], 2, "test")
    for i, label in enumerate(["BISHOP & SEWELL LLP", "PA REGISTRARS LTD", "ALPHA BLOCK MANAGEMENT", "BETA ESTATES",
                               "GAMMA PROPERTY MANAGEMENT", "DELTA LETTINGS"]):
        rmcs(ctx, label, 10 - i, f"N{i} 1AA", prefix=f"X{i}")
        agent(ctx, label, 10 - i)
    agent(ctx, "TWO BLOCKS ESTATES", 2)                                           # under 3 blocks: not this pass
    agent(ctx, "QUEUED BLOCK MANAGEMENT", 9, state="new")                         # the normal agent lookup has it
    relink(ctx)
    assert [c["name"] for c in web[1]] == ["ALPHA BLOCK MANAGEMENT", "BETA ESTATES"]
    skip = {r["label"]: r["relink"] for r in ctx.db.all("SELECT label, relink FROM ch_agents")}
    assert skip["BISHOP & SEWELL LLP"].startswith("skip: not a managing agent")
    assert skip["PA REGISTRARS LTD"].startswith("skip: not a managing agent")
    assert skip["GAMMA PROPERTY MANAGEMENT"] is None and skip["TWO BLOCKS ESTATES"] is None
    relink(ctx)
    assert len(web[1]) == 2                                                       # nothing more today
    tz = ctx.now().tzinfo
    ctx.now = lambda: datetime(2026, 12, 17, 10, 0, tzinfo=tz)
    relink(ctx)
    assert [c["name"] for c in web[1][2:]] == ["GAMMA PROPERTY MANAGEMENT", "DELTA LETTINGS"]
    ctx.tunables.set(["finder", "agent_relink_per_day"], 0, "test")               # 0 = off
    agent(ctx, "EPSILON ESTATES", 12)
    rmcs(ctx, "EPSILON ESTATES", 12, "N9 1AA", prefix="EPS")
    relink(ctx)
    assert len(web[1]) == 4


def test_bulk_discovery_runs_the_relink(day, web, monkeypatch):
    ctx = day
    ctx.settings.companies_house_key = None
    monkeypatch.setattr(agents, "discover", lambda *a, **k: [])
    ctx.db.kv_set("ch_bulk_job_at", "9999-12-31")
    rmcs(ctx, "COMMON GROUND ESTATE & PROPERTY MANAGEMENT LTD", 6, "RG9 1AT", prefix="COM")
    company(ctx, "07169211", "COMMON GROUND ESTATE & PROPERTY MANAGEMENT LTD", "RG9 1AT", "HENLEY-ON-THAMES")
    key = agent(ctx, "COMMON GROUND ESTATE & PROPERTY MANAGEMENT LTD", 125)
    fid = firm(ctx, "Common Ground", "commonground-example.co.uk", company_no="07169211")
    ch_bulk.discover(ctx, Store(ctx), 10)
    assert ctx.db.scalar("SELECT firm_id FROM ch_agents WHERE key=?", (key,)) == fid


def test_read_only_report_and_allowlist(day, web):
    ctx = day
    rmcs(ctx, "NEIL DOUGLAS BLOCK MANAGEMENT LIMITED", 5, "LU7 9GU")
    company(ctx, "07283365", "NEIL DOUGLAS BLOCK MANAGEMENT LIMITED", "LU7 9GU")
    agent(ctx, "NEIL DOUGLAS BLOCK MANAGEMENT LIMITED", 131)
    firm(ctx, "Neil Douglas", "neildouglas.co.uk", company_no="07283365")
    agent(ctx, "CHANEYS LIMITED", 143)
    agent(ctx, "BISHOP & SEWELL LLP", 25)
    before = ctx.db.scalar("SELECT COUNT(*) FROM events")
    text = "\n".join(R.report_lines(ctx.db))
    assert "Lost (looked up before, no firm, not handled yet): 3 agents" in text
    assert "link to a firm we have (free): 1 - company number 1" in text
    assert "website look-up: 1" in text and "skip: 1" in text
    assert ctx.db.scalar("SELECT COUNT(*) FROM events") == before and web[1] == []
    assert ctx.db.scalar("SELECT COUNT(*) FROM ch_agents WHERE firm_id IS NOT NULL") == 0   # nothing changed
    from leadbot.audit import RODB                                 # as live: the database opened read-only
    assert "\n".join(R.report_lines(RODB(ctx.settings.db_path))) == text
    from deploy.updater import core
    assert core.parse_request("leadbot finder.agent_relink --report --top 40")


def test_close_to_an_excluded_name_or_domain_is_never_looked_up(day, web):
    """Real lost agents (live 16 Dec) next to Ray's exclusions (data/seed): 'Blue Crystal Property Management' and
    'Oakhill Residential Management' are excluded by name, Axe / Strangford / Parkgate-Aspen only by domain."""
    ctx = day
    ctx.settings.companies_house_key = None
    for i, (label, n) in enumerate([("BLUE CRYSTAL RESIDENTIAL LTD", 8), ("OAKHILL RESIDENTIAL LIMITED", 3),
                                    ("AXE BLOCK MANAGEMENT LTD", 83), ("STRANGFORD MANAGEMENT LTD", 6),
                                    ("PARKGATE ASPEN", 4), ("XEINADIN SOUTH ESSEX LTD", 6),
                                    ("ALLAN G HILL & PARTNERS", 3)]):
        rmcs(ctx, label, n, f"W{i} 1AA", prefix=f"Y{i}")
        agent(ctx, label, n)
    relink(ctx)
    why = {r["label"]: r["relink"] for r in ctx.db.all("SELECT label, relink FROM ch_agents")}
    assert why["BLUE CRYSTAL RESIDENTIAL LTD"] == "skip: excluded name (blue crystal property management)"
    assert why["OAKHILL RESIDENTIAL LIMITED"].startswith("skip: excluded name")
    assert why["AXE BLOCK MANAGEMENT LTD"].startswith("skip: excluded domain")
    assert why["STRANGFORD MANAGEMENT LTD"].startswith("skip: excluded domain")
    assert why["PARKGATE ASPEN"].startswith("skip: excluded domain")
    # a place word ('Essex Block Management' is excluded) or '& Partners' alone never blocks another firm
    assert sorted(c["name"] for c in web[1]) == ["ALLAN G HILL & PARTNERS", "XEINADIN SOUTH ESSEX LTD"]


def test_companies_house_search_links_only_the_same_firm(day, web, monkeypatch):
    from leadbot.finder import gap
    ctx = day
    found = {"CHANEYS LIMITED": {"name": "CHANEYS LIMITED", "no": "09999999", "postcode": "RG2 6UB"},
             "BROWNE & CO": {"name": "BROWNE & CO (HOLDINGS) LIMITED", "no": "01234567", "postcode": "CM1 1AA"}}
    monkeypatch.setattr(gap, "agent_company", lambda ctx, store, label: found.get(label, {}))
    rmcs(ctx, "CHANEYS LIMITED", 5, "RG2 6UB", prefix="CHA")
    rmcs(ctx, "BROWNE & CO", 5, "CM1 1AA", prefix="BRO")
    ch, br = agent(ctx, "CHANEYS LIMITED", 143), agent(ctx, "BROWNE & CO", 22)
    f_ch = firm(ctx, "Chaneys Ltd", "chaneys-example.co.uk", company_no="09999999")
    firm(ctx, "Smith Lettings", "smith-example.co.uk", company_no="01234567")         # the search hit someone else
    relink(ctx)
    rows = {r["key"]: r for r in ctx.db.all("SELECT * FROM ch_agents")}
    assert (rows[ch]["firm_id"], rows[ch]["relink"]) == (f_ch, "linked: company number (Companies House search)")
    assert rows[br]["firm_id"] is None
    assert rows[br]["relink"] == "skip: its company number belongs to another firm we have"
    assert web[1] == []
