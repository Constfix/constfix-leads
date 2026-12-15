"""Agent 5 (15 Dec): contractor networks -> registrations, ARCO member seeds, ARHM directory config.
Saved fixture pages only (tests/fixtures/networks); no network access."""
import json
import re
from pathlib import Path

import pytest

from leadbot.checker import send_gate
from leadbot.finder import directories as D
from leadbot.finder import member_lists
from leadbot.http import Page
from leadbot.registrations import networks as N

FIX = Path(__file__).parent / "fixtures" / "networks"


class FakeFetcher:
    def __init__(self, pages: dict):
        self.pages, self.calls = pages, []

    def get(self, url, use_cache=True):
        self.calls.append(url)
        f = self.pages.get(url)
        if f is None:
            return Page(url, url, 404, "")
        return Page(url, url, 200, (FIX / f).read_text())


T_NET = N.Target("testwick", "Testwick (repair network)", "https://testwick.test", "https://testwick.test/join/",
                 r"(?i)testwick", "Insurer repairs network.", firm_type="insurer repair network", priority=1)
T_MARKET = N.Target("market", "Plentimarket (marketplace)", "https://plentimarket.test",
                    "https://plentimarket.test/providers/", r"(?i)plentimarket", "Free provider account.",
                    kind="portal", priority=1)
T_MAIN = N.Target("acme", "Acme Mains (supply chain)", "https://acmemains.test", "https://acmemains.test",
                  r"(?i)acme\s+mains", "Main repairs contractor.", firm_type="repairs main contractor")
T_WRONG = N.Target("lapsed", "Widgetnet (network)", "https://widgetnet.test", "https://widgetnet.test/join/",
                   r"(?i)widgetnet", "Lapsed domain.")
T_BUYER = N.Target("testhomes", "Testhomes (approved contractors)", "https://testhomes.test",
                   "https://testhomes.test/repairs-contractors/", r"(?i)testhomes", "Small housing association.",
                   buyer=True, firm_type="housing association", priority=1)
T_DOWN = N.Target("down", "Downnet (network)", "https://downnet.test", "https://downnet.test/join/", r"(?i)downnet",
                  "Site down.", priority=3)
PAGES = {"https://testwick.test/join/": "net_join.html", "https://plentimarket.test/providers/": "market.html",
         "https://acmemains.test": "mc_home.html", "https://acmemains.test/supply-chain/": "mc_supply.html",
         "https://widgetnet.test/join/": "wrong.html", "https://testhomes.test/repairs-contractors/": "ha_contractors.html"}


@pytest.fixture
def nctx(ctx, monkeypatch):
    monkeypatch.setattr(N, "TARGETS", [T_NET, T_MARKET, T_MAIN, T_WRONG, T_BUYER, T_DOWN])
    ctx.fetcher = FakeFetcher(PAGES)
    return ctx


def _regs(ctx, domain):
    return ctx.db.all("SELECT r.* FROM registrations r JOIN firms f ON f.id=r.firm_id WHERE f.domain=?", (domain,))


def test_network_pages_become_registrations_of_the_right_kind(nctx):
    out = N.run(nctx, limit=10)
    assert out["looked"] == 6
    net = _regs(nctx, "testwick.test")
    assert [r["kind"] for r in net] == ["form"]
    assert any("Company name" in f["label"] for f in json.loads(net[0]["fields"]))
    assert "Insurer repairs network" in net[0]["note"]
    assert [r["kind"] for r in _regs(nctx, "plentimarket.test")] == ["portal"]          # account sign-up: Ray's
    main = _regs(nctx, "acmemains.test")
    # the home page's contact form is never taken for a registration form; careers / login links are never followed
    assert [(r["url"], r["kind"]) for r in main] == [("https://acmemains.test/supply-chain/", "portal")]
    assert not any("careers" in u or "login" in u for u in nctx.fetcher.calls)
    assert [r["kind"] for r in _regs(nctx, "testhomes.test")] == ["email"]
    assert out["skipped"]["down"].startswith("page not loading")


def test_wrong_or_lapsed_domain_is_never_registered_with(nctx):
    out = N.run(nctx, limit=10)
    assert "does not name the network" in out["skipped"]["lapsed"]
    assert nctx.db.one("SELECT 1 FROM firms WHERE domain='widgetnet.test'") is None


def test_network_firms_are_never_sales_leads_but_buyers_are(nctx):
    N.run(nctx, limit=10)
    net = nctx.db.one("SELECT * FROM firms WHERE domain='testwick.test'")
    assert (net["status"], net["reject_reason"], net["channel"]) == ("rejected", N.NETWORK_REASON, "none")
    assert net["source"] == "network:testwick"
    ok, why = send_gate(nctx, net["id"], "form", "first")
    assert not ok and "rejected" in why
    buyer = nctx.db.one("SELECT * FROM firms WHERE domain='testhomes.test'")
    assert buyer["status"] == "found" and buyer["firm_type"] == "housing association"


def test_looked_at_again_only_when_due_and_unreachable_sooner(nctx):
    N.run(nctx, limit=10)
    assert N.run(nctx, limit=10)["looked"] == 0
    today = nctx.now().date()
    assert nctx.db.kv_get("net_looked:down") == (today + __import__("datetime").timedelta(days=N.RETRY_DAYS)).isoformat()
    assert nctx.db.kv_get("net_looked:testwick") == \
        (today + __import__("datetime").timedelta(days=N.LOOK_DAYS)).isoformat()


def test_existing_firm_row_is_reused_untouched(nctx):
    fid = nctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, score, is_corporate) "
                         "VALUES ('Testhomes','testhomes.test','https://testhomes.test','tpo','verified','form',1,1)")
    N.run(nctx, limit=10)
    row = nctx.db.one("SELECT * FROM firms WHERE domain='testhomes.test'")
    assert row["id"] == fid and row["status"] == "verified" and row["source"] == "tpo"
    assert _regs(nctx, "testhomes.test")[0]["firm_id"] == fid


def test_clients_partners_and_dnc_are_never_targets(ctx, monkeypatch):
    # Rightio and Crawford are on the never-cold list (importer): a network of theirs is never registered with
    t = N.Target("rightio", "Rightio (partner network)", "https://rightio.test", "https://rightio.test/join/",
                 r"(?i)rightio", "Partner.")
    monkeypatch.setattr(N, "TARGETS", [t])
    ctx.fetcher = FakeFetcher({"https://rightio.test/join/": "net_join.html"})
    out = N.run(ctx)
    assert out["skipped"]["rightio"].startswith("suppressed") and ctx.fetcher.calls == []
    assert ctx.db.one("SELECT 1 FROM firms WHERE domain='rightio.test'") is None


def test_builtin_targets_are_sane():
    keys = [t.key for t in N.TARGETS]
    assert len(keys) == len(set(keys))
    for t in N.TARGETS:
        assert t.start.startswith("https://") and t.home.startswith("https://") and re.compile(t.words)
        assert t.kind in (None, "portal", "form", "document", "email", "info")
        assert not re.search(r"(?i)rightio|crawford|contractor connection", t.name)   # clients / partners
    # agent 10's public-sector portals are not repeated
    from leadbot.portals import PORTALS
    assert not ({N.norm_domain(t.home) for t in N.TARGETS} & {N.norm_domain(p.url) for p in PORTALS})


def test_join_links_follow_network_wording_never_careers():
    html = (FIX / "mc_home.html").read_text()
    links = N.join_links(html, "https://acmemains.test/")
    assert [u for u, _ in links] == ["https://acmemains.test/supply-chain/"]
    html2 = ('<a href="/join-our-network/">Join our trade network</a><a href="/jobs/apply/">Apply to join our team</a>'
             '<a href="/become-a-tradesperson">Become a tradesperson</a><a href="https://other.test/x">Join our network</a>')
    got = [u for u, _ in N.join_links(html2, "https://net.test/")]
    assert got == ["https://net.test/join-our-network/", "https://net.test/become-a-tradesperson"]


# ---------------------------------------------------------------- ARCO member seeds
def test_member_list_seeds_added_once_through_the_store(ctx):
    out = member_lists.run(ctx)
    assert out["added"] == len(member_lists.LISTS["arco"]["members"])
    rows = ctx.db.all("SELECT * FROM firms WHERE source='member_list:arco'")
    assert len(rows) == out["added"] and all(r["status"] == "found" for r in rows)
    assert {r["segment"] for r in rows} == {"operators"}
    assert member_lists.run(ctx) == {"added": 0, "skipped": 0}


# ---------------------------------------------------------------- ARHM directory config
def test_arhm_config_off_until_live_check_and_picks_member_profiles_only(ctx):
    cfg = next(c for c in D.DIRECTORIES if c["name"] == "arhm")
    assert cfg["enabled"] is False
    html = (FIX / "arhm_list.html").read_text()
    page = Page("https://www.arhm.org/member-search/", "https://www.arhm.org/member-search/", 200, html)
    links, _ = D.parse(html, page.final_url, cfg.get("scope"))
    got = D._profiles_of(ctx, cfg, page, links, "www.arhm.org")
    assert [(u, t) for u, t, _ in got] == [
        ("https://www.arhm.org/amplius", "Amplius"), ("https://www.arhm.org/Housing-21", "Housing 21"),
        ("https://www.arhm.org/paramount-block-estate-management/", "Paramount Block & Estate Management")]
    for bad in ("/tag/London/", "/about-us/", "/membership/", "/contact/", "/code-of-practice/", "/cookies/",
                "/privacy-policy/", "/member-search/", "/news/some-post/"):
        assert not re.search(cfg["profile"], bad), bad
