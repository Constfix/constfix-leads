"""EMAIL1 17 Dec: firms verified before the out-of-area districts rule (ENH-A, release 0701) reach the send lanes
before the one-time re-judge (200 an hour, oldest first) does - live: a Basingstoke (RG21) letting agent was 16th in
the 08:00 cold-email order. The send gate now holds a firm whose stored postcode is in rules.OUT_DISTRICTS until the
re-judge of this version KEPT it. Fake firms only."""
import pytest

from leadbot.checker import fixflags, rejudge, rules, send_gate
from leadbot.checker.gate import out_of_area_hold

from test_checker_gate import gctx, mk  # noqa: F401 - the gate test fixtures (fake firm + Gmail-free context)


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    monkeypatch.setattr(fixflags, "ON", dict(fixflags.ON))


@pytest.mark.parametrize("pc", ["RG21 7DE", "GU34 1AA", "RG9 1AB", "CO10 2AB"])
@pytest.mark.parametrize("channel,kind", [("email", "first"), ("form", "first"), ("form", "rotation")])
def test_out_of_area_postcode_is_held_for_every_cold_kind(gctx, pc, channel, kind):  # noqa: F811
    fid = mk(gctx, "Example Residential", "example-res.co.uk", postcode=pc)
    ok, why = send_gate(gctx, fid, channel, kind)
    assert not ok and "outside our area" in why and rules.out_district(pc) in why


def test_hold_names_the_county(gctx):  # noqa: F811
    fid = mk(gctx, "Example Residential", "example-res.co.uk", postcode="RG21 7DE")
    firm = gctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))
    assert "Hampshire" in out_of_area_hold(gctx, firm)
    gctx.db.execute("UPDATE firms SET postcode='CO10 2AB' WHERE id=?", (fid,))
    assert "Suffolk" in out_of_area_hold(gctx, gctx.db.one("SELECT * FROM firms WHERE id=?", (fid,)))


def test_kept_by_the_rejudge_is_not_held(gctx):  # noqa: F811
    fid = mk(gctx, "Example Residential", "example-res.co.uk", postcode="RG21 7DE")
    gctx.db.kv_set(f"{rejudge.KV}{fid}", "kept")                  # its own site showed an in-area postcode
    firm = gctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))
    assert out_of_area_hold(gctx, firm) is None
    for mark in ("no_site", "error"):                              # not judged on its pages: still held
        gctx.db.kv_set(f"{rejudge.KV}{fid}", mark)
        assert out_of_area_hold(gctx, gctx.db.one("SELECT * FROM firms WHERE id=?", (fid,)))


@pytest.mark.parametrize("pc", ["RG1 1AA", "RG12 1AA", "GU1 1AA", "CM15 9AU", "HP20 2JE", "SW16 4LW", None, ""])
def test_in_area_and_missing_postcodes_are_not_held(gctx, pc):  # noqa: F811
    fid = mk(gctx, "Example Residential", "example-res.co.uk", postcode=pc)
    firm = gctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))
    assert out_of_area_hold(gctx, firm) is None


def test_switch_off_means_no_hold(gctx):  # noqa: F811
    fixflags.ON["area_county_districts"] = False
    fid = mk(gctx, "Example Residential", "example-res.co.uk", postcode="RG21 7DE")
    assert out_of_area_hold(gctx, gctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))) is None
