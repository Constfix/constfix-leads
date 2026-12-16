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


# ---------------------------------------------------------------- 6. Wix forms: their human check, the CAPTCHA-form route
def _good_contact(ctx, fid, email):
    ctx.db.insert("INSERT INTO contacts(firm_id, email, is_generic, source_url, source_kind, published_on_own_site, "
                  "mx_ok, verify_status) VALUES (?,?,?,?,?,?,?,?)",
                  (fid, email, 1, "http://x.test/contact", "own_site", 1, 1, "good"))


def _ev(ctx, kind, fid):
    import json
    r = ctx.db.one("SELECT data FROM events WHERE type=? AND firm_id=? ORDER BY id DESC LIMIT 1", (kind, fid))
    return json.loads(r["data"] or "{}") if r else None


@pytest.mark.captcha_queue_off
@pytest.mark.parametrize("addr", [True, False])
def test_a_wix_form_is_never_pressed_and_takes_the_captcha_form_route(lane, site, browser, addr):
    """Live 7 days: Wix forms accepted 1 of ~40 tries, 29 ended in Wix's 'Verification - Please confirm you're human'
    after Send. Was: filled and pressed (an attempt used, failed). Now: never filled or pressed, no attempt; email when
    an address passes the checks, else no channel; the send gate refuses a lane form send to it."""
    from leadbot.forms import prefilter as PF
    Handler.posts.clear()
    fid = add_firm(lane, site, "conv1_wix.html", key=f"wix{int(addr)}")
    if addr:
        _good_contact(lane, fid, f"info@wix{int(addr)}.test")
    counts = submit_due_forms(lane, 3, browser=browser, sleep=lambda s: None)
    assert counts["skipped_captcha"] == 1 and not counts["failed"] and not counts["sent"], counts
    assert not Handler.posts
    assert SUB.attempts_today(lane) == 0
    f = lane.db.one("SELECT status, channel, form_notes FROM firms WHERE id=?", (fid,))
    assert f["status"] == "verified" and f["channel"] == ("email" if addr else "none")
    import json
    notes = json.loads(f["form_notes"])
    assert notes["captcha"] and PF.WIX_CHECK in notes["human_check"]
    assert PF.filtered(lane.db, fid)["kind"] == "human_check"
    assert _ev(lane, "form_skipped", fid)["where"] == "wix"
    assert _ev(lane, "form_filtered", fid)["to"] == ("email" if addr else "none")


def test_with_the_switch_off_a_wix_form_is_sent_as_before(lane, site, browser, monkeypatch):
    from leadbot.forms import prefilter as PF
    monkeypatch.setattr(PF, "wix_on", lambda ctx: False)
    m = _send(lane, site, browser, "conv1_wix.html")
    assert m["status"] == "sent", dict(m)
    assert any(p == "/api/enquiry" for p, _ in Handler.posts)


def test_check_time_a_wix_form_counts_as_a_human_check(fctx, monkeypatch):
    """The checker's prefilter step: a Wix site's own form -> captcha + human check (the checker then routes it like
    any CAPTCHA form: email when an address passes, else none). A HubSpot / Jotform form on a Wix site is not."""
    from leadbot.forms import prefilter as PF
    base = {"has_form": True, "form_kind": "general"}
    for sig in ({"tool": "custom", "builder": "wix"}, {"tool": "Wix", "builder": "wix"}, {"tool": "Wix"},
                {"tool": None, "builder": "wix"}):
        n = PF.at_check(fctx, 1, {**base, "signals": sig})
        assert n["captcha"] and PF.WIX_CHECK in n["human_check"], sig
    for sig in ({"tool": "HubSpot", "builder": "wix"}, {"tool": "Jotform", "builder": "wix"},
                {"tool": "custom", "builder": "wordpress"}):
        n = PF.at_check(fctx, 1, {**base, "signals": sig})
        assert not n.get("captcha"), sig
    from leadbot.checker.check import usable_form
    assert not usable_form(PF.at_check(fctx, 1, {**base, "signals": {"tool": "Wix"}}))
    monkeypatch.setattr(PF, "wix_on", lambda ctx: False)
    assert not PF.at_check(fctx, 1, {**base, "signals": {"tool": "Wix"}}).get("captcha")


@pytest.mark.captcha_queue_off
def test_sweep_moves_waiting_wix_firms_once_and_leaves_broken_ones(fctx):
    """Firms already waiting in the forms lane with a Wix form, and Wix firms parked on 'none' ONLY because Wix's
    human check showed after Send, take the CAPTCHA-form route once; a 'none' firm with a broken form stays."""
    import json
    from leadbot.forms import prefilter as PF
    fctx.settings.dry_run = False

    def firm(key, channel, notes, tool=None, filt=None):
        fid = fctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, form_url, form_notes, "
                             "is_corporate) VALUES (?,?,?,?,?,?,?,?,1)",
                             (key, f"{key}.test", f"https://{key}.test", "test", "verified", channel,
                              f"https://{key}.test/contact", json.dumps(notes)))
        _good_contact(fctx, fid, f"info@{key}.test")
        if tool:
            fctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, form_tool, blocked_reason) "
                           "VALUES (?,?,?,?,?,?,?)", (fid, "form", "first", "x", "failed", tool,
                                                      "CAPTCHA refused: 'Verification Please confirm you're human.'"))
        if filt:
            fctx.db.kv_set(f"{PF.FILTER}{fid}", json.dumps({"kind": filt, "why": "x", "at": "2026-12-15",
                                                            "until": "2027-02-13"}))
        return fid

    waiting = firm("wixwait", "form", {"has_form": True, "signals": {"tool": "custom", "builder": "wix"}})
    tried = firm("wixtried", "none", {"has_form": True, "captcha": True,
                                      "captcha_refused": "CAPTCHA refused: 'Verification Please confirm you're human.'"},
                 tool="Wix", filt="human_check")
    broken = firm("wixbroken", "none", {"has_form": True, "form_problem": "their website's email is broken"},
                  tool="Wix", filt="broken")
    other = firm("wpform", "form", {"has_form": True, "signals": {"tool": "Contact Form 7", "builder": "wordpress"}})
    assert PF.sweep_wix_once(fctx) == {"assist": 0, "email": 2, "none": 0, "rotation": 0}
    ch = {fid: fctx.db.scalar("SELECT channel FROM firms WHERE id=?", (fid,)) for fid in (waiting, tried, broken, other)}
    assert ch == {waiting: "email", tried: "email", broken: "none", other: "form"}
    assert PF.sweep_wix_once(fctx) is None                       # once per release
    assert PF.sweep_wix(fctx) == {"assist": 0, "email": 0, "none": 0, "rotation": 0}   # nothing moved twice


# ---------------------------------------------------------------- 7. Contact Form 7: their anti-spam plugin said no
from tests.test_bug2_send_did_nothing import CF7Handler  # noqa: E402


class SpamCF7(CF7Handler):
    """#682 goodbyeasbestos: CF7 'validation_failed', the tip under Your Name 'Spamming or your Javascript is
    disabled !!' (an anti-spam plugin's bot check)."""
    def do_POST(self):
        if "w=spam" not in self.path:
            return super().do_POST()
        from urllib.parse import parse_qs
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        Handler.posts.append(("/cf7", {k: v[0] for k, v in parse_qs(raw).items()}))
        body = {"status": "validation_failed", "message": "One or more fields have an error. Please check and try again.",
                "invalid_fields": [{"field": "your-name", "message": "Spamming or your Javascript is disabled !!",
                                    "idref": None}], "into": "#wpcf7-f9-o1"}
        return self._send(200, json_dumps(body), "application/json")


@pytest.fixture(scope="module")
def spamsite():
    import threading
    from http.server import ThreadingHTTPServer
    srv = ThreadingHTTPServer(("127.0.0.1", 0), SpamCF7)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.mark.captcha_queue_off
def test_cf7_anti_spam_refusal_is_a_bot_check_not_a_wrong_box(lane, spamsite, browser):
    """Was: 'the site said a field was wrong (Contact Form 7: validation_failed)' - our side, retyped and tried again
    another day. Now: their bot check (the CAPTCHA-form route): pressed once, never retyped or retried."""
    import json
    Handler.posts.clear()
    fid = add_firm(lane, spamsite, "cf7_fields.html?w=spam", key="cf7spam")
    submit_due_forms(lane, 3, browser=browser, sleep=lambda s: None)
    m = lane.db.one("SELECT * FROM messages WHERE firm_id=? ORDER BY id DESC LIMIT 1", (fid,))
    assert m["status"] == "failed" and m["blocked_reason"].startswith("CAPTCHA refused: 'Spamming"), dict(m)
    assert len([p for p, _ in Handler.posts if p == "/cf7"]) == 1                # never pressed twice
    assert lane.db.kv_get(f"form_retry:{fid}") != "1"                             # no 'one more try another day'
    assert json.loads(lane.db.scalar("SELECT form_notes FROM firms WHERE id=?", (fid,)))["captcha"]
    from leadbot.tools.failure_report import classify
    assert classify(m["blocked_reason"])[0::2] == ("human_check", "their")
    from leadbot.forms.prefilter import HUMAN_FAIL
    assert HUMAN_FAIL.search(m["blocked_reason"])                                 # the nightly learner sees it too


# ---------------------------------------------------------------- 9. Contact Form 7: the REAL consent box, not its stand-in
class ConsentCF7(SpamCF7):
    """CF7's server: 'Please fill out this field.' for the required consent group when no box came with the form."""
    def do_POST(self):
        if "w=tickgroup" not in self.path:      # (a URL with 'consent' in it reads as cookie-banner noise)
            return super().do_POST()
        from urllib.parse import parse_qs
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        data = {k: v[0] for k, v in parse_qs(raw).items()}
        Handler.posts.append(("/cf7", data))
        if not data.get("checkbox-354[]"):
            body = {"status": "validation_failed", "message": "One or more fields have an error. Please check and try "
                    "again.", "invalid_fields": [{"field": "checkbox-354", "message": "Please fill out this field.",
                                                  "idref": None}], "into": "#wpcf7-f9-o1"}
        else:
            body = {"status": "mail_sent", "message": "Thank you for your message. It has been sent.",
                    "into": "#wpcf7-f9-o1"}
        return self._send(200, json_dumps(body), "application/json")


@pytest.fixture(scope="module")
def consentsite():
    import threading
    from http.server import ThreadingHTTPServer
    srv = ThreadingHTTPServer(("127.0.0.1", 0), ConsentCF7)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_the_real_required_consent_box_is_ticked_before_send(lane, consentsite, browser):
    """#523 nriglobalservices: the consent box looked ticked, the real required input stayed unticked, CF7 said
    'Please fill out this field.' and the next try had nothing to fix (its words sit in a sibling span). Now the
    real box is ticked before Send and CF7 takes the message."""
    Handler.posts.clear()
    fid = add_firm(lane, consentsite, "conv1_cf7_consent.html?v=consent", key="cf7consent")
    submit_due_forms(lane, 3, browser=browser, sleep=lambda s: None)
    m = lane.db.one("SELECT * FROM messages WHERE firm_id=? ORDER BY id DESC LIMIT 1", (fid,))
    posts = [d for p, d in Handler.posts if p == "/cf7"]
    ev = lane.db.one("SELECT data FROM events WHERE firm_id=? AND type LIKE 'form_%' ORDER BY id DESC LIMIT 1", (fid,))
    assert m["status"] == "sent" and m["proof_level"] == "server", (m["blocked_reason"], ev["data"][:300])
    assert posts and posts[0].get("checkbox-354[]") == "Yes", posts                 # right the first time


def test_a_required_declaration_box_is_never_ticked(lane, consentsite, browser):
    """The same place holding a legal declaration: never ticked, whatever their form says (Ray's rule)."""
    Handler.posts.clear()
    fid = add_firm(lane, consentsite, "conv1_cf7_consent.html?v=declare", key="cf7declare")
    submit_due_forms(lane, 3, browser=browser, sleep=lambda s: None)
    m = lane.db.one("SELECT * FROM messages WHERE firm_id=? ORDER BY id DESC LIMIT 1", (fid,))
    assert m["status"] != "sent", dict(m)
    assert not any(d.get("checkbox-354[]") for p, d in Handler.posts if p == "/cf7")


def test_a_consent_box_that_also_claims_a_fact_about_us_is_a_declaration():
    """Review A4: 'I confirm I am the property owner and accept the privacy policy' read as a privacy box (ticked).
    Any box that also states a status / fact about the sender is a declaration; agreeing words are not claims."""
    from leadbot.forms.inspect import tick_kind
    for claim in ("I confirm that I am the owner of the property and accept the Privacy Policy.",
                  "I confirm I am the property owner and accept the privacy policy",
                  "I am a landlord and agree to be contacted", "I own the property and consent to the terms",
                  "I agree to be contacted about my property",
                  "Please tick to confirm you are the property owner and agree to our privacy policy",
                  "I'm a tenant and I'm happy to receive offers by email"):
        assert tick_kind(claim) == "declaration", claim
    for ok, kind in (("I have read and accept the privacy policy", "privacy"),
                     ("I am happy for you to contact me", "consent"),
                     ("I am over 18 and accept the privacy policy", "privacy"),
                     ("YES, I AM OKAY WITH THIS", "consent"),
                     ("I hereby agree that this data will be stored and processed for the purpose of establishing "
                      "contact. I am aware that I can revoke my consent at any time.", "consent"),
                     ("I am the owner of this email address and accept the privacy policy", "privacy"),
                     ("I am a business and accept the terms", "privacy"),
                     ("I'm interested in receiving offers and news", "marketing"),
                     ("I consent to Cf7 Ltd contacting me and assisting me with my enquiry, in accordance with the "
                      "Privacy Policy.", "privacy")):
        assert tick_kind(ok) == kind, ok


@pytest.mark.parametrize("variant", ["owner", "owner_req"])
def test_a_required_consent_box_claiming_we_own_the_property_is_never_ticked_and_the_form_skipped(
        lane, consentsite, browser, variant):
    """Review A4 (unblock.tick_real_required had no claim guard): CF7's required box 'I confirm that I am the owner of
    the property and accept the Privacy Policy.' was ticked and the form sent. Now never ticked, never pressed: skipped
    honestly ('can't fill honestly'), not a failure, not retried."""
    Handler.posts.clear()
    fid = add_firm(lane, consentsite, f"conv1_cf7_consent.html?v={variant}", key=f"cf7{variant}")
    submit_due_forms(lane, 3, browser=browser, sleep=lambda s: None)
    m = lane.db.one("SELECT * FROM messages WHERE firm_id=? ORDER BY id DESC LIMIT 1", (fid,))
    assert not [d for p, d in Handler.posts if p == "/cf7"], Handler.posts          # never pressed
    assert m is None or (m["status"] == "blocked" and m["sent_at"] is None
                         and "can't fill honestly" in (m["blocked_reason"] or "")), dict(m)
    assert lane.db.scalar("SELECT channel FROM firms WHERE id=?", (fid,)) == "none"
    assert lane.db.kv_get(f"form_retry:{fid}") in (None, "0")


# ---------------------------------------------------------------- 8. retries only where our side changed
def _next_day(ctx, fid):
    """Today's 'tried' mark gone, as on the next day (pick_firms then sees the firm again unless held back)."""
    ctx.db.execute("DELETE FROM kv WHERE key IN (?,?)", (f"form_try:{fid}", f"form_dry:{fid}"))


def _picked(ctx, fid):
    return fid in {r["id"] for r in SUB.pick_firms(ctx, 50)}


def test_a_failure_that_repeats_is_not_retried_until_a_release_fixes_its_class(lane, site, browser, monkeypatch):
    """Live 7 days: 'no confirmation and the form is unchanged' retries were accepted 2 of 23 (18 failed again).
    Was: one more try another day, always. Now: parked (never picked, nothing sent or deleted, channel kept) until a
    release bumps that class's fix mark; then one retry on the fixed code."""
    from leadbot.forms import retry_gate as RG
    from leadbot.finder.pipeline import form_ready
    m = _send(lane, site, browser, "patterns.html?p=grey_nothing")
    fid = m["firm_id"]
    assert m["status"] == "failed" and m["blocked_reason"].startswith("no confirmation and the form is unchanged")
    assert lane.db.kv_get(f"form_retry:{fid}") == "1"                       # still its one retry, held back
    assert RG.parked(lane, fid)["cls"] == "send_did_nothing"
    assert lane.db.scalar("SELECT channel FROM firms WHERE id=?", (fid,)) == "form"
    _next_day(lane, fid)
    assert not _picked(lane, fid) and form_ready(lane) == 0                # not offered to the lane, not 'ready'
    assert RG.unpark(lane) == 0                                             # nothing changed on our side
    monkeypatch.setitem(RG.FIX_MARK, "send_did_nothing", "2026-12-17-fix")  # a release fixes the class
    assert RG.unpark(lane) == 1 and _picked(lane, fid)
    assert lane.db.kv_get(f"{RG.PARK}{fid}").startswith("released ")        # kept as history, not deleted
    assert "Freed for their retry after a fix: 1" in RG.report(lane.db)


def test_a_failure_that_comes_back_keeps_its_retry(lane, site, browser):
    """'error shown' with no words (2 of 3 retries accepted live), a form over several pages (7 of 12) ...: retried."""
    from leadbot.forms import retry_gate as RG
    m = _send(lane, site, browser, "patterns.html?p=cf7_invalid")
    fid = m["firm_id"]
    assert m["status"] == "failed" and lane.db.kv_get(f"form_retry:{fid}") == "1"
    assert RG.parked(lane, fid) is None and json_loads(lane.db.kv_get(f"{RG.FAIL}{fid}"))["cls"]
    _next_day(lane, fid)
    assert _picked(lane, fid)


def test_retry_gate_rules_and_switch(fctx, monkeypatch):
    import json
    from leadbot.forms import retry_gate as RG
    fctx.settings.dry_run = False
    for detail, held in (("no confirmation and the form is unchanged", True),
                         ("error or validation message: 'Please select an interest'", True),
                         ("the Send button stayed greyed out – their form didn't accept our entries", True),
                         ("browser validation stopped the form: Which sector are you in? * ('Please select an item in "
                          "the list.')", True),
                         ("multi-step form: never reached a message box", False),
                         ("not sent: TimeoutError: Locator.fill: Timeout 15000ms exceeded", False),
                         ("error or validation message", False)):
        fid = fctx.db.insert("INSERT INTO firms(name, domain, source, status, channel) VALUES (?,?,?,?,?)",
                             (detail[:20], f"{abs(hash(detail))}.test", "test", "verified", "form"))
        assert bool(RG.on_failure(fctx, fid, detail)) is held, detail
    # an old failure (before this rule: no record) keeps its retry; the switch off frees everything held
    assert fctx.db.scalar(f"SELECT COUNT(*) FROM kv WHERE key LIKE '{RG.PARK}%'") == 4
    monkeypatch.setattr(RG, "on", lambda ctx: False)
    assert RG.on_failure(fctx, 999, "no confirmation and the form is unchanged") is None
    assert RG.unpark(fctx) == 4
    assert "none parked now" in RG.report(fctx.db)
    assert json.loads(fctx.db.kv_get(f"{RG.FAIL}999"))["cls"] == "send_did_nothing"     # still written down


def test_legacy_waiting_retry_is_kept(lane, site):
    """A firm that failed before this rule existed (form_retry 1, no record) is retried as before."""
    fid = add_firm(lane, site, "patterns.html?p=grey_nothing", key="gate_legacy")
    lane.db.kv_set(f"form_retry:{fid}", "1")
    assert _picked(lane, fid)


def test_retry_gate_report_is_on_the_diagnostics_allowlist():
    import importlib.util
    import sys
    from pathlib import Path
    p = Path(__file__).resolve().parent.parent / "deploy" / "updater" / "core.py"
    spec = importlib.util.spec_from_file_location("upd_core_conv1b", p)
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core_conv1b"] = core
    spec.loader.exec_module(core)
    assert [c.args for c in core.parse_request("leadbot forms.retry_gate --report")] == [["forms.retry_gate", "--report"]]
    with pytest.raises(core.RequestRejected):
        core.parse_request("leadbot forms.retry_gate --apply")


def json_loads(s):
    import json
    return json.loads(s)


# ---------------------------------------------------------------- 10. 'Please select an interest' (task 2, read live)
def test_interest_list_drawn_as_plain_buttons_gets_the_honest_option(lane, site, browser):
    """Live mu-property / khp.me (forms.outline #808 / #812): the list is a plain button that draws plain buttons; a
    1px native select beside it already shows 'Buying a property'. Was: never answered ('Please select an interest'
    9x in 48 h). Now: opened like a person would, and the honest option chosen - 'Something else', never 'Letting my
    property' (Ray's 'lettings first' order meant a lettings SERVICE, not a claim that we let a property)."""
    m = _send(lane, site, browser, "conv1_interest.html?v=else")
    assert m["status"] == "sent", (m["blocked_reason"],)
    posted = [b for p, b in Handler.posts if p == "/api/enquiry"]
    assert posted and posted[-1].get("interest") == "Something else", posted


def test_interest_list_with_only_claims_about_us_is_never_answered(lane, site, browser):
    m = _send(lane, site, browser, "conv1_interest.html?v=noelse")
    assert m["status"] != "sent"
    assert not [b for p, b in Handler.posts if p == "/api/enquiry"]


def test_interest_answers_are_never_claims_about_our_own_property():
    from leadbot.forms import answers as A
    opts = [{"v": str(i), "t": t} for i, t in enumerate(["Buying a property", "Selling my property", "Renting a property",
                                                         "Letting my property", "Something else"])]
    assert A.choose(opts, "i'm interested in...")[0] == "4"
    assert A.choose(opts[:4], "i'm interested in...") == (None, "none")
    svc = [{"v": t, "t": t} for t in ("Sales", "Lettings", "Property Management", "Other")]
    assert A.choose(svc, "i'm interested in")[0] == "Lettings"             # a service list keeps Ray's order


# ---------------------------------------------------------------- 11. consents skipped by older code get one look now
AGREE = ("I hereby agree <app-password?> be stored and processed for the purpose of establishing contact. I am aware "
         "that I can revoke my consent at any time.*")


@pytest.mark.parametrize("v,label", [("agree", AGREE), ("okay", "YES, I AM OKAY WITH THIS")])
def test_consent_boxes_skipped_by_older_code_get_one_look_and_go(lane, site, browser, v, label):
    """R1 round 5 R11 (live 15-16 Dec, x10 + x2): data-processing consents skipped as 'required fields we can't fill
    honestly' - the label's odd '<app-password?>' is just text. Today's code ticks them (Ray: required consents are
    ticked), but those firms sat on 'none' for good. Now: one look with today's code (once), and the form goes."""
    from leadbot.forms import requeue_fixed as RQ
    fid = add_firm(lane, site, f"conv1_hereby_agree.html?v={v}", key=f"agree_{v}")
    lane.db.execute("UPDATE firms SET channel='none', form_notes=? WHERE id=?",
                    (json_dumps({"has_form": True, "unfillable_required": [label]}), fid))
    lane.db.log_event("form_skipped", fid, "forms", {"reason": f"required fields we can't fill honestly: {label}"})
    stay = []
    for k, why, notes in (("verif", "I confirm this is a genuine enquiry., Verification word", {}),
                          ("decl", "I hereby declare that the information above is true", {}),
                          ("pc", "Postcode", {}),
                          ("capt", "Message *", {"captcha": True})):
        f2 = add_firm(lane, site, "contact.html", key=f"stay_{v}_{k}")
        lane.db.execute("UPDATE firms SET channel='none', form_notes=? WHERE id=?",
                        (json_dumps({**notes, "unfillable_required": why.split(", ")}), f2))
        lane.db.log_event("form_skipped", f2, "forms", {"reason": f"required fields we can't fill honestly: {why}"})
        stay.append(f2)
    assert [r["firm_id"] for r in RQ.plan_third(lane)] == [fid]
    Handler.posts.clear()
    submit_due_forms(lane, 3, browser=browser, sleep=lambda s: None)          # applies it once, then sends
    m = lane.db.one("SELECT * FROM messages WHERE firm_id=? ORDER BY id DESC LIMIT 1", (fid,))
    assert m and m["status"] == "sent", dict(m) if m else None
    assert any(p == "/api/enquiry" and b.get("consent") == "1" for p, b in Handler.posts), Handler.posts
    assert all(lane.db.scalar("SELECT channel FROM firms WHERE id=?", (x,)) == "none" for x in stay)
    assert RQ.auto_third_once(lane) is None and RQ.plan_third(lane) == []      # once


# ---------------------------------------------------------------- 12. a reCAPTCHA script nothing on the page uses
def test_recaptcha_script_used_by_nothing_is_not_our_forms_captcha(lane, site, browser):
    """R1 round 5 R3 (~68 firms parked as 'reCAPTCHA script, no other form on the page uses it'): in the live page
    the script made no reCAPTCHA client - no widget, badge, token or call anywhere: our form has no CAPTCHA and goes.
    Nothing is solved or got round."""
    m = _send(lane, site, browser, "conv1_rc_unused.html")
    assert m and m["status"] == "sent", dict(m) if m else None


def test_recaptcha_v3_that_made_its_client_is_still_a_captcha(lane, site, browser):
    """The same page with reCAPTCHA v3 switched on (render=<site key>: a client and its badge): skipped as before."""
    Handler.posts.clear()
    fid = add_firm(lane, site, "conv1_rc_v3.html", key="rc_v3")
    c = submit_due_forms(lane, 3, browser=browser, sleep=lambda s: None)
    assert c["skipped_captcha"] == 1 and not c["sent"], c
    assert not Handler.posts


def test_a_recaptcha_their_script_starts_on_send_makes_it_a_captcha_form(lane, site, browser):
    """Review A3: reCAPTCHA script with no settings, nothing uses it before Send - their external theme script makes an
    invisible reCAPTCHA in its submit handler and asks it for a token. Was: recorded as sent and accepted, and in the
    rotation. Now: 'CAPTCHA ran on Send' - not counted as accepted, pressed once, a CAPTCHA form for good."""
    import json
    from leadbot.forms.inspect import inspect_form
    from leadbot.forms.prefilter import gate_block
    Handler.posts.clear()
    fid = add_firm(lane, site, "conv1_rc_onsend.html", key="rc_onsend")
    c = submit_due_forms(lane, 3, browser=browser, sleep=lambda s: None)
    m = lane.db.one("SELECT * FROM messages WHERE firm_id=? ORDER BY id DESC LIMIT 1", (fid,))
    assert m["status"] == "sent" and (m["blocked_reason"] or "").startswith("sent_unconfirmed: CAPTCHA ran on Send"), \
        dict(m)
    assert m["proof_level"] == "unconfirmed" and not c["sent"], (dict(m), c)
    assert len([p for p, _ in Handler.posts if p == "/api/enquiry"]) == 1                 # pressed once
    notes = json.loads(lane.db.scalar("SELECT form_notes FROM firms WHERE id=?", (fid,)))
    assert notes["captcha"] and "reCAPTCHA client appeared" in notes["captcha_on_send"], notes
    assert json.loads(lane.db.kv_get(f"form_filter:{fid}"))["kind"] == "human_check"
    assert "human check" in (gate_block(lane, fid) or "")              # the send gate: no lane form, no rotation
    again = inspect_form(lane, fid, browser=browser)                # a later look sees only the unused script ...
    assert not again.get("captcha") and SUB._captcha_before(lane, fid, again)            # ... and still skips it


@pytest.mark.parametrize("variant", ["hash", "push"])
def test_a_same_document_navigation_before_the_recaptcha_does_not_hide_it(lane, site, browser, variant):
    """Review S4 (94e0465): Playwright reports a #hash change and history.pushState as framenavigated too, and the
    watch took either for 'their page moved on' - so a submit handler doing one before grecaptcha.execute() got its
    CAPTCHA ignored and the send counted as clean (A3's own case). Only a new document counts as moving on."""
    m = _send(lane, site, browser, f"conv1_rc_onsend.html?v={variant}")
    assert m["status"] == "sent" and (m["blocked_reason"] or "").startswith("sent_unconfirmed: CAPTCHA ran on Send"), \
        (m["status"], m["blocked_reason"])
    assert m["proof_level"] == "unconfirmed"


def test_a_recaptcha_on_the_thank_you_page_is_not_our_forms(lane, site, browser):
    """Review A3, the other way round: our form has no CAPTCHA; their page then moves on to a thank-you page whose
    newsletter box draws its own reCAPTCHA. Only the page we pressed Send on counts: accepted, nothing marked."""
    m = _send(lane, site, browser, "conv1_rc_thanks.html")
    assert m["status"] == "sent" and m["proof_level"] in ("server", "page"), (m["blocked_reason"], m["proof_level"])
    assert not (m["blocked_reason"] or "").startswith("sent_unconfirmed"), m["blocked_reason"]
    assert not lane.db.kv_get(f"captcha_on_send:{m['firm_id']}")


def test_a_recaptcha_that_runs_on_send_and_lets_nothing_through_is_never_pressed_again(lane, site, browser):
    """Review A3, the quiet refusal: their CAPTCHA ran on Send and nothing went. Was: pressed again through the form's
    own submit and retyped (getting round their check), then retried another day. Now: one press, 'CAPTCHA refused',
    the CAPTCHA-form route, no retry."""
    import json
    Handler.posts.clear()
    fid = add_firm(lane, site, "conv1_rc_onsend.html?v=silent", key="rc_onsend_silent")
    submit_due_forms(lane, 3, browser=browser, sleep=lambda s: None)
    m = lane.db.one("SELECT * FROM messages WHERE firm_id=? ORDER BY id DESC LIMIT 1", (fid,))
    assert m["status"] == "failed" and m["blocked_reason"].startswith("CAPTCHA refused: their CAPTCHA ran"), dict(m)
    ev = json.loads(lane.db.scalar("SELECT data FROM events WHERE firm_id=? AND type='form_failed' ORDER BY id DESC",
                                   (fid,)))
    assert not any("pressed Send again" in x or "key by key" in x for x in ev.get("fixes") or []), ev["fixes"]
    notes = json.loads(lane.db.scalar("SELECT form_notes FROM firms WHERE id=?", (fid,)))
    assert notes["captcha"] and notes.get("captcha_refused")
    assert lane.db.kv_get(f"form_retry:{fid}") == "0" and lane.db.kv_get(f"captcha_on_send:{fid}")
    assert lane.db.scalar("SELECT channel FROM firms WHERE id=?", (fid,)) != "form"


def test_refind_gives_script_only_captcha_firms_one_look(lane, site, browser):
    """Firms parked on 'none' ONLY for that script get FIND1's one more look; a CAPTCHA in the form never does."""
    import json
    from leadbot.forms import refind as RF
    from leadbot.forms.inspect import inspect_form
    good = add_firm(lane, site, "conv1_rc_unused.html", key="rc_park")
    bad = add_firm(lane, site, "conv1_rc_v3.html", key="rc_park_v3")
    for fid, sig in ((good, ["page:reCAPTCHA script, no other form on the page uses it"]),
                     (bad, ["form:reCAPTCHA tick box in the form", "form:reCAPTCHA frame in the form"])):
        lane.db.execute("UPDATE firms SET channel='none', form_notes=? WHERE id=?",
                        (json.dumps({"has_form": True, "captcha": True, "captcha_signals": sig}), fid))
        lane.db.log_event("form_skipped", fid, "forms", {"reason": "captcha form (we only use forms without a CAPTCHA)"})
    assert [r["id"] for r in RF.candidates(lane, 10)] == [good]
    out = RF.run(lane, inspect=lambda ctx, fid: inspect_form(ctx, fid, browser=browser))
    assert out["found"] == 1, out
    assert lane.db.scalar("SELECT channel FROM firms WHERE id=?", (good,)) == "form"
    assert lane.db.scalar("SELECT channel FROM firms WHERE id=?", (bad,)) == "none"


# ---------------------------------------------------------------- 13. email-lane firms kept out only by that script
def test_unemailed_email_lane_firms_parked_only_by_an_unused_script_get_their_form_back(lane, site, browser,
                                                                                         monkeypatch):
    """Lead 16 Dec: ~66 email-lane firms are there only because of 'reCAPTCHA script, no other form on the page uses
    it'. Never emailed -> one look; a usable form -> the forms lane (what Ray's target counts). Already emailed (an
    email drafted, queued or sent), a big block manager or a CAPTCHA in the form -> stay as they are."""
    import json
    from leadbot.checker import big_managers
    from leadbot.forms import refind as RF
    from leadbot.forms.inspect import inspect_form
    big_managers.ensure_columns(lane.db)
    monkeypatch.setattr(big_managers, "min_blocks", lambda ctx: 20)          # live: 20+ blocks get emails (off in tests)
    sig = {"has_form": True, "captcha": True, "captcha_signals": ["page:reCAPTCHA script, no other form on the page uses it"]}
    ids = {}
    for k, notes in (("fresh", sig), ("emailed", sig), ("big", sig),
                     ("inform", {**sig, "captcha_signals": ["form:reCAPTCHA tick box in the form"]})):
        fid = add_firm(lane, site, "conv1_rc_unused.html", key=f"eml_{k}")
        lane.db.execute("UPDATE firms SET channel='email', form_notes=? WHERE id=?", (json.dumps(notes), fid))
        ids[k] = fid
    lane.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status) VALUES (?,?,?,?,?)",
                   (ids["emailed"], "email", "first", "x", "queued"))
    lane.db.execute("UPDATE firms SET big_blocks=40 WHERE id=?", (ids["big"],))
    assert [r["id"] for r in RF.email_candidates(lane, 10)] == [ids["fresh"]]
    out = RF.run(lane, inspect=lambda ctx, fid: inspect_form(ctx, fid, browser=browser))
    assert out.get("email_found") == 1, out
    ch = {k: lane.db.scalar("SELECT channel FROM firms WHERE id=?", (v,)) for k, v in ids.items()}
    assert ch == {"fresh": "form", "emailed": "email", "big": "email", "inform": "email"}


# ---------------------------------------------------------------- 14. a phone country picker on another country
def test_phone_country_picker_on_germany_is_set_to_the_uk(lane, site, browser):
    """Live #778 wfs.uk.com: the picker said 'Germany (Deutschland): +49', so our number never passed their check.
    Now it is set to United Kingdom (true for us) the way a person does it, before our number goes in."""
    m = _send(lane, site, browser, "conv1_iti_de.html")
    assert m["status"] == "sent", (m["blocked_reason"],)
    posted = [b for p, b in Handler.posts if p == "/api/enquiry"]
    assert posted and posted[-1].get("country") == "gb", posted


def test_wpforms_conditional_required_fields_hidden_until_new_customer(lane, site, browser):
    """Live #778 wfs.uk.com: required fields hidden by their conditional logic made the browser's own check fail for
    ever on a novalidate form ('browser validation stopped the form', Send never pressed). Now: 'New Customer'
    (true for us), then the fields that appear are answered honestly (ConstFix Ltd, our postcode, sector Other)."""
    m = _send(lane, site, browser, "conv1_wpforms_conditional.html")
    assert m["status"] == "sent", (m["blocked_reason"],)
    b = [x for p, x in Handler.posts if p == "/api/enquiry"][-1]
    assert b.get("wpforms[fields][8]") == "New Customer", b
    assert b.get("wpforms[fields][7]") == "Other" and b.get("wpforms[fields][10]") and b.get("wpforms[fields][9]"), b


# ---------------------------------------------------------------- 15. a chat widget is never the form (R3 card 3)
def test_a_chat_widget_box_is_never_picked_and_the_real_form_is(lane, site, browser):
    """A chat widget that draws its box open on load (a Tawk-style container holding a message box): the bot never
    types into it (that would start a live chat); the firm's real form on the same page is still the one sent."""
    m = _send(lane, site, browser, "conv1_chat_widget.html")
    assert m["status"] == "sent", (m["blocked_reason"],)
    assert any(p == "/api/enquiry" for p, _ in Handler.posts)
    assert not any(p == "/api/chat-start" for p, _ in Handler.posts)


def test_a_page_with_only_a_chat_box_has_no_form(lane, site, browser):
    Handler.posts.clear()
    fid = add_firm(lane, site, "conv1_chat_widget.html?v=chatonly", key="chatonly")
    submit_due_forms(lane, 3, browser=browser, sleep=lambda s: None)
    # never the chat box: no chat started, none of our words in it (the finder may still find their real contact
    # page elsewhere on the site, as for any page without a form)
    assert not any(p == "/api/chat-start" or "chat_message" in b for p, b in Handler.posts), Handler.posts
    m = lane.db.one("SELECT mailbox FROM messages WHERE firm_id=? ORDER BY id DESC LIMIT 1", (fid,))
    assert m is None or "conv1_chat_widget" not in (m["mailbox"] or "")


def test_chat_frames_and_containers_are_recognised():
    from leadbot.forms import chat as CH
    for u in ("https://embed.tawk.to/abc/default", "https://secure.livechatinc.com/licence/1/v2/open_chat.cgi",
              "https://widget.intercom.io/widget/x", "https://js.driftt.com/core/chat", "https://client.crisp.chat/x",
              "https://app.hubspot.com/conversations-visitor/123/threads"):
        assert CH.is_chat_frame(u), u
    for u in ("https://www.firm.co.uk/contact", "https://js.hsforms.net/forms/embed/v2.js", "about:blank",
              "https://forms.office.com/r/x", "https://www.google.com/recaptcha/api2/anchor"):
        assert not CH.is_chat_frame(u), u


# ---------------------------------------------------------------- 16. Material UI: drawn Region list + privacy switch
@pytest.mark.xfail(reason="lead 16 Dec: the MUI fix is still in CONV1's worktree (release 6); test committed first",
                   strict=False)
def test_mui_region_list_and_privacy_switch_unlock_send(lane, site, browser):
    """Live #776 burstone.com: MUI 'Region *' (drawn list over a see-through required input, options in a pop-over at
    the end of the page) and an 'I accept the privacy policy' switch keep Send greyed out until both are set. The
    region gets the true answer (London), the privacy switch is ticked (Ray: privacy acceptances are ticked)."""
    m = _send(lane, site, browser, "conv1_mui.html")
    assert m["status"] == "sent", (m["blocked_reason"],)
    b = [x for p, x in Handler.posts if p == "/api/enquiry"][-1]
    assert b.get("region") == "London" and b.get("policy") == "on", b


@pytest.mark.parametrize("variant", ["", "?v=near"])
def test_a_popup_with_booking_buttons_is_never_taken_for_a_styled_list(lane, site, browser, variant):
    """Review A5: the styled-list fallback took whatever appeared after the click for the options - a promotion pop-up's
    'Book a call' / 'Schedule a meeting' (a link) - and answers.choose's 'any' picked 'Book a call'. Now only a group
    the control owns or one drawn next to it, never a link away or a submit button, and nothing that books."""
    m = _send(lane, site, browser, "conv1_promo_list.html" + variant)
    assert not [p for p, _ in Handler.posts if p == "/api/book"], Handler.posts      # nothing booked
    assert m is None or m["status"] != "sent"


def test_a_maps_notice_ok_button_is_never_taken_for_send(lane, site, browser):
    """Live #869 bearestateagents.co.uk (forms.outline): Send was a word-less picture button, and the Google map in the
    same contact box showed its 'can't load Google Maps' notice with an 'OK' button - taken for Send ('OK' is a Send
    word): nothing went, 'no confirmation and the form is unchanged'. A map's own controls are never Send."""
    m = _send(lane, site, browser, "conv1_map_send.html")
    assert m["status"] == "sent" and m["proof_level"] in ("server", "page"), (m["status"], m["blocked_reason"])
    assert [b for p, b in Handler.posts if p == "/api/enquiry"], Handler.posts


def test_a_title_list_gets_rays_own_title(lane, site, browser):
    """Live #811 wayoflife.com: 'Title is required' - a label-less drawn list of titles (Dr / Lady / Miss / Mrs / Ms / Mr
    / Mx / Other) nothing marked required. Ray's title is Mr (as for a plain <select> of titles): never 'Other' or
    the first one."""
    m = _send(lane, site, browser, "conv1_title_drawer.html")
    posts = [b for p, b in Handler.posts if p == "/api/enquiry"]
    assert posts and posts[-1].get("title") == "Mr", (m["status"], m["blocked_reason"], posts)


@pytest.mark.parametrize("variant", ["", "?v=req"])
def test_an_enquiry_type_that_says_who_the_sender_is_is_never_picked(lane, site, browser, variant):
    """Live #780 alixproperty.co.uk: 'Enquiry type' = 'Tenant looking to rent' / 'Landlord looking for a managing
    agent' - the topic rule picked the landlord one (a false statement about us). Never: left on its placeholder when
    optional; a required one has no honest answer (skipped, never pressed)."""
    m = _send(lane, site, browser, "conv1_role_topic.html" + variant)
    sent = [b for p, b in Handler.posts if p == "/submit"]
    assert not any(b.get("subject") in ("tenant", "landlord") for b in sent), sent
    if variant:
        assert not sent and (m is None or m["status"] != "sent"), dict(m) if m else None
    else:
        assert sent and m["status"] == "sent", (m["status"], m["blocked_reason"])


def test_a_bare_role_is_never_our_answer_to_who_we_are_or_what_our_enquiry_is(lane, site, browser):
    """Review S3 (5c06df6 blocked only 'role + seeking'): 'Are you a' [Landlord / Tenant / Buyer] -> Landlord, 'I am a'
    [Landlord / Tenant / Vendor] -> Landlord, 'Who are you?' [Property owner / Leaseholder / Managing agent] ->
    Managing agent, 'Enquiry type' [Landlord / Tenant] -> Landlord. Each says something untrue about ConstFix. Only a
    true answer (Contractor, Supplier, Business, Other...) is picked; with none, no answer (a required one: skipped)."""
    from leadbot.forms import answers as A
    from leadbot.forms.inspect import KIND_PREF, SELECT_PREF, _pick_option, pick_choice
    o = lambda *xs: [{"v": x, "t": x} for x in xs]                              # noqa: E731
    for opts, key in ((o("Landlord", "Tenant", "Buyer"), "are you a"), (o("Landlord", "Tenant", "Vendor"), "i am a"),
                      (o("Property owner", "Leaseholder", "Managing agent"), "who are you?"),
                      (o("Landlord", "Tenant"), "enquiry type"), (o("Landlords looking for management", "Tenants"),
                                                                       "enquiry type"),
                      (o("Property management company", "Landlord"), "your role")):
        assert A.choose(opts, key) == (None, "none"), (key, opts)
    assert A.choose(o("Landlord", "Tenant", "Contractor"), "who are you?") == ("Contractor", "who")
    assert A.choose(o("Property management company", "Business"), "who are you?") == ("Business", "who")
    assert A.choose(o("Lettings", "Sales", "Landlord services"), "enquiry type") == ("Lettings", "topic")   # topics stay
    assert A.choose(o("Yes", "No"), "are you a landlord?") == ("No", "yes_no")
    assert pick_choice(o("Managing agent", "Landlord"), SELECT_PREF, True) == (None, "none")
    assert _pick_option(o("Property management company"), KIND_PREF["who"]) is None
    m = _send(lane, site, browser, "conv1_role_topic.html?v=iam")
    assert not [b for p, b in Handler.posts if p == "/submit"], Handler.posts                 # never pressed
    assert m is None or m["status"] != "sent"


# ---------------------------------------------------------------- evidence for our-side failures (lead 16 Dec)
def _failed_event(ctx, fid):
    import json
    return json.loads(ctx.db.scalar("SELECT data FROM events WHERE firm_id=? AND type='form_failed' ORDER BY id DESC",
                                    (fid,)) or "{}")


def test_a_gravity_failure_names_the_flagged_box_their_message_and_our_answer(lane, site, browser):
    """Live #821 / #819 (Gravity Forms): 'error shown: gravity:There was a problem with your submission. Please review
    the fields below.' and nothing more - which box? Their AJAX answer re-draws the form (our marks gone). Now the
    attempt's failure record names it: label, type, our answer, their message for it."""
    m = _send(lane, site, browser, "conv1_gravity.html")
    assert m["status"] == "failed" and "gravity" in m["blocked_reason"], m["blocked_reason"]
    ev = _failed_event(lane, m["firm_id"])
    line = ev.get("evidence") or ""
    assert "Your Contact Number (tel; ours: '" in line and "3290" in line, line
    assert "they said: Phone format: (###) ###-####" in line and "their page drew the form again" in line, line
    assert [f["label"] for f in ev["flagged"]] == ["Your Contact Number"], ev["flagged"]
    assert ev["flagged"][0]["how"] == "aria-invalid/field marked" and ev["flagged"][0]["ours"].startswith("'")
    assert m["blocked_reason"].split("\n")[0] == m["blocked_reason"]          # the reason itself is unchanged


def test_how_did_you_find_us_gets_the_honest_search_engine_answer(lane, site, browser):
    """Lead 16 Dec (#821 lease-extension 'How Did You Find Us?*'): 'Google/Other Search Engine' is how we found them -
    not 'Website' (first in their list), never a named referrer."""
    from leadbot.forms import answers as A
    m = _send(lane, site, browser, "conv1_gravity.html?v=ok")
    sent = [b for p, b in Handler.posts if p == "/api/enquiry"]
    assert m["status"] == "sent" and sent and sent[-1].get("input_8") == "Google/Other Search Engine", (m["status"], sent)
    o = lambda *xs: [{"v": x, "t": x} for x in xs]                              # noqa: E731
    assert A.choose(o("Recommendation", "Word of mouth", "Other"), "how did you hear about us") == ("Other", "heard")
    assert A.choose(o("Recommendation", "Rightmove", "Zoopla"), "how did you hear about us") == (None, "none")


def test_send_that_leaves_nothing_records_where_the_requests_after_the_click_went(lane, site, browser):
    """Live #891 abelsresidential / #864 vvproperties: 'no confirmation and the form is unchanged', nothing left the
    browser, busy 30-50 s - was a third-party step (hCaptcha, a form service) involved? Now the attempt's failure
    record lists the hosts the requests after the click went to and how each ended (hosts only, no paths or bodies)."""
    m = _send(lane, site, browser, "conv1_busy_send.html")
    assert m["status"] == "failed", (m["status"], m["blocked_reason"])
    net = _failed_event(lane, m["firm_id"]).get("net_after_send") or ""
    assert "localhost: " in net and "failed" in net and "/api/v1" not in net, net


@pytest.mark.parametrize("page,want", [
    ("conv1_aspnet_val.html", ["Membership number (text; ours: ", "they said: Membership number is required (6 digits); "
                                                                   "asp.net validator)"]),
    ("conv1_cf7_tip.html", ["Membership ID (text; ours: ", "they said: Please enter your 6-digit membership ID.; "
                                                           "aria-invalid/error class)"]),
    ("conv1_html5_pattern.html", ["Email (email; ours: 'sales@constfix.co.uk'; they said: ", "browser :invalid)"]),
])
def test_cf7_aspnet_and_browser_checks_name_the_flagged_box(lane, site, browser, page, want):
    """Lead 16 Dec: Contact Form 7's marks, ASP.NET validators (data-val-controltovalidate) and the browser's own
    :invalid also say which box stopped the form, with our answer and their words."""
    m = _send(lane, site, browser, page)
    assert m["status"] == "failed", (m["status"], m["blocked_reason"])
    line = _failed_event(lane, m["firm_id"]).get("evidence") or ""
    assert all(w in line for w in want), line


# ---------------------------------------------------------------- 17. one rule for CAPTCHA forms, whenever it shows
@pytest.mark.captcha_queue_off
@pytest.mark.parametrize("addr", [True, False])
def test_confirm_human_after_send_takes_the_same_route_as_a_captcha_form_at_check_time(lane, site, browser, addr):
    """Lead 16 Dec: at check time a CAPTCHA form goes to the email lane when an address passes the email rules; a
    'confirm you're human' refusal after Send sent the firm to Ray's CAPTCHA queue and from there to 'none'. Now one
    rule: email when the address passes every email rule, else none (queue off, as live)."""
    fid = add_firm(lane, site, "proof.html?p=human", key=f"human{int(addr)}")
    if addr:
        _good_contact(lane, fid, f"info@human{int(addr)}.test")
    submit_due_forms(lane, 3, browser=browser, sleep=lambda s: None)
    m = lane.db.one("SELECT * FROM messages WHERE firm_id=? ORDER BY id DESC LIMIT 1", (fid,))
    assert m["blocked_reason"].startswith("CAPTCHA refused"), m["blocked_reason"]
    assert lane.db.scalar("SELECT channel FROM firms WHERE id=?", (fid,)) == ("email" if addr else "none")


@pytest.mark.captcha_queue_off
def test_captcha_route_never_emails_a_broken_firewalled_or_no_sales_firm(fctx):
    import json
    from leadbot.checker.recheck import captcha_route
    from leadbot.forms import prefilter as PF
    ids = {}
    for k, notes in (("ok", {}), ("fw", {"form_problem": "their firewall turned the form away (HTTP 403)"}),
                     ("nosales", {"no_solicitation": True}), ("broken", {})):
        fid = fctx.db.insert("INSERT INTO firms(name, domain, source, status, channel, form_notes) VALUES (?,?,?,?,?,?)",
                             (k, f"{k}.test", "test", "verified", "form", json.dumps(notes)))
        _good_contact(fctx, fid, f"info@{k}.test")
        ids[k] = fid
    fctx.db.kv_set(f"{PF.FILTER}{ids['broken']}", json.dumps({"kind": "broken", "why": "x", "at": "2026-12-15",
                                                              "until": "2027-02-13"}))
    assert {k: captcha_route(fctx, v) for k, v in ids.items()} == {"ok": "email", "fw": "none", "nosales": "none",
                                                                   "broken": "none"}
