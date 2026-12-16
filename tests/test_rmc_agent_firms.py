"""R3 round 3 card B (lead 16 Dec): BLOCK1's scan found thousands of our-area block companies registered care of / at
a managing agent (live: 317 agents with 2+ of them), yet "Their agents added as firms: none" - rmc_self.agent_leads
went row by row, 40 an hour, and stopped at any agent name looked up before. Now rmc_self.agent_firms handles each
agent with 2+ such blocks ONCE: excluded / never-cold names and non-agents skipped, already a firm only by STRICT proof
(company number, or exactly its name at its office postcode - never a name alone), Companies House care-of agents left
to the agent path, the rest looked up (register row / one Companies House search, then the website finder with proof)
and added as source 'rmc_agent' within a daily cap. Never written into ch_bulk / ch_agents (the line stays CH's own)."""
import json

import pytest

from leadbot.finder import agents, guess, priority, rmc_self
from leadbot.finder.store import Store
from tests.test_lead3_agent_relink import web  # noqa: F401  (fixture: fake website finder)


def blocks(ctx, agent, n, postcode, via="address_line", prefix=None, state="agent"):
    rmc_self.ensure_table(ctx)
    pre = prefix or agent[:3].upper()
    for i in range(n):
        ctx.db.execute("INSERT INTO rmc_self(company_no, name, office, agent, via, postcode, area, state) VALUES "
                       "(?,?,'agent',?,?,?,?,?)", (f"{pre}{i:05d}", f"{i} {pre} COURT RTM LTD", agent, via, postcode,
                                                   postcode.split()[0][:2].rstrip("0123456789"), state))


def firm(ctx, name, domain, postcode=None, company_no=None):
    return ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, postcode, company_no) VALUES "
                         "(?,?,?,'test','verified',?,?)", (name, domain, f"https://{domain}/", postcode, company_no))


@pytest.fixture
def setup(ctx, web):
    sites, calls = web
    ctx.settings.companies_house_key = None                       # no Companies House search in this test
    ctx.tunables.get = (lambda *a, default=None, _o=ctx.tunables.get:   # the mechanism (live default 0: spent)
                        100 if a == ("finder", "rmc_agents_per_day") else _o(*a, default=default))
    blocks(ctx, "PINEWOOD BLOCK MANAGEMENT LTD 4 HIGH STREET", 3, "NW3 1AA")        # new to us -> looked up
    blocks(ctx, "SOLO BLOCKS LTD", 1, "E2 2AA")                                     # 1 block: not this pass
    blocks(ctx, "QUILLSTONE BLOCK MANAGEMENT", 4, "SW8 2LE", prefix="QST")           # excluded client
    ctx.db.suppress("name", "Quillstone Block Management", "excluded client", "test")
    blocks(ctx, "OAK BLOCK MANAGEMENT", 2, "N1 1AA", via="agent office (postcode, 3 block companies care of it)")
    agents.ensure_table(ctx)
    ctx.db.execute("INSERT INTO ch_agents(key, label, blocks, state) VALUES ('oak block management', "
                   "'OAK BLOCK MANAGEMENT', 3, 'new')")                              # CH care-of: agent path
    blocks(ctx, "MAPLE ESTATES LTD", 2, "SE1 1AA")
    maple = firm(ctx, "Maple Estates", "maple-estates.test", postcode="SE1 1AA")    # exactly its name, its office
    blocks(ctx, "BIRCH LETTINGS", 2, "E1 1AA")
    firm(ctx, "Birch Lettings", "birch.test", postcode="N7 7ZZ")                    # same name, elsewhere: not proof
    blocks(ctx, "SMITH ACCOUNTANTS", 2, "E3 3AA")                                   # not a managing agent
    blocks(ctx, "CEDAR MANAGEMENT", 3, "W5 5AA", via="care_of")                     # CH care-of rows: agent path
    sites["PINEWOOD BLOCK MANAGEMENT LTD"] = "https://pinewoodblocks.co.uk/"
    return ctx, sites, calls, maple


def rows(ctx, agent):
    return ctx.db.all("SELECT * FROM rmc_self WHERE agent=?", (agent,))


def test_each_agent_with_two_plus_blocks_once_strict_and_never_excluded(setup):
    ctx, sites, calls, maple = setup
    st = rmc_self.agent_firms(ctx, Store(ctx))
    assert st == {"agents": 6, "skip": 2, "known": 1, "agent_path": 1, "looked": 0, "looked_up": 2, "added": 1}
    assert sorted(c["name"] for c in calls) == ["BIRCH LETTINGS", "PINEWOOD BLOCK MANAGEMENT LTD"]   # 2 lookups
    pine = next(c for c in calls if c["name"].startswith("PINEWOOD"))
    assert pine["postcode"] == "NW3 1AA"                    # proof: the office postcode its blocks are registered at
    f = ctx.db.one("SELECT * FROM firms WHERE source='rmc_agent'")
    assert (f["name"], f["domain"], f["segment"]) == ("PINEWOOD BLOCK MANAGEMENT LTD", "pinewoodblocks.co.uk", "core")
    assert f["firm_type"] == "managing agent (runs 3 residents' block companies)"
    found = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='found' AND firm_id=?", (f["id"],)))
    assert found["site_hints"]["blocks"] == 3                # priority hint: blocks=n (found_priority)
    assert all(r["state"] == "agent_done" and r["firm_id"] == f["id"] for r in rows(ctx, "PINEWOOD BLOCK MANAGEMENT LTD 4 HIGH STREET"))
    assert all(r["state"] == "agent_done" and r["firm_id"] == maple for r in rows(ctx, "MAPLE ESTATES LTD"))
    assert all(r["state"] == "agent_done" and "excluded" in r["result"] for r in rows(ctx, "QUILLSTONE BLOCK MANAGEMENT"))
    assert all(r["state"] == "agent" for r in rows(ctx, "SOLO BLOCKS LTD"))          # left to agent_leads
    assert all(r["state"] == "agent" for r in rows(ctx, "CEDAR MANAGEMENT"))         # the agent path has them
    assert ctx.db.kv_get("ch_agent:pinewood block management")                         # the agent path won't repeat
    assert ctx.db.one("SELECT 1 FROM ch_agents WHERE key='pinewood block management'") is None   # never CH-counted
    assert rmc_self.agent_firms(ctx, Store(ctx))["agents"] == 0                        # once
    assert len(calls) == 2


def test_daily_cap(setup):
    ctx, sites, calls, _ = setup
    ctx.tunables.get = (lambda *a, default=None, _o=ctx.tunables.get:
                        0 if a == ("finder", "rmc_agents_per_day") else _o(*a, default=default))
    st = rmc_self.agent_firms(ctx, Store(ctx))
    assert st["looked_up"] == 0 and st["waiting"] == 2 and not calls
    assert all(r["state"] == "agent" for r in rows(ctx, "PINEWOOD BLOCK MANAGEMENT LTD 4 HIGH STREET"))   # next day


def test_report_says_how_many_are_new_to_us(setup):
    ctx, *_ = setup
    from leadbot.audit import RODB
    ctx.db.insert("INSERT INTO firms(name, domain, source, status, firm_type) VALUES ('Old Path Agent Ltd', "
                  "'oldpath.test', 'rmc_agent', 'rejected', ?)", (rmc_self.AGENT_TYPE,))   # agent_leads' firm: not card B
    text = "\n".join(rmc_self.agent_firms_report(RODB(ctx.settings.db_path)))
    assert "2+ in our area: 7" in text and "new to us (a website lookup next): 2" in text
    assert "agent_path 2" in text and "known 1" in text and "skip: excluded name 1" in text
    rmc_self.agent_firms(ctx, Store(ctx))
    after = "\n".join(rmc_self.agent_firms_report(RODB(ctx.settings.db_path)))
    assert "new to us (a website lookup next): 0" in after and "added as firms (source rmc_agent, card B): 1" in after
    assert "Agents of agent-run blocks" in rmc_self.report(RODB(ctx.settings.db_path))


def test_run_calls_the_pass_and_priority_base():
    import inspect
    assert "agent_firms(ctx, store" in inspect.getsource(rmc_self.run)
    # release 6: R3 card C raised agent_relink to 0.55; card B's agents (rmc_agent) stay above it at 0.6
    assert priority.SOURCE_BASE["rmc_agent"] == 0.6 > priority.SOURCE_BASE["agent_relink"]


def test_card_b_is_spent_live_its_lookups_went_to_the_lost_agents(ctx, web):
    """Lead 16 Dec: live first run 26 lookups -> 1 firm, rejected (registered-office service). Code default 0 now:
    new agent groups are still sorted (excluded / known / agent path), none is looked up; the agent path's lost-agent
    lookups get the 26 (agent_relink.PER_DAY 25 -> 51)."""
    from leadbot.finder import agent_relink
    sites, calls = web
    ctx.settings.companies_house_key = None
    assert rmc_self.AGENT_LOOKUPS_PER_DAY == 0 and rmc_self._agent_cap(ctx) == 0
    assert agent_relink.PER_DAY == 51 and agent_relink.per_day(ctx) == 51
    blocks(ctx, "PINEWOOD BLOCK MANAGEMENT LTD", 3, "NW3 1AA")
    blocks(ctx, "SMITH ACCOUNTANTS", 2, "E3 3AA")
    st = rmc_self.agent_firms(ctx, Store(ctx))
    assert st["looked_up"] == 0 and st["waiting"] == 1 and st["skip"] == 1 and calls == []
