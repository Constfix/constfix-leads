"""LEAD3 16 Dec (research R1 card A1; Ray approved the lead type, NOT the wording): contractors that SUBCONTRACT.

The checker drops every 'repair contractor that competes with us' (live: 47 in 7 days). checker/subcontract.py judges
whether such a firm gives work out (subcontractor / supply-chain page, own clients, several trades, CHAS /
SafeContractor / ISO, accounts larger than micro) or is a one-man / consumer trader ('no job too small', one trade,
Checkatrade badges). Switch limits contact_rules.subcontract_lane (false): while off NOTHING changes. Sending also needs
writer.SUBCONTRACT_WORDING_APPROVED (Ray's draft, NOT APPROVED); never their subcontractor application form."""
import json

import pytest

from leadbot.checker import check_firm, gate, subcontract as S
from leadbot.outreach_mail import writer
from tests.test_checker import add_firm, firm, web  # noqa: F401  fixtures / helpers

FM_HOME = """<html><head><title>Brightwell Property Services | Property maintenance and facilities management</title>
<meta name="description" content="Property maintenance and facilities management across London."></head><body>
<nav><a href="/contact-us">Contact</a> <a href="/subcontractors">Subcontractor application</a></nav>
<h1>Property maintenance for managing agents and letting agents</h1>
<p>Reactive maintenance contracts and planned preventative maintenance for managing agents, letting agents,
housing associations and local authorities across London.</p>
<p>Plumbing, electrical, roofing, carpentry, decorating and drainage. CHAS and SafeContractor accredited.</p>
<p>Subcontractors wanted: join our supply chain.</p>
<footer>Brightwell Property Services Ltd, Company No. 01234567, 2 Mare Street, London E8 1AA.</footer></body></html>"""
FM_CONTACT = """<html><body><h2>Contact us</h2><p>Email info@brightwellps.co.uk</p>
<form action="/send" method="post"><input name="name"><input name="email"><textarea name="message"></textarea>
<button>Send</button></form></body></html>"""
FM_APPLY = """<html><body><h2>Subcontractor application</h2><form action="/apply" method="post"><input name="company">
<textarea name="trades"></textarea><button>Apply</button></form></body></html>"""
CH_FM = {"company_name": "BRIGHTWELL PROPERTY SERVICES LTD", "company_number": "01234567", "company_status": "active",
         "type": "ltd", "registered_office_address": {"postal_code": "E8 1AA"},
         "accounts": {"last_accounts": {"type": "small", "made_up_to": "2026-03-31"}}}


def _fm_site(web):
    web["sites"]["brightwellps.co.uk"] = {"/": FM_HOME, "/contact-us": FM_CONTACT, "/subcontractors": FM_APPLY}
    web["ch"]["01234567"] = CH_FM


# ---------------------------------------------------------------- the judge
REACTIVE = ("Reactive maintenance and planned maintenance for managing agents, housing associations and local "
            "authorities. Plumbing, electrical, roofing, carpentry and decorating. CHAS and SafeContractor accredited. "
            "Subcontractors wanted - join our supply chain.")


def test_firm_that_gives_work_out_is_a_lead():
    v = S.judge("Brightwell Property Services Ltd", "property maintenance", REACTIVE)
    assert v.lead and v.score >= S.LEAD_SCORE
    assert any(s.startswith("subcontract page") for s in v.signals) and "5 trades" in v.signals


def test_link_to_a_subcontractor_page_counts_without_the_wording():
    html = '<a href="/subcontractors">Subcontractor application</a><a href="/careers">Careers</a>'
    text = "Maintenance for managing agents. Plumbing, electrical, roofing and decorating."
    v = S.judge("Brightwell Ltd", "", text, [("https://brightwell.example/", html)])
    assert v.lead and "subcontract page: Subcontractor application" in v.signals
    assert not S.judge("Brightwell Ltd", "", text).lead                     # without the page: not enough


@pytest.mark.parametrize("text,why", [
    ("No job too small! Plumbing, electrical, carpentry, decorating for managing agents. CHAS. Subcontractors wanted.",
     "no job too small"),
    ("I am a fully insured plumber covering North London. Plumbing, heating, bathrooms, tiling.", "one-man trader"),
    ("Find us on Checkatrade. Plumbing, electrical, roofing and decorating for managing agents.", "badge"),
    ("Sole trader. Building maintenance: plumbing, electrical, roofing, carpentry. Subcontractors wanted.", "sole trader"),
    ("Flat roof specialists. Roofing repairs and new roofs for managing agents and housing associations. CHAS.",
     "one trade only"),
])
def test_one_man_and_consumer_traders_stay_competitors(text, why):
    v = S.judge("Smith Maintenance Ltd", "", text)
    assert not v.lead and why in v.why


def test_micro_accounts_and_no_anchor_stay_competitors():
    text = "Property maintenance: plumbing, electrical, roofing, carpentry and decorating. Family run."
    assert not S.judge("Acme Maintenance Ltd", "", text).lead                          # trades alone: no anchor
    v = S.judge("Acme Maintenance Ltd", "", text + " For managing agents and housing associations. CHAS.",
                accounts="micro-entity")
    assert not v.lead and "accounts: micro-entity (-3)" in v.signals
    v = S.judge("Acme Maintenance Ltd", "", "Plumbing, electrical, roofing, carpentry. For managing agents.",
                accounts="SMALL")                                                  # bulk-file spelling
    assert v.lead and "accounts: SMALL" in v.signals


def test_never_the_competitors_big_fm_or_never_cold_firms(ctx):
    for name in ("Xtra Maintenance Ltd", "Dayco Ltd", "Damp and Mould Solutions Ltd", "Mitie Property Services",
                 "Mears Group"):
        assert not S.judge(name, "", REACTIVE, db=ctx.db).lead, name
    v = S.judge("Reactik Services Ltd", "", REACTIVE, db=ctx.db)                     # Ray's client (never-cold list)
    assert not v.lead and v.why.startswith("suppressed name")


# ---------------------------------------------------------------- in the checker
def test_lane_off_nothing_changes(ctx, web, monkeypatch):
    _fm_site(web)
    calls = []
    monkeypatch.setattr(S, "judge", lambda *a, **k: calls.append(a) or S.Verdict(True, 9, "x"))
    assert not S.lane_on(ctx)                                                      # limits: off by default
    fid = add_firm(ctx, "Brightwell Property Services", "brightwellps.co.uk")
    assert check_firm(ctx, fid) == "rejected"
    assert firm(ctx, fid)["reject_reason"] == "repair contractor that competes with us"
    assert calls == [] and not any("/company/" in c for c in web["calls"])          # not judged, no CH call
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='rejected' AND firm_id=?", (fid,)))
    assert "subcontract" not in ev


def test_lane_on_contractor_that_subcontracts_is_checked_as_a_lead(ctx, web, monkeypatch):
    _fm_site(web)
    monkeypatch.setattr(S, "lane_on", lambda ctx: True)
    fid = add_firm(ctx, "Brightwell Property Services", "brightwellps.co.uk")
    assert check_firm(ctx, fid) == "verified"                                      # old: competitor reject
    f = firm(ctx, fid)
    assert (f["segment"], f["firm_type"]) == (S.SEGMENT, S.FIRM_TYPE)
    assert f["form_url"].endswith("/contact-us") and f["channel"] == "form"        # never /subcontractors
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='verified' AND firm_id=?", (fid,)))
    assert ev["subcontract"]["lead"] and "accounts: small" in ev["subcontract"]["signals"]
    # ... and nothing is sent: Ray's wording is NOT approved
    ok, why = gate.send_gate(ctx, fid, "form", "first")
    assert not ok and why == "subcontract lane is off (Ray's wording not approved)"
    ok, why = gate.send_gate(ctx, fid, "form", "registration")
    assert not ok and "never their subcontractor application" in why


def test_lane_on_but_only_an_application_form_means_no_form(ctx, web, monkeypatch):
    _fm_site(web)
    web["sites"]["brightwellps.co.uk"]["/contact-us"] = "<html><body><p>Email info@brightwellps.co.uk</p></body></html>"
    monkeypatch.setattr(S, "lane_on", lambda ctx: True)
    fid = add_firm(ctx, "Brightwell Property Services", "brightwellps.co.uk")
    check_firm(ctx, fid)
    f = firm(ctx, fid)
    assert not (f["form_url"] or "").endswith("/subcontractors") and f["channel"] != "form"


def test_application_forms():
    assert S.application_form("https://x.co.uk/subcontractor-application/")
    assert S.application_form("https://x.co.uk/work-with-us") and S.application_form("https://x.co.uk/careers")
    assert not S.application_form("https://x.co.uk/contact-us") and not S.application_form(None)


# ---------------------------------------------------------------- send gate, wording, registrations lane
def _verified_sub(ctx, form_url="https://brightwellps.co.uk/contact-us", domain="brightwellps.co.uk"):
    return add_firm(ctx, "Brightwell Property Services", domain, status="verified", channel="form",
                    segment=S.SEGMENT, firm_type=S.FIRM_TYPE, is_corporate=1, form_url=form_url,
                    form_notes=json.dumps({"has_form": True, "inspected": True}))


def test_gate_and_writer_block_until_ray_approves_the_wording(ctx, monkeypatch):
    fid = _verified_sub(ctx)
    for lane in (False, True):                       # the switch alone is not enough: the wording isn't approved
        monkeypatch.setattr(S, "lane_on", lambda ctx, v=lane: v)
        assert gate.send_gate(ctx, fid, "form", "first") == (False, "subcontract lane is off (Ray's wording not approved)")
    assert writer.SUBCONTRACT_WORDING_APPROVED is False
    mid = writer.write_message(ctx, fid, "first", "form")
    m = ctx.db.one("SELECT * FROM messages WHERE id=?", (mid,))
    assert m["status"] == "blocked" and "NOT APPROVED" in m["blocked_reason"]
    assert m["variant"] == "sub-draft" and "subcontractor list for overflow or London jobs" in m["body"]
    assert "approved contractor list" not in m["body"]                    # never the property-manager wording
    # once Ray approves (a code change) AND the lane is on: first messages only, never an application form
    monkeypatch.setattr(writer, "SUBCONTRACT_WORDING_APPROVED", True)
    assert S.gate_block(ctx, firm(ctx, fid), "form", "rotation") == "subcontract lane: first message only"
    app = _verified_sub(ctx, "https://brightwell2.co.uk/subcontractor-application", "brightwell2.co.uk")
    assert "never a subcontractor application" in S.gate_block(ctx, firm(ctx, app), "form", "first")
    mid = writer.write_message(ctx, fid, "first", "form")
    m = ctx.db.one("SELECT * FROM messages WHERE id=?", (mid,))
    assert m["status"] == "drafted", m["blocked_reason"]
    assert m["body"].count("12-month warranty") == 1 and "reply" in m["body"]          # Ray's draft + opt-out line


def test_draft_is_rays_text_marked_not_approved():
    import inspect
    src = inspect.getsource(writer)
    assert "NOT APPROVED - lane off" in src
    p1, p2 = writer.SUBCONTRACT_DRAFT
    assert p1 == "I'm Ray, Manager at ConstFix Ltd, a London repairs and maintenance contractor."
    assert p2.startswith("We take on subcontract work for maintenance and facilities companies across London")
    assert p2.endswith("Could we be added to your subcontractor list for overflow or London jobs?")


def test_registrations_lane_never_looks_at_subcontract_firms(ctx):
    from leadbot.registrations.discover import candidates
    fid = _verified_sub(ctx)
    other = add_firm(ctx, "Smith Lettings", "smithlettings.co.uk", status="verified", segment="core")
    ids = {r["id"] for r in candidates(ctx)}
    assert other in ids and fid not in ids


# ---------------------------------------------------------------- read-only dry run
def test_dry_run_report_reads_the_crawl_cache_only(ctx, web, tmp_path):
    from leadbot.tools.reject_sample import CacheFetcher
    _fm_site(web)
    fid = add_firm(ctx, "Brightwell Property Services", "brightwellps.co.uk")
    check_firm(ctx, fid)                                       # lane off: rejected as a competitor, pages cached
    web["sites"]["plumbfix.co.uk"] = {"/": "<html><head><title>Plumbfix | Emergency plumber</title></head><body>"
                                           "<p>Plumbing for letting agents and letting agents. No job too small. "
                                           "E8 1AA</p></body></html>"}
    p = add_firm(ctx, "Plumbfix", "plumbfix.co.uk")
    check_firm(ctx, p)
    assert firm(ctx, p)["reject_reason"] == firm(ctx, fid)["reject_reason"] == S.COMPETITOR_REASON
    n = len(web["calls"])
    fetcher = CacheFetcher(tmp_path / "c2")
    from types import SimpleNamespace
    rctx = SimpleNamespace(db=ctx.db, fetcher=fetcher, settings=SimpleNamespace(companies_house_key=None),
                           limits=ctx.limits)
    text = "\n".join(S.report(ctx.db, fetcher, rctx, days=7))
    assert "rejects: 2." in text and "would pass as 'subcontract_partner': 1; stay rejected: 1" in text
    assert "Brightwell Property Services" in text.split("Stay rejected:")[0]
    assert "no job too small" in text.split("Stay rejected:")[1]
    assert len(web["calls"]) == n                              # no web request, no Companies House call
    from deploy.updater import core
    assert core.parse_request("leadbot checker.subcontract --report --days 7 --ch-max 20")
