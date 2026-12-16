"""LEAD3 16 Dec (research R1 round 3, card F1): the website finder's 'names the firm, no proof' cases (26% of a live
70-company sample) get a strict second proof, 'full-name domain' (proof 'slug'): the domain IS the firm's full name
with a sector word, a page names the firm in full, a postcode of ours / a London landline, exactly one active Companies
House company of that name (its own number), and no other company number or legal name in the site's legal lines.
Switch guess.FIXFLAGS 'slug_proof': OFF until the read-only 'slug' pass of finder.guess_sample and a 20-site spot-check
show no wrong match. Real names below are R1's live examples."""
import pytest

from leadbot.finder import guess as G
from leadbot.finder import guess_sample
from tests.test_finder_supply import Web, mock, page


@pytest.mark.parametrize("domain,name", [
    ("lindsaylettings.co.uk", "LINDSAY LETTINGS LTD"), ("puritypropertymanagement.com", "PURITY PROPERTY MANAGEMENT LTD"),
    ("skrproperties.com", "SKR PROPERTIES - LETTINGS AND MANAGEMENT LTD"), ("ep-living.co.uk", "EP LIVING LTD"),
    ("progress-estates.co.uk", "PROGRESS ESTATES LTD"), ("bubbleproperties.com", "BUBBLE PROPERTIES LTD")])
def test_full_name_domains(domain, name):
    assert G.slug_match(domain, name)


@pytest.mark.parametrize("domain,name", [
    ("goodall.co.uk", "GOODALL LETTINGS LTD"), ("kksltd.co.uk", "KKS LTD"), ("vineltd.co.uk", "VINE LTD"),
    ("lindsaylettingsltd.co.uk", "LINDSAY LETTINGS LTD"), ("lindsaylettings-london.co.uk", "LINDSAY LETTINGS LTD")])
def test_bare_surnames_initials_and_padding_never(domain, name):
    assert G.slug_match(domain, name) is None


HOME = "<h1>Lindsay Lettings</h1><p>Letting agents in Enfield. 12 Church Street, Enfield EN2 6BE.</p>"


def test_slug_proof_conditions():
    n, d = "LINDSAY LETTINGS LTD", "lindsaylettings.co.uk"
    assert G.slug_proof([page(HOME)], n, "07777777", d) is None
    assert "postcode" in G.slug_proof([page("<h1>Lindsay Lettings</h1><p>Letting agents, Leeds LS1 4AP</p>")], n,
                                      "07777777", d)
    assert G.slug_proof([page("<h1>Lindsay Lettings</h1><p>Call 020 7946 0000</p>")], n, "07777777", d) is None
    assert "in full" in G.slug_proof([page("<h1>Lindsay</h1><p>Enfield EN2 6BE</p>")], n, "07777777", d)
    assert "company number" in G.slug_proof(
        [page(HOME + "<p>Company No. 09999999</p>")], n, "07777777", d)
    assert G.slug_proof([page(HOME + "<p>Company No. 7777777</p>")], n, "07777777", d) is None       # its own
    assert "legal name" in G.slug_proof(
        [page(HOME + "<footer>© 2025 Goodall Holdings Ltd. All rights reserved.</footer>")], n, "07777777", d)
    assert G.slug_proof([page(HOME + "<footer>© 2025 Lindsay Lettings Ltd. Site by Bluefrog Web Design Ltd"
                              "</footer>")], n, "07777777", d) is None


def test_companies_house_must_show_exactly_this_one_company():
    one = [{"name": "LINDSAY LETTINGS LIMITED", "number": "07777777", "status": "active"},
           {"name": "LINDSAY LETTINGS (NORTH) LTD", "number": "01111111", "status": "active"},
           {"name": "LINDSAY LETTINGS LTD", "number": "02222222", "status": "dissolved"}]
    assert G.SlugCheck(None, search=lambda n: one)("LINDSAY LETTINGS LTD", "07777777")
    assert not G.SlugCheck(None, search=lambda n: one)("LINDSAY LETTINGS LTD", "05555555")      # not ours
    two = one + [{"name": "Lindsay Lettings Ltd", "number": "03333333", "status": "active"}]
    assert not G.SlugCheck(None, search=lambda n: two)("LINDSAY LETTINGS LTD", "07777777")      # two of that name
    c = G.SlugCheck(None, search=lambda n: one)
    c.room = 0
    assert not c("LINDSAY LETTINGS LTD", "07777777")                                            # budget used


def test_guess_takes_a_full_name_domain_only_with_the_strict_proof(ctx, monkeypatch):
    from leadbot.http import USER_AGENT
    # a short name ('Bubble Properties') needs the company number or registered postcode today (needs_proof)
    home = "<h1>Bubble Properties</h1><p>Lettings and management in Enfield. 12 Church Street, Enfield EN2 6BE.</p>"
    web = Web({"bubbleproperties.com": (200, page(home), 0)})
    monkeypatch.setattr(G, "resolves", web.resolves)
    mock(ctx, web.handler)
    c = ctx.fetcher.client
    args = (c, USER_AGENT, "BUBBLE PROPERTIES LTD", "07777777", "N1 1AA")     # registered postcode elsewhere
    assert G.needs_proof("BUBBLE PROPERTIES LTD")
    trace = []
    assert G.guess(*args, trace=trace).site is None                           # old: 'names the firm, no proof'
    assert any(t.get("result") == "names the firm, no proof" for t in trace)
    g = G.guess(*args, slug=lambda n, no: True)
    assert g.site == "https://bubbleproperties.com/" and g.proof == "slug" and g.reason == "full-name domain"
    assert G.guess(*args, slug=lambda n, no: False).site is None              # Companies House: not exactly one


def test_switch_is_off_until_the_spot_check(ctx):
    assert G.FIXFLAGS["slug_proof"] is False
    assert G._Lookups(ctx).slug is None
    G.FIXFLAGS["slug_proof"] = True
    try:
        ctx.settings.companies_house_key = "k"
        assert G._Lookups(ctx).slug is not None
    finally:
        G.FIXFLAGS["slug_proof"] = False


def test_guess_sample_measures_the_slug_pass_read_only(ctx):
    rows = [{"company_no": "07777777", "name": "LINDSAY LETTINGS LTD", "postcode": "N1 1AA", "prev_names": None}]

    def look(client, ua, name, no, pc, alt_names=(), trace=None, slug=None, **kw):
        if slug is not None:
            return G.Guess("https://lindsaylettings.co.uk/", 1, 0.1, "full-name domain", {}, "slug")
        trace.append({"step": "candidates", "n": 1})
        trace.append({"step": "dns", "fetching": ["lindsaylettings.co.uk"]})
        trace.append({"step": "fetch", "result": "names the firm, no proof"})
        return G.Guess(None, 1, 0.1, "no site names the firm")
    import leadbot.finder.guess_sample as gs
    orig = gs.sample
    gs.sample = lambda db, sic, n, seed: rows
    try:
        out = guess_sample.run(ctx.db, None, "UA", "68320", 1, look=look, ch_search=lambda n: [])
    finally:
        gs.sample = orig
    assert "Full-name domain proof (slug, F1) on top: +1 site(s)" in out
    assert "LINDSAY LETTINGS LTD" in out.split("SPOT-CHECK")[1] and "https://lindsaylettings.co.uk/" in out


def test_reguess_of_looked_up_rows_runs_only_with_the_switch(ctx, monkeypatch):
    from leadbot.finder import agents, ch_bulk
    from leadbot.finder.store import Store
    ch_bulk.ensure_table(ctx)
    for no, name in (("07777777", "BUBBLE PROPERTIES LTD"), ("08888888", "J SMITH LTD"),
                     ("09999999", "VINE LTD")):
        ctx.db.execute("INSERT INTO ch_bulk(company_no, name, name_norm, sic, segment, postcode, area, post_town, "
                       "score, state, snapshot) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (no, name, name.lower(), "68320", "core", "N1 1AA", "N", "LONDON", 3, "done", "2026-12-01"))
    home = "<h1>Bubble Properties</h1><p>Lettings in Enfield. 12 Church Street, Enfield EN2 6BE.</p>"
    web = Web({"bubbleproperties.com": (200, page(home), 0), "vineltd.co.uk": (200, page("<h1>Vine Ltd</h1>"), 0)})
    monkeypatch.setattr(G, "resolves", web.resolves)
    mock(ctx, web.handler)
    monkeypatch.setattr(G.SlugCheck, "__call__", lambda self, name, no: True)      # Companies House: exactly one
    monkeypatch.setattr(agents, "discover", lambda *a, **k: [])
    from leadbot.finder import legal_relook, relook
    monkeypatch.setattr(relook, "run", lambda *a, **k: [])          # this test is about F1's own switch
    monkeypatch.setattr(legal_relook, "run", lambda *a, **k: [])
    ctx.db.kv_set("ch_bulk_job_at", "9999-12-31")
    ctx.db.kv_set("agent_relink_at", "9999")
    ch_bulk.discover(ctx, Store(ctx), 10)
    assert web.dns == [] and not ctx.db.one("SELECT 1 FROM sqlite_master WHERE name='slug_tries'")   # switch off
    G.FIXFLAGS["slug_proof"] = True
    try:
        ctx.settings.companies_house_key = "k"
        ids = ch_bulk.discover(ctx, Store(ctx), 10)
    finally:
        G.FIXFLAGS["slug_proof"] = False
    f = ctx.db.one("SELECT * FROM firms WHERE domain='bubbleproperties.com'")
    assert f and f["id"] in ids and f["company_no"] == "07777777"
    assert "vineltd.co.uk" not in web.dns and not any(h.startswith("jsmith") for h in web.dns)   # no full-name form
    assert [r["ref"] for r in ctx.db.all("SELECT ref FROM slug_tries")] == ["07777777"]   # no sector word: never picked
    assert ctx.db.scalar("SELECT site FROM ch_bulk WHERE company_no='07777777'") == "https://bubbleproperties.com/"


def test_slug_evidence_lists_what_a_person_needs_to_judge():
    ev = G.slug_evidence(["<p>Lindsay Lettings, 12 Church Street, Enfield EN2 6BE. Tel 020 8123 4567</p>"
                          "<footer>© 2025 Lindsay Lettings Ltd. Registered in England. Company No. 07777777</footer>"])
    assert ev["postcodes"] == ["EN2 6BE"] and ev["landline"] is True and ev["company_numbers"] == ["07777777"]
    assert ev["legal_lines"] and "Lindsay Lettings" in ev["legal_lines"][0]


def test_slug_only_spot_check_samples_the_f1_pool_and_prints_each_match_with_evidence(ctx):
    from leadbot.finder import ch_bulk
    ch_bulk.ensure_table(ctx)
    for no, name, sic in (("07777777", "LINDSAY LETTINGS LTD", "68310"), ("08888888", "OPTIONSUN LTD", "68310"),
                          ("09999999", "BUBBLE PROPERTIES LTD", "68320")):
        ctx.db.execute("INSERT INTO ch_bulk(company_no, name, sic, postcode, state) VALUES (?,?,?,?,?)",
                       (no, name, sic, "N1 1AA", "done"))
    rows = guess_sample.sample_slug(ctx.db, "68310", 50)
    assert [r["company_no"] for r in rows] == ["07777777"]                 # sector word + full-name form, this code

    def look(client, ua, name, no, pc, alt_names=(), trace=None, candidates_for=None, slug=None, **kw):
        assert candidates_for is G.slug_candidates and slug is not None
        trace.append({"step": "fetch", "result": "full-name domain (slug)",
                      "evidence": {"postcodes": ["EN2 6BE"], "landline": True, "company_numbers": [],
                                   "legal_lines": []}})
        return G.Guess("https://lindsaylettings.co.uk/", 1, 0.1, "full-name domain", {}, "slug")
    out = guess_sample.run_slug_only(ctx.db, None, "UA", "68310", 50, ch_search=lambda n: [], look=look)
    assert "'slug' (F1) matches: 1" in out
    assert "MATCH LINDSAY LETTINGS LTD (07777777, registered N1 1AA) -> https://lindsaylettings.co.uk/" in out
    assert "site postcodes ['EN2 6BE']; London landline yes" in out


def test_slug_only_flag_is_allowlisted():
    from deploy.updater import core
    assert core.parse_request("leadbot finder.guess_sample --sic 68310 --n 50 --slug-only")
