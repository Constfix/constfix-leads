"""INV3 (15 Dec investigation): honest form tracking. Patterns are the live ones from the server diagnostics
(diag/results/20261215-2135-inv3-db.log and 20261215-2148-inv3-evidence.log): legacy rows with no proof level,
server / page / redirect evidence, an Ninja Forms thank-you that promised a confirmation email, mail-broken refusals,
replies matched to firms, and an autoack misfiled as 'certs'."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from leadbot.forms import tracking as T
from leadbot.proof_words import level_of

NOW = datetime(2026, 12, 15, 21, 30, tzinfo=timezone.utc)


def _firm(ctx, name, domain):
    return ctx.db.insert("INSERT INTO firms(name, domain, source, status) VALUES (?,?,?,?)",
                         (name, domain, "test", "contacted"))


def _msg(ctx, fid, status, sent_at, reason=None, level=None, text=None, net=None, created=None):
    return ctx.db.insert(
        "INSERT INTO messages(firm_id, channel, kind, mailbox, body, status, blocked_reason, sent_at, created_at, "
        "proof_level, proof_text, proof_net) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (fid, "form", "first", "https://x/contact", "hello", status, reason, sent_at, created or sent_at or
         "2026-12-15 15:00:00", level, text, net))


def _event(ctx, typ, fid, mid, **data):
    ctx.db.log_event(typ, fid, "forms", {"message_id": mid, **data})


def _reply(ctx, fid, mid, category, received_at):
    return ctx.db.insert("INSERT INTO replies(firm_id, message_id, mailbox, category, received_at) VALUES (?,?,?,?,?)",
                         (fid, mid, "sales", category, received_at))


def _row(ctx, mid):
    return dict(ctx.db.one("SELECT * FROM messages WHERE id=?", (mid,)))


@pytest.fixture
def live(ctx):
    """A small copy of 15 Dec: what the dashboard called '7 confirmed'."""
    f = {k: _firm(ctx, k, f"{k}.co.uk") for k in
         ("legacy_page", "legacy_cf7", "legacy_redirect", "legacy_unconf", "server", "ninja", "page_neg",
          "broken", "notclicked", "fill_timeout", "acked", "nothing", "pacing")}
    m = {}
    m["legacy_page"] = _msg(ctx, f["legacy_page"], "sent", "2026-12-15 14:36:05")
    _event(ctx, "form_sent", f["legacy_page"], m["legacy_page"], detail="success message seen", submitted=True)
    m["legacy_cf7"] = _msg(ctx, f["legacy_cf7"], "sent", "2026-12-15 14:46:03")
    _event(ctx, "form_sent", f["legacy_cf7"], m["legacy_cf7"], detail="confirmation shown: cf7:sent", submitted=True)
    m["legacy_redirect"] = _msg(ctx, f["legacy_redirect"], "sent", "2026-12-15 14:42:54")
    _event(ctx, "form_sent", f["legacy_redirect"], m["legacy_redirect"], detail="redirected to /thank-you.html")
    m["legacy_unconf"] = _msg(ctx, f["legacy_unconf"], "sent", "2026-12-15 14:34:39",
                              reason="sent_unconfirmed: left the form page, no confirmation and no error")
    _event(ctx, "form_sent_unconfirmed", f["legacy_unconf"], m["legacy_unconf"],
           detail="left the form page, no confirmation and no error")
    m["server"] = _msg(ctx, f["server"], "sent", "2026-12-15 18:53:00", level="server",
                       text="Thank you for your message. It has been sent.", net="Contact Form 7: mail_sent")
    m["ninja"] = _msg(ctx, f["ninja"], "sent", "2026-12-15 16:49:00", level="server",
                      text="Form submitted successfully. A confirmation email was sent to you.",
                      net="Ninja Forms: accepted")
    m["page_neg"] = _msg(ctx, f["page_neg"], "sent", "2026-12-15 17:22:00", level="page",
                         text="Thank you — we have your details.", net="the site took the form (HTTP 200)")
    m["broken"] = _msg(ctx, f["broken"], "failed", None, created="2026-12-15 15:01:00",
                       reason="error shown: generic:Message could not be sent. Error: SMTP Error: Could not authenticate.",
                       level="failed")
    _event(ctx, "form_failed", f["broken"], m["broken"], detail="error shown: generic:SMTP Error", submitted=True)
    m["notclicked"] = _msg(ctx, f["notclicked"], "failed", None, created="2026-12-15 19:05:00",
                           reason="browser validation stopped the form: Full Name* ('Please fill out this field.')")
    _event(ctx, "form_failed", f["notclicked"], m["notclicked"], detail="browser validation stopped the form",
           submitted=False)
    m["fill_timeout"] = _msg(ctx, f["fill_timeout"], "blocked", None, created="2026-12-15 20:21:00",
                             reason="not sent: TimeoutError: Locator.fill: Timeout 15000ms exceeded.")
    m["nothing"] = _msg(ctx, f["nothing"], "failed", None, created="2026-12-15 15:09:00",
                        reason="no confirmation and the form is unchanged", level="failed")
    _event(ctx, "form_failed", f["nothing"], m["nothing"], detail="no confirmation and the form is unchanged",
           submitted=True)
    m["pacing"] = _msg(ctx, f["pacing"], "blocked", None, created="2026-12-15 16:00:00", reason="stopped while pacing")
    m["acked"] = _msg(ctx, f["acked"], "sent", "2026-12-15 18:55:00", level="email",
                      text="Thank you for your message.", net="email: acked.co.uk 'Your Enquiry'; Fluent Forms: success")
    m["acked_reply"] = _reply(ctx, f["acked"], m["acked"], "autoack", "2026-12-15 18:58:00")
    return f, m


def test_legacy_sent_row_without_any_evidence_becomes_unconfirmed(ctx):
    """proof_words.level_of shows 'sent' + no stored level as 'page' (confirmed). The backfill stores the level the
    row's own event proved, and 'unconfirmed' when there is no evidence at all - never 'confirmed' with nothing."""
    fid = _firm(ctx, "Nothing Stored", "nothing.co.uk")
    mid = _msg(ctx, fid, "sent", "2026-12-15 14:40:00")                   # no proof, no event
    assert level_of("sent", None, None) == "page"
    T.refresh(ctx, since="2026-12-15 00:00:00", now=NOW)
    r = _row(ctx, mid)
    assert r["proof_level"] == "unconfirmed" and r["track_state"] == "submitted"
    assert level_of(r["status"], r["blocked_reason"], r["proof_level"]) == "unconfirmed"


def test_evidence_from_detail_reads_the_old_event_words():
    assert T.evidence_from_detail("success message seen") == ("page", "page_text")
    assert T.evidence_from_detail("confirmation shown: cf7:mailsent") == ("server", "server")
    assert T.evidence_from_detail("confirmation shown: generic:Thank you") == ("page", "page_text")
    assert T.evidence_from_detail("redirected to /thanks/") == ("page", "redirect")
    assert T.evidence_from_detail("server accepted (Formspree: accepted (HTTP 200))") == ("server", "server")
    assert T.evidence_from_detail("left the form page, no confirmation and no error")[0] == "unconfirmed"
    assert T.evidence_from_detail("") == (None, None)


def test_refresh_states_and_backfill(ctx, live):
    f, m = live
    counts = T.refresh(ctx, since="2026-12-15 00:00:00", now=NOW)
    r = {k: _row(ctx, v) for k, v in m.items() if k != "acked_reply"}
    assert r["legacy_page"]["track_state"] == "accepted" and r["legacy_page"]["accept_by"] == "page_text"
    assert r["legacy_page"]["proof_level"] == "page"                         # backfilled from its own event
    assert r["legacy_cf7"]["accept_by"] == "server" and r["legacy_cf7"]["proof_level"] == "server"
    assert r["legacy_cf7"]["provider"] == "Contact Form 7"
    assert r["legacy_redirect"]["accept_by"] == "redirect"
    assert r["legacy_unconf"]["track_state"] == "submitted" and r["legacy_unconf"]["proof_level"] == "unconfirmed"
    assert r["server"]["track_state"] == "accepted" and r["server"]["ack_expect"] == "unlikely"   # CF7 default
    assert "Contact Form 7" in r["server"]["ack_expect_why"]
    assert r["acked"]["ack_expect"] == "likely" and r["page_neg"]["ack_expect"] == "unknown"   # Fluent / no tool
    assert r["ninja"]["ack_expect"] == "yes" and "confirmation email" in r["ninja"]["ack_expect_why"]
    assert r["ninja"]["provider"] == "Ninja Forms"
    assert r["broken"]["track_state"] == "rejected" and r["broken"]["ack_state"] == "delivery_failed"
    assert r["notclicked"]["track_state"] == "populated" and r["notclicked"]["ack_state"] == "n/a"
    assert r["fill_timeout"]["track_state"] == "attempted" and r["fill_timeout"]["ack_expect"] == "no"
    assert r["nothing"]["track_state"] == "no_effect" and r["nothing"]["ack_expect_why"] == "Send did nothing"
    assert r["pacing"]["track_state"] == "skipped"                           # never a form attempt
    assert r["acked"]["ack_state"] == "received" and r["acked"]["ack_kind"] == "autoack"
    assert r["acked"]["ack_reply_id"] == m["acked_reply"] and r["acked"]["accept_by"] == "email"
    # sent 14:xx-18:xx, now 21:30: within the 72 h wait -> 'waiting', never 'none' yet
    assert r["server"]["ack_state"] == "waiting"
    assert counts["track_state:accepted"] == 7 and counts["track_state:rejected"] == 1
    assert counts["proof_level_backfilled"] == 4           # 3 legacy accepted + 1 legacy unconfirmed
    ev = ctx.db.one("SELECT data FROM events WHERE type='forms_tracking_refresh'")
    assert json.loads(ev["data"])["messages"] == 13


def test_refresh_is_repeatable_and_dry_run_changes_nothing(ctx, live):
    f, m = live
    dry = T.refresh(ctx, since="2026-12-15 00:00:00", now=NOW, write=False)
    assert _row(ctx, m["legacy_page"])["track_state"] is None and _row(ctx, m["legacy_page"])["proof_level"] is None
    first = T.refresh(ctx, since="2026-12-15 00:00:00", now=NOW)
    second = T.refresh(ctx, since="2026-12-15 00:00:00", now=NOW)
    assert first["changed"] == first["messages"] and second["changed"] == 0     # nothing rewritten the second time
    first, second = ({k: v for k, v in x.items() if k != "changed"} for x in (first, second))
    dry = {k: v for k, v in dry.items() if k != "changed"}
    assert {k: v for k, v in dry.items() if k != "proof_level_backfilled"} == \
        {k: v for k, v in first.items() if k != "proof_level_backfilled"}
    assert second == {k: v for k, v in first.items() if k != "proof_level_backfilled"}   # nothing left to backfill


def test_ack_none_after_three_days_and_prior_ack_means_expected(ctx):
    fid = _firm(ctx, "Repeat Lettings", "repeat.co.uk")
    _reply(ctx, fid, None, "autoack", "2026-12-01 10:00:00")              # they auto-acked an earlier contact
    mid = _msg(ctx, fid, "sent", "2026-12-10 10:00:00", level="server", net="Elementor: success",
               created="2026-12-10 10:00:00")
    T.refresh(ctx, since="2026-12-09 00:00:00", now=NOW)
    r = _row(ctx, mid)
    assert r["ack_expect"] == "yes" and r["ack_expect_why"] == "they auto-replied to us before"
    assert r["ack_state"] == "none"                                      # 5 days, nothing: a real miss to look at


def test_reply_before_the_send_or_a_bounce_is_not_an_ack(ctx):
    fid = _firm(ctx, "Early Bird", "early.co.uk")
    mid = _msg(ctx, fid, "sent", "2026-12-15 12:00:00", level="server", net="WPForms: success")
    _reply(ctx, fid, None, "interested", "2026-12-15 11:00:00")           # answered an older email, before this form
    _reply(ctx, fid, None, "bounce", "2026-12-15 12:30:00")               # our email bouncing isn't them answering
    T.refresh(ctx, since="2026-12-15 00:00:00", now=NOW)
    assert _row(ctx, mid)["ack_state"] == "waiting"
    _reply(ctx, fid, None, "certs", "2026-12-15 12:40:00")                # an autoack the classifier filed as 'certs'
    T.refresh(ctx, since="2026-12-15 00:00:00", now=NOW)
    r = _row(ctx, mid)
    assert r["ack_state"] == "received" and r["ack_kind"] == "certs"     # INV2 fixes the category; it still counts


def test_summary_and_report_lines(ctx, live):
    T.refresh(ctx, since="2026-12-15 00:00:00", now=NOW)
    s = T.summary(ctx.db, "2026-12-15 00:00:00", "2026-12-16 00:00:00")
    assert s["sent"] == 8 and s["accepted"] == 7 and s["states"]["submitted"] == 1
    assert s["accept_by"] == {"email": 1, "server": 3, "redirect": 1, "page_text": 2}
    assert s["ack"]["expected"] == 2 and s["ack"]["received"] == 1 and s["ack"]["autoack"] == 1   # ninja + fluent
    assert s["ack"]["received_when_expected"] == 1
    assert s["ack"]["delivery_failed"] == 1
    assert s["by_provider"]["Contact Form 7"] == {"sent": 2, "acks": 0}
    lines = T.report_lines(ctx.db, "2026-12-15 00:00:00", "2026-12-16 00:00:00")
    assert lines[0].startswith("🔎 Accepted by the site: 7 of 8 sent") and "Send did nothing: 1" in lines[0]
    assert lines[1].startswith("✉️ Auto-reply expected for 2 of 7 accepted forms (received 1)")
    assert "silence from the rest is normal" in lines[2]


def test_dashboard_never_counts_evidence_less_rows_as_confirmed(ctx, live):
    """Before the backfill the legacy rows show as 'no thank-you', after it they show the level their own event
    proved - never 'confirmed' with nothing behind it."""
    import sqlite3
    from leadbot.webapp import data as D
    c = sqlite3.connect(ctx.db.path)
    c.row_factory = sqlite3.Row
    now = datetime(2026, 12, 15, 21, 30)
    blank = _msg(ctx, _firm(ctx, "No Event", "noevent.co.uk"), "sent", "2026-12-15 15:40:00")   # no evidence at all
    before = D.forms_tab(c, ctx.limits, now, dry_run=False)
    assert before["confirmed"] == 8                       # the old rule: every 'sent' row, evidence or not
    T.refresh(ctx, since="2026-12-15 00:00:00", now=NOW)
    after = D.forms_tab(c, ctx.limits, now, dry_run=False)
    assert after["confirmed"] == 7 and after["unconfirmed"] == 2         # the evidence-less row no longer counts
    assert _row(ctx, blank)["proof_level"] == "unconfirmed"
    assert after["tracking"]["ack"]["received"] == 1 and after["tracking"]["accepted"] == 7


def test_diagnostics_allow_the_dry_run_only():
    from deploy.updater import core
    cmds = core.parse_request("leadbot forms.tracking --since 2026-12-15\n")
    assert cmds[0].args == ["forms.tracking", "--since", "2026-12-15"]
    for bad in ("leadbot forms.tracking --apply", "leadbot forms.tracking --since 2026-13-01",
                "leadbot forms.tracking --since yesterday"):
        with pytest.raises(core.RequestRejected):
            core.parse_request(bad)


def test_main_dry_run_prints_counts_and_changes_nothing(ctx, live, capsys, monkeypatch):
    import leadbot.context as C
    monkeypatch.setattr(C, "build_context", lambda: ctx)
    f, m = live
    assert T.main(["--since", "2026-12-15"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("DRY RUN (nothing changed) since 2026-12-15 00:00:00") and "track_state:accepted: 7" in out
    assert _row(ctx, m["legacy_page"])["track_state"] is None
