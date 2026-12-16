"""Finder tests: keyword bank, filters/dedupe, Brave, Places, Companies House, directories, run_discovery.
All HTTP goes through httpx.MockTransport injected into ctx.fetcher.client (no network)."""
import hashlib
import json

import httpx
import pytest

from leadbot.finder import brave, companies_house, directories, keywords, places, run_discovery
from leadbot.finder.store import Store, homepage, site_blocked



@pytest.fixture(autouse=True)
def _no_overpass_pause(monkeypatch):
    from leadbot.finder import osm as _osm
    monkeypatch.setattr(_osm, "PAUSE_S", 0)

def mock(ctx, handler):
    ctx.fetcher.client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    ctx.fetcher.per_host_delay = 0


def firm(ctx, domain):
    return ctx.db.one("SELECT * FROM firms WHERE domain=?", (domain,))


# ---------------- keyword bank ----------------
def test_keyword_bank_seed_pick_stats_variants_retire(ctx):
    assert keywords.seed(ctx) > 3000
    assert keywords.seed(ctx) == 0                                    # unchanged seeds: no-op
    db = ctx.db
    for src in ("brave", "places"):
        assert db.one("SELECT 1 FROM keywords WHERE query='block management company SE1' AND source=?", (src,))
    assert not db.one("SELECT 1 FROM keywords WHERE query='housing co-operative SE1'")
    assert db.scalar("SELECT weight FROM keywords WHERE query='kitchen installer Croydon' AND source='brave'") == 0.0   # sellers off at start
    assert db.scalar("SELECT COUNT(*) FROM keywords WHERE segment='portals' AND source='places'") == 0

    picked = keywords.pick(ctx, "places", 10)
    assert len({r["id"] for r in picked}) == 10
    keywords.mark_run(ctx, picked[0]["id"], 3)
    assert picked[0]["id"] not in {r["id"] for r in keywords.pick(ctx, "places", 5000)}   # cooldown

    q = "block management company Croydon"
    for i, (status, channel, notes) in enumerate([("verified", "form", '{"captcha": false}'),
                                                  ("contacted", "form", None), ("found", None, None),
                                                  ("verified", "email", None),                   # email only
                                                  ("verified", "form", '{"captcha": true}')]):   # CAPTCHA form
        db.execute("INSERT INTO firms(name, domain, source, keyword, status, channel, form_notes) VALUES (?,?,?,?,?,?,?)",
                   (f"F{i}", f"f{i}.co.uk", "brave", q, status, channel, notes))
    keywords.refresh_stats(ctx)
    row = db.one("SELECT * FROM keywords WHERE query=? AND source='brave'", (q,))
    assert (row["found"], row["verified"]) == (5, 2)            # only usable no-CAPTCHA form firms count (Ray)
    assert keywords.form_yield(ctx) == {"brave": 2}
    assert keywords.add_variants(ctx) >= 2
    parent = db.scalar("SELECT weight FROM keywords WHERE query='block management company Croydon' AND source='brave'")
    assert db.scalar("SELECT weight FROM keywords WHERE query='block managers Croydon' AND source='brave'") == \
        round(parent * 0.8, 4)                                           # variants: 0.8 x parent (tunable v4 weights)

    db.execute("UPDATE keywords SET runs=4 WHERE query IN ('managing agents for flats SE2', ?)", (q,))
    db.execute("INSERT INTO firms(name, domain, source, keyword, status) VALUES ('P','p.co.uk','places',"
               "'managing agents for flats SE2','found')")
    keywords.retire(ctx)
    retired = {(r["query"], r["source"]) for r in db.all("SELECT query, source FROM keywords WHERE retired=1")}
    assert ("managing agents for flats SE2", "brave") in retired         # 4 runs, nothing verified
    assert ("managing agents for flats SE2", "places") not in retired    # a firm still waits for the checker
    assert (q, "brave") not in retired                        # has verified firms


# ---------------- filters and dedupe ----------------
def test_store_filters_and_dedupe(ctx):
    for d in ["rightmove.co.uk", "facebook.com", "savills.co.uk", "camden.gov.uk", "foo.wixsite.com",
              "uk.linkedin.com", "find-and-update.company-information.service.gov.uk"]:
        assert site_blocked(d), d
    assert not site_blocked("acmeblocks.co.uk")
    st = Store(ctx)
    assert st.name_blocked("Rendall and Rittner Limited")
    assert st.name_blocked("Foxtons Lettings Ltd")
    assert st.name_blocked("Neon Properties London")              # alias in brackets on the exclude list
    assert not st.name_blocked("Acme Block Management Ltd")
    assert not st.domain_new("chestertons.co.uk")                 # seed exclude list
    used = ctx.db.scalar("SELECT domain FROM contact_history WHERE domain IS NOT NULL LIMIT 1")
    assert not st.domain_new(used)                                # forms-used firms are not new leads
    fid = st.add(name="Acme", website="https://www.acmeblocks.co.uk/contact", source="brave", keyword="k")
    f = firm(ctx, "acmeblocks.co.uk")
    assert f["id"] == fid and f["website"] == "https://www.acmeblocks.co.uk/" and f["status"] == "found"
    assert st.add(name="Acme 2", website="http://acmeblocks.co.uk", source="places") is None
    assert st.add(name="Acme 3", website="https://lettings.acmeblocks.co.uk/", source="brave") is None
    assert st.add(name="Acme Lettings", website="https://acme-lettings.co.uk", source="places") is not None
    ctx.db.suppress("domain", "stopped.co.uk", "test", "test")
    assert st.add(name="Stopped", website="https://www.stopped.co.uk", source="brave") is None
    ev = ctx.db.one("SELECT * FROM events WHERE type='found' AND firm_id=?", (fid,))
    assert ev["source"] == "brave" and json.loads(ev["data"])["keyword"] == "k"


def test_store_run_and_daily_caps(ctx):
    ctx.tunables.set(["finder"], {"places_per_run": 2, "places_per_day": 3}, "test")
    a = Store(ctx)
    assert a.take("places") and a.take("places") and not a.take("places")      # per run
    b = Store(ctx)
    assert b.take("places") and not b.take("places")                           # per day (3 used today)


# ---------------- Brave ----------------
BRAVE_RESULTS = [
    {"url": "https://www.rightmove.co.uk/x", "title": "Rightmove"},
    {"url": "https://www.facebook.com/acme", "title": "Acme | Facebook"},
    {"url": "https://www.savills.co.uk/services", "title": "Savills Block Management"},
    {"url": "https://www.chestertons.co.uk/", "title": "Chestertons"},
    {"url": "https://www.acmeblocks.co.uk/block-management", "title": "Property Agent in London · Greater London Properties",
     "description": "Snippet text that must never be stored"},
    {"url": "https://acmeblocks.co.uk/about", "title": "About Acme"},
    {"url": "https://www.croydon.gov.uk/housing", "title": "Croydon Council"},
    {"url": "https://zeta-pm.co.uk/", "title": "Zeta Property Management - Block Management Company Croydon"},
]


ACME_HOME = ('<html><head><title>Block management in Croydon | Acme Blocks</title>'
             '<meta property="og:site_name" content="Acme Blocks Ltd"></head><body>Hello</body></html>')


def test_brave_discovery_filters_dedupes_and_records_budget(ctx):
    """LEAD3 (Brave's terms): a result is a transient pointer - the firm keeps its own homepage and the name its own
    home page gives (og:site_name), or its domain as a placeholder; never the result's title, snippet or URL."""
    ctx.settings.brave_key = "test-brave-key"
    seen, pages = [], []

    def handler(req):
        if req.url.host != "api.search.brave.com":
            pages.append(str(req.url))
            if req.url.path == "/robots.txt":
                return httpx.Response(404)
            if req.url.host == "www.acmeblocks.co.uk" and req.url.path == "/":
                return httpx.Response(200, html=ACME_HOME)
            return httpx.Response(404)
        assert req.headers["X-Subscription-Token"] == "test-brave-key"
        assert req.url.params["country"] == "GB" and req.url.params["count"] == "20"
        seen.append(req.url.params["q"])
        return httpx.Response(200, json={"web": {"results": BRAVE_RESULTS}})

    mock(ctx, handler)
    keywords.seed(ctx)
    st = Store(ctx)
    st.caps["brave"] = 2
    ids = brave.discover(ctx, st, 10)
    assert len(seen) == 2 and len(ids) == 2
    assert {ctx.db.scalar("SELECT domain FROM firms WHERE id=?", (i,)) for i in ids} == {"acmeblocks.co.uk",
                                                                                       "zeta-pm.co.uk"}
    f = firm(ctx, "acmeblocks.co.uk")
    assert f["source"] == "brave" and f["keyword"] == seen[0] and f["name"] == "Acme Blocks Ltd"   # its og:site_name
    assert f["website"] == "https://www.acmeblocks.co.uk/"                       # its homepage, not the result URL
    assert f["area"] and f["firm_type"] and f["area"] not in f["firm_type"]
    assert firm(ctx, "zeta-pm.co.uk")["name"] == "zeta-pm.co.uk"                 # no page: domain placeholder
    assert "https://www.acmeblocks.co.uk/" in pages and not any("block-management" in u for u in pages)
    kept = json.dumps([dict(r) for r in ctx.db.all("SELECT * FROM firms")] +
                      [dict(r) for r in ctx.db.all("SELECT * FROM events")] +
                      [dict(r) for r in ctx.db.all("SELECT * FROM ray_queue")], default=str)
    for res in BRAVE_RESULTS:                                  # nothing only the result had is kept anywhere
        assert res["title"] not in kept
        assert res["url"] not in kept or res["url"] == homepage(res["url"])      # only a firm's own homepage
    assert "Snippet text" not in kept and "Greater London Properties" not in kept
    assert ctx.budget.units_used("brave") == 2
    assert ctx.db.scalar("SELECT runs FROM keywords WHERE query=? AND source='brave'", (seen[0],)) == 1
    st2 = Store(ctx)
    ctx.settings.brave_key = None
    assert brave.discover(ctx, st2, 10) == [] and len(seen) == 2          # no key: no request


def test_brave_portals_templates_are_never_searched_nor_queued_for_ray(ctx):
    """LEAD3: the 'portals' keywords stored result titles and URLs as Ray-queue tasks; they no longer run."""
    ctx.settings.brave_key = "test-brave-key"
    seen = []

    def handler(req):
        if req.url.host == "api.search.brave.com":
            seen.append(req.url.params["q"])
            return httpx.Response(200, json={"web": {"results": [
                {"url": "https://peabody.org.uk/suppliers", "title": "Supplier registration - Peabody"}]}})
        return httpx.Response(404)

    mock(ctx, handler)
    keywords.seed(ctx)
    assert ctx.db.scalar("SELECT COUNT(*) FROM keywords WHERE source='brave' AND segment='portals' AND weight>0")
    ctx.db.execute("UPDATE keywords SET weight=0 WHERE source='brave' AND segment!='portals'")
    st = Store(ctx)
    st.caps["brave"] = 5
    assert brave.discover(ctx, st, 10) == [] and seen == []
    assert not hasattr(brave, "portal_hits")
    assert not ctx.db.all("SELECT 1 FROM ray_queue WHERE kind='portal'")


# ---------------- Places ----------------
def test_places_discovery(ctx):
    ctx.settings.places_key = "test-places-key"
    calls = []

    def handler(req):
        assert req.method == "POST" and req.url.path == "/v1/places:searchText"
        assert req.headers["X-Goog-Api-Key"] == "test-places-key"
        assert "places.websiteUri" in req.headers["X-Goog-FieldMask"]
        body = json.loads(req.content)
        assert body["regionCode"] == "GB" and body["pageSize"] == 20 and body["textQuery"]
        calls.append(body["textQuery"])
        return httpx.Response(200, json={"places": [
            {"id": "ChIJ1", "displayName": {"text": "Omega Lettings"}, "websiteUri": "https://www.omegalets.co.uk/",
             "businessStatus": "OPERATIONAL", "formattedAddress": "1 High St, London"},
            {"id": "ChIJ2", "displayName": {"text": "Closed Co"}, "websiteUri": "https://closed.co.uk/",
             "businessStatus": "CLOSED_PERMANENTLY"},
            {"id": "ChIJ3", "displayName": {"text": "No Site"}, "businessStatus": "OPERATIONAL"},
            {"id": "ChIJ4", "displayName": {"text": "Zoopla"}, "websiteUri": "https://www.zoopla.co.uk/"},
        ]})

    mock(ctx, handler)
    keywords.seed(ctx)
    st = Store(ctx)
    st.caps["places"] = 1
    ids = places.discover(ctx, st, 10)
    assert len(calls) == 1 and len(ids) == 1
    f = firm(ctx, "omegalets.co.uk")
    assert f["place_id"] == "ChIJ1" and f["source"] == "places" and f["postcode"] is None
    assert json.loads(ctx.db.scalar("SELECT data FROM events WHERE firm_id=?", (f["id"],)))["name_placeholder"]
    assert ctx.budget.units_used("places") == 1


# ---------------- Companies House ----------------
def test_care_of():
    assert companies_house.care_of({"address_line_1": "C/O Acme Block Management Ltd, 1 High St"}) == \
        "Acme Block Management Ltd"
    assert companies_house.care_of({"premises": "c/o Beta Estates 12 Long Lane"}) == "Beta Estates"
    assert companies_house.care_of({"care_of": "Gamma PM Limited"}) == "Gamma PM Limited"
    assert companies_house.care_of({"address_line_1": "C/O Smith & Co Chartered Accountants"}) is None
    assert companies_house.care_of({"address_line_1": "12 High Street"}) is None


def test_companies_house_sic_and_rmc_care_of(ctx, monkeypatch):
    from leadbot.finder import guess
    monkeypatch.setattr(guess, "resolves", lambda host: False)        # free finder misses: Brave fallback used
    ctx.settings.companies_house_key = "test-ch-key"
    ctx.settings.brave_key = "test-brave-key"
    brave_qs = []
    rmcs = [{"company_name": "1-3 PARK ROAD RMC LIMITED", "company_number": "R1", "company_status": "active",
             "registered_office_address": {"address_line_1": "C/O Acme Block Management Ltd, 1 High St",
                                           "locality": "London"}},
            {"company_name": "5 ELM COURT LIMITED", "company_number": "R2", "company_status": "active",
             "registered_office_address": {"address_line_1": "c/o Smith & Co Accountants", "locality": "London"}},
            {"company_name": "7 ELM COURT LIMITED", "company_number": "R3", "company_status": "active",
             "registered_office_address": {"premises": "C/O ACME BLOCK MANAGEMENT LTD", "locality": "London"}}]
    agents = [{"company_name": "BETA ESTATES LIMITED", "company_number": "02", "company_status": "active",
               "registered_office_address": {"locality": "London"}},
              {"company_name": "GAMMA PROPERTY MANAGEMENT LTD", "company_number": "03", "company_status": "active",
               "registered_office_address": {"locality": "London", "postal_code": "N1 1AA"}},
              {"company_name": "12 HIGH STREET HOLDINGS LTD", "company_number": "04", "company_status": "active"},
              {"company_name": "RENDALL & RITTNER LIMITED", "company_number": "05", "company_status": "active"}]
    brave_map = {"acme": [{"url": "https://www.acmeblocks.co.uk/about", "title": "Acme Block Management | London"}],
                 "gamma": [{"url": "https://gammapm.co.uk/", "title": "Gamma Property Management"}],
                 "beta": [{"url": "https://www.yell.com/b", "title": "Beta Estates - Yell"},
                          {"url": "https://unrelated.co.uk/", "title": "Some other firm"}]}

    def handler(req):
        if req.url.host == "api.search.brave.com":
            q = req.url.params["q"]
            brave_qs.append(q)
            return httpx.Response(200, json={"web": {"results": next(
                (v for k, v in brave_map.items() if k in q.lower()), [])}})
        assert req.url.host == "api.company-information.service.gov.uk"
        assert req.headers["authorization"].startswith("Basic ")
        if req.url.path == "/search/companies":
            return httpx.Response(200, json={"items": [{"title": "ACME BLOCK MANAGEMENT LTD",
                                  "company_number": "01234567", "company_status": "active",
                                  "address": {"locality": "London", "postal_code": "SE1 1AA"}}]})
        p = req.url.params
        assert p["company_status"] == "active" and p["location"] == "London"
        return httpx.Response(200, json={"items": rmcs if p["sic_codes"] == "98000" else agents})

    mock(ctx, handler)
    companies_house._seed(ctx)
    ctx.db.execute("UPDATE keywords SET weight=0 WHERE source='companies_house' "
                   "AND query NOT IN ('sic:98000 London ~2015', 'sic:68320 London ~2015')")
    ids = companies_house.discover(ctx, Store(ctx), 10)
    acme, gamma = firm(ctx, "acmeblocks.co.uk"), firm(ctx, "gammapm.co.uk")
    assert len(ids) == 2 and acme and gamma
    assert acme["company_no"] == "01234567" and acme["segment"] == "core" and "managing agent" in acme["firm_type"]
    assert gamma["company_no"] == "00000003" and gamma["postcode"] == "N1 1AA" and gamma["source"] == "companies_house"
    assert not ctx.db.one("SELECT 1 FROM firms WHERE company_no='02'")     # no website found: not inserted
    assert sorted(q.split()[0].lower() for q in brave_qs) == ["acme", "beta", "gamma"]   # one lookup per agent
    kw = ctx.db.scalar("SELECT id FROM keywords WHERE query='sic:68320 London ~2015'")
    assert ctx.db.kv_get(f"ch_cursor:{kw}") == "0"                          # short page: wrapped round
    assert ctx.db.scalar("SELECT last_run FROM keywords WHERE id=?", (kw,))  # finished slice: cooldown


# ---------------- directories ----------------
LIST1 = """<html><body><nav><a href="/member/99">Sponsor</a></nav><div class="results">
<a href="/member/1">Alpha</a> <a href="/member/2">Bravo</a> <a href="/member/3">Charlie</a>
<a href="https://twitter.com/dir">Tweet</a></div><a href="/list?page=2">Next</a></body></html>"""
LIST2 = '<div class="results"><a href="/member/4">Delta</a></div>'
PROFILES = {
    "/member/1": '<h1>Alpha Lettings Ltd</h1><a href="https://facebook.com/a">fb</a>'
                 '<a href="https://alphalettings.co.uk/">Visit website</a>',
    "/member/2": '<h1>Bravo</h1><a href="https://one.co.uk">one</a><a href="https://two.co.uk">two</a>',
    "/member/3": '<h1>Charlie</h1><a href="https://charlie.co.uk">Website</a>',
    "/member/4": '<h1>Delta Block Management</h1><a href="http://www.deltablocks.co.uk">www.deltablocks.co.uk</a>',
    "/member/99": '<h1>Sponsor</h1><a href="https://sponsor.co.uk">Website</a>',
}


def test_directory_crawler_fixture(ctx):
    paths = []

    def handler(req):
        paths.append((req.url.host, req.url.path))
        if req.url.host == "blocked.example":
            return httpx.Response(403, text="Access denied")
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /member/3\n")
        if req.url.path == "/list":
            return httpx.Response(200, text=LIST2 if req.url.params.get("page") == "2" else LIST1)
        if req.url.path in PROFILES:
            return httpx.Response(200, text=PROFILES[req.url.path])
        return httpx.Response(404)

    mock(ctx, handler)
    cfgs = [{"name": "testdir", "segment": "core", "firm_type": "agent", "areas": None,
             "start_urls": ["https://dir.example/list"], "profile": r"/member/\d+", "scope": ".results"},
            {"name": "blockdir", "segment": "core", "areas": None, "start_urls": ["https://blocked.example/list"],
             "profile": r"/m/"}]
    ctx.tunables.set(["directories"], cfgs, "test")
    ids = directories.discover(ctx, Store(ctx), 10)
    assert {ctx.db.scalar("SELECT domain FROM firms WHERE id=?", (i,)) for i in ids} == {"alphalettings.co.uk",
                                                                                       "deltablocks.co.uk"}
    f = firm(ctx, "alphalettings.co.uk")
    assert f["name"] == "Alpha Lettings Ltd" and f["source"] == "directory:testdir"
    assert ("dir.example", "/member/3") not in paths            # robots.txt respected
    assert ("dir.example", "/member/99") not in paths           # outside the scope element
    assert ctx.db.kv_get("dir_blocked:blockdir")                # blocked site skipped for 30 days
    n = len(paths)
    assert directories.discover(ctx, Store(ctx), 10) == []
    assert paths[n:] == []          # blocked directory skipped; crawled listing in its 14-day cooldown


# ---------------- run_discovery ----------------
def test_run_discovery_paused_and_no_keys(ctx):
    mock(ctx, lambda req: httpx.Response(404))
    ctx.tunables.set(["sources", "directories"], 0.8, "test: directories on")
    ctx.db.kv_set("paused", "1")
    assert run_discovery(ctx, 10) == []
    ctx.db.kv_set("paused", "0")
    assert run_discovery(ctx, 10) == []                          # only directories (all 404 here); no crash
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='discovery_run'"))
    assert set(ev["by_source"]) == {"ch_bulk", "osm", "directories"}      # the free sources without keys


def test_run_discovery_mixes_paid_sources_within_max(ctx):
    ctx.settings.brave_key, ctx.settings.places_key = "b", "p"

    def handler(req):
        if req.url.host == "api.search.brave.com":
            h = hashlib.md5(req.url.params["q"].encode()).hexdigest()[:8]
            return httpx.Response(200, json={"web": {"results": [
                {"url": f"https://b{h}{i}.co.uk/", "title": f"Firm {h}{i}"} for i in range(3)]}})
        if req.url.host == "places.googleapis.com":
            h = hashlib.md5(req.content).hexdigest()[:8]
            return httpx.Response(200, json={"places": [
                {"id": f"P{h}{i}", "displayName": {"text": "X"}, "websiteUri": f"https://p{h}{i}.co.uk"}
                for i in range(3)]})
        return httpx.Response(404)

    mock(ctx, handler)
    ids = run_discovery(ctx, 5)
    assert len(ids) == 5
    by = {r["source"]: r["n"] for r in ctx.db.all("SELECT source, COUNT(*) n FROM firms GROUP BY source")}
    assert by == {"brave": 3, "places": 2}
    assert ctx.budget.units_used("brave") == 1 and ctx.budget.units_used("places") == 1


# ---------------- Ray's own emails (agent 3, 15 Dec) ----------------
def test_domain_new_and_rays_own_emails(ctx):
    from datetime import datetime, timedelta
    from leadbot.context import UK
    ctx.now = lambda: datetime(2026, 12, 15, 10, 0, tzinfo=UK)
    st = Store(ctx)

    def hist(domain, day, channel="email_ray", source="ray_sent", replied=0):
        ctx.db.execute("INSERT INTO contact_history(domain, firm_name, channel, contacted_on, source, replied) "
                       "VALUES (?,?,?,?,?,?)", (domain, None, channel, day, source, replied))

    hist("oldray.co.uk", "2026-11-01")                                   # Ray emailed 44 days ago, no reply
    hist("newray.co.uk", "2026-12-10")                                   # 5 days ago
    hist("edge.co.uk", (datetime(2026, 12, 15) - timedelta(days=30)).date().isoformat())   # exactly 30 days
    hist("replied.co.uk", "2026-10-01", source="ray_inbox", replied=1)   # they answered Ray: his conversation
    hist("formed.co.uk", "2026-10-01", channel="form", source="forms_used:sent")  # a form long ago
    hist("both.co.uk", "2026-10-01")
    hist("both.co.uk", "2026-12-12")                                     # emailed again recently
    assert st.domain_new("oldray.co.uk")                                 # comes back as a lead
    assert not st.domain_new("newray.co.uk")
    assert not st.domain_new("edge.co.uk")                               # strictly older than the gap only
    assert not st.domain_new("replied.co.uk")
    assert not st.domain_new("formed.co.uk")                             # other channels still block (rotation does those)
    assert not st.domain_new("both.co.uk")
    assert st.add(name="Old Ray Lettings Ltd", website="https://oldray.co.uk", source="test") is not None


def test_directory_page_budget_is_600_a_day(ctx):
    st = Store(ctx)
    assert Store.DEFAULT_DAILY["directory_pages"] == 600         # the code default
    assert st.daily["directory_pages"] == 1800                   # tunables v15 (SOURCE1: 600 was used up by ~01:00 UTC)
    ctx.tunables.set(["finder", "directory_pages_per_day"], 450, "test")
    assert Store(ctx).daily["directory_pages"] == 450


def test_finder_never_stores_email_addresses():
    """Email addresses only come from the checker (validated there); no finder module writes contacts."""
    import pathlib
    import leadbot.finder as pkg
    for f in pathlib.Path(pkg.__file__).parent.glob("*.py"):
        text = f.read_text()
        assert "INSERT INTO contacts" not in text and "INTO contacts(" not in text, f.name
