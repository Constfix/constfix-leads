"""BLOCKB R1-R3 (research R2 round 3, safety audit of the next 7 days):
R1 - #58 'LMV Properties' slipped past the never-cold name 'Lmv Property' (plural); names fold singular / plural and
     '&' / 'and', Ltd / Limited already ignored.
R2 - #58's website lmvproperty.co.uk spells the excluded name: a domain whose label is an excluded name is excluded.
R3 - #1374 austinrees.com / #315 madisonbrook.com: the excluded austinrees.co.uk / madisonbrook.co.uk on another
     ending - an excluded domain's label is excluded on any ending (hyphen / www twins too)."""
import pytest

from leadbot.checker import rules, send_gate
from leadbot.hygiene import ClientGuard, guard_names
from tests.test_checker_gate import gctx, mk  # noqa: F401  fixtures


@pytest.mark.parametrize("name,listed", [("LMV Properties", "Lmv Property"), ("LMV PROPERTIES LIMITED", "Lmv Property"),
                                         ("Homes of Heaven Ltd", "Homes of Heaven"),
                                         ("Rent My Blocks", "Rent My Block"), ("Petty Son and Prestwich",
                                                                               "Petty Son & Prestwich"),
                                         ("Day & Bell Lettings", "Day and Bell"),
                                         ("Smith Estate Agents", "Smith Estates Agent")])
def test_r1_singular_plural_and_ampersand(name, listed):
    assert rules.matches_name(name, listed)


@pytest.mark.parametrize("name,listed", [("Mayfordsville Ltd", "Mayfords"), ("Glass Homes", "Glas Homes"),
                                         ("Crabtrees Garden Centre", "Crabtree"), ("Mayford Lets", "Mayfords"),
                                         ("Urangutan Lets", "Urang"), ("Lawson Lettings", "Lawsons & Daughters")])
def test_r1_still_whole_words(name, listed):
    assert not rules.matches_name(name, listed)


def test_r1_the_live_case_is_caught_by_the_checker_gate_and_the_nightly_guard(gctx):
    # the lead also listed 'Lmv Properties' and lmvproperty.co.uk by hand (16 Dec): taken out to prove the folding
    gctx.db.execute("DELETE FROM suppression WHERE value IN ('lmv properties', 'lmvproperty.co.uk')")
    assert rules.suppressed_name(gctx.db, "LMV Properties") == "lmv property"      # old code: None
    assert ClientGuard(guard_names(gctx)).match("LMV Properties")
    ok, why = send_gate(gctx, mk(gctx, "LMV Properties", "lmv-lettings-example.co.uk"), "email")
    assert not ok and ("suppressed name 'lmv property'" in why or "suppressed name 'lmv properties'" in why)


@pytest.mark.parametrize("domain", ["lmvproperty.co.uk", "www.lmvproperty.co.uk", "lmv-property.com",
                                    "lmvproperties.co.uk", "rentmyblock.co.uk", "homesofheaven.com"])
def test_r2_a_domain_that_spells_an_excluded_name(gctx, domain):
    gctx.db.execute("DELETE FROM suppression WHERE value IN ('lmv properties', 'lmvproperty.co.uk')")   # by-hand rows
    assert rules.suppressed_domain(gctx.db, domain), domain                    # old code: None


@pytest.mark.parametrize("domain", ["austinrees.com", "madisonbrook.com", "austin-rees.london", "www.madisonbrook.uk",
                                    "quicklettings.com"])
def test_r3_an_excluded_domain_on_any_ending(gctx, domain):
    gctx.db.execute("DELETE FROM suppression WHERE value IN ('austinrees.com', 'madisonbrook.com')")   # by-hand rows
    assert rules.suppressed_domain(gctx.db, domain), domain                    # old code: None


@pytest.mark.parametrize("domain", ["austinreesestates.co.uk", "madison.co.uk", "lsh.com", "fry.com",
                                    "cleanestates.co.uk", "lmvp.co.uk", "acmeblockmanagement.co.uk"])
def test_r2_r3_leave_other_domains_alone(gctx, domain):
    assert rules.suppressed_domain(gctx.db, domain) is None, domain


def test_the_send_gate_refuses_the_live_twins(gctx):
    for i, (name, dom) in enumerate([("Austin Rees Limited", "austinrees.com"), ("Madison Brook", "madisonbrook.com"),
                                     ("LMV Properties", "lmvproperty.co.uk")]):
        ok, why = send_gate(gctx, mk(gctx, name, dom), "email")
        assert not ok and "suppressed" in why, (name, why)
    assert send_gate(gctx, mk(gctx, "Clean Estates", "cleanestates.co.uk"), "email")[0]
