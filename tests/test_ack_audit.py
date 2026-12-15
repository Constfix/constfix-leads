"""leadbot.tools.ack_audit: read-only audit of why so few auto-replies come back from our contact forms."""
import hashlib
import json
import os
import sqlite3
from datetime import datetime, timezone

import pytest

from leadbot.audit import RODB
from leadbot.tools import ack_audit as aa

NOW = datetime(2026, 12, 15, 20, 0, tzinfo=timezone.utc)


@pytest.fixture
def c(tmp_path, monkeypatch):
    monkeypatch.setenv("LEADBOT_DATA_DIR", str(tmp_path / "run"))
    monkeypatch.setenv("DRY_RUN", "0")
    for k in list(os.environ):
        if k.startswith(("OUTREACH_", "SALES_", "TELEGRAM_", "LLM_")):
            monkeypatch.delenv(k, raising=False)
    from leadbot.context import build_context
    return build_context()


def _firm(c, name, domain, notes=None):
    return c.db.insert("INSERT INTO firms(name, domain, website, source, form_notes) VALUES (?,?,?,?,?)",
                       (name, domain, f"https://{domain}", "seed", json.dumps(notes) if notes else None))


def _form(c, fid, sent_at, net="", level="server", status="sent", variant=None, dwell=None, tokens_empty=()):
    mid = c.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, variant, sent_at, proof_level, "
                      "proof_net) VALUES (?, 'form', 'first', 'x', ?, ?, ?, ?, ?)",
                      (fid, status, variant, sent_at, level, net))
    data = {"message_id": mid, "net": net, "detail": "ok", "secs": 12.0, "tokens_empty": list(tokens_empty)}
    if dwell is not None:
        data["dwell"] = dwell
    c.db.execute("INSERT INTO events(ts, type, firm_id, source, data) VALUES (?, 'form_sent', ?, 'forms', ?)",
                 (sent_at, fid, json.dumps(data)))
    return mid


def _reply(c, from_addr, received_at, category="autoack", firm_id=None):
    c.db.insert("INSERT INTO replies(firm_id, mailbox, rfc_message_id, from_addr, subject, category, received_at) "
                "VALUES (?, 'sales@constfix.co.uk', ?, ?, 's', ?, ?)",
                (firm_id, f"<{from_addr}.{received_at}>", from_addr, category, received_at))


def seed(c):
    ids = {}
    for i, (name, dom) in enumerate((("Cf One", "cfone.co.uk"), ("Cf Two", "cftwo.co.uk"), ("Cf Three", "cfthree.co.uk"),
                                     ("Elem", "elem.co.uk"), ("Fluent", "fluent.co.uk"), ("Proved", "proved.co.uk"),
                                     ("Quiet", "quiet.co.uk"), ("Assist", "assist.co.uk"), ("Old", "old.co.uk"))):
        notes = {"fields": [{"role": "name"}, {"role": "message"}]} if dom == "quiet.co.uk" else \
            {"fields": [{"role": "email", "type": "email"}]}
        ids[dom] = _firm(c, name, dom, notes)
    cf = "Contact Form 7: mail_sent"
    _form(c, ids["cfone.co.uk"], "2026-12-15 14:40:00", cf, dwell=6.0)
    _form(c, ids["cftwo.co.uk"], "2026-12-15 15:10:00", cf, dwell=25.0)
    _form(c, ids["cfthree.co.uk"], "2026-12-15 16:00:00", cf, dwell=31.0, tokens_empty=["ak_js"])
    _form(c, ids["elem.co.uk"], "2026-12-15 16:30:00", "Elementor: success", dwell=22.0)
    _form(c, ids["fluent.co.uk"], "2026-12-15 16:50:00", "Fluent Forms: success", dwell=24.0)
    _form(c, ids["proved.co.uk"], "2026-12-15 17:00:00", "email: proved.co.uk 'Thanks'; Contact Form 7: mail_sent",
          level="email")
    _form(c, ids["quiet.co.uk"], "2026-12-15 19:30:00", "", level="unconfirmed")
    _form(c, ids["assist.co.uk"], "2026-12-15 12:00:00", "", level="page", variant="assist")
    _form(c, ids["old.co.uk"], "2026-12-10 12:00:00", cf)                      # outside the 2-day window
    c.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status) VALUES (?, 'form', 'first', 'x', "
                "'failed')", (ids["old.co.uk"],))
    # what came back
    _reply(c, "wordpress@fluent.co.uk", "2026-12-15 16:51:00")                # auto-ack, matched by domain only
    _reply(c, "ray@assist.co.uk", "2026-12-15 12:30:00", "interested", firm_id=ids["assist.co.uk"])
    _reply(c, "jo@cfone.co.uk", "2026-12-19 12:00:00", "question", firm_id=ids["cfone.co.uk"])   # 4 days later: not it
    _reply(c, "mailer-daemon@elem.co.uk", "2026-12-15 16:31:00", "bounce")                     # bounces don't count
    # turned down by the site / our own check
    for det in ("the site's spam filter rejected it (Contact Form 7: spam)",
                "the site's own email is broken – they never got it (Contact Form 7: mail_failed)",
                "CAPTCHA refused: 'spam check failed'"):
        c.db.execute("INSERT INTO events(ts, type, source, data) VALUES ('2026-12-15 15:00:00', 'form_failed', "
                     "'forms', ?)", (json.dumps({"detail": det}),))
    c.db.execute("INSERT INTO events(ts, type, source, data) VALUES ('2026-12-15 15:05:00', 'form_token_empty', "
                 "'forms', ?)", (json.dumps({"fields": ["ct_checkjs"], "action": "retry another day"}),))
    return ids


def test_counts_by_tool_proof_and_back(c):
    seed(c)
    res = aa.analyse(RODB(c.settings.db_path), days=2, now=NOW)
    bot = {s.domain: s for s in res["bot"]}
    assert set(bot) == {"cfone.co.uk", "cftwo.co.uk", "cfthree.co.uk", "elem.co.uk", "fluent.co.uk", "proved.co.uk",
                        "quiet.co.uk"}
    assert [s.domain for s in res["assist"]] == ["assist.co.uk"] and res["assist"][0].back == "reply"
    assert bot["cfone.co.uk"].plugin == "Contact Form 7" and bot["elem.co.uk"].plugin == "Elementor"
    assert bot["fluent.co.uk"].plugin == "Fluent Forms" and bot["quiet.co.uk"].plugin == aa.NOT_KNOWN
    assert bot["proved.co.uk"].plugin == "Contact Form 7"
    assert bot["fluent.co.uk"].back == "autoack"                              # matched on the sender's domain
    assert bot["proved.co.uk"].back == "email-proof"
    assert bot["cfone.co.uk"].back == ""                                      # the 4-day-late reply is outside 72 h
    assert bot["elem.co.uk"].back == ""                                       # a bounce is not an answer
    assert res["acked"] == 2 and bot["quiet.co.uk"].email_box is False and bot["cfone.co.uk"].email_box is True
    exp = 4 * aa.ASSUMED_ACK["Contact Form 7"] + aa.ASSUMED_ACK["Elementor"] + aa.ASSUMED_ACK["Fluent Forms"] + \
        aa.ASSUMED_ACK[aa.NOT_KNOWN]
    assert res["expected"] == pytest.approx(exp)
    assert res["refusals"] == {"their spam filter said no": 1, "their own email is broken (they never got it)": 1,
                               "their hidden CAPTCHA said no": 1}
    assert res["tokens"] == {"ct_checkjs": 1}
    assert res["young"] == 1                                                  # quiet.co.uk went 30 min ago


def test_read_only_and_render(c):
    seed(c)
    before = hashlib.sha256(open(c.settings.db_path, "rb").read()).hexdigest()
    db = RODB(c.settings.db_path)
    res = aa.analyse(db, days=2, now=NOW)
    with pytest.raises(sqlite3.OperationalError):
        db.conn.execute("INSERT INTO kv(key, value) VALUES ('x', 'y')")
    assert hashlib.sha256(open(c.settings.db_path, "rb").read()).hexdigest() == before
    text = aa.render(res)
    for bit in ("Bot forms sent: 7. Anything back within 72 h: 2 (29%)", "Contact Form 7", "Elementor",
                "Forms Ray sent through the assist lane: 1, back: 1", "server (their server said sent)",
                "Contact Form 7 said mail_sent for 4", "Forms with no email box we filled: 1",
                "under 10 s", "20-40 s", "ct_checkjs 1", "their spam filter said no 1", "1 was sent in the last hour"):
        assert bit in text, bit


def test_poisson_and_plugin_names():
    assert aa.poisson_le(0, 0) == 1.0
    assert aa.poisson_le(2, 8.0) == pytest.approx(0.01375, abs=1e-4)
    assert aa.poisson_le(10, 2.0) > 0.99
    assert aa.plugin_of("server accepted (Ninja Forms: accepted)") == "Ninja Forms"
    assert aa.plugin_of(None, "Wix forms: HTTP 200") == "Wix"
    assert aa.plugin_of("HubSpot: accepted (HTTP 200)") == "HubSpot"
    assert aa.plugin_of("") == aa.NOT_KNOWN
    assert aa.dom_match("mail.firm.co.uk", "firm.co.uk") and not aa.dom_match("notfirm.co.uk", "firm.co.uk")


def test_cli_runs_on_a_db(c, capsys):
    seed(c)
    assert aa.main(["--days", "30", "--db", str(c.settings.db_path)]) == 0
    assert "Auto-reply audit" in capsys.readouterr().out


# ---------------------------------------------------------------- sales@ over IMAP: read-only
def _msg(frm, subject, mid, ar=None, rp=None):
    h = [f"From: {frm}", f"Subject: {subject}", f"Message-ID: {mid}"]
    if rp:
        h.append(f"Return-Path: <{rp}>")
    if ar:
        h.append(f"Authentication-Results: mx.google.com; {ar}")
    return ("\r\n".join(h) + "\r\n\r\n").encode()


class FakeIMAP:
    """Gmail-like folders. Records every call so the test can prove nothing was changed."""
    BOXES = {
        "INBOX": {1: _msg("wordpress@fluent.co.uk", "Thanks for your enquiry", "<a1>",
                          "spf=pass smtp.mailfrom=wordpress@fluent.co.uk; dmarc=pass header.from=fluent.co.uk"),
                  2: _msg("Ray <sales@constfix.co.uk>", "We got your message", "<a2>",
                          "spf=softfail smtp.mailfrom=wp@cfone.co.uk; dmarc=fail (p=NONE) header.from=constfix.co.uk",
                          rp="wp@cfone.co.uk"),
                  3: _msg("news@elsewhere.com", "Sale", "<a3>", "dmarc=pass")},
        "[Gmail]/Spam": {7: _msg("wordpress@cftwo.co.uk", "Thank you for contacting us", "<s1>",
                                 "spf=neutral; dmarc=fail header.from=cftwo.co.uk")},
        "[Gmail]/All Mail": {1: _msg("wordpress@fluent.co.uk", "Thanks for your enquiry", "<a1>", "dmarc=pass"),
                             2: _msg("Ray <sales@constfix.co.uk>", "We got your message", "<a2>", "dmarc=fail"),
                             3: _msg("news@elsewhere.com", "Sale", "<a3>", "dmarc=pass"),
                             9: _msg("info@elem.co.uk", "Re: your form", "<x9>", "dmarc=pass"),      # archived
                             10: _msg("sales@constfix.co.uk", "Our own sent mail", "<own>")},       # no auth header
    }

    def __init__(self):
        self.calls, self.box = [], None

    def list(self):
        return "OK", [b'(\\HasNoChildren) "/" "INBOX"', b'(\\HasNoChildren \\Junk) "/" "[Gmail]/Spam"',
                      b'(\\HasNoChildren \\All) "/" "[Gmail]/All Mail"']

    def select(self, name, readonly=False):
        self.calls.append(("select", name, readonly))
        self.box = name.strip('"')
        return ("OK", [b"1"]) if self.box in self.BOXES else ("NO", [])

    def uid(self, cmd, *args):
        self.calls.append(("uid", cmd) + args)
        msgs = self.BOXES[self.box]
        if cmd == "SEARCH":
            return "OK", [" ".join(str(u) for u in sorted(msgs)).encode()]
        if cmd == "FETCH":
            assert "BODY.PEEK" in args[1]
            return "OK", [(f"{u} (UID {u} BODY[HEADER.FIELDS] {{1}}".encode(), msgs[int(u)])
                          for u in args[0].split(",")] + [b")"]
        raise AssertionError(f"unexpected IMAP command {cmd}")

    def logout(self):
        self.calls.append(("logout",))


def test_imap_scan_counts_where_firm_mail_sits_without_touching_it():
    fake = FakeIMAP()
    since = datetime(2026, 12, 13, tzinfo=timezone.utc)
    res = aa.imap_scan(object(), since, {"fluent.co.uk", "cftwo.co.uk", "cfone.co.uk", "elem.co.uk"},
                       {"sales@constfix.co.uk"}, opener=lambda mb: fake)
    assert res["scanned"] == {"inbox": 3, "spam": 1, "archived": 2}          # All Mail's copies of the inbox not twice
    assert res["firm"] == {"inbox": 2, "spam": 1, "archived": 1}              # cfone matched on its Return-Path
    assert res["firm_dmarc_fail"] == {"inbox": 1, "spam": 1}
    assert res["self_from"] == {"inbox": 1}                                   # our own sent copy is not counted
    assert {e["subject"] for e in res["examples"]} >= {"We got your message", "Thank you for contacting us"}
    assert all(c[2] is True for c in fake.calls if c[0] == "select")          # every folder opened read-only
    assert {c[1] for c in fake.calls if c[0] == "uid"} == {"SEARCH", "FETCH"}  # no STORE / COPY / MOVE / EXPUNGE
    assert fake.calls[-1] == ("logout",)
    text = aa.render({"bot": [], "assist": [aa.Send(1, 1, "x.co.uk", "X", since, True, "page", aa.NOT_KNOWN)],
                      "since": since, "now": since, "days": 2, "refusals": {}, "tokens": {}, "expected": 0,
                      "acked": 0, "p_low": 1.0, "young": 0}, res)
    assert "Spam 1; failed DMARC: 2" in text and "Claiming to be from sales@ but sent by another server: 1" in text
