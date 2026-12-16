"""BUG1 16 Dec: Companies House search answered HTTP 500 every 2 minutes from ~01:00 UTC and found nothing all day.
Live cause: 'sic:74909 London' sat at cursor 10,000 - past the 10,000 results the advanced search pages through -
and, picked first every run, its 500 stopped the whole run. Now: never ask past 10,000 (the slice is finished),
a query that errors rests and the run goes on with the next one, the error names the request and CH's answer."""
import json
from datetime import timedelta

import httpx
import pytest

from leadbot.finder import companies_house as ch
from leadbot.finder.store import Store


def _mock(ctx, handler):
    ctx.fetcher.client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    ctx.fetcher.per_host_delay = 0


@pytest.fixture
def setup(ctx, monkeypatch):
    ctx.settings.companies_house_key = "test-ch-key"
    ch._seed(ctx)
    calls: list[dict] = []
    answers: dict[str, object] = {}       # location -> status code or list of items

    def handler(req):
        assert req.url.host == "api.company-information.service.gov.uk"
        p = dict(req.url.params)
        calls.append(p)
        a = answers.get(p.get("location"), [])
        if isinstance(a, int):
            return httpx.Response(a, text=f"<html>Error {a}: Elasticsearch result window is too large</html>")
        return httpx.Response(200, json={"items": a})

    _mock(ctx, handler)
    order: list[str] = []

    def pick(_ctx, source, n, segments=None):
        rows = [ctx.db.one("SELECT * FROM keywords WHERE source='companies_house' AND query=?", (q,)) for q in order]
        return [r for r in rows if r][:n]

    monkeypatch.setattr(ch.keywords, "pick", pick)
    processed: list[str] = []

    def process_from(_ctx, _store, items, pos, room, kw, code, stats):     # FIND1: discover's seam is _process_from
        processed.extend(it["company_number"] for it in items[pos:])
        return [1000 + len(processed)], len(items)       # one new firm per batch

    monkeypatch.setattr(ch, "_process_from", process_from)
    return ctx, calls, answers, order, processed


def kw_id(ctx, q):
    return ctx.db.scalar("SELECT id FROM keywords WHERE source='companies_house' AND query=?", (q,))


def items(n, tag):
    return [{"company_name": f"{tag} {i} LTD", "company_number": f"{tag}{i}"} for i in range(n)]


def test_slice_at_the_10000_cap_is_finished_without_asking_and_the_run_goes_on(setup):
    ctx, calls, answers, order, processed = setup
    capped, nxt = "sic:74909 London", "sic:68320 Croydon"
    order += [capped, nxt]
    ctx.db.kv_set(f"ch_cursor:{kw_id(ctx, capped)}", "10000")          # the live state, 16 Dec
    answers["London"] = 500                                              # what CH answers at start_index 10,000
    answers["Croydon"] = items(3, "C")
    ids = ch.discover(ctx, Store(ctx), 10)
    assert [c["location"] for c in calls] == ["Croydon"]                 # never asked past the cap
    assert ids and processed == ["C0", "C1", "C2"]
    assert ctx.db.kv_get(f"ch_cursor:{kw_id(ctx, capped)}") == "0"       # finished: starts again after its cooldown
    assert ctx.db.scalar("SELECT last_run FROM keywords WHERE id=?", (kw_id(ctx, capped),))
    assert ctx.db.one("SELECT 1 FROM events WHERE type='ch_slice_capped'")
    assert not ctx.db.one("SELECT 1 FROM events WHERE type='source_error'")


def test_last_page_before_the_cap_asks_only_up_to_10000(setup):
    ctx, calls, answers, order, _p = setup
    q = "sic:68320 Croydon"
    order.append(q)
    ctx.db.kv_set(f"ch_cursor:{kw_id(ctx, q)}", "9950")
    answers["Croydon"] = items(50, "C")
    ch.discover(ctx, Store(ctx), 500)
    assert [(c["start_index"], c["size"]) for c in calls] == [("9950", "50")]
    assert ctx.db.kv_get(f"ch_cursor:{kw_id(ctx, q)}") == "0"


def test_a_failing_query_rests_and_the_next_query_still_runs(setup):
    ctx, calls, answers, order, processed = setup
    bad, good = "sic:68320 Barnet", "sic:68320 Croydon"
    order += [bad, good]
    answers["Barnet"] = 500
    answers["Croydon"] = items(2, "C")
    ids = ch.discover(ctx, Store(ctx), 10)
    assert [c["location"] for c in calls] == ["Barnet", "Croydon"]       # moved on instead of stopping
    assert ids and processed == ["C0", "C1"]
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='source_error'"))
    assert ev["status"] == 500 and ev["path"] == "/advanced-search/companies"
    assert ev["params"]["location"] == "Barnet" and ev["params"]["sic_codes"] == "68320"
    assert "result window is too large" in ev["answer"] and "test-ch-key" not in json.dumps(ev)
    fail = json.loads(ctx.db.kv_get(f"ch_fail:{kw_id(ctx, bad)}"))
    assert fail["n"] == 1 and fail["status"] == 500
    run = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='ch_run' ORDER BY id DESC"))
    assert run["failed_queries"] == 1

    calls.clear()                                                        # 2 minutes later: it rests
    ch.discover(ctx, Store(ctx), 10)
    assert "Barnet" not in [c["location"] for c in calls]


def test_a_query_that_keeps_failing_is_finished_and_answering_again_forgets_failures(setup):
    ctx, calls, answers, order, _p = setup
    bad = "sic:68320 Barnet"
    order.append(bad)
    answers["Barnet"] = 503
    k = kw_id(ctx, bad)
    real_now = ctx.now
    for i in range(ch.FAIL_GIVE_UP):
        ctx.now = lambda i=i: real_now() + timedelta(days=2 * i)        # its rest is over each time
        ch.discover(ctx, Store(ctx), 10)
    assert len(calls) == ch.FAIL_GIVE_UP
    assert ctx.db.scalar("SELECT last_run FROM keywords WHERE id=?", (k,))   # finished: 14-day cooldown
    assert ctx.db.kv_get(f"ch_fail:{k}") == "" and ctx.db.kv_get(f"ch_cursor:{k}") == "0"

    other = "sic:68320 Croydon"                                          # one failure, then it answers
    order[:] = [other]
    answers["Croydon"] = 500
    ctx.now = real_now
    ch.discover(ctx, Store(ctx), 10)
    assert json.loads(ctx.db.kv_get(f"ch_fail:{kw_id(ctx, other)}"))["n"] == 1
    answers["Croydon"] = items(1, "C")
    ctx.now = lambda: real_now() + timedelta(days=1)
    ch.discover(ctx, Store(ctx), 10)
    assert ctx.db.kv_get(f"ch_fail:{kw_id(ctx, other)}") == ""


def test_companies_house_down_stops_after_two_failing_queries(setup):
    ctx, calls, answers, order, _p = setup
    order += ["sic:68320 Barnet", "sic:68320 Croydon", "sic:68320 Enfield"]
    answers.update(Barnet=500, Croydon=502, Enfield=items(1, "E"))
    ch.discover(ctx, Store(ctx), 10)
    assert [c["location"] for c in calls] == ["Barnet", "Croydon"]       # CH itself is down: stop this run


def test_rate_limit_or_key_refused_stops_the_run_and_does_not_rest_the_query(setup):
    ctx, calls, answers, order, _p = setup
    order += ["sic:68320 Barnet", "sic:68320 Croydon"]
    answers.update(Barnet=429, Croydon=items(1, "C"))
    ch.discover(ctx, Store(ctx), 10)
    assert [c["location"] for c in calls] == ["Barnet"]
    assert not ctx.db.kv_get(f"ch_fail:{kw_id(ctx, 'sic:68320 Barnet')}")
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='source_error'"))
    assert ev["status"] == 429 and ev["params"]["location"] == "Barnet"


def test_one_request_of_500_per_slice_per_run(setup):
    ctx, calls, answers, order, processed = setup
    order.append("sic:68320 Croydon")
    answers["Croydon"] = items(500, "C")
    ch.discover(ctx, Store(ctx), 10_000)
    assert [(c["start_index"], c["size"]) for c in calls] == [("0", "500")]   # was 5 requests of 100
    assert ctx.db.kv_get(f"ch_cursor:{kw_id(ctx, 'sic:68320 Croydon')}") == "500"
