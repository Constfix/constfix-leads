"""ENH-C 17 Dec - the bot learns correctly from sales@ replies (fake firms and messages only; nothing leaves the machine).

Live 16 Dec: The Royal Parks' 'awarded via a competitive procurement process ... not the answer you were hoping for' was
stored as 'other' (a lead alert, firm 'replied'); Brinpat's 'something we would not be interested in' came from their
.co.uk while the bot had written to their .com, matched nothing and was left alone (firm still 'contacted', could be
contacted again); Defoe's 'Valuation confirmed ... calendar invite' was read as a person's reply.
  1) a polite no (own contractors / procurement only / not taking on contractors / 'would not be interested') ->
     'declined': firm-wide do-not-contact in every lane (domain, company name -> forms, email, AI-call list), no
     apology, no draft, not an opt-out of the mailbox, one short line to Ray;
  2) a no that ALSO asks for something / keeps us on file stays a lead (Ray decides);
  3) a reply from the firm's other domain (same name, other ending) is matched to the firm;
  4) a system's booking confirmation is an acknowledgement (never a lead) and Ray is told once to cancel it;
  5) Ray's own inbox (ray_sync): a decline in a reply stops too, and every stop suppresses the company NAME as well;
  6) stored replies are re-checked once (reclassify v2): a stored no -> declined + do-not-contact; a stored booking
     confirmation -> autoack, the firm NOT put back into rotation."""
import pytest

from leadbot import lead_outcomes, ray_sync
from leadbot.outreach_mail import reclassify, replies as R
from tests.test_autoack import FORM_BODY, formed, kind_of, last_reply, poll  # noqa: F401  (fixtures)
from tests.test_mail import SALES, FakeIMAP, FakeSMTP, inbound, m  # noqa: F401  (fixture)

DECLINES = [
    "Thank you for your email but this is something we would not be interested in\n\nKindest regards\nB",
    "Thank you for contacting Acme Blocks.\n\nAll commercial activity within Acme Blocks is awarded via a competitive "
    "procurement process. The successful bidder is then awarded a contract for the set contract period.\n\nI am sorry "
    "that this is not the answer you were hoping for, but please do monitor this page on our website in case anything "
    "changes.\n\nWe wish you luck with your business.",
    "Thanks, but we have our own in-house maintenance team.",
    "We already work with an established panel of contractors.",
    "All our procurement goes through our tendering portal.",
    "We are not taking on any new contractors at the moment.",
    "Our approved contractor list is currently full.",
    "We don't manage any residential property, we're a care provider.",
    "We don't need any external maintenance services, thank you.",
    "I think you have the wrong company.",
]
STILL_LEADS = [
    "We have our own contractors but would be happy to keep your details on file.",
    "We use our own team but please send your insurance certificate.",
    "We have an in-house team, but could you be our back-up for emergencies?",
    "We have our own contractors. What is your call-out rate?",
    "Please register on our supplier portal and we'll consider you.",
    "Yes please, send me your details.",
    "We have a leak at flat 3, can you attend?",
    "We would be interested, please send your pack.",
]


@pytest.mark.parametrize("text", DECLINES)
def test_a_polite_no_is_declined(text):
    assert R.declined(text), text


@pytest.mark.parametrize("text", STILL_LEADS)
def test_a_no_with_an_ask_or_a_real_lead_is_never_declined(text):
    assert not R.declined(text), text


def test_our_own_opt_out_sentence_is_not_their_decline():
    from leadbot.facts import SAFE_OPT_OUT
    assert not R.declined("Name: Ray\nMessage: " + FORM_BODY + " " + SAFE_OPT_OUT)


def _status(m, fid):
    return m.db.scalar("SELECT status FROM firms WHERE id=?", (fid,))


def test_declined_reply_stops_every_lane_and_tells_ray_once(m, formed):
    FakeIMAP.add(SALES, inbound("Jo <jo@acmeblocks.co.uk>", "Re: Your enquiry", DECLINES[1]))
    out = poll(m)
    r = last_reply(m)
    assert out["declined"] == 1 and out["stop"] == 0 and out["lead"] == 0
    assert r["category"] == "declined" and r["handled"] == 1 and r["draft_ref"] is None
    assert _status(m, formed) == "dnc"
    assert m.db.is_suppressed("domain", "acmeblocks.co.uk") and m.db.is_suppressed("email", "jo@acmeblocks.co.uk")
    assert m.db.is_suppressed("name", "Acme Blocks Ltd")              # the AI-call list / forms match on the name
    from leadbot.finder.store import Store
    assert Store(m).name_blocked("ACME BLOCKS LIMITED")
    texts = [t for t, _ in m.notifier.sent]
    assert len(texts) == 1 and "Declined: Acme Blocks Ltd" in texts[0] and "do-not-contact" in texts[0]
    assert FakeSMTP.sent == []                                         # never a reply to the lead
    assert m.db.scalar("SELECT COUNT(*) FROM events WHERE type='opt_out'") == 0       # not the mailbox's opt-out
    assert m.db.scalar("SELECT COUNT(*) FROM events WHERE type='declined'") == 1
    lead_outcomes.ensure_table(m.db)
    assert m.db.scalar("SELECT kind FROM lead_outcomes WHERE ref=?", (f"reply:{r['id']}",)) == "stop"


def test_a_no_that_keeps_us_on_file_stays_a_lead(m, formed):
    FakeIMAP.add(SALES, inbound("Jo <jo@acmeblocks.co.uk>", "Re: Your enquiry", STILL_LEADS[0]))
    out = poll(m)
    assert out["declined"] == 0 and out["lead"] == 1
    assert last_reply(m)["category"] == "keep_on_file" and _status(m, formed) == "replied"
    assert not m.db.is_suppressed("domain", "acmeblocks.co.uk")


def test_plain_no_thanks_is_still_a_stop(m, formed):
    FakeIMAP.add(SALES, inbound("Jo <jo@acmeblocks.co.uk>", "Re: Website Message", "No thanks.\n\nKind regards"))
    out = poll(m)
    assert out["stop"] == 1 and out["declined"] == 0 and last_reply(m)["category"] == "stop"
    assert m.db.is_suppressed("name", "Acme Blocks Ltd") and _status(m, formed) == "dnc"


def test_reply_from_the_firms_other_domain_is_matched(m, formed):
    """Brinpat, live: we wrote to the .co.uk firm's .com twin - here the firm is acmeblocks.co.uk, the no comes from
    acmeblocks.com in a fresh email ('Hi Ray')."""
    FakeIMAP.add(SALES, inbound("Bo <bo@acmeblocks.com>", "Hi Ray", DECLINES[0]))
    out = poll(m)
    r = last_reply(m)
    assert out["declined"] == 1 and r is not None and r["firm_id"] == formed and r["category"] == "declined"
    assert _status(m, formed) == "dnc"
    assert m.db.is_suppressed("domain", "acmeblocks.co.uk") and m.db.is_suppressed("domain", "acmeblocks.com")
    assert m.db.scalar("SELECT COUNT(*) FROM events WHERE type='reply_matched' AND data LIKE '%sibling domain%'") == 1


def test_sibling_matching_is_strict(m, formed):
    assert R._sibling_firm(m, "acmeblocks.com") == formed
    assert R._sibling_firm(m, "acmeblocks.co.uk") is None          # the same domain is not a sibling
    assert R._sibling_firm(m, "gmail.com") is None and R._sibling_firm(m, "acme.com") is None
    other = m.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, is_corporate) VALUES "
                        "(?,?,?,?,?,?,?)", ("Acme Blocks London", "acmeblocks.london", "https://acmeblocks.london/",
                                            "test", "contacted", "email", 1))
    m.db.insert("INSERT INTO messages(firm_id, channel, kind, mailbox, body, status, sent_at) VALUES "
                "(?,?,?,?,?,?,datetime('now'))", (other, "email", "first", "x@constfix.co.uk", "hi", "sent"))
    assert R._sibling_firm(m, "acmeblocks.com") is None             # two candidates: never guessed
    assert R.siblings("brinpat.com", "brinpat.co.uk") and not R.siblings("abc.com", "abc.co.uk")


def test_an_unknown_domain_in_sales_is_still_left_alone(m, formed):
    FakeIMAP.add(SALES, inbound("Al <al@otherfirm.co.uk>", "Hi Ray", DECLINES[0]))
    poll(m)
    assert last_reply(m) is None or last_reply(m)["from_addr"] != "al@otherfirm.co.uk"
    assert not m.db.is_suppressed("domain", "otherfirm.co.uk")


BOOKED = ("Acme Blocks <hello@acmeblocks.co.uk>", "Valuation confirmed - Wednesday 16 December at 17:00",
          "Your valuation is booked\n\nHi Ray,\n\nHere are the details. We've attached a calendar invite so it's in your "
          "diary.\n\nAddress: 1 High Street\n\nNeed to change it? Reply to this email or reschedule your booking.")


def test_booking_confirmation_is_never_a_lead_and_ray_is_told_once(m, formed):
    raw = inbound(*BOOKED)
    assert kind_of(raw) == "autoack"
    FakeIMAP.add(SALES, raw)
    out = poll(m)
    r = last_reply(m)
    assert out["autoack"] == 1 and out["lead"] == 0 and r["category"] == "autoack"
    assert _status(m, formed) == "contacted" and not m.db.is_suppressed("domain", "acmeblocks.co.uk")
    texts = [t for t, _ in m.notifier.sent]
    assert len(texts) == 1 and "booking confirmation" in texts[0] and "cancel" in texts[0]


def test_a_person_writing_about_a_visit_is_not_a_booking_confirmation():
    raw = inbound("Jo <jo@acmeblocks.co.uk>", "Appointment confirmed",
                  "Hi Ray, the leak at flat 3 is getting worse, can you attend tomorrow? Access via the concierge.")
    assert kind_of(raw) is None                                     # a person: classified as a reply (a job)
    raw2 = inbound("Jo <jo@acmeblocks.co.uk>", "Re: Valuation confirmed", "No thanks, please cancel it.")
    assert kind_of(raw2) is None


# ---------------------------------------------------------------- Ray's own inbox (ray_sync)
def test_ray_inbox_decline_in_a_reply_stops_and_names_are_suppressed(ctx):
    ctx.db.insert("INSERT INTO firms(name, domain, website, source, status) VALUES (?,?,?,?,?)",
                  ("Oak Estates Ltd", "oakestates.co.uk", "https://oakestates.co.uk/", "test", "contacted"))
    assert ray_sync.verdict("Re: Contractor list", DECLINES[2], is_reply=True) == "declined"
    assert ray_sync.verdict("Hi Ray", DECLINES[2], is_reply=False) is None          # a fresh email: not about Ray's
    assert ray_sync.verdict("Re: x", STILL_LEADS[0], is_reply=True) is None
    ray_sync._stop(ctx.db, "jo@oakestates.co.uk", "oakestates.co.uk", "declined")
    assert ctx.db.is_suppressed("domain", "oakestates.co.uk") and ctx.db.is_suppressed("name", "Oak Estates Ltd")
    assert ctx.db.scalar("SELECT status FROM firms WHERE domain='oakestates.co.uk'") == "dnc"
    assert lead_outcomes.classify_text("Re: x", DECLINES[2], True) == "declined"
    assert lead_outcomes.KIND["declined"] == "stop"


# ---------------------------------------------------------------- stored replies, re-checked once (reclassify v2)
def _stored(m, fid, frm, subject, snippet, cat):
    return m.db.insert("INSERT INTO replies(firm_id, mailbox, rfc_message_id, from_addr, subject, snippet, category, "
                       "handled, received_at) VALUES (?,?,?,?,?,?,?,0,datetime('now'))",
                       (fid, SALES, f"<{subject[:8]}.{fid}@x>", frm, subject, snippet, cat))


def test_reclassify_v2_declines_a_stored_no_and_keeps_a_booking_out_of_rotation(m, formed):
    assert reclassify.RECLASSIFY_VERSION == "2"
    m.db.execute("UPDATE firms SET status='replied' WHERE id=?", (formed,))
    no = _stored(m, formed, "visitorsupport@acmeblocks.co.uk", "RE: Contact Us", DECLINES[1], "other")
    other = m.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, is_corporate) VALUES "
                        "(?,?,?,?,?,?,?)", ("Birch Lettings Ltd", "birchlettings.co.uk", "https://birchlettings.co.uk/",
                                            "test", "replied", "form", 1))
    booked = _stored(m, other, BOOKED[0], BOOKED[1], BOOKED[2], "other")
    res = reclassify.run(m, apply=True, use_imap=False)
    cats = {r["id"]: r["category"] for r in m.db.all("SELECT id, category FROM replies")}
    assert cats[no] == "declined"
    assert _status(m, formed) == "dnc" and m.db.is_suppressed("name", "Acme Blocks Ltd")
    assert res["changed"] >= 1 and m.notifier.sent == []            # reclassify never alerts
    # the booking: stored text alone has no mail headers, so it is left as it was (never guessed from a snippet) -
    # and whatever happens to it, the firm is never put back into rotation by a booking confirmation
    assert m.db.scalar("SELECT status FROM firms WHERE id=?", (other,)) == "replied"
    assert cats[booked] in ("other", "autoack")
