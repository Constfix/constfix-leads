"""Ray (16 Dec 04:12 Tbilisi): "firewall blocking ones change their message differently and resent that should work".
A form refused by a CONTENT firewall (403 / 406) gets one resend with plainer wording; never a bot challenge, a rate
limit or a dead (404) form; once per firm, ever; nothing about who is sending changes."""
import json
from datetime import timezone

import pytest

from leadbot.forms import reword, wording as W
from leadbot.outreach_mail.writer import FORM_SIGN
from tests.test_forms import fctx  # noqa: F401  fixture

pytestmark = pytest.mark.by_hand_off


def _firm(ctx, name, status="verified", channel="none"):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, score, form_url, form_notes, "
                        "is_corporate) VALUES (?,?,?,?,?,?,?,?,?,1)",
                        (name, f"{name.lower()}.test", f"https://{name.lower()}.test", "test", status, channel, 0.5,
                         f"https://{name.lower()}.test/c", json.dumps({"usable": False, "form_problem": "x"})))
    return fid


def _failed(ctx, fid, reason, net=""):
    ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, blocked_reason, proof_net) "
                  "VALUES (?,?,?,?,?,?,?)", (fid, "form", "first", "Hello", "failed", reason, net))


def test_plain_wording_keeps_the_message_and_drops_addresses_and_symbols():
    body = "Hello,\n\nI'm Ray, Manager at ConstFix Ltd, with a 24/7 emergency call-out.\n\n" + FORM_SIGN
    p = W.plain(body)
    assert p.startswith("Hello,\n\nI am Ray, Manager at ConstFix Ltd, with a round-the-clock emergency call-out.")
    assert "@" not in p and "constfix.co.uk" not in p and "·" not in p and "|" not in p and "24/7" not in p
    assert "Call or WhatsApp 020 3290 8568" in p and p.endswith("fully insured, round-the-clock emergency call-out")
    assert "8144" not in p and "info@" not in p


def test_content_firewall_refusals_get_one_plain_resend(fctx):
    fctx.settings.dry_run = False
    waf = _firm(fctx, "Waf")
    _failed(fctx, waf, "the site's server refused it (HTTP 403)", "POST /contact 403 ModSecurity")
    cf7 = _firm(fctx, "Cfseven", status="contacted")
    _failed(fctx, cf7, "Contact Form 7 refused it (HTTP 403)")
    bot = _firm(fctx, "Botwall")
    _failed(fctx, bot, "the site's server refused it (HTTP 403)", "403 Cloudflare challenge (cf-ray)")
    rate = _firm(fctx, "Ratelimit")
    _failed(fctx, rate, "the site's server refused it (HTTP 429)")
    dead = _firm(fctx, "Deadform")
    _failed(fctx, dead, "the site's server refused it (Contact Form 7, HTTP 404)")
    cap = _firm(fctx, "Captchy")
    _failed(fctx, cap, "their firewall: captcha on the page (HTTP 403)")
    got = {r["firm_id"] for r in reword.candidates(fctx)}
    assert got == {waf, cf7}
    assert reword.run(fctx) == 2
    f = fctx.db.one("SELECT * FROM firms WHERE id=?", (waf,))
    assert f["channel"] == "form" and json.loads(f["form_notes"])["usable"] is True
    assert fctx.db.one("SELECT channel FROM firms WHERE id=?", (cf7,))["channel"] == "none"   # contacted: rotation picks it
    assert reword.uses_plain(fctx, waf) and not reword.uses_plain(fctx, bot)
    assert fctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='form_plain_retry_queued'") == 2
    _failed(fctx, waf, "the site's server refused it (HTTP 403)")                 # blocked again: never a third try
    assert reword.run(fctx) == 0 and waf not in {r["firm_id"] for r in reword.candidates(fctx)}


def test_switch_and_dry_run(fctx):
    from tests.test_forms import Override
    fctx.settings.dry_run = True
    fid0 = _firm(fctx, "Dry")
    _failed(fctx, fid0, "the site's server refused it (HTTP 403)")
    assert reword.run(fctx) == 0                                    # dry run: nothing changes
    fctx.settings.dry_run = False
    fid = _firm(fctx, "Waf")
    _failed(fctx, fid, "the site's server refused it (HTTP 403)")
    fctx.limits = Override(fctx.limits, {("forms", "plain_retry_after_firewall"): False})
    assert reword.run(fctx) == 0 and not reword.uses_plain(fctx, fid)


def test_plain_wording_takes_out_code_lookalikes_but_keeps_the_message():
    # Ray 16 Dec 04:22: 'enhance the firewall wordings'. Honest text only - nothing hidden, the meaning stays.
    p = W.plain('Hello, I\'m Ray <Manager> at Smith & Co; we fix leaks -- damp -- drainage, 1=1 {x} "quote" | 24/7')
    for ch in "<>{}[]`\\|^~;=&":
        assert ch not in p, ch
    assert "Smith and Co" in p and "I am Ray" in p and "round-the-clock" in p and "“quote”" in p
    assert "leaks - damp - drainage" in p


def test_plain_wording_leaves_rays_approved_messages_meaning_intact():
    from leadbot.outreach_mail import writer as w
    v = w.FORM_PRO_VARIANTS
    for t in (v.values() if isinstance(v, dict) else v):
        body = " ".join(t) if isinstance(t, (list, tuple)) else t
        p = W.plain(body + "\n\n" + FORM_SIGN)
        assert "ConstFix Ltd" in p and "020 3290 8568" in p and "SafeContractor and CHAS accredited" in p
        for ch in "<>{}[]`\\|^~;=&\"":
            assert ch not in p, ch
        assert "@" not in p and "24/7" not in p


def test_minimal_wording_keeps_rays_sentences_and_the_opt_out():
    from leadbot.outreach_mail import writer as w
    v = w.FORM_PRO_VARIANTS
    for t in (v.values() if isinstance(v, dict) else v):
        body = " ".join(t) if isinstance(t, (list, tuple)) else t
        m = W.minimal("Hello,\n\n" + body + "\n\n" + W.OPT_OUT_LINE + "\n\n" + FORM_SIGN)
        assert "ConstFix Ltd" in m and m.endswith("Kind regards,\nRay, ConstFix Ltd, 020 3290 8568")
        assert "no thanks" in m and "not contact you again" in m                     # the opt-out stays
        assert all(c.isalnum() or c in " .,?!’'-\n" for c in m), m
        assert "@" not in m and "24/7" not in m and "8144" not in m


def test_second_and_last_resend_only_after_the_plain_one_failed_too(fctx):
    from datetime import datetime, timedelta
    fctx.settings.dry_run = False
    fid = _firm(fctx, "Waf")
    _failed(fctx, fid, "the site's server refused it (HTTP 403)")
    assert reword.run(fctx) == 1 and reword.uses_plain(fctx, fid) and not reword.uses_minimal(fctx, fid)
    assert reword.stage2_candidates(fctx) == []                 # the plain resend hasn't been tried yet
    old = (fctx.now() - timedelta(hours=7)).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    fctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, blocked_reason, created_at) "
                   "VALUES (?,?,?,?,?,?,?)", (fid, "form", "first", "Hello", "failed",
                                              "the site's server refused it (HTTP 403)", old))
    fctx.db.execute("UPDATE kv SET value=? WHERE key=?", (old[:10], f"form_plain_retry:{fid}"))
    fctx.db.execute("UPDATE firms SET channel='none' WHERE id=?", (fid,))
    assert [r["firm_id"] for r in reword.stage2_candidates(fctx)] == [fid]
    assert reword.run(fctx) == 1 and reword.uses_minimal(fctx, fid)
    assert fctx.db.scalar("SELECT channel FROM firms WHERE id=?", (fid,)) == "form"
    assert fctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='form_minimal_retry_queued'") == 1
    _failed(fctx, fid, "the site's server refused it (HTTP 403)")
    assert reword.run(fctx) == 0                                 # never a third time


def test_bot_check_after_the_plain_resend_is_never_retried(fctx):
    from datetime import timedelta
    fctx.settings.dry_run = False
    fid = _firm(fctx, "Wall")
    fctx.db.kv_set(f"form_plain_retry:{fid}", (fctx.now() - timedelta(days=1)).date().isoformat())
    old = (fctx.now() - timedelta(hours=8)).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    fctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, blocked_reason, proof_net, created_at) "
                   "VALUES (?,?,?,?,?,?,?,?)", (fid, "form", "first", "Hello", "failed",
                                                "the site's server refused it (HTTP 403)", "Cloudflare challenge", old))
    assert reword.stage2_candidates(fctx) == []
