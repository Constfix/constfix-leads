"""BLOCKB 16 Dec (research R1 round 2, card N1): residents' block companies misfiled under SIC 81100 'combined
facilities support' (6 of the first 20 London ones) go to rmc_self like the SIC 98000 ones - same rules (own website,
generic addresses only, agent-run blocks hand their agent on). 81100 is mostly facilities-management firms, so only a
plainly block-company name counts there, and a firm found that way keeps the checker's competitor drop."""
import json

import pytest

from leadbot.checker import check_firm
from leadbot.finder import guess, rmc_self
from leadbot.finder.store import Store
from tests.test_block1_checker import add_block, block, firm, page, web, FOOT, FORM, OWN  # noqa: F401  fixtures
from tests.test_block1_rmc_self import item


@pytest.mark.parametrize("name", ["ELM ROAD MANAGEMENT COMPANY LIMITED", "WESTBOURNE TERRACE LESSEES LIMITED",
                                  "ARCHER MANSIONS LIMITED", "12 GEOFFREY ROAD LIMITED", "ELM COURT MANAGEMENT LIMITED",
                                  "KEELING HOUSE RESIDENTS COMPANY LTD", "1-9 BELVEDERE COURT LIMITED",
                                  "THE CEDARS FREEHOLD LIMITED", "KEELING HOUSE RTM COMPANY LIMITED"])
def test_block_company_names_under_81100(name):
    assert rmc_self.block_kind(name, ["81100"]) in ("rmc", "rtm"), name      # old code: None (only 98000 / RTM)


@pytest.mark.parametrize("name", ["ACME FACILITIES MANAGEMENT LTD", "CITY FM SERVICES LTD", "ARENA HOUSE LIMITED",
                                  "PRIME SUPPORT LTD", "LONDON PROPERTY MANAGEMENT LTD", "GREEN GARDENS LTD",
                                  "ABC MAINTENANCE COMPANY LTD", "XYZ CLEANING CONTRACTORS LTD",
                                  "ELM COURT BLOCK MANAGEMENT LTD", "SMITH ESTATES LTD", "LOUGHFIELD LIMITED",
                                  "CANARY WHARF FACILITIES LTD", "TOWER SECURITY LTD", "ARCHER COURT REPAIRS LTD"])
def test_facilities_firms_and_agents_under_81100_are_never_blocks(name):
    assert rmc_self.block_kind(name, ["81100"]) is None, name


def test_other_codes_unchanged():
    assert rmc_self.block_kind("ARCHER MANSIONS LIMITED", ["68320"]) is None
    assert rmc_self.block_kind("ARCHER MANSIONS LIMITED", ["98000"]) == "rmc"


def test_81100_slices_come_after_the_old_ones_and_can_be_switched_off(ctx):
    on, off = rmc_self.slices(()), rmc_self.slices((), sic_81100=False)
    keys = [s["key"] for s in on]
    assert keys[:len(off)] == [s["key"] for s in off]                       # appended at the end
    fm = on[len(off):]
    assert fm and all(s["params"] == {"sic_codes": "81100", "location": s["key"].split(" ", 1)[1]} for s in fm)
    assert "sic:81100 London" in keys and len(fm) == len([k for k in keys if k.startswith("name:rtm ")])
    towns = rmc_self._towns(ctx)
    assert len(rmc_self._slices(ctx)) == len(rmc_self.slices(towns))                       # on by default
    ctx.tunables.get = lambda *a, default=None: {"sic_81100": False} if a == ("finder", "rmc_self") else default
    assert len(rmc_self._slices(ctx)) == len(rmc_self.slices(rmc_self._towns(ctx), sic_81100=False))


def test_a_round_in_progress_goes_on_when_the_81100_slices_are_added(ctx):
    old = [s["key"] for s in rmc_self.slices((), sic_81100=False)]
    new = rmc_self.slices(())
    ctx.db.kv_set("rmc_self_scan", json.dumps({"sig": rmc_self._sig(old), "round": "2026-12-16", "i": 40,
                                               "start": 500, "finished": None}))
    st = rmc_self._scan_state(ctx, new)
    assert (st["i"], st["start"], st["round"]) == (40, 500, "2026-12-16") and st["sig"] == rmc_self._sig(
        [s["key"] for s in new])
    # a round that had finished the old slices reads the new ones next, not everything again
    ctx.db.kv_set("rmc_self_scan", json.dumps({"sig": rmc_self._sig(old), "round": "2026-12-16", "i": len(old),
                                               "start": 0, "finished": "2026-12-16"}))
    st = rmc_self._scan_state(ctx, new)
    assert st["i"] == len(old) and st["finished"] is None
    # any other change still starts a new round
    ctx.db.kv_set("rmc_self_scan", json.dumps({"sig": "something-else", "round": "2026-12-01", "i": 40, "start": 0}))
    assert rmc_self._scan_state(ctx, new)["i"] == 0


def test_an_81100_block_is_recorded_and_its_firm_carries_the_mark(ctx, monkeypatch):
    rmc_self.ensure_table(ctx)
    rec = rmc_self.classify(ctx, item("81000001", "ARCHER MANSIONS LIMITED", "NW3 1AA", sic="81100",
                                      address_line_1="Flat 2 Archer Mansions"))
    assert rec and rec["sic"] == "81100" and rec["office"] == "block"
    assert rmc_self._record(ctx, rec, "2026-12-16") == 1
    assert rmc_self.classify(ctx, item("98000001", "ELM COURT MANAGEMENT COMPANY LIMITED", "N1 1AA"))["sic"] is None
    monkeypatch.setattr(guess, "guess_many", lambda ctx_, rows, **kw: [
        guess.Guess("https://archermansions.co.uk/", 1, 0.1, "company number on the site", {}, "company_no")
        for _ in rows])
    s = Store(ctx)
    ids, _ = rmc_self.discover(ctx, s, 5, budget_s=30)
    assert len(ids) == 1
    found = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='found' AND firm_id=?", (ids[0],)))
    assert found["site_hints"]["fm_sic"] is True


def test_the_table_gets_the_new_column_on_a_live_database(ctx):
    ctx.db.executescript(rmc_self.SCHEMA)                                 # as created by the live release
    assert "sic" not in {r["name"] for r in ctx.db.all("PRAGMA table_info(rmc_self)")}
    rmc_self.ensure_table(ctx)
    rmc_self.ensure_table(ctx)                                            # twice: no error
    assert "sic" in {r["name"] for r in ctx.db.all("PRAGMA table_info(rmc_self)")}


def test_a_block_found_under_81100_keeps_the_competitor_drop(block):
    """The same thin 'maintenance' site a SIC 98000 block keeps (test_block1_checker) is a contractor when the
    company came from SIC 81100."""
    ctx, web = block
    web["sites"]["archercourt.co.uk"] = page(
        "Archer Court - maintenance company and maintenance contractor news",
        "<p>Our maintenance contractor visits monthly. Property maintenance updates. Maintenance services.</p>" + FOOT,
        f"<p>Email {OWN}</p>{FORM}")
    fid = add_block(ctx)
    ctx.db.log_event("found", fid, "finder", {"site_hints": {"fm_sic": True}})
    assert check_firm(ctx, fid) == "rejected"
    assert firm(ctx, fid)["reject_reason"] == "repair contractor that competes with us"


def test_measure_counts_the_81100_slices_on_their_own(ctx):
    items = [item("81000001", "ARCHER MANSIONS LIMITED", "NW3 1AA", sic="81100", address_line_1="Flat 2 Archer Mansions"),
             item("81000002", "ACME FACILITIES MANAGEMENT LTD", "NW3 1AB", sic="81100")]
    lines = []
    res = rmc_self.measure(ctx, lambda p: {"items": items if p.get("sic_codes") == "81100" else [], "hits": 2},
                           pages=12, out=lines.append, pause_s=0)
    g = res["groups"][rmc_self.FM_GROUP]
    assert g["read"] >= 1 and g["blocks"] == g["read"]                     # the FM firm is never counted
    assert res["estimate_81100"]["blocks"] > 0 and res["estimate"]["blocks"] == 0
    assert any(ln.startswith("  SIC 81100 total (new)") for ln in lines)
    assert ctx.db.one("SELECT 1 FROM sqlite_master WHERE name='rmc_self'") is None   # nothing stored


def test_report_line(ctx):
    rmc_self.ensure_table(ctx)
    rec = rmc_self.classify(ctx, item("81000001", "ARCHER MANSIONS LIMITED", "NW3 1AA", sic="81100",
                                      address_line_1="Flat 2 Archer Mansions"))
    rmc_self._record(ctx, rec, "2026-12-16")
    assert "found under SIC 81100 (block-company names only): 1, not agent-run 1" in rmc_self.report(ctx.db)
