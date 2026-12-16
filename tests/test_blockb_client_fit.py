"""BLOCKB P1 (research R2 round 2 Q1): the email lane's first emails go in client_fit order - closeness to Ray's paying
clients (small independent block / estate managers) - then the old rank. Live 17 Dec plan: 1 block manager in 20,
Fixflo users with checker 0.0 / 0.34 first. Ordering only: Ray's one-third general-inbox share is unchanged."""
import json

import pytest

from leadbot.outreach_mail import client_fit as CF
from leadbot.outreach_mail.sender import candidates, choose_mailbox
from tests.test_send_order import firm, live  # noqa: F401  fixtures


def _set(ctx, fid, **cols):
    ctx.db.execute(f"UPDATE firms SET {', '.join(f'{k}=?' for k in cols)} WHERE id=?", (*cols.values(), fid))


def _verified(ctx, fid, created):
    ctx.db.log_event("verified", fid, "checker", {"activity": {"signs": ["x"], "ch": {"created": created}}})


def _rmcs(ctx, fid, n):
    from leadbot.finder import agents
    agents.ensure_table(ctx)
    ctx.db.execute("INSERT INTO ch_agents(key, label, blocks, firm_id, link_how) VALUES (?,?,?,?,?)",
                   (f"k{fid}", "X", n, fid, "company number (check)"))      # a strict link (lead 16 Dec)


def test_a_block_manager_with_a_general_inbox_outranks_a_probate_firm_with_a_named_address(live):
    probate = firm(live, "Smith Probate Solicitors", "smithprobate.co.uk", pot=0.9, check=1.0, score=1.0,
                   email="jane@smithprobate.co.uk", generic=0)
    _set(live, probate, firm_type="probate solicitor")
    block = firm(live, "Pineflat Management", "pineflat.co.uk", pot=0.5, check=0.6, score=0.6)   # info@
    _set(live, block, firm_type="letting agent")
    _rmcs(live, block, 13)
    order = [fid for fid, _ in candidates(live, 10)]
    assert order.index(block) < order.index(probate)              # old order: probate first (rank 0.9 > 0.3)
    fx = CF.facts(live, [block, probate])
    assert CF.score(fx[block])[0] == 2 and CF.score(fx[probate])[0] == -2


def test_the_sic_label_alone_gives_no_block_points(live):
    fid = firm(live, "Nexumreal Ltd", "nexumreal.co.uk", pot=0.5, check=0.8, score=0.8)
    _set(live, fid, firm_type="property / block management (SIC 68320)", keyword="bulk:68320 E")
    fit, parts = CF.score(CF.facts(live, [fid])[fid])
    assert fit == 0.5 and parts == ["SIC 68320"]
    _set(live, fid, firm_type="block management company")
    assert "block / estate manager" in CF.score(CF.facts(live, [fid])[fid])[1]


@pytest.mark.email_live                                           # live settings: Fixflo users are in the big group
def test_a_fixflo_user_with_checker_zero_no_longer_outranks_a_five_point_firm(live):
    weak = firm(live, "Nicholas Lets", "nicholaslets.co.uk", pot=0.9, check=0.0, score=0.0)
    live.db.execute("INSERT INTO firm_portals(firm_id, portal, url, how) VALUES (?,?,?,?)",
                    (weak, "fixflo", "https://nicholas.fixflo.com/", "site"))
    udl = firm(live, "UDL Estate Management", "udlestates.co.uk", pot=0.6, check=0.8, score=0.8)
    _set(live, udl, firm_type="block and estate management", source="directory:tpo", keyword="sic:68320 London ~2016",
         potential_why="manages ~12 blocks/developments · repair reporting / approved contractors on its site")
    _verified(live, udl, "2016-04-01")
    order = [fid for fid, _ in candidates(live, 10)]
    assert order.index(udl) < order.index(weak)                   # old order: the Fixflo user first, always
    fit, parts = CF.score(CF.facts(live, [udl])[udl])
    assert fit == 5.0 and "incorporated 2016" in parts and "redress scheme member" in parts
    assert CF.score(CF.facts(live, [weak])[weak])[0] == 1.0       # repair route + big group - weak check


@pytest.mark.email_live
def test_the_big_group_still_sends(live):
    big = firm(live, "Big Blocks Ltd", "bigblocks.co.uk", pot=0.4, check=0.5, score=0.5, bb=40)
    plain = firm(live, "Plain Lets", "plainlets.co.uk", pot=0.95, check=1.0, score=1.0)
    order = [fid for fid, _ in candidates(live, 10)]
    assert big in order and order.index(big) < order.index(plain)
    assert CF.score(CF.facts(live, [big])[big])[0] == 3.0          # block manager (40 blocks) + Ray's big group


def test_age_points(live):
    ids = [firm(live, f"Age {y} Ltd", f"age{y}.co.uk", pot=0.5, check=0.8, score=0.8) for y in (2010, 2018, 2024)]
    for fid, y in zip(ids, (2010, 2018, 2024)):
        _verified(live, fid, f"{y}-06-01")
    fx = CF.facts(live, ids)
    assert [CF.score(fx[i])[0] for i in ids] == [0, 1, 0.5]


def test_age_from_the_bulk_table_when_the_check_has_none(live):
    from leadbot.finder import ch_bulk
    ch_bulk.ensure_table(live)
    fid = firm(live, "Bulk Age Ltd", "bulkage.co.uk", pot=0.5, check=0.8, score=0.8)
    _set(live, fid, company_no="09999999")
    live.db.execute("INSERT INTO ch_bulk(company_no, name, sic, segment, area, score, state, incorporated) "
                    "VALUES ('09999999', 'BULK AGE LTD', '68320', 'core', 'E', 3, 'done', '01/02/2019')")
    fit, parts = CF.score(CF.facts(live, [fid])[fid])
    assert parts == ["incorporated 2019", "SIC 68320"] and fit == 1.5


def test_the_general_inbox_share_is_unchanged(live):
    """Ray's one-third rule still decides which mailbox / whether a general inbox may go today."""
    import inspect
    src = inspect.getsource(choose_mailbox)
    assert "max_generic_share" in src and "0.34" in src


def test_ordering_never_stops_sending(live, monkeypatch):
    a = firm(live, "Alpha Lets", "alphalets.co.uk", pot=0.9, check=0.9, score=0.9)
    b = firm(live, "Beta Lets", "betalets.co.uk", pot=0.5, check=0.9, score=0.9)
    monkeypatch.setattr(CF, "facts", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    assert [fid for fid, _ in candidates(live, 10)] == [a, b]      # the old order, logged
