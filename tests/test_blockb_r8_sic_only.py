"""BLOCKB R8 (research R2 round 3): ~90 firms were verified ONLY on the Companies House SIC 68320 label - their own
site showed no target type (#2725 Thames Water Property Services, #2989 BooBoo Plant Hire, serviced offices, parking)
- ~55 of them in the next week's email lane. The SIC code alone no longer makes a target: the checker goes on to the
AI segment, the send gate refuses a firm verified that way, and those firms are checked once more."""
import json

from leadbot.checker import records, send_gate
from tests.test_checker_gate import gctx, mk  # noqa: F401  fixtures
from tests.test_segment_record import _bulk, _firm, run, site_pages, THIN, add_firm, ch_item, web  # noqa: F401

SIC_EV = {"segment": "core", "segment_from": "record",
          "segment_record": "Companies House: THAMES WATER PROPERTY SERVICES LIMITED is registered as SIC 68320 "
                            "(property management)"}


def _verified(ctx, fid, ev):
    ctx.db.log_event("verified", fid, "checker", ev)


def test_the_send_gate_refuses_a_firm_verified_on_the_sic_code_alone(gctx):
    fid = mk(gctx, "Thames Water Property Services", "thameswater.co.uk", firm_type=records.SIC_LABEL)
    _verified(gctx, fid, SIC_EV)
    ok, why = send_gate(gctx, fid, "email")
    assert not ok and "verified only on its SIC code" in why          # old code: sent
    other = mk(gctx, "Acme Block Management", "acmeblocks.co.uk", firm_type=records.SIC_LABEL)
    _verified(gctx, other, {"segment": "core", "segment_from": "rules"})          # the site showed a target type
    assert send_gate(gctx, other, "email")[0]


def test_sic_only_firms_go_back_to_the_checker_once(gctx):
    a = mk(gctx, "BooBoo Plant Hire", "booboo.co.uk", firm_type=records.SIC_LABEL)
    _verified(gctx, a, SIC_EV)
    b = mk(gctx, "Real Lettings", "reallettings.co.uk", firm_type=records.SIC_LABEL)
    _verified(gctx, b, {"segment": "core", "segment_from": "rules"})
    c = mk(gctx, "Contacted Plant", "contactedplant.co.uk", firm_type=records.SIC_LABEL)
    _verified(gctx, c, SIC_EV)
    gctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES (?,?,?,?,?,?)",
                   (c, "email", "first", "x", "sent", "2026-12-14 10:00:00"))
    assert records.requeue_sic_only(gctx) == 1
    st = {r["id"]: r["status"] for r in gctx.db.all("SELECT id, status FROM firms WHERE id IN (?,?,?)", (a, b, c))}
    assert st == {a: "found", b: "verified", c: "verified"}           # c: engaged - the gate holds it instead
    ev = json.loads(gctx.db.scalar("SELECT data FROM events WHERE type='sic_only_recheck' AND firm_id=?", (a,)))
    assert ev["was"]["firm_type"] == records.SIC_LABEL
    gctx.db.execute("UPDATE firms SET status='verified' WHERE id=?", (a,))
    assert records.requeue_sic_only(gctx) == 0                        # once per firm


def test_the_sic_record_no_longer_decides_the_segment(ctx, web):
    """A thin site whose only target sign is SIC 68320: no longer verified on that (no AI here -> no target fit);
    a TPI member with the same thin site still passes on its membership record."""
    web["sites"]["thinco.co.uk"] = site_pages("Thinco", THIN, "<p>Thinco Ltd. Company No. 09100002. London E8 1AA</p>")
    web["ch"]["09100002"] = ch_item("THINCO LIMITED", "09100002")
    _bulk(ctx, "09100002", "THINCO LIMITED")
    fid = add_firm(ctx, "Thinco", "thinco.co.uk", source="ch_bulk", company_no="09100002")
    _, f = run(ctx, web, fid, None)
    assert (f["reject_reason"] or "").startswith("no target segment fit"), f["reject_reason"]   # old code: verified
    assert records.sic_only(records.record_segment(ctx, f))                                    # the record is there
    web["sites"]["acmetpi.co.uk"] = site_pages("Acme Residential", THIN,
                                               "<p>Acme Residential Ltd. Company No. 09100001. London E8 1AA</p>")
    web["ch"]["09100001"] = ch_item("ACME RESIDENTIAL LIMITED", "09100001")
    tpi = add_firm(ctx, "Acme Residential", "acmetpi.co.uk", source="directory:tpi")
    _, f = run(ctx, web, tpi, None)
    assert not (f["reject_reason"] or "").startswith("no target segment fit"), f["reject_reason"]
