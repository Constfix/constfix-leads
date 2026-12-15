"""Simulation findings (forms): a bad day never overwrites good notes; a rotation message keeps 'we wrote before'
when shortened; CAPTCHA addresses judged by host (third party) or path (the firm's own host); UTC day bounds for the
cap; top blockers for reports."""
import json
from datetime import datetime, timedelta

from leadbot.context import UK
from leadbot.forms import browser as B
from leadbot.forms import forms_blockers, submit_due_forms
from leadbot.forms.inspect import captcha_signals, src_is_captcha
from leadbot.forms.submit import done_today, fit_message
from tests.test_forms import TUESDAY_10AM, add_firm, browser, fctx, site  # noqa: F401  fixtures


def test_bad_day_keeps_the_checkers_notes_and_the_lead(fctx, browser):
    fctx.settings.dry_run = False
    good = json.dumps({"has_form": True, "usable": True, "form_url": "http://127.0.0.1:9/contact", "captcha": False})
    fid = fctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, score, form_url, "
                         "is_corporate, form_notes) VALUES ('Down Ltd','down.test','http://127.0.0.1:9/','test',"
                         "'verified','form',5,'http://127.0.0.1:9/contact',1,?)", (good,))
    c = submit_due_forms(fctx, 5, browser=browser, sleep=lambda s: None)
    assert c["retry_later"] == 1, c
    f = fctx.db.one("SELECT channel, form_url, form_notes FROM firms WHERE id=?", (fid,))
    assert f["form_notes"] == good and f["channel"] == "form" and f["form_url"].endswith("/contact")


def test_rotation_admission_survives_shortening():
    from leadbot.facts import OPT_OUT_LINE, SIGN_OFF
    body = ("Hello,\n\nI got in touch through your website a couple of weeks ago and wanted to make sure it reached "
            "the right person. I'm Ray from ConstFix Ltd, a London repairs and maintenance contractor, already working "
            "for Urang, Crabtree, IPM and Rendall & Rittner.\n\nWe look after blocks of flats across London. Could we "
            f"be added to your approved contractor list?\n\n{OPT_OUT_LINE}\n\n{SIGN_OFF}\nRay, ConstFix Ltd")
    for n in (500, 420, 380):
        out = fit_message(body, n)
        assert out and "got in touch" in out and OPT_OUT_LINE in out, (n, out)


def test_captcha_address_by_host_or_own_path():
    page = "https://www.turnstilehomes.co.uk/contact"
    assert not src_is_captcha("https://www.turnstilehomes.co.uk/js/app.js", page)       # own host: name ignored
    assert not src_is_captcha("https://cdn.turnstilehomes.co.uk/theme.js", page)
    assert src_is_captcha("/wp-content/plugins/cf7/recaptcha.js", page)                 # own host: path counts
    for third in ("https://www.google.com/recaptcha/api.js", "https://challenges.cloudflare.com/turnstile/v0/api.js",
                  "https://js.hcaptcha.com/1/api.js", "https://www.gstatic.com/recaptcha/releases/x/recaptcha__en.js"):
        assert src_is_captcha(third, page), third
    assert not src_is_captcha("https://cdn.example.com/jquery.min.js", page)
    info = {"url": page, "iframes": [], "scripts": ["https://www.turnstilehomes.co.uk/js/app.js"], "cap_nodes": [],
            "inline_captcha": []}
    assert captcha_signals(info) == []


def test_live_probe_ignores_the_firms_own_name_but_not_third_party_captchas(site, browser):
    port = site.rsplit(":", 1)[1]
    page = B.new_page(browser)
    try:
        page.goto(f"http://turnstile-homes.localhost:{port}/ownhost.html", wait_until="domcontentloaded")
        assert B.captcha_live(page) == []
        page.goto(f"{site}/thirdparty.html", wait_until="domcontentloaded")
        assert any("hcaptcha" in x for x in B.captcha_live(page))
    finally:
        B.close_page(page)


def test_cap_counts_by_utc_day_bounds(fctx):
    db = fctx.db
    fctx.settings.dry_run = False
    fid = db.insert("INSERT INTO firms(name, domain, source, status) VALUES ('X Ltd','x.test','test','verified')")
    for ts in ("2026-12-14 23:59:59", "2026-12-15 00:00:00", "2026-12-15 23:59:59", "2026-12-16 00:00:00"):
        db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES (?,?,?,?,?,?)",
                  (fid, "form", "first", "x", "sent", ts))
    assert done_today(fctx) == 2                                     # 15 Dec only, both edges right


def test_forms_blockers_top_list(fctx):
    for cats in (["address", "postcode"], ["address"], ["privacy_tick"], ["address", "address"]):
        fctx.db.log_event("form_field_blockers", None, "forms", {"fields": cats})
    top = forms_blockers(fctx, days=7)
    assert top[0] == ("address", 3) and dict(top)["postcode"] == 1 and dict(top)["privacy_tick"] == 1
    fctx.now = lambda: TUESDAY_10AM + timedelta(days=30)
    assert forms_blockers(fctx, days=7) == []


def test_own_theme_files_named_after_the_firm_are_not_captchas():
    page = "https://www.turnstile-homes.co.uk/contact"
    assert not src_is_captcha("/assets/turnstile-homes-theme.js", page)
    assert not src_is_captcha("/wp-content/themes/turnstile/app.js", page)
    assert src_is_captcha("/wp-content/plugins/really-simple-captcha/x.js", page)
    assert src_is_captcha("/js/friendly-challenge/widget.min.js", page)
