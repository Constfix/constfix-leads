"""SOURCE1 16 Dec (Ray 11:41 UK 'find more good leads faster'): read-only probes for new public registers before any
source is switched on - the Property Redress Scheme / client money protection member searches (member_search.py) and
council licence registers (licensing.py). Offline: httpx MockTransport sites and a fake headless browser."""
import csv
import importlib.util
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from leadbot.finder import licensing as L, member_search as MS
from leadbot.http import Page, PoliteFetcher

ROOT = Path(__file__).resolve().parents[1]


def _core():
    spec = importlib.util.spec_from_file_location("upd_core_src1", ROOT / "deploy/updater/core.py")
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core_src1"] = core
    spec.loader.exec_module(core)
    return core


# ---------------------------------------------------------------- reading answers
def test_json_answer_keeps_only_name_postcode_website_and_never_the_registers_own_site():
    data = {"total": 4, "results": [
        {"id": 12, "companyName": "Acme Lettings Ltd", "tradingName": "Acme Lettings", "email": "jo@acme.co.uk",
         "phone": "020 7000 0000", "contactName": "Jo Bloggs",
         "address": {"line1": "1 High St", "postcode": "se1 1aa"}, "website": "www.acmelettings.co.uk"},
        {"id": 13, "name": "Far Lets", "postcode": "LS1 1AA", "web": ""},
        {"id": 14, "name": "Own Page", "postcode": "CR0 1AA", "website": "https://www.propertyredress.co.uk/m/14"},
        {"id": 15, "name": "No Postcode Lets"}]}
    recs = MS.records_from_json(data, ("propertyredress.co.uk",))
    assert recs[0] == {"mid": "12", "name": "Acme Lettings", "legal_name": "Acme Lettings Ltd", "postcode": "SE1 1AA",
                       "url": "https://www.acmelettings.co.uk/", "company_no": None}
    assert [r["name"] for r in recs] == ["Acme Lettings", "Far Lets", "Own Page"]
    assert recs[2]["url"] is None                          # a link back to the register is not the firm's site
    assert "jo@" not in json.dumps(recs) and "020 7000" not in json.dumps(recs) and "Bloggs" not in json.dumps(recs)


def test_html_answer_cards_with_postcode_name_and_external_site():
    html = """<html><body><nav>Head office SW1A 1AA</nav><div class=results>
      <div class=card><h3>Birch Block Management</h3><p>2 Road, Kingston KT1 1AA</p>
        <a href="https://birchblock.co.uk/">Website</a> <a href="mailto:a@birch.co.uk">Email</a></div>
      <div class=card><span>Member since 2019</span><h3>Cedar Homes</h3><p>3 Road, Croydon CR0 2AB</p>
        <a href="/member/3">View</a></div>
    </div><footer>Scheme office, Watford WD17 1AA</footer></body></html>"""
    recs = MS.records_from_html(html, "https://www.propertyredress.co.uk/agent-finder")
    assert [(r["name"], r["postcode"], r["url"]) for r in recs] == [
        ("Birch Block Management", "KT1 1AA", "https://birchblock.co.uk/"), ("Cedar Homes", "CR0 2AB", None)]


def test_contact_forms_are_never_a_search_route():
    html = """<form action="/agent-finder" method="get"><input name="q" placeholder="Postcode or town">
      <select name="radius"><option value="5">5 miles</option><option value="10">10</option></select>
      <button>Search</button></form>
      <form method="post" action="/contact"><input name="name"><input type="email" name="email">
      <textarea name="message"></textarea></form>
      <form method="post" action="/search"><input name="q"></form>"""
    fs = MS.forms_of(html, "https://x.co.uk/a")
    assert [f["contact"] for f in fs] == [False, True, False]
    assert MS.search_form_url(fs[0], "Croydon") == "https://x.co.uk/agent-finder?q=Croydon&radius=5"
    assert MS.search_form_url(fs[1], "Croydon") is None    # contact form
    assert MS.search_form_url(fs[2], "Croydon") is None    # POST: only shown, never sent by the static check


def test_search_template_from_the_call_the_page_made():
    assert MS.template_of("https://api.x.com/members?search=Croydon&page=1", None, "Croydon") == \
        ("https://api.x.com/members?search={q}&page=1", None)
    assert MS.template_of("https://api.x.com/members", '{"postcode":"SE1","r":5}', "SE1") == \
        ("https://api.x.com/members", '{"postcode":"{q}","r":5}')
    assert MS.template_of("https://api.x.com/config.json", None, "SE1") == (None, None)


# ---------------------------------------------------------------- the PRS probe end to end
HOME = """<html><body><a href="/agent-finder">Agent finder</a> <a href="/terms-and-conditions">Terms and conditions</a>
  <a href="/privacy-policy">Privacy policy</a><p>Over 20,000 members</p></body></html>"""
TERMS = """<html><body><main><h1>Website terms</h1><p>You may view and print pages for your own use.</p>
  <p>You must not use any automated system, robot or scraper to extract data from this website without our prior
  written permission.</p></main></body></html>"""
FINDER = """<html><body><h1>Find an agent</h1>
  <div id="app"><input type="text" name="location" placeholder="Enter a postcode or town"></div>
  <form method="post" action="/contact"><input name="n"><input type="email" name="e"><textarea name="m"></textarea>
  </form><script src="https://widgets.example-app.com/finder.js"></script></body></html>"""
ANSWER = {"members": [{"id": "A1", "name": "Acme Lettings", "postcode": "CR0 1AA", "website": "acme-lettings.co.uk",
                       "email": "a@acme-lettings.co.uk"},
                      {"id": "A2", "name": "Northern Lets", "postcode": "M1 1AA"}]}


@pytest.fixture
def prs_web(tmp_path):
    calls = []

    def handler(req):
        calls.append(f"{req.method} {req.url}")
        host, path = req.url.host, req.url.path
        if host == "www.theprs.co.uk":
            return httpx.Response(301, headers={"location": "https://www.propertyredress.co.uk/"})
        if host == "api.example-app.com":
            if path == "/robots.txt":
                return httpx.Response(404)
            return httpx.Response(200, json=ANSWER)
        if path == "/robots.txt":                          # Webflow serves its home page here
            return httpx.Response(200, html=HOME)
        pages = {"/": HOME, "/terms-and-conditions": TERMS, "/agent-finder": FINDER}
        if path in pages:
            return httpx.Response(200, html=pages[path])
        return httpx.Response(301, headers={"location": "https://www.propertyredress.co.uk/"})
    f = PoliteFetcher(tmp_path / "c", per_host_delay=0,
                      client=httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True))
    return f, calls


class FakeBrowserPage:
    def __init__(self, fetcher):
        self.fetcher, self.handlers, self.typed, self.url = fetcher, [], None, ""
        self.keyboard = SimpleNamespace(press=self._press)

    def on(self, ev, fn):
        self.handlers.append(fn)

    def evaluate(self, js):
        if "data-cf-probe', '1'" in js:
            return "location Enter a postcode or town"
        return None

    def fill(self, sel, text):
        assert sel == '[data-cf-probe="1"]'
        self.typed = text

    def _press(self, key):
        url = f"https://api.example-app.com/v1/members?q={self.typed}&radius=10"
        body = self.fetcher.client.get(url).text
        resp = SimpleNamespace(request=SimpleNamespace(resource_type="xhr", method="GET", url=url, post_data=None),
                               status=200, headers={"content-type": "application/json"}, text=lambda: body)
        for h in self.handlers:
            h(resp)

    def wait_for_load_state(self, *a, **k):
        return None

    def content(self):
        return "<html><body>results</body></html>"


class FakeRenderer:
    made = []

    def __init__(self, ctx):
        self.ctx, self._page = ctx, None
        FakeRenderer.made.append(self)

    def _start(self):
        self._page = FakeBrowserPage(self.ctx.fetcher)

    def get(self, url):
        if not self.ctx.fetcher.allowed(url):
            return Page(url, url, 0, "", error="robots.txt disallows")
        self._page.url = url
        return Page(url, url, 200, FINDER)

    def close(self):
        pass


def test_prs_probe_shows_robots_terms_forms_and_the_search_call(prs_web, ctx):
    f, calls = prs_web
    ctx.tunables.set(["finder", "member_search"], {}, "test")     # no search call configured yet (v23 has PRS's)
    lines = []
    assert MS.probe("prs", term="Croydon", out=lines.append, fetcher=f, db=ctx.db,
                    renderer_factory=FakeRenderer) == 0
    text = "\n".join(lines)
    assert "not a robots file" in text                                         # Webflow's HTML 'robots.txt'
    assert "https://www.propertyredress.co.uk/agent-finder [Agent finder]" in text
    assert "https://www.propertyredress.co.uk/terms-and-conditions" in text and "privacy-policy" in text
    assert "!! You must not use any automated system" in text                 # a ban is flagged for the person
    assert "CONTACT FORM: never used" in text and "widgets.example-app.com" in text
    assert "typing 'Croydon' into location" in text and "headings / labels: Find an agent" in text
    assert "search template: https://api.example-app.com/v1/members?q={q}&radius=10" in text
    assert "members: 2; in London + ~1 h 1; with a website 1; in area and new to us 1" in text
    assert "fields top ['members'], item ['email', 'id', 'name', 'postcode', 'website']" in text   # names, no values
    assert "Acme Lettings" in text and "Northern Lets" not in text and "a@acme" not in text
    assert not [c for c in calls if c.startswith("POST")]                     # nothing posted anywhere
    assert ctx.db.scalar("SELECT COUNT(*) FROM sqlite_master WHERE name LIKE 'member_search%'") == 0


def test_a_search_call_that_needs_a_captcha_token_is_flagged(prs_web, ctx, monkeypatch):
    f, _ = prs_web
    ctx.tunables.set(["finder", "member_search"], {}, "test")     # no search call configured yet (v23 has PRS's)
    orig = FakeBrowserPage._press

    def press(self, key):
        self.typed = self.typed + "&g-recaptcha-response=abc"
        orig(self, key)
    monkeypatch.setattr(FakeBrowserPage, "_press", press)
    lines = []
    MS.probe("prs", term="Croydon", out=lines.append, fetcher=f, db=ctx.db, renderer_factory=FakeRenderer)
    assert "!! this call carries a CAPTCHA / challenge token: NOT usable" in "\n".join(lines)


def test_probe_without_a_browser_and_no_search_page(tmp_path, ctx):
    def handler(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /check-a-member\n")
        if req.url.path == "/":
            return httpx.Response(200, html="<html><a href='/check-a-member'>Check a member</a></html>")
        return httpx.Response(404)
    f = PoliteFetcher(tmp_path / "c", per_host_delay=0,
                      client=httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True))
    lines = []
    assert MS.probe("cmp", out=lines.append, fetcher=f, db=ctx.db, browser=False) == 0
    text = "\n".join(lines)
    assert "Disallow: /check-a-member" in text
    assert "page https://www.clientmoneyprotect.co.uk/check-a-member: DISALLOWED by robots.txt (not read)" in text
    assert "no member-search page found" in text


# ---------------------------------------------------------------- council licence registers
def test_register_columns_and_company_holders_only():
    rows = [["Council HMO register"], [],
            ["Licence No", "Address of Licensed Property", "Postcode", "Licence Holder Name", "Licence Holder Address",
             "Manager Name", "Manager Address"],
            ["L1", "1 High St", "SE1 1AA", "Mr John Smith", "2 Road N1 1AA", "Acme Lettings Ltd",
             "10 Office St, Croydon CR0 2AB"],
            ["L2", "3 Low St", "E1 6AN", "Birch Homes Limited", "5 Lane, Leeds LS1 1AA", "", ""],
            ["L3", "4 Far St", "LS2 1AA", "Jane Doe", "", "Jane Doe", ""],
            ["L4", "5 St", "SE2 2AA", "Acme Lettings Ltd", "", "acme lettings ltd", ""]]
    comps, st = L.companies_in(rows)
    assert st["rows"] == 4 and st["in_area"] == 3 and st["holder_company"] == 2 and st["manager_company"] == 2
    assert {(c["name"], c["role"], c["postcode"]) for c in comps} == {
        ("Acme Lettings Ltd", "manager", "CR0 2AB"), ("Birch Homes Limited", "holder", "LS1 1AA"),
        ("Acme Lettings Ltd", "holder", "SE2 2AA")}
    assert not [c for c in comps if "Smith" in c["name"] or "Doe" in c["name"]]
    assert L.corporate("ACME PROPERTIES LIMITED") and L.corporate("Grove LLP") and L.corporate("Oak Homes Ltd.")
    assert not L.corporate("Mr Acme Ltd") and not L.corporate("Smith & Co") and not L.corporate("")


def test_licensing_probe_lists_datasets_and_looks_inside_our_councils_files(tmp_path, ctx):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Licence Number", "Property Address", "Licence Holder", "Managing Agent"])
    w.writerow(["1", "1 Road, London SE5 1AA", "Mrs Anne Person", "Oak Lettings Ltd"])
    w.writerow(["2", "2 Road, London SE5 2AA", "Pine Property Limited", ""])
    datasets = {"result": {"results": [
        {"id": "d1", "title": "HMO licence register", "organization": {"title": "London Borough of Southwark"},
         "license_title": "Open Government Licence", "notes": "Updated monthly. Not intended for marketing purposes.",
         "resources": [{"format": "CSV", "url": "https://files.example.gov.uk/hmo.csv"}]},
        {"id": "d2", "title": "HMO register", "organization": {"title": "Leeds City Council"},
         "resources": [{"format": "CSV", "url": "https://files.example.gov.uk/leeds.csv"}]}]}}
    fetched = []

    def handler(req):
        fetched.append(str(req.url))
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        if "package_search" in req.url.path:
            return httpx.Response(200, json=datasets)
        if req.url.path == "/hmo.csv":
            return httpx.Response(200, text=buf.getvalue())
        return httpx.Response(404)
    f = PoliteFetcher(tmp_path / "c", per_host_delay=0,
                      client=httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True))
    lines = []
    assert L.probe(out=lines.append, fetcher=f, db=ctx.db) == 0
    text = "\n".join(lines)
    assert "OUR AREA  | HMO licence register | London Borough of Southwark | licence Open Government Licence" in text
    assert "note: Not intended for marketing purposes." in text
    assert "elsewhere | HMO register | Leeds City Council" in text
    assert "manager Oak Lettings Ltd" in text and "holder  Pine Property Limited" in text
    assert "Anne Person" not in text                                       # people are never printed
    assert not [u for u in fetched if u.endswith("leeds.csv")]              # outside our area: not downloaded


def test_probes_are_allowlisted_read_only():
    core = _core()
    assert core.parse_request("leadbot finder.member_search --probe --register prs\n"
                              "leadbot finder.member_search --probe --register cmp --term croydon --no-browser\n"
                              "leadbot finder.member_search --report\nleadbot finder.licensing --probe --files 8\n"
                              "leadbot finder.licensing --probe --councils\n")
    for bad in ("leadbot finder.member_search --probe --register tpo", "leadbot finder.licensing --apply",
                "leadbot finder.member_search --term https://x.com"):
        with pytest.raises(core.RequestRejected):
            core.parse_request(bad + "\n")


def test_council_sites_sitemaps_lead_to_register_pages_and_their_files(tmp_path):
    index = """<?xml version="1.0"?><sitemapindex><sitemap><loc>https://www.alpha.gov.uk/sitemap.xml?page=1</loc>
      </sitemap></sitemapindex>"""
    pages = """<?xml version="1.0"?><urlset><url><loc>https://www.alpha.gov.uk/housing/private-renting</loc></url>
      <url><loc>https://www.alpha.gov.uk/housing/property-licensing/public-register-of-licences</loc></url>
      <url><loc>https://www.alpha.gov.uk/business/licences/alcohol</loc></url></urlset>"""
    register = """<html><body><main><h1>Public register of licences</h1>
      <p>The register is published for information and is not intended for marketing purposes.</p>
      <a href="/media/1234/hmo-register.xlsx">HMO register (XLSX)</a> <a href="/media/99/selective.pdf">Selective</a>
      </main></body></html>"""

    def handler(req):
        h, path = req.url.host, req.url.path
        if h == "www.beta.gov.uk":
            return httpx.Response(404)
        if path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /search\n"
                                            "Sitemap: https://www.alpha.gov.uk/sitemap.xml\n")
        if path == "/sitemap.xml":
            return httpx.Response(200, text=pages if req.url.params.get("page") else index)
        if path.endswith("public-register-of-licences"):
            return httpx.Response(200, html=register)
        return httpx.Response(404)
    f = PoliteFetcher(tmp_path / "c", per_host_delay=0,
                      client=httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True))
    lines = []
    got = L.council_pages(f, lines.append, councils={"Alpha": "www.alpha.gov.uk", "Beta": "www.beta.gov.uk"})
    text = "\n".join(lines)
    assert "Alpha (www.alpha.gov.uk): sitemaps read 2; licence-register pages 1" in text
    assert "/housing/property-licensing/public-register-of-licences" in text and "alcohol" not in text
    assert "HMO register (XLSX)" in text and "hmo-register.xlsx" in text and "selective.pdf" in text
    assert "note: The register is published for information and is not intended for marketing purposes." in text
    assert "Beta (www.beta.gov.uk): sitemaps read 1; licence-register pages 0" in text     # /sitemap.xml: 404
    assert got == [{"council": "Alpha", "page": "https://www.alpha.gov.uk/housing/property-licensing/"
                    "public-register-of-licences", "files": ["https://www.alpha.gov.uk/media/1234/hmo-register.xlsx",
                                                             "https://www.alpha.gov.uk/media/99/selective.pdf"]}]
