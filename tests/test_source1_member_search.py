"""SOURCE1 16 Dec: member-search registers (Property Redress Scheme, client money protection) as a firm source - off
until a person switches one on with its search call; polite fetcher only (robots, honest user agent); a refusal stops
the register 30 days; London + ~1 h only; no contact details kept; then the normal website finder / checker.
Offline (httpx MockTransport)."""
import json
from types import MappingProxyType
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from leadbot.finder import guess, member_search as MS
from leadbot.finder.guess import Guess
from leadbot.finder.store import Store
from leadbot.http import PoliteFetcher

API = "https://api.prs-members.test/v1/members?location={q}&page={page}"


def member(i, name, pc, web=""):
    return {"memberId": f"P{i}", "businessName": name, "address": {"line1": "1 High St", "postcode": pc},
            "website": web, "email": f"office{i}@example.com", "telephone": "020 7000 0000"}


@pytest.fixture
def web(ctx, tmp_path):
    state = {"answers": {}, "calls": [], "status": 200, "robots": "User-agent: *\nDisallow: /admin/\n", "posts": []}

    def handler(req):
        state["calls"].append(f"{req.method} {req.url}")
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text=state["robots"])
        if state["status"] != 200:
            return httpx.Response(state["status"], html="<title>Just a moment...</title>")
        if req.method == "POST":
            body = json.loads(req.content)
            state["posts"].append(body)
            return httpx.Response(200, json={"results": state["answers"].get((body["postcode"], 1), [])})
        q = parse_qs(urlparse(str(req.url)).query)
        key = (q["location"][0], int(q.get("page", ["1"])[0]))
        return httpx.Response(200, json={"total": 99, "results": state["answers"].get(key, [])})
    ctx.fetcher = PoliteFetcher(tmp_path / "cache", per_host_delay=0,
                                client=httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True))
    return state


def switch_on(ctx, **kw):
    ctx.tunables.set(["finder", "member_search"], {"prs": {"enabled": True, "search": API, **kw}}, "test")


def test_off_by_default_and_never_on_without_a_search_call(ctx, web, monkeypatch):
    # SOURCES-ON 17 Dec (tunables v23, Ray 14:26 UK 'switch on'): the repo's tunables switch PRS on, nothing else
    assert [n for n in MS.REGISTERS if MS.enabled(ctx, n)] == ["prs"]
    ctx.tunables.set(["finder", "member_search"], {}, "test")             # none configured: nothing on
    assert not any(MS.enabled(ctx, n) for n in MS.REGISTERS)
    assert MS.run(ctx) == {} and web["calls"] == [] and MS.pending(ctx) is False
    ctx.tunables.set(["finder", "member_search"], {"prs": {"enabled": True}}, "test")
    assert MS.enabled(ctx, "prs") is False                                 # on, but no search call: still off
    frozen = MappingProxyType({"prs": MappingProxyType({"enabled": "true", "search": API})})
    real = ctx.tunables.get
    monkeypatch.setattr(ctx.tunables, "get", lambda *k, default=None: frozen if k == ("finder", "member_search")
                        else real(*k, default=default))
    assert MS.enabled(ctx, "prs") is True and MS.cfg(ctx, "prs")["calls_per_run"] == 30   # read-only mappings work


def test_places_are_boroughs_towns_and_inner_london_districts(ctx):
    p = MS.places(ctx, {"search": API})
    assert "Croydon" in p and "Luton" in p and "SE1" in p and "WC2" in p and len(p) == len(set(p)) > 150
    geo = MS.places(ctx, {"search": "https://x.test/s?lat={lat}&lng={lng}"})
    assert geo[0].count(",") == 1 and len(geo) == 88                       # SafeAgent's London + ~1 h grid


def test_crawl_pages_keeps_our_area_and_never_stores_contacts(ctx, web):
    switch_on(ctx, max_pages=3)
    first = MS.places(ctx, MS.cfg(ctx, "prs"))
    first.sort()
    web["answers"][(first[0], 1)] = [member(1, "Acme Lettings", "SE1 1AA", "www.acme-lettings.co.uk"),
                                     member(2, "Far Away Lets", "LS1 1AA")]
    web["answers"][(first[0], 2)] = [member(3, "Kent Homes", "ME1 1AA")]
    out = MS.crawl(ctx, "prs", calls=4)
    assert out["calls"] == 4 and out["kept"] == 2 and out["new"] == 2 and "stopped" not in out
    # place 1: pages 1, 2 and the empty page 3 (3 calls); place 2: page 1 empty (1 call)
    rows = {r["mid"]: r for r in ctx.db.all("SELECT * FROM member_search_members")}
    assert set(rows) == {"P1", "P3"} and rows["P1"]["area"] == "SE"
    assert rows["P1"]["url"] == "https://www.acme-lettings.co.uk/"
    assert ctx.db.scalar("SELECT COUNT(*) FROM member_search_terms WHERE done=1") == 2
    dump = "\n".join(ctx.db.conn.iterdump())
    assert "example.com" not in dump and "020 7000" not in dump


def test_refusal_stops_the_register_for_30_days(ctx, web):
    switch_on(ctx)
    web["status"] = 403
    out = MS.crawl(ctx, "prs", calls=5)
    assert out["calls"] == 1 and "403" in out["stopped"]
    assert ctx.db.kv_get("member_search_blocked_until:prs") > ctx.now().date().isoformat()
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='source_error' AND source='member_search:prs'"))
    assert "no retry around it" in ev["error"]
    n = len(web["calls"])
    assert MS.crawl(ctx, "prs", calls=5)["stopped"] == "refused earlier - waiting" and len(web["calls"]) == n
    assert MS.pending(ctx) is False


def test_robots_refusal_also_stops(ctx, web):
    switch_on(ctx)
    web["robots"] = "User-agent: *\nDisallow: /v1/\n"
    assert MS.crawl(ctx, "prs", calls=3)["stopped"] == "robots.txt disallows"
    assert not [c for c in web["calls"] if "/v1/members" in c]


def test_post_search_the_page_itself_makes(ctx, web):
    ctx.tunables.set(["finder", "member_search"], {"cmp": {
        "enabled": True, "post": {"url": "https://api.prs-members.test/search", "json": {"postcode": "{q}",
                                                                                       "radius": 10}}}}, "test")
    first = sorted(MS.places(ctx, MS.cfg(ctx, "cmp")))[0]
    web["answers"][(first, 1)] = [member(7, "Oak Block Management Ltd", "KT1 1AA")]
    out = MS.crawl(ctx, "cmp", calls=1)
    assert out["kept"] == 1 and web["posts"] == [{"postcode": first, "radius": 10}]
    assert ctx.db.scalar("SELECT name FROM member_search_members WHERE register='cmp'") == "Oak Block Management Ltd"


def test_empty_answers_raise_an_alarm_for_a_changed_search(ctx, web):
    switch_on(ctx)
    out = MS.crawl(ctx, "prs", calls=MS.EMPTY_ALARM)
    assert out["found"] == 0
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='source_error' AND source='member_search:prs'"))
    assert "has the search call changed" in ev["error"]


def test_discover_listing_site_or_finder_then_checker(ctx, web, monkeypatch):
    switch_on(ctx)
    first = sorted(MS.places(ctx, MS.cfg(ctx, "prs")))[0]
    web["answers"][(first, 1)] = [member(1, "Acme Lettings", "SE1 1AA", "https://www.acme-lettings.co.uk/about"),
                                  {"memberId": "P2", "tradingName": "Birch Block", "companyName":
                                   "Birch Block Management Ltd", "postcode": "KT1 1AA"}]
    MS.crawl(ctx, "prs", calls=1)
    seen = {}

    def fake_many(c, items, workers=8):
        seen["items"], seen["workers"] = items, workers
        return [Guess("https://birchblock.co.uk/", 1, 0.1, "names the firm", {}, "postcode") for _ in items]
    monkeypatch.setattr(guess, "guess_many", fake_many)
    ids, stats = MS.discover(ctx, "prs", Store(ctx), 10)
    assert stats["added"] == 2 and stats["listing_site"] == 1 and stats["guessed"] == 1
    assert seen["items"] == [("Birch Block Management Ltd", None, "KT1 1AA", ["Birch Block"])]
    assert seen["workers"] == 16                                           # tunables v14
    firms = {r["website"]: r for r in ctx.db.all("SELECT * FROM firms WHERE source='directory:prs'")}
    assert set(firms) == {"https://www.acme-lettings.co.uk/", "https://birchblock.co.uk/"}
    f = firms["https://birchblock.co.uk/"]
    assert f["name"] == "Birch Block Management Ltd" and f["segment"] == "core" and f["keyword"] == "prs:KT"
    assert f["status"] == "found" and "PRS member" in f["firm_type"]
    assert MS.pending(ctx) is True                                         # places left in the sweep
    assert "added as a firm (checker next): 2" in MS.report(ctx.db)


def test_job_wired_urgent_only_while_work_is_left(ctx, web):
    import leadbot.main as m
    j = next(j for j in m.jobs() if j.name == "member_search")
    assert j.lane == "find" and j.urgent is not None
    ctx.tunables.set(["finder", "member_search"], {}, "test")
    assert m._member_search_urgent(ctx) is False                           # off: never urgent
    switch_on(ctx)
    assert m._member_search_urgent(ctx) is True                            # on, never searched
