"""Contact boxes NOT inside a <form> (IMP6, 16 Dec - leftover of 'no contact form found'): JavaScript widgets with
name / email / message boxes and a Send button in a div, posting by fetch / XHR. Local fixtures only, no network."""
import json

import pytest

import leadbot.forms.submit as S
from leadbot.forms import browser as B
from leadbot.forms import inspect_form, submit_due_forms
from tests.test_forms import Handler, add_firm, browser, fctx, site  # noqa: F401  fixtures


@pytest.fixture
def live(fctx, monkeypatch):
    fctx.settings.dry_run = False
    monkeypatch.setattr(S, "SUBMIT_BUDGET_S", 18)
    return fctx


def _run(ctx, browser):
    return submit_due_forms(ctx, 5, browser=browser, sleep=lambda s: None)


def _msg(ctx, fid):
    return ctx.db.one("SELECT * FROM messages WHERE firm_id=? ORDER BY id DESC LIMIT 1", (fid,))


def _posted():
    return [d for path, d in Handler.posts if path == "/api/enquiry"]


def test_widget_posting_by_fetch_is_found_filled_and_sent(live, site, browser):
    fid = add_firm(live, site, "widget_fetch.html", key="wg_fetch")
    Handler.posts.clear()
    c = _run(live, browser)
    assert c["sent"] == 1, _msg(live, fid)["blocked_reason"]
    got = _posted()
    assert len(got) == 1 and "newsletter" not in got[0]                  # the newsletter box was never touched
    assert got[0]["name"] == "Ray" and got[0]["email"] == "sales@constfix.co.uk" and got[0]["message"].startswith("Hello")
    notes = json.loads(live.db.scalar("SELECT form_notes FROM firms WHERE id=?", (fid,)))
    assert notes["widget"] is True and notes["has_form"]
    m = _msg(live, fid)
    assert m["proof_level"] in ("server", "page"), (m["proof_level"], m["proof_net"])


def test_widget_whose_send_is_a_link(live, site, browser):
    fid = add_firm(live, site, "widget_link.html", key="wg_link")
    Handler.posts.clear()
    assert _run(live, browser)["sent"] == 1, _msg(live, fid)["blocked_reason"]
    got = _posted()[0]
    assert got["email"] == "sales@constfix.co.uk" and got["message"].startswith("Hello") and got["phone"]


def test_newsletter_and_details_boxes_are_not_contact_forms(fctx, site, browser):
    """An email-only newsletter box and a name + email box without a message box are never taken as a contact form,
    and nothing on the page is pressed."""
    Handler.posts.clear()
    fid = fctx.db.insert(
        "INSERT INTO firms(name, domain, website, source, status, channel, score, form_url, is_corporate) "
        "VALUES (?,?,?,?,?,?,?,?,1)", ("Wg News Ltd", "wgnews.test", f"{site}/widget_newsletter.html", "test",
                                       "verified", "form", 1.0, f"{site}/widget_newsletter.html"))
    notes = inspect_form(fctx, fid, browser=browser)
    assert not notes["has_form"] and not Handler.posts, notes


def test_page_reader_marks_only_real_widgets(site, browser):
    page = B.new_page(browser)
    try:
        B.goto(page, f"{site}/widget_fetch.html")
        forms = B.analyse(page)["forms"]
        assert [f["widget"] for f in forms] == [True]                       # the newsletter div is not a form
        f = forms[0]
        assert {x["name"] for x in f["fields"]} == {"name", "email", "message"} and f["has_textarea"]
        assert page.evaluate("() => document.querySelectorAll('[data-lbf]').length") == 1
        from leadbot.forms import unblock as U
        floc = page.locator('[data-lbf="0"]')
        assert floc.evaluate(U.VALID_JS) is False                           # required boxes still empty
        assert floc.evaluate(S.REQUEST_SUBMIT_JS) is False                  # a div has no form submit: nothing pressed
        B.goto(page, f"{site}/contact.html")                                # a real form still reads as before
        assert [f["widget"] for f in B.analyse(page)["forms"]] and not B.analyse(page)["forms"][0]["widget"]
    finally:
        B.close_page(page)
