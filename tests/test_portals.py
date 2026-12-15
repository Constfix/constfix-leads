"""Supplier portals (agent 10): monthly check + 'register here' tasks for Ray, best first, never repeated, never
signs up by itself."""
from datetime import date, datetime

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


def test_registration_sheet_facts_only(pctx):
    from leadbot.facts import FORBIDDEN, identity_problem
    import re
    sheet = portals.registration_sheet(pctx, "london_tenders_portal")
    assert sheet.startswith("📋 Registration sheet: London Tenders Portal (ProContract)")
    for must in ("12550743", "71-75 Shelton Street, London WC2H 9JQ", "sales@constfix.co.uk", "020 3290 8568",
                 "constfix.co.uk", "London and the towns within about an hour of it", "CHAS-29025871", "UP0952",
                 "valid to 01/04/2027 (check it's still current)", "Public liability: £5m (to 04/07/2027)",
                 "Employers' liability (Zurich): £10m", "Professional indemnity: £100k", "CBDU545021",
                 "50700000 Repair and maintenance services of building installations",
                 "YOU FILL IN YOURSELF: bank details, VAT number, UTR, passwords"):
        assert must in sheet, must
    # never Ray's private details, never the website numbers, nothing secret
    assert identity_problem(sheet) is None
    for bad in ("info@", "8144", "sort code", "account number", "IBAN", "password:", "UTR:"):
        assert bad.lower() not in sheet.lower().replace("passwords and", "").replace("vat number, utr", ""), bad
    assert len(sheet) < 4000                                                      # one Telegram message
    # the descriptions are what Ray pastes into the portal: same rules as outgoing text
    for desc, lo, hi in ((portals.DESCRIPTION_50, 40, 55), (portals.DESCRIPTION_150, 130, 155)):
        assert lo <= len(desc.split()) <= hi
        for pattern, why in FORBIDDEN:
            if "links" in why or "Re:" in why:
                continue
            assert not re.search(pattern, desc, re.I | re.M), why
    # accreditation expiry warnings
    pctx.now = lambda: datetime(2027, 2, 20, 9, 0, tzinfo=UK)
    assert "expires 01/04/2027: renewal due soon" in portals.registration_sheet(pctx)
    pctx.now = lambda: datetime(2027, 4, 2, 9, 0, tzinfo=UK)
    assert "EXPIRED 01/04/2027: renew before registering" in portals.registration_sheet(pctx)


def test_queue_items_point_to_the_sheet(pctx):
    portals.run_monthly(pctx)
    row = pctx.db.one("SELECT * FROM ray_queue WHERE kind='portal' ORDER BY id LIMIT 1")
    assert "Copy-ready answers: send /sheet find_a_tender_cdp" in row["detail"]
    sheet = pctx.db.kv_get("portal_sheet:find_a_tender_cdp")
    assert sheet and "Company number: 12550743" in sheet
    # an older open item gets the new wording on the next run
    pctx.db.execute("UPDATE ray_queue SET detail='old text' WHERE id=?", (row["id"],))
    pctx.now = lambda: datetime(2027, 1, 13, 7, 20, tzinfo=UK)
    portals.run_monthly(pctx)
    assert "/sheet find_a_tender_cdp" in pctx.db.one("SELECT detail FROM ray_queue WHERE id=?", (row["id"],))["detail"]


def test_expiry_watch_reminders_once_each(pctx):
    pctx.now = lambda: datetime(2026, 12, 15, 8, 10, tzinfo=UK)
    assert portals.expiry_watch(pctx) == []                                     # nothing due yet
    pctx.now = lambda: datetime(2027, 1, 31, 8, 10, tzinfo=UK)                  # CHAS + SafeContractor: 60 days
    sent = portals.expiry_watch(pctx)
    assert len(sent) == 2 and all("expires in 60 days (Thu 1 Apr 2027)" in s for s in sent)
    assert "CHAS accreditation (CHAS-29025871)" in sent[0] and "SafeContractor certificate (UP0952)" in sent[1]
    assert portals.expiry_watch(pctx) == []                                     # once only
    pctx.now = lambda: datetime(2027, 3, 20, 8, 10, tzinfo=UK)                  # bot was off at 30 days: one catch-up
    sent = portals.expiry_watch(pctx)
    assert len(sent) == 2 and "expires in 12 days" in sent[0]
    pctx.now = lambda: datetime(2027, 3, 25, 8, 10, tzinfo=UK)
    assert len(portals.expiry_watch(pctx)) == 2                                # the 7-day step
    pctx.now = lambda: datetime(2027, 3, 26, 8, 10, tzinfo=UK)
    assert portals.expiry_watch(pctx) == []
    pctx.now = lambda: datetime(2027, 4, 2, 8, 10, tzinfo=UK)
    sent = portals.expiry_watch(pctx)
    assert len(sent) == 2 and "EXPIRED on Thu 1 Apr 2027" in sent[0]
    assert portals.expiry_watch(pctx) == []
    pctx.now = lambda: datetime(2027, 5, 5, 8, 10, tzinfo=UK)                  # public liability to 4 Jul 2027
    sent = portals.expiry_watch(pctx)
    assert any("Public liability insurance (£5m, Zurich) expires in 60 days" in s for s in sent)
    # Ray renewed CHAS: the new date takes over, reminders restart for it, and the sheet shows it
    assert portals.set_expiry(pctx, "chas", date(2028, 4, 1)) and not portals.set_expiry(pctx, "nope", date(2028, 1, 1))
    assert not any("CHAS" in s for s in portals.expiry_watch(pctx))
    assert "CHAS-29025871, valid to 01/04/2028" in portals.registration_sheet(pctx)
    assert pctx.notifier.sent[-1][0].startswith("📄")
