"""BLOCKB 16 Dec (live 14:17 UTC): a site's copy of the form WE filled in was read as the firm asking us to stop -
AJ Estate Agent (#4019, 'The message was sent successfully.') and Yasmeen Residential (#4046, a WPForms
notification) were marked DNC and suppressed, because the copy repeats our own opt-out line ("just reply no thanks").
- on arrival such a copy is an automatic acknowledgement (the same rule source_score.automated uses): never a stop;
- our own opt-out sentence echoed back never reads as their 'no thanks' (their own words still stop at once);
- the stops already stored from a form copy are cleared with a reversible mark (nothing deleted) that the gate honours;
  a real stop is never touched, a later real suppression is in force again, and the clearing can be undone."""
import json

import pytest

from leadbot.checker import rules, send_gate
from leadbot.facts import SAFE_OPT_OUT
from leadbot.finder.source_score import automated
from leadbot.outreach_mail import replies as R
from tests.test_autoack import FORM_BODY, formed, kind_of, last_reply, poll  # noqa: F401  (fixtures)
from tests.test_checker_gate import gctx, mk  # noqa: F401  (fixture)
from tests.test_mail import SALES, FakeIMAP, inbound, m  # noqa: F401  (fixture)

# the form wording's opt-out without an apostrophe (facts.SAFE_OPT_OUT: firewalls block "you'd"); not a quote marker
OURS = FORM_BODY + "\n\n" + SAFE_OPT_OUT + "\n\nKind regards,\nRay"
AJ_COPY = ("AJ Estate Agent <joe@acmeblocks.co.uk>", "The message was sent successfully.",
           "The message was sent successfully.\n\n" + OURS)
WPFORMS = ("Acme Blocks <website@acmeblocks.co.uk>", "Acme Blocks: Get In Touch",
           "WPForms\n @media(prefers-color-scheme: light){.header-wrapper.dark-mode{display:none !important}}\n"
           "Name\nRay\nEmail\nsales@constfix.co.uk\nComment or Message\n" + OURS)


def _status(db, fid):
    return db.scalar("SELECT status FROM firms WHERE id=?", (fid,))


# ---------------------------------------------------------------- on arrival
def test_form_copies_are_automatic_acknowledgements(m, formed):
    for frm, subj, body in (AJ_COPY, WPFORMS):
        assert kind_of(inbound(frm, subj, body)) == "autoack", subj
        FakeIMAP.add(SALES, inbound(frm, subj, body))
    out = poll(m)
    assert out["stop"] == 0 and out["autoack"] == 2
    assert last_reply(m)["category"] == "autoack"
    assert _status(m.db, formed) == "contacted"
    assert not m.db.is_suppressed("domain", "acmeblocks.co.uk")
    assert not m.db.is_suppressed("email", "joe@acmeblocks.co.uk")
    assert m.db.scalar("SELECT COUNT(*) FROM suppression WHERE source='reply'") == 0


def test_our_own_opt_out_line_echoed_back_is_not_their_stop(m, formed):
    """A copy with no form-system wording at all: still not a stop (our sentence is taken out before the check)."""
    flat = " ".join(OURS.split())                                   # a form field flattens our message
    FakeIMAP.add(SALES, inbound("Acme Blocks <office@acmeblocks.co.uk>", "Contact us",
                                "Name: Ray\nPhone: 020 3290 8568\nMessage: " + flat))
    out = poll(m)
    assert out["stop"] == 0
    assert last_reply(m)["category"] != "stop"
    assert _status(m.db, formed) != "dnc" and not m.db.is_suppressed("domain", "acmeblocks.co.uk")


def test_a_real_no_thanks_still_stops_even_next_to_our_echo(m, formed):
    FakeIMAP.add(SALES, inbound("Jo <jo@acmeblocks.co.uk>", "Contact us",
                                "No thanks, we have our own contractors.\n\nYour message: " + OURS))
    out = poll(m)
    assert out["stop"] == 1 and last_reply(m)["category"] == "stop"
    assert _status(m.db, formed) == "dnc" and m.db.is_suppressed("domain", "acmeblocks.co.uk")


def test_a_real_reply_saying_remove_us_still_stops(m, formed):
    FakeIMAP.add(SALES, inbound("Jo <jo@acmeblocks.co.uk>", "Re: Contractor list", "Please remove us from your list."))
    assert poll(m)["stop"] == 1
    assert m.db.is_suppressed("email", "jo@acmeblocks.co.uk")


def test_source_score_and_replies_use_the_same_rule():
    for frm, subj, body in (AJ_COPY, WPFORMS):
        assert R.form_copy(subj, body)
        assert automated({"from_addr": frm, "subject": subj, "snippet": body[:500]})
    assert not R.form_copy("Re: The message was sent successfully.", "No thanks")      # a person's reply to it


# ---------------------------------------------------------------- review B1: a real opt-out always wins
@pytest.mark.parametrize("subj,body,cat", [
    ("Your enquiry", "Thanks - your enquiry was submitted to our office, but we're not interested, please remove us.",
     "stop"),
    ("Contact form", "Your message has been sent to us three times now. Stop or I report you to the ICO.", "complaint"),
    ("New form entry", "WPForms\nPlease remove us from your list.\n\nMessage: " + OURS, "stop"),
    ("The message was sent successfully.", "Unsubscribe us. " + OURS, "stop"),
    ("Website enquiry", "The message was sent successfully. This is spam.\n" + OURS, "complaint"),
])
def test_a_fresh_email_opt_out_is_never_read_as_a_form_copy(m, formed, subj, body, cat):
    raw = inbound("Jo <jo@acmeblocks.co.uk>", subj, body)
    assert kind_of(raw) is None                                    # a person: classified, never 'autoack'
    assert not R.form_copy(subj, body)
    FakeIMAP.add(SALES, raw)
    poll(m)
    assert last_reply(m)["category"] == cat
    assert _status(m.db, formed) == "dnc" and m.db.is_suppressed("domain", "acmeblocks.co.uk")


def test_a_form_copy_needs_our_message_quoted_too():
    assert not R.form_copy("The message was sent successfully.", "The message was sent successfully.")
    assert R.form_marker("The message was sent successfully.", "The message was sent successfully.")


# ---------------------------------------------------------------- the stops already stored (AJ #4019, Yasmeen #4046)
def _allow(monkeypatch, pairs):
    """The clean-up's hand-checked list (live {49: 4046, 50: 4019}) for this test database's ids."""
    monkeypatch.setattr(R, "CLEAR_ALLOWLIST", dict(pairs))


def test_the_live_allowlist_is_exactly_the_two_checked_replies():
    assert R.CLEAR_ALLOWLIST == {49: 4046, 50: 4019}


def _old_stop(db, fid, frm, subj, body):
    """What the old code did with a form copy: a 'stop' reply row + _dnc (suppression source 'reply', firm 'dnc')."""
    class Ctx:
        pass
    c = Ctx()
    c.db = db
    rid = db.insert("INSERT INTO replies(firm_id, mailbox, from_addr, subject, snippet, category, handled, received_at)"
                    " VALUES (?,?,?,?,?,?,1,'2026-12-16 14:17:53')", (fid, SALES, frm, subj, body[:500], "stop"))
    R._dnc(c, fid, [frm], "asked us to stop")
    return rid


def test_stored_form_copy_stops_are_cleared_with_a_mark_and_the_gate_passes(gctx, monkeypatch):
    db = gctx.db
    aj = mk(gctx, "AJ Estate Agent Ltd", "ajestateltd.com", email="joe@ajestateltd.com")
    ys = mk(gctx, "Yasmeen Residential", "yasmeenresidential.com")
    real = mk(gctx, "Longbow Property Limited", "longbowproperty.london")
    r_aj = _old_stop(db, aj, "joe@ajestateltd.com", "The message was sent successfully.",
                     "The message was sent successfully. ")
    r_ys = _old_stop(db, ys, "website@yasmeenresidential.com", "Yasmeen Residential: Get In Touch",
                     "WPForms \n @media(prefers-color-scheme: light){.header-wrapper.dark-mode{display:none}}")
    r_real = _old_stop(db, real, "accounts@longbowproperty.london", "Re: Contractor list", "No thanks.")
    _allow(monkeypatch, {r_aj: aj, r_ys: ys, r_real: real})       # even listed, a real stop is never cleared
    total = db.scalar("SELECT COUNT(*) FROM suppression")
    assert not send_gate(gctx, aj, "email")[0] and not send_gate(gctx, ys, "email")[0]

    preview = R.clear_misclassified_form_copies(gctx, apply=False)
    assert [i["reply_id"] for i in preview] == [r_aj, r_ys]
    assert db.scalar("SELECT COUNT(*) FROM suppression WHERE cleared IS NOT NULL") == 0      # dry run changes nothing

    done = R.clear_misclassified_form_copies(gctx)
    assert {i["reply_id"] for i in done} == {r_aj, r_ys}
    assert sorted(done[0]["suppression"]) == ["domain:ajestateltd.com", "email:joe@ajestateltd.com",
                                              "name:aj estate agent ltd"]
    assert db.scalar("SELECT COUNT(*) FROM suppression") == total                            # nothing deleted
    marks = db.all("SELECT value, cleared FROM suppression WHERE cleared IS NOT NULL")
    assert len(marks) == 6 and all(r["cleared"].startswith("cleared: misclassified form copy (reply #") for r in marks)
    for fid, dom, name in ((aj, "ajestateltd.com", "AJ Estate Agent Ltd"),
                           (ys, "yasmeenresidential.com", "Yasmeen Residential")):
        assert not db.is_suppressed("domain", dom) and rules.suppressed_name(db, name) is None
        assert _status(db, fid) == "verified"                     # nothing of ours was sent in this test
        ok, why = send_gate(gctx, fid, "email")
        assert ok, why
    assert not db.is_suppressed("email", "joe@ajestateltd.com")
    assert db.scalar("SELECT category FROM replies WHERE id=?", (r_aj,)) == "autoack"
    assert db.scalar("SELECT COUNT(*) FROM events WHERE type='stop_cleared'") == 2

    # the real stop is untouched
    assert db.scalar("SELECT category FROM replies WHERE id=?", (r_real,)) == "stop"
    assert _status(db, real) == "dnc" and db.is_suppressed("domain", "longbowproperty.london")
    assert not send_gate(gctx, real, "email")[0]

    assert R.clear_misclassified_form_copies(gctx) == []          # once per reply


def test_a_later_real_suppression_is_in_force_again_and_undo_puts_it_all_back(gctx, monkeypatch):
    db = gctx.db
    aj = mk(gctx, "AJ Estate Agent Ltd", "ajestateltd.com", email="joe@ajestateltd.com")
    rid = _old_stop(db, aj, "joe@ajestateltd.com", "The message was sent successfully.", "The message was sent "
                    "successfully.")
    _allow(monkeypatch, {rid: aj})
    R.clear_misclassified_form_copies(gctx)
    db.suppress("domain", "ajestateltd.com", "asked us to stop", "reply")         # they really do ask, later
    assert db.is_suppressed("domain", "ajestateltd.com")
    assert db.scalar("SELECT cleared FROM suppression WHERE kind='domain' AND value='ajestateltd.com'") is None

    assert R.undo_cleared(gctx, rid)
    assert db.scalar("SELECT category FROM replies WHERE id=?", (rid,)) == "stop"
    assert _status(db, aj) == "dnc"
    assert db.is_suppressed("name", "AJ Estate Agent Ltd") and db.is_suppressed("email", "joe@ajestateltd.com")
    assert json.loads(json.dumps(db.kv_get(f"stop_cleared:{rid}"))) == "undone"
    assert R.clear_misclassified_form_copies(gctx) == []          # an undone clearing is not redone
    assert not R.undo_cleared(gctx, rid)


def test_a_form_copy_stop_is_left_alone_when_the_firm_also_really_asked(gctx, monkeypatch):
    db = gctx.db
    aj = mk(gctx, "AJ Estate Agent Ltd", "ajestateltd.com", email="joe@ajestateltd.com")
    rid = _old_stop(db, aj, "joe@ajestateltd.com", "The message was sent successfully.",
                    "The message was sent successfully.")
    _old_stop(db, aj, "joe@ajestateltd.com", "Re: Contractor list", "Please take us off your list.")
    _allow(monkeypatch, {rid: aj})
    assert R.clear_misclassified_form_copies(gctx) == []
    assert _status(db, aj) == "dnc" and db.is_suppressed("domain", "ajestateltd.com")


def test_lists_put_a_cleared_value_back_in_force(gctx, tmp_path, monkeypatch):
    """Ray's exclusion lists always apply: a value on them that had been cleared is in force again at the next start."""
    from leadbot.importer import sync_exclusions
    db = gctx.db
    aj = mk(gctx, "AJ Estate Agent Ltd", "ajestateltd.com", email="joe@ajestateltd.com")
    rid = _old_stop(db, aj, "joe@ajestateltd.com", "The message was sent successfully.",
                    "The message was sent successfully.")
    _allow(monkeypatch, {rid: aj})
    R.clear_misclassified_form_copies(gctx)
    assert not db.is_suppressed("domain", "ajestateltd.com")
    (tmp_path / "exclude_domains.json").write_text(json.dumps(["ajestateltd.com"]))
    sync_exclusions(db, tmp_path)
    assert db.is_suppressed("domain", "ajestateltd.com")


def test_polling_clears_them_once(m, formed, monkeypatch):
    rid = _old_stop(m.db, formed, "website@acmeblocks.co.uk", "Acme Blocks: Get In Touch", "WPForms \n Name Ray")
    _allow(monkeypatch, {rid: formed})
    poll(m)
    assert m.db.scalar("SELECT category FROM replies WHERE id=?", (rid,)) == "autoack"
    assert _status(m.db, formed) == "contacted"                  # our form did reach them
    assert not m.db.is_suppressed("domain", "acmeblocks.co.uk")


def test_stored_stops_outside_the_list_are_never_cleared(gctx):
    """No general re-read: a form-looking stop that is not on the hand-checked list stays exactly as it is."""
    db = gctx.db
    fid = mk(gctx, "Brookfield Estates Ltd", "brookfieldestates.co.uk", email="office@brookfieldestates.co.uk")
    rid = _old_stop(db, fid, "office@brookfieldestates.co.uk", "Your enquiry was submitted",
                    "Your enquiry was submitted to our office, but please remove us.")
    assert R.clear_misclassified_form_copies(gctx) == []
    assert db.scalar("SELECT category FROM replies WHERE id=?", (rid,)) == "stop"
    assert _status(db, fid) == "dnc" and db.is_suppressed("domain", "brookfieldestates.co.uk")


def test_firm_stays_dnc_while_another_suppression_names_it(gctx, monkeypatch):
    db = gctx.db
    aj = mk(gctx, "AJ Estate Agent Ltd", "ajestateltd.com", email="joe@ajestateltd.com")
    rid = _old_stop(db, aj, "joe@ajestateltd.com", "The message was sent successfully.",
                    "The message was sent successfully.")
    db.suppress("domain", "ajestateltd.com.uk", "x", "telegram")                 # another value: no effect
    db.execute("INSERT INTO suppression(kind, value, reason, source) VALUES ('email','joe@ajestateltd.com','stop',"
               "'telegram') ON CONFLICT(kind, value) DO UPDATE SET source='telegram'")
    _allow(monkeypatch, {rid: aj})
    done = R.clear_misclassified_form_copies(gctx)
    assert done and done[0]["other_suppression"] == 1
    assert _status(db, aj) == "dnc" and db.is_suppressed("email", "joe@ajestateltd.com")
