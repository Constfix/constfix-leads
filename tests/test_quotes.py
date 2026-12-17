"""IMP2d (16 Dec): win-rate tracking for Ray's own quotes, logged in Telegram (nothing ever goes to a lead)."""
from leadbot import quotes as Q


def _firm(ctx, name, domain, status="contacted"):
    return ctx.db.insert("INSERT INTO firms(name, domain, website, source, status) VALUES (?, ?, ?, 'test', ?)",
                         (name, domain, f"https://{domain}/", status))


def test_parse_quote():
    assert Q.parse_quote("acmeblocks.co.uk £1,250 leak repair") == ("acmeblocks.co.uk", 1250.0, "leak repair")
    assert Q.parse_quote("Quill Block Management 450.50") == ("Quill Block Management", 450.5, None)
    assert Q.parse_quote("Acme 1.2k fire doors") is None or Q.parse_quote("Acme 1.2k fire doors")[1] in (1200.0,)
    assert Q.parse_quote("Acme 2k fire doors") == ("Acme", 2000.0, "fire doors")
    assert Q.parse_quote("£300 leak") is None and Q.parse_quote("Acme leak") is None


def test_log_won_lost_and_stats(ctx):
    fid = _firm(ctx, "Acme Blocks Ltd", "acmeblocks.co.uk")
    r = Q.log_quote(ctx.db, "acmeblocks.co.uk £1,250 leak repair")
    assert "£1,250" in r and "linked to Acme Blocks Ltd" in r
    assert ctx.db.scalar("SELECT firm_id FROM quotes", ()) == fid
    Q.log_quote(ctx.db, "Quill Estates 900 leak repair")
    Q.log_quote(ctx.db, "Zed Lettings 2k fire doors")
    assert "Won: £1,250" in Q.set_outcome(ctx.db, "acmeblocks.co.uk", "won")
    r = Q.set_outcome(ctx.db, "Quill Estates too expensive", "lost")
    assert "Lost: £900" in r and "too expensive" in r
    s = Q.stats(ctx.db, 90)
    assert (s["sent"], s["won"], s["lost"], s["open"]) == (3, 1, 1, 1)
    line = Q.summary_line(ctx.db, 7)
    assert "3 sent" in line and "win rate 50%" in line and "avg won £1,250 vs lost £900" in line
    rep = Q.report(ctx.db)
    assert "leak repair: 2 sent" in rep and "Lost because: too expensive (1)" in rep
    assert "No open quote" in Q.set_outcome(ctx.db, "nobody.co.uk", "won")
    assert "Send it like" in Q.log_quote(ctx.db, "just words")


def test_won_by_firm_name_when_quote_was_logged_by_site(ctx):
    _firm(ctx, "Acme Blocks Ltd", "acmeblocks.co.uk")
    Q.log_quote(ctx.db, "acmeblocks.co.uk 600 drainage")
    assert "Won: £600" in Q.set_outcome(ctx.db, "Acme Blocks Ltd", "won")


def test_telegram_commands_and_help(ctx):
    from tests.test_status import bot, msg
    b, posts = bot(ctx)
    b.handle_update(msg(111, "/quote acme.co.uk £750 fire doors"))
    assert "Quote logged: £750" in posts[-1]["text"]
    b.handle_update(msg(111, "/lost acme.co.uk went with their usual"))
    assert "Lost: £750" in posts[-1]["text"]
    b.handle_update(msg(111, "/quotes"))
    assert "1 sent" in posts[-1]["text"] and "fire doors" in posts[-1]["text"]
    b.handle_update(msg(111, "/help"))
    h = posts[-1]["text"]
    assert "/quote" in h and "/quotes" in h and len(h) < 3000 and len(h.splitlines()) <= 50     # TG1: every command, one line each


def test_weekly_report_line(ctx):
    from leadbot.report import weekly_report
    assert "Quotes" not in weekly_report(ctx)                   # nothing logged: no line
    Q.log_quote(ctx.db, "acme.co.uk 500 leak")
    assert "💷 Quotes (7 days): 1 sent" in weekly_report(ctx)
