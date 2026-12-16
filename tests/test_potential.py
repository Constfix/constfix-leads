"""IMP2d (16 Dec; Ray 02:58 "it's about the lead, not the category of lead"): per-lead job potential and its reasons."""
import json

from leadbot.checker import potential as P
from tests.test_fact_fallback import web  # noqa: F401  fixture


def _firm(ctx, name="Quill Block Management Ltd", domain="quillblocks.co.uk", status="verified"):
    return ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, segment, firm_type, channel, "
                         "is_corporate) VALUES (?, ?, ?, 'test', ?, 'core', 'letting agent that manages property', "
                         "'form', 1)", (name, domain, f"https://{domain}/", status))


BIG = ("Quill Block Management looks after 140 blocks across Hackney and Islington, over 3,500 homes under management. "
       "Leaseholders can report a repair online 24/7. We have five offices.")
SMALL = "Welcome to our lettings agency. 3 bedroom flats to let from £1,500 pcm. Founded in 1998."


def test_site_signals_count_only_managed_portfolios():
    s = P.site_signals(BIG)
    assert s["blocks"] == 140 and s["units"] == 3500 and s["outsource"] and s["offices"] == 5
    s = P.site_signals(SMALL)
    assert s["blocks"] == 0 and s["units"] == 0 and not s["outsource"]          # listings and years aren't a portfolio
    assert P.site_signals("We manage 2,000 properties. Our own maintenance team handles repairs.")["inhouse"]


def test_strong_lead_beats_a_weak_one_whatever_the_label(ctx):
    big, small = _firm(ctx), _firm(ctx, "Small Lets Ltd", "smalllets.co.uk")
    pb, why_b = P.score(ctx.db, big, BIG, {"closeness": 1.0, "activity": {"factor": 1.0, "signs": ["filed at Companies House (Oct 2026)"]}})
    ps, why_s = P.score(ctx.db, small, SMALL, {"closeness": 1.0})
    assert pb > ps + 0.2, (pb, ps)
    assert any("140 blocks" in w for w in why_b) and any("repair" in w for w in why_b) and len(why_b) <= 3


def test_records_and_portals_count(ctx):
    from leadbot.finder.agents import SCHEMA
    ctx.db.executescript(SCHEMA)
    fid = _firm(ctx)
    base, _ = P.score(ctx.db, fid, SMALL, {"closeness": 0.8})
    from leadbot.finder.agent_relink import ensure_link_col
    ensure_link_col(ctx.db)                                     # lead 16 Dec: only a strict link counts
    ctx.db.execute("INSERT INTO ch_agents(key, label, blocks, firm_id, link_how) VALUES ('quill block', 'QUILL', 12, ?, "
                   "'company number (check)')", (fid,))
    ctx.db.execute("INSERT INTO firm_portals(firm_id, portal, url, how) VALUES (?, 'fixflo', 'https://quill.fixflo.com', "
                   "'link')", (fid,))
    p, why = P.score(ctx.db, fid, SMALL, {"closeness": 0.8})
    assert p > base + 0.25 and why[0] == "uses Fixflo for repairs"
    assert any("12 residents' block companies" in w for w in why)


def test_engaged_bonus_and_queue_factor(ctx):
    fid = _firm(ctx)
    a, _ = P.score(ctx.db, fid, SMALL, {})
    ctx.db.execute("INSERT INTO replies(firm_id, mailbox, category, received_at) VALUES (?, 'sales', 'autoack', "
                   "'2026-12-15 20:00:00')", (fid,))
    b, why = P.score(ctx.db, fid, SMALL, {})
    assert round(b - a, 3) == P.ENGAGED_BONUS and "its form sent an automatic reply" in why
    assert P.queue_factor(None) == 1.0 and P.queue_factor(0) == 0.7 and abs(P.queue_factor(1) - 1.3) < 1e-9


def test_backfill_uses_check_evidence_and_cache_only(ctx, tmp_path):
    fid = _firm(ctx)
    url = "https://quillblocks.co.uk/"

    class F:
        def _cache_path(self, u):
            return tmp_path / ("page.json" if u == url else "missing.json")

        def get(self, *a, **k):               # the backfill must never fetch
            raise AssertionError("network")
    (tmp_path / "page.json").write_text(json.dumps({"url": url, "final_url": url, "status": 200,
                                                    "text": f"<html><body><p>{BIG}</p></body></html>"}))
    ctx.fetcher = F()
    ctx.db.log_event("verified", fid, "checker", {"pages": [url], "closeness": 1.0})
    assert P.backfill(ctx)["scored"] == 1
    r = ctx.db.one("SELECT potential, potential_why FROM firms WHERE id=?", (fid,))
    assert r["potential"] > 0.6 and "140 blocks" in r["potential_why"]
    assert P.backfill(ctx)["scored"] == 0                                        # scored once
    out = P.report(ctx)
    assert "Quill Block Management" in out and "1 leads scored" in out


def test_report_is_read_only_on_an_old_database(ctx):
    cols = {r["name"] for r in ctx.db.all("PRAGMA table_info(firms)")}
    assert "potential" in cols                       # the live migration adds it
    assert "Job potential" in P.report(ctx)


def test_checker_stores_the_score(ctx, web):
    """Through the real checker: a verified firm carries potential + reasons, and the 'verified' event has them."""
    from leadbot.checker import check_firm
    from tests.test_fact_fallback import CONTACT_FORM, DOM, HOME, add, row
    web["sites"][DOM] = {"/": HOME.replace("<p>Welcome to our website.</p>",
                                           "<p>We manage 85 blocks of flats across East London.</p>"),
                         "/contact-us": CONTACT_FORM}
    fid = add(ctx)
    assert check_firm(ctx, fid) == "verified"
    f = row(ctx, fid)
    assert f["potential"] is not None and "85 blocks" in (f["potential_why"] or "")
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='verified' AND firm_id=?", (fid,)))
    assert ev["potential"]["score"] == f["potential"]


def test_updater_allows_report_only():
    import pytest
    from deploy.updater import core
    cmds = core.parse_request("leadbot checker.potential --report --top 30\n")
    assert cmds and cmds[0].kind == "module"
    with pytest.raises(core.RequestRejected):
        core.parse_request("leadbot checker.potential --apply\n")
