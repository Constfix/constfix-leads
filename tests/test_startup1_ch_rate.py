"""STARTUP1 17 Dec: six releases = six restarts; after the 03:32Z one, 22 firms were rejected 'Companies House HTTP
429, retry later' in 50 minutes (each used one of its 3 retries and waited 6 hours). Now:
  - one process-wide Companies House limiter (leadbot/ch_rate.py) under CH's 600 requests / 5 minutes, shared by every
    caller through the fetcher client's hooks; a 429 starts a back-off (no request at all until it ends);
  - the checker treats 'Companies House busy' as 'not checked yet': the firm goes back to the queue, no reject;
  - after a restart each lane waits a few seconds before its first pass and catches up one job per pass;
  - an empty HTTP 202 home page (a host's bot check) is labelled 'blocked challenge page' (same outcome as before).
Fake data only; nothing leaves the machine."""
import threading
import time

import httpx
import pytest

from leadbot import ch_rate
from leadbot import main as M
from leadbot.checker import apis, check
from leadbot.http import Page


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


# ---------------------------------------------------------------- the limiter
def test_limiter_keeps_under_the_window_and_waits_for_a_slot():
    c = Clock()
    lim = ch_rate.Limiter(safe=3, window=10, clock=c, sleep=c.sleep)
    assert [lim.acquire(max_wait=0) for _ in range(3)] == [True, True, True]
    assert lim.acquire(max_wait=0) is False                        # full: no slot now, and no waiting asked for
    assert lim.acquire(max_wait=20) is True and c.t >= 1010        # waited for the oldest slot to free up
    assert lim.stats["waited"] == 1 and lim.stats["busy"] == 1


def test_a_429_backs_off_every_caller_for_the_window_or_retry_after():
    c = Clock()
    lim = ch_rate.Limiter(safe=600, window=300, clock=c, sleep=c.sleep)
    assert lim.note_429(None) == 300 and lim.backing_off() == 300
    assert lim.acquire(max_wait=999) is False                      # never sent during the back-off, never waits
    c.t += 301
    assert lim.backing_off() == 0 and lim.acquire() is True
    assert lim.note_429("60") == 60 and lim.note_429("99999") == ch_rate.MAX_BACKOFF_S
    assert lim.note_429("soon") == 300                             # an unreadable Retry-After: the whole window


def test_the_shared_limit_is_under_companies_houses_published_one():
    assert ch_rate.SAFE < ch_rate.LIMIT == 600 and ch_rate.WINDOW_S == 300


def test_limiter_is_thread_safe():
    lim = ch_rate.Limiter(safe=50, window=300)
    got = []

    def take():
        got.append(lim.acquire(max_wait=0))
    threads = [threading.Thread(target=take) for _ in range(80)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert got.count(True) == 50 and got.count(False) == 30


@pytest.mark.skipif(not hasattr(httpx, "MockTransport"), reason="needs httpx.MockTransport")
def test_fetcher_client_hooks_limit_only_companies_house(tmp_path):
    from leadbot.http import PoliteFetcher
    seen = []

    def handler(req):
        seen.append(req.url.host)
        if req.url.host == ch_rate.HOST:
            return httpx.Response(429, headers={"Retry-After": "120"}, json={})
        return httpx.Response(200, json={"ok": True})
    f = PoliteFetcher(tmp_path, client=httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(httpx.HTTPStatusError):
        f.get_json(f"https://{ch_rate.HOST}/search/companies", params={"q": "Oak"})
    assert 0 < ch_rate.LIMITER.backing_off() <= 120
    with pytest.raises(ch_rate.CHBusy):                            # not even sent while backing off
        f.get_json(f"https://{ch_rate.HOST}/company/01234567")
    assert seen.count(ch_rate.HOST) == 1
    assert f.get_json("https://api.example.org/x") == {"ok": True}   # other hosts are never held up


# ---------------------------------------------------------------- the checker: busy is not a reject
class _Fetcher:
    def __init__(self, exc):
        self.exc = exc

    def get_json(self, *a, **k):
        raise self.exc


def test_ch_get_says_busy_for_the_limiter_and_for_a_429(ctx, monkeypatch):
    monkeypatch.setattr(ctx.settings, "companies_house_key", "k", raising=False)
    monkeypatch.setattr(ctx, "fetcher", _Fetcher(ch_rate.CHBusy(ch_rate.BUSY)))
    with pytest.raises(apis.APIError) as e:
        apis._ch_get(ctx, "/company/01234567")
    assert str(e.value) == ch_rate.BUSY
    req = httpx.Request("GET", f"https://{ch_rate.HOST}/x")
    monkeypatch.setattr(ctx, "fetcher", _Fetcher(httpx.HTTPStatusError("429", request=req,
                                                                     response=httpx.Response(429, request=req))))
    with pytest.raises(apis.APIError) as e:
        apis._ch_get(ctx, "/company/01234567")
    assert str(e.value) == ch_rate.BUSY


def _firm(ctx):
    return ctx.db.insert("INSERT INTO firms(name, domain, website, source, status) VALUES (?,?,?,?,?)",
                         ("Oak Block Management Ltd", "oakblocks.example", "https://oakblocks.example/",
                          "companies_house", "found"))


@pytest.mark.parametrize("why", [ch_rate.BUSY, "Companies House HTTP 429"])
def test_companies_house_busy_puts_the_firm_back_unchecked(ctx, monkeypatch, why):
    fid = _firm(ctx)

    def busy(ctx_, firm, ev):
        raise check.Reject(f"not confirmed corporate (PECR): {why}, retry later")
    monkeypatch.setattr(check, "_check", busy)
    assert check.check_firm(ctx, fid) == "deferred"
    r = ctx.db.one("SELECT status, reject_reason FROM firms WHERE id=?", (fid,))
    assert r["status"] == "found" and r["reject_reason"] is None
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='check_deferred' AND firm_id=?", (fid,)) == 1
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='rejected' AND firm_id=?", (fid,)) == 0
    assert ctx.db.kv_get(f"check_retry:{fid}") is None             # no retry used


def test_other_rejects_are_unchanged(ctx, monkeypatch):
    fid = _firm(ctx)
    monkeypatch.setattr(check, "_check", lambda c, f, e: (_ for _ in ()).throw(
        check.Reject("not confirmed corporate (PECR): Companies House HTTP 500, retry later")))
    assert check.check_firm(ctx, fid) == "rejected"


def test_the_check_batch_waits_out_a_back_off(ctx, monkeypatch):
    _firm(ctx)
    ran = []
    monkeypatch.setattr("leadbot.checker.check_firm", lambda c, fid: ran.append(fid))
    ch_rate.LIMITER.note_429(60)
    M.job_check(ctx, workers=1)
    assert ran == []
    ch_rate.LIMITER.reset()
    M.job_check(ctx, workers=1)
    assert len(ran) == 1


# ---------------------------------------------------------------- 202 home page: a bot check
class _Pages:
    def __init__(self, status):
        self.status = status

    def get(self, url, use_cache=True):
        return Page(url, url, self.status, "")


def test_an_empty_202_home_page_is_labelled_a_challenge_page_with_the_same_outcome():
    from leadbot.checker.site import crawl
    from leadbot.finder.second_chance import BLOCKED_403, RETRY
    site = crawl(_Pages(202), "https://oakblocks.example/", "oakblocks.example")
    assert site.error == "blocked challenge page"
    reason = f"site unreachable or blocks bots ({site.error})"
    for rx in (check.RETRYABLE, check.LATE_RETRY, RETRY, BLOCKED_403):       # as 'HTTP 202' before: never retried
        assert not rx.search(reason)
        assert not rx.search("site unreachable or blocks bots (HTTP 202)")
    assert crawl(_Pages(404), "https://oakblocks.example/", "oakblocks.example").error == "HTTP 404"


# ---------------------------------------------------------------- restart: lanes start apart and catch up slowly
class _Job:
    def __init__(self, name, log):
        self.name, self.log = name, log

    def due(self, ctx):
        return True

    def run(self, ctx):
        self.log.append((self.name, time.monotonic()))


def test_catching_up_after_a_restart_runs_one_job_per_pass(ctx, monkeypatch):
    monkeypatch.setattr(M, "TICK_SECONDS", 0.05)

    def lane(catch_up):
        log, stop = [], threading.Event()
        t = threading.Thread(target=M._lane_loop, args=(ctx, [_Job("a", log), _Job("b", log)], stop, 0.0, catch_up),
                             daemon=True)
        t.start()
        time.sleep(0.12)
        M.stop_lanes(stop, [t], timeout=2)
        return [n for n, _ in log]
    catching_up = lane(60.0)
    assert catching_up and set(catching_up) == {"a"}            # one job per pass while catching up
    normal = lane(0.0)
    assert normal[:2] == ["a", "b"]                              # afterwards: every due job in the same pass


def test_a_lane_waits_its_start_delay_and_a_stop_during_it_runs_nothing(ctx):
    log = []
    stop = threading.Event()
    t = threading.Thread(target=M._lane_loop, args=(ctx, [_Job("a", log)], stop, 5.0, 0.0), daemon=True)
    t.start()
    time.sleep(0.1)
    assert log == []
    assert M.stop_lanes(stop, [t], timeout=2) is True and log == []


def test_lane_start_delays_are_short_and_spread():
    d = M.LANE_START_DELAY_S
    assert len(set(d.values())) == len(d) and max(d.values()) <= 120 and M.CATCH_UP_S <= 900
