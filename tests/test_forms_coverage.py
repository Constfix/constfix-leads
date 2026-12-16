"""Filling more of the no-CAPTCHA forms we find, honestly (Ray 15 Dec): wider field coverage, forms behind buttons,
multi-step forms, iframes, strict privacy-vs-marketing tick boxes, and which field types stop us."""
import json

import pytest

import leadbot.forms.submit as S
from leadbot.forms import submit_due_forms
from leadbot.forms.inspect import classify, phone_value, tick_kind
from tests.test_forms import Handler, _info, add_firm, browser, fctx, site  # noqa: F401  fixtures

IDENT = {"form_name": "Ray", "form_last_name": "Tsatiashvili", "form_company": "ConstFix Ltd",
         "form_email": "sales@constfix.co.uk", "form_phone": "020 3290 8568"}


@pytest.fixture
def live(fctx):
    fctx.settings.dry_run = False
    return fctx


def _run(ctx, browser):
    return submit_due_forms(ctx, 5, browser=browser, sleep=lambda s: None)


def _skip(ctx, fid):
    r = ctx.db.one("SELECT data FROM events WHERE type='form_skipped' AND firm_id=? ORDER BY id DESC LIMIT 1", (fid,))
    return json.loads(r["data"])["reason"] if r else None


def _blockers(ctx, fid):
    r = ctx.db.one("SELECT data FROM events WHERE type='form_field_blockers' AND firm_id=?", (fid,))
    return json.loads(r["data"])["fields"] if r else []


# ---------------------------------------------------------------- field coverage
def test_many_fields_filled_honestly(live, site, browser):
    fid = add_firm(live, site, "fields.html")
    c = _run(live, browser)
    assert c["sent"] == 1
    f = dict(Handler.posts)["/submit"]
    assert (f["first_name"], f["last_name"], f["company"]) == ("Ray", "Tsatiashvili", "ConstFix Ltd")
    assert f["site"] == "https://constfix.co.uk"                           # url box needs the https://
    assert f["phone"] == "+44 20 3290 8568"                                # format from placeholder + pattern
    assert f["email"] == f["email_confirm"] == "sales@constfix.co.uk"
    assert f["subject"] == "Repairs and maintenance contractor"
    assert f["heard"] == "se" and f["method"] == "email" and f["country"] == "GB" and f["who"] == "other"
    assert "best_time" not in f or not f["best_time"]                      # optional: left empty
    assert "8144" not in json.dumps(Handler.posts) and "info@" not in json.dumps(Handler.posts)


@pytest.mark.parametrize("field,expect", [
    ({"type": "tel", "ph": ""}, "020 3290 8568"),
    ({"type": "tel", "ph": "+44 7700 900123"}, "+44 20 3290 8568"),
    ({"type": "tel", "ph": "07700900123"}, "02032908568"),
    ({"type": "tel", "ph": "", "maxlen": 11}, "02032908568"),
    ({"type": "tel", "ph": "", "pattern": "[0-9]{11}"}, "02032908568"),
    ({"type": "tel", "ph": "", "pattern": "\\+44[0-9]{10}"}, "+442032908568"),
    ({"type": "number", "ph": ""}, "2032908568"),
    ({"type": "tel", "ph": "", "maxlen": 8}, None)])
def test_phone_formats(field, expect):
    assert phone_value(IDENT, {"maxlen": None, "minlen": None, "pattern": "", **field}) == expect


def _cls(fields):
    info, form = _info(fields)
    return classify(info, form, IDENT)


MSG = {"tag": "textarea", "type": "textarea", "label": "Message", "req": True}


@pytest.mark.parametrize("label,value,auto", [
    ("Your address *", "71-75 Shelton Street, London WC2H 9JQ", "address"), ("Postcode *", "WC2H 9JQ", "postcode"),
    ("Property address", "71-75 Shelton Street, London WC2H 9JQ", "address"), ("Street", "71-75 Shelton Street", "street"),
    ("Town", "London", "town"), ("Your budget", "Not sure - every job is quoted", "budget"),
    ("Number of properties", "1", "count"), ("Anything else we should know?", "Repairs and maintenance contractor - London",
                                             "other")])
def test_required_questions_get_our_answers(label, value, auto):
    """Ray (15 Dec 17:34): a required question is answered from our data, never a reason to skip the form."""
    notes, plan = _cls([MSG, {"label": label, "req": True}])
    assert notes["usable"] and not notes["blockers"], notes
    st = next(st for st in plan if st.get("label") == label)
    assert (st["value"], st["auto"]) == (value, auto)


@pytest.mark.parametrize("label,cat", [
    ("Date of birth", "id_number"), ("Sort code", "bank_details"), ("Account number", "bank_details"),
    ("UTR number", "tax_number"), ("VAT number", "tax_number"), ("Passport number", "id_number"),
    ("National Insurance number", "id_number")])
def test_bank_tax_id_boxes_are_never_filled(label, cat):
    notes, plan = _cls([MSG, {"label": label, "req": True}])
    assert cat in notes["blockers"] and notes["unfillable_required"] and not notes["usable"], notes
    assert not any(st.get("label") == label for st in plan)


def test_optional_unknowns_are_left_alone_and_required_kinds_answered():
    notes, plan = _cls([MSG, {"label": "Postcode", "req": False}, {"label": "How did you hear about us?", "req": False},
                        {"label": "Best time to call *", "req": True}, {"label": "Town / City *", "req": True},
                        {"label": "Country *", "req": True},
                        {"type": "date", "label": "Preferred date", "req": False}])
    assert notes["usable"] and not notes["blockers"], notes
    vals = {st["label"]: st.get("value") for st in plan if st["act"] == "fill"}
    assert vals["Best time to call *"] == "Any time" and vals["Town / City *"] == "London"
    assert vals["Country *"] == "United Kingdom"
    assert "Postcode" not in vals and "How did you hear about us?" not in vals


def test_kind_patterns_need_whole_words():
    from leadbot.forms.inspect import _kind
    assert _kind("preferred contact method") == "contact_method" and _kind("referred by") == "heard"


def test_full_name_box_gets_both_names_plain_name_stays_ray():
    _, plan = _cls([MSG, {"label": "Full name *", "req": True}, {"label": "Your name", "name": "n2", "req": True}])
    names = {st["label"]: st.get("value") for st in plan if st["act"] == "fill" and st["role"] == "name"}
    assert names == {"Full name *": "Ray Tsatiashvili", "Your name": None}       # None -> 'Ray' at fill time


def test_who_are_you_with_only_client_options_has_no_honest_answer(live, site, browser):
    """Landlord / Tenant / Buyer / Seller: none is true of ConstFix. Was (Ray 15 Dec): Landlord, the closest to a
    property-maintenance business. CONV1 (review S3; Ray 16 Dec 04:49, never a statement about us that isn't true):
    no answer - the required question can't be filled honestly, so the form is skipped and never pressed."""
    fid = add_firm(live, site, "who_unfit.html")
    Handler.posts.clear()
    assert _run(live, browser)["sent"] == 0 and not Handler.posts
    why = json.loads(live.db.scalar("SELECT data FROM events WHERE type='form_skipped' AND firm_id=?", (fid,)))["reason"]
    assert why.startswith("required fields we can't fill honestly: I am a"), why


def test_required_address_and_postcode_get_our_office(live, site, browser):
    fid = add_firm(live, site, "address.html")
    assert _run(live, browser)["sent"] == 1
    post = dict(Handler.posts)["/submit"]
    assert post["address"] == "71-75 Shelton Street, London WC2H 9JQ" and post["postcode"] == "WC2H 9JQ"
    auto = json.loads(live.db.one("SELECT data FROM events WHERE type='form_sent' AND firm_id=?", (fid,))["data"])
    assert auto["auto_answered"] == [{"label": "Address *", "as": "our office address"},
                                     {"label": "Postcode *", "as": "our postcode"}]


# ---------------------------------------------------------------- where the form is
def test_form_behind_a_contact_us_button(fctx, site, browser):
    fid = add_firm(fctx, site, "modal.html")
    assert submit_due_forms(fctx, 5, browser=browser)["dry_run"] == 1
    assert json.loads(fctx.db.scalar("SELECT form_notes FROM firms WHERE id=?", (fid,)))["has_form"]


def test_multi_step_form_is_filled_step_by_step(live, site, browser):
    fid = add_firm(live, site, "multistep.html")
    assert _run(live, browser)["sent"] == 1
    f = dict(Handler.posts)["/submit"]
    assert f["your-name"] == "Ray" and f["your-email"] == "sales@constfix.co.uk"
    assert f["company"] == "ConstFix Ltd" and "If you would rather not hear from us" in f["message"]
    assert json.loads(live.db.scalar("SELECT form_notes FROM firms WHERE id=?", (fid,)))["multi_step"]


def test_form_inside_a_same_origin_iframe(live, site, browser):
    add_firm(live, site, "iframe.html")
    assert _run(live, browser)["sent"] == 1
    assert dict(Handler.posts)["/submit"]["your-email"] == "sales@constfix.co.uk"


# ---------------------------------------------------------------- privacy vs marketing tick boxes
@pytest.mark.parametrize("text,kind", [
    ("I agree to the privacy policy", "privacy"),
    ("I have read and accept the Terms and Conditions", "privacy"),
    ("I consent to you storing and processing my data to respond to my enquiry", "privacy"),
    ("I consent to being contacted about my enquiry", "privacy"),
    ("I accept the privacy notice", "privacy"),
    ("Sign me up to the newsletter", "marketing"),
    ("I agree to the privacy policy and to receive marketing emails", "marketing"),
    ("Keep me updated with the latest properties", "marketing"),
    ("I would like to receive occasional news and offers", "marketing"),
    ("I am happy for my details to be shared with carefully selected third parties", "marketing"),
    ("Send me property alerts", "marketing"),
    ("I agree to be contacted about products and services", "marketing"),
    ("Tick to opt in to emails", "marketing"),
    ("I agree that you can contact me about my enquiry and send me occasional news", "marketing"),
    ("Yes, I would like to hear about upcoming events", "marketing"),
    ("I am over 18", "other"),
    ("I am a landlord", "other")])
def test_tick_box_classes_are_strict(text, kind):
    assert tick_kind(text) == kind


def test_privacy_tick_only_when_ray_allows_and_never_marketing(live, site, browser):
    from tests.test_forms import Override
    consents_cfg = live.limits
    live.limits = Override(consents_cfg, {("forms", "tick_required_consents"): False})   # before Ray's 23:53 yes
    fid = add_firm(live, site, "tickbox.html")
    assert _run(live, browser)["skipped"] == 1                                     # Ray hasn't decided: skip
    assert _skip(live, fid).startswith("needs privacy tick (Ray to decide)")
    assert "privacy_tick" in _blockers(live, fid)
    assert fid not in [r["id"] for r in S.pick_firms(live, 10)]                    # waits for Ray
    live.settings.allow_privacy_tickbox = True
    live.db.kv_set(f"form_try:{fid}", "2000-01-01")
    assert fid in [r["id"] for r in S.pick_firms(live, 10)]                        # back once ticking is allowed
    assert _run(live, browser)["sent"] == 1
    f = dict(Handler.posts)["/submit"]
    assert f["privacy"] == "yes" and "mkt" not in f                                # privacy ticked, marketing never
    mixed = add_firm(live, site, "mixedtick.html")
    assert _run(live, browser)["skipped"] == 1
    assert "marketing_tickbox" in _blockers(live, mixed)


# ---------------------------------------------------------------- what blocks volume
def test_run_reports_blockers_by_field_type(fctx, site, browser):
    for p in ("address.html", "who_unfit.html", "tickbox.html", "contact.html"):
        add_firm(fctx, site, p)
    submit_due_forms(fctx, 10, browser=browser)
    run = json.loads(fctx.db.one("SELECT data FROM events WHERE type='forms_run' ORDER BY id DESC")["data"])
    # address / postcode are answered (Ray 15 Dec); privacy and other required consent boxes are ticked since his
    # 23:53 yes (forms.tick_required_consents). A 'who are you' offering only roles that aren't ours (Landlord /
    # Tenant / Buyer / Seller) has no honest answer (CONV1, review S3): that one is blocked by its radio question
    assert run["blocked_by"] == {"radio": 1}
    assert run["dry_run"] == 3
