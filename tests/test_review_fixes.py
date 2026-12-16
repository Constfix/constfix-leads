"""Agent 1 review (15 Dec): bugs found in the day's changes, one test per fix."""
import threading
import time
from datetime import datetime, timezone

from leadbot import main as M
from leadbot.budget import Budget
from leadbot.checker import rules, send_gate
from leadbot.checker.check import fact_ok, short_firm
from leadbot.checker.gate import next_form_kind
from leadbot.context import UK
from leadbot.importer import import_forms_rotation
from leadbot.outreach_mail import write_message
from leadbot.outreach_mail.replies import approved_us, classify
from tests.test_checker_gate import fake_imap, gctx, mk, sent  # noqa: F401


def form_firm(ctx, name, domain, **kw):
    kw.setdefault("form_notes", '{"has_form": true, "form_kind": "general", "captcha": false}')
    return mk(ctx, name, domain, channel="form", form_url=f"https://{domain}/contact", status="contacted", **kw)


def firm(ctx, fid):
    return ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))


# ---- gate: rotation only for firms we've used a form on, and the right Gmail check
def test_rotation_needs_an_earlier_form(gctx):
    fid = form_firm(gctx, "Mailed Only Estates", "mailedonly.co.uk")
    sent(gctx, fid, "2026-11-01", channel="email")                   # we only ever emailed them
    assert next_form_kind(gctx, firm(gctx, fid)) is None
    ok, why = send_gate(gctx, fid, "form", "rotation")
    assert not ok and "never had a form" in why


def test_rotation_waits_30_days_after_an_email(gctx):
    fid = form_firm(gctx, "Both Estates", "bothestates.co.uk")
    sent(gctx, fid, "2026-11-01", channel="form")
    sent(gctx, fid, "2026-11-25", channel="email")                   # an email 20 days ago
    ok, why = send_gate(gctx, fid, "form", "rotation")
    assert not ok and "30-day rule after a non-form touch" in why
    gctx.now = lambda: datetime(2026, 12, 28, 10, 0, tzinfo=UK)
    assert send_gate(gctx, fid, "form", "rotation")[0]


def test_rotation_gmail_check_ignores_autoreplies(gctx, monkeypatch):
    gctx.settings.dry_run = False
    # every firm's form sent an acknowledgement to sales@ (received mail), that must not stop the rotation
    fake_imap(gctx, monkeypatch, sent_to={"autoack.co.uk", "recent.co.uk"},
              received_from={"autoack.co.uk", "human.co.uk", "recent.co.uk"},
              recent_sent_to={"recent.co.uk"}, human_from={"human.co.uk"})
    a = form_firm(gctx, "Auto Ack Estates", "autoack.co.uk")
    h = form_firm(gctx, "Human Estates", "human.co.uk")
    r = form_firm(gctx, "Recent Estates", "recent.co.uk")
    for f in (a, h, r):
        sent(gctx, f, "2026-11-20", channel="form")
    assert send_gate(gctx, a, "form", "rotation") == (True, "ok")
    ok, why = send_gate(gctx, h, "form", "rotation")
    assert not ok and "non-automatic" in why
    ok, why = send_gate(gctx, r, "form", "rotation")
    assert not ok and "in the last 14 days" in why
    ok, why = send_gate(gctx, a, "email", "followup")                 # email rules unchanged: any mail blocks
    assert not ok


# ---- lanes
def test_lanes_split_and_never_die(gctx, monkeypatch):
    lanes = {j.name: j.lane for j in M.jobs()}
    assert lanes["discovery"] == "find" and lanes["check"] == "check" and lanes["forms"] == "forms"
    assert lanes["send"] == lanes["replies"] == "main"
    calls = []

    class Boom:
        name = "boom"

        def due(self, ctx):
            calls.append(1)
            raise RuntimeError("database is locked")

    stop = threading.Event()
    monkeypatch.setattr(M, "TICK_SECONDS", 0.01)
    t = threading.Thread(target=M._lane_loop, args=(gctx, [Boom()], stop), daemon=True)
    t.start()
    time.sleep(0.2)
    assert t.is_alive() and len(calls) > 2                           # it kept going after the error
    assert M.stop_lanes(stop, [t], timeout=2) is True


def test_lane_ctx_reads_as_paused_while_restarting(gctx):
    stop = threading.Event()
    lc = M.LaneCtx(gctx, stop)
    assert lc.paused is False and lc.db is gctx.db and lc.dry_run == gctx.dry_run
    stop.set()
    assert lc.paused is True and gctx.paused is False                 # nothing written: no pause after restart
    lc.notifier = gctx.notifier                                       # attribute writes go to the shared context


# ---- budget: free share over the real number of days left
def test_free_share_uses_real_month_length(gctx, monkeypatch):
    b = Budget(gctx.db, gctx.limits)
    assert b.cap_usd == 0
    for day, month, left in ((1, 2, 28), (28, 2, 1), (30, 4, 1), (1, 12, 31), (31, 12, 1)):
        monkeypatch.setattr(Budget, "_now", staticmethod(lambda d=day, m=month: datetime(2027, m, d, 12,
                                                                                         tzinfo=timezone.utc)))
        assert b.free_share_today("brave") == 1000 // left
    # the last 4-hour block of the UTC day: the whole share is open (LEAD3 pacing spreads it over the day)
    monkeypatch.setattr(Budget, "_now", staticmethod(lambda: datetime.now(timezone.utc).replace(hour=23, minute=30)))
    share = b.free_share_today("brave")
    for _ in range(share):
        assert b.can_spend("brave")
        b.record("brave")
    assert not b.can_spend("brave")                                   # today's share used up


# ---- facts
def test_third_person_no_garbled_grammar():
    tp = rules.third_person
    good = {
        "We were established in 1999 and now manage 80 developments.":
            "Acme was established in 1999 and now manages 80 developments",
        "We need more landlords in Harrow.": "Acme needs more landlords in Harrow",
        "We are based in Ealing and let 300 homes.": "Acme is based in Ealing and lets 300 homes",
        "We have let and managed homes since 1990.": "Acme has let and managed homes since 1990",
        "We proudly manage 300 blocks in Barnet.": "Acme proudly manages 300 blocks in Barnet",
    }
    for s, want in good.items():
        assert tp(s, "Acme") == want and fact_ok(want, "Acme")
    for s in ("We don't charge any fees to 300 tenants.", "We can manage and maintain 200 blocks in Kent.",
              "We buy, sell and let homes across 10 boroughs.", "We aim to reply within 24 hours and manage 200 blocks.",
              "We Manage 200 Blocks In Croydon.", "Do we manage 300 blocks? Yes.", "We'll manage 300 blocks for you.",
              "We truly care about 300 landlords."):
        assert tp(s, "Acme") is None, s


def test_short_firm_names():
    assert short_firm("ACME BLOCK MANAGEMENT LTD") == "Acme Block Management"
    assert short_firm("Lawson Rutter Estate Agents in Fulham, Hammersmith & West Kensington") == \
        "Lawson Rutter Estate Agents"
    assert short_firm("SMITH LETTINGS (LONDON) LIMITED") == "Smith Lettings"
    assert short_firm("J & K ESTATES LTD") == "J & K Estates"
    assert short_firm("Living in London Ltd") == "Living in London"


# ---- approvals
def test_approval_needs_a_plain_statement(gctx):
    assert approved_us("Thanks Ray, we've added you to our approved contractor list.")
    assert approved_us("We can confirm you have been approved.")
    for t in ("Once you are approved you'll be able to quote.", "Have you been approved by Constructionline?",
              "We haven't added you to our approved contractor list yet.", "Unfortunately you have not been approved.",
              "If you have been approved by CHAS please send the certificate.",
              "To be added to our approved contractor list, register on our portal.",
              "Please complete our approved contractor form."):
        assert not approved_us(t), t

    class FakeLLM:
        available = True

        def json(self, *a, **k):
            return {"category": "approved", "summary": "x", "first_name": None}
    gctx.llm = FakeLLM()
    assert classify(gctx, "Re: x", "Please send your insurance documents.")[0] != "approved"   # AI alone: a lead


# ---- writer: say when, truthfully
def test_rotation_wording_says_when(gctx):
    fid = form_firm(gctx, "Late Estates", "lateestates.co.uk", fact_text=None)
    sent(gctx, fid, "2026-08-01", channel="form")
    sent(gctx, fid, "2026-09-10", channel="form")                     # rotation came round late (round 3 wording)
    mid = write_message(gctx, fid, kind="rotation", channel="form")
    body = gctx.db.scalar("SELECT body FROM messages WHERE id=?", (mid,))
    assert "a couple of weeks ago" not in body and "in September" in body


# ---- importer: excluded firms never join the rotation
def test_import_skips_excluded_firms(gctx):
    import csv
    with open(gctx.settings.seed_dir / "forms_used.csv", newline="") as f:
        rows = [r for r in csv.DictReader(f) if r["Status"] == "Sent"]
    victim = rows[0]
    gctx.db.suppress("domain", victim["Website"], "client", "test")
    import_forms_rotation(gctx.db, gctx.settings.seed_dir)
    from leadbot.db import norm_domain
    assert not gctx.db.one("SELECT 1 FROM firms WHERE domain=?", (norm_domain(victim["Website"]),))


# ---- retry of 'retry later' rejects (live: 49 firms stuck after the missing-lxml image)
def test_retryable_rejects_are_requeued_three_times(gctx):
    from leadbot.checker.check import requeue_retryable
    db = gctx.db
    err = mk(gctx, "Err Estates", "errestates.co.uk", status="rejected",
             reject_reason="checker error (FeatureNotFound), retry later")
    slow = mk(gctx, "Slow Estates", "slowestates.co.uk", status="rejected",
              reject_reason="site unreachable or blocks bots (ConnectTimeout)")
    real = mk(gctx, "Real Reject Estates", "realreject.co.uk", status="rejected",
              reject_reason="no verifiable fact")
    blocked = mk(gctx, "Blocked Estates", "blockedestates.co.uk", status="rejected",
                 reject_reason="site unreachable or blocks bots (blocked)")
    stuck = mk(gctx, "Stuck Estates", "stuckestates.co.uk", status="checking")
    db.execute("UPDATE firms SET checked_at=datetime('now','-7 hours'), updated_at=datetime('now','-2 hours')")
    out = requeue_retryable(gctx)
    assert out == {"requeued": 2, "gave_up": 0, "unstuck": 1}
    st = {f: db.scalar("SELECT status FROM firms WHERE id=?", (f,)) for f in (err, slow, real, blocked, stuck)}
    assert st == {err: "found", slow: "found", real: "rejected", blocked: "rejected", stuck: "found"}
    db.execute("UPDATE firms SET status='rejected', checked_at=datetime('now','-1 hours') WHERE id=?", (err,))
    assert requeue_retryable(gctx)["requeued"] == 0                   # not before 6 hours
    for n in (2, 3):
        db.execute("UPDATE firms SET status='rejected', checked_at=datetime('now','-7 hours') WHERE id=?", (err,))
        assert requeue_retryable(gctx)["requeued"] >= 1
    db.execute("UPDATE firms SET status='rejected', checked_at=datetime('now','-7 hours') WHERE id=?", (err,))
    out = requeue_retryable(gctx)
    assert db.scalar("SELECT status FROM firms WHERE id=?", (err,)) == "rejected" and out["gave_up"] >= 1   # 3 tries
    assert {j.name: j.lane for j in M.jobs()}["recheck"] == "check"


# ---- review round 2 (forms / webapp): crash between click and result, unconfirmed forms, safe reaping
def test_unconfirmed_or_unknown_form_counts_as_a_contact(gctx):
    from leadbot.checker.gate import touches
    db = gctx.db
    fid = mk(gctx, "Unknown Result Ltd", "unknownresult.co.uk", channel="form", status="contacted",
             form_url="https://unknownresult.co.uk/contact",
             form_notes='{"has_form": true, "form_kind": "general", "captcha": false}')
    db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES (?,?,?,?,?,?)",
              (fid, "form", "first", "x", "failed", "2026-12-10 10:00:00"))           # clicked, no confirmation
    db.insert("INSERT INTO messages(firm_id, channel, kind, body, status) VALUES (?,?,?,?,?)",
              (fid, "form", "first", "x", "failed"))                                 # never clicked: not a touch
    past, _ = touches(gctx, db.one("SELECT * FROM firms WHERE id=?", (fid,)))
    assert [str(d) for d, _ in past] == ["2026-12-10"]
    ok, why = send_gate(gctx, fid, "email", "first")                                 # no second cold touch yet
    assert not ok


def test_crash_after_click_is_never_sent_again(gctx):
    from leadbot.forms.submit import done_today, pick_firms, recover_unfinished
    db = gctx.db
    gctx.settings.dry_run = False
    fid = mk(gctx, "Crash Ltd", "crashltd.co.uk", channel="form", status="verified",
             form_url="https://crashltd.co.uk/contact",
             form_notes='{"has_form": true, "form_kind": "general", "captcha": false}')
    now_utc = gctx.now().astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    mid = db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES (?,?,?,?,?,?)",
                    (fid, "form", "first", "x", "sending", now_utc))                 # the bot died after the click
    assert done_today(gctx) == 1                                                      # counts against the cap
    assert fid not in [r["id"] for r in pick_firms(gctx, 50)]                         # never picked again
    db.execute("UPDATE messages SET sent_at=datetime('now','-30 minutes') WHERE id=?", (mid,))
    assert recover_unfinished(gctx) == 1
    m = db.one("SELECT status, blocked_reason FROM messages WHERE id=?", (mid,))
    # probably arrived: a contact that rotates like a send, shown as unconfirmed (agent 2, forms results)
    assert m["status"] == "sent" and m["blocked_reason"].startswith("sent_unconfirmed: result unknown")
    assert db.scalar("SELECT status FROM firms WHERE id=?", (fid,)) == "contacted"


def test_reap_only_waits_on_its_own_zombies(monkeypatch):
    import os
    import subprocess
    from leadbot.forms import browser as BR
    s = BR.Session()
    s._dead_pids = [1, 999999]                         # init (not ours) and a pid that doesn't exist
    waited = []
    monkeypatch.setattr(os, "waitpid", lambda pid, flags: waited.append(pid) or (0, 0))
    s.reap()
    assert waited == [] and s._dead_pids == []
    p = subprocess.Popen(["sleep", "0"])               # our own child, exits -> zombie until reaped
    import time as _t
    _t.sleep(0.3)
    monkeypatch.undo()
    s._dead_pids = [p.pid]
    s.reap()
    assert s._dead_pids == [] and BR._stat(p.pid) is None
