"""SARAH-INTERRUPT 18 Dec, lesson 10 (Teacher's #4, 'let them say hello first'): an opening nobody heard is said as
it was - not 'Hi, sorry, ...'.

Robot calls #275, #280, #282, #287, #294, #298, #299, #306 (8 of the Teacher's 20 're-opens', read in full): the
robot said 'Hello, Oakfield.' / 'Hello, block management.' with a pause after 'Hello,'; her opening was queued in the
pause and withdrawn before any of it reached them (SARAH-TIMING: the opening is never lost), so the first thing they
heard was 'Hi, sorry, it's Sarah from ConstFix.' - an apology for nothing, and no question; in 6 of 8 the busy robot
then said it was busy. With limits voice.fresh_opening_if_unheard on ('robot' = robot calls + Ray's test phone) her
own opening is said instead; one they heard part of ('Hi, it's' - Ray's #20 / #23) still gets the short re-open.
No new wording: both lines are the ones she already says. Fake data only."""
import re

import pytest
import yaml

from leadbot.voice import calls, consent, script
from leadbot.voice import session as S
from leadbot.voice.session import CallSession


@pytest.fixture
def switch(monkeypatch):
    real = S._vlimit

    def setter(value):
        monkeypatch.setattr(S, "_vlimit", lambda ctx, key, default:
                            value if key == "fresh_opening_if_unheard" else real(ctx, key, default))
    return setter


def _session(ctx, briefed=True):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    n = ctx.db.scalar("SELECT COUNT(*) FROM call_consent")
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES (?, 'Oakfield Block Management', 'ok', 0, 'landline', ?, 'x', "
                        "datetime('now'))", (f"+44207946091{n}", 1 if briefed else 0))
    call_id = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                            "(?, ?, 'sip', 0, 'dialing', datetime('now'))", (cid, f"tokfresh{cid}"))
    return CallSession(ctx, call_id, llm=lambda s, u: pytest.fail("the model was not expected here"))


def test_robot_275_an_opening_nobody_heard_is_said_as_it_was(ctx, switch):
    switch(True)
    s = _session(ctx)
    opening = s.opening()
    s.interrupted(heard_words=0)                         # withdrawn in the pause after 'Hello,'
    reply, end = s.hear("Hello, Oakfield.")
    assert reply == opening and not reply.startswith("Hi, sorry") and not end
    assert s.transcript[-1]["note"].startswith("opening said again")    # BRAIN6's once-a-call guard still applies


def test_ray_20_part_of_it_heard_still_gets_the_short_reopen(ctx, switch):
    switch(True)
    s = _session(ctx)
    s.opening()
    s.interrupted(heard_words=2)                         # 'Hi, it's' reached him
    assert s.hear("Hello?")[0] == script.REOPEN_SHORT


def test_before_and_switched_off_the_apology_came_first(ctx, switch):
    switch(False)
    s = _session(ctx)
    s.opening()
    s.interrupted(heard_words=0)
    assert s.hear("Hello, Oakfield.")[0] == script.REOPEN_SHORT


def test_a_firm_not_briefed_hears_its_whole_assistant_opening_either_way(ctx, switch):
    switch(True)
    s = _session(ctx, briefed=False)
    opening = s.opening()
    s.interrupted(heard_words=0)
    reply = s.hear("Hello, Oakfield.")[0]
    assert reply == opening and re.search(r"(?i)assistant|\bAI\b", reply)     # what she is, up front


def test_the_live_setting_is_robot_only():
    assert yaml.safe_load(open("config/limits.yaml"))["voice"]["fresh_opening_if_unheard"] == "robot"
