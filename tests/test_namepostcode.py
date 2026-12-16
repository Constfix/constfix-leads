"""ENH1 (16 Dec): PECR corporate proof 'name+domain+postcode' (approved 03:08 for Ray, STRICT). The site's own name
(domain label / headline / legal name) exactly an ACTIVE Companies House company's, a site postcode its registered
office (or a current officer's address), and nothing on the site naming another entity / a sole trader. Offline:
Companies House and the firm's site are fakes (httpx.MockTransport)."""
import json
import sys

import httpx
import pytest

import leadbot.forms.captcha  # noqa: F401  (site.py needs it; the fixture stubs the leadbot.forms package)
from leadbot.checker import apis, check_firm, fixflags, namepostcode as ndp
from leadbot.checker.check import NOT_CORPORATE
from leadbot.http import PoliteFetcher

DOM = "archmarkabodes.co.uk"
CH_NO = "12345678"
ARCHMARK = {"title": "ARCHMARK ABODES LTD", "company_number": CH_NO, "company_status": "active",
            "company_type": "ltd", "address": {"postal_code": "SE1 1AA"}}


def home(title="Archmark Abodes | Block managers in Southwark", footer="", extra_head=""):
    return f"""<html><head><title>{title}</title>{extra_head}
<meta name="description" content="Independent block management and RTM managing agent in South London."></head>
<body><nav><a href="/about-us">About us</a> <a href="/contact-us">Contact</a></nav>
<h1>Block management for leaseholders</h1>
<p>We look after residents' management companies across Southwark and Lambeth.</p>
<p>Founded in 1998, we now manage <b>140 blocks</b> across Southwark, Lambeth and Lewisham.</p>
<footer><p>Office: 10 Union Street, London SE1 1AA.</p><p>Tel: <a href="tel:02071234567">020 7123 4567</a></p>
<p>{footer}</p></footer></body></html>"""


CONTACT = """<html><body><h2>Contact us</h2><p>Write to us below.</p>
<form action="/send" method="post"><input name="name"><textarea name="message"></textarea><button>Send</button></form>
</body></html>"""
ABOUT = "<html><body><h2>About us</h2><p>Our team of 12 property managers handles service charges.</p></body></html>"


@pytest.fixture
def web(ctx, tmp_path, monkeypatch):
    state = {"sites": {}, "ch": {}, "officers": {}, "search": [ARCHMARK], "calls": [], "down": False}

    def handler(req):
        host, path = req.url.host, req.url.path
        state["calls"].append(str(req.url))
        if host == "api.company-information.service.gov.uk":
            if state["down"]:
                return httpx.Response(502, json={})
            if path.endswith("/officers"):
                no = path.split("/")[2]
                return httpx.Response(200, json={"items": state["officers"].get(no, [])})
            if path.startswith("/company/"):
                d = state["ch"].get(path.rsplit("/", 1)[1])
                return httpx.Response(200, json=d) if d else httpx.Response(404, json={})
            return httpx.Response(200, json={"items": state["search"]})
        pages = state["sites"].get(host.removeprefix("www."), {})
        return httpx.Response(200, html=pages[path]) if path in pages else httpx.Response(404, text="nope")

    ctx.fetcher = PoliteFetcher(tmp_path / "cache", per_host_delay=0,
                                client=httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True))
    ctx.settings.companies_house_key = "chkey"
    ctx.settings.millionverifier_key = None
    monkeypatch.setattr(apis, "mx_lookup", lambda d: True)
    monkeypatch.setitem(sys.modules, "leadbot.forms", None)      # no Playwright in unit tests
    return state


def site(web, dom=DOM, **kw):
    pages = kw.pop("pages", {})
    web["sites"][dom] = {"/": home(**kw), "/about-us": ABOUT, "/contact-us": CONTACT, **pages}


def add(ctx, name="Archmark", dom=DOM, **kw):
    """Ray's past form firms carry the name from his list ('Archmark'), not the registered name."""
    cols = {"name": name, "domain": dom, "website": f"https://{dom}/", "source": "forms_used", **kw}
    return ctx.db.insert(f"INSERT INTO firms({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", list(cols.values()))


def row(ctx, fid):
    return ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))


def event(ctx, fid, typ):
    r = ctx.db.one("SELECT data FROM events WHERE firm_id=? AND type=? ORDER BY id DESC LIMIT 1", (fid, typ))
    return json.loads(r["data"]) if r else {}


def rejected_pecr(ctx, fid):
    return check_firm(ctx, fid) == "rejected" and row(ctx, fid)["reject_reason"].startswith(NOT_CORPORATE)


# ---------------------------------------------------------------- through the whole checker
def test_archmark_abodes_domain_and_registered_office(ctx, web):
    site(web)
    fid = add(ctx)
    assert check_firm(ctx, fid) == "verified"
    f = row(ctx, fid)
    assert (f["company_no"], f["company_type"], f["is_corporate"]) == (CH_NO, "ltd", 1)
    ev = event(ctx, fid, "verified")
    assert ev["corporate_via"] == "name+domain+postcode"
    e = ev["corporate_evidence"]
    assert (e["proof"], e["companies_house"], e["company_no"], e["postcode"]) == (
        "name+domain+postcode", "ARCHMARK ABODES LTD", CH_NO, "SE1 1AA")
    assert e["postcode_is"] == "registered office" and "archmarkabodes" in e["name"]


def test_officer_address_is_a_companies_house_address(ctx, web):
    web["search"] = [{**ARCHMARK, "address": {"postal_code": "DA1 1AA"}}]          # registered at the accountant
    web["officers"] = {CH_NO: [{"name": "OLD, Director", "resigned_on": "2020-01-01", "address": {"postal_code": "SE1 1AA"}},
                               {"name": "SMITH, Jo", "address": {"postal_code": "se1 1aa"}}]}
    site(web)
    fid = add(ctx, name="Archmark Abodes")      # the usual name check needs Ltd or the registered postcode on the site
    assert check_firm(ctx, fid) == "verified"
    e = event(ctx, fid, "verified")["corporate_evidence"]
    assert e["postcode_is"].startswith("a current officer") and e["postcode"] == "SE1 1AA"


def test_only_a_resigned_officer_at_the_site_postcode(ctx, web):
    web["search"] = [{**ARCHMARK, "address": {"postal_code": "DA1 1AA"}}]
    web["officers"] = {CH_NO: [{"name": "OLD, Director", "resigned_on": "2020-01-01", "address": {"postal_code": "SE1 1AA"}}]}
    site(web)
    assert rejected_pecr(ctx, add(ctx))


def test_postcode_mismatch_stays_rejected(ctx, web):
    web["search"] = [{**ARCHMARK, "address": {"postal_code": "DA1 1AA"}}]
    web["officers"] = {CH_NO: [{"name": "SMITH, Jo", "address": {"postal_code": "DA1 1AA"}}]}
    site(web)
    assert rejected_pecr(ctx, add(ctx))


@pytest.mark.parametrize("status", ["dissolved", "liquidation", "converted-closed"])
def test_company_not_active_stays_rejected(ctx, web, status):
    web["search"] = [{**ARCHMARK, "company_status": status}]
    site(web)
    assert rejected_pecr(ctx, add(ctx))


def test_partnership_type_is_not_corporate(ctx, web):
    web["search"] = [{**ARCHMARK, "title": "ARCHMARK ABODES LP", "company_type": "limited-partnership"}]
    site(web)
    assert rejected_pecr(ctx, add(ctx))


@pytest.mark.parametrize("footer", [
    "Archmark Abodes is a trading name of John Smith.",
    "John Smith t/a Archmark Abodes.",
    "Archmark Abodes is a trading name of Archmark Holdings Limited, registered in England.",
    "Archmark Abodes is owned by John Smith.",
    "Archmark Abodes is owned and operated by Archmark Holdings.",
    "We work for Bridgeway Housing Ltd across the borough.",
    "We are a general partnership.",
    "(c) 2025 Archmark Estates Ltd. All rights reserved.",
    "Registered in England, company number 09999999.",
])
def test_another_entity_or_sole_trader_on_the_site_stays_rejected(ctx, web, footer):
    web["ch"]["09999999"] = {"company_name": "OLD ARCHMARK LTD", "company_number": "09999999",
                             "company_status": "dissolved", "type": "ltd"}
    site(web, footer=footer)
    assert rejected_pecr(ctx, add(ctx))


def test_another_entity_on_a_legal_page_stays_rejected(ctx, web):
    site(web, footer='<a href="/privacy-policy">Privacy</a>',
         pages={"/privacy-policy": "<html><body><p>The data controller is Archmark Group Holdings Ltd.</p></body></html>"})
    assert rejected_pecr(ctx, add(ctx))


def test_schema_legal_name_of_another_company_stays_rejected(ctx, web):
    ld = '<script type="application/ld+json">{"@type": "RealEstateAgent", "name": "Archmark Abodes", ' \
         '"legalName": "Archmark Property Group Ltd"}</script>'
    site(web, extra_head=ld)
    assert rejected_pecr(ctx, add(ctx))


def test_third_parties_and_own_name_dont_count_as_another_entity(ctx, web):
    footer = ("Archmark Abodes Limited. Deposits are protected by the Tenancy Deposit Scheme, which is operated by "
              "The Dispute Service Ltd. Client money is protected by Propertymark. Website designed by Pixel Web "
              "Design Ltd. Find us on Rightmove PLC. Flats owned by our landlords are managed to a high standard.")
    site(web, footer=footer)
    fid = add(ctx)
    assert check_firm(ctx, fid) == "verified"
    assert event(ctx, fid, "verified")["corporate_via"] == "name+domain+postcode"


def test_virtual_office_postcode_never_counts(ctx, web):
    web["search"] = [{**ARCHMARK, "address": {"postal_code": "WC2H 9JQ"}}]
    site(web, footer="Registered office: 71-75 Shelton Street, London WC2H 9JQ")
    assert rejected_pecr(ctx, add(ctx))


def test_finder_had_another_company_number(ctx, web):
    site(web)
    assert rejected_pecr(ctx, add(ctx, company_no="07654321"))


def test_two_companies_pass_is_unsure(ctx, web):
    web["search"] = [ARCHMARK, {**ARCHMARK, "title": "ARCHMARK ABODES LLP", "company_number": "OC123456",
                                "company_type": "llp"}]
    site(web)
    assert rejected_pecr(ctx, add(ctx))


def test_plain_trade_name_never_counts(ctx, web):
    dom = "propertymanagement.co.uk"
    web["search"] = [{**ARCHMARK, "title": "PROPERTY MANAGEMENT LTD"}]
    site(web, dom=dom, title="Property Management | Block managers in Southwark")
    assert rejected_pecr(ctx, add(ctx, name="PM Southwark", dom=dom))


def test_headline_name_matches_when_the_domain_doesnt(ctx, web):
    dom = "abodes-se1.co.uk"
    site(web, dom=dom, extra_head='<meta property="og:site_name" content="Archmark Abodes">')
    fid = add(ctx, name="Abodes SE1", dom=dom)
    assert check_firm(ctx, fid) == "verified"
    assert event(ctx, fid, "verified")["corporate_evidence"]["name"] == "site name 'Archmark Abodes'"


def test_companies_house_down_is_retry_later(ctx, web, monkeypatch):
    site(web)
    seen = []

    def search(c, q):                  # the usual name check gets its answer; then Companies House goes down
        seen.append(q)
        if len(seen) > 1:
            raise apis.APIError("Companies House HTTP 502")
        return [apis._record(ARCHMARK)]
    monkeypatch.setattr(apis, "ch_search", search)
    fid = add(ctx)
    assert check_firm(ctx, fid) == "rejected"
    assert row(ctx, fid)["reject_reason"] == NOT_CORPORATE + ": Companies House HTTP 502, retry later"


def test_switch_off(ctx, web, monkeypatch):
    monkeypatch.setitem(fixflags.ON, "name_domain_postcode", False)
    site(web)
    assert rejected_pecr(ctx, add(ctx))


# ---------------------------------------------------------------- the pieces
def test_names_normalised_strictly():
    assert ndp.tokens("The Smith & Jones Lettings Ltd.") == ["smith", "and", "jones", "lettings"]
    assert ndp.flats("SMITH AND JONES LIMITED") == {"smithandjones", "smithjones"}
    assert "smithjones" in ndp.flats("Smith & Jones Ltd")
    assert ndp.flats("ACME UK LTD") == {"acmeuk"}               # 'UK' / 'Co' / 'Group' are part of the name
    assert ndp.keys("Archmark Abodes Limited") == {"archmark abodes"}
    assert ndp.plain("Property Management Ltd") and ndp.plain("London Lettings") and not ndp.plain("Archmark Abodes")
    assert ndp.labels("www.archmark-abodes.co.uk", {"archmarkabodes.co.uk", "abc.com"}) == ["archmarkabodes"]
    assert ndp.name_match("ARCHMARK ABODES LTD", ["archmarkabodes"], []) == "domain label 'archmarkabodes'"
    assert ndp.name_match("ARCHMARK ABODES (SOUTH) LTD", ["archmarkabodes"], []) is None
    assert ndp.name_match("ARCHMARK ABODE LTD", ["archmarkabodes"], ["Archmark Abodes"]) is None
    assert ndp.spaced("archmarkabodes", ["Welcome | Archmark Abodes - block managers"]) == "Archmark Abodes"
    assert ndp.spaced("smithjones", ["Smith & Jones Estate Agents"]) == "Smith & Jones"


def test_schema_org_names_read(ctx):
    from bs4 import BeautifulSoup
    from leadbot.checker.site import ld_org_names
    html = ('<script type="application/ld+json">{"@context": "https://schema.org", "@graph": [{"@type": "WebSite", '
            '"name": "Home"}, {"@type": ["Organization", "LocalBusiness"], "name": "Archmark Abodes", '
            '"legalName": "Archmark Abodes Ltd"}]}</script><script type="application/ld+json">{not json</script>')
    assert ld_org_names(BeautifulSoup(html, "lxml")) == (["Archmark Abodes"], ["Archmark Abodes Ltd"])


def test_allowlisted_read_only_report():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("upd_core", Path(__file__).parents[1] / "deploy/updater/core.py")
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core"] = core
    spec.loader.exec_module(core)
    assert core.parse_request("leadbot checker.namepostcode --report --days 7 --n 400 --ch-max 1500 --examples 10\n")
    for bad in ("leadbot checker.namepostcode --apply\n", "leadbot checker.namepostcode --report --days 30\n"):
        with pytest.raises(core.RequestRejected):
            core.parse_request(bad)


# ---------------------------------------------------------------- the one-off re-run (dry run first, batches)
def _reject_both(ctx, web, monkeypatch):
    """Two firms rejected by the old checks (proof switched off): Archmark (passes now) and a mismatch."""
    monkeypatch.setitem(fixflags.ON, "name_domain_postcode", False)
    site(web)
    site(web, dom="otherlets.co.uk", title="Other Lets | Block managers in Southwark")
    web["search"] = [ARCHMARK, {**ARCHMARK, "title": "OTHER LETS LTD", "company_number": "87654321",
                                "address": {"postal_code": "DA1 1AA"}}]
    a, b = add(ctx), add(ctx, name="Other", dom="otherlets.co.uk")
    assert rejected_pecr(ctx, a) and rejected_pecr(ctx, b)
    monkeypatch.setitem(fixflags.ON, "name_domain_postcode", True)
    monkeypatch.setattr(ndp, "CH_PACE", 0)
    return a, b


def test_sweep_dry_run_changes_nothing(ctx, web, monkeypatch):
    a, b = _reject_both(ctx, web, monkeypatch)
    res = ndp.sweep(ctx, apply=False)
    assert (res["looked"], res["passed"], res["requeued"]) == (2, 1, 0)
    assert "ARCHMARK ABODES LTD" in res["sample"][0]
    assert row(ctx, a)["status"] == "rejected" and not ctx.db.kv_get(f"ndp2:{a}")


def test_sweep_requeues_only_what_passes_once(ctx, web, monkeypatch):
    a, b = _reject_both(ctx, web, monkeypatch)
    res = ndp.sweep(ctx, apply=True)
    assert (res["looked"], res["passed"], res["requeued"]) == (2, 1, 1)
    assert row(ctx, a)["status"] == "found" and row(ctx, b)["status"] == "rejected"
    ka, kb = (json.loads(ctx.db.kv_get(f"ndp2:{x}")) for x in (a, b))
    assert (ka["r"], kb["r"]) == ("pass", "no") and kb["named"] and "registered office" in kb["why"]
    assert check_firm(ctx, a) == "verified"                       # the full checker, with the proof on
    assert ndp.sweep(ctx, apply=True) is None                     # finished: each firm once


def test_report_read_only_replay(ctx, web, monkeypatch, capsys):
    """The diagnostics report: crawl cache only, Companies House through the (here faked) read-only look-ups."""
    import argparse
    a, b = _reject_both(ctx, web, monkeypatch)
    calls = []
    monkeypatch.setattr(apis, "ch_search", lambda c, q: calls.append(q) or [apis._record(i) for i in web["search"]])
    monkeypatch.setattr(apis, "ch_officer_postcodes", lambda c, no: set())
    before = ctx.db.one("SELECT COUNT(*) n FROM events")["n"]
    args = argparse.Namespace(days=7, n=100, ch_max=50, examples=5, db=str(ctx.settings.db_path),
                              cache=str(ctx.fetcher.cache_dir))
    out = ndp.report(args)
    assert "PASS the 'name+domain+postcode' proof: 1" in out
    assert "ARCHMARK ABODES LTD 12345678" in out and "archmarkabodes.co.uk" in out
    assert "no postcode on the site is its registered office" in out
    assert calls and ctx.db.one("SELECT COUNT(*) n FROM events")["n"] == before
    assert (row(ctx, a)["status"], row(ctx, b)["status"]) == ("rejected", "rejected")


def test_live_gold_lion_estates_shape(ctx, web):
    """Live 16 Dec (firm 3307): Brave's name 'Gold Lion Estate' isn't the registered name, so the usual name check
    missed GOLD LION ESTATES LTD; its domain is exactly that name and its registered office HA1 1BD is on the site."""
    dom = "goldlionestates.co.uk"
    web["search"] = [{**ARCHMARK, "title": "GOLD LION ESTATES LTD", "company_number": "13736818",
                      "address": {"postal_code": "HA1 1BD"}}]
    web["sites"][dom] = {"/": home(title="Gold Lion Estates | Lettings and block management in Harrow",
                                   footer="Copyright © 2026 Gold Lion Estates - All Rights Reserved. Powered by "
                                          "GoDaddy Website Builder").replace("London SE1 1AA", "Harrow HA1 1BD"),
                         "/about-us": ABOUT, "/contact-us": CONTACT}
    fid = add(ctx, name="Gold Lion Estate", dom=dom, source="brave")
    assert check_firm(ctx, fid) == "verified" and row(ctx, fid)["company_no"] == "13736818"


def test_register_firm_with_no_postcode_on_its_site_stays_rejected(ctx, web):
    """Live 16 Dec: ARCHMARK ABODES LIMITED (companies_house source) - the domain is exactly its name, but its pages
    show no postcode at all, so the strict rule can't tie the site to the registered company."""
    web["search"] = [{**ARCHMARK, "address": {"postal_code": "RM14 2RS"}}]
    web["sites"][DOM] = {"/": home().replace("Office: 10 Union Street, London SE1 1AA.", "Serving Southwark."),
                         "/about-us": ABOUT, "/contact-us": CONTACT}
    fid = add(ctx, name="ARCHMARK ABODES LIMITED", source="companies_house", company_no=CH_NO, postcode="RM14 2RS")
    assert check_firm(ctx, fid) == "rejected"
    assert row(ctx, fid)["reject_reason"].startswith(NOT_CORPORATE) or row(ctx, fid)["reject_reason"] == "area unknown"



# ---------------------------------------------------------------- 2nd step: one more page + the wider postcode reading
def _no_pc_home(**kw):
    return home(**kw).replace("Office: 10 Union Street, London SE1 1AA.", "Serving Southwark and Lambeth.")


def test_one_more_page_find_us_gives_the_postcode(ctx, web):
    web["sites"][DOM] = {"/": _no_pc_home(footer='<a href="/find-us">Find us</a>'), "/about-us": ABOUT,
                         "/contact-us": CONTACT,
                         "/find-us": "<html><body><h2>Find us</h2><p>10 Union Street, London se1 1aa</p></body></html>"}
    fid = add(ctx)
    assert check_firm(ctx, fid) == "verified"
    ev = event(ctx, fid, "verified")
    assert ev["corporate_evidence"]["postcode"] == "SE1 1AA"
    assert ev["corporate_evidence"]["more_page"] == f"https://{DOM}/find-us"
    assert ev["ndp_more"]["read"] is True


def test_one_more_page_only_when_the_name_matches(ctx, web):
    web["search"] = [{**ARCHMARK, "title": "SOMEONE ELSE LTD"}]
    web["sites"][DOM] = {"/": _no_pc_home(footer='<a href="/find-us">Find us</a>'), "/about-us": ABOUT,
                         "/contact-us": CONTACT, "/find-us": "<html><body><p>London SE1 1AA</p></body></html>"}
    fid = add(ctx)
    assert rejected_pecr(ctx, fid)
    assert not any(c.endswith("/find-us") for c in web["calls"])       # no name match: no extra fetch


def test_one_more_page_at_most_one_and_it_counts_for_other_entities(ctx, web):
    web["sites"][DOM] = {"/": _no_pc_home(footer='<a href="/find-us">Find us</a> <a href="/our-offices">Offices</a>'),
                         "/about-us": ABOUT, "/contact-us": CONTACT,
                         "/find-us": "<html><body><p>Archmark Abodes is a trading name of Archmark Holdings Ltd, "
                                     "10 Union Street, London SE1 1AA</p></body></html>",
                         "/our-offices": "<html><body><p>London SE1 1AA</p></body></html>"}
    fid = add(ctx)
    assert rejected_pecr(ctx, fid)
    extra = [c for c in web["calls"] if c.endswith(("/find-us", "/our-offices"))]
    assert extra == [f"https://{DOM}/find-us"]
    assert "another entity" in event(ctx, fid, "rejected")["ndp"]


def test_one_more_page_respects_robots(ctx, web):
    web["sites"][DOM] = {"/": _no_pc_home(footer='<a href="/find-us">Find us</a>'), "/about-us": ABOUT,
                         "/contact-us": CONTACT, "/robots.txt": "User-agent: *\nDisallow: /find-us\n",
                         "/find-us": "<html><body><p>London SE1 1AA</p></body></html>"}
    fid = add(ctx)
    assert rejected_pecr(ctx, fid)
    assert not any(c.endswith("/find-us") for c in web["calls"])
    assert "no postcode on the site (one more page could not be read)" in event(ctx, fid, "rejected")["ndp"]


def test_one_more_page_switch_off(ctx, web, monkeypatch):
    monkeypatch.setitem(fixflags.ON, "ndp_more_page", False)
    web["sites"][DOM] = {"/": _no_pc_home(footer='<a href="/find-us">Find us</a>'), "/about-us": ABOUT,
                         "/contact-us": CONTACT, "/find-us": "<html><body><p>London SE1 1AA</p></body></html>"}
    assert rejected_pecr(ctx, add(ctx))
    assert not any(c.endswith("/find-us") for c in web["calls"])


@pytest.mark.parametrize("where", [
    '<p>10 Union Street, London<br>se1  1aa</p>',                                      # lower case, odd spacing
    '<p>10 Union Street, London SE11AA</p>',                                          # no space
    '<script type="application/ld+json">{"@type": "RealEstateAgent", "address": {"@type": "PostalAddress", '
    '"streetAddress": "10 Union Street", "postalCode": "se1 1aa"}}</script>',          # schema.org PostalAddress
    '<iframe src="https://www.google.com/maps/embed?pb=!1m18!2s10%20Union%20St%2C%20London%20SE1%201AA!5e0"></iframe>',
    '<iframe src="https://maps.google.com/maps?q=10+Union+Street,+London+SE1+1AA&output=embed"></iframe>',
    '<div class="map" data-address="10 Union Street, London SE1 1AA"></div>',
])
def test_wider_postcode_reading_on_the_pages_read(ctx, web, where):
    web["sites"][DOM] = {"/": _no_pc_home(footer=where), "/about-us": ABOUT, "/contact-us": CONTACT}
    fid = add(ctx)
    assert check_firm(ctx, fid) == "verified"
    assert event(ctx, fid, "verified")["corporate_evidence"]["postcode"] == "SE1 1AA"


def test_loose_postcodes_shapes():
    from leadbot.checker.site import loose_postcodes
    assert loose_postcodes("London se1 1aa, also EC1V2NX and W1T  6EB") == ["SE1 1AA", "EC1V 2NX", "W1T 6EB"]
    assert loose_postcodes("Q1 1AA, ab12cde, AB1 1CI, call 0207 123 4567, 2nd floor") == []
    assert loose_postcodes("unit 4b2 3rd") == []                                  # glued to other characters


def test_more_links_order():
    from leadbot.checker.site import more_links
    html = ('<a href="/about-us">About</a><a href="/contact">Contact</a><a href="/find-us">Find us</a>'
            '<a href="/privacy">Privacy</a><a href="https://other.com/find-us">x</a><a href="/files/map.pdf">Map</a>')
    assert more_links(html, f"https://{DOM}/", {DOM}) == [f"https://{DOM}/find-us", f"https://{DOM}/contact",
                                                         f"https://{DOM}/about-us"]


def test_sweep_v2_looks_again_at_v1_rejects(ctx, web, monkeypatch):
    """Version 1 (no extra page) marked a firm 'no'; version 2 reads one more page and requeues it."""
    monkeypatch.setitem(fixflags.ON, "name_domain_postcode", False)
    web["sites"][DOM] = {"/": _no_pc_home(footer='<a href="/find-us">Find us</a>'), "/about-us": ABOUT,
                         "/contact-us": CONTACT, "/find-us": "<html><body><p>London SE1 1AA</p></body></html>"}
    fid = add(ctx)
    assert rejected_pecr(ctx, fid)
    monkeypatch.setitem(fixflags.ON, "name_domain_postcode", True)
    monkeypatch.setattr(ndp, "CH_PACE", 0)
    ctx.db.kv_set(f"ndp:{fid}", "no")
    ctx.db.kv_set("ndp_sweep_start:1", ctx.db.scalar("SELECT datetime('now')"))
    res = ndp.sweep(ctx, apply=True)
    assert (res["looked"], res["passed"], res["requeued"], res["more_pages"]) == (1, 1, 1, 1)
    assert json.loads(ctx.db.kv_get(f"ndp2:{fid}"))["more"] == f"https://{DOM}/find-us"
