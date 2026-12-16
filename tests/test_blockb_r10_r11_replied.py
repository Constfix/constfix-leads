"""BLOCKB R10 / R11 (research R2 round 3) - gate dry runs on the live cases.
R10: #2658 BRINPAT MANAGEMENT LTD (brinpat.com) - a person wrote to sales@ from brinpat.co.uk (contact_history
     ray_inbox replied=1 on the twin); a reply or a touch on a twin domain (another ending, hyphens) is the firm's own.
R11: Ray's WhatsApp rows have no domain; the gate matches them by the firm's name (#1337 STADIUM RESIDENTIAL LTD,
     #1615 HUDSON & BROWN RESIDENTIAL LTD: WhatsApp 12 Dec -> no bot contact for 30 days)."""
from leadbot.checker import send_gate
from leadbot.checker.gate import touches
from tests.test_checker_gate import gctx, mk  # noqa: F401  fixtures


def _hist(ctx, domain, source, replied=0, day="2026-12-14", channel="email", name=None):
    ctx.db.execute("INSERT INTO contact_history(domain, firm_name, channel, contacted_on, source, replied) VALUES "
                   "(?,?,?,?,?,?)", (domain, name, channel, day, source, replied))


def test_r10_a_reply_from_the_twin_domain_is_the_firms_own(gctx):
    fid = mk(gctx, "BRINPAT MANAGEMENT LTD", "brinpat.com")
    _hist(gctx, "brinpat.co.uk", "ray_inbox", replied=1, day="2026-12-16")
    firm = gctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))
    assert touches(gctx, firm)[1] is True                                     # old code: False
    ok, why = send_gate(gctx, fid, "email")
    assert not ok and "replied" in why


def test_r10_a_bot_reply_row_from_the_hyphen_twin(gctx):
    fid = mk(gctx, "Quick Homes Ltd", "quickhomes.co.uk")
    gctx.db.execute("INSERT INTO replies(mailbox, from_addr, category, received_at) VALUES "
                    "('sales', 'jo@quick-homes.co.uk', 'question', '2026-12-15')")
    assert not send_gate(gctx, fid, "email")[0]


def test_r10_other_domains_are_not_twins(gctx):
    fid = mk(gctx, "Brinpat Lettings", "brinpatlettings.co.uk")
    _hist(gctx, "brinpat.co.uk", "ray_inbox", replied=1)
    _hist(gctx, "fry.com", "ray_inbox", replied=1)
    assert send_gate(gctx, fid, "email")[0]
    short = mk(gctx, "Fry Lettings", "fry.co.uk")                             # labels under 5 letters: exact only
    assert touches(gctx, gctx.db.one("SELECT * FROM firms WHERE id=?", (short,)))[1] is False


def test_r11_whatsapp_rows_without_a_domain_match_by_name(gctx):
    """The seed's WhatsApp log (domain NULL) holds both firms (12 Dec): the gate already matches them by name -
    a dry run on the live names, plus a firm with no WhatsApp row as the control."""
    rows = gctx.db.all("SELECT * FROM contact_history WHERE source LIKE 'whatsapp_log:%' AND domain IS NULL AND "
                       "(firm_name LIKE 'Stadium%' OR firm_name LIKE 'Hudson%')")
    assert len(rows) >= 2
    for name, dom in (("STADIUM RESIDENTIAL LTD", "stadiumresidential.co.uk"),
                      ("HUDSON & BROWN RESIDENTIAL LTD", "hudsonandbrown.co.uk")):
        fid = mk(gctx, name, dom)
        past, _ = touches(gctx, gctx.db.one("SELECT * FROM firms WHERE id=?", (fid,)))
        assert any(ch == "whatsapp" for _, ch in past), name
        ok, why = send_gate(gctx, fid, "email")
        assert not ok, (name, why)
    assert send_gate(gctx, mk(gctx, "Stadium Lettings Ltd", "stadiumlettings.co.uk"), "email")[0]    # control


def test_a7_twin_index_is_built_once_and_sees_new_rows(gctx):
    """Review A7: the twin lookup reads one cached label index (rebuilt only when a row is added), not two full-table
    LIKE scans per touches() call - and a row added later is still seen."""
    from leadbot.checker import gate
    db = gctx.db
    queries = []
    real_all = db.all

    def counting(sql, *a, **k):
        queries.append(sql)
        return real_all(sql, *a, **k)
    db.all = counting
    try:
        assert gate.twin_domains(db, {"quillbrook.co.uk"}) == set()
        n = sum("DISTINCT" in q for q in queries)
        assert gate.twin_domains(db, {"quillbrook.co.uk"}) == set()
        assert sum("DISTINCT" in q for q in queries) == n                     # cached: no new scan
        assert not any("LIKE" in q for q in queries)
        db.execute("INSERT INTO contact_history(domain, channel, contacted_on, source, replied) VALUES "
                   "('quillbrook.com', 'email', '2026-12-16', 'ray_inbox', 1)")
        assert gate.twin_domains(db, {"quillbrook.co.uk"}) == {"quillbrook.com"}
    finally:
        db.all = real_all
