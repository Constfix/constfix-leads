"""Segment from official records (agent 6, idea #5): a thin site that shows no target type still passes the segment
test when an official record says the firm is one (block companies care of it, SIC 68320 in our bulk table, TPI / FIA
member, TPO member with a management name). Every other check still runs. Past segment rejects with a record go back
to the checker once per firm."""
import pytest

from leadbot.checker import records
from leadbot.finder import agents, ch_bulk
from tests.test_checker import add_firm, firm, web  # noqa: F401
from tests.test_false_rejects import ch_item, run, site_pages

THIN = "<h1>Welcome</h1><p>Friendly, reliable and local. Call the office to talk to the team.</p>"
COMPETITOR = ("<h1>Plumbing and electrical repairs</h1><p>Our plumbers and electricians fix leaks, boilers and "
              "rewires. Emergency plumber and electrician call-outs, drainage and roofing repairs.</p>")


def _firm(ctx, **kw):
    return firm(ctx, add_firm(ctx, kw.pop("name", "Acme Residential"), kw.pop("domain", "acme.co.uk"), **kw))


def _bulk(ctx, no, name, sic="68320", area="E", pc="E8 1AA"):
    ch_bulk.ensure_table(ctx)
    ctx.db.execute("INSERT INTO ch_bulk(company_no, name, name_norm, sic, segment, postcode, area, state) "
                   "VALUES (?,?,?,?,?,?,?,'done')", (no, name, " ".join(ch_bulk.name_tokens(name)), sic, "core", pc,
                                                     area))


# ------------------------------------------------------------------ the records
def test_directory_memberships(ctx):
    assert records.record_segment(ctx, _firm(ctx, source="directory:tpi"))[0] == "core"
    assert records.record_segment(ctx, _firm(ctx, domain="f.co.uk", source="directory:fia"))[0] == "finders"
    assert records.record_segment(ctx, _firm(ctx, name="Acme Block Management", domain="t.co.uk",
                                             source="directory:tpo"))[0] == "core"
    assert records.record_segment(ctx, _firm(ctx, name="Acme Homes", domain="t2.co.uk", source="directory:tpo")) is None
    assert records.record_segment(ctx, _firm(ctx, domain="x.co.uk", source="brave")) is None


def test_block_companies_care_of_the_firm(ctx):
    agents.ensure_table(ctx)
    ctx.db.execute("INSERT INTO ch_agents(key, label, blocks) VALUES ('kestrel residential', 'KESTREL RESIDENTIAL', 4)")
    rec = records.record_segment(ctx, _firm(ctx, name="Kestrel Residential Ltd", domain="k.co.uk"))
    assert rec[0] == "core" and "4 block companies" in rec[2]
    f = _firm(ctx, name="Other Name", domain="o.co.uk")
    ctx.db.execute("INSERT INTO ch_agents(key, label, blocks, firm_id) VALUES ('zz', 'ZZ', 1, ?)", (f["id"],))
    assert "1 block company" in records.record_segment(ctx, f)[2]


def test_sic_68320_by_number_or_distinct_name_in_area(ctx):
    _bulk(ctx, "07000001", "KESTREL MANAGEMENT SERVICES LTD")
    assert records.record_segment(ctx, _firm(ctx, name="Anything", domain="a.co.uk", company_no="07000001"))[0] == "core"
    assert records.record_segment(ctx, _firm(ctx, name="Kestrel Management Services Ltd", domain="b.co.uk",
                                             postcode="E2 7AA"))[0] == "core"
    assert records.record_segment(ctx, _firm(ctx, name="Kestrel Management Services Ltd", domain="c.co.uk",
                                             postcode="SE1 1AA")) is None              # another area: not this company
    _bulk(ctx, "07000002", "ACME LTD", sic="68320")
    assert records.record_segment(ctx, _firm(ctx, name="Acme Ltd", domain="d.co.uk")) is None   # plain name: no
    _bulk(ctx, "07000003", "BIRCH LETTINGS LTD", sic="68310")
    assert records.record_segment(ctx, _firm(ctx, name="X", domain="e.co.uk", company_no="07000003")) is None


# ------------------------------------------------------------------ in the checker
def test_thin_site_with_a_record_passes_the_segment_test(ctx, web):
    web["sites"]["acmetpi.co.uk"] = site_pages("Acme Residential", THIN,
                                               "<p>Acme Residential Ltd. Company No. 09100001. London E8 1AA</p>")
    web["ch"]["09100001"] = ch_item("ACME RESIDENTIAL LIMITED", "09100001")
    fid = add_firm(ctx, "Acme Residential", "acmetpi.co.uk", source="directory:tpi")
    _, f = run(ctx, web, fid, set())                                   # the fix off: the old reject
    assert (f["reject_reason"] or "").startswith("no target segment fit")
    _, f = run(ctx, web, fid, None)                                    # production
    assert not (f["reject_reason"] or "").startswith("no target segment fit"), f["reject_reason"]
    assert f["status"] == "verified" and f["segment"] == "core"


def test_record_never_overrides_a_competitor(ctx, web):
    web["sites"]["fixit.co.uk"] = site_pages("Fixit Property", COMPETITOR,
                                             "<p>Fixit Property Ltd. Company No. 09100002. London E8 1AA</p>")
    web["ch"]["09100002"] = ch_item("FIXIT PROPERTY LIMITED", "09100002")
    fid = add_firm(ctx, "Fixit Property", "fixit.co.uk", source="directory:tpi")
    _, f = run(ctx, web, fid, None)
    assert f["status"] == "rejected" and f["reject_reason"] == "repair contractor that competes with us"


# ------------------------------------------------------------------ the sweep
@pytest.fixture
def rejects(ctx):
    a = add_firm(ctx, "Acme Residential", "acme.co.uk", source="directory:tpi", status="rejected",
                 reject_reason=records.SEGMENT_REJECT)
    b = add_firm(ctx, "Plain Firm", "plain.co.uk", source="brave", status="rejected",
                 reject_reason=records.SEGMENT_REJECT)
    c = add_firm(ctx, "Other Reject", "other.co.uk", source="directory:tpi", status="rejected",
                 reject_reason="outside area (London and the towns within about an hour of it)")
    return a, b, c


def test_sweep_dry_run_then_once_per_firm(ctx, rejects):
    a, b, c = rejects
    dry = records.sweep(ctx)
    assert dry["found"] == 1 and dry["requeued"] == 0 and firm(ctx, a)["status"] == "rejected"
    res = records.sweep(ctx, apply=True)
    assert res["requeued"] == 1
    fa = firm(ctx, a)
    assert fa["status"] == "found" and fa["segment"] == "core" and "TPI" in fa["firm_type"]
    assert firm(ctx, b)["status"] == "rejected" and firm(ctx, c)["status"] == "rejected"
    ctx.db.execute("UPDATE firms SET status='rejected', reject_reason=? WHERE id=?", (records.SEGMENT_REJECT, a))
    assert records.sweep(ctx, apply=True)["requeued"] == 0             # once per firm


def test_sweep_switch(ctx, rejects, monkeypatch):
    from leadbot.checker import fixflags
    monkeypatch.setitem(fixflags.ON, "segment_record", False)
    assert records.sweep(ctx, apply=True) == {"enabled": False}
