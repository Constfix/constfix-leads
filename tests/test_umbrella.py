"""ENH1 (16 Dec): umbrella and membership bodies, directories and redress schemes are not leads (live: The Almshouse
Association, almshouses.org, verified 15 Dec as an 'almshouse'); a member body that runs its own homes stays one.
Offline: the firm's site and Companies House are fakes."""
import argparse

import pytest

from leadbot.checker import check_firm, fixflags, rejudge, umbrella
from tests.test_landlords import add, event, page, row, web  # noqa: F401  (web is a fixture)

ASSOCIATION = page("The Almshouse Association | Supporting almshouse charities",
                   "<p>The Almshouse Association supports over 1,600 member charities across the UK, which provide "
                   "almshouses for older people.</p><p>Become a member: membership fees, guidance for the Clerk to "
                   "the Trustees, training and our annual conference. Find a member near you.</p>",
                   ltd="The Almshouse Association")
CHARITY = page("St Saviour's Almshouses | Almshouse charity in Southwark",
               "<p>Our almshouses provide 40 flats for older people in Southwark. Apply for an almshouse: write to "
               "the Clerk to the Trustees.</p><p>We are proud to be members of the Almshouse Association, and "
               "membership fees go to its work.</p>", ltd="St Saviour's Almshouses")
HA = page("Penge Churches Housing Association | Homes for older people",
          "<p>We provide sheltered homes in Penge and Anerley. We are members of the National Housing Federation, "
          "the trade association for housing associations.</p>", ltd="Penge Churches Housing Association Ltd")
BLOCKS = page("Blocks Alliance | Block management in North London",
              "<p>Independent managing agents for residential blocks: service charge budgets, major works and "
              "repairs. Our block management service covers 60 developments.</p><p>We are members of ARMA, the "
              "trade association for managing agents.</p>", ltd="Blocks Alliance Ltd")
FEDERATION = page("London Lettings Federation | For letting agents and property managers",
                  "<p>We represent over 900 members: letting agents, property managers and block managing agents "
                  "across London. Become a member today for lettings and property management training, legal "
                  "helplines and our members' area.</p><p>Membership benefits include tenancy agreements and "
                  "client money protection.</p>", ltd="London Lettings Federation Ltd")


def test_almshouse_association_by_its_site(ctx, web):
    fid = add(ctx, web, "The Almshouse Association", "almshouses.org", ASSOCIATION, source="brave")
    assert check_firm(ctx, fid) == "rejected"
    assert row(ctx, fid)["reject_reason"] == umbrella.UMBRELLA
    assert "almshouses.org" in event(ctx, fid, "rejected")["umbrella"]


def test_umbrella_by_name_and_member_pages(ctx, web):
    fid = add(ctx, web, "The Almshouse Association", "almshouse-assoc-example.org.uk", ASSOCIATION)
    assert check_firm(ctx, fid) == "rejected" and row(ctx, fid)["reject_reason"] == umbrella.UMBRELLA
    fid = add(ctx, web, "London Lettings Federation Ltd", "londonlettingsfed-example.co.uk", FEDERATION)
    assert check_firm(ctx, fid) == "rejected" and row(ctx, fid)["reject_reason"] == umbrella.UMBRELLA


@pytest.mark.parametrize("name,dom,html", [
    ("St Saviour's Almshouses", "stsavioursalms-example.org.uk", CHARITY),     # runs its own almshouses
    ("Penge Churches Housing Association", "pengechurches-example.org.uk", HA),  # a housing association
    ("BLOCKS ALLIANCE LTD", "blocksalliance-example.co.uk", BLOCKS),             # a block manager named 'Alliance'
])
def test_member_bodies_that_run_homes_stay_leads(ctx, web, name, dom, html):
    fid = add(ctx, web, name, dom, html)
    assert check_firm(ctx, fid) == "verified"
    assert "umbrella" not in event(ctx, fid, "verified")


def test_switch_off(ctx, web, monkeypatch):
    monkeypatch.setitem(fixflags.ON, "umbrella", False)
    fid = add(ctx, web, "The Almshouse Association", "almshouses.org", ASSOCIATION)
    assert check_firm(ctx, fid) == "verified"
    assert umbrella.sweep(ctx) is None


def test_judge():
    j = umbrella.judge
    assert j("The Property Ombudsman", "", "", {"tpos.co.uk"})[0]
    assert j("Checkatrade", "", "", {"www.checkatrade.com"})[0]
    assert j("Westminster Almshouses Foundation", "", "our almshouses", {"goodhub.com"})[0]   # a profile page there
    assert not j("Sevenoaks Almshouse Charity", "", "our almshouses", {"sevenoaksalmshouses.org"})[0]
    assert j("Property Redress Scheme", "", "find a member agent. member firms must follow the code")[0]
    assert j("Fire Protection Directory", "", "list your business with us")[0]
    # a letting agent that is a member of a body is not that body
    assert not j("Acme Lettings Ltd", "", "we are members of propertymark, the professional body. our members")[0]
    assert not j("Austin Chambers And Co", "", "become a member")[0]           # 'Chambers' is a surname
    # live: a page title taken as the name of a letting agent (samanthajaneltd.co.uk)
    assert not j("All our staff are National Federation of Property Professionals", "",
                 "nfopp, the professional body. fully managed lettings and rent collection")[0]
    assert not j("Owen Isherwood (Guildford) Limited", "", "our members")[0]   # 'Guildford' is not 'guild'
    assert j("Construction London Directory", "", "list your business free")[0]
    assert j("J49: Almshouse Charity, 33 Homes in Lewisham", "", "", {"mutualhomeexchange.co.uk"})[0]
    assert not j("Kensington Residents Association", "", "become a member. membership fees")[0]
    assert not j("Lambeth Self Help Housing Association", "", "our members")[0]
    assert not j("Acme Society", "", "nothing about members here")[0]


def test_sweep_once_and_undo(ctx, web, monkeypatch):
    monkeypatch.setitem(fixflags.ON, "umbrella", False)
    a = add(ctx, web, "The Almshouse Association", "almshouses.org", ASSOCIATION, source="brave")
    b = add(ctx, web, "St Saviour's Almshouses", "stsavioursalms-example.org.uk", CHARITY)
    c = add(ctx, web, "Penge Churches Housing Association", "pengechurches-example.org.uk", HA)
    assert [check_firm(ctx, x) for x in (a, b, c)] == ["verified"] * 3
    monkeypatch.setitem(fixflags.ON, "umbrella", True)
    assert rejudge.verdict(ctx, row(ctx, a), _site(ctx, a)) == ("umbrella", umbrella.UMBRELLA)
    out = umbrella.report(argparse.Namespace(days=9, n=100, examples=5, db=str(ctx.settings.db_path),
                                             cache=str(ctx.fetcher.cache_dir)))
    assert "WOULD BE TAKEN OUT" in out and "almshouses.org" in out and "runs homes" in out
    assert row(ctx, a)["status"] == "verified"                                  # the report changed nothing
    res = umbrella.sweep(ctx, apply=True)
    assert (res["looked"], res["out"]) == (3, 1)
    assert (row(ctx, a)["status"], row(ctx, b)["status"]) == ("rejected", "verified")
    assert event(ctx, a, "rejected")["was"]["status"] == "verified"
    assert umbrella.sweep(ctx, apply=True) is None                              # each firm once
    assert umbrella.undo(ctx)["found"] == 1 and row(ctx, a)["status"] == "rejected"   # dry run
    assert umbrella.undo(ctx, apply=True)["restored"] == 1
    assert row(ctx, a)["status"] == "verified" and row(ctx, a)["reject_reason"] is None


def _site(ctx, fid):
    from leadbot.checker.site import crawl
    f = row(ctx, fid)
    return crawl(ctx.fetcher, f["website"], f["domain"], name=f["name"])


def test_allowlisted_read_only_report():
    import importlib.util
    import sys
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("upd_core_umb", Path(__file__).parents[1] / "deploy/updater/core.py")
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core_umb"] = core
    spec.loader.exec_module(core)
    assert core.parse_request("leadbot checker.umbrella --report --days 9 --n 1500 --examples 15\n")
    for bad in ("leadbot checker.umbrella --undo --apply\n", "leadbot checker.umbrella --apply\n"):
        with pytest.raises(core.RequestRejected):
            core.parse_request(bad)
