"""ENH1 (16 Dec): stale managing-agent rows point to their cleaned agent (their blocks are already counted there, so
they are not added twice); name variants of one agent fold into it so its block count adds up. Nothing is ever
deleted; idempotent; switchable. Offline."""
import json

import pytest

from leadbot.finder import agent_fold, agents, gap
from tests.test_finder_leads import day, rmc  # noqa: F401  fixtures


def rows(ctx):
    return {r["key"]: r for r in ctx.db.all("SELECT * FROM ch_agents")}


def blocks_for(ctx, prefix, n, care):
    for i in range(n):
        rmc(ctx, f"{prefix}{i}", f"{i} {prefix} COURT RTM LTD", care, state="done")


def test_name_variants_add_up_and_nothing_is_deleted(day):
    ctx = day
    blocks_for(ctx, "CG", 5, "COMMON GROUND ESTATE & PROPERTY MANAGEMENT LTD CHILTERN HOUSE")
    blocks_for(ctx, "CH", 2, "COMMON GROUND CHILTERN HOUSE")
    agents.refresh(ctx, force=True)
    r = rows(ctx)
    main, var = r["common ground estate property management"], r["common ground"]
    assert main["blocks"] == 7 and main["state"] != "merged"
    assert (var["state"], var["merged_into"], var["blocks"]) == ("merged", "common ground estate property management", 2)
    agents.refresh(ctx, force=True)                                   # idempotent: counted from the register again
    assert rows(ctx)["common ground estate property management"]["blocks"] == 7
    assert len(rows(ctx)) == 2
    assert "common ground" not in [q["key"] for q in agents.queue(ctx, 50)]


def test_stale_rows_point_to_their_agent_without_double_counting(day):
    ctx = day
    agents.ensure_table(ctx)
    ctx.db.execute("INSERT INTO ch_agents(key, label, blocks, state, site) VALUES ('axe block management thomas house', "
                   "'AXE BLOCK MANAGEMENT LTD THOMAS HOUSE', 78, 'done', 'https://axe-example.co.uk/')")
    blocks_for(ctx, "AX", 6, "AXE BLOCK MANAGEMENT LTD THOMAS HOUSE")
    agents.refresh(ctx, force=True)
    r = rows(ctx)
    old, cur = r["axe block management thomas house"], r["axe block management"]
    assert (old["state"], old["merged_into"], old["blocks"]) == ("stale", "axe block management", 78)   # history kept
    assert cur["blocks"] == 6                                          # the register's count, not 6 + 78
    assert cur["site"] == "https://axe-example.co.uk/"                 # what the old row knew is carried over


@pytest.mark.parametrize("short,long_,folds", [
    ("MARTIN", "MARTIN ESTATE AGENTS", False),                        # a common word / surname alone
    ("HAUS", "HAUS BLOCK MANAGEMENT", True),
    ("SOUTHSIDE PROPERTY", "SOUTHSIDE PROPERTY MANAGEMENT SERVICES", True),
    ("EKOR", "EKOR DESIGN STUDIO", False),                            # the extra words aren't business words
])
def test_variant_rules(short, long_, folds):
    base = {agents.akey(short): 2, agents.akey(long_): 9}
    assert bool(agent_fold.variant_map(base)) is folds


def test_one_word_shared_by_another_firm_is_not_folded():
    base = {"haus": 2, "haus block management": 9, "haus design": 3}
    assert agent_fold.variant_map(base) == {}


def test_ambiguous_variant_is_left_alone():
    base = {"ash ponsonby": 2, "ash ponsonby estate agents": 5, "ash ponsonby management": 5}
    vm = agent_fold.variant_map(base)
    assert vm.get("ash ponsonby") in ("ash ponsonby estate agents", "ash ponsonby management")
    assert "ash ponsonby estate agents" not in vm or "ash ponsonby management" not in vm


def test_folded_big_agent_goes_to_the_gap_lookup(day):
    ctx = day
    blocks_for(ctx, "WM", 3, "WILLMOTTS")
    blocks_for(ctx, "WP", 2, "WILLMOTTS PROPERTY SERVICES")
    agents.refresh(ctx, force=True)
    ctx.db.execute("UPDATE ch_agents SET state='done' WHERE key='willmotts'")
    assert [a["key"] for a in gap.agent_candidates(ctx, 10)] == ["willmotts"]


def test_switch_off_and_read_only_report(day):
    ctx = day
    blocks_for(ctx, "CG", 5, "COMMON GROUND ESTATE & PROPERTY MANAGEMENT LTD")
    blocks_for(ctx, "CH", 2, "COMMON GROUND CHILTERN HOUSE")
    ctx.tunables.set(["finder", "agent_fold"], {"enabled": False}, "test")
    agents.refresh(ctx, force=True)
    assert rows(ctx)["common ground"]["state"] != "merged"
    before = ctx.db.scalar("SELECT COUNT(*) FROM events", default=0)
    out = "\n".join(agent_fold.report_lines(ctx))
    assert "Name variants folding into one agent: 1" in out and "7 (was   5)" in out and "[switched OFF]" in out
    assert ctx.db.scalar("SELECT COUNT(*) FROM events", default=0) == before
    assert rows(ctx)["common ground"]["state"] != "merged"


def test_allowlisted_read_only_report():
    import importlib.util
    import sys
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("upd_core6", Path(__file__).parents[1] / "deploy/updater/core.py")
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core6"] = core
    spec.loader.exec_module(core)
    assert core.parse_request("leadbot finder.agent_fold --report --top 20\n")
    with pytest.raises(core.RequestRejected):
        core.parse_request("leadbot finder.agent_fold --apply\n")
