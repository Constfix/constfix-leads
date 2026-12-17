"""EMAILFIX 17 Dec - robot calls #90, #97, #103, #114 (after release 2020): she read back the wrong address
('maintenance at alkfieldbox dot co dot uk'), the caller corrected it ('No, blocks - B, L, O, C, K, S. Oakfield
blocks.' - heard as 'No blocks below, oh, CKS. Oakfield Box.' / 'No Box B L O C K S. Hopefield blocks.'), and she kept
the wrong one. #109 had no correction line (the robot said yes to the wrong read-back): a mishearing, HEARING-10's.
The 'them' lines below are what she heard on those calls. Fake data only."""
import pytest

from leadbot.voice import calls, consent, handoff, script
from leadbot.voice.session import CallSession


def _session(ctx):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES ('+442079460991', 'Oakfield Blocks Ltd', 'ok', 1, 'test', 1, 'x', "
                        "datetime('now'))")
    call_id = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                            "(?, 'tokE', 'sip', 1, 'dialing', datetime('now'))", (cid,))
    s = CallSession(ctx, call_id, llm=lambda *a: pytest.fail("the address is handled in code"))
    s.opening()
    return s


def _row(ctx, s):
    return ctx.db.one("SELECT email_given, email_confirmed_at FROM voice_calls WHERE id=?", (s.call_id,))


@pytest.mark.parametrize("heard, first, correction, part", [
    # robot #90 / #97 / #103
    ("Send your details to maintenance at alkfieldbox.co.uk", "maintenance@alkfieldbox.co.uk",
     "No blocks below, oh, CKS. Oakfield Box.", "So that's oakfield blocks. Is that right?"),
    # robot #114
    ("Send your details to maintenance at Oakfieldbox.co.uk.", "maintenance@oakfieldbox.co.uk",
     "No Box B L O C K S. Hopefield blocks.", "So that's blocks, B, L, O, C, K, S. Is that right?"),
])
def test_a_corrected_read_back_replaces_the_address(ctx, heard, first, correction, part):
    s = _session(ctx)
    reply, _ = s.hear(heard)
    assert reply.startswith("So that's maintenance, at,") and _row(ctx, s)["email_given"] == first
    reply, end = s.hear(correction)
    assert (reply, end) == (part, False)                  # only the corrected part, once
    row = _row(ctx, s)
    assert row["email_given"] == "maintenance@oakfieldblocks.co.uk" and row["email_confirmed_at"] is None
    reply, _ = s.hear("Yes, that's right.")
    assert reply.startswith(script.EMAIL_THANKS)
    row = _row(ctx, s)
    assert row["email_given"] == "maintenance@oakfieldblocks.co.uk" and row["email_confirmed_at"]


def test_a_bare_no_asks_again_and_unconfirms(ctx):
    s = _session(ctx)
    s.hear("Send it to maintenance at oakfieldbox dot co dot uk")
    assert s.hear("No.") == (script.EMAIL_UNCLEAR, False)
    assert _row(ctx, s)["email_confirmed_at"] is None


def test_a_yes_confirms_without_changing_anything(ctx):
    s = _session(ctx)
    s.hear("Send it to maintenance at oakfieldblocks dot co dot uk")
    s.hear("Yes, that's right.")
    row = _row(ctx, s)
    assert row["email_given"] == "maintenance@oakfieldblocks.co.uk" and row["email_confirmed_at"]


def test_the_hand_off_never_passes_an_unconfirmed_address(ctx):
    s = _session(ctx)
    s.hear("Send it to maintenance at alkfieldbox dot co dot uk")
    s.hung_up()                                           # robot #109-like: no yes to the read-back
    call = ctx.db.one("SELECT * FROM voice_calls WHERE id=?", (s.call_id,))
    verdict = handoff.email_verdict(ctx, call, None)
    assert "NOT CONFIRMED" in verdict and "OK to send" not in verdict


@pytest.mark.parametrize("old, said, new", [
    ("maintenance@alkfieldbox.co.uk", "No blocks below, oh, CKS. Oakfield Box.", "maintenance@oakfieldblocks.co.uk"),
    ("maintenance@oakfieldbox.co.uk", "No Box B L O C K S. Hopefield blocks.", "maintenance@oakfieldblocks.co.uk"),
    ("contractors@harbourestate.co.uk", "No, estates, with an S.", "contractors@harbourestates.co.uk"),
    ("jane.smith@oakblock.co.uk", "No, it's smyth.", "jane.smyth@oakblock.co.uk"),
])
def test_correct_email(old, said, new):
    assert script.correct_email(old, said)[0] == new


@pytest.mark.parametrize("old, said", [("maintenance@oakfieldblocks.co.uk", "No."),
                                       ("maintenance@oakfieldblocks.co.uk", "Yes, that's right."),
                                       ("maintenance@oakfieldbox.co.uk", "No, it's wrong.")])
def test_nothing_to_apply(old, said):
    assert script.correct_email(old, said)[0] is None
