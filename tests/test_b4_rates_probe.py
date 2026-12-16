"""B4 16 Dec (research R1 round 9 card 2): read-only probe of London councils' business-rates (NNDR) lists - their
re-use / 'not for marketing' sentences and what the files hold (company ratepayers only; never a person or sole
trader). Barnet and Camden are never read. Offline: httpx MockTransport sites, nothing stored."""
import csv
import importlib.util
import io
import json
import sys
from pathlib import Path

import httpx
import pytest

from leadbot.finder import rates as R
from leadbot.http import PoliteFetcher

ROOT = Path(__file__).resolve().parents[1]


def _core():
    spec = importlib.util.spec_from_file_location("upd_core_b4rates", ROOT / "deploy/updater/core.py")
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core_b4rates"] = core
    spec.loader.exec_module(core)
    return core


def rates_csv(title_row=True):
    buf = io.StringIO()
    w = csv.writer(buf)
    if title_row:
        w.writerow(["Business rates accounts - companies (published quarterly)"])
    w.writerow(["Property Reference", "Ratepayer Name", "Full Property Address", "Postcode", "Description",
                "Rateable Value"])
    w.writerow(["1", "Oak Lettings Ltd", "1 High St, London", "E17 4AA", "Offices and premises", "12000"])
    w.writerow(["2", "Oak Lettings Ltd", "9 Low St, London", "E17 9ZZ", "Shop and premises", "9000"])
    w.writerow(["3", "Mr John Smith", "2 Road, London", "E17 5BB", "Shop and premises", "5000"])
    w.writerow(["4", "Jane Doe t/a Doe Lettings", "3 Road, London", "E17 6CC", "Offices", "6000"])
    w.writerow(["5", "BIRCH HOLDINGS LIMITED T/A Birch Block Management", "4 Road, London", "E10 7DD", "Offices",
                "8000"])
    w.writerow(["6", "Pizza Express (Restaurants) Ltd", "5 Road, London", "E17 7EE", "Restaurant", "30000"])
    w.writerow(["7", "Fixit Repairs & Maintenance Ltd", "6 Road", "E4 8FF", "Workshop", "7000"])
    w.writerow(["8", "Far Away Estates Ltd", "7 Road, Leeds", "LS1 1AA", "Offices", "7000"])
    w.writerow(["9", "Trustees of the Grove Pension Ltd", "8 Road", "E17 1GG", "Offices", "7000"])
    return buf.getvalue()


# ---------------------------------------------------------------- reading a list
def test_company_ratepayers_only_people_and_sole_traders_never_kept():
    rows = list(csv.reader(io.StringIO(rates_csv())))
    comps, st = R.ratepayers_in(rows, known={"pizza express restaurants"})
    names = {c["name"]: c for c in comps}
    assert set(names) == {"Oak Lettings Ltd", "BIRCH HOLDINGS LIMITED", "Pizza Express (Restaurants) Ltd",
                          "Fixit Repairs & Maintenance Ltd", "Far Away Estates Ltd"}
    assert names["Oak Lettings Ltd"]["postcodes"] == ["E17 4AA", "E17 9ZZ"]
    assert names["BIRCH HOLDINGS LIMITED"]["trading"] == "Birch Block Management"
    assert st["rows"] == 9 and st["named"] == 9 and st["companies"] == 6 and st["not_companies"] == 3
    assert st["in_area"] == 5                                   # company rows rated in London (Leeds is not)
    assert st["finder_names"] == 3 and st["finder_names_in_area"] == 2      # Oak, Birch (t/a) ; Far Away is Leeds
    assert st["repair_words"] == 1 and st["repair_words_in_area"] == 1
    assert st["known"] == 1
    assert st["columns"]["ratepayer"] == "Ratepayer Name" and st["columns"]["postcode"] == "Postcode"
    dump = json.dumps([comps, st])
    assert "Smith" not in dump and "Jane Doe" not in dump and "Doe Lettings" not in dump    # people / sole traders
    assert "Trustees" not in dump


def test_a_list_without_a_header_row_is_not_read_as_columns():
    # live 16 Dec (diag lead2-probes-1305): Barnet's rates list was read with 'All4agents Ltd' as a column name
    rows = [["All4agents Ltd", "1 Road", "N12 8NU"], ["Alni Limited", "2 Road", "N3 1AA"]]
    comps, st = R.ratepayers_in(rows)
    assert comps == [] and st.get("no_header") == 1


def test_legal_and_trading_names():
    assert R.legal_name("ABC LIMITED T/A XYZ Lettings") == "ABC LIMITED"
    assert R.trading_name("ABC LIMITED T/A XYZ Lettings") == "XYZ Lettings"
    assert R.legal_name("Grove LLP") == "Grove LLP" and R.legal_name("Oak Homes Ltd.") == "Oak Homes Ltd."
    for person in ("Mr John Smith", "John Smith t/a Smith Lettings", "Smith & Co", "XYZ Limited Partnership",
                   "Oak Estates Limited (in liquidation)", "Executors of A Smith Ltd", ""):
        assert R.legal_name(person) is None, person
    assert R.legal_name("Costa Ltd") == "Costa Ltd"                 # 'ta' inside a word is not 'trading as'
    assert R.property_name("Acme Block Management Ltd") and R.property_name("Birch Lettings Limited")
    assert not R.property_name("ABC Management Ltd") and not R.property_name("Grove Properties Ltd")
    assert not R.property_name("Smith & Co Ltd") and not R.property_name("Pizza Express Ltd")


def test_barnet_and_camden_are_never_read():
    assert R.never("London Borough of Barnet") == "Barnet" and R.never("Camden") == "Camden"
    assert R.never("https://open.barnet.gov.uk/download/rates.csv") == "Barnet"
    assert R.never("https://opendata.camden.gov.uk/x.csv") == "Camden"
    assert R.never("Waltham Forest") is None and R.never("https://data.hounslow.gov.uk/x.csv") is None
    allc = {**R.councils_for(1), **R.councils_for(2), **R.councils_for(3)}
    assert "Barnet" not in allc and "Camden" not in allc and len(allc) == len(R.COUNCILS) - 2
    assert list(R.councils_for(council="waltham_forest")) == ["Waltham Forest"]


# ---------------------------------------------------------------- the probe end to end
def _site(calls, ban=False):
    sitemap = """<?xml version="1.0"?><urlset>
      <url><loc>https://www.alpha.gov.uk/business/business-rates/pay-your-business-rates</loc></url>
      <url><loc>https://www.alpha.gov.uk/business/business-rates/apply-for-relief-information</loc></url>
      <url><loc>https://www.alpha.gov.uk/council/foi/business-rates-data</loc></url>
      <url><loc>https://www.alpha.gov.uk/housing/hmo</loc></url></urlset>"""
    page = f"""<html><body><main><h1>Business rates data</h1>
      <p>We publish business rates account information quarterly. Names of private individuals and sole traders are
      not included.</p>
      <p>You may re-use this information under the Open Government Licence v3.0.</p>
      {'<p>This information must not be used for marketing or sales purposes.</p>' if ban else ''}
      <a href="/media/1/business-rates-accounts-q3.csv">Business rates accounts Q3 (CSV)</a>
      <a href="/media/2/credits.pdf">Credit balances (PDF)</a></main></body></html>"""

    def handler(req):
        calls.append(str(req.url))
        h, path = req.url.host, req.url.path
        if h.endswith("barnet.gov.uk") or h.endswith("camden.gov.uk"):
            return httpx.Response(200, text="should never be asked")
        if path == "/robots.txt":
            return httpx.Response(200, text=f"User-agent: *\nDisallow: /search\nSitemap: https://{h}/sitemap.xml\n")
        if path == "/sitemap.xml":
            return httpx.Response(200, text=sitemap.replace("www.alpha.gov.uk", h))
        if path.endswith("business-rates-data"):
            return httpx.Response(200, html=page)
        if path.endswith(".csv"):
            return httpx.Response(200, text=rates_csv())
        return httpx.Response(404)
    return handler


def _fetcher(tmp_path, handler):
    return PoliteFetcher(tmp_path / "c", per_host_delay=0,
                         client=httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True))


def test_council_probe_prints_terms_columns_and_counts_companies_only(tmp_path, ctx):
    calls, lines = [], []
    f = _fetcher(tmp_path, _site(calls))
    assert R.probe(out=lines.append, fetcher=f, db=ctx.db, files=4, council="alpha",
                   councils={"Alpha": "www.alpha.gov.uk", "Barnet": "www.barnet.gov.uk"}) == 0
    text = "\n".join(lines)
    assert "Alpha (www.alpha.gov.uk): sitemaps read 1; business-rates data pages 2" in text
    assert "/pay-your-business-rates" not in text                   # paying rates is not a data page
    assert text.index("/council/foi/business-rates-data") < text.index("/apply-for-relief-information")
    assert "note: You may re-use this information under the Open Government Licence v3.0." in text
    assert "note: Names of private individuals and sole traders are not included." in text
    assert "business-rates-accounts-q3.csv" in text and "credits.pdf" in text
    assert "columns (6): Property Reference | Ratepayer Name | Full Property Address | Postcode" in text
    assert "companies (Ltd/LLP/PLC/CIC) 6 = 5 distinct" in text and "not companies" in text
    assert "the finder would look up 3 (in our area 2)" in text
    assert "e.g. Oak Lettings Ltd" in text and "BIRCH HOLDINGS LIMITED (t/a Birch Block Management)" in text
    assert "Smith" not in text and "Jane Doe" not in text                     # never a person
    assert "no ban sentence found" in text
    assert not [c for c in calls if "barnet" in c or "camden" in c]          # never asked
    assert not list(tmp_path.glob("**/*.csv"))                              # nothing kept


def test_a_page_that_bans_marketing_is_flagged_and_its_files_not_read(tmp_path):
    calls, lines = [], []
    f = _fetcher(tmp_path, _site(calls, ban=True))
    R.probe(out=lines.append, fetcher=f, db=None, files=4, councils={"Alpha": "www.alpha.gov.uk"})
    text = "\n".join(lines)
    assert "!! This information must not be used for marketing or sales purposes." in text
    assert "possible marketing ban" in text
    assert not [c for c in calls if c.endswith(".csv")]


def test_catalogue_datasets_of_our_councils_and_never_barnet(tmp_path, ctx):
    datasets = {"result": {"results": [
        {"id": "d1", "title": "Business rates - company accounts",
         "organization": {"title": "London Borough of Hounslow"},
         "license_title": "Open Government Licence", "notes": "Updated quarterly. Individuals are not included.",
         "resources": [{"format": "CSV", "url": "https://data.hounslow.test/rates.csv"}]},
        {"id": "d2", "title": "Business Rates Register & Empty Commercial Properties",
         "organization": {"title": "London Borough of Barnet"},
         "resources": [{"format": "CSV", "url": "https://open.barnet.gov.uk/download/rates.csv"}]},
        {"id": "d3", "title": "NNDR list", "organization": {"title": "Leeds City Council"},
         "resources": [{"format": "CSV", "url": "https://files.leeds.test/nndr.csv"}]}]}}
    fetched, lines = [], []

    def handler(req):
        fetched.append(str(req.url))
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        if "package_search" in req.url.path:
            return httpx.Response(200, json=datasets)
        if req.url.path == "/rates.csv":
            return httpx.Response(200, text=rates_csv(title_row=False))
        return httpx.Response(404)
    R.probe(out=lines.append, fetcher=_fetcher(tmp_path, handler), db=ctx.db, files=4, councils={})
    text = "\n".join(lines)
    assert "OUR AREA | Business rates - company accounts | London Borough of Hounslow | licence Open Government" in text
    assert "London Borough of Barnet | licence ? | modified  | data.gov.uk | Barnet: NEVER" in text
    assert "1 business-rates datasets of councils outside our area not shown" in text
    assert "FILE London Borough of Hounslow" in text and "e.g. Oak Lettings Ltd" in text
    assert not [u for u in fetched if "barnet" in u or "leeds" in u]       # never / outside our area: not read


def test_probe_is_allowlisted_read_only():
    core = _core()
    assert core.parse_request("leadbot finder.rates --probe\nleadbot finder.rates --probe --files 8 --part 2\n"
                              "leadbot finder.rates --probe --council waltham_forest --files 2\n")
    for bad in ("leadbot finder.rates --apply", "leadbot finder.rates --probe --part 4",
                "leadbot finder.rates --probe --council https://x.com", "leadbot finder.rates --probe --files 50"):
        with pytest.raises(core.RequestRejected):
            core.parse_request(bad + "\n")


# ---------------------------------------------------------------- live 16 Dec (diag b4-rates-p1) lessons
def test_download_links_without_a_file_ending_portal_pages_and_old_excel(tmp_path):
    """Brent links its quarterly reports as /media/<n>/download ('... (XLSX)'); Hounslow's catalogue 'CSV' is a
    data-portal page whose download link is on it; Chelmsford's files are old .xls."""
    calls, lines = [], []
    page = """<html><body><main><h1>Business rates freedom of information requests</h1>
      <p>We will publish this information on a quarterly basis.</p>
      <a href="/media/16999/download">Empty properties report (XLSX)</a>
      <a href="/media/17000/download">All accounts report (XLSX, 1MB)</a>
      <a href="/files/old.xls">Credits (XLS)</a></main></body></html>"""
    portal = """<html><head><title>Business rates</title></head><body>
      <a href="https://data.alpha.gov.uk/files/rates-q3.csv">Download CSV</a></body></html>"""

    def handler(req):
        calls.append(str(req.url))
        p = req.url.path
        if p == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nSitemap: https://www.alpha.gov.uk/sitemap.xml\n")
        if p == "/sitemap.xml":
            return httpx.Response(200, text="<urlset><url><loc>https://www.alpha.gov.uk/business-rates/"
                                            "business-rates-freedom-of-information-requests</loc></url></urlset>")
        if p.endswith("freedom-of-information-requests"):
            return httpx.Response(200, html=page)
        if p == "/media/17000/download":
            return httpx.Response(200, html=portal)
        if p == "/files/rates-q3.csv":
            return httpx.Response(200, text=rates_csv())
        if p == "/media/16999/download":
            return httpx.Response(200, content=b"\xd0\xcf\x11\xe0old excel")
        return httpx.Response(404)
    R.probe(out=lines.append, fetcher=_fetcher(tmp_path, handler), db=None, files=4,
            councils={"Alpha": "www.alpha.gov.uk"})
    text = "\n".join(lines)
    assert "files linked 3" in text
    assert calls.index("https://www.alpha.gov.uk/media/17000/download") < \
        calls.index("https://www.alpha.gov.uk/media/16999/download")        # all accounts before empties
    assert "a web page, not the file" in text and "e.g. Oak Lettings Ltd" in text   # followed the portal's link
    assert "old Excel .xls (not readable here" in text


def test_an_unrecognised_header_is_shown_only_when_it_cannot_be_data():
    assert R.header_like(["Prop Ref", "Liable Name", "Rated Address", "RV"]) == ["Prop Ref", "Liable Name",
                                                                               "Rated Address", "RV"]
    assert R.header_like(["Oak Lettings Ltd", "1 Road", "E17 4AA"]) is None
    assert R.header_like(["Jane Doe", "12000"]) is None                       # a digit: could be data
    assert R.file_kind(b"PK\x03\x04") == "xlsx" and R.file_kind(b"<!DOCTYPE html><html>") == "html"
    assert R.file_kind(b"Ratepayer,Postcode\n") == "csv"


def test_council_download_pages_and_utf16_csv(tmp_path):
    """Havering / Harrow (Jadu CMS) link /downloads/download/<n> pages and /downloads/file/<n> files with no ending;
    Islington's quarterly CSVs showed no recognisable column (a UTF-16 'Unicode text' CSV is read as UTF-8 now)."""
    calls, lines = [], []
    sitemap = ("<urlset><url><loc>https://www.alpha.gov.uk/downloads/download/794/business-rates-liability-data"
               "</loc></url></urlset>")
    dl_page = """<html><body><h1>Business rates liability data</h1><p>Updated every six months.</p>
      <a href="/downloads/file/4520/alpha-business-rates-liability-data">Alpha business rates liability data</a>
      </body></html>"""

    def handler(req):
        calls.append(req.url.path)
        p = req.url.path
        if p == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nSitemap: https://www.alpha.gov.uk/sitemap.xml\n")
        if p == "/sitemap.xml":
            return httpx.Response(200, text=sitemap)
        if p.startswith("/downloads/download/794"):
            return httpx.Response(200, html=dl_page)
        if p.startswith("/downloads/file/4520"):
            return httpx.Response(200, content=rates_csv().encode("utf-16"))
        return httpx.Response(404)
    R.probe(out=lines.append, fetcher=_fetcher(tmp_path, handler), db=None, files=4,
            councils={"Alpha": "www.alpha.gov.uk"})
    text = "\n".join(lines)
    assert "/downloads/file/4520/alpha-business-rates-liability-data" in calls
    assert "columns (6): Property Reference | Ratepayer Name" in text and "e.g. Oak Lettings Ltd" in text


def test_looser_name_rules_are_measured_with_samples_before_anything_changes(tmp_path):
    """Lead 16 Dec (task 3): 'X Property Ltd' and 'X Properties' + management words - measured on a council's file
    (counts + sample company names), never investment / holding / development vehicles or other trades."""
    for name, kind in (("Smith Property Ltd", "property"), ("City Property Co Ltd", "property"),
                       ("Sterling Property Consultants Limited", "property_agency"),
                       ("Property Link (E17) Ltd", "property_agency"), ("Grove Road Property Limited", None),
                       ("Aramech Property Sourcing Ltd", None), ("DTS Property Facilities Limited", None),
                       ("Acme Properties Management Ltd", "properties_mgmt"), ("Acme Properties Ltd", None),
                       ("Oak Property Investments Ltd", None), ("ABC Property Holdings Ltd", None),
                       ("Elm Property Developments Ltd", None), ("No 1 Property Ltd", None),
                       ("Smith Property Management Ltd", None)):          # the last one passes the strict rule
        assert R.loose_kind(name) == kind, name
    assert not R.is_property({"name": "Smith Property Ltd"})
    assert R.is_property({"name": "Smith Property Ltd"}, ("property",))
    assert R.is_property({"name": "Property HQ Limited"}, ("property",))            # 'property' includes agencies
    assert R.is_property({"name": "Property HQ Limited"}, ("property_agency",))
    assert not R.is_property({"name": "Smith Property Ltd"}, ("property_agency",))
    buf = rates_csv().replace("Pizza Express (Restaurants) Ltd", "Smith Property Ltd").replace(
        "Fixit Repairs & Maintenance Ltd", "Acme Properties Management Ltd")
    calls, lines = [], []

    def handler(req):
        calls.append(req.url.path)
        p = req.url.path
        if p == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nSitemap: https://www.alpha.gov.uk/sitemap.xml\n")
        if p == "/sitemap.xml":
            return httpx.Response(200, text="<urlset><url><loc>https://www.alpha.gov.uk/council/foi/business-rates-"
                                            "data</loc></url></urlset>")
        if p.endswith("business-rates-data"):
            return httpx.Response(200, html='<a href="/media/1/business-rates-accounts.csv">All accounts (CSV)</a>')
        if p.endswith(".csv"):
            return httpx.Response(200, text=buf)
        return httpx.Response(404)
    R.probe(out=lines.append, fetcher=_fetcher(tmp_path, handler), db=None, files=2,
            councils={"Alpha": "www.alpha.gov.uk"}, names=True)
    text = "\n".join(lines)
    assert "NAME RULES (in our area): now 2" in text
    assert "+ property: 1 more" in text and "            Smith Property Ltd" in text
    assert "+ properties_mgmt: 1 more" in text and "Acme Properties Management Ltd" in text
    assert _core().parse_request("leadbot finder.rates --probe --council waltham_forest --files 1 --names\n")


def test_newest_list_first_and_abbreviated_columns():
    """Live b4-r6-c / -d: Islington's 2022 'business rates list' was read before its June 2026 file; Hounslow's
    quarterly CSV names its columns prop_addr1 / prop_pcode (rated in our area read as 0)."""
    links = [("https://x.gov.uk/~/media/20212022/20220303businessrateslistjanuary2022.csv",
              "Business rates list January 2022 (csv)"),
             ("https://x.gov.uk/~/media/20262027/business-rates/business-rates-june-2026.csv",
              "Business rates June 2026 (csv, 2 MB)"),
             ("https://x.gov.uk/2026-06/new-accounts-q1.xlsx", "Download the report of new accounts: Quarter 1"),
             ("https://x.gov.uk/2026-06/all-accounts-q1.xlsx", "Download the report of all accounts: Quarter 1")]
    order = [u.rsplit("/", 1)[1] for u, _ in R.order_files(links)]
    assert order[0] == "all-accounts-q1.xlsx" and order[-1] == "20220303businessrateslistjanuary2022.csv"
    assert R.pick_file(links) == links[3][0]
    assert R.recency("https://blob/NNDRQuarterly%20report%20%40%2030.09.2024.csv", "") == (2024, 9)
    cols = R.rate_columns(["voa ref no.", "ratepayer ", "prop_addr1 ", "prop_addr2", "prop_pcode", "liable_from"])
    assert cols == {"ratepayer": 1, "postcode": 4, "address": [2, 3]}
    rows = [["voa ref no.", "ratepayer", "prop_addr1", "prop_pcode"], ["1", "Oak Lettings Ltd", "1 Road", "TW3 1AA"]]
    comps, st = R.ratepayers_in(rows)
    assert st["in_area"] == 1 and comps[0]["postcodes"] == ["TW3 1AA"]
    html = """<a href="/business/business-rates/foi-reports">Business rates FOI reports (quarterly data)</a>
      <a href="/council-tax">Council tax</a><a href="https://elsewhere.org/data-report">Data report</a>"""
    assert R.hint_links(html, "https://www.brent.gov.uk/business/business-rates/foi") == [
        ("https://www.brent.gov.uk/business/business-rates/foi-reports", "Business rates FOI reports (quarterly data)")]
