"""Supplier portals (agent 10): monthly check + 'register here' tasks for Ray, best first, never repeated, never
signs up by itself."""
from datetime import datetime

import httpx
import pytest

from leadbot import portals
from leadbot.context import UK
from leadbot.http import PoliteFetcher


@pytest.fixture
def pctx(ctx, tmp_path):
    ctx.now = lambda: datetime(2026, 12, 15, 7, 20, tzinfo=UK)
    calls = []

    def handler(req):
        calls.append((req.method, str(req.url)))
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        if "059919-2025" in str(req.url):                 # Sutton notice withdrawn: page gone
            return httpx.Response(404, text="not found")
        return httpx.Response(200, html="<html><body>Supplier registration</body></html>")
    ctx.fetcher = PoliteFetcher(tmp_path / "pc", per_host_delay=0,
                                client=httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True))
    ctx.calls = calls
    return ctx


def queued(ctx):
    return ctx.db.all("SELECT * FROM ray_queue WHERE kind='portal' ORDER BY id")


def test_monthly_queue_best_first_never_repeated(pctx):
    out = portals.run_monthly(pctx)
    rows = queued(pctx)
    assert out["queued"] == portals.MAX_QUEUED_PER_RUN == len(rows)
    assert rows[0]["title"] == "Register: Find a Tender (central digital platform): supplier registration"
    assert all(portals.PORTALS[i].priority == 1 for i in range(len(rows)))     # priority 1 first
    assert "sutton_housing_supply_chain" in out["down"]
    assert all(m == "GET" for m, _ in pctx.calls)                              # only looks, never posts/signs up
    d = rows[0]["detail"]
    assert "Who buys through it" in d and "never signs up for you" in d and "PPON" in d
    assert portals.run_monthly(pctx) == {"checked": 0, "queued": 0, "down": [], "skipped_done": 0}   # < 28 days
    # a month later: the next batch; the ones already queued (any status) are not queued again
    pctx.db.execute("UPDATE ray_queue SET status='done' WHERE id=?", (rows[0]["id"],))
    pctx.now = lambda: datetime(2027, 1, 13, 7, 20, tzinfo=UK)
    out2 = portals.run_monthly(pctx)
    rows2 = queued(pctx)
    assert out2["skipped_done"] == 6 and out2["queued"] >= 1
    assert len({r["title"] for r in rows2}) == len(rows2)                       # no duplicates
    assert not any("Sutton" in r["title"] for r in rows2)                        # page down: not queued
    paid = [r for r in rows2 if "Constructionline" in r["title"] or "Achilles" in r["title"]]
    assert all("Paid" in r["detail"] or "PAID" in r["detail"] for r in paid)


def test_mark_done_and_summary(pctx):
    portals.run_monthly(pctx)
    assert portals.mark_done(pctx, "london_tenders_portal")
    assert not portals.mark_done(pctx, "nope")
    row = pctx.db.one("SELECT status FROM ray_queue WHERE title='Register: London Tenders Portal (ProContract)'")
    assert row["status"] == "done"
    s = portals.summary(pctx)
    assert s.startswith("🏛 Supplier portals: 1 registered, 5 waiting for you")
    pctx.db.kv_set("paused", "1")
    assert portals.run_monthly(pctx, force=False)["checked"] == 0


def test_portal_list_is_sane():
    keys = [p.key for p in portals.PORTALS]
    assert len(keys) == len(set(keys)) >= 12
    for p in portals.PORTALS:
        assert p.url.startswith("https://") and p.priority in (1, 2, 3)
        assert p.free or "paid" in p.need.lower()
        assert "8144" not in p.need and "info@" not in p.need                  # never Ray's private numbers
