import pytest
"""LEAD3 16 Dec (BOARD BACKLOG, SOURCE1 note): Companies House website lookups in a ROLLING pool.

Before: discover handed guess_many batches of finder.guess_workers (16) lookups and each batch waited for its slowest
one (live ch_run 11:44 UTC: 351 lookups = 717 s of lookup time in a 328 s run). Now up to 16 are in flight, each
result is added as it arrives and a new lookup starts in its place; never more in flight than firms still wanted
(max_new); the same shared cache with its per-host gap (guess.HOST_GAP_S)."""
import threading
import time

import httpx

from leadbot.finder import companies_house as CH
from leadbot.finder import guess
from leadbot.finder.store import Store


def _items(n=64, every=2):
    return [{"company_name": (f"Brook{i} Block Management Ltd" if i % every == 0 else f"Brook{i} Cleaning Ltd"),
             "company_number": f"{10000000 + i}", "company_status": "active",
             "registered_office_address": {"postal_code": "E8 1AA", "locality": "London"}} for i in range(n)]


def _setup(ctx, monkeypatch, items, *, slow=(), slow_s=1.0, fast_s=0.05, site=False):
    ctx.settings.companies_house_key = "chkey"

    def handler(req):
        if req.url.host == "api.company-information.service.gov.uk":
            p = dict(req.url.params)
            if p.get("sic_codes") == "68320" and p.get("incorporated_from") == "2015-01-01":
                start, size = int(p["start_index"]), int(p["size"])
                return httpx.Response(200, json={"items": items[start:start + size]})
            return httpx.Response(200, json={"items": []})
        return httpx.Response(404)
    ctx.fetcher.client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    ctx.fetcher.per_host_delay = 0
    CH._seed(ctx)
    ctx.db.execute("UPDATE keywords SET weight=0 WHERE source='companies_house' AND query != 'sic:68320 London ~2015'")
    seen = {"now": 0, "peak": 0, "calls": 0}
    lock = threading.Lock()

    def fake_guess(client, ua, name, no=None, postcode=None, **kw):     # the one-company lookup, faked slow
        with lock:
            seen["now"] += 1
            seen["calls"] += 1
            seen["peak"] = max(seen["peak"], seen["now"])
        try:
            i = int(name.split()[0][5:])
            time.sleep(slow_s if i in slow else fast_s)
            return guess.Guess(f"https://brook{i}-blocks.co.uk/" if site else None, 1, 0.1, "fake")
        finally:
            with lock:
                seen["now"] -= 1
    monkeypatch.setattr(guess, "guess", fake_guess)
    return seen


@pytest.mark.timing                      # B6: wall-clock bound - alone after the shards
def test_rolling_pool_does_not_wait_for_each_batchs_slowest_lookup(ctx, monkeypatch):
    ctx.tunables.set(["finder", "guess_workers"], 16, "test")
    seen = _setup(ctx, monkeypatch, _items(), slow={0, 32})    # 32 lookups; one slow site in each batch of 16
    t0 = time.monotonic()
    assert CH.discover(ctx, Store(ctx), 150) == []
    took = time.monotonic() - t0
    assert seen["calls"] == 32
    # old: 2 rounds, each waits for its 1 s lookup -> >= 2.0 s. Rolling: the 2nd slow lookup starts as soon as a fast
    # one is back (~0.05 s), so the run is ~1.1 s.
    assert took < 1.6, took
    ev = ctx.db.one("SELECT data FROM events WHERE type='ch_run' ORDER BY id DESC LIMIT 1")["data"]
    assert '"looked_up": 32' in ev and '"lookups_peak": 16' in ev


def test_max_new_still_holds_and_never_more_lookups_than_firms_wanted(ctx, monkeypatch):
    seen = _setup(ctx, monkeypatch, _items(), site=True)       # every lookup finds a site
    ids = CH.discover(ctx, Store(ctx), 3)
    assert len(ids) == 3                                        # never more firms than asked for
    assert seen["peak"] <= 3 and seen["calls"] == 3             # never more lookups in flight than firms wanted
    kw = ctx.db.one("SELECT found FROM keywords WHERE query='sic:68320 London ~2015'")
    assert kw["found"] == 3                                     # the slice's bookkeeping counts the pool's firms
    kw_id = ctx.db.scalar("SELECT id FROM keywords WHERE query='sic:68320 London ~2015'")
    cur = int(ctx.db.kv_get(f"ch_cursor:{kw_id}"))
    assert cur == 5                                             # companies 0..4 handed out (0, 2, 4 looked up)


def test_workers_limit_holds(ctx, monkeypatch):
    ctx.tunables.set(["finder", "guess_workers"], 4, "test")
    seen = _setup(ctx, monkeypatch, _items(), fast_s=0.02)
    CH.discover(ctx, Store(ctx), 150)
    assert seen["calls"] == 32 and seen["peak"] <= 4


def test_pool_shares_one_cache_so_the_per_host_gap_holds(ctx, monkeypatch):
    """Two companies whose candidate domains are the same host: the pool's lookups share one cache, so its per-host
    gap (no two workers on one host within HOST_GAP_S) holds across the pool exactly as within a guess_many batch."""
    hits: list[float] = []
    caches = set()

    def fake_guess(client, ua, name, no=None, postcode=None, cache=None, **kw):
        caches.add(id(cache))
        cache.wait_host("acmeblocks.co.uk")
        hits.append(time.monotonic())
        return guess.Guess(None, 1, 0.0, "fake")
    monkeypatch.setattr(guess, "guess", fake_guess)
    pool = guess.LookupPool(ctx, workers=4)
    try:
        for it in [("ACME BLOCKS LTD", None, None), ("ACME BLOCKS LIMITED", None, None)]:
            assert pool.room()
            pool.start(it)
        pool.drain()
    finally:
        pool.close()
    assert len(caches) == 1 and len(hits) == 2
    assert abs(hits[1] - hits[0]) >= guess.HOST_GAP_S - 0.05


def test_room_hands_results_back_as_they_arrive(ctx, monkeypatch):
    order = []

    def fake_guess(client, ua, name, no=None, postcode=None, **kw):
        time.sleep(0.6 if name == "SLOW LTD" else 0.05)
        return guess.Guess(None, 1, 0.0, name)
    monkeypatch.setattr(guess, "guess", fake_guess)
    pool = guess.LookupPool(ctx, workers=2)
    try:
        for name in ("SLOW LTD", "A LTD", "B LTD", "C LTD"):
            assert pool.room(None, lambda m, g: order.append(g.reason))
            pool.start((name, None, None), name)
        pool.drain(lambda m, g: order.append(g.reason))
    finally:
        pool.close()
    assert order[-1] == "SLOW LTD" and set(order) == {"SLOW LTD", "A LTD", "B LTD", "C LTD"}


def test_safeagent_lookups_roll_and_max_new_holds(ctx, monkeypatch):
    """SafeAgent members with no listing website go through the same rolling pool: a slow site doesn't hold the others
    back, and never more firms than max_new."""
    from leadbot.finder import safeagent as sa
    sa.ensure_tables(ctx)
    for i in range(12):
        ctx.db.execute("INSERT INTO safeagent_members(sid, name, postcode, area, url, first_seen, state) "
                       "VALUES (?,?,?,?,?,?, 'new')", (f"s{i}", f"Brook{i} Lettings", "SE1 1AA", "SE", "",
                                                       f"2026-12-16 00:00:{i:02d}"))
    seen = {"now": 0, "peak": 0}
    lock = threading.Lock()

    def fake_guess(client, ua, name, no=None, postcode=None, **kw):
        with lock:
            seen["now"] += 1
            seen["peak"] = max(seen["peak"], seen["now"])
        i = int(name.split()[0][5:])
        time.sleep(0.8 if i == 0 else 0.05)
        with lock:
            seen["now"] -= 1
        return guess.Guess(f"https://brook{i}-lettings.co.uk/", 1, 0.1, "names the firm", {}, "postcode")
    monkeypatch.setattr(guess, "guess", fake_guess)
    ctx.tunables.set(["finder", "guess_workers"], 4, "test")
    t0 = time.monotonic()
    ids, stats = sa.discover(ctx, Store(ctx), 6)
    assert len(ids) == 6 and stats["added"] == 6 and seen["peak"] <= 4
    assert time.monotonic() - t0 < 1.5
    left = ctx.db.scalar("SELECT COUNT(*) FROM safeagent_members WHERE state='new'")
    assert left == 12 - 6                                       # the rest wait for the next run, none lost


def _bulk_rows(ctx, n):
    from leadbot.finder import ch_bulk
    ch_bulk.ensure_table(ctx)
    ctx.db.kv_set("ch_bulk_job_at", "9999-12-31")                # no load step in this test
    for i in range(n):
        ctx.db.execute("INSERT INTO ch_bulk(company_no, name, name_norm, sic, segment, postcode, area, post_town, "
                       "incorporated, score, snapshot, state) VALUES (?,?,?,?,?,?,?,?,?,?,?, 'new')",
                       (f"0900{i:04d}", f"Brook{i} Block Management Ltd", f"brook{i} block management", "68320",
                        "core", "E8 1AA", "E", "LONDON", "2015-01-01", 5, "2026-12-01"))


def test_ch_bulk_lookups_roll_and_unstarted_rows_stay_new(ctx, monkeypatch):
    from leadbot.finder import agents, ch_bulk
    monkeypatch.setattr(agents, "discover", lambda *a, **k: [])
    monkeypatch.setattr(ch_bulk, "BULK_WORKERS", 4)
    ctx.tunables.set(["finder", "guess_workers"], 4, "test")
    _bulk_rows(ctx, 12)
    seen = {"now": 0, "peak": 0}
    lock = threading.Lock()

    def fake_guess(client, ua, name, no=None, postcode=None, **kw):
        with lock:
            seen["now"] += 1
            seen["peak"] = max(seen["peak"], seen["now"])
        i = int(name.split()[0][5:])
        time.sleep(0.8 if i in (0, 4) else 0.05)
        with lock:
            seen["now"] -= 1
        return guess.Guess(f"https://brook{i}-blocks.co.uk/", 1, 0.1, "names the firm", {}, "company_no")
    monkeypatch.setattr(guess, "guess", fake_guess)
    t0 = time.monotonic()
    ids = ch_bulk.discover(ctx, Store(ctx), 6)
    took = time.monotonic() - t0
    assert len(ids) == 6 and seen["peak"] <= 4                       # never more than asked for / workers
    assert took < 1.5, took                                          # old: batches wait for each slow site
    done = ctx.db.scalar("SELECT COUNT(*) FROM ch_bulk WHERE state='done'")
    assert done == ctx.db.scalar("SELECT COUNT(*) FROM ch_bulk WHERE site IS NOT NULL")   # every done row was looked up
    assert ctx.db.scalar("SELECT COUNT(*) FROM ch_bulk WHERE state='new'") == 12 - done   # the rest wait, none lost
