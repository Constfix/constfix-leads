"""BLOCKB 16 Dec (research R1 round 2, card N2): Co-operatives UK open data (ODC-by) -> housing co-ops that are
bodies corporate, in our area, with a website -> the checker. OFF by default; attribution kept; no person data."""
import csv
import io

import httpx
import pytest

from deploy.updater import core
from leadbot.finder import coops as C
from tests.test_finder_supply import mock

HEAD = ["CUK Organisation ID", "Registered Number", "Registrar", "Registered Name", "Trading Name", "Legal Form",
        "Registered Street", "Registered Postcode", "Sector - Simplified, High Level", "Website", "Email",
        "Dissolved Date", "Status"]


def row(n, name, form="Co-operative Society", sector="Housing", pc="N1 7AA", web="www.coop{n}.org.uk",
        reg="{n}R", registrar="FCA", dissolved="", status="Active"):
    return [str(n), reg.format(n=1000 + n), registrar, name, "", form, "1 Private Road", pc, sector,
            web.format(n=n), "secretary.home@gmail.com", dissolved, status]


ROWS = [
    row(1, "Islington Housing Co-operative Limited"),                                    # kept: society (FCA)
    row(2, "Hackney Homes Co-op Ltd", form="Company Limited by Guarantee", reg="01234567",
        registrar="Companies House"),                                                    # kept: company
    row(3, "Village Shop Co-op", sector="Retail"),
    row(4, "Friendly Housing Group", form="Unincorporated"),
    row(5, "Old Housing Co-op", dissolved="2019-04-01"),
    row(6, "Leeds Housing Co-op", pc="LS1 4DY"),
    row(7, "No Site Housing Co-op", web=""),
]


def _csv(rows):
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    return buf.getvalue().encode()


@pytest.fixture
def file(tmp_path):
    p = tmp_path / "orgs.csv"
    p.write_bytes(_csv([HEAD] + ROWS))
    return p


def _on(ctx, **extra):
    ctx.tunables.get = (lambda *a, default=None, _o=ctx.tunables.get:
                        {"enabled": True, **extra} if a == ("finder", "coops") else _o(*a, default=default))


def test_filters_keep_corporate_housing_coops_in_our_area(ctx, file):
    counts = [0] * len(C.STEPS)
    kept = list(C.read(file, C.cfg(ctx), counts))
    assert [k["name"] for k in kept] == ["Islington Housing Co-operative Limited", "Hackney Homes Co-op Ltd"]
    assert counts == [7, 6, 5, 4, 3, 2]
    assert kept[0]["company_no"] == "IP01001R" and kept[1]["company_no"] == "01234567"
    assert kept[0]["area"] == "N" and kept[0]["domain"] == "coop1.org.uk"
    assert all("Private" not in str(k) and "gmail" not in str(k) for k in kept)        # no address / email kept


@pytest.mark.parametrize("no,registrar,form,want", [("12345R", "FCA", "Co-operative Society", "IP12345R"),
                                                    ("IP 2188R", "", "", "IP02188R"),
                                                    ("RS7654", "FCA", "", "RS007654"),
                                                    ("7654", "FCA", "Community Benefit Society", "RS007654"),
                                                    ("1234567", "Companies House", "Company Limited by Guarantee",
                                                     "01234567"), ("", "FCA", "", None), ("n/a", "", "", None)])
def test_registration_numbers_in_companies_house_form(no, registrar, form, want):
    assert C.ch_number(no, registrar, form) == want


def test_legal_forms():
    assert not C.UNINCORPORATED.search("Limited Liability Partnership")
    assert C.UNINCORPORATED.search("Unincorporated") and C.UNINCORPORATED.search("Partnership")
    assert C.INCORPORATED.search("Community Benefit Society") and not C.INCORPORATED.search("Unincorporated")


def test_off_by_default_and_nothing_is_fetched(ctx):
    seen = []
    mock(ctx, lambda req: seen.append(str(req.url)) or httpx.Response(404))
    assert C.enabled(ctx) is False and C.run(ctx) == {"enabled": False} and seen == []


def test_switched_on_it_reads_the_open_data_page_link_and_adds_firms(ctx, file):
    seen = []

    def handler(req):
        seen.append(req.url.path)
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        if req.url.path == "/resources/open-data":
            return httpx.Response(200, text='<a href="/sites/default/files/2026-11/open_data_organisations_2026_11.csv">'
                                            'old</a><a href="/sites/default/files/2026-12/open_data_organisations_2026_12'
                                            '.csv">Organisation data</a>')
        if req.url.path.endswith("open_data_organisations_2026_12.csv"):
            return httpx.Response(200, content=file.read_bytes())
        return httpx.Response(404)
    mock(ctx, handler)
    _on(ctx)
    out = C.run(ctx)
    assert out["load"]["kept"] == 2 and out["adds"]["added"] == 2
    assert "/sites/default/files/2026-12/open_data_organisations_2026_12.csv" in seen      # the newest month
    firms = {r["name"]: r for r in ctx.db.all("SELECT * FROM firms WHERE source='coops'")}
    assert firms["Islington Housing Co-operative Limited"]["company_no"] == "IP01001R"
    assert firms["Hackney Homes Co-op Ltd"]["firm_type"] == C.FIRM_TYPE


def test_measure_counts_and_stores_nothing(ctx, file):
    lines = []
    res = C.measure(ctx, out=lines.append, path=file)
    assert res["kept"] == 2 and any(ln.strip() == "not matched: none" for ln in lines)
    assert any(ln.startswith("sectors: Housing 6") for ln in lines) and C.ATTRIBUTION in lines[0]
    assert ctx.db.one("SELECT 1 FROM sqlite_master WHERE name='coops'") is None


def test_other_column_names_are_a_config_change(ctx, tmp_path):
    head = [h.replace("Website", "Web URL") for h in HEAD]
    p = tmp_path / "renamed.csv"
    p.write_bytes(_csv([head] + ROWS))
    with pytest.raises(ValueError, match="web"):
        list(C.read(p, C.cfg(ctx)))
    _on(ctx, columns={"web": ["Web URL"]})
    assert len(list(C.read(p, C.cfg(ctx)))) == 2


def test_diagnostics_allowlist_and_job(ctx):
    cmds = core.parse_request("leadbot finder.coops --measure\nleadbot finder.coops --report\n")
    assert [c.args for c in cmds] == [["finder.coops", "--measure"], ["finder.coops", "--report"]]
    from leadbot.main import jobs
    assert {x.name: x for x in jobs(ctx)}["coops"].lane == "find"
