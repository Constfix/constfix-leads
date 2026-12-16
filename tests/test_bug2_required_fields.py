"""BUG2, ENH2's audit of 16 Dec - skips that looked like OUR misses:
- 'required fields we can't fill honestly' on Dogan Property Compliance (#1915 'Message *'), Avenor Stays (#1723
  'How can we help? *'), Kris Leak Detection (#2003 'Postcode *') and Dream Support (#1223 'Property postcode *'):
  a message box is our message box, a postcode box gets our office postcode - including a ONE-LINE message box whose
  placeholder talks about the property (it used to get our office address, and the form was then skipped for having
  no message box);
- Dogan's retry: 'the site said no: user.email is required' - their app never took our email box, but the key-by-key
  retype never ran because Ray's form signature carries sales@ inside our message;
- Warren London (#3383): required 'First Time Buyer / Cash Buyer / ... / Nothing to Sell' and 'Property on market /
  under offer / sold' lists - our own buying / selling position, never answered (it was about to say First Time Buyer).
"""
import json

import pytest

import leadbot.forms.submit as S
from leadbot.forms import answers as A
from leadbot.forms import submit_due_forms
from leadbot.forms.inspect import classify
from leadbot.forms.proof import email_as_value
from tests.test_forms import Handler, _info, add_firm, browser, fctx, site  # noqa: F401  fixtures

IDENT = {"form_name": "Ray", "form_last_name": "Tsatiashvili", "form_company": "ConstFix Ltd",
         "form_email": "sales@constfix.co.uk", "form_phone": "020 3290 8568"}
NAME = {"label": "Full name *", "req": True}
EMAIL = {"type": "email", "label": "Email address *", "req": True}
AREA = {"tag": "textarea", "type": "textarea", "label": "Message *", "req": True}
OFFICE = "71-75 Shelton Street, London WC2H 9JQ"


def _cls(fields):
    info, form = _info(fields)
    return classify(info, form, IDENT)


def _step(plan, label):
    return next(st for st in plan if st.get("label") == label)


# ---------------------------------------------------------------- message and postcode boxes
@pytest.mark.parametrize("box", [
    {"tag": "textarea", "type": "textarea", "label": "Message *", "ph": "Tell us the property address and what you need"},
    {"label": "Message *", "ph": "Property address and details of the work"},                      # one-line box
    {"tag": "textarea", "type": "textarea", "label": "How can we help? *", "ph": "Your property, its location, dates"},
    {"label": "How can we help? *", "ph": "Property location"},                                    # one-line box
    {"label": "Your enquiry *", "ph": "Include the address of the property"}])
def test_a_required_message_box_is_our_message_box(box):
    notes, plan = _cls([NAME, EMAIL, {**box, "req": True}])
    assert notes["usable"] and not notes["unfillable_required"], notes
    st = _step(plan, box["label"])
    assert st["act"] == "fill" and st["role"] == "message" and st.get("value") is None    # our message, not OFFICE
    assert not any(a["as"] == "our office address" for a in notes["auto_answers"])


def test_a_box_labelled_address_still_gets_our_office_even_with_message_words_in_its_hint():
    notes, plan = _cls([NAME, EMAIL, {"label": "Property address *", "ph": "Message us the full address", "req": True}, AREA])
    assert notes["usable"], notes
    assert _step(plan, "Property address *")["value"] == OFFICE
    assert _step(plan, "Message *")["role"] == "message"


@pytest.mark.parametrize("box", [{"label": "Postcode *"}, {"label": "Property postcode *"},
                                 {"label": "", "name": "postcode"}, {"label": "", "name": "f4", "ph": "Postcode*"},
                                 {"label": "Property Postcode *", "maxlen": 8, "pattern": "[A-Za-z0-9 ]{5,8}"}])
def test_a_required_postcode_gets_our_office_postcode(box):
    notes, plan = _cls([NAME, EMAIL, {**box, "req": True}, AREA])
    assert notes["usable"] and not notes["blockers"], notes
    st = next(st for st in plan if st.get("role") == "postcode")
    assert (st["value"], st["auto"]) == ("WC2H 9JQ", "postcode")


# ---------------------------------------------------------------- our own buying / selling position (Warren London)
def _sel(label, opts, name):
    return {"tag": "select", "type": "select-one", "label": label, "name": name, "req": True,
            "options": [{"v": o, "t": o} for o in opts]}


POSITION = ["Please select", "First Time Buyer", "Cash Buyer", "Company", "Bridge", "Assisted move", "Nothing to Sell",
            "Property to Sell"]
STATUS = ["Please select", "Property on market", "Property not on market", "Property under offer", "Property sold",
          "Property to let"]


def test_warren_buying_position_lists_are_never_answered():
    """Live #3383 warrenputney.co.uk/contact.aspx: the lists have no label (their options are the label), and the bot
    was about to choose 'First Time Buyer' ('Time' read as a time question) and 'Property on market'."""
    fields = [NAME, EMAIL, {"label": "Postcode *", "req": True},
              _sel("First Time Buyer Cash Buyer Company Bridge Assisted move Nothing to Sell Propert", POSITION, "ddlPos"),
              _sel("Property on market Property not on market Property under offer Property sold Pro", STATUS, "ddlSt"),
              {"tag": "textarea", "type": "textarea", "label": "Your Query *", "req": True}]
    notes, plan = _cls(fields)
    assert not notes["usable"] and notes["blockers"] == ["own_move"], notes
    assert len(notes["unfillable_required"]) == 2
    assert all("own buying / selling position" in u for u in notes["unfillable_required"])
    assert not any(st["act"] == "select" for st in plan)
    from leadbot.forms.submit import _skip_reason
    assert _skip_reason(notes).startswith("required fields we can't fill honestly: ")


def test_an_optional_buying_position_list_is_left_alone_and_the_form_still_goes():
    fields = [NAME, EMAIL, {**_sel("Your position", POSITION, "pos"), "req": False}, AREA]
    notes, plan = _cls(fields)
    assert notes["usable"], notes
    assert not any(st["act"] == "select" for st in plan)


def test_a_required_buying_position_radio_group_is_never_answered():
    radios = [{"type": "radio", "name": "pos", "label": t, "group": "Your buying position *", "req": True}
              for t in ("First time buyer", "Cash buyer", "Chain free", "Under offer")]
    notes, plan = _cls([NAME, EMAIL, AREA, *radios])
    assert not notes["usable"] and "own_move" in notes["blockers"]
    assert not any(st["act"] == "radio" for st in plan)


@pytest.mark.parametrize("opts,expect", [
    (["First Time Buyer", "Cash Buyer", "Nothing to Sell"], None),
    (["Property on market", "Under offer", "Sold STC"], None),
    (["Landlord", "Tenant", "Buyer", "Seller"], None),        # CONV1 (review S3): a bare role is never who we are
    (["Buying", "Selling", "Lettings", "Other"], "Other")])
def test_choose_never_answers_our_own_move(opts, expect):
    assert A.choose([{"v": t, "t": t} for t in opts], "i am a")[0] == expect


# ---------------------------------------------------------------- did their app get OUR EMAIL BOX?
SIG = "Call or WhatsApp 020 3290 8568 · sales@constfix.co.uk · constfix.co.uk"


@pytest.mark.parametrize("body,expect", [
    ("name=Ray&email=sales%40constfix.co.uk&message=Hello", True),
    ('{"user":{"name":"Ray","email":"sales@constfix.co.uk"},"message":"Hello"}', True),
    ('{"user": {"email": "sales@constfix.co.uk"}}', True),
    ('------x\r\nContent-Disposition: form-data; name="email"\r\n\r\nsales@constfix.co.uk\r\n------x--', True),
    ("data=%7B%22email%22%3A%22sales%40constfix.co.uk%22%7D", True),
    ('{"data":"{\\"email\\":\\"sales@constfix.co.uk\\"}"}', True),
    # only inside our message (Ray's form signature) - their email box did NOT come through
    (json.dumps({"user": {"name": "Ray", "email": ""}, "message": "Hello\n\nKind regards,\nRay\n" + SIG},
                ensure_ascii=False), False),
    ("name=Ray&email=&message=Hello+%C2%B7+sales%40constfix.co.uk+%C2%B7+constfix.co.uk", False),
    ("message=Hello%20%C2%B7%20sales%40constfix.co.uk%20%C2%B7%20constfix.co.uk&email=", False),
    ('------x\r\nContent-Disposition: form-data; name="message"\r\n\r\nHello\r\n' + SIG + '\r\n------x--', False)])
def test_our_email_counts_only_as_a_value_of_its_own(body, expect):
    assert email_as_value(body.lower(), "sales@constfix.co.uk") is expect


@pytest.fixture
def live(fctx, monkeypatch):
    fctx.settings.dry_run = False
    monkeypatch.setattr(S, "SUBMIT_BUDGET_S", 18)
    monkeypatch.setattr(S, "PENDING_WAIT_S", 4, raising=False)
    return fctx


def test_an_app_that_took_our_message_but_not_our_email_gets_the_retype(live, site, browser, monkeypatch):
    """Live 16 Dec doganpropertycompliance #664: 'Something went wrong' / 'user.email is required'. The request held
    our message (signature: sales@...) but an empty user.email - the key-by-key retype must still run."""
    import leadbot.outreach_mail
    from leadbot.outreach_mail.writer import FORM_SIGN
    from tests.test_forms import BODY

    def write_message(c, firm_id, kind="first", channel="email"):       # the live form message: Ray's signature
        return c.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status) VALUES (?,?,?,?,?)",
                           (firm_id, channel, kind, BODY.rsplit("\nRay", 1)[0] + "\n" + FORM_SIGN, "drafted"))
    monkeypatch.setattr(leadbot.outreach_mail, "write_message", write_message, raising=False)
    fid = add_firm(live, site, "app_state_sig.html", key="dogan")
    out = submit_due_forms(live, 5, browser=browser, sleep=lambda s: None)
    posts = [d for p, d in Handler.posts if p == "/api/app"]
    assert len(posts) == 2, posts
    assert posts[0]["user"]["email"] == "" and "sales@constfix.co.uk" in posts[0]["message"]   # the live shape
    assert posts[1]["user"]["email"] == "sales@constfix.co.uk"
    assert out["sent"] == 1
    ev = json.loads(live.db.one("SELECT data FROM events WHERE type='form_sent' AND firm_id=?", (fid,))["data"])
    assert any("typed them key by key" in f for f in ev["fixes"])
