"""ENH2 (16 Dec, coordinator): a member directory (Propertymark 'find an expert') is built as a source ONLY if robots.txt
allows its public listing pages and its terms don't forbid automated reading. tools.sitepolicy checks that read-only
from the server. Fake site, no network."""
import importlib.util
import sys
from pathlib import Path

import pytest

from leadbot.audit import RODB
from leadbot.finder import directories as D
from leadbot.http import Page
from leadbot.tools import sitepolicy as SP

BASE = "https://www.pm.test"
START = f"{BASE}/find-an-expert.html"
ROBOTS = ("User-agent: GPTBot\nDisallow: /\n\nUser-agent: *\nDisallow: /*?searchQuery=\nDisallow: /search.html?sortBy=\n"
          f"Sitemap: {BASE}/sitemap.xml\n")
CARD = ('<div class="card"><h3>{name}</h3><p>{addr}</p><a href="/company/{slug}.html">View profile</a></div>')
LISTING = ("<html><body><p>Displaying 12,952 result(s)</p>"
           '<form action="/search.html" method="get"><input name="searchQuery"><button>Search</button></form>'
           + CARD.format(name="Oak Lettings Ltd", addr="1 High St, London SE1 1AA", slug="oak-lettings-1")
           + CARD.format(name="Pennine Homes", addr="2 Deansgate, Manchester M1 1AA", slug="pennine-homes-2")
           + CARD.format(name="Known Estates", addr="3 Station Rd, Croydon CR0 1AA", slug="known-estates-3")
           + '<button data-url="/search.html?sortBy=name&page=2">Load more</button>'
           + '<script>var cfg = {"endpoint": "/search.html?sortBy=name"};</script>'
           + '<footer><a href="/terms-of-use.html">Terms of use</a><a href="/privacy.html">Privacy</a></footer>'
           + "</body></html>")
TERMS_BAN = ("<html><body><h1>Terms of use</h1><p>You may view and print pages for your own use. You must not use any "
             "robot, spider, scraper or other automated means to access the site without our prior written "
             "permission. These terms are governed by English law.</p></body></html>")
TERMS_OK = ("<html><body><h1>Terms</h1><p>Content may be copied for non-commercial purposes with credit. "
            "We are not liable for errors.</p></body></html>")
SITEMAP = f"<urlset><url><loc>{BASE}/about.html</loc></url><url><loc>{BASE}/news/a.html</loc></url></urlset>"


class Client:
    def __init__(self, robots):
        self.robots = robots

    def get(self, url, timeout=None):
        return type("R", (), {"status_code": 200 if self.robots else 404, "text": self.robots or ""})()


class Fetcher:
    def __init__(self, pages, robots=ROBOTS):
        self.pages, self.client, self.gets = pages, Client(robots), []

    def get(self, url, use_cache=True):
        self.gets.append(url)
        body = self.pages.get(url)
        return Page(url, url, 200, body) if body is not None else Page(url, url, 404, "")


@pytest.fixture
def pm(monkeypatch):
    cfg = {"name": "pmtest", "enabled": False, "segment": "core", "firm_type": "letting agent", "areas": None,
           "start_urls": [START], "profile": r"^/company/[\w-]+\.html$", "scope": None}
    monkeypatch.setattr(D, "DIRECTORIES", D.DIRECTORIES + [cfg])
    return cfg


def test_propertymark_like_site_stops_location_search_and_load_more_disallowed_terms_ban(ctx, pm):
    ctx.db.insert("INSERT INTO firms(name, domain, source, status) VALUES ('Known Estates','known.test','tpo','verified')")
    f = Fetcher({START: LISTING, f"{BASE}/terms-of-use.html": TERMS_BAN, f"{BASE}/sitemap.xml": SITEMAP,
                 START + "?page=2": LISTING})
    text = SP.report(RODB(ctx.db.path), "pmtest", fetcher=f)
    assert "Disallow: /*?searchQuery=" in text and "start URL: ALLOWED" in text
    assert "search form: https://www.pm.test/search.html?searchQuery=London -> DISALLOWED (location search)" in text
    assert "button[data-url]: https://www.pm.test/search.html?sortBy=name&page=2 -> DISALLOWED" in text
    assert not any("searchQuery" in u or "sortBy" in u for u in f.gets)      # never requested
    assert "3 profile links, 3 with a postcode" in text
    assert "cards on page 1: 3; postcode 3; in London + ~1 h 2; of those new to us (by name) 1" in text
    assert "Oak Lettings Ltd" in text and "same members (ignored)" in text
    assert "!! You must not use any robot, spider, scraper" in text
    assert "=> STOP: the terms look like they forbid automated reading" in text
    assert f"{BASE}/privacy.html" not in f.gets


def test_no_allowed_listing_route_is_a_stop_even_with_harmless_terms(ctx, pm):
    f = Fetcher({START: LISTING, f"{BASE}/terms-of-use.html": TERMS_OK, f"{BASE}/sitemap.xml": SITEMAP,
                 START + "?page=2": LISTING})
    text = SP.report(RODB(ctx.db.path), "pmtest", fetcher=f)
    assert "no passage banning automated access found" in text
    assert "=> STOP: no allowed way to list members past the first page (3 profiles as served)" in text


def test_real_allowed_pagination_gives_a_route_and_an_estimate(ctx, pm):
    page2 = LISTING.replace("oak-lettings-1", "birch-lets-9").replace("Oak Lettings Ltd", "Birch Lets")
    f = Fetcher({START: LISTING, f"{BASE}/terms-of-use.html": TERMS_OK, f"{BASE}/sitemap.xml": SITEMAP,
                 START + "?page=2": page2})
    text = SP.report(RODB(ctx.db.path), "pmtest", fetcher=f)
    assert "1 not on page 1 -> REAL PAGINATION" in text
    assert "=> ALLOWED ROUTE: full-list pagination; estimate ~8635 in-area members, ~8635 new to us" in text


def test_robots_refusing_the_listing_stops_before_reading_it(ctx, pm):
    f = Fetcher({START: LISTING}, robots="User-agent: *\nDisallow: /\n")
    text = SP.report(RODB(ctx.db.path), "pmtest", fetcher=f)
    assert "start URL: DISALLOWED" in text and "=> STOP: robots.txt refuses the listing page itself." in text
    assert START not in f.gets


def test_terms_ban_detection():
    keep, ban = SP.terms_passages(TERMS_BAN)
    assert len(ban) == 1 and ban[0].startswith("You must not use any robot")
    assert SP.terms_passages(TERMS_OK)[1] == []


def test_allowlist_has_the_report():
    upd = Path(__file__).resolve().parents[1] / "deploy" / "updater"
    sys.path.insert(0, str(upd))
    core = sys.modules.get("core")
    if core is None or not hasattr(core, "parse_request"):
        spec = importlib.util.spec_from_file_location("core", upd / "core.py")
        core = importlib.util.module_from_spec(spec)
        sys.modules["core"] = core
        spec.loader.exec_module(core)
    assert core.parse_request("leadbot tools.sitepolicy --source propertymark --sitemaps 6\n")[0].args == \
        ["tools.sitepolicy", "--source", "propertymark", "--sitemaps", "6"]
    with pytest.raises(core.RequestRejected):
        core.parse_request("leadbot tools.sitepolicy --source https://evil.test\n")
