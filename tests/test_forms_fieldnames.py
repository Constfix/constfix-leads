"""Live skips on 15 Dec: 'Your Tele (required)', 'First First, Last Last', 'Last'. Split-name sub-labels, short
phone labels and honeypots (docs/FORM_FIELDS.md)."""
import json

import pytest

from leadbot.forms.inspect import _role, classify, is_honeypot
from tests.test_forms import Handler, _info, add_firm, browser, fctx, site  # noqa: F401  fixtures
from tests.test_forms_coverage import IDENT, MSG, _run, _skip, live  # noqa: F401


def F(**k):
    return {"type": "text", "label": "", "name": "", "id": "", "ph": "", "ac": "", **k}


@pytest.mark.parametrize("label,role", [
    ("First", "first_name"), ("First First", "first_name"), ("First *", "first_name"), ("Forename", "first_name"),
    ("Given name", "first_name"), ("Your first name", "first_name"),
    ("Last", "last_name"), ("Last Last", "last_name"), ("Surname *", "last_name"), ("Family name", "last_name"),
    ("Your Tele (required)", "phone"), ("Tel", "phone"), ("Tel.", "phone"), ("Telephone No", "phone"),
    ("Contact Number", "phone"), ("Phone / Mobile", "phone"), ("Mob", "phone"), ("Mobile number", "phone"),
    ("Name", "name"), ("Full name", "name"), ("Email", "email")])
def test_short_labels(label, role):
    assert _role(F(label=label)) == role


@pytest.mark.parametrize("field,role", [
    (F(name="tel-123"), "phone"), (F(name="your-tel"), "phone"), (F(ac="tel-national"), "phone"),
    (F(ac="given-name"), "first_name"), (F(ac="family-name"), "last_name"), (F(type="tel"), "phone")])
def test_attributes(field, role):
    assert _role(field) == role


@pytest.mark.parametrize("label", ["First line of address", "When did you first hear about us", "Last visit date"])
def test_first_last_words_in_other_questions_are_not_names(label):
    assert _role(F(label=label)) not in ("first_name", "last_name")


def test_gravity_split_name_and_short_phone_are_filled():
    notes, plan = classify(*_info([MSG, {"label": "First First", "name": "input_1.3", "req": True},
                                   {"label": "Last Last", "name": "input_1.6", "req": True},
                                   {"label": "Your Tele (required)", "name": "your-tel", "req": True}]), IDENT)
    assert notes["usable"] and not notes["unfillable_required"], notes
    roles = {st["label"]: st.get("role") for st in plan if st["act"] == "fill"}
    assert roles["First First"] == "first_name" and roles["Last Last"] == "last_name"
    assert roles["Your Tele (required)"] == "phone"
    phone = next(st for st in plan if st.get("role") == "phone")
    assert phone["value"] == "020 3290 8568"


@pytest.mark.parametrize("field", [
    {"label": "Phone", "note": "Phone This field is for validation purposes and should be left unchanged."},
    {"label": "Do not fill this in"}, {"label": "Website", "hp": True},
    {"label": "Instagram", "note": "If you are a human, leave this field blank."}])
def test_honeypots_are_never_filled_or_counted(field):
    assert is_honeypot(F(**field))
    notes, plan = classify(*_info([MSG, {**field, "req": True}]), IDENT)
    assert notes["usable"] and not notes["unfillable_required"] and not notes["blockers"], notes
    assert not any(st["label"] == field["label"] for st in plan)


def test_real_phone_is_not_a_honeypot():
    assert not is_honeypot(F(label="Phone *", note="Phone * We'll only call about your enquiry"))


def test_gravity_style_page_live(live, site, browser):
    add_firm(live, site, "gravity_names.html")
    c = _run(live, browser)
    assert c["sent"] == 1, c
    f = dict(Handler.posts)["/submit"]
    assert (f["input_1.3"], f["input_1.6"]) == ("Ray", "Tsatiashvili")
    assert f["your-tel"] == "020 3290 8568" and f["input_2"] == "sales@constfix.co.uk"
    for trap in ("input_9", "hp_web", "trap2", "trap3"):                    # honeypots stay empty
        assert not f.get(trap), trap
    assert "8144" not in json.dumps(Handler.posts) and "info@" not in json.dumps(Handler.posts)


def test_forename_surname_tel_page_live(live, site, browser):
    fid = add_firm(live, site, "forename.html")
    c = _run(live, browser)
    assert c["sent"] == 1, (c, _skip(live, fid))
    f = dict(Handler.posts)["/submit"]
    assert (f["fore"], f["sur"], f["tel-512"]) == ("Ray", "Tsatiashvili", "020 3290 8568")
