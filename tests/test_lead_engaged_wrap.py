"""LEAD 18 Dec (Ray's test call #25): an interested caller at the turn cap is asked for their email, not hung up on."""
from leadbot.voice import session as session_mod
from tests.test_sarahobjections import PITCHED, _session


def _at_cap(ctx, robot=True):
    s = _session(ctx, "x", history=PITCHED + [("them", "Wow. Amazing. Talk more about it"),
                                              ("ai", "Our operatives are all DBS checked. Which bit would you like?")],
                 robot=robot)
    s.turns = s.max_turns + 1
    return s


def test_interested_at_the_cap_gets_their_email_ask_not_the_goodbye(ctx):
    s = _at_cap(ctx)
    said, end = s.hear("Everything.")
    assert said == session_mod.ENGAGED_WRAP and not end and "bye" not in said.lower()
    said2, _ = s.hear("Mm, not sure.")                   # the next turn at the cap: the close, as before
    assert "take you off our list" in said2


def test_a_firm_still_gets_the_close_at_the_cap(ctx):
    s = _at_cap(ctx, robot=False)
    said, _ = s.hear("Everything.")
    assert said != session_mod.ENGAGED_WRAP


def test_not_interested_at_the_cap_still_gets_the_close(ctx):
    s = _at_cap(ctx)
    said, _ = s.hear("Okay.")
    assert said != session_mod.ENGAGED_WRAP
