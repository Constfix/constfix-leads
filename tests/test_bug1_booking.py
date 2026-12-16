"""BUG1 next (coordinator 16 Dec): THE BOT MUST NEVER BOOK ANYTHING. Live 15-16 Dec:
- #327 defoelettings.com: the '17:00' time-slot button was pressed as Send (27 buttons in the form); their system
  booked a valuation at our address for Wed 16 Dec 17:00 and emailed sales@ 'Valuation confirmed'
- #509 hillsconsortium 'Request a free viewing', #210 eatonpremier 'VALUATION TYPE', #468 prestigesharedliving a stay
  (Arrive / Leave / Guests), #595 robteeservices a clean ('Preferred Time'), #413 gpeersproperty a cash offer for our
  address, #469 nationwidevehicleclaims a vehicle claim, #517 sofinityliving a tenant's room, #528 toplandlord /
  #171 acmmeridianproperty a landlord's instruction
A form that books or requests something real is never filled or pressed: the site's general enquiry form is used,
or none at all. A time slot / date / 'Book ...' control is never pressed as Send."""
import re

import pytest

import leadbot.forms.submit as S
from leadbot.checker import check as C
from leadbot.forms import submit_due_forms
from leadbot.forms import unblock as U
from leadbot.forms.inspect import _slot_picker, booking_form, pick_form
from tests.test_forms import Handler, add_firm, browser, fctx, site  # noqa: F401  fixtures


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


def _skip_reason(ctx, fid):
    import json
    r = ctx.db.one("SELECT data FROM events WHERE type='form_skipped' AND firm_id=? ORDER BY id DESC", (fid,))
    return json.loads(r["data"])["reason"] if r else ""


def _sent(ctx, fid):
    return ctx.db.one("SELECT * FROM messages WHERE firm_id=? AND status IN ('sent','failed','sending') "
                      "ORDER BY id DESC", (fid,))


# ---------------------------------------------------------------- booking forms are never filled or pressed
@pytest.mark.parametrize("page", ["bug1_slots.html", "bug1_viewing.html", "bug1_stay.html"])
def test_a_booking_form_is_never_filled_or_pressed(live, site, browser, page):
    Handler.posts.clear()
    fid = add_firm(live, site, page, key=page.split(".")[0])
    c = _run(live, browser)
    assert c["sent"] == 0 and c["sent_unconfirmed"] == 0 and c["failed"] == 0, c
    assert Handler.posts == [], Handler.posts                      # nothing reached their server
    assert _sent(live, fid) is None                                # no click, no message recorded as tried
    why = _skip_reason(live, fid)
    assert "booking" in why and "never books" in why, why


def test_a_book_button_is_never_pressed_as_send(live, site, browser):
    Handler.posts.clear()
    fid = add_firm(live, site, "bug1_book_button.html", key="bookbtn")
    _run(live, browser)
    assert Handler.posts == []
    m = _sent(live, fid)
    assert m["status"] == "failed" and m["sent_at"] is None
    assert m["blocked_reason"].startswith("not pressed: its button says 'Book now'"), m["blocked_reason"]


def test_the_general_form_next_to_a_valuation_form_is_used(live, site, browser):
    Handler.posts.clear()
    fid = add_firm(live, site, "bug1_two_forms.html", key="twoforms")
    c = _run(live, browser)
    assert c["sent"] == 1, c
    assert [p for p, _ in Handler.posts] == ["/submit"]          # the general form only, never the valuation one
    assert "vdate" not in Handler.posts[0][1] and Handler.posts[0][1].get("message")
    assert _sent(live, fid)["status"] == "sent"


def test_from_a_valuation_page_the_bot_goes_to_the_general_contact_page(live, site, browser):
    Handler.posts.clear()
    fid = add_firm(live, site, "bug1_valuation_page.html", key="valpage")
    c = _run(live, browser)
    assert c["sent"] == 1, c
    assert [p for p, _ in Handler.posts] == ["/submit"] and "vnotes" not in Handler.posts[0][1]
    assert _sent(live, fid)["mailbox"].endswith("/bug1_contact.html")


# ---------------------------------------------------------------- the rules themselves (no browser)
def _f(heading="", text="", fields=()):
    return {"heading": heading, "text": text, "fields": list(fields), "vis": True, "id": "", "cls": "", "action": ""}


def _fld(label, typ="text", req=False, group=""):
    return {"label": label, "type": typ, "req": req, "vis": True, "name": "", "id": "", "ph": "", "group": group,
            "tag": "textarea" if typ == "textarea" else "input"}


@pytest.mark.parametrize("form", [
    _f("Request a free viewing", "Your name Property postcode Request a free viewing"),                       # 509
    _f("Find out what your property is worth to us", "Name Phone PROPERTY ADDRESS GET MY CASH OFFER"),        # 413
    _f("Had an accident? Tell us what happened.", "Name Phone What happened Request a callback"),             # 469
    _f("Ready to keep more of your rental income?", "Your name Property postcode Monthly rent Send enquiry"),  # 528
    _f("Landlord Enquiry", "Name Email Message SUBMIT FORM"),                                                 # 171
    _f("Contact", "Name Email", [_fld("VALUATION TYPE *", "select", True)]),                                 # 210
    _f("Send an enquiry", "Arrive Leave Guests", [_fld("Arrive", "date"), _fld("Leave", "date"), _fld("Guests", "number")]),
    _f("Request a Free Quote", "Postcode Preferred Time", [_fld("Preferred Time", req=True)]),                # 595
    _f("Contact", "Which area would you like to live in?", [_fld("Which area would you like to live in?")]),  # 517
    _f("About us", "Name Email Wednesday 16 December 09:00 10:00 11:00 14:00 17:00"),                         # 327
    _f("Book a viewing", "Name Email Message Send"),
    _f("Enquire", "Name Email", [_fld("Preferred viewing date", "date", True)]),
    _f("Contact", "Name Email", [_fld("When would you like us to visit?", "date", True)])])
def test_booking_and_request_forms_are_recognised(form):
    assert booking_form(form), form["heading"]


@pytest.mark.parametrize("form", [
    _f("Contact us", "Name Email Message Send"),
    _f("Get in touch", "Name Email Best time to call Message", [_fld("Best time to call", "select")]),
    _f("Send an enquiry", "Name Preferred contact time Message", [_fld("Preferred contact time")]),
    _f("Contact", "What can we help with? General enquiry Book a valuation Message",
       [_fld("General enquiry", "radio", group="What can we help with?"),
        _fld("Book a valuation", "radio", group="What can we help with?")]),          # an option is not the purpose
    _f("Contact", "Name Email Opening hours Mon-Fri 9:00 - 17:30, Sat 10:00 - 14:00 Message"),
    _f("Contact", "Name Email Request a callback Message"),                            # a plain call-back request
    _f("Contact us", "Name Email Request a quote Message")])
def test_ordinary_enquiry_forms_are_not_bookings(form):
    assert booking_form(form) is None, booking_form(form)


def test_slot_pickers_and_calendars():
    assert _slot_picker("Pick a time 09:00 09:30 10:00 10:30")
    assert _slot_picker("December 2026 Mon Tue Wed Thu Fri Sat Sun 1 2 3 4 5 6 7 8 9 10 11 12")
    assert not _slot_picker("Monday to Friday 9:00 to 17:30, Saturday 10:00 - 14:00")
    assert not _slot_picker("Call 020 3290 8568 or 07700 900123")


@pytest.mark.parametrize("label,bad", [("17:00", True), ("9:30 am", True), ("Wed", True), ("Mon 21", True),
                                       ("16 Dec", True), ("Morning", True), ("Book now", True), ("Book a viewing", True),
                                       ("Reserve", True), ("Schedule a call", True), ("Request a free viewing", True),
                                       ("GET MY CASH OFFER", True), ("Confirm booking", True), ("Apply now", True),
                                       ("Send", False), ("Submit", False), ("Send enquiry", False),
                                       ("Request a callback", False), ("Get in touch", False), ("SEND MESSAGE", False)])
def test_booking_controls_are_never_send(label, bad):
    assert bool(U.BOOK_LABEL.search(label)) is bad
    assert bool(re.search(U.NOT_SEND, label, re.I)) is bad          # what the Send-button choice reads


def test_pick_form_prefers_the_general_form():
    val = _f("Book a valuation", "Name Email Preferred valuation date Notes Book my valuation",
             [_fld("Name"), _fld("Preferred valuation date", "date", True), _fld("Notes", "textarea")])
    gen = _f("General enquiries", "Name Email Message Send", [_fld("Name"), _fld("Message", "textarea")])
    assert pick_form([val, gen]) is gen and pick_form([gen, val]) is gen


def test_the_checker_never_counts_a_booking_form_as_usable():
    assert not C.usable_form({"has_form": True, "inspected": True, "usable": False, "booking_form": "x",
                              "form_kind": "booking"})



def test_an_optional_preferred_date_or_time_is_left_empty_not_a_booking():
    """Lead (16 Dec, overnight): an OPTIONAL generic 'Preferred date / time' box is never filled (optional unknowns stay
    empty), so sending the general form books nothing - not a booking form. A REQUIRED one still is (#595)."""
    from leadbot.forms.inspect import booking_form
    opt = _f("Contact us", "Name Email Message Preferred date", [_fld("Preferred date", "date"), _fld("Preferred Time")])
    assert booking_form(opt) is None
    req = _f("Contact us", "Name Email Message Preferred date", [_fld("Preferred date", "date", True)])
    assert booking_form(req)
