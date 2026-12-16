"""BLOCKB 16 Dec (research R2 round 2, safety flag): #1363 'Premier Block Management Ltd' (pbm-property.com) was 4th in
the 17 Dec email order; the exclude list holds its old domain premierblockmanagement.co.uk (not its name). A firm whose
name spells an excluded domain is that excluded firm under another domain: never contacted."""
import pytest

from leadbot.checker import rules, send_gate
from tests.test_checker_gate import gctx, mk  # noqa: F401  fixtures


@pytest.mark.parametrize("name", ["Premier Block Management Ltd", "PREMIER BLOCK MANAGEMENT LIMITED",
                                  "Premier Block-Management", "Quick Lettings Ltd"])       # quick-lettings twin too
def test_a_name_that_spells_an_excluded_domain_is_suppressed(gctx, name):
    assert rules.suppressed_name(gctx.db, name)


@pytest.mark.parametrize("name", ["Premier Block Managers Ltd", "Premier Lettings", "Acme Block Management Ltd",
                                  "Clean Estates Ltd", "Fry Ltd"])                         # 'fry' under 5 letters
def test_other_names_are_not(gctx, name):
    assert rules.name_spells_excluded_domain(gctx.db, name) is None


def test_the_send_gate_refuses_the_twin_and_passes_a_clean_firm(gctx):
    # the lead also listed this firm by hand (domain + name, 16 Dec): taken out here to prove the general rule
    gctx.db.execute("DELETE FROM suppression WHERE value IN ('pbm-property.com', 'premier block management')")
    ok, why = send_gate(gctx, mk(gctx, "Premier Block Management Ltd", "pbm-property.com"), "email")
    assert not ok and ("premierblockmanagement.co.uk" in why or "pbm-property.com" in why)   # lead 16 Dec: the new domain
    # is also on the exclude list now; either reason is a refusal (old code: sent, domain-only exclusion)
    assert send_gate(gctx, mk(gctx, "Clean Estates", "cleanestates.co.uk"), "email")[0]
