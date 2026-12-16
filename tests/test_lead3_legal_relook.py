"""LEAD3 16 Dec - R2 round 9: card A (legal-page re-look of the core Companies House agents with no website, OFF)
and card B (keep register-row sites whose home page shows a CAPTCHA widget - never a bot wall - OFF)."""
import json
from datetime import date

import httpx
import pytest

from leadbot.finder import ch_bulk, legal_relook, slug_rerun
from leadbot.finder import guess as G
from leadbot.finder.store import Store
from leadbot.http import USER_AGENT
from tests.test_finder_supply import page
from tests.test_lead3_agent_relink import day  # noqa: F401  fixture
from tests.test_lead3_name_proof_hardening import Net

TODAY = date(2026, 12, 16)


class Lim:
    def __init__(self, base, over):
        self.base, self.over = base, over

    def get(self, *keys, default=None):
        if keys[:1] == ("finder",) and len(keys) >= 2 and keys[1] in self.over:
            return self.over[keys[1]]
        return self.base.get(*keys, default=default)


class SiteNet(Net):
    """Net with sub-pages: sites[host] = {path: html} as well."""

    def handler(self, req):
        got = self.sites.get(req.url.host)
        if isinstance(got, dict):
            self.hits.append((req.url.host, req.url.path))
            if req.url.path == "/robots.txt":
                return httpx.Response(200, text=got["/robots.txt"]) if "/robots.txt" in got else httpx.Response(404)
            html = got.get(req.url.path) or got.get(req.url.path.rstrip("/"))
            return httpx.Response(200, html=html) if html else httpx.Response(404)
        return super().handler(req)


@pytest.fixture
def web(monkeypatch):
    def make(sites):
        n = SiteNet(sites)
        monkeypatch.setattr(G, "resolves", n.resolves)
        return n, httpx.Client(transport=httpx.MockTransport(n.handler), follow_redirects=True)
    return make


HOME = page("<h1>Crown Properties</h1><p>Lettings and property management.</p>"
            "<footer><a href='/privacy-notice'>Privacy</a> <a href='/our-terms'>Terms</a> "
            "<a href='https://facebook.com/crown'>Facebook</a></footer>")
PRIVACY = page("<p>Crown Properties Ltd is registered in England, company number 09876543. Registered office: "
               "12 High Street, Enfield EN2 6BE.</p>")


# ---------------------------------------------------------------- card A: legal pages
def test_legal_links_are_the_sites_own_footer_links_then_the_usual_paths():
    links = G.legal_links(HOME, "https://crownproperties.co.uk/", G.PROOF_PATHS)
    assert links == ["https://crownproperties.co.uk/privacy-notice", "https://crownproperties.co.uk/our-terms",
                     "https://crownproperties.co.uk/privacy-policy"]
    other = page("<footer><a href='https://othersite.co.uk/privacy'>Privacy</a></footer>")
    assert all("othersite" not in u for u in G.legal_links(other, "https://crownproperties.co.uk/"))


def test_the_company_number_on_a_legal_page_proves_the_site_only_with_legal_pages(web):
    n, c = web({"crownproperties.co.uk": {"/": HOME, "/privacy-notice": PRIVACY}})
    assert G.guess(c, USER_AGENT, "CROWN PROPERTIES LIMITED", "09876543", "N1 1AA").site is None   # today: no
    g = G.guess(c, USER_AGENT, "CROWN PROPERTIES LIMITED", "09876543", "N1 1AA", legal_pages=True,
                deadline_s=G.LEGAL_DEADLINE_S)
    assert g.site == "https://crownproperties.co.uk/" and g.proof == "company_no" and "(legal page)" in g.reason


def test_a_legal_page_never_proves_on_the_name_alone_and_robots_is_honoured(web):
    named = page("<p>Crown Properties - privacy notice. We are a lettings agent.</p>")
    n, c = web({"crownproperties.co.uk": {"/": HOME, "/privacy-notice": named}})
    assert G.guess(c, USER_AGENT, "CROWN PROPERTIES LIMITED", "09876543", "N1 1AA", legal_pages=True).site is None
    n, c = web({"crownproperties.co.uk": {"/": HOME, "/privacy-notice": PRIVACY,
                                         "/robots.txt": "User-agent: *\nDisallow: /privacy-notice\n"}})
    g = G.guess(c, USER_AGENT, "CROWN PROPERTIES LIMITED", "09876543", "N1 1AA", legal_pages=True)
    assert g.site is None and ("crownproperties.co.uk", "/privacy-notice") not in n.hits
    regpc = page("<p>Crown Properties Limited, 12 High Street, Enfield EN2 6BE</p>")        # registered name + postcode
    n, c = web({"crownproperties.co.uk": {"/": HOME, "/our-terms": regpc}})
    assert G.guess(c, USER_AGENT, "CROWN PROPERTIES LIMITED", None, "EN2 6BE", legal_pages=True).proof == "postcode"


def bulk(ctx, no, name, sic="68320", inc="01/01/2015", score=3):
    ctx.db.execute("INSERT INTO ch_bulk(company_no, name, name_norm, sic, segment, postcode, area, post_town, score, "
                   "state, incorporated, snapshot) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                   (no, name, name.lower(), sic, "core", "N1 1AA", "N", "LONDON", score, "done", inc, "2026-12-01"))


@pytest.fixture
def pool(ctx):
    ch_bulk.ensure_table(ctx)
    slug_rerun.ensure(ctx)
    bulk(ctx, "1", "ALPHA PROPERTY MANAGEMENT LIMITED")                         # L2 strong
    bulk(ctx, "2", "BETA LETTINGS LIMITED", sic="68310")                        # L1 strong
    bulk(ctx, "3", "GAMMA LETTINGS LIMITED", sic="68209")                       # L3
    bulk(ctx, "4", "DELTA RESIDENTIAL LIMITED", sic="68310")                    # L4 broad
    bulk(ctx, "5", "NEW LETTINGS LIMITED", sic="68310", inc="01/01/2026")       # too young
    bulk(ctx, "6", "OMEGA LETTINGS HOLDINGS LIMITED", sic="68310")              # SPV-looking
    bulk(ctx, "7", "12 ACACIA LETTINGS LIMITED", sic="68310")                   # digits
    bulk(ctx, "8", "OPTIONSUN LIMITED", sic="68310")                            # no agent word
    return ctx


def test_pool_order_core_strong_aged_first(pool):
    got = [(t.split()[0], ref) for t, _k, ref, _r in legal_relook.next_rows(pool.db, TODAY, 50)]
    assert got == [("L1", "2"), ("L2", "1"), ("L3", "3"), ("L4", "4")]
    slug_rerun._mark(pool.db, "legal:bulk", "2", "L1", "looked")
    assert [ref for _t, _k, ref, _r in legal_relook.next_rows(pool.db, TODAY, 50)] == ["1", "3", "4"]


def test_switched_on_in_limits_with_keep_captcha_sites(ctx):
    """Lead 17 Dec (measure lead3-r-19): card A on, together with card B."""
    s = legal_relook.settings(ctx.limits)
    assert s["enabled"] is True and s["rows_per_day"] == 300 and s["rows_per_run"] == 100
    assert slug_rerun.keep_captcha_sites(ctx) is True


def test_off_without_its_section_and_the_pass_takes_only_hard_proofs(pool, web):
    ctx = pool
    ctx.limits = Lim(ctx.limits, {"legal_relook": {}, "keep_captcha_sites": False})       # pinned: code defaults
    assert legal_relook.settings(ctx.limits)["enabled"] is False and legal_relook.run(ctx, Store(ctx), 10) == []
    ctx.limits = Lim(ctx.limits, {"legal_relook": {"enabled": True, "rows_per_day": 10, "rows_per_run": 10},
                                  "keep_captcha_sites": False})
    named = page("<h1>Alpha Property Management</h1><p>Block management in Islington.</p>")
    n, c = web({"betalettings.co.uk": {"/": page("<h1>Beta Lettings</h1><footer><a href='/privacy'>Privacy</a>"
                                                 "</footer>"),
                                       "/privacy": page("<p>Beta Lettings Ltd, company number 00000002</p>")},
                "alphapropertymanagement.co.uk": {"/": named}})
    ctx.fetcher.client = c
    ids = legal_relook.run(ctx, Store(ctx), 10)
    f = ctx.db.one("SELECT * FROM firms WHERE domain='betalettings.co.uk'")
    assert f and f["id"] in ids and f["source"] == "ch_bulk"
    assert json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='found' AND firm_id=?",
                                    (f["id"],)))["proof"] == "company_no"
    assert not ctx.db.one("SELECT 1 FROM firms WHERE domain='alphapropertymanagement.co.uk'")      # name only: no
    assert ctx.db.scalar("SELECT result FROM slug_tries WHERE ref='1'").startswith("no site proved")
    assert ctx.db.scalar("SELECT COUNT(*) FROM slug_tries WHERE kind='legal:bulk'") == 4


def test_measure_is_read_only_and_reports_legal_page_finds(pool):
    pool.limits = Lim(pool.limits, {"legal_relook": {}})                                   # pinned: switched off
    def look(client, ua, name, no, pc, legal_pages=False, deadline_s=None, trace=None, **kw):
        assert legal_pages and deadline_s == G.LEGAL_DEADLINE_S
        if "BETA" in name:
            return G.Guess("https://betalettings.co.uk/", 1, 0.1, "proof on /privacy (legal page)",
                           {"captcha": True, "captcha_kind": "form_widget"}, "company_no")
        trace.append({"step": "fetch", "result": "names the firm, no proof"})
        return G.Guess(None, 1, 0.1, "no site names the firm")
    out = "\n".join(legal_relook.measure(pool.db, None, "UA", TODAY, 50, look=look))
    assert "proven sites (company number / registered name + postcode): 1" in out
    assert "found on a legal / about page: 1" in out and "form_widget 1" in out
    assert "still 'names the firm, no proof': 3" in out
    assert not pool.db.all("SELECT 1 FROM firms") and not pool.db.all("SELECT 1 FROM slug_tries")
    text = "\n".join(legal_relook.report_lines(pool.db, pool.limits, TODAY))
    assert "enabled=False" in text and "L1 68310 strong" in text


# ---------------------------------------------------------------- card B: CAPTCHA home pages
WIDGET = page("<h1>Strawberry Star Lettings</h1><form action='/send'><input name=email>"
              "<div class='g-recaptcha' data-sitekey='x'></div></form>"
              "<script src='https://www.google.com/recaptcha/api.js'></script>")
SCRIPT_ONLY = page("<h1>Acme</h1><script src='https://www.google.com/recaptcha/api.js?render=x'></script>")
WALL = ("<html><head><title>Just a moment...</title></head><body>Checking your browser before accessing the site."
        "<script src='/cdn-cgi/challenge-platform/h/b/orchestrate/jsch/v1'></script></body></html>")
TURNSTILE_WALL = ("<html><body><div class='cf-turnstile' data-sitekey='x'></div>Verify you are human by completing "
                  "the action below.</body></html>")


def test_captcha_kinds():
    assert G.captcha_kind(WIDGET) == "form_widget"
    assert G.captcha_kind(SCRIPT_ONLY) == "script"
    assert G.captcha_kind(WALL) == "challenge" and G.captcha_kind(TURNSTILE_WALL) == "challenge"
    assert G.captcha_kind(page("<h1>Plain</h1><form><input></form>")) is None
    assert G.site_hints(WALL)["bot_wall"] is True and G.site_hints(WALL)["captcha"] is True
    assert G.captcha_site_ok(G.site_hints(WIDGET)) and G.captcha_site_ok(G.site_hints(SCRIPT_ONLY))
    assert not G.captcha_site_ok(G.site_hints(WALL)) and not G.captcha_site_ok(G.site_hints(TURNSTILE_WALL))


def _bulk_discover(ctx, monkeypatch, web_, html, keep):
    from leadbot.finder import agents, relook
    ch_bulk.ensure_table(ctx)
    ctx.db.execute("INSERT INTO ch_bulk(company_no, name, name_norm, sic, segment, postcode, area, post_town, score, "
                   "state, snapshot) VALUES ('08642677','STRAWBERRY STAR LETTINGS AND MANAGEMENT LIMITED',"
                   "'strawberry star lettings and management','68310','core','N1 1AA','N','LONDON',9,'new','x')")
    n, c = web_({"strawberrystarlettingsmanagement.co.uk": (200, html.replace(
        "</h1>", "</h1><p>Company no. 08642677</p>"))})
    ctx.fetcher.client = c
    monkeypatch.setattr(agents, "discover", lambda *a, **k: [])
    monkeypatch.setattr(relook, "run", lambda *a, **k: [])
    monkeypatch.setattr(legal_relook, "run", lambda *a, **k: [])
    ctx.db.kv_set("ch_bulk_job_at", "9999-12-31")
    ctx.db.kv_set("agent_relink_at", "9999")
    ctx.limits = Lim(ctx.limits, {"keep_captcha_sites": keep})
    ch_bulk.discover(ctx, Store(ctx), 5)
    return ctx.db.one("SELECT * FROM firms WHERE company_no='08642677'"), \
        json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='ch_bulk_run' ORDER BY id DESC LIMIT 1") or "{}")


def test_bulk_keeps_a_captcha_widget_site_only_when_switched_on(ctx, monkeypatch):
    from tests.test_lead3_name_proof_hardening import Net

    def web_(sites):
        n = Net(sites)
        monkeypatch.setattr(G, "resolves", n.resolves)
        return n, httpx.Client(transport=httpx.MockTransport(n.handler), follow_redirects=True)
    f, run = _bulk_discover(ctx, monkeypatch, web_, WIDGET, False)
    assert f is None                                                       # OFF: as before
    assert run.get("captcha_form_widget") == 1 and run.get("skip_captcha_site") == 1


def test_bulk_keeps_it_when_on_but_never_a_bot_wall(ctx, monkeypatch):
    from tests.test_lead3_name_proof_hardening import Net

    def web_(sites):
        n = Net(sites)
        monkeypatch.setattr(G, "resolves", n.resolves)
        return n, httpx.Client(transport=httpx.MockTransport(n.handler), follow_redirects=True)
    f, run = _bulk_discover(ctx, monkeypatch, web_, WIDGET, True)
    assert f and f["domain"] == "strawberrystarlettingsmanagement.co.uk" and run.get("kept_captcha_site") == 1


def test_a_bot_wall_is_never_kept_even_when_switched_on(ctx, monkeypatch):
    from tests.test_lead3_name_proof_hardening import Net

    def web_(sites):
        n = Net(sites)
        monkeypatch.setattr(G, "resolves", n.resolves)
        return n, httpx.Client(transport=httpx.MockTransport(n.handler), follow_redirects=True)
    wall = TURNSTILE_WALL.replace("<body>", "<body><h1>Strawberry Star Lettings</h1>")
    f, run = _bulk_discover(ctx, monkeypatch, web_, wall, True)
    assert f is None and run.get("captcha_challenge") == 1 and run.get("skip_captcha_site") == 1


def test_agents_never_keep_a_bot_wall(day, monkeypatch):
    from leadbot.finder import agents
    from tests.test_lead3_agent_relink import agent, rmcs
    ctx = day
    ctx.settings.companies_house_key = None
    rmcs(ctx, "WALLED BLOCK MANAGEMENT", 4, "E1 6AN", prefix="WAL")
    agent(ctx, "WALLED BLOCK MANAGEMENT", 4, state="new")
    monkeypatch.setattr(agents, "refresh", lambda ctx, force=False: 0)
    monkeypatch.setattr(agents, "reopen_lost", lambda ctx: 0)
    monkeypatch.setattr(G, "guess_many", lambda ctx, items, workers=8: [
        G.Guess("https://walledblocks-example.co.uk/", 1, 0.1, "names the firm",
                {"captcha": True, "captcha_kind": "challenge", "bot_wall": True}, "postcode") for _i in items])
    assert agents.discover(ctx, Store(ctx), 10) == []                      # old: kept (4 blocks, a CAPTCHA)
    assert not ctx.db.one("SELECT 1 FROM firms WHERE domain='walledblocks-example.co.uk'")
    assert not G.captcha_site_ok({"captcha": True, "captcha_kind": "challenge", "bot_wall": True})
    assert G.captcha_site_ok({"captcha": ["recaptcha"]})                     # older hints without a kind: a widget


def test_the_legal_step_says_why_it_proved_nothing(web):
    no_number = page("<p>Crown Properties privacy notice. We keep your data safe.</p>")
    n, c = web({"crownproperties.co.uk": {"/": HOME, "/privacy-notice": no_number}})
    tr = []
    assert G.guess(c, USER_AGENT, "CROWN PROPERTIES LIMITED", "09876543", "N1 1AA", legal_pages=True,
                   trace=tr).site is None
    legal = [t["result"] for t in tr if t.get("step") == "legal"]
    assert legal[0] == "2 own legal / about links, 1 usual paths"
    assert "legal page read, no number / registered postcode" in legal and "legal page missing / error" in legal


def test_measure_can_start_at_a_tier_and_summarises_the_legal_step(pool):
    def look(client, ua, name, no, pc, legal_pages=False, deadline_s=None, trace=None, **kw):
        trace.append({"step": "fetch", "result": "names the firm, no proof"})
        trace.append({"step": "legal", "result": "3 own legal / about links, 0 usual paths"})
        trace.append({"step": "legal", "result": "legal page read, no number / registered postcode"})
        return G.Guess(None, 1, 0.1, "no site names the firm")
    out = "\n".join(legal_relook.measure(pool.db, None, "UA", TODAY, 50, look=look, tier="L2"))
    assert "1 pool rows (L2 1)" in out
    assert "N own legal / about links, 0 usual paths 1" in out and "no number / registered postcode 1" in out


def test_tier_flag_is_allowlisted():
    from deploy.updater import core
    assert core.parse_request("leadbot finder.legal_relook --measure --n 50 --tier L2")
