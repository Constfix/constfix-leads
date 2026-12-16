"""CONV1 (16 Dec, Ray's '1000 forms actually submitted with thank you' a day): more of the firms we try end up ACCEPTED,
counted honestly.

1. A 'not sure' form (no thank-you seen) that the firm's own system later answered by email is proven
   (replies.confirm_form_by_email -> proof_level 'email', 'Confirmed by email from <their domain>'). It keeps its old
   'sent_unconfirmed: ...' reason, and the counts read that reason first: it stayed amber on the Live card, and the
   accepted count (Ray's target, forms.cap_counts accepted) left it out. The stored proof level now wins, as
   proof_words.level_of already does for the Forms tab."""
from datetime import datetime

from leadbot.forms import submit as S
from leadbot.outreach_mail import replies as R
from leadbot.webapp import data, live
from leadbot.webapp.data import UK
from tests.test_forms import fctx  # noqa: F401  fixture
from tests.test_webapp import limits
from tests.test_cap_accepted import _firm, _live, _row

NOW = datetime(2026, 12, 15, 15, 0, tzinfo=UK)


def test_not_sure_form_proven_by_their_auto_reply_counts_as_accepted(fctx):
    _live(fctx)
    f1, f2 = _firm(fctx, 2)
    proven = _row(fctx, f1, "sent", proof="unconfirmed", reason="sent_unconfirmed: form cleared, no confirmation")
    _row(fctx, f2, "sent", proof="unconfirmed", reason="sent_unconfirmed: left the form page, no confirmation")
    assert S.accepted_today(fctx) == 0
    firm = fctx.db.one("SELECT * FROM firms WHERE id=?", (f1,))
    # their system emails sales@ back: 'Thank you for your enquiry' from their own domain
    assert R.confirm_form_by_email(fctx, firm, None, "noreply@f0.test", "Thank you for your enquiry", "autoack") == proven
    m = fctx.db.one("SELECT proof_level, blocked_reason FROM messages WHERE id=?", (proven,))
    assert m["proof_level"] == "email" and m["blocked_reason"].startswith("sent_unconfirmed")   # reason kept (history)
    assert S.accepted_today(fctx) == 1                      # counts toward Ray's accepted target now
    assert S.done_today(fctx) == 1
    # never without evidence: the other 'not sure' form stays not sure
    assert fctx.db.one("SELECT proof_level FROM messages WHERE firm_id=?", (f2,))["proof_level"] == "unconfirmed"


def _sent_rows(ctx):
    fa, fb, fc = _firm(ctx, 3)
    t = "2026-12-15 14:00:00"
    for fid, level, reason in ((fa, "email", "sent_unconfirmed: form cleared, no confirmation and no error"),
                               (fb, "unconfirmed", "sent_unconfirmed: left the form page"),
                               (fc, "server", None)):
        ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at, created_at, proof_level, "
                      "blocked_reason) VALUES (?,?,?,?,?,?,?,?,?)", (fid, "form", "first", "x", "sent", t, t, level, reason))


def test_live_card_and_forms_tab_count_the_email_proof_as_accepted(fctx):
    _sent_rows(fctx)
    conn = data.connect_ro(fctx.settings.db_path)
    c = live.counters(conn, limits(fctx), NOW, False)
    assert (c["forms"], c["forms_confirmed"], c["forms_unconfirmed"]) == (3, 2, 1)     # was 3, 1, 2
    t = data.forms_tab(conn, limits(fctx), NOW, False)
    assert (t["confirmed"], t["unconfirmed"], t["by_email"]) == (2, 1, 1)


def test_report_sql_agrees_with_level_of():
    """The SQL marker and proof_words.level_of give the same answer for every stored combination."""
    import sqlite3
    from leadbot.proof_words import level_of
    from leadbot.report import UNCONF_SQL
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE messages(id INTEGER PRIMARY KEY, status, blocked_reason, proof_level)")
    combos = [(st, r, lv) for st in ("sent",) for r in (None, "sent_unconfirmed: x", "sent by hand by Ray")
              for lv in (None, "email", "server", "page", "unconfirmed")]
    for st, r, lv in combos:
        con.execute("INSERT INTO messages(status, blocked_reason, proof_level) VALUES (?,?,?)", (st, r, lv))
    got = {i for (i,) in con.execute(f"SELECT id FROM messages WHERE {UNCONF_SQL}")}
    want = {i for i, (st, r, lv) in enumerate(combos, 1) if level_of(st, r, lv) == "unconfirmed"
            and not (r or "").startswith("sent by hand")}
    by_hand_unproven = {i for i, (st, r, lv) in enumerate(combos, 1) if (r or "").startswith("sent by hand")
                        and lv == "unconfirmed"}
    assert got == want | by_hand_unproven


# ---------------------------------------------------------------- 2. their Send button itself says thank you
import pytest  # noqa: E402

import leadbot.forms.submit as SUB  # noqa: E402
from leadbot.forms import submit_due_forms  # noqa: E402
from tests.test_forms import Handler, add_firm, browser, site  # noqa: E402,F401  fixtures


@pytest.fixture
def lane(fctx, monkeypatch):
    fctx.settings.dry_run = False
    monkeypatch.setattr(SUB, "SUBMIT_BUDGET_S", 18)
    monkeypatch.setattr(SUB, "QUIET_GIVE_UP_S", 3.0)
    monkeypatch.setattr(SUB, "RESUBMIT_WAIT_S", 3.0)
    return fctx


def _send(ctx, site, browser, page):
    Handler.posts.clear()
    fid = add_firm(ctx, site, page, key="c1_" + page.split("=")[-1])
    submit_due_forms(ctx, 3, browser=browser, sleep=lambda s: None)
    return ctx.db.one("SELECT * FROM messages WHERE firm_id=? ORDER BY id DESC LIMIT 1", (fid,))


def test_send_button_turned_thank_you_after_their_service_took_it_is_accepted(lane, site, browser):
    """Live #637 frameboundsurveys: 'Thank you. We will be in contact.' on the button, our details posted to their
    form service (another host) and answered 200 -> accepted (was failed: 'no confirmation and the form is unchanged')."""
    m = _send(lane, site, browser, "conv1_button_thanks.html?v=taken")
    assert any(p == "/api/enquiry" and "constfix" in json_dumps(b).lower() for p, b in Handler.posts), Handler.posts
    assert (m["status"], m["proof_level"]) == ("sent", "page"), dict(m)
    assert "Thank you. We will be in contact" in (m["proof_text"] or "")
    assert (m["proof_net"] or "").startswith("carrier: localhost (HTTP 200)"), m["proof_net"]
    assert SUB.accepted_today(lane) == 1


@pytest.mark.parametrize("v", ["refused", "noours"])
def test_send_button_thank_you_alone_is_no_proof(lane, site, browser, v):
    """The same button words with the service refusing (405), or with none of our details in what went out: never
    accepted (featfactory / #432 rules stand)."""
    m = _send(lane, site, browser, f"conv1_button_thanks.html?v={v}")
    assert m["proof_level"] not in ("page", "server", "email"), dict(m)
    assert SUB.accepted_today(lane) == 0


def json_dumps(x):
    import json
    return json.dumps(x)


# ---------------------------------------------------------------- 3. their own words, with typographic apostrophes
def test_typographic_didnt_send_is_their_words_not_send_did_nothing(lane, site, browser):
    """#730 coverahousing: 'Sorry, that didn’t send. Please try again, or call ...' (curly apostrophe). Their words
    decide the reason (their form, one fresh try, then marked broken) - not 'no confirmation and the form is unchanged'
    (our side, 'Send did nothing')."""
    m = _send(lane, site, browser, "conv1_their_words.html?v=didnt")
    assert m["status"] == "failed" and m["proof_level"] == "failed", dict(m)
    assert "unchanged" not in m["blocked_reason"], m["blocked_reason"]
    assert "didn't send" in m["blocked_reason"], m["blocked_reason"]
    from leadbot.tools.failure_report import classify
    assert classify(m["blocked_reason"])[2] != "our"


def test_typographic_wasnt_sent_is_never_a_success(lane, site, browser):
    """'Your message wasn’t sent.' next to the form: the denial is read (curly apostrophe) - never accepted."""
    m = _send(lane, site, browser, "conv1_their_words.html?v=wasnt")
    assert m["proof_level"] not in ("page", "server", "email"), dict(m)
    assert SUB.accepted_today(lane) == 0


def test_word_lists_read_their_failures():
    from leadbot.forms import proof as P, unblock as U
    from leadbot.tools.failure_report import classify
    assert P.plain_quotes("didn’t “ok”") == "didn't \"ok\""
    assert P.ERROR.search("Failed to fetch") and P.ERROR.search("Sorry we are unable to complete your request")
    assert U.TRY_AGAIN.search("Sorry, that didn't send. Please try again, or call 020 4524 0788")
    assert U.CAPTCHA_ERR.search("Sorry, but you have not yet filled in all of the required fields: It appears you are "
                                "not Human, if you are please try again!")
    assert classify("error or validation message: 'Failed to fetch'")[:3:2] == ("their_endpoint", "their")


# ---------------------------------------------------------------- 4. read-only outline of one failed form
def test_outline_shows_the_real_controls_of_a_failed_form(fctx, site, browser):
    """'Please select an interest' kept failing with both guessed fixes live: forms.outline prints what the page is
    really made of (the hidden multiple <select>, the drawn toggle, the wrapper) and what the bot's finders see.
    Nothing is typed or sent, nothing stored."""
    import importlib.util
    import sys
    from pathlib import Path
    from leadbot.forms import outline as O
    fid = add_firm(fctx, site, "interest_multi.html", key="c1_outline")
    mid = fctx.db.insert("INSERT INTO messages(firm_id, channel, kind, mailbox, body, status, blocked_reason) "
                         "VALUES (?,?,?,?,?,?,?)", (fid, "form", "first", f"{site}/interest_multi.html", "x", "failed",
                                                    "error or validation message: 'Please select an interest'"))
    notes0 = fctx.db.one("SELECT form_notes FROM firms WHERE id=?", (fid,))["form_notes"]
    Handler.posts.clear()
    r = O.outline(fctx, browser, mid)
    assert r["notes"]["has_form"], r
    sel = [c for c in r["outline"]["controls"] if c["tag"] == "select"]
    assert sel and sel[0]["multiple"] and sel[0]["options"][:2] == ["Buying", "Selling"], r["outline"]
    assert any(c["tag"] == "button" and "dropdown-toggle" in c["cls"] for c in r["outline"]["controls"])
    assert isinstance(r["placeholder_lists"], list) and isinstance(r["styled_lists"], list)
    assert not Handler.posts                                            # nothing sent
    assert fctx.db.one("SELECT form_notes FROM firms WHERE id=?", (fid,))["form_notes"] == notes0   # nothing stored
    assert O.outline(fctx, browser, 999999)["error"]
    p = Path(__file__).resolve().parent.parent / "deploy" / "updater" / "core.py"
    spec = importlib.util.spec_from_file_location("upd_core_conv1", p)
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core_conv1"] = core
    spec.loader.exec_module(core)
    assert [c.args for c in core.parse_request("leadbot forms.outline --message 808")] == [
        ["forms.outline", "--message", "808"]]
    for bad in ("leadbot forms.outline --message 0", "leadbot forms.outline --send", "leadbot forms.outline 808"):
        with pytest.raises(core.RequestRejected):
            core.parse_request(bad)


# ---------------------------------------------------------------- 5. a thank-you with nothing sent is never tried again
def test_thank_you_with_nothing_sent_is_their_side_and_never_retried(lane, site, browser):
    """Live 15-16 Dec (ejstewartproperties, snedition, ainsleywilmot, goldlandsurveyors, krisleakdetection): their page
    shows a thank-you, no request leaves the browser even pressed again / retyped. Was: 'one more try another day'
    (the same page - or, if their form sends in a way the browser can't show, our message twice). Now: their side,
    form marked broken, no retry; never counted as sent."""
    m = _send(lane, site, browser, "fake_thanks.html?v=panel")
    assert m["status"] == "failed" and m["proof_level"] == "failed", dict(m)
    assert "isn't connected to anything" in m["blocked_reason"] and "not tried again" in m["blocked_reason"]
    f = lane.db.one("SELECT channel FROM firms WHERE id=?", (m["firm_id"],))
    assert f["channel"] == "none"
    assert lane.db.kv_get(f"form_retry:{m['firm_id']}") != "1"
    from leadbot.tools.failure_report import classify
    assert classify(m["blocked_reason"])[0::2] == ("their_not_connected", "their")
    assert not Handler.posts
    # Ray's card / report name it in plain words (not "Required 'not connected' field")
    from leadbot.report import BLOCKER_WORDS
    from leadbot.webapp.cards import blocker_words
    assert "sends nothing" in BLOCKER_WORDS["not_connected"] and "sends nothing" in blocker_words("not_connected")[0]
