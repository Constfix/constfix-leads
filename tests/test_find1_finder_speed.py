"""FIND1 16 Dec (Ray: 'make it faster finding forms'): the Companies House source's website lookups really run side by
side. Live ch_run 09:22 UTC: 2,098 companies, 1,939 filtered out for free (name rules, seen, residents' companies),
159 looked up in 307 s - the 16-company chunks held ~1 lookup each, so the 8 lookup workers sat idle."""
import threading
import time

import httpx

from leadbot.finder import companies_house as CH
from leadbot.finder import guess
from leadbot.finder.store import Store


def _items(n=64, every=8):
    # every 8th company has a property-management name the free filters let through; the rest are filtered out
    return [{"company_name": (f"Brook{i} Block Management Ltd" if i % every == 0 else f"Brook{i} Cleaning Ltd"),
             "company_number": f"{10000000 + i}", "company_status": "active",
             "registered_office_address": {"postal_code": "E8 1AA", "locality": "London"}} for i in range(n)]


def _setup(ctx, monkeypatch, items, target=None):
    """target: the side-by-side count the test expects. Each lookup then waits (up to 10 s) until that many are in
    flight at once, so a slow CI runner can't start the 8th before the 1st has finished (FLAKY1 17 Dec: peak 7 != 8).
    A pool that really runs fewer side by side never reaches the target: the wait times out and the peak stays low,
    so the test still fails as it should."""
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
    all_in = threading.Event()

    def fake_guess(client, ua, name, no=None, postcode=None, **kw):   # LEAD3: discover's lookups go through the
        with lock:                                                     # rolling pool (guess.LookupPool) now
            seen["now"] += 1
            seen["calls"] += 1
            seen["peak"] = max(seen["peak"], seen["now"])
            if target is not None and seen["now"] >= target:
                all_in.set()
        if target is not None:
            all_in.wait(timeout=10)                                    # released once `target` are in flight
        time.sleep(0.2)
        with lock:
            seen["now"] -= 1
        return guess.Guess(None, 1, 2.0, "no site")
    monkeypatch.setattr(guess, "guess", fake_guess)
    return seen


def test_lookups_go_in_full_batches(ctx, monkeypatch):
    ctx.tunables.set(["finder", "guess_workers"], 8, "test")      # FIND1's measurement was made at 8 (v14: 16)
    seen = _setup(ctx, monkeypatch, _items(), target=8)
    assert CH.discover(ctx, Store(ctx), 150) == []
    assert seen == {"now": 0, "peak": 8, "calls": 8}    # all 8 lookups side by side (was 4 rounds of 2)


def test_sixteen_side_by_side_from_tunables_v14(ctx, monkeypatch):
    """SOURCE1 16 Dec: live ch_run 11:44 UTC - 351 lookups, 717 s of lookup time in a 328 s run (~2 side by side: each
    batch of 8 waits for its slowest lookup). v14 runs 16 per batch: half the rounds for the same lookups."""
    seen = _setup(ctx, monkeypatch, _items(every=2), target=16)   # 32 property names among 64 companies
    assert CH.discover(ctx, Store(ctx), 150) == []
    assert seen["calls"] == 32 and seen["peak"] == 16              # 16 in flight (was 4 rounds of 8)


def test_never_more_lookups_than_firms_still_wanted(ctx, monkeypatch):
    seen = _setup(ctx, monkeypatch, _items())
    CH.discover(ctx, Store(ctx), 3)
    assert 0 < seen["peak"] <= 3
