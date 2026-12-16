"""FIND1 16 Dec (Ray: 'make it faster finding forms'): the Companies House source's website lookups really run side by
side. Live ch_run 09:22 UTC: 2,098 companies, 1,939 filtered out for free (name rules, seen, residents' companies),
159 looked up in 307 s - the 16-company chunks held ~1 lookup each, so the 8 lookup workers sat idle."""
import httpx

from leadbot.finder import companies_house as CH
from leadbot.finder import guess
from leadbot.finder.store import Store


def _items(n=64, every=8):
    # every 8th company has a property-management name the free filters let through; the rest are filtered out
    return [{"company_name": (f"Brook{i} Block Management Ltd" if i % every == 0 else f"Brook{i} Cleaning Ltd"),
             "company_number": f"{10000000 + i}", "company_status": "active",
             "registered_office_address": {"postal_code": "E8 1AA", "locality": "London"}} for i in range(n)]


def _setup(ctx, monkeypatch, items):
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
    batches = []

    def guess_many(c, todo, workers=8, **kw):
        batches.append((len(todo), workers))
        return [guess.Guess(None, 1, 2.0, "no site") for _ in todo]
    monkeypatch.setattr(guess, "guess_many", guess_many)
    return batches


def test_lookups_go_in_full_batches(ctx, monkeypatch):
    ctx.tunables.set(["finder", "guess_workers"], 8, "test")      # FIND1's measurement was made at 8 (v14: 16)
    batches = _setup(ctx, monkeypatch, _items())
    assert CH.discover(ctx, Store(ctx), 150) == []
    assert batches == [(8, 8)]                     # one round of 8 lookups side by side (was 4 rounds of 2)


def test_sixteen_side_by_side_from_tunables_v14(ctx, monkeypatch):
    """SOURCE1 16 Dec: live ch_run 11:44 UTC - 351 lookups, 717 s of lookup time in a 328 s run (~2 side by side: each
    batch of 8 waits for its slowest lookup). v14 runs 16 per batch: half the rounds for the same lookups."""
    batches = _setup(ctx, monkeypatch, _items(every=2))           # 32 property names among 64 companies
    assert CH.discover(ctx, Store(ctx), 150) == []
    assert batches == [(16, 16), (16, 16)]          # was 4 rounds of (8, 8)


def test_never_more_lookups_than_firms_still_wanted(ctx, monkeypatch):
    batches = _setup(ctx, monkeypatch, _items())
    CH.discover(ctx, Store(ctx), 3)
    assert batches and all(n <= 3 for n, _ in batches)
