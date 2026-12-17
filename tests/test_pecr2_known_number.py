"""PECR2 (17 Dec): the 'name+domain+postcode' proof also asks Companies House for the company number the finder already
has for the firm (Companies House register / ICO register / a directory row). Companies House search ranks by
relevance and its 20 results can leave the exact company out; the live stop was 'no active company with exactly the
website's name'. The SAME strict tests apply to that record: exact name, its registered office (or a current
officer's) postcode on the site, nothing naming another entity. Fake firms / sites / Companies House answers only."""
from types import SimpleNamespace

import pytest

from leadbot.checker import apis, fixflags, namepostcode as ndp
from leadbot.checker.site import Site, SitePage

DOM = "oakexampleblocks.co.uk"
NO = "09876543"
REC = {"name": "OAK EXAMPLE BLOCKS LTD", "number": NO, "status": "active", "type": "ltd", "postcode": "SE1 9ZZ"}
CTX = SimpleNamespace(settings=SimpleNamespace(companies_house_key="k"), tunables=None, fetcher=None)


def make_site(text="Oak Example Blocks | Block management in South London. Office: 5 Example Street, London SE1 9ZZ.",
              postcodes=None):
    s = Site(domain=DOM, domains={DOM})
    s.pages = [SitePage(url=f"https://www.{DOM}/", kind="home", text=text, blocks=[text], scan=text, body=text)]
    s.strong = text.lower()
    s.postcodes = {"SE1 9ZZ": f"https://www.{DOM}/"} if postcodes is None else postcodes
    return s


def firm(**kw):
    return {"id": 1, "name": "OAK EXAMPLE BLOCKS LTD", "domain": DOM, "source": "companies_house",
            "company_no": NO.lstrip("0"), **kw}


@pytest.fixture
def ch(monkeypatch):
    calls = {"search": 0, "profile": []}
    state = {"search": [], "profiles": {NO: dict(REC)}}

    def search(ctx, q):
        calls["search"] += 1
        return list(state["search"])

    def profile(ctx, no):
        calls["profile"].append(no)
        return state["profiles"].get(no)

    monkeypatch.setattr(apis, "ch_search", search)
    monkeypatch.setattr(apis, "ch_profile", profile)
    monkeypatch.setattr(apis, "ch_officer_postcodes", lambda ctx, no: set())
    monkeypatch.setattr(fixflags, "ON", dict(fixflags.ON))
    return SimpleNamespace(calls=calls, state=state)


def test_search_misses_but_the_known_number_is_the_exact_company(ch):
    v = ndp.decide(CTX, firm(), make_site())
    assert v.ok and v.evidence["company_no"] == NO and v.evidence["postcode"] == "SE1 9ZZ"
    assert "finder's company number" in v.evidence["name"]
    assert ch.calls["profile"] == [NO]                                  # '9876543' asked as '09876543'


def test_switch_off_keeps_the_old_stop(ch):
    fixflags.ON["ndp_known_number"] = False
    v = ndp.decide(CTX, firm(), make_site())
    assert not v.ok and v.why == "no active company with exactly the website's name" and ch.calls["profile"] == []


@pytest.mark.parametrize("change", [
    {"name": "OAK EXAMPLE LETTINGS LTD"},              # the number's company has another name: never enough
    {"status": "dissolved"},                           # not active
    {"type": "limited-partnership"},                   # not a corporate body
])
def test_the_known_number_still_needs_every_strict_test(ch, change):
    ch.state["profiles"][NO].update(change)
    assert not ndp.decide(CTX, firm(), make_site()).ok


def test_registered_office_postcode_must_still_be_on_the_site(ch):
    v = ndp.decide(CTX, firm(), make_site(postcodes={"N1 1AA": f"https://www.{DOM}/"},
                                          text="Oak Example Blocks | Block management. Office: London N1 1AA."))
    assert not v.ok and v.why.startswith("name matches, but no postcode on the site is its registered office")


def test_no_known_number_no_extra_call(ch):
    for no in (None, "", "abc"):
        ch.calls["profile"].clear()
        assert not ndp.decide(CTX, firm(company_no=no), make_site()).ok and ch.calls["profile"] == []


def test_found_by_search_is_not_asked_twice(ch):
    ch.state["search"] = [dict(REC)]
    v = ndp.decide(CTX, firm(), make_site())
    assert v.ok and ch.calls["profile"] == [] and "finder's company number" not in v.evidence["name"]


def test_another_entity_on_the_site_still_stops_it(ch):
    v = ndp.decide(CTX, firm(), make_site(text="Oak Example Blocks | Block management. Office: London SE1 9ZZ. "
                                               "Oak Example Blocks is a trading name of Acme Holdings Ltd."))
    assert not v.ok and v.why.startswith("another entity")


@pytest.mark.parametrize("raw,want", [("1234567", "01234567"), ("SC123456", "SC123456"), ("sc 123456", "SC123456"),
                                      ("", None), (None, None), ("abc", None), ("123", None)])
def test_known_number_normalised(raw, want):
    assert ndp.known_number({"company_no": raw}) == want
