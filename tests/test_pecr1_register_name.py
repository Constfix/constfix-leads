"""PECR1 (17 Dec) - OPEN DECISION for Ray, built OFF: a Companies House REGISTER firm (the finder has the company's
number) whose site shows no usable postcode may pass PECR on the company's exact registered name WITH its legal form
shown on its own site. Only when namepostcode.REGISTER_NAME_PROOF is True; off, the strict ENH1 rule is unchanged.
Fake firms / sites / Companies House answers only; nothing leaves the machine."""
import pytest

from leadbot.checker import apis, fixflags, namepostcode as ndp
from leadbot.checker.site import Site, SitePage

DOM = "oakexampleblocks.co.uk"
NO = "09876543"
REC = {"name": "OAK EXAMPLE BLOCKS LTD", "number": NO, "status": "active", "type": "ltd", "postcode": "SE1 9ZZ"}


def page(url, text):
    return SitePage(url=url, kind="home", text=text, blocks=[text], scan=text, body=text)


def make_site(text="Oak Example Blocks | Block management in South London. Oak Example Blocks Limited, all rights "
                   "reserved.", dom=DOM, url=None):
    s = Site(domain=dom, domains={dom})
    s.pages = [page(url or f"https://www.{dom}/", text)]
    s.strong = "oak example blocks | block management in south london"
    return s


def firm(**kw):
    return {"id": 1, "name": "OAK EXAMPLE BLOCKS LTD", "domain": DOM, "source": "companies_house",
            "company_no": NO.lstrip("0"), **kw}


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(ndp, "REGISTER_NAME_PROOF", True)


def verdict(f=None, s=None, named=None):
    return ndp.register_name_verdict(f or firm(), s or make_site(), [], {NO: (REC, "domain")} if named is None
                                     else named, 3, None)


def test_off_by_default_and_strict_rule_unchanged():
    assert ndp.REGISTER_NAME_PROOF is False
    assert verdict() is None                               # off: the 'no postcode on the site' reject stands


def test_register_firm_with_exact_registered_name_passes(on):
    v = verdict()
    assert v.ok and v.why == ndp.PROOF_REGISTER
    assert v.evidence["company_no"] == NO and v.evidence["proof"] == ndp.PROOF_REGISTER
    assert v.evidence["name_url"].startswith(f"https://www.{DOM}/")


@pytest.mark.parametrize("text", [
    "OAK EXAMPLE BLOCKS LTD - block management", "© 2026 Oak Example Blocks Ltd.", "Oak  Example  Blocks limited"])
def test_case_ltd_limited_and_spacing_are_ignored(on, text):
    assert verdict(s=make_site(text)).ok


def test_and_or_ampersand_are_the_same(on):
    rec = {**REC, "name": "SMITH & EXAMPLE LETTINGS LIMITED"}
    s = make_site("Smith and Example Lettings Ltd, registered in England.", dom="smithexample.co.uk")
    v = ndp.register_name_verdict(firm(domain="smithexample.co.uk"), s, [], {NO: (rec, "headline")}, 1, None)
    assert v is not None and v.ok


@pytest.mark.parametrize("text", [
    "Oak Example Blocks - block management in South London",      # no legal form: never enough
    "Oak Example Lettings Ltd",                                     # a different name
    "Oak Example Blocks Group Ltd",                                 # not the exact registered name
])
def test_name_without_its_legal_form_or_not_exact_never_counts(on, text):
    assert verdict(s=make_site(text)) is None


@pytest.mark.parametrize("kw", [{"source": "places"}, {"source": "brave"}, {"source": "directory:tpi"}, {"source": "ico"},
                                {"company_no": None}, {"company_no": ""}, {"company_no": "11111111"}])
def test_only_companies_house_register_firms_with_that_number(on, kw):
    assert verdict(f=firm(**kw)) is None


def test_the_bulk_register_snapshot_counts_as_the_register(on):
    assert verdict(f=firm(source="ch_bulk")).ok


def test_a_name_two_active_companies_share_never_passes(on):
    other = {**REC, "number": "07777777"}
    assert verdict(named={NO: (REC, "domain"), "07777777": (other, "domain")}) is None


@pytest.mark.parametrize("ctype", ["limited-partnership", "scottish-partnership", "registered-overseas-entity",
                                   "charitable-incorporated-organisation"])
def test_partnerships_and_other_forms_never_qualify(on, ctype):
    assert verdict(named={NO: ({**REC, "type": ctype}, "domain")}) is None


def test_dissolved_company_never_qualifies(on):
    assert verdict(named={NO: ({**REC, "status": "dissolved"}, "domain")}) is None


@pytest.mark.parametrize("dom", ["gmail.com", "rightmove.co.uk", "example.gov.uk"])
def test_free_mail_directories_and_public_bodies_never(on, dom):
    s = make_site(dom=dom)
    assert ndp.register_name_verdict(firm(domain=dom), s, [], {NO: (REC, "domain")}, 1, None) is None


def test_the_name_must_be_on_the_firms_own_domain(on):
    s = make_site(url="https://www.someone-elses-site.co.uk/our-clients")
    assert verdict(s=s) is None


def test_a_site_naming_a_sole_trader_or_another_company_is_refused(on):
    v = verdict(s=make_site("Oak Example Blocks Ltd. I am a sole trader based in Kent."))
    assert v is not None and not v.ok and "sole trader" in v.why


def test_trade_words_only_names_never(on):
    rec = {**REC, "name": "PROPERTY MANAGEMENT LTD"}
    s = make_site("Property Management Ltd - block managers")
    assert ndp.register_name_verdict(firm(), s, [], {NO: (rec, "domain")}, 1, None) is None


def test_decide_uses_it_only_where_the_postcode_is_missing(ctx, monkeypatch, on):
    monkeypatch.setitem(fixflags.ON, ndp.MORE_FLAG, False)            # no extra page read in this unit test
    ctx.settings.companies_house_key = "fake"
    monkeypatch.setattr(apis, "ch_search", lambda c, q: [REC])
    v = ndp.decide(ctx, firm(), make_site())
    assert v.ok and v.why == ndp.PROOF_REGISTER
    monkeypatch.setattr(ndp, "REGISTER_NAME_PROOF", False)
    v = ndp.decide(ctx, firm(), make_site())
    assert not v.ok and v.why.startswith("no postcode on the site")      # off: exactly the strict rule's reject
