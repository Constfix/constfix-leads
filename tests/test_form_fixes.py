"""Live 'form unchanged' / 'validation' failures (15 Dec): Wix-style greyed-out Send buttons, a JS 'Send' button
outside the form, page-wide ASP.NET forms with a search button first, phone-format and privacy checks done by the
site's script, required selects hidden behind styled dropdowns, a CAPTCHA that refuses the send, and honest reasons
for what can't be fixed."""
import json

import pytest

import leadbot.forms.submit as S
from leadbot.forms import submit_due_forms
from leadbot.forms import unblock as U
from tests.test_forms import Handler, add_firm, browser, fctx, site  # noqa: F401  fixtures


@pytest.fixture
def live(fctx, monkeypatch):
    fctx.settings.dry_run = False
    monkeypatch.setattr(S, "SUBMIT_BUDGET_S", 18)            # 3 s for a result, no extra wait (fast tests)
    monkeypatch.setattr(S, "QUIET_GIVE_UP_S", 3.0)     # APP1 suite speed: local fixture sites answer within 1 s
    monkeypatch.setattr(S, "RESUBMIT_WAIT_S", 3.0)     # (live: 8 s each)
    return fctx


def _run(ctx, browser):
    return submit_due_forms(ctx, 5, browser=browser, sleep=lambda s: None)


def _msg(ctx, fid):
    return ctx.db.one("SELECT * FROM messages WHERE firm_id=? ORDER BY id DESC LIMIT 1", (fid,))


def _ev(ctx, fid, typ):
    r = ctx.db.one("SELECT data FROM events WHERE type=? AND firm_id=? ORDER BY id DESC LIMIT 1", (typ, fid))
    return json.loads(r["data"]) if r else None


def _posted():
    return [d for path, d in Handler.posts if path in ("/api/enquiry", "/submit")]


def test_wix_style_button_waits_for_blur_events(live, site, browser):
    fid = add_firm(live, site, "fixes.html?p=wix_blur", key="fx_blur")
    Handler.posts.clear()
    assert _run(live, browser)["sent"] == 1
    assert _msg(live, fid)["status"] == "sent" and len(_posted()) == 1


def test_wix_style_phone_check_gets_our_number_in_digits(live, site, browser):
    fid = add_firm(live, site, "fixes.html?p=wix_phone", key="fx_phone")
    Handler.posts.clear()
    assert _run(live, browser)["sent"] == 1
    assert _posted()[0]["phone"] == "02032908568"
    assert any("phone as 02032908568" in x for x in _ev(live, fid, "form_sent")["fixes"])


def test_send_button_that_stays_grey_is_never_clicked(live, site, browser):
    fid = add_firm(live, site, "fixes.html?p=wix_never", key="fx_never")
    Handler.posts.clear()
    c = _run(live, browser)
    assert c["failed"] == 1 and not _posted()
    m = _msg(live, fid)
    assert m["status"] == "failed" and m["sent_at"] is None
    assert m["blocked_reason"].startswith("the Send button stayed greyed out – their form didn't accept our entries")
    assert live.db.kv_get("forms_last_submit_ts") is None             # no click: no pacing, nothing counted
    assert S.done_today(live) == 0
    assert _ev(live, fid, "form_failed")["submitted"] is False


def test_js_send_button_outside_the_form(live, site, browser):
    fid = add_firm(live, site, "fixes.html?p=js_button", key="fx_js")
    Handler.posts.clear()
    assert _run(live, browser)["sent"] == 1
    assert len(_posted()) == 1 and _ev(live, fid, "form_sent")["send_button"]["text"] == "Send enquiry"


def test_page_wide_aspnet_form_presses_send_not_the_search_button(live, site, browser):
    fid = add_firm(live, site, "fixes.html?p=aspnet", key="fx_asp")
    Handler.posts.clear()
    assert _run(live, browser)["sent"] == 1
    post = dict(Handler.posts)["/submit"]
    assert "ctl00$btnGo" not in post and post["message"]
    assert _ev(live, fid, "form_sent")["send_button"]["text"] == "Send message"


def test_validator_wanting_a_postal_address_gets_our_office_on_the_retry(live, site, browser):
    """'All fields are required' (ASP.NET validators, the box isn't marked required): Ray 15 Dec - answer it."""
    fid = add_firm(live, site, "fixes.html?p=aspnet_validators", key="fx_addr")
    Handler.posts.clear()
    assert _run(live, browser)["sent"] == 1
    assert dict(Handler.posts)["/submit"]["ctl00$txtAddress"] == "71-75 Shelton Street, London WC2H 9JQ"
    ev = _ev(live, fid, "form_sent")
    assert any("answered: Address" in x for x in ev["fixes"]) and \
        {"label": "Address", "as": "our office address"} in ev["auto_answered"]


def test_phone_rejected_by_the_sites_script_is_retried_in_digits(live, site, browser):
    fid = add_firm(live, site, "fixes.html?p=phone_js", key="fx_pjs")
    Handler.posts.clear()
    assert _run(live, browser)["sent"] == 1
    assert len(_posted()) == 1 and _posted()[0]["phone"] == "02032908568"     # nothing went the first time
    fixes = _ev(live, fid, "form_sent")["fixes"]
    assert any("Please enter a valid phone number" in x and "phone as 02032908568" in x for x in fixes), fixes


def test_privacy_box_the_script_insists_on(live, site, browser):
    live.settings.allow_privacy_tickbox = True
    fid = add_firm(live, site, "fixes.html?p=consent_js", key="fx_pv")
    Handler.posts.clear()
    assert _run(live, browser)["sent"] == 1
    assert _posted()[0]["privacy"] == "on"
    # Ray 16 Dec 04:33: a privacy ACCEPTANCE box is ticked up front even when the page doesn't mark it required, so
    # it goes the first time (no refusal, no after-the-error fix) and the tick is logged as an auto answer
    assert len(_posted()) == 1
    ev = _ev(live, fid, "form_sent")
    assert any(a["as"] == "ticked (privacy / terms box)" and "privacy policy" in a["label"]
               for a in ev["auto_answered"]), ev


def test_privacy_box_without_ray_saying_yes_fails_with_the_sites_words(live, site, browser):
    from tests.test_forms import Override
    live.settings.allow_privacy_tickbox = None
    live.limits = Override(live.limits, {("forms", "tick_required_consents"): False})   # before Ray's 23:53 yes
    fid = add_firm(live, site, "fixes.html?p=consent_js", key="fx_pv2")
    Handler.posts.clear()
    assert _run(live, browser)["failed"] == 1 and not _posted()
    assert _msg(live, fid)["blocked_reason"] == "error or validation message: 'Please accept the privacy policy'"


def test_required_select_hidden_behind_a_styled_dropdown(live, site, browser):
    Handler.posts.clear()
    add_firm(live, site, "fixes.html?p=hidden_select", key="fx_sel")
    assert _run(live, browser)["sent"] == 1
    assert dict(Handler.posts)["/submit"]["status"] == "other"                   # never 'Landlord'


def test_a_human_check_shown_only_after_send_goes_to_rays_queue(live, site, browser):
    """Ray 01:40-02:10: 'Verification Please confirm you're human.' after Send (Lornik, McQueen, Ledra, Yoirei,
    Michael Sevilla, STJ): Ray's CAPTCHA queue, never a blind retry, never counted as the bot's own failure."""
    from leadbot.proof_words import side
    fid = add_firm(live, site, "fixes.html?p=human_after", key="fx_human")
    _run(live, browser)
    m = _msg(live, fid)
    assert m["blocked_reason"].startswith("CAPTCHA refused") and m["sent_at"] is None, m["blocked_reason"]
    assert live.db.scalar("SELECT channel FROM firms WHERE id=?", (fid,)) == "assist"
    assert side(m["blocked_reason"]) == "theirs"


def test_captcha_that_refuses_the_send_moves_the_firm_to_rays_queue(live, site, browser):
    fid = add_firm(live, site, "fixes.html?p=verify_failed", key="fx_cap")
    c = _run(live, browser)
    assert c["failed"] == 1
    m = _msg(live, fid)
    assert m["blocked_reason"] == "CAPTCHA refused: 'reCAPTCHA verification failed'" and m["sent_at"] is None
    f = live.db.one("SELECT channel, form_notes FROM firms WHERE id=?", (fid,))
    notes = json.loads(f["form_notes"])
    assert notes["captcha"] is True and notes["captcha_refused"].startswith("CAPTCHA refused")
    assert f["channel"] == "assist"                                              # Ray's CAPTCHA queue
    assert _ev(live, fid, "form_captcha_refused")["channel"] == "assist"
    assert live.db.kv_get(f"form_retry:{fid}") == "0"                            # no blind retry


def test_button_that_greys_out_after_the_click_and_nothing_happens(live, site, browser):
    fid = add_firm(live, site, "fixes.html?p=grey_after", key="fx_grey")
    assert _run(live, browser)["failed"] == 1
    # nothing left the browser: their page held it back (said plainly, not 'unchanged')
    assert _msg(live, fid)["blocked_reason"] == ("their page never sent it: the Send button went grey and stayed grey, "
                                                 "and nothing was sent to their site (a check on their side held it "
                                                 "back)")


def test_message_minimum_longer_than_ours_fails_honestly(live, site, browser):
    fid = add_firm(live, site, "fixes.html?p=minlength", key="fx_min")
    Handler.posts.clear()
    assert _run(live, browser)["failed"] == 1 and not _posted()
    why = _msg(live, fid)["blocked_reason"]
    assert why.startswith("browser validation stopped the form: Message"), why


def test_words():
    assert U.CAPTCHA_ERR.search("reCAPTCHA verification failed")
    assert U.CAPTCHA_ERR.search("Please complete the captcha")
    assert U.CAPTCHA_ERR.search("Are you a robot?")
    assert not U.CAPTCHA_ERR.search("This site is protected by reCAPTCHA and the Google Privacy Policy")
    assert not U.CAPTCHA_ERR.search("Thank you, your message was sent")
    assert U.phone_formats("020 3290 8568") == ["020 3290 8568", "02032908568", "+44 20 3290 8568", "+442032908568"]
    before = {"all": "Contact us Send", "near": "Send"}
    after = {"all": "Contact us Send reCAPTCHA verification failed", "near": "Send | reCAPTCHA verification failed",
             "added": "reCAPTCHA verification failed"}
    assert U.new_captcha_refusal(before, after) == "reCAPTCHA verification failed"
    assert U.new_captcha_refusal(before, before) is None
