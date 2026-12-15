"""Companies House bulk file (ch_bulk), stricter identity for plain names (live 15 Dec wrong matches),
strategy name rules, OpenStreetMap server fallback."""
import csv
import io
import json
import zipfile
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from leadbot.finder import ch_bulk, guess, osm, run_discovery
from leadbot.finder.store import Store
from tests.test_finder_supply import Web, mock, page

HEADER = ["CompanyName", " CompanyNumber", "RegAddress.CareOf", "RegAddress.POBox", "RegAddress.AddressLine1",
          " RegAddress.AddressLine2", "RegAddress.PostTown", "RegAddress.County", "RegAddress.Country",
          "RegAddress.PostCode", "CompanyCategory", "CompanyStatus", "CountryOfOrigin", "DissolutionDate",
          "IncorporationDate", "SICCode.SicText_1", "SICCode.SicText_2", "SICCode.SicText_3", "SICCode.SicText_4"]



@pytest.fixture(autouse=True)
def _no_overpass_pause(monkeypatch):
    from leadbot.finder import osm as _osm
    monkeypatch.setattr(_osm, "PAUSE_S", 0)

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
    run = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='ch_bulk_run' ORDER BY id DESC LIMIT 1"))
    assert run["rows_per_min"] > 0 and run["companies"] == len(KEPT)
    assert json.loads(ctx.db.kv_get(f"finder_bulk_stats:{ctx.now().date()}"))["companies"] == len(KEPT)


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
                    ("SOUTHERN LEAK DETECTION LTD", "71200"), ("SMITH LOSS ASSESSORS LTD", "66210"),
                    ("PROPERTY CONSULTING GROUP LTD", "68320")):
        assert guess.relevance(n, code)[0] > 0, n
    assert guess.site_hints('<script src="https://x.reapit.net/forms.js">')["agent_platform"]


XHTML_ERR = ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.0 Strict//EN" '
             '"http://www.w3.org/TR/xhtml1/DTD/xhtml1-strict.dtd"><html><body><p>The data included in this document is '
             'from www.openstreetmap.org.</p><p><strong style="color:#FF0000">Error</strong>: runtime error: open64: 0 '
             'Success /osm3s_osm_base Dispatcher_Client::request_read_and_idx::rate_limited. Please check /api/status '
             'for the quota of your IP address. </p></body></html>')


def test_osm_falls_back_reads_error_pages_and_rests(ctx, monkeypatch):
    monkeypatch.setattr(osm, "PAUSE_S", 0)
    calls = []

    def handler(req):
        calls.append((req.url.host, req.method))
        if req.url.path.endswith("/api/status"):
            return httpx.Response(200, text="1 slots available now.")
        if req.url.host == "overpass-api.de":
            return httpx.Response(502, text="This Overpass API server is currently at capacity.")
        if req.url.host == "overpass.kumi.systems":
            return httpx.Response(200, text=XHTML_ERR, headers={"content-type": "text/html"})
        return httpx.Response(200, json={"elements": [{"type": "node", "id": 1, "tags": {
            "name": "Gorse Lettings", "shop": "estate_agent", "website": "gorselettings.co.uk"}}]})

    mock(ctx, handler)
    ids = osm.discover(ctx, Store(ctx), 1)
    assert ids
    assert [h for h, m in calls if m == "POST"] == ["overpass-api.de", "overpass.kumi.systems",
                                                    "overpass.private.coffee"]
    errs = [json.loads(r["data"]) for r in ctx.db.all("SELECT data FROM events WHERE type='source_error' AND source='osm'")]
    assert errs[0]["status"] == 502 and "capacity" in errs[0]["error"]
    assert "rate_limited" in errs[1]["error"] and "<" not in errs[1]["error"]     # the message, not the page
    assert not osm.resting(ctx)


def test_osm_rests_after_every_server_refuses(ctx, monkeypatch):
    monkeypatch.setattr(osm, "PAUSE_S", 0)
    calls = []

    def handler(req):
        calls.append(req.url.path)
        if req.url.path.endswith("/api/status"):
            return httpx.Response(200, text="1 slots available now.")
        return httpx.Response(429, text="Too Many Requests", headers={"Retry-After": "7200"})

    mock(ctx, handler)
    assert osm.discover(ctx, Store(ctx), 5) == []
    assert osm.resting(ctx)
    nxt = datetime.fromisoformat(ctx.db.kv_get("osm_next_try"))
    assert nxt - datetime.now(timezone.utc) > timedelta(minutes=110)               # Retry-After respected
    n = len(calls)
    assert osm.discover(ctx, Store(ctx), 5) == [] and len(calls) == n               # resting: no requests at all
    assert osm.overpass_error('{"elements": []}') is None
    assert osm.query(osm.tiles()[0][1]).startswith("[out:json][timeout:60];(nwr[")
    assert len(osm.tiles()) >= 60                                                   # smaller tiles


def test_slot_wait_reads_api_status():
    def client(text):
        return httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, text=text)))
    url = "https://overpass-api.de/api/interpreter"
    assert osm.slot_wait(client("Rate limit: 2\n2 slots available now."), url) == 0
    assert osm.slot_wait(client("0 slots available now.\nSlot available after: x, in 95 seconds.\n"
                                "Slot available after: y, in 40 seconds."), url) == 40


def test_bulk_load_is_time_boxed_and_resumes(ctx, monkeypatch):
    bulk_site(ctx, monkeypatch)
    monkeypatch.setattr(ch_bulk, "CHECK_EVERY", 1)
    t = [0.0]
    monkeypatch.setattr(ch_bulk.time, "monotonic", lambda: t.__setitem__(0, t[0] + 1.0) or t[0])   # 1 s per call
    steps = []
    for _ in range(40):
        st = ch_bulk.load_step(ctx, budget_s=3)                 # a few rows per run, then hand the lane back
        if st is None:
            break
        steps.append((st["part"], st["row"], st.get("done")))
        if st.get("done"):
            break
    assert steps[-1][2] and len(steps) > 3                       # took several runs ...
    assert {r["company_no"] for r in ctx.db.all("SELECT company_no FROM ch_bulk")} == KEPT   # ... and got it all
    prog = ctx.db.all("SELECT data FROM events WHERE type='ch_bulk_progress'")
    assert prog and "row" in json.loads(prog[0]["data"])
    assert ctx.db.kv_get("ch_bulk_load") == "" and ctx.db.kv_get("ch_bulk_snapshot") == "2026-12-01"


def test_young_firms_and_trading_elsewhere():
    from datetime import date
    today = date(2026, 12, 15)
    assert ch_bulk.young("01/06/2025", today) and ch_bulk.young("2024-01-02", today)
    assert not ch_bulk.young("01/01/2015", today) and not ch_bulk.young("", today)
    codes = ch_bulk.wanted_codes()
    old = ch_bulk.keep(dict(zip([h.strip() for h in HEADER], row("ALDER BLOCK MANAGEMENT LTD", "1", "68320"))), codes, today)
    new_row = row("ALDER BLOCK MANAGEMENT LTD", "1", "68320")
    new_row[14] = "01/03/2025"
    new = ch_bulk.keep(dict(zip([h.strip() for h in HEADER], new_row)), codes, today)
    assert new["score"] == old["score"] + 1
    assert guess.site_hints(page("<p>Our office: 12 High St, Manchester M1 2AB</p>"))["areas"] == ["M"]
    assert guess.trades_elsewhere(guess.site_hints(page("<p>Manchester M1 2AB, Leeds LS1 4DY</p>")))
    assert not guess.trades_elsewhere(guess.site_hints(page("<p>Manchester M1 2AB and London SE1 7PB</p>")))
    assert not guess.trades_elsewhere(guess.site_hints(page("<p>No address here</p>")))


def test_finder_and_loss_rules_from_agent6():
    passes = ["London Fire Risk Assessments", "Safe House Fire Safety Consultants", "Acme Health & Safety Consultancy",
              "Quantum Asbestos Surveys", "Aqua Legionella Risk Assessments", "Southern Leak Detection",
              "Smith Chartered Surveyors LLP", "North London Building Surveyors", "Damp Survey Specialists",
              "City Fire Engineering Consultants", "Pro Fire Door Inspections"]
    rejected = ["ABC Fire Protection", "XYZ Fire Alarms & Security", "Sprinkler Installations UK",
                "Asbestos Removals (London)", "Safety Training Academy", "Bright Electrical Contractors",
                "Precision Land Surveyors", "Fire Extinguisher Services", "Measured Building Surveys"]
    for code in ("74909", "70229", "71122", "71129", "71200", "74901", "74902"):
        assert all(guess.relevance(n, code)[0] for n in passes), code
        assert not any(guess.relevance(n, code)[0] for n in rejected), code
    for n in ["London Loss Assessors", "Crown Loss Adjusters", "Property Claims Management", "Alpha Insurance Brokers"]:
        assert guess.relevance(n, "66210")[0] and guess.relevance(n, "66290")[0], n
    for n in ["Smith Motor Insurance Brokers", "Life & Pensions Advice", "Personal Injury Claims", "Pet Insurance Co"]:
        assert not guess.relevance(n, "66220")[0], n


def test_store_dedupes_by_company_number_and_name(ctx):
    st = Store(ctx)
    a = st.add(name="ALDER BLOCK MANAGEMENT LIMITED", website="https://alderbm.co.uk", source="ch_bulk",
               company_no="01000001")
    assert a
    assert st.add(name="Alder Block Management Ltd", website="https://alder-block-management.com",
                  source="osm") is None                                          # same firm, other domain
    assert st.add(name="Some Other Name", website="https://x-other.co.uk", source="ch_bulk",
                  company_no="01000001") is None                                 # same company number
    assert Store(ctx).add(name="Alder Block Management", website="https://alderbm-london.co.uk",
                          source="brave") is None                                # later run: still known
    assert Store(ctx).add(name="Alder Lettings", website="https://alderlettings.co.uk", source="osm")
    assert Store.norm_name("PROPERTY MANAGEMENT LTD") is None                    # too plain to compare
    assert ctx.db.one("SELECT 1 FROM events WHERE type='duplicate_skipped'")
