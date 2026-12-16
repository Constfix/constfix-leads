"""BUG1 (coordinator 16 Dec): firms that are no property business got our form. Live, last 3 days of sends:
- #469 NATIONWIDE VEHICLE CLAIMS LTD: 'insurance broker' (event_driven, rules: the word 'insurers') - accident claims
- #595 ROBTEE SERVICES LIMITED: 'letting agent that manages property' - a cleaning company that cleans FOR agents
- #253 TABLE RENT LIMITED: 'property management firm' - office cleaning
- #413 G PEERS PROPERTY LTD (GP Properties): 'probate solicitor' - a Dublin cash buyer; its one London postcode passed
  the area check
- #442 SHIPLEY BRIDGE RENTALS LIMITED: 'property / block management (SIC 68320)' - a used-car garage
- FULLCIRCLE CLAIMS SOLUTIONS LIMITED: a Lloyd's-market insurance consultancy
Each firm is judged on its own name and headline; firms that let / manage property themselves are never dropped."""
from types import SimpleNamespace

import pytest

from leadbot.checker import check_firm, oddities
from leadbot.checker import activity as A
from tests.test_checker import ACME, CH_ACME, add_firm, firm, web  # noqa: F401


@pytest.mark.parametrize("name,strong,why", [
    ("ROBTEE SERVICES LIMITED", "Robtee Cleaning Services | End of tenancy cleaning for letting agents and landlords",
     "cleaning company"),
    ("TABLE RENT LIMITED", "Office cleaning London | Table Rent", "cleaning company"),
    ("NATIONWIDE VEHICLE CLAIMS LTD", "Had an accident? Start a claim", "vehicle / injury"),
    ("FULLCIRCLE CLAIMS SOLUTIONS LIMITED",
     "FullCircle Claims insurance consultancy and services for the Lloyd's of London Insurance market", "vehicle / injury"),
    ("SHIPLEY BRIDGE RENTALS LIMITED", "Shipley Bridge Garage - Used car specialists", "motor trade"),
    ("SMART REMOVALS LTD", "House removals and storage in London", "removals"),
    ("ACME RECRUITMENT LTD", "Property recruitment specialists", "recruitment"),
    ("LIFESTYLESATHOME LTD", "LifeStyles at Home - The best brands at better prices", "shop"),
    ("FIRESAFE LTD", "Fire alarm installers for letting agents and landlords", "installer")])   # serves != is
def test_live_non_property_firms_are_dropped(name, strong, why):
    act, reason, _s, _t = oddities.judge(name, strong, "core", "letting agent that manages property")
    assert act == "reject" and why in reason, reason


@pytest.mark.parametrize("name,strong", [
    ("ABC LETTINGS LTD", "Lettings, property management and end of tenancy cleaning in Croydon"),
    ("CO-HOST CO LTD", "Airbnb management, cleaning and guest care in London"),
    ("XYZ PROPERTY MANAGEMENT LTD", "Property management | Cleaning services"),
    ("CLEAR HOMES LTD", "House clearance and removals London"),
    ("PRESTIGE LOSS ADJUSTERS LTD", "Independent loss adjusters for property, motor insurance and liability"),
    ("GREEN LETTINGS LTD", "Letting agents in Croydon"),
    ("ACME BLOCK MANAGEMENT LTD", "Block managers in Hackney"),
    ("MAYES ESTATES LTD", "Mayes Estates - residential lettings and property management"),
    ("SURREY SURVEYORS LTD", "Chartered surveyors - homebuyer and building surveys"),
    ("Asbestos Removal & Surveys in Reigate", "Asbestos Removal & Surveys in Reigate & Redhill, Surrey RH2"),   # live #3324
    ("LLOYD BOLAM INSURANCE BROKERS LTD", "Chartered insurance brokers: home, motor and commercial property insurance"),
    ("ARROW CLAIMS MANAGEMENT LTD", "Property insurance claims management - escape of water, fire and flood")])
def test_real_property_firms_are_never_dropped(name, strong):
    assert oddities.judge(name, strong, "core", "letting agent that manages property")[0] is None


@pytest.mark.parametrize("strong,text,pcs,abroad", [
    ("GP Properties | We buy houses in Dublin", "", ["W1S 1HN"], True),
    ("Sell your house fast", "Led by Garrett Peers · 3a Iona Crescent, Dublin 9, D09 HR90", ["W1S 1HN"], True),
    ("Villa rentals across Spain", "", [], True),
    ("Letting agents in London and Dublin", "Dublin 2, D02 X285", ["W1S 1HN"], False),     # a London firm too
    ("Sell your house fast", "Dublin office D09 HR90 | London W1S 1HN | Croydon CR0 2TG", ["W1S 1HN", "CR0 2TG"], False),
    ("Marbella Lettings", "Our office: 12 High Street, London E8 1AA", ["E8 1AA"], False),         # just a name
    ("Block managers in Hackney", "Hackney E8 1AA", ["E8 1AA"], False)])
def test_firms_working_abroad(strong, text, pcs, abroad):
    assert bool(oddities.abroad(strong, text, pcs)) is abroad


# ---------------------------------------------------------------- in the checker and the sweep
def _site_like(title, meta="", h1="", footer=""):
    """The test block manager's site with another firm's headline (title, meta description, h1) - what it says it IS."""
    def one(v):
        v = v.replace("Acme Block Management | Block managers in Hackney", title)
        v = v.replace("Independent block management and RTM managing agent in East London.", meta or title)
        v = v.replace("<h1>Block management for leaseholders</h1>", f"<h1>{h1 or title}</h1>")
        return v.replace("</footer>", footer + "</footer>")
    return {k: one(v) for k, v in ACME.items()}


def test_checker_rejects_a_cleaning_company_that_serves_letting_agents(ctx, web):
    web["sites"]["robtee.co.uk"] = _site_like("Robtee Cleaning Services | End of tenancy cleaning for letting agents")
    web["ch"]["08123456"] = CH_ACME
    fid = add_firm(ctx, "ROBTEE SERVICES LIMITED", "robtee.co.uk")
    assert check_firm(ctx, fid) == "rejected"
    assert firm(ctx, fid)["reject_reason"].startswith("cleaning company")


def test_checker_rejects_a_firm_based_abroad(ctx, web):
    web["sites"]["gpeers.ie"] = _site_like("GP Properties | Find out what your property is worth to us",
                                           footer="<p>Led by Garrett Peers, 3a Iona Crescent, Dublin 9, D09 HR90</p>")
    web["ch"]["08123456"] = CH_ACME
    fid = add_firm(ctx, "ACME BLOCK MANAGEMENT LTD", "gpeers.ie")
    assert check_firm(ctx, fid) == "rejected"
    assert firm(ctx, fid)["reject_reason"].startswith("based abroad"), firm(ctx, fid)["reject_reason"]


def test_checker_still_verifies_the_block_manager(ctx, web):
    web["sites"]["acme.co.uk"] = ACME
    web["ch"]["08123456"] = CH_ACME
    fid = add_firm(ctx, "ACME BLOCK MANAGEMENT LTD", "acme.co.uk")
    check_firm(ctx, fid)
    assert firm(ctx, fid)["status"] == "verified", firm(ctx, fid)["reject_reason"]


def test_the_sweep_applies_the_same_rules_to_firms_not_yet_contacted(ctx, web):
    web["sites"]["tablerent.uk"] = _site_like("Office cleaning London | Table Rent")
    web["ch"]["08123456"] = {**CH_ACME, "confirmation_statement": {"last_made_up_to": "2026-10-01"}}
    fid = add_firm(ctx, "TABLE RENT LIMITED", "tablerent.uk")
    ctx.db.execute("UPDATE firms SET status='verified', company_no='08123456', segment='core', "
                   "firm_type='property management firm', score=0.5, channel='form' WHERE id=?", (fid,))
    res = A.sweep(ctx, apply=False)
    assert res["dropped"] == 1 and firm(ctx, fid)["status"] == "verified"        # a dry run changes nothing


def test_read_only_report(monkeypatch):
    rows = [{"id": 1, "name": "TABLE RENT LIMITED", "domain": "tablerent.uk", "segment": "core", "postcode": None,
             "firm_type": "property management firm"},
            {"id": 2, "name": "ACME BLOCK MANAGEMENT LTD", "domain": "acme.co.uk", "segment": "core", "postcode": None,
             "firm_type": "block manager"},
            {"id": 3, "name": "NOCACHE LTD", "domain": "nocache.co.uk", "segment": "core", "postcode": None,
             "firm_type": "x"}]
    sites = {"tablerent.uk": SimpleNamespace(pages=[1], strong="Office cleaning London", scan="", postcodes=[]),
             "acme.co.uk": SimpleNamespace(pages=[1], strong="Block managers in Hackney", scan="", postcodes=["E8 1AA"]),
             "nocache.co.uk": SimpleNamespace(pages=[], strong="", scan="", postcodes=[])}
    db = SimpleNamespace(all=lambda sql, params: rows)
    import leadbot.tools.reject_sample as R
    monkeypatch.setattr(R, "_setup", lambda a: (db, None, None, [], {}))
    monkeypatch.setattr(R, "build_site", lambda fetcher, f: sites[f["domain"]])
    out = oddities.report(SimpleNamespace(status="verified", limit=10, db=None, cache=None))
    assert "3 'verified' firms looked at" in out and "1 with no pages" in out and "would now drop 1" in out
    assert "TABLE RENT LIMITED" in out and "ACME" not in out
