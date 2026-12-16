"""Weird-lead rules (agent 6 audit of 150 live verified/contacted firms, 16 Dec): what the firm IS by its own name or
headline beats who it serves."""
import pytest

from leadbot.checker import activity as A
from leadbot.checker import check_firm, oddities
from tests.test_checker import ACME, CH_ACME, add_firm, firm, web  # noqa: F401


@pytest.mark.parametrize("name,strong,seg,ft,action,new_ft", [
    ("IRONCLAD FIRE PROTECTION LIMITED", "fire protection services london", "core", "housing association",
     "reject", None),
    ("DATUM FIRE SYSTEMS LTD", "fire alarm installation and maintenance", "operators", "care home", "reject", None),
    ("CARDIAC SAFETY CONSULTANTS LTD", "defibrillators and first aid training", "finders", "EPC assessor",
     "reject", None),
    ("CITY CARERS LTD", "home care services in london", "operators", "care home", "reject", None),
    ("ECARG FINANCIAL SOLUTIONS LTD.", "financial planning", "event_driven", "probate solicitor", "reject", None),
    ("P & W Water Hygiene Ltd", "legionella risk assessments", "operators", "care home", "relabel",
     "water hygiene / Legionella assessor"),
    ("Phoenix Compliancy Management Limited", "landlord compliance", "core", "housing association", "relabel",
     "landlord compliance / safety-certificate firm"),
    ("BERKSHIRE SAFETY CONSULTANTS LTD", "health and safety consultants", "core", "housing association", "relabel",
     "health and safety consultant"),
    ("BOX FRESH LIVING LIMITED", "supported living accommodation", "core", "housing association", "relabel",
     "supported / social housing provider"),
])
def test_live_weird_leads(name, strong, seg, ft, action, new_ft):
    act, why, seg2, ft2 = oddities.judge(name, strong, seg, ft)
    assert act == action and why
    if new_ft:
        assert ft2 == new_ft and (seg2 == "finders" or new_ft.startswith("supported"))


@pytest.mark.parametrize("name,strong,seg,ft", [
    ("Peabody Trust", "housing association in london", "core", "housing association"),
    ("Acme Lettings", "lettings and property management | landlord compliance, fire protection advice", "core",
     "letting agent that manages property"),
    ("NOOR FIRE ENGINEERING LTD", "fire engineering consultancy", "finders", "fire risk assessor"),
    ("GROOMS FIRE SAFETY LTD", "fire risk assessments", "finders", "fire risk assessor"),
    ("Augustinian Care - St George's Park", "care home in sussex", "operators", "care home"),
    ("MAINTAIN SAFETY CONSULTING LTD", "health and safety", "finders", "health and safety consultant"),
    ("Sunrise Care Homes Ltd", "home care and residential care homes", "operators", "care home"),
])
def test_real_leads_are_left_alone(name, strong, seg, ft):
    assert oddities.judge(name, strong, seg, ft)[0] is None


def test_switch_off(monkeypatch):
    from leadbot.checker import fixflags
    monkeypatch.setitem(fixflags.ON, "oddities", False)
    assert oddities.judge("DATUM FIRE SYSTEMS LTD", "fire alarms", "operators", "care home")[0] is None


# ---------------------------------------------------------------- in the checker
def test_checker_rejects_a_fire_protection_installer(ctx, web):
    pages = {k: v.replace("Acme Block Management | Block managers in Hackney",
                          "Ironclad Fire Protection | Fire stopping and fire doors for block management companies")
             for k, v in ACME.items()}
    web["sites"]["ironclad.co.uk"] = pages
    web["ch"]["08123456"] = CH_ACME
    fid = add_firm(ctx, "IRONCLAD FIRE PROTECTION LIMITED", "ironclad.co.uk")
    assert check_firm(ctx, fid) == "rejected"
    assert firm(ctx, fid)["reject_reason"] == "fire-protection installer: does the same work as us (competitor)"


def test_checker_relabels_a_compliance_firm_as_a_finder(ctx, web):
    web["sites"]["gcscompliance.co.uk"] = ACME
    web["ch"]["08123456"] = CH_ACME
    fid = add_firm(ctx, "GCS COMPLIANCE LTD", "gcscompliance.co.uk")
    check_firm(ctx, fid)
    f = firm(ctx, fid)
    assert f["status"] == "verified", f["reject_reason"]
    assert (f["segment"], f["firm_type"]) == ("finders", "landlord compliance / safety-certificate firm")


def test_sweep_drops_and_relabels_verified_firms(ctx, web):
    web["sites"]["datumfire.co.uk"] = ACME
    web["sites"]["pwwater.co.uk"] = ACME
    web["ch"]["08123456"] = {**CH_ACME, "confirmation_statement": {"last_made_up_to": "2026-10-01"}}
    a = add_firm(ctx, "DATUM FIRE SYSTEMS LTD", "datumfire.co.uk")
    b = add_firm(ctx, "P & W Water Hygiene Ltd", "pwwater.co.uk")
    for fid in (a, b):
        ctx.db.execute("UPDATE firms SET status='verified', company_no='08123456', segment='operators', "
                       "firm_type='care home', score=0.1, channel='form' WHERE id=?", (fid,))
    res = A.sweep(ctx, apply=True)
    assert res["dropped"] == 1 and res["relabelled"] == 1
    assert firm(ctx, a)["status"] == "rejected" and "installer" in firm(ctx, a)["reject_reason"]
    assert (firm(ctx, b)["status"], firm(ctx, b)["segment"]) == ("verified", "finders")
    assert "fire-alarm / sprinkler / security installer 1" in A.report_line(ctx, "2000-01-01 00:00:00")


# ---------------------------------------------------------------- ENH2 16 Dec: newspapers, banks, software firms
import pytest as _pt  # noqa: E402


@_pt.mark.parametrize("name,head,want", [
    ("The Standard", "London Evening Standard | Latest news, sport, showbiz and business", "newspaper"),
    ("The Standard", "Breaking news, sport, business and showbiz | The Standard", "newspaper"),
    ("Metro Bank PLC", "Metro Bank | Personal and business banking", "bank"),
    ("Coventry Building Society", "Coventry Building Society | Savings and mortgages", "bank"),
    ("Pixel Digital Ltd", "Pixel | Digital marketing agency", "software"),
    ("Smith Lettings", "Smith Lettings | Letting agents in Hackney | Latest news", None),
    ("Riverbank Lettings Ltd", "Riverbank Lettings - letting agents in Croydon", None),
    ("West Bank Properties", "West Bank Properties | Property management in London", None),
    ("Halifax Estates", "Halifax Estates | lettings and property management", None),
    ("Acme Block Management", "Acme Block Management | Block management and property management software", None),
    # hotfix 16 Dec (re-judge v2 dry run): estate / property managers the first version of these rules dropped
    ("KINGS HILL MANAGEMENT LTD", "Kings Hill Management | Latest News", None),
    ("BESMOVE LTD", "The Property AI | Smarter lettings with AI software", None),
    ("Arthur Online", "Arthur Online | Property management software for landlords and letting agents", None),
])
def test_media_bank_software_are_not_property_businesses(name, head, want):
    from leadbot.checker import oddities as O
    act, why, _s, _f = O.judge(name, head, "core", "letting agent")
    if want is None:
        assert act is None, (name, why)
    else:
        assert act == "reject" and want in why, (name, why)
