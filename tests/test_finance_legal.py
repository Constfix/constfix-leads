"""ENH1 (16 Dec): the 'mortgage broker / conveyancer' drop stands only for firms whose business IS mortgages,
conveyancing or law; surveyors and estate / letting agents whose pages mention mortgages are judged as what they are
(live, all time: DANIEL JAMES SURVEYING, GOLDLAND SURVEYORS, JAMIESON ALEXANDER, ASCOT SINCLAIR ASSOCIATES were
dropped). Offline: the firm's site and Companies House are fakes."""
import argparse

import pytest

from leadbot.checker import check_firm, finance_legal as fl, firm_types, fixflags
from tests.test_landlords import add, event, page, row, web  # noqa: F401  (web is a fixture)

SURVEYOR = page("Goldland Surveyors | Chartered surveyors in Croydon",
                "<p>RICS regulated chartered surveyors. Level 2 and Level 3 surveys, homebuyer reports and building "
                "surveys across South London.</p><p>We also carry out mortgage valuations and remortgage "
                "valuations.</p>", ltd="Goldland Surveyors Ltd")
AGENT = page("Ascot Sinclair | Estate and letting agents in Barnet",
             "<p>Sales and lettings in Barnet and Finchley. Landlords: fully managed lettings and rent collection.</p>"
             "<p>Free mortgage advice from our in-house mortgage adviser.</p>", ltd="Ascot Sinclair Associates Ltd")
BROKER = page("Smart Mortgages | Mortgage advice in Barnet",
              "<p>Independent mortgage advice: first-time buyers, remortgage and buy-to-let mortgages for landlords "
              "with properties to let.</p><p>Homes to let need the right buy-to-let mortgage.</p>",
              ltd="Smart Mortgages Ltd")
SOLICITORS = page("AWB Charlesworth Solicitors | Conveyancing and property law",
                  "<p>Conveyancing services, conveyancing quotes for buyers and sellers, probate and landlord and "
                  "tenant disputes.</p>",
                  ltd="AWB Charlesworth Solicitors Ltd")
COMPARE = page("reallymoving | Compare conveyancing quotes",
               "<p>Compare conveyancing quotes, chartered surveyors and removals. Get instant conveyancing quotes from "
               "chartered surveyors and conveyancers near you. Remortgage and conveyancing quotes in minutes.</p>",
               ltd="Reallymoving Ltd")


def test_surveyor_is_judged_a_surveyor(ctx, web):
    fid = add(ctx, web, "GOLDLAND SURVEYORS LTD", "goldlandsurveyors.co.uk", SURVEYOR)
    assert check_firm(ctx, fid) == "verified"
    assert row(ctx, fid)["segment"] == "finders"                   # the referral segment surveyors already have
    assert "surveys property" in event(ctx, fid, "verified")["firm_type_kept"]


def test_estate_and_letting_agent_with_a_mortgage_adviser(ctx, web):
    fid = add(ctx, web, "ASCOT SINCLAIR ASSOCIATES LTD", "ascotsinclair.co.uk", AGENT)
    assert check_firm(ctx, fid) == "verified"
    assert row(ctx, fid)["segment"] == "core"


@pytest.mark.parametrize("name,dom,html", [
    ("SMART MORTGAGES LTD", "smartmortgages.co.uk", BROKER),
    ("AWB Charlesworth Solicitors", "awbclaw.co.uk", SOLICITORS),
    ("Fast Home Survey Quotes", "reallymoving.com", COMPARE),
])
def test_mortgage_conveyancing_law_and_quote_sites_stay_rejected(ctx, web, name, dom, html):
    fid = add(ctx, web, name, dom, html)
    assert check_firm(ctx, fid) == "rejected"
    assert row(ctx, fid)["reject_reason"] == fl.REJECT


def test_switch_off_keeps_the_old_drop(ctx, web, monkeypatch):
    monkeypatch.setitem(fixflags.ON, "finance_legal_judge", False)
    fid = add(ctx, web, "GOLDLAND SURVEYORS LTD", "goldlandsurveyors.co.uk", SURVEYOR)
    assert check_firm(ctx, fid) == "rejected" and row(ctx, fid)["reject_reason"] == fl.REJECT


def test_judge():
    assert fl.judge("DANIEL JAMES SURVEYING LTD", "wirral surveyor", "remortgage valuations")[0]
    assert fl.judge("JAMIESON ALEXANDER LIMITED", "estate agents in hornchurch", "mortgage advice")[0]
    assert fl.judge("X LTD", "welcome", "mortgage advice. sales and lettings. fully managed")[0]   # page words only
    assert not fl.judge("SMART MORTGAGES LTD", "mortgage advice", "buy-to-let mortgages for homes to let")[0]
    assert fl.judge("SMITH FINANCIAL LTD", "", "lettings. rent collection. chartered surveyors. rics")[0]  # 2 kinds
    assert not fl.judge("Fast Home Survey Quotes", "compare conveyancing quotes", "surveyors")[0]
    assert not fl.judge("X LTD", "welcome", "remortgage your home today")[0]


def test_other_drop_rules_still_run_after_the_skip(ctx):
    v = firm_types.verdict(ctx, "Acme Mortgages", "", "remortgage. property auctions. next auction",
                           skip={"finance_legal"})
    assert v.drop and v.key == "auction"
    assert firm_types.verdict(ctx, "Acme Mortgages", "", "remortgage").key == "finance_legal"


def test_sweep_and_report(ctx, web, monkeypatch):
    monkeypatch.setitem(fixflags.ON, "finance_legal_judge", False)     # the old rule
    a = add(ctx, web, "GOLDLAND SURVEYORS LTD", "goldlandsurveyors.co.uk", SURVEYOR)
    b = add(ctx, web, "SMART MORTGAGES LTD", "smartmortgages.co.uk", BROKER)
    assert [check_firm(ctx, x) for x in (a, b)] == ["rejected", "rejected"]
    monkeypatch.setitem(fixflags.ON, "finance_legal_judge", True)
    out = fl.report(argparse.Namespace(days=9, db=str(ctx.settings.db_path), cache=str(ctx.fetcher.cache_dir)))
    assert "Judged property firms now: 1" in out and "PROPERTY FIRM" in out and "stays rejected" in out
    assert row(ctx, a)["status"] == "rejected"                                  # the report changed nothing
    res = fl.sweep(ctx, apply=True)
    assert (res["looked"], res["property_firms"], res["requeued"]) == (2, 1, 1)
    assert (row(ctx, a)["status"], row(ctx, b)["status"]) == ("found", "rejected")
    assert check_firm(ctx, a) == "verified"
    assert fl.sweep(ctx, apply=True) is None                                    # each firm once


def test_allowlisted_read_only_report():
    import importlib.util
    import sys
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("upd_core3", Path(__file__).parents[1] / "deploy/updater/core.py")
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core3"] = core
    spec.loader.exec_module(core)
    assert core.parse_request("leadbot checker.finance_legal --report --days 9\n")
    with pytest.raises(core.RequestRejected):
        core.parse_request("leadbot checker.finance_legal --apply\n")
