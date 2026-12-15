"""Bounce notices (NDRs): parsing real-shaped notices, the bot's own bounces (health, suppression, form switch) and
Ray's own sales@ bounces (dead-address list, never counted against the bot)."""
import email
import json
from email import policy

import pytest

from leadbot import bounces as B
from tests.test_mail import OUT, SALES, FakeIMAP, FakeSMTP, add_firm, at, inbound, m, sent  # noqa: F401 (fixtures)

BOT_ID = "<bot-001.20261216@constfix.co.uk>"
RAY_ID = "<CWLP265MB55@CWLP265MB55.GBRP265.PROD.OUTLOOK.COM>"


def raw(s: str) -> bytes:
    return s.replace("\r\n", "\n").replace("\n", "\r\n").encode()


def parse(b: bytes):
    return email.message_from_bytes(b, policy=policy.default)


# ------------------------------------------------------------------ real-shaped notices
def o365(rcpt, orig_id, status="5.1.10", sender=SALES,
         diag="550 5.1.10 RESOLVER.ADR.RecipientNotFound; Recipient not found by SMTP address lookup",
         subject="Undeliverable: NEW AGE LETTINGS - repairs and maintenance cover"):
    """Office 365 / Exchange Online NDR: multipart/report with plain + HTML, delivery-status and the original."""
    local, dom = rcpt.split("@")
    found = (f"<p><b>{local}</b> wasn't found at <span>{dom}</span>.</p>" if "5.1.10" in status else
             "<p>Your message couldn't be delivered.</p>")
    html = (f"<html><body><div style=\"font-family:'Segoe UI'\"><p><b><font size=\"5\">Your message to "
            f"<span style=\"color:#0072c6\">{rcpt}</span> couldn't be delivered.</font></b></p>{found}"
            "<table><tr><td>Ray</td><td>Office 365</td><td>" + local + "</td></tr><tr><td>Action Required</td>"
            "<td>Recipient</td></tr></table><p><b>Unknown To address</b></p><p><b>How to Fix It</b></p>"
            "<p>The address may be misspelled or may not exist.</p><br><p style=\"font-size:8pt\">Diagnostic "
            "information for administrators:</p><p>Generating server: LO2P265MB1234.GBRP265.PROD.OUTLOOK.COM<br>"
            f"<br>{rcpt}<br>Remote Server returned '{diag}'<br><br>Original message headers:</p><pre>"
            f"Received: from DB9PR01MB.eurprd01.prod.outlook.com\nFrom: Ray &lt;{sender}&gt;\nTo: &lt;{rcpt}&gt;\n"
            f"Subject: {subject[14:]}\nMessage-ID: {orig_id.replace('<', '&lt;').replace('>', '&gt;')}\n"
            "</pre></div></body></html>")
    return raw(f"""From: Microsoft Outlook <postmaster@{dom}>
To: {sender}
Subject: {subject}
Message-ID: <6f1e2a.{local}@{dom}>
Content-Type: multipart/report; report-type=delivery-status; boundary="O1"
MIME-Version: 1.0

--O1
Content-Type: multipart/alternative; boundary="O2"

--O2
Content-Type: text/plain; charset="us-ascii"

Your message to {rcpt} couldn't be delivered.

--O2
Content-Type: text/html; charset="us-ascii"

{html}
--O2--

--O1
Content-Type: message/delivery-status

Reporting-MTA: dns;LO2P265MB1234.GBRP265.PROD.OUTLOOK.COM
Received-From-MTA: dns;DB9PR01MB.eurprd01.prod.outlook.com
Arrival-Date: Tue, 15 Dec 2026 14:55:02 +0000

Final-Recipient: rfc822;{rcpt}
Action: failed
Status: {status}
Diagnostic-Code: smtp;{diag}

--O1
Content-Type: message/rfc822

From: Ray <{sender}>
To: <{rcpt}>
Subject: {subject[14:]}
Message-ID: {orig_id}
MIME-Version: 1.0
Content-Type: text/plain

Hello,

--O1--
""")


def o365_html_only(rcpt, orig_id):
    """The same Outlook NDR as Ray sees it when only the HTML body survives (no report parts)."""
    local, dom = rcpt.split("@")
    return raw(f"""From: Microsoft Outlook <postmaster@{dom}>
To: {SALES}
Subject: Undeliverable: Re: block repairs
Message-ID: <html-only-{local}@{dom}>
MIME-Version: 1.0
Content-Type: text/html; charset="utf-8"

<html><body><p><b>Your message to {rcpt} couldn&#39;t be delivered.</b></p>
<p><b>{local}</b> wasn&#39;t found at <span>{dom}</span>.</p>
<p>Diagnostic information for administrators:</p><p>{rcpt}<br>Remote Server returned
'550 5.1.10 RESOLVER.ADR.RecipientNotFound; Recipient not found by SMTP address lookup'</p>
<p>Original message headers:</p><pre>Message-ID: {orig_id.replace('<', '&lt;').replace('>', '&gt;')}</pre>
</body></html>
""")


def gmail(rcpt, orig_id, status="5.1.1", diag=None, action="failed", sender=SALES,
          headline="Address not found",
          lead="Your message wasn't delivered to {r} because the address couldn't be found, or is unable to "
               "receive mail."):
    diag = diag or f"550 5.1.1 User does not exist - <{rcpt}>"
    subj = "Delivery Status Notification (Failure)" if action == "failed" else "Delivery Status Notification (Delay)"
    return raw(f"""From: Mail Delivery Subsystem <mailer-daemon@googlemail.com>
To: {sender}
Subject: {subj}
Message-ID: <{abs(hash((rcpt, status)))}.dsn@mx.google.com>
In-Reply-To: {orig_id}
References: {orig_id}
MIME-Version: 1.0
Content-Type: multipart/report; boundary="G1"; report-type=delivery-status

--G1
Content-Type: multipart/related; boundary="G2"

--G2
Content-Type: multipart/alternative; boundary="G3"

--G3
Content-Type: text/plain; charset="UTF-8"


** {headline} **

{lead.format(r=rcpt)}

Learn more here: https://support.google.com/mail/?p=NoSuchUser

The response from the remote server was:
{diag}

--G3--
--G2--

--G1
Content-Type: message/delivery-status

Reporting-MTA: dns; googlemail.com
Received-From-MTA: dns; {sender}
Arrival-Date: Tue, 15 Dec 2026 06:41:10 -0800 (PST)
X-Original-Message-ID: {orig_id}

Final-Recipient: rfc822; {rcpt}
Action: {action}
Status: {status}
Remote-MTA: dns; mx.{rcpt.split('@')[1]}. (203.0.113.10, the server for the domain.)
Diagnostic-Code: smtp; {diag}
Last-Attempt-Date: Tue, 15 Dec 2026 06:41:11 -0800 (PST)

--G1
Content-Type: message/rfc822

From: Ray <{sender}>
To: {rcpt}
Subject: repairs and maintenance
Message-ID: {orig_id}

Hello,

--G1--
""")


def postfix(rcpt, orig_id, sender=OUT, said="550 5.1.1 <{r}>: Recipient address rejected: User unknown in virtual\n"
                                           "    mailbox table (in reply to RCPT TO command)", status="5.1.1"):
    said = said.format(r=rcpt)
    return raw(f"""From: Mail Delivery System <MAILER-DAEMON@mail.infraforge-relay.net>
To: {sender}
Subject: Undelivered Mail Returned to Sender
Message-ID: <20261215.4F1@mail.infraforge-relay.net>
MIME-Version: 1.0
Content-Type: multipart/report; report-type=delivery-status; boundary="P1"

--P1
Content-Description: Notification
Content-Type: text/plain; charset=us-ascii

This is the mail system at host mail.infraforge-relay.net.

I'm sorry to have to inform you that your message could not
be delivered to one or more recipients. It's attached below.

                   The mail system

<{rcpt}>: host mx.{rcpt.split('@')[1]}[203.0.113.5] said: {said}

--P1
Content-Description: Delivery report
Content-Type: message/delivery-status

Reporting-MTA: dns; mail.infraforge-relay.net
X-Postfix-Queue-ID: 4F1
X-Postfix-Sender: rfc822; {sender}

Final-Recipient: rfc822; {rcpt}
Original-Recipient: rfc822;{rcpt}
Action: failed
Status: {status}
Remote-MTA: dns; mx.{rcpt.split('@')[1]}
Diagnostic-Code: smtp; {said.replace(chr(10) + '    ', ' ')}

--P1
Content-Description: Undelivered Message Headers
Content-Type: text/rfc822-headers

From: Ray <{sender}>
To: {rcpt}
Message-ID: {orig_id}
Subject: repairs

--P1--
""")


def postfix_plain(rcpt, orig_id, sender=OUT):
    """Old-style Postfix bounce with no report parts: notice text, then the original message inline."""
    return raw(f"""From: MAILER-DAEMON@mail.infraforge-relay.net (Mail Delivery System)
To: {sender}
Subject: Undelivered Mail Returned to Sender
Message-ID: <plain.{abs(hash(rcpt))}@mail.infraforge-relay.net>
Content-Type: text/plain; charset=us-ascii

This is the mail system at host mail.infraforge-relay.net.

I'm sorry to have to inform you that your message could not
be delivered to one or more recipients.

<{rcpt}>: host mx.{rcpt.split('@')[1]}[203.0.113.5] said: 550 5.1.1 User unknown (in
    reply to RCPT TO command)

--- original message follows ---
Return-Path: <{sender}>
From: Ray <{sender}>
To: {rcpt}
Message-ID: {orig_id}
Subject: repairs

Hello,
""")


def exim(rcpt, orig_id, sender=SALES):
    return raw(f"""From: Mail Delivery System <Mailer-Daemon@cp12.cpanel-host.co.uk>
To: {sender}
Subject: Mail delivery failed: returning message to sender
Message-ID: <E1x.exim@cp12.cpanel-host.co.uk>
Auto-Submitted: auto-replied
Content-Type: text/plain

This message was created automatically by mail delivery software.

A message that you sent could not be delivered to one or more of its
recipients. This is a permanent error. The following address(es) failed:

  {rcpt}
    No Such User Here

------ This is a copy of the message, including all the headers. ------

Return-path: <{sender}>
From: Ray <{sender}>
To: {rcpt}
Subject: repairs
Message-ID: {orig_id}

Hello,
""")


def qmail(rcpt, orig_id, sender=SALES):
    return raw(f"""From: MAILER-DAEMON@mail.qhost.net
To: {sender}
Subject: failure notice
Message-ID: <q.{abs(hash(rcpt))}@mail.qhost.net>

Hi. This is the qmail-send program at mail.qhost.net.
I'm afraid I wasn't able to deliver your message to the following addresses.
This is a permanent error; I've given up. Sorry it didn't work out.

<{rcpt}>:
Sorry, no mailbox here by that name. (#5.1.1)

--- Below this line is a copy of the message.

Return-Path: <{sender}>
From: Ray <{sender}>
To: {rcpt}
Message-ID: {orig_id}
Subject: repairs
""")


def mimecast(rcpt, orig_id, sender=SALES):
    return raw(f"""From: Mimecast <postmaster@uk-smtp-1.mimecast.co.uk>
To: {sender}
Subject: Mimecast Email Rejection
Message-ID: <mc.{abs(hash(rcpt))}@mimecast.co.uk>
References: {orig_id}
Content-Type: text/html

<html><body><h3>Mimecast Email Rejection</h3>
<p>Your message to the following recipient was rejected.</p>
<p>Recipient address: {rcpt}</p>
<p>Reason: 550 Invalid Recipient - https://community.mimecast.com/docs/DOC-1369#550 [uk-mta-12.uk.mimecast.lan]</p>
</body></html>
""")


SAMPLES = {   # name: (notice bytes, failed address, status, kind, cause)
    "o365_glued_like_rays": (o365("2300enquiries@newagelettings.co.uk", RAY_ID), "2300enquiries@newagelettings.co.uk",
                             "5.1.10", "hard", B.CAUSE_GLUED),
    "o365_html_only": (o365_html_only("2300enquiries@newagelettings.co.uk", RAY_ID),
                       "2300enquiries@newagelettings.co.uk", "5.1.10", "hard", B.CAUSE_GLUED),
    "o365_no_mailbox": (o365("lettings@oldagency.co.uk", BOT_ID), "lettings@oldagency.co.uk", "5.1.10", "hard",
                        B.CAUSE_NO_MAILBOX),
    "o365_restricted_group": (o365("repairs@groupfirm.co.uk", BOT_ID, "5.7.133",
                                   diag="550 5.7.133 RESOLVER.RST.SenderNotAuthenticatedForGroup; authentication "
                                        "required; Delivery restriction check failed"),
                              "repairs@groupfirm.co.uk", "5.7.133", "hard", B.CAUSE_RESTRICTED),
    "o365_banned_ip": (o365("info@bigagent.co.uk", BOT_ID, "5.7.606",
                            diag="550 5.7.606 Access denied, banned sending IP [203.0.113.7]. To request removal "
                                 "from this list please visit https://sender.office.com/"),
                       "info@bigagent.co.uk", "5.7.606", "block", B.CAUSE_BLOCK),
    "gmail_user_does_not_exist": (gmail("info@sajiproperty.com", BOT_ID), "info@sajiproperty.com", "5.1.1", "hard",
                                  B.CAUSE_NO_MAILBOX),
    "gmail_541_access_denied": (gmail("office@tenantfirm.co.uk", BOT_ID, "5.4.1",
                                      "550 5.4.1 Recipient address rejected: Access denied. For more information "
                                      "see https://aka.ms/EXOSmtpErrors [AM4PEPF00025F9B.EURPRD83.prod.outlook.com]"),
                                "office@tenantfirm.co.uk", "5.4.1", "hard", B.CAUSE_NO_MAILBOX),
    "gmail_domain_not_found": (gmail("hello@gonefirm.co.uk", BOT_ID, "5.4.4",
                                     "DNS Error: DNS type 'mx' lookup of gonefirm.co.uk responded with code NXDOMAIN "
                                     "Domain name not found: gonefirm.co.uk",
                                     headline="Address not found",
                                     lead="Your message wasn't delivered to {r} because the domain gonefirm.co.uk "
                                          "couldn't be found. Check for typos or unnecessary spaces and try again."),
                               "hello@gonefirm.co.uk", "5.4.4", "hard", B.CAUSE_NO_DOMAIN),
    "gmail_mailbox_full": (gmail("pm@fullbox.co.uk", BOT_ID, "5.2.2",
                                 "552 5.2.2 The email account that you tried to reach is over quota.",
                                 headline="Message not delivered",
                                 lead="Your message wasn't delivered to {r} because the mailbox is full."),
                           "pm@fullbox.co.uk", "5.2.2", "soft", B.CAUSE_FULL),
    "gmail_disabled": (gmail("old@closedfirm.co.uk", BOT_ID, "5.2.1",
                             "550 5.2.1 The email account that you tried to reach is disabled."),
                       "old@closedfirm.co.uk", "5.2.1", "hard", B.CAUSE_DISABLED),
    "gmail_spamhaus_block": (gmail("sarah@acmeblocks.co.uk", BOT_ID, "5.7.1",
                                   "550 5.7.1 Service unavailable; Client host [203.0.113.7] blocked using "
                                   "Spamhaus. To request removal from this list see https://www.spamhaus.org/"),
                             "sarah@acmeblocks.co.uk", "5.7.1", "block", B.CAUSE_BLOCK),
    "postfix_dsn_user_unknown": (postfix("bob@deadfirm.co.uk", BOT_ID), "bob@deadfirm.co.uk", "5.1.1", "hard",
                                 B.CAUSE_NO_MAILBOX),
    "postfix_domain_rejected": (postfix("info@nomx.co.uk", BOT_ID,
                                        said="450 4.1.2 <{r}>: Recipient address rejected: Domain not found",
                                        status="5.1.2"),
                                "info@nomx.co.uk", "5.1.2", "hard", B.CAUSE_NO_DOMAIN),
    "postfix_plain_text": (postfix_plain("jo@plainfirm.co.uk", BOT_ID), "jo@plainfirm.co.uk", "5.1.1", "hard",
                           B.CAUSE_NO_MAILBOX),
    "exim_no_such_user": (exim("lettings@eximfirm.co.uk", RAY_ID), "lettings@eximfirm.co.uk", "", "hard",
                          B.CAUSE_NO_MAILBOX),
    "qmail_no_mailbox": (qmail("office@qfirm.co.uk", RAY_ID), "office@qfirm.co.uk", "5.1.1", "hard",
                         B.CAUSE_NO_MAILBOX),
    "mimecast_invalid_recipient": (mimecast("accounts@mimefirm.co.uk", RAY_ID), "accounts@mimefirm.co.uk", "",
                                   "hard", B.CAUSE_NO_MAILBOX),
}


@pytest.mark.parametrize("name", sorted(SAMPLES))
def test_real_shaped_notices_parse(name):
    raw_bytes, addr, status, kind, cause = SAMPLES[name]
    msg = parse(raw_bytes)
    assert B.is_ndr(msg, email.utils.parseaddr(str(msg["From"]))[1].lower())
    ndr = B.parse_ndr(msg, {SALES, OUT})
    assert ndr is not None, name
    assert [f.address for f in ndr.failures] == [addr], name          # never our own address, never Microsoft's
    f = ndr.failures[0]
    assert (f.kind, f.cause) == (kind, cause), (name, f)
    if status:
        assert f.status == status, (name, f.status)
    assert f.code in ("550", "552", "450", "") and len(f.diag) <= 240


def test_quoted_message_ids_found_in_every_shape():
    for name, (raw_bytes, *_rest) in SAMPLES.items():
        ndr = B.parse_ndr(parse(raw_bytes), {SALES, OUT})
        assert BOT_ID in ndr.quoted_ids or RAY_ID in ndr.quoted_ids, name


def test_two_recipients_in_one_report_and_delay_is_not_a_failure():
    two = gmail("a@twofirm.co.uk", BOT_ID).replace(
        b"Final-Recipient: rfc822; a@twofirm.co.uk",
        b"Final-Recipient: rfc822; b@twofirm.co.uk\r\nAction: failed\r\nStatus: 5.1.1\r\n"
        b"Diagnostic-Code: smtp; 550 5.1.1 No such user\r\n\r\nFinal-Recipient: rfc822; a@twofirm.co.uk")
    ndr = B.parse_ndr(parse(two), {SALES})
    assert sorted(f.address for f in ndr.failures) == ["a@twofirm.co.uk", "b@twofirm.co.uk"]
    delay = B.parse_ndr(parse(gmail("slow@laggy.co.uk", BOT_ID, "4.4.7", "421 4.4.7 Try again later",
                                    action="delayed", headline="Message not delivered yet",
                                    lead="There was a temporary problem delivering your message to {r}. Gmail will "
                                         "retry for 46 more hours. You'll be notified if the delivery fails "
                                         "permanently.")), {SALES})
    assert delay.delayed and delay.failures == []
    lying = B.parse_ndr(parse(gmail("slow@laggy.co.uk", BOT_ID, "4.4.7", "421 4.4.7 Try again later",
                                    action="delayed")), {SALES})         # text says "wasn't delivered", report says delayed
    assert lying.delayed and lying.failures == []


def test_glued_detection():
    assert B.is_glued("2300enquiries@newagelettings.co.uk") and B.is_glued("02079460000info@firm.co.uk")
    assert B.is_glued("+442071234567lettings@firm.co.uk")
    assert not B.is_glued("info@2020lettings.co.uk") and not B.is_glued("flat12@firm.co.uk")
    assert not B.is_glued("sarah.jones@acmeblocks.co.uk")


# ------------------------------------------------------------------ bot bounces: contact, suppression, form, health
def _poll(m):
    from leadbot.outreach_mail import poll_replies
    return poll_replies(m)


def _bot_from_sales(m, mails, sent_today):
    """Bot emails sent from sales@ today. Returns {address: (firm_id, contact_id, message_id)}."""
    from leadbot.outreach_mail.common import bump
    out = {}
    for i, mail in enumerate(mails):
        dom = mail.split("@")[1]
        fid, cid = add_firm(m, name=f"Firm {i} Ltd", domain=dom, mail=mail, first="Sam")
        mid = f"<bot{i}.{dom}@constfix.co.uk>"
        m.db.insert("INSERT INTO messages(firm_id, contact_id, channel, kind, mailbox, subject, body, status, "
                    "message_id_header, sent_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (fid, cid, "email", "first", SALES, "repairs", "Hello", "sent", mid, "2026-12-16 10:00:00"))
        out[mail] = (fid, cid, mid)
    bump(m, SALES, "sent", sent_today)
    _poll(m)                                                      # first poll only sets the mailbox baseline
    return out


def test_bot_hard_bounce_marks_bad_suppresses_and_moves_firm_to_form(m, sent):
    from leadbot.outreach_mail.common import health_row, today
    fid, cid, mid, subj = sent
    m.db.execute("UPDATE firms SET form_url='https://acmeblocks.co.uk/contact', form_notes=? WHERE id=?",
                 (json.dumps({"has_form": True, "form_kind": "general", "inspected": True, "usable": True}), fid))
    FakeIMAP.add(OUT, postfix("sarah@acmeblocks.co.uk", mid))
    assert _poll(m)["bounce"] == 1
    c = m.db.one("SELECT * FROM contacts WHERE id=?", (cid,))
    assert c["verify_status"] == "bad" and c["dead"] == 1
    assert m.db.is_suppressed("email", "sarah@acmeblocks.co.uk")
    assert "bounced: 5.1.1" in m.db.scalar("SELECT reason FROM suppression WHERE value='sarah@acmeblocks.co.uk'")
    assert m.db.scalar("SELECT channel FROM firms WHERE id=?", (fid,)) == "form"
    assert health_row(m, OUT, today(m))["bounces"] == 1
    assert m.db.scalar("SELECT COUNT(*) FROM replies WHERE category='bounce'") == 1
    _poll(m)                                                    # same notice again: counted once
    assert health_row(m, OUT, today(m))["bounces"] == 1


def test_live_trio_on_sales_stops_the_day_at_once_and_alerts(m):
    """15 Dec live data: 31 bot emails from sales@, then the three notices Ray saw. Must act at once: with 20+ sent,
    one bounce in 31 is already 3%+, so the bot's sales@ cold email stops for the rest of the day."""
    from leadbot.outreach_mail import daily_caps
    m.settings.dry_run = False
    bots = _bot_from_sales(m, ["lettings@newagelettings.co.uk", "info@sajiproperty.com",
                               "office@tenantfirm.co.uk"], 31)
    assert daily_caps(m)[SALES] == 50
    (_, c1, id1), (_, c2, id2), (_, c3, id3) = bots.values()
    FakeIMAP.add(SALES, o365("lettings@newagelettings.co.uk", id1))
    assert _poll(m)["bounce"] == 1
    assert daily_caps(m)[SALES] == 0
    FakeIMAP.add(SALES, gmail("info@sajiproperty.com", id2))
    FakeIMAP.add(SALES, gmail("office@tenantfirm.co.uk", id3, "5.4.1",
                              "550 5.4.1 Recipient address rejected: Access denied."))
    assert _poll(m)["bounce"] == 2
    assert daily_caps(m)[SALES] == 0
    alerts = [t for t, _ in m.notifier.sent]
    assert sum("No more cold email from it today" in t and SALES in t for t in alerts) == 1      # once a day
    assert all(m.db.scalar("SELECT dead FROM contacts WHERE id=?", (c,)) == 1 for c in (c1, c2, c3))
    assert m.db.scalar("SELECT bounces FROM health_daily WHERE mailbox=?", (SALES,)) == 3
    assert m.db.scalar("SELECT COUNT(*) FROM events WHERE type='mailbox_day_stopped'") == 1
    m.now = lambda: at(2026, 12, 17, 9)                           # next day: half volume (2+ bounces yesterday)
    assert daily_caps(m)[SALES] == 25


def test_two_bounces_halve_now_and_third_stops_the_day(m):
    from leadbot.outreach_mail import daily_caps
    m.settings.dry_run = False
    bots = _bot_from_sales(m, ["a@one.co.uk", "b@two.co.uk", "c@three.co.uk"], 12)
    (_, _, id1), (_, _, id2), (_, _, id3) = bots.values()
    FakeIMAP.add(SALES, gmail("a@one.co.uk", id1))
    _poll(m)
    assert daily_caps(m)[SALES] == 50                             # 1 of 12: below the 20-sent sample
    FakeIMAP.add(SALES, postfix("b@two.co.uk", id2, sender=SALES))
    _poll(m)
    assert daily_caps(m)[SALES] == 25                             # 2 in a day: half for the rest of today
    assert any("rest of today runs at half volume" in t for t, _ in m.notifier.sent)
    FakeIMAP.add(SALES, qmail("c@three.co.uk", id3))
    _poll(m)
    assert daily_caps(m)[SALES] == 0                              # 3 in a day: stopped for the day
    assert m.db.scalar("SELECT state FROM mailboxes WHERE address=?", (SALES,)) != "stopped"   # not a 7-day stop


def test_same_day_rules(m):
    from leadbot.outreach_mail.caps import day_state
    from leadbot.outreach_mail.common import bump
    bump(m, SALES, "sent", 15)
    bump(m, SALES, "bounces", 1)
    assert day_state(m, SALES) is None                            # 1 of 15: under the 20-sent sample
    bump(m, SALES, "bounces", 1)
    assert day_state(m, SALES) == "halved"                        # 2 in a day: halve at once
    bump(m, SALES, "bounces", 1)
    assert day_state(m, SALES) == "stopped"                       # 3 in a day: stop the day
    bump(m, OUT, "sent", 20)
    bump(m, OUT, "bounces", 1)
    assert day_state(m, OUT) == "stopped"                         # 1 of 20 = 5%: stop the day
    m.db.execute("UPDATE health_daily SET sent=70, bounces=2 WHERE mailbox=?", (OUT,))
    assert day_state(m, OUT) == "halved"                          # 2 of 70 = 2.9%: halve only


def test_seven_day_rate_rule_still_stops_for_a_week(m):
    from leadbot.outreach_mail import daily_caps
    from leadbot.outreach_mail.caps import record_bounce
    from leadbot.outreach_mail.common import bump
    from datetime import date
    for d in (14, 15):
        bump(m, SALES, "sent", 20, day=date(2026, 12, d))
    bump(m, SALES, "bounces", 1, day=date(2026, 12, 15))
    record_bounce(m, SALES)                                       # 2 of 40 over 7 days > 3%
    r = m.db.one("SELECT state, stopped_until FROM mailboxes WHERE address=?", (SALES,))
    assert r["state"] == "stopped" and r["stopped_until"] == "2026-12-23"
    assert daily_caps(m)[SALES] == 0


def test_spam_block_stops_mailbox_alerts_and_keeps_contact(m, sent):
    from leadbot.outreach_mail import daily_caps
    fid, cid, mid, subj = sent
    FakeIMAP.add(OUT, gmail("sarah@acmeblocks.co.uk", mid, "5.7.1",
                            "550 5.7.1 Service unavailable; Client host [203.0.113.7] blocked using Spamhaus.",
                            sender=OUT))
    _poll(m)
    assert daily_caps(m)[OUT] == 0
    assert m.db.scalar("SELECT state FROM mailboxes WHERE address=?", (OUT,)) == "stopped"
    assert m.db.scalar("SELECT dead FROM contacts WHERE id=?", (cid,)) == 0
    assert not m.db.is_suppressed("email", "sarah@acmeblocks.co.uk")
    alerts = " | ".join(t for t, _ in m.notifier.sent)
    assert "Spamhaus" in alerts and "stopped cold email" in alerts


def test_restricted_57133_is_not_a_spam_block(m, sent):
    from leadbot.outreach_mail import daily_caps
    fid, cid, mid, subj = sent
    FakeIMAP.add(OUT, o365("sarah@acmeblocks.co.uk", mid, "5.7.133", sender=OUT,
                           diag="550 5.7.133 RESOLVER.RST.SenderNotAuthenticatedForGroup; authentication required"))
    _poll(m)
    assert daily_caps(m)[OUT] > 0 and m.db.scalar("SELECT dead FROM contacts WHERE id=?", (cid,)) == 1


def test_mailbox_full_is_soft_until_third_day(m, sent):
    from leadbot.outreach_mail.common import health_row, today
    fid, cid, mid, subj = sent
    for day in (16, 17, 18):
        m.now = lambda d=day: at(2026, 12, d, 11)
        FakeIMAP.add(OUT, gmail("sarah@acmeblocks.co.uk", mid, "5.2.2", "552 5.2.2 Mailbox full",
                                sender=OUT).replace(b".dsn@", f".d{day}.dsn@".encode()))
        _poll(m)
        dead = m.db.scalar("SELECT dead FROM contacts WHERE id=?", (cid,))
        assert dead == (1 if day == 18 else 0), day
    assert health_row(m, OUT, today(m))["bounces"] == 1


def test_sales_notice_without_quoted_id_is_the_bots_when_the_bot_emailed_that_address(m):
    from leadbot.outreach_mail.common import health_row, today
    m.settings.dry_run = False
    _bot_from_sales(m, ["lettings@noquote.co.uk"], 5)
    stripped = exim("lettings@noquote.co.uk", "<x@y>").replace(b"Message-ID: <x@y>\r\n", b"")
    FakeIMAP.add(SALES, stripped)
    assert _poll(m)["bounce"] == 1
    assert health_row(m, SALES, today(m))["bounces"] == 1
    assert m.db.scalar("SELECT COUNT(*) FROM ray_dead_addresses") == 0


# ------------------------------------------------------------------ Ray's own emails
def test_rays_own_bounce_lists_dead_address_never_counts_for_the_bot(m, sent):
    from leadbot.outreach_mail.common import health_row, today
    FakeIMAP.add(SALES, o365("2300enquiries@newagelettings.co.uk", RAY_ID))
    FakeIMAP.add(SALES, qmail("office@qfirm.co.uk", "<ray-own-2@constfix.co.uk>"))
    FakeIMAP.add(SALES, mimecast("accounts@mimefirm.co.uk", "<ray-own-3@constfix.co.uk>"))
    r = _poll(m)
    assert r["bounce"] == 0
    assert health_row(m, SALES, today(m))["bounces"] == 0
    assert m.db.scalar("SELECT COUNT(*) FROM replies WHERE category='bounce'") == 0 and not m.notifier.sent
    rows = {x["address"]: x for x in m.db.all("SELECT * FROM ray_dead_addresses")}
    assert set(rows) == {"2300enquiries@newagelettings.co.uk", "office@qfirm.co.uk", "accounts@mimefirm.co.uk"}
    assert rows["2300enquiries@newagelettings.co.uk"]["cause"] == B.CAUSE_GLUED
    assert rows["2300enquiries@newagelettings.co.uk"]["status"] == "5.1.10"
    assert m.db.is_suppressed("email", "2300enquiries@newagelettings.co.uk")
    line = B.summary_line(m)
    assert "your own emails 3 dead addresses" in line and "phone number glued on" in line
    text = B.bounces_text(m)
    assert "2300enquiries@newagelettings.co.uk" in text and "Phone number glued" in text and "Tip:" in text
    assert len(text) <= 3900


def test_rays_own_bounce_quoting_his_id_stays_his_even_if_bot_mailed_address(m):
    from leadbot.outreach_mail.common import health_row, today
    m.settings.dry_run = False
    _bot_from_sales(m, ["info@both.co.uk"], 5)
    FakeIMAP.add(SALES, gmail("info@both.co.uk", RAY_ID))
    _poll(m)
    assert health_row(m, SALES, today(m))["bounces"] == 0
    assert m.db.scalar("SELECT COUNT(*) FROM ray_dead_addresses") == 1


def test_rays_own_spam_block_alerts_once_and_lists_nothing(m, sent):
    from leadbot.outreach_mail import daily_caps
    for n in (1, 2):
        FakeIMAP.add(SALES, gmail(f"x{n}@strict.co.uk", f"<ray-{n}@constfix.co.uk>", "5.7.1",
                                  "550 5.7.1 Message rejected as spam: poor reputation"))
    _poll(m)
    assert sum("refused as spam" in t for t, _ in m.notifier.sent) == 1
    assert m.db.scalar("SELECT COUNT(*) FROM ray_dead_addresses") == 0
    assert daily_caps(m)[SALES] == 50                             # the bot's sales@ sending is not stopped by it


def test_scan_hook_for_ray_sync_is_idempotent_and_leaves_bot_notices(m):
    m.settings.dry_run = False
    bots = _bot_from_sales(m, ["info@sajiproperty.com"], 3)
    ray = parse(exim("lettings@eximfirm.co.uk", RAY_ID))
    assert B.scan(m, ray) == {"owner": "ray", "dead": 1, "soft": 0, "block": 0}
    assert B.scan(m, ray) is None
    bot = parse(gmail("info@sajiproperty.com", bots["info@sajiproperty.com"][2]))
    assert B.scan(m, bot)["owner"] == "bot"
    assert m.db.scalar("SELECT COUNT(*) FROM ray_dead_addresses") == 1
    assert B.scan(m, parse(raw("From: a@b.co.uk\nSubject: hello\n\nhi"))) is None


@pytest.mark.replies_on
def test_subject_only_lookalike_is_handled_as_a_reply(m, sent):
    fid, cid, mid, subj = sent
    FakeIMAP.add(SALES, inbound("Sarah Jones <sarah@acmeblocks.co.uk>", "Undeliverable: we can't add you yet",
                                "Thanks Ray, please send your insurance certificate and we can add you.", mid))
    r = _poll(m)
    assert r["bounce"] == 0 and r["drafts"] == 1
    assert m.db.scalar("SELECT dead FROM contacts WHERE id=?", (cid,)) == 0


def test_quarantine_glued_contacts(m):
    fid, cid = add_firm(m, mail="2300enquiries@newagelettings.co.uk", domain="newagelettings.co.uk")
    _, ok = add_firm(m, name="B Ltd", domain="b.co.uk", mail="info@b.co.uk")
    assert B.quarantine_glued(m) == 1 and B.quarantine_glued(m) == 0
    assert m.db.scalar("SELECT verify_status FROM contacts WHERE id=?", (cid,)) == "bad"
    assert m.db.scalar("SELECT dead FROM contacts WHERE id=?", (ok,)) == 0
    assert m.db.is_suppressed("email", "2300enquiries@newagelettings.co.uk")


# ------------------------------------------------------------------ one-off back-scan
class ScanIMAP:
    """Read-only fake for the back-scan: SINCE returns every message; FETCH must PEEK."""
    store: dict = {}

    def __init__(self, host, port, ssl_context=None):
        self.acct = self.folder = None

    def login(self, user, password):
        self.acct = user

    def list(self):
        return "OK", [b'(\\HasNoChildren \\All) "/" "[Gmail]/All Mail"', b'(\\HasNoChildren) "/" "INBOX"']

    def select(self, mbox, readonly=False):
        assert readonly, "mailboxes must be opened read-only"
        self.folder = mbox.strip('"')
        return "OK", [b"1"]

    def uid(self, cmd, *args):
        box = type(self).store.get(self.acct, [])
        if cmd == "SEARCH":
            assert args[1] == "SINCE"
            return "OK", [" ".join(str(i + 1) for i in range(len(box))).encode()]
        assert cmd == "FETCH" and "PEEK" in args[1], "never mark messages read"
        raw = box[int(args[0]) - 1]
        if "HEADER.FIELDS" in args[1]:
            raw = raw.split(b"\r\n\r\n", 1)[0] + b"\r\n\r\n"
        return "OK", [(b"1 (UID 1 BODY[] {1}", raw), b")"]

    def logout(self):
        pass


def dated(raw_bytes: bytes, when: str) -> bytes:
    return f"Date: {when}\r\n".encode() + raw_bytes


def test_rescan_files_earlier_notices_once_without_double_counting(m, monkeypatch):
    import leadbot.ray_sync as RS
    from leadbot.outreach_mail.common import health_row, today
    monkeypatch.setattr(RS, "_imap_factory", ScanIMAP)
    m.settings.dry_run = False
    bots = _bot_from_sales(m, ["lettings@newagelettings.co.uk", "info@sajiproperty.com"], 31)
    (_, c1, id1), (_, c2, id2) = bots.values()
    counted = dated(o365("lettings@newagelettings.co.uk", id1), "Wed, 16 Dec 2026 09:48:00 +0000")
    # the old code already filed and counted this one (a replies row with its Message-ID, 1 bounce on sales@)
    m.db.insert("INSERT INTO replies(firm_id, message_id, mailbox, rfc_message_id, category, handled) "
                "VALUES (?,?,?,?,?,1)", (None, None, SALES, "<6f1e2a.lettings@newagelettings.co.uk>", "bounce"))
    from leadbot.outreach_mail.common import bump
    bump(m, SALES, "bounces")
    ScanIMAP.store = {SALES: [
        counted,
        dated(gmail("info@sajiproperty.com", id2), "Wed, 16 Dec 2026 09:53:00 +0000"),
        dated(o365("2300enquiries@newagelettings.co.uk", RAY_ID), "Mon, 14 Dec 2026 16:02:00 +0000"),
        inbound("client@bigclient.co.uk", "Invoice 123", "Please find the invoice attached."),
    ], OUT: [dated(postfix("nobody@oldfirm.co.uk", "<other@x>"), "Tue, 15 Dec 2026 12:00:00 +0000")]}
    r = B.rescan(m, 2)
    assert (r["notices"], r["bot"], r["ray"], r["errors"]) == (4, 2, 1, [])
    assert health_row(m, SALES, today(m))["bounces"] == 2         # 1 already counted + 1 new, never 3
    assert all(m.db.scalar("SELECT verify_status FROM contacts WHERE id=?", (c,)) == "bad" for c in (c1, c2))
    assert m.db.is_suppressed("email", "lettings@newagelettings.co.uk")
    row = m.db.one("SELECT * FROM ray_dead_addresses WHERE address='2300enquiries@newagelettings.co.uk'")
    assert row["first_seen"] == "2026-12-14 16:02:00" and row["cause"] == B.CAUSE_GLUED
    assert m.db.scalar("SELECT COUNT(*) FROM replies WHERE category='bounce'") == 2
    assert "Bot emails: 2 bounced" in B.bounces_text(m) and "2300enquiries" in B.bounces_text(m)
    again = B.rescan(m, 2)                                         # safe to repeat
    assert again["notices"] == 0 and again["already"] == 4
    assert health_row(m, SALES, today(m))["bounces"] == 2
    assert m.db.scalar("SELECT times FROM ray_dead_addresses") == 1


def test_rescan_one_mailbox_failing_does_not_stop_the_rest(m, monkeypatch):
    import leadbot.ray_sync as RS

    class Broken(ScanIMAP):
        def login(self, user, password):
            if user == OUT:
                raise OSError("down")
            self.acct = user
    monkeypatch.setattr(RS, "_imap_factory", Broken)
    Broken.store = {SALES: [dated(qmail("office@qfirm.co.uk", RAY_ID), "Wed, 16 Dec 2026 08:00:00 +0000")]}
    r = B.rescan(m, 2)
    assert r["ray"] == 1 and r["errors"] == [f"{OUT}: OSError"]
