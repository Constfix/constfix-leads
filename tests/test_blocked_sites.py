"""'site unreachable or blocks bots (blocked)' (BACKLOG 16 Dec: 237 in 2 days, 125 on Ray's own past form firms):
our own misreads fixed, the refusal named, 'try later' answers tried later, and a read-only probe. No evasion: same
identity, robots.txt, per-site delay. Local mock transport only, no network."""
import json

import httpx
import pytest

from leadbot.checker.check import RETRYABLE
from leadbot.checker.site import crawl
from leadbot.finder import second_chance as SC
from leadbot.tools import blockprobe as BP
from tests.test_finder import mock

PAGES = {
    "/": (200, "<html><head><title>Home</title></head><body>" + "Block management in London. " * 20 + "</body></html>"),
}


def _site(status_by_host: dict, body_by_host: dict | None = None, headers_by_host: dict | None = None):
    def handler(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        host = req.url.host
        st = status_by_host.get(host, 200)
        body = (body_by_host or {}).get(host) or PAGES["/"][1]
        return httpx.Response(st, html=body, headers=(headers_by_host or {}).get(host, {}))
    return handler


@pytest.mark.parametrize("status,body,blocked,why", [
    (403, "Forbidden", True, "HTTP 403"),
    (429, "Too many", True, "HTTP 429"),
    (503, "<title>Just a moment...</title> cf-chl", True, "challenge page"),
    (404, "<p>Not found</p><script src='https://www.google.com/recaptcha/api.js'></script> captcha", False, None),
    (500, "<p>error</p> captcha", False, None),
])
def test_what_counts_as_blocked(ctx, status, body, blocked, why):
    mock(ctx, _site({"a.test": status}, {"a.test": body}))
    p = ctx.fetcher.get("https://a.test/", use_cache=False)
    assert (p.blocked, p.block_why, p.status) == (blocked, why, status)


def test_checker_names_the_refusal(ctx):
    # NET1: a 404 now tries the site's other spellings too - all of them 404 here
    mock(ctx, _site({"b.test": 403, "c.test": 404, "www.c.test": 404}, {"c.test": "<p>gone</p> captcha",
                                                                        "www.c.test": "<p>gone</p>"}))
    assert crawl(ctx.fetcher, "https://b.test/", "b.test").error == "blocked HTTP 403"
    assert crawl(ctx.fetcher, "https://c.test/", "c.test").error == "HTTP 404"      # not 'blocked' any more


def test_try_later_is_retried_a_refusal_is_not():
    assert RETRYABLE.search("site unreachable or blocks bots (blocked HTTP 429)")
    assert not RETRYABLE.search("site unreachable or blocks bots (blocked HTTP 403)")
    assert not RETRYABLE.search("site unreachable or blocks bots (blocked challenge page)")


def _rejected(ctx, dom, reason):
    return ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, reject_reason, checked_at) "
                         "VALUES (?,?,?,?,?,?,datetime('now','-8 days'))",
                         (dom, dom, f"https://{dom}/", "test", "rejected", f"site unreachable or blocks bots ({reason})"))


def test_second_chance_takes_429_always_403_only_when_switched_on(ctx, monkeypatch):
    mock(ctx, _site({}))                                 # every site answers 200 now
    ids = {r: _rejected(ctx, f"{r.split()[-1].lower()}.test", r) for r in
           ("blocked HTTP 429", "blocked HTTP 403", "blocked challenge page", "blocked HTTP 401")}
    SC.second_chance(ctx, budget_s=30)
    status = {r: ctx.db.scalar("SELECT status FROM firms WHERE id=?", (i,)) for r, i in ids.items()}
    assert status == {"blocked HTTP 429": "found", "blocked HTTP 403": "rejected",
                      "blocked challenge page": "rejected", "blocked HTTP 401": "rejected"}
    ids2 = {r: _rejected(ctx, f"two{r.split()[-1].lower()}.test", r) for r in ("blocked HTTP 403", "blocked")}
    ctx.tunables.set(["finder", "second_chance_blocked"], True, "test")
    SC.second_chance(ctx, budget_s=30)
    assert {r: ctx.db.scalar("SELECT status FROM firms WHERE id=?", (i,)) for r, i in ids2.items()} == {
        "blocked HTTP 403": "found", "blocked": "found"}
    assert ctx.db.scalar("SELECT status FROM firms WHERE id=?", (ids["blocked challenge page"],)) == "rejected"


def test_blockprobe_reads_one_answer_per_address_and_stores_nothing(ctx, monkeypatch):
    import socket
    monkeypatch.setattr(socket, "gethostbyname", lambda h: "192.0.2.10")          # no DNS in tests
    mock(ctx, _site({"cf.test": 403, "www.cf.test": 200, "nf.test": 404, "www.nf.test": 404},
                    {"nf.test": "<p>nope</p> captcha"},
                    {"cf.test": {"server": "cloudflare", "cf-ray": "abc"}}))
    a = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, reject_reason, updated_at) VALUES "
                      "('Cf','cf.test','https://cf.test/','test','rejected','site unreachable or blocks bots (blocked)',"
                      "datetime('now'))")
    ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, reject_reason, updated_at) VALUES "
                  "('Nf','nf.test','https://nf.test/','test','rejected','site unreachable or blocks bots (blocked)',"
                  "datetime('now'))")
    before = ctx.db.scalar("SELECT COUNT(*) FROM events")
    rows = BP.probe(ctx, BP.sample(ctx, 10, 3, False))
    by = {r["firm"]: r for r in rows}
    assert by[a]["status"] == 403 and by[a]["class"] == "bot_block" and by[a]["headers"]["server"] == "cloudflare"
    assert by[a]["other_spelling"]["status"] == 200
    nf = next(r for r in rows if r["firm"] != a)
    assert nf["status"] == 404 and nf["marker_only"] is True
    text = BP.summary(rows)
    assert "other spelling answered 200: 1" in text and "marker word: 1" in text and "192.0.2.10" in text
    assert ctx.db.scalar("SELECT COUNT(*) FROM events") == before                   # nothing stored
    assert json.dumps(rows)                                                          # printable
