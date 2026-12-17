"""LEAD3 16 Dec (research R1 card A1; Ray approved the lead type, and on 17 Dec 14:28 UK the wording as written):
contractors that SUBCONTRACT.

The checker drops every 'repair contractor that competes with us' (live: 47 in 7 days). checker/subcontract.py judges
whether such a firm gives work out (subcontractor / supply-chain page, own clients, several trades, CHAS /
SafeContractor / ISO, accounts larger than micro) or is a one-man / consumer trader ('no job too small', one trade,
Checkatrade badges). Switch limits contact_rules.subcontract_lane (ON since SOURCES-ON 17 Dec; while off NOTHING
changes). Sending also needs writer.SUBCONTRACT_WORDING_APPROVED + the exact approved text (SHA); first messages only;
never their subcontractor application form."""
import json

import pytest

from leadbot.checker import check_firm, gate, subcontract as S
from leadbot.outreach_mail import writer
from tests.test_checker import add_firm, firm, web  # noqa: F401  fixtures / helpers
from tests.test_finder_leads import day  # noqa: F401  fixture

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
    monkeypatch.setattr(S, "lane_on", lambda ctx: False)                          # the switch off (the file: on)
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
    # Ray approved the wording (17 Dec 14:28 UK): the subcontract rules no longer hold a first form
    assert S.gate_block(ctx, f, "form", "first") is None
    ok, why = gate.send_gate(ctx, fid, "form", "first")
    assert "subcontract lane" not in why, why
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


def test_lane_and_wording_are_on_in_the_files(ctx):
    # SOURCES-ON 17 Dec: Ray 14:26 UK 'yes target' (limits) + 14:28 UK "approve" to the exact text (writer)
    assert S.lane_on(ctx) is True
    assert writer.SUBCONTRACT_WORDING_APPROVED is True and writer.subcontract_text_approved()
    assert S.sending_allowed(ctx)


@pytest.mark.quotes_off                               # the live setting: contact_rules.firm_quotes false
def test_gate_and_writer_send_rays_approved_text_first_messages_only(ctx, monkeypatch):
    fid = _verified_sub(ctx)
    monkeypatch.setattr(S, "lane_on", lambda ctx: False)          # the switch off: nothing goes, whatever the wording
    assert gate.send_gate(ctx, fid, "form", "first") == (
        False, "subcontract lane is off (switch off, or the wording is not the text Ray approved)")
    mid = writer.write_message(ctx, fid, "first", "form")
    m = ctx.db.one("SELECT * FROM messages WHERE id=?", (mid,))
    assert m["status"] == "blocked" and "subcontract lane is off" in m["blocked_reason"]
    monkeypatch.setattr(S, "lane_on", lambda ctx: True)           # on (as in limits.yaml): Ray's approved text goes
    assert S.gate_block(ctx, firm(ctx, fid), "form", "first") is None
    ok, why = gate.send_gate(ctx, fid, "form", "first")
    assert ok, why                                                # the normal rules (PECR, area, ...) all passed
    mid = writer.write_message(ctx, fid, "first", "form")
    m = ctx.db.one("SELECT * FROM messages WHERE id=?", (mid,))
    assert m["status"] == "drafted", m["blocked_reason"]
    assert m["variant"] == "sub-draft" and "subcontractor list for overflow or London jobs" in m["body"]
    assert "approved contractor list" not in m["body"]                    # never the property-manager wording
    assert m["body"].count("12-month warranty") == 1 and "reply" in m["body"]          # Ray's text + opt-out line
    # first messages only (Ray approved one message), never an application form
    for kind in ("rotation", "followup"):
        assert S.gate_block(ctx, firm(ctx, fid), "form", kind) == "subcontract lane: first message only"
    mid = writer.write_message(ctx, fid, "rotation", "form")
    assert "first message only" in ctx.db.scalar("SELECT blocked_reason FROM messages WHERE id=?", (mid,))
    app = _verified_sub(ctx, "https://brightwell2.co.uk/subcontractor-application", "brightwell2.co.uk")
    assert "never a subcontractor application" in S.gate_block(ctx, firm(ctx, app), "form", "first")
    # the do-not-contact rules still hold the lane (PECR: corporate only)
    ctx.db.execute("UPDATE firms SET is_corporate=0 WHERE id=?", (fid,))
    assert gate.send_gate(ctx, fid, "form", "first") == (False, "not confirmed corporate (PECR)")


def test_an_edited_text_is_not_approved(ctx, monkeypatch):
    fid = _verified_sub(ctx)
    monkeypatch.setattr(S, "lane_on", lambda ctx: True)
    p1, p2 = writer.SUBCONTRACT_DRAFT
    monkeypatch.setattr(writer, "SUBCONTRACT_DRAFT", (p1, p2.replace("12-month", "24-month")))
    assert not writer.subcontract_text_approved() and not S.sending_allowed(ctx)
    assert not gate.send_gate(ctx, fid, "form", "first")[0]
    mid = writer.write_message(ctx, fid, "first", "form")
    assert ctx.db.scalar("SELECT status FROM messages WHERE id=?", (mid,)) == "blocked"
    monkeypatch.setattr(writer, "SUBCONTRACT_DRAFT", (p1, p2))
    monkeypatch.setattr(writer, "SUBCONTRACT_WORDING_APPROVED", False)               # or the flag taken back
    assert not S.sending_allowed(ctx)


def test_draft_is_rays_approved_text_byte_for_byte():
    import hashlib
    import inspect
    src = inspect.getsource(writer)
    assert "NOT APPROVED" not in src.split("SUBCONTRACT LANE")[1].split("SUBCONTRACT_MAX_WORDS")[0]
    assert "APPROVED by Ray 17 Dec 14:28 UK" in src
    assert hashlib.sha256("\n".join(writer.SUBCONTRACT_DRAFT).encode()).hexdigest() == writer.SUBCONTRACT_APPROVED_SHA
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
def test_dry_run_report_reads_the_crawl_cache_only(ctx, web, tmp_path, monkeypatch):
    from leadbot.tools.reject_sample import CacheFetcher
    _fm_site(web)
    monkeypatch.setattr(S, "lane_on", lambda ctx: False)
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


# ---------------------------------------------------------------- A2: the Companies House slice (lane OFF)
import io
import zipfile
from datetime import date

from leadbot.finder import ch_bulk, guess
from leadbot.finder import companies_house as chm


@pytest.mark.parametrize("name", ["THINK FM SOLUTIONS LTD", "ABM FACILITY SERVICES UK LIMITED", "WORKPLACE FM LTD",
                                  "KILTUIR BUILDING SERVICES LTD", "TJM MAINTENANCE LTD"])
def test_contractor_names_kept_under_the_contractor_codes(name):
    # first-page London names of SIC 81100 / 43999 (research R1, Companies House advanced search)
    assert guess.relevance(name, "81100")[0] == 2 and guess.relevance(name, "43999")[0] == 2


@pytest.mark.parametrize("name", ["ACME CLEANING SERVICES LTD", "SECURE GUARDING LTD", "ABC HOLDINGS LTD",
                                  "XYZ DEVELOPMENTS LTD", "BRIGHT RECRUITMENT LTD", "JOHN SMITH LTD",
                                  "LONDON SCAFFOLDING LTD"])
def test_cleaners_security_vehicles_and_plain_names_skipped(name):
    assert guess.relevance(name, "81100")[0] == 0


def _row(no, name, sic="81100", accounts="FULL", inc="01/01/2015", pc="E8 1AA"):
    return {"CompanyStatus": "Active", "RegAddress.PostCode": pc, "SICCode.SicText_1": f"{sic} - x",
            "CompanyName": name, "IncorporationDate": inc, "CompanyNumber": no, "RegAddress.PostTown": "LONDON",
            "CompanyCategory": "Private Limited Company", "Accounts.AccountCategory": accounts}


def test_size_filter_and_codes_only_with_the_lane():
    today = date(2026, 12, 16)
    off, on = ch_bulk.wanted_codes(), ch_bulk.wanted_codes(subcontract=True)
    assert "81100" not in off and on["81100"] == "subcontract_partner" and on["68320"] == off["68320"]
    assert ch_bulk.keep(_row("1", "THINK FM SOLUTIONS LTD"), off, today) is None          # lane off: never loaded
    rec = ch_bulk.keep(_row("1", "THINK FM SOLUTIONS LTD"), on, today)
    assert rec["segment"] == "subcontract_partner" and rec["accounts"] == "FULL"
    for acc in ("MICRO ENTITY", "DORMANT", "NO ACCOUNTS FILED", ""):                     # too small / unknown
        assert ch_bulk.keep(_row("2", "WORKPLACE FM LTD", accounts=acc), on, today) is None
    assert ch_bulk.keep(_row("3", "WORKPLACE FM LTD", inc="01/06/2025"), on, today) is None   # under 2 years
    small = ch_bulk.keep(_row("4", "WORKPLACE FM LTD", accounts="TOTAL EXEMPTION FULL"), on, today)
    assert small and small["score"] < rec["score"]                                       # full accounts first
    assert ch_bulk.keep(_row("5", "ACME BLOCK MANAGEMENT LTD", sic="68320", accounts="MICRO ENTITY"), on, today)


def _zip(tmp_path, rows):
    header = list(rows[0].keys())
    buf = io.StringIO()
    buf.write(",".join(header) + "\n")
    for r in rows:
        buf.write(",".join(r[h] for h in header) + "\n")
    p = tmp_path / "part.zip"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("part.csv", buf.getvalue())
    return p


def test_load_and_pick_only_while_the_lane_is_on(day, tmp_path, monkeypatch):
    ctx = day
    rows = [_row("01000001", "THINK FM SOLUTIONS LTD"), _row("01000002", "WORKPLACE FM LTD", accounts="MICRO ENTITY"),
            _row("01000003", "ACME BLOCK MANAGEMENT LTD", sic="68320")]
    p = _zip(tmp_path, rows)
    monkeypatch.setattr(S, "lane_on", lambda ctx: False)                          # the switch off (the file: on)
    n = ch_bulk.parse_zip(p, "2026-12-01", ctx.db, codes=ch_bulk.wanted_codes(subcontract=False))
    assert n["kept"] == 1                                                           # lane off: as before
    n = ch_bulk.parse_zip(p, "2026-12-01", ctx.db, codes=ch_bulk.wanted_codes(subcontract=True))
    assert n["kept"] == 2
    r = ctx.db.one("SELECT * FROM ch_bulk WHERE company_no='01000001'")
    assert (r["segment"], r["accounts"], r["state"]) == ("subcontract_partner", "FULL", "new")
    # never picked while the lane is off; the bulk queue's normal rows go on
    seen = []
    monkeypatch.setattr(guess, "guess", lambda client, ua, name, no=None, postcode=None, **kw:
                        seen.append(name) or guess.Guess(None, 1, 0.1, "none"))
    from leadbot.finder import agents
    monkeypatch.setattr(agents, "discover", lambda *a, **k: [])
    ctx.db.kv_set("ch_bulk_job_at", "9999-12-31")
    from leadbot.finder.store import Store
    ch_bulk.discover(ctx, Store(ctx), 10)
    assert "THINK FM SOLUTIONS LTD" not in seen and "ACME BLOCK MANAGEMENT LTD" in seen
    assert ctx.db.scalar("SELECT state FROM ch_bulk WHERE company_no='01000001'") == "new"
    monkeypatch.setattr(S, "lane_on", lambda ctx: True)
    ctx.db.kv_set("agent_relink_at", "9999")                                        # (not this test's subject)
    ch_bulk.discover(ctx, Store(ctx), 10)
    assert "THINK FM SOLUTIONS LTD" in seen


def test_switching_the_lane_on_reads_the_snapshot_once_more(day, monkeypatch):
    ctx = day
    monkeypatch.setattr(S, "lane_on", lambda ctx: False)                          # the switch off (the file: on)
    ctx.db.kv_set(ch_bulk.SUB_RULES_KEY, "")                                       # a database from before the lane
    ctx.db.kv_set("ch_bulk_snapshot", "2026-12-01")
    ch_bulk.ensure_table(ctx)
    assert ctx.db.kv_get("ch_bulk_snapshot") == "2026-12-01"                        # lane off: nothing happens
    monkeypatch.setattr(S, "lane_on", lambda ctx: True)
    ch_bulk.ensure_table(ctx)
    assert ctx.db.kv_get("ch_bulk_snapshot") == ""                                  # re-read for the new codes
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='ch_bulk_reload' ORDER BY id DESC LIMIT 1"))
    assert ev["why"] == "subcontract codes"
    ctx.db.kv_set("ch_bulk_snapshot", "2026-12-01")
    ch_bulk.ensure_table(ctx)
    assert ctx.db.kv_get("ch_bulk_snapshot") == "2026-12-01"                        # once


FM_ONLY = """<html><head><title>Kiltuir Building Services | Facilities maintenance</title></head><body>
<nav><a href="/contact-us">Contact</a></nav><h1>Facilities maintenance for commercial clients</h1>
<p>Planned preventative maintenance and reactive maintenance contracts for local authorities, schools and commercial
clients across London. Plumbing, electrical, roofing, carpentry and decorating. CHAS and SafeContractor accredited.
Subcontractors wanted: join our supply chain.</p>
<footer>Kiltuir Building Services Ltd, Company No. 07654321, 4 Mare Street, London E8 1AA.</footer></body></html>"""


def test_register_contractor_with_no_target_words_judged_only_with_the_lane(ctx, web, monkeypatch):
    web["sites"]["kiltuir.co.uk"] = {"/": FM_ONLY, "/contact-us": FM_CONTACT}
    web["ch"]["07654321"] = {**CH_FM, "company_name": "KILTUIR BUILDING SERVICES LTD", "company_number": "07654321"}
    fid = add_firm(ctx, "KILTUIR BUILDING SERVICES LTD", "kiltuir.co.uk", segment="subcontract_partner",
                   company_no="07654321", source="ch_bulk")
    monkeypatch.setattr(S, "lane_on", lambda ctx: False)                          # the switch off (the file: on)
    assert check_firm(ctx, fid) == "rejected"                                      # lane off: as before
    assert firm(ctx, fid)["reject_reason"].startswith("no target segment fit")
    monkeypatch.setattr(S, "lane_on", lambda ctx: True)
    fid2 = add_firm(ctx, "KILTUIR BUILDING SERVICES LTD", "www.kiltuir.co.uk", segment="subcontract_partner",
                    company_no="07654322", source="test")
    web["sites"]["www.kiltuir.co.uk"] = web["sites"]["kiltuir.co.uk"]
    assert check_firm(ctx, fid2) == "verified"
    assert firm(ctx, fid2)["segment"] == "subcontract_partner"


def test_ch_names_measures_a_contractor_code_read_only(ctx):
    from leadbot.finder import ch_names
    calls = []

    def get(params):
        calls.append(params)
        return {"items": [{"company_name": "THINK FM SOLUTIONS LTD"}, {"company_name": "ACME CLEANING LTD"}],
                "hits": 2330}
    text = ch_names.report(ctx.db, get, code="81100", pages=1)
    assert calls[0]["sic_codes"] == "81100" and calls[0]["location"] == "London"
    assert "kept 1, skipped 1" in text and "THINK FM SOLUTIONS LTD" in text
    from deploy.updater import core
    assert core.parse_request("leadbot finder.ch_names --code 81100 --pages 1")
