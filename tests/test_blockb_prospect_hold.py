"""REVIEW1 S6 (release 10): the Ray-approved prospect batch (outreach_mail/prospects.py) sent each draft to its fixed
address after only dead / bad / suppressed and send_gate - and send_gate asks whether ANY of the firm's addresses is
sendable, so the director check never ran on the address actually used. Live: kv prospects_ok = 1, draft #4
(Girdlers' Company almshouses -> sarah@girdlers.co.uk) among the first from 08:00 UK on 17 Dec.

Now the exact address passes address_rules.send_hold (the main lane's per-address rule: officers fail closed) right
before deliver(). A held draft is parked - kv prospect:<n> = 'held: <reason>', its message 'blocked' with the reason,
Ray's prospect list - never deleted and never re-routed to another address. Only send_hold's own 'tried again later'
reason (MX lookup failed just now) leaves it for the next run."""
from datetime import timedelta

import pytest

import leadbot.checker as chk
from leadbot.checker import officers as OF
from leadbot.outreach_mail import address_rules as AR
from leadbot.outreach_mail import send_prospect_batch
from tests.test_mail import m  # noqa: F401  fixture (fake SMTP, sales@ mailbox, a Wednesday)

SARAH = "sarah@girdlers.co.uk"


@pytest.fixture
def batch(m, monkeypatch):  # noqa: F811
    def fake_check(ctx, fid):
        ctx.db.execute("UPDATE firms SET status='verified', is_corporate=1, channel='email', company_no='00000004', "
                       "fact_quote='q', fact_url='https://x' WHERE id=?", (fid,))
        ctx.db.execute("UPDATE contacts SET published_on_own_site=1 WHERE firm_id=?", (fid,))   # found by the crawl
        return "verified"
    monkeypatch.setattr(chk, "check_firm", fake_check)
    m.db.kv_set("prospects_ok", "1")
    return m


def run_until(ctx, n=12):
    """Runs the batch through the morning (one send per run, paced), as the scheduler would."""
    start = ctx.now()
    for i in range(n):
        ctx.now = (lambda t: (lambda: t))(start + timedelta(minutes=10 * i))
        send_prospect_batch(ctx)


def girdlers(ctx):
    return ctx.db.one("SELECT * FROM messages WHERE kind='prospect' AND subject LIKE '%Girdlers%'")


def test_a_director_named_address_is_held_and_parked_not_sent(batch, monkeypatch):
    monkeypatch.setattr(OF, "officers", lambda ctx, no, lookup=True:
                        [{"name": "SMITH, Sarah Jane", "role": "director", "resigned": False}])
    run_until(batch)
    row = girdlers(batch)
    assert row["status"] == "blocked"                                            # old: 'dry_run' (sent)
    assert row["blocked_reason"].startswith("held: a named address of a Companies House officer (director")
    assert batch.db.kv_get("prospect_dry:4").startswith("held: a named address of a Companies House officer")
    assert batch.db.scalar("SELECT COUNT(*) FROM ray_queue WHERE title LIKE 'Prospect 4:%'") == 1
    assert batch.db.scalar("SELECT COUNT(*) FROM events WHERE type='prospect_held'") == 1
    # parked, never re-routed: nothing else went to the firm, and later runs leave it alone
    fid = row["firm_id"]
    assert batch.db.scalar("SELECT COUNT(*) FROM messages WHERE firm_id=?", (fid,)) == 1
    run_until(batch, 3)
    assert batch.db.scalar("SELECT COUNT(*) FROM messages WHERE firm_id=?", (fid,)) == 1
    # the rest of the batch still goes out
    assert batch.db.scalar("SELECT COUNT(*) FROM messages WHERE kind='prospect' AND status='dry_run'") >= 9


def test_officers_that_cant_be_checked_hold_the_named_address(batch, monkeypatch):
    monkeypatch.setattr(OF, "officers", lambda ctx, no, lookup=True: None)      # Companies House down / allowance used
    run_until(batch)
    row = girdlers(batch)
    assert row["status"] == "blocked" and "officers can't be checked now" in row["blocked_reason"]
    sent = [r["email"] for r in batch.db.all("SELECT c.email FROM messages x JOIN contacts c ON c.id=x.contact_id "
                                              "WHERE x.kind='prospect' AND x.status='dry_run'")]
    assert SARAH not in sent and "admin@richardwatts.org.uk" in sent               # role inboxes need no officer check


def test_a_named_address_that_is_no_officer_is_sent(batch, monkeypatch):
    monkeypatch.setattr(OF, "officers", lambda ctx, no, lookup=True:
                        [{"name": "JONES, Peter", "role": "director", "resigned": False}])
    run_until(batch)
    assert girdlers(batch)["status"] == "dry_run"


def test_an_address_not_found_on_the_firms_site_is_held(batch, monkeypatch):
    def unpublished(ctx, fid):
        ctx.db.execute("UPDATE firms SET status='verified', is_corporate=1, channel='email', fact_quote='q', "
                       "fact_url='https://x' WHERE id=?", (fid,))
        return "verified"
    monkeypatch.setattr(chk, "check_firm", unpublished)
    send_prospect_batch(batch)
    row = batch.db.one("SELECT * FROM messages WHERE kind='prospect' ORDER BY id LIMIT 1")
    assert row["status"] == "blocked" and "not published on the firm's own website" in row["blocked_reason"]
    assert not batch.db.scalar("SELECT COUNT(*) FROM messages WHERE kind='prospect' AND status='dry_run'")


def test_a_failed_mx_lookup_waits_for_the_next_run_instead_of_parking(batch, monkeypatch):
    monkeypatch.setattr(AR, "MX_LOOKUP", lambda d: None)                      # DNS failed just now
    send_prospect_batch(batch)
    first = batch.db.one("SELECT * FROM messages WHERE kind='prospect' ORDER BY id LIMIT 1")
    assert first["status"] == "blocked" and first["blocked_reason"].startswith("held for now: mail server lookup")
    assert batch.db.kv_get("prospect_dry:1") is None                          # not parked
    monkeypatch.setattr(AR, "MX_LOOKUP", lambda d: True)
    batch.now = (lambda t: (lambda: t))(batch.now() + timedelta(minutes=10))
    assert send_prospect_batch(batch) == 1 and batch.db.kv_get("prospect_dry:1") == "dry_run"


def test_a_rule_error_holds(batch, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(AR, "send_hold", boom)
    assert send_prospect_batch(batch) == 0
    row = batch.db.one("SELECT * FROM messages WHERE kind='prospect' ORDER BY id LIMIT 1")
    assert row["status"] == "blocked" and "address rule error (RuntimeError)" in row["blocked_reason"]
