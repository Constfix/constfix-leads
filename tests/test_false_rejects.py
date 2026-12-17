"""False rejects (agent 12, 15 Dec: 1002 of 1456 checked firms rejected in 3 h; top reasons PECR 319, segment 163,
fact 73, area 21). Each fix is shown on a realistic page: rejected with the old code (fixflags off), form-ready with
it on. The 'still rejected' cases pin Ray's rules: corporate subscribers only, real facts only."""
import json
import sys

import pytest

from leadbot.checker import check_firm, corpname, fixflags, rules
from leadbot.checker.site import Site, SitePage, _parse, company_numbers, fact_pages
from leadbot.tools import reject_sample
from leadbot.tools.reject_sample import flags


@pytest.fixture(autouse=True)
def _no_fact_fallback(monkeypatch):
    """These tests probe the fact picker through the 'no verifiable fact' reject. Agent 13's fact fallback (limits
    contact_rules.fact_fallback, tests/test_fact_fallback.py) would verify those firms with the no-fact wording."""
    monkeypatch.setattr(rules, "fact_fallback_on", lambda ctx: False)
from tests.test_checker import add_firm, firm, web  # noqa: F401

FORM = ("<h2>Contact us</h2><form action='/send' method='post'><input name='name'><input name='email'>"
        "<textarea name='message'></textarea><button>Send</button></form>")
ABOUT_OK = "<h2>About</h2><p>Founded in 1998, we now manage 140 blocks across Hackney, Islington and Haringey.</p>"


def site_pages(title, body, footer="<p>London E8 1AA</p>", about=ABOUT_OK, extra=None):
    home = (f"<html><head><title>{title}</title></head><body><nav><a href='/about-us'>About</a> "
            f"<a href='/contact-us'>Contact</a></nav>{body}<footer>{footer}</footer></body></html>")
    pages = {"/": home, "/contact-us": f"<html><body>{FORM}</body></html>",
             "/about-us": f"<html><body>{about}</body></html>"}
    pages.update(extra or {})
    return pages


def ch_item(name, number, status="active", pc="E8 1AA", type_="ltd"):
    return {"company_name": name, "title": name, "company_number": number, "company_status": status,
            "company_type": type_, "type": type_, "registered_office_address": {"postal_code": pc},
            "address": {"postal_code": pc}}


def run(ctx, web, fid, on):
    with flags(on):
        ctx.db.execute("UPDATE firms SET status='found', reject_reason=NULL WHERE id=?", (fid,))
        st = check_firm(ctx, fid)
    return st, firm(ctx, fid)


BLOCK = "<h1>Block management in Hackney</h1><p>Independent block management and managing agents for leaseholders.</p>"
# no place names anywhere: the area can only come from a postcode
BLOCK_NOWHERE = "<h1>Block management</h1><p>Independent block management and managing agents for leaseholders.</p>"
ABOUT_NOWHERE = "<h2>About</h2><p>Founded in 1998, we now manage 140 blocks for leaseholders and freeholders.</p>"
GLUED_PC = ("<p>Acme Blk Ltd. Company No. 08666666.</p><p><span>Unit 4</span><span>SE1 7PB</span><span>Tel</span></p>")


# ------------------------------------------------------------------ company numbers
@pytest.mark.parametrize("footer,expected", [
    ("Registered in England and Wales: 08123456", "08123456"),
    ("Registered in England & Wales 08123456", "08123456"),
    ("Registered in England and Wales with company number 08123456", "08123456"),
    ("Registered in England & Wales under number 8123456", "08123456"),
    ("Co. No. 08123456", "08123456"),
    ("Company Number - 08123456", "08123456"),
    ("CRN: 08123456", "08123456"),
    ("Registered in Scotland SC123456", "SC123456"),
    ("Client money protection by Propertymark. Registered in England No. 08123456", "08123456"),
    ("Registered in England No. 08123456", "08123456"),                 # the old wording still works
    ("Company Registration Number: OC123456", "OC123456"),
])
def test_company_number_wordings(footer, expected):
    assert [n for n, _ in company_numbers(footer)] == [expected]


@pytest.mark.parametrize("footer", [
    "VAT Registration No. 123456789", "VAT Reg No: 812345678", "Charity Registration Number 1123456",
    "FCA registration number 123456", "ICO Registration No. 12345678", "Registered in England and Wales since 1998",
    "Registered in England and Wales. Registered office: 12 High Street", "Tel 020 7946 0000",
    "Propertymark Membership Number 12345678",
])
def test_not_company_numbers(footer):
    assert company_numbers(footer) == []


def test_glued_footer_number_and_postcode_found():
    html = ("<footer><span>Acme Lettings Ltd</span><span>Registered in England No. 08123456</span><span>VAT No. 987654321"
            "</span><span>12 High St</span><span>SE1 7PB</span><span>Tel</span></footer>")
    for on, nos, pcs in ((set(), [], []), (None, ["08123456"], ["SE1 7PB"])):
        with flags(on):
            s = Site(domain="x.co.uk", domains={"x.co.uk"})
            _parse(s, "https://x.co.uk/", f"<html><body>{html}</body></html>", "home")
            assert [n for n, *_ in s.company_numbers] == nos and sorted(s.postcodes) == pcs


# ------------------------------------------------------------------ PECR, end to end
def test_pecr_glued_footer_number(ctx, web):
    web["sites"]["acmelettings.co.uk"] = site_pages(
        "Acme Lettings | Block management Hackney", BLOCK,
        "<span>© 2025 Acme Lettings Ltd</span><span>Registered in England &amp; Wales: 08123456</span>"
        "<span>London E8 1AA</span>")
    web["ch"]["08123456"] = ch_item("ACME LETTINGS LIMITED", "08123456", pc="N1 1AA")
    web["search"] = []
    fid = add_firm(ctx, "Acme Lettings", "acmelettings.co.uk")
    st, f = run(ctx, web, fid, set())
    assert st == "rejected" and f["reject_reason"].startswith("not confirmed corporate")
    st, f = run(ctx, web, fid, None)
    assert st == "verified" and f["company_no"] == "08123456" and f["channel"] == "form"


def test_pecr_finder_name_with_junk(ctx, web):
    web["sites"]["acmepm.co.uk"] = site_pages("Acme Property Management", BLOCK,
                                              "<p>Acme Property Management Ltd. All rights reserved. London E8 1AA</p>")
    web["search"] = [ch_item("ACME PROPERTY MANAGEMENT LIMITED", "07111111", pc="N1 1AA")]
    fid = add_firm(ctx, "Acme Property Management | Block Managers in Hackney", "acmepm.co.uk")
    assert run(ctx, web, fid, set())[0] == "rejected"
    st, f = run(ctx, web, fid, None)
    assert st == "verified" and f["company_no"] == "07111111"
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='verified' AND firm_id=? ORDER BY id DESC", (fid,)))
    assert ev["corporate_evidence"]["match"] == "name + suffix on site"


def test_pecr_trading_name(ctx, web):
    web["sites"]["brickwood.co.uk"] = site_pages(
        "Brickwood Lettings", BLOCK, "<p>Brickwood Lettings is a trading name of Zenith Homes Ltd. London E8 1AA</p>")
    web["search"] = [ch_item("ZENITH HOMES LIMITED", "06222222", pc="N1 1AA")]
    fid = add_firm(ctx, "Brickwood Lettings", "brickwood.co.uk")
    assert run(ctx, web, fid, set())[0] == "rejected"
    st, f = run(ctx, web, fid, None)
    assert st == "verified" and f["company_no"] == "06222222"


def test_pecr_dead_number_then_name(ctx, web):
    web["sites"]["acmeblocks.co.uk"] = site_pages(
        "Acme Blocks", BLOCK, "<p>Acme Blocks Ltd. Company No. 01234567. London E8 1AA</p>")
    web["ch"]["01234567"] = ch_item("ACME BLOCKS (OLD) LIMITED", "01234567", status="dissolved")
    web["search"] = [ch_item("ACME BLOCKS LTD", "09333333", pc="N1 1AA")]
    fid = add_firm(ctx, "Acme Blocks", "acmeblocks.co.uk")
    st, f = run(ctx, web, fid, set())
    assert st == "rejected" and "dissolved" in f["reject_reason"]
    st, f = run(ctx, web, fid, None)
    assert st == "verified" and f["company_no"] == "09333333"


@pytest.mark.parametrize("footer,search,why", [
    ("<p>Acme Homes. London E8 1AA</p>", [ch_item("ACME HOMES LIMITED", "1", pc="N1 1AA")], "no suffix, no postcode"),
    ("<p>Client money protection by Propertymark Ltd. Website by Pixel Digital Ltd. London E8 1AA</p>",
     [ch_item("PROPERTYMARK LIMITED", "2"), ch_item("PIXEL DIGITAL LTD", "3")], "third parties only"),
    ("<p>Acme Homes Ltd. London E8 1AA</p>", [ch_item("ACME HOMES LIMITED", "4"), ch_item("ACME HOMES LTD", "5")],
     "several matches"),
    ("<p>Acme Homes Ltd. London E8 1AA</p>", [ch_item("ACME HOMES LIMITED", "6", status="dissolved")], "dissolved"),
    ("<p>Acme Homes Ltd. London E8 1AA</p>", [ch_item("ACME HOMES LLP", "7", type_="limited-partnership")],
     "not a corporate type"),
    ("<p>Acme Homes is a sole trader business. Acme Homes Ltd. London E8 1AA</p>",
     [ch_item("ACME HOMES LIMITED", "8", pc="N1 1AA")], "sole trader"),
])
def test_pecr_rules_kept(ctx, web, footer, search, why):
    web["sites"]["acmehomes.co.uk"] = site_pages("Acme Homes", BLOCK, footer)
    web["search"] = search
    fid = add_firm(ctx, "Acme Homes", "acmehomes.co.uk")
    st, f = run(ctx, web, fid, None)
    assert st == "rejected" and ("corporate" in f["reject_reason"] or "sole trader" in f["reject_reason"]), why


def test_legal_names():
    t = ("Home Contact Us Acme Lettings Ltd registered in England. © 2025 Zenith Holdings Limited. "
         "Client Money Protection by Propertymark Ltd. Website designed by Pixel Digital Ltd. Copyright 2019-2025 "
         "The Acme & Co Estates LLP")
    names = [n for n, _ in corpname.legal_names(t)]
    assert "Zenith Holdings" in names and "Acme & Co Estates" in names
    assert not any("Propertymark" in n or "Pixel" in n for n in names)


# ------------------------------------------------------------------ segment
def test_segment_services_page(ctx, web):
    web["sites"]["oakfield.co.uk"] = site_pages(
        "Oakfield", "<h1>Welcome to Oakfield</h1><p>Friendly, local and independent since 1998.</p>"
        "<a href='/what-we-do/block-management'>Block Management</a>", "<p>Oakfield Ltd. Company No. 08444444. "
        "London E8 1AA</p>", extra={"/what-we-do/block-management": "<html><body><h1>Block management</h1><p>We are "
                                    "managing agents for RTM and RMC companies. Block management is all we do.</p>"
                                    "</body></html>"})
    web["ch"]["08444444"] = ch_item("OAKFIELD LIMITED", "08444444")
    fid = add_firm(ctx, "Oakfield", "oakfield.co.uk")
    st, f = run(ctx, web, fid, set())
    assert st == "rejected" and f["reject_reason"].startswith("no target segment fit")
    st, f = run(ctx, web, fid, None)
    assert st == "verified" and f["segment"] == "core"


def test_segment_new_wording(ctx, web):
    web["sites"]["acmela.co.uk"] = site_pages(
        "Acme Letting Agency", "<h1>Letting agency in Hackney</h1><p>A small letting agency for landlords.</p>",
        "<p>Acme Letting Agency Ltd. Company No. 08555555. London E8 1AA</p>")
    web["ch"]["08555555"] = ch_item("ACME LETTING AGENCY LIMITED", "08555555")
    fid = add_firm(ctx, "Acme Letting Agency", "acmela.co.uk")
    assert run(ctx, web, fid, set())[0] == "rejected"
    st, f = run(ctx, web, fid, None)
    assert st == "verified" and f["segment"] == "core"


def test_segment_glued_menu():
    strong, body = "acme", "<a>Our</a><a>RTM</a><a>RMC</a>"
    s = Site(domain="x.co.uk", domains={"x.co.uk"})
    with flags(None):
        s.pages.append(_parse(s, "https://x.co.uk/", f"<html><body>{body}</body></html>", "home"))
        assert rules.classify(strong, s.scan)[0] == "core"
    with flags(set()):
        assert rules.classify(strong, s.scan)[0] is None


@pytest.mark.parametrize("strong,body", [
    ("acme plumbing", "emergency plumbing and heating engineers. plumbers in croydon."),
    ("acme", "we sometimes work with block management firms."),         # one passing mention: still not enough
    ("acme facilities", "facilities management for offices"),
])
def test_segment_rules_kept(strong, body):
    assert rules.classify(strong, body)[0] is None


# ------------------------------------------------------------------ area
def test_area_glued_postcode(ctx, web):
    web["sites"]["acmeblk.co.uk"] = site_pages("Acme Blk", BLOCK_NOWHERE, GLUED_PC, about=ABOUT_NOWHERE)
    web["ch"]["08666666"] = ch_item("ACME BLK LIMITED", "08666666")
    fid = add_firm(ctx, "Acme Blk", "acmeblk.co.uk")
    st, f = run(ctx, web, fid, set())
    assert st == "rejected" and f["reject_reason"] == "area unknown"
    st, f = run(ctx, web, fid, None)
    assert st == "verified" and f["postcode"] == "SE1 7PB"


# ------------------------------------------------------------------ facts
@pytest.mark.parametrize("about,fact", [
    ("<p>We manage 140 blocks across Hackney.</p>", "Acme Estates manages 140 blocks across Hackney"),
    ("<p>Founded in 1998, Acme Estates now manages 140 blocks across Hackney and Islington.</p>",
     "Acme Estates was founded in 1998 and now manages 140 blocks across Hackney and Islington"),
    ("<p>Based in Hackney, we manage 60 blocks for leaseholders across East London.</p>",
     "Acme Estates is based in Hackney and manages 60 blocks for leaseholders across East London"),
])
def test_fact_fallback(ctx, web, about, fact):
    web["sites"]["acmeest.co.uk"] = site_pages("Acme Estates", BLOCK, "<p>Acme Estates Ltd. Company No. 08777777. "
                                               "London E8 1AA</p>", about=about)
    web["ch"]["08777777"] = ch_item("ACME ESTATES LIMITED", "08777777")
    fid = add_firm(ctx, "Acme Estates", "acmeest.co.uk")
    st, f = run(ctx, web, fid, set())
    assert st == "rejected" and f["reject_reason"] == "no verifiable fact"
    st, f = run(ctx, web, fid, None)
    assert st == "verified" and f["fact_text"] == fact


@pytest.mark.parametrize("about", [
    "<p>We are members of Propertymark and The Property Ombudsman.</p>",     # boilerplate
    "<p>Jane Smith, our director, has 20 years in block management.</p>",   # a person
    "<p>We manage blocks.</p>",                                              # nothing concrete
    "<p>We are the best block managers in London!</p>",                      # praise, no fact
])
def test_fact_rules_kept(ctx, web, about):
    web["sites"]["acmeest2.co.uk"] = site_pages("Acme Estates", "<h1>Block management in Hackney</h1>"
                                                "<p>Independent block management and managing agents.</p>",
                                                "<p>Acme Estates Ltd. Company No. 08888888. London E8 1AA</p>", about=about)
    web["ch"]["08888888"] = ch_item("ACME ESTATES LIMITED", "08888888")
    fid = add_firm(ctx, "Acme Estates", "acmeest2.co.uk")
    st, f = run(ctx, web, fid, None)
    assert st == "rejected" and f["reject_reason"] == "no verifiable fact"


class FakeLLM:
    available = True

    def __init__(self, quote):
        self.quote, self.prompts = quote, []

    def json(self, system, user, **kw):
        self.prompts.append(user)
        if kw.get("purpose") == "checker:fact":
            return {"fact": "Acme Estates has looked after 140 blocks in Hackney since 1998",
                    "quote": self.quote, "url": ""}
        return {"segment": "none"}


def test_fact_ai_quote_typography_and_pages(ctx, web):
    about = "<p>Since 1998 we’ve looked after 140 blocks in Hackney – most of them for RTM companies.</p>"
    cookie = "<div class='cookie-banner'>We use cookies to improve your experience on our website.</div>"
    web["sites"]["acmeest3.co.uk"] = site_pages("Acme Estates", cookie + BLOCK, "<p>Acme Estates Ltd. Company No. "
                                                "08999999. London E8 1AA</p>", about=about,
                                                extra={"/contact-us": f"<html><body>{FORM}</body></html>"})
    web["ch"]["08999999"] = ch_item("ACME ESTATES LIMITED", "08999999")
    fid = add_firm(ctx, "Acme Estates", "acmeest3.co.uk")
    ctx.llm = FakeLLM("Since 1998 we've looked after 140 blocks in Hackney - most of them for RTM companies.")
    st, f = run(ctx, web, fid, set())
    assert st == "rejected"
    ctx.llm = FakeLLM("Since 1998 we've looked after 140 blocks in Hackney - most of them for RTM companies.")
    st, f = run(ctx, web, fid, None)
    assert st == "verified" and f["fact_text"].startswith("Acme Estates has looked after 140 blocks")
    prompt = ctx.llm.prompts[-1]
    assert prompt.index("/about-us") < prompt.index("PAGE https://acmeest3.co.uk/\n") and "cookies" not in prompt


def test_quote_in_and_fact_pages():
    assert rules.quote_in("We've managed 40 blocks - since 1998", "x We’ve managed 40 blocks – since 1998 y")
    assert not rules.quote_in("We've managed 41 blocks", "We’ve managed 40 blocks")
    s = Site(domain="x", pages=[SitePage("h", "home", "", []), SitePage("c", "contact", "", []),
                                SitePage("c2", "contact2", "", []), SitePage("a", "about", "", [])])
    assert [p.kind for p in fact_pages(s)][:2] == ["about", "home"]


def test_flags_default_all_on():
    assert all(v for k, v in fixflags.ON.items() if k not in fixflags.OPEN_DECISIONS)
    assert all(fixflags.ON[k] is False for k in fixflags.OPEN_DECISIONS)      # Ray's open decisions stay OFF


# ------------------------------------------------------------------ the read-only tool
@pytest.fixture
def rejected(ctx, web):
    """Firms rejected by the old code (fixflags off), with their pages in the crawl cache."""
    cases = {
        "pecr": ("acmelettings.co.uk", "Acme Lettings", site_pages(
            "Acme Lettings | Block management Hackney", BLOCK,
            "<span>© 2025 Acme Lettings Ltd</span><span>Registered in England &amp; Wales: 08123456</span>"
            "<span>London E8 1AA</span><span>info@acmelettings.co.uk</span><span>020 7946 0000</span>")),
        "segment": ("acmela.co.uk", "Acme Letting Agency", site_pages(
            "Acme Letting Agency", "<h1>Letting agency in Hackney</h1><p>A small letting agency for landlords.</p>",
            "<p>Acme Letting Agency Ltd. Company No. 08555555. London E8 1AA</p>")),
        "area": ("acmeblk.co.uk", "Acme Blk", site_pages("Acme Blk", BLOCK_NOWHERE, GLUED_PC, about=ABOUT_NOWHERE)),
        "fact": ("acmeest.co.uk", "Acme Estates", site_pages(
            "Acme Estates", BLOCK, "<p>Acme Estates Ltd. Company No. 08777777. London E8 1AA</p>",
            about="<p>We manage 140 blocks across Hackney.</p><p>Jane Smith, our director, has 20 years in block "
                  "management.</p><p>Since 2004 we have been members of Propertymark and The Property Ombudsman.</p>")),
        "blocked": ("gone.co.uk", "Gone Estates", None),
    }
    ch = {"08123456": ch_item("ACME LETTINGS LIMITED", "08123456", pc="N1 1AA"),
          "08555555": ch_item("ACME LETTING AGENCY LIMITED", "08555555"),
          "08666666": ch_item("ACME BLK LIMITED", "08666666"), "08777777": ch_item("ACME ESTATES LIMITED", "08777777")}
    web["ch"].update(ch)
    ids = {}
    for key, (dom, name, pages) in cases.items():
        if pages:
            web["sites"][dom] = pages
        ids[key] = add_firm(ctx, name, dom)
        st, f = run(ctx, web, ids[key], set())
        assert st == "rejected" and reject_sample.reason_key(f["reject_reason"]) == key, (key, f["reject_reason"])
    return ids, ch


def _ch_get_json(ch):
    def get_json(self, url, params=None, headers=None, auth=None):
        import httpx
        if not self.ch_key:
            raise httpx.ConnectError("off")
        self.ch_calls += 1
        if "/company/" in url:
            d = ch.get(url.rsplit("/", 1)[1])
            if d is None:
                raise httpx.HTTPStatusError("404", request=httpx.Request("GET", url), response=httpx.Response(404))
            return d
        return {"items": []}
    return get_json


def tool(ctx, *args):
    return ["--db", str(ctx.settings.db_path), "--cache", str(ctx.fetcher.cache_dir), *args]


@pytest.mark.parametrize("reason,expect", [
    ("pecr", ["company numbers: old pattern none | new 08123456", "legal/footer:"]),
    ("segment", ["segment: before none", "now core", "[new wording]"]),
    ("area", ["postcodes: before none | now SE1 7PB"]),
    ("fact", ["-> usable: 'Acme Estates manages 140 blocks across Hackney' [before: dropped: too short",
              "about a person", "dropped: boilerplate"]),
    ("blocked", ["home page cached: no"]),
])
def test_reject_sample_shows_what_was_seen(ctx, rejected, monkeypatch, capsys, reason, expect):
    ids, ch = rejected
    monkeypatch.setattr(reject_sample.CacheFetcher, "get_json", _ch_get_json(ch))
    monkeypatch.setattr(reject_sample, "_setup", _setup_with(ctx, reject_sample._setup))
    reject_sample.main(tool(ctx, "--reason", reason, "--n", "5", "--ch"))
    out = capsys.readouterr().out
    for e in expect:
        assert e in out, (e, out)
    assert "info@acmelettings" not in out and "020 7946 0000" not in out and "Jane Smith" not in out
    if reason != "blocked":
        assert "with the fixes: stops at 'form-ready'" in out, out


def _setup_with(ctx, orig):
    def setup(a):
        db, fetcher, c, places, segs = orig(a)
        if a.ch:
            fetcher.ch_key, fetcher.ch_max = "k", 50
        return db, fetcher, c, places, segs
    return setup


def test_reject_count(ctx, rejected, monkeypatch, capsys):
    ids, ch = rejected
    monkeypatch.setattr(reject_sample.CacheFetcher, "get_json", _ch_get_json(ch))
    monkeypatch.setattr(reject_sample, "_setup", _setup_with(ctx, reject_sample._setup))
    reject_sample.main(tool(ctx, "--count", "--ch"))
    out = capsys.readouterr().out
    line = {l.split()[0]: l for l in out.splitlines() if l.startswith("  ") and "/" in l and l.split()[0] in
            list(fixflags.ON) + ["all"]}
    nums = lambda k: [int(x) for x in re.findall(r"\d+", line[k].split(None, 1)[1])]  # noqa: E731
    assert nums("all")[:2] == [4, 4]                       # pecr, segment, area, fact: all four form-ready
    assert nums("segment_words")[:3] == [1, 1, 1] and nums("fact_short")[:3] == [1, 1, 1]
    assert nums("sep_text")[:3] == [1, 1, 2]               # alone: the glued postcode; needed: that + the glued number
    assert nums("co_no")[:3] == [0, 0, 1]                  # 'Registered in England & Wales: 0812...' needs both
    assert nums("corp_name")[:3] == [0, 0, 0]
    assert "replay without the fixes gives the stored reason for 5" in out


def test_tool_is_read_only(ctx, rejected, capsys):
    before = ctx.db.scalar("SELECT COUNT(*) FROM events")
    reject_sample.main(tool(ctx, "--reason", "pecr"))
    assert ctx.db.scalar("SELECT COUNT(*) FROM events") == before
    assert "Companies House: off" in capsys.readouterr().out


import re  # noqa: E402


def test_services_page_only_when_segment_unclear(ctx, web):
    web["sites"]["clear.co.uk"] = site_pages("Clear Blocks", BLOCK + "<a href='/our-services'>Our services</a>",
                                             "<p>Clear Blocks Ltd. Company No. 08121212. London E8 1AA</p>",
                                             extra={"/our-services": "<html><body>Services</body></html>"})
    web["ch"]["08121212"] = ch_item("CLEAR BLOCKS LIMITED", "08121212")
    fid = add_firm(ctx, "Clear Blocks", "clear.co.uk")
    assert run(ctx, web, fid, None)[0] == "verified"
    assert not any(c.endswith("/our-services") for c in web["calls"])     # segment already clear: no extra fetch
