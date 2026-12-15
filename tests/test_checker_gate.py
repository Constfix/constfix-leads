"""Agent 3 send_gate + Gmail check, including launch tests (a) and (b)."""
import csv
import json
import re
from datetime import datetime

import pytest

from leadbot.checker import gate, gmail_seen_domain, next_touch, send_gate
from leadbot.checker.site import norm_phone
from leadbot.config import Mailbox
from leadbot.context import UK
from leadbot.db import norm_domain
from leadbot.importer import DNC_DOMAINS, DNC_EMAILS, DNC_NAMES, DNC_PHONES, NEVER_COLD_NAMES


@pytest.fixture
def gctx(ctx):
    ctx.now = lambda: datetime(2026, 12, 15, 10, 0, tzinfo=UK)
    gate._conns.clear()
    yield ctx
    gate._conns.clear()


def mk(ctx, name, domain, email=None, **kw):
    cols = {"name": name, "domain": domain, "website": f"https://{domain}/", "source": "test", "status": "verified",
            "is_corporate": 1, "company_no": "08123456", "fact_text": "you manage 40 blocks",
            "fact_quote": "We manage 40 blocks in Hackney.", "fact_url": f"https://{domain}/about", "channel": "email",
            **kw}
    fid = ctx.db.insert(f"INSERT INTO firms({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", list(cols.values()))
    ctx.db.insert("INSERT INTO contacts(firm_id, email, source_url, source_kind, published_on_own_site, mx_ok, "
                  "verify_status) VALUES (?,?,?,?,1,1,'good')",
                  (fid, email or f"office@{domain}", f"https://{domain}/contact", "own_site"))
    return fid


def sent(ctx, fid, day, kind="first", channel="email", mailbox=None):
    ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, mailbox, body, status, sent_at) "
                  "VALUES (?,?,?,?,?,'sent',?)", (fid, channel, kind, mailbox, "x", f"{day} 10:00:00"))


def fake_imap(ctx, monkeypatch, sent_to=(), received_from=(), fail=False, recent_sent_to=(), human_from=()):
    """Gmail stand-in. Any method that could change the mailbox raises."""
    ctx.settings.sales_mailbox = Mailbox("sales@constfix.co.uk", "smtp.gmail.com", 587, "imap.gmail.com", 993,
                                         "sales@constfix.co.uk", "pw", "sales")
    calls = []

    class FakeIMAP:
        def __init__(self, host, port):
            if fail:
                raise OSError("down")
            calls.append(("connect", host))

        def login(self, user, pw):
            calls.append(("login", user))

        def list(self):
            return "OK", [b'(\\HasNoChildren) "/" "INBOX"', b'(\\All \\HasNoChildren) "/" "[Gmail]/All Mail"']

        def select(self, mailbox, readonly=False):
            calls.append(("select", mailbox, readonly))
            return "OK", [b"3"]

        def search(self, charset, *crit):
            assert crit[0] == "X-GM-RAW"
            q = crit[1].strip('"')
            calls.append(("search", q))
            term = re.search(r"(?:from|to|cc|bcc):(?!me\b)(\S+)", q).group(1).strip("@)")
            if "newer_than:" in q:                                   # rotation: sales@ mail in the last N days
                n = int(term in recent_sent_to)
                return "OK", [" ".join(str(i + 1) for i in range(n)).encode()]
            if "-subject:" in q:                                     # rotation: non-automatic mail from them
                n = int(term in human_from)
                return "OK", [" ".join(str(i + 1) for i in range(n)).encode()]
            s, r = int(term in sent_to), int(term in received_from)
            n = s if q.startswith("from:me") else r if " OR " not in q else s + r
            return "OK", [" ".join(str(i + 1) for i in range(n)).encode()]

        def logout(self):
            pass

        def __getattr__(self, name):          # store / expunge / append / copy / move / delete ...
            raise AssertionError(f"mailbox would be modified: {name}")

    monkeypatch.setattr(gate, "_imap_factory", FakeIMAP)
    return calls


# ---------------------------------------------------------------- launch test (a)
def test_gmail_seen_domain_blocks_first_send(gctx, monkeypatch):
    calls = fake_imap(gctx, monkeypatch, sent_to={"emailedbefore.co.uk", "longago.co.uk"},
                      recent_sent_to={"emailedbefore.co.uk"})
    fid = mk(gctx, "Emailed Before Estates", "emailedbefore.co.uk")
    ok, why = send_gate(gctx, fid, "email")
    assert not ok and "sales@ emailed emailedbefore.co.uk in the last 30 days" in why
    # coordinator decision (15 Dec): Ray's own sales@ emails block only for the 30-day gap
    old = mk(gctx, "Long Ago Estates", "longago.co.uk")
    assert send_gate(gctx, old, "email") == (True, "ok")
    assert gmail_seen_domain(gctx, "https://www.emailedbefore.co.uk/x") is True
    assert gmail_seen_domain(gctx, "neverseen.co.uk") is False
    assert ("select", '"[Gmail]/All Mail"', True) in calls          # read-only
    assert sum(c[0] == "login" for c in calls) == 1                 # one connection reused
    clean = mk(gctx, "Clean Estates", "cleanestates.co.uk")
    assert send_gate(gctx, clean, "email") == (True, "ok")
    ev = gctx.db.all("SELECT data FROM events WHERE type='send_gate'")
    assert len(ev) == 3 and "pw" not in "".join(r["data"] for r in ev)


def test_gmail_check_followup_and_freemail(gctx, monkeypatch):
    fake_imap(gctx, monkeypatch, sent_to={"mailedonce.co.uk", "manualbatch.co.uk"},
              received_from={"answered.co.uk", "bob@gmail.com"}, human_from={"bob@gmail.com"})
    a = mk(gctx, "Mailed Once Estates", "mailedonce.co.uk")
    b = mk(gctx, "Answered Estates", "answered.co.uk")
    c = mk(gctx, "Bob Estates", "bobestates.co.uk", email="bob@gmail.com")
    d = mk(gctx, "Manual Batch Estates", "manualbatch.co.uk")
    sent(gctx, a, "2026-11-01", mailbox="sales@constfix.co.uk")      # our own first email went from sales@
    for f in (b, d):
        sent(gctx, f, "2026-11-01", channel="form")
    assert send_gate(gctx, a, "email", "followup") == (True, "ok")   # our own sent mail is fine for the follow-up
    ok, why = send_gate(gctx, b, "email", "followup")
    assert not ok and "answered.co.uk" in why
    ok, why = send_gate(gctx, d, "email", "followup")                # form + a sales@ email we never recorded
    assert not ok and "outside the bot" in why
    ok, why = send_gate(gctx, c, "email")                           # personal webmail is never cold-emailed (15 Dec)
    assert not ok and ("no sendable" in why or "bob@gmail.com" in why)


def test_gmail_unavailable_fails_closed(gctx, monkeypatch):
    fake_imap(gctx, monkeypatch, fail=True)
    fid = mk(gctx, "Clean Estates", "cleanestates.co.uk")
    ok, why = send_gate(gctx, fid, "email")
    assert not ok and why.startswith("gmail check failed")
    with pytest.raises(gate.GmailError):
        gmail_seen_domain(gctx, "cleanestates.co.uk")


def test_no_sales_mailbox(gctx):
    fid = mk(gctx, "Clean Estates", "cleanestates.co.uk")
    assert send_gate(gctx, fid, "email") == (True, "ok; gmail not checked (dry run)")
    gctx.settings.dry_run = False
    ok, why = send_gate(gctx, fid, "email")
    assert not ok and "not configured" in why


# ---------------------------------------------------------------- launch test (b)
def test_exclude_dnc_and_name_lists_all_blocked(gctx):
    seed = gctx.settings.seed_dir
    domains = list(dict.fromkeys(json.loads((seed / "exclude_domains.json").read_text()) + DNC_DOMAINS))
    for i, d in enumerate(domains):
        ok, why = send_gate(gctx, mk(gctx, f"Firm D{i}", d), "email")
        assert not ok and "suppressed" in why, d
    names = json.loads((seed / "exclude_names.json").read_text()) + DNC_NAMES + NEVER_COLD_NAMES
    for i, n in enumerate(names):
        ok, why = send_gate(gctx, mk(gctx, n, f"clean-name-{i}.co.uk"), "email")
        assert not ok and "suppressed name" in why, n
    for i, e in enumerate(DNC_EMAILS):
        ok, why = send_gate(gctx, mk(gctx, f"Firm E{i}", f"clean-email-{i}.co.uk", email=e), "email")
        assert not ok and "suppressed" in why, e
    for i, p in enumerate(DNC_PHONES):
        fid = mk(gctx, f"Firm P{i}", f"clean-phone-{i}.co.uk")
        gctx.db.log_event("verified", fid, "checker", {"phones": [norm_phone(p)]})
        ok, why = send_gate(gctx, fid, "email")
        assert not ok and "phone" in why, p
    assert send_gate(gctx, mk(gctx, "Clean Estates", "cleanestates.co.uk"), "email")[0]   # control


def test_forms_used_and_whatsapp_firms_within_30_days_blocked(gctx):
    with open(gctx.settings.seed_dir / "forms_used.csv", newline="") as f:
        rows = [r for r in csv.DictReader(f) if r["Status"].strip() == "Sent"
                and not gctx.db.is_suppressed("domain", r["Website"])][:20]
    ids = []
    for r in rows:
        fid = mk(gctx, r["Firm"], norm_domain(r["Website"]))
        ids.append(fid)
        for kind in ("first", "followup"):
            ok, why = send_gate(gctx, fid, "email", kind)
            assert not ok and "30-day rule" in why, r["Firm"]
    wa = mk(gctx, "Hexagon Letting Co Ltd", "hexagon-letting.co.uk")         # WhatsApp log, matched by name
    ok, why = send_gate(gctx, wa, "email")
    assert not ok and "whatsapp" in why
    gctx.now = lambda: datetime(2027, 1, 20, 10, 0, tzinfo=UK)                # 30 days are up
    for fid in ids[:5]:
        assert next_touch(gctx, fid) == "followup"
        assert send_gate(gctx, fid, "email", "followup")[0]                   # their one email follow-up
        ok, why = send_gate(gctx, fid, "email", "first")
        assert not ok and "contacted before" in why


def test_contact_rules(gctx):
    db = gctx.db
    a = mk(gctx, "Alpha Estates", "alpha-est.co.uk")
    sent(gctx, a, "2026-11-05")
    assert not send_gate(gctx, a, "email", "first")[0]
    assert send_gate(gctx, a, "email", "followup")[0]
    sent(gctx, a, "2026-12-01", kind="followup")
    assert "30-day" in send_gate(gctx, a, "email", "followup")[1]
    gctx.now = lambda: datetime(2027, 3, 1, 10, 0, tzinfo=UK)
    assert "follow-up already used" in send_gate(gctx, a, "email", "followup")[1]
    sent(gctx, a, "2027-01-15", kind="followup")
    assert "3 unanswered" in send_gate(gctx, a, "email", "followup")[1]
    b = mk(gctx, "Beta Estates", "beta-est.co.uk")
    sent(gctx, b, "2026-11-05")
    db.insert("INSERT INTO replies(firm_id, mailbox, category) VALUES (?, 'sales', 'ooo')", (b,))
    assert send_gate(gctx, b, "email", "followup")[0]                       # out-of-office is not a reply
    db.insert("INSERT INTO replies(firm_id, mailbox, from_addr, category) VALUES (NULL, 'sales', 'x@beta-est.co.uk', "
              "'interested')")
    assert "replied" in send_gate(gctx, b, "email", "followup")[1]
    assert send_gate(gctx, b, "email", "followup")[0] is False
    assert next_touch(gctx, b) is None and next_touch(gctx, a) is None
    c = mk(gctx, "Gamma Estates", "gamma-est.co.uk")
    assert next_touch(gctx, c) == "first"
    assert "nothing to follow up" in send_gate(gctx, c, "email", "followup")[1]


@pytest.mark.parametrize("change,channel,kind,reason", [
    ("UPDATE firms SET status='dnc'", "email", "first", "status is dnc"),
    ("UPDATE firms SET status='rejected'", "email", "first", "status is rejected"),
    ("UPDATE firms SET is_corporate=0", "email", "first", "PECR"),
    ("UPDATE firms SET fact_quote=NULL", "email", "first", "no fact quote"),
    ("UPDATE firms SET channel='form'", "email", "first", "checker chose form"),
    ("UPDATE contacts SET verify_status='unknown'", "email", "first", "no sendable"),
    ("UPDATE contacts SET dead=1", "email", "first", "no sendable"),
    ("UPDATE firms SET channel='form', form_url='https://x.co.uk/c', form_notes='{\"no_solicitation\": true}'",
     "form", "first", "no usable contact form"),
    ("INSERT INTO messages(firm_id, channel, kind, body, status) SELECT id, 'form', 'first', 'x', 'queued' FROM firms",
     "email", "first", "one channel per touch"),
    ("INSERT INTO kv(key, value) VALUES ('paused', '1')", "email", "first", "paused"),
    ("SELECT 1", "email", "apology", "cold messages only"),
    ("SELECT 1", "sms", "first", "unknown channel"),
])
def test_gate_blocks(gctx, change, channel, kind, reason):
    fid = mk(gctx, "Clean Estates", "cleanestates.co.uk")
    gctx.db.execute(change)
    ok, why = send_gate(gctx, fid, channel, kind)
    assert not ok and reason in why


def test_gate_fails_closed_on_errors(gctx, monkeypatch):
    assert send_gate(gctx, 99999, "email") == (False, "unknown firm")
    fid = mk(gctx, "Clean Estates", "cleanestates.co.uk")
    monkeypatch.setattr(gate, "touches", lambda *a: 1 / 0)
    ok, why = send_gate(gctx, fid, "email")
    assert not ok and "ZeroDivisionError" in why
