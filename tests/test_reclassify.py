"""IMP2c (16 Dec): re-classify stored replies with the fixed automated-mail detector. Live case: the Mostyn
my-webform 'Submission Confirmation' echoed our own message and was stored as 'certs' (firm 'replied', out of
rotation). Dry run by default; --apply only changes the category and puts the firm back; never sends anything."""
import email
from email import policy

import pytest

from deploy.updater import core
from leadbot.outreach_mail import reclassify as RC

ECHO = ("Submission Confirmation. Thank you, your message has been received. | Name: | Ray | Email: | "
        "sales@constfix.co.uk | Message: | I'm Ray from ConstFix Ltd, a London repairs and maintenance contractor, "
        "SafeContractor and CHAS accredited. Could we be added to your approved contractor list?")
PERSON = "Hi Ray, thanks - could you send your insurance certificate and CHAS certificate? Then we can add you."


def _firm(ctx, name, status="replied"):
    return ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, segment, channel, is_corporate) "
                         "VALUES (?, ?, ?, 'test', ?, 'core', 'form', 1)",
                         (name, name.split()[0].lower() + ".co.uk", "https://x.co.uk/", status))


def _reply(ctx, fid, cat, snippet, frm="noreply@my-webform.com", rfc=None):
    return ctx.db.insert("INSERT INTO replies(firm_id, mailbox, imap_uid, rfc_message_id, from_addr, subject, snippet, "
                         "category, handled, received_at) VALUES (?, 'sales@constfix.co.uk', '7', ?, ?, 'Re: enquiry', ?, "
                         "?, 0, datetime('now'))", (fid, rfc or f"<{fid}-{cat}@x>", frm, snippet, cat))


def test_dry_run_finds_the_echo_and_changes_nothing(ctx):
    fid = _firm(ctx, "Mostyn Management")
    rid = _reply(ctx, fid, "certs", ECHO)
    res = RC.run(ctx, apply=False, use_imap=False)
    assert res["misreads"] == 1 and res["changed"] == 0
    assert res["items"][0]["reply_id"] == rid and res["items"][0]["new"] == "autoack"
    assert ctx.db.scalar("SELECT category FROM replies WHERE id=?", (rid,)) == "certs"
    assert ctx.db.scalar("SELECT status FROM firms WHERE id=?", (fid,)) == "replied"


def test_apply_fixes_the_category_and_puts_the_firm_back_in_rotation(ctx):
    fid = _firm(ctx, "Mostyn Management")
    rid = _reply(ctx, fid, "certs", ECHO)
    res = RC.run(ctx, apply=True, use_imap=False)
    assert res["changed"] == 1 and res["firms_restored"] == 1
    r = ctx.db.one("SELECT category, handled, snippet FROM replies WHERE id=?", (rid,))
    assert r["category"] == "autoack" and r["handled"] == 1 and r["snippet"].startswith("[re-classified")
    assert ctx.db.scalar("SELECT status FROM firms WHERE id=?", (fid,)) == "contacted"
    assert not ctx.notifier.sent                                                   # no alerts, nothing sent
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='reclassify_applied'") == 1


def test_a_real_person_is_never_touched(ctx):
    fid = _firm(ctx, "Real Blocks Ltd")
    rid = _reply(ctx, fid, "certs", PERSON, frm="jane@realblocks.co.uk")
    assert RC.run(ctx, apply=True, use_imap=False)["misreads"] == 0
    assert ctx.db.scalar("SELECT category FROM replies WHERE id=?", (rid,)) == "certs"


def test_firm_stays_replied_if_it_has_another_real_reply_or_ray_recorded_an_outcome(ctx):
    a = _firm(ctx, "Alpha Estates")
    _reply(ctx, a, "certs", ECHO)
    _reply(ctx, a, "interested", "Yes please, we'd like to add you.", frm="tom@alpha.co.uk")
    b = _firm(ctx, "Beta Estates")
    _reply(ctx, b, "certs", ECHO)
    ctx.db.execute("INSERT INTO outcomes(firm_id, outcome) VALUES (?, 'interested')", (b,))
    res = RC.run(ctx, apply=True, use_imap=False)
    assert res["changed"] == 2 and res["firms_restored"] == 0
    assert ctx.db.scalar("SELECT status FROM firms WHERE id=?", (a,)) == "replied"
    assert ctx.db.scalar("SELECT status FROM firms WHERE id=?", (b,)) == "replied"


def test_mail_path_uses_the_live_detector(ctx, monkeypatch):
    fid = _firm(ctx, "Gamma Lettings")
    rid = _reply(ctx, fid, "question", "Thank you for your enquiry?", frm="info@gamma.co.uk")
    msg = email.message_from_string("From: info@gamma.co.uk\nSubject: Thank you for your enquiry\n"
                                    "Auto-Submitted: auto-replied\n\nThank you for your enquiry, we'll be in touch.\n",
                                    policy=policy.default)

    class MB:
        address = "sales@constfix.co.uk"
    monkeypatch.setattr(RC, "all_mailboxes", lambda c: [MB()])
    monkeypatch.setattr(RC, "imap_open", lambda mb: object())
    monkeypatch.setattr(RC, "imap_close", lambda M: None)
    monkeypatch.setattr(RC, "_fetch", lambda M, row: msg)
    (it,) = RC.find_misreads(ctx, use_imap=True)
    assert it["reply_id"] == rid and it["how"] == "mail" and it["new"] == "autoack"


def test_automatic_run_once_per_version_and_held_when_too_many(ctx, monkeypatch):
    for i in range(3):
        _reply(ctx, _firm(ctx, f"Firm{i} Estates"), "certs", ECHO)
    monkeypatch.setattr(RC, "APPLY_MAX", 2)
    monkeypatch.setattr(RC, "find_misreads", lambda c, days=30, use_imap=True: RC.__dict__["_real_find"](c, days, False))
    res = RC.auto(ctx)
    assert res["changed"] == 0 and ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='reclassify_held'") == 1
    assert ctx.db.scalar("SELECT COUNT(*) FROM replies WHERE category='certs'") == 3
    assert RC.auto(ctx) is None                                                    # same version: never again
    ctx.db.kv_set(RC.KV_DONE, "0")
    monkeypatch.setattr(RC, "APPLY_MAX", 50)
    assert RC.auto(ctx)["changed"] == 3


RC._real_find = RC.find_misreads


def test_diagnostics_allow_the_dry_run_only():
    (cmd,) = core.parse_request("leadbot outreach_mail.reclassify --days 30\n")
    assert cmd.args[0] == "outreach_mail.reclassify"
    with pytest.raises(core.RequestRejected):
        core.parse_request("leadbot outreach_mail.reclassify --apply\n")
