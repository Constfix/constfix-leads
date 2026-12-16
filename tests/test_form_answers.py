"""Ray (15 Dec 17:34): 'asks for property address then put our office address; a required question we can't answer
> answer what u think using our data; who are you > put anything... make it relatable to us and answer, don't ignore'.
Required questions are answered from ConstFix's data; bank / tax / ID / password boxes never are."""
import json

import pytest

import leadbot.forms.submit as S
from leadbot.forms import answers as A
from leadbot.forms import submit_due_forms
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


def test_every_required_question_gets_a_relatable_answer(live, site, browser):
    fid = add_firm(live, site, "questions.html")
    Handler.posts.clear()
    assert _run(live, browser)["sent"] == 1
    p = dict(Handler.posts)["/submit"]
    assert p["who"] == "other"          # CONV1 (review S3): a role (Landlord / Tenant / Property owner) is never ours
    assert p["heard"] == "Online search"
    assert p["budget"] == "b1"                                      # the lowest range
    assert "viewing" not in p                    # BUG1: a viewing date makes it a booking form (test_bug1_booking)
    assert p["beds"] == "1" and p["ptype"] == "commercial"
    assert p["property_address"] == "71-75 Shelton Street, London WC2H 9JQ"
    assert (p["town"], p["postcode"]) == ("London", "WC2H 9JQ")
    assert (p["company"], p["job"], p["site"]) == ("ConstFix Ltd", "Manager", "constfix.co.uk")
    assert p["subject"] == S.SUBJECT and p["extra"] == "Repairs and maintenance contractor - London"
    assert not p.get("sortcode")                                    # an optional bank box stays empty
    ev = json.loads(live.db.one("SELECT data FROM events WHERE type='form_sent' AND firm_id=?", (fid,))["data"])
    got = {a["label"]: a["as"] for a in ev["auto_answered"]}
    assert got.get("I am a *") != "closest property option" and got["Your property address *"] == "our office address"
    assert got["Budget *"] == "not sure / lowest"
    assert got["How did you hear about us? *"] == "online search" and got["Postcode *"] == "our postcode"
    assert all(len(a["as"]) < 40 for a in ev["auto_answered"])     # kinds, never long values


def test_a_required_bank_box_still_skips_the_form(live, site, browser):
    fid = add_firm(live, site, "bankform.html")
    Handler.posts.clear()
    assert _run(live, browser)["skipped"] == 1 and not Handler.posts
    ev = json.loads(live.db.one("SELECT data FROM events WHERE type='form_skipped' AND firm_id=?", (fid,))["data"])
    assert "Bank sort code" in ev["reason"]
    notes = json.loads(live.db.scalar("SELECT form_notes FROM firms WHERE id=?", (fid,)))
    assert notes["blockers"] == ["bank_details"]


@pytest.mark.parametrize("opts,key,expect,how", [
    # CONV1 (review S3, 16 Dec - Ray 04:49: never a statement about us that isn't true): who we are gets only a true
    # answer; a bare role (Landlord, Managing agent, Tenant) never - with nothing true on offer, no answer
    (["Tenant", "Landlord", "Buyer"], "i am a", None, "none"),
    (["Tenant", "Buyer", "Something else"], "i am a", "Something else", "who"),
    (["Buyer", "Managing agent", "Landlord"], "you are", None, "none"),
    (["Tenant", "Buyer"], "i am a", None, "none"),
    # Ray 16 Dec 04:50: a reason / topic list takes the topic order (general, other, call back, contractors,
    # suppliers, partnership...); 04:49: a complaint is never picked - nothing fits, so nothing is chosen
    (["Sales", "Lettings", "Partnership"], "reason for enquiry", "Partnership", "topic"),
    (["Unsubscribe", "Complaint"], "reason", None, "none"),
    (["Friend", "Google", "Other"], "how did you hear about us", "Google", "heard"),
    (["£1,000+", "Under £250", "£250 - £1,000"], "budget", "Under £250", "budget"),
    (["Not sure", "£100k+"], "budget", "Not sure", "budget"),
    (["5+", "2", "1-2"], "number of units", "1-2", "count"),
    (["Next month", "ASAP", "In 3 months"], "when do you need it", "ASAP", "date"),
    (["Kent", "London", "Surrey"], "property location", "London", "location")])
def test_choice_rules(opts, key, expect, how):
    options = [{"v": "", "t": "Please choose"}] + [{"v": o, "t": o} for o in opts]
    assert A.choose(options, key) == (expect, how)


def test_text_answers():
    o = A.office()
    assert o["full"] == "71-75 Shelton Street, London WC2H 9JQ" and o["number"] == "71-75"
    assert A.text_value("address", {"type": "text", "maxlen": 20}) == "71-75 Shelton Street"
    assert A.text_value("postcode", {"type": "text", "maxlen": 7}) == "WC2H9JQ"
    assert A.text_value("date", {"type": "date"}) == A.next_working_day().isoformat()
    assert A.text_value("count", {"type": "number"}) == "1"
    assert A.text_value("other", {"type": "text", "maxlen": 30}) == "Repairs contractor, London"
    assert A.next_working_day(__import__("datetime").date(2026, 12, 18)).isoformat() == "2026-12-21"   # Fri -> Mon
    for label, cat in (("Sort code", "bank_details"), ("Your UTR", "tax_number"), ("Date of birth", "id_number"),
                       ("Password", "password"), ("Card number", "bank_details")):
        assert A.forbidden(label.lower()) == cat
    for label, kind in (("Property address", "address"), ("Address line 2", "address_line2"), ("Postcode", "postcode"),
                        ("House number", "house_number"), ("County", "county"), ("Number of flats", "count"),
                        ("Move-in date", "date"), ("Your budget", "budget")):
        assert A.text_kind(label.lower()) == kind, label


@pytest.mark.parametrize("label,captcha", [
    ("What is 3 + 4? *", True), ("quiz", True), ("Are you human?", True), ("Please enter the characters shown", True),
    ("Verification code", True), ("Security question: 2 plus 5", True), ("Anti-spam: what colour is grass?", True),
    ("Type the letters above", True), ("Property address *", False), ("Your budget", False),
    ("Number of units", False), ("How did you hear about us?", False), ("Message", False), ("Company", False)])
def test_captcha_question_boxes_are_never_answered(label, captcha):
    """A CAPTCHA / anti-spam question is never filled by the bot (not even with 'a line about us')."""
    assert A.is_captcha_box(label.lower()) is captcha
