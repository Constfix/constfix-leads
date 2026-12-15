"""Ray (16 Dec 02:41): the 500 a day counts only forms the SITE ACCEPTED (forms.cap_counts: accepted). Failed,
'no clear answer', Ray's CAPTCHA queue and send-by-hand rows never use it up; forms.max_attempts_per_day (900) is a
hard ceiling on clicks so failures can't spin the lane; cap_counts: attempts keeps the old count."""
from leadbot.forms import submit as S
from tests.test_forms import browser, fctx, site  # noqa: F401  fixtures
from tests.test_forms_workers import _Limits


def _firm(ctx, n=1):
    return [ctx.db.insert("INSERT INTO firms(name, domain, source, status) VALUES (?,?,?,?)",
                          (f"F{i} Ltd", f"f{i}.test", "test", "verified")) for i in range(n)]


def _row(ctx, fid, status, *, proof=None, reason=None, variant=None, sent=True):
    return ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at, proof_level, "
                         "blocked_reason, variant) VALUES (?,?,?,?,?,?,?,?,?)",
                         (fid, "form", "first", "x", status, S._utc(ctx) if sent else None, proof, reason, variant))


def _live(ctx, **forms):
    ctx.settings.dry_run = False
    ctx.limits = _Limits(ctx.limits, **forms)


def test_live_config_counts_accepted_with_a_900_ceiling(fctx):
    assert fctx.limits.get("forms", "cap_counts") == "accepted" and S.cap_counts(fctx) == "accepted"
    assert S.max_attempts_per_day(fctx) == 900


def test_only_accepted_forms_count(fctx):
    _live(fctx)
    f = _firm(fctx)[0]
    _row(fctx, f, "sent", proof="server")
    _row(fctx, f, "sent", proof="page")
    _row(fctx, f, "sent", proof="email")
    _row(fctx, f, "sent", proof="unconfirmed", reason="sent_unconfirmed: no thank-you")   # no clear answer
    _row(fctx, f, "failed", reason="error shown: x")
    _row(fctx, f, "sent", proof="server", variant="assist")                               # Ray's CAPTCHA queue
    _row(fctx, f, "sent", proof="server", variant="by_hand")                              # Ray's send-by-hand list
    _row(fctx, f, "sending")                                                              # mid-send: may be accepted
    assert S.accepted_today(fctx) == 4 and S.done_today(fctx) == 4
    assert S.attempts_today(fctx) == 6                     # every click of the bot (not assist / by-hand)


def test_cap_stops_at_accepted_while_failures_continue_to_the_ceiling(fctx, monkeypatch):
    _live(fctx, max_attempts_per_day=10)
    monkeypatch.setattr(S, "forms_cap_today", lambda c: 3)
    fids = _firm(fctx, 20)
    for f in fids[:2]:
        _row(fctx, f, "sent", proof="server")              # 2 accepted
    for f in fids[2:7]:
        _row(fctx, f, "failed", reason="error shown: x")   # 5 failed: don't use up the 3
    assert S.room_today(fctx) == 1
    m = _row(fctx, fids[8], "drafted", sent=False)
    assert S._reserve_send(fctx, m)                        # 2 accepted + 1 sending < 3: go
    fctx.db.execute("UPDATE messages SET status='sent', proof_level='server' WHERE id=?", (m,))
    assert S.done_today(fctx) == 3 and S.room_today(fctx) == 0
    assert not S._reserve_send(fctx, _row(fctx, fids[9], "drafted", sent=False))   # 3 accepted: cap reached


def test_the_attempts_ceiling_stops_the_lane(fctx, monkeypatch):
    _live(fctx, max_attempts_per_day=4)
    monkeypatch.setattr(S, "forms_cap_today", lambda c: 500)
    fids = _firm(fctx, 6)
    for f in fids[:4]:
        _row(fctx, f, "failed", reason="error shown: x")   # 0 accepted, 4 clicks
    assert S.done_today(fctx) == 0 and S.room_today(fctx) == 0
    assert not S._reserve_send(fctx, _row(fctx, fids[5], "drafted", sent=False))
    out = S.submit_due_forms(fctx, 5, browser=object(), sleep=lambda s: None)
    assert "attempts ceiling" in out.get("note", ""), out


def test_attempts_mode_keeps_the_old_count(fctx, monkeypatch):
    _live(fctx, cap_counts="attempts")
    monkeypatch.setattr(S, "forms_cap_today", lambda c: 3)
    fids = _firm(fctx, 5)
    _row(fctx, fids[0], "sent", proof="server")
    _row(fctx, fids[1], "failed", reason="x")
    _row(fctx, fids[2], "sent", proof="unconfirmed", reason="sent_unconfirmed: x")
    assert S.cap_counts(fctx) == "attempts" and S.done_today(fctx) == 3 and S.room_today(fctx) == 0
    assert not S._reserve_send(fctx, _row(fctx, fids[3], "drafted", sent=False))


def test_subject_box_uses_the_message_subject_only_with_form_subjects(fctx, site, browser, monkeypatch):  # noqa: F811
    """IMP2c: the Subject box gets messages.subject when the writer sets FORM subjects (writer.form_subject);
    otherwise the old fixed subject (an older writer stored an email subject there)."""
    from leadbot.outreach_mail import writer as w
    from tests.test_forms import Handler, add_firm
    assert S.USES_MESSAGE_SUBJECT is True
    fctx.settings.dry_run = False
    import leadbot.outreach_mail as OM
    real_write = OM.write_message                       # fctx's stand-in writer

    def write(c, firm_id, kind="first", channel="email"):
        mid = real_write(c, firm_id, kind=kind, channel=channel)
        c.db.execute("UPDATE messages SET subject='Repairs contractor available over Christmas and New Year' WHERE id=?",
                     (mid,))
        return mid
    monkeypatch.setattr(OM, "write_message", write, raising=False)
    monkeypatch.delattr(w, "form_subject", raising=False)
    add_firm(fctx, site, "fields.html", key="subj_old")
    S.submit_due_forms(fctx, 5, browser=browser, sleep=lambda s: None)
    posts = [d for p, d in Handler.posts if p == "/submit"]
    assert posts and all(d.get("subject") in (None, S.SUBJECT) for d in posts), posts
    Handler.posts.clear()
    monkeypatch.setattr(w, "form_subject", lambda c: "x", raising=False)
    add_firm(fctx, site, "fields.html", key="subj_new")
    S.submit_due_forms(fctx, 5, browser=browser, sleep=lambda s: None)
    posts = [d for p, d in Handler.posts if p == "/submit"]
    assert any(d.get("subject") == "Repairs contractor available over Christmas and New Year" for d in posts), posts
