"""INV2 (15 Dec investigation: ~91 form sends, very few auto-replies). The reply reader must see every
acknowledgement a firm's site sends to sales@, wherever it lands, and link it to that firm's form (proof 'email'):
- an ack that echoes our own form text back must not be read as a person asking about our accreditation
  (live: my-webform.com 'Submission Confirmation' for Mostyn Management -> 'certs', firm marked replied);
- acks / replies that Gmail put in Spam are found (read-only) and a person's reply there is flagged to Ray;
- a site's copy sent 'From' our own address (WordPress 'copy to sender') confirms the form, never alerts;
- replies stored before form proof existed are linked to the form afterwards (live: stayzenpm.co.uk)."""
import pytest

from tests.test_autoack import FORM_BODY, formed, ignored, kind_of, last_reply, poll  # noqa: F401  (fixtures)
from tests.test_mail import SALES, FakeIMAP, inbound, m  # noqa: F401  (fixture)

SPAM = "[Gmail]/Spam"
ECHO = ("| Name: | Ray |\n| Phone: | 020 3290 8568 |\n| Email: | sales@constfix.co.uk |\n| Message: | Hello, I saw that "
        "Acme Blocks was established in 1988. I'm Ray from ConstFix Ltd, a London repairs and maintenance contractor, "
        "SafeContractor and CHAS accredited. Would you add us to your contractor list? Kind regards, Ray |")


def proof(m, fid):
    return m.db.scalar("SELECT proof_level FROM messages WHERE firm_id=? AND channel='form'", (fid,))


# ---------------------------------------------------------------- our own words echoed back are not a question
def test_form_system_echo_of_our_accreditation_is_an_ack_not_a_person(m, formed):
    raw = inbound("Contact Form <newmessage@my-webform.com>", "Submission Confirmation", ECHO)
    assert kind_of(raw) == "autoack"
    FakeIMAP.add(SALES, raw)
    out = poll(m)
    assert out["autoack"] == 1 and out["lead"] == 0
    ignored(m, formed)                                   # firm still 'contacted', no alert, no draft
    assert proof(m, formed) == "email"


def test_a_real_question_before_the_echo_still_counts_as_a_person(m, formed):
    body = ("Thanks Ray. Could you send your public liability insurance certificate so we can add you?\n\n"
            "Your submission:\n" + ECHO)
    assert kind_of(inbound("Acme Blocks <info@acmeblocks.co.uk>", "Thank you for your enquiry", body)) is None


def test_reply_quoting_our_message_is_still_a_person(m, formed):
    body = "Please send your CHAS certificate.\n\nOn Mon, Ray from ConstFix Ltd wrote:\n> " + FORM_BODY
    assert kind_of(inbound("Jo <jo@acmeblocks.co.uk>", "Re: Contractor list", body)) is None


# ---------------------------------------------------------------- Spam folder
def test_ack_in_spam_confirms_the_form_without_alerting(m, formed):
    FakeIMAP.add(SALES, inbound("Acme Blocks <wordpress@acmeblocks.co.uk>", "Thank you for contacting Acme Blocks",
                                "Thank you for your message. It has been sent.\n\nYour message:\n" + FORM_BODY),
                 folder=SPAM)
    out = poll(m)
    assert out["spam"] == 1 and out["autoack"] == 1
    ignored(m, formed)
    assert proof(m, formed) == "email"
    assert m.db.scalar("SELECT COUNT(*) FROM events WHERE type='reply_in_spam'") == 1
    assert poll(m).get("spam", 0) == 0                  # looked at once


def test_person_reply_in_spam_is_alerted_with_a_check_spam_note(m, formed):
    FakeIMAP.add(SALES, inbound("Jo Smith <jo@acmeblocks.co.uk>", "Re: Contractor list",
                                "Hi Ray, yes please send your insurance and we'll add you to our list. Jo"),
                 folder=SPAM)
    out = poll(m)
    assert out["spam"] == 1 and out["lead"] == 1
    assert any("Spam folder" in t for t, _ in m.notifier.sent)
    assert proof(m, formed) == "email"


def test_rays_own_spam_is_never_touched(m, formed):
    FakeIMAP.add(SALES, inbound("Prize Desk <win@lottery.example>", "You won", "Claim your prize now."), folder=SPAM)
    out = poll(m)
    assert out.get("spam", 0) == 0 and m.db.scalar("SELECT COUNT(*) FROM replies") == 0
    assert m.notifier.sent == []


# ---------------------------------------------------------------- copies sent 'From' our own address
def test_site_copy_sent_as_us_confirms_the_form_quietly(m, formed):
    FakeIMAP.add(SALES, inbound(f"Ray <{SALES}>", "Thank you for contacting Acme Blocks",
                                "This is a copy of your message to Acme Blocks (acmeblocks.co.uk):\n\n" + FORM_BODY))
    out = poll(m)
    assert out["autoack"] == 1 and m.notifier.sent == []
    assert proof(m, formed) == "email"
    assert m.db.scalar("SELECT COUNT(*) FROM events WHERE type='form_copy_as_us'") == 1
    assert m.db.scalar("SELECT status FROM firms WHERE id=?", (formed,)) == "contacted"


def test_our_own_mail_to_ourselves_is_still_ignored(m, formed):
    FakeIMAP.add(SALES, inbound(f"Ray <{SALES}>", "Note to self", "Call the plumber about acmeblocks.co.uk tomorrow."))
    out = poll(m)
    assert out.get("autoack", 0) == 0 and m.db.scalar("SELECT COUNT(*) FROM replies") == 0
    assert proof(m, formed) != "email"


# ---------------------------------------------------------------- relink replies stored before form proof existed
def test_reply_stored_earlier_is_linked_to_the_form(m, formed):
    mid = m.db.scalar("SELECT id FROM messages WHERE firm_id=? AND channel='form'", (formed,))
    m.db.insert("INSERT INTO replies(firm_id, message_id, mailbox, rfc_message_id, from_addr, subject, category, "
                "handled, received_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (formed, mid, SALES, "<r1@acmeblocks.co.uk>", "info@acmeblocks.co.uk", "Re: Contractor Services",
                 "interested", 0, "2026-12-14 11:00:00"))
    assert proof(m, formed) != "email"
    assert poll(m)["relinked"] == 1
    assert proof(m, formed) == "email"
    assert poll(m)["relinked"] == 0                    # idempotent


def test_reply_older_than_the_form_or_after_72h_is_not_linked(m, formed):
    mid = m.db.scalar("SELECT id FROM messages WHERE firm_id=? AND channel='form'", (formed,))
    for rid, at in (("<early@x>", "2026-12-14 09:00:00"), ("<late@x>", "2026-12-17 11:00:00")):
        m.db.insert("INSERT INTO replies(firm_id, message_id, mailbox, rfc_message_id, from_addr, subject, category, "
                    "handled, received_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (formed, mid, SALES, rid, "info@acmeblocks.co.uk", "Hello", "other", 1, at))
    assert poll(m)["relinked"] == 0 and proof(m, formed) != "email"


# ---------------------------------------------------------------- DNS look at the form sites (tools.ack_dns)
def test_ack_dns_rates_by_policy():
    from leadbot.tools import ack_dns
    zone = {("_dmarc.strict.co.uk", "TXT"): ["v=DMARC1; p=reject"], ("strict.co.uk", "TXT"): ["v=spf1 -all"],
            ("strict.co.uk", "MX"): ["10 mx.strict.co.uk"], ("_dmarc.easy.co.uk", "TXT"): ["v=DMARC1; p=none"],
            ("easy.co.uk", "TXT"): [], ("easy.co.uk", "MX"): ["10 mx.easy.co.uk"]}

    def lookup(name, rtype):
        recs = zone.get((name, rtype))
        return ("ok", recs) if recs else ("nodata", [])

    out = "\n".join(ack_dns.report([{"domain": "strict.co.uk", "acked": 0}, {"domain": "easy.co.uk", "acked": 1},
                                    {"domain": "bare.co.uk", "acked": 0}], lookup))
    assert "reject" in out and "1 sites,   0 sent an ack (0%)" in out
    assert "none" in out and "1 sites,   1 sent an ack (100%)" in out
    assert "no record" in out and "(DMARC reject/quarantine): 1 of 3" in out


def test_updater_allows_the_two_read_only_ack_tools():
    from deploy.updater import core
    cmds = core.parse_request("leadbot tools.ack_audit --days 2 --imap\nleadbot tools.ack_dns --days 1 --limit 150\n")
    assert [c.args for c in cmds] == [["tools.ack_audit", "--days", "2", "--imap"],
                                      ["tools.ack_dns", "--days", "1", "--limit", "150"]]
    for bad in ("leadbot tools.ack_audit --db /tmp/x", "leadbot tools.ack_dns --limit 9999",
                "leadbot tools.ack_audit --days 99"):
        with pytest.raises(core.RequestRejected):
            core.parse_request(bad)
