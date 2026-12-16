"""Agent 3 checker: crawl/extraction, corporate check, fit, fact, contacts, channel (offline: MockTransport)."""
import json
import sys
import types

import httpx
import pytest

import leadbot.forms.captcha  # noqa: F401  (site.py needs it; the fixtures below stub the leadbot.forms package)
from leadbot.checker import apis, check_firm, rules
from leadbot.checker.site import cf_decode, norm_company_no, norm_phone
from leadbot.http import PoliteFetcher


@pytest.fixture(autouse=True)
def _no_fact_fallback(monkeypatch):
    """These tests probe the fact picker through the 'no verifiable fact' reject. Agent 13's fact fallback (limits
    contact_rules.fact_fallback, tests/test_fact_fallback.py) would verify those firms with the no-fact wording."""
    monkeypatch.setattr(rules, "fact_fallback_on", lambda ctx: False)


def cf(email, key=0x42):
    return f"{key:02x}" + "".join(f"{ord(c) ^ key:02x}" for c in email)


HOME = """<html><head><title>Acme Block Management | Block managers in Hackney</title>
<meta name="description" content="Independent block management and RTM managing agent in East London."></head>
<body><nav><a href="/about-us">About us</a> <a href="/contact-us">Contact</a> <a href="https://x.com/a">x</a></nav>
<h1>Block management for leaseholders</h1>
<p>We look after residents' management companies across Hackney and Islington.</p>
<p>Founded in 1998, we now manage <b>140 blocks</b> across Hackney, Islington and Haringey.</p>
<footer><p>Acme Block Management Ltd. Registered in England and Wales No. 08123456.
Registered office: 10 Mare Street, London E8 1AA.</p><p>Tel: <a href="tel:02071234567">020 7123 4567</a></p></footer>
</body></html>"""
ABOUT = """<html><body><h2>About us</h2><p>Our team of 12 property managers handles service charges.</p>
<p>Jane Smith, Director, has worked in block management for 20 years.</p></body></html>"""
CONTACT = f"""<html><body><h2>Contact us</h2><p>Email <a href="mailto:info@acmeblocks.co.uk">info@acmeblocks.co.uk</a>
or <a href="/cdn-cgi/l/email-protection#{cf('jane.smith@acmeblocks.co.uk')}"><span class="__cf_email__"
data-cfemail="{cf('jane.smith@acmeblocks.co.uk')}">[email protected]</span></a></p>
<p>Site by <a href="mailto:hello@webagency.com">hello@webagency.com</a></p>
<form action="/send" method="post"><input name="name"><textarea name="message"></textarea><button>Send</button></form>
</body></html>"""
ACME = {"/": HOME, "/about-us": ABOUT, "/contact-us": CONTACT}
CH_ACME = {"company_name": "ACME BLOCK MANAGEMENT LTD", "company_number": "08123456", "company_status": "active",
           "type": "ltd", "registered_office_address": {"postal_code": "E8 1AA"}}


def page(title, body, contact=""):
    return {"/": f"<html><head><title>{title}</title></head><body><a href='/contact-us'>Contact</a>{body}</body></html>",
            "/contact-us": f"<html><body>{contact}</body></html>"}


@pytest.fixture
def web(ctx, tmp_path, monkeypatch):
    """Offline web: sites[domain][path] = html; ch[number] = profile; search = CH search items; mv[email] = result."""
    state = {"sites": {}, "ch": {}, "search": [], "mv": {}, "calls": []}

    def handler(req):
        host, path = req.url.host, req.url.path
        state["calls"].append(str(req.url))
        if host == "api.company-information.service.gov.uk":
            if path.startswith("/company/"):
                d = state["ch"].get(path.rsplit("/", 1)[1])
                return httpx.Response(200, json=d) if d else httpx.Response(404, json={})
            return httpx.Response(200, json={"items": state["search"]})
        if host == "api.millionverifier.com":
            return httpx.Response(200, json={"result": state["mv"].get(req.url.params["email"], "ok"), "error": ""})
        pages = state["sites"].get(host.removeprefix("www."), {})
        return httpx.Response(200, html=pages[path]) if path in pages else httpx.Response(404, text="nope")

    ctx.fetcher = PoliteFetcher(tmp_path / "c2", per_host_delay=0,
                                client=httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True))
    ctx.settings.companies_house_key = "chkey"
    ctx.settings.millionverifier_key = "mvkey"
    monkeypatch.setattr(apis, "mx_lookup", lambda d: True)
    monkeypatch.setitem(sys.modules, "leadbot.forms", None)      # no Playwright in unit tests (ImportError path)
    return state


def add_firm(ctx, name, domain, **kw):
    cols = {"name": name, "domain": domain, "website": f"https://{domain}/", "source": "test", **kw}
    return ctx.db.insert(f"INSERT INTO firms({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", list(cols.values()))


def firm(ctx, fid):
    return ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))


def test_extraction_helpers():
    assert cf_decode(cf("a.b@x.co.uk")) == "a.b@x.co.uk"
    assert norm_phone("+44 (0)20 7123 4567") == norm_phone("020 7123 4567") == "442071234567"
    assert norm_company_no("SC 12345") == "SC012345" and norm_company_no("8123456") == "08123456"
    assert rules.matches_name("Foxtons Lettings Ltd", "Foxtons")
    assert not rules.matches_name("Foxtonsville Homes", "Foxtons")
    assert rules.name_variants("Mayfords (block management)") == ["mayfords"]          # generic bracket ignored
    assert not rules.matches_name("Northfield Block Management", "Mayfords (block management)")
    assert rules.matches_name("Neon Properties London Ltd", "Neon Property Services Ltd (Neon Properties London)")
    assert [rules.postcode_closeness(p) for p in ("E8 1AA", "GU1 1AA", "MK9 1AA", "M1 1AE")] == [1.0, 0.8, 0.5, 0.0]
    assert rules.our_words("We manage 40 blocks in Hackney.") == "you manage 40 blocks in Hackney"
    tp = rules.third_person
    assert tp("We manage 40 blocks in Hackney.", "Acme") == "Acme manages 40 blocks in Hackney"
    assert tp("Founded in 1998, we now manage 140 blocks across Hackney.", "Acme") == \
        "Acme was founded in 1998 and now manages 140 blocks across Hackney"
    assert tp("Since 1978, we have supplied luxury bathrooms in London.", "West One") == \
        "West One has supplied luxury bathrooms in London since 1978"
    assert tp("We're a family firm covering 12 boroughs.", "Acme") == "Acme is a family firm covering 12 boroughs"
    assert tp("But 20 years ago, Diana saw a gap in the market.", "Acme") is None          # a story, not a fact
    assert tp("Since 1978, your ethos has been quality.", "Acme") is None
    assert tp("We look after our clients' 300 homes.", "Acme") is None                    # 'our' left over
    assert rules.first_name_for("contracts@x.co.uk", "Contracts Manager: call us") is None
    assert rules.first_name_for("jane@x.co.uk", "Jane Smith, Director") == "Jane"
    assert rules.first_name_for("jane@x.co.uk", "Jane Manager") is None
    assert rules.is_generic("info@x.co.uk") and not rules.is_generic("jane.smith@x.co.uk")
    assert rules.email_class("privacy@acme.co.uk", {"acme.co.uk"}) is None


def test_verifies_block_manager(ctx, web):
    ctx.budget.set_cap(100)                      # paid checker allowed in this test
    web["sites"]["acmeblocks.co.uk"] = ACME
    web["ch"]["08123456"] = CH_ACME
    web["mv"]["info@acmeblocks.co.uk"] = "catch_all"
    fid = add_firm(ctx, "Acme Block Management", "acmeblocks.co.uk")
    assert check_firm(ctx, fid) == "verified"
    f = firm(ctx, fid)
    assert (f["company_no"], f["company_type"], f["is_corporate"], f["segment"]) == ("08123456", "ltd", 1, "core")
    assert f["fact_quote"] == "Founded in 1998, we now manage 140 blocks across Hackney, Islington and Haringey."
    assert f["fact_text"] == ("Acme Block Management was founded in 1998 and now manages 140 blocks across Hackney, "
                              "Islington and Haringey")
    # form first (Ray, 15 Dec): a usable contact form without a CAPTCHA wins over email
    assert f["fact_url"] == "https://acmeblocks.co.uk/" and f["channel"] == "form" and f["angle"] == "approved_contractor"
    assert f["score"] == 1.4 and f["postcode"] == "E8 1AA"      # IMP1: block managers x1.4 (Ray 16 Dec)
    assert f["form_url"] == "https://acmeblocks.co.uk/contact-us"
    notes = json.loads(f["form_notes"])
    assert notes["inspected"] is False and notes["form_kind"] == "general" and notes["captcha"] is False
    cs = {c["email"]: c for c in ctx.db.all("SELECT * FROM contacts WHERE firm_id=?", (fid,))}
    assert set(cs) == {"info@acmeblocks.co.uk", "jane.smith@acmeblocks.co.uk"}                  # no third party
    assert cs["jane.smith@acmeblocks.co.uk"]["verify_status"] == "good"
    assert cs["jane.smith@acmeblocks.co.uk"]["first_name"] == "Jane" and cs["info@acmeblocks.co.uk"]["is_generic"] == 1
    assert cs["info@acmeblocks.co.uk"]["verify_status"] == "catch_all"
    assert all(c["source_url"] and c["mx_ok"] == 1 and c["published_on_own_site"] for c in cs.values())
    assert ctx.budget.units_used("millionverifier") == 2
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='verified' AND firm_id=?", (fid,)) == 1
    assert not any("mvkey" in (r["data"] or "") for r in ctx.db.all("SELECT data FROM events"))   # no secrets


def test_llm_fact_must_be_verbatim(ctx, web):
    web["sites"]["acmeblocks.co.uk"] = ACME
    web["ch"]["08123456"] = CH_ACME

    class FakeLLM:
        available = True

        def __init__(self, quote):
            self.quote = quote

        def json(self, system, user, **kw):
            return {"fact": "Acme Block Management manages 140 blocks", "quote": self.quote,
                    "url": "https://acmeblocks.co.uk/"}

    ctx.llm = FakeLLM("We manage   500 blocks across London.")      # invented -> deterministic fallback
    fid = add_firm(ctx, "Acme Block Management", "acmeblocks.co.uk")
    assert check_firm(ctx, fid) == "verified" and "140 blocks" in firm(ctx, fid)["fact_quote"]
    ctx.llm = FakeLLM("we now manage 140 blocks   across Hackney, Islington and Haringey")
    assert check_firm(ctx, fid) == "verified"
    assert firm(ctx, fid)["fact_text"] == "Acme Block Management manages 140 blocks"
    assert firm(ctx, fid)["fact_quote"] == "we now manage 140 blocks across Hackney, Islington and Haringey"


@pytest.mark.parametrize("site,ch,search,reason", [
    (page("Smith Lettings | Letting agents", "<p>Letting agents in Hackney E8 1AA since 2001, managing 60 homes.</p>"),
     {}, [], "not confirmed corporate (PECR)"),
    (page("Smith Lettings | Letting agents", "<p>Letting agents in E8 1AA since 2001, managing 60 homes.</p>"
          "<p>Company No. 01234567</p>"), {}, [], "not an active Companies House record"),
    (page("Smith Lettings | Letting agents", "<p>Smith Lettings is a sole trader. Letting agents in E8 1AA.</p>"),
     {}, [], "sole trader"),
    (page("Fixit Plumbing | Emergency plumber", "<p>Plumbing for letting agents and letting agents. E8 1AA</p>"),
     {}, [], "competes with us"),
    (page("Smith Lettings | Letting agents", "<p>Letting agents in Manchester M1 1AE since 2001.</p>"
          "<p>Member of the Property Redress Scheme, Premiere House, Elstree Way, Borehamwood WD6 1JH.</p>"),
     {}, [], "outside area"),
    (page("Smith Lettings | Letting agents", "<p>Letting agents in E8 1AA since 2001, 60 homes.</p>"
          "<p>Company No. 01234567</p>"), {"01234567": {**CH_ACME, "type": "limited-partnership"}}, [],
     "limited-partnership"),
    (page("Smith Lettings | Letting agents", "<p>Letting agents in Hackney E8 1AA. Get in touch today.</p>"
          "<p>Registered in England No. 08123456</p>"), {"08123456": CH_ACME}, [], "no verifiable fact"),
    (page("Smith Lettings | Letting agents", "<p>Smith Lettings is part of the Big Estates Group. E8 1AA</p>"),
     {}, [], "group-owned"),
])
def test_rejections(ctx, web, site, ch, search, reason):
    web["sites"]["smithlettings.co.uk"] = site
    web["ch"].update(ch)
    web["search"] = search
    fid = add_firm(ctx, "Smith Lettings", "smithlettings.co.uk")
    assert check_firm(ctx, fid) == "rejected"
    assert reason in firm(ctx, fid)["reject_reason"]
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='rejected' AND firm_id=?", (fid,)) == 1


def test_suppressed_domain_rejected_without_crawl(ctx, web):
    fid = add_firm(ctx, "Savills Lettings", "savills.co.uk")
    assert check_firm(ctx, fid) == "rejected" and "suppressed domain" in firm(ctx, fid)["reject_reason"]
    assert web["calls"] == []


def test_name_search_needs_suffix_or_postcode(ctx, web):
    body = ("<p>We have been letting agents in Hackney since 2001, managing 60 homes for landlords.</p>"
            "<p>Our office: London E8 1AA.</p>")
    rec = {"title": "SMITH LETTINGS LIMITED", "company_number": "07000001", "company_status": "active",
           "company_type": "ltd", "address": {"postal_code": "N1 1AA"}}
    web["search"] = [rec]
    form = "<form><input name='name'><textarea name='message'></textarea></form>"
    web["sites"]["smithlettings.co.uk"] = page("Smith Lettings | Letting agents", body, form)
    fid = add_firm(ctx, "Smith Lettings", "smithlettings.co.uk")
    assert check_firm(ctx, fid) == "rejected"                    # same name, no proof it is this firm
    web["sites"]["smithlettings2.co.uk"] = page("Smith Lettings | Letting agents", body + "<p>Smith Lettings Ltd</p>",
                                                form)
    fid = add_firm(ctx, "Smith Lettings", "smithlettings2.co.uk")
    assert check_firm(ctx, fid) == "verified" and firm(ctx, fid)["company_no"] == "07000001"


def test_registered_society_by_statement_and_form_channel(ctx, web):
    ctx.settings.companies_house_key = None
    body = ("<p>Sanford has run its 14 shared houses and six flats on Sanford Walk since 1974.</p>"
            "<p>Sanford Housing Co-operative, Registered Society No. 21234R. Sanford Walk, London SE14 6NB.</p>")
    form = "<form><input name='n'><textarea name='m'></textarea></form>"
    web["sites"]["sanford.coop"] = page("Sanford Housing Co-operative", body, form)
    fid = add_firm(ctx, "Sanford Housing Co-operative", "sanford.coop")
    assert check_firm(ctx, fid) == "verified"
    f = firm(ctx, fid)
    assert (f["company_type"], f["channel"], f["segment"]) == ("registered-society", "form", "core")
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='verified' AND firm_id=?", (fid,)))
    assert "Registered Society No. 21234R" in ev["corporate_evidence"]["quote"]


def test_no_solicitation_form_and_live_unverified(ctx, web):
    ctx.settings.companies_house_key = None
    ctx.settings.millionverifier_key = None
    ctx.settings.dry_run = False
    body = ("<p>Sanford has run its 14 shared houses and six flats on Sanford Walk since 1974.</p>"
            "<p>Registered Society No. 21234R. London SE14 6NB. Email office@sanford.coop</p>")
    form = "<p>We do not accept unsolicited sales enquiries.</p><form><textarea name='m'></textarea></form>"
    web["sites"]["sanford.coop"] = page("Sanford Housing Co-operative", body, form)
    fid = add_firm(ctx, "Sanford Housing Co-operative", "sanford.coop")
    assert check_firm(ctx, fid) == "verified"
    f = firm(ctx, fid)
    # R3 round 4 (16 Dec): a 'no sales approaches' site is never contacted - not by its form, not by email either
    # (the old code sent it to the email lane because the address was usable)
    assert f["channel"] == "none" and json.loads(f["form_notes"])["no_solicitation"] is True
    assert "no sales approaches" in json.loads(ctx.db.scalar(
        "SELECT data FROM events WHERE type='verified' AND firm_id=? ORDER BY id DESC", (fid,)))["no_contact"]["why"]
    ctx.settings.millionverifier_key = "k"       # with a checker configured, unverified is not enough in live
    ctx.budget.set_cap(0)
    assert check_firm(ctx, fid) == "rejected"   # the form says no sales approaches and the email can't be used
    assert "no sales approaches" in firm(ctx, fid)["reject_reason"]
    ctx.settings.dry_run = True
    assert check_firm(ctx, fid) == "verified" and firm(ctx, fid)["channel"] == "none"           # not even in dry run


def test_inspect_form_notes_win(ctx, web, monkeypatch):
    ctx.budget.set_cap(100)                      # paid checker allowed in this test
    # the crawl only sees a JS (HubSpot) form, so the browser is asked; a plain static form skips the browser
    hub = ACME["/contact-us"].split("<form")[0] + '''<script src="//js-eu1.hsforms.net/forms/embed/v2.js"></script><script>hbspt.forms.create({portalId:"1"});</script></body></html>'''
    web["sites"]["acmeblocks.co.uk"] = {**ACME, "/contact-us": hub}
    web["ch"]["08123456"] = CH_ACME
    notes = {"has_form": True, "form_url": "https://acmeblocks.co.uk/enquiry", "captcha": True, "careers": False}
    monkeypatch.setitem(sys.modules, "leadbot.forms", types.SimpleNamespace(inspect_form=lambda c, f: dict(notes)))
    web["mv"] = {"info@acmeblocks.co.uk": "invalid", "jane.smith@acmeblocks.co.uk": "unknown"}
    fid = add_firm(ctx, "Acme Block Management", "acmeblocks.co.uk")
    # the browser saw a CAPTCHA and the addresses are bad/unknown: nothing we may use -> not a lead
    assert check_firm(ctx, fid) == "rejected"
    assert "form has a CAPTCHA" in firm(ctx, fid)["reject_reason"]
    assert {c["verify_status"] for c in ctx.db.all("SELECT * FROM contacts")} == {"bad", "unknown"}
    notes.update(captcha=False, usable=True)                     # browser: usable, no CAPTCHA -> form channel
    assert check_firm(ctx, fid) == "verified"
    f = firm(ctx, fid)
    assert f["form_url"] == "https://acmeblocks.co.uk/enquiry" and json.loads(f["form_notes"])["inspected"] is True
    assert f["channel"] == "form"


def test_paused_does_nothing(ctx, web):
    ctx.db.kv_set("paused", "1")
    fid = add_firm(ctx, "Acme Block Management", "acmeblocks.co.uk")
    assert check_firm(ctx, fid) == "found" and web["calls"] == []


def test_directory_listing_number_is_confirmed_with_one_lookup(ctx, web, monkeypatch):
    """Agent 3's directory firms come with a company number: one Companies House look-up confirms it, even when
    the site itself shows no number and no 'Name Ltd'."""
    web["ch"]["08123456"] = CH_ACME
    home = HOME.replace("Acme Block Management Ltd. Registered in England and Wales No. 08123456.", "Acme.")
    web["sites"]["acmeblocks.co.uk"] = {**ACME, "/": home}
    fid = add_firm(ctx, "Acme Block Management", "acmeblocks.co.uk", source="directory:tpi", company_no="08123456",
                   corporate_evidence="TPI member listing: Acme Block Management Ltd (08123456)")
    assert check_firm(ctx, fid) == "verified"
    f = firm(ctx, fid)
    assert f["company_no"] == "08123456" and f["is_corporate"] == 1
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='verified' AND firm_id=?", (fid,)))
    assert ev["corporate_evidence"]["directory_listing"].startswith("TPI member listing")
    assert ev["corporate_evidence"]["companies_house"] == "ACME BLOCK MANAGEMENT LTD"
    # Companies House down: not a 'no', a 'try again later'
    from leadbot.checker import apis

    def down(c, no):
        raise apis.APIError("Companies House 503")
    monkeypatch.setattr(apis, "ch_profile", down)
    web["sites"]["acmeblocks2.co.uk"] = {k: v.replace("acmeblocks.co.uk", "acmeblocks2.co.uk")
                                         for k, v in {**ACME, "/": home}.items()}
    fid2 = add_firm(ctx, "Acme Block Management", "acmeblocks2.co.uk", source="directory:tpi", company_no="07000002")
    assert check_firm(ctx, fid2) == "rejected"
    assert firm(ctx, fid2)["reject_reason"].endswith("retry later")
