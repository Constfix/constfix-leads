"""B4 16 Dec (lead; research R3 round 6): the business-rates lists R3 cleared under the Open Government Licence v3.0 -
Brent, Sutton, Hounslow - are listed in limits finder.rates.files, so the source produces. Only those councils are
ever fetched (any other council listed is ignored), only company rows are kept (never a row naming a person, even when
the council left one in), and each firm carries the OGL attribution line naming the council wherever its source is
recorded or shown. Offline (httpx MockTransport)."""
import csv
import importlib.util
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from leadbot.finder import guess, rates as R
from leadbot.finder.guess import Guess
from leadbot.finder.store import Store
from leadbot.http import PoliteFetcher
from leadbot.limits import Limits

ROOT = Path(__file__).resolve().parents[1]
LIVE = Limits(ROOT / "config" / "limits.yaml")
SUTTON_PAGE = ("https://www.sutton.gov.uk/businesses-and-licensing/business-rates/"
               "additional-foi-information-business-rates-nndr")
SUTTON_FILE = ("https://www.sutton.gov.uk/sites/default/files/2026-06/Full%20list%20of%20business%20rates%20accounts"
               "%20as%20at%20310526.csv")
BRENT_PAGE = "https://data.brent.gov.uk/dataset/national-non-domestic-rates-nndr-e59zx"


class _Lim:
    def __init__(self, base, files):
        self.base, self.files = base, files

    def get(self, *keys, default=None):
        if keys[:3] == ("finder", "rates", "files"):
            return self.files
        return self.base.get(*keys, default=default)

    def __getattr__(self, name):
        return getattr(self.base, name)


def sheet(rows):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Account Name", "Account Start Date", "Description", "Property Address"])
    for r in rows:
        w.writerow(r)
    return buf.getvalue()


COMPANY_ROWS = [["Oak Lettings Ltd", "2020-01-01", "Offices", "1 High St, Sutton SM1 1AA"]]
PERSON_ROWS = [
    ["Mr Xavier Quillfeather", "2020-01-01", "Offices", "2 High St, Sutton SM1 1AB"],
    ["Acme Lettings Ltd (Mrs Jane Zoltowska)", "2020-01-01", "Offices", "3 High St, Sutton SM1 1AC"],
    ["Peregrine Brackwater & Elm Estates Ltd", "2020-01-01", "Offices", "4 High St, Sutton SM1 1AD"],
    ["Grimsdyke, Mavis and Ash Lettings Ltd", "2020-01-01", "Offices", "5 High St, Sutton SM1 1AE"],
    ["Birch Lettings Ltd t/a Rufus Blackthorne", "2020-01-01", "Offices", "6 High St, Sutton SM1 1AF"],
    ["Alaric Whitlow t/a Whitlow Lettings", "2020-01-01", "Offices", "7 High St, Sutton SM1 1AG"],
    ["Sole Trader Lettings Ltd", "2020-01-01", "Offices", "8 High St, Sutton SM1 1AH"],
    ["Dr K Pemberton Estates Ltd", "2020-01-01", "Offices", "9 High St, Sutton SM1 1AJ"],
]
PEOPLE = ("Quillfeather", "Zoltowska", "Brackwater", "Grimsdyke", "Mavis", "Blackthorne", "Whitlow", "Sole Trader",
          "Pemberton")


@pytest.fixture
def web(ctx, tmp_path):
    st = {"calls": [], "files": {}, "pages": {}, "ch": {}}

    def handler(req):
        u = str(req.url)
        st["calls"].append(u)
        if req.url.host == "api.company-information.service.gov.uk":
            return httpx.Response(200, json={"items": st["ch"].get(req.url.params.get("q"), [])})
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        if u in st["pages"]:
            return httpx.Response(200, html=st["pages"][u])
        if u in st["files"]:
            return httpx.Response(200, text=st["files"][u])
        return httpx.Response(404)
    ctx.fetcher = PoliteFetcher(tmp_path / "cache", per_host_delay=0,
                                client=httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True))
    ctx.settings.companies_house_key = "chkey"
    return st


def listed(ctx, files):
    ctx.limits = _Lim(ctx.limits.base if isinstance(ctx.limits, _Lim) else ctx.limits, files)


def hosts(calls):
    return {httpx.URL(c).host for c in calls}


# ---------------------------------------------------------------- what is listed, what is ever fetched
def test_the_live_limits_list_the_three_ogl_councils_only():
    got = R.files(SimpleNamespace(limits=LIVE))
    assert [f["council"] for f in got] == ["Brent", "Sutton", "Hounslow"]
    brent, sutton, hounslow = got
    assert brent["page"] == BRENT_PAGE and brent["url"] == ""
    assert sutton["page"] == SUTTON_PAGE and sutton["match"] == "full list of business rates accounts"
    assert hounslow["url"].startswith("https://blob.datopian.com/resources/") and hounslow["url"].endswith(".csv")
    assert hounslow["page"] == ""                                # the CSV download itself, not a portal page
    for f in got:
        assert f["attribution"].startswith("Contains public sector information licensed under the Open Government "
                                           "Licence v3.0") and f"London Borough of {f['council']}" in f["attribution"]
    assert R.loose_names(SimpleNamespace(limits=LIVE)) == ("property_agency",)       # the narrow name rule only


def test_unlisted_and_uncleared_councils_are_never_fetched(ctx, web):
    others = ({"council": "Waltham Forest", "url": "https://www.walthamforest.gov.uk/rates.csv"},
              {"council": "Croydon", "page": "https://www.croydon.gov.uk/business-rates-foi", "match": "all"},
              {"council": "Lewisham", "url": "https://lewisham.gov.uk/all-properties.csv"},
              {"council": "Merton", "url": "https://www.merton.gov.uk/ratepayers.xlsx"},
              {"council": "Islington", "url": "https://www.islington.gov.uk/business-rates.csv"},
              {"council": "Barnet", "url": "https://open.barnet.gov.uk/rates.csv"},
              {"council": "Camden", "url": "https://opendata.camden.gov.uk/rates.csv"},
              {"council": "Sutton", "url": "https://www.walthamforest.gov.uk/rates.csv"},   # not Sutton's own host
              {"council": "Brent", "url": "https://open.barnet.gov.uk/rates.csv"})
    listed(ctx, others)
    assert R.files(ctx) == [] and R.enabled(ctx) is False
    assert R.run(ctx) == {"enabled": False} and web["calls"] == []
    # beside a cleared council: only Sutton's own file is read
    web["files"][SUTTON_FILE] = sheet(COMPANY_ROWS)
    listed(ctx, others + ({"council": "London Borough of Sutton", "url": SUTTON_FILE},))
    assert [f["council"] for f in R.files(ctx)] == ["Sutton"]
    out = R.refresh(ctx)
    assert [o["council"] for o in out] == ["Sutton"] and out[0]["kept"] == 1
    assert hosts(web["calls"]) == {"www.sutton.gov.uk"}
    assert {r["council"] for r in ctx.db.all("SELECT council FROM rates_companies")} == {"Sutton"}


def test_rows_of_a_council_no_longer_cleared_are_never_looked_up(ctx, web, monkeypatch):
    R.ensure_table(ctx)
    ctx.db.execute("INSERT INTO rates_companies(council, name_key, name, postcodes, first_seen, last_seen) "
                   "VALUES ('Croydon', 'oak lettings', 'Oak Lettings Ltd', '[\"CR0 1AA\"]', '2026-12-01', '2026-12-01')")
    monkeypatch.setattr(guess, "guess_many", lambda *a, **k: pytest.fail("never looked up"))
    ids, stats = R.discover(ctx, Store(ctx), 10)
    assert ids == [] and not [c for c in web["calls"] if "company-information" in c]
    assert ctx.db.one("SELECT state, result FROM rates_companies")["state"] == "out"


def test_cleared_names():
    for n in ("Brent", "London Borough of Brent", "Brent Council", "BRENT", "the London Borough of Sutton"):
        assert R.cleared(n), n
    for n in ("Waltham Forest", "Croydon", "Barnet", "Camden", "Brentwood", "Sutton Coldfield", "", None):
        assert R.cleared(n) is None, n


# ---------------------------------------------------------------- never a person's row
def test_a_row_naming_a_person_is_never_kept(ctx, web):
    web["files"][SUTTON_FILE] = sheet(COMPANY_ROWS + PERSON_ROWS)
    listed(ctx, ({"council": "Sutton", "url": SUTTON_FILE},))
    out = R.refresh(ctx)
    assert out[0]["rows"] == 9
    kept = {r["name"]: r for r in ctx.db.all("SELECT * FROM rates_companies")}
    assert set(kept) == {"Oak Lettings Ltd", "Birch Lettings Ltd"}     # the company stays, its person t/a name never
    assert kept["Birch Lettings Ltd"]["trading"] is None
    dump = "\n".join(ctx.db.conn.iterdump())
    for who in PEOPLE:
        assert who not in dump, who


@pytest.mark.parametrize("name", [r[0] for r in PERSON_ROWS if "t/a Rufus" not in r[0]])
def test_individuals_are_not_companies(name):
    assert R.legal_name(name) is None


@pytest.mark.parametrize("name", ["Oak Lettings Ltd", "John Smith Ltd", "J Smith & Sons Ltd", "Smith & Jones Ltd",
                                  "A & B Estates Ltd", "Savills (UK) Ltd", "Smith, Jones & Partners Ltd"])
def test_companies_named_after_people_stay_companies(name):
    assert R.legal_name(name) == name


# ---------------------------------------------------------------- the files themselves
def test_brent_newest_quarter_is_read_from_the_dataset_page(ctx, web):
    d = "https://data.brent.gov.uk/download/e59zx/"
    web["pages"][BRENT_PAGE] = f"""<html><body>
      <a href="{d}a1/NNDR_Brent_31_07_2026.xlsx">NNDR_Brent_31_07_2026.xlsx</a>
      <a href="{d}a2/NNDR_Brent_31_10_2026.xlsx">NNDR_Brent_31_10_2026.xlsx</a>
      <a href="{d}a0/NNDR_Brent_30_04_2026.xlsx">NNDR_Brent_30_04_2026.xlsx</a>
      <a href="{d}a3/Brent_reliefs_2027.xlsx">Reliefs</a></body></html>"""
    web["files"][f"{d}a2/NNDR_Brent_31_10_2026.xlsx"] = sheet(COMPANY_ROWS)
    web["files"][f"{d}a1/NNDR_Brent_31_07_2026.xlsx"] = sheet([["Old Lettings Ltd", "", "", "1 Road NW10 1AA"]])
    listed(ctx, [f for f in LIVE.get("finder", "rates", "files") if f["council"] == "Brent"])
    assert R.recency(f"{d}a2/NNDR_Brent_31_10_2026.xlsx", "") == (2026, 10)
    out = R.refresh(ctx)
    assert out and out[0]["council"] == "Brent" and out[0]["kept"] == 1
    assert f"{d}a2/NNDR_Brent_31_10_2026.xlsx" in web["calls"]
    assert not [c for c in web["calls"] if "31_07" in c or "30_04" in c or "reliefs" in c]
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='rates_load'"))
    assert ev["file"].endswith("NNDR_Brent_31_10_2026.xlsx") and "London Borough of Brent" in ev["attribution"]


def test_sutton_full_list_is_found_on_its_page_by_its_file_name(ctx, web):
    web["pages"][SUTTON_PAGE] = (
        '<html><body><a href="/sites/default/files/2026-06/Full%20list%20of%20business%20rates%20accounts%20as%20at'
        '%20310526.csv">View a snapshot of all business properties as of 31 May 2026</a>'
        '<a href="/sites/default/files/2026-06/Empty%20properties.csv">Empty properties (CSV)</a></body></html>')
    web["files"][SUTTON_FILE] = sheet(COMPANY_ROWS)
    listed(ctx, [f for f in LIVE.get("finder", "rates", "files") if f["council"] == "Sutton"])
    out = R.refresh(ctx)
    assert out and out[0]["kept"] == 1 and SUTTON_FILE in web["calls"]
    assert not [c for c in web["calls"] if "Empty" in c]


def test_a_portal_page_is_followed_once_to_its_csv(ctx, web):
    page = "https://data.hounslow.gov.uk/@london-borough-of-hounslow/business-rates/r/b0595f75"
    blob = "https://blob.datopian.com/resources/3a38/NNDR%20QUARTERLY%20REPORT%20%40JAN%2026-iwF3JX.csv"
    web["pages"][page] = f'<html><body><a href="{blob}">Download</a></body></html>'
    web["files"][blob] = sheet([["Oak Lettings Ltd", "", "Offices", "1 High St, Hounslow TW3 1AA"]])
    listed(ctx, ({"council": "Hounslow", "url": page},))
    out = R.refresh(ctx)
    assert out and out[0]["council"] == "Hounslow" and out[0]["kept"] == 1
    assert web["calls"].index(page) < web["calls"].index(blob)
    assert ctx.db.kv_get(f"rates_file:{R._key(page)}") == blob
    # a portal page linking another portal page: one level only, an error - not data
    web["pages"][blob] = '<html><body><a href="https://blob.datopian.com/x/next.csv">next</a></body></html>'
    del web["files"][blob]
    assert R.refresh(ctx, force=True) == []
    assert not [c for c in web["calls"] if c.endswith("/x/next.csv")]


# ---------------------------------------------------------------- the attribution goes with each firm
def test_each_firm_carries_the_ogl_attribution_where_its_source_is_shown(ctx, web, monkeypatch):
    web["files"][SUTTON_FILE] = sheet(COMPANY_ROWS)
    listed(ctx, ({"council": "Sutton", "url": SUTTON_FILE},))
    R.refresh(ctx)
    web["ch"] = {"Oak Lettings Ltd": [{"title": "OAK LETTINGS LTD", "company_number": "11111111",
                                       "company_status": "active", "company_type": "ltd",
                                       "address": {"postal_code": "SM1 1AA"}}]}
    monkeypatch.setattr(guess, "guess_many", lambda c, items, workers=8, **kw: [
        Guess("https://oaklettings.co.uk/", 1, 0.1, "names the firm", {}, "postcode") for _ in items])
    ids, stats = R.discover(ctx, Store(ctx), 10)
    assert stats["added"] == 1
    f = ctx.db.one("SELECT * FROM firms WHERE source='rates'")
    lic = json.loads(f["corporate_evidence"])["licence"]
    assert lic == ("Contains public sector information licensed under the Open Government Licence v3.0. Source: "
                   "London Borough of Sutton (business-rates list).")
    assert lic in R.report(ctx.db)
    from leadbot.report import firm_text
    assert lic in firm_text(ctx, "oaklettings.co.uk")
    from leadbot.webapp import data
    got = data.find_firms(ctx.db.conn, ctx.limits, ctx.now(), True, "oak lettings")
    assert got and got[0]["licence"] == lic and got[0]["source"] == "rates"
    page = (ROOT / "leadbot" / "webapp" / "page.py").read_text()
    assert "f.licence" in page and "source_notes" in page
    assert "Open Government Licence v3.0" in data.SOURCE_NOTES["rates"]


# ---------------------------------------------------------------- read-only check of the listed files
def test_check_reads_the_listed_files_and_stores_nothing(ctx, web):
    web["files"][SUTTON_FILE] = sheet(COMPANY_ROWS + PERSON_ROWS)
    web["pages"][SUTTON_PAGE] = f'<html><body><a href="{SUTTON_FILE}">Full list (CSV)</a></body></html>'
    lines = []
    lim = _Lim(LIVE, [f for f in LIVE.get("finder", "rates", "files") if f["council"] == "Sutton"]
               + [{"council": "Croydon", "url": "https://www.croydon.gov.uk/x.csv"}])
    before = ctx.db.scalar("SELECT COUNT(*) FROM events")
    assert R.check(out=lines.append, limits=lim, fetcher=ctx.fetcher, db=None) == 0
    text = "\n".join(lines)
    assert "Sutton:" in text and "London Borough of Sutton" in text and SUTTON_FILE in text
    assert "2026-06" in text and "the source would keep 2 company names" in text
    assert "Croydon:" not in text
    assert not [c for c in web["calls"] if "croydon" in c]
    for who in PEOPLE:
        assert who not in text, who
    assert ctx.db.scalar("SELECT COUNT(*) FROM events") == before
    assert not ctx.db.one("SELECT name FROM sqlite_master WHERE name='rates_companies'")


def test_check_is_allowlisted():
    spec = importlib.util.spec_from_file_location("upd_core_b4files", ROOT / "deploy/updater/core.py")
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core_b4files"] = core
    spec.loader.exec_module(core)
    assert core.parse_request("leadbot finder.rates --check\n")
    for bad in ("leadbot finder.rates --check --apply", "leadbot finder.rates --check https://x.test/a.csv"):
        with pytest.raises(core.RequestRejected):
            core.parse_request(bad + "\n")
