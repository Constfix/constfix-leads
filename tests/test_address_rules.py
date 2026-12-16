"""ENH2 (16 Dec, coordinator): sales@ sent 31 cold emails on 15 Dec, 3 hard-bounced (5.1.10 glued digits, 5.4.1 Microsoft
365 recipient rejected, 5.1.1 no mailbox). Cold email only to addresses that will arrive - honest pre-send rules, no
SMTP probing. No network: MX answers are faked."""
import importlib.util
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from leadbot.audit import RODB
from leadbot.checker.check import _store, base_sendable, contact_sendable
from leadbot.outreach_mail import address_rules as A
from leadbot.outreach_mail.common import pick_contact

NOW = datetime(2026, 12, 16, 9, 0, tzinfo=timezone.utc)


def firm(ctx, domain, name="Acme Lettings Ltd", checked="2026-12-15 10:00:00"):
    return ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, score, checked_at) "
                         "VALUES (?,?,?,?,?,?,?,?)", (name, domain, f"https://{domain}/", "tpo", "verified", "email",
                                                      0.5, checked))


def contact(ctx, fid, email, pub=1, kind="own_site", created=None, seen=None, generic=1, vs=None):
    cid = ctx.db.insert("INSERT INTO contacts(firm_id, email, is_generic, source_url, source_kind, "
                        "published_on_own_site, mx_ok, verify_status) VALUES (?,?,?,?,?,?,?,?)",
                        (fid, email, generic, "https://x/contact", kind, pub, 1, vs))
    if created:
        ctx.db.execute("UPDATE contacts SET created_at=? WHERE id=?", (created, cid))
    if seen:
        ctx.db.execute("UPDATE contacts SET seen_at=? WHERE id=?", (seen, cid))
    return ctx.db.one("SELECT * FROM contacts WHERE id=?", (cid,))


@pytest.fixture
def live(ctx):
    ctx.settings.dry_run = False
    return ctx


def test_the_three_live_bounces(live):
    a = contact(live, firm(live, "newagelettings.co.uk"), "2300enquiries@newagelettings.co.uk")
    assert A.static_hold(live, a) == "phone digits glued to the address"          # mailto or not
    b = contact(live, firm(live, "hobartsproperty.co.uk"), "stroudgreen@hobartsproperty.co.uk", generic=0)
    assert A.static_hold(live, b) is None                                          # nothing to see before it bounced
    live.db.log_event("bounce_hard", b["firm_id"], "bounces", {"to": b["email"], "status": "5.4.1"})
    A._NR_CACHE.clear()
    info = contact(live, b["firm_id"], "info@hobartsproperty.co.uk")
    assert A.static_hold(live, info) == "their mail server rejected us before (5.4.1): the domain is not retried"
    c = contact(live, firm(live, "sajiproperty.com"), "info@sajiproperty.com")
    assert A.static_hold(live, c) is None                                          # honest limit: no probing


def test_static_rules(live):
    fid = firm(live, "acme.co.uk")
    old = (NOW - timedelta(days=120)).strftime("%Y-%m-%d %H:%M:%S")
    cases = {
        "info@www.acme.co.uk": (dict(), "malformed mail domain"),
        "list@acme.co.uk": (dict(pub=0, kind="seed"), "not published on the firm's own website"),
        "stale@acme.co.uk": (dict(created=old), "not seen on their website in the last 30 days"),
        "office@acmegroup.com": (dict(), "address at another domain than the firm's (acmegroup.com"),
        "lettings@acme.com": (dict(), None),                                       # twin domain: fine
        "jane@acme.co.uk": (dict(created=old, seen=NOW.strftime("%Y-%m-%d %H:%M:%S")), None),   # seen again lately
        "paid@acme.co.uk": (dict(pub=0, kind="hunter", vs="good"), None),          # a paid checker's 'good' counts
    }
    for email, (kw, want) in cases.items():
        why = A.static_hold(live, contact(live, fid, email, **kw), now=NOW)
        assert (why or None) == want or (want and why.startswith(want)), (email, why)


def test_same_mailbox_bounced_at_a_twin_domain(live):
    live.db.suppress("email", "info@stackandbonner.co.uk", "bounced: 5.1.1 (mailbox doesn't exist)", "bounce")
    fid = firm(live, "stackandbonner.com")
    assert A.static_hold(live, contact(live, fid, "info@stackandbonner.com")) == \
        "the same mailbox bounced at a twin domain (info@stackandbonner.co.uk)"
    assert A.static_hold(live, contact(live, fid, "lettings@stackandbonner.com")) is None
    live.db.execute("CREATE TABLE IF NOT EXISTS ray_dead_addresses (address TEXT PRIMARY KEY, domain TEXT, "
                    "first_seen TEXT, last_seen TEXT, times INT, status TEXT, kind TEXT, cause TEXT, diag TEXT)")
    live.db.execute("INSERT INTO ray_dead_addresses VALUES ('office@stack-and-bonner.co.uk','stack-and-bonner.co.uk',"
                    "'x','x',1,'5.1.1','hard','no mailbox','')")       # B4: office@ (sales@ is a department now)
    assert "twin domain" in A.static_hold(live, contact(live, fid, "office@stackandbonner.com"))


def test_contact_sendable_and_pick_contact_use_the_rules(live):
    fid = firm(live, "oak.co.uk")
    glued = contact(live, fid, "0207420201enquiries@oak.co.uk", generic=0)
    good = contact(live, fid, "lettings@oak.co.uk")
    assert not contact_sendable(live, glued) and contact_sendable(live, good)      # (base rule catches it too now)
    www = contact(live, fid, "info@www.oak.co.uk")
    assert base_sendable(live, www) and not contact_sendable(live, www)
    assert pick_contact(live, fid)["email"] == "lettings@oak.co.uk"
    A.MX_LOOKUP = lambda d: False                                                  # (restored by the autouse fixture)
    assert pick_contact(live, fid) is None
    held = live.db.all("SELECT * FROM events WHERE type='email_held' AND firm_id=?", (fid,))
    assert len(held) == 1 and "no mail server" in json.loads(held[0]["data"])["why"]
    pick_contact(live, fid)
    assert live.db.scalar("SELECT COUNT(*) FROM events WHERE type='email_held'") == 1   # logged once


def test_send_time_rules(live):
    fid = firm(live, "pine.co.uk", checked=(NOW - timedelta(days=80)).strftime("%Y-%m-%d %H:%M:%S"))
    c = contact(live, fid, "info@pine.co.uk")
    assert A.send_hold(live, c, mx=True, now=NOW).startswith("the firm's site was not checked in the last 60 days")
    fid2 = firm(live, "elm.co.uk", checked=None)
    c2 = contact(live, fid2, "info@elm.co.uk")
    assert A.send_hold(live, c2, mx=True, now=NOW) is None                         # unknown check date: not held
    assert A.send_hold(live, c2, mx=None, now=NOW) is None                         # (MX_LOOKUP faked True)
    assert A.send_hold(live, c2, mx=False, now=NOW) == "no mail server (MX) for the domain now"


def test_5_4_1_bounce_stops_the_domain_for_email_only(live):
    from leadbot import bounces as B
    fid = firm(live, "birch.co.uk")
    c = contact(live, fid, "branch@birch.co.uk", generic=0)
    contact(live, fid, "info@birch.co.uk")
    ndr = SimpleNamespace(failures=[SimpleNamespace(address="branch@birch.co.uk", kind="hard", status="5.4.1",
                                                    code="550", cause=B.CAUSE_NO_MAILBOX,
                                                    diag="Recipient address rejected: Access denied")])
    B.handle_bot_bounce(live, ndr, {"firm_id": fid, "contact_id": c["id"], "mailbox": "sales@constfix.co.uk"},
                        "sales@constfix.co.uk", count_health=False)
    assert live.db.one("SELECT 1 FROM suppression WHERE kind='email_domain' AND value='birch.co.uk'")
    assert not live.db.is_suppressed("domain", "birch.co.uk")                      # forms are not affected
    assert pick_contact(live, fid) is None


def test_crawl_refreshes_seen_at(live):
    fid = firm(live, "ash.co.uk")
    _store(live.db, fid, "info@ash.co.uk", "https://ash.co.uk/", "own_site", True)
    live.db.execute("UPDATE contacts SET seen_at='2026-01-01 00:00:00', created_at='2026-01-01 00:00:00'")
    assert A.static_hold(live, live.db.one("SELECT * FROM contacts"), now=NOW).startswith("not seen")
    _store(live.db, fid, "info@ash.co.uk", "https://ash.co.uk/", "own_site", True)  # found again by a new crawl
    assert A.static_hold(live, live.db.one("SELECT * FROM contacts")) is None


def test_switch_off_restores_the_old_rule(live, monkeypatch):
    fid = firm(live, "yew.co.uk")
    c = contact(live, fid, "2300enquiries@yew.co.uk")
    monkeypatch.setattr(A, "cfg", lambda ctx: {"enabled": False})
    assert contact_sendable(live, c) == base_sendable(live, c)


def test_report_queue_and_past_bounces(live):
    a = firm(live, "good.co.uk", name="Good Lets")
    contact(live, a, "info@good.co.uk")
    b = firm(live, "moved.co.uk", name="Moved Lets")
    contact(live, b, "info@newowner.com")
    c = firm(live, "two.co.uk", name="Two Lets")
    contact(live, c, "info@www.two.co.uk")
    contact(live, c, "office@two.co.uk")
    d = firm(live, "newagelettings.co.uk", name="New Age")
    bad = contact(live, d, "2300enquiries@newagelettings.co.uk")
    live.db.execute("UPDATE contacts SET dead=1, verify_status='bad' WHERE id=?", (bad["id"],))
    live.db.log_event("bounce_hard", d, "bounces", {"to": bad["email"], "status": "5.1.10"})
    ro = SimpleNamespace(db=RODB(live.db.path), limits=live.limits, settings=live.settings, dry_run=False,
                         now=live.now, paused=False)
    text = A.report(ro, examples=5)
    assert "under the old rule 3; under the new rule 2; held back 1; another address picked 1" in text
    assert "HELD Moved Lets (moved.co.uk, first): info@newowner.com - address at another domain" in text
    assert "OTHER ADDRESS Two Lets" in text and "office@two.co.uk" in text
    assert "2300enquiries@newagelettings.co.uk (5.1.10): HELD - phone digits glued to the address" in text
    assert "no SMTP probing" in text


def test_allowlist_has_the_report():
    upd = Path(__file__).resolve().parents[1] / "deploy" / "updater"
    sys.path.insert(0, str(upd))
    core = sys.modules.get("core")
    if core is None or not hasattr(core, "parse_request"):
        spec = importlib.util.spec_from_file_location("core", upd / "core.py")
        core = importlib.util.module_from_spec(spec)
        sys.modules["core"] = core
        spec.loader.exec_module(core)
    assert core.parse_request("leadbot outreach_mail.address_rules --report --examples 20\n")[0].args == \
        ["outreach_mail.address_rules", "--report", "--examples", "20"]


def test_renamed_own_site_domain_is_not_another_company(live):
    """16 Dec live: Rushbrook & Rathbone (~1,000 homes) -> rushbrook.co, Canonbury Management -> canonbury.management,
    Watsons -> watsonslb.co.uk lost their only addresses; Robson -> cbgapm.com (another name) stays held."""
    fid = firm(live, "rushbrookrathbone.co.uk", name="Rushbrook & Rathbone Ltd")
    c = contact(live, fid, "enquiries@rushbrook.co")
    live.db.execute("UPDATE contacts SET source_url='https://rushbrook.co/contact' WHERE id=?", (c["id"],))
    assert A.static_hold(live, live.db.one("SELECT * FROM contacts WHERE id=?", (c["id"],))) is None
    rid = firm(live, "cbgarobson.com", name="Robson Property Management")
    r = contact(live, rid, "info@cbgapm.com")
    live.db.execute("UPDATE contacts SET source_url='https://www.cbgapm.com/contact.html' WHERE id=?", (r["id"],))
    assert A.static_hold(live, live.db.one("SELECT * FROM contacts WHERE id=?", (r["id"],))).startswith(
        "address at another domain")
    o = contact(live, fid, "info@rushbrook-lettings.com")                        # found elsewhere: still held
    assert A.static_hold(live, o).startswith("address at another domain")


def test_email_at_their_own_domain_is_a_real_inbox(live):
    from leadbot.checker import rules
    assert rules.email_problem("email@gravity-estates.com") is None
    assert rules.email_problem("email@example.com") and rules.email_problem("you@yourdomain.com")
