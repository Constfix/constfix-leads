"""TG1 17 Dec (Ray: 'enhance the Telegram bot'): /help lists every command with a plain-English line; /stop takes
several sites or company names at once; /replies and /calls are read-only summaries with no email address, phone
number or person's name. Only Ray's chat is obeyed. Fake firms only; nothing leaves the machine (a fake notifier)."""
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from leadbot import tg_lookups as T
from leadbot.telegram_bot import HELP, MAX_MSG, TelegramBot

UK = ZoneInfo("Europe/London")
NOW = datetime(2026, 12, 17, 11, 0, tzinfo=UK)
SRC = (Path(__file__).resolve().parents[1] / "leadbot" / "telegram_bot.py").read_text()


class FakeN:
    def __init__(self, db):
        self.db, self.sent = db, []

    @property
    def owner(self):
        v = self.db.kv_get("telegram_owner_id")
        return int(v) if v else None

    def send(self, text, **kw):
        self.sent.append(text)
        return True

    def alert(self, text, **kw):
        self.sent.append(text)


def make(ctx):
    ctx.now = lambda: NOW
    n = FakeN(ctx.db)
    ctx.notifier = n
    ctx.db.kv_set("telegram_owner_id", "111")
    return TelegramBot(ctx, n, claim_code="x"), n


def msg(user, text):
    return {"update_id": 1, "message": {"text": text, "from": {"id": user}, "chat": {"id": user}}}


def firm(db, name, domain, status="contacted"):
    return db.insert("INSERT INTO firms(name, domain, website, source, status) VALUES (?,?,?,?,?)",
                     (name, domain, f"https://{domain}/", "test", status))


# ---------------------------------------------------------------- 1) /help
def handled_commands() -> set[str]:
    cmds = set(re.findall(r'cmd == "(/[a-z_]+)"', SRC))
    for grp in re.findall(r"cmd in \(([^)]*)\)", SRC):
        cmds |= set(re.findall(r'"(/[a-z_]+)"', grp))
    return cmds


def test_help_lists_every_command_the_bot_understands():
    cmds = handled_commands()
    assert {"/stop", "/replies", "/calls", "/help", "/regdoc", "/reg_done", "/won", "/lost"} <= cmds
    for c in cmds:
        assert re.search(re.escape(c) + r"(?![a-z_])", HELP), f"{c} missing from /help"
    assert len(HELP) < MAX_MSG and HELP.startswith("Daily")
    for head in ("\nControls", "\nLookups", "\nCrossing off"):
        assert head in HELP
    for line in HELP.splitlines():                     # every command line says what it does
        if line.startswith("/"):
            assert " - " in line, line
    for never in ("8144", "info@", "TESTTOKEN"):
        assert never not in HELP


def test_help_command_and_unknown_command_show_the_list(ctx):
    b, n = make(ctx)
    b.handle_update(msg(111, "/help"))
    b.handle_update(msg(111, "/nonsense"))
    assert n.sent[-2] == HELP and n.sent[-1] == HELP


# ---------------------------------------------------------------- 2) /stop, several at once
def test_stop_items_parsing():
    assert T.stop_items("brinpat.com brinpat.co.uk") == [("domain", "brinpat.com"), ("domain", "brinpat.co.uk")]
    assert T.stop_items("https://www.acme-blocks.co.uk/contact") == [("domain", "acme-blocks.co.uk")]
    assert T.stop_items("jo@oakestates.co.uk, Oak Estates Ltd") == [("domain", "oakestates.co.uk"),
                                                                   ("name", "Oak Estates Ltd")]
    assert T.stop_items("Brinpat Management Ltd\nElm Lettings Ltd") == [("name", "Brinpat Management Ltd"),
                                                                       ("name", "Elm Lettings Ltd")]
    assert T.stop_items("a.co.uk A.CO.UK a.co.uk") == [("domain", "a.co.uk")]
    assert T.stop_items("") == [] and len(T.stop_items(" ".join(f"s{i}.co.uk" for i in range(40)))) == T.MAX_ITEMS


def test_stop_several_sites_and_a_company_name(ctx):
    b, n = make(ctx)
    db = ctx.db
    f1 = firm(db, "Brinpat Management Ltd", "brinpat.com")
    f2 = firm(db, "Oak Estates Ltd", "oakestates.co.uk")
    b.handle_update(msg(111, "/stop brinpat.com brinpat.co.uk, Oak Estates Ltd"))
    lines = n.sent[-1].splitlines()
    assert len(lines) == 3
    assert lines[0] == "🚫 brinpat.com is on the do-not-contact list for good. (1 firm)"
    assert lines[1] == "🚫 brinpat.co.uk is on the do-not-contact list for good."
    assert lines[2].startswith("🚫 Oak Estates Ltd (company name)")
    for d in ("brinpat.com", "brinpat.co.uk", "oakestates.co.uk"):
        assert db.is_suppressed("domain", d), d
    assert db.is_suppressed("name", "Brinpat Management Ltd") and db.is_suppressed("name", "Oak Estates Ltd")
    assert {db.scalar("SELECT status FROM firms WHERE id=?", (f,)) for f in (f1, f2)} == {"dnc"}
    from leadbot.finder.store import Store                # the AI-call list / forms match on the company name
    assert Store(ctx).name_blocked("OAK ESTATES LIMITED") and Store(ctx).name_blocked("Brinpat Management")


def test_stop_single_site_still_works_and_too_general_names_are_refused(ctx):
    b, n = make(ctx)
    b.handle_update(msg(111, "/stop https://www.acme-blocks.co.uk/contact"))
    assert ctx.db.is_suppressed("domain", "acme-blocks.co.uk")
    assert n.sent[-1] == "🚫 acme-blocks.co.uk is on the do-not-contact list for good."
    b.handle_update(msg(111, "/stop Property Management Ltd"))
    assert "too general" in n.sent[-1] and not ctx.db.is_suppressed("name", "Property Management Ltd")
    b.handle_update(msg(111, "/stop"))
    assert n.sent[-1].startswith("Send it like: /stop example.co.uk")


def test_strangers_are_ignored(ctx):
    b, n = make(ctx)
    firm(ctx.db, "Oak Estates Ltd", "oakestates.co.uk")
    for cmd in ("/stop oakestates.co.uk", "/replies", "/calls", "/help"):
        b.handle_update(msg(999, cmd))
    assert n.sent == [] and not ctx.db.is_suppressed("domain", "oakestates.co.uk")


# ---------------------------------------------------------------- 3) /replies
def reply(db, fid, frm, cat, at):
    db.execute("INSERT INTO replies(firm_id, mailbox, rfc_message_id, from_addr, subject, snippet, category, handled, "
               "received_at) VALUES (?,?,?,?,?,?,?,1,?)", (fid, "sales@constfix.co.uk", f"<{frm}.{at}>", frm,
                                                           "Re: x", "Hi Ray, Jane here", cat, at))


def test_replies_by_type_today_and_yesterday_without_addresses_or_people(ctx):
    b, n = make(ctx)
    db = ctx.db
    oak, elm, ash = (firm(db, "Oak Estates Ltd", "oakestates.co.uk"), firm(db, "Elm Lettings Ltd", "elm.co.uk"),
                     firm(db, "Ash Blocks Ltd", "ash.co.uk"))
    reply(db, oak, "jane.smith@oakestates.co.uk", "job", "2026-12-17 09:00:00")           # today (UK = UTC in Dec)
    reply(db, elm, "info@elm.co.uk", "declined", "2026-12-17 08:00:00")
    reply(db, ash, "noreply@ash.co.uk", "autoack", "2026-12-17 07:00:00")
    reply(db, None, "bob.jones@gmail.com", "other", "2026-12-17 06:00:00")
    reply(db, None, "mailer-daemon@googlemail.com", "bounce", "2026-12-16 10:00:00")       # yesterday
    reply(db, oak, "jane.smith@oakestates.co.uk", "stop", "2026-12-16 09:00:00")
    reply(db, ash, "x@ash.co.uk", "job", "2026-12-15 09:00:00")                            # two days ago: not shown
    b.handle_update(msg(111, "/replies"))
    t = n.sent[-1]
    today, yday = t.split("Yesterday")
    assert "Today (17 Dec): 4 replies" in today
    assert "Leads 1: Oak Estates Ltd (job)" in today and "Declined (no thanks) 1: Elm Lettings Ltd" in today
    assert "Automatic replies 1: Ash Blocks Ltd" in today and "Other 1: a free-mail sender" in today
    assert "(16 Dec): 2 replies" in yday and "Bounces 1:" in yday and "Asked to stop / complaints 1: Oak Estates Ltd" in yday
    assert "@" not in t and "Jane" not in t and "jane" not in t and "bob" not in t
    assert t.count("Ash Blocks Ltd") == 1                                                  # the 15 Dec one isn't there


# ---------------------------------------------------------------- 4) /calls
def test_calls_summary_masks_numbers_and_never_names_people(ctx):
    from leadbot.voice import calls as C, consent
    b, n = make(ctx)
    db = ctx.db
    C.ensure(db)
    rows = [("+442079460000", "Oak Estates Ltd", "Stephen Example (founder)", consent.CONSENT_SOURCE_CONTRACT, 1, "ok"),
            ("+442079460002", "Elm Lettings Ltd", "Office", consent.CONSENT_SOURCE, 0, "ok"),
            ("+447700900123", "Ash Blocks Ltd", "Jane Example", consent.CONSENT_SOURCE_CONTRACT, 1, "held"),
            ("+442079460003", "Birch Ltd", "", consent.CONSENT_SOURCE, 0, "withdrawn")]
    ids = []
    for num, co, who, src, br, state in rows:
        ids.append(db.insert("INSERT INTO call_consent(number, company, who, consent_source, consent_date, line, state, "
                             "imported_at, team_briefed) VALUES (?,?,?,?,?,?,?,?,?)",
                             (num, co, who, src, "2026-12-17", consent.line_of(num), state, "2026-12-17 01:10:00", br)))
    db.insert("INSERT INTO voice_calls(consent_id, token, transport, state, started_at, outcome, test) VALUES "
              "(?,?,?,?,?,?,?)", (ids[0], "t1", "sip", "done", "2026-12-17 10:00:00", "talked", 1))
    db.insert("INSERT INTO voice_calls(consent_id, token, transport, state, started_at, outcome, test) VALUES "
              "(?,?,?,?,?,?,?)", (ids[1], "t2", "sip", "done", "2026-12-17 10:20:00", "opted_out", 0))
    b.handle_update(msg(111, "/calls"))
    t = n.sent[-1]
    assert "Consent list: 4 firms · signed contract 2 · briefed (no AI line at the start) 2" in t
    assert "Callable 2 · mobiles waiting for your company-line tick 1 · withdrawn 1" in t
    assert "Last upload: 2026-12-17 01:10 UTC" in t and "Real calls now:" in t
    assert "Elm Lettings Ltd +44 •• •••• •002 · asked not to be called" in t
    assert "Oak Estates Ltd +44 •• •••• •000 · talked (test)" in t
    for never in ("2079460000", "7700900123", "+442", "Stephen", "Jane", "founder", "Example"):
        assert never not in t, never


def test_calls_with_nothing_yet(ctx):
    b, n = make(ctx)
    b.handle_update(msg(111, "/calls"))
    assert "Consent list: 0 firms" in n.sent[-1] and "No calls yet." in n.sent[-1]
