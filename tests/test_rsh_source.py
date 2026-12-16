"""Regulator of Social Housing list of registered providers as a finder source (IMP6, 16 Dec) + the checker treating
registered societies / CIOs / charitable companies as corporate bodies (PECR) and plain charities as not proven.
Offline: the gov.uk page, the spreadsheet, Companies House and the providers' sites are fakes."""
import io
import json
import zipfile
from types import SimpleNamespace

import httpx
import pytest

from leadbot.checker import corpname
from leadbot.checker.site import SOCIETY_RE
from leadbot.finder import guess, rsh
from leadbot.finder.guess import Guess
from leadbot.finder.store import Store, norm_company_no
from tests.test_finder_supply import mock
from tests.test_namepostcode import add, event, row, web  # noqa: F401  (fixture)
from leadbot.checker import check_firm
from leadbot.checker.check import NOT_CORPORATE

HEADER = ["Organisation name", "Registration number", "Registration date", "Designation", "Corporate form"]
ROWS = [
    ["Everbrook Housing Co-operative Limited", "L4567", "35000", "Non-profit", "Registered society"],
    ["Hillside Homes Limited", "4811", "2019-03-01", "Profit", "Company"],
    ["Dulwich Almshouse Charity", "A0999", "12/05/1999", "Non-profit", "Charity"],
    ["Northgate Housing Trust", "LH0123", "", "Non-profit", "Charitable company"],
    ["Fenwick Community Homes", "C3321", "", "Non-profit", "Charitable incorporated organisation"],
    ["London Borough of Anyplace", "45UB", "", "Local authority", ""],
    ["Farshire Housing Association Limited", "L0777", "", "Non-profit", "Registered society"],
]


def xlsx(rows=ROWS, header=HEADER, title=True) -> bytes:
    """A minimal .xlsx the way Excel writes it: shared strings + one sheet, a title row above the header."""
    strings: list[str] = []

    def s(v):
        if v not in strings:
            strings.append(v)
        return strings.index(v)

    def cell(ref, v):
        if v == "":
            return ""
        if v.isdigit() and len(v) == 5:                         # an Excel serial date
            return f'<c r="{ref}"><v>{v}</v></c>'
        return f'<c r="{ref}" t="s"><v>{s(v)}</v></c>'
    sheet_rows = []
    all_rows = ([["List of registered providers"]] if title else []) + [header] + rows
    for i, r in enumerate(all_rows, 1):
        cells = "".join(cell(f"{chr(65 + j)}{i}", v) for j, v in enumerate(r))
        sheet_rows.append(f'<row r="{i}">{cells}</row>')
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    sheet = f'<?xml version="1.0" encoding="UTF-8"?><worksheet {ns}><sheetData>{"".join(sheet_rows)}</sheetData></worksheet>'
    sst = f'<?xml version="1.0" encoding="UTF-8"?><sst {ns}>' + "".join(
        f"<si><t>{v.replace('&', '&amp;')}</t></si>" for v in strings) + "</sst>"
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("xl/workbook.xml", "<workbook/>")
        zf.writestr("xl/sharedStrings.xml", sst)
        zf.writestr("xl/worksheets/sheet1.xml", sheet)
    return b.getvalue()


PAGE = ('<p>All content is available under the <a href="/ogl">Open Government Licence v3.0</a>, except where '
        'otherwise stated</p><a href="https://assets.publishing.service.gov.uk/media/x/Guidance.pdf">guide</a>'
        '<a href="https://assets.publishing.service.gov.uk/media/abc/List_of_registered_providers_18_November_2026'
        '.xlsx">List</a>')


# ---------------------------------------------------------------- reading the list
def test_read_list_xlsx_drops_local_authorities_and_keeps_forms(tmp_path):
    p = tmp_path / "l.xlsx"
    p.write_bytes(xlsx())
    recs, stats = rsh.read_list(p)
    by = {r["reg_no"]: r for r in recs}
    assert set(by) == {"L4567", "4811", "A0999", "LH0123", "C3321", "L0777"}         # the council is left out
    assert stats == {"rows": 7, "local_authorities": 1, "kept": 6}
    assert by["L4567"]["reg_date"] == "1995-10-28"                                  # Excel serial day 35000
    assert by["4811"]["reg_date"] == "2019-03-01" and by["4811"]["designation"] == "Profit"
    assert by["A0999"]["corporate_form"] == "Charity"
    with pytest.raises(ValueError):
        q = tmp_path / "x.xlsx"
        q.write_bytes(xlsx(header=["Town", "Thing"]))
        rsh.read_list(q)


def test_corporate_forms():
    t = rsh.corporate_type
    assert t("Registered society") == "registered-society" and t("Industrial and provident society") == \
        "registered-society"
    assert t("Charitable incorporated organisation") == "charitable-incorporated-organisation"
    assert t("Charitable company") == "charitable-company" and t("Company") == "company"
    assert t("Limited liability partnership") == "llp"
    assert t("Charity") is None and t("") is None and t(None) is None            # trusts are not bodies corporate


def test_publication_page_link_and_licence(ctx):
    calls = []

    def handler(req):
        calls.append(str(req.url))
        if req.url.host == "www.gov.uk":
            return httpx.Response(200, html=PAGE if not calls[1:] else PAGE.replace("Open Government Licence", "x"))
        return httpx.Response(404)
    mock(ctx, handler)
    url, why = rsh.dataset_url(ctx)
    assert url.endswith("List_of_registered_providers_18_November_2026.xlsx") and why == ""
    url, why = rsh.dataset_url(ctx)                                              # licence line gone: refused
    assert url is None and "licence" in why


def test_monthly_download_only_when_changed(ctx):
    calls = []

    def handler(req):
        calls.append((req.url.host, req.url.path, dict(req.headers)))
        if req.url.host == "www.gov.uk":
            return httpx.Response(200, html=PAGE)
        if req.headers.get("if-none-match") == '"v1"':
            return httpx.Response(304)
        return httpx.Response(200, content=xlsx(), headers={"ETag": '"v1"'})
    mock(ctx, handler)
    out = rsh.refresh(ctx)
    assert out["kept"] == 6 and out["new"] == 6
    assert ctx.db.scalar("SELECT COUNT(*) FROM rsh_providers") == 6
    assert rsh.refresh(ctx) is None                                               # within 28 days: not fetched
    n = len(calls)
    ctx.db.kv_set("rsh_checked_on", "2000-01-01")
    assert rsh.refresh(ctx) is None                                               # a month on: conditional GET, 304
    assert [c for c in calls[n:] if c[1].endswith(".xlsx")][-1][2].get("if-none-match") == '"v1"'


def test_switch_on_and_off(ctx, monkeypatch):
    assert rsh.enabled(ctx) is True                                               # on since 16 Dec (measured)
    monkeypatch.setattr(rsh, "_tun", lambda c, k, d: False if k == "rsh" else d)
    assert rsh.enabled(ctx) is False and rsh.run(ctx) == {"enabled": False}


# ---------------------------------------------------------------- linking + website finding
def _load(ctx, tmp_path, rows=ROWS):
    p = tmp_path / "l.xlsx"
    p.write_bytes(xlsx(rows))
    rsh.load(ctx, p)


CH = {
    "Everbrook Housing Co-operative Limited": {"title": "EVERBROOK HOUSING CO-OPERATIVE LIMITED",
                                               "company_number": "IP23456R", "company_status": "active",
                                               "company_type": "registered-society-non-jurisdictional",
                                               "address": {"postal_code": "SE13 5AA", "locality": "London"}},
    "Hillside Homes Limited": {"title": "HILLSIDE HOMES LIMITED", "company_number": "07000001",
                               "company_status": "active", "company_type": "ltd",
                               "address": {"postal_code": "KT1 1AA", "locality": "Kingston"}},
    "Northgate Housing Trust": {"title": "NORTHGATE HOUSING TRUST", "company_number": "02000002",
                                "company_status": "active", "company_type": "private-limited-guarant-nsc",
                                "address": {"postal_code": "N1 1AA", "locality": "London"}},
    "Fenwick Community Homes": {"title": "FENWICK COMMUNITY HOMES", "company_number": "CE000123",
                                "company_status": "active", "company_type": "charitable-incorporated-organisation",
                                "address": {"postal_code": "M1 1AA", "locality": "Manchester"}},
    "Farshire Housing Association Limited": {"title": "FARSHIRE HOUSING ASSOCIATION LIMITED",
                                             "company_number": "IP00777R", "company_status": "dissolved",
                                             "company_type": "registered-society-non-jurisdictional",
                                             "address": {"postal_code": "SE1 1AA"}},
}


def test_discover_area_from_companies_house_then_finder_then_store(ctx, tmp_path, monkeypatch):
    _load(ctx, tmp_path)
    ctx.settings.companies_house_key = "k"
    asked = []

    def handler(req):
        if req.url.host == "api.company-information.service.gov.uk":
            q = req.url.params["q"]
            asked.append(q)
            items = [{"title": q.upper() + " SERVICES LTD", "company_number": "09999999"}]
            return httpx.Response(200, json={"items": items + ([CH[q]] if q in CH else [])})
        return httpx.Response(404)
    mock(ctx, handler)
    seen = {}

    def fake_guess(client, ua, name, no=None, postcode=None, candidates_for=None, **kw):   # LEAD3: rolling pool
        seen.setdefault("items", []).append((name, no, postcode))
        seen["cands"] = candidates_for
        return Guess(f"https://{name.split()[0].lower()}.org.uk/", 1, 0.1, "names the firm", {}, "postcode")
    monkeypatch.setattr(guess, "guess", fake_guess)
    ids, stats = rsh.discover(ctx, Store(ctx), 20, budget_s=60)
    assert stats["added"] == 4 and stats["outside_area"] == 1 and stats["no_ch_match"] == 1
    assert stats["old_ch_record"] == 1
    firms = {r["company_no"]: r for r in ctx.db.all("SELECT * FROM firms WHERE source='rsh'")}
    assert set(firms) == {"IP23456R", "07000001", "02000002", None}               # society number kept as CH has it
    ev = json.loads(firms["IP23456R"]["corporate_evidence"])
    assert ev["rsh_no"] == "L4567" and ev["rsh_form"] == "Registered society" and ev["proof"] == "postcode"
    assert firms["IP23456R"]["keyword"] == "rsh:SE" and firms["IP23456R"]["segment"] == "core"
    assert firms["IP23456R"]["firm_type"] == "housing co-op"
    assert firms["02000002"]["firm_type"] == "housing association"
    st = {r["reg_no"]: r for r in ctx.db.all("SELECT * FROM rsh_providers")}
    assert st["C3321"]["state"] == "out" and st["C3321"]["area"] == "M"            # Manchester: not ours
    assert "not shown to be a corporate body" in st["A0999"]["result"]             # plain charity, no CH record
    assert st["L0777"]["state"] == "done" and st["L0777"]["area"] == "SE"     # old CH record still places it
    assert "IP00777R" not in firms                                                 # ... its number is never used
    assert st["L4567"]["firm_id"] and st["L4567"]["state"] == "done"
    assert seen["cands"] is rsh._org_first                                         # .org.uk tried first
    assert ctx.db.scalar("SELECT COUNT(*) FROM rsh_providers WHERE state='new'") == 0


def test_discover_skips_known_names_and_waits_without_ch_key(ctx, tmp_path, monkeypatch):
    _load(ctx, tmp_path, ROWS[:2])
    ctx.db.execute("INSERT INTO firms(name, domain, website, source, status) VALUES "
                   "('Hillside Homes Ltd', 'hillsidehomes.co.uk', 'https://hillsidehomes.co.uk/', 'forms_used', 'verified')")
    ctx.settings.companies_house_key = None
    ids, stats = rsh.discover(ctx, Store(ctx), 20, budget_s=60)
    st = {r["reg_no"]: r for r in ctx.db.all("SELECT * FROM rsh_providers")}
    assert "already a firm we know" in st["4811"]["result"]
    assert st["L4567"]["state"] == "new"                                           # tried again when CH is back


def test_society_without_an_address_needs_a_postcode_of_ours_on_its_site(ctx, tmp_path, monkeypatch):
    """Live 16 Dec: Companies House shows no address for registered societies / CIOs (77 of 77); the first run added
    5 such providers blindly and the checker rejected all 5 for area. Now their home page must show one of ours."""
    _load(ctx, tmp_path, ROWS[:1] + [["Westshire Housing Group Limited", "RS0001", "", "Non-profit",
                                      "Registered society"]])
    ctx.settings.companies_house_key = "k"
    recs = {"Everbrook Housing Co-operative Limited": {**CH["Everbrook Housing Co-operative Limited"], "address": {}},
            "Westshire Housing Group Limited": {"title": "WESTSHIRE HOUSING GROUP LIMITED", "company_number": "RS007350",
                                                "company_status": "active",
                                                "company_type": "registered-society-non-jurisdictional"}}
    mock(ctx, lambda req: httpx.Response(200, json={"items": [recs[req.url.params["q"]]]}))
    areas = {"EVERBROOK": ["SE"], "WESTSHIRE": ["EX", "PL"]}
    monkeypatch.setattr(guess, "guess", lambda client, ua, name, *a, **kw: Guess(
        f"https://{name.split()[0].lower()}.org.uk/", 1, 0.1, "names the firm", {"areas": areas[name.split()[0]]},
        "company_no"))
    ids, stats = rsh.discover(ctx, Store(ctx), 5, budget_s=60)
    f = ctx.db.one("SELECT * FROM firms WHERE source='rsh'")
    assert stats["no_address"] == 2 and stats["added"] == 1 and stats["no_address_out"] == 1
    assert f["keyword"] == "rsh:SE" and f["postcode"] is None and f["company_no"] == "IP23456R"
    st = ctx.db.one("SELECT * FROM rsh_providers WHERE reg_no='RS0001'")
    assert st["state"] == "out" and "shows no postcode of ours" in st["result"]


def test_companies_house_record_must_fit_the_regulators_form():
    llp = {"title": "CITIZEN HOUSING GROUP LLP", "company_number": "OC425143", "company_status": "active",
           "company_type": "llp"}
    assert rsh.pick_record([llp], "Citizen Housing Group Limited", "Registered society") == {}     # live 16 Dec
    assert rsh.pick_record([llp], "Citizen Housing Group Limited", "Limited liability partnership") == llp
    soc = {**llp, "company_number": "RS000001", "company_type": "registered-society-non-jurisdictional"}
    assert rsh.pick_record([llp, soc], "Citizen Housing Group Limited", "Registered society") == soc
    assert rsh.pick_record([llp], "Citizen Housing Group Limited", None) == llp


def test_org_uk_candidates_first():
    c = rsh._org_first("Peabody Trust")
    assert c[0] == "peabody.org.uk" and "peabodytrust.co.uk" in c
    assert "gcha.org.uk" in rsh._org_first("Gravesend Churches Housing Association")


# ---------------------------------------------------------------- numbers + statements
def test_society_numbers():
    assert norm_company_no("IP28120R") == "IP28120R" and norm_company_no("ip 2812 r") == "IP02812R"
    assert norm_company_no("08123456") == "08123456" and norm_company_no("RS007654") == "RS007654"
    assert corpname.society_number_on("IP28120R", "fca registration no. 28120r")
    assert corpname.society_number_on("IP28120R", "society number ip28120r")
    assert not corpname.society_number_on("IP28120R", "ref 128120r")
    html = "<p>Everbrook Housing Co-operative. FCA No. 23456R</p>"
    assert guess.proof_of(html, "EVERBROOK HOUSING CO-OPERATIVE LIMITED", "IP23456R", None) == "company_no"


def test_society_numbers_on_a_page():
    """Coordinator 16 Dec: the society's own registration number ties it to the official record."""
    from leadbot.checker.society import society_numbers as sn
    assert [n for n, _ in sn("Registered Society No. 12345R")] == ["IP12345R"]
    assert [n for n, _ in sn("Co-operative and Community Benefit Society 7654")] == ["RS007654", "IP07654R"]
    assert [n for n, _ in sn("FCA Reg. No: IP 28120R")] == ["IP28120R"]
    assert [n for n, _ in sn("Registered with the Financial Conduct Authority No. 23590R")] == ["IP23590R"]
    assert sn("A Charitable Community Benefit Society with Reg No. 17107R Registered Provider")[0][0] == "IP17107R"
    assert sn("registered under the Co-operative and Community Benefit Societies Act 2014") == []      # a year
    assert sn("Authorised by the FCA, FRN 612345") == [] and sn("FCA number 612345") == []          # not a society
    # a statement alone no longer proves anything (it must be the number, checked at Companies House)
    assert not SOCIETY_RE.search("We are a community benefit society")
    assert not SOCIETY_RE.search("Registered with the Financial Conduct Authority No. 23590R")


def test_coop_spellings_match():
    from leadbot.checker import rules
    assert rules.norm_name("EVERBROOK HOUSING CO-OPERATIVE LIMITED") == rules.norm_name("Everbrook Housing Cooperative Ltd")
    assert rules.norm_name("Copper Co Ltd") == "copper"
    assert corpname._named_on_site("Everbrook Housing Cooperative", "(c) 2026 everbrook housing co-operative ltd")
    assert rsh.pick_record([{"title": "EVERBROOK HOUSING CO-OPERATIVE LIMITED", "company_status": "active"}],
                           "Everbrook Housing Cooperative")


def test_regulator_numbers_on_a_page():
    assert rsh.numbers_on("Registered with the Regulator of Social Housing number L4567. Founded 2014.")[0][0] == "L4567"
    assert [n for n, _ in rsh.numbers_on("Registered Provider No. 4811 and since 2014")] == ["4811"]
    assert rsh.numbers_on("Homes England (registered no. LH 0123)")[0][0] == "LH0123"
    # live footers (diag 20261216-rsh-f): GCHA and CDS Co-operatives
    assert rsh.numbers_on("Registered with The Homes and Community Agency No. LH 0870. Copyright 2021")[0][0] == "LH0870"
    cds = ("A Charitable Community Benefit Society with Reg No. 17107R Registered Provider of Social Housing Reg No "
           "LH0170 VAT No: 372 5329 48")
    assert rsh.numbers_on(cds)[0][0] == "LH0170"
    assert rsh.numbers_on("Since 2014 we have been a registered provider of social housing") == []


def test_hard_proof_takes_the_society_number(ctx):
    firm = {"company_no": "IP23456R", "postcode": None, "name": "Everbrook Housing Co-operative",
            "corporate_evidence": None}
    st = SimpleNamespace(text="Everbrook Housing Co-operative Ltd, FCA registered society no. 23456R", scan="")
    assert corpname.hard_proof(ctx, firm, st) == "society number on the site"
    assert "rsh" in corpname.REGISTER_SOURCES


def test_rsh_proof_needs_the_number_the_name_and_a_corporate_form(ctx, tmp_path):
    _load(ctx, tmp_path)
    firm = {"id": 999, "name": "Everbrook Housing Co-op"}
    ok = SimpleNamespace(text="Everbrook Housing Co-operative. Registered with the Regulator of Social Housing, "
                              "number L4567.", scan="")
    res = rsh.rsh_proof(ctx, firm, ok)
    assert res["company_type"] == "registered-society" and res["evidence"]["rsh_no"] == "L4567"
    other = SimpleNamespace(text="We manage homes for a partner (Regulator of Social Housing number L4567).", scan="")
    assert rsh.rsh_proof(ctx, {"id": 5, "name": "Acme Lettings"}, other) is None   # another provider's number
    near = SimpleNamespace(text="Everbrook Homes. Regulator of Social Housing number L4567.", scan="")
    assert rsh.rsh_proof(ctx, {"id": 7, "name": "Everbrook Homes"}, near) is None  # not the exact name
    alms = SimpleNamespace(text="Dulwich Almshouse Charity - Regulator of Social Housing registration A0999", scan="")
    assert rsh.rsh_proof(ctx, {"id": 6, "name": "Dulwich Almshouse Charity"}, alms) is None   # plain charity


# ---------------------------------------------------------------- through the whole checker
def ha_home(footer, name="Everbrook Housing Co-operative"):
    return f"""<html><head><title>{name} | Homes in Lewisham</title>
<meta name="description" content="A fully mutual housing co-operative providing affordable homes in Lewisham."></head>
<body><nav><a href="/about-us">About us</a> <a href="/contact-us">Contact</a></nav>
<h1>{name}</h1>
<p>We are a housing co-op managing 120 homes for our members and tenants in Lewisham.</p>
<p>Our housing co-op looks after its homes with a maintenance team; report a repair any time.</p>
<footer><p>Office: 12 Brook Road, London SE13 5AA.</p><p>Tel: <a href="tel:02071234567">020 7123 4567</a></p>
<p>{footer}</p></footer></body></html>"""


CONTACT = """<html><body><h2>Contact us</h2><p>Write to us below.</p>
<form action="/send" method="post"><input name="name"><textarea name="message"></textarea><button>Send</button></form>
</body></html>"""
ABOUT = "<html><body><h2>About us</h2><p>Founded in 1979, our housing co-op has 120 homes across Lewisham.</p></body></html>"
DOM = "everbrook.org.uk"


def ha_site(web, footer, dom=DOM, **kw):  # noqa: F811
    web["sites"][dom] = {"/": ha_home(footer, **kw), "/about-us": ABOUT, "/contact-us": CONTACT}
    web["search"] = []                                       # Companies House: no exact name match


SOC = {"company_number": "IP23456R", "company_name": "EVERBROOK HOUSING CO-OPERATIVE LIMITED", "company_status": "active",
       "type": "registered-society-non-jurisdictional"}          # Companies House holds no address for societies


def test_checker_society_number_checked_at_companies_house(ctx, web):  # noqa: F811
    ha_site(web, "Everbrook Housing Co-operative Limited is registered with the Financial Conduct Authority No. 23456R.")
    web["ch"]["IP23456R"] = SOC
    fid = add(ctx, name="Everbrook Housing Co-operative", dom=DOM)
    assert check_firm(ctx, fid) == "verified", row(ctx, fid)["reject_reason"]
    f = row(ctx, fid)
    assert (f["company_type"], f["company_no"], f["is_corporate"]) == ("registered-society-non-jurisdictional",
                                                                        "IP23456R", 1)
    assert event(ctx, fid, "verified")["corporate_evidence"]["society_no"] == "IP23456R"


def test_checker_society_number_of_another_body_is_not_proof(ctx, web):  # noqa: F811
    """Fails on the B11 code (it took the FCA number as a statement without asking whose number it is)."""
    ha_site(web, "Everbrook Housing Co-operative Limited is registered with the Financial Conduct Authority No. 23456R.")
    web["ch"]["IP23456R"] = {**SOC, "company_name": "SOMEWHERE ELSE HOUSING SOCIETY LIMITED"}
    fid = add(ctx, name="Everbrook Housing Co-operative", dom=DOM)
    assert check_firm(ctx, fid) == "rejected" and row(ctx, fid)["reject_reason"].startswith(NOT_CORPORATE)


def test_checker_society_without_a_number_stays_not_confirmed(ctx, web):  # noqa: F811
    ha_site(web, "(c) 2026 Everbrook Housing Co-operative. All rights reserved.")
    web["ch"]["IP23456R"] = SOC
    fid = add(ctx, name="Everbrook Housing Co-operative", dom=DOM)
    assert check_firm(ctx, fid) == "rejected" and row(ctx, fid)["reject_reason"].startswith(NOT_CORPORATE)


def test_checker_cio_with_charity_number_only_when_the_list_says_registered_provider(ctx, web, tmp_path):  # noqa: F811
    """Fails on old code: a CIO showing only its charity number was 'not confirmed corporate'."""
    _load(ctx, tmp_path)
    ha_site(web, "Fenwick Community Homes. Registered charity no. 1123456.", dom="fenwickhomes.org.uk",
            name="Fenwick Community Homes")
    fid = add(ctx, name="Fenwick Community Homes", dom="fenwickhomes.org.uk")
    assert check_firm(ctx, fid) == "verified", row(ctx, fid)["reject_reason"]
    assert row(ctx, fid)["company_type"] == "charitable-incorporated-organisation"
    ha_site(web, "Hollyhock Homes. Registered charity no. 1123457.", dom="hollyhock.org.uk", name="Hollyhock Homes")
    other = add(ctx, name="Hollyhock Homes", dom="hollyhock.org.uk")             # not on the regulator's list
    assert check_firm(ctx, other) == "rejected" and row(ctx, other)["reject_reason"].startswith(NOT_CORPORATE)


def test_checker_regulator_number_with_the_list_is_corporate(ctx, web, tmp_path):  # noqa: F811
    _load(ctx, tmp_path)
    ha_site(web, "Registered with the Regulator of Social Housing, number L4567.")
    fid = add(ctx, name="Everbrook Housing Co-operative", dom=DOM)
    assert check_firm(ctx, fid) == "verified", row(ctx, fid)["reject_reason"]
    f = row(ctx, fid)
    assert f["company_type"] == "registered-society" and f["is_corporate"] == 1
    assert event(ctx, fid, "verified")["corporate_evidence"]["rsh_no"] == "L4567"


def test_checker_plain_charity_stays_not_proven(ctx, web, tmp_path):  # noqa: F811
    _load(ctx, tmp_path)
    ha_site(web, "Registered with the Regulator of Social Housing, number A0999. Registered charity no. 212345.",
            dom="dulwichalmshouse.org.uk", name="Dulwich Almshouse Charity")
    fid = add(ctx, name="Dulwich Almshouse Charity", dom="dulwichalmshouse.org.uk")
    assert check_firm(ctx, fid) == "rejected" and row(ctx, fid)["reject_reason"].startswith(NOT_CORPORATE)


# ---------------------------------------------------------------- measuring + wiring
def test_measure_counts_without_network(ctx, tmp_path):
    p = tmp_path / "l.xlsx"
    p.write_bytes(xlsx())
    recs, stats = rsh.read_list(p)
    before = rsh.measure(ctx, ctx.db, recs, stats, ch=0)       # the test database holds Ray's real history too
    ctx.db.execute("INSERT INTO firms(name, domain, website, source, status) VALUES "
                   "('Northgate Housing Trust (NHT)', 'nht.org.uk', 'https://nht.org.uk/', 'forms_used', 'rejected')")
    ctx.db.execute("INSERT INTO contact_history(domain, firm_name, channel, contacted_on, source) VALUES "
                   "('fenwick.org.uk', 'Fenwick Community Homes', 'form', '2026-12-10', 'forms_used:sent')")
    out = rsh.measure(ctx, ctx.db, recs, stats, ch=0)
    assert out["list"]["kept"] == 6 and out["corporate_by_form"] == 5 and out["designation"]["Non-profit"] == 5
    assert out["already_in_firms"].get("exact", 0) == before["already_in_firms"].get("exact", 0) + 1
    assert out["in_contact_history"] == before["in_contact_history"] + 1
    assert out["new_to_us"] == before["new_to_us"] - 2
    ctx.db.execute("UPDATE firms SET reject_reason='not confirmed corporate (PECR)' WHERE domain='nht.org.uk'")
    again = rsh.measure(ctx, ctx.db, recs, stats, ch=0)
    assert again["rejected_not_confirmed_corporate"] == before["rejected_not_confirmed_corporate"] + 1
    assert any("Northgate Housing Trust [LH0123, Charitable company]" == e for e in again["examples_pecr_rejected"])


def test_source_wiring():
    import importlib.util
    import sys
    from pathlib import Path
    from leadbot.finder import priority
    import leadbot.main as m
    assert priority.SOURCE_BASE["rsh"] > 0
    assert any(j.name == "rsh" and j.lane == "find" for j in m.jobs())
    spec = importlib.util.spec_from_file_location("upd_core_rsh", Path(__file__).parents[1] / "deploy/updater/core.py")
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core_rsh"] = core
    spec.loader.exec_module(core)
    assert core.parse_request("leadbot finder.rsh --measure --ch 200\n")
    assert core.parse_request("leadbot finder.rsh --report\n")
    with pytest.raises(core.RequestRejected):
        core.parse_request("leadbot finder.rsh --measure --ch 999\n")


def test_yield_report_measures_the_source(ctx):
    from leadbot.finder import quota
    ctx.db.execute("INSERT INTO firms(name, domain, website, source, status, created_at) VALUES "
                   "('X HA', 'xha.org.uk', 'https://xha.org.uk/', 'rsh', 'rejected', datetime('now'))")
    assert "source:rsh" in quota.measure(ctx, 7)


# ---------------------------------------------------------------- once-over for providers rejected before B11
def test_housing_providers_rejected_before_b11_are_checked_once_more(ctx, tmp_path, monkeypatch):
    """Coordinator 16 Dec: housing associations / co-ops / almshouses rejected 'not confirmed corporate' before the
    B11 checker fix (live 06:13 UTC) go back to the checker once - same LOOSENED mechanism (best first, caps),
    logged with what they were, reversible for firms nobody has contacted since."""
    from datetime import datetime
    from leadbot import supply as S
    from leadbot.context import UK
    ctx.now = lambda: datetime(2026, 12, 16, 9, 0, tzinfo=UK)
    # this entry's own scope; BLOCKB's 'pecr_all_16dec' (every PECR reject once) has its own tests
    monkeypatch.setattr(S, "LOOSENED", tuple(x for x in S.LOOSENED if x["name"] != "pecr_all_16dec"))

    def put(name, reason="not confirmed corporate (PECR)", checked="2026-12-15 21:06:43", score=1.0, ftype=None,
            source="forms_used"):
        ctx.db.execute("INSERT INTO firms(name, domain, website, source, status, reject_reason, checked_at, score, "
                       "firm_type) VALUES (?,?,?,?,?,?,?,?,?)",
                       (name, name.lower().replace(" ", "") + ".org.uk", "https://x.org.uk/", source, "rejected",
                        reason, checked, score, ftype))
        return ctx.db.scalar("SELECT MAX(id) FROM firms")
    inn = put("Innisfree Housing Association", score=2.0)
    coop = put("Everbrook Housing Co-operative")
    alms = put("Dulwich Almshouse Charity", score=0.5)
    later = put("Late Housing Association", checked="2026-12-16 07:00:00")          # judged by the new rules already
    agent = put("Acme Lettings Ltd", checked="2026-12-15 21:00:00", source="ch_bulk")   # not a housing provider
    other = put("Old Housing Trust", reason="no target segment fit (site doesn't show a target type)")
    reg = put("EXECUTIVE HOUSING LIMITED", source="companies_house", score=3.0)    # register company: fix n/a
    listed = put("Fenwick Community Homes", score=0.1)                             # no housing word: on the list
    e = next(x for x in S.LOOSENED if x["name"] == "housing_providers_16dec")
    assert [r["id"] for r in S.loosened_candidates(ctx, e, 50)] == [inn, coop, alms]       # best score first
    _load(ctx, tmp_path)                                                           # the RSH list is loaded
    assert [r["id"] for r in S.loosened_candidates(ctx, e, 50)] == [inn, coop, alms, listed]
    assert [r["id"] for r in S.loosened_candidates(ctx, e, 2)] == [inn, coop]
    assert S.recheck_loosened(ctx, limit=50) >= 4
    st = {r["id"]: r["status"] for r in ctx.db.all("SELECT id, status FROM firms")}
    assert (st[inn], st[coop], st[alms], st[listed], st[later], st[agent], st[other], st[reg]) == (
        "found", "found", "found", "found", "rejected", "rejected", "rejected", "rejected")
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='loosened_recheck' AND firm_id=?", (inn,)))
    assert ev == {"entry": "housing_providers_16dec", "was_status": "rejected",
                  "was_reason": "not confirmed corporate (PECR)", "was_checked_at": "2026-12-15 21:06:43"}
    ctx.db.execute("UPDATE firms SET status='rejected' WHERE id IN (?,?,?,?)", (inn, coop, alms, listed))
    assert S.loosened_candidates(ctx, e, 50) == [] and S.recheck_loosened(ctx, limit=50) == 0   # once per firm
    # reversible: a firm contacted since stays, the others go back to their old reason
    ctx.db.execute("UPDATE firms SET status='verified', reject_reason=NULL WHERE id IN (?,?)", (inn, coop))
    ctx.db.execute("INSERT INTO messages(firm_id, channel, kind, body, status, created_at) VALUES "
                   "(?, 'form', 'first', 'x', 'sent', datetime('now', '+1 minute'))", (inn,))
    dry = S.undo_loosened(ctx, "housing_providers_16dec")
    assert dry == {"found": 4, "restored": 0, "kept_engaged": 1}
    done = S.undo_loosened(ctx, "housing_providers_16dec", apply=True)
    assert done["restored"] == 1 and done["already_rejected"] == 2 and done["kept_engaged"] == 1
    f = {r["id"]: (r["status"], r["reject_reason"]) for r in ctx.db.all("SELECT * FROM firms")}
    assert f[inn][0] == "verified" and f[coop] == ("rejected", "not confirmed corporate (PECR)")


def test_supply_loosened_list_is_allowlisted_read_only():
    import importlib.util
    import sys
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("upd_core_rsh2", Path(__file__).parents[1] / "deploy/updater/core.py")
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core_rsh2"] = core
    spec.loader.exec_module(core)
    assert core.parse_request("leadbot supply --loosened\n")
    for bad in ("leadbot supply --undo-loosened housing_providers_16dec --apply", "leadbot supply --apply"):
        with pytest.raises(core.RequestRejected):
            core.parse_request(bad)


def test_job_runs_every_2h_until_the_list_is_loaded_and_drained(ctx, tmp_path):
    """Live 16 Dec: the job's 03:54 run happened while it was still switched off, so the first real run would have
    waited 12 h. While the list was never loaded or rows wait for a lookup it is due again after 2 h."""
    from datetime import datetime, timedelta, timezone
    import leadbot.main as m
    job = next(j for j in m.jobs() if j.name == "rsh")
    now = datetime(2026, 12, 16, 7, 30, tzinfo=timezone.utc)
    ctx.now = lambda: now
    ctx.db.kv_set("job_last:rsh", (now - timedelta(hours=3, minutes=36)).isoformat())
    assert rsh.pending(ctx) and job.due(ctx)                                      # never loaded: due
    _load(ctx, tmp_path)
    assert rsh.pending(ctx) and job.due(ctx)                                      # rows waiting: due
    ctx.db.execute("UPDATE rsh_providers SET state='done'")
    assert not rsh.pending(ctx) and not job.due(ctx)                              # drained: back to every 12 h
    ctx.db.kv_set("job_last:rsh", (now - timedelta(hours=1)).isoformat())
    ctx.db.execute("UPDATE rsh_providers SET state='new'")
    assert not job.due(ctx)                                                       # never more often than 2 h


def test_society_proof_dry_run_tool(ctx, tmp_path, capsys):
    """The read-only measure on the crawl cache (diag): which housing rejects the number proof would confirm."""
    import hashlib
    import importlib.util
    import sys
    from pathlib import Path
    from leadbot.checker import society
    from leadbot.http import Page
    _load(ctx, tmp_path)
    ctx.db.execute("INSERT INTO firms(name, domain, website, source, status, reject_reason) VALUES "
                   "('Everbrook Housing Co-operative', 'everbrook.org.uk', 'https://everbrook.org.uk/', 'forms_used', "
                   "'rejected', 'not confirmed corporate (PECR)'), ('Acme Lettings', 'acme.co.uk', 'https://acme.co.uk/', "
                   "'forms_used', 'rejected', 'not confirmed corporate (PECR)')")
    assert [r["name"] for r in society.housing_rejects(ctx.db, 10)] == ["Everbrook Housing Co-operative"]
    cache = tmp_path / "cache"
    cache.mkdir()
    html = ha_home("Registered with the Regulator of Social Housing, number L4567.")
    for url in ("https://everbrook.org.uk/", "https://everbrook.org.uk"):
        p = cache / (hashlib.sha256(url.encode()).hexdigest() + ".json")
        p.write_text(json.dumps(Page(url, url, 200, html).__dict__))
    db_path = ctx.settings.db_path if hasattr(ctx.settings, "db_path") else None
    if db_path is None:
        pytest.skip("no db path on this test context")
    ctx.db.conn.commit()
    assert society.main(["--housing", "--db", str(db_path), "--cache", str(cache), "--ch-max", "0"]) == 0
    out = capsys.readouterr().out
    assert "CONFIRMED: regulator registration number on the site (registered-society)" in out
    assert "1 of 1 would be confirmed" in out
    spec = importlib.util.spec_from_file_location("upd_core_soc", Path(__file__).parents[1] / "deploy/updater/core.py")
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core_soc"] = core
    spec.loader.exec_module(core)
    assert core.parse_request("leadbot checker.society --housing --limit 60 --ch-max 60\n")
