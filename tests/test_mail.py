"""Agent 4 tests: writer, caps, placement, sending, replies, health, prospects. Fake SMTP/IMAP only (no network)."""
import email
import imaplib
import re
import smtplib
from datetime import datetime
from email import policy
from email.message import EmailMessage
from email.utils import make_msgid
from zoneinfo import ZoneInfo

import pytest

from leadbot.config import Mailbox
from leadbot.facts import OPT_OUT_LINE, SIGN_OFF, SIGNATURE, check_form_message, check_text

UK = ZoneInfo("Europe/London")
OUT, SALES, SEED = "ray@constfix-mail.co.uk", "sales@constfix.co.uk", "seed1@gmail.com"


def at(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=UK)


WED = at(2026, 12, 16, 10, 30)


class FakeSMTP:
    sent: list = []
    route: dict = {}          # sender -> folder for seed inboxes ('INBOX', '[Gmail]/Spam' or None = lost)

    def __init__(self, host, port, timeout=None, context=None):
        pass

    def ehlo(self):
        pass

    def starttls(self, context=None):
        pass

    def login(self, user, password):
        pass

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)
        to = msg["To"]
        if to in FakeIMAP.store and to == SEED:
            folder = FakeSMTP.route.get(re.search(r"<(.+)>", msg["From"]).group(1), "INBOX")
            if folder:
                FakeIMAP.add(to, msg.as_bytes(policy=policy.SMTP), folder)

    def quit(self):
        pass


class FakeIMAP:
    store: dict = {}          # account -> folder -> [(uid, raw)]

    @classmethod
    def add(cls, account, raw, folder="INBOX"):
        box = cls.store.setdefault(account, {}).setdefault(folder, [])
        box.append((max([u for u, _ in box] or [0]) + 1, raw))

    def __init__(self, host, port, ssl_context=None):
        self.acct, self.folder = None, None

    def login(self, user, password):
        self.acct = user
        FakeIMAP.store.setdefault(user, {}).setdefault("INBOX", [])

    def list(self):
        return "OK", [b'(\\HasNoChildren \\Drafts) "/" "[Gmail]/Drafts"', b'(\\HasNoChildren \\Junk) "/" "[Gmail]/Spam"',
                      b'(\\HasNoChildren \\Sent) "/" "[Gmail]/Sent Mail"']

    def status(self, mbox, what):
        name = mbox.strip('"')
        box = FakeIMAP.store[self.acct].get(name, [])
        return "OK", [f'"{name}" (UIDNEXT {max([u for u, _ in box] or [0]) + 1} UIDVALIDITY 7)'.encode()]

    def select(self, mbox, readonly=False):
        assert readonly, "mailboxes must be opened read-only"
        name = mbox.strip('"')
        if name not in FakeIMAP.store[self.acct] and name not in ("INBOX", "[Gmail]/Sent Mail"):
            return "NO", [b"no such folder"]
        self.folder = name
        return "OK", [b"1"]

    def uid(self, cmd, *args):
        box = FakeIMAP.store[self.acct].get(self.folder, [])
        if cmd == "SEARCH":
            key, vals = args[1], [v.strip('"').lower() for v in args[2:]]
            if key == "UID":
                lo = int(vals[0].split(":")[0])
                hits = [u for u, _ in box if u >= lo]
            else:
                hits = [u for u, raw in box if vals[-1] in raw.decode("utf-8", "ignore").lower()]
            return "OK", [" ".join(map(str, hits)).encode()]
        if cmd == "FETCH":
            assert "PEEK" in args[1], "never mark messages read"
            raw = dict(box)[int(args[0])]
            if "HEADER" in args[1]:
                raw = raw.split(b"\r\n\r\n", 1)[0] + b"\r\n\r\n"
            return "OK", [(b"1 (UID 1 BODY[] {1}", raw), b")"]
        raise AssertionError(cmd)

    def append(self, mbox, flags, date_time, message):
        FakeIMAP.store[self.acct].setdefault(mbox.strip('"'), []).append((0, message))
        FakeIMAP.store[self.acct].setdefault("_flags", []).append(flags)
        return "OK", [b""]

    def store_(self, *a):
        raise AssertionError("never change flags")

    def expunge(self):
        raise AssertionError("never delete")

    def logout(self):
        pass


def mbox(addr, kind):
    return Mailbox(addr, "smtp.test", 587, "imap.test", 993, addr, "secret-pw", kind)


@pytest.fixture
def m(ctx, monkeypatch):
    FakeSMTP.sent, FakeSMTP.route, FakeIMAP.store = [], {}, {}
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeIMAP)
    ctx.settings.outreach_mailboxes = [mbox(OUT, "outreach")]
    ctx.settings.sales_mailbox = mbox(SALES, "sales")
    ctx.settings.seed_inboxes = []
    ctx.now = lambda: WED
    import leadbot.checker as chk
    monkeypatch.setattr(chk, "send_gate", lambda c, fid, ch, kind="first": (True, "ok"))
    return ctx


def add_firm(ctx, name="Acme Blocks Ltd", domain="acmeblocks.co.uk", mail="sarah@acmeblocks.co.uk", first="Sarah",
             generic=0, fact="Acme Blocks manages 40 blocks across Hackney and Islington", segment="core"):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, source, status, channel, segment, fact_text, fact_quote, "
                        "fact_url, score, is_corporate) VALUES (?,?,?,?,?,?,?,?,?,?,1)",
                        (name, domain, "test", "verified", "email", segment, fact, "We manage 40 blocks",
                         f"https://{domain}/about", 1.0))
    cid = ctx.db.insert("INSERT INTO contacts(firm_id, email, first_name, is_generic, source_url, source_kind, "
                        "published_on_own_site, mx_ok, verify_status) VALUES (?,?,?,?,?,?,?,?,?)",
                        (fid, mail, first, generic, f"https://{domain}/contact", "own_site", 1, 1, "good"))
    return fid, cid


def msg_row(ctx, mid):
    return ctx.db.one("SELECT * FROM messages WHERE id=?", (mid,))


# ------------------------------------------------------------------ writer
def test_first_email_passes_checker_with_exact_signature(m):   # launch tests (d) and (e)
    from leadbot.outreach_mail import write_message
    fid, _ = add_firm(m)
    r = msg_row(m, write_message(m, fid))
    assert r["status"] == "drafted", r["blocked_reason"]
    body = r["body"]
    assert body.startswith("Hi Sarah,\n\nI saw that Acme Blocks manages 40 blocks across Hackney and Islington.")
    assert body.endswith(f"{OPT_OUT_LINE}\n\n{SIGN_OFF}\n{SIGNATURE}")
    assert check_text(body, r["subject"]).ok
    assert len(body.split(SIGN_OFF)[0].split()) <= 120
    assert "approved contractor list?" in body and "Urang" in body
    assert not re.search(r"https?://|!|M25|£(?!120)", body)
    assert r["variant"] in ("A", "B") and "Acme Blocks" in r["subject"] and "Ltd" not in r["subject"]
    r2 = msg_row(m, write_message(m, fid))
    assert r2["variant"] != r["variant"]                     # A/B alternates


def test_bad_fact_is_blocked_by_phrase_checker(m):             # launch test (d)
    from leadbot.outreach_mail import write_message
    for i, fact in enumerate(["you cover every block inside the M25", "your engineers arrive within 2 hours"]):
        fid, _ = add_firm(m, domain=f"bad{i}.co.uk", mail=f"a@bad{i}.co.uk", fact=fact)
        r = msg_row(m, write_message(m, fid))
        assert r["status"] == "blocked" and r["blocked_reason"]
    fid, _ = add_firm(m, domain="noquote.co.uk", mail="a@noquote.co.uk")
    m.db.execute("UPDATE firms SET fact_quote=NULL WHERE id=?", (fid,))
    assert "no quote" in msg_row(m, write_message(m, fid))["blocked_reason"]


def test_hello_for_generic_and_form_message(m):
    from leadbot.outreach_mail import write_message
    fid, _ = add_firm(m, mail="info@acmeblocks.co.uk", first=None, generic=1, segment="finders")
    r = msg_row(m, write_message(m, fid))
    assert r["body"].startswith("Hello,\n\n") and "referring work both ways" in r["body"]
    f = msg_row(m, write_message(m, fid, channel="form"))
    from leadbot.outreach_mail.writer import FORM_SIGN
    assert f["status"] == "drafted" and f["body"].endswith("Kind regards,\n" + FORM_SIGN)   # Ray 16 Dec: full details
    assert SIGNATURE not in f["body"] and check_form_message(f["body"]).ok


def test_followup_refers_to_earlier_note(m):
    from leadbot.outreach_mail import write_message
    fid, _ = add_firm(m)
    first = write_message(m, fid)
    m.db.execute("UPDATE messages SET status='sent', sent_at='2026-11-10 10:00:00' WHERE id=?", (first,))
    r = msg_row(m, write_message(m, fid, kind="followup"))
    assert r["status"] == "drafted" and "short note in November" in r["body"] and "only follow-up" in r["body"]
    assert r["subject"] == msg_row(m, first)["subject"]


# ------------------------------------------------------------------ caps
def _health(ctx, mb, day, sent, bounces=0):
    ctx.db.execute("INSERT INTO health_daily(day, mailbox, sent, bounces) VALUES (?,?,?,?)", (day, mb, sent, bounces))


def test_warmup_and_sales_ramp_after_three_healthy_days(m):
    from leadbot.outreach_mail import daily_caps
    for d in ("2026-12-14", "2026-12-15", "2026-12-16"):
        _health(m, OUT, d, 15)
        _health(m, SALES, d, 50)
    assert daily_caps(m) == {OUT: 15, SALES: 50}             # Wed: two healthy days so far
    m.now = lambda: at(2026, 12, 17, 9)
    assert daily_caps(m) == {OUT: 18, SALES: 55}


def test_sales_weekday_caps_and_stop_when_outreach_warm(m):
    from leadbot.outreach_mail import daily_caps
    m.settings.outreach_mailboxes = []
    for dt, cap in ((at(2026, 12, 14, 9), 50), (at(2026, 12, 17, 9), 50), (at(2026, 12, 19, 9), 0)):
        m.now = lambda dt=dt: dt
        assert daily_caps(m)[SALES] == cap
    m.settings.outreach_mailboxes = [mbox(OUT, "outreach")]
    m.now = lambda: WED
    daily_caps(m)
    m.db.execute("UPDATE mailboxes SET first_send_on='2026-11-20', daily_cap=30 WHERE address=?", (OUT,))
    assert daily_caps(m) == {OUT: 30, SALES: 0}
    assert m.db.kv_get("sales_cold_stopped") == "1"


def test_total_cap_250(m):
    from leadbot.outreach_mail import daily_caps
    m.settings.outreach_mailboxes = [mbox(f"r{i}@constfix-mail.co.uk", "outreach") for i in range(6)]
    daily_caps(m)
    m.db.execute("UPDATE mailboxes SET first_send_on='2026-11-01', daily_cap=50 WHERE kind='outreach'")
    caps = daily_caps(m)
    assert sum(caps.values()) == 250 and caps[SALES] == 0


def test_halving_after_two_bounces(m):
    from leadbot.outreach_mail import daily_caps
    daily_caps(m)
    _health(m, OUT, "2026-12-16", 15, bounces=2)
    _health(m, SALES, "2026-12-16", 50, bounces=2)
    m.now = lambda: at(2026, 12, 17, 9)
    assert daily_caps(m) == {OUT: 7, SALES: 25}
    _health(m, OUT, "2026-12-17", 7)
    m.now = lambda: at(2026, 12, 18, 9)
    assert daily_caps(m)[OUT] == 15                          # one healthy day: back to normal


def test_stop_on_complaint_and_restart_at_half_after_7_days(m):
    from leadbot.outreach_mail import daily_caps
    from leadbot.outreach_mail.caps import record_complaint
    daily_caps(m)
    record_complaint(m, OUT)
    assert daily_caps(m)[OUT] == 0
    assert any("stopped" in t and OUT in t for t, _ in m.notifier.sent)
    m.now = lambda: at(2026, 12, 22, 9)
    assert daily_caps(m)[OUT] == 0
    m.now = lambda: at(2026, 12, 23, 9)                      # 7 days after the stop
    assert daily_caps(m)[OUT] == 7


# ------------------------------------------------------------------ placement (spam checks)
def _placement(ctx, when):
    from leadbot.outreach_mail import run_placement_tests
    ctx.now = lambda: when
    return run_placement_tests(ctx)


def test_no_cold_email_until_first_placement_test_lands_in_inbox(m):
    from leadbot.outreach_mail import daily_caps
    m.settings.dry_run = False
    m.settings.seed_inboxes = [mbox(SEED, "seed")]
    FakeIMAP.store[SEED] = {"INBOX": [], "[Gmail]/Spam": []}
    r = _placement(m, at(2026, 12, 16, 7, 35))
    assert r["sent"] == 2
    test_mail = [x for x in FakeSMTP.sent if x["To"] == SEED][0]
    body = test_mail.get_content()
    assert re.search(r"Ref CF[0-9A-F]{10}", body) and body.rstrip().endswith(SIGNATURE)
    assert daily_caps(m) == {OUT: 0, SALES: 0}
    r = _placement(m, at(2026, 12, 16, 7, 50))
    assert r["inbox"] == 2 and r["sent"] == 0
    assert daily_caps(m) == {OUT: 15, SALES: 50}


def test_spam_result_stops_mailbox_and_restarts_after_two_clean_rounds(m):
    from leadbot.outreach_mail import daily_caps
    m.settings.dry_run = False
    m.settings.seed_inboxes = [mbox(SEED, "seed")]
    FakeIMAP.store[SEED] = {"INBOX": [], "[Gmail]/Spam": []}
    FakeSMTP.route = {OUT: "[Gmail]/Spam"}
    _placement(m, at(2026, 12, 16, 8, 0))
    assert _placement(m, at(2026, 12, 16, 8, 15))["spam"] == 1
    row = m.db.one("SELECT * FROM mailboxes WHERE address=?", (OUT,))
    assert row["state"] == "stopped" and row["reason"] == "placement: spam"
    assert any("placement: spam" in t for t, _ in m.notifier.sent)
    assert daily_caps(m)[OUT] == 0 and daily_caps(m)[SALES] == 50
    FakeSMTP.route = {}
    _placement(m, at(2026, 12, 16, 10, 0))
    _placement(m, at(2026, 12, 16, 10, 15))
    assert daily_caps(m)[OUT] == 0                           # one clean round is not enough
    _placement(m, at(2026, 12, 16, 12, 0))
    _placement(m, at(2026, 12, 16, 12, 15))
    assert daily_caps(m)[OUT] == 7                           # restarted at half volume


def test_missing_twice_alerts_ray(m):
    m.settings.dry_run = False
    m.settings.seed_inboxes = [mbox(SEED, "seed")]
    FakeIMAP.store[SEED] = {"INBOX": [], "[Gmail]/Spam": []}
    FakeSMTP.route = {OUT: None}
    _placement(m, at(2026, 12, 16, 8, 0))
    assert _placement(m, at(2026, 12, 16, 9, 5))["missing"] == 1
    _placement(m, at(2026, 12, 16, 10, 0))
    _placement(m, at(2026, 12, 16, 11, 5))
    assert any("missing twice" in t for t, _ in m.notifier.sent)


# ------------------------------------------------------------------ sending
def test_send_due_sends_plain_text_with_headers(m):
    from leadbot.outreach_mail import send_due
    m.settings.dry_run = False
    fid, _ = add_firm(m)
    r = send_due(m)
    assert r["sent"] == 1 and len(FakeSMTP.sent) == 1
    e = FakeSMTP.sent[0]
    assert e["From"] == f'"Ray, ConstFix Ltd" <{OUT}>' and e["Reply-To"] == SALES and e["To"] == "sarah@acmeblocks.co.uk"
    assert e["List-Unsubscribe"] == f"<mailto:{OUT}?subject=unsubscribe>" and e["Message-ID"] and e["Date"]
    assert e.get_content_type() == "text/plain" and e.get_content_charset() == "utf-8" and not e.is_multipart()
    row = m.db.one("SELECT * FROM messages WHERE firm_id=?", (fid,))
    assert row["status"] == "sent" and row["message_id_header"] == e["Message-ID"] and row["mailbox"] == OUT
    assert m.db.scalar("SELECT status FROM firms WHERE id=?", (fid,)) == "contacted"
    assert m.db.scalar("SELECT sent FROM health_daily WHERE mailbox=?", (OUT,)) == 1
    assert send_due(m)["sent"] == 0                          # never the same firm twice


def test_send_gate_refusal_dry_run_pause_window_and_total_cap(m, monkeypatch):
    import leadbot.checker as chk
    from leadbot.outreach_mail import send_due
    fid, _ = add_firm(m)
    monkeypatch.setattr(chk, "send_gate", lambda c, f, ch, kind="first": (False, "suppressed domain"))
    m.settings.dry_run = False
    assert send_due(m)["blocked"] == 1 and not FakeSMTP.sent
    assert "send_gate: suppressed domain" in m.db.scalar("SELECT blocked_reason FROM messages WHERE firm_id=?", (fid,))
    assert send_due(m)["blocked"] == 0                       # not retried the same day
    monkeypatch.setattr(chk, "send_gate", lambda c, f, ch, kind="first": (True, "ok"))
    fid2, _ = add_firm(m, domain="beta.co.uk", mail="tom@beta.co.uk", first="Tom")
    m.settings.dry_run = True
    assert send_due(m)["dry_run"] == 1 and not FakeSMTP.sent
    assert m.db.scalar("SELECT status FROM firms WHERE id=?", (fid2,)) == "verified"
    m.db.kv_set("paused", "1")
    assert send_due(m)["reason"] == "paused"
    m.db.kv_set("paused", "0")
    m.now = lambda: at(2026, 12, 16, 18, 0)
    assert send_due(m)["reason"] == "outside the send window"
    m.now = lambda: WED
    for _ in range(250):
        m.db.execute("INSERT INTO messages(firm_id, channel, kind, body, status, mailbox, sent_at) VALUES "
                     "(?, 'email', 'first', 'x', 'dry_run', ?, '2026-12-16 09:00:00')", (fid, OUT))
    assert send_due(m)["reason"] == "daily total cap reached"


# ------------------------------------------------------------------ replies
def inbound(frm, subject, body, in_reply_to=None, headers=None, to=SALES):
    e = EmailMessage()
    e["From"], e["To"], e["Subject"] = frm, to, subject
    e["Message-ID"] = make_msgid(domain="example.org")
    if in_reply_to:
        e["In-Reply-To"] = e["References"] = in_reply_to
    for k, v in (headers or {}).items():
        e[k] = v
    e.set_content(body)
    return e.as_bytes(policy=policy.SMTP)


def dsn(rcpt, status, orig_id, diag):
    return (f"From: Mail Delivery Subsystem <mailer-daemon@googlemail.com>\nTo: {OUT}\n"
            f"Subject: Delivery Status Notification (Failure)\nMessage-ID: <dsn{abs(hash(orig_id))}@google.com>\n"
            "MIME-Version: 1.0\nContent-Type: multipart/report; report-type=delivery-status; boundary=\"BB\"\n\n"
            "--BB\nContent-Type: text/plain\n\nAddress not found.\n\n--BB\nContent-Type: message/delivery-status\n\n"
            f"Reporting-MTA: dns; googlemail.com\n\nFinal-Recipient: rfc822; {rcpt}\nAction: failed\nStatus: {status}\n"
            f"Diagnostic-Code: smtp; {diag}\n\n--BB\nContent-Type: text/rfc822-headers\n\nMessage-ID: {orig_id}\n"
            "Subject: x\n\n--BB--\n").replace("\n", "\r\n").encode()


@pytest.fixture
def sent(m):
    """Live mode, one firm emailed from the outreach mailbox, mailboxes polled once (baseline)."""
    from leadbot.outreach_mail import poll_replies, send_due
    m.settings.dry_run = False
    fid, cid = add_firm(m)
    send_due(m)
    poll_replies(m)
    return fid, cid, FakeSMTP.sent[0]["Message-ID"], FakeSMTP.sent[0]["Subject"]


@pytest.mark.replies_on
def test_no_thanks_puts_domain_on_dnc_and_sends_exactly_one_apology(m, sent):   # launch test (i)
    from leadbot.outreach_mail import poll_replies
    fid, _, mid, subj = sent
    FakeIMAP.add(SALES, inbound("Sarah Jones <sarah@acmeblocks.co.uk>", f"Re: {subj}",
                                f"No thanks.\n\nOn Wed, Ray wrote:\n> {OPT_OUT_LINE}", mid))
    assert poll_replies(m)["stop"] == 1
    assert m.db.is_suppressed("domain", "acmeblocks.co.uk") and m.db.is_suppressed("email", "sarah@acmeblocks.co.uk")
    assert m.db.scalar("SELECT status FROM firms WHERE id=?", (fid,)) == "dnc"
    apologies = FakeSMTP.sent[1:]
    assert len(apologies) == 1
    a = apologies[0]
    assert a["From"] == f'"Ray, ConstFix Ltd" <{SALES}>' and a["Subject"] == f"Re: {subj}" and a["In-Reply-To"]
    assert a.get_content().startswith("Hi Sarah,") and OPT_OUT_LINE not in a.get_content()
    assert a.get_content().rstrip().endswith(SIGNATURE)
    FakeIMAP.add(SALES, inbound("sarah@acmeblocks.co.uk", f"Re: {subj}", "Please remove me.", mid))
    poll_replies(m)
    assert len(FakeSMTP.sent) == 2                           # still exactly one apology
    assert m.db.scalar("SELECT COUNT(*) FROM messages WHERE firm_id=? AND kind='apology'", (fid,)) == 1
    assert m.db.scalar("SELECT optouts FROM health_daily WHERE mailbox=?", (OUT,)) == 2


def test_complaint_dnc_alert_and_mailbox_stopped(m, sent):
    from leadbot.outreach_mail import daily_caps, poll_replies
    fid, _, mid, subj = sent
    FakeIMAP.add(SALES, inbound("sarah@acmeblocks.co.uk", f"Re: {subj}",
                                "This is spam. How did you get our address? I will report this to the ICO.", mid))
    assert poll_replies(m)["complaint"] == 1
    assert m.db.is_suppressed("domain", "acmeblocks.co.uk") and len(FakeSMTP.sent) == 1   # no reply sent
    assert any(t.startswith("⚠️ Complaint from Acme Blocks Ltd") for t, _ in m.notifier.sent)
    assert daily_caps(m)[OUT] == 0
    assert m.db.scalar("SELECT COUNT(*) FROM ray_queue WHERE kind='complaint'") == 1


@pytest.mark.replies_on
def test_interested_reply_alerts_with_buttons_and_saves_gmail_draft(m, sent):
    from leadbot.outreach_mail import poll_replies, send_draft_reply
    fid, _, mid, subj = sent
    FakeIMAP.add(SALES, inbound("Sarah Jones <sarah@acmeblocks.co.uk>", f"Re: {subj}",
                                "Thanks Ray, please send your insurance certificate and we can add you.", mid))
    assert poll_replies(m)["drafts"] == 1
    rid = m.db.scalar("SELECT id FROM replies WHERE category='certs'")
    text, kw = [(t, k) for t, k in m.notifier.sent if "Certificates asked from" in t][-1]   # the reply kit follows it
    assert "Certificates asked from Acme Blocks Ltd" in text and kw["buttons"] == [[
        ("Send draft", f"send_draft:{rid}"), ("Interested", f"outcome:{fid}:interested"), ("Job", f"outcome:{fid}:job")],
        [("✅ I've answered", f"warm_done:{rid}")]]                   # interested-reply alert (16 Dec): one-tap answered
    (_, raw), = FakeIMAP.store[SALES]["[Gmail]/Drafts"]
    assert FakeIMAP.store[SALES]["_flags"] == ["(\\Draft)"]
    d = email.message_from_bytes(raw, policy=policy.default)
    text = d.get_content().replace("\r\n", "\n")
    assert d["In-Reply-To"] and d["Subject"] == f"Re: {subj}" and text.startswith("Hi Sarah,")
    assert "SSIP" in text and text.rstrip().endswith(SIGNATURE) and "!" not in text
    assert send_draft_reply(m, rid) is True
    assert FakeSMTP.sent[-1]["From"] == f'"Ray, ConstFix Ltd" <{SALES}>' and FakeSMTP.sent[-1]["In-Reply-To"] == d["In-Reply-To"]
    assert send_draft_reply(m, rid) is False                 # only once


@pytest.mark.replies_on
def test_job_request_uses_template_d_without_promises(m, sent):
    from leadbot.outreach_mail import poll_replies
    fid, _, mid, subj = sent
    FakeIMAP.add(SALES, inbound("sarah@acmeblocks.co.uk", f"Re: {subj}", "We have a leak at flat 3, can you attend?", mid))
    poll_replies(m)
    body = m.db.scalar("SELECT body FROM messages WHERE kind='reply'")
    assert "purchase order" in body and "photos" in body and "£120 + VAT" in body
    assert not re.search(r"today|tomorrow|within|hour", body, re.I)


def test_bounces_ooo_and_ray_own_mail(m, sent):
    from leadbot.outreach_mail import poll_replies
    fid, cid, mid, subj = sent
    FakeIMAP.add(OUT, dsn("sarah@acmeblocks.co.uk", "5.1.1", mid, "550 5.1.1 user unknown"))
    FakeIMAP.add(SALES, dsn("someone@else.co.uk", "5.1.1", "<ray-own@constfix.co.uk>", "550 5.1.1 no such user"))
    FakeIMAP.add(SALES, inbound("client@bigclient.co.uk", "Invoice 123", "Please find the invoice attached."))
    r = poll_replies(m)
    assert r["bounce"] == 1
    assert m.db.scalar("SELECT dead FROM contacts WHERE id=?", (cid,)) == 1
    assert m.db.scalar("SELECT bounces FROM health_daily WHERE mailbox=?", (OUT,)) == 1
    assert m.db.scalar("SELECT COALESCE(SUM(bounces),0) FROM health_daily WHERE mailbox=?", (SALES,)) == 0
    assert m.db.scalar("SELECT COUNT(*) FROM replies") == 1 and len(m.notifier.sent) == 0
    FakeIMAP.add(SALES, inbound("sarah@acmeblocks.co.uk", f"Automatic reply: {subj}",
                                "I am out of the office until 5 January 2027.", mid, {"Auto-Submitted": "auto-replied"}))
    assert poll_replies(m)["ooo"] == 1
    assert m.db.scalar("SELECT return_date FROM replies WHERE category='ooo'") == "2027-01-05"


def test_spam_block_bounce_stops_mailbox(m, sent):
    from leadbot.outreach_mail import daily_caps, poll_replies
    fid, cid, mid, subj = sent
    FakeIMAP.add(OUT, dsn("sarah@acmeblocks.co.uk", "5.7.1", mid, "550 5.7.1 Message blocked as spam"))
    poll_replies(m)
    assert daily_caps(m)[OUT] == 0 and m.db.scalar("SELECT dead FROM contacts WHERE id=?", (cid,)) == 0


# ------------------------------------------------------------------ health
def test_health_check_summary(m, monkeypatch):
    from leadbot.outreach_mail import health, health_check
    monkeypatch.setenv("DKIM_SELECTORS", "google")
    recs = {("constfix-mail.co.uk", "MX"): ["10 mx.test."], ("constfix-mail.co.uk", "TXT"): ["v=spf1 include:x ~all"],
            ("_dmarc.constfix-mail.co.uk", "TXT"): ["v=DMARC1; p=none"],
            ("google._domainkey.constfix-mail.co.uk", "TXT"): ["v=DKIM1; k=rsa; p=MIIB"],
            ("constfix-mail.co.uk.dbl.spamhaus.org", "A"): ["127.255.255.254"],
            ("constfix.co.uk", "MX"): ["1 smtp.google.com."], ("constfix.co.uk", "TXT"): ["google-site-verification=x"]}
    monkeypatch.setattr(health, "_lookup", lambda name, rdtype: recs.get((name, rdtype), []))
    s = health_check(m)
    out, sales = s["domains"]["constfix-mail.co.uk"], s["domains"]["constfix.co.uk"]
    assert out["auth_ok"] and out["dkim"] is True and out["dbl"] == "unknown"
    assert sales["spf"] is False and sales["auth_ok"] is False
    assert s["mailboxes"][SALES]["light"] == "red" and s["mailboxes"][OUT]["light"] == "amber"
    assert s["spam_check"] == "spam check not set up" and s["overall"] == "red"
    assert s["caps_tomorrow_day"] == "2026-12-17" and s["caps_tomorrow"] == {OUT: 15, SALES: 0}
    assert any("constfix.co.uk has no SPF" in t for t, _ in m.notifier.sent)


# ------------------------------------------------------------------ prospects
def test_prospects_wait_for_ok_then_send_within_caps(m, monkeypatch):
    import leadbot.checker as chk
    from leadbot.outreach_mail import send_prospect_batch

    def fake_check(ctx, fid):
        ctx.db.execute("UPDATE firms SET status='verified', is_corporate=1, channel='email', fact_quote='q', "
                       "fact_url='https://x' WHERE id=?", (fid,))
        # the crawl finds Ray's address on the firm's own site (check.py marks it published); REVIEW1 S6: the batch
        # now runs address_rules.send_hold on the exact address (tests/test_blockb_prospect_hold.py)
        ctx.db.execute("UPDATE contacts SET published_on_own_site=1 WHERE firm_id=?", (fid,))
        return "verified"
    monkeypatch.setattr(chk, "check_firm", fake_check)
    assert send_prospect_batch(m) == 0
    m.db.kv_set("prospects_ok", "1")
    from datetime import timedelta
    start, got = m.now(), []
    for i in range(40):                                      # paced: at most one per run, a gap between sends
        m.now = (lambda t: (lambda: t))(start + timedelta(minutes=10 * i))
        got.append(send_prospect_batch(m))
    assert max(got) == 1 and sum(got) == 10                  # prospects_per_day, never a burst
    assert not FakeSMTP.sent                                 # dry run
    rows = m.db.all("SELECT * FROM messages WHERE kind='prospect'")
    assert len(rows) == 10 and all(r["status"] == "dry_run" and r["mailbox"] == SALES for r in rows)
    for r in rows:
        assert r["body"].endswith(f"{OPT_OUT_LINE}\n\n{SIGN_OFF}\n{SIGNATURE}") and check_text(r["body"], r["subject"],
                                                                                            max_words=None).ok
    assert "Hello Sarah," in m.db.scalar("SELECT body FROM messages WHERE subject LIKE '%Girdlers%'")
    assert m.db.scalar("SELECT COUNT(*) FROM ray_queue WHERE title LIKE 'Prospect 5:%'") == 1   # form only
    assert send_prospect_batch(m) == 0                       # today's prospect quota used
    assert m.db.kv_get("prospects_done") is None
