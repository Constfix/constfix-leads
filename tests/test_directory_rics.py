"""RICS Find a Surveyor (offices sitemap -> office pages), UKALA page 1, `dircheck --source` and its diagnostics
allowlist entry (agent 6, 15 Dec evening). Page shapes: tests/fixtures/directories (see the README there)."""
from pathlib import Path

import pytest

from leadbot.finder import directories
from leadbot.finder.directories import (
    _profiles_of,
    card_verdict,
    heading_cards,
    meta_content,
    profile_details,
    section_text,
    slug_extra_rank,
)
from leadbot.finder.store import Store
from leadbot.http import Page
from leadbot.tools import dircheck
from tests.test_directory_registers import cfg_of, serve
from tests.test_finder import firm

FIX = Path(__file__).parent / "fixtures" / "directories"
OFFICE = (FIX / "rics_office.html").read_text()
SITEMAP = (FIX / "rics_offices_sitemap.xml").read_text()
HOST = "www.ricsfirms.com"


def office(name, slug, oid, postcode, town="London", region="Greater London", services=(), website=None,
           country="United Kingdom", member_type="Associate Member", works_for="Residential customers"):
    services_block = ("<h2>Surveying services</h2><ul>" + "".join(f"<li>{s}</li>" for s in services) + "</ul>"
                      if services else "")
    website_li = f'<li><a href="{website}" target="_blank" rel="nofollow">Website</a></li>' if website else ""
    return OFFICE.format(name=name, slug=slug, id=oid, postcode=postcode, town=town, region=region,
                         street="1 High Street", country=country, phone="020 7000 0000", website_li=website_li,
                         emailtext="hello" + slug.lower()[:6], member_type=member_type, works_for=works_for,
                         services_block=services_block)


BLOCK = ["Block management", "Service charges", "Property management", "Residential property",
         "Real estate management"]
BUILDING = ["Building surveys", "Dilapidations", "Party wall", "Defects analysis"]


# ---------------------------------------------------------------- page parts
def test_section_text_reads_the_office_services_not_the_site_menu():
    html = office("Brookvale Block Management Limited", "Brookvale-Block-Management-Limited", "900103", "SE1 7PB",
                  services=BLOCK, website="https://brookvale-bm.example")
    sec = section_text(html, r"(?i)^\s*surveying services\s*$")
    assert sec == "Block management Service charges Property management Residential property Real estate management"
    assert "Valuation" not in sec and "Business type" not in sec          # menu (above the h1) and next heading
    assert section_text(html, r"(?i)^nothing like this$") is None
    assert meta_content(html, "business:contact_data:postal_code") == "SE1 7PB."
    assert meta_content(html, "business:contact_data:country_name") == "United Kingdom"
    # label-style headings (no h-tags) still work, ended by the next label of the same kind
    lab = ('<h1>X Ltd</h1><div class="lbl">Surveying services</div><ul><li>Block management</li></ul>'
           '<div class="lbl">Business type</div><p>Private Practice</p>')
    assert section_text(lab, r"(?i)^\s*surveying services\s*$") == "Block management"


def test_rics_block_manager_is_core_and_building_surveyor_is_finders(ctx):
    rics = cfg_of("rics")
    url = "https://www.ricsfirms.com/office/900103/Brookvale-Block-Management-Limited"
    d = profile_details(ctx, rics, office("Brookvale Block Management Limited", "Brookvale-Block-Management-Limited",
                                          "900103", "SE1 7PB", services=BLOCK, website="https://brookvale-bm.example"),
                        url, HOST)
    assert (d["name"], d["website"], d["postcode"], d["why"]) == (
        "Brookvale Block Management Limited", "https://brookvale-bm.example", "SE1 7PB", None)
    assert d["segment"] == "core" and "block / property manager" in d["firm_type"] and d["company_no"] is None
    d = profile_details(ctx, rics, office("Kestrel Chartered Surveyors", "Kestrel-Chartered-Surveyors", "900102",
                                          "KT1 1AA", town="Kingston", region="Surrey", services=BUILDING,
                                          website="https://kestrel-surveyors.example"), url, HOST)
    assert d["why"] is None and d["segment"] == "finders" and d["firm_type"].startswith("building surveyor")


@pytest.mark.parametrize("kw, why", [
    (dict(postcode="HU1 1XE", town="Hull", region="East Riding of Yorkshire", services=BLOCK,
          website="https://pure.example"), "postcode outside our areas"),
    (dict(postcode="2000", country="Australia", services=BLOCK, website="https://au.example"),
     "outside the UK (Australia)"),
    (dict(postcode="EC2V 7HH", services=["Valuation", "Commercial property", "Rent reviews"],
          website="https://val.example"), "services not ours"),
    (dict(postcode="", services=BLOCK, website="https://x.example", country=""), "no UK postcode"),
    (dict(postcode="N1 1AA", services=BLOCK), "no website on profile (name -> domain guess not run here)"),
])
def test_rics_drops(ctx, kw, why):
    html = office("Test Firm Ltd", "Test-Firm-Ltd", "900199", **kw)
    if not kw.get("postcode"):
        html = html.replace("<h3>Address</h3>", "<h3>Contact hours</h3>")
    d = profile_details(ctx, cfg_of("rics"), html, "https://www.ricsfirms.com/office/900199/Test-Firm-Ltd", HOST,
                        guess=False)
    assert d["why"] == why


def test_rics_menu_words_alone_never_keep_an_office(ctx):
    """No services section on the office: the menu's 'Estate & Block Management' must not count."""
    d = profile_details(ctx, cfg_of("rics"), office("Quiet Ltd", "Quiet-Ltd", "900198", "SE1 7PB",
                                                    website="https://quiet.example"),
                        "https://www.ricsfirms.com/office/900198/Quiet-Ltd", HOST)
    assert d["structure_ok"] and d["services"] is None and d["why"] == "services not ours"


def test_rics_without_website_uses_the_name_guess(ctx, monkeypatch):
    asked = []
    monkeypatch.setattr(directories, "GUESS", lambda c, n, no, pc: asked.append((n, no, pc)) or "https://nw.example/")
    d = profile_details(ctx, cfg_of("rics"), office("Northgate Building Consultancy", "Northgate-Building-Consultancy",
                                                    "900107", "N1 9GU", services=BUILDING),
                        "https://www.ricsfirms.com/office/900107/Northgate-Building-Consultancy", HOST)
    assert d["website"] == "https://nw.example/" and d["why"] is None
    assert asked == [("Northgate Building Consultancy", None, "N1 9GU")]


# ---------------------------------------------------------------- sitemap order and slug filters
def test_rics_sitemap_order_place_then_management_then_surveyors(ctx):
    rics = cfg_of("rics")
    page = Page("https://www.ricsfirms.com/sitemap/offices/", "https://www.ricsfirms.com/sitemap/offices/", 200,
                SITEMAP)
    got = [(u.rsplit("/", 2)[-2], second) for u, _, second in _profiles_of(ctx, rics, page, [], HOST)]
    assert got == [("900104", False),                                   # Wimbledon-Survey-Practice: names a place
                   ("900101", True), ("900103", True),                  # lettings / block management words
                   ("900108", True), ("900109", True),                  # Garnet Estates: 2 offices, not the 3rd
                   ("900113", True),                                    # Fenwick Residential Surveyors
                   ("900102", True), ("900107", True)]                  # surveyor words come last
    # never fetched: valuers, Pty (abroad), big names, rural/land, no useful word, non-office URLs
    for slug in ("Pellow-Valuers-Ltd", "Ostrander-Property-Consultants-Pty-Ltd", "Savills-Property-Management",
                 "Tamsin-Rural-and-Land-Agents", "Connell-Consulting"):
        assert slug_extra_rank(rics, f"https://www.ricsfirms.com/office/1/{slug}") is None
    # TPO's single-regex slug_extra still works the same way
    assert slug_extra_rank(cfg_of("tpo"), "https://www.tpos.co.uk/business-search/opus-block-management/") == 0


def test_rics_discovery_end_to_end(ctx, monkeypatch):
    monkeypatch.setattr(directories, "GUESS", lambda *a: None)
    rics = cfg_of("rics")
    assert rics["enabled"] is True and rics["sitemap"] and not rics["render"]
    assert rics["start_urls"] == ["https://www.ricsfirms.com/sitemap/offices/"]
    pages = {
        "/sitemap/offices/": SITEMAP,
        "/office/900104/Wimbledon-Survey-Practice": office(
            "Wimbledon Survey Practice Ltd", "Wimbledon-Survey-Practice", "900104", "SW19 4DS",
            services=["Building surveys", "Party wall"], website="https://wsp-surveys.example"),
        "/office/900101/Harrowgate-Lettings-and-Management-Ltd": office(
            "Harrowgate Lettings and Management Ltd", "Harrowgate-Lettings-and-Management-Ltd", "900101", "HG1 1AA",
            town="Harrogate", region="North Yorkshire", services=BLOCK, website="https://harrowgate.example"),
        "/office/900103/Brookvale-Block-Management-Limited": office(
            "Brookvale Block Management Limited", "Brookvale-Block-Management-Limited", "900103", "SE1 7PB",
            services=BLOCK, website="https://brookvale-bm.example"),
        "/office/900108/Garnet-Estates-Ltd": office(
            "Garnet Estates Ltd", "Garnet-Estates-Ltd", "900108", "CR0 1NA", town="Croydon",
            services=["Residential lettings", "Property management"], website="https://garnet-estates.example"),
        "/office/900109/Garnet-Estates-Ltd": office(
            "Garnet Estates Ltd", "Garnet-Estates-Ltd", "900109", "BR1 1AA", town="Bromley",
            services=["Residential lettings", "Property management"], website="https://garnet-estates.example"),
        "/office/900113/Fenwick-Residential-Surveyors": office(
            "Fenwick Residential Surveyors", "Fenwick-Residential-Surveyors", "900113", "EC2V 7HH",
            services=["Valuation"], website="https://fenwick.example"),
        "/office/900102/Kestrel-Chartered-Surveyors": office(
            "Kestrel Chartered Surveyors", "Kestrel-Chartered-Surveyors", "900102", "KT1 1AA", town="Kingston",
            services=BUILDING, website="https://kestrel-surveyors.example"),
        "/office/900107/Northgate-Building-Consultancy": office(
            "Northgate Building Consultancy", "Northgate-Building-Consultancy", "900107", "N1 9GU",
            services=BUILDING),                                          # no website, guess finds none
    }
    seen = []
    serve(ctx, pages, seen)
    ctx.tunables.set(["directories"], [dict(rics, slug_extra_per_run=20)], "test")
    ids = directories.discover(ctx, Store(ctx), 20)
    got = {ctx.db.scalar("SELECT domain FROM firms WHERE id=?", (i,)) for i in ids}
    assert got == {"wsp-surveys.example", "brookvale-bm.example", "garnet-estates.example",
                   "kestrel-surveyors.example"}
    b = firm(ctx, "brookvale-bm.example")
    assert (b["name"], b["postcode"], b["source"], b["segment"]) == (
        "Brookvale Block Management Limited", "SE1 7PB", "directory:rics", "core")
    k = firm(ctx, "kestrel-surveyors.example")
    assert k["segment"] == "finders" and k["firm_type"].startswith("building surveyor")
    fetched = [u for u in seen if "/office/" in u]
    assert not any(s in u for u in fetched for s in ("Valuers", "Pty", "Savills", "Rural", "Connell", "900110"))
    # every fetched office is remembered for SEEN_DAYS
    assert ctx.db.scalar("SELECT COUNT(*) FROM kv WHERE key LIKE 'dir_seen:rics:%'") == 8


def test_rics_changed_template_is_not_hidden_and_stops_the_run(ctx, monkeypatch):
    """Pages without an h1 / services heading / postcode: not marked seen, and 3 of them stop rics for the run."""
    monkeypatch.setattr(directories, "GUESS", lambda *a: None)
    odd = "<html><body><div class='new-layout'>Brookvale Block Management Limited</div></body></html>"
    page_map = {"/sitemap/offices/": SITEMAP}
    for loc in directories.sitemap_urls(SITEMAP):
        page_map[loc.replace("https://www.ricsfirms.com", "")] = odd
    seen = []
    serve(ctx, page_map, seen)
    rics = cfg_of("rics")
    ctx.tunables.set(["directories"], [dict(rics, slug_extra_per_run=20)], "test")
    assert directories.discover(ctx, Store(ctx), 20) == []
    assert len([u for u in seen if "/office/" in u]) == 3
    assert ctx.db.scalar("SELECT COUNT(*) FROM kv WHERE key LIKE 'dir_seen:rics:%'") == 0
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='directory_structure' AND source='directory:rics'") == 1


def _all_offices(ctx, monkeypatch, make):
    monkeypatch.setattr(directories, "GUESS", lambda *a: None)
    page_map = {"/sitemap/offices/": SITEMAP}
    for i, loc in enumerate(directories.sitemap_urls(SITEMAP)):
        page_map[loc.replace("https://www.ricsfirms.com", "")] = make(i)
    seen = []
    serve(ctx, page_map, seen)
    ctx.tunables.set(["directories"], [dict(cfg_of("rics"), slug_extra_per_run=20)], "test")
    ids = directories.discover(ctx, Store(ctx), 20)
    return ids, [u for u in seen if "/office/" in u]


def test_rics_offices_that_list_no_services_are_normal_offices(ctx, monkeypatch):
    """BUG1 16 Dec (live: RICS re-read the same 5 offices every 2 minutes and never got further): offices whose page
    has the template's postcode + country tags but no 'Surveying services' heading simply list no services."""
    ids, fetched = _all_offices(ctx, monkeypatch, lambda i: office(f"Firm {i} Ltd", "Firm-Ltd", str(i), "SE1 7PB",
                                                                   website=f"https://firm{i}.example"))
    assert ids == [] and len(fetched) == 8                      # every office that passes the slug filters is read
    assert ctx.db.scalar("SELECT COUNT(*) FROM kv WHERE key LIKE 'dir_seen:rics:%' AND value IS NOT NULL") == 8
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='directory_structure'") == 0


def test_rics_offices_missing_the_services_heading_and_the_template_tags_mean_a_new_template(ctx, monkeypatch):
    """h1 fine, but no services heading and no postcode / country tags on 5 of 5 offices: un-hidden, event, stop."""
    def bare(i):
        html = office(f"Firm {i} Ltd", "Firm-Ltd", str(i), "SE1 7PB", website=f"https://firm{i}.example")
        return html.replace('<meta property="business:contact_data:country_name" content="United Kingdom">', "")
    ids, fetched = _all_offices(ctx, monkeypatch, bare)
    assert ids == [] and len(fetched) == 5
    assert ctx.db.scalar("SELECT COUNT(*) FROM kv WHERE key LIKE 'dir_seen:rics:%' AND value IS NOT NULL") == 0
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='directory_structure'") == 1


def test_rics_not_one_office_with_the_services_heading_still_means_a_new_template(ctx, monkeypatch):
    monkeypatch.setattr(directories, "NOSEC_ALL", 6)
    ids, fetched = _all_offices(ctx, monkeypatch, lambda i: office(f"Firm {i} Ltd", "Firm-Ltd", str(i), "SE1 7PB",
                                                                   website=f"https://firm{i}.example"))
    assert ids == [] and len(fetched) == 6
    assert ctx.db.scalar("SELECT COUNT(*) FROM kv WHERE key LIKE 'dir_seen:rics:%' AND value IS NOT NULL") == 0
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='directory_structure'") == 1


# ---------------------------------------------------------------- UKALA page 1 (off until the paging call is known)
UKALA = (FIX / "ukala_directory_p1.html").read_text()
AGENT = ('<div class="agent"><h3>{name}</h3><p>{addr}</p>{web}<a href="#" class="map">Show on map</a></div>')


def ukala_page(rows):
    return UKALA.replace("{agents}", "".join(
        AGENT.format(name=n, addr=a, web=f'<a href="{w}" target="_blank">{w}</a>' if w else "") for n, a, w in rows))


def test_ukala_page1_cards():
    u = cfg_of("ukala")
    assert u["enabled"] is False and u["card_heading"] == "h3"
    html = ukala_page([
        ("108 Lettings & Property Management Ltd", "7 Hornbeam Close Wellingborough NN8 3GF",
         "https://www.108lettings.example"),
        ("1st Property Management and Services", "3rd Floor 86-90 Paul Street London EC2A 4NE", None),
        ("3B Management Services Ltd", "304 High street, Harlington, Hayes UB3 5DU", "https://3bms.example"),
        ("4Homes Lettings", "C/O Lumleys 45B, Queens Road, Essex IG9 5BU", "https://4homes.example/"),
    ])
    got = heading_cards(html, "https://www.ukala.org.uk/agent-search/ukala-agent-directory/", "h3")
    v = {c["name"]: card_verdict(u, c, "www.ukala.org.uk") for c in got}
    assert v["3B Management Services Ltd"] == ("https://3bms.example", None)
    assert v["4Homes Lettings"] == ("https://4homes.example/", None)
    assert v["108 Lettings & Property Management Ltd"][1] == "postcode outside our areas"
    assert v["1st Property Management and Services"][1] == "no website link"


# ---------------------------------------------------------------- dircheck --source (read-only)
def test_dircheck_source_sitemap_prints_verdicts_and_stores_nothing(ctx, monkeypatch, capsys):
    monkeypatch.setattr("leadbot.context.build_context", lambda: ctx)
    guessed = []
    monkeypatch.setattr(directories, "GUESS", lambda *a: guessed.append(a) or "https://never.example/")
    pages = {"/sitemap/offices/": SITEMAP,
             "/office/900104/Wimbledon-Survey-Practice": office(
                 "Wimbledon Survey Practice Ltd", "Wimbledon-Survey-Practice", "900104", "SW19 4DS",
                 services=["Building surveys"], website="https://wsp-surveys.example"),
             "/office/900101/Harrowgate-Lettings-and-Management-Ltd": office(
                 "Harrowgate Lettings and Management Ltd", "Harrowgate-Lettings-and-Management-Ltd", "900101",
                 "HG1 1AA", services=BLOCK, website="https://harrowgate.example")}
    seen = []
    serve(ctx, pages, seen)
    assert dircheck.main(["--source", "rics", "--pages", "1", "--profiles", "3"]) == 0
    out = capsys.readouterr().out
    assert "rics: ON (built-in); source tag directory:rics; segment core; sitemap" in out
    assert "sitemap: 15 URLs; 8 pass the slug filters (1 name a place, 7 second pass)" in out
    assert "Wimbledon Survey Practice Ltd" in out and "wsp-surveys.example" in out and "finders" in out
    assert "postcode outside our areas [2nd pass]" in out
    assert "summary rics: 1 listing page(s), 3 firm(s) checked, 1 kept" in out
    assert "why: " in out and "status 404 1" in out                      # Brookvale's page isn't in this fixture
    assert len([u for u in seen if "/office/" in u]) == 3
    assert ctx.db.scalar("SELECT COUNT(*) FROM firms") == 0 and guessed == []
    assert ctx.db.scalar("SELECT COUNT(*) FROM kv WHERE key LIKE 'dir_%'") == 0


def test_dircheck_source_cards_and_limits(ctx, monkeypatch, capsys):
    monkeypatch.setattr("leadbot.context.build_context", lambda: ctx)
    p1 = ukala_page([("3B Management Services Ltd", "304 High street, Hayes UB3 5DU", "https://3bms.example")])
    serve(ctx, {"/agent-search/ukala-agent-directory/": p1}, [])
    assert dircheck.main(["--source", "ukala", "--pages", "9"]) == 0          # clamped to 3; 'Next' is href="#"
    out = capsys.readouterr().out
    assert "ukala: off (built-in)" in out and "1 cards" in out and "3bms.example" in out
    assert "summary ukala: 1 listing page(s), 1 firm(s) checked, 1 kept" in out
    assert dircheck.main(["--source", "nosuch"]) == 2
    assert "known: tpi, tpo" in capsys.readouterr().out
    # tunables list without it: say so (discovery wouldn't run it)
    ctx.tunables.set(["directories"], [cfg_of("tpi")], "test")
    serve(ctx, {"/agent-search/ukala-agent-directory/": p1}, [])
    dircheck.main(["--source", "ukala", "--pages", "1"])
    assert "doesn't list it: discovery won't run it" in capsys.readouterr().out


def test_dircheck_calls_clicks_next_and_lists_xhr(ctx, monkeypatch, capsys):
    monkeypatch.setattr("leadbot.context.build_context", lambda: ctx)

    class El:
        def __init__(self, text, page):
            self.text, self.page = text, page

        def inner_text(self):
            return self.text

        def click(self, timeout=0):
            self.page.clicked.append(self.text)
            self.page.fire("GET", 200, "application/json", "https://www.ukala.org.uk/wp-json/x/agents?page=2", "",
                           '{"agents": []}')

    class Req:
        def __init__(self, method, url, post):
            self.method, self.url, self.post_data, self.resource_type = method, url, post, "xhr"

    class Resp:
        def __init__(self, method, status, ctype, url, post, body):
            self.request, self.status, self.headers, self._b = Req(method, url, post), status, {
                "content-type": ctype}, body

        def text(self):
            return self._b

    class FakePage:
        def __init__(self):
            self.handlers, self.clicked = [], []

        def on(self, ev, fn):
            self.handlers.append(fn)

        def fire(self, *a):
            for h in self.handlers:
                h(Resp(*a))

        def query_selector_all(self, sel):
            return [El("Reset Search", self), El("2", self), El("Next>", self)]

        def wait_for_load_state(self, *a, **k):
            pass

    class FakeRenderer:
        def __init__(self, c):
            self._page = FakePage()

        def _start(self):
            pass

        def get(self, url, wait_for=None):
            return Page(url, url, 200, "<html></html>")

        def close(self):
            pass

    monkeypatch.setattr(directories, "RENDERER", FakeRenderer)
    assert dircheck.main(["--source", "ukala", "--calls"]) == 0
    out = capsys.readouterr().out
    assert "clicking 'Next>'" in out and "GET 200 application/json https://www.ukala.org.uk/wp-json/x/agents?page=2" in out


def test_dircheck_rejects_unknown_options(capsys):
    assert dircheck.main(["--pages", "2"]) == 2
    assert "unknown option --pages" in capsys.readouterr().out


# ---------------------------------------------------------------- diagnostics allowlist
def test_updater_allows_dircheck_source_only_with_safe_options():
    from deploy.updater import core
    # tpo and rics are left out on purpose (their terms; REVIEW1 S5)
    assert set(core.DIRECTORY_NAMES) == {c["name"] for c in directories.DIRECTORIES} - {"tpo", "rics"}
    cmds = core.parse_request("leadbot tools.dircheck --source tpi --pages 2\n"
                              "leadbot tools.dircheck --source ukala --calls\n"
                              "docker compose exec -T leadbot python -m leadbot.tools.dircheck --source lca "
                              "--pages 1 --profiles 12\n")
    assert [c.args for c in cmds] == [["tools.dircheck", "--source", "tpi", "--pages", "2"],
                                      ["tools.dircheck", "--source", "ukala", "--calls"],
                                      ["tools.dircheck", "--source", "lca", "--pages", "1", "--profiles", "12"]]
    for bad in ["leadbot tools.dircheck --source nosuch",
                "leadbot tools.dircheck --source rics --pages 2",
                "leadbot tools.dircheck --source tpo --calls",
                "leadbot tools.dircheck --source rics --pages 9",
                "leadbot tools.dircheck --source rics --profiles 99",
                "leadbot tools.dircheck --source RICS",
                "leadbot tools.dircheck https://www.ricsfirms.com/sitemap/offices/",
                "leadbot tools.dircheck --xhr https://safeagents.co.uk/find-an-agent/",
                "leadbot tools.dircheck --profile rics https://www.ricsfirms.com/office/1/X",
                "leadbot tools.dircheck --source rics --calls=1",
                "leadbot tools.dircheck --source rics --guess"]:
        with pytest.raises(core.RequestRejected):
            core.parse_request(bad)
