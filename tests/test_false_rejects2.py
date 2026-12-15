"""16 Dec (agent 12): Companies House register firms confirmed from the register + hard proof on their own site;
virtual-office postcodes never prove anything; wider segment wordings; the fact picker under agent 1's
listing/fluff rules. Old behaviour = fixflags off; Ray's rules pinned by the 'still rejected' cases."""
import json
from datetime import date, timedelta

import pytest

from leadbot.checker import corpname, rules
from leadbot.finder import guess
from leadbot.finder.ch_bulk import ensure_table
from leadbot.tools import reject_sample


@pytest.fixture(autouse=True)
def _no_fact_fallback(monkeypatch):
    """These tests probe the fact picker through the 'no verifiable fact' reject. Agent 13's fact fallback (limits
    contact_rules.fact_fallback, tests/test_fact_fallback.py) would verify those firms with the no-fact wording."""
    monkeypatch.setattr(rules, "fact_fallback_on", lambda ctx: False)
from leadbot.tools.reject_sample import flags
from leadbot.virtual_offices import is_virtual_office
from tests.test_checker import add_firm, firm, web  # noqa: F401
from tests.test_false_rejects import BLOCK, FORM, ch_item, run, site_pages, tool, _ch_get_json, _setup_with

CH_HOST = "api.company-information.service.gov.uk"


def bulk(ctx, no, name, pc, days_old=10, category="Private Limited Company"):
    ensure_table(ctx)
    snap = (date.today() - timedelta(days=days_old)).isoformat()
    ctx.db.execute("INSERT INTO ch_bulk(company_no, name, name_norm, sic, segment, postcode, area, category, snapshot,"
                   " state) VALUES (?,?,?,?,?,?,?,?,?,'done')", (no, name, name.lower(), "68320", "core", pc,
                                                                   pc.split()[0], category, snap))


def reg_firm(ctx, name, domain, no, pc, proof=None):
    ev = json.dumps({"from": "ch_bulk", "company_no": no, "proof": proof, "how": "names the firm"}) if proof else None
    return add_firm(ctx, name, domain, source="ch_bulk", company_no=no, postcode=pc, corporate_evidence=ev)


def ch_calls(web):
    return [c for c in web["calls"] if CH_HOST in c]


# ------------------------------------------------------------------ virtual offices
def test_virtual_offices():
    assert is_virtual_office("ec1v2nx") and is_virtual_office("WC2H 9JQ") and is_virtual_office("N1 7GU")
    assert not is_virtual_office("E8 1AA") and not is_virtual_office(None)
    assert is_virtual_office("SE1 7PB", extra=["se17pb"])


@pytest.mark.parametrize("html,name,no,pc,expect", [
    ("<p>Kwik Lets Ltd, company 08123456</p>", "KWIK LETS LIMITED", "08123456", None, "company_no"),
    ("<p>Scan Surveyors, 2 Hill St, London E8 1AA</p>", "SCAN SURVEYORS LTD", "1", "E8 1AA", "postcode"),
    # a virtual office postcode is never 'postcode' proof: here only the full name on the page ('name') is left
    ("<p>Scan Surveyors, 124 City Road, London EC1V 2NX</p>", "SCAN SURVEYORS LTD", "1", "EC1V 2NX", "name"),
    ("<p>Scan Group, 124 City Road, London EC1V 2NX</p>", "SCAN SURVEYORS LTD", "1", "EC1V 2NX", None),
    ("<p>Milligan, 124 City Road, London EC1V 2NX</p>", "MILLIGAN LIMITED", "1", "EC1V 2NX", None),
    ("<p>Milligan, 2 Hill St, London E8 1AA</p>", "MILLIGAN LIMITED", "1", "E8 1AA", "postcode"),
    ("<p>Welcome to Kwik Lets, lettings in Croydon</p>", "KWIK LETS LIMITED", "1", None, "name"),
])
def test_guess_records_proof(html, name, no, pc, expect):
    assert guess.proof_of(f"<html><body>{html}</body></html>", name, no, pc, domain="x.co.uk") == expect


def test_store_keeps_register_proof(ctx):
    from leadbot.finder.store import Store
    st = Store(ctx)
    fid = st.add(name="KWIK LETS LIMITED", website="https://kwik-lets.co.uk/", source="ch_bulk", company_no="08123456",
                 postcode="CR0 1AA", evidence={"proof": "company_no", "how": "names the firm", "snapshot": "2026-12-01"})
    ev = json.loads(firm(ctx, fid)["corporate_evidence"])
    assert ev == {"from": "ch_bulk", "company_no": "08123456", "proof": "company_no", "how": "names the firm",
                  "snapshot": "2026-12-01"}


# ------------------------------------------------------------------ register shortcut, end to end
KWIK = site_pages("Kwik Lets | Lettings and block management", BLOCK,
                  "<p>© Kwik Lets (08123456). London E8 1AA</p>")


def test_register_number_on_site_fresh_bulk_no_api(ctx, web):
    web["sites"]["kwik-lets.co.uk"] = KWIK
    bulk(ctx, "08123456", "KWIK LETS LIMITED", "CR0 1AA")
    fid = reg_firm(ctx, "KWIK LETS LIMITED", "kwik-lets.co.uk", "08123456", "CR0 1AA", proof="name")
    st, f = run(ctx, web, fid, set())
    assert st == "rejected" and f["reject_reason"].startswith("not confirmed corporate")
    web["calls"].clear()
    st, f = run(ctx, web, fid, None)
    assert st == "verified" and f["company_no"] == "08123456" and f["company_type"] == "ltd"
    # bulk snapshot 10 days old: the corporate proof makes no API call; the still-alive check (agent 6, 16 Dec) reads
    # the company profile once (overdue accounts / strike-off / dormant are not in the register snapshot)
    assert ch_calls(web) == ["https://api.company-information.service.gov.uk/company/08123456"]
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='verified' AND firm_id=? ORDER BY id DESC", (fid,)))
    assert ev["corporate_evidence"]["proof"] == "company number on the site"


def test_register_stale_bulk_one_profile_call(ctx, web):
    web["sites"]["kwik-lets.co.uk"] = KWIK
    bulk(ctx, "08123456", "KWIK LETS LIMITED", "CR0 1AA", days_old=60)
    web["ch"]["08123456"] = ch_item("KWIK LETS LIMITED", "08123456", pc="CR0 1AA")
    fid = reg_firm(ctx, "KWIK LETS LIMITED", "kwik-lets.co.uk", "08123456", "CR0 1AA")
    web["calls"].clear()
    st, f = run(ctx, web, fid, None)
    assert st == "verified" and len([c for c in ch_calls(web) if "/company/08123456" in c]) == 1


def test_register_stale_and_dissolved_still_rejected(ctx, web):
    web["sites"]["kwik-lets.co.uk"] = KWIK
    bulk(ctx, "08123456", "KWIK LETS LIMITED", "CR0 1AA", days_old=60)
    web["ch"]["08123456"] = ch_item("KWIK LETS LIMITED", "08123456", status="dissolved")
    fid = reg_firm(ctx, "KWIK LETS LIMITED", "kwik-lets.co.uk", "08123456", "CR0 1AA")
    st, f = run(ctx, web, fid, None)
    assert st == "rejected" and "corporate" in f["reject_reason"]


def test_register_postcode_proof(ctx, web):
    web["sites"]["scansurveyors.co.uk"] = site_pages("Scan Surveyors", BLOCK, "<p>Scan Surveyors, 2 Hill Street, "
                                                     "London E8 1AA</p>")
    bulk(ctx, "07000001", "SCAN SURVEYORS LTD", "E8 1AA")
    fid = reg_firm(ctx, "SCAN SURVEYORS LTD", "scansurveyors.co.uk", "07000001", "E8 1AA")
    assert run(ctx, web, fid, None)[0] == "verified"


def test_virtual_office_postcode_is_not_proof(ctx, web):
    web["sites"]["scansurveyors.co.uk"] = site_pages("Scan Surveyors", BLOCK, "<p>Scan Surveyors, 124 City Road, "
                                                     "London EC1V 2NX</p>")
    bulk(ctx, "07000001", "SCAN SURVEYORS LTD", "EC1V 2NX")
    web["search"] = [ch_item("SCAN SURVEYORS LTD", "07000001", pc="EC1V 2NX")]
    fid = reg_firm(ctx, "SCAN SURVEYORS LTD", "scansurveyors.co.uk", "07000001", "EC1V 2NX", proof="postcode")
    st, f = run(ctx, web, fid, set())          # before: the name + registered postcode on the site was enough
    assert st == "verified"
    st, f = run(ctx, web, fid, None)
    assert st == "rejected" and f["reject_reason"].startswith("not confirmed corporate")


@pytest.mark.parametrize("category,proof,footer", [
    ("Private Limited Company", "name", "<p>Kwik Lets, lettings. London E8 1AA</p>"),     # name only
    ("Limited Partnership", "company_no", "<p>Kwik Lets (08123456). London E8 1AA</p>"),  # not a corporate body
])
def test_register_rules_kept(ctx, web, category, proof, footer):
    web["sites"]["kwik-lets.co.uk"] = site_pages("Kwik Lets", BLOCK, footer)
    bulk(ctx, "08123456", "KWIK LETS LIMITED", "CR0 1AA", category=category)
    web["search"] = [ch_item("KWIK LETS LIMITED", "08123456", pc="CR0 1AA")]
    fid = reg_firm(ctx, "KWIK LETS LIMITED", "kwik-lets.co.uk", "08123456", "CR0 1AA", proof=proof)
    st, f = run(ctx, web, fid, None)
    assert st == "rejected" and f["reject_reason"].startswith("not confirmed corporate")


def test_register_proof_recorded_by_lookup(ctx, web):
    """The lookup found the number on a page the crawl didn't read: its recorded proof still counts."""
    web["sites"]["kwik-lets.co.uk"] = site_pages("Kwik Lets", BLOCK, "<p>Kwik Lets. London E8 1AA</p>")
    bulk(ctx, "08123456", "KWIK LETS LIMITED", "CR0 1AA")
    fid = reg_firm(ctx, "KWIK LETS LIMITED", "kwik-lets.co.uk", "08123456", "CR0 1AA", proof="company_no")
    assert run(ctx, web, fid, None)[0] == "verified"


# ------------------------------------------------------------------ segment wordings
@pytest.mark.parametrize("body,seg", [
    ("residential letting and management. fully managed service for landlords.", "core"),
    ("properties to let across croydon. rent collection and tenant find.", "core"),
    ("supported housing for young people. social housing provider in lambeth.", "core"),
    ("rics regulated surveyors. homebuyer surveys and level 3 surveys.", "finders"),
    ("short lets and holiday lets managed for owners. airbnb management.", "operators"),
    ("we act for insurers on escape of water and subsidence claims.", "event_driven"),
])
def test_segment_words2(body, seg):
    with flags(set()):
        assert rules.classify("acme", body)[0] is None
    assert rules.classify("acme", body)[0] == seg


@pytest.mark.parametrize("body", [
    "letting you know about our offers. we sell homes. properties for sale and free valuations.",
    "estate agents in bromley: buying and selling homes, valuations, sold stc.",
    "plumbing and heating engineers, boiler repairs.",
    "we are happy to let you know our prices.",
])
def test_segment_words2_rules_kept(body):
    assert rules.classify("acme", body)[0] is None


# ------------------------------------------------------------------ facts under the listing / fluff rules
@pytest.mark.parametrize("about,fact", [
    ("<p>Our portfolio includes over 200 blocks across Croydon and Sutton.</p>",
     "Acme Estates' portfolio includes over 200 blocks across Croydon and Sutton"),
    ("<p>With over 20 years' experience, we manage 60 blocks across East London.</p>",
     "Acme Estates has over 20 years' experience and manages 60 blocks across East London"),
    ("<p>For over 30 years, we have managed residential blocks in North London.</p>",
     "Acme Estates has managed residential blocks in North London for over 30 years"),
    ("<p>We look after the communal gardens, parking and lifts in 80 developments across Hackney.</p>",
     "Acme Estates looks after the communal gardens, parking and lifts in 80 developments across Hackney"),
])
def test_fact_more(ctx, web, about, fact):
    web["sites"]["acmeest.co.uk"] = site_pages("Acme Estates", BLOCK, "<p>Acme Estates Ltd. Company No. 08777777. "
                                               "London E8 1AA</p>", about=about)
    web["ch"]["08777777"] = ch_item("ACME ESTATES LIMITED", "08777777")
    fid = add_firm(ctx, "Acme Estates", "acmeest.co.uk")
    st, f = run(ctx, web, fid, set())
    assert st == "rejected" and f["reject_reason"] == "no verifiable fact"
    st, f = run(ctx, web, fid, None)
    assert st == "verified" and f["fact_text"] == fact


def test_fact_from_services_page_when_nothing_else(ctx, web):
    home = BLOCK + "<a href='/services/block-management'>Block management</a>"
    web["sites"]["acmeest.co.uk"] = site_pages(
        "Acme Estates", home, "<p>Acme Estates Ltd. Company No. 08777777. London E8 1AA</p>",
        about="<p>We are passionate about property and dedicated to our clients.</p>",
        extra={"/services/block-management": "<html><body><p>We manage 85 blocks across Bromley and Beckenham for "
                                             "residents' management companies.</p></body></html>"})
    web["ch"]["08777777"] = ch_item("ACME ESTATES LIMITED", "08777777")
    fid = add_firm(ctx, "Acme Estates", "acmeest.co.uk")
    assert run(ctx, web, fid, set())[0] == "rejected"
    st, f = run(ctx, web, fid, None)
    assert st == "verified" and f["fact_text"].startswith("Acme Estates manages 85 blocks across Bromley")
    assert f["fact_url"].endswith("/services/block-management")


def test_about_before_team_page(ctx, web):
    home = BLOCK.replace("<h1>", "<a href='/meet-the-team'>Team</a><a href='/our-people'>People</a>"
                                 "<a href='/about-us'>About</a><h1>", 1)
    web["sites"]["acmeest.co.uk"] = site_pages(
        "Acme Estates", home, "<p>Acme Estates Ltd. Company No. 08777777. London E8 1AA</p>",
        about="<p>Founded in 2001, we now manage 70 blocks across Lewisham and Greenwich.</p>",
        extra={"/meet-the-team": "<html><body><p>Meet Jane.</p></body></html>",
               "/our-people": "<html><body><p>Our people.</p></body></html>"})
    web["ch"]["08777777"] = ch_item("ACME ESTATES LIMITED", "08777777")
    fid = add_firm(ctx, "Acme Estates", "acmeest.co.uk")
    st, f = run(ctx, web, fid, None)
    assert st == "verified" and "70 blocks" in f["fact_text"]


@pytest.mark.parametrize("sentence", [
    "We are delighted to present this three bedroom semi with gardens and parking.",      # a listing
    "Our team is passionate about delivering a more satisfying experience.",              # fluff
    "Our offices are open Monday to Friday, call us to book.",                            # contact line
    "With over 20 years' experience, we pride ourselves on our service.",                 # fluff, nothing concrete
])
def test_fact_rules_kept(sentence):
    out = rules.third_person(sentence, "Acme Estates")
    assert rules.bad_fact(sentence) or out is None or not rules.pick_facts(
        [type("P", (), {"kind": "about", "url": "u", "blocks": [sentence]})()], [])


# ------------------------------------------------------------------ the tool
@pytest.fixture
def seg_rejects(ctx, web):
    sites = {
        "lets.co.uk": ("Acme Residential", "<h1>Residential letting</h1><p>Fully managed service and rent collection "
                       "for landlords.</p>"),
        "surv.co.uk": ("Acme Surveys", "<h1>RICS regulated surveyors</h1><p>Homebuyer surveys across Kent.</p>"),
        "sales.co.uk": ("Acme Homes", "<h1>Estate agents</h1><p>Homes for sale, free valuations, sold stc.</p>"),
    }
    for i, (dom, (name, body)) in enumerate(sites.items()):
        no = f"0900000{i}"
        filler = "<p>Get in touch with our friendly office team, open six days a week in the heart of town.</p>" * 3
        web["sites"][dom] = site_pages(name, body + filler, f"<p>{name} Ltd. Company No. {no}. London E8 1AA</p>")
        web["ch"][no] = ch_item(name.upper() + " LIMITED", no)
        fid = add_firm(ctx, name, dom)
        st, f = run(ctx, web, fid, set())
        assert f["reject_reason"].startswith("no target segment fit"), (dom, f["reject_reason"])
    return web["ch"]


def test_summary_segment(ctx, seg_rejects, monkeypatch, capsys):
    monkeypatch.setattr(reject_sample.CacheFetcher, "get_json", _ch_get_json(seg_rejects))
    monkeypatch.setattr(reject_sample, "_setup", _setup_with(ctx, reject_sample._setup))
    reject_sample.main(tool(ctx, "--reason", "segment", "--summary", "--ch"))
    out = capsys.readouterr().out
    rows = {l.split(None, 3)[3]: [int(x) for x in l.split()[:3]] for l in out.splitlines()[2:]}
    assert rows["letting / property management"] == [1, 1, 1]
    assert rows["surveyor / fire / safety / damp"] == [1, 1, 1]
    assert rows["estate agent, sales"] == [1, 0, 0]             # sales-only estate agent: still not a target
    assert rows["total"] == [3, 2, 2]


def test_summary_pecr_register(ctx, web, monkeypatch, capsys):
    web["sites"]["kwik-lets.co.uk"] = KWIK
    bulk(ctx, "08123456", "KWIK LETS LIMITED", "CR0 1AA")
    fid = reg_firm(ctx, "KWIK LETS LIMITED", "kwik-lets.co.uk", "08123456", "CR0 1AA", proof="name")
    assert run(ctx, web, fid, set())[0] == "rejected"
    monkeypatch.setattr(reject_sample, "_setup", _setup_with(ctx, reject_sample._setup))
    reject_sample.main(tool(ctx, "--reason", "pecr", "--summary"))
    out = capsys.readouterr().out
    line = next(l for l in out.splitlines() if "ch_bulk: company number on the site" in l)
    assert [int(x) for x in line.split()[:3]] == [1, 1, 1]
    reject_sample.main(tool(ctx, "--reason", "pecr"))
    out = capsys.readouterr().out
    assert "register firm: company 08123456" in out and "hard proof on the site now: company number on the site" in out
