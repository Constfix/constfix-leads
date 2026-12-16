"""CONV1 (16 Dec, Ray's '1000 forms actually submitted with thank you' a day): more of the firms we try end up ACCEPTED,
counted honestly.

1. A 'not sure' form (no thank-you seen) that the firm's own system later answered by email is proven
   (replies.confirm_form_by_email -> proof_level 'email', 'Confirmed by email from <their domain>'). It keeps its old
   'sent_unconfirmed: ...' reason, and the counts read that reason first: it stayed amber on the Live card, and the
   accepted count (Ray's target, forms.cap_counts accepted) left it out. The stored proof level now wins, as
   proof_words.level_of already does for the Forms tab."""
from datetime import datetime

from leadbot.forms import submit as S
from leadbot.outreach_mail import replies as R
from leadbot.webapp import data, live
from leadbot.webapp.data import UK
from tests.test_forms import fctx  # noqa: F401  fixture
from tests.test_webapp import limits
from tests.test_cap_accepted import _firm, _live, _row

NOW = datetime(2026, 12, 15, 15, 0, tzinfo=UK)


def test_not_sure_form_proven_by_their_auto_reply_counts_as_accepted(fctx):
    _live(fctx)
    f1, f2 = _firm(fctx, 2)
    proven = _row(fctx, f1, "sent", proof="unconfirmed", reason="sent_unconfirmed: form cleared, no confirmation")
    _row(fctx, f2, "sent", proof="unconfirmed", reason="sent_unconfirmed: left the form page, no confirmation")
    assert S.accepted_today(fctx) == 0
    firm = fctx.db.one("SELECT * FROM firms WHERE id=?", (f1,))
    # their system emails sales@ back: 'Thank you for your enquiry' from their own domain
    assert R.confirm_form_by_email(fctx, firm, None, "noreply@f0.test", "Thank you for your enquiry", "autoack") == proven
    m = fctx.db.one("SELECT proof_level, blocked_reason FROM messages WHERE id=?", (proven,))
    assert m["proof_level"] == "email" and m["blocked_reason"].startswith("sent_unconfirmed")   # reason kept (history)
    assert S.accepted_today(fctx) == 1                      # counts toward Ray's accepted target now
    assert S.done_today(fctx) == 1
    # never without evidence: the other 'not sure' form stays not sure
    assert fctx.db.one("SELECT proof_level FROM messages WHERE firm_id=?", (f2,))["proof_level"] == "unconfirmed"


def _sent_rows(ctx):
    fa, fb, fc = _firm(ctx, 3)
    t = "2026-12-15 14:00:00"
    for fid, level, reason in ((fa, "email", "sent_unconfirmed: form cleared, no confirmation and no error"),
                               (fb, "unconfirmed", "sent_unconfirmed: left the form page"),
                               (fc, "server", None)):
        ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at, created_at, proof_level, "
                      "blocked_reason) VALUES (?,?,?,?,?,?,?,?,?)", (fid, "form", "first", "x", "sent", t, t, level, reason))


def test_live_card_and_forms_tab_count_the_email_proof_as_accepted(fctx):
    _sent_rows(fctx)
    conn = data.connect_ro(fctx.settings.db_path)
    c = live.counters(conn, limits(fctx), NOW, False)
    assert (c["forms"], c["forms_confirmed"], c["forms_unconfirmed"]) == (3, 2, 1)     # was 3, 1, 2
    t = data.forms_tab(conn, limits(fctx), NOW, False)
    assert (t["confirmed"], t["unconfirmed"], t["by_email"]) == (2, 1, 1)


def test_report_sql_agrees_with_level_of():
    """The SQL marker and proof_words.level_of give the same answer for every stored combination."""
    import sqlite3
    from leadbot.proof_words import level_of
    from leadbot.report import UNCONF_SQL
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE messages(id INTEGER PRIMARY KEY, status, blocked_reason, proof_level)")
    combos = [(st, r, lv) for st in ("sent",) for r in (None, "sent_unconfirmed: x", "sent by hand by Ray")
              for lv in (None, "email", "server", "page", "unconfirmed")]
    for st, r, lv in combos:
        con.execute("INSERT INTO messages(status, blocked_reason, proof_level) VALUES (?,?,?)", (st, r, lv))
    got = {i for (i,) in con.execute(f"SELECT id FROM messages WHERE {UNCONF_SQL}")}
    want = {i for i, (st, r, lv) in enumerate(combos, 1) if level_of(st, r, lv) == "unconfirmed"
            and not (r or "").startswith("sent by hand")}
    by_hand_unproven = {i for i, (st, r, lv) in enumerate(combos, 1) if (r or "").startswith("sent by hand")
                        and lv == "unconfirmed"}
    assert got == want | by_hand_unproven
