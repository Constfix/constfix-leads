"""Agent 5 (Ray, 16 Dec 00:15: "find all the leads that use Fixflo"): Certificate Transparency + search -> agents'
Fixflo portals -> the agent's own website; site-link tagging in the checker; forms queue first; the portal itself is
never a place for our message. Saved fixtures only (tests/fixtures/portal_users); no network."""
import importlib.util
import sys
from pathlib import Path

import pytest

from leadbot.audit import RODB
from leadbot.checker import send_gate
from leadbot.checker.site import crawl
from leadbot.finder import directories as D
from leadbot.finder import portal_users as P
from leadbot.forms.submit import pick_firms
from leadbot.http import Page
from leadbot.portal_hosts import agent_sub, portal_of, tag, tags_of

FIX = Path(__file__).parent / "fixtures" / "portal_users"


class FakeFetcher:
    def __init__(self, pages: dict, robots_off: tuple = ()):
        self.pages, self.robots_off, self.calls = pages, robots_off, []

    def get(self, url, use_cache=True):
        self.calls.append(url)
        if any(url.startswith(r) for r in self.robots_off):
            return Page(url, url, 0, "", error="robots.txt disallows")
        f = self.pages.get(url) or self.pages.get(url.rstrip("/")) or self.pages.get(url.rstrip("/") + "/")
        return Page(url, url, 200, (FIX / f).read_text()) if f else Page(url, url, 404, "")


PAGES = {P.CRT_URL: "crt.json", P.CERTSPOTTER_URL: "certspotter.json",
         "https://acmeestates.fixflo.com/": "acme_portal.html",
         "https://bluebird-lettings.fixflo.com/": "bluebird_portal.html",
         "https://northgate.fixflo.com/": "northgate_portal.html",
         "https://www.acmeestates.test/": "acme_home.html", "https://bluebirdlettings.test/": "bluebird_home.html",
         "https://northgatebm.test/": "northgate_home.html"}


@pytest.fixture
def pctx(ctx, monkeypatch):
    ctx.fetcher = FakeFetcher(PAGES)
    monkeypatch.setattr(D, "GUESS", lambda c, name, no, pc: "https://bluebirdlettings.test" if "Bluebird" in name
                        else None)
    monkeypatch.setattr(P, "_lookup_company", lambda c, s, name: {})
    return ctx


def test_ct_names_keep_agents_only():
    text = (FIX / "crt.json").read_text()
    assert P.ct_subdomains(text) == ["acmeestates", "bluebird-lettings", "northgate"]
    # truncated JSON (the fetcher caps a page at 2 MB) is still read by pattern
    assert P.ct_subdomains(text[: text.index('"id":7')]) == ["acmeestates", "bluebird-lettings"]
    assert P.ct_subdomains((FIX / "certspotter.json").read_text()) == ["acmeestates"]
    for host in ("*.fixflo.com", "www.fixflo.com", "contractor-help.fixflo.com", "arthur-staging.fixflo.com",
                 "wwwtest.fixflo.com", "letflo.fixflo.com", "x.dev.fixflo.com", "agent-uat.fixflo.com"):
        assert agent_sub(host) is None, host
    assert agent_sub("london-homes.fixflo.com") == "london-homes"


def test_portal_names_and_websites_from_landing_pages():
    a = P.landing((FIX / "acme_portal.html").read_text(), "https://acmeestates.fixflo.com/")
    assert a == {"name": "Acme Estates", "website": "https://www.acmeestates.test/"}   # logo link; Fixflo / app /
    b = P.landing((FIX / "bluebird_portal.html").read_text(), "https://bluebird-lettings.fixflo.com/")  # social skipped
    assert b == {"name": "Bluebird Lettings", "website": None}
    assert P.clean_name("Example Lettings Agency tenant repair reporting – Fixflo") == "Example Lettings Agency"
    assert P.clean_name("Fixflo - Smith & Co Block Management") == "Smith & Co Block Management"
    assert P.clean_name("Report a repair | Fixflo") is None


def test_run_adds_in_area_agents_tags_them_and_skips_the_rest(pctx):
    out = P.run(pctx)
    assert (out["ct"], out["ct_source"], out["new"]) == (3, "crt.sh", 3)
    assert (out["added"], out["skipped"]) == (2, 1)
    rows = {r["domain"]: r for r in pctx.db.all("SELECT * FROM firms WHERE source='portal:fixflo'")}
    assert set(rows) == {"acmeestates.test", "northgatebm.test"}
    acme = rows["acmeestates.test"]
    assert (acme["name"], acme["status"], acme["postcode"]) == ("Acme Estates", "found", "SW1A 1AA")
    assert tags_of(pctx.db, acme["id"]) == {"fixflo": "ct"}
    sub = {r["sub"]: r for r in pctx.db.all("SELECT * FROM portal_subs")}
    assert sub["bluebird-lettings"]["status"] == "skipped" and "outside" in sub["bluebird-lettings"]["why"]
    # one GET per portal: never its forms / log-in / report pages
    assert not any("/Issue" in u or "login" in u.lower() for u in pctx.fetcher.calls)
    again = P.run(pctx)
    assert (again["ct"], again["looked"]) == (0, 0)                     # CT once a day; each portal once


def test_known_agent_is_tagged_not_duplicated(pctx):
    fid = pctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, score, is_corporate) "
                         "VALUES ('Northgate BM','northgatebm.test','https://northgatebm.test/','tpo','verified','form',"
                         "0.4,1)")
    out = P.run(pctx)
    assert out["tagged"] == 1
    assert pctx.db.scalar("SELECT COUNT(*) FROM firms WHERE domain='northgatebm.test'") == 1
    assert tags_of(pctx.db, fid) == {"fixflo": "ct"}


def test_certspotter_fallback_when_crt_sh_refuses(ctx, monkeypatch):
    ctx.fetcher = FakeFetcher(PAGES, robots_off=("https://crt.sh/",))
    monkeypatch.setattr(P, "_lookup_company", lambda c, s, name: {})
    subs, src = P.fetch_ct(ctx)
    assert (subs, src) == (["acmeestates"], "certspotter")


def test_search_results_feed_portals_but_never_keep_their_titles(pctx, monkeypatch):
    from leadbot.finder import brave
    monkeypatch.setattr(brave, "search", lambda c, s, q, note="": [
        {"url": "https://kingsway.fixflo.com/", "title": "Kingsway Residential tenant repair reporting – Fixflo"},
        {"url": "https://www.fixflo.com/how-to-report-a-repair", "title": "How to report a repair"},
        {"url": "https://help.fixflo.com/x", "title": "Help"}])
    found = P.search_portals(pctx, None)
    assert found == [("kingsway", None)] * P.SEARCH_PER_DAY      # LEAD3 (Brave's terms): the pointer only, no title
    assert P.search_portals(pctx, None) == []                           # at most once a day


def test_checker_tags_firms_whose_site_links_to_a_portal_and_never_uses_its_form():
    pages = {"https://riverside.test/": "firm_site_home.html", "https://riverside.test/contact-us/": "firm_site_contact.html"}
    site = crawl(FakeFetcher(pages), "https://riverside.test/", "riverside.test", name="Riverside Lettings")
    assert site.portals == {"fixflo": "https://riverside.fixflo.com/Issue/Create"}
    assert site.form_url == "https://riverside.test/contact-us/"          # the agent's own enquiry form
    portal_forms = [f for f in site.forms if f["kind"] == "repair"]
    assert portal_forms and not site.form_flags.get("resident_repair_form")


def test_send_gate_refuses_a_form_on_a_portal_host(ctx):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, score, is_corporate, "
                        "form_url, fact_text, fact_quote, fact_url) VALUES ('Riverside Lettings','riverside.test',"
                        "'https://riverside.test/','tpo','verified','form',1,1,'https://riverside.fixflo.com/Issue/Create',"
                        "'f','q','https://riverside.test/')")
    ok, why = send_gate(ctx, fid, "form", "first")
    assert not ok and "repair portal" in why
    assert portal_of("https://acme.dwellant.com/login") == "dwellant" and portal_of("https://riverside.test/") is None


def test_tagged_firms_first_in_the_forms_queue(ctx):
    ins = ("INSERT INTO firms(name, domain, website, source, status, channel, score, is_corporate, form_url) "
           "VALUES (?,?,?,'tpo','verified','form',?,1,?)")
    hi = ctx.db.insert(ins, ("High Score Ltd", "high.test", "https://high.test/", 0.95, "https://high.test/contact"))
    lo = ctx.db.insert(ins, ("Fixflo User Ltd", "ffu.test", "https://ffu.test/", 0.1, "https://ffu.test/contact"))
    tag(ctx.db, lo, "fixflo", "https://ffu.fixflo.com/", "site")
    assert [r["id"] for r in pick_firms(ctx, 2)][:2] == [lo, hi]


def test_report_is_read_only_and_copes_with_no_tables(pctx, tmp_path):
    P.run(pctx)
    text = P.report(RODB(pctx.db.path))
    assert "Fixflo portals found: 3" in text and "fixflo via ct 2" in text
    import sqlite3
    empty = tmp_path / "empty.db"
    sqlite3.connect(empty).execute("CREATE TABLE kv (key TEXT, value TEXT)")
    assert "none yet" in P.report(RODB(empty))


def test_diagnostics_allowlist_has_the_report():
    upd = Path(__file__).resolve().parents[1] / "deploy" / "updater"
    sys.path.insert(0, str(upd))
    core = sys.modules.get("core")
    if core is None or not hasattr(core, "parse_request"):
        spec = importlib.util.spec_from_file_location("core", upd / "core.py")
        core = importlib.util.module_from_spec(spec)
        sys.modules["core"] = core
        spec.loader.exec_module(core)
    cmds = core.parse_request("leadbot finder.portal_users --report\n")
    assert cmds[0].args == ["finder.portal_users", "--report"]
    with pytest.raises(core.RequestRejected):
        core.parse_request("leadbot finder.portal_users --apply\n")
