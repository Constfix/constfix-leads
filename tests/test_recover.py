"""ENH2 (16 Dec, coordinator + Ray's rules): firms parked on routes that closed tonight get the route today's rules give
them. Only mailto / email-app-only forms take the no-form route (email when an address passes the address rules); a
form that doesn't work, a firewall, a bot wall or a CAPTCHA is never moved to email (Ray 00:13 / 04:57). Plus the
read-only waiting pool for Ray. No network."""
import importlib.util
import json
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from leadbot.checker import recover as R

pytestmark = pytest.mark.by_hand_off                     # Ray 04:04: the send-by-hand list is off (live)


@pytest.fixture
def live(ctx):
    ctx.settings.dry_run = False
    return ctx


def firm(ctx, name, domain, channel, status="verified", notes=None):
    return ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, form_url, form_notes, "
                         "score, is_corporate, checked_at) VALUES (?,?,?,?,?,?,?,?,?,1,datetime('now'))",
                         (name, domain, f"https://{domain}/", "tpo", status, channel, f"https://{domain}/contact",
                          json.dumps(notes or {}), 0.5))


def addr(ctx, fid, email):
    ctx.db.insert("INSERT INTO contacts(firm_id, email, is_generic, source_url, source_kind, published_on_own_site, "
                  "mx_ok) VALUES (?,?,1,'https://x/','own_site',1,1)", (fid, email))


def hand(ctx, fid, why, status="dismissed"):
    ctx.db.insert("INSERT INTO ray_queue(kind, firm_id, title, detail, url, status) VALUES "
                  "('form_by_hand', ?, 't', ?, 'u', ?)", (fid, json.dumps({"why": why}), status))


def test_ray_channel_firms_leave_the_closed_list_only_mailto_goes_to_email(live):
    a = firm(live, "AWG Property", "awg.co.uk", "ray")
    hand(live, a, "the contact form only opens an email app (mailto)")
    addr(live, a, "info@awg.co.uk")
    b = firm(live, "Broken Mail Ltd", "brokenmail.co.uk", "ray")
    hand(live, b, "the site's own email is broken – they never got it (Contact Form 7: mail_failed)")
    addr(live, b, "info@brokenmail.co.uk")                                  # an address, but Ray: no email
    c = firm(live, "Dead Form Ltd", "deadform.co.uk", "ray")
    hand(live, c, "the site's server refused it (HTTP 410)")
    d = firm(live, "Open Item Ltd", "openitem.co.uk", "ray")
    hand(live, d, "their firewall turned the form away (HTTP 403)", status="open")
    rows = {r["firm_id"]: r for r in R.plan(live)}
    assert rows[a]["to"] == "email" and rows[a]["kind"] == "mailto"
    assert rows[b]["to"] == "none" and rows[c]["to"] == "none" and d not in rows   # open item: close_open's job
    done = R.apply(live, list(rows.values()))
    assert done == {"ray->email": 1, "ray->none": 2}
    ch = {r["id"]: r["channel"] for r in live.db.all("SELECT id, channel FROM firms")}
    assert ch[a] == "email" and ch[b] == "none" and ch[c] == "none" and ch[d] == "ray"
    notes = json.loads(live.db.scalar("SELECT form_notes FROM firms WHERE id=?", (b,)))
    assert notes["form_problem"].startswith("the site's own email is broken") and notes["usable"] is False
    assert live.db.scalar("SELECT COUNT(*) FROM events WHERE type='park_recovered'") == 3


def test_none_firms_only_mailto_with_a_passing_address_move(live):
    m1 = firm(live, "Mailto Lets", "mailtolets.co.uk", "none",
              notes={"mailto": True, "form_problem": "this form only opens an email program; nothing goes to their server"})
    addr(live, m1, "lettings@mailtolets.co.uk")
    m2 = firm(live, "Mailto No Address", "mailtono.co.uk", "none", notes={"mailto": True})
    m3 = firm(live, "Mailto Other Domain", "mailtoother.co.uk", "none", notes={"mailto": True})
    addr(live, m3, "info@someoneelse.com")                                 # held by the address rules
    cap = firm(live, "Captcha Lets", "captchalets.co.uk", "none", notes={"captcha": True})
    addr(live, cap, "info@captchalets.co.uk")
    fw = firm(live, "Firewall Lets", "firewalllets.co.uk", "none",
              notes={"form_problem": "their firewall turned the form away (HTTP 403)"})
    addr(live, fw, "info@firewalllets.co.uk")
    bw = firm(live, "Botwall Lets", "botwall.co.uk", "none", notes={"mailto": True, "captcha": True})
    addr(live, bw, "info@botwall.co.uk")
    rows = R.plan(live)
    assert [(r["firm_id"], r["to"]) for r in rows] == [(m1, "email")]
    R.apply(live, rows)
    assert live.db.scalar("SELECT channel FROM firms WHERE id=?", (m1,)) == "email"
    assert {live.db.scalar("SELECT channel FROM firms WHERE id=?", (x,)) for x in (m2, m3, cap, fw, bw)} == {"none"}
    assert live.db.one("SELECT 1 FROM events WHERE type='form_mailto_to_email' AND firm_id=?", (m1,))


def test_undo_and_auto_once(live):
    a = firm(live, "AWG Property", "awg.co.uk", "ray")
    hand(live, a, "this form only opens an email program; nothing goes to their server")
    addr(live, a, "info@awg.co.uk")
    assert R.auto_once(live) == {"ray->email": 1}
    assert R.auto_once(live) is None                                       # never twice
    assert [r["back_to"] for r in R.undo(live, apply_=True)] == ["ray"]
    assert live.db.scalar("SELECT channel FROM firms WHERE id=?", (a,)) == "ray"
    assert R.undo(live, apply_=True) == []                                 # already undone


def test_waiting_pool_groups_and_dates(live):
    today = date(2026, 12, 16)
    live.now = lambda: __import__("datetime").datetime(2026, 12, 16, 9, 0)
    new_form = firm(live, "New Form Ltd", "newform.co.uk", "form")
    rayform = firm(live, "Ray Form Ltd", "rayform.co.uk", "form")
    live.db.execute("INSERT INTO contact_history(domain, firm_name, channel, contacted_on, source) VALUES "
                    "('rayform.co.uk','Ray Form Ltd','form','2026-12-09','forms_used:sent')")
    rayemail = firm(live, "Ray Email Ltd", "rayemail.co.uk", "email")
    live.db.execute("INSERT INTO contact_history(domain, firm_name, channel, contacted_on, source) VALUES "
                    "('rayemail.co.uk','Ray Email Ltd','email_ray','2026-12-12','ray_sent')")
    newmail = firm(live, "New Mail Ltd", "newmail.co.uk", "email")
    firm(live, "Captcha Ltd", "captcha.co.uk", "none")
    live.db.kv_set(f"form_try:{new_form}", "2000-01-01")
    lines = "\n".join(R.waiting(live, today))
    assert "form rotation: last touch Ray's Dec form run 09 Dec -> +14 days: week of 21 Dec 1" in lines
    assert "email: Ray emailed them -> +30 days: week of 11 Jan 1" in lines
    assert "form: new, ready: now 1" in lines and "email: new, ready" in lines
    assert "no route (none)" in lines
    assert rayform and rayemail and newmail


def test_report_is_read_only(live):
    a = firm(live, "AWG Property", "awg.co.uk", "ray")
    hand(live, a, "the contact form only opens an email app (mailto)")
    addr(live, a, "info@awg.co.uk")
    ro = SimpleNamespace(db=R._RO(live.db.path), limits=live.limits, settings=live.settings, now=live.now,
                         dry_run=False)
    text = R.report(ro)
    assert "ray -> email (mailto)" in text and "Waiting pool" in text
    assert live.db.scalar("SELECT channel FROM firms WHERE id=?", (a,)) == "ray"


def test_allowlist_has_the_report_only():
    upd = Path(__file__).resolve().parents[1] / "deploy" / "updater"
    sys.path.insert(0, str(upd))
    core = sys.modules.get("core")
    if core is None or not hasattr(core, "parse_request"):
        spec = importlib.util.spec_from_file_location("core", upd / "core.py")
        core = importlib.util.module_from_spec(spec)
        sys.modules["core"] = core
        spec.loader.exec_module(core)
    assert core.parse_request("leadbot checker.recover --report\n")[0].args == ["checker.recover", "--report"]
    with pytest.raises(core.RequestRejected):
        core.parse_request("leadbot checker.recover --apply\n")


@pytest.mark.captcha_queue_off
def test_assist_leftover_goes_to_none_when_the_captcha_queue_is_off(live):
    a = firm(live, "Captcha Left Ltd", "captchaleft.co.uk", "assist", notes={"captcha": True})
    addr(live, a, "info@captchaleft.co.uk")
    rows = R.plan(live)
    assert [(r["firm_id"], r["from"], r["to"]) for r in rows] == [(a, "assist", "none")]
    R.apply(live, rows)
    assert live.db.scalar("SELECT channel FROM firms WHERE id=?", (a,)) == "none"
