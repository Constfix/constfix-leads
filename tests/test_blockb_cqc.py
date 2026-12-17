"""BLOCKB task 14 (research R1 round 5 (1)): CQC care directory -> independent care-home operators. OFF by default; the
ODS is streamed with the standard library; companies only (ownership Organisation + a Companies House number), no NHS
/ council, our area, 1-9 homes, one firm per provider; never a person column (registered manager / nominated
individual); 'uses CQC information' acknowledgement."""
import io
import zipfile

import httpx
import pytest

from deploy.updater import core
from leadbot.finder import cqc as Q
from tests.test_finder_supply import mock

NS = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
      'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
      'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"')
HEAD = ["Location ID", "Location Name", "Care home?", "Care homes beds", "Location Postal Code",
        "Location Web Address", "Registered manager", "Provider ID", "Provider Name", "Provider Type/Sector",
        "Provider Ownership Type", "Provider Companies House Number", "Provider Charity Number",
        "Provider HQ Postal Code", "Provider Web Address", "Provider Nominated Individual Name"]


def loc(lid, pid, pname, care="Y", sector="Social Care Org", own="Organisation", co="01234567", pc="SE1 7PB",
        web="www.{p}.co.uk", beds="40", charity=""):
    slug = pname.lower().replace(" ", "")
    return [lid, f"{pname} House", care, beds, pc, "", "Mrs Jane Manager", pid, pname, sector, own, co, charity,
            pc, web.format(p=slug), "Mr Nominated Person"]


ROWS = ([loc("L1", "P1", "Rosewood Care"), loc("L2", "P1", "Rosewood Care", beds="30"),      # one firm, 2 homes
         loc("L3", "P2", "Domiciliary Only", care="N"),
         loc("L4", "P3", "Southwark Council", sector="Local Authority"),
         loc("L5", "P4", "Mr Smith Care", own="Individual", co=""),
         loc("L6", "P5", "Charity Care", co="", charity="1100005"),
         loc("L7", "P6", "Leeds Care", pc="LS1 4DY"),
         loc("L8", "P7", "Listing Only Care", web="www.carehome.co.uk/x")]
        + [loc(f"G{i}", "P8", "Big Group Care", pc="N1 1AA") for i in range(11)])


def _cell(v):
    if v.isdigit() and len(v) < 4:
        return f'<table:table-cell office:value-type="float" office:value="{v}"><text:p>{v}</text:p></table:table-cell>'
    return f'<table:table-cell office:value-type="string"><text:p>{v}</text:p></table:table-cell>' if v else \
        '<table:table-cell/>'


def ods(rows, preamble=True) -> bytes:
    body = ""
    if preamble:
        body += '<table:table-row>' + _cell("HSCA Active Locations - 01 December 2026") + '</table:table-row>'
    for r in rows:
        body += "<table:table-row>" + "".join(_cell(v) for v in r) + \
            '<table:table-cell table:number-columns-repeated="16000"/></table:table-row>'
    body += '<table:table-row table:number-rows-repeated="1000000"><table:table-cell/></table:table-row>'
    xml = (f'<?xml version="1.0" encoding="UTF-8"?><office:document-content {NS}><office:body><office:spreadsheet>'
           f'<table:table table:name="Sheet1">{body}</table:table><table:table table:name="Two">'
           f'<table:table-row>{_cell("other sheet")}</table:table-row></table:table>'
           '</office:spreadsheet></office:body></office:document-content>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/vnd.oasis.opendocument.spreadsheet")
        z.writestr("content.xml", xml)
    return buf.getvalue()


@pytest.fixture
def file(tmp_path):
    p = tmp_path / "locations.ods"
    p.write_bytes(ods([HEAD] + ROWS))
    return p


def test_the_ods_is_streamed_with_repeats_capped(file):
    rows = list(Q.ods_rows(file))
    assert rows[0] == ["HSCA Active Locations - 01 December 2026"] and rows[1] == HEAD
    assert len(rows) == 2 + len(ROWS) and rows[2][3] == "40"                  # no 16,000 blank cells, no 1M rows
    assert "other sheet" not in str(rows)


def test_filters_keep_companies_with_1_to_9_homes_in_our_area(ctx, file):
    counts, skipped = [0] * len(Q.STEPS), {}
    kept = Q.read(file, Q.cfg(ctx), counts, skipped)
    assert [k["name"] for k in kept] == ["Rosewood Care"]
    k = kept[0]
    assert (k["homes"], k["beds"], k["company_no"], k["area"], k["domain"]) == (2, 70, "01234567", "SE",
                                                                                 "rosewoodcare.co.uk")
    assert counts[0] == len(ROWS) - 1 and skipped["groups of 10+ care homes"] == 1
    assert skipped["charity number only"] == 1
    assert "Manager" not in str(kept) and "Nominated" not in str(kept)          # no person data


def test_on_in_the_repo_tunables_and_off_means_nothing_is_fetched(ctx):
    assert Q.enabled(ctx) is True                     # SOURCES-ON 17 Dec (tunables v23): Ray 14:26 UK 'switch on'
    seen = []
    mock(ctx, lambda req: seen.append(str(req.url)) or httpx.Response(404))
    ctx.tunables.set(["finder", "cqc"], {"enabled": False}, "test")
    assert Q.enabled(ctx) is False and Q.run(ctx) == {"enabled": False} and seen == []


def test_switched_on_it_follows_the_page_link_and_adds_one_firm_per_provider(ctx, file):
    seen = []

    def handler(req):
        seen.append(req.url.path)
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        if req.url.path == "/about-us/transparency/using-cqc-data":
            return httpx.Response(200, text='<a href="/system/files/2026-12/01%20December%202026%20HSCA%20Active%20'
                                            'Locations.ods">Care directory with filters</a>')
        if req.url.path.endswith("Active Locations.ods"):
            return httpx.Response(200, content=file.read_bytes())
        return httpx.Response(404)
    mock(ctx, handler)
    ctx.tunables.get = (lambda *a, default=None, _o=ctx.tunables.get:
                        {"enabled": True} if a == ("finder", "cqc") else _o(*a, default=default))
    out = Q.run(ctx)
    assert out["load"]["kept"] == 1 and out["adds"]["added"] == 1
    f = ctx.db.one("SELECT * FROM firms WHERE source='cqc'")
    assert (f["name"], f["segment"], f["firm_type"], f["company_no"]) == ("Rosewood Care", "operators", Q.FIRM_TYPE,
                                                                          "01234567")


def test_measure_prints_the_header_without_person_columns_and_stores_nothing(ctx, file):
    lines = []
    res = Q.measure(ctx, out=lines.append, path=file)
    assert res["kept"] == 1 and Q.ACK in lines[0]
    head = next(ln for ln in lines if ln.startswith("header"))
    assert "Registered manager" not in head and "Nominated" not in head and "Provider Name" in head
    assert any(ln.strip() == "not matched: brand_id" for ln in lines)              # optional; nothing required missing
    assert ctx.db.one("SELECT 1 FROM sqlite_master WHERE name='cqc_providers'") is None


def test_a_missing_required_column_fails_loudly(ctx, tmp_path):
    p = tmp_path / "bad.ods"
    p.write_bytes(ods([[h.replace("Provider Ownership Type", "Owner") for h in HEAD]] + ROWS))
    with pytest.raises(ValueError, match="ownership"):
        Q.read(p, Q.cfg(ctx))


def test_allowlist_and_job(ctx):
    cmds = core.parse_request("leadbot finder.cqc --measure\nleadbot finder.cqc --report\n")
    assert [c.args for c in cmds] == [["finder.cqc", "--measure"], ["finder.cqc", "--report"]]
    from leadbot.main import jobs
    assert {x.name: x for x in jobs(ctx)}["cqc"].lane == "find"
