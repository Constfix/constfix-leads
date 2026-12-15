"""Agent 4, task 3: our forms give sales@, so firms' websites/CRMs send acknowledgements and newsletters there.
Those are stored as 'autoack' / 'newsletter': never alerted, never counted, firm status unchanged. Real people
still alert as before. Realistic samples (WordPress, Reapit, Jupix, HubSpot, Zendesk, Freshdesk, Exchange ...)."""
import email
from email import policy

import pytest

from leadbot.outreach_mail.replies import NOT_A_REPLY, automated_kind, body_text, strip_quoted
from leadbot.report import daily_report
from tests.test_mail import SALES, FakeIMAP, FakeSMTP, inbound, m  # noqa: F401  (fixture)

FORM_BODY = ("Hello,\n\nI saw that Acme Blocks manages 40 blocks across Hackney and Islington. I'm Ray from ConstFix "
             "Ltd, a London repairs and maintenance contractor.\n\nCould we be added to your approved contractor list?")


@pytest.fixture
def formed(m):
    """Live mode; Acme Blocks Ltd got our contact form yesterday; sales@ polled once (baseline)."""
    from leadbot.outreach_mail import poll_replies
    m.settings.dry_run = False
    fid = m.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, is_corporate, form_url) "
                      "VALUES (?,?,?,?,?,?,?,?)", ("Acme Blocks Ltd", "acmeblocks.co.uk", "https://acmeblocks.co.uk/",
                                                   "test", "contacted", "form", 1, "https://acmeblocks.co.uk/contact"))
    m.db.insert("INSERT INTO messages(firm_id, channel, kind, mailbox, body, status, sent_at) VALUES (?,?,?,?,?,?,?)",
                (fid, "form", "first", "https://acmeblocks.co.uk/contact", FORM_BODY, "sent", "2026-12-14 10:00:00"))
    from leadbot.outreach_mail import replies as R
    R._RECENT.clear()
    poll_replies(m)
    return fid


def poll(m):
    from leadbot.outreach_mail import poll_replies
    return poll_replies(m)


def last_reply(m):
    return m.db.one("SELECT * FROM replies ORDER BY id DESC LIMIT 1")


def ignored(m, fid, cat="autoack"):
    r = last_reply(m)
    assert r is not None and r["category"] == cat and r["firm_id"] == fid and r["handled"] == 1, dict(r or {})
    assert m.db.scalar("SELECT status FROM firms WHERE id=?", (fid,)) == "contacted"      # still in the rotation
    assert m.notifier.sent == [] and FakeSMTP.sent == []                                     # no alert, no apology
    assert not m.db.is_suppressed("domain", "acmeblocks.co.uk")


def kind_of(raw: bytes):
    msg = email.message_from_bytes(raw, policy=policy.default)
    frm = email.utils.parseaddr(str(msg["From"]))[1].lower()
    full = body_text(msg)
    return automated_kind(msg, frm, str(msg["Subject"]), full, strip_quoted(full))[0]


# ---------------------------------------------------------------- acknowledgements (all ignored)
def test_wordpress_contact_form_7_confirmation(m, formed):
    FakeIMAP.add(SALES, inbound("Acme Blocks <wordpress@acmeblocks.co.uk>", "Thank you for contacting Acme Blocks",
                                "Thank you for your message. It has been sent.\n\nYour message:\n" + FORM_BODY,
                                headers={"X-Mailer": "PHPMailer 6.8.0 (https://github.com/PHPMailer/PHPMailer)"}))
    assert poll(m)["autoack"] == 1
    ignored(m, formed)


def test_reapit_noreply_matched_by_reply_to(m, formed):
    FakeIMAP.add(SALES, inbound("Acme Blocks Lettings <noreply@reapit.net>", "Thank you for your enquiry",
                                "Dear Ray,\n\nThank you for your enquiry. A member of our team will be in touch shortly."
                                "\n\nKind regards\nAcme Blocks Lettings\nThis is an automated message, please do not reply.",
                                headers={"Reply-To": "lettings@acmeblocks.co.uk"}))
    assert poll(m)["autoack"] == 1
    ignored(m, formed)
    assert m.db.scalar("SELECT data FROM events WHERE type='reply_matched'").find("acmeblocks.co.uk") > 0


def test_jupix_enquiry_received_matched_by_quoted_form(m, formed):
    FakeIMAP.add(SALES, inbound("Lettings Team <no-reply@jupix.co.uk>", "Enquiry received",
                                "We have received your enquiry and will respond within 2 working days.\n\n"
                                "You submitted the following:\nName: Ray Tsatiashvili\nMessage: " + FORM_BODY))
    assert poll(m)["autoack"] == 1
    ignored(m, formed)


def test_hubspot_thanks_for_getting_in_touch(m, formed):
    FakeIMAP.add(SALES, inbound("Acme Blocks <hello@acmeblocks.co.uk>", "Thanks for getting in touch!",
                                "Hi Ray,\n\nThanks for reaching out to Acme Blocks. We've received your message and one "
                                "of our team will get back to you within 24 hours.\n\nUnsubscribe | Manage preferences",
                                headers={"X-HubSpot-Message-Id": "abc123", "Return-Path": "<bounce-1@bf1.hubspotemail.net>",
                                         "List-Unsubscribe": "<mailto:unsub@hubspotemail.net>"}))
    r = poll(m)
    assert r["autoack"] == 1 and r["stop"] == 0           # 'Unsubscribe' in a footer is never an opt-out
    ignored(m, formed)


def test_zendesk_ticket_matched_by_firm_name(m, formed):
    FakeIMAP.add(SALES, inbound("Customer Care <support@acmeblocks.zendesk.com>",
                                "[Acme Blocks] Re: Repairs and maintenance contractor (#48213)",
                                "Your request (48213) has been received and is being reviewed by our support staff.\n\n"
                                "To add additional comments, reply to this email.\n\nAcme Blocks Ltd customer care",
                                headers={"X-Zendesk-From-Account-Id": "9f1c", "Auto-Submitted": "auto-generated"}))
    assert poll(m)["autoack"] == 1
    ignored(m, formed)


def test_freshdesk_ticket_received(m, formed):
    FakeIMAP.add(SALES, inbound("Acme Blocks Support <support@acmeblocks.co.uk>", "Ticket Received - Contractor enquiry",
                                "Dear Ray,\n\nWe would like to acknowledge that we have received your request and a "
                                "ticket has been created. Your ticket number is #20931.\nA support representative will "
                                "be reviewing your request and will send you a personal response within 3 working days.",
                                headers={"X-Freshdesk-Ticket-Id": "20931"}))
    assert poll(m)["autoack"] == 1
    ignored(m, formed)


def test_exchange_auto_reply_without_out_of_office_is_an_ack(m, formed):
    FakeIMAP.add(SALES, inbound("Acme Blocks Enquiries <enquiries@acmeblocks.co.uk>", "Automatic reply: Repairs",
                                "Thank you for your email. We aim to respond to all enquiries within 2 working days.",
                                headers={"Auto-Submitted": "auto-replied", "X-Auto-Response-Suppress": "All"}))
    r = poll(m)
    assert r["autoack"] == 1 and r["ooo"] == 0 and r["lead"] == 0
    ignored(m, formed)


def test_ticket_subject_and_automated_notice_from_info(m, formed):
    FakeIMAP.add(SALES, inbound("info@acmeblocks.co.uk", "[Ticket #12345] Your enquiry",
                                "This is an automated response. Please do not reply to this email.\n"
                                "Your enquiry has been logged with reference 12345."))
    assert poll(m)["autoack"] == 1
    ignored(m, formed)


def test_out_of_office_still_out_of_office(m, formed):
    FakeIMAP.add(SALES, inbound("Jane Smith <jane@acmeblocks.co.uk>", "Out of Office: Repairs",
                                "I am out of the office until 5 January 2027 with limited access to email.",
                                headers={"Auto-Submitted": "auto-replied"}))
    assert poll(m)["ooo"] == 1 and last_reply(m)["return_date"] == "2027-01-05"


# ---------------------------------------------------------------- newsletters (ignored)
def test_mailchimp_newsletter_after_a_form(m, formed):
    FakeIMAP.add(SALES, inbound("Acme Blocks <news@acmeblocks.co.uk>", "December market update from Acme Blocks",
                                "View this email in your browser\n\nThe London property market in December...\n\n"
                                "You are receiving this email because you opted in via our website.\n"
                                "Unsubscribe from this list | Update subscription preferences\n© 2026 Acme Blocks Ltd",
                                headers={"List-Unsubscribe": "<https://acmeblocks.us1.list-manage.com/unsubscribe>",
                                         "Precedence": "bulk", "Return-Path": "<bounce-mc@mcsv.net>"}))
    r = poll(m)
    assert r["newsletter"] == 1 and r["stop"] == 0
    ignored(m, formed, "newsletter")


def test_newsletter_without_list_headers(m, formed):
    FakeIMAP.add(SALES, inbound("Acme Blocks Ltd <marketing@acmeblocks.co.uk>", "New instructions this week",
                                "Featured properties in Hackney. Just listed: 2 bed flat.\nFollow us on Instagram.\n"
                                "Unsubscribe here. © 2026 Acme Blocks Ltd"))
    assert poll(m)["newsletter"] == 1
    ignored(m, formed, "newsletter")


# ---------------------------------------------------------------- real people (alert as before)
def test_human_reply_from_the_firm_still_alerts(m, formed):
    FakeIMAP.add(SALES, inbound("Jane Smith <jane@acmeblocks.co.uk>", "Your contact form message",
                                "Hi Ray,\n\nThanks for getting in touch. Could you send your public liability "
                                "insurance certificate and we'll look at adding you.\n\nJane"))
    r = poll(m)
    assert r["lead"] == 1 and r["autoack"] == 0
    assert last_reply(m)["category"] == "certs"
    assert m.db.scalar("SELECT status FROM firms WHERE id=?", (formed,)) == "replied"
    assert any("Acme Blocks Ltd" in t for t, _ in m.notifier.sent)


def test_person_via_crm_relay_is_a_real_reply(m, formed):
    FakeIMAP.add(SALES, inbound("Jane Smith via Reapit <noreply@reapit.net>", "Re: Contractor enquiry",
                                "Hi Ray, are you available to quote for a damp job next week? Call me on 020 7000 0000.",
                                headers={"Reply-To": "jane.smith@acmeblocks.co.uk"}))
    r = poll(m)
    assert r["lead"] == 1 and last_reply(m)["firm_id"] == formed and m.notifier.sent


def test_polite_human_keep_on_file_is_not_an_ack(m, formed):
    FakeIMAP.add(SALES, inbound("Tom Brown <tom@acmeblocks.co.uk>", "Re: Repairs",
                                "Thank you for your email, we'll keep your details on file and be in touch if we need "
                                "you.\n\nTom"))
    assert poll(m)["lead"] == 1 and last_reply(m)["category"] == "keep_on_file"


def test_human_unsubscribe_request_is_still_a_stop(m, formed):
    FakeIMAP.add(SALES, inbound("Jane Smith <jane@acmeblocks.co.uk>", "Unsubscribe",
                                "Please unsubscribe us, we don't use outside contractors."))
    assert poll(m)["stop"] == 1 and m.db.is_suppressed("domain", "acmeblocks.co.uk")


def test_portal_approval_from_noreply_crosses_off(m, formed):
    FakeIMAP.add(SALES, inbound("Fixflo <noreply@fixflo.com>", "Contractor registration",
                                "Good news: Acme Blocks Ltd has added you to our approved contractor list. "
                                "This is an automated message."))
    poll(m)
    assert last_reply(m)["category"] == "approved"
    assert m.db.scalar("SELECT status FROM firms WHERE id=?", (formed,)) == "approved"


# ---------------------------------------------------------------- never claimed
def test_rays_own_mail_mentioning_a_firm_site_is_not_touched(m, formed):
    FakeIMAP.add(SALES, inbound("Client <boss@bigclient.co.uk>", "Flat 3 leak",
                                "Ray, the block is managed by www.acmeblocks.co.uk - can you attend tomorrow?"))
    poll(m)
    assert last_reply(m) is None and m.notifier.sent == []


def test_ack_from_a_firm_we_never_contacted_is_not_stored(m, formed):
    FakeIMAP.add(SALES, inbound("Other Lettings <noreply@reapit.net>", "Thank you for your enquiry",
                                "Thank you for your enquiry. Other Lettings Ltd will be in touch.",
                                headers={"Reply-To": "info@otherlettings.co.uk"}))
    poll(m)
    assert last_reply(m) is None


# ---------------------------------------------------------------- not counted anywhere we own
def test_acks_are_not_counted_in_reports(m, formed):
    FakeIMAP.add(SALES, inbound("Acme Blocks <wordpress@acmeblocks.co.uk>", "Thank you for contacting us",
                                "Thank you for your message. It has been sent."))
    poll(m)
    r = daily_report(m)
    assert "Replies: 0" in r and "1 automatic 'thanks for your enquiry' / newsletters ignored" in r
    assert set(NOT_A_REPLY) == {"bounce", "ooo", "autoack", "newsletter"}


def test_detector_samples_offline():
    def raw(frm, subj, body, **h):
        return inbound(frm, subj, body, headers=h)
    assert kind_of(raw("noreply@wixforms.com", "New Form Submission", "You have a new form submission.")) == "autoack"
    assert kind_of(raw("Acme <info@acme.co.uk>", "We have received your enquiry",
                       "Thanks, we've received your message and will reply within 48 hours.")) == "autoack"
    assert kind_of(raw("Sam <sam@acme.co.uk>", "Re: hello", "Sounds good, send over your rates please.")) is None
    assert kind_of(raw("Sam <sam@acme.co.uk>", "Re: hello", "Thanks for your email Ray.")) is None
