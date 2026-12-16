"""BUG1 16 Dec: honest area misses left after ENH1 (live, diag 20261216-bug1-ar3: 45 'area unknown' in 3 days, e.g.
Thrale Almshouses in Streatham, Shepherds Bush Housing Group). London district names count like a borough name when the
site shows no postcode; a site with no postcode at all gets the one more page read, where a postcode decides as usual.
The area rule itself is unchanged: a far-away firm is never pulled in."""
import argparse

from leadbot.checker import area, check_firm, fixflags
from tests.test_area import firm, site
from tests.test_landlords import event, row, web  # noqa: F401  (web is a fixture)


def test_a_london_district_places_a_site_with_no_postcode(ctx, web):
    fid = firm(ctx, web, site(extra="<p>We look after almshouses and blocks in Streatham.</p>"))
    assert check_firm(ctx, fid) == "verified"
    assert event(ctx, fid, "verified")["area_how"] == "place named on the site"


def test_a_site_with_no_postcode_gets_one_more_page(ctx, web):
    fid = firm(ctx, web, site(links='<a href="/find-us">Find us</a>'),
               pages={"/find-us": "<html><body><h2>Find us</h2><p>2 High Road, London SW16 1AA</p></body></html>"})
    assert check_firm(ctx, fid) == "verified"
    assert event(ctx, fid, "verified")["area_how"] == "postcode on https://acmeblocks.co.uk/find-us"


def test_a_far_postcode_on_that_page_makes_it_outside_never_inside(ctx, web):
    fid = firm(ctx, web, site(links='<a href="/find-us">Find us</a>'),
               pages={"/find-us": "<html><body><p>1 Briggate, Leeds LS1 6HD</p></body></html>"})
    assert check_firm(ctx, fid) == "rejected" and row(ctx, fid)["reject_reason"] == area.OUTSIDE


def test_a_far_firm_that_mentions_a_district_stays_out(ctx, web):
    html = site(footer="1 Market Street, Leicester LE1 3TE", extra="<p>We also manage two blocks in Streatham.</p>",
                links='<a href="/our-offices">Offices</a>')
    fid = firm(ctx, web, html, pages={"/our-offices": "<html><body><p>Leicester and Nottingham</p></body></html>"})
    assert check_firm(ctx, fid) == "rejected" and row(ctx, fid)["reject_reason"] == area.OUTSIDE


def test_names_used_elsewhere_say_nothing(ctx, web):
    fid = firm(ctx, web, site(extra="<p>Blocks across Richmond, Kingston and Stratford.</p>"))
    assert check_firm(ctx, fid) == "rejected" and row(ctx, fid)["reject_reason"] == area.UNKNOWN


def test_switch_off_is_enh1s_check(ctx, web, monkeypatch):
    monkeypatch.setitem(fixflags.ON, "area_districts", False)
    fid = firm(ctx, web, site(extra="<p>Blocks in Streatham.</p>"))
    assert check_firm(ctx, fid) == "rejected" and row(ctx, fid)["reject_reason"] == area.UNKNOWN


def test_past_rejects_swept_once_and_report(ctx, web, monkeypatch):
    monkeypatch.setitem(fixflags.ON, "area_districts", False)                 # the check before this change
    a = firm(ctx, web, site(extra="<p>Blocks in Shepherd's Bush and Fulham.</p>"))
    b = firm(ctx, web, site(extra="<p>Blocks in Richmond.</p>"), dom="otherblocks.co.uk")
    assert [check_firm(ctx, x) for x in (a, b)] == ["rejected", "rejected"]
    monkeypatch.setitem(fixflags.ON, "area_districts", True)
    out = area.report(argparse.Namespace(days=14, examples=10, db=str(ctx.settings.db_path),
                                         cache=str(ctx.fetcher.cache_dir), fetch_extra=False))
    assert "area unknown: NOW IN AREA" in out and "acmeblocks.co.uk" in out and "otherblocks.co.uk" not in out
    res = area.sweep(ctx, apply=True)
    assert (res["looked"], res["in_area"], res["requeued"]) == (2, 1, 1)
    assert (row(ctx, a)["status"], row(ctx, b)["status"]) == ("found", "rejected")
    v = area.SWEEP_VERSION                                    # LEAD3: v3 (place names however written)
    assert ctx.db.kv_get(f"area{v}:{a}") and ctx.db.kv_get(f"area{v}:{b}") == "no"
    assert check_firm(ctx, a) == "verified"
    assert area.sweep(ctx, apply=True) is None                                # each firm once
