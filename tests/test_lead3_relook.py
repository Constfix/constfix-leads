"""LEAD3 16 Dec - re-look-up pass (built OFF): rows looked up before without a site, looked up once more with
today's finder (wide shapes, existing proofs, no remembered dead domains), in slug_rerun's tier order + the rest."""
import json
from datetime import date

import pytest

from leadbot.finder import guess as G
from leadbot.finder import relook, slug_rerun
from leadbot.finder.store import Store
from tests.test_finder_supply import Web, mock, page
from tests.test_lead3_f1_rerun import agent, bulk, ico_row, pool  # noqa: F401  fixtures

TODAY = date(2026, 12, 16)


class Lim:
    def __init__(self, base, over):
        self.base, self.over = base, over

    def get(self, *keys, default=None):
        if keys[:2] == ("finder", "relook"):
            return self.over
        return self.base.get(*keys, default=default)


def test_on_at_1500_rows_a_day_in_limits_and_off_without_the_section(ctx):
    s = relook.settings(ctx.limits)
    assert s["enabled"] is True and s["rows_per_day"] == 1500 and s["rows_per_run"] == 150
    ctx.limits = Lim(ctx.limits, {})
    assert relook.settings(ctx.limits)["enabled"] is False                   # code default: off
    assert relook.run(ctx, Store(ctx), 10) == []


def test_tier_order_then_the_rest_and_its_own_tries(pool):
    bulk(pool, "30", "OPTIONSUN LTD", sic="68320", score=1)                  # no sector word: only in the rest
    got = [(t.split()[0], ref) for t, _k, ref, _r in slug_rerun.next_rows(pool.db, TODAY, 100, relook.PREFIX, True)]
    f1 = [(t.split()[0], ref) for t, _k, ref, _r in slug_rerun.next_rows(pool.db, TODAY, 100)]
    assert got[:len(f1)] == f1                                              # the same order as F1 ...
    rest = [ref for t, ref in got[len(f1):]]
    assert got[len(f1)][0] == "T7" and "30" in rest and "9" in rest and "4" in rest and "12" in rest
    assert not {"13", "14", "15", "16"} & {ref for _t, ref in got}         # 98000 / not looked up / site / skipped
    assert len({ref for _t, ref in got}) == len(got)                        # each row once
    slug_rerun._mark(pool.db, "bulk", "2", "T3", "F1 tried it")             # F1's tries don't count for the re-look
    assert ("T3", "2") in [(t.split()[0], ref) for t, _k, ref, _r in
                           slug_rerun.next_rows(pool.db, TODAY, 100, relook.PREFIX, True)]
    slug_rerun._mark(pool.db, "relook:bulk", "2", "T3", "looked")
    assert "2" not in [ref for _t, _k, ref, _r in slug_rerun.next_rows(pool.db, TODAY, 100, relook.PREFIX, True)]


HOME = "<h1>{n}</h1><p>Lettings and block management. 12 Church Street, Enfield EN2 6BE.</p>"


def test_pass_uses_wide_shapes_existing_proofs_and_ignores_remembered_dead_domains(pool, monkeypatch):
    ctx = pool
    ctx.limits = Lim(ctx.limits, {"enabled": True, "rows_per_day": 6, "rows_per_run": 50})
    web = Web({"oldagencylettings.co.uk": (200, page(HOME.format(n="Old Agency Lettings")), 0)})
    monkeypatch.setattr(G, "resolves", web.resolves)
    mock(ctx, web.handler)
    cache = G.LookupCache.load(ctx.db, [])                        # yesterday's lookup marked the site dead
    cache.mark_dead("oldagencylettings.co.uk")
    cache.mark_dead("www.oldagencylettings.co.uk")
    cache.save(ctx.db)
    ids = relook.run(ctx, Store(ctx), 10)
    f = ctx.db.one("SELECT * FROM firms WHERE domain='oldagencylettings.co.uk'")
    assert f and f["id"] in ids and f["source"] == "ch_bulk" and f["company_no"] == "00000001"
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='found' AND firm_id=?", (f["id"],)))
    assert ev["proof"] == "name"                                                # an existing proof, as today
    assert json.loads(f["corporate_evidence"])["relook_tier"].startswith("T3")
    assert ctx.db.scalar("SELECT COUNT(*) FROM slug_tries WHERE kind LIKE 'relook:%'") == 6     # the day's cap
    assert relook.run(ctx, Store(ctx), 10) == []                                               # cap used today
    run = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='ch_relook_run'"))
    assert not ctx.db.one("SELECT 1 FROM events WHERE type='relook_run'")       # the forms lane's own event name
    assert run["rows"] == 6 and run["added"] == 1


def test_pool_uses_wide_candidates_and_a_fresh_cache(ctx):
    lk = G._Lookups(ctx, G.candidates_wide, fresh=True)
    assert lk.extra == {"max_fetches": G.WIDE_FETCHES, "deadline_s": G.WIDE_DEADLINE_S}
    assert lk.cache is not None and not lk.cache.dead
    assert G._Lookups(ctx, G.slug_candidates).extra == {}


def test_report_and_measure_are_read_only(pool):
    before = pool.db.scalar("SELECT COUNT(*) FROM slug_tries")
    text = "\n".join(relook.report_lines(pool.db, pool.limits, TODAY))
    assert "enabled=True" in text and "1500 a day" in text and "T1 agents 3+ blocks" in text and "T7" in text

    def look(client, ua, name, no, pc, alt_names=(), cache=None, candidates_for=None, max_fetches=None,
             deadline_s=None, **kw):
        assert candidates_for is G.candidates_wide and max_fetches == G.WIDE_FETCHES and cache is not None
        if "AGENCY" in name:
            return G.Guess(f"https://{name.split()[0].lower()}agency.co.uk/", 1, 0.1, "names the firm", {}, "name")
        return G.Guess(None, 1, 0.1, "no domain resolves")
    out = "\n".join(relook.measure(pool.db, None, "UA", TODAY, 5, look=look))
    assert "found a site for 2 " in out and "T3 68310" in out and "youngagency.co.uk" in out   # tiers disjoint
    assert pool.db.scalar("SELECT COUNT(*) FROM slug_tries") == before
    assert not pool.db.all("SELECT 1 FROM firms")


def test_allowlisted_read_only_commands():
    from deploy.updater import core
    assert core.parse_request("leadbot finder.relook --measure --n 20")
    assert core.parse_request("leadbot finder.relook --report")
    with pytest.raises(SystemExit):
        relook.main([])


def test_measure_reads_the_database_only_in_its_own_thread(pool):
    """Live (diag lead3-r-14): the read-only connection refused a worker thread's query (agents' company rows)."""
    import threading
    main = threading.get_ident()

    class OneThreadDB:
        def __init__(self, db):
            self.db = db

        def __getattr__(self, k):
            fn = getattr(self.db, k)

            def call(*a, **kw):
                assert threading.get_ident() == main, "database used from a worker thread"
                return fn(*a, **kw)
            return call

    def look(client, ua, name, no, pc, **kw):
        return G.Guess(None, 1, 0.1, "no domain resolves")
    out = "\n".join(relook.measure(OneThreadDB(pool.db), None, "UA", TODAY, 3, look=look))
    assert "T1 agents 3+ blocks" in out


def test_measure_counts_name_proofs_refused_for_a_redirect(pool):
    def look(client, ua, name, no, pc, trace=None, **kw):
        if "AGENCY" in name:
            trace.append({"step": "fetch", "dom": "youngagencylettings.co.uk",
                          "result": "redirects to youngagencylettings.com: 'name' not enough (the home page)"})
            trace.append({"step": "fetch", "dom": "oldagencylettings.co.uk",
                          "result": "redirects to fortoldagency.com: 'name' not enough (the home page)"})
        return G.Guess(None, 1, 0.1, "no site names the firm")
    out = "\n".join(relook.measure(pool.db, None, "UA", TODAY, 5, look=look))
    assert "redirects to another domain: 4 (same name, other ending - e.g. .co.uk -> .com: 2)" in out
    assert "youngagencylettings.co.uk -> youngagencylettings.com" in out


def test_report_counts_finds_after_their_rows_leave_the_pool(pool):
    """Live (lead3-r-17): a found agent / ICO row gets its firm and leaves the pool - the report showed 0 added."""
    slug_rerun._mark(pool.db, "relook:agent", "bubble properties", "T1 agents 3+ blocks", "added", 77)
    pool.db.execute("UPDATE ch_agents SET firm_id=77, relink='found (looked up again)' WHERE key='bubble properties'")
    slug_rerun._mark(pool.db, "relook:ico", "ZA1", "T2 ICO", "no site proved")
    text = "\n".join(relook.report_lines(pool.db, pool.limits, TODAY))
    assert "tried      1  added/linked    1  (100.0% of tried)" in text.split("T1 agents")[1].split("\n")[0]
    assert "tried      1  added/linked    0" in text.split("T2 ICO")[1].split("\n")[0]


def test_the_relook_pass_takes_ico_rows_after_the_register_tiers(pool):
    """Live 16 Dec (lead3-r-17 / r-20): ICO rows gave 4 sites in 279 (1.4%), the 68310 / 68320 tiers ~10% measured."""
    got = [t.split()[0] for t, _k, _ref, _r in slug_rerun.next_rows(pool.db, TODAY, 100, relook.PREFIX, True, True)]
    assert got.index("T2") > max(i for i, t in enumerate(got) if t in ("T3", "T4", "T5", "T6"))
    assert got.index("T2") < got.index("T7") and got[0] == "T1"
    assert relook.MODE["ico_late"] is True
    f1 = [t.split()[0] for t, _k, _ref, _r in slug_rerun.next_rows(pool.db, TODAY, 100)]
    assert f1.index("T2") < f1.index("T3")                                   # F1 keeps R1 round 8's order
