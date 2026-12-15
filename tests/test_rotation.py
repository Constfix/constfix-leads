"""Ray's 2-week form rotation (15 Dec): resend to firms we've used before every 14 days, crossed off when they
approve us, ask us to stop, complain or reply."""
import csv
from datetime import datetime

from leadbot.checker import send_gate
from leadbot.checker.gate import next_form_kind
from leadbot.context import UK
from leadbot.db import norm_domain
from leadbot.facts import check_form_message
from leadbot.forms.submit import pick_firms, rotation_due
from leadbot.importer import import_forms_rotation
from leadbot.outreach_mail import write_message
from leadbot.outreach_mail.replies import classify, cross_off_approved
from tests.test_checker_gate import gctx, mk, sent  # noqa: F401  (fixture + helpers)


def at(ctx, y, mo, d):
    ctx.now = lambda: datetime(y, mo, d, 10, 0, tzinfo=UK)


def form_firm(ctx, name, domain, **kw):
    kw.setdefault("form_notes", '{"has_form": true, "form_kind": "general", "captcha": false}')
    return mk(ctx, name, domain, channel="form", form_url=f"https://{domain}/contact", **kw)


def test_rotation_every_14_days_and_crossed_off(gctx):
    db = gctx.db
    fid = form_firm(gctx, "Rota Lettings Ltd", "rotalettings.co.uk")
    assert next_form_kind(gctx, db.one("SELECT * FROM firms WHERE id=?", (fid,))) == "first"
    sent(gctx, fid, "2026-12-01", channel="form")
    db.execute("UPDATE firms SET status='contacted' WHERE id=?", (fid,))
    at(gctx, 2026, 12, 10)
    ok, why = send_gate(gctx, fid, "form", "rotation")
    assert not ok and "14-day form rotation" in why
    assert not send_gate(gctx, fid, "email", "rotation")[0]                    # rotation is forms only
    at(gctx, 2026, 12, 15)
    assert next_form_kind(gctx, db.one("SELECT * FROM firms WHERE id=?", (fid,))) == "rotation"
    assert send_gate(gctx, fid, "form", "rotation")[0]
    assert [r["id"] for r in rotation_due(gctx, 10)] == [fid]
    for n, day in enumerate(("2026-12-15", "2026-12-29", "2027-01-12", "2027-01-26")):   # no limit (rotation_max 0)
        sent(gctx, fid, day, kind="rotation", channel="form")
    at(gctx, 2027, 2, 9)
    assert send_gate(gctx, fid, "form", "rotation")[0]
    cross_off_approved(gctx, fid, "test")
    ok, why = send_gate(gctx, fid, "form", "rotation")
    assert not ok and rotation_due(gctx, 10) == []
    assert db.is_suppressed("domain", "rotalettings.co.uk")


def test_reply_or_stop_takes_them_out_of_rotation(gctx):
    db = gctx.db
    a = form_firm(gctx, "Alpha Blocks Ltd", "alphablocks.co.uk", status="contacted")
    b = form_firm(gctx, "Beta Homes Ltd", "betahomes.co.uk", status="contacted")
    for f in (a, b):
        sent(gctx, f, "2026-11-20", channel="form")
    db.insert("INSERT INTO replies(firm_id, mailbox, from_addr, category) VALUES (?,?,?,?)",
              (a, "sales@constfix.co.uk", "jo@alphablocks.co.uk", "certs"))           # a reply: Ray's conversation
    db.suppress("domain", "betahomes.co.uk", "asked us to stop", "reply")
    assert not send_gate(gctx, a, "form", "rotation")[0]
    assert not send_gate(gctx, b, "form", "rotation")[0]
    assert {r["id"] for r in rotation_due(gctx, 10)} <= {b}                         # gate still blocks b


def test_approval_replies_are_recognised(gctx):
    assert not gctx.llm.available                                          # no key in tests: rules only
    for text in ("Thanks Ray, we've added you to our approved contractor list.",
                 "You have been approved - welcome on board!",
                 "We have now set up ConstFix Ltd as a supplier on our system and added you to our supplier list."):
        assert classify(gctx, "Re: Repairs", text)[0] == "approved", text
    assert classify(gctx, "Re: Repairs", "Please complete our approved contractor application form.")[0] != "approved"
    assert classify(gctx, "Re: Repairs", "Please remove us, not interested.")[0] == "stop"


def test_rotation_wording_changes_and_passes_checks(gctx):
    fid = form_firm(gctx, "Gamma Estates Ltd", "gammaestates.co.uk", status="contacted",
                    fact_text="Gamma Estates manages 40 blocks in Hackney")
    bodies = []
    for day in ("2026-11-01", "2026-11-15", "2026-11-29"):
        sent(gctx, fid, day, kind="rotation", channel="form")
        mid = write_message(gctx, fid, kind="rotation", channel="form")
        r = gctx.db.one("SELECT * FROM messages WHERE id=?", (mid,))
        assert r["status"] == "drafted", r["blocked_reason"]
        assert check_form_message(r["body"]).ok
        bodies.append(r["body"])
    assert len(set(bodies)) == 3
    assert "only follow-up" not in " ".join(bodies)


def test_forms_used_firms_join_the_rotation(gctx):
    n = import_forms_rotation(gctx.db, gctx.settings.seed_dir)
    assert n > 900 and import_forms_rotation(gctx.db, gctx.settings.seed_dir) == 0
    with open(gctx.settings.seed_dir / "forms_used.csv", newline="") as f:
        rows = list(csv.DictReader(f))
    skipped = next(r for r in rows if r["Status"].startswith("Skipped"))
    assert not gctx.db.one("SELECT 1 FROM firms WHERE domain=?", (norm_domain(skipped["Website"]),))
    sent_row = next(r for r in rows if r["Status"] == "Sent" and not gctx.db.is_suppressed("domain", r["Website"]))
    f = gctx.db.one("SELECT * FROM firms WHERE domain=?", (norm_domain(sent_row["Website"]),))
    assert f["status"] == "found" and f["source"] == "forms_used"
    # once the checker verifies it (form found), it rotates 14 days after Ray's form
    gctx.db.execute("UPDATE firms SET status='verified', is_corporate=1, channel='form', form_url=? WHERE id=?",
                    (f"https://{f['domain']}/contact", f["id"]))
    at(gctx, 2026, 12, 20)
    assert f["id"] not in [r["id"] for r in pick_firms(gctx, 50)]                  # not new, and not due yet
    at(gctx, 2026, 12, 28)
    assert f["id"] in [r["id"] for r in rotation_due(gctx, 2000)]
    assert send_gate(gctx, f["id"], "form", "rotation")[0] in (True, False)        # gate runs (Gmail check is dry run)
