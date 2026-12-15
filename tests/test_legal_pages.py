"""Agent 13 (15 Dec): corporate (PECR) proof from the firm's own privacy / terms / complaints / cookie pages, when
the usual pages show nothing. Ray's rule is unchanged: the firm's own Ltd / LLP / PLC or company number, active at
Companies House, and tied to the firm (never a deposit scheme's or a web designer's company). Offline."""
import json
import sys

import httpx
import pytest

import leadbot.forms.captcha  # noqa: F401  (site.py needs it; the fixture stubs the leadbot.forms package)
from leadbot.checker import apis, check_firm, fixflags, legal
from leadbot.checker.check import NOT_CORPORATE
from leadbot.checker.site import Site, SitePage, fetch_legal, legal_links
from leadbot.http import PoliteFetcher

DOM = "brambleblocks.co.uk"
NAME = "Bramble Block Management"


def home(links=('<a href="/privacy-policy">Privacy policy</a>', '<a href="/complaints-procedure">Complaints</a>',
                '<a href="/cookies">Cookies</a>')):
    return f"""<html><head><title>{NAME} | Block managers in Hackney</title>
<meta name="description" content="Independent block management and RTM managing agent in East London."></head>
<body><nav><a href="/about-us">About us</a> <a href="/contact-us">Contact</a></nav>
<h1>Block management for leaseholders</h1>
<p>We look after residents' management companies across Hackney and Islington.</p>
<p>Founded in 1998, we now manage <b>140 blocks</b> across Hackney, Islington and Haringey.</p>
<footer><p>Office: 10 Mare Street, London E8 1AA.</p><p>Tel: <a href="tel:02071234567">020 7123 4567</a></p>
<p>{' | '.join(links)}</p></footer></body></html>"""


CONTACT = """<html><body><h2>Contact us</h2><p>Write to us below.</p>
<form action="/send" method="post"><input name="name"><textarea name="message"></textarea><button>Send</button></form>
</body></html>"""
ABOUT = "<html><body><h2>About us</h2><p>Our team of 12 property managers handles service charges.</p></body></html>"
TRADING = (f"<html><body><h1>Privacy policy</h1><p>{NAME} is a trading name of Hollins Property Services Limited, "
           "registered in England and Wales with company number 09876543.</p>"
           "<p>We use Mailchimp, operated by The Rocket Science Group LLC, to send newsletters.</p></body></html>")
TDS_ALONE = ("<html><body><h1>Complaints procedure</h1><p>Deposits are protected by The Dispute Service Ltd, company "
             "number 04419809.</p></body></html>")
TDS_WITH_FIRM = (f"<html><body><h1>Complaints procedure</h1><p>{NAME} protects deposits with The Dispute Service Ltd, "
                 "company number 04419809.</p></body></html>")
HOLLINS = {"company_name": "HOLLINS PROPERTY SERVICES LIMITED", "company_number": "09876543",
           "company_status": "active", "type": "ltd", "registered_office_address": {"postal_code": "E8 1AA"}}
TDS = {"company_name": "THE DISPUTE SERVICE LIMITED", "company_number": "04419809", "company_status": "active",
       "type": "private-limited-guarant-nsc", "registered_office_address": {"postal_code": "HP1 1AA"}}


@pytest.fixture
def web(ctx, tmp_path, monkeypatch):
    state = {"sites": {}, "ch": {}, "search": [], "calls": []}

    def handler(req):
        host, path = req.url.host, req.url.path
        state["calls"].append(str(req.url))
        if host == "api.company-information.service.gov.uk":
            if path.startswith("/company/"):
                d = state["ch"].get(path.rsplit("/", 1)[1])
                return httpx.Response(200, json=d) if d else httpx.Response(404, json={})
            return httpx.Response(200, json={"items": state["search"]})
        pages = state["sites"].get(host.removeprefix("www."), {})
        return httpx.Response(200, html=pages[path]) if path in pages else httpx.Response(404, text="nope")

    ctx.fetcher = PoliteFetcher(tmp_path / "cache", per_host_delay=0,
                                client=httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True))
    ctx.settings.companies_house_key = "chkey"
    ctx.settings.millionverifier_key = None
    monkeypatch.setattr(apis, "mx_lookup", lambda d: True)
    monkeypatch.setitem(sys.modules, "leadbot.forms", None)      # no Playwright in unit tests
    return state


def site(web, **extra):
    web["sites"][DOM] = {"/": home(), "/about-us": ABOUT, "/contact-us": CONTACT, **extra}


def add(ctx, **kw):
    cols = {"name": NAME, "domain": DOM, "website": f"https://{DOM}/", "source": "test", **kw}
    return ctx.db.insert(f"INSERT INTO firms({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", list(cols.values()))


def row(ctx, fid):
    return ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))


def event(ctx, fid, typ):
    r = ctx.db.one("SELECT data FROM events WHERE firm_id=? AND type=? ORDER BY id DESC LIMIT 1", (fid, typ))
    return json.loads(r["data"]) if r else {}


def legal_calls(web):
    return [c for c in web["calls"] if any(p in c for p in ("/privacy", "/terms", "/complaints", "/cookie", "/legal"))]


def test_trading_name_and_number_on_the_privacy_page(ctx, web):
    site(web, **{"/privacy-policy": TRADING, "/complaints-procedure": TDS_ALONE})
    web["ch"] = {"09876543": HOLLINS, "04419809": TDS}
    fid = add(ctx)
    assert check_firm(ctx, fid) == "verified"
    f = row(ctx, fid)
    assert (f["company_no"], f["company_type"], f["is_corporate"], f["channel"]) == ("09876543", "ltd", 1, "form")
    ev = event(ctx, fid, "verified")
    assert ev["corporate_via"] == "legal_page"
    assert ev["corporate_evidence"]["legal_page"] == f"https://{DOM}/privacy-policy"
    assert "trading name" in ev["corporate_evidence"]["match"]
    # the deposit scheme's number in a piece that doesn't name the firm is never even looked up
    assert not any("04419809" in c for c in web["calls"])


def test_another_company_on_a_legal_page_proves_nothing(ctx, web):
    site(web, **{"/privacy-policy": "<html><body><p>We respect your privacy.</p></body></html>",
                 "/complaints-procedure": TDS_WITH_FIRM})
    web["ch"] = {"04419809": TDS}
    fid = add(ctx)
    assert check_firm(ctx, fid) == "rejected"
    assert row(ctx, fid)["reject_reason"].startswith(NOT_CORPORATE)
    assert event(ctx, fid, "rejected")["legal_pages"]           # it did look


def test_own_name_with_ltd_on_the_privacy_page(ctx, web):
    site(web, **{"/privacy-policy": f"<html><body><p>{NAME} Ltd is the data controller for this website.</p>"
                                    "</body></html>"})
    # registered elsewhere, so the usual name check (name + postcode on the site) can't prove it
    web["search"] = [{"title": "BRAMBLE BLOCK MANAGEMENT LTD", "company_number": "11223344", "company_status": "active",
                      "company_type": "ltd", "address": {"postal_code": "N1 9ZZ"}}]
    fid = add(ctx)
    assert check_firm(ctx, fid) == "verified"
    f = row(ctx, fid)
    assert f["company_no"] == "11223344"
    assert event(ctx, fid, "verified")["corporate_evidence"]["match"].startswith("the firm's own name")


def test_this_website_is_operated_by(ctx, web):
    site(web, **{"/privacy-policy": "<html><body><p>This website is operated by Hollins Property Services Limited "
                                    "(company no. 09876543).</p></body></html>"})
    web["ch"] = {"09876543": HOLLINS}
    fid = add(ctx)
    assert check_firm(ctx, fid) == "verified" and row(ctx, fid)["company_no"] == "09876543"


@pytest.mark.parametrize("status", ["dissolved", "liquidation"])
def test_company_not_active_is_still_rejected(ctx, web, status):
    site(web, **{"/privacy-policy": TRADING})
    web["ch"] = {"09876543": {**HOLLINS, "company_status": status}}
    fid = add(ctx)
    assert check_firm(ctx, fid) == "rejected" and row(ctx, fid)["reject_reason"].startswith(NOT_CORPORATE)


def test_sole_trader_named_on_a_legal_page(ctx, web):
    site(web, **{"/privacy-policy": f"<html><body><p>{NAME} is a sole trader run by its owner.</p></body></html>"})
    fid = add(ctx)
    assert check_firm(ctx, fid) == "rejected"
    assert row(ctx, fid)["reject_reason"] == "sole trader / ordinary partnership (PECR)"


def test_at_most_three_fetches_and_robots_respected(ctx, web):
    links = [f'<a href="/{p}">{p}</a>' for p in ("privacy-policy", "terms", "complaints-procedure", "cookies",
                                                  "legal-notice")]
    web["sites"][DOM] = {"/": home(links), "/about-us": ABOUT, "/contact-us": CONTACT,
                         "/robots.txt": "User-agent: *\nDisallow: /privacy-policy\n",
                         "/privacy-policy": TRADING}
    web["ch"] = {"09876543": HOLLINS}
    fid = add(ctx)
    assert check_firm(ctx, fid) == "rejected"                     # the only proof is behind robots.txt
    tried = event(ctx, fid, "rejected")["legal_pages"]
    assert len(tried) == 3
    assert not any(c.endswith("/privacy-policy") for c in web["calls"])        # never fetched
    assert len([c for c in legal_calls(web) if "robots" not in c]) <= 2


def test_switch_off_means_no_legal_fetch(ctx, web, monkeypatch):
    monkeypatch.setitem(fixflags.ON, "legal_pages", False)
    site(web, **{"/privacy-policy": TRADING})
    web["ch"] = {"09876543": HOLLINS}
    fid = add(ctx)
    assert check_firm(ctx, fid) == "rejected"
    assert not legal_calls(web)


def test_rescuable_reasons():
    assert legal.rescuable(NOT_CORPORATE)
    assert legal.rescuable(NOT_CORPORATE + ": several Companies House matches")
    assert legal.rescuable(NOT_CORPORATE + ": Companies House 01234567 is dissolved ltd")
    assert not legal.rescuable(NOT_CORPORATE + ": Companies House HTTP 500, retry later")
    assert not legal.rescuable(NOT_CORPORATE + ": no Companies House key")
    assert not legal.rescuable("sole trader / ordinary partnership (PECR)")
    assert not legal.rescuable("no verifiable fact")


def test_tie_rules():
    firm = {"name": NAME, "company_no": None}
    s = Site(domain=DOM, domains={DOM})
    t = legal.tie
    assert t(firm, s, "Hollins Property Services Limited", None,
             f"{NAME} is a trading name of Hollins Property Services Limited") is not None
    assert t(firm, s, "Hollins Property Services Limited", None,
             f"Hollins Property Services Ltd t/a {NAME}, registered in England") is not None
    assert t(firm, s, "Hollins Property Services Limited", None,
             'Hollins Property Services Limited ("we", "us") respects your privacy') is not None
    assert t(firm, s, "Hollins Property Services Limited", None,
             "The data controller is Hollins Property Services Limited") is not None
    assert t(firm, s, "Bramble Lettings Limited", None, "anything") is not None       # carries the firm's own name
    # third parties, even in a sentence that names the firm
    assert t(firm, s, "The Dispute Service Limited", None,
             f"{NAME} protects deposits with The Dispute Service Ltd, company number 04419809") is None
    assert t(firm, s, "Client Money Protect Limited", None,
             f"{NAME} is a member of a scheme. Client money is protected by Client Money Protect Limited") is None
    assert t(firm, s, "Pixel Studio Ltd", None, f"{NAME} website designed by Pixel Studio Ltd") is None
    # the register already gave this firm's number
    assert t({"name": NAME, "company_no": "09876543"}, s, "Hollins Property Services Limited", "9876543", "x")


def test_legal_links_best_first_same_site_no_pdf():
    html = ('<a href="/cookie-policy">Cookies</a><a href="/privacy">Privacy</a><a href="/files/cmp.pdf">CMP</a>'
            '<a href="https://www.tpos.co.uk/complaints">TPO</a><a href="/complaints">Complaints</a>'
            '<a href="/terms-of-business">Terms</a>')
    got = legal_links(html, f"https://{DOM}/", {DOM})
    assert got == [f"https://{DOM}/privacy", f"https://{DOM}/terms-of-business", f"https://{DOM}/complaints",
                   f"https://{DOM}/cookie-policy"]


def test_fetch_legal_never_more_than_three(tmp_path):
    calls = []

    def handler(req):
        calls.append(req.url.path)
        return httpx.Response(200, html="<p>x</p>")
    f = PoliteFetcher(tmp_path, per_host_delay=0, client=httpx.Client(transport=httpx.MockTransport(handler)))
    s = Site(domain=DOM, domains={DOM})
    s.pages.append(SitePage(url=f"https://{DOM}/", kind="home", text="", blocks=[]))
    s.legal_links = [f"https://{DOM}/{p}" for p in ("a-privacy", "b-terms", "c-complaints", "d-cookies")]
    pages, tried = fetch_legal(f, s, most=10)
    assert len(tried) == 3 and len(pages) == 3
    assert len([c for c in calls if c != "/robots.txt"]) == 3
