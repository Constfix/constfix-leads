"""SafeAgent member agents as a source (IMP6, 16 Dec): the store locator's JSON through the polite fetcher (robots,
honest user agent), London + ~1 h only, no contact details stored, a refusal stops the source (no way around it),
full answers split into nearer points, then the normal website finder / checker. Offline (httpx MockTransport)."""
import json

import httpx
import pytest

from leadbot.finder import guess, safeagent as sa
from leadbot.finder.guess import Guess
from leadbot.finder.store import Store
from leadbot.http import PoliteFetcher

ROBOTS = "User-agent: *\nDisallow: /wp-admin/\nAllow: /wp-admin/admin-ajax.php\n"


def member(i, name, pc, url="", fax=""):
    return {"address": "1 High St", "store": name, "id": str(i), "zip": pc, "city": "London", "phone": "020 7000 0000",
            "email": f"lettings{i}@example.com", "fax": fax, "url": url, "lat": "51.5", "lng": "-0.1", "distance": 1.0}


@pytest.fixture
def web(ctx, tmp_path):
    state = {"answers": {}, "calls": [], "status": 200, "robots": ROBOTS, "default": []}

    def handler(req):
        state["calls"].append(str(req.url))
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text=state["robots"])
        if req.url.path == "/wp-admin/admin-ajax.php":
            if state["status"] != 200:
                return httpx.Response(state["status"], html="<title>Just a moment...</title>")
            key = (float(req.url.params["lat"]), float(req.url.params["lng"]))
            return httpx.Response(200, json=state["answers"].get(key, state["default"]))
        return httpx.Response(404)
    ctx.fetcher = PoliteFetcher(tmp_path / "cache", per_host_delay=0,
                                client=httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True))
    return state


def test_reads_only_names_postcodes_and_sites():
    text = json.dumps([member(1, "Acme Lettings &#038; Management", "SE1 1AA", "https://acme.co.uk", "Acme Lets Ltd"),
                       member(2, "Far Away Lets", "LS1 1AA"), {"id": "", "store": "x"}])
    ms = sa.members_of(text)
    assert ms[0] == {"sid": "1", "name": "Acme Lettings & Management", "legal_name": "Acme Lets Ltd",
                     "postcode": "SE1 1AA", "url": "https://acme.co.uk"}
    assert "email" not in ms[0] and "phone" not in ms[0] and len(ms) == 2
    with pytest.raises(ValueError):
        sa.members_of("<html>Just a moment</html>")


def test_grid_covers_london_and_an_hour():
    pts = sa.grid()
    assert len(pts) == 88
    assert any(abs(lat - 51.48) < 0.07 and abs(lng + 0.12) < 0.1 for lat, lng in pts)     # central London
    assert min(p[0] for p in pts) <= 51.13 and max(p[1] for p in pts) >= 0.7


def test_crawl_keeps_our_area_splits_full_answers_and_never_stores_contacts(ctx, web, monkeypatch):
    monkeypatch.setattr(sa, "MAX_RESULTS", 3)
    first = sa.grid()[0]
    web["answers"][first] = [member(1, "Acme Lettings", "SE1 1AA", "https://acme.co.uk"),
                             member(2, "Far Away Lets", "LS1 1AA"), member(3, "Kent Homes", "ME1 1AA")]
    out = sa.crawl(ctx, 2)
    assert out["calls"] == 2 and out["kept"] == 2 and out["new"] == 2
    rows = {r["sid"]: r for r in ctx.db.all("SELECT * FROM safeagent_members")}
    assert set(rows) == {"1", "3"} and rows["1"]["area"] == "SE"
    assert ctx.db.scalar("SELECT COUNT(*) FROM safeagent_points WHERE depth=1") == 4     # full answer -> 4 nearer
    dump = "\n".join(ctx.db.conn.iterdump())
    assert "example.com" not in dump and "020 7000" not in dump                          # no contact details kept


def test_refusal_stops_the_source_for_30_days(ctx, web):
    web["status"] = 403
    out = sa.crawl(ctx, 5)
    assert out["calls"] == 1 and "403" in out["stopped"]
    assert ctx.db.kv_get("safeagent_blocked_until") > ctx.now().date().isoformat()
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='source_error' AND source='safeagent'"))
    assert "no retry around it" in ev["error"]
    n = len(web["calls"])
    assert sa.crawl(ctx, 5)["stopped"] == "refused earlier - waiting" and len(web["calls"]) == n


def test_robots_refusal_also_stops(ctx, web):
    web["robots"] = "User-agent: *\nDisallow: /wp-admin/\n"
    out = sa.crawl(ctx, 3)
    assert out["stopped"] == "robots.txt disallows"
    assert not [c for c in web["calls"] if "admin-ajax" in c]                          # never asked


def test_discover_listing_site_or_finder_then_store(ctx, web, monkeypatch):
    web["default"] = []
    web["answers"][sa.grid()[0]] = [member(1, "Acme Lettings", "SE1 1AA", "https://www.acme-lettings.co.uk/about"),
                                    member(2, "Birch Block Management", "KT1 1AA", "", "Birch Block Management Ltd")]
    sa.crawl(ctx, 1)
    seen = {}

    def fake_guess(client, ua, name, no=None, postcode=None, alt_names=(), **kw):    # LEAD3: rolling pool
        seen.setdefault("items", []).append((name, no, postcode, list(alt_names)))
        return Guess("https://birchblock.co.uk/", 1, 0.1, "names the firm", {}, "postcode")
    monkeypatch.setattr(guess, "guess", fake_guess)
    ids, stats = sa.discover(ctx, Store(ctx), 10)
    assert stats["added"] == 2 and stats["listing_site"] == 1 and stats["guessed"] == 1
    assert seen["items"] == [("Birch Block Management Ltd", None, "KT1 1AA", ["Birch Block Management"])]
    firms = {r["website"]: r for r in ctx.db.all("SELECT * FROM firms WHERE source='directory:safeagent'")}
    assert set(firms) == {"https://www.acme-lettings.co.uk/", "https://birchblock.co.uk/"}
    f = firms["https://birchblock.co.uk/"]
    assert f["name"] == "Birch Block Management Ltd" and f["segment"] == "core" and f["keyword"] == "safeagent:KT"


def test_on_after_the_probe_and_switch_still_works(ctx):
    assert sa.enabled(ctx) is True                     # lead 16 Dec: probe clean, no terms of use published (v12)
    ctx.tunables.set(["finder", "safeagent"], False, "test")
    assert sa.enabled(ctx) is False and sa.run(ctx) == {"enabled": False}


def test_probe_prints_robots_terms_and_one_search(ctx, web):
    web["answers"][(51.5074, -0.1278)] = [member(1, "Acme Lettings", "SE1 1AA", "https://acme.co.uk")]
    lines = []
    assert sa.probe(ctx, out=lines.append) == 0
    text = "\n".join(lines)
    assert "robots.txt allows the search endpoint: True" in text and "1 members returned, 1 in our area" in text
    assert ctx.db.scalar("SELECT COUNT(*) FROM sqlite_master WHERE name='safeagent_members'") == 0   # nothing stored


def test_wiring():
    import importlib.util
    import sys
    from pathlib import Path
    import leadbot.main as m
    assert any(j.name == "safeagent" and j.lane == "find" for j in m.jobs())
    spec = importlib.util.spec_from_file_location("upd_core_sa", Path(__file__).parents[1] / "deploy/updater/core.py")
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core_sa"] = core
    spec.loader.exec_module(core)
    assert core.parse_request("leadbot finder.safeagent --probe\nleadbot finder.safeagent --report\n")
