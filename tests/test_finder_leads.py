"""Agent 3, 15 Dec evening (Ray: better leads, better companies, faster; forms 500/day 24/7): managing-agent size
and takeovers from the bulk file, daily new companies, contract winners, faster website finding (cache)."""
import json
from datetime import datetime, timedelta

import httpx
import pytest

from leadbot.context import UK
from leadbot.finder import agents, awards, ch_bulk, guess, new_companies, priority, tenders
from leadbot.finder.doctor import report
from leadbot.finder.store import Store
from tests.test_finder_bulk import bulk_zip, row
from tests.test_finder_supply import Web, mock, page


@pytest.fixture(autouse=True)
def _no_overpass_pause(monkeypatch):
    from leadbot.finder import osm as _osm
    monkeypatch.setattr(_osm, "PAUSE_S", 0)


@pytest.fixture
def day(ctx):
    ctx.now = lambda: datetime(2026, 12, 16, 10, 0, tzinfo=UK)
    ch_bulk.ensure_table(ctx)
    return ctx


def rmc(ctx, no, name, care, inc="01/01/2012", area="E", changed=None, prev=None, state="new"):
    ctx.db.execute("INSERT INTO ch_bulk(company_no, name, name_norm, sic, segment, area, care_of, incorporated, score, "
                   "state, care_changed_on, prev_care_of, snapshot) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (no, name, name.lower(), "98000", "core", area, care, inc, 3, state, changed, prev, "2026-12-01"))


def blocks(ctx):
    for i in range(5):                                   # Acme: 5 blocks, 2 incorporated in the last 120 days
        rmc(ctx, f"A{i}", f"{i} ACME COURT RTM LTD", "ACME BLOCK MANAGEMENT LTD" if i % 2 else "Acme Block Management",
            inc="01/11/2026" if i < 2 else "01/01/2010")
    for i in range(3):
        rmc(ctx, f"B{i}", f"{i} BIRCH HOUSE RMC LTD", "BIRCH ESTATES LIMITED")
    for i in range(4):
        rmc(ctx, f"S{i}", f"{i} ELM COURT LTD", "SMITH & CO ACCOUNTANTS")         # not a managing agent
    rmc(ctx, "C0", "1 CEDAR MEWS RTM LTD", "CEDAR PROPERTY MANAGEMENT LTD", changed="2026-12-01",
        prev="OLD AGENT LTD")                                                      # took over one block
    rmc(ctx, "D0", "1 DOVE COURT LTD", "DOVE LETTINGS LTD")                       # one block, nothing new


# ---------------------------------------------------------------- 1. agent size, 2. takeovers
def test_agents_ranked_takeover_then_new_blocks_then_size(day):
    ctx = day
    blocks(ctx)
    assert agents.refresh(ctx) == 4                                  # accountants left out
    a = {r["key"]: r for r in ctx.db.all("SELECT * FROM ch_agents")}
    acme = a["acme block management"]
    assert acme["blocks"] == 5 and acme["new_blocks"] == 2          # dd/mm/yyyy dates read correctly
    assert a["cedar property management"]["gained"] == 1
    assert json.loads(a["cedar property management"]["gained_names"])[0][:2] == ["1 CEDAR MEWS RTM LTD", "OLD AGENT LTD"]
    order = [r["key"] for r in agents.queue(ctx, 10)]
    assert order == ["cedar property management", "acme block management", "birch estates"]   # Dove: 1 block
    assert agents.refresh(ctx) == 0                                  # once a day unless something changed
    assert agents.boost(a["cedar property management"]) > agents.boost(acme) > agents.boost(a["birch estates"]) > 1


def test_bulk_discovery_looks_up_best_agents_first(day, monkeypatch):
    ctx = day
    ctx.settings.companies_house_key = None
    blocks(ctx)
    web = Web({"cedarpropertymanagement.co.uk": (200, page("<h1>Cedar Property Management</h1>"), 0),
               "acmeblockmanagement.co.uk": (200, page("<h1>Acme Block Management</h1>"), 0)})
    monkeypatch.setattr(guess, "resolves", web.resolves)
    mock(ctx, web.handler)
    ctx.db.kv_set("ch_bulk_job_at", ctx.now().isoformat())          # no load step
    ids = ch_bulk.discover(ctx, Store(ctx), 10)
    firms = {r["domain"]: r for r in ctx.db.all("SELECT * FROM firms WHERE id IN (%s)" % ",".join("?" * len(ids)),
                                                 tuple(ids))}
    assert {"cedarpropertymanagement.co.uk", "acmeblockmanagement.co.uk"} <= set(firms)
    cedar, acme = firms["cedarpropertymanagement.co.uk"], firms["acmeblockmanagement.co.uk"]
    assert cedar["score"] > acme["score"]                            # takeover first in the checker queue
    assert "5 block companies" in acme["firm_type"]
    ev = ctx.db.one("SELECT data FROM events WHERE type='lead_signal' AND firm_id=?", (cedar["id"],))
    assert json.loads(ev["data"])["took_over"] == ["1 CEDAR MEWS RTM LTD"]
    assert ctx.db.scalar("SELECT firm_id FROM ch_agents WHERE key='cedar property management'") == cedar["id"]
    # the agents' block rows are not looked up again (agent already seen)
    left = ctx.db.scalar("SELECT COUNT(*) FROM ch_bulk WHERE sic='98000' AND care_of LIKE 'ACME%' AND "
                         "(state='new' OR skipped IS NULL)")
    assert left == 0


def test_verified_agents_scored_up_once_per_check(day):
    ctx = day
    blocks(ctx)
    agents.refresh(ctx)
    ctx.db.execute("INSERT INTO firms(name, domain, website, source, status, score, checked_at) VALUES "
                   "('Acme Block Management Ltd','acme.co.uk','https://acme.co.uk/','ch_bulk','verified',0.5,'t1')")
    fid = ctx.db.scalar("SELECT id FROM firms WHERE domain='acme.co.uk'")
    ctx.db.execute("UPDATE ch_agents SET firm_id=?, link_how='company number (check)' WHERE key='acme block "
                   "management'", (fid,))           # lead 16 Dec: only a STRICT link boosts (test_strict_routing)
    want = agents.boost(ctx.db.one("SELECT * FROM ch_agents WHERE key='acme block management'"))
    assert agents.boost_verified(ctx) == 1
    assert ctx.db.scalar("SELECT score FROM firms WHERE id=?", (fid,)) == round(0.5 * want, 3)
    assert agents.boost_verified(ctx) == 0                           # once per check
    ctx.db.execute("UPDATE firms SET score=0.6, checked_at='t2' WHERE id=?", (fid,))   # re-checked: fresh score
    agents.boost_verified(ctx)
    assert ctx.db.scalar("SELECT score FROM firms WHERE id=?", (fid,)) == round(0.6 * want, 3)
    ctx.db.execute("UPDATE ch_agents SET gained=1, gained_names=? WHERE key='acme block management'",
                   (json.dumps([["9 NEW COURT", "X LTD", "2026-12-01"]]),))
    agents.boost_verified(ctx)                                        # takeover later: the ratio is applied
    new = agents.boost(ctx.db.one("SELECT * FROM ch_agents WHERE key='acme block management'"))
    assert ctx.db.scalar("SELECT score FROM firms WHERE id=?", (fid,)) == pytest.approx(0.6 * new, abs=0.002)
    assert ctx.db.one("SELECT 1 FROM events WHERE type='lead_signal' AND firm_id=?", (fid,))


def test_snapshot_diff_finds_takeovers(day, tmp_path):
    ctx = day
    nov = [row("1 ELM COURT RTM LIMITED", "02000001", "98000", care="ALDER BLOCK MANAGEMENT LTD"),
           row("2 ELM COURT RTM LIMITED", "02000002", "98000", care="ALDER BLOCK MANAGEMENT LTD")]
    dec = [row("1 ELM COURT RTM LIMITED", "02000001", "98000", care="BIRCH ESTATES LTD"),        # took over
           row("2 ELM COURT RTM LIMITED", "02000002", "98000", care="Alder Block Management Ltd"),  # same agent
           row("9 OAK COURT RTM LIMITED", "02000009", "98000", care="BIRCH ESTATES LTD")]           # old block, new here
    for snap, rows, prev in (("2026-11-01", nov, None), ("2026-12-01", dec, "2026-11-01")):
        f = tmp_path / f"{snap}.zip"
        f.write_bytes(bulk_zip(rows))
        ch_bulk.parse_zip(f, snap, ctx.db, prev_snapshot=prev)
    r = {x["company_no"]: x for x in ctx.db.all("SELECT * FROM ch_bulk")}
    assert r["02000001"]["prev_care_of"] == "ALDER BLOCK MANAGEMENT LTD" and r["02000001"]["care_changed_on"] == "2026-12-01"
    assert r["02000002"]["care_changed_on"] is None                  # spelling only: no takeover
    assert r["02000009"]["care_changed_on"] == "2026-12-01" and r["02000009"]["prev_care_of"] is None
    f = tmp_path / "again.zip"                                       # same snapshot read again: nothing new
    f.write_bytes(bulk_zip(dec))
    ch_bulk.parse_zip(f, "2026-12-01", ctx.db, prev_snapshot=None)
    assert ctx.db.scalar("SELECT care_changed_on FROM ch_bulk WHERE company_no='02000001'") == "2026-12-01"
    agents.refresh(ctx, force=True)
    birch = ctx.db.one("SELECT * FROM ch_agents WHERE key='birch estates'")
    assert birch["gained"] == 2 and birch["blocks"] == 2
    assert "took over 1 ELM COURT RTM LIMITED from ALDER BLOCK MANAGEMENT LTD" in report(ctx)


# ---------------------------------------------------------------- 3. new companies (Companies House, daily)
def test_new_companies_go_to_the_front_of_the_bulk_queue(day):
    ctx = day
    ctx.settings.companies_house_key = "k"
    items = [
        {"company_name": "NEW WAVE LETTINGS LTD", "company_number": "16000001", "company_status": "active",
         "date_of_creation": "2026-12-15", "sic_codes": ["68310"],
         "registered_office_address": {"postal_code": "E8 2AA", "locality": "London", "address_line_1": "1 High St"}},
        {"company_name": "3 ROSE COURT RTM COMPANY LIMITED", "company_number": "16000002", "company_status": "active",
         "date_of_creation": "2026-12-14", "sic_codes": ["98000"],
         "registered_office_address": {"postal_code": "N1 1AA", "locality": "London",
                                       "care_of": "Acme Block Management Ltd", "address_line_1": "2 Low St"}},
        {"company_name": "NORTHERN LETTINGS LTD", "company_number": "16000003", "company_status": "active",
         "date_of_creation": "2026-12-15", "sic_codes": ["68310"],
         "registered_office_address": {"postal_code": "M1 1AA", "locality": "Manchester"}}]
    seen = []

    def handler(req):
        seen.append(dict(req.url.params))
        return httpx.Response(200, json={"items": items})
    mock(ctx, handler)
    out = new_companies.run(ctx)
    assert out["queued"] == 2 and out["blocks"] == 1
    assert "98000" in seen[0]["sic_codes"] and seen[0]["incorporated_from"] == "2026-12-13"
    score = ctx.db.scalar("SELECT score FROM ch_bulk WHERE company_no='16000001'")
    assert score >= new_companies.FRESH + 3
    assert new_companies.run(ctx)["queued"] == 0                     # already queued
    agents.refresh(ctx, force=True)
    assert ctx.db.scalar("SELECT new_blocks FROM ch_agents WHERE key='acme block management'") == 1
    assert "New companies (Companies House, last 3 days): last run" in report(ctx)
    ctx.settings.companies_house_key = None
    assert new_companies.run(ctx)["pages"] == 0                      # no key: nothing


# ---------------------------------------------------------------- 4. contract winners
def award(title, supplier, coh=None, pc="SE1 1AA", cpv="50700000", region="London", buyer="Peabody"):
    party = {"id": "S1", "name": supplier, "roles": ["supplier"], "address": {"postalCode": pc}}
    if coh:
        party["identifier"] = {"scheme": "GB-COH", "id": coh}
    return {"ocid": f"ocds-{title[:5]}", "id": "x", "buyer": {"name": buyer},
            "tender": {"title": title, "classification": {"id": cpv},
                       "deliveryAddresses": [{"region": region}]},
            "parties": [party, {"id": "B1", "name": buyer, "roles": ["buyer"], "address": {"region": region}}],
            "awards": [{"id": "a1", "title": title, "status": "active", "date": "2026-12-10",
                        "value": {"amount": 250000}, "suppliers": [{"id": "S1", "name": supplier}]}]}


def test_contract_winners_become_leads(day, monkeypatch):
    ctx = day
    rels = [award("Responsive repairs and voids, North London", "Rapid Build Contractors Ltd", "07777777"),
            award("Responsive repairs framework", "London Borough of Camden"),                    # public body
            award("Software licences", "Code Ltd", "08888888", cpv="48000000"),                    # not our work
            award("Reactive maintenance", "Leeds Builders Ltd", "09999999", pc="LS1 1AA", region="Yorkshire",
                  buyer="Leeds Homes")]                                                           # not our area
    assert [w["name"] for r in rels for w in awards.winners_of(r, "contracts_finder")] == ["Rapid Build Contractors Ltd"]
    calls = []
    monkeypatch.setattr(tenders, "_ocds", lambda c, url, params, source, **k: calls.append(params) or
                        (rels if source == "contracts_finder" else []))
    web = Web({"rapidbuildcontractors.co.uk": (200, page("<p>Rapid Build Contractors Ltd, Company No 07777777</p>"), 0)})
    monkeypatch.setattr(guess, "resolves", web.resolves)
    mock(ctx, web.handler)
    out = awards.run(ctx)
    assert out == {"releases": 4, "winners": 1, "new": 1, "firms": 1}
    assert all(p["stages"] == "award" for p in calls)
    f = ctx.db.one("SELECT * FROM firms WHERE source='award'")
    assert f["company_no"] == "07777777" and "won: Responsive repairs" in f["firm_type"]
    assert ctx.db.one("SELECT firm_id FROM award_winners WHERE key='07777777'")["firm_id"] == f["id"]
    assert [w["name"] for w in awards.winners(ctx)] == ["Rapid Build Contractors Ltd"]
    assert awards.run(ctx)["new"] == 0                              # known winner: no second firm
    assert ctx.db.scalar("SELECT wins FROM award_winners WHERE key='07777777'") == 2
    assert "Contract winners (award notices): last run" in report(ctx)
    assert priority.found_priority(ctx, "award", "core", {"award": "x"}) > priority.found_priority(ctx, "award", "core")


# ---------------------------------------------------------------- 5. faster: lookups cached between batches
def test_lookup_cache_skips_dns_and_dead_domains_next_time(day, monkeypatch):
    ctx = day
    web = Web({"qzxvlettings.co.uk": (500, "down", 0)})
    monkeypatch.setattr(guess, "resolves", web.resolves)
    mock(ctx, web.handler)
    items = [("QZXV LETTINGS LTD", None, None), ("YPLW LETTINGS LTD", None, None)]
    assert [g.site for g in guess.guess_many(ctx, items)] == [None, None]
    dns_first, hits_first = len(web.dns), len([h for h in web.hits if h[1] == "/"])
    assert dns_first > 10 and hits_first >= 1
    assert [g.site for g in guess.guess_many(ctx, items)] == [None, None]
    assert len(web.dns) == dns_first                                  # every DNS answer came from the cache
    assert len([h for h in web.hits if h[1] == "/"]) == hits_first   # the dead site was not fetched again
    st = json.loads(ctx.db.kv_get("guess_cache_stats"))
    assert st["dns_cached"] >= dns_first and st["dead_skipped"] >= 1
    assert guess.prune_cache(ctx.db, days=0) > 0                       # nightly clean-up
    assert "website finder: 16+ lookups side by side" in report(ctx)


def test_cache_entries_expire(day, monkeypatch):
    c = guess.LookupCache({"a.co.uk": (0, 1.0, None), "b.co.uk": (1, 9e12, None)})
    calls = []
    monkeypatch.setattr(guess, "resolves", lambda h: calls.append(h) or True)
    assert c.resolves("a.co.uk") is True and calls == ["a.co.uk"]    # old 'no' answer: asked again
    assert c.resolves("b.co.uk") is True and calls == ["a.co.uk"]    # fresh 'yes': from cache
