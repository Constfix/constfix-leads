"""LEAD3 16 Dec (lead): the finder's existing 'name' proof hardened before the re-look-up pass runs at scale. Live
wrong sites from diag lead3-r-10 / r-13: LAUDERDALE PROPERTY MANAGEMENT -> fortlauderdalepropertymanagement.com (a
redirect), OAK & STONE LIVING -> oakandstoneliving.ca, EXECUTIVE HOMES -> executivehomes.com (Oklahoma), GET LIVING
holding companies -> getliving.com (the group site)."""
import httpx
import pytest

from leadbot.finder import guess as G
from leadbot.http import USER_AGENT
from tests.test_finder_supply import page


class Net:
    """Fake DNS + web with redirects: sites[host] = (status, html) or ('redirect', url)."""

    def __init__(self, sites):
        self.sites, self.hits = sites, []

    def resolves(self, host):
        return host in self.sites

    def handler(self, req):
        host = req.url.host
        self.hits.append((host, req.url.path))
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        got = self.sites.get(host)
        if not got:
            return httpx.Response(404)
        if got[0] == "redirect":
            return httpx.Response(301, headers={"location": got[1]})
        if req.url.path not in ("/", ""):
            return httpx.Response(404)
        return httpx.Response(got[0], html=got[1])


@pytest.fixture
def net(monkeypatch):
    def make(sites):
        n = Net(sites)
        monkeypatch.setattr(G, "resolves", n.resolves)
        return n, httpx.Client(transport=httpx.MockTransport(n.handler), follow_redirects=True)
    return make


US = ("<h1>Fort Lauderdale Property Management</h1><p>Lauderdale Property Management - homes and condos. Call (954) "
      "555-0142. 100 Las Olas Blvd, Fort Lauderdale, FL 33301</p>")


def test_a_redirect_to_another_firms_domain_is_not_taken_on_the_name(net):
    n, c = net({"lauderdalepropertymanagement.com": ("redirect", "https://fortlauderdalepropertymanagement.com/"),
                "fortlauderdalepropertymanagement.com": (200, page(US))})
    trace = []
    g = G.guess(c, USER_AGENT, "LAUDERDALE PROPERTY MANAGEMENT LIMITED", "07123456", "N1 1AA", trace=trace)
    assert g.site is None
    assert any("not enough" in str(t.get("result")) for t in trace)


def test_a_redirect_is_taken_when_the_final_site_proves_the_firm_itself(net):
    uk = page("<p>Acme Lettings is now part of Rosewood Property. Acme Lettings Ltd, company no. 07123456. "
              "12 High Street, Enfield EN2 6BE. 020 8123 4567</p>")
    n, c = net({"acmelettings.co.uk": ("redirect", "https://rosewood-property.co.uk/"),
                "rosewood-property.co.uk": (200, uk)})
    g = G.guess(c, USER_AGENT, "ACME LETTINGS LTD", "07123456", "EN2 6BE")
    assert g.site == "https://rosewood-property.co.uk/" and g.proof == "company_no"
    n, c = net({"acmelettings.co.uk": ("redirect", "https://acme-lettings.com/"),        # moved to another domain
                "acme-lettings.com": (200, page("<p>Acme Lettings - 12 High Street, Enfield EN2 6BE</p>"))})
    assert G.guess(c, USER_AGENT, "ACME LETTINGS LTD", None, "EN2 6BE").proof == "postcode"
    n, c = net({"acmelettings.co.uk": ("redirect", "https://acme-lettings.com/"),
                "acme-lettings.com": (200, page("<p>Acme Lettings - lettings in Enfield</p>"))})
    assert G.guess(c, USER_AGENT, "ACME LETTINGS LTD").site is None                   # the name alone: no


def test_same_domain_redirects_still_work(net):
    n, c = net({"acmelettings.co.uk": ("redirect", "https://www.acmelettings.co.uk/"),
                "www.acmelettings.co.uk": (200, page("<h1>Acme Lettings</h1><p>Enfield EN2 6BE</p>"))})
    g = G.guess(c, USER_AGENT, "ACME LETTINGS LTD")
    assert g.site == "https://www.acmelettings.co.uk/" and g.proof == "name"


def test_a_foreign_country_site_is_never_taken(net):
    ca = page("<h1>Oak &amp; Stone Living</h1><p>Oak &amp; Stone Living Ltd. Company No. 12345678</p>")
    n, c = net({"oakandstoneliving.co.uk": ("redirect", "https://www.oakandstoneliving.ca/"),
                "www.oakandstoneliving.ca": (200, ca)})
    assert G.guess(c, USER_AGENT, "OAK & STONE LIVING LTD", "12345678").site is None
    assert G.foreign_tld("oakandstoneliving.ca") and G.foreign_tld("acme.com.au") and G.foreign_tld("acme.ie")
    assert not any(G.foreign_tld(d) for d in ("acme.co.uk", "acme.com", "acme.london", "acme.uk", "acme.io",
                                              "acme.org.uk", "acme.net"))


OK_US = ("<h1>Executive Homes</h1><p>Executive Homes is Oklahoma's largest custom home builder. Call 405-555-0188. "
         "Edmond, OK 73013.</p><div data-x='\\u003Ca href \\u003CB E02OC'></div>")


def test_a_page_with_only_non_uk_contact_details_needs_the_company_number(net):
    n, c = net({"executivehomes.com": (200, page(OK_US))})
    assert G.non_uk_page(page(OK_US))
    assert G.guess(c, USER_AGENT, "EXECUTIVE HOMES LIMITED").site is None              # name: no
    n, c = net({"executivehomes.com": (200, page(OK_US + "<p>Company No. 04179443</p>"))})
    assert G.guess(c, USER_AGENT, "EXECUTIVE HOMES LIMITED", "04179443").proof == "company_no"
    uk = page("<h1>Executive Homes</h1><p>Lettings in Barnet. 020 8123 4567. Call +1 405 555 0188 from the US.</p>")
    assert not G.non_uk_page(uk)                                                      # a UK number: a UK page


def test_postcodes_count_only_as_strict_uk_postcodes_in_visible_text():
    junk = page("<p>Acme Lettings</p><div title='x'>\\u003Ca U003CA E02OC</div><p>ref en26bex9</p>")
    assert G.slug_evidence([junk])["postcodes"] == []
    assert G.slug_evidence([page("<p>12 High St, Enfield EN2 6BE</p>")])["postcodes"] == ["EN2 6BE"]
    # the registered postcode must be a postcode on the page, not letters inside another word
    assert G.proof_of(page("<p>Acme Lettings ref xen26bex</p>"), "ACME LETTINGS LTD", None, "EN2 6BE") != "postcode"
    assert G.proof_of(page("<p>Acme Lettings, Enfield EN2 6BE</p>"), "ACME LETTINGS LTD", None, "EN2 6BE") == "postcode"
    assert G.proof_of(page("<p>Acme Lettings, Enfield en2 6be</p>"), "ACME LETTINGS LTD", None, "EN2 6BE") == "postcode"
    assert G.proof_of(page("<p>Acme Lettings</p><script>var p='EN2 6BE'</script>"), "ACME LETTINGS LTD", None,
                      "EN2 6BE") != "postcode"


@pytest.mark.parametrize("name", ["GET LIVING GROUP (MIDDLEWOOD LOCKS) HOLDCO LIMITED",
                                  "GET LIVING (BIRMINGHAM) A & B LIMITED", "ACME PROPERTY HOLDINGS LIMITED",
                                  "ACME LETTINGS (NO. 2) LIMITED", "ACME ESTATES PROPCO LIMITED"])
def test_holding_and_project_companies_never_match_a_group_site_by_name(name):
    assert G.slug_forms(name) == []
    assert not G.slug_match("getliving.com", name)


def test_brackets_are_dropped_only_when_they_name_a_place():
    assert [f for f, _w in G.slug_forms("ANGLE PROPERTY (BATTERSEA PROJECT MANAGEMENT) LIMITED")] == \
        ["anglepropertybatterseaprojectmanagement"] * 2
    assert not G.slug_match("angleproperty.co.uk", "ANGLE PROPERTY (BATTERSEA PROJECT MANAGEMENT) LIMITED")
    assert not G.slug_match("hanover-residential.co.uk", "HANOVER RESIDENTIAL (TF) LIMITED")
    assert G.slug_match("smithsonsproperties.co.uk", "SMITH & SONS PROPERTIES (LONDON) LTD")
    assert G.slug_match("skrproperties.com", "SKR PROPERTIES - LETTINGS AND MANAGEMENT LTD")    # R1's example
