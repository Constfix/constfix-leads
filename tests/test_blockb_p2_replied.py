"""BLOCKB P2 (research R2 round 2): Penge Churches HA and the other firms whose PERSON answered Ray's 8-10 Dec forms were
held in contact_history as 'forms_used:sent, replied=0' - the 2-week rotation would have sent them cold forms on
22-24 Dec. They are marked replied (insert only), and the rotation skips any firm with a reply on record."""
from datetime import datetime

from leadbot.context import UK
from leadbot.forms.submit import rotation_due
from leadbot.importer import edge_human_responders, sync_replied

PENGE = "pengechurchesha.org.uk"
CONTROL = "1stoplettingsolution.com"          # Ray's 8 Dec form, no reply


def _firm(ctx, name, domain, status="contacted"):
    return ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, form_url, is_corporate, "
                         "score) VALUES (?,?,?,?,?,?,?,1,1.0)", (name, domain, f"https://{domain}/", "forms_used",
                                                               status, "form", f"https://{domain}/contact"))


def test_the_human_responders_are_read_from_the_seed(ctx):
    doms = edge_human_responders(ctx.settings.seed_dir)
    assert PENGE in doms and "bpha.org.uk" in doms and len(doms) == 19
    assert "accentgroup.org" not in doms                          # an automatic acknowledgement only


def test_they_are_marked_replied_on_start_insert_only(ctx):
    rows = ctx.db.all("SELECT source, replied, contacted_on FROM contact_history WHERE domain=? ORDER BY id", (PENGE,))
    assert ("forms_used:sent", 0) in [(r["source"], r["replied"]) for r in rows]      # Ray's own row unchanged
    marked = [r for r in rows if r["source"] == "forms_used:replied"]
    assert len(marked) == 1 and marked[0]["replied"] == 1 and marked[0]["contacted_on"] == "2026-12-09"
    assert sync_replied(ctx.db, ctx.settings.seed_dir) == []                           # nothing twice


def test_a_running_bot_marks_them_and_their_firm(ctx):
    ctx.db.execute("DELETE FROM contact_history WHERE source='forms_used:replied'")   # the live table before this fix
    fid = _firm(ctx, "Penge Churches Housing Association", PENGE)
    added = sync_replied(ctx.db, ctx.settings.seed_dir)
    assert PENGE in added
    assert ctx.db.scalar("SELECT status FROM firms WHERE id=?", (fid,)) == "replied"
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='replied_synced'") >= 1


def test_the_rotation_skips_them_and_still_rotates_the_others(ctx):
    ctx.now = lambda: datetime(2026, 12, 23, 10, 0, tzinfo=UK)
    penge = _firm(ctx, "Penge Churches Housing Association", PENGE)
    ctl = _firm(ctx, "1 Stop Letting Solutions", CONTROL)
    due = {r["id"] for r in rotation_due(ctx, 50)}
    assert ctl in due and penge not in due                        # old code: both due (replied=0 on Ray's row)


def test_any_reply_on_record_keeps_a_firm_out_of_the_rotation(ctx):
    ctx.now = lambda: datetime(2026, 12, 23, 10, 0, tzinfo=UK)
    a = _firm(ctx, "Inbox Reply Lets", "inboxreply.co.uk")
    b = _firm(ctx, "Bot Reply Lets", "botreply.co.uk")
    c = _firm(ctx, "Silent Lets", "silentlets.co.uk")
    for dom in ("inboxreply.co.uk", "botreply.co.uk", "silentlets.co.uk"):
        ctx.db.execute("INSERT INTO contact_history(domain, channel, contacted_on, source, replied) VALUES "
                       "(?, 'form', '2026-12-08', 'forms_used:sent', 0)", (dom,))
    ctx.db.execute("INSERT INTO contact_history(domain, channel, contacted_on, source, replied) VALUES "
                   "('inboxreply.co.uk', 'email', '2026-12-10', 'ray_inbox', 1)")
    ctx.db.execute("INSERT INTO replies(firm_id, mailbox, from_addr, category, received_at) VALUES "
                   "(?, 'sales', 'ops@botreply.co.uk', 'question', '2026-12-12')", (b,))
    due = {r["id"] for r in rotation_due(ctx, 50)}
    assert c in due and a not in due and b not in due
