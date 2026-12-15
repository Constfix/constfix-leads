"""Reply rates for the bot's form and email sends (18:00 report and /forms)."""
from datetime import datetime

import pytest

from leadbot.context import UK
from leadbot.reply_rates import forms_lines, is_site_notice, reply_rates, report_line


def _firm(ctx, name, domain):
    return ctx.db.insert("INSERT INTO firms(name, domain, source, status, channel, is_corporate) "
                         "VALUES (?,?,?,?,?,1)", (name, domain, "test", "contacted", "form"))


def _sent(ctx, fid, channel, when, kind="first", status="sent"):
    return ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES (?,?,?,?,?,?)",
                         (fid, channel, kind, "Hello", status, when))


def _reply(ctx, fid, mid, category, subject="Re: repairs", snippet="", when="2026-12-16 09:00:00"):
    ctx.db.insert("INSERT INTO replies(firm_id, message_id, mailbox, subject, snippet, category, received_at) "
                  "VALUES (?,?,?,?,?,?,?)", (fid, mid, "sales@constfix.co.uk", subject, snippet, category, when))


@pytest.fixture
def rctx(ctx):
    ctx.now = lambda: datetime(2026, 12, 16, 18, 0, tzinfo=UK)
    f = {k: _firm(ctx, n, d) for k, n, d in [
        ("A", "Alpha Estates Ltd", "alpha.co.uk"), ("B", "Bravo Lettings Ltd", "bravo.co.uk"),
        ("C", "Charlie Block Management", "charlie.co.uk"), ("D", "Delta Property Management Ltd", "delta.co.uk"),
        ("E", "Echo Homes Ltd", "echo.co.uk"), ("F", "Foxtrot Residential", "foxtrot.co.uk"),
        ("G", "Golf Estates Ltd", "golf.co.uk"), ("H", "Hotel Lettings Ltd", "hotel.co.uk"),
        ("I", "India Blocks Ltd", "india.co.uk")]}
    m = {}
    for k in "ABCD":
        m[k] = _sent(ctx, f[k], "form", "2026-12-15 10:00:00")
    for k in "EF":
        m[k] = _sent(ctx, f[k], "email", "2026-12-15 11:00:00")
    m["G_email"] = _sent(ctx, f["G"], "email", "2026-12-14 11:00:00")
    m["G"] = _sent(ctx, f["G"], "form", "2026-12-16 10:00:00")
    m["H"] = _sent(ctx, f["H"], "form", "2026-12-16 10:05:00")
    m["I"] = _sent(ctx, f["I"], "email", "2026-12-16 10:10:00")
    _sent(ctx, f["H"], "form", "2026-12-16 10:06:00", status="dry_run")          # never counted
    _sent(ctx, f["B"], "email", "2026-12-16 12:00:00", kind="apology")           # not a cold send
    _reply(ctx, f["A"], m["A"], "interested")
    _reply(ctx, f["A"], m["A"], "question", when="2026-12-16 10:00:00")          # same firm: counted once
    _reply(ctx, f["B"], m["B"], "autoack", subject="Thanks for your enquiry")     # automatic: not a reply
    _reply(ctx, f["C"], m["C"], "other", subject="RE: New message from Ray ConstFix")
    _reply(ctx, None, None, "other", subject="Re: New Form Entry: Contact Form",  # other domain, unmatched
           snippet="Hi Ray, thanks for getting in touch with Delta Property Management. Send your insurance.")
    _reply(ctx, f["E"], m["E"], "question")
    _reply(ctx, f["F"], m["F"], "ooo", subject="Automatic reply: repairs")
    _reply(ctx, f["F"], m["F"], "bounce", subject="Undeliverable: repairs")
    _reply(ctx, f["G"], m["G_email"], "interested", subject="RE: Website Enquiry - ConstFix Ltd",
           when="2026-12-16 15:00:00")                                           # tied to our email, but it's the form
    return ctx


def test_site_notice_subjects():
    for s in ("RE: New message from Ray ConstFix", "Re: New Form Entry: Contact Form",
              "RE: Website Enquiry - ConstFix Ltd", "Re: New Enquiry from ConstFix Ltd"):
        assert is_site_notice(s), s
    assert not is_site_notice("Re: Repairs and maintenance contractor") and not is_site_notice("Invoice 123")


def test_rates_by_day_and_since_go_live(rctx):
    r = reply_rates(rctx)
    assert r["since"] == "2026-12-14"
    assert r["total"] == {"form": [6, 4], "email": [4, 1]}
    assert r["days"]["2026-12-15"] == {"form": [4, 3], "email": [2, 1]}
    assert r["days"]["2026-12-16"] == {"form": [2, 1], "email": [1, 0]}
    assert r["days"]["2026-12-14"] == {"form": [0, 0], "email": [1, 0]}


def test_report_and_forms_text(rctx):
    line = report_line(rctx)
    assert "forms 4 of 6 (67%), emails 1 of 4 (25%) since Mon 14 Dec" in line
    assert "sent today: forms 1 of 2 (50%), emails 0 of 1 (0%)" in line
    lines = forms_lines(rctx)
    assert lines[1] == " Wed 16 Dec: forms 1 of 2 (50%) · emails 0 of 1 (0%)"
    assert " Tue 15 Dec: forms 3 of 4 (75%) · emails 1 of 2 (50%)" in lines
    assert lines[-1] == "Since Mon 14 Dec: forms 4 of 6 (67%) · emails 1 of 4 (25%)"
    from leadbot.report import daily_report, forms_text
    assert line in daily_report(rctx, None, {}, so_far=True)
    assert lines[-1] in forms_text(rctx)


def test_nothing_sent_yet(ctx):
    assert report_line(ctx) is None and forms_lines(ctx) == []
