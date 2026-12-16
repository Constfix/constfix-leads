"""BUG2 (16 Dec): the biggest failure the bot caused itself - 'Send did nothing' / 'form is unchanged' /
'no confirmation' (28 of 116 attempts on 15 Dec 21:00-22:30). Live sample 15 Dec 21:00 - 16 Dec 00:45, each cause
reproduced on a local page:
  - a 'form' whose Send only opens the visitor's email program / WhatsApp (13 of ~45): stop at once, say so, route
    it like a mailto form found before the click - never pressed again, never reported as 'form unchanged'
  - their own 'Sorry, something went wrong...' missed (4): read, so it goes the honest 'their side' way
  - spam-trap boxes answered after their first error (5): never
  - 'Please select an interest' (6): a styled multiple select / a select just outside the <form> tag answered
Nothing here disguises the bot: no timing, no CAPTCHA, no browser changes - only reading the page right."""
import json

import pytest

import leadbot.forms.submit as S
from leadbot.forms import submit_due_forms
from leadbot.forms.proof import composer_of
from tests.test_forms import Handler, add_firm, browser, fctx, site  # noqa: F401  fixtures


@pytest.fixture
def live(fctx, monkeypatch):
    fctx.settings.dry_run = False
    monkeypatch.setattr(S, "SUBMIT_BUDGET_S", 18)
    monkeypatch.setattr(S, "QUIET_GIVE_UP_S", 3.0)     # APP1 suite speed: local fixture sites answer within 1 s
    monkeypatch.setattr(S, "RESUBMIT_WAIT_S", 3.0)     # (live: 8 s each)
    return fctx


def _run(ctx, browser):
    return submit_due_forms(ctx, 5, browser=browser, sleep=lambda s: None)


def _msg(ctx, fid):
    return ctx.db.one("SELECT * FROM messages WHERE firm_id=? ORDER BY id DESC", (fid,))


def _event(ctx, typ, fid):
    r = ctx.db.one("SELECT data FROM events WHERE type=? AND firm_id=? ORDER BY id DESC", (typ, fid))
    return json.loads(r["data"]) if r else None


def _posts(path):
    return [b for p, b in Handler.posts if p == path]


def test_composer_of_reads_only_app_links():
    assert composer_of("mailto:Hello@Firm.test?subject=x&body=y") == ("email", "hello@firm.test")
    assert composer_of("mailto:?body=x") == ("email", "")
    assert composer_of("https://wa.me/447000000000?text=x") == ("whatsapp", "")
    assert composer_of("https://api.whatsapp.com/send?phone=1") == ("whatsapp", "")
    assert composer_of("whatsapp://send?text=x") == ("whatsapp", "")
    assert composer_of("https://firm.test/whatsapp-us") is None and composer_of("https://firm.test/contact") is None


# ---------------------------------------------------------------- Send only opens an email program / WhatsApp
@pytest.mark.by_hand_off
@pytest.mark.parametrize("w,kind,shown", [("", "an email program", "their page opened a mailto: link"),
                                          ("open", "an email program", "their page opened a mailto: link"),
                                          ("say", "an email program", "their words: 'Your email app should open"),
                                          ("whatsapp", "WhatsApp", "their page opened WhatsApp")])
def test_a_send_that_only_opens_an_app_is_stopped_at_once_and_said_plainly(live, site, browser, w, kind, shown):
    """dreamsupportsolutions / crestgrovelennox (mailto via the page's script), window.open('mailto:'), a WhatsApp tab:
    before, 35-75 s of waiting, our details retyped, Send pressed again, then 'no confirmation and the form is
    unchanged' (our side) and the same again the next day."""
    fid = add_firm(live, site, "composer.html" + (f"?w={w}" if w else ""), key=f"comp_{w or 'loc'}")
    c = _run(live, browser)
    assert c["failed"] == 1 and c["sent"] == 0 and not Handler.posts
    m = _msg(live, fid)
    assert m["status"] == "failed" and m["sent_at"] is None                      # not a contact: nothing reached them
    assert m["blocked_reason"].startswith(f"not sent: their form only opens {kind}")
    assert "unchanged" not in m["blocked_reason"] and shown in m["blocked_reason"]     # what showed it, for Ray
    ev = _event(live, "form_failed", fid)
    assert not ev["fixes"] and ev["secs"] < 30                                  # no retype, no second press, no long wait
    firm = live.db.one("SELECT channel, form_notes FROM firms WHERE id=?", (fid,))
    notes = json.loads(firm["form_notes"])
    assert firm["channel"] == "none" and notes["mailto_form"] and notes["mailto"] and not notes["usable"]
    assert live.db.kv_get(f"form_retry:{fid}") == "0"                           # not tried again tomorrow
    if w == "":
        assert "nothing goes to their website" in ev["detail"]
    from leadbot.tools.failure_report import classify
    assert classify(m["blocked_reason"])[0] == "mailto"                  # 'their side' in Ray's report


@pytest.mark.by_hand_off
def test_a_send_button_that_says_whatsapp_is_never_pressed(live, site, browser):
    """nationalbuildingconsultants 'Send via WhatsApp', mcrosesolutions 'WhatsApp quote': pressing it would only hand
    our words to WhatsApp, never to them."""
    fid = add_firm(live, site, "composer.html?w=button", key="comp_btn")
    assert _run(live, browser)["failed"] == 1
    m = _msg(live, fid)
    assert m["blocked_reason"].startswith("not sent: their form only opens WhatsApp")
    assert "their Send button says 'Send via WhatsApp'" in m["blocked_reason"]
    assert _event(live, "form_failed", fid)["submitted"] is False


@pytest.mark.by_hand_off
def test_a_form_that_says_it_opens_a_draft_in_your_email_app_is_never_filled(live, site, browser):
    """tuxestates 'This opens a draft in your email app', anpfire 'open a prepared email in your mail app'."""
    fid = add_firm(live, site, "composer.html?w=note", key="comp_note")
    c = _run(live, browser)
    assert c["failed"] == 0 and c["sent"] == 0 and not Handler.posts
    assert live.db.scalar("SELECT COUNT(*) FROM messages WHERE firm_id=?", (fid,)) == 0
    assert "only opens an email program" in _event(live, "form_skipped", fid)["reason"]


# ---------------------------------------------------------------- their own failure words
@pytest.mark.by_hand_off
def test_their_something_went_wrong_is_read_not_called_form_unchanged(live, site, browser):
    """boxfreshliving / nesteggrentals / brenroseproperty: 'Sorry, something went wrong sending your enquiry. Please
    email us at ...' was missed -> 'no confirmation and the form is unchanged'. Now their own words decide: their
    mail/sending is broken (their side)."""
    fid = add_firm(live, site, "went_wrong.html", key="wrong")
    assert _run(live, browser)["failed"] == 1
    m = _msg(live, fid)
    assert "unchanged" not in m["blocked_reason"]
    assert m["blocked_reason"].startswith("their website's email is broken")
    assert "hello@wrong.test" in m["blocked_reason"]
    from leadbot.tools.failure_report import classify
    assert classify(m["blocked_reason"])[2] == "their"


# ---------------------------------------------------------------- spam traps
def test_spam_trap_boxes_stay_empty_when_their_error_asks_for_every_box(live, site, browser):
    """norvexproperty / noorfire / toplandlord ('Leave this field empty' got 'a line about us'), seekerestates
    (FormSubmit's '_honey'): after their first error every empty box was answered - the traps too."""
    fid = add_firm(live, site, "honeypot_retry.html", key="hpretry")
    assert _run(live, browser)["sent"] == 1
    p = _posts("/api/enquiry")[-1]
    assert p.get("postcode") == "WC2H 9JQ"                                      # the box they asked for: answered
    assert not p.get("trap_field") and not p.get("_honey")                       # the traps: never
    assert any("postcode" in f.lower() for f in _event(live, "form_sent", fid)["fixes"])


# ---------------------------------------------------------------- 'Please select an interest'
@pytest.mark.parametrize("w", ["", "outside"])
def test_an_interest_list_that_is_multiple_or_outside_the_form_tag_is_answered(live, site, browser, w):
    """regalestate / woodward / expertestateagents: still 'Please select an interest' with the single-select fix
    live - a styled multiple list (nothing picked, no placeholder option), or a select just after </form>."""
    add_firm(live, site, "interest_multi.html" + (f"?w={w}" if w else ""), key=f"intm_{w or 'multi'}")
    assert _run(live, browser)["sent"] == 1
    assert _posts("/submit")[-1].get("interest_copy") == "lettings"             # Ray's order: Lettings first


# ---------------------------------------------------------------- never sent twice
@pytest.mark.parametrize("w,status", [("", "sent"), ("nothanks", "sent_unconfirmed")])
def test_a_form_their_page_emptied_after_sending_is_never_refilled_and_resent(live, site, browser, w, status):
    """agrichards.co.uk (block manager, 15 Dec): 'Thank you! Form submitted successfully.', the form emptied, then
    'This field is required.' on the emptied boxes -> the bot refilled them and pressed Send again."""
    fid = add_firm(live, site, "reset_after_thanks.html" + (f"?w={w}" if w else ""), key=f"reset_{w or 'thanks'}")
    c = _run(live, browser)
    assert c[status] == 1 and c["failed"] == 0
    assert len(_posts("/api/silent")) == 1                                      # one send, never two
    m = _msg(live, fid)
    assert m["status"] == "sent" and m["sent_at"]
    assert m["proof_level"] == ("page" if w == "" else "unconfirmed")


# ---------------------------------------------------------------- Ray 05:02: the whole form empty at Send
@pytest.mark.parametrize("w", ["", "clone"])
def test_the_form_we_fill_is_the_showing_one_whose_send_we_press(live, site, browser, w):
    """remlimited.com (Ray 16 Dec 05:02): a hidden twin of the form first on the page (mobile / desktop copies, a
    modal copy their script makes when a box is focused): our answers go into the copy that is SHOWING, and Send is
    pressed on that same copy."""
    fid = add_firm(live, site, "twin_forms.html" + (f"?w={w}" if w else ""), key=f"twin_{w or 'static'}")
    assert _run(live, browser)["sent"] == 1
    p = _posts("/submit")
    assert len(p) == 1 and p[0]["copy"] == "desktop"
    assert p[0]["name"] and p[0]["email"] == "sales@constfix.co.uk" and p[0]["message"].startswith("Hello")
    if w == "clone":
        assert any("copied our form" in f for f in _event(live, "form_sent", fid)["fixes"])


def test_answers_their_page_wipes_are_typed_again_key_by_key_before_send(live, site, browser):
    """remlimited.com: 'browser validation stopped the form: Your Name ('Please fill out this field.'), Email
    Address...' with every box empty - their script keeps its own copy of the answers from key presses and redraws the
    boxes from it. Read again right before Send, typed once more key by key, then sent with our answers."""
    fid = add_firm(live, site, "rerender.html?w=keyup", key="wipe_keyup")
    assert _run(live, browser)["sent"] == 1
    p = _posts("/submit")[-1]
    assert p["name"] and p["email"] == "sales@constfix.co.uk" and p["message"].startswith("Hello")
    assert any("typed again key by key" in f for f in _event(live, "form_sent", fid)["fixes"])


def test_a_page_that_keeps_emptying_our_answers_is_never_sent_empty(live, site, browser):
    """If their page empties the boxes even after key-by-key typing: stop with a clear reason, Send never pressed."""
    fid = add_firm(live, site, "rerender.html?w=always", key="wipe_always")
    assert _run(live, browser)["failed"] == 1
    assert not _posts("/submit")
    m = _msg(live, fid)
    assert m["blocked_reason"].startswith("not sent: their page kept emptying our answers before Send (Your Name")
    assert _event(live, "form_failed", fid)["submitted"] is False
    from leadbot.tools.failure_report import classify
    assert classify(m["blocked_reason"])[0] == "answers_wiped"


# ---------------------------------------------------------------- the normal no-form route (lead decision 16 Dec)
def _good_contact(ctx, fid, email):
    ctx.db.insert("INSERT INTO contacts(firm_id, email, is_generic, source_url, source_kind, published_on_own_site, "
                  "mx_ok, verify_status) VALUES (?,?,?,?,?,?,?,?)",
                  (fid, email, 1, "http://x.test/contact", "own_site", 1, 1, "good"))


@pytest.mark.by_hand_off
@pytest.mark.parametrize("w,where", [("", "at Send"), ("note", "before filling")])
def test_an_email_app_form_goes_the_normal_no_form_route_to_email(live, site, browser, w, where):
    """Ray 04:04 (lead's decision for BUG2): a mailto-only form takes the normal no-form route - email when the address
    passes the checks (the email lane's own limits apply) - whether it is found before filling or at Send."""
    fid = add_firm(live, site, "composer.html" + (f"?w={w}" if w else ""), key=f"cmail{w or 'send'}")
    _good_contact(live, fid, f"info@cmail{w or 'send'}.test")
    _run(live, browser)
    assert not Handler.posts
    assert live.db.scalar("SELECT channel FROM firms WHERE id=?", (fid,)) == "email"
    assert live.db.scalar("SELECT status FROM firms WHERE id=?", (fid,)) == "verified"     # not counted as contacted
    assert _event(live, "form_mailto_to_email", fid)["address"] == "info@…"
    if where == "at Send":
        assert "moved to the email lane" in _msg(live, fid)["blocked_reason"]


@pytest.mark.by_hand_off
def test_an_email_app_form_with_no_usable_address_gets_no_channel(live, site, browser):
    fid = add_firm(live, site, "composer.html", key="cmailbad")
    live.db.insert("INSERT INTO contacts(firm_id, email, is_generic, source_url, source_kind, published_on_own_site, "
                   "mx_ok, verify_status) VALUES (?,?,?,?,?,?,?,?)",
                   (fid, "info@cmailbad.test", 1, "http://x.test/contact", "own_site", 1, 0, "bad"))   # no MX, bad
    _run(live, browser)
    assert live.db.scalar("SELECT channel FROM firms WHERE id=?", (fid,)) == "none"
    assert _event(live, "form_mailto_to_email", fid) is None


# ---------------------------------------------------------------- a length limit written in words (task 2)
@pytest.mark.parametrize("w", ["label", "after"])
def test_a_length_limit_in_words_gets_our_whole_sentence_shorter_message(live, site, browser, w):
    """perfectstaymanagement 'Message | Max 120 characters': our full message went in and their script refused it.
    A limit in the label, or named by their error after Send, now counts like maxlength: the shorter version
    (whole sentences, the ask / who we are / opt-out / name kept) goes, and the record says exactly what went."""
    fid = add_firm(live, site, f"length_limit.html?w={w}", key=f"len{w}")
    assert _run(live, browser)["sent"] == 1
    p = _posts("/submit")[-1]
    assert len(p["message"].replace("\r\n", "\n")) <= 300
    assert "Could we be added to your approved contractor list?" in p["message"]
    assert "rather not hear from us" in p["message"] and "I saw on your website" not in p["message"]
    m = _msg(live, fid)
    assert m["body"].replace("\r\n", "\n") == p["message"].replace("\r\n", "\n")      # the record = what went
    if w == "after":
        ev = _event(live, "form_message_shortened", fid)
        assert ev["after_their_error"] and ev["limit"] == 300
        assert any("300-character limit" in f for f in _event(live, "form_sent", fid)["fixes"])


def test_a_box_too_small_for_any_honest_message_is_never_pressed(live, site, browser):
    fid = add_firm(live, site, "length_limit.html?w=small", key="lensmall")
    _run(live, browser)
    assert not _posts("/submit")
    assert "message box too small (max 120 characters)" in (_event(live, "form_skipped", fid) or {}).get("reason", "")


# ---------------------------------------------------------------- Contact Form 7 names the box (task 3)
class CF7Handler(Handler):
    """Contact Form 7's REST feedback, as live: 'validation_failed' with invalid_fields naming each box."""
    def do_POST(self):
        if not self.path.startswith("/wp-json/contact-form-7/v1/contact-forms/9/feedback"):
            return super().do_POST()
        from urllib.parse import parse_qs
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        data = {k: v[0] for k, v in parse_qs(raw).items()}
        Handler.posts.append(("/cf7", data))
        bad = []
        if "postcode" in self.path:
            bad.append({"field": "your-postcode", "message": "Please enter a postcode in our area.", "idref": None})
        if bad:
            body = {"status": "validation_failed", "message": "One or more fields have an error. Please check and try again.",
                    "invalid_fields": bad, "into": "#wpcf7-f9-o1"}
        else:
            body = {"status": "mail_sent", "message": "Thank you for your message. It has been sent.", "into": "#wpcf7-f9-o1"}
        return self._send(200, json.dumps(body), "application/json")


@pytest.fixture(scope="module")
def cf7site():
    import threading
    from http.server import ThreadingHTTPServer
    srv = ThreadingHTTPServer(("127.0.0.1", 0), CF7Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_cf7_tip_under_a_tick_box_group_is_read(cf7site, browser):
    """nriglobalservices: CF7's 'Please fill out this field.' sits in the tick-box group's wrap, several levels above
    the box - before, no box was flagged, so the next try had nothing to answer and the reason named nothing."""
    from leadbot.forms import browser as B
    from leadbot.forms import fieldfmt as F
    page = B.new_page(browser)
    try:
        page.goto(f"{cf7site}/cf7_fields.html?w=tick")
        form = B.analyse(page)["forms"][0]
        page.evaluate("() => { const w = document.querySelector('[data-name=\"checkbox-354\"]');"
                      " const t = document.createElement('span'); t.className = 'wpcf7-not-valid-tip';"
                      " t.textContent = 'Please fill out this field.'; w.appendChild(t); }")
        errs = F.field_errors(page, form)
        assert any(e["type"] == "checkbox" and e["words"] == "Please fill out this field." for e in errs), errs
    finally:
        B.close_page(page)


def test_cf7_rest_answer_names_each_box():
    from leadbot.forms.proof import classify_response
    body = json.dumps({"status": "validation_failed", "message": "One or more fields have an error.",
                       "invalid_fields": [{"into": "span.wpcf7-form-control-wrap.your-phone",
                                           "message": "The telephone number is invalid."}]})
    r = classify_response("https://x.test/wp-json/contact-form-7/v1/contact-forms/5/feedback", "POST", 200,
                          "application/json", body, page_host="x.test")
    assert r["verdict"] == "reject" and r["fields"][0] == {"field": "your-phone", "message": "The telephone number is invalid."}
    assert "your-phone 'The telephone number is invalid.'" in r["note"]


def test_cf7_refusal_names_the_box_and_their_words(live, cf7site, browser):
    """avanton: CF7 refused a box we can't answer differently - the reason says which box and what CF7 said."""
    fid = add_firm(live, cf7site, "cf7_fields.html?w=postcode", key="cfpostcode")
    assert _run(live, browser)["failed"] == 1
    why = _msg(live, fid)["blocked_reason"]
    assert "Contact Form 7" in why and "Please enter a postcode in our area." in why and "Postcode" in why


# ---------------------------------------------------------------- required questions still unanswered (task 4)
@pytest.mark.parametrize("w,field,want", [("sector", "sector", None), ("wix", "survey", None), ("tiles", None, None)])
def test_a_required_question_that_shows_late_snaps_back_or_is_tiles_gets_answered(live, site, browser, w, field, want):
    """wfs.uk.com 'Which sector are you in?' (shown after the first answer, behind a styled list), fernbuildingsurveyors
    (Wix 'Survey Type' snapping back), noorfire (tiles + "Choose what you need, or 'Advice required'.")."""
    fid = add_firm(live, site, f"late_choices.html?w={w}", key=f"late{w}")
    c = _run(live, browser)
    assert c["sent"] == 1, (c, _msg(live, fid)["blocked_reason"])
    p = _posts("/submit")[-1]
    if field:
        assert p.get(field), p
    else:
        assert any(k.startswith("svc") for k in p), p


@pytest.mark.by_hand_off
def test_a_mailto_form_with_no_stored_address_keeps_the_address_it_opens_and_goes_to_email(live, site, browser,
                                                                                            monkeypatch):
    """Live 16 Dec: pulat / protecfiresafety / gatetosolutions stayed on 'none' - their mailto form named an address,
    but the firm had no stored contact. The address the form opens (form action mailto:, on the firm's own domain) is
    published on their own page: kept as a contact, then the normal checks decide (email lane when it passes)."""
    from leadbot.checker import apis
    monkeypatch.setattr(apis, "mx_lookup", lambda d: True)               # their domain takes mail (no DNS in tests)
    fid = add_firm(live, site, "mailto.html", key="mailto")              # action="mailto:info@mailto.test"
    _run(live, browser)
    assert not Handler.posts
    c = live.db.one("SELECT * FROM contacts WHERE firm_id=?", (fid,))
    assert c is not None and c["email"] == "info@mailto.test" and c["published_on_own_site"] == 1   # old: no contact
    assert live.db.scalar("SELECT channel FROM firms WHERE id=?", (fid,)) == "email"
    assert _event(live, "form_mailto_to_email", fid)["address"] == "info@…"


@pytest.mark.by_hand_off
def test_a_mailto_form_to_another_firms_address_is_never_kept(live, site, browser):
    fid = add_firm(live, site, "mailto.html", key="otherfirm")           # opens info@mailto.test: not its domain
    _run(live, browser)
    assert live.db.one("SELECT 1 FROM contacts WHERE firm_id=?", (fid,)) is None
    assert live.db.scalar("SELECT channel FROM firms WHERE id=?", (fid,)) == "none"


def test_mailto_address_reading():
    from leadbot.forms.inspect import _mailto_address
    assert _mailto_address("mailto:Info@Firm.co.uk?subject=Hi") == "info@firm.co.uk"
    assert _mailto_address("MAILTO:a%40b.co.uk") == "a@b.co.uk"
    assert _mailto_address("/send.php") == "" and _mailto_address(None) == "" and _mailto_address("mailto:") == ""


@pytest.mark.by_hand_off
@pytest.mark.parametrize("mx,age,channel", [(True, "-2 days", "email"), (False, "-2 days", "none"),
                                            (True, "-1 hours", "none")])
def test_a_stale_no_mail_server_answer_is_looked_up_once_more(live, site, browser, monkeypatch, mx, age, channel):
    """crestgrovelennox (live 16 Dec): info@ stored with mx_ok=0 stopped the mailto route for good. Older than a day:
    one fresh MX lookup (DNS only) before the address checks decide; a fresh answer stands."""
    from leadbot.checker import apis
    calls = []
    monkeypatch.setattr(apis, "mx_lookup", lambda d: calls.append(d) or mx)
    key = f"stalemx{int(mx)}{age[1]}"
    fid = add_firm(live, site, "composer.html?w=note", key=key)
    live.db.insert("INSERT INTO contacts(firm_id, email, is_generic, source_url, source_kind, published_on_own_site, "
                   "mx_ok, verify_status, created_at, seen_at) VALUES (?,?,1,'http://x.test/c','own_site',1,0,'good',"
                   "datetime('now', ?), datetime('now'))", (fid, f"info@{key}.test", age))
    _run(live, browser)
    assert live.db.scalar("SELECT channel FROM firms WHERE id=?", (fid,)) == channel
    assert calls == ([f"{key}.test"] if age == "-2 days" else [])


@pytest.mark.parametrize("mx,after", [(True, 1), (None, 0), (False, 0)])
def test_the_stale_mx_lookup_runs_once_a_day_per_domain(fctx, monkeypatch, mx, after):
    from leadbot.checker import apis
    calls = []
    monkeypatch.setattr(apis, "mx_lookup", lambda d: calls.append(d) or mx)
    fid = fctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel) VALUES "
                         "('Once Ltd', 'once.test', 'http://once.test', 'test', 'verified', 'none')")
    for box in ("info", "office"):                                     # two addresses, one domain: one lookup
        fctx.db.insert("INSERT INTO contacts(firm_id, email, is_generic, source_url, source_kind, mx_ok, created_at) "
                       "VALUES (?,?,1,'http://once.test/c','own_site',0,datetime('now','-3 days'))",
                       (fid, f"{box}@once.test"))
    S._refresh_stale_mx(fctx, fid)
    S._refresh_stale_mx(fctx, fid)                                      # same day again: the stored answer stands
    assert calls == ["once.test"]
    assert fctx.db.scalar("SELECT MIN(mx_ok) FROM contacts WHERE firm_id=?", (fid,)) == after
    assert fctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='mx_refreshed' AND firm_id=?", (fid,)) == 1
