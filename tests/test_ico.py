"""ICO register of fee payers as a firm source (agent 6, idea #8): companies only, our areas, property names; personal
data never read or stored; download at most daily and only when changed; Companies House exact match -> website
finder -> Store.add(source='ico'). No network (httpx MockTransport + fake DNS)."""
import csv
import importlib.util
import io
import json
import sys
import zipfile
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest

from leadbot.finder import guess, ico
from leadbot.finder.store import Store
from tests.test_finder_supply import Web, mock, page

# The register's layout (as published): organisation columns + DPO / contact person columns we must never read.
HEADER_A = ["Registration_number", "Organisation_name", "Organisation_address_line_1", "Organisation_address_line_2",
            "Organisation_postcode", "Public_authority", "Start_date_of_registration", "End_date_of_registration",
            "Trading_names", "Payment_tier", "DPO_or_Person_responsible_for_DP_Title",
            "DPO_or_Person_responsible_for_DP_First_name", "DPO_or_Person_responsible_for_DP_Last_name",
            "DPO_or_Person_responsible_for_DP_Email", "DPO_or_Person_responsible_for_DP_Phone",
            "DPO_or_Person_responsible_for_DP_Postcode"]
# A second, plainer layout: the mapping must still find reference / name / postcode / tier / date / trading names.
HEADER_B = ["Reference", "Name", "Postcode", "Tier", "Date registered", "Trading names", "Contact email"]


def a_row(ref, name, pc="SE1 1AA", public="N", start="01/06/2025", trading="", tier="Tier 1",
          person=("Mr", "John", "Privateperson", "john.private@example.com", "07700900123", "ZZ9 9ZZ")):
    return [ref, name, "1 High St", "", pc, public, start, "30/11/2027", trading, tier, *person]


def register_rows():
    """The register rows, built when a test runs (the new registration is 5 days before TODAY: dates made at
    import time broke these tests when a run crossed midnight)."""
    return [
        a_row("ZA000001", "Alder Block Management Ltd"),                         # kept
        a_row("ZA000002", "Birch Lettings Limited", pc="KT1 1AA", tier="Tier 2"),  # kept
        a_row("ZA000003", "Mr John Smith", trading="Smith Lettings"),            # sole trader: never stored
        a_row("ZA000004", "Cedar Property Management Ltd", pc="M1 1AA"),         # outside our areas
        a_row("ZA000005", "Dove Bakery Ltd"),                                    # no property word
        a_row("ZA000006", "Oakfield Ltd", trading="Oakfield Lettings"),          # property word only in a trading name
        a_row("ZA000007", "1-3 Park Road RTM Company Limited"),                   # residents' company
        a_row("ZA000008", "London Borough Estates Ltd", public="Y"),              # public authority
        a_row("ZA000009", "Fern Estates LLP", pc="N1 1AA",                       # kept, new registration
              start=(date.today() - timedelta(days=5)).strftime("%d/%m/%Y")),
        a_row("ZA000010", "Elm Holdings Ltd", trading="Elm Lettings"),            # holding company: the bot's SPV rule
]
KEPT = {"ZA000001", "ZA000002", "ZA000006", "ZA000009"}


def register_zip(header=HEADER_A, rows=None):
    s = io.StringIO()
    w = csv.writer(s)
    w.writerow(header)
    w.writerows(rows if rows is not None else register_rows())
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("register-of-fee-payers.csv", s.getvalue())
    return b.getvalue()


# ---------------------------------------------------------------- reading
def test_header_mapping_two_layouts_never_maps_person_columns():
    a = ico.map_header(HEADER_A)
    assert HEADER_A[a["postcode"]] == "Organisation_postcode"            # not the DPO's postcode
    assert HEADER_A[a["name"]] == "Organisation_name" and HEADER_A[a["ref"]] == "Registration_number"
    assert HEADER_A[a["trading"]] == "Trading_names" and HEADER_A[a["tier"]] == "Payment_tier"
    assert HEADER_A[a["start"]] == "Start_date_of_registration" and HEADER_A[a["public"]] == "Public_authority"
    assert not any("DPO" in HEADER_A[i] for i in a.values())
    b = ico.map_header(HEADER_B)
    assert {k: HEADER_B[i] for k, i in b.items()} == {"ref": "Reference", "name": "Name", "postcode": "Postcode",
                                                     "tier": "Tier", "start": "Date registered",
                                                     "trading": "Trading names"}
    with pytest.raises(ValueError):
        ico.map_header(["Company", "Town"])


def test_keep_companies_only_our_areas_property_names():
    cols = ico.map_header(HEADER_A)
    kept = {r[0] for r in register_rows() if ico.keep(r, cols)}
    assert kept == KEPT
    rec = ico.keep(register_rows()[5], cols)
    assert json.loads(rec["trading_names"]) == ["Oakfield Lettings"]
    assert ico.keep(register_rows()[8], cols)["start_date"] == (date.today() - timedelta(days=5)).isoformat()


def test_parse_stores_only_kept_rows_and_no_personal_data(ctx, tmp_path):
    p = tmp_path / "reg.zip"
    p.write_bytes(register_zip())
    out = ico.parse(ctx, p)
    assert out == {"rows": len(register_rows()), "kept": len(KEPT), "new": len(KEPT)}
    refs = {r["ref"] for r in ctx.db.all("SELECT ref FROM ico_orgs")}
    assert refs == KEPT
    dump = "\n".join(ctx.db.conn.iterdump())
    for private in ("Privateperson", "john.private@example.com", "07700900123", "Mr John Smith", "ZZ9 9ZZ"):
        assert private not in dump
    assert ico.parse(ctx, p)["new"] == 0                                    # second load: nothing new


def test_parse_plain_csv_second_layout(ctx, tmp_path):
    p = tmp_path / "reg.csv"
    s = io.StringIO()
    w = csv.writer(s)
    w.writerow(HEADER_B)
    w.writerow(["ZB111111", "Gable Estate Management Ltd", "SW1A 1AA", "2", "2026-12-14", "", "a@b.c"])
    w.writerow(["ZB111112", "Sole Trader Lettings", "SW1A 1AA", "1", "2026-12-14", "", "a@b.c"])
    p.write_text(s.getvalue())
    assert ico.parse(ctx, p)["kept"] == 1
    assert ctx.db.scalar("SELECT name FROM ico_orgs") == "Gable Estate Management Ltd"


# ---------------------------------------------------------------- download
def register_web(ctx, content, calls, status=200, etag='"v1"'):
    def handler(req):
        calls.append((req.url.host, req.url.path, dict(req.headers)))
        if req.url.path.endswith("/download-the-register/"):
            return httpx.Response(200, html='<a href="/media/about-the-ico/documents/register-of-fee-payers.zip">'
                                            'Download the register</a><a href="/other.pdf">x</a>')
        if req.url.path.endswith(".zip"):
            if req.headers.get("if-none-match") == etag:
                return httpx.Response(304)
            return httpx.Response(status, content=content, headers={"ETag": etag})
        return httpx.Response(404)
    mock(ctx, handler)


def test_download_daily_and_only_when_changed(ctx, monkeypatch):
    calls = []
    register_web(ctx, register_zip(), calls)
    out = ico.refresh(ctx)
    assert out["kept"] == len(KEPT)
    assert ctx.db.kv_get("ico_url").endswith("/register-of-fee-payers.zip")
    assert not (Path(ctx.settings.data_dir) / "ico" / "register.zip").exists()    # deleted after the load
    assert ico.refresh(ctx) is None                                         # same day: not fetched again
    n = len(calls)
    ctx.db.kv_set("ico_checked_on", "2000-01-01")                           # next day: conditional GET -> 304
    assert ico.refresh(ctx) is None
    zips = [c for c in calls[n:] if c[1].endswith(".zip")]
    assert zips and zips[-1][2].get("if-none-match") == '"v1"'


def test_download_size_cap_and_failures_are_safe(ctx, monkeypatch):
    calls = []
    register_web(ctx, register_zip(), calls)
    monkeypatch.setattr(ico, "MAX_BYTES", 100)
    assert ico.refresh(ctx) is None
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='source_error' AND source='ico'") >= 1
    assert not list((Path(ctx.settings.data_dir) / "ico").glob("*.part"))
    ctx.db.kv_set("ico_checked_on", "")
    calls2 = []
    register_web(ctx, b"not a zip, not a register", calls2)
    monkeypatch.setattr(ico, "MAX_BYTES", 10_000_000)
    assert ico.refresh(ctx) is None                                          # bad file: logged, nothing stored
    assert ctx.db.scalar("SELECT COUNT(*) FROM ico_orgs", default=0) == 0


# ---------------------------------------------------------------- linking + website finding
def _load(ctx, tmp_path, rows=None):
    p = tmp_path / "reg.zip"
    p.write_bytes(register_zip(rows=rows))
    ico.parse(ctx, p)


def test_discover_exact_ch_match_then_website_then_store(ctx, tmp_path, monkeypatch):
    _load(ctx, tmp_path, [register_rows()[0], register_rows()[8]])
    ctx.settings.companies_house_key = "k"
    web = Web({"alderblockmanagement.co.uk": (200, page("<h1>Alder Block Management</h1> Company no. 01000001"), 0),
               "fernestates.co.uk": (200, page("<h1>Fern Estates</h1> Registered OC000009"), 0)})
    monkeypatch.setattr(guess, "resolves", web.resolves)
    ch = {"Alder Block Management Ltd": {"title": "ALDER BLOCK MANAGEMENT LTD", "company_number": "01000001",
                                         "company_status": "active", "company_type": "ltd",
                                         "address": {"postal_code": "SE1 1AA", "locality": "London"}},
          "Fern Estates LLP": {"title": "FERN ESTATES LLP", "company_number": "OC000009",
                               "company_status": "active", "company_type": "llp",
                               "address": {"postal_code": "N1 1AA", "locality": "London"}}}

    def handler(req):
        if req.url.host == "api.company-information.service.gov.uk":
            q = req.url.params["q"]
            return httpx.Response(200, json={"items": [{"title": "ALDER BLOCK MANAGEMENT SERVICES LTD",
                                                        "company_number": "09999999"}, ch[q]]})
        return web.handler(req)
    mock(ctx, handler)
    ids, stats = ico.discover(ctx, Store(ctx), 10, budget_s=60)
    assert stats["ch_matched"] == 2 and stats["added"] == 2
    rows = {r["company_no"]: r for r in ctx.db.all("SELECT * FROM firms WHERE source='ico'")}
    assert set(rows) == {"01000001", "OC000009"}                          # the exact match, not the longer name
    assert rows["01000001"]["segment"] == "core" and "ICO register" in rows["01000001"]["firm_type"]
    assert json.loads(rows["01000001"]["corporate_evidence"])["ico_ref"] == "ZA000001"
    assert rows["OC000009"]["score"] > rows["01000001"]["score"]           # new ICO registration first
    assert ctx.db.scalar("SELECT COUNT(*) FROM ico_orgs WHERE state='new'") == 0


def test_discover_without_ch_key_leaves_rows_for_later(ctx, tmp_path):
    _load(ctx, tmp_path, [register_rows()[0]])
    ctx.settings.companies_house_key = None
    ids, stats = ico.discover(ctx, Store(ctx), 10, budget_s=60)
    assert ids == [] and ctx.db.scalar("SELECT state FROM ico_orgs") == "new"


def test_discover_uses_our_bulk_table_first(ctx, tmp_path):
    from leadbot.finder import ch_bulk
    ch_bulk.ensure_table(ctx)
    ctx.db.execute("INSERT INTO ch_bulk(company_no, name, name_norm, sic, segment, postcode, area, score, state) "
                   "VALUES ('01000001','ALDER BLOCK MANAGEMENT LTD','alder block management','68320','core','SE1 1AA',"
                   "'SE',3,'new')")
    _load(ctx, tmp_path, [register_rows()[0]])
    ctx.settings.companies_house_key = None                                  # no API call needed
    ids, stats = ico.discover(ctx, Store(ctx), 10, budget_s=60)
    assert stats["moved_up_in_register_queue"] == 1
    assert ctx.db.scalar("SELECT score FROM ch_bulk WHERE company_no='01000001'") == 3 + ico.BUMP
    assert ctx.db.scalar("SELECT result FROM ico_orgs") .startswith("waiting in the Companies House register queue")


def test_switch_off_does_nothing(ctx):
    ctx.tunables._data.setdefault("finder", {})["ico"] = False
    assert ico.run(ctx) == {"enabled": False}
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE source='ico'") == 0


def test_report_before_and_after(ctx, tmp_path):
    assert "none yet" in ico.report(ctx.db)
    _load(ctx, tmp_path)
    rep = ico.report(ctx.db)
    assert "Rows: new 4" in rep and "4 kept" in rep


def test_priority_boosts_for_ico_hints(ctx):
    from leadbot.finder.priority import found_priority
    base = found_priority(ctx, "ico", "core", {})
    assert found_priority(ctx, "ico", "core", {"ico_fresh": True}) > base
    assert found_priority(ctx, "ico", "core", {"ico_tier": "Tier 2"}) > base


# ---------------------------------------------------------------- diagnostics allowlist
def _core():
    upd = Path(__file__).resolve().parents[1] / "deploy" / "updater"
    sys.path.insert(0, str(upd))
    core = sys.modules.get("core")
    if core is None or not hasattr(core, "parse_request"):
        spec = importlib.util.spec_from_file_location("core", upd / "core.py")
        core = importlib.util.module_from_spec(spec)
        sys.modules["core"] = core
        spec.loader.exec_module(core)
    return core


def test_diagnostics_allow_reports_only():
    core = _core()
    assert core.parse_request("leadbot finder.ico --report\n")[0].args == ["finder.ico", "--report"]
    assert core.parse_request("leadbot checker.records --limit 50\n")[0].args == ["checker.records", "--limit", "50"]
    for bad in ("leadbot finder.ico --force\n", "leadbot checker.records --apply\n"):
        with pytest.raises(core.RequestRejected):
            core.parse_request(bad)
