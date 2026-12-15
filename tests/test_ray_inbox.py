"""Agent 7: Ray's sales@ INBOX (ray_sync.run_inbox): firms that asked Ray to stop are suppressed for good, human
replies to Ray count as his conversation (contact_history replied=1); read-only, nothing of the body is stored."""
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.utils import format_datetime, parsedate_to_datetime

import pytest

from leadbot import ray_sync
from leadbot.checker import rules
from leadbot.checker.gate import touches
from leadbot.config import Mailbox
from tests.test_checker_gate import gctx, mk  # noqa: F401  (fixture + helper)

SALES = Mailbox("sales@constfix.co.uk", "smtp.gmail.com", 587, "imap.gmail.com", 993, "sales@constfix.co.uk",
                "pw", "sales")
SECRET_BODY_WORDS = "zebra-octopus-quartz"       # put in bodies: must never reach the database


class FakeGmail:
    """Gmail stand-in with a Sent folder and All Mail. Anything that could change the mailbox raises."""
    sent: list = []          # [(uid, raw bytes)]
    allmail: list = []       # [(uid, raw bytes)]
    calls: list = []
    selected = None
    fail_login = False
    validity = b"7"

    def __init__(self, host, port, ssl_context=None):
        pass

    def login(self, user, pw):
        if FakeGmail.fail_login:
            raise OSError("login failed")

    def list(self):
        return "OK", [b'(\\HasNoChildren \\Sent) "/" "[Gmail]/Sent Mail"',
                      b'(\\HasNoChildren \\All) "/" "[Gmail]/All Mail"',
                      b'(\\HasNoChildren) "/" "INBOX"']

    def select(self, mbox, readonly=False):
        assert readonly, "must be opened read-only"
        FakeGmail.selected = mbox.strip('"')
        return "OK", [b"1"]

    def response(self, code):
        if code == "UIDVALIDITY":
            return code, [FakeGmail.validity if FakeGmail.selected == "[Gmail]/All Mail" else b"42"]
        return code, [None]

    def _box(self):
        return FakeGmail.allmail if FakeGmail.selected == "[Gmail]/All Mail" else FakeGmail.sent

    def uid(self, cmd, *args):
        FakeGmail.calls.append((FakeGmail.selected, cmd, args))
        box = self._box()
        if cmd == "SEARCH":
            crit = list(args[1:])
            not_from = None
            if "NOT" in crit:
                i = crit.index("NOT")
                assert crit[i + 1] == "FROM"
                not_from = crit[i + 2].strip('"').lower()
                crit = crit[:i]
            if crit[0] == "SINCE":
                since = datetime.strptime(crit[1], "%d-%b-%Y").date()
                hits = [u for u, raw in box if _date(raw) >= since]
            else:
                lo = int(crit[1].split(":")[0])
                hits = [u for u, _ in box if u >= lo] or ([box[-1][0]] if box else [])   # '*' quirk
            if not_from:
                hits = [u for u in hits if not_from not in _from(dict(box)[u])]
            return "OK", [" ".join(map(str, hits)).encode()]
        if cmd == "FETCH":
            spec = args[1]
            want = {int(x) for x in args[0].split(",")}
            out = []
            if "HEADER.FIELDS" in spec:                                   # the Sent-folder sync
                for u, raw in box:
                    if u in want:
                        h = raw.split(b"\r\n\r\n")[0] + b"\r\n\r\n"
                        out += [(f"{u} (UID {u} BODY[HEADER.FIELDS] {{{len(h)}}}".encode(), h), b")"]
                return "OK", out
            assert spec.startswith("(BODY.PEEK[]<0."), f"only a peek at the start of the message: {spec}"
            n = int(spec.split("<0.")[1].split(">")[0])
            for u, raw in box:
                if u in want:
                    out += [(f"{u} (UID {u} BODY[]<0> {{{min(n, len(raw))}}}".encode(), raw[:n]), b")"]
            return "OK", out
        raise AssertionError(f"never {cmd}")

    def __getattr__(self, name):            # store / expunge / copy / move / append / delete ...
        raise AssertionError(f"read-only: {name} not allowed")

    def logout(self):
        pass


def _hdr(raw: bytes, name: str) -> str:
    for line in raw.split(b"\r\n\r\n")[0].decode("utf-8", "ignore").split("\r\n"):
        if line.lower().startswith(name.lower() + ":"):
            return line.split(":", 1)[1].strip()
    return ""


def _date(raw):
    return parsedate_to_datetime(_hdr(raw, "Date")).date()


def _from(raw):
    return _hdr(raw, "From").lower()


def mail(frm, when, subject="Re: Repairs contractor for you", body="", headers=None, html=None, attach=None):
    m = EmailMessage()
    m["From"] = frm
    m["To"] = "sales@constfix.co.uk"
    m["Subject"] = subject
    m["Date"] = format_datetime(when)
    m["Message-ID"] = f"<{abs(hash((frm, subject, body, str(when))))}@mail.example>"
    for k, v in (headers or {}).items():
        m[k] = v
    m.set_content(body + f"\n\n{SECRET_BODY_WORDS}\n\nOn Mon, Ray <sales@constfix.co.uk> wrote:\n> I'm Ray from "
                  "ConstFix Ltd, a London repairs and maintenance contractor. Could we be added to your approved "
                  "contractor list?\n> If you'd rather not hear from us, just reply 'no thanks'.")
    if html:
        m.add_alternative(html, subtype="html")
    if attach:
        m.add_attachment(attach, maintype="application", subtype="octet-stream", filename="big.bin")
    return m.as_bytes().replace(b"\n", b"\r\n").replace(b"\r\r\n", b"\r\n")


@pytest.fixture
def ray(gctx, monkeypatch):
    FakeGmail.sent, FakeGmail.allmail, FakeGmail.calls = [], [], []
    FakeGmail.fail_login, FakeGmail.validity, FakeGmail.selected = False, b"7", None
    monkeypatch.setattr(ray_sync, "_imap_factory", FakeGmail)
    gctx.settings.sales_mailbox = SALES
    return gctx


def history(ctx, dom):
    return ctx.db.all("SELECT * FROM contact_history WHERE domain=? AND source='ray_inbox'", (dom,))


def test_stop_complaint_auto_newsletter_freemail_and_human_replies(ray):
    db, now = ray.db, ray.now()
    acme = mk(ray, "Acme Block Management Ltd", "acmeblocks.co.uk")
    beta = mk(ray, "Beta Lettings Ltd", "betalettings.co.uk")
    d = now - timedelta(days=3)
    FakeGmail.allmail = [
        (1, mail("Jo Smith <jo@acmeblocks.co.uk>", d, body="Please remove us from your mailing list.")),
        (2, mail("Sam <sam@lettings.betalettings.co.uk>", d,
                 body="This is unsolicited. How did you get our address? Do not contact us.")),
        (3, mail("Reception <info@gammaestates.co.uk>", d, subject="Automatic reply: Repairs contractor",
                 body="Thank you for contacting us. We have received your enquiry and will respond within 48 hours.",
                 headers={"Auto-Submitted": "auto-replied"})),
        (4, mail("Delta News <news@deltaproperty.co.uk>", d, subject="December newsletter",
                 body="Our latest lettings news. Click here to unsubscribe. View in browser.",
                 headers={"List-Unsubscribe": "<https://deltaproperty.co.uk/unsub>", "Precedence": "bulk"})),
        (5, mail("Pete <pete.landlord@gmail.com>", d, body="Remove me from your list please.")),
        (6, mail("Kim <kim@epsilonbm.co.uk>", d, body="Thanks Ray, can you send your rates and insurance?")),
        (7, mail("Lee <lee@zetahomes.co.uk>", d, body="Sorry, your email went to my spam folder. Yes please send "
                                                      "your contractor pack.")),
        (8, mail("Max <max@etaestates.co.uk>", d, subject="Boiler query", body="No thanks needed, just a heads up "
                                                                               "that the boiler is fixed.")),
    ]
    out = ray_sync.run(ray)
    ib = out["inbox"]
    assert "error" not in ib and ib["messages"] == 8 and ib["last_uid"] == 8, ib
    assert ib["stop"] == 2 and ib["complaint"] == 1 and ib.get("autoack", 0) + ib.get("ooo", 0) == 1
    assert ib.get("newsletter", 0) == 1 and ib["suppressed"] == 3
    # stop: whole firm domain + address, reason and source as Ray asked
    s = db.one("SELECT * FROM suppression WHERE kind='domain' AND value='acmeblocks.co.uk'")
    assert s and s["reason"] == "asked Ray to stop (sales@ inbox)" and s["source"] == "ray_inbox"
    assert db.is_suppressed("email", "jo@acmeblocks.co.uk") and rules.suppressed_domain(db, "acmeblocks.co.uk")
    assert db.scalar("SELECT status FROM firms WHERE id=?", (acme,)) == "dnc"
    # complaint from a subdomain address suppresses the firm's registrable domain
    assert rules.suppressed_domain(db, "betalettings.co.uk") and db.scalar(
        "SELECT status FROM firms WHERE id=?", (beta,)) == "dnc"
    # freemail: only the exact address
    assert db.is_suppressed("email", "pete.landlord@gmail.com") and not db.is_suppressed("domain", "gmail.com")
    assert not history(ray, "gmail.com")
    # automatic mail and newsletters: nothing at all
    for dom in ("gammaestates.co.uk", "deltaproperty.co.uk"):
        assert not history(ray, dom) and not rules.suppressed_domain(db, dom)
    # people who answered Ray: his conversation (replied=1), never suppressed
    for dom in ("epsilonbm.co.uk", "zetahomes.co.uk", "etaestates.co.uk"):
        h = history(ray, dom)
        assert h and h[0]["replied"] == 1 and h[0]["channel"] == "email_ray", dom
        assert not rules.suppressed_domain(db, dom), dom          # 'spam folder' / a stray 'no thanks' aren't stops
    eps = mk(ray, "Epsilon Block Management Ltd", "epsilonbm.co.uk")
    assert touches(ray, db.one("SELECT * FROM firms WHERE id=?", (eps,)))[1] is True     # gate: Ray's conversation
    # read-only and nothing of the body stored anywhere
    assert all(c[1] in ("SEARCH", "FETCH") for c in FakeGmail.calls)
    dump = " ".join(str(dict(r)) for t in ("events", "contact_history", "suppression", "kv")
                    for r in db.all(f"SELECT * FROM {t}"))
    assert SECRET_BODY_WORDS not in dump and "mailing list" not in dump and "pw" not in dump.split("'")
    assert any("asked you to stop" in t for t, *_ in ray.notifier.sent)


def test_replies_to_the_bot_and_own_mail_are_left_to_the_bot(ray):
    db, now = ray.db, ray.now()
    fid = mk(ray, "Theta Lettings Ltd", "thetalettings.co.uk")
    db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, message_id_header) "
              "VALUES (?, 'email', 'first', 'x', 'sent', '<bot-77@constfix.co.uk>')", (fid,))
    FakeGmail.allmail = [
        (1, mail("Tom <tom@thetalettings.co.uk>", now, body="Not interested, thanks.",
                 headers={"In-Reply-To": "<bot-77@constfix.co.uk>"})),                 # poll_replies' job
        (2, mail("Ray <sales@constfix.co.uk>", now, subject="Repairs contractor", body="Hello")),   # Ray's own copy
        (3, mail("Mailer-Daemon <mailer-daemon@googlemail.com>", now, subject="Delivery Status Notification "
                                                                              "(Failure)", body="Address not found")),
    ]
    ib = ray_sync.run(ray)["inbox"]
    assert ib["bot_thread"] == 1 and ib["bounce"] == 1 and ib["stop"] == 0, ib
    assert ib["messages"] == 2                                     # Ray's own mail isn't even fetched (NOT FROM)
    assert not rules.suppressed_domain(db, "thetalettings.co.uk") and not history(ray, "thetalettings.co.uk")


def test_weak_words_count_only_in_a_reply(ray):
    now = ray.now()
    FakeGmail.allmail = [
        (1, mail("A <a@iotaprop.co.uk>", now, subject="Re: Repairs contractor", body="No thanks.")),
        (2, mail("B <b@kappaprop.co.uk>", now, subject="Quote for flat 3", body="No thanks, we found someone.")),
        (3, mail("C <c@lambdaprop.co.uk>", now, subject="Hello", body="Please unsubscribe us.")),   # strong: any mail
    ]
    ib = ray_sync.run(ray)["inbox"]
    assert ib["stop"] == 2
    assert rules.suppressed_domain(ray.db, "iotaprop.co.uk") and rules.suppressed_domain(ray.db, "lambdaprop.co.uk")
    assert not rules.suppressed_domain(ray.db, "kappaprop.co.uk") and history(ray, "kappaprop.co.uk")


def test_lookback_incremental_cap_and_truncated_messages(ray):
    db, now = ray.db, ray.now()
    FakeGmail.allmail = [
        (1, mail("Old <old@ancientbm.co.uk>", now - timedelta(days=200), body="Remove us.")),            # too old
        (2, mail("Big <big@mubm.co.uk>", now - timedelta(days=2), body="Please take us off your list.",
                 html="<p>Please take us off your list.</p>", attach=b"x" * 200_000)),                 # cut at 16 KB
    ]
    ib = ray_sync.run(ray)["inbox"]
    assert ib["messages"] == 1 and ib["stop"] == 1 and rules.suppressed_domain(db, "mubm.co.uk")
    assert not rules.suppressed_domain(db, "ancientbm.co.uk")
    assert any(c[1] == "SEARCH" and "SINCE" in c[2] and "NOT" in c[2] for c in FakeGmail.calls)
    FakeGmail.calls.clear()
    FakeGmail.allmail += [(u, mail(f"P <p@firm{u}.co.uk>", now, body="Can you quote?")) for u in range(3, 123)]
    ib = ray_sync.run_inbox(ray, max_messages=50)
    assert ib["last_uid"] == 52 and ib["messages"] == 50
    assert any(c[1] == "SEARCH" and c[2][1] == "UID" and c[2][2] == "3:*" for c in FakeGmail.calls)
    ray_sync.run_inbox(ray)
    assert db.kv_get("ray_inbox:last_uid") == "122" and ray_sync.inbox_fresh(ray)
    assert ray_sync.run_inbox(ray)["messages"] == 0                                    # nothing new
    assert db.scalar("SELECT COUNT(*) FROM contact_history WHERE source='ray_inbox'") == 121   # 120 + the stop firm


def test_inbox_failure_fails_closed_and_alerts_once(ray, monkeypatch):
    FakeGmail.allmail = [(1, mail("A <a@nubm.co.uk>", ray.now(), body="Remove us please."))]

    def boom(*a, **k):
        raise OSError("fetch failed")
    real = FakeGmail.uid
    monkeypatch.setattr(FakeGmail, "uid", lambda self, cmd, *a: boom() if cmd == "FETCH" and
                        FakeGmail.selected == "[Gmail]/All Mail" else real(self, cmd, *a))
    out = ray_sync.run(ray)
    assert "error" not in out and out["inbox"]["error"] == "OSError"                  # Sent part unaffected
    assert ray.db.kv_get("ray_inbox:last_uid") is None and not ray_sync.inbox_fresh(ray)
    ray_sync.run(ray)
    assert len([t for t, *_ in ray.notifier.sent if "sales@ inbox" in t]) == 1         # one alert a day
    assert ray.db.scalar("SELECT COUNT(*) FROM events WHERE type='ray_inbox_error'") == 2
    monkeypatch.setattr(FakeGmail, "uid", real)
    assert ray_sync.run(ray)["inbox"]["stop"] == 1                                     # recovers, nothing skipped


def test_rebuilt_folder_looks_back_again_without_duplicates(ray):
    now = ray.now()
    FakeGmail.allmail = [(1, mail("K <k@xibm.co.uk>", now, body="Can you quote for a leak?"))]
    ray_sync.run(ray)
    FakeGmail.validity = b"8"
    ray_sync.run(ray)
    assert len(history(ray, "xibm.co.uk")) == 1
