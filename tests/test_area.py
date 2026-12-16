"""ENH1 (16 Dec): leads lost to the area check. Honest misses fixed (wider postcode reading, ONE more page when the
site shows an in-area sign, a London / nearby landline when the site shows no postcode at all); real out-of-area
firms stay out. Offline: the firm's site and Companies House are fakes."""
import argparse

import pytest

from leadbot.checker import area, check_firm, fixflags
from tests.test_landlords import NO, add, event, row, web  # noqa: F401  (web is a fixture)


def site(footer="", extra="", links=""):
    return f"""<html><head><title>Acme Block Management | Block managers</title></head><body>
<nav><a href="/contact-us">Contact</a>{links}</nav><h1>Block management</h1>
<p>We look after residents' management companies and leasehold blocks.</p>{extra}
<footer><p>Acme Block Management Ltd, registered in England and Wales, company number {NO}.</p><p>{footer}</p>
</footer></body></html>"""


def firm(ctx, web, html, dom="acmeblocks.co.uk", pages=None, **kw):
    fid = add(ctx, web, "ACME BLOCK MANAGEMENT LTD", dom, html, **kw)
    web["sites"][dom].update(pages or {})
    return fid


def test_london_landline_places_a_site_with_no_postcode(ctx, web):
    fid = firm(ctx, web, site(footer="Call us on 020 7828 1664"))
    assert check_firm(ctx, fid) == "verified"
    assert event(ctx, fid, "verified")["area_how"].startswith("landline 44207828")


@pytest.mark.parametrize("phone", ["07700 900123", "0330 123 4567", "0161 496 0000"])
def test_mobile_non_geographic_or_far_landline_says_nothing(ctx, web, phone):
    fid = firm(ctx, web, site(footer=f"Call us on {phone}"))
    assert check_firm(ctx, fid) == "rejected" and row(ctx, fid)["reject_reason"] == area.UNKNOWN


def test_lower_case_postcode_in_the_footer(ctx, web):
    fid = firm(ctx, web, site(footer="12 Union Street, london se1 1aa"))
    assert check_firm(ctx, fid) == "verified"
    assert "SE1 1AA" in event(ctx, fid, "verified")["postcodes_more"]


def test_london_branch_of_an_out_of_area_firm_found_on_one_more_page(ctx, web):
    html = site(footer="Head office: 1 Market Street, Leicester LE1 3TE. London: 020 3875 6999",
                links='<a href="/our-offices">Our offices</a>')
    fid = firm(ctx, web, html, pages={"/our-offices": "<html><body><h2>Our offices</h2><p>London office: 1 Strand, "
                                                      "London WC2N 5HR</p></body></html>"})
    assert check_firm(ctx, fid) == "verified"
    ev = event(ctx, fid, "verified")
    assert ev["area_how"] == "postcode on https://acmeblocks.co.uk/our-offices" and ev["area_more"]["read"]


def test_out_of_area_firm_stays_out(ctx, web):
    html = site(footer="Head office: 1 Market Street, Leicester LE1 3TE. London: 020 3875 6999",
                links='<a href="/our-offices">Our offices</a>')
    fid = firm(ctx, web, html, pages={"/our-offices": "<html><body><p>Leicester LE1 3TE and Nottingham NG1 5AF"
                                                      "</p></body></html>"})
    assert check_firm(ctx, fid) == "rejected" and row(ctx, fid)["reject_reason"] == area.OUTSIDE


def test_no_in_area_sign_means_no_extra_fetch(ctx, web):
    html = site(footer="1 Market Street, Leicester LE1 3TE. Tel 0116 229 1021", links='<a href="/our-offices">Offices</a>')
    fid = firm(ctx, web, html, pages={"/our-offices": "<html><body><p>London WC2N 5HR</p></body></html>"})
    assert check_firm(ctx, fid) == "rejected" and row(ctx, fid)["reject_reason"] == area.OUTSIDE
    assert not any(c.endswith("/our-offices") for c in web["calls"])


def test_registered_office_elsewhere_but_the_site_names_our_borough(ctx, web):
    fid = firm(ctx, web, site(extra="<p>Blocks managed across Croydon and Sutton.</p>"), postcode="B74 3UD")
    assert check_firm(ctx, fid) == "verified"
    assert "registered office elsewhere" in event(ctx, fid, "verified")["area_how"]


def test_registered_office_elsewhere_and_nothing_on_the_site(ctx, web):
    fid = firm(ctx, web, site(), postcode="B74 3UD")
    assert check_firm(ctx, fid) == "rejected" and row(ctx, fid)["reject_reason"] == area.OUTSIDE


def test_switch_off_is_the_old_check(ctx, web, monkeypatch):
    monkeypatch.setitem(fixflags.ON, "area_more", False)
    fid = firm(ctx, web, site(footer="Call us on 020 7828 1664"))
    assert check_firm(ctx, fid) == "rejected" and row(ctx, fid)["reject_reason"] == area.UNKNOWN


def test_phone_closeness():
    assert area.phone_closeness(["442078281664"]) == (0.8, "442078281664")
    assert area.phone_closeness(["441689778899"])[0] == 0.8          # Orpington (Bromley)
    assert area.phone_closeness(["441273007657"])[0] == 0.5          # Brighton: the edge, as BN postcodes
    assert area.phone_closeness(["441614960000", "443301234567", "447700900123"])[0] == 0.0
    assert area.phone_closeness(["441184693429"])[0] == 0.8          # Reading 0118


def test_sweep_and_report(ctx, web, monkeypatch):
    monkeypatch.setitem(fixflags.ON, "area_more", False)               # the old check
    a = firm(ctx, web, site(footer="Call us on 020 7828 1664"))
    b = firm(ctx, web, site(footer="Call us on 0330 123 4567"), dom="otherblocks.co.uk")
    assert [check_firm(ctx, x) for x in (a, b)] == ["rejected", "rejected"]
    monkeypatch.setitem(fixflags.ON, "area_more", True)
    out = area.report(argparse.Namespace(days=9, examples=10, db=str(ctx.settings.db_path),
                                         cache=str(ctx.fetcher.cache_dir), fetch_extra=False))
    assert "area unknown: NOW IN AREA (landline)" in out and "acmeblocks.co.uk" in out
    res = area.sweep(ctx, apply=True)
    assert (res["looked"], res["in_area"], res["requeued"]) == (2, 1, 1)
    assert (row(ctx, a)["status"], row(ctx, b)["status"]) == ("found", "rejected")
    assert check_firm(ctx, a) == "verified"
    assert area.sweep(ctx, apply=True) is None


def test_allowlisted_read_only_report():
    import importlib.util
    import sys
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("upd_core4", Path(__file__).parents[1] / "deploy/updater/core.py")
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core4"] = core
    spec.loader.exec_module(core)
    assert core.parse_request("leadbot checker.area --report --days 9 --examples 10 --fetch-extra\n")
    with pytest.raises(core.RequestRejected):
        core.parse_request("leadbot checker.area --apply\n")
