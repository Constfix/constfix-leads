"""BLOCKB 16 Dec (research R1 round 2, card B1): Charity Commission register extract -> housing charities that are
bodies corporate (CIOs, charitable companies), in our area, with a website -> the checker. OFF by default; the
trustee file is never read; no address lines / email / phone / person data are read or stored."""
import io
import json
import zipfile
from types import SimpleNamespace

import httpx
import pytest

from deploy.updater import core
from leadbot.checker import society
from leadbot.finder import charities as C
from leadbot.finder import register_files as rf
from leadbot.finder.store import Store
from tests.test_finder_supply import mock

CH_HEAD = ["date_of_extract", "organisation_number", "registered_charity_number", "linked_charity_number",
           "charity_name", "charity_type", "charity_registration_status", "date_of_registration", "date_of_removal",
           "latest_income", "charity_contact_address1", "charity_contact_postcode", "charity_contact_phone",
           "charity_contact_email", "charity_contact_web", "charity_company_registration_number", "charity_insolvent",
           "charity_in_administration", "charity_is_cio", "cio_is_dissolved", "charity_activities"]


def ch_row(org, name, status="Registered", removed="", linked="0", income="250000", pc="SE1 7PB",
           web="www.example{org}.org.uk", company="", cio="True", insolvent="False", admin="False", dissolved="False"):
    return ["2026-12-16", str(org), str(1100000 + org), linked, name, "CIO" if cio == "True" else "Charitable company",
            status, "2001-01-01", removed, income, "12 Private Street", pc, "020 0000 0000", "trustee.home@gmail.com",
            web.format(org=org), company, insolvent, admin, cio, dissolved, "We provide homes for older people"]


ROWS = [
    ch_row(1, "St Example Almshouses"),                                          # kept: CIO
    ch_row(2, "Example Housing Trust Limited", cio="False", company="01234567"),  # kept: charitable company
    ch_row(3, "Removed Housing", status="Removed", removed="2020-01-01"),
    ch_row(4, "Linked Housing", linked="1"),
    ch_row(5, "Plain Trust Almshouses", cio="False", company=""),               # a trust: never (PECR)
    ch_row(6, "Insolvent Housing", insolvent="True"),
    ch_row(7, "Not Housing Charity"),                                            # no 107
    ch_row(8, "Leeds Housing", pc="LS1 4DY"),
    ch_row(9, "No Website Housing", web=""),
    ch_row(10, "Tiny Housing", income="12000"),
]
CLASS = [["date_of_extract", "organisation_number", "registered_charity_number", "linked_charity_number",
          "classification_code", "classification_type", "classification_description"]] + [
    ["2026-12-16", str(o), str(1100000 + o), "0", "107", "What", "Accommodation/housing"]
    for o in (1, 2, 3, 4, 5, 6, 8, 9, 10)] + [["2026-12-16", "7", "1100007", "0", "101", "What", "General charitable"]]


def _zip(rows, member):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(member, "\r\n".join("\t".join(r) for r in rows) + "\r\n")
    return buf.getvalue()


@pytest.fixture
def files(tmp_path):
    a, b = tmp_path / "charity.zip", tmp_path / "classification.zip"
    a.write_bytes(_zip([CH_HEAD] + ROWS, "publicextract.charity.txt"))
    b.write_bytes(_zip(CLASS, "publicextract.charity_classification.txt"))
    return {"charity": a, "classification": b}


@pytest.fixture
def served(ctx, files):
    seen = []

    def handler(req):
        seen.append(str(req.url))
        if req.url.path.endswith("robots.txt"):
            return httpx.Response(404)
        if req.url.path.endswith("publicextract.charity.zip"):
            return httpx.Response(200, content=files["charity"].read_bytes(), headers={"etag": "a1"})
        if req.url.path.endswith("publicextract.charity_classification.zip"):
            return httpx.Response(200, content=files["classification"].read_bytes(), headers={"etag": "b1"})
        return httpx.Response(404)
    mock(ctx, handler)
    return ctx, seen


def _on(ctx, **extra):
    ctx.tunables.get = (lambda *a, default=None, _o=ctx.tunables.get:
                        {"enabled": True, **extra} if a == ("finder", "charities") else _o(*a, default=default))


def test_filters_keep_corporate_housing_charities_in_our_area_only(ctx, files):
    c = C.cfg(ctx)
    housing = C.housing_orgs(files["classification"], c)
    counts = [0] * len(C.STEPS)
    kept = list(C.read(files["charity"], c, housing, counts))
    assert [k["name"] for k in kept] == ["St Example Almshouses", "Example Housing Trust Limited"]
    assert counts == [10, 9, 8, 7, 6, 5, 4, 3, 2, 2, 2]           # one row drops at each step (both housing-word /
                                                                   # national steps: tests/test_charities_housing_filter)
    assert kept[0]["is_cio"] == 1 and kept[0]["company_no"] is None and kept[1]["company_no"] == "01234567"
    assert kept[0]["area"] == "SE" and kept[0]["domain"] == "example1.org.uk" and kept[0]["income"] == 250000
    for k in kept:                                                 # never a person's data, never an address line
        assert not {"email", "phone", "address", "postcode"} & set(k)
        assert "trustee" not in json.dumps(k) and "Private Street" not in json.dumps(k)


def test_off_by_default_and_nothing_is_fetched(served):
    ctx, seen = served
    assert C.enabled(ctx) is False
    assert C.run(ctx) == {"enabled": False} and seen == []


def test_load_and_add_firms_when_switched_on(served):
    ctx, seen = served
    _on(ctx)
    out = C.run(ctx)
    assert out["load"]["kept"] == 2 and out["adds"]["added"] == 2
    assert not any("trustee" in u for u in seen)                   # the trustee file is never downloaded
    assert {u.rsplit("/", 1)[1] for u in seen if u.endswith(".zip")} == {
        "publicextract.charity.zip", "publicextract.charity_classification.zip"}
    firms = {r["name"]: r for r in ctx.db.all("SELECT * FROM firms WHERE source='charities'")}
    assert set(firms) == {"St Example Almshouses", "Example Housing Trust Limited"}
    assert firms["Example Housing Trust Limited"]["company_no"] == "01234567"
    assert firms["St Example Almshouses"]["company_no"] is None and firms["St Example Almshouses"]["status"] == "found"
    assert not list((ctx.settings.data_dir / "charities").glob("*.zip"))      # files removed after the load
    n = len(seen)
    assert C.load(ctx) is None and len(seen) == n                  # not again before refresh_days


def test_robots_refusal_stops_the_download(ctx):
    seen = []

    def handler(req):
        seen.append(req.url.path)
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /")
        return httpx.Response(200, content=b"x")
    mock(ctx, handler)
    _on(ctx)
    assert "robots" in C.load(ctx, force=True)["error"] and seen == ["/robots.txt"]


def test_a_cio_passes_the_corporate_check_through_the_register(served):
    ctx, _ = served
    _on(ctx)
    C.run(ctx)
    fid = ctx.db.scalar("SELECT id FROM firms WHERE name='St Example Almshouses'")
    firm = ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))
    site = SimpleNamespace(text="Welcome to St Example Almshouses, homes for older people in Southwark.", scan="",
                           statements={})
    res = society.prove(ctx, firm, site)
    assert res and res["company_type"] == "charitable-incorporated-organisation"
    assert res["evidence"]["charity_no"] == "1100001"
    other = dict(firm)
    other["name"] = "Somebody Else Ltd"
    assert society.prove(ctx, other, SimpleNamespace(text="Somebody Else", scan="", statements={})) is None
    other = dict(firm)
    other["domain"] = "not-on-the-register.org.uk"
    assert society.prove(ctx, other, site) is None


def test_measure_counts_and_stores_nothing(ctx, files):
    lines = []
    res = C.measure(ctx, out=lines.append, files=files)
    assert res["kept"] == 2 and res["cio"] == 1
    assert any("not found: none" in ln for ln in lines)
    assert any("St Example Almshouses" in ln for ln in lines)
    assert ctx.db.one("SELECT 1 FROM sqlite_master WHERE name='charities'") is None


def test_renamed_columns_are_a_config_change(ctx, tmp_path, files):
    head = [h.replace("charity_contact_web", "website") for h in CH_HEAD]
    p = tmp_path / "renamed.zip"
    p.write_bytes(_zip([head] + ROWS, "x.txt"))
    c = C.cfg(ctx)
    with pytest.raises(ValueError, match="web"):
        list(C.read(p, c, C.housing_orgs(files["classification"], c)))
    _on(ctx, columns={"charity": {"web": "website"}})
    c = C.cfg(ctx)
    assert c["columns"]["charity"]["name"] == "charity_name"        # the other names stay
    assert len(list(C.read(p, c, C.housing_orgs(files["classification"], c)))) == 2


def test_website_reading():
    assert rf.website("www.example.org.uk") == "https://www.example.org.uk"
    assert rf.website("http://example.org.uk/home") == "http://example.org.uk/home"
    assert rf.website("info@example.org.uk") is None and rf.website("n/a") is None and rf.website("") is None


def test_diagnostics_allowlist():
    cmds = core.parse_request("leadbot finder.charities --measure\nleadbot finder.charities --report\n")
    assert [c.args for c in cmds] == [["finder.charities", "--measure"], ["finder.charities", "--report"]]
    with pytest.raises(core.RequestRejected):
        core.parse_request("leadbot finder.charities --enable\n")


def test_job_is_scheduled_in_the_find_lane(ctx):
    from leadbot.main import jobs
    j = {x.name: x for x in jobs(ctx)}["charities"]
    assert j.lane == "find"
