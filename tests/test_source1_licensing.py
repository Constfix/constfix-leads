"""SOURCE1 16 Dec: council licence registers as a source - off until a person lists a council's file (after reading
its terms); company holders / managers only (never a person); Companies House must show an ACTIVE corporate body
registered in London + ~1 h; then the free website finder and the normal checker. Offline (httpx MockTransport)."""
import csv
import io
import json

import httpx
import pytest

from leadbot.finder import guess, licensing as L
from leadbot.finder.guess import Guess
from leadbot.finder.store import Store
from leadbot.http import PoliteFetcher

URL = "https://data.council.test/hmo-register.csv"


def register_csv():
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Licence Number", "Property Address", "Postcode", "Licence Holder", "Licence Holder Address",
                "Managing Agent", "Agent Address"])
    w.writerow(["1", "1 Road", "SE5 1AA", "Mrs Anne Person", "8 Lane, London SE5 9ZZ", "Oak Lettings Ltd",
                "2 High St, Croydon CR0 1AA"])
    w.writerow(["2", "2 Road", "SE5 2AA", "Pine Property Limited", "1 Way, Leeds LS1 1AA", "", ""])
    w.writerow(["3", "3 Road", "SE5 3AA", "Rowan Homes Ltd", "", "Oak Lettings Ltd", "2 High St, Croydon CR0 1AA"])
    return buf.getvalue()


@pytest.fixture
def web(ctx, tmp_path):
    state = {"calls": [], "robots": "User-agent: *\nDisallow: /private/\n", "body": register_csv(), "ch": {}}

    def handler(req):
        state["calls"].append(str(req.url))
        if req.url.host == "api.company-information.service.gov.uk":
            q = req.url.params.get("q")
            return httpx.Response(200, json={"items": state["ch"].get(q, [])})
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text=state["robots"])
        if req.url.path == "/hmo-register.csv":
            return httpx.Response(200, text=state["body"], headers={"etag": '"v1"'})
        return httpx.Response(404)
    ctx.fetcher = PoliteFetcher(tmp_path / "cache", per_host_delay=0,
                                client=httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True))
    ctx.settings.companies_house_key = "chkey"
    return state


def switch_on(ctx):
    ctx.tunables.set(["finder", "licensing"], {"enabled": True, "files": [{"council": "Southwark", "url": URL}]},
                     "test")


def test_off_by_default_and_off_without_a_cleared_file(ctx, web):
    assert L.enabled(ctx) is False and L.run(ctx) == {"enabled": False} and web["calls"] == []
    ctx.tunables.set(["finder", "licensing"], {"enabled": True, "files": []}, "test")
    assert L.enabled(ctx) is False                                  # on, but no council's file cleared: off
    ctx.tunables.set(["finder", "licensing"], {"enabled": True, "files": [{"council": "X", "url": "http://x/a.csv"}]},
                     "test")
    assert L.enabled(ctx) is False                                  # plain http is not accepted
    assert L.pending(ctx) is False


def test_refresh_keeps_company_holders_and_managers_only(ctx, web):
    switch_on(ctx)
    out = L.refresh(ctx)
    assert out == [{"council": "Southwark", "rows": 3, "companies": 3, "new": 3}]
    rows = {(r["name"], r["role"]): r for r in ctx.db.all("SELECT * FROM licensing_companies")}
    assert set(rows) == {("Oak Lettings Ltd", "manager"), ("Pine Property Limited", "holder"),
                         ("Rowan Homes Ltd", "holder")}
    assert rows[("Oak Lettings Ltd", "manager")]["postcode"] == "CR0 1AA"
    dump = "\n".join(ctx.db.conn.iterdump())
    assert "Anne Person" not in dump and "8 Lane" not in dump            # no person, no home address kept
    assert L.refresh(ctx) == []                                         # fetched at most every 28 days
    assert L.pending(ctx) is True


def test_robots_refusal_means_no_download(ctx, web):
    switch_on(ctx)
    web["robots"] = "User-agent: *\nDisallow: /hmo-register.csv\n"
    assert L.refresh(ctx) == []
    assert not [c for c in web["calls"] if c.endswith(".csv")]
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='source_error' AND source='licensing'"))
    assert ev["error"] == "robots.txt disallows"


def test_discover_active_corporate_in_area_then_finder(ctx, web, monkeypatch):
    switch_on(ctx)
    L.refresh(ctx)
    web["ch"] = {
        "Oak Lettings Ltd": [{"title": "OAK LETTINGS LTD", "company_number": "11111111", "company_status": "active",
                              "company_type": "ltd", "address": {"postal_code": "CR0 1AA"}}],
        "Pine Property Limited": [{"title": "PINE PROPERTY LIMITED", "company_number": "22222222",
                                   "company_status": "active", "company_type": "ltd",
                                   "address": {"postal_code": "LS1 1AA"}}],
        "Rowan Homes Ltd": [{"title": "ROWAN HOMES LTD", "company_number": "33333333", "company_status": "dissolved",
                           "company_type": "ltd", "address": {"postal_code": "SE5 3AA"}}]}
    seen = {}

    def fake_many(c, items, workers=8, **kw):
        seen["items"] = items
        return [Guess("https://oaklettings.co.uk/", 1, 0.1, "names the firm", {}, "company_no") for _ in items]
    monkeypatch.setattr(guess, "guess_many", fake_many)
    ids, stats = L.discover(ctx, Store(ctx), 10)
    assert stats["added"] == 1 and stats["outside_area"] == 1 and len(ids) == 1
    assert seen["items"] == [("OAK LETTINGS LTD", "11111111", "CR0 1AA")]
    f = ctx.db.one("SELECT * FROM firms WHERE source='licensing'")
    assert f["company_no"] == "11111111" and f["keyword"] == "licensing:Southwark" and f["status"] == "found"
    assert f["firm_type"] == "managing agent (council licence register)" and f["segment"] == "core"
    res = {r["name"]: (r["state"], r["result"]) for r in ctx.db.all("SELECT * FROM licensing_companies")}
    assert res["Pine Property Limited"][0] == "out" and "outside our area" in res["Pine Property Limited"][1]
    assert res["Rowan Homes Ltd"] == ("done", "Companies House: dissolved")
    assert L.pending(ctx) is False
    assert "firms added: found 1" in L.report(ctx.db)


def test_job_wired_and_report_allowlisted(ctx):
    import importlib.util
    import sys
    from pathlib import Path
    import leadbot.main as m
    j = next(j for j in m.jobs() if j.name == "licensing")
    assert j.lane == "find" and m._licensing_urgent(ctx) is False
    spec = importlib.util.spec_from_file_location("upd_core_lic", Path(__file__).parents[1] / "deploy/updater/core.py")
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core_lic"] = core
    spec.loader.exec_module(core)
    assert core.parse_request("leadbot finder.licensing --report\nleadbot finder.member_search --report\n")


def test_a_register_without_a_header_row_is_not_read_with_a_company_as_a_column():
    """B4 16 Dec: live diag lead2-probes-1305 read Barnet's headerless rates list with its first company
    ('All4agents Ltd') as the 'manager' column and counted 606 'managers'."""
    rows = [["All4agents Ltd", "1 Road", "N12 8NU"], ["Alni Limited", "2 Road", "N3 1AA"],
            ["Oak Lettings Ltd", "3 Road", "N3 2AA"]]
    assert L.header_row(rows) is None
    comps, st = L.companies_in(rows)
    assert comps == [] and st.get("no_header") == 1
    titled = [["HMO register"], ["Licence Holder", "Managing Agent", "Postcode"],
              ["Pine Property Limited", "Oak Lettings Ltd", "SE5 1AA"]]
    assert L.header_row(titled) == 1                       # a real header after a title row still counts
