"""ENH2 (16 Dec; Ray: "Fixflo users are strong leads and go to email"): more Fixflo / Dwellant users found.
- the agent's own repair page (portal_sources.repair_pages_step) tags firms whose 'Report a repair' / 'Maintenance' /
  'Tenants' page links to, embeds or redirects to their portal;
- the Fixflo portal search finally gets its 2 Brave queries a day (the other finders used the whole daily share first);
- read-only CT check (finder/portal_ct.py): does CT name agents' portals, or only a wildcard?
No network: fake fetchers and saved strings only."""
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

from leadbot.audit import RODB
from leadbot.finder import brave
from leadbot.finder import portal_ct as CT
from leadbot.finder import portal_sources as S
from leadbot.finder import portal_users as P
from leadbot.finder.store import Store
from leadbot.http import Page
from leadbot.portal_hosts import agent_sub, tag, tags_of

HOME = """<html><head><title>Oak Lettings</title></head><body>
<nav><a href="/">Home</a><a href="/landlords/">Landlords</a><a href="/tenants/report-a-repair/">Report a Repair</a>
<a href="/maintenance-guide.pdf">Maintenance guide</a><a href="/careers/">Careers</a>
<a href="https://othersite.test/repairs">Partner repairs</a></nav></body></html>"""
REPAIR = """<html><body><h1>Report a repair</h1><p>Please use our online system:</p>
<a href="https://oaklettings.fixflo.com/issuereport/CreateIssue">Report an issue</a>
<a href="https://help.fixflo.com/">Fixflo help</a></body></html>"""
EMBED = """<html><body><h1>Maintenance</h1><script>var ff = "https://elmhouse.fixflo.com/Auth/HomeIssueCreate";
</script></body></html>"""


class Fetcher:
    def __init__(self, pages: dict, redirects: dict | None = None):
        self.pages, self.redirects, self.calls = pages, redirects or {}, []

    def get(self, url, use_cache=True):
        self.calls.append(url)
        if url in self.redirects:
            final = self.redirects[url]
            return Page(url, final, 200, self.pages.get(final, "<html>portal</html>"))
        body = self.pages.get(url)
        return Page(url, url, 200, body) if body is not None else Page(url, url, 404, "")


def firm(ctx, name, domain, status="verified", score=0.5):
    return ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, segment, score) VALUES "
                         "(?,?,?,?,?,?,?)", (name, domain, f"https://{domain}/", "tpo", status, "core", score))


# ---------------------------------------------------------------- the agent's own repair page
def test_repair_links_same_site_best_first():
    links = S.repair_links(HOME, "https://oaklettings.test/", {"oaklettings.test"})
    assert links == ["https://oaklettings.test/tenants/report-a-repair/"]      # pdf, careers, other site: never
    more = HOME.replace("</nav>", '<a href="/tenants/">Tenants</a><a href="/repairs/">Repairs</a></nav>')
    assert S.repair_links(more, "https://oaklettings.test/", {"oaklettings.test"}) == [
        "https://oaklettings.test/tenants/report-a-repair/", "https://oaklettings.test/repairs/",
        "https://oaklettings.test/tenants/"]


def test_repair_page_tags_a_verified_lead_once_and_never_touches_the_portal(ctx):
    fid = firm(ctx, "Oak Lettings", "oaklettings.test")
    ctx.fetcher = Fetcher({"https://oaklettings.test/": HOME,
                           "https://oaklettings.test/tenants/report-a-repair/": REPAIR})
    out = S.repair_pages_step(ctx)
    assert out["firms"] >= 1 and out["tagged"] == 1 and out["fixflo"] == 1
    assert tags_of(ctx.db, fid) == {"fixflo": "repairpage"}
    assert not any("fixflo.com" in u for u in ctx.fetcher.calls)               # the portal is never opened
    row = ctx.db.one("SELECT url FROM firm_portals WHERE firm_id=?", (fid,))
    assert row["url"] == "https://oaklettings.fixflo.com/issuereport/CreateIssue"
    assert ctx.db.one("SELECT 1 FROM events WHERE type='portal_tagged' AND firm_id=?", (fid,))
    ctx.fetcher.calls.clear()
    assert S.repair_pages_step(ctx)["tagged"] == 0
    assert "https://oaklettings.test/" not in ctx.fetcher.calls                 # tagged: not looked at again


def test_repair_page_embed_redirect_and_no_portal(ctx):
    a = firm(ctx, "Elm House Lettings", "elmhouse.test")
    b = firm(ctx, "Birch Block Management", "birchbm.test", status="contacted")
    c = firm(ctx, "Cedar Estates", "cedar.test")
    d = firm(ctx, "Rejected Lets", "rejected.test", status="rejected")
    nav = '<a href="/maintenance/">Maintenance</a>'
    ctx.fetcher = Fetcher(
        {"https://elmhouse.test/": nav, "https://elmhouse.test/maintenance/": EMBED,
         "https://birchbm.test/": '<a href="/report-a-repair">Report a repair</a>',
         "https://cedar.test/": nav, "https://cedar.test/maintenance/": "<p>Call us on 020 7000 0000</p>",
         "https://rejected.test/": HOME},
        redirects={"https://birchbm.test/report-a-repair": "https://birch-secure.dwellant.com/Account/LogOn"})
    out = S.repair_pages_step(ctx)
    assert tags_of(ctx.db, a) == {"fixflo": "repairpage"}                      # address in a script (widget)
    assert tags_of(ctx.db, b) == {"dwellant": "repairpage"}                    # their link redirects to the portal
    assert tags_of(ctx.db, c) == {} and tags_of(ctx.db, d) == {}
    assert "https://rejected.test/" not in ctx.fetcher.calls                   # verified / contacted leads only
    assert out["tagged"] == 2 and ctx.db.kv_get(f"portal_rp:{c}")              # looked at: not again for 90 days


def test_repair_page_ignores_fixflo_own_hosts_and_can_be_switched_off(ctx, monkeypatch):
    fid = firm(ctx, "Pine Lets", "pine.test")
    ctx.fetcher = Fetcher({"https://pine.test/": '<a href="/repairs/">Repairs</a>',
                           "https://pine.test/repairs/": '<a href="https://help.fixflo.com/x">How Fixflo works</a>'
                                                         '<script>"https://www.fixflo.com/"</script>'})
    monkeypatch.setattr(S, "_rp_cfg", lambda c: {"enabled": False})
    assert S.repair_pages_step(ctx).get("off") and ctx.fetcher.calls == []
    monkeypatch.setattr(S, "_rp_cfg", lambda c: {"enabled": True, "per_run": 5})
    assert S.repair_pages_step(ctx)["tagged"] == 0 and tags_of(ctx.db, fid) == {}


def test_portal_users_run_includes_the_repair_step_and_report_counts_it(ctx, monkeypatch):
    fid = firm(ctx, "Oak Lettings", "oaklettings.test")
    ctx.fetcher = Fetcher({"https://oaklettings.test/": HOME,
                           "https://oaklettings.test/tenants/report-a-repair/": REPAIR})
    monkeypatch.setattr(P, "fetch_ct", lambda c: ([], "test"))
    monkeypatch.setattr(P, "search_portals", lambda c, s: [])
    for name in ("cc_subdomains_step", "cc_confirm_sites", "requeue_tagged"):
        monkeypatch.setattr(S, name, lambda c: {})
    monkeypatch.setattr(S, "cache_backscan", lambda c: {})
    out = P.run(ctx)
    assert out["repairpage"]["tagged"] == 1 and tags_of(ctx.db, fid) == {"fixflo": "repairpage"}
    text = "\n".join(S.sources_report(RODB(ctx.db.path)))
    assert "tagged via repairpage: 1" in text and "own repair pages looked at: " in text


# ---------------------------------------------------------------- the portal search gets its Brave queries
def test_portal_search_day_counts_only_when_a_query_ran(ctx, monkeypatch):
    monkeypatch.setattr(brave, "search", lambda c, s, q, note="": None)        # no Brave share left right now
    assert P.search_portals(ctx, None) == []
    assert ctx.db.kv_get("portal_search_day") is None                         # the next 4-hourly run tries again
    monkeypatch.setattr(brave, "search", lambda c, s, q, note="": [{"url": "https://kingsway.fixflo.com/",
                                                                     "title": "Kingsway - Fixflo"}])
    assert P.search_portals(ctx, None) == [("kingsway", None)] * P.SEARCH_PER_DAY      # LEAD3: no result title kept
    assert ctx.db.kv_get("portal_search_day") and P.search_portals(ctx, None) == []


def test_other_finders_leave_the_portal_search_its_two_queries(ctx, monkeypatch):
    day = ctx.now().date().isoformat()
    assert brave.held_back(ctx, "search") == P.SEARCH_PER_DAY
    assert brave.held_back(ctx, brave.PORTAL_NOTE) == 0
    store = Store(ctx)
    ctx.db.kv_set(f"finder_used:brave:{ctx.now().date()}", str(store.daily["brave"] - 2))
    assert store.can("brave") and not store.can("brave", keep=brave.held_back(ctx, "search"))
    ctx.db.execute("INSERT INTO spend(provider, units, cost_usd, note) VALUES ('brave', 1, 0, ?)", (brave.PORTAL_NOTE,))
    assert brave.held_back(ctx, "search") == P.SEARCH_PER_DAY - 1
    ctx.db.kv_set("portal_search_day", day)
    assert brave.held_back(ctx, "search") == 0                                 # it has run today: nothing kept
    ctx.db.kv_set("portal_search_day", "2000-01-01")
    monkeypatch.setattr(ctx.tunables, "get", lambda *k, default=None: False if k[-1] == "portal_search_first"
                        else default)
    assert brave.held_back(ctx, "search") == 0                                 # switched off


def test_held_back_reaches_the_budget_check(ctx, monkeypatch):
    seen = []
    monkeypatch.setattr(ctx.settings, "brave_key", "k", raising=False)
    monkeypatch.setattr(ctx.budget, "can_spend", lambda p, units=1: seen.append(units) or False)
    assert brave.search(ctx, Store(ctx), "block management London") is None
    assert brave.search(ctx, Store(ctx), "site:fixflo.com", note=brave.PORTAL_NOTE) is None
    assert seen == [1 + P.SEARCH_PER_DAY, 1]


# ---------------------------------------------------------------- CT: agents' portals or only a wildcard?
CRT_ROWS = [{"id": 1, "name_value": "*.fixflo.com\nfixflo.com", "common_name": "*.fixflo.com",
             "not_before": "2026-03-01T00:00:00", "not_after": "2027-03-31T00:00:00", "issuer_name": "C=GB, O=Sectigo"},
            {"id": 2, "name_value": "help.fixflo.com", "common_name": "help.fixflo.com",
             "not_before": "2026-10-01T00:00:00", "not_after": "2026-12-30T00:00:00", "issuer_name": "Let's Encrypt"},
            {"id": 3, "name_value": "contractor-help.fixflo.com\n*.dev.fixflo.com", "common_name": "contractor-help.fixflo.com",
             "not_before": "2024-01-01T00:00:00", "not_after": "2024-04-01T00:00:00", "issuer_name": "Let's Encrypt"}]


def test_wildcard_only_verdict_when_ct_names_none_of_the_known_portals():
    rows = CT.cert_rows(json.dumps(CRT_ROWS))
    known = {"oaklettings.fixflo.com", "castles.fixflo.com", "brookings.fixflo.com", "pbm.fixflo.com"}
    a = CT.analyse("fixflo", rows, known, today="2026-12-16")
    assert a["wildcards"] == ["*.dev.fixflo.com", "*.fixflo.com"] and a["wildcard_current"] == ["*.fixflo.com"]
    assert a["agents"] == [] and set(a["own"]) == {"help.fixflo.com", "contractor-help.fixflo.com"}
    v = CT.verdict(a)
    assert v.startswith("Fixflo: WILDCARD ONLY") and "0 of 4" in v
    assert "Sectigo" in "\n".join(CT.render(a, "crt.sh"))


def test_agents_listed_verdict_and_cert_spotter_rows():
    spot = [{"id": "9", "dns_names": ["boydens-secure.dwellant.com", "secure.dwellant.com"],
             "not_before": "2026-11-01T00:00:00Z", "not_after": "2027-02-01T00:00:00Z"},
            {"id": "10", "dns_names": ["newagent-secure.dwellant.com"], "not_before": "2026-11-02", "not_after": "2027-02-02"}]
    rows = CT.cert_rows(json.dumps(spot))
    known = {"boydens-secure.dwellant.com", "engeljacobs-secure.dwellant.com", "aspect-secure.dwellant.com"}
    a = CT.analyse("dwellant", rows, known, today="2026-12-16")
    assert a["agents"] == ["boydens-secure.dwellant.com", "newagent-secure.dwellant.com"]
    assert a["agents_new"] == ["newagent-secure.dwellant.com"] and a["known_in_ct"] == ["boydens-secure.dwellant.com"]
    assert "secure.dwellant.com" in a["own"]                                    # Dwellant's own log-in host
    assert CT.verdict(a).startswith("Dwellant: CT NAMES AGENTS' PORTALS")
    assert CT.verdict(a, read_ok=False).endswith("no answer.")


def test_agent_sub_dwellant_hosts():
    assert agent_sub("secure.dwellant.com", "dwellant") is None
    assert agent_sub("boydens-secure.dwellant.com", "dwellant") == "boydens-secure"


class CtFetcher:
    """crt.sh refused by robots.txt (as live, 16 Dec); Cert Spotter pages by 'after'."""

    def __init__(self, pages):
        self.pages, self.calls = pages, []
        self.client = SimpleNamespace(stream=None)

    def allowed(self, url):
        return not url.startswith("https://crt.sh/")

    def get(self, url, use_cache=True):
        self.calls.append(url)
        after = url.split("&after=")[1] if "&after=" in url else ""
        return Page(url, url, 200, json.dumps(self.pages.get(after, [])))


def test_read_ct_falls_back_to_cert_spotter_pages_when_crt_sh_refuses(ctx, tmp_path, monkeypatch):
    from leadbot.finder import ctlog
    monkeypatch.setattr(ctlog, "_http_get", lambda cx, url: (0, "", "robots.txt disallows")
                        if not cx.fetcher.allowed(url) else (200, "[]", None))
    pages = {"": [{"id": "1", "dns_names": ["*.fixflo.com"]}], "1": [{"id": "2", "dns_names": ["help.fixflo.com"]}]}
    cx = SimpleNamespace(fetcher=CtFetcher(pages))
    rows, src = CT.read_ct(cx, "fixflo")
    assert [r["names"] for r in rows] == [["*.fixflo.com"], ["help.fixflo.com"]]
    assert src == "Cert Spotter (crt.sh: robots.txt disallows)" and len(cx.fetcher.calls) == 3
    fid = firm(ctx, "Castles", "castles.test")
    for i, sub in enumerate(("castles", "brookings", "pbm")):
        tag(ctx.db, fid if i == 0 else firm(ctx, sub, f"{sub}.test"), "fixflo", f"https://{sub}.fixflo.com/x", "cache")
    text = CT.report(RODB(ctx.db.path), ["fixflo"], cx=SimpleNamespace(fetcher=CtFetcher(pages)), robots=False)
    assert "WILDCARD ONLY" in text and "known agents' portals (from their own sites): 3; named in CT: 0" in text


def test_diagnostics_allowlist_has_the_ct_report():
    upd = Path(__file__).resolve().parents[1] / "deploy" / "updater"
    sys.path.insert(0, str(upd))
    core = sys.modules.get("core")
    if core is None or not hasattr(core, "parse_request"):
        spec = importlib.util.spec_from_file_location("core", upd / "core.py")
        core = importlib.util.module_from_spec(spec)
        sys.modules["core"] = core
        spec.loader.exec_module(core)
    assert core.parse_request("leadbot finder.portal_ct --report --portal fixflo\n")[0].args == \
        ["finder.portal_ct", "--report", "--portal", "fixflo"]
