"""INV1 (15 Dec investigation, '91 confirmed forms, <3 auto-replies'): what a form send may be counted as, and boxes
in the format the site wants.

Live cases behind each test:
- crownlets4u.co.uk (Ray 01:28): phone typed as '020 3290 8568'; a jQuery-Validate 'number' rule put 'Please enter a
  valid number.' under the box as soon as we left it, blocked Send, and the proof said 'form unchanged'.
- featfactory.com #199: the Send BUTTON relabelled itself 'Thank you'; nothing was sent; we counted it as sent.
- aeonproperty.co.uk #150: 'Online enquiries are not available yet. No message has been sent.' counted as sent.
- dwelcroft / henderson / pegasus: a thank-you panel with no request seen at all.
- westbridgeblockmanagement.co.uk #31: the residents' form /contact?type=resident was used.
Nothing here gets past a site's checks: we only change the format of our own details."""
import json

import pytest

import leadbot.forms.submit as S
from leadbot.facts import OPT_OUT_LINE
from leadbot.forms import fieldfmt as F
from leadbot.forms import proof as P
from leadbot.forms import submit_due_forms
from tests.test_forms import BODY, Handler, add_firm, browser, fctx, site  # noqa: F401  fixtures


@pytest.fixture
def live(fctx, monkeypatch):
    fctx.settings.dry_run = False
    monkeypatch.setattr(S, "SUBMIT_BUDGET_S", 18)
    monkeypatch.setattr(S, "QUIET_GIVE_UP_S", 3.0)     # APP1 suite speed: local fixture sites answer within 1 s
    monkeypatch.setattr(S, "RESUBMIT_WAIT_S", 3.0)     # (live: 8 s each)
    monkeypatch.setattr(S, "PENDING_WAIT_S", 4, raising=False)
    return fctx


def _run(ctx, browser, n=5):
    return submit_due_forms(ctx, n, browser=browser, sleep=lambda s: None)


def _msg(ctx, fid):
    return ctx.db.one("SELECT * FROM messages WHERE firm_id=? ORDER BY id DESC", (fid,))


def _event(ctx, typ, fid):
    r = ctx.db.one("SELECT data FROM events WHERE type=? AND firm_id=? ORDER BY id DESC", (typ, fid))
    return json.loads(r["data"]) if r else None


def _posts(path="/submit"):
    return [d for p, d in Handler.posts if p == path]


# ---------------------------------------------------------------- boxes in the format the site wants
def test_jquery_validate_number_rule_shown_on_leaving_the_box_is_fixed_before_send(live, site, browser):
    fid = add_firm(live, site, "phone_jqv.html?when=blur", key="jqv_blur")
    assert _run(live, browser)["sent"] == 1
    posts = _posts()
    assert len(posts) == 1 and posts[0]["phone"] == "02032908568"           # one send, digits only
    ev = _event(live, "form_sent", fid)
    assert any("Please enter a valid number" in f and "phone as 02032908568" in f for f in ev["fixes"]), ev["fixes"]


def test_jquery_validate_number_rule_shown_only_on_send_gets_one_reformat_and_resend(live, site, browser):
    fid = add_firm(live, site, "phone_jqv.html?when=submit", key="jqv_submit")
    assert _run(live, browser)["sent"] == 1
    posts = _posts()
    assert len(posts) == 1 and posts[0]["phone"] == "02032908568"           # the blocked click sent nothing
    assert any("phone as 02032908568" in f for f in _event(live, "form_sent", fid)["fixes"])


def test_a_rule_none_of_our_formats_meets_is_reported_in_the_sites_own_words(live, site, browser):
    fid = add_firm(live, site, "phone_jqv.html?when=blur&rule=never", key="jqv_never")
    assert _run(live, browser)["failed"] == 1 and not _posts()
    m = _msg(live, fid)
    assert m["status"] == "failed"
    assert "the site said: Please enter a valid number. (Phone)" in m["blocked_reason"], m["blocked_reason"]
    assert "form is unchanged" not in m["blocked_reason"]


def test_a_digits_only_pattern_gets_digits_first_time(live, site, browser):
    fid = add_firm(live, site, "phone_digits.html", key="digits")
    assert _run(live, browser)["sent"] == 1
    assert _posts()[0]["phone"] == "02032908568"
    assert not any("phone as" in f for f in _event(live, "form_sent", fid)["fixes"])   # right first time


def test_an_intl_tel_input_box_gets_plus_44(live, site, browser):
    add_firm(live, site, "phone_iti.html", key="iti")
    assert _run(live, browser)["sent"] == 1
    assert _posts()[0]["phone"].replace(" ", "") == "+442032908568"


def test_a_postcode_with_a_pattern_goes_without_the_space(live, site, browser):
    add_firm(live, site, "postcode_pattern.html", key="pc")
    assert _run(live, browser)["sent"] == 1
    assert _posts()[0]["postcode"] == "WC2H9JQ"


@pytest.mark.parametrize("f,want", [
    ({"hint": "form-control required number"}, "02032908568"),          # jQuery Validate class rule
    ({"hint": "data-rule-digits=true"}, "02032908568"),
    ({"hint": "wpcf7-validates-as-number"}, "02032908568"),
    ({"inputmode": "numeric"}, "02032908568"),
    ({"pattern": "[0-9()#&+*-=.]+"}, "02032908568"),                    # Elementor's tel pattern: no spaces
    ({"hint": "iti"}, "+442032908568"),
    ({"ph": "+44 7700 900000"}, "+44 20 3290 8568"),
    ({"ph": "07700 900000"}, "020 3290 8568"),
    ({"type": "number"}, "2032908568"),
    ({}, "020 3290 8568")])
def test_phone_formats_from_the_boxs_hints(f, want):
    assert F.phone_candidates("020 3290 8568", f)[0] == want


def test_phone_error_words_point_to_digits():
    assert F.phone_candidates("020 3290 8568", {}, "Please enter a valid number.")[0] == "02032908568"
    assert F.phone_candidates("020 3290 8568", {}, "Numbers only please")[0] == "02032908568"


# ---------------------------------------------------------------- nothing is a success without evidence
@pytest.mark.parametrize("v,why", [("panel", "nothing was sent"), ("button", "nothing was sent"),
                                   ("notavail", "No message has been sent")])
def test_a_thank_you_with_nothing_sent_is_not_a_send(live, site, browser, v, why):
    fid = add_firm(live, site, f"fake_thanks.html?v={v}", key=f"fake_{v}")
    c = _run(live, browser)
    assert c["sent"] == 0 and c["sent_unconfirmed"] == 0, c
    m = _msg(live, fid)
    assert m["status"] == "failed" and why in m["blocked_reason"], m["blocked_reason"]
    assert m["proof_level"] == "failed"


def test_a_form_that_only_posts_to_a_plain_page_is_unknown_not_confirmed(live, site, browser):
    fid = add_firm(live, site, "static_post.html", key="static")
    c = _run(live, browser)
    assert c["sent"] == 0 and c["sent_unconfirmed"] == 1, c
    m = _msg(live, fid)
    assert m["proof_level"] == "unconfirmed" and "plain web page" in m["blocked_reason"], m["blocked_reason"]


def test_a_residents_form_named_in_the_address_is_swapped_for_the_general_one(live, site, browser):
    """westbridge #31: /contact?type=resident is the residents' version; the bot now uses the same page without the
    residents' query (the general contact form), never the residents' one."""
    fid = add_firm(live, site, "residents_query.html?type=resident", key="resq")
    _run(live, browser)
    m = _msg(live, fid)
    assert "type=resident" not in (m["mailbox"] or ""), m["mailbox"]
    notes = json.loads(live.db.scalar("SELECT form_notes FROM firms WHERE id=?", (fid,)))
    assert "type=resident" not in notes["form_url"]


# ---------------------------------------------------------------- the success words themselves
def test_a_denied_sentence_is_no_success():
    assert not P.new_success({"all": ""}, {"all": "Online enquiries are not available yet. No message has been sent."})
    assert P.new_success({"all": ""}, {"all": "Thank you, your message has been sent."})
    assert P.new_success({"all": ""}, {"all": "Thanks! We'll get back to you, no later than 2 days."})
    assert P.ERROR.search("Online enquiries are not available yet. No message has been sent.")


def test_our_own_no_thanks_never_counts_as_their_thank_you():
    page = f"Contact us. You wrote: {OPT_OUT_LINE}"
    assert P.new_success({"all": "Contact us."}, {"all": page})                  # without knowing our text: fooled
    assert not P.new_success({"all": "Contact us."}, {"all": page}, BODY)        # with it: not fooled
    assert P.new_success({"all": "Contact us."}, {"all": page + " Thank you for your enquiry."}, BODY)


# ---------------------------------------------------------------- every question answered (Ray 01:38-01:42)
def test_a_required_yes_no_question_made_of_tick_boxes_gets_the_true_answer(live, site, browser):
    """lordscover.co.uk: 'Are you an overseas landlord / owner?*' as two tick boxes with different names."""
    fid = add_firm(live, site, "lordscover.html", key="lords")
    assert _run(live, browser)["sent"] == 1
    p = _posts()[0]
    assert p.get("overseas_no") == "No" and "overseas_yes" not in p      # the true answer for ConstFix: No
    assert "signup" not in p                                              # the marketing box stays unticked


@pytest.mark.parametrize("w,field,want", [("", "interest", "lettings"), ("pills", "interest2", "property-management")])
def test_an_interest_choice_on_its_placeholder_is_answered_required_or_not(live, site, browser, w, field, want):
    """LREO / Expert Estate Agents: 'Please select an interest' with no 'required' attribute."""
    add_firm(live, site, "interest_select.html" + (f"?w={w}" if w else ""), key=f"interest_{w or 'select'}")
    assert _run(live, browser)["sent"] == 1
    p = _posts()[0]
    assert p.get(field) == want and "news" not in p


def test_a_box_labelled_web_gets_our_website(live, site, browser):
    """EXPAND STAYS: 'Web' left empty -> 'We could not submit your enquiry just now'."""
    add_firm(live, site, "website_box.html", key="web")
    assert _run(live, browser)["sent"] == 1
    assert _posts()[0]["web"] in ("constfix.co.uk", "https://constfix.co.uk")      # docs/MEMORY.md 'Web constfix.co.uk'


def test_an_app_that_never_took_our_typing_gets_it_typed_key_by_key_once(live, site, browser):
    """samsonhousing.org.uk: the page showed our details but the app's request didn't carry them."""
    fid = add_firm(live, site, "app_state.html", key="app")
    assert _run(live, browser)["sent"] == 1
    posts = _posts("/api/app")
    assert len(posts) == 2 and not posts[0]["user"]["email"]                     # first request: empty, refused
    assert posts[1]["user"]["email"] == "sales@constfix.co.uk"                   # second: our details, accepted
    assert any("typed them key by key" in f for f in _event(live, "form_sent", fid)["fixes"])


@pytest.mark.parametrize("opts,key,want", [
    (["Yes", "No"], "are you an overseas landlord / owner?", "No"),
    (["Yes", "No"], "are you a tenant?", "No"),
    (["Yes", "No"], "are you a business?", "Yes"),
    (["I'm interested in…", "Buying", "Selling", "Lettings"], "i'm interested in", "Lettings"),
    (["Please select", "Sales", "Property Management", "Other"], "department", "Property Management"),
    (["Newsletter", "Valuation", "Other"], "interest", "Other"),
    (["Landlord", "Tenant", "Other"], "i am a", "Other")])
def test_choice_answers(opts, key, want):
    from leadbot.forms import answers as A
    o = [{"v": t, "t": t} for t in opts]
    assert A.choose(o, key)[0] == want


# ---------------------------------------------------------------- old scripts that redirect (Quillo, Ray 01:44)
@pytest.mark.parametrize("v,status,level,why", [
    ("ok", "sent", "server", "form's own success page"),
    ("err", "failed", "failed", "error page"),
    ("home", "sent_unconfirmed", "unconfirmed", "left the form page")])
def test_an_old_scripts_redirect_is_read_against_the_forms_own_success_page(live, site, browser, v, status, level, why):
    fid = add_firm(live, site, f"legacy_{v}.html", key=f"legacy_{v}")
    c = _run(live, browser)
    assert c[status] == 1, c
    m = _msg(live, fid)
    assert m["proof_level"] == level, (m["proof_level"], m["blocked_reason"])
    assert why in (m["blocked_reason"] or _event(live, "form_sent", fid)["detail"]), m["blocked_reason"]
    assert len(_posts(f"/formmail?to={v}")) == 1                        # posted once, never retried


def test_send_me_a_copy_is_ticked_newsletter_never(live, site, browser):
    fid = add_firm(live, site, "copy_me.html", key="copyme")
    assert _run(live, browser)["sent"] == 1
    p = _posts()[0]
    assert p.get("copy") == "1" and "news" not in p


# ---------------------------------------------------------------- Ray 02:05 cases
@pytest.mark.parametrize("page", ["mailto.html", "mailto_ru.html"])
def test_a_mailto_form_is_never_pressed_and_goes_to_rays_list(live, site, browser, page):
    """mlpropertyconsulting.co.uk: 'Отправить по email' only opens the visitor's mail program."""
    fid = add_firm(live, site, page, key="mt_" + page.split(".")[0])
    c = _run(live, browser)
    assert c["failed"] == 0 and c["sent"] == 0 and not Handler.posts
    assert live.db.scalar("SELECT channel FROM firms WHERE id=?", (fid,)) == "ray"
    ev = _event(live, "form_skipped", fid)
    assert "only opens an email program" in ev["reason"]


def test_an_app_that_sends_nothing_until_typed_gets_typed_key_by_key(live, site, browser):
    """bank-bridge.co.uk: every box filled, no error, nothing sent - the app never took our values."""
    fid = add_firm(live, site, "app_state.html?mode=silent", key="app_silent")
    assert _run(live, browser)["sent"] == 1
    posts = _posts("/api/app")
    assert len(posts) == 1 and posts[0]["user"]["email"] == "sales@constfix.co.uk"
    assert any("typed our details key by key" in f for f in _event(live, "form_sent", fid)["fixes"])


def test_a_tenant_room_form_is_never_sent(live, site, browser):
    """brenroseproperty.co.uk: we gave a move-in date and 'Under 3 months' as if we wanted a room. Since BUG1 (16 Dec,
    'the bot must never book anything') a tenant's room / tenancy form is not filled at all."""
    fid = add_firm(live, site, "tenant_room.html", key="room")
    _run(live, browser)
    assert _posts() == []
    assert "never books" in (_event(live, "form_skipped", fid) or {}).get("reason", "")


def test_new_broken_mail_wordings():
    from leadbot.forms import unblock as U
    assert U.MAIL_BROKEN.search("Email sending is not configured")
    assert U.MAIL_BROKEN.search("PHPMailer Error: SMTP Error: Could not authenticate.")


@pytest.mark.parametrize("w", ["", "buttons"])
def test_a_choose_all_that_apply_group_gets_the_forms_own_neutral_option(live, site, browser, w):
    """Ray 02:20 (a fire-engineering firm): 'Choose what you need, or 'Advice required'. Choose all that apply' -
    styled tiles over hidden tick boxes (or aria-pressed buttons); none picked -> refused. Pick the form's own neutral
    option, never a trap box, and the 'left empty' note never names the trap box."""
    fid = add_firm(live, site, "fire_needs.html" + (f"?w={w}" if w else ""), key=f"fire_{w or 'tiles'}")
    res = _run(live, browser)
    assert res["sent"] == 1, res
    p = _posts()[0]
    if w:
        assert "advice" in (p.get("needs2") or "").split(","), p
    else:
        assert p.get("needs[]") == "advice", p
    assert not p.get("hp_check")
    evs = [e for e in live.db.all("SELECT data FROM events WHERE firm_id=?", (fid,))]
    assert not any("Leave this field empty" in (e["data"] or "") for e in evs)


def test_left_empty_never_lists_a_trap_box(monkeypatch):
    from leadbot.forms import unblock as U2
    monkeypatch.setattr(U2, "_empty", lambda page, form: [{"label": "Leave this field empty", "name": "hp_check"},
                                                         {"label": "Company", "name": "company"}])
    assert U2.left_empty(None, {}) == ["Company"]
    assert U2.with_empty("no confirmation", None, {}) == "no confirmation; left empty: Company"
