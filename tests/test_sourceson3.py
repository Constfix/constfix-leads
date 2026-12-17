"""SOURCES-ON3 17 Dec (live after release 1909: 10 of the first 88 CQC firms checked were 'outside area' - a home in
Chesterfield S40 whose provider's head office is in Harrow): the care home itself must be in our area; the head office
counts only for a location with no postcode. RULES_VERSION 3 reads the file once more."""
import pytest

from leadbot.finder import cqc as Q
from tests.test_blockb_cqc import ods
from tests.test_sourceson2 import HEAD


def loc(lid, pid, name, pc, hq):
    return [lid, "Y", "40", pc, "", "-", pid, name, "Social Care Org", "Organisation", "01234567", "", hq,
            f"www.{name.lower().replace(' ', '')}.co.uk"]


@pytest.fixture
def file(tmp_path):
    p = tmp_path / "locations.ods"
    p.write_bytes(ods([HEAD] + [loc("A1", "P1", "Local Home", "SE1 7PB", "SE1 7PB"),
                                loc("A2", "P2", "Far Home", "S40 4AA", "HA1 1AA"),      # home far away, HQ in Harrow
                                loc("A3", "P3", "No Postcode Home", "", "CR0 1AA"),     # no location postcode: HQ
                                loc("A4", "P4", "Mixed Homes", "LS1 4DY", "LS1 4DY"),
                                loc("A5", "P4", "Mixed Homes", "KT1 1AA", "LS1 4DY")]))   # one of two homes here
    return p


def test_the_care_home_itself_must_be_in_our_area(ctx, file):
    kept = {k["name"]: k for k in Q.read(file, Q.cfg(ctx))}
    assert set(kept) == {"Local Home", "No Postcode Home", "Mixed Homes"}            # old code: + 'Far Home'
    assert kept["Mixed Homes"]["homes"] == 1 and kept["Mixed Homes"]["area"] == "KT"
    assert kept["No Postcode Home"]["area"] == "CR"


def test_new_rules_read_the_file_once_more(ctx):
    ctx.db.kv_set("cqc_loaded_on", ctx.now().date().isoformat())
    ctx.db.kv_set("cqc_rules", "2")                                                  # loaded with release 1909's rules
    assert Q.RULES_VERSION == "3" and Q._due(ctx, Q.cfg(ctx)) is True
