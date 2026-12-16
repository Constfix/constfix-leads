"""BLOCKB 16 Dec (lead): Ray's client Damp and Mould Solutions (dampmouldsolutions.co.uk), clients / firms in talks
(Reactik Services, FISco UK, AWJ Construction, Rightio, GPPM Group, Barosa, XL Property, Denar Property Management,
Northwood) and the biggest competitors (Xtra Maintenance, Dayco) are never cold-contacted, under any usual spelling -
and a list change reaches a running bot (the seed import runs only once)."""
import pytest

from leadbot.checker import rules, send_gate
from leadbot.hygiene import ClientGuard, guard_names
from leadbot.importer import COMPETITOR_NAMES, NEVER_COLD_DOMAINS, import_seed, sync_exclusions
from tests.test_checker_gate import gctx, mk  # noqa: F401  fixtures

NAMES = ["Damp and Mould Solutions Ltd", "DAMP & MOULD SOLUTIONS LIMITED", "Reactik Services Ltd", "REACTIK LTD",
         "FISCO (UK) LTD", "FISco UK", "AWJ Construction Ltd", "Rightio Ltd", "GPPM Group Ltd", "GPPM",
         "Barosa Property Management Ltd", "XL Property Services Ltd", "Denar Property Services Ltd",
         "Denar Property Management", "Northwood Lettings Ltd", "Xtra Maintenance Ltd", "XTRA MAINTENANCE LIMITED",
         "Dayco Ltd", "Great Portland Property Group", "Damp & Mould Solutions UK"]
DOMAINS = ["dampmouldsolutions.co.uk", "www.dampmouldsolutions.co.uk", "damp-mould-solutions.co.uk",
           "xl-property.co.uk", "xlproperty.co.uk", "gppmgroup.co.uk", "barosa.co.uk", "northwooduk.com",
           "denarpropertymanagement.co.uk", "awjconstruction.co.uk", "fiscouk.com", "reactikservicesltd.com",
           "rightio.co.uk"]


@pytest.mark.parametrize("name", NAMES)
def test_every_spelling_is_a_suppressed_name(ctx, name):
    assert rules.suppressed_name(ctx.db, name), name
    assert ClientGuard(guard_names(ctx)).match(name), name          # the nightly guard marks found firms excluded


@pytest.mark.parametrize("domain", DOMAINS)
def test_every_domain_and_its_twins_are_suppressed(ctx, domain):
    assert rules.suppressed_domain(ctx.db, domain), domain


def test_the_send_gate_refuses_them_and_still_passes_a_clean_firm(gctx):
    for i, n in enumerate(["Damp and Mould Solutions Ltd", "Xtra Maintenance Ltd", "Dayco Ltd", "Barosa Ltd"]):
        ok, why = send_gate(gctx, mk(gctx, n, f"clean-x{i}.co.uk"), "email")
        assert not ok and "suppressed name" in why, n
    ok, why = send_gate(gctx, mk(gctx, "Mould Busters Lettings", "dampmouldsolutions.co.uk"), "email")
    assert not ok and "suppressed" in why
    assert send_gate(gctx, mk(gctx, "Clean Estates", "cleanestates.co.uk"), "email")[0]      # control


def test_a_list_change_reaches_a_bot_whose_seed_was_imported_long_ago(ctx):
    """Live: kv seed_imported=1 since 14 Dec, so a name added to the lists afterwards never reached suppression."""
    new = [("name", "damp and mould solutions"), ("name", "xtra maintenance"), ("name", "dayco"),
           ("domain", "dampmouldsolutions.co.uk")]
    for k, v in new:                                    # the live table as it was before this change
        ctx.db.execute("DELETE FROM suppression WHERE kind=? AND value=?", (k, v))
    assert ctx.db.kv_get("seed_imported") == "1"
    import_seed(ctx.db, ctx.settings.seed_dir)          # every start
    for k, v in new:
        assert ctx.db.one("SELECT 1 FROM suppression WHERE kind=? AND value=?", (k, v)), v
    before = ctx.db.scalar("SELECT COUNT(*) FROM suppression")
    assert sync_exclusions(ctx.db, ctx.settings.seed_dir) == []      # nothing twice
    assert ctx.db.scalar("SELECT COUNT(*) FROM suppression") == before


def test_the_sync_only_adds(ctx):
    """An existing row (its reason, its source) is never changed by the sync."""
    ctx.db.execute("UPDATE suppression SET reason='Ray said so', source='telegram' WHERE kind='name' AND value='dayco'")
    sync_exclusions(ctx.db, ctx.settings.seed_dir)
    r = ctx.db.one("SELECT reason, source FROM suppression WHERE kind='name' AND value='dayco'")
    assert (r["reason"], r["source"]) == ("Ray said so", "telegram")
    assert set(COMPETITOR_NAMES) == {"Xtra Maintenance", "Dayco"} and "dampmouldsolutions.co.uk" in NEVER_COLD_DOMAINS
