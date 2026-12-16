"""LEAD3 16 Dec (BOARD BUG QUEUE 'area unknown' / 'outside area'): our own place names written another way on a site
count - a typographic apostrophe (Shepherd’s Bush), '&' for 'and' (Kensington & Chelsea), hyphens
(Richmond-upon-Thames), 'St.' (St. Albans), a non-breaking space, an all-capitals footer (CROYDON). No new place: the
area itself, closeness and the 'own postcode decides' rule are unchanged. Plus a read-only diag report of the signs
the area check does not use (postcode only in the page source, 'London W12', landline) to size the next miss."""
import argparse

import pytest

from leadbot.checker import area, check_firm, rules
from tests.test_area import firm, site
from tests.test_landlords import row, web  # noqa: F401  (web is a fixture)


@pytest.mark.parametrize("words", [
    "Blocks managed across Kensington &amp; Chelsea.",
    "Our office is in Shepherd’s Bush.",
    "Lettings in Richmond-upon-Thames.",
    "Serving St. Albans and Hertfordshire.",
    "Covering Tower Hamlets.",
    "OFFICE: 4 HIGH STREET, CROYDON",
])
def test_our_place_names_however_they_are_written(ctx, web, words):
    fid = firm(ctx, web, site(extra=f"<p>{words}</p>"))
    assert check_firm(ctx, fid) == "verified", row(ctx, fid)["reject_reason"]       # old: 'area unknown'


@pytest.mark.parametrize("words", ["We are reading the market.", "FURTHER READING", "sutton hoo", "Healing hands",
                                   "Brentwood is not Brent"])
def test_ordinary_words_and_other_places_still_do_not_count(words):
    places = ["Reading", "Sutton", "Ealing", "Brent"]
    hit = rules.best_area([], places, words)[2]
    assert hit in (None, "Brent") and (hit is None or words.endswith("Brent"))


def test_own_far_postcode_still_decides(ctx, web):
    fid = firm(ctx, web, site(footer="1 Market Street, Leicester LE1 3TE",
                              extra="<p>Clients in Kensington &amp; Chelsea</p>"))
    assert check_firm(ctx, fid) == "rejected" and row(ctx, fid)["reject_reason"] == area.OUTSIDE


def test_misses_report_shows_signs_it_does_not_use(ctx, web):
    a = firm(ctx, web, site(extra="<script>var shop={footer:'1 uxbridge road, w12 8aa'};</script>"))
    b = firm(ctx, web, site(extra="<p>Find us: Goldhawk Road, London W12</p>"), dom="otherblocks.co.uk")
    assert [check_firm(ctx, x) for x in (a, b)] == ["rejected", "rejected"]
    out = area.misses(argparse.Namespace(days=9, examples=10, db=str(ctx.settings.db_path),
                                         cache=str(ctx.fetcher.cache_dir)))
    assert "area unknown: postcode of ours only in the page source" in out
    assert "area unknown: London postcode district written alone" in out
    assert "acmeblocks.co.uk" in out and "otherblocks.co.uk" in out
    assert row(ctx, a)["status"] == "rejected"                     # read-only: nothing placed


def test_misses_flag_is_allowlisted():
    import importlib.util
    import sys
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("upd_core_l3", Path(__file__).parents[1] / "deploy/updater/core.py")
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core_l3"] = core
    spec.loader.exec_module(core)
    assert core.parse_request("leadbot checker.area --report --misses --days 3 --examples 30\n")


def test_past_rejects_are_decided_again_once():
    assert area.SWEEP_VERSION >= "3"
