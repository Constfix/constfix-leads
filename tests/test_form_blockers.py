"""Ray 16 Dec 04:30-04:50 ('whats stopping forms'): local fixtures only (tests/fixtures/forms/blockers.html and the
discovery pages), no network. One test per blocker / case:
 1 no contact form found  - 'Let's connect' links, the home page after a dead contact page, one-line message boxes
 2 odd required boxes     - over 18 / happy to be contacted -> Yes, age -> 28, never a date of birth
 3 marketing opt-in       - ticked only when required (attribute / asterisk / their own error), logged as such
 4 flat / house number    - our real office (N/A, 71 where only digits fit, Shelton Street, London, WC2H 9JQ)
 5 no box for our message - skipped quietly, shown apart on the card, not a failure
 6 firewall               - refusals by class, plain-words resend followed up, never straight back to the same site
 A optional privacy box ticked; B 'Region' styled list (and native select) answered; C the full message in the box
 + enquiry-type tick box groups (never Praise / Complaint) and 'What would you like to speak about?' lists."""
import json
from datetime import datetime, timezone

import pytest

import leadbot.forms.submit as S
from leadbot.forms import answers as A
from leadbot.forms import browser as B
from leadbot.forms import firewall_report as FW
from leadbot.forms import inspect_form, submit_due_forms
from leadbot.forms.inspect import classify, on_placeholder, tick_kind
from leadbot.forms.submit import _fill
from tests.test_forms import BODY, Handler, _info, add_firm, browser, fctx, site  # noqa: F401  fixtures

IDENT = {"form_name": "Ray", "form_age": 28,
         "form_address": {"number": "71-75", "number_digits": "71", "street": "Shelton Street", "town": "London",
                          "postcode": "WC2H 9JQ", "flat": "N/A", "flat_digits": "71"}}


@pytest.fixture
def live(fctx, monkeypatch):
    fctx.settings.dry_run = False
    monkeypatch.setattr(S, "SUBMIT_BUDGET_S", 18)
    monkeypatch.setattr(S, "QUIET_GIVE_UP_S", 3.0)     # APP1 suite speed: local fixture sites answer within 1 s
    monkeypatch.setattr(S, "RESUBMIT_WAIT_S", 3.0)     # (live: 8 s each)
    return fctx


def _run(ctx, browser):
    return submit_due_forms(ctx, 5, browser=browser, sleep=lambda s: None)


def _posted():
    return [d for path, d in Handler.posts if path in ("/api/enquiry", "/submit")]


def _ev(ctx, fid, typ):
    r = ctx.db.one("SELECT data FROM events WHERE type=? AND firm_id=? ORDER BY id DESC LIMIT 1", (typ, fid))
    return json.loads(r["data"]) if r else None


def _msg(ctx, fid):
    return ctx.db.one("SELECT * FROM messages WHERE firm_id=? ORDER BY id DESC LIMIT 1", (fid,))


def _firm(ctx, site, website, form_url=None, key="x"):
    return ctx.db.insert(
        "INSERT INTO firms(name, domain, website, source, status, channel, score, form_url, is_corporate) "
        "VALUES (?,?,?,?,?,?,?,?,1)", (f"{key.title()} Ltd", f"{key}.test", f"{site}/{website}", "test", "verified",
                                       "form", 1.0, f"{site}/{form_url}" if form_url else None))


# ------------------------------------------------------------------ 1. no contact form found
def test_contact_page_linked_as_lets_connect_is_found(fctx, site, browser):
    notes = inspect_form(fctx, _firm(fctx, site, "home_connect.html", key="oak"), browser=browser)
    assert notes["has_form"] and notes["usable"] and notes["form_url"].endswith("/connect.html"), notes


def test_dead_contact_page_falls_back_to_the_home_page(fctx, site, browser):
    notes = inspect_form(fctx, _firm(fctx, site, "home_connect.html", "gone.html", key="oak2"), browser=browser)
    assert notes["has_form"] and notes["form_url"].endswith("/connect.html"), notes


def test_one_line_message_box_is_a_form(fctx, site, browser):
    notes = inspect_form(fctx, _firm(fctx, site, "msginput.html", "msginput.html", key="one"), browser=browser)
    assert notes["has_form"] and notes["usable"], notes
    assert any(f["role"] == "message" for f in notes["fields"])


# ------------------------------------------------------------------ 5. no box for our message -> quiet skip
def test_call_back_form_is_skipped_quietly_not_counted_as_a_blocker(live, site, browser):
    fid = _firm(live, site, "callback.html", "callback.html", key="cb")
    c = _run(live, browser)
    assert c["failed"] == 0 and not _posted()
    assert "no box for a message" in _ev(live, fid, "form_skipped")["reason"]
    run = json.loads(live.db.scalar("SELECT data FROM events WHERE type='forms_run' ORDER BY id DESC LIMIT 1"))
    assert run["skipped_by"] == {"no_message_box": 1} and "no_message_box" not in run["blocked_by"]
    assert run["blocked_by"].get("no_form") is None
    from leadbot.webapp import cards
    res = cards.form_blockers(live.db.conn, live.limits, datetime.now(timezone.utc), False)
    assert [s["cat"] for s in res["skipped"]] == ["no_message_box"]
    assert all(r["cat"] != "no_message_box" for r in res["rows"])


# ------------------------------------------------------------------ A + B + C: Ray's 'Let's connect' form (04:33)
def test_region_list_privacy_box_and_full_message(live, site, browser):
    fid = add_firm(live, site, "blockers.html?p=region", key="bl_region")
    Handler.posts.clear()
    assert _run(live, browser)["sent"] == 1, _msg(live, fid)["blocked_reason"]
    got = _posted()
    assert len(got) == 1 and got[0]["region"] == "ldn" and got[0]["privacy"] == "on"
    assert got[0]["message"].replace("\r\n", "\n").strip() == _msg(live, fid)["body"].replace("\r\n", "\n").strip()
    auto = json.dumps(_ev(live, fid, "form_sent")["auto_answered"])
    assert "styled list" in auto and "London" in auto and "privacy" in auto


def test_material_ui_region_list_drawn_at_the_end_of_the_page(live, site, browser):
    """Live burstone.com (Ray's screenshot): the Region list is a Material UI select over a hidden required input."""
    fid = add_firm(live, site, "blockers.html?p=region_mui", key="bl_mui")
    Handler.posts.clear()
    assert _run(live, browser)["sent"] == 1, _msg(live, fid)["blocked_reason"]
    assert _posted()[0]["region2"] == "ldn" and _posted()[0]["privacy"] == "on"


def test_message_box_holds_the_whole_message_from_its_first_line(site, browser):
    """C: the box keeps all of it, shows its start (not just the signature), and the floating label has moved."""
    page = B.new_page(browser)
    try:
        B.goto(page, f"{site}/blockers.html")
        info = B.analyse(page)
        form = info["forms"][0]
        m = next(x for x in form["fields"] if x["tag"] == "textarea")
        _fill(page, [{"i": m["i"], "frame": 0, "act": "fill", "role": "message", "label": "Message"}],
              {"message": BODY}, tick=False)
        st = page.evaluate("() => { const t = document.getElementById('m'); return {v: t.value, top: t.scrollTop, "
                           "sel: t.selectionStart, filled: document.getElementById('msgwrap').classList.contains('filled')}; }")
        assert st["v"] == BODY and st["top"] == 0 and st["sel"] == 0 and st["filled"], st
    finally:
        B.close_page(page)


def test_message_box_that_drops_our_text_stops_the_form():
    class Loc:
        def __init__(self):
            self.calls = 0

        def evaluate(self, js, v=None):
            self.calls += 1
            return False                        # the page throws our text away every time

    with pytest.raises(RuntimeError, match="full message"):
        S._message_in_box(Loc(), "Hello")


def test_native_region_select_and_placeholder_question():
    msg = {"tag": "textarea", "type": "textarea", "label": "Message", "req": True}
    info, form = _info([msg, {"tag": "select", "type": "select-one", "label": "Region", "req": True,
                              "options": [{"v": "", "t": "Select"}, {"v": "n", "t": "North"},
                                          {"v": "se", "t": "South East"}, {"v": "l", "t": "Greater London"}]}])
    assert [p["value"] for p in classify(info, form, IDENT)[1] if p["act"] == "select"] == ["l"]
    info, form = _info([msg, {"tag": "select", "type": "select-one", "label": "Location", "req": True,
                              "options": [{"v": "", "t": "Select"}, {"v": "n", "t": "North"},
                                          {"v": "se", "t": "South East"}]}])
    assert [p["value"] for p in classify(info, form, IDENT)[1] if p["act"] == "select"] == ["se"]
    assert on_placeholder({"tag": "select", "value": "0", "seltext": "What would you like to speak about?"})
    assert not on_placeholder({"tag": "select", "value": "g", "seltext": "General enquiry", "label": "Topic"})


# ------------------------------------------------------------------ topic lists (Brecker Grossmith, 04:50)
@pytest.mark.parametrize("page,field,value", [("topic_native", "topic", "callback"), ("topic_custom", "topic2", "other"),
                                              ("interest", "interest", "letting")])   # Ray 01:42: lettings first
def test_topic_list_gets_the_honest_fit(live, site, browser, page, field, value):
    fid = add_firm(live, site, f"blockers.html?p={page}", key=f"bl_{page}")
    Handler.posts.clear()
    assert _run(live, browser)["sent"] == 1, _msg(live, fid)["blocked_reason"]
    assert _posted()[0][field] == value                 # never 'Arranging a viewing' or 'Valuation'


def test_keystage_group_never_says_we_are_a_landlord():
    """Live 16 Dec KEYSTAGE C.I.C.: the old order ticked 'I am a Landlord with a property to let'."""
    msg = {"tag": "textarea", "type": "textarea", "label": "Comment or Message *", "req": True}
    labs = ["General", "Praise", "Suggestion", "Interested in Joining Organisation", "I am a Landlord with a property to let"]
    info, form = _info([msg] + [{"type": "checkbox", "label": x, "name": "check[]", "req": True,
                                 "group": "Please check the relevant box: *"} for x in labs])
    notes, plan = classify(info, form, IDENT, consents=True)
    ticks = [p for p in plan if p["act"] == "choice_tick"]
    assert len(ticks) == 1 and form["fields"][ticks[0]["i"]]["label"] == "General" and ticks[0]["auto"] == "enquiry_type"
    assert [x for x in labs if A.enquiry_fit(x)] == ["General"]


def test_topic_choice_order():
    opts = [{"v": "", "t": "What would you like to speak about?"}, {"v": "v", "t": "Arranging a viewing"},
            {"v": "o", "t": "Other"}, {"v": "g", "t": "General enquiry"}, {"v": "c", "t": "Complaint"}]
    assert A.choose(opts, "what would you like to speak about?") == ("g", "topic")
    assert A.choose(opts[:3], "reason for your enquiry")[0] == "o"
    assert A.choose([{"v": "v", "t": "Viewing"}, {"v": "l", "t": "Lettings"}], "topic")[0] == "l"


# ------------------------------------------------------------------ enquiry-type tick box groups (04:49)
@pytest.mark.parametrize("page", ["group_any", "group_each"])
def test_enquiry_type_group_gets_one_honest_tick(live, site, browser, page):
    fid = add_firm(live, site, f"blockers.html?p={page}", key=f"bl_{page}")
    Handler.posts.clear()
    assert _run(live, browser)["sent"] == 1, _msg(live, fid)["blocked_reason"]
    assert _posted()[0]["etype[]"] == "general"          # one tick; never Praise or Complaint


def test_group_that_insists_on_every_box_gets_the_honest_ones_only(live, site, browser):
    fid = add_firm(live, site, "blockers.html?p=group_insist", key="bl_insist")
    Handler.posts.clear()
    c = _run(live, browser)
    # APP1 (coordinator 16 Dec, keystagecic): no honest answer left -> skipped quietly, never pressed, not a failure
    assert c["failed"] == 0 and not _posted()
    m = _msg(live, fid)
    why = m["blocked_reason"]
    assert m["status"] == "blocked" and why.startswith("required fields we can't fill honestly"), why
    assert "Praise" in why and "Complaint" in why, why     # what still stopped it, named
    ev = json.dumps([json.loads(r["data"]) for r in live.db.all("SELECT data FROM events WHERE firm_id=?", (fid,))])
    assert "their form insisted on more ticks: Other" in ev and "Praise" not in ev.split("insisted on more ticks")[1][:40]


# ------------------------------------------------------------------ 2. odd required boxes
def test_over_18_happy_to_be_contacted_and_age(live, site, browser):
    fid = add_firm(live, site, "blockers.html?p=odd", key="bl_odd")
    Handler.posts.clear()
    assert _run(live, browser)["sent"] == 1, _msg(live, fid)["blocked_reason"]
    got = _posted()[0]
    assert got["adult"] == "on" and got["age"] == "28" and got["happy"] == "yes"


def test_date_of_birth_is_never_given(live, site, browser):
    fid = add_firm(live, site, "blockers.html?p=dob", key="bl_dob")
    Handler.posts.clear()
    _run(live, browser)
    assert not _posted()
    assert "Date of birth" in _ev(live, fid, "form_skipped")["reason"]


def test_odd_box_rules():
    yn = [{"v": "y", "t": "Yes"}, {"v": "n", "t": "No"}]
    assert A.yes_no(yn, "Are you over 18?")[0] == "y" and A.yes_no(yn, "Are you over 30?")[0] == "n"
    assert A.yes_no(yn, "Are you happy for us to contact you?")[0] == "y"
    assert A.yes_no(yn, "Are you happy for us to contact you with offers?")[0] == "n"
    assert A.choose([{"v": "a", "t": "18-24"}, {"v": "b", "t": "25 - 34"}, {"v": "c", "t": "35+"}], "Age range",
                    age=28)[0] == "b"
    assert A.forbidden("Date of birth") and not A.forbidden("Your age") and A.text_kind("Age of property") != "age"
    msg = {"tag": "textarea", "type": "textarea", "label": "Message", "req": True}
    for lab, ticked in (("I am over 18", True), ("I am a tenant", False), ("YES, I AM OKAY WITH THIS", True)):
        info, form = _info([msg, {"type": "checkbox", "label": lab, "name": "x", "req": True}])
        notes, plan = classify(info, form, IDENT, consents=True)
        assert any(p["act"] == "consent" for p in plan) is ticked and notes["usable"] is ticked, lab


# ------------------------------------------------------------------ 3. marketing opt-in only when required
def test_required_marketing_ticked_optional_left(live, site, browser):
    fid = add_firm(live, site, "blockers.html?p=marketing_req", key="bl_mkt")
    Handler.posts.clear()
    assert _run(live, browser)["sent"] == 1, _msg(live, fid)["blocked_reason"]
    got = _posted()[0]
    assert got["news_req"] == "on" and "news_opt" not in got
    assert any(a["as"] == "ticked (required marketing)" for a in _ev(live, fid, "form_sent")["auto_answered"])


def test_marketing_their_error_says_is_required(live, site, browser):
    fid = add_firm(live, site, "blockers.html?p=marketing_err", key="bl_mkterr")
    Handler.posts.clear()
    assert _run(live, browser)["sent"] == 1, _msg(live, fid)["blocked_reason"]
    assert _posted()[-1]["updates"] == "on"
    assert any("required marketing" in x for x in _ev(live, fid, "form_sent")["fixes"])


def test_marketing_switch_off_leaves_it_and_tick_kind_words():
    msg = {"tag": "textarea", "type": "textarea", "label": "Message", "req": True}
    info, form = _info([msg, {"type": "checkbox", "label": "Sign me up to marketing emails *", "name": "m", "req": True}])
    assert classify(info, form, IDENT, consents=True)[0]["blockers"] == ["marketing_tickbox"]
    notes, plan = classify(info, form, IDENT, consents=True, req_marketing=True)
    assert notes["usable"] and notes["marketing_ticked"] and [p["auto"] for p in plan if p["act"] == "consent"] == [
        "required marketing"]
    info, form = _info([msg, {"type": "checkbox", "label": "Send me offers", "name": "o", "req": False}])
    assert not any(p["act"] in ("consent", "tick") for p in classify(info, form, IDENT, consents=True,
                                                                     req_marketing=True)[1])
    assert tick_kind("i am happy for mr leak to contact me about this enquiry. we do not send marketing.") == "privacy"


# ------------------------------------------------------------------ 4. flat / house number -> our office
def test_address_boxes_get_our_registered_office(live, site, browser):
    fid = add_firm(live, site, "blockers.html?p=address", key="bl_addr")
    Handler.posts.clear()
    assert _run(live, browser)["sent"] == 1, _msg(live, fid)["blocked_reason"]
    got = _posted()[0]
    assert (got["flat"], got["house"], got["street"], got["town"], got["postcode"]) == (
        "N/A", "71", "Shelton Street", "London", "WC2H 9JQ")


def test_flat_number_on_a_repair_report_is_still_a_residents_form():
    msg = {"tag": "textarea", "type": "textarea", "label": "Describe the issue", "req": True}
    flat = {"label": "Flat number", "req": True}
    info, form = _info([msg, flat])
    form["text"] = "Report a repair Flat number Describe the issue"
    assert classify(info, form, IDENT)[0]["resident_repair_form"]
    info, form = _info([{"tag": "textarea", "type": "textarea", "label": "Message", "req": True}, flat])
    notes, plan = classify(info, form, IDENT)
    assert not notes["resident_repair_form"] and notes["usable"]
    assert [p["value"] for p in plan if p.get("role") == "flat_number"] == ["N/A"]


# ------------------------------------------------------------------ 6. firewall refusals
def test_firewall_report_classes_and_plain_resend(fctx):
    fid = add_firm(fctx, "http://x.test", "contact.html", key="fw1")
    fid2 = add_firm(fctx, "http://x.test", "contact.html", key="fw2")
    rows = [("their site's firewall turned the form away (HTTP 403)", "Cloudflare 403: blocked", fid),
            ("their site's firewall turned the form away (HTTP 403)", "apache 403: plain 403", fid2),
            ("refused", 'LiteSpeed 403: server rule (ModSecurity / .htaccess / bot rule) "403 Forbidden"', fid2),
            ("refused", "ModSecurity 406: firewall rule matched the request", fid2),
            ("the site's server refused it (HTTP 404)", "", fid2)]
    for why, net, f in rows:
        fctx.db.execute("INSERT INTO messages(firm_id, channel, kind, body, status, blocked_reason, proof_net, created_at) "
                        "VALUES (?,?,?,?,?,?,?,datetime('now'))", (f, "form", "first", "x", "failed", why, net))
    fctx.db.kv_set(f"form_plain_retry:{fid2}", fctx.now().date().isoformat())
    rep = FW.report(lambda sql, p: fctx.db.all(sql, p), "2000-01-01 00:00:00")
    assert rep["by_class"] == {"waf_rule": 1, "server_rule": 2, "bot_block": 1, "site_config": 0, "unclear": 0}
    assert rep["plain_resend"]["queued"] == 1
    assert "1 they block automated visitors" in FW.card_line(rep)


def test_plain_resend_waits_hours_never_straight_back(fctx):
    from leadbot.forms import reword
    fid = add_firm(fctx, "http://x.test", "contact.html", key="fw3")
    fctx.db.kv_set(f"form_try:{fid}", fctx.now().date().isoformat())
    n = reword.apply(fctx, [{"firm_id": fid, "form_url": "http://x.test/contact.html", "why": "HTTP 403"}])
    assert n == 1
    assert fctx.db.kv_get(f"form_try:{fid}") == fctx.now().date().isoformat()      # not free yet
    assert fctx.db.kv_get(f"form_retry_at:{fid}")                                    # freed hours later


# ---------------------------------------------------------------- ENH-B2 17 Dec: tick boxes the clicks can't reach
def test_optional_privacy_box_that_cannot_be_ticked_does_not_block_the_form(live, site, browser):
    # live firm 748 (easthomesestates.co.uk), twice: 'tick box could not be ticked' on an OPTIONAL privacy box -> blocked
    fid = add_firm(live, site, "blockers.html?p=tick_stuck", key="bl_tick_stuck")
    Handler.posts.clear()
    assert _run(live, browser)["sent"] == 1, _msg(live, fid)["blocked_reason"]
    assert len(_posted()) == 1                                           # sent once: the optional box never blocks it


def test_privacy_box_whose_clicks_are_cancelled_is_set_the_way_their_script_reads_it(live, site, browser):
    fid = add_firm(live, site, "blockers.html?p=tick_blocked", key="bl_tick_blocked")
    Handler.posts.clear()
    assert _run(live, browser)["sent"] == 1, _msg(live, fid)["blocked_reason"]
    assert _posted()[0]["privacy"] == "on"


def test_a_required_box_that_cannot_be_ticked_still_stops_the_form():
    class Loc:
        def count(self):
            return 1

        def scroll_into_view_if_needed(self, **k):
            pass

        def check(self, **k):
            raise RuntimeError("Locator.check: Clicking the checkbox did not change its state")

        def evaluate(self, js, *a, **k):
            return False
    with pytest.raises(RuntimeError, match="tick box could not be ticked"):
        S._check(Loc())
    assert S.OPTIONAL_TICK == ("privacy_optional", "consent_optional")
