"""IMP3 (16 Dec): nightly form failure report - groups the day's failed/blocked forms by what went wrong, split into
our side / their side / unclear, marks kinds not seen before, and stays read-only from the command line."""
import json
from datetime import datetime

import pytest

from deploy.updater import core
from leadbot.tools import failure_report as fr

NOW = datetime(2026, 12, 16, 6, 45)

# Real reasons from the live server (15 Dec 21:00-22:30 UK), one per kind.
LIVE = {
    "error or validation message: 'Verification Please confirm you're human.'": "human_check",
    "the site's own email is broken – they never got it (Contact Form 7: mail_failed)": "their_mail",
    "error or validation message: 'Message could not be sent. PHPMailer Error: SMTP Error: Could not authenticate.'":
        "their_mail",
    "the site said no: 'Email sending is not configured.'": "their_mail",
    "error shown: generic:Email configuration is incomplete. Please contact the site administrator.": "their_mail",
    "the site said no: 'Sorry, your request could not be sent. Please email hello@se'": "their_mail",
    "error or validation message: 'We couldn’t send your message. Please try again or call us directly.'": "their_mail",
    "the site's server refused it (Contact Form 7, HTTP 403)": "their_firewall",
    "error shown: generic:Error! There was an error sending your message. Server Error 403 Forbidden You d":
        "their_firewall",
    "form service refused it (HTTP 403)": "their_firewall",
    "error or validation message: 'Server Error 404 Page Not Found This page either doesn't exist'": "their_address",
    "the site's server refused it (HTTP 409)": "their_address",
    "the site's server refused it (HTTP 500)": "their_server",
    "error or validation message: 'Network error. Please try again or call us.'": "their_server",
    "the site said no (Elementor: 'Your submission failed because of a server error. Your submi": "their_server",
    "error or validation message: 'Please refresh the page and try again. SUBMIT'": "stale_page",
    "error or validation message: 'Please select an interest'": "choice_missing",
    "browser validation stopped the form: Survey Type: ('Please select an item in the list.'); left empty: Survey Type:":
        "choice_missing",
    "required fields we can't fill honestly: Postcode": "cant_answer",
    "error shown: gravity:There was a problem with your submission. Please review the fields below. Prefer":
        "validation_failed",
    "error or validation message: 'This field is required.'; left empty: Email": "required_missing",
    "the site said no: 'user.email or user.mobile is required'": "required_missing",
    "error or validation message: 'We could not submit your enquiry just now. Please try again in a moment.'; "
    "left empty: Website": "required_missing",
    "not sent: TimeoutError: Locator.fill: Timeout 15000ms exceeded.\nCall log:\n  - waiting for locator(\"x\")":
        "box_unreachable",
    "not sent: Error: Locator.check: Element is outside of the viewport\nCall log:": "box_unreachable",
    "multi-step form: never reached a message box": "multi_step",
    "message box too small (max 180 characters)": "box_too_small",
    "no confirmation and the form is unchanged (the Send button went grey and stayed grey)": "send_grey",
    "the Send button stayed greyed out – their form didn't accept our entries (no box flagged: probably a hidden check)":
        "send_grey",
    "no confirmation and the form is unchanged": "send_did_nothing",
    "no confirmation and the form is unchanged; left empty: Leave this field empty": "send_did_nothing",   # honeypot
    "error or validation message: 'ERROR - TRY AGAIN'": "site_said_try_again",
    "the site said no: 'Something went wrong.'": "site_said_try_again",
    "error or validation message": "site_error_no_text",
}
NOT_ATTEMPTS = ["stopped while pacing", "assist: not sent (closed by Ray)", "body: never 'Home Counties'",
                "fact looks like marketing fluff (boilerplate, a person, an address, a listing or fluff; needs re-check)",
                "superseded: re-checked after quality fixes", "sample for Ray (not sent)", None, ""]


@pytest.mark.parametrize("reason,key", list(LIVE.items()))
def test_every_live_reason_lands_in_the_right_group(reason, key):
    got = fr.classify(reason)
    assert got and got[0] == key, (reason, got)


@pytest.mark.parametrize("reason", NOT_ATTEMPTS)
def test_non_attempts_are_left_out(reason):
    assert fr.classify(reason) is None


def test_sides_follow_whose_fault_it_is():
    side = {k: s for k, _, s, _ in fr.GROUPS}
    assert {side[k] for k in ("human_check", "their_mail", "their_firewall", "their_address", "their_server",
                              "mailto")} == {"their"}
    assert {side[k] for k in ("required_missing", "choice_missing", "wrong_format", "box_unreachable",
                              "multi_step", "send_did_nothing", "stale_page")} == {"our"}


def test_unknown_reason_groups_by_the_sites_own_words():
    a = fr.classify("error or validation message: 'Our office is closed for 2026, call 0207 123 4567'")
    b = fr.classify("error or validation message: 'Our office is closed for 2027, call 0208 999 1111'")
    assert a[0].startswith("other:") and a[0] == b[0] and a[2] == "unclear"
    assert "Our office is closed" in a[1]


def test_site_words_hide_email_addresses():
    assert fr.site_words("the site said no: 'Please email chris@brenroseproperty.co.uk instead'") == \
        "Please email <their email> instead"


def _firm(ctx, dom):
    return ctx.db.insert("INSERT INTO firms(name, domain, source, status) VALUES (?, ?, 'test', 'verified')",
                         (dom.split(".")[0].title() + " Ltd", dom))


def _msg(ctx, fid, status, reason, when="2026-12-16 01:00:00"):
    ctx.db.execute("INSERT INTO messages(firm_id, channel, kind, status, blocked_reason, body, created_at) "
                   "VALUES (?, 'form', 'first', ?, ?, 'x', ?)", (fid, status, reason, when))


@pytest.fixture
def day(ctx):
    for i in range(5):
        _msg(ctx, _firm(ctx, f"ok{i}.co.uk"), "sent", None)
    for d in ("ledra.co.uk", "yoirei.co.uk", "stj.co.uk"):
        _msg(ctx, _firm(ctx, d), "failed", "error or validation message: 'Verification Please confirm you're human.'")
    for d in ("boxfresh.co.uk", "apts4all.co.uk"):
        _msg(ctx, _firm(ctx, d), "failed", "no confirmation and the form is unchanged")
    _msg(ctx, _firm(ctx, "easylet.co.uk"), "failed",
         "error or validation message: 'Message could not be sent. PHPMailer Error: SMTP Error: Could not authenticate.'")
    _msg(ctx, _firm(ctx, "paced.co.uk"), "blocked", "stopped while pacing")                    # not an attempt
    _msg(ctx, _firm(ctx, "old.co.uk"), "failed", "multi-step form: never reached a message box",
         when="2026-12-14 01:00:00")                                                         # outside 24 h
    return ctx


def test_build_counts_tries_sides_and_examples(day):
    rep = fr.build(day.db, 24, NOW)
    assert (rep["tries"], rep["sent"], rep["failed"]) == (11, 5, 6)
    assert rep["sides"] == {"our": 2, "their": 4, "unclear": 0}
    top = rep["groups"][0]
    assert top["key"] == "human_check" and top["n"] == 3 and len(top["examples"]) == 3
    assert all(not g["new"] for g in rep["groups"])                      # nothing remembered yet: nothing called new
    text = fr.render(rep)
    assert text.startswith("🧯 Form failures, last 24 h: 6 of 11 tries (55%)")
    assert "Our side (the bot got it wrong):" in text and "Their side (the site failed or refused):" in text
    assert "3 × Hidden 'confirm you're human' check" in text and "paced.co.uk" not in text and "old.co.uk" not in text


def test_nightly_remembers_groups_and_marks_new_ones(day):
    sent = []

    class N:
        def send(self, text, **kw):
            sent.append(text)
    day.notifier = N()
    first = fr.nightly(day, 24, NOW)
    seen = json.loads(day.db.kv_get(fr.SEEN_KEY))
    assert set(seen) == {"human_check", "send_did_nothing", "their_mail"} and "🆕" not in first
    assert sent == [first]
    ev = json.loads(day.db.scalar("SELECT data FROM events WHERE type='failure_report'"))
    assert ev["failed"] == 6 and ev["new"] == []
    _msg(day, _firm(day, "crown.co.uk"), "failed", "error or validation message: 'Please enter a valid number.'",
         when="2026-12-17 01:00:00")
    second = fr.nightly(day, 24, datetime(2026, 12, 17, 6, 45))
    assert "🆕 1 × An answer was in the wrong format" in second
    assert "wrong_format" in json.loads(day.db.kv_get(fr.SEEN_KEY))


def test_quiet_day_sends_nothing(ctx):
    sent = []

    class N:
        def send(self, text, **kw):
            sent.append(text)
    ctx.notifier = N()
    assert fr.nightly(ctx, 24, NOW).startswith("🧯 Form failures, last 24 h: none") and sent == []


def test_forms_text_shows_the_top_groups(day, monkeypatch):
    from leadbot import report
    monkeypatch.setattr(fr, "datetime", type("D", (), {"now": staticmethod(lambda tz=None: NOW)}))
    text = report.forms_text(day)
    assert "🧯 Failures last 24 h: 6 (our side 2, their side 4, unclear 0)" in text


def test_cli_is_read_only_and_prints(day, tmp_path, capsys, monkeypatch):
    path = day.db.scalar("PRAGMA database_list", default=None)
    db_file = [r[2] for r in day.db.all("PRAGMA database_list")][0]
    before = day.db.kv_get(fr.SEEN_KEY)
    monkeypatch.setattr(fr, "datetime", type("D", (), {"now": staticmethod(lambda tz=None: NOW)}))
    assert fr.main(["--db", db_file, "--hours", "24", "--top", "5"]) == 0
    out = capsys.readouterr().out
    assert "6 of 11 tries" in out and day.db.kv_get(fr.SEEN_KEY) == before is None
    del path


def test_diagnostics_allow_only_the_safe_options():
    cmds = core.parse_request("leadbot tools.failure_report --hours 24 --top 10\n")
    assert cmds[0].args == ["tools.failure_report", "--hours", "24", "--top", "10"]
    for bad in ("leadbot tools.failure_report --db /data/leadbot.sqlite3",
                "leadbot tools.failure_report --hours 999",
                "leadbot tools.failure_report --top 0",
                "leadbot tools.failure_report --apply"):
        with pytest.raises(core.RequestRejected):
            core.parse_request(bad)


def test_job_is_scheduled_after_the_night():
    from leadbot import main
    jobs = {j.name: j for j in main.build_jobs()} if hasattr(main, "build_jobs") else None
    if jobs is None:
        src = open(main.__file__).read()
        assert 'Job("failure_report", job_failure_report, at="06:45", pausable=False)' in src
    else:
        assert jobs["failure_report"].at == "06:45"
    assert "tools.failure_report" in main.PREIMPORT
