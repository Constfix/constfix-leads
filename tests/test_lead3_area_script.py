"""LEAD3 16 Dec: a postcode of ours kept only in the page's own inline scripts (Wix / Squarespace and the like draw
the footer address from them) places a site that shows no postcode of its own - only ever towards 'in our area', at
most 0.8 like a place name, never PECR proof, never a reason for 'outside'."""
import pytest

from leadbot.checker import area, check_firm, fixflags
from leadbot.checker.site import script_postcodes
from tests.test_area import firm, site
from tests.test_landlords import event, row, web  # noqa: F401  (web is a fixture)

WIX = "<script>window.__DATA__={\"footer\":{\"text\":\"12 Union Street, London SE1\\u00a01AA\"}};</script>"


def test_script_only_postcode_of_ours_places_the_site(ctx, web):
    fid = firm(ctx, web, site(extra=WIX))
    assert check_firm(ctx, fid) == "verified"                        # old: 'area unknown'
    assert event(ctx, fid, "verified")["area_how"] == "postcode SE1 1AA in the page source"


def test_script_far_postcode_never_makes_a_firm_outside(ctx, web):
    fid = firm(ctx, web, site(extra="<script>var a='Widget Ltd, Cardiff CF10 1AA';</script>"))
    assert check_firm(ctx, fid) == "rejected" and row(ctx, fid)["reject_reason"] == area.UNKNOWN


def test_own_far_postcode_still_decides(ctx, web):
    fid = firm(ctx, web, site(footer="1 Market Street, Leicester LE1 3TE", extra=WIX))
    assert check_firm(ctx, fid) == "rejected" and row(ctx, fid)["reject_reason"] == area.OUTSIDE


def test_switch_off(ctx, web, monkeypatch):
    monkeypatch.setitem(fixflags.ON, "area_script_pc", False)
    fid = firm(ctx, web, site(extra=WIX))
    assert check_firm(ctx, fid) == "rejected" and row(ctx, fid)["reject_reason"] == area.UNKNOWN


@pytest.mark.parametrize("js,want", [
    ("var p='SE1 1AA'", ["SE1 1AA"]), ("var p=\"W1D\\u00a03QU\"", ["W1D 3QU"]), ("x='EC1A&nbsp;1BB'", ["EC1A 1BB"]),
    ("var a='se1 1aa'", []), ("a1 2bc", []), ("f(xSE1 1AAy)", []), ("var id='QQ1 1AA'", [])])
def test_script_postcode_reading_is_strict(js, want):
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(f"<html><head><script>{js}</script><script src='x.js'>SE2 2AA</script>"
                         "<script type='application/ld+json'>{\"postalCode\": \"SE3 3AA\"}</script></head></html>", "lxml")
    assert script_postcodes(soup) == want
