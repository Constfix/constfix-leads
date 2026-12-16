"""Agent 7: Ray's own sales@ emails count as contacts (leadbot/ray_sync.py), read-only, headers only."""
from datetime import datetime, timedelta
from email.utils import format_datetime, parsedate_to_datetime

import pytest

from leadbot import ray_sync
from leadbot.checker import send_gate
from leadbot.checker.gate import next_form_kind, touches
from leadbot.config import Mailbox
from leadbot.context import UK
from tests.test_checker_gate import gctx, mk, sent  # noqa: F401  (fixture + helpers)

SALES = Mailbox("sales@constfix.co.uk", "smtp.gmail.com", 587, "imap.gmail.com", 993, "sales@constfix.co.uk",
                "pw", "sales")


class FakeSent:
    """Gmail stand-in: Sent folder only. Anything that could change the mailbox raises."""
    msgs: list = []          # [(uid, header bytes)]
    calls: list = []
    fail_login = False

    def __init__(self, host, port, ssl_context=None):
        pass

    def login(self, user, pw):
        if FakeSent.fail_login:
            raise OSError("login failed")

    def list(self):
        return "OK", [b'(\\HasNoChildren \\Drafts) "/" "[Gmail]/Drafts"',
                      b'(\\HasNoChildren \\Sent) "/" "[Gmail]/Sent Mail"']

    selected = None

    def select(self, mbox, readonly=False):
        assert readonly, "must be opened read-only"
        assert mbox in ('"[Gmail]/Sent Mail"', '"INBOX"'), mbox        # INBOX: ray_sync.run_inbox (empty here)
        FakeSent.selected = mbox
        return "OK", [str(len(FakeSent.msgs)).encode()]

    def response(self, code):
        return code, [b"42"] if code == "UIDVALIDITY" else [None]

    def uid(self, cmd, *args):
        FakeSent.calls.append((cmd, args))
        if FakeSent.selected == '"INBOX"':
            assert cmd == "SEARCH", "nothing to fetch in the empty inbox"
            return "OK", [b""]
        if cmd == "SEARCH":
            key = args[1]
            if key == "SINCE":
                since = datetime.strptime(args[2], "%d-%b-%Y").date()
                hits = [u for u, h in FakeSent.msgs if _date(h) >= since]
            else:
                lo = int(args[2].split(":")[0])
                hits = [u for u, _ in FakeSent.msgs if u >= lo] or [FakeSent.msgs[-1][0]]   # '*' quirk
            return "OK", [" ".join(map(str, hits)).encode()]
        if cmd == "FETCH":
            assert "BODY.PEEK[HEADER.FIELDS" in args[1], "headers only, never mark read"
            want = {int(x) for x in args[0].split(",")}
            out = []
            for u, h in FakeSent.msgs:
                if u in want:
                    out += [(f"{u} (UID {u} BODY[HEADER.FIELDS (TO CC BCC DATE MESSAGE-ID)] {{{len(h)}}}".encode(), h),
                            b")"]
            return "OK", out
        raise AssertionError(f"never {cmd}")

    def __getattr__(self, name):            # store / expunge / copy / move / append / delete ...
        raise AssertionError(f"read-only: {name} not allowed")

    def logout(self):
        pass


def _date(h: bytes):
    for line in h.decode().split("\r\n"):
        if line.lower().startswith("date:"):
            return parsedate_to_datetime(line[5:].strip()).date()


def hdr(to, when, cc="", bcc="", msgid=None):
    lines = [f"To: {to}", f"Date: {format_datetime(when)}", f"Message-ID: <{msgid or f'{id(when)}@mail.gmail.com'}>"]
    if cc:
        lines.append(f"Cc: {cc}")
    if bcc:
        lines.append(f"Bcc: {bcc}")
    return ("\r\n".join(lines) + "\r\n\r\n").encode()


@pytest.fixture
def ray(gctx, monkeypatch):
    FakeSent.msgs, FakeSent.calls, FakeSent.fail_login = [], [], False
    monkeypatch.setattr(ray_sync, "_imap_factory", FakeSent)
    gctx.settings.sales_mailbox = SALES
    return gctx


def rows(ctx, dom):
    return [(r["contacted_on"], r["channel"]) for r in
            ctx.db.all("SELECT * FROM contact_history WHERE domain=? AND source='ray_sent' ORDER BY contacted_on",
                       (dom,))]


def test_first_run_reads_60_days_of_headers(ray):
    now = ray.now()
    ray.db.insert("INSERT INTO firms(name, domain, source) VALUES ('Bot Firm', 'botfirm.co.uk', 'test')")
    ray.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, message_id_header) "
                  "VALUES (1, 'email', 'first', 'x', 'sent', '<bot-123@constfix.co.uk>')")
    FakeSent.msgs = [
        (1, hdr("old@ancient.co.uk", now - timedelta(days=90))),                                  # too old
        (2, hdr("John <john@acmeblocks.co.uk>", now - timedelta(days=5), cc="jo@gmail.com, ray@constfix.co.uk")),
        (3, hdr("undisclosed-recipients:;", now - timedelta(days=5),
                bcc="a@beta-lettings.co.uk, b@gamma.org.uk")),                                    # Ray's BCC batch
        (4, hdr("x@botfirm.co.uk", now - timedelta(days=3), msgid="bot-123@constfix.co.uk")),    # the bot's own
        (5, hdr("sam@lettings.oakestates.co.uk", now - timedelta(days=1))),
        (6, hdr("john@acmeblocks.co.uk", now - timedelta(days=5))),                               # same day again
    ]
    out = ray_sync.run(ray)
    assert out["messages"] == 5 and out["skipped_bot"] == 1 and out["last_uid"] == 6 and "error" not in out
    d5 = (now - timedelta(days=5)).date().isoformat()
    assert rows(ray, "acmeblocks.co.uk") == [(d5, "email_ray")]                    # deduped per day
    assert rows(ray, "beta-lettings.co.uk") and rows(ray, "gamma.org.uk")
    assert rows(ray, "lettings.oakestates.co.uk") and rows(ray, "oakestates.co.uk")
    for dom in ("ancient.co.uk", "gmail.com", "constfix.co.uk", "botfirm.co.uk"):
        assert rows(ray, dom) == []
    assert ray.db.kv_get("ray_sync:last_uid") == "6" and ray_sync.fresh(ray)
    assert not any(c == "FETCH" and "BODY[]" in a[1] for c, a in FakeSent.calls)     # never a body


def test_incremental_by_uid(ray):
    now = ray.now()
    FakeSent.msgs = [(1, hdr("a@one.co.uk", now - timedelta(days=2)))]
    ray_sync.run(ray)
    FakeSent.calls.clear()
    FakeSent.msgs.append((2, hdr("b@two.co.uk", now)))
    out = ray_sync.run(ray)
    assert out["messages"] == 1 and rows(ray, "two.co.uk")
    assert ("SEARCH", (None, "UID", "2:*")) in FakeSent.calls
    out = ray_sync.run(ray)                                                        # nothing new
    assert out["messages"] == 0 and out["last_uid"] == 2


def test_cap_per_run_and_carry_on(ray):
    now = ray.now()
    FakeSent.msgs = [(u, hdr(f"x@firm{u}.co.uk", now - timedelta(days=1))) for u in range(1, 251)]
    assert ray_sync.run(ray, max_messages=100)["last_uid"] == 100
    assert ray_sync.run(ray, max_messages=100)["last_uid"] == 200
    assert ray_sync.run(ray)["last_uid"] == 250
    assert ray.db.scalar("SELECT COUNT(*) FROM contact_history WHERE source='ray_sent'") == 250


def test_imap_failure_fails_closed_and_alerts_once(ray):
    FakeSent.msgs = [(1, hdr("a@one.co.uk", ray.now()))]
    FakeSent.fail_login = True
    out = ray_sync.run(ray)
    assert out["error"] == "OSError" and ray.db.kv_get("ray_sync:last_uid") is None and not ray_sync.fresh(ray)
    assert ray.db.scalar("SELECT COUNT(*) FROM events WHERE type='ray_sync_error'") == 1
    ray_sync.run(ray)
    alerts = [t for t, *_ in ray.notifier.sent if "sales@ Sent folder" in t]
    assert len(alerts) == 1                                                        # one alert a day
    assert "pw" not in str(ray.db.all("SELECT data FROM events"))                  # no secrets in logs
    FakeSent.fail_login = False
    assert ray_sync.run(ray)["messages"] == 1                                      # recovers, nothing skipped


def form_ready(ctx, name, domain, **kw):
    kw.setdefault("form_notes", '{"has_form": true, "form_kind": "general", "captcha": false}')
    return mk(ctx, name, domain, channel="form", form_url=f"https://{domain}/contact", **kw)


def test_ray_email_blocks_bot_contact_for_30_days(ray):
    now = ray.now()                                         # 15 Dec 2026
    fid = form_ready(ray, "Acme Block Management Ltd", "acmeblocks.co.uk")
    eid = mk(ray, "Beta Lettings Ltd", "betalets.co.uk")                 # an email-channel firm
    FakeSent.msgs = [(1, hdr("john@acmeblocks.co.uk", now - timedelta(days=5), cc="sue@betalets.co.uk"))]
    ray_sync.run(ray)
    ray.settings.sales_mailbox = None                       # gate: no live Gmail search in this test (dry run)
    firm = ray.db.one("SELECT * FROM firms WHERE id=?", (fid,))
    assert touches(ray, firm)[0] == [((now - timedelta(days=5)).date(), "email_ray")]
    for f, ch in ((fid, "form"), (eid, "email")):
        ok, why = send_gate(ray, f, ch, "first")
        assert not ok and "30-day rule" in why, (ch, why)
    ray.now = lambda: datetime(2027, 1, 8, 10, 0, tzinfo=UK)                       # day 29 after Ray's email
    assert not send_gate(ray, fid, "form", "first")[0]


def test_rotation_counts_ray_email_as_non_form_touch(ray):
    fid = form_ready(ray, "Rota Lettings Ltd", "rotalettings.co.uk", status="contacted")
    sent(ray, fid, "2026-11-01", channel="form")            # our form, 44 days ago: rotation due on its own
    ray.settings.sales_mailbox = None
    assert send_gate(ray, fid, "form", "rotation")[0]
    ray.settings.sales_mailbox = SALES
    FakeSent.msgs = [(1, hdr("office@rotalettings.co.uk", ray.now() - timedelta(days=5)))]
    ray_sync.run(ray)
    ray.settings.sales_mailbox = None
    assert not send_gate(ray, fid, "form", "rotation")[0]                          # day 5
    ray.now = lambda: datetime(2026, 12, 30, 10, 0, tzinfo=UK)                     # day 20: past 14, inside 30
    ok, why = send_gate(ray, fid, "form", "rotation")
    assert not ok and "30-day rule after a non-form touch" in why
    ray.now = lambda: datetime(2027, 1, 10, 10, 0, tzinfo=UK)                      # 31 days after Ray's email
    assert send_gate(ray, fid, "form", "rotation")[0]


# ------------------------------------------------------------------ docs/patches/gate_ray_email.patch
# Ray (15 Dec): his own emails block bot contact for the 30-day gap only. These tests pass once the patch is applied
# to leadbot/checker/gate.py and leadbot/forms/submit.py; until then they are skipped.
from leadbot.checker import gate as _gate_mod  # noqa: E402

PATCHED = hasattr(_gate_mod, "RAY_CHANNEL")
needs_patch = pytest.mark.skipif(not PATCHED, reason="docs/patches/gate_ray_email.patch not applied yet")


def ray_email(ray, domain, days_ago):
    FakeSent.msgs.append((len(FakeSent.msgs) + 1, hdr(f"office@{domain}", ray.now() - timedelta(days=days_ago))))
    ray.settings.sales_mailbox = SALES
    ray_sync.run(ray)
    ray.settings.sales_mailbox = None                        # gate: dry run, no live Gmail search


@needs_patch
def test_after_30_days_a_ray_emailed_firm_may_get_a_first_form(ray):
    from leadbot.checker.gate import next_touch
    from leadbot.forms.submit import pick_firms
    fid = form_ready(ray, "Acme Block Management Ltd", "acmeblocks.co.uk", score=0.9)
    eid = mk(ray, "Beta Lettings Ltd", "betalets.co.uk")
    ray_email(ray, "acmeblocks.co.uk", 31)
    ray_email(ray, "betalets.co.uk", 31)
    firm = ray.db.one("SELECT * FROM firms WHERE id=?", (fid,))
    assert next_form_kind(ray, firm) == "first" and send_gate(ray, fid, "form", "first")[0]
    assert next_touch(ray, eid) == "first" and send_gate(ray, eid, "email", "first")[0]
    assert fid in [r["id"] for r in pick_firms(ray, 50)]
    ray_email(ray, "acmeblocks.co.uk", 3)                    # Ray writes again: blocked for another 30 days
    ok, why = send_gate(ray, fid, "form", "first")
    assert not ok and "30-day rule" in why
    assert fid not in [r["id"] for r in pick_firms(ray, 50)]


@needs_patch
def test_ray_emails_are_not_bot_messages_for_followups_and_rotation(ray):
    from leadbot.checker.gate import next_touch
    eid = mk(ray, "Gamma Estates Ltd", "gammaestates.co.uk", status="contacted")
    sent(ray, eid, "2026-10-01")                              # the bot's first email
    for d in (60, 50, 40):                                    # three Ray emails, all over 30 days ago
        ray_email(ray, "gammaestates.co.uk", d)
    assert next_touch(ray, eid) == "followup"                 # Ray's emails don't use up the follow-up
    assert send_gate(ray, eid, "email", "followup")[0]
    fid = form_ready(ray, "Delta Lettings Ltd", "deltalets.co.uk", status="contacted")
    sent(ray, fid, "2026-11-01", channel="form")
    ray_email(ray, "deltalets.co.uk", 35)
    firm = ray.db.one("SELECT * FROM firms WHERE id=?", (fid,))
    assert next_form_kind(ray, firm) == "rotation" and send_gate(ray, fid, "form", "rotation")[0]


class FakeGmail:
    """All Mail X-GM-RAW counts for the gate's live check: recent sent / old sent / human received per domain."""
    data: dict = {}

    def __init__(self, host, port):
        pass

    def login(self, u, p):
        pass

    def list(self):
        return "OK", [b'(\\HasNoChildren \\All) "/" "[Gmail]/All Mail"']

    def select(self, box, readonly=False):
        assert readonly
        return "OK", [b"1"]

    def search(self, charset, key, q):
        q = q.strip('"')
        dom = next((d for d in FakeGmail.data if d in q), None)
        d = FakeGmail.data.get(dom, {})
        if q.startswith("from:me") and "newer_than" in q:
            n = d.get("recent_sent", 0)
        elif q.startswith("from:me"):
            n = d.get("recent_sent", 0) + d.get("old_sent", 0)
        elif q.startswith("from:@") and "-subject" in q:
            n = d.get("human", 0)
        elif q.startswith("from:@"):
            n = d.get("human", 0) + d.get("auto", 0)
        else:
            n = sum(d.values())
        return "OK", [" ".join(str(i) for i in range(1, n + 1)).encode()]

    def logout(self):
        pass


@needs_patch
def test_live_gmail_check_for_first_messages(ray, monkeypatch):
    monkeypatch.setattr(_gate_mod, "_imap_factory", FakeGmail)
    _gate_mod._conns.clear()
    FakeGmail.data = {"oldsent.co.uk": {"old_sent": 4}, "recent.co.uk": {"recent_sent": 1, "old_sent": 2},
                      "talking.co.uk": {"old_sent": 1, "human": 2}, "autoack.co.uk": {"auto": 3}}
    ray.settings.sales_mailbox = SALES
    res = {}
    for dom in FakeGmail.data:
        fid = form_ready(ray, f"{dom.split('.')[0].title()} Lettings Ltd", dom)
        res[dom] = send_gate(ray, fid, "form", "first")
    assert res["oldsent.co.uk"][0] and res["autoack.co.uk"][0]
    assert not res["recent.co.uk"][0] and "in the last 30 days" in res["recent.co.uk"][1]
    assert not res["talking.co.uk"][0] and "Ray's conversation" in res["talking.co.uk"][1]
    _gate_mod._conns.clear()


@needs_patch
@pytest.mark.timing                      # B6: wall-clock bound - alone after the shards
def test_touches_stays_fast_with_months_of_ray_emails(ray):
    import time as _t
    ray.db.conn.executemany("INSERT INTO contact_history(domain, firm_name, channel, contacted_on, source) "
                            "VALUES (?,?,?,?,?)", [(f"firm{i}.co.uk", None, "email_ray", "2026-12-01", "ray_sent")
                                                   for i in range(15000)])
    fid = form_ready(ray, "Acme Block Management Ltd", "acmeblocks.co.uk")
    firm = ray.db.one("SELECT * FROM firms WHERE id=?", (fid,))
    t = _t.time()
    for _ in range(10):
        touches(ray, firm)
    assert (_t.time() - t) / 10 < 0.05
