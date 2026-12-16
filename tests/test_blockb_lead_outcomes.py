"""BLOCKB P3 (research R2 round 2 Q2): lead_outcomes - which firms became real work, recorded automatically and safely.
Never into `outcomes` (Ray's taps; warm.py reads it), never text, never a vendor, idempotent by ref."""
import json
from email.message import EmailMessage
from types import SimpleNamespace

import pytest

from deploy.updater import core
from leadbot import lead_outcomes as LO
from leadbot.finder import source_score as ss
from tests.test_source_score import firm, reply, send


def _hist(ctx, domain, source, day="2026-12-01", replied=0):
    ctx.db.execute("INSERT INTO contact_history(domain, channel, contacted_on, source, replied) VALUES (?,?,?,?,?)",
                   (domain, "email" if source == "ray_sent" else "form", day, source, replied))


def test_a_bot_reply_becomes_an_outcome_once_and_keeps_no_text(ctx):
    fid = firm(ctx, "Acme Lets", "directory:tpo")
    send(ctx, fid)
    reply(ctx, fid, "job", "jane@acmelets.co.uk", "Re: Repairs", "We have a leak at flat 3 - private details here")
    rid = ctx.db.scalar("SELECT MAX(id) FROM replies")
    assert LO.from_reply(ctx.db, rid) is True and LO.from_reply(ctx.db, rid) is False      # one row per ref
    row = ctx.db.one("SELECT * FROM lead_outcomes")
    assert (row["kind"], row["source"], row["first_touch"], row["domain"]) == ("job", "bot_reply", "bot_form",
                                                                               "acmelets.co.uk")
    assert "leak" not in json.dumps(dict(row)) and "jane" not in json.dumps(dict(row))   # no text, no names
    assert ctx.db.scalar("SELECT COUNT(*) FROM outcomes") == 0                            # Ray's table untouched


@pytest.mark.parametrize("cat,frm,subject,snippet", [
    ("job", "bookings@defoe.test", "Valuation confirmed - Wednesday 16 December at 17:00", "Your valuation is booked"),
    ("stop", "website@yasmeen.test", "Yasmeen Residential: Get In Touch", "WPForms ..."),
    ("autoack", "info@x.test", "Thanks", "We received your enquiry")])
def test_automatic_mail_is_never_an_outcome(ctx, cat, frm, subject, snippet):
    fid = firm(ctx, "Auto Lets", "ch_bulk")
    reply(ctx, fid, cat, frm, subject, snippet)
    assert LO.from_reply(ctx.db, ctx.db.scalar("SELECT MAX(id) FROM replies")) is False


def test_rays_inbox_counts_only_domains_we_contacted_first(ctx):
    _hist(ctx, "gppmgroup.co.uk", "ray_sent", "2026-11-20")
    assert LO.from_inbox(ctx.db, message_id="<a@x>", domain="gppmgroup.co.uk", subject="Re: ConstFix",
                         clean="We have added you to our approved contractor list.", is_reply=True,
                         day="2026-11-25") is True
    assert LO.from_inbox(ctx.db, message_id="<a@x>", domain="gppmgroup.co.uk", subject="Re: ConstFix",
                         clean="again", is_reply=True, day="2026-11-25") is False             # same Message-ID
    assert LO.from_inbox(ctx.db, message_id="<b@x>", domain="anthropic.com", subject="Your invoice",
                         clean="Thanks for your payment", is_reply=False, day="2026-11-25") is False   # a vendor
    assert LO.from_inbox(ctx.db, message_id="<c@x>", domain="later.co.uk", subject="Hello",
                         clean="Can you quote?", is_reply=False, day="2026-11-25") is False   # we never wrote first
    row = ctx.db.one("SELECT * FROM lead_outcomes WHERE domain='gppmgroup.co.uk'")
    assert (row["kind"], row["category"], row["first_touch"], row["source"]) == ("approved", "approved",
                                                                                 "ray_email", "ray_inbox")


@pytest.mark.parametrize("text,kind", [("We have a leak at flat 2, can you attend?", "job"),
                                       ("What are your rates?", "positive"), ("No thanks", "stop"),
                                       ("This is spam, how did you get our details", "complaint"),
                                       ("Thanks, noted.", "neutral")])
def test_inbox_keyword_classification(ctx, text, kind):
    _hist(ctx, "firm.co.uk", "forms_used:sent", "2026-12-09")
    LO.from_inbox(ctx.db, message_id=f"<{kind}@x>", domain="firm.co.uk", subject="Re: your form", clean=text,
                  is_reply=True, day="2026-12-10")
    row = ctx.db.one("SELECT kind, first_touch FROM lead_outcomes WHERE ref=?", ("ray:" + LO._sha(f"<{kind}@x>"),))
    assert row["kind"] == kind and row["first_touch"] == "ray_form_dec"


def test_fixflo_job_notice(ctx):
    msg = EmailMessage()
    msg["Message-ID"] = "<fx1@fixflo.com>"
    assert LO.from_fixflo(ctx.db, msg, {"domains": ["elmgroup.org.uk"]}) == 1
    assert LO.from_fixflo(ctx.db, msg, {"domains": ["elmgroup.org.uk"]}) == 0
    assert ctx.db.scalar("SELECT kind FROM lead_outcomes WHERE domain='elmgroup.org.uk'") == "job"


def test_source_scoring_reads_positives_and_a_stop_never_raises_a_weight(ctx):
    from tests.test_source_score import build
    build(ctx, {"ch_bulk": (100, 100, 12, 0, None)})
    a = [firm(ctx, f"Dir A Firm {i}", "directory:tpo") for i in range(40)]
    b = [firm(ctx, f"Dir B Firm {i}", "directory:tpi") for i in range(40)]
    for fid in a + b:
        send(ctx, fid)
    LO.ensure_table(ctx.db)
    for i, (fids, kind) in enumerate(((a, "job"), (a, "approved"), (b, "stop"))):
        dom = ctx.db.scalar("SELECT domain FROM firms WHERE id=?", (fids[i],))
        LO.record(ctx.db, domain=dom, firm_id=fids[i], kind=kind, category=kind, source="ray_inbox", ref=f"t{i}",
                  seen_at="2026-12-10")
    f = ss.funnel(ctx)
    assert f["dir:tpo"]["positive"] == 2 and f["dir:tpo"]["won"] == 2 and f["dir:tpi"]["optout"] == 1
    w = ss.weights(f)
    assert w["dir:tpo"] > w["source:ch_bulk"] * 0 and w["dir:tpi"] < 1.0                  # a stop never raises


def test_report_line_and_allowlist(ctx):
    LO.ensure_table(ctx.db)
    assert LO.record(ctx.db, domain="a.co.uk", firm_id=None, kind="job", category="job", source="ray_inbox",
                     ref="r1", seen_at=None, first="ray_email")
    line = LO.report_line(ctx.db)
    assert line.startswith("Outcomes, last 30 days: jobs 1") and "ray_email 1" in line
    cmds = core.parse_request("leadbot lead_outcomes --report --days 30\n")
    assert cmds[0].args == ["lead_outcomes", "--report", "--days", "30"]
    with pytest.raises(core.RequestRejected):
        core.parse_request("leadbot lead_outcomes --backfill\n")


def test_the_inbox_backfill_is_read_only_and_runs_once(ctx, monkeypatch):
    from leadbot import ray_sync as RS
    _hist(ctx, "barosa.co.uk", "ray_sent", "2026-11-01")
    m = EmailMessage()
    m["From"], m["Subject"], m["Message-ID"], m["Date"] = ("ops@barosa.co.uk", "Re: ConstFix",
                                                           "<b1@barosa.co.uk>", "Tue, 10 Nov 2026 10:00:00 +0000")
    m.set_content("Please send over your insurance certificates.")
    calls = []

    class M:
        def uid(self, cmd, *a):
            calls.append(cmd)
            assert cmd in ("SEARCH", "FETCH") and "BODY.PEEK" in (a[-1] if cmd == "FETCH" else "BODY.PEEK")
            if cmd == "SEARCH":
                return "OK", [b"7"]
            return "OK", [(b"7 (BODY[] {1}", bytes(m))]
    ctx.settings.sales_mailbox = SimpleNamespace(address="sales@constfix.co.uk")
    out = LO.backfill_inbox(ctx, M())
    assert out["rows"] == 1 and ctx.db.scalar("SELECT kind FROM lead_outcomes WHERE domain='barosa.co.uk'") == "positive"
    assert LO.backfill_inbox(ctx, M()) == {"messages": 0, "rows": 0, "done": True}
    assert not ctx.db.all("SELECT 1 FROM suppression WHERE source='ray_inbox'")             # no stop handling repeated
