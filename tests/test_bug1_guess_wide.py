"""BUG1 16 Dec: only ~2% of name-passing Companies House companies get a website. Wider domain shapes
(candidates_wide), a trace of why a lookup ended, and the read-only before / after sample (finder.guess_sample)."""
import importlib.util
import sys
from pathlib import Path

import httpx
import pytest

from leadbot.finder import ch_bulk, guess, guess_sample


def test_wide_shapes_come_after_todays_and_stay_bounded():
    for n in ("SMITH & JONES LETTINGS LTD", "ACME LETTINGS MANAGEMENT LTD", "FAIRDEAL PROPERTIES LTD",
              "THE ARCHER & BOW ESTATES LTD", "LONDON ESTATES LTD"):
        base, wide = guess.candidates(n), guess.candidates_wide(n)
        assert wide[:len(base)] == base and len(wide) <= guess.WIDE_MAX and len(set(wide)) == len(wide)
    w = guess.candidates_wide("SMITH & JONES LETTINGS LTD")
    assert "smithandjones.co.uk" in w and "smith-jones.co.uk" in w
    assert "acmelettings.uk" in guess.candidates_wide("ACME LETTINGS MANAGEMENT LTD")
    assert "london.co.uk" not in guess.candidates_wide("LONDON ESTATES LTD")      # a place alone is no domain


def _client(pages):
    def handler(req):
        host = req.url.host.removeprefix("www.")
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        if host in pages:
            return httpx.Response(200, text=pages[host])
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)


def test_trace_says_why_and_wide_shapes_find_the_site(monkeypatch):
    live = {"smithandjones.co.uk": "<h1>Smith and Jones Lettings Ltd</h1><p>Company no. 01234567</p>",
            "smithjoneslettings.co.uk": "<h1>Smith Jones Lettings - domain for sale</h1><p>Buy this domain</p>"}
    monkeypatch.setattr(guess, "resolves", lambda h: h.removeprefix("www.") in live)
    client = _client(live)
    tr = []
    g = guess.guess(client, "UA", "SMITH & JONES LETTINGS LTD", "01234567", "N1 1AA", trace=tr)
    assert g.site is None
    assert guess_sample.why(tr, g) == "parked / for sale"
    tr2 = []
    g2 = guess.guess(client, "UA", "SMITH & JONES LETTINGS LTD", "01234567", "N1 1AA", trace=tr2,
                     candidates_for=guess.candidates_wide, max_fetches=5)
    assert g2.site == "https://smithandjones.co.uk/" and g2.proof == "company_no"


def test_sample_report_is_read_only_and_counts_before_after(ctx, monkeypatch):
    ch_bulk.ensure_table(ctx)
    for i, nm in enumerate(["SMITH & JONES LETTINGS LTD", "NOWHERE ESTATES LTD"]):
        ctx.db.execute("INSERT INTO ch_bulk(company_no, name, sic, state, postcode) VALUES (?,?,?,?,?)",
                       (f"0123456{i}", nm, "68320", "done", "N1 1AA"))
    live = {"smithandjones.co.uk": "<h1>Smith and Jones Lettings Ltd</h1><p>Company no. 01234560</p>"}
    monkeypatch.setattr(guess, "resolves", lambda h: h.removeprefix("www.") in live)
    before = ctx.db.scalar("SELECT COUNT(*) FROM kv")
    out = guess_sample.run(ctx.db, _client(live), "UA", "68320", 50)
    assert "before: 0 of 2 found a site" in out and "after: 1 of 2 found a site" in out
    assert "no candidate domain resolves" in out and "Wider shapes: +1 site(s) on 2" in out
    assert ctx.db.scalar("SELECT COUNT(*) FROM kv") == before
    assert not ctx.db.scalar("SELECT COUNT(*) FROM ch_bulk WHERE site IS NOT NULL")


def test_allowlisted_with_safe_options_only():
    spec = importlib.util.spec_from_file_location("upd_core_bug1g", Path(__file__).parents[1] / "deploy/updater/core.py")
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core_bug1g"] = core
    spec.loader.exec_module(core)
    assert core.parse_request("leadbot finder.guess_sample --sic 68320 --n 50\n")
    for bad in ("leadbot finder.guess_sample --n 500\n", "leadbot finder.guess_sample --sic 1\n"):
        with pytest.raises(core.RequestRejected):
            core.parse_request(bad)


def test_the_finder_uses_wide_shapes_only_when_switched_on(ctx, monkeypatch):
    seen = []

    def fake(client, ua, name, no, pc, alt_names=(), cache=None, candidates_for=None, max_fetches=3,
             deadline_s=8.0, **kw):
        seen.append((candidates_for, max_fetches, deadline_s))
        return guess.Guess(None, 0, 0.0, "x")
    monkeypatch.setattr(guess, "guess", fake)
    guess.guess_many(ctx, [("ACME LETTINGS LTD", None, None)])
    assert seen[-1] == (None, 3, 8.0)                       # off by default (live: no gain, 1.8x the lookup time)
    ctx.tunables.set(["finder", "guess_wide"], True, "test")
    guess.guess_many(ctx, [("ACME LETTINGS LTD", None, None)])
    assert seen[-1] == (guess.candidates_wide, guess.WIDE_FETCHES, guess.WIDE_DEADLINE_S)


def test_officer_postcode_proves_a_site_that_names_the_firm(monkeypatch):
    live = {"rosewillestates.co.uk": "<h1>Rosewill</h1><p>Estate agents and lettings in Croydon. Visit us: 12 High St, "
                                     "CR0 1AA</p>"}
    monkeypatch.setattr(guess, "resolves", lambda h: h.removeprefix("www.") in live)
    client = _client(live)
    g = guess.guess(client, "UA", "ROSEWILL ESTATES LTD", "07000001", "EC1V 2NX")     # registered at an accountant
    assert g.site is None
    asked = []
    g = guess.guess(client, "UA", "ROSEWILL ESTATES LTD", "07000001", "EC1V 2NX",
                    officer_postcodes=lambda: asked.append(1) or {"CR0 1AA"})
    assert g.site == "https://rosewillestates.co.uk/" and g.proof == "officer_postcode" and asked == [1]
    # a virtual office / another word set never proves it; no call when nothing names the firm
    assert guess.officer_proof(live["rosewillestates.co.uk"], "ROSEBANK HOMES LTD", {"CR0 1AA"}) is None
    from leadbot.virtual_offices import is_virtual_office
    if is_virtual_office("EC1V 2NX"):
        assert guess.officer_proof("<h1>Rosewill</h1><p>124 City Road, EC1V 2NX</p>", "ROSEWILL ESTATES LTD",
                                   {"EC1V 2NX"}) is None
    asked.clear()
    g = guess.guess(client, "UA", "OTHER FIRM LTD", "07000002", "EC1V 2NX", officer_postcodes=lambda: asked.append(1))
    assert asked == []


def test_officer_lookups_have_a_daily_budget(ctx, monkeypatch):
    from leadbot.checker import apis
    ctx.settings.companies_house_key = "k"
    calls = []
    monkeypatch.setattr(apis, "ch_officer_postcodes", lambda c, no: calls.append(no) or {"N1 1AA"})
    ctx.tunables.set(["finder", "guess_officer_per_day"], 2, "test")
    b = guess.OfficerBudget(ctx)
    assert [b.postcodes(x) for x in ("1", "2", "3")] == [{"N1 1AA"}, {"N1 1AA"}, set()] and calls == ["1", "2"]
    b.save()
    assert guess.OfficerBudget(ctx).room == 0                          # the day's budget is spent
    ctx.tunables.set(["finder", "guess_officer_per_day"], 0, "test")
    ctx.now = lambda: __import__("datetime").datetime(2026, 12, 17, 9, 0)
    assert guess.OfficerBudget(ctx).room == 0                          # 0 = off


def test_sample_reports_the_officer_pass(ctx, monkeypatch):
    ch_bulk.ensure_table(ctx)
    ctx.db.execute("INSERT INTO ch_bulk(company_no, name, sic, state, postcode) VALUES (?,?,?,?,?)",
                   ("07000001", "ROSEWILL ESTATES LTD", "68320", "done", "EC1V 2NX"))
    live = {"rosewillestates.co.uk": "<h1>Rosewill</h1><p>Estate agents. 12 High St, CR0 1AA</p>"}
    monkeypatch.setattr(guess, "resolves", lambda h: h.removeprefix("www.") in live)
    out = guess_sample.run(ctx.db, _client(live), "UA", "68320", 50, officers=lambda no: {"CR0 1AA"})
    assert "after: 0 of 1" in out and "officers: 1 of 1" in out and "(officer_postcode)" in out
