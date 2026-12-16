"""ENH2 (16 Dec): strong block managers wait because their only address is an info@ (13 general-inbox emails a day).
A named person's address the firm itself publishes on its own team page - one polite page read, no guessing, no other
sites - stored as a contact so the address rules and the email lane treat it as usual. No network."""
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from leadbot.audit import RODB
from leadbot.checker import team_page as T
from leadbot.checker.check import contact_sendable
from leadbot.http import Page
from leadbot.outreach_mail.common import pick_contact

HOME = """<html><body><nav><a href="/about-us/">About us</a><a href="/meet-the-team/">Meet the Team</a>
<a href="/blog/our-team-news">Team news</a><a href="/contact/">Contact</a></nav></body></html>"""
TEAM = """<html><head><script type="application/ld+json">{"@context":"https://schema.org","@type":"Organization",
"employee":[{"@type":"Person","name":"Raj Patel","jobTitle":"Director","email":"mailto:raj@pineflat.co.uk"}]}</script>
</head><body><h1>Meet the team</h1>
<div><h3>Jane Smith</h3><p>Senior Property Manager</p><a href="mailto:jane.smith@pineflat.co.uk">Email Jane</a></div>
<div><h3>Office</h3><a href="mailto:info@pineflat.co.uk">info@pineflat.co.uk</a></div>
<div><h3>Tottenham branch</h3><a href="mailto:tottenham@pineflat.co.uk">tottenham@pineflat.co.uk</a></div>
<div><h3>Bob Jones</h3><a href="mailto:bob@otherfirm.co.uk">bob@otherfirm.co.uk</a></div>
<div><h3>Tom Brown</h3><p>Accounts</p><a href="mailto:tom.brown@gmail.com">tom.brown@gmail.com</a></div>
<p>Write to ghost@pineflat.co.uk for anything else.</p></body></html>"""


class Fetcher:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def get(self, url, use_cache=True):
        self.calls.append(url)
        body = self.pages.get(url)
        return Page(url, url, 200, body) if body is not None else Page(url, url, 404, "")


def firm(ctx, name="PINEFLAT LTD", domain="pineflat.co.uk", channel="email", generic=("mail@",)):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, score, check_score, potential,"
                        " is_corporate, checked_at) VALUES (?,?,?,?,?,?,1,1,0.74,1,datetime('now'))",
                        (name, domain, f"https://{domain}/", "ch_bulk", "verified", channel))
    for g in generic:
        ctx.db.insert("INSERT INTO contacts(firm_id, email, is_generic, source_url, source_kind, published_on_own_site, "
                      "mx_ok) VALUES (?,?,1,?, 'own_site', 1, 1)", (fid, f"{g}{domain}", f"https://{domain}/"))
    return fid


def test_team_link_prefers_the_team_page():
    assert T.team_link(HOME, "https://pineflat.co.uk/", {"pineflat.co.uk"}) == "https://pineflat.co.uk/meet-the-team/"
    only_about = '<a href="/about-us/">About us</a><a href="/careers/">Our team is hiring</a>'
    assert T.team_link(only_about, "https://pineflat.co.uk/", {"pineflat.co.uk"}) == "https://pineflat.co.uk/about-us/"


def test_only_named_people_on_their_own_domain():
    found = T.named_addresses(TEAM, "https://pineflat.co.uk/meet-the-team/", {"pineflat.co.uk"})
    assert [(d["email"], d["first_name"]) for d in found] == [("jane.smith@pineflat.co.uk", "Jane"),
                                                              ("raj@pineflat.co.uk", "Raj")]
    assert found[0]["role"].lower().endswith("property manager") and found[1]["role"] == "Director"
    # info@ (general), tottenham@ (branch), bob@ (another firm), gmail (personal), ghost@ (no name shown): never


def test_run_off_by_default_then_stores_and_the_lane_picks_the_person(ctx):
    ctx.settings.dry_run = False
    fid = firm(ctx)
    firm(ctx, "Has A Person Ltd", "hasperson.co.uk", generic=())
    ctx.db.insert("INSERT INTO contacts(firm_id, email, first_name, is_generic, source_url, source_kind, "
                  "published_on_own_site, mx_ok) VALUES ((SELECT id FROM firms WHERE domain='hasperson.co.uk'), "
                  "'amy.lee@hasperson.co.uk', 'Amy', 0, 'x', 'own_site', 1, 1)")
    ctx.fetcher = Fetcher({"https://pineflat.co.uk/": HOME, "https://pineflat.co.uk/meet-the-team/": TEAM})
    assert T.run(ctx).get("off")
    assert [f["id"] for f in T.candidates(ctx, 10)] == [fid]                # a firm with a person already: skipped
    ctx_on = SimpleNamespace(**{k: getattr(ctx, k) for k in ("db", "fetcher", "settings", "tunables", "now")},
                             limits=SimpleNamespace(get=lambda *k, default=None: {"on": True, "per_run": 5}
                                                    if k == ("checker", "team_page") else ctx.limits.get(*k, default=default)),
                             paused=False, dry_run=False)
    out = T.run(ctx_on)
    assert out == {"looked": 1, "firms_found": 1, "stored": 2}
    c = ctx.db.one("SELECT * FROM contacts WHERE email='jane.smith@pineflat.co.uk'")
    assert c["source_kind"] == "own_site" and c["published_on_own_site"] == 1 and c["mx_ok"] == 1
    assert c["first_name"] == "Jane" and c["seen_at"] and c["source_url"].endswith("/meet-the-team/")
    assert contact_sendable(ctx, c)
    assert pick_contact(ctx, fid)["email"] == "jane.smith@pineflat.co.uk"
    assert T.run(ctx_on)["looked"] == 0                                    # once per 90 days
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='team_page_contacts'"))
    assert ev["people"] == ["jane.smith@…", "raj@…"]


def test_report_is_read_only(ctx, monkeypatch):
    fid = firm(ctx)
    monkeypatch.setattr("leadbot.http.PoliteFetcher", lambda path: Fetcher(
        {"https://pineflat.co.uk/": HOME, "https://pineflat.co.uk/meet-the-team/": TEAM}))
    ro = SimpleNamespace(db=RODB(ctx.db.path), limits=ctx.limits, settings=ctx.settings, now=ctx.now, dry_run=False)
    text = T.report(ro, 10)
    assert "-> 1 of 1 get a named address (1 with a role" in text
    assert f"#{fid} PINEFLAT LTD (pineflat.co.uk): jane.smith@pineflat.co.uk (Jane, Senior Property Manager)" in text
    assert ctx.db.scalar("SELECT COUNT(*) FROM contacts") == 1


def test_switch_in_settings_and_allowlist():
    from leadbot.appsettings import REGISTRY
    assert REGISTRY["team_page_on"].paths == (("checker", "team_page", "on"),)
    upd = Path(__file__).resolve().parents[1] / "deploy" / "updater"
    sys.path.insert(0, str(upd))
    core = sys.modules.get("core")
    if core is None or not hasattr(core, "parse_request"):
        spec = importlib.util.spec_from_file_location("core", upd / "core.py")
        core = importlib.util.module_from_spec(spec)
        sys.modules["core"] = core
        spec.loader.exec_module(core)
    assert core.parse_request("leadbot checker.team_page --report --limit 50\n")[0].args == \
        ["checker.team_page", "--report", "--limit", "50"]
