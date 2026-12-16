"""B4 16 Dec (research R1 round 9 card 2): council business-rates lists as a source - OFF until a person lists a
council's file in limits finder.rates.files after reading its terms (Barnet / Camden never). Company ratepayers with
property names only (never a person / sole trader); Companies House must show an ACTIVE corporate body; the RATED
office postcode is the website finder's postcode proof; then the normal checker. Offline (httpx MockTransport)."""
import csv
import importlib.util
import io
import json
import sys
from pathlib import Path

import httpx
import pytest

from leadbot.finder import guess, rates as R
from leadbot.finder.guess import Guess
from leadbot.finder.store import Store
from leadbot.http import PoliteFetcher

ROOT = Path(__file__).resolve().parents[1]
URL = "https://www.sutton.gov.uk/business-rates.csv"


class _Lim:
    """The live limits with finder.rates.files set (Limits is read-only)."""

    def __init__(self, base, files):
        self.base, self.files = base, files

    def get(self, *keys, default=None):
        if keys[:3] == ("finder", "rates", "files"):
            return self.files
        return self.base.get(*keys, default=default)

    def __getattr__(self, name):
        return getattr(self.base, name)


def rates_csv():
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Property Reference", "Ratepayer Name", "Property Address", "Postcode", "Description"])
    w.writerow(["1", "Oak Lettings Ltd", "1 High St, London", "E17 4AA", "Offices and premises"])
    w.writerow(["2", "Mr John Smith", "2 Road, London", "E17 5BB", "Offices"])
    w.writerow(["3", "Jane Doe t/a Doe Lettings", "3 Road, London", "E17 6CC", "Offices"])
    w.writerow(["4", "BIRCH HOLDINGS LIMITED T/A Birch Block Management", "4 Road, London", "E10 7DD", "Offices"])
    w.writerow(["5", "Pizza Express (Restaurants) Ltd", "5 Road, London", "E17 7EE", "Restaurant"])
    w.writerow(["6", "Far Away Estates Ltd", "7 Road, Leeds", "LS1 1AA", "Offices"])
    w.writerow(["7", "Rowan Estates Ltd", "8 Road, London", "E4 9GG", "Offices"])
    return buf.getvalue()


@pytest.fixture
def web(ctx, tmp_path):
    state = {"calls": [], "robots": "User-agent: *\nDisallow: /private/\n", "body": rates_csv(), "ch": {}}

    def handler(req):
        state["calls"].append(str(req.url))
        if req.url.host == "api.company-information.service.gov.uk":
            return httpx.Response(200, json={"items": state["ch"].get(req.url.params.get("q"), [])})
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text=state["robots"])
        if req.url.path == "/business-rates.csv":
            return httpx.Response(200, text=state["body"], headers={"etag": '"v1"'})
        return httpx.Response(404)
    ctx.fetcher = PoliteFetcher(tmp_path / "cache", per_host_delay=0,
                                client=httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True))
    ctx.settings.companies_house_key = "chkey"
    return state


def switch_on(ctx, files=None):
    ctx.limits = _Lim(ctx.limits.base if isinstance(ctx.limits, _Lim) else ctx.limits,
                      files if files is not None else ({"council": "Sutton", "url": URL},))


def test_off_when_nothing_listed_and_never_fetches(ctx, web):
    switch_on(ctx, ())
    assert R.files(ctx) == [] and R.enabled(ctx) is False
    assert R.run(ctx) == {"enabled": False} and R.pending(ctx) is False and web["calls"] == []
    switch_on(ctx, ({"council": "Barnet", "url": "https://open.barnet.gov.uk/rates.csv"},
                    {"council": "London Borough of Camden", "url": "https://x.test/camden.csv"},
                    {"council": "Sutton", "url": "https://open.barnet.gov.uk/download/rates.csv"},
                    {"council": "Sutton", "url": "http://www.sutton.gov.uk/rates.csv"}, {"url": URL}, "junk"))
    assert R.files(ctx) == [] and R.enabled(ctx) is False                   # never Barnet / Camden / plain http
    assert R.run(ctx) == {"enabled": False} and web["calls"] == []


def test_refresh_keeps_property_company_ratepayers_in_our_area_only(ctx, web):
    switch_on(ctx)
    assert R.enabled(ctx) is True
    out = R.refresh(ctx)
    assert out == [{"council": "Sutton", "rows": 7, "companies": 5, "kept": 3, "new": 3}]
    rows = {r["name"]: r for r in ctx.db.all("SELECT * FROM rates_companies")}
    assert set(rows) == {"Oak Lettings Ltd", "BIRCH HOLDINGS LIMITED", "Rowan Estates Ltd"}
    assert rows["BIRCH HOLDINGS LIMITED"]["trading"] == "Birch Block Management"
    assert json.loads(rows["Oak Lettings Ltd"]["postcodes"]) == ["E17 4AA"]
    dump = "\n".join(ctx.db.conn.iterdump())
    for never_kept in ("John Smith", "Jane Doe", "Doe Lettings", "Pizza", "Far Away", "1 High St", "Offices"):
        assert never_kept not in dump, never_kept               # people, other trades, outside area, addresses
    assert R.refresh(ctx) == []                                 # fetched at most every 28 days
    assert R.pending(ctx) is True


def test_robots_refusal_means_no_download(ctx, web):
    switch_on(ctx)
    web["robots"] = "User-agent: *\nDisallow: /business-rates.csv\n"
    assert R.refresh(ctx) == []
    assert not [c for c in web["calls"] if c.endswith(".csv")]
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='source_error' AND source='rates'"))
    assert ev["error"] == "robots.txt disallows"


def test_discover_companies_house_then_finder_with_the_rated_postcode(ctx, web, monkeypatch):
    switch_on(ctx)
    R.refresh(ctx)
    web["ch"] = {
        "Oak Lettings Ltd": [{"title": "OAK LETTINGS LTD", "company_number": "11111111", "company_status": "active",
                              "company_type": "ltd", "address": {"postal_code": "EC1V 2NX"}}],
        "BIRCH HOLDINGS LIMITED": [{"title": "BIRCH HOLDINGS LIMITED", "company_number": "22222222",
                                    "company_status": "active", "company_type": "ltd",
                                    "address": {"postal_code": "LS2 2AA"}}],
        "Rowan Estates Ltd": [{"title": "ROWAN ESTATES LTD", "company_number": "33333333",
                               "company_status": "dissolved", "company_type": "ltd",
                               "address": {"postal_code": "E4 9GG"}}]}
    seen = {}

    def fake_many(c, items, workers=8, **kw):
        seen["items"] = items
        return [Guess("https://oaklettings.co.uk/", 1, 0.1, "names the firm", {}, "postcode") if it[0].startswith("OAK")
                else Guess(None, 3, 0.2, "no site names the firm") for it in items]
    monkeypatch.setattr(guess, "guess_many", fake_many)
    ids, stats = R.discover(ctx, Store(ctx), 10)
    assert stats["added"] == 1 and len(ids) == 1 and stats["outside_area"] == 0
    # the rated office postcode is the proof (not the registered office), the t/a name is tried too
    assert sorted(seen["items"]) == [("BIRCH HOLDINGS LIMITED", "22222222", "E10 7DD", ["Birch Block Management"]),
                                     ("OAK LETTINGS LTD", "11111111", "E17 4AA", [])]
    f = ctx.db.one("SELECT * FROM firms WHERE source='rates'")
    assert f["company_no"] == "11111111" and f["keyword"] == "rates:Sutton" and f["status"] == "found"
    assert f["segment"] == "core" and f["firm_type"] == R.FIRM_TYPE and f["postcode"] == "EC1V 2NX"
    ev = json.loads(f["corporate_evidence"])
    assert ev["rated_postcode"] == "E17 4AA" and ev["proof"] == "postcode" and "business-rates list" in ev["register"]
    res = {r["name"]: (r["state"], r["result"]) for r in ctx.db.all("SELECT * FROM rates_companies")}
    assert res["Rowan Estates Ltd"] == ("done", "Companies House: dissolved")
    assert res["BIRCH HOLDINGS LIMITED"][1].startswith("no website found")
    assert R.pending(ctx) is False
    assert "firms added: found 1" in R.report(ctx.db)


def test_without_companies_house_rows_wait(ctx, web, monkeypatch):
    switch_on(ctx)
    R.refresh(ctx)
    ctx.settings.companies_house_key = None
    monkeypatch.setattr(guess, "guess_many", lambda *a, **k: pytest.fail("no lookup without Companies House"))
    ids, stats = R.discover(ctx, Store(ctx), 10)
    assert ids == [] and stats["left"] == 3


def test_rated_postcode_rules():
    assert R.proof_postcode(["LS1 1AA", "E17 4AA"], "EC1V 2NX") == "E17 4AA"
    assert R.proof_postcode([], "EC1V 2NX") == "EC1V 2NX"
    assert R.proof_postcode(["LS1 1AA"], None) is None


def test_job_wired_and_report_allowlisted(ctx):
    import leadbot.main as m
    j = next(j for j in m.jobs() if j.name == "rates")
    assert j.lane == "find" and m._rates_urgent(ctx) is True       # listed (16 Dec): the first load is due
    switch_on(ctx, ())
    assert m._rates_urgent(ctx) is False
    spec = importlib.util.spec_from_file_location("upd_core_b4src", ROOT / "deploy/updater/core.py")
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core_b4src"] = core
    spec.loader.exec_module(core)
    assert core.parse_request("leadbot finder.rates --report\n")
    assert "nothing yet" in R.report(ctx.db)


def test_a_council_listed_by_its_page_reads_the_current_quarter_file(ctx, tmp_path):
    """A council with a new file each quarter (Croydon's pattern; listed here as a cleared council) (.../2026-06/all-accounts-...-q1.xlsx): listed by its page + a
    pattern, each refresh takes the page's current file; a web page instead of a file is an error, not data."""
    state = {"calls": [], "file": "/2026-06/all-accounts-q1.csv"}
    page = """<html><body><a href="/2026-06/empty-properties-q1.csv">Empty (CSV)</a>
      <a href="{f}">Download the report of all accounts (CSV)</a></body></html>"""

    def handler(req):
        state["calls"].append(req.url.path)
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        if req.url.path == "/business-rates-foi":
            return httpx.Response(200, html=page.replace("{f}", state["file"]))
        if req.url.path.endswith("all-accounts-q1.csv"):
            return httpx.Response(200, text=rates_csv())
        if req.url.path.endswith("all-accounts-q2.csv"):
            return httpx.Response(200, html="<html><body>moved</body></html>")
        return httpx.Response(404)
    ctx.fetcher = PoliteFetcher(tmp_path / "c2", per_host_delay=0,
                                client=httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True))
    switch_on(ctx, ({"council": "Brent", "page": "https://data.brent.gov.uk/business-rates-foi",
                     "match": "all-accounts"},))
    assert R.files(ctx)[0]["page"] and R.refresh(ctx)[0]["kept"] == 3
    assert "/2026-06/all-accounts-q1.csv" in state["calls"] and "/2026-06/empty-properties-q1.csv" not in \
        state["calls"]
    state["file"] = "/2026-09/all-accounts-q2.csv"
    assert R.refresh(ctx, force=True) == []
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='source_error' AND source='rates' "
                                  "ORDER BY id DESC LIMIT 1"))
    assert ev["error"] == "not a CSV / XLSX file (html)"
    switch_on(ctx, ({"council": "Camden", "page": "https://www.camden.gov.uk/rates"},))
    assert R.files(ctx) == []


def test_loose_name_rules_only_when_listed_in_limits(ctx, web):
    web["body"] = rates_csv().replace("Pizza Express (Restaurants) Ltd", "Smith Property Ltd")
    switch_on(ctx)
    assert R.refresh(ctx)
    assert "Smith Property Ltd" not in {r["name"] for r in ctx.db.all("SELECT name FROM rates_companies")}

    class _Loose(_Lim):
        def get(self, *keys, default=None):
            if keys[:3] == ("finder", "rates", "loose_names"):
                return ("property", "nonsense")
            return super().get(*keys, default=default)
    ctx.limits = _Loose(ctx.limits.base, ({"council": "Sutton", "url": URL},))
    assert R.loose_names(ctx) == ("property",)
    R.refresh(ctx, force=True)
    assert "Smith Property Ltd" in {r["name"] for r in ctx.db.all("SELECT name FROM rates_companies")}



def test_the_live_limits_take_only_the_narrow_agency_names():
    from pathlib import Path
    from types import SimpleNamespace

    from leadbot.limits import Limits
    lim = Limits(Path(__file__).resolve().parents[1] / "config" / "limits.yaml")
    assert R.loose_names(SimpleNamespace(limits=lim)) == ("property_agency",)
