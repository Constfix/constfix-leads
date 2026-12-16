"""Free lead supply (15 Dec): name filter before any network work, free website finder (guess.py) with time box
and hit rate, Companies House year slices worked through over runs without repeats, OpenStreetMap source,
JavaScript directories (render path). No network: httpx.MockTransport + a fake DNS resolver."""
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from leadbot.finder import companies_house, directories, guess, keywords, osm, run_discovery
from leadbot.finder.store import Store



@pytest.fixture(autouse=True)
def _no_overpass_pause(monkeypatch):
    from leadbot.finder import osm as _osm
    monkeypatch.setattr(_osm, "PAUSE_S", 0)

def mock(ctx, handler):
    ctx.fetcher.client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    ctx.fetcher.per_host_delay = 0


def page(body, title="Home"):
    return f"<html><head><title>{title}</title></head><body>{body}</body></html>"


# ---------------------------------------------------------------- names (no network)
LIVE_SAMPLE_SKIPS = [   # 15 Dec server sample: none of these are buyers
    "J J RADFORD PLUMBING & PROPERTY MAINTENANCE LTD", "ELFA CLEANING LTD", "BTU (INSTALLATION & MAINTENANCE) LTD",
    "POINT CLEANING LTD", "RBS CONTRACTS LTD", "PAWESOME PRINTS DOG WALKING LTD", "V CLEAN SOLUTIONS LTD",
    "SYNERGY SECURITY LTD", "BRITBUILD LTD", "SERVEO INDUSTRIA UK LTD",
    "SMITH PROPERTIES LTD", "KHAN INVESTMENTS LTD", "ABC HOLDINGS LTD", "1-3 PARK ROAD MANAGEMENT LIMITED",
    "ELM COURT (MANAGEMENT) LIMITED", "ROSE LODGE MANAGEMENT LTD", "PARKVIEW RTM COMPANY LIMITED",
    "KINGS COURT RESIDENTS ASSOCIATION LIMITED", "14 ALBERT ROAD FREEHOLD LIMITED", "OAK CAPITAL VENTURES LTD"]
KEEPS = ["ACME BLOCK MANAGEMENT LTD", "URANG PROPERTY MANAGEMENT LIMITED", "HARROW ESTATES LTD",
         "SMITH PROPERTIES & LETTINGS LTD", "CAPITAL BLOCK MANAGEMENT LTD", "MAKE IT HOME LETTINGS LTD",
         "PRIME BUILDING MANAGEMENT LTD", "J SMITH LTD", "THE PROPERTY TEAM LONDON LTD"]


def test_relevance_skips_before_any_network():
    for n in LIVE_SAMPLE_SKIPS:
        assert guess.relevance(n)[0] == 0, n
    for n in KEEPS:
        assert guess.relevance(n)[0] > 0, n
    assert guess.relevance("ACME BLOCK MANAGEMENT LTD")[0] > guess.relevance("J SMITH LTD")[0]   # agent words first
    assert guess.relevance("PRIME LIVING LTD", "68209")[0] > 0                     # operator name
    assert guess.relevance("PATEL ENTERPRISES LTD", "68209")[0] == 0               # SPV landlord under 68209


def test_candidates_most_likely_first():
    c = guess.candidates("ACME BLOCK MANAGEMENT LTD")
    assert c[0] == "acmeblockmanagement.co.uk" and "acmeblock.co.uk" in c[:3] and "acmebm.co.uk" in c
    assert len(c) <= 13 and len(set(c)) == len(c)                                    # 10 + 3 fallback shapes
    h = guess.candidates("HARROW ESTATES LTD")
    assert "harrow.co.uk" not in h and h[0] == "harrowestates.co.uk"               # a place name alone is no domain


def test_names_firm():
    assert guess.names_firm(page("<p>Acme Block Management Ltd, est. 1998</p>"), "ACME BLOCK MANAGEMENT LTD", None, None)
    assert guess.names_firm(page("<footer>Registered in England No. 07123456</footer>"), "X LTD", "07123456", None)
    assert not guess.names_firm(page("<h1>acmeblockmanagement.co.uk is for sale!</h1>"),
                                "ACME BLOCK MANAGEMENT LTD", None, None, domain="acmeblockmanagement.co.uk")
    assert not guess.names_firm(page("<h1>Welcome to foxhill.co.uk</h1>"), "FOXHILL LTD", None, None,
                                domain="foxhill.co.uk")                            # the domain alone proves nothing
    assert guess.names_firm(page("<p>Foxhill Lettings, 2 High St, Ealing W5 2AA</p>"), "FOXHILL LETTINGS LTD",
                            None, "W5 2AA")
    assert not guess.names_firm(page("<p>Acme Blocks, Manchester M1 1AA</p>"), "ACME BLOCK MANAGEMENT LTD",
                                None, "E8 1AA")


# ---------------------------------------------------------------- the free finder
class Web:
    """Fake DNS + web: sites[host] = (status, html, delay_s); robots[host] = robots.txt text."""

    def __init__(self, sites, robots=None):
        self.sites, self.robots, self.hits, self.dns = sites, robots or {}, [], []

    def resolves(self, host):
        self.dns.append(host)
        return host in self.sites

    def handler(self, req):
        host = req.url.host
        self.hits.append((host, req.url.path))
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text=self.robots[host]) if host in self.robots else httpx.Response(404)
        status, html, delay = self.sites.get(host, (404, "", 0))
        if delay:
            time.sleep(delay)
        return httpx.Response(status, html=html)


def test_guess_finds_the_firm_respects_robots_and_time_box(ctx, monkeypatch):
    web = Web({"acmeblockmanagement.co.uk": (200, page("<h1>Acme Block Management</h1>"), 0),
               "www.westonelettings.co.uk": (200, page("<p>West One Lettings Ltd, Co. No. 01234567</p>"), 0),
               "slowfirmlettings.co.uk": (200, page("Slow Firm Lettings"), 3.0),
               "hiddenagent.co.uk": (200, page("Hidden Agent"), 0)},
              robots={"hiddenagent.co.uk": "User-agent: *\nDisallow: /\n"})
    monkeypatch.setattr(guess, "resolves", web.resolves)
    mock(ctx, web.handler)
    from leadbot.http import USER_AGENT
    c = ctx.fetcher.client
    assert guess.guess(c, USER_AGENT, "ACME BLOCK MANAGEMENT LTD").site == "https://acmeblockmanagement.co.uk/"
    assert guess.guess(c, USER_AGENT, "WEST ONE LETTINGS LTD", "01234567").site == "https://www.westonelettings.co.uk/"
    g = guess.guess(c, USER_AGENT, "HIDDEN AGENT LTD")
    assert g.site is None and ("hiddenagent.co.uk", "/") not in web.hits           # robots.txt said no
    t = time.monotonic()
    g = guess.guess(c, USER_AGENT, "SLOW FIRM LETTINGS LTD", deadline_s=1.5)
    assert time.monotonic() - t < 4.5                                                # time box holds


def test_guess_many_hit_rate_and_no_false_positives(ctx, monkeypatch):
    sites, real = {}, []
    for i, word in enumerate(["alder", "birchwood", "cedarline", "dovecote", "elmstead", "fernhill", "gorsedale",
                              "hollybank", "ivydene", "junipero", "kestrelton", "larchmont"]):
        name = f"{word.upper()} PROPERTY MANAGEMENT LTD"
        host = f"{word}propertymanagement.co.uk" if i % 3 else f"www.{word}pm.co.uk"
        sites[host] = (200, page(f"<h1>{word.title()} Property Management</h1><p>Block managers in London</p>"), 0)
        real.append((name, host.removeprefix("www.")))
    parked = []
    for word in ["mapleton", "nettlebed", "oakhurst", "pinegate"]:
        sites[f"{word}lettings.co.uk"] = (200, page(f"{word}lettings.co.uk - this domain is for sale"), 0)
        sites[f"{word}lettings.com"] = (200, page("<h1>Pinegate Bakery</h1>" if word == "pinegate" else "Hello"), 0)
        parked.append(f"{word.upper()} LETTINGS LTD")
    nothing = [f"{w.upper()} ESTATES LTD" for w in ("quillbrook", "rowanfield", "sorrelby", "thistlewood")]
    web = Web(sites)
    monkeypatch.setattr(guess, "resolves", web.resolves)
    mock(ctx, web.handler)
    names = [n for n, _ in real] + parked + nothing
    t = time.monotonic()
    res = guess.guess_many(ctx, [(n, None, None) for n in names], workers=8)
    took = time.monotonic() - t
    found = {n: g.site for n, g in zip(names, res) if g.site}
    assert len(found) == len(real)                                         # hit rate 12/20 here = every real site
    for n, host in real:
        assert host in found[n], (n, found.get(n))
    assert not any(n in found for n in parked + nothing)                   # no false positives
    assert took < 10


# ---------------------------------------------------------------- Companies House
def company(name, no, pc="E8 1AA", town="London"):
    return {"company_name": name, "company_number": no, "company_status": "active",
            "registered_office_address": {"locality": town, "postal_code": pc}}


def test_site_hints_and_captcha_sites_skipped(ctx, monkeypatch):
    assert guess.site_hints('<script src="/wp-content/plugins/contact-form-7/x.js"></script>') == \
        {"wordpress": True, "cf7": True}
    assert guess.site_hints('<script src="https://www.google.com/recaptcha/api.js?render=abc"></script>')["captcha"]
    ctx.settings.companies_house_key = "k"
    items = [company("ALDER LETTINGS LTD", "01000001"), company("BIRCH LETTINGS LTD", "01000002")]
    web = Web({"alderlettings.co.uk": (200, page("<h1>Alder Lettings</h1><script src='/wp-content/x.js'>"
                                                 "</script><div class='wpcf7'></div>"), 0),
               "birchlettings.co.uk": (200, page("<h1>Birch Lettings</h1><div class='g-recaptcha'></div>"), 0)})
    monkeypatch.setattr(guess, "resolves", web.resolves)
    mock(ctx, lambda req: httpx.Response(200, json={"items": items})
         if req.url.host == "api.company-information.service.gov.uk" else web.handler(req))
    companies_house._seed(ctx)
    ctx.db.execute("UPDATE keywords SET weight=0 WHERE source='companies_house' AND query!='sic:68320 Croydon'")
    ids = companies_house.discover(ctx, Store(ctx), 10)
    assert [ctx.db.scalar("SELECT domain FROM firms WHERE id=?", (i,)) for i in ids] == ["alderlettings.co.uk"]
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='found' AND firm_id=?", (ids[0],)))
    assert ev["site_hints"] == {"wordpress": True, "cf7": True}
    assert ctx.db.kv_get("ch_seen:01000002")                    # CAPTCHA site: not looked at again


def test_companies_house_slices_filters_and_no_repeats(ctx, monkeypatch):
    ctx.settings.companies_house_key = "k"
    good = [company(f"{w.upper()} BLOCK MANAGEMENT LTD", f"0{i:07d}") for i, w in enumerate(
        ["alder", "birch", "cedar", "dove", "wren", "fern", "gorse", "holly", "ivy", "juniper"])]
    junk = [company(n, f"9{i:07d}") for i, n in enumerate(LIVE_SAMPLE_SKIPS[:10])]
    items = [x for pair in zip(good, junk) for x in pair]                           # 20 companies, 10 worth a look
    sites = {f"{c['company_name'].split()[0].lower()}blockmanagement.co.uk":
             (200, page(f"<h1>{c['company_name'].split()[0].title()} Block Management</h1>"), 0) for c in good[:6]}
    web = Web(sites)
    monkeypatch.setattr(guess, "resolves", web.resolves)
    calls = []

    def handler(req):
        if req.url.host == "api.company-information.service.gov.uk":
            p = dict(req.url.params)
            calls.append(p)
            if p.get("sic_codes") == "68310":
                return httpx.Response(400, json={"error": "bad"})                  # a broken slice
            start, size = int(p["start_index"]), int(p["size"])
            return httpx.Response(200, json={"items": items[start:start + size] if p["sic_codes"] == "68320" else []})
        return web.handler(req)

    mock(ctx, handler)
    monkeypatch.setattr(companies_house, "PAGE", 8)
    monkeypatch.setattr(companies_house, "PAGES_PER_SLICE_RUN", 5)      # small pages: several a run (live: 1 x 500)
    monkeypatch.setattr(companies_house, "CHUNK", 4)
    companies_house._seed(ctx)
    db = ctx.db
    db.execute("UPDATE keywords SET weight=0 WHERE source='companies_house' "
               "AND query NOT IN ('sic:68320 London ~2015', 'sic:68310 London ~2015')")
    kw = db.scalar("SELECT id FROM keywords WHERE query='sic:68320 London ~2015'")
    assert (db.scalar("SELECT weight FROM keywords WHERE query='sic:68320 London'") or 0) == 0  # year slices instead
    assert db.one("SELECT 1 FROM keywords WHERE query='sic:68320 Orpington'")                # outer-London post towns
    assert not companies_house.allowed_code("sic:81100 Guildford")                         # FM = competitors

    ids1 = companies_house.discover(ctx, Store(ctx), 2)                             # stops part-way: max_new
    assert len(ids1) == 2
    assert db.kv_get(f"ch_cursor:{kw}") not in (None, "0")                         # cursor kept ...
    assert db.scalar("SELECT last_run FROM keywords WHERE id=?", (kw,)) is None      # ... and no cooldown yet
    bad = db.scalar("SELECT id FROM keywords WHERE query='sic:68310 London ~2015'")
    ids2 = companies_house.discover(ctx, Store(ctx), 50)                            # carries on to the end
    assert len(ids1) + len(ids2) == 6
    assert db.kv_get(f"ch_cursor:{kw}") == "0" and db.scalar("SELECT last_run FROM keywords WHERE id=?", (kw,))
    assert db.scalar("SELECT retired FROM keywords WHERE id=?", (bad,)) == 1          # broken query retired
    slice_calls = [c for c in calls if c.get("sic_codes") == "68320"]
    assert all(c["incorporated_from"] == "2015-01-01" and c["incorporated_to"] == "2015-12-31" for c in slice_calls)
    junk_hosts = {h for h in web.dns if any(w in h for w in ("cleaning", "plumbing", "security", "holdings",
                                                             "investments", "rtm", "residents"))}
    assert junk_hosts == set()                                                      # junk never reached DNS
    stats = json.loads(db.kv_get(f"finder_ch_stats:{ctx.now().date()}"))
    assert stats["companies"] >= 20 and stats["skip_name"] + stats.get("skip_blocked", 0) >= 10 and stats["guessed"] == 6

    # the slice comes round again after its cooldown: nothing is looked up twice
    db.execute("UPDATE keywords SET last_run=datetime('now','-20 days') WHERE id=?", (kw,))
    n_dns = len(web.dns)
    assert companies_house.discover(ctx, Store(ctx), 50) == []
    assert len(web.dns) == n_dns


def test_brave_fallback_is_rationed(ctx, monkeypatch):
    ctx.settings.companies_house_key, ctx.settings.brave_key = "k", "b"
    monkeypatch.setattr(guess, "resolves", lambda h: False)
    items = [company(f"{w.upper()} ESTATES LTD", f"0{i:07d}") for i, w in enumerate(
        ["aa", "alder", "birch", "cedar", "dove", "elm", "fern", "gorse", "holly", "ivy", "juniper", "kestrel"])]
    items += [company("J SMITH LTD", "08888888")]                                       # score 1: never Brave
    brave_qs = []

    def handler(req):
        if req.url.host == "api.search.brave.com":
            brave_qs.append(req.url.params["q"])
            return httpx.Response(200, json={"web": {"results": []}})
        return httpx.Response(200, json={"items": items})

    mock(ctx, handler)
    companies_house._seed(ctx)
    ctx.db.execute("UPDATE keywords SET weight=0 WHERE source='companies_house' AND query!='sic:68320 Croydon'")
    companies_house.discover(ctx, Store(ctx), 50)
    assert 0 < len(brave_qs) <= 8 and not any(q.startswith("J Smith") for q in brave_qs)


# ---------------------------------------------------------------- OpenStreetMap
def osm_el(i, name, website=None, **tags):
    t = {"name": name, "shop": "estate_agent", **tags}
    if website:
        t["website"] = website
    return {"type": "node", "id": i, "tags": t}


def test_osm_source(ctx, monkeypatch):
    monkeypatch.setattr(osm, "PAUSE_S", 0)
    els = [osm_el(1, "Alder Lettings", "www.alderlettings.co.uk", **{"addr:postcode": "E8 1AA"}),
           osm_el(2, "Foxtons", "https://www.foxtons.co.uk/branch", **{"brand:wikidata": "Q5476496"}),
           osm_el(3, "No Website Estates"),
           osm_el(4, "Birch Block Management", "https://birchbm.co.uk/contact", office="property_management"),
           osm_el(5, "Cedar Homes", "https://cedarhomes.london"),
           osm_el(6, "Zoopla listing", "https://www.zoopla.co.uk/agents/x")]
    posts = []

    def handler(req):
        if req.url.path.endswith("/api/status"):
            return httpx.Response(200, text="Connected as: 1\nRate limit: 2\n2 slots available now.\n")
        assert req.url.host == "overpass-api.de" and req.method == "POST"
        posts.append(req.content.decode())
        return httpx.Response(200, json={"elements": els if len(posts) == 1 else []})

    mock(ctx, handler)
    first = osm.discover(ctx, Store(ctx), 2)
    assert len(first) == 2 and len(posts) == 1 and "estate_agent" in posts[0]
    rest = osm.discover(ctx, Store(ctx), 10)                    # same tile from the cache: no second query for it
    doms = {ctx.db.scalar("SELECT domain FROM firms WHERE id=?", (i,)) for i in first + rest}
    assert {"alderlettings.co.uk", "birchbm.co.uk", "cedarhomes.london"} <= doms
    assert not ctx.db.one("SELECT 1 FROM firms WHERE domain IN ('foxtons.co.uk','zoopla.co.uk')")
    b = ctx.db.one("SELECT * FROM firms WHERE domain='birchbm.co.uk'")
    assert b["source"] == "osm" and b["website"] == "https://birchbm.co.uk/" and "property management" in b["firm_type"]
    tile = osm.tiles()[0][0]
    assert ctx.db.scalar("SELECT last_run FROM keywords WHERE query=? AND source='osm'", (tile,))   # tile done
    assert len(osm.tiles()) >= 20


def test_run_discovery_uses_osm_without_any_key(ctx):
    mock(ctx, lambda req: httpx.Response(200, json={"elements": [osm_el(1, "Dove Lettings", "dovelettings.co.uk")]}))
    ids = run_discovery(ctx, 5)
    assert ids and ctx.db.scalar("SELECT source FROM firms WHERE id=?", (ids[0],)) == "osm"


# ---------------------------------------------------------------- JavaScript directories
LISTING = """<div id="results"><div class="card"><h3>Wren Block Management</h3>
<a href="https://www.wrenbm.co.uk/">Website</a><a href="/member/wren">Profile</a></div>
<div class="card"><h3>Fern Lettings</h3><a href="https://twitter.com/fern">Twitter</a></div>
<div class="card"><h3>Gorse Estates</h3><a href="https://gorse-estates.co.uk">www.gorse-estates.co.uk</a></div></div>"""


class FakeRenderer:
    def __init__(self, ctx):
        self.ctx, self.urls, self.closed = ctx, [], False

    def get(self, url, wait_for=None):
        from leadbot.http import Page
        self.urls.append((url, wait_for))
        return Page(url, url, 200, LISTING if "find" in url else "")

    def close(self):
        self.closed = True


def test_directories_off_by_default_and_render_cards(ctx, monkeypatch):
    # live-checked directories are on (TPI step 21; LCA, FIA, IPLA step 22; TPO step 23) + RICS (guarded); rest off
    on = ["tpi", "tpo", "lca", "fia", "ipla", "rics"]
    assert [c["name"] for c in directories.DIRECTORIES if c.get("enabled") is not False] == on
    assert [c["name"] for c in directories.configs(ctx)] == on
    made = []
    monkeypatch.setattr(directories, "RENDERER", lambda c: made.append(FakeRenderer(c)) or made[-1])
    cfg = {"name": "jsdir", "render": True, "segment": "core", "firm_type": "agent", "areas": None,
           "start_urls": ["https://dir.example/find?x=1"], "profile": r"/member/", "cards": ".card",
           "wait_for": ".card"}
    ctx.tunables.set(["directories"], [cfg], "test")
    ids = directories.discover(ctx, Store(ctx), 10)
    doms = {ctx.db.scalar("SELECT domain FROM firms WHERE id=?", (i,)) for i in ids}
    assert doms == {"wrenbm.co.uk", "gorse-estates.co.uk"}
    assert ctx.db.scalar("SELECT name FROM firms WHERE domain='wrenbm.co.uk'") == "Wren Block Management"
    assert made and made[0].closed and made[0].urls == [("https://dir.example/find?x=1", ".card")]
    assert directories.enable(ctx, "jsdir", False) and directories.configs(ctx) == []
    ctx.tunables.set(["directories"], None, "test")
    assert directories.enable(ctx, "atac") and [c["name"] for c in directories.configs(ctx)] == [
        "tpi", "tpo", "lca", "fia", "ipla", "atac", "rics"]                       # list order


# ---------------------------------------------------------------- the real headless browser
JS_PAGE = """<html><body><div id="r"></div><script>
setTimeout(function(){document.getElementById('r').innerHTML =
 '<div class="card"><h3>Holly Property Management</h3><a href="https://hollypm.co.uk/">Website</a></div>';}, 300);
</script></body></html>"""


class _H(BaseHTTPRequestHandler):
    def do_GET(self):
        body = ("User-agent: *\nDisallow: /private\n" if self.path == "/robots.txt" else JS_PAGE).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain" if self.path == "/robots.txt" else "text/html")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def test_renderer_runs_javascript_and_respects_robots(ctx):
    pytest.importorskip("playwright.sync_api")
    if not os.environ.get("CHROME_PATH") and Path("/usr/bin/google-chrome").exists():
        os.environ["CHROME_PATH"] = "/usr/bin/google-chrome"
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    from leadbot.finder.render import Renderer
    r = Renderer(ctx, delay=0)
    try:
        try:
            p = r.get(base + "/find", wait_for=".card")
        except Exception as e:                      # no browser in this environment
            pytest.skip(f"no headless browser: {e}")
        if p.error and "Error" in (p.error or ""):
            pytest.skip(f"no headless browser: {p.error}")
        assert p.ok and "Holly Property Management" in p.text                       # filled in by JavaScript
        assert directories.cards(p.text, p.final_url, ".card")[0][0] == "Holly Property Management"
        blocked = r.get(base + "/private")
        assert blocked.error == "robots.txt disallows" and r.pages == 1
    finally:
        r.close()
        srv.shutdown()
