"""R2 round 9 card D (lead 16 Dec): Brave name look-ups '"<registered name>" <registered town>' for the best 'worth
finding' Companies House rows (68310 / 68320, strong agent name, 2+ years, no website yet), OFF behind limits
finder.brave_pool_share (0). Brave's results are POINTERS only (its storage clause): they give candidate domains for
the website finder, which needs the hardened proof on the firm's OWN site - company number, or registered name +
registered postcode; never a name alone, never a foreign country domain. Nothing of a result is stored. While on,
today's share is held back from keyword discovery; off, keyword discovery keeps everything."""
import json

import httpx
import pytest

from leadbot.finder import brave, brave_pool as P, ch_bulk, guess

POOL = [  # company number, name, SIC, town, postcode, incorporated
    ("08123456", "OAKMERE LETTINGS LIMITED", "68310", "ENFIELD", "EN2 6AA", "01/01/2015"),
    ("08200002", "BIRCHFIELD PROPERTY MANAGEMENT LTD", "68320", "HARROW", "HA1 1AA", "01/01/2016"),
    ("08300003", "CEDARWOOD LETTINGS LTD", "68310", "ILFORD", "IG1 1AA", "01/01/2017"),
    ("08400004", "PINE HOLDINGS LETTINGS LTD", "68310", "BARNET", "EN5 5AA", "01/01/2015"),    # SPV word: never
    ("15500005", "NEWLY LETTINGS LTD", "68310", "BARNET", "EN5 5AB", "01/03/2026"),             # under 2 years: never
]
TITLE = "Oakmere Lettings Enfield - Reviews on Yell"           # a result title: must never be stored
SITES = {
    "oakmerelettings.co.uk": "<html><head><title>Oakmere Lettings</title></head><body><h1>Oakmere Lettings</h1>"
                             "<p>Letting and management in Enfield.</p><footer>Oakmere Lettings Limited, company no. "
                             "08123456, 12 Church Street, Enfield EN2 6AA</footer></body></html>",
    "birchfieldpm.co.uk": "<html><head><title>Birchfield Property Management</title></head><body><h1>Birchfield "
                          "Property Management</h1><p>Block management across north London.</p></body></html>",
    "cedarwoodlettings.ie": "<html><head><title>Cedarwood Lettings</title></head><body><h1>Cedarwood Lettings</h1>"
                            "<p>Company no. 08300003. Dublin 4.</p></body></html>",
}
RESULTS = {
    '"OAKMERE LETTINGS" Enfield': [{"url": "https://www.yell.com/biz/oakmere-lettings-enfield/", "title": TITLE,
                                    "description": "Oakmere snippet text"},
                                   {"url": "https://www.oakmerelettings.co.uk/about-us", "title": "About",
                                    "description": "x"}],
    '"BIRCHFIELD PROPERTY MANAGEMENT" Harrow': [{"url": "https://birchfieldpm.co.uk/", "title": "Birchfield"}],
    '"CEDARWOOD LETTINGS" Ilford': [{"url": "https://cedarwoodlettings.ie/", "title": "Cedarwood"}],
}


@pytest.fixture
def world(ctx, monkeypatch):
    ch_bulk.ensure_table(ctx)
    for no, name, sic, town, pc, inc in POOL:
        ctx.db.execute("INSERT INTO ch_bulk(company_no, name, name_norm, sic, segment, postcode, area, post_town, "
                       "incorporated, score, state) VALUES (?,?,?,?,'core',?,?,?,?,5,'done')",
                       (no, name, " ".join(ch_bulk.name_tokens(name)), sic, pc, pc[:2].rstrip("0123456789"), town, inc))
    ctx.settings.brave_key = "test-key"
    queries, fetched = [], []

    def handler(req):
        if req.url.host == "api.search.brave.com":
            q = req.url.params.get("q")
            queries.append(q)
            return httpx.Response(200, json={"web": {"results": RESULTS.get(q, [])}})
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        host = req.url.host.removeprefix("www.")
        fetched.append(host)
        html = SITES.get(host)
        return httpx.Response(200, html=html) if html and req.url.path in ("", "/") else httpx.Response(404)
    ctx.fetcher.client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    monkeypatch.setattr(guess, "resolves", lambda host, *a, **k: host.removeprefix("www.") in SITES)
    return ctx, queries, fetched


def _on(monkeypatch, n=30, keep_captcha=False):
    from leadbot.limits import Limits
    real = Limits.get
    over = {("finder", "brave_pool_share"): n, ("finder", "keep_captcha_sites"): keep_captcha}
    monkeypatch.setattr(Limits, "get", lambda self, *k, default=None: over[k] if k in over
                        else real(self, *k, default=default))


def test_off_by_default_nothing_searched_nothing_held_back(world, monkeypatch):
    ctx, queries, _ = world
    from leadbot.finder.store import Store
    assert ctx.limits.get("finder", "brave_pool_share") == 0 and P.share(ctx) == 0
    assert P.run(ctx, Store(ctx), 10) == [] and queries == []
    assert P.reserve(ctx, "search") == 0                       # keyword discovery keeps its whole share
    off = brave.held_back(ctx, "search")
    _on(monkeypatch)
    assert brave.held_back(ctx, "search") == off + 30 and brave.held_back(ctx, P.NOTE) == off


def test_pool_rows_best_first_and_never_spv_or_young(world):
    ctx, *_ = world
    rows = P.next_rows(ctx.db, ctx.now().date(), 10)
    assert [r["company_no"] for r in rows] == ["08123456", "08300003", "08200002"]    # 68310 tier first
    assert P.query_of(rows[0]) == '"OAKMERE LETTINGS" Enfield'


def test_on_only_the_hardened_proof_takes_a_site_and_nothing_of_a_result_is_stored(world, monkeypatch):
    ctx, queries, fetched = world
    from leadbot.finder.store import Store
    _on(monkeypatch)
    assert P.reserve(ctx, "search") == 30 and P.reserve(ctx, P.NOTE) == 0           # held back from keywords
    ids = P.run(ctx, Store(ctx), 10)
    assert sorted(queries) == sorted(RESULTS)                                        # one search per pool row
    assert "yell.com" not in fetched                                                 # a directory: not a candidate
    (fid,) = ids
    f = ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))
    assert (f["name"], f["domain"], f["source"], f["company_no"]) == (
        "OAKMERE LETTINGS LIMITED", "oakmerelettings.co.uk", "ch_bulk", "08123456")  # its CH name, never a title
    assert not ctx.db.one("SELECT 1 FROM firms WHERE domain IN ('birchfieldpm.co.uk', 'cedarwoodlettings.ie')")
    kv = {no: ctx.db.kv_get(P.KV + no) for no, *_ in POOL}
    assert kv["08123456"] == "proved (company_no): added"
    assert kv["08200002"] == "not taken: a site names the firm, no hard proof"       # its name alone: never
    assert kv["08300003"] == "not taken: a foreign / redirected / non-UK site"       # a .ie with the number: never
    assert kv["08400004"] is None and kv["15500005"] is None                         # never looked up
    assert ctx.db.scalar("SELECT site FROM ch_bulk WHERE company_no='08123456'") == "https://oakmerelettings.co.uk/"
    blob = json.dumps([dict(r) for r in ctx.db.all("SELECT * FROM events")] + [dict(f)])
    assert TITLE not in blob and "snippet" not in blob and "yell" not in blob and "about-us" not in blob
    assert P.used_today(ctx.db, ctx.now().date()) == 3 and P.reserve(ctx, "search") == 0   # no rows left waiting
    assert ctx.db.scalar("SELECT COUNT(*) FROM spend WHERE provider='brave' AND note=?", (P.NOTE,)) == 3
    queries.clear()
    assert P.run(ctx, Store(ctx), 10) == [] and queries == []                        # each row once


WIDGET = ("<form action='/send'><input name=email><div class='g-recaptcha' data-sitekey='x'></div></form>"
          "<script src='https://www.google.com/recaptcha/api.js'></script></body>")
WALL = ("<html><head><title>Just a moment...</title></head><body>Checking your browser before accessing the site. "
        "Oakmere Lettings Limited 08123456 EN2 6AA"
        "<script src='/cdn-cgi/challenge-platform/h/b/orchestrate/jsch/v1'></script></body></html>")


@pytest.mark.parametrize("page,keep,kept", [("widget", False, False), ("widget", True, True), ("wall", True, False)])
def test_captcha_home_pages_follow_card_b_and_a_bot_wall_is_never_kept(world, monkeypatch, page, keep, kept):
    ctx, *_ = world
    from leadbot.finder.store import Store
    html = SITES["oakmerelettings.co.uk"].replace("</body>", WIDGET) if page == "widget" else WALL
    monkeypatch.setitem(SITES, "oakmerelettings.co.uk", html)
    _on(monkeypatch, keep_captcha=keep)
    ids = P.run(ctx, Store(ctx), 10)
    assert bool(ids) is kept
    assert bool(ctx.db.one("SELECT 1 FROM firms WHERE domain='oakmerelettings.co.uk'")) is kept
    if not kept:
        assert not ctx.db.scalar("SELECT site FROM ch_bulk WHERE company_no='08123456'")


def test_daily_share(world, monkeypatch):
    ctx, queries, _ = world
    from leadbot.finder.store import Store
    _on(monkeypatch, 2)
    P.run(ctx, Store(ctx), 10)
    assert len(queries) == 2 and P.reserve(ctx, "search") == 0
    P.run(ctx, Store(ctx), 10)
    assert len(queries) == 2                                                         # tomorrow


def test_measure_stores_nothing_but_the_spend(world):
    ctx, queries, _ = world
    lines = []
    res = P.measure(ctx, 30, out=lines.append)
    assert (res["searched"], res["with_results"], res["candidate_domains"], res["proved"]) == (3, 3, 3, 1)
    assert res["names_the_firm_no_proof"] == 1 and res["foreign_or_redirect_refused"] == 1
    assert not ctx.db.one("SELECT 1 FROM firms") and not any(ctx.db.kv_get(P.KV + no) for no, *_ in POOL)
    assert ctx.db.scalar("SELECT COUNT(*) FROM spend WHERE provider='brave'") == 3
    text = "\n".join(lines)
    assert "proved (company number / registered name + postcode on its own site): 1 (33%)" in text
    assert "OFF" in text and "oakmerelettings.co.uk" in text


def test_measure_stops_starting_look_ups_at_its_time_limit(world):
    ctx, queries, _ = world
    ticks = iter([0, 0, 100, 500, 500, 500])                   # start, row 1, row 2, row 3 (over 480 s)
    lines = []
    res = P.measure(ctx, 30, out=lines.append, clock=lambda: next(ticks))
    assert res["searched"] == 2 and len(queries) == 2         # the third row: no search, no spend
    assert ctx.db.scalar("SELECT COUNT(*) FROM spend WHERE provider='brave'") == 2
    assert lines[0].startswith("Stopped at the 480 s time limit after 2 of 3 searches")
    assert any(ln.startswith("Brave pool look-ups") for ln in lines)       # the report still comes back


def test_diagnostics_allowlist_and_chain():
    import inspect
    from deploy.updater import core
    (c,) = core.parse_request("leadbot finder.brave_pool --measure --n 30")
    assert c.args == ["finder.brave_pool", "--measure", "--n", "30"]
    with pytest.raises(core.RequestRejected):
        core.parse_request("leadbot finder.brave_pool --measure --n 31")
    assert "brave_pool.run(ctx, store" in inspect.getsource(ch_bulk.discover)
