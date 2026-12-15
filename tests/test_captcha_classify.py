"""Agent 5 (15 Dec): CAPTCHA per form. Only a CAPTCHA that protects OUR form counts (or one on the page no other form
explains); one in the newsletter box, a cookie banner's list, switched-off settings or the firm's own name don't.
Every real one gets a kind and what Ray has to do (CAPTCHA assist)."""
import json

import pytest
from bs4 import BeautifulSoup

from leadbot.forms import captcha as CAP
from leadbot.forms import captcha_audit as AUD
from tests.test_form_detection import fetch_site, home_with
from tests.test_forms import browser, fctx, site  # noqa: F401  fixtures

from pathlib import Path

FIX = Path(__file__).parent / "fixtures" / "captcha"


def judge(name: str, own: str = "acme.co.uk") -> dict:
    soup = BeautifulSoup((FIX / name).read_text(), "lxml")
    form = soup.find("form", id="contact-form") or soup.find("form")
    return CAP.classify(soup, form, {own}, f"https://{own}/contact")


# ---------------------------------------------------------------- every kind, and what Ray does
@pytest.mark.parametrize("name,kind,effort", [
    ("v2_checkbox.html", "recaptcha_v2_checkbox", "tick"),
    ("v2_invisible.html", "recaptcha_v2_invisible", "press_send"),
    ("v3_named_form.html", "recaptcha_v3", "press_send"),
    ("cf7_v3.html", "recaptcha_v3", "press_send"),
    ("hcaptcha.html", "hcaptcha", "tick"),
    ("turnstile.html", "turnstile", "tick"),
    ("friendly.html", "friendly_captcha", "press_send"),
    ("text_image.html", "text_image", "type"),
    ("math_quiz.html", "math_quiz", "type"),
    ("cf7_quiz.html", "cf7_quiz", "type"),
    ("other_arkose.html", "other", "unknown"),
])
def test_each_kind(name, kind, effort):
    r = judge(name)
    assert r["protected"] is True and r["kind"] == kind and r["effort"] == effort, r
    assert r["evidence"] and all(len(e) <= 110 for e in r["evidence"])


def test_plain_form_is_none():
    r = judge("none_plain.html")
    assert r == {**r, "protected": False, "kind": "none", "kinds": [], "families": [], "effort": None}


def test_bound_by_the_form_itself_is_not_ambiguous():
    for name in ("v2_checkbox.html", "v3_named_form.html", "cf7_v3.html", "math_quiz.html"):
        assert judge(name)["ambiguous"] is False, name


def test_cf7_v3_is_protected_by_the_plugin():
    r = judge("cf7_v3.html")
    assert r["protected"] and r["kind"] == "recaptcha_v3" and not r["ambiguous"]
    assert any("Contact Form 7" in e for e in r["evidence"])


# ---------------------------------------------------------------- false flags the old page-wide check made
@pytest.mark.parametrize("name,why", [
    ("fp_sitewide_script_newsletter.html", "newsletter"),       # script in <head>, widget only in the newsletter box
    ("fp_hcaptcha_newsletter_only.html", "newsletter"),
    ("fp_render_target_login.html", "login"),                   # grecaptcha.render('login-captcha') in the login form
    ("fp_cf7_v3_newsletter_custom_contact.html", "newsletter"), # CF7 v3 covers CF7 forms; ours is a custom form
    ("fp_v3_badge_newsletter_token.html", "newsletter"),        # v3 badge + token field in the newsletter form
    ("fp_bframe_newsletter_widget.html", "newsletter"),         # the picture pop-up frame is page plumbing
    ("fp_cookie_banner.html", "cookie banner"),                 # Cookiebot / Complianz list 'Google reCAPTCHA'
    ("disabled_settings.html", "settings"),                     # switched off / a key nothing loads
])
def test_not_our_captcha(name, why):
    r = judge(name)
    assert r["protected"] is False and r["kind"] == "none", r
    assert any(why in e for e in r["elsewhere"]), r["elsewhere"]


def test_firm_named_captcha_is_not_a_captcha():
    r = judge("fp_captcha_ltd.html", own="captchalettings.co.uk")
    assert r["protected"] is False, r
    # ... but a real widget on the same site still counts
    html = (FIX / "fp_captcha_ltd.html").read_text().replace(
        "</form>", '<div class="g-recaptcha" data-sitekey="x"></div></form>', 1)
    soup = BeautifulSoup(html, "lxml")
    assert CAP.classify(soup, soup.find("form"), {"captchalettings.co.uk"})["kind"] == "recaptcha_v2_checkbox"


def test_unexplained_page_captcha_counts_as_ours():
    """When in doubt it is a CAPTCHA form (never a bot send): a script, a badge or a widget nothing else explains."""
    for name in ("unexplained_script.html", "v3_badge_alone.html", "widget_outside_forms.html", "other_arkose.html"):
        r = judge(name)
        assert r["protected"] and r["ambiguous"], (name, r)
    assert judge("v3_badge_alone.html")["kind"] == "recaptcha_v3"


def test_the_newsletter_form_itself_is_protected():
    soup = BeautifulSoup((FIX / "fp_sitewide_script_newsletter.html").read_text(), "lxml")
    r = CAP.classify(soup, soup.find("form", id="newsletter"), {"acme.co.uk"})
    assert r["protected"] and r["kind"] == "recaptcha_v2_checkbox"


def test_whole_page_view_for_js_embeds_is_conservative():
    soup = BeautifulSoup((FIX / "fp_sitewide_script_newsletter.html").read_text(), "lxml")
    assert CAP.classify(soup, None, {"acme.co.uk"})["protected"] is True
    soup = BeautifulSoup((FIX / "fp_cookie_banner.html").read_text(), "lxml")
    assert CAP.classify(soup, None, {"acme.co.uk"})["protected"] is False


def test_form_by_index_and_by_forms_lane_dict():
    html = (FIX / "fp_sitewide_script_newsletter.html").read_text()
    assert CAP.classify(html, 0, {"acme.co.uk"})["protected"] is False
    assert CAP.classify(html, 1, {"acme.co.uk"})["protected"] is True
    assert CAP.classify(html, {"frame": 0, "index": 1}, {"acme.co.uk"})["protected"] is True


def test_notes_helpers_and_easiest_first():
    assert CAP.notes_kind({"captcha": False}) == ("none", "")
    assert CAP.notes_kind({"captcha": True, "captcha_type": "recaptcha_v3", "captcha_effort": "press_send"}) == \
        ("recaptcha_v3", "press_send")
    # old notes: kind from the stored signals
    assert CAP.notes_kind({"captcha": True, "captcha_signals": ["https://js.hcaptcha.com/1/api.js"]})[0] == "hcaptcha"
    assert CAP.notes_kind({"captcha": True, "captcha_signals": ["field:What is 3 + 4?"]}) == ("math_quiz", "type")
    order = sorted([{"captcha": True, "captcha_type": k} for k in ("math_quiz", "recaptcha_v2_checkbox", "recaptcha_v3")],
                   key=CAP.easiest_first)
    assert [n["captcha_type"] for n in order] == ["recaptcha_v3", "recaptcha_v2_checkbox", "math_quiz"]


# ---------------------------------------------------------------- the checker uses it
def test_checker_keeps_a_form_whose_page_captcha_is_the_newsletters():
    page = (FIX / "fp_sitewide_script_newsletter.html").read_text()
    site_ = crawl_site({"/": home_with('<a href="/contact-us">Contact</a>'), "/contact-us": page})
    assert site_.form_url == "https://acme.co.uk/contact-us"
    assert site_.form_flags["captcha"] is False and site_.form_flags["form_kind"] == "general"
    assert site_.page_captcha["https://acme.co.uk/contact-us"] == []
    assert any("newsletter" in e for e in site_.form_flags.get("captcha_elsewhere", []))
    from leadbot.checker.check import usable_form
    assert usable_form(site_.form_flags)


def test_checker_records_kind_and_effort_for_a_real_captcha():
    site_ = crawl_site({"/": home_with('<a href="/contact-us">Contact</a>'), "/contact-us": (FIX / "cf7_v3.html").read_text()})
    f = site_.form_flags
    assert f["captcha"] is True and f["captcha_kind"] == ["recaptcha"]           # old family names unchanged
    assert f["captcha_type"] == "recaptcha_v3" and f["captcha_effort"] == "press_send" and f["captcha_evidence"]


def crawl_site(pages):
    from leadbot.checker.site import crawl
    return crawl(fetch_site(pages), "https://acme.co.uk/", "acme.co.uk")


# ---------------------------------------------------------------- the forms lane's notes
def _info(url="https://acme.co.uk/contact"):
    return {"url": url, "title": "", "text": "", "links": [], "iframes": [], "scripts":
            ["https://www.google.com/recaptcha/api.js"], "cap_nodes": ["DIV g-recaptcha "], "inline_captcha": [], "forms": []}


def _form(fields=()):
    base = [{"i": 0, "tag": "input", "type": "text", "name": "your-name", "id": "", "ph": "", "ac": "", "label": "Name",
             "group": "", "value": "", "req": True, "vis": True, "hp": False, "note": "", "maxlen": None, "minlen": None,
             "pattern": "", "options": None},
            {"i": 1, "tag": "textarea", "type": "textarea", "name": "msg", "id": "", "ph": "", "ac": "",
             "label": "Message", "group": "", "value": "", "req": True, "vis": True, "hp": False, "note": "",
             "maxlen": None, "minlen": None, "pattern": "", "options": None}]
    return {"frame": 0, "index": 0, "id": "contact-form", "cls": "", "action": "/send", "text": "Name Message",
            "heading": "Contact us", "vis": True, "fields": base + list(fields), "has_textarea": True, "next_vis": False}


def test_inspect_notes_follow_the_per_form_verdict():
    from leadbot.forms.inspect import captcha_signals, classify
    ident = {"form_name": "Ray", "form_company": "ConstFix Ltd", "form_email": "x@example.test", "form_phone": "020 0000 0000"}
    info = _info()
    assert captcha_signals(info)                                     # old callers: page-wide (conservative)
    info["captcha_form"] = {"protected": False, "kind": "none", "elsewhere": ["reCAPTCHA belongs to the newsletter form"]}
    notes, _ = classify(info, _form(), ident)
    assert notes["captcha"] is False and notes["captcha_type"] == "none" and notes["captcha_elsewhere"]
    info["captcha_form"] = {"protected": True, "kind": "recaptcha_v2_checkbox", "effort": "tick", "ambiguous": False,
                            "evidence": ["reCAPTCHA tick box in the form"], "elsewhere": []}
    notes, _ = classify(info, _form(), ident)
    assert notes["captcha"] is True and notes["captcha_type"] == "recaptcha_v2_checkbox"
    assert notes["captcha_effort"] == "tick" and notes["captcha_signals"] == ["form:reCAPTCHA tick box in the form"]


# ---------------------------------------------------------------- the live DOM (forms lane)
def test_live_newsletter_captcha_is_not_ours(site, browser):  # noqa: F811
    from leadbot.forms import browser as B
    from leadbot.forms.inspect import pick_form
    page = B.new_page(browser)
    try:
        page.goto(f"{site}/captcha_newsletter.html", wait_until="domcontentloaded")
        info = B.analyse(page)
        form = pick_form(info["forms"])
        assert form and form["id"] == "contact-form"
        assert B.captcha_live(page)                       # the old page-wide check would skip this form...
        r = CAP.classify_live(page, form)
        assert r["protected"] is False and any("newsletter" in e for e in r["elsewhere"]), r
        assert CAP.live_signals(page, form) == []         # ...the per-form one lets the bot send it
        news = next(f for f in info["forms"] if f["id"] == "newsletter")
        assert CAP.classify_live(page, news)["protected"] is True
        page.goto(f"{site}/recaptcha.html", wait_until="domcontentloaded")
        info = B.analyse(page)
        form = pick_form(info["forms"])
        r = CAP.classify_live(page, form)
        assert r["protected"] and r["kind"] == "recaptcha_v2_checkbox"
        assert CAP.live_signals(page, form)
        page.goto(f"{site}/latecaptcha.html", wait_until="domcontentloaded")   # loads on first focus
        info = B.analyse(page)
        form = pick_form(info["forms"])
        assert CAP.live_signals(page, form) == []
        page.focus("#n")
        page.wait_for_timeout(300)
        assert CAP.live_signals(page, form), "a CAPTCHA that loads late still stops the bot"
    finally:
        B.close_page(page)


# ---------------------------------------------------------------- the audit CLI
def _cache(ctx, url, name):
    ctx.fetcher._cache_path(url).write_text(json.dumps(
        {"url": url, "final_url": url, "status": 200, "text": (FIX / name).read_text(), "blocked": False, "error": None}))


def _firm(ctx, name, status, channel, notes, page=None, reject=None):
    dom = name.lower().replace(" ", "") + ".co.uk"
    url = f"https://{dom}/contact"
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, score, form_url, is_corporate, "
                        "form_notes, reject_reason) VALUES (?,?,?,?,?,?,?,?,1,?,?)",
                        (name, dom, f"https://{dom}/", "test", status, channel, 5, url, json.dumps(notes), reject))
    if page:
        _cache(ctx, url, page)
    return fid


INSPECTED = {"has_form": True, "inspected": True, "usable": False, "form_kind": "general", "captcha": True}


def test_audit_read_only_then_apply(ctx, capsys):
    a = _firm(ctx, "Footer Box", "verified", "email", {**INSPECTED, "captcha_kind": ["recaptcha"],
              "captcha_signals": ["www.google.com/recaptcha/api.js"]}, "fp_sitewide_script_newsletter.html")
    b = _firm(ctx, "Cookie Only", "rejected", None, {**INSPECTED, "captcha_kind": ["recaptcha"]}, "fp_cookie_banner.html",
              reject=f"{AUD.REJECT_LIKE[:-1]}: recaptcha)")
    c = _firm(ctx, "Real Tick", "verified", "form", {**INSPECTED, "captcha_kind": ["recaptcha"]}, "v2_checkbox.html")
    d = _firm(ctx, "Late Loader", "verified", "form", {**INSPECTED, "captcha_signals": ["global:grecaptcha"]},
              "none_plain.html")
    e = _firm(ctx, "No Copy", "verified", "form", {**INSPECTED})
    before = {r["id"]: (r["status"], r["channel"], r["form_notes"]) for r in ctx.db.all("SELECT * FROM firms")}
    assert AUD.main([], ctx=ctx) == 0
    out = capsys.readouterr().out
    assert "read-only" in out and "FALSE CAPTCHA flags (the bot can send these itself): 2" in out, out
    assert "real CAPTCHA forms: 1" in out and "no cached copy: 1" in out and "left as they are: 1" in out
    # read-only: the four verified CAPTCHA-noted firms as their notes stand now (+1 rejected waiting for a re-check)
    assert "SUPPLY: CAPTCHA forms Ray could do today: 4 first-time + 0 rotation due = 4 of 250" in out, out
    assert "plus 1 rejected only for their CAPTCHA, waiting for a re-check" in out
    assert {r["id"]: (r["status"], r["channel"], r["form_notes"]) for r in ctx.db.all("SELECT * FROM firms")} == before

    assert AUD.main(["--apply"], ctx=ctx) == 0
    out = capsys.readouterr().out
    assert "APPLIED: 2 false flags cleared (1 now form leads, 1 back to the checker)" in out, out
    fa = ctx.db.one("SELECT * FROM firms WHERE id=?", (a,))
    na = json.loads(fa["form_notes"])
    assert fa["channel"] == "form" and na["captcha"] is False and na["usable"] is True and na["captcha_rechecked"]["why"]
    fb = ctx.db.one("SELECT * FROM firms WHERE id=?", (b,))
    assert fb["status"] == "found" and fb["reject_reason"] is None
    nc = json.loads(ctx.db.one("SELECT form_notes FROM firms WHERE id=?", (c,))["form_notes"])
    assert nc["captcha"] is True and nc["captcha_type"] == "recaptcha_v2_checkbox" and nc["captcha_effort"] == "tick"
    for fid in (d, e):
        assert ctx.db.one("SELECT form_notes FROM firms WHERE id=?", (fid,))["form_notes"] == before[fid][2]
    assert "3 first-time + 0 rotation due = 3 of 250" in out          # Footer Box is a bot form lead now
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='captcha_recheck'") == 3
    assert ctx.db.scalar("SELECT COUNT(*) FROM firms") == 5                  # nothing deleted


def test_supply_counts_first_time_and_rotation_due(ctx):
    s = AUD.assist_supply(ctx)
    assert s["total"] == 0 and s["short"] == 250
    _firm(ctx, "Fresh Captcha", "verified", "form", {**INSPECTED, "captcha_type": "recaptcha_v3"})
    s = AUD.assist_supply(ctx)
    assert s["first"] == 1 and s["by_effort"] == {"press_send": 1} and s["short"] == 249
    assert "the finder must find more" in AUD.supply_line(s)


# ---------------------------------------------------------------- the forms lane end to end
def test_lane_and_the_submit_patch(fctx, site, browser):  # noqa: F811
    """Inspection now passes a form whose page CAPTCHA is the newsletter's. The two late checks in submit.py are still
    page-wide until docs/patches/submit_captcha.patch is applied (agent 2 owns submit.py); then the bot fills it."""
    from leadbot.forms import submit as S
    from leadbot.forms import submit_due_forms
    from tests.test_forms import add_firm
    patched = "captcha as CAP" in Path(S.__file__).read_text()
    fid = add_firm(fctx, site, "captcha_newsletter.html")
    real = add_firm(fctx, site, "recaptcha.html", score=0.5)
    c = submit_due_forms(fctx, 5, browser=browser, sleep=lambda s: None)
    skips = {r["firm_id"]: json.loads(r["data"]) for r in fctx.db.all("SELECT firm_id, data FROM events WHERE type='form_skipped'")}
    assert skips[real]["captcha"] is True and skips[real]["where"] == "inspection"     # a real CAPTCHA: never filled
    if patched:
        assert c["dry_run"] == 1 and fid not in skips, (c, skips)
    else:
        assert skips[fid]["where"] == "after filling", skips[fid]                      # passed inspection (per form)


