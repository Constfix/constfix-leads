"""Did it really send? Form-builder success / error patterns, the 'probably sent' grey zone, failures that keep the
firm as a form lead, messages fitted to short boxes, and enquiry-type dropdowns."""
import json
from datetime import timedelta
from pathlib import Path

import pytest

import leadbot.forms.submit as S
from leadbot.facts import OPT_OUT_LINE, SAFE_OPT_OUT, check_form_message
from leadbot.forms import submit_due_forms
from tests.test_forms import BODY, TUESDAY_10AM, Handler, add_firm, browser, fctx, site  # noqa: F401  fixtures


@pytest.fixture
def live(fctx, monkeypatch):
    fctx.settings.dry_run = False
    monkeypatch.setattr(S, "SUBMIT_BUDGET_S", 18)            # waits 3 s for a result instead of 20 (grey zone tests)
    monkeypatch.setattr(S, "QUIET_GIVE_UP_S", 3.0)     # APP1 suite speed: local fixture sites answer within 1 s
    monkeypatch.setattr(S, "RESUBMIT_WAIT_S", 3.0)     # (live: 8 s each)
    return fctx


def _run(ctx, browser):
    return submit_due_forms(ctx, 5, browser=browser, sleep=lambda s: None)


def _msg(ctx, fid):
    return ctx.db.one("SELECT * FROM messages WHERE firm_id=? ORDER BY id DESC LIMIT 1", (fid,))


@pytest.mark.parametrize("p,marker", [
    ("cf7_event", "cf7:mailsent"), ("cf7_class", "cf7:sent"), ("wpforms", "wpforms"), ("gravity", "gravity"),
    ("elementor", "elementor"), ("ninja", "ninja"), ("formidable", "formidable"), ("squarespace", "squarespace"),
    ("wix", "wix"), ("webflow", "webflow"), ("hubspot", "hubspot"),
    ("redirect_thankyou", "redirected to /thank-you/"), ("redirect_query", "sent=1")])
def test_sent_patterns(live, site, browser, p, marker):
    fid = add_firm(live, site, f"patterns.html?p={p}", key=f"pat_{p}")
    c = _run(live, browser)
    assert c["sent"] == 1, c
    m = _msg(live, fid)
    assert m["status"] == "sent" and m["blocked_reason"] is None and m["sent_at"]
    ev = json.loads(live.db.one("SELECT data FROM events WHERE type='form_sent' AND firm_id=?", (fid,))["data"])
    assert marker in ev["detail"], ev
    assert m["screenshot_path"] and Path(m["screenshot_path"]).exists()                 # after-shot for every send
    assert live.db.scalar("SELECT status FROM firms WHERE id=?", (fid,)) == "contacted"
    assert any(path == "/api/enquiry" for path, _ in Handler.posts)


@pytest.mark.parametrize("p,marker", [
    ("cf7_invalid", "cf7:"), ("wpforms_error", "wpforms"), ("gravity_error", "gravity"),
    ("elementor_error", "elementor"), ("webflow_fail", "webflow"), ("hubspot_error", "hubspot")])
def test_failed_patterns_keep_the_form_lead(live, site, browser, p, marker):
    fid = add_firm(live, site, f"patterns.html?p={p}", key=f"pat_{p}")
    c = _run(live, browser)
    assert c["failed"] == 1, c
    m = _msg(live, fid)
    assert m["status"] == "failed" and marker in m["blocked_reason"], m["blocked_reason"]
    assert Path(m["screenshot_path"]).exists()
    f = live.db.one("SELECT status, channel FROM firms WHERE id=?", (fid,))
    assert (f["status"], f["channel"]) == ("verified", "form")                         # still a form lead
    # one more try either way: another day, or (their own "something went wrong / try again" words, def6881) on a
    # freshly loaded page 15 minutes later
    assert live.db.kv_get(f"form_retry:{fid}") == "1" or live.db.kv_get(f"form_retry_at:{fid}")


def test_grey_zone_form_cleared_is_sent_unconfirmed(live, site, browser):
    fid = add_firm(live, site, "patterns.html?p=grey_cleared", key="grey1")
    c = _run(live, browser)
    assert c["sent_unconfirmed"] == 1 and c["sent"] == 0, c
    m = _msg(live, fid)
    assert m["status"] == "sent" and m["blocked_reason"].startswith("sent_unconfirmed: form cleared")
    assert S.attempts_today(live) == 1 and S.done_today(live) == 0    # a click, but not accepted (Ray 02:41)
    assert live.db.scalar("SELECT COUNT(*) FROM events WHERE type='form_sent_unconfirmed' AND firm_id=?", (fid,)) == 1
    assert Path(m["screenshot_path"]).exists()
    live.now = lambda: TUESDAY_10AM + timedelta(days=15)                               # rotates like a send
    assert fid in [r["id"] for r in S.rotation_due(live, 10)]


@pytest.mark.slow                        # B6: 15 s+ of real time; still in every full run
def test_nothing_happens_fails_then_retries_once_then_gives_up_clearly(live, site, browser, monkeypatch):
    fid = add_firm(live, site, "patterns.html?p=grey_nothing", key="grey2")
    assert _run(live, browser)["failed"] == 1
    assert "form is unchanged" in _msg(live, fid)["blocked_reason"]
    assert live.db.scalar("SELECT channel FROM firms WHERE id=?", (fid,)) == "form"
    assert _run(live, browser)["failed"] == 0                                           # not twice in one day
    live.now = lambda: TUESDAY_10AM + timedelta(days=1)
    # CONV1 retry gate: the same page with the same code does the same - no retry until a release fixes the class
    assert _run(live, browser)["failed"] == 0
    from leadbot.forms import retry_gate as RG
    monkeypatch.setitem(RG.FIX_MARK, "send_did_nothing", "2026-12-17-fix")
    assert _run(live, browser)["failed"] == 1                                           # the one retry (fixed code)
    f = live.db.one("SELECT channel FROM firms WHERE id=?", (fid,))
    assert f["channel"] == "none"
    why = json.loads(live.db.one("SELECT data FROM events WHERE type='form_given_up' AND firm_id=?", (fid,))["data"])
    assert why["reason"].startswith("gave up: form failed twice")
    assert live.db.scalar("SELECT COUNT(*) FROM events WHERE type='form_skipped' AND firm_id=? "
                          "AND data LIKE '%gave up%'", (fid,)) == 1                       # shows in the report


def test_thanks_url_whole_words_only():
    for u in ("/thank-you/", "/thanks", "/contact/?sent=1", "/contact?success=true", "/confirmation", "/done"):
        assert S.THANKS_URL.search(u), u
    for u in ("/consent-form", "/representatives", "/contact-us", "/sentinel-house"):
        assert not S.THANKS_URL.search(u), u


# ---------------------------------------------------------------- short message boxes
def test_fit_message_keeps_whole_sentences_and_the_opt_out():
    from leadbot.facts import MAY_NAME_CLIENTS
    from leadbot.outreach_mail.writer import ANGLES, INTRO, compose
    c = MAY_NAME_CLIENTS[:4]
    line, ask = ANGLES["approved_contractor"]
    body = compose(None, [f"I saw that Acme Blocks manages 40 blocks across Hackney and Islington. {INTRO} already "
                          f"working for {', '.join(c[:-1])} and {c[-1]}.", f"{line} {ask}"], "form")
    assert S.fit_message(body, 2000) == body and S.fit_message(body, None) == body
    for n in (500, 400, 300, 260):
        f = S.fit_message(body, n)
        assert f and S._box_len(f) <= n and OPT_OUT_LINE in f and ask in f and check_form_message(f).ok, n
        from leadbot.outreach_mail.writer import FORM_SIGN
        sig_lines = set(FORM_SIGN.split("\n")) | {"Ray, ConstFix Ltd · 020 3290 8568 · constfix.co.uk"}
        for part in f.split("\n"):
            assert not part or part in sig_lines or part.endswith((".", "?", ",", "Ltd")), part   # no cut sentences
    assert S.fit_message(body, 200) is None


def test_short_box_gets_the_short_version(live, site, browser):
    fid = add_firm(live, site, "shortbox.html")
    assert _run(live, browser)["sent"] == 1
    posted = dict(Handler.posts)["/submit"]
    msg = posted["message"].replace("\r\n", "\n")
    assert len(msg) <= 300 and SAFE_OPT_OUT in msg and msg != BODY.strip()
    assert posted["subject"] == "Contractor enquiry"                                     # 34 chars won't fit 20
    assert _msg(live, fid)["body"] == msg                                                # the record matches
    assert live.db.scalar("SELECT COUNT(*) FROM events WHERE type='form_message_shortened' AND firm_id=?", (fid,)) == 1


def test_tiny_box_is_skipped_with_a_clear_reason(live, site, browser):
    fid = add_firm(live, site, "tinybox.html")
    assert _run(live, browser)["skipped"] == 1
    ev = json.loads(live.db.one("SELECT data FROM events WHERE type='form_skipped' AND firm_id=?", (fid,))["data"])
    assert ev["reason"] == "message box too small (max 120 characters)"
    assert not Handler.posts


# ---------------------------------------------------------------- enquiry-type dropdowns
def test_dropdown_picks_contractor_over_landlord_tenant_valuation(live, site, browser):
    add_firm(live, site, "dropdowns.html")
    assert _run(live, browser)["sent"] == 1
    assert dict(Handler.posts)["/submit"]["who"] == "sup"


def test_required_dropdown_with_only_odd_options_still_gets_an_answer(live, site, browser):
    """'I am a: Report a repair / Make a complaint' (Ray 15 Dec: answer it, don't skip): the repairs one is the
    closest to what we do."""
    add_firm(live, site, "dropdowns_unfit.html")
    assert _run(live, browser)["sent"] == 1
    assert dict(Handler.posts)["/submit"]["who"] == "Report a repair"


def test_choice_tiers():
    from leadbot.forms.inspect import SELECT_PREF, pick_choice

    def opts(*ts):
        return [{"v": "", "t": "Please choose"}] + [{"v": t, "t": t} for t in ts]
    assert pick_choice(opts("Valuation", "Landlord", "Tenant", "General enquiry"), SELECT_PREF, True) == \
        ("General enquiry", "preferred")
    assert pick_choice(opts("Sales", "Lettings", "Other"), SELECT_PREF, True)[0] == "Other"
    assert pick_choice(opts("Block management", "Lettings"), SELECT_PREF, True) == ("Block management", "neutral")
    # never a client identity / request (15 Dec): no landlord / tenant / valuation, even as a last resort
    assert pick_choice(opts("Valuation", "Tenant", "Landlord"), SELECT_PREF, True) == (None, "none")
    assert pick_choice(opts("Buyer", "Seller", "Lettings"), SELECT_PREF, True) == ("Lettings", "last_resort")
    assert pick_choice(opts("Landlord", "Tenant"), SELECT_PREF, False) == (None, "none")       # optional: leave it
    assert pick_choice(opts("Report a repair", "Complaint"), SELECT_PREF, True) == (None, "none")


def test_failed_form_is_not_a_contact_but_probable_sends_are(live, site, browser):
    from leadbot.checker.gate import touches
    bad = add_firm(live, site, "patterns.html?p=wpforms_error", key="nf1")
    grey = add_firm(live, site, "patterns.html?p=grey_cleared", key="nf2")
    _run(live, browser)
    assert _msg(live, bad)["sent_at"] is None and _msg(live, grey)["sent_at"]
    firm = lambda i: live.db.one("SELECT * FROM firms WHERE id=?", (i,))
    assert touches(live, firm(bad))[0] == [] and len(touches(live, firm(grey))[0]) == 1
    live.now = lambda: TUESDAY_10AM + timedelta(days=1)
    assert bad in [r["id"] for r in S.pick_firms(live, 10)]                              # retried as a new firm
    assert grey not in [r["id"] for r in S.pick_firms(live, 10)]
