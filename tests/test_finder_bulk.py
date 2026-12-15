"""Companies House bulk file (ch_bulk), stricter identity for plain names (live 15 Dec wrong matches),
strategy name rules, OpenStreetMap server fallback."""
import csv
import io
import json
import zipfile

import httpx

from leadbot.finder import ch_bulk, guess, osm, run_discovery
from leadbot.finder.store import Store
from tests.test_finder_supply import Web, mock, page

HEADER = ["CompanyName", " CompanyNumber", "RegAddress.CareOf", "RegAddress.POBox", "RegAddress.AddressLine1",
          " RegAddress.AddressLine2", "RegAddress.PostTown", "RegAddress.County", "RegAddress.Country",
          "RegAddress.PostCode", "CompanyCategory", "CompanyStatus", "CountryOfOrigin", "DissolutionDate",
          "IncorporationDate", "SICCode.SicText_1", "SICCode.SicText_2", "SICCode.SicText_3", "SICCode.SicText_4"]


def row(name, no, sic, pc="E8 1AA", status="Active", care="", line1="1 High St", town="LONDON"):
    return [name, no, care, "", line1, "", town, "", "", pc, "Private Limited Company", status, "United Kingdom", "",
            "01/01/2015", f"{sic} - something", "", "", ""]


ROWS = [
    row("ALDER BLOCK MANAGEMENT LTD", "01000001", "68320"),
    row("BIRCH LETTINGS LTD", "01000002", "68310", pc="KT1 1AA", town="KINGSTON"),
    row("HARROW HOMES LTD", "01000003", "68310", pc="HA1 1AA"),                       # 68310 without a letting word
    row("CEDAR BLOCK MANAGEMENT LTD", "01000004", "68320", pc="M1 1AA", town="MANCHESTER"),   # outside our area
    row("DOVE PROPERTY MANAGEMENT LTD", "01000005", "68320", status="Liquidation"),
    row("ELFA CLEANING LTD", "01000006", "68320"),
    row("TOR POWER LIMITED", "01000007", "68320", pc="HP9 1AA"),
    row("1-3 PARK ROAD RTM COMPANY LIMITED", "01000008", "98000", care="ALDER BLOCK MANAGEMENT LTD"),
    row("5 ELM COURT LIMITED", "01000009", "98000", line1="C/O SMITH & CO ACCOUNTANTS"),   # c/o an accountant
    row("KESTREL FIRE SAFETY LTD", "01000010", "74909", pc="SE1 1AA"),
    row("BLUE SKY CONSULTING LTD", "01000011", "74909"),
    row("FERN BAKERY LTD", "01000012", "10710"),                                           # not our SIC
    row("MILLIGAN LIMITED", "01000013", "68320", pc="HP9 2BB"),
]
KEPT = {"01000001", "01000002", "01000008", "01000010", "01000013"}


def bulk_zip(rows, member="BasicCompanyData-2026-12-01-part1_2.csv"):
    s = io.StringIO()
    w = csv.writer(s)
    w.writerow(HEADER)
    w.writerows(rows)
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(member, s.getvalue())
    return b.getvalue()


def bulk_site(ctx, monkeypatch, sites=None, snapshot="2026-12-01"):
    parts = {1: bulk_zip(ROWS[:7]), 2: bulk_zip(ROWS[7:])}
    gets = []
    web = Web(sites or {})
    monkeypatch.setattr(guess, "resolves", web.resolves)

    def handler(req):
        gets.append(req.url.path)
        if req.url.host == "download.companieshouse.gov.uk":
            if req.url.path == "/en_output.html":
                links = "".join(f'<a href="BasicCompanyData-{snapshot}-part{i}_2.zip">part {i}</a>' for i in (1, 2))
                return httpx.Response(200, html=f"<html><body>{links}</body></html>")
            i = int(req.url.path.split("part")[1].split("_")[0])
            return httpx.Response(200, content=parts[i])
        return web.handler(req)

    mock(ctx, handler)
    return gets, web


def test_bulk_load_filters_and_streams(ctx, monkeypatch):
    gets, _ = bulk_site(ctx, monkeypatch)
    n = ch_bulk.refresh(ctx)
    assert n["parts"] == 2 and n["rows"] == len(ROWS) and n["kept"] == len(KEPT)
    kept = {r["company_no"]: r for r in ctx.db.all("SELECT * FROM ch_bulk")}
    assert set(kept) == KEPT
    assert kept["01000008"]["care_of"].upper().startswith("ALDER BLOCK MANAGEMENT")
    assert kept["01000001"]["area"] == "E" and kept["01000002"]["area"] == "KT"
    assert kept["01000010"]["segment"] == "finders" and kept["01000001"]["segment"] == "core"
    assert ctx.db.kv_get("ch_bulk_snapshot") == "2026-12-01"
    assert ch_bulk.refresh(ctx) is None                             # checked today already
    n_gets = len(gets)
    ctx.db.kv_set("ch_bulk_checked", "")
    assert ch_bulk.refresh(ctx) is None and len(gets) == n_gets + 1  # same snapshot: page only, no download
    tmp = ctx.settings.data_dir / "ch_bulk" / "part.zip"
    assert tmp.exists() and tmp.stat().st_size == 0                 # disk kept small


def test_bulk_discovery_free_finder_and_care_of_agent(ctx, monkeypatch):
    sites = {"alderblockmanagement.co.uk": (200, page("<h1>Alder Block Management</h1>"), 0),
             "kestrelfiresafety.co.uk": (200, page("<h1>Kestrel Fire Safety</h1><div class='wpcf7'></div>"), 0),
             "milligan.com": (200, page("<h1>Milligan</h1><p>Global engineering, Ohio</p>"), 0)}  # not our Milligan
    bulk_site(ctx, monkeypatch, sites)
    ids = run_discovery(ctx, 20)
    by = {ctx.db.scalar("SELECT domain FROM firms WHERE id=?", (i,)): i for i in ids}
    assert set(by) == {"alderblockmanagement.co.uk", "kestrelfiresafety.co.uk"}
    f = ctx.db.one("SELECT * FROM firms WHERE domain='kestrelfiresafety.co.uk'")
    assert f["source"] == "ch_bulk" and f["company_no"] == "01000010" and f["segment"] == "finders"
    assert f["keyword"] == "bulk:74909 SE" and f["score"] > 0.5                    # plain-form hint: checked early
    assert ctx.db.scalar("SELECT COUNT(*) FROM ch_bulk WHERE state='new'") == 0       # each row looked at once
    assert ctx.db.one("SELECT 1 FROM keywords WHERE source='ch_bulk' AND query='bulk:68320 E'")
    assert not ctx.db.one("SELECT 1 FROM firms WHERE domain='milligan.com'")         # plain name needs proof


def test_plain_names_need_company_number_or_postcode():
    other = page("<h1>Milligan</h1><p>Milligan Inc, Ohio 44101</p>")
    ours = page("<p>Milligan Ltd, registered in England no. 01000013, 2 London Rd, Beaconsfield HP9 2BB</p>")
    assert guess.needs_proof("MILLIGAN LIMITED") and guess.needs_proof("J SMITH LTD")
    assert not guess.needs_proof("ALDER BLOCK MANAGEMENT LTD")
    assert not guess.names_firm(other, "MILLIGAN LIMITED", "01000013", "HP9 2BB")
    assert guess.names_firm(ours, "MILLIGAN LIMITED", "01000013", None)
    assert guess.names_firm(page("<p>Milligan, 2 London Rd, HP9 2BB</p>"), "MILLIGAN LIMITED", None, "HP9 2BB")
    for n, code in (("TOR POWER LIMITED", "68320"), ("TONBRIDGE IT LTD", "68320"), ("RSU CONSULTING LTD", "68320"),
                    ("MUNCHMIN FOODS LTD", "68320"), ("HARROW ESTATES LTD", "68310"), ("BLUE SKY CONSULTING LTD", "74909")):
        assert guess.relevance(n, code)[0] == 0, n
    for n, code in (("MAKE IT HOME LETTINGS LTD", "68320"), ("KESTREL FIRE ENGINEERING LTD", "74909"),
                    ("ABC ELECTRICAL TESTING LTD", "71200"), ("SMITH LOSS ASSESSORS LTD", "66210"),
                    ("PROPERTY CONSULTING GROUP LTD", "68320")):
        assert guess.relevance(n, code)[0] > 0, n
    assert guess.site_hints('<script src="https://x.reapit.net/forms.js">')["agent_platform"]


def test_osm_falls_back_to_another_server_and_logs_why(ctx):
    calls = []

    def handler(req):
        calls.append(req.url.host)
        if req.url.host == "overpass-api.de":
            return httpx.Response(429, text="Too Many Requests: rate_limited")
        return httpx.Response(200, json={"elements": [{"type": "node", "id": 1, "tags": {
            "name": "Gorse Lettings", "shop": "estate_agent", "website": "gorselettings.co.uk"}}]})

    mock(ctx, handler)
    ids = osm.discover(ctx, Store(ctx), 1)
    assert ids and calls[:2] == ["overpass-api.de", "overpass.kumi.systems"]
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='source_error' AND source='osm'"))
    assert ev["status"] == 429 and "rate_limited" in ev["body"]
