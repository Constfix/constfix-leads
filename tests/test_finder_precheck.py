"""Contact-page pre-check, OSM night window, bulk hit-rate ordering + doctor hit rates."""
import json
from datetime import datetime

import httpx
import pytest

from leadbot.context import UK
from leadbot.finder import ch_bulk, guess, osm
from leadbot.finder.doctor import report
from leadbot.finder.precheck import classify, precheck_job
from leadbot.finder.store import Store
from tests.test_finder_supply import mock, page

PLAIN = page('<form action="/send"><input name="name"><textarea name="message"></textarea><button>Send</button></form>')
CAPTCHA = page('<form><textarea name="m"></textarea><div class="g-recaptcha" data-sitekey="x"></div></form>')
SEARCH_ONLY = page('<form action="/search"><input name="q"></form>')


@pytest.fixture(autouse=True)
def _no_overpass_pause(monkeypatch):
    monkeypatch.setattr(osm, "PAUSE_S", 0)


def test_classify():
    assert classify(PLAIN) == "plain"
    assert classify(CAPTCHA) == "captcha"
    assert classify(SEARCH_ONLY) == "none"
    assert classify(page('<script src="https://www.google.com/recaptcha/api.js"></script>' + PLAIN)) == "captcha"
    assert classify("") is None


def test_precheck_moves_check_priority(ctx):
    sites = {"alder.co.uk": {"/contact": PLAIN}, "birch.co.uk": {"/contact-us": CAPTCHA},
             "cedar.co.uk": {}, "dove.co.uk": {"/contact": PLAIN}}
    hits = []

    def handler(req):
        host = req.url.host
        hits.append((host, req.url.path))
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /\n") if host == "dove.co.uk" \
                else httpx.Response(404)
        html = sites.get(host, {}).get(req.url.path)
        return httpx.Response(200, html=html) if html else httpx.Response(404)

    mock(ctx, handler)
    st = Store(ctx)
    ids = {d: st.add(name=f"{d.split('.')[0].title()} Lettings Ltd", website=f"https://{d}/", source="osm",
                     segment="core") for d in sites}
    before = {d: ctx.db.scalar("SELECT score FROM firms WHERE id=?", (i,)) for d, i in ids.items()}
    out = precheck_job(ctx)
    assert (out["plain"], out["captcha"], out["none"], out["unknown"]) == (1, 1, 1, 1)
    after = {d: ctx.db.scalar("SELECT score FROM firms WHERE id=?", (i,)) for d, i in ids.items()}
    assert after["alder.co.uk"] == pytest.approx(before["alder.co.uk"] + 0.3)
    assert after["birch.co.uk"] == pytest.approx(before["birch.co.uk"] - 0.3)
    assert after["cedar.co.uk"] == pytest.approx(before["cedar.co.uk"] - 0.3)    # no form after 2 probes
    assert after["dove.co.uk"] == pytest.approx(before["dove.co.uk"])             # robots.txt says no: untouched
    assert ("dove.co.uk", "/contact") not in hits
    assert precheck_job(ctx)["firms"] == 0                                        # once per firm
    assert ctx.db.kv_get(f"precheck:{ids['alder.co.uk']}") == "plain"


def test_osm_night_window(ctx):
    posts = []

    def handler(req):
        if req.url.path.endswith("/api/status"):
            return httpx.Response(200, text="2 slots available now.")
        posts.append(req.url.host)
        return httpx.Response(200, json={"elements": []})

    mock(ctx, handler)
    ctx.now = lambda: datetime(2026, 12, 16, 14, 0, tzinfo=UK)
    assert osm.prefetch_job(ctx) is None and posts == []                          # day: no prefetch
    for _ in range(osm.DAY_QUERIES + 3):
        osm.discover(ctx, Store(ctx), 5)
    assert len(posts) == osm.DAY_QUERIES                                          # day: a few live queries only
    ctx.now = lambda: datetime(2026, 12, 17, 3, 0, tzinfo=UK)
    out = osm.prefetch_job(ctx)
    assert out["tile"] and out["elements"] == 0 and len(posts) == osm.DAY_QUERIES + 1   # night: next tile
    assert "overpass.private.coffee" not in " ".join(osm.OVERPASS)


def test_bulk_queue_goes_by_hit_rate(ctx):
    ch_bulk.ensure_table(ctx)
    rows = []
    for i in range(60):                                       # finished rows: E groups find websites, RG rarely
        rows.append((f"1{i:07d}", f"Alder {i} Lettings", "68320", "core", "E", 3, "done",
                     "https://x.co.uk/" if i % 2 else None))
        rows.append((f"2{i:07d}", f"Birch {i} Lettings", "68320", "core", "RG", 3, "done",
                     "https://y.co.uk/" if i % 20 == 0 else None))
    for i in range(10):                                       # waiting rows, same score in both groups
        rows.append((f"3{i:07d}", f"Cedar {i} Lettings", "68320", "core", "RG", 3, "new", None))
        rows.append((f"4{i:07d}", f"Dove {i} Lettings", "68320", "core", "E", 3, "new", None))
    ctx.db.conn.executemany("INSERT INTO ch_bulk(company_no, name, sic, segment, area, score, state, site) "
                            "VALUES (?,?,?,?,?,?,?,?)", rows)
    f = ch_bulk.group_factors(ctx)
    assert f["68320 E"] > 1.0 > f["68320 RG"]
    batch = ch_bulk.next_batch(ctx.db, [], 10, f)
    assert all(r["area"] == "E" for r in batch)               # best-yield group first
    assert [r["company_no"] for r in ch_bulk.next_batch(ctx.db, [], 10)][:1] == ["30000000"]   # no factors: by number
    hr = ch_bulk.hit_rates(ctx)
    assert hr["by"]["area"]["inner London"] == [60, 30]
    text = report(ctx)
    assert "bulk website hit rate: 33/120" in text and "inner London 30/60 = 50%" in text
    assert "best groups: 68320 E 50% of 60" in text


def test_rescore_puts_strong_names_and_inner_london_first(ctx):
    ch_bulk.ensure_table(ctx)
    ctx.db.conn.executemany("INSERT INTO ch_bulk(company_no, name, sic, segment, area, score, state, incorporated) "
                            "VALUES (?,?,?,?,?,?,?,?)",
                            [("01", "ALDER BLOCK MANAGEMENT LTD", "68320", "core", "E", 1, "new", "01/01/2010"),
                             ("02", "BIRCH SURVEYORS LTD", "68320", "core", "RG", 1, "new", "01/01/2010")])
    assert ch_bulk.rescore(ctx) == 2 and ch_bulk.rescore(ctx) == 0
    s = {r["company_no"]: r["score"] for r in ctx.db.all("SELECT company_no, score FROM ch_bulk")}
    assert s["01"] == 3 + 1 + 1 and s["02"] == 3                 # agent words 3, +strong name, +inner London


def test_weak_sic_held_back_everywhere_strong_sic_first(ctx):
    """Live 15 Dec: 98000 ~1%, 74909 12%, overall 5%. A small new group of a weak SIC must be held back even with
    no rows of its own, and a small group of a strong SIC pushed forward (two-level smoothing)."""
    ch_bulk.ensure_table(ctx)
    rows = []
    def done(prefix, sic, area, n, every):
        for i in range(n):
            rows.append((f"{prefix}{i:06d}", f"Firm {prefix}{i} Lettings", sic, "core", area, 3, "done",
                         "https://x.co.uk/" if every and i % every == 0 else None))
    done("A", "98000", "SE", 300, 100)        # 1%
    done("B", "74909", "SW", 200, 8)          # 12.5%
    done("C", "68320", "N", 600, 20)          # 5%
    for i in range(10):                       # waiting, same score, in areas with no finished rows of their own
        rows.append((f"W{i:05d}", f"Rmc {i} Ltd", "98000", "core", "NW", 3, "new", None))
        rows.append((f"X{i:05d}", f"Fire {i} Consultants Ltd", "74909", "finders", "E", 3, "new", None))
        rows.append((f"Y{i:05d}", f"Lett {i} Lettings Ltd", "68320", "core", "W", 3, "new", None))
    ctx.db.conn.executemany("INSERT INTO ch_bulk(company_no, name, sic, segment, area, score, state, site) "
                            "VALUES (?,?,?,?,?,?,?,?)", rows)
    f = ch_bulk.group_factors(ctx)
    assert f["sic:98000"] < 0.5 < 1.5 < f["sic:74909"]
    assert f["98000 SE"] < 0.5 and f["74909 SW"] > 1.5
    batch = ch_bulk.next_batch(ctx.db, [], 30, f)
    order = [r["sic"] for r in batch]
    assert order[:10] == ["74909"] * 10 and order[-10:] == ["98000"] * 10     # strong SIC first, weak last


def test_plain_name_proved_on_contact_page(ctx, monkeypatch):
    """Plain names need the company number or registered postcode; small firms often print them only on the
    contact page. The homepage must already show the name's distinctive word, and only then is /contact-us read."""
    from tests.test_finder_supply import Web, mock, page
    from leadbot.http import USER_AGENT
    web = Web({"milligan.co.uk": (200, page("<h1>Milligan</h1><p>Lettings in Ealing</p>"), 0),
               "manrin.co.uk": (200, page("<h1>Garden furniture</h1>"), 0)})
    base = web.handler
    def handler(req):
        if req.url.host == "milligan.co.uk" and req.url.path == "/contact-us":
            return __import__("httpx").Response(200, html=page("Milligan Ltd, Company No. 07123456, W5 2AA"))
        if req.url.host == "manrin.co.uk" and req.url.path in ("/contact-us", "/contact"):
            return __import__("httpx").Response(200, html=page("Manrin Ltd 07999999"))
        return base(req)
    monkeypatch.setattr(guess, "resolves", web.resolves)
    mock(ctx, handler)
    c = ctx.fetcher.client
    g = guess.guess(c, USER_AGENT, "MILLIGAN LIMITED", "07123456", "W5 2AA")
    assert g.site == "https://milligan.co.uk/" and g.reason == "proof on /contact-us"
    g2 = guess.guess(c, USER_AGENT, "MANRIN LIMITED", "07999999", None)
    assert g2.site is None                                                   # homepage never names the firm
    assert ("manrin.co.uk", "/contact-us") not in web.hits                  # so its contact page isn't read
    assert guess.guess(c, USER_AGENT, "MILLIGAN LIMITED").site is None      # no number/postcode: no proof possible


def test_extra_domain_shapes_tried_last():
    from leadbot.finder.guess import candidates
    c = candidates("MILLIGAN LIMITED")
    assert c[:2] == ["milligan.co.uk", "milligan.com"] and c[-3:] == ["milliganltd.co.uk", "milliganlondon.co.uk",
                                                                      "milliganuk.co.uk"]
