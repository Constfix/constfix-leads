"""LEAD3 16 Dec - F1 re-run in research R1 round 8's order (section 2): big agents (after agent_relink looked),
ICO 'no site names the firm' / time box, 68310, young 68209, 68320 with a sector word (score 4+, young first, outer
before inner), finders' codes, the rest of 68320, young 68201; never 98000; each row once. F1 finds carry proof 'slug'
in their 'found' event (the spot-check selects them). Switch: tunables finder.slug_proof (default OFF per the gate)."""
import json
from datetime import date

import pytest

from leadbot.finder import agent_relink, agents, ch_bulk, ico, slug_rerun
from leadbot.finder import guess as G
from leadbot.finder.store import Store
from tests.test_finder_supply import Web, mock, page

TODAY = date(2026, 12, 16)


def bulk(ctx, no, name, sic="68320", area="CR", score=4, inc="01/01/2010", state="done", site=None, skipped=None):
    ctx.db.execute("INSERT INTO ch_bulk(company_no, name, name_norm, sic, segment, postcode, area, post_town, score, "
                   "state, site, skipped, incorporated, snapshot) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (no, name, " ".join(name.lower().split()), sic, "core", f"{area}1 1AA", area, "LONDON", score,
                    state, site, skipped, inc, "2026-12-01"))


def agent(ctx, key, label, blocks, relink="looked: no site (no site names the firm)", firm_id=None):
    ctx.db.execute("INSERT INTO ch_agents(key, label, blocks, state, relink, firm_id) VALUES (?,?,?,?,?,?)",
                   (key, label, blocks, "done", relink, firm_id))


def ico_row(ctx, ref, name, result, firm_id=None):
    ctx.db.execute("INSERT INTO ico_orgs(ref, name, name_norm, postcode, area, tier, state, result, firm_id) "
                   "VALUES (?,?,?,?,?,?,?,?,?)", (ref, name, name.lower(), "N1 1AA", "N", "tier 1", "done", result,
                                                  firm_id))


@pytest.fixture
def pool(ctx):
    ch_bulk.ensure_table(ctx)
    agents.ensure_table(ctx)
    agent_relink.ensure(ctx)
    ico.ensure_table(ctx)
    slug_rerun.ensure(ctx)
    agent(ctx, "bubble properties", "BUBBLE PROPERTIES LTD", 9)
    agent(ctx, "small lets", "SMALL LETS LTD", 3)
    agent(ctx, "two blocks", "TWO BLOCKS MANAGEMENT LTD", 2)                     # < 3 blocks
    agent(ctx, "not yet", "NOT YET MANAGEMENT LTD", 12, relink=None)            # agent_relink first
    agent(ctx, "linked", "LINKED ESTATES LTD", 7, relink="linked: website", firm_id=1)
    ico_row(ctx, "ZA1", "CROWN PROPERTIES LTD", "no website found (no site names the firm)")
    ico_row(ctx, "ZA2", "TIMEBOX HOMES LTD", "no website found (time box)")
    ico_row(ctx, "ZA3", "ELSEWHERE LTD", "already a firm we know")
    bulk(ctx, "1", "OLD AGENCY LETTINGS LTD", sic="68310", inc="01/01/2001")
    bulk(ctx, "2", "YOUNG AGENCY LETTINGS LTD", sic="68310", inc="05/05/2025")
    bulk(ctx, "3", "YOUNG OPERATOR LIVING LTD", sic="68209", inc="2024-02-02")
    bulk(ctx, "4", "OLD OPERATOR LIVING LTD", sic="68209", inc="01/01/2015")     # 68209 only when young
    bulk(ctx, "5", "INNER YOUNG PROPERTY MANAGEMENT LTD", area="EC", inc="01/03/2025", score=5)
    bulk(ctx, "6", "OUTER YOUNG PROPERTY MANAGEMENT LTD", area="CR", inc="01/03/2025", score=4)
    bulk(ctx, "7", "OUTER OLD ESTATES LTD", area="KT", score=6)
    bulk(ctx, "8", "LOW SCORE PROPERTIES LTD", score=2)
    bulk(ctx, "9", "NO SECTOR WORD LTD", score=6)                                # no sector word: never
    bulk(ctx, "10", "SURVEY CONSULTING PROPERTY LTD", sic="71129")
    bulk(ctx, "11", "YOUNG RENTALS LTD", sic="68201", inc="01/01/2026")
    bulk(ctx, "12", "OLD RENTALS LTD", sic="68201", inc="01/01/2012")            # 68201 only when young
    bulk(ctx, "13", "12 ELM COURT MANAGEMENT LTD", sic="98000", score=9)         # block company: never
    bulk(ctx, "14", "WAITING PROPERTY LTD", state="new")                         # not looked up yet
    bulk(ctx, "15", "HAS SITE LETTINGS LTD", site="https://hassite.co.uk/")
    bulk(ctx, "16", "SKIPPED LETTINGS LTD", skipped="agent seen")
    ctx.db.execute("INSERT INTO ch_bulk(company_no, name, sic, postcode, area, care_of, state) VALUES "
                   "('20', '4 ELM COURT LIMITED', '98000', 'N1 1AA', 'N', 'BUBBLE PROPERTIES LTD', 'done')")
    return ctx


def test_tier_order_follows_r1_round_8(pool):
    got = [(t.split()[0], ref) for t, _k, ref, _r in slug_rerun.next_rows(pool.db, TODAY, 100)]
    assert got == [("T1", "bubble properties"), ("T1", "small lets"),
                   ("T2", "ZA1"), ("T2", "ZA2"),
                   ("T3", "2"), ("T3", "1"), ("T3", "3"),
                   ("T4", "6"), ("T4", "5"), ("T4", "7"),          # young first; outer before inner; then score
                   ("T5", "10"),
                   ("T6", "8"), ("T6", "11")]


def test_tried_rows_are_never_picked_again(pool):
    slug_rerun._mark(pool.db, "agent", "bubble properties", "T1", "looking")
    slug_rerun._mark(pool.db, "bulk", "2", "T3", "no full-name domain proved")
    refs = [ref for _t, _k, ref, _r in slug_rerun.next_rows(pool.db, TODAY, 100)]
    assert "bubble properties" not in refs and "2" not in refs and refs[0] == "small lets"
    assert len(slug_rerun.next_rows(pool.db, TODAY, 3)) == 3


def test_switch_default_off_and_tunable(ctx):
    assert G.FIXFLAGS["slug_proof"] is False and not G.slug_on(ctx) and not G.slug_on()
    ctx.tunables.set(["finder", "slug_proof"], True, "test")
    assert G.slug_on(ctx)
    ctx.tunables.set(["finder", "slug_proof"], False, "test")
    assert not G.slug_on(ctx)


def _web(monkeypatch, ctx, sites):
    web = Web(sites)
    monkeypatch.setattr(G, "resolves", web.resolves)
    mock(ctx, web.handler)
    monkeypatch.setattr(G.SlugCheck, "__call__", lambda self, name, no: True)    # Companies House: exactly one
    ctx.settings.companies_house_key = "k"
    return web


HOME = "<h1>{n}</h1><p>Block management and lettings. 12 Church Street, Enfield EN2 6BE.</p>"


def test_run_adds_marks_and_links(pool, monkeypatch):
    ctx = pool
    web = _web(monkeypatch, ctx, {             # plain names: only the full-name-domain proof can tie these sites
        "bubbleproperties.co.uk": (200, page(HOME.format(n="Bubble Properties")), 0),
        "crownproperties.co.uk": (200, page(HOME.format(n="Crown Properties")), 0),
        "youngagencylettings.co.uk": (200, page(HOME.format(n="Young Agency Lettings")), 0)})   # a distinctive name
    assert slug_rerun.run(ctx, Store(ctx), 10) == [] and web.dns == []         # switch off: nothing at all
    ctx.tunables.set(["finder", "slug_proof"], True, "test")
    ids = slug_rerun.run(ctx, Store(ctx), 10)
    by = {f["domain"]: f for f in ctx.db.all("SELECT * FROM firms")}
    assert set(by) == {"bubbleproperties.co.uk", "crownproperties.co.uk", "youngagencylettings.co.uk"}
    assert sorted(ids) == sorted(f["id"] for f in by.values())
    a = by["bubbleproperties.co.uk"]
    assert a["source"] == "agent_relink" and "9 block companies" in a["firm_type"]
    assert ctx.db.scalar("SELECT firm_id FROM ch_agents WHERE key='bubble properties'") == a["id"]
    assert ctx.db.scalar("SELECT firm_id FROM ico_orgs WHERE ref='ZA1'") == by["crownproperties.co.uk"]["id"]
    assert by["crownproperties.co.uk"]["source"] == "ico"
    assert ctx.db.scalar("SELECT site FROM ch_bulk WHERE company_no='2'") == "https://youngagencylettings.co.uk/"
    proofs = {d: json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='found' AND firm_id=?",
                                          (f["id"],)))["proof"] for d, f in by.items()}
    assert proofs == {"bubbleproperties.co.uk": "slug", "crownproperties.co.uk": "slug",
                      "youngagencylettings.co.uk": "name"}         # the spot-check selects the 'slug' ones
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='found' AND data LIKE '%\"proof\": \"slug\"%'") == 2
    tried = ctx.db.scalar("SELECT COUNT(*) FROM slug_tries")
    assert tried == 13 and not ctx.db.one("SELECT 1 FROM slug_tries WHERE ref IN ('9','13','14','15','16','ZA3')")
    n_dns = len(web.dns)
    assert slug_rerun.run(ctx, Store(ctx), 10) == [] and len(web.dns) == n_dns   # once only
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='slug_rerun' ORDER BY id LIMIT 1"))
    assert ev["added"] == 3 and ev["rows"] == 13


def test_report_is_read_only(pool):
    before = pool.db.scalar("SELECT COUNT(*) FROM slug_tries")
    text = "\n".join(slug_rerun.report_lines(pool.db, TODAY))
    assert pool.db.scalar("SELECT COUNT(*) FROM slug_tries") == before
    assert "T1 agents 3+ blocks" in text and "pool      2" in text
    assert "not yet looked at by agent_relink" in text
    assert "all tiers" in text and "proof 'slug'" in text


def test_report_is_allowlisted_and_never_writes():
    from deploy.updater import core
    assert core.parse_request("leadbot finder.slug_rerun --report")
    with pytest.raises(SystemExit):
        slug_rerun.main([])


def test_agent_whose_full_name_site_is_already_a_firm_is_linked(pool, monkeypatch):
    ctx = pool
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status) VALUES "
                        "('Bubble Properties', 'bubbleproperties.co.uk', 'https://bubbleproperties.co.uk/', 'places', "
                        "'verified')")
    _web(monkeypatch, ctx, {"bubbleproperties.co.uk": (200, page(HOME.format(n="Bubble Properties")), 0)})
    ctx.tunables.set(["finder", "slug_proof"], True, "test")
    slug_rerun.run(ctx, Store(ctx), 10)
    assert ctx.db.scalar("SELECT firm_id FROM ch_agents WHERE key='bubble properties'") == fid
    assert ctx.db.scalar("SELECT result FROM slug_tries WHERE ref='bubble properties'") == "linked to a firm we have"
    assert ctx.db.scalar("SELECT COUNT(*) FROM firms") == 1
