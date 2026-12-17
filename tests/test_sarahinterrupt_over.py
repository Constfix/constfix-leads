"""SARAH-INTERRUPT 18 Dec, lesson 1: she yields when she has started over a caller who is still talking.

Robot calls #186-#316 (the 'talked over' fail, 17 calls where Sarah began while the caller was talking): 8 were her
close and 3 a reply begun mid-sentence (#260 3.5 s, #186 2.4 s, #241 1.4 s), and in each she talked on to the end -
she never yielded. Why: the EchoGuard gives the floor to a caller who is already talking when her audio starts (made
for her short 'Mm.' while they talk), so no barge-in can happen; and the carry-on rule (TIMING4) is off once the
close is decided, so 'I've got to go. [pause] Send your details ...' got the whole 8 s close over it. Real calls
(11,407 home-service calls, word timestamps): after a cut-off the next words come within 0.1 s 35% of the time and
the cut sentence is restarted only 2.2% of the time - people drop out and let the other finish.

Now (limits voice.yield_over_caller: 'robot' = robot calls only until the lead / Ray decide, true, false): her reply
or close, audible OVER_YIELD_S over a caller whose voice began before it and is still on, stops; their words so far
and the rest are answered as one turn (TIMING4's rejoin), so a cut close is said again, whole, after they finish.
Fake data only."""
import asyncio
import inspect

import pytest

from leadbot.voice import agent, calls, consent, loopback
from leadbot.voice import session as S

RATE = 16000


class Clock:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def switch(monkeypatch):
    """Set limits voice.yield_over_caller for the test (the live default is 'robot')."""
    real = S._vlimit

    def setter(value):
        monkeypatch.setattr(S, "_vlimit",
                            lambda ctx, key, default: value if key == "yield_over_caller" else real(ctx, key, default))
    return setter


def _bridge(ctx, clk, robot=False):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    n = ctx.db.scalar("SELECT COUNT(*) FROM call_consent")
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES (?, 'Oak Block Management', 'ok', 0, 'landline', 1, 'x', "
                        "datetime('now'))", (f"+44207946097{n}",))
    tok = (loopback.TOKEN_PREFIX if robot else "tokint") + f"{cid}"
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                  "VALUES (?, ?, 'sip', 'c1', 0, 'dialing', datetime('now'))", (cid, tok))
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=lambda s, u: "Lovely. Who looks after it?", clock=clk,
                         cfg={"tts_provider": "piper", "fillers": 0})
    b.defer = lambda fn: None
    b.media_started()
    b.mark_opened()
    b._opening_live = False                              # past the opening (its own rules: TIMING5 / SARAH-TIMING)
    return b


def _close_over_caller(b, clk):
    """Robot call #264: '... and I've got to go.' (turn over, her close decided) - they carry on 'Send your details
    ...' - the close starts 0.4 s later, while they talk."""
    clk.t = 10.0
    b.vad_started()
    clk.t = 13.0
    b.vad_stopped()
    b.turn_heard("Look, the line's breaking up and I've got to go.")
    clk.t = 13.4
    b.vad_started()                                      # they carry on (no carry-on: the close is decided)
    b.carry = None
    clk.t = 13.8
    b.audio_started()
    b.audio_out(int(8.0 * RATE) * 2, RATE)               # her close (8 s), heard from 13.95


def test_robot_call_264_the_close_over_a_caller_still_talking_stops_within_a_moment(ctx, switch):
    switch(True)
    clk = Clock()
    b = _bridge(ctx, clk)
    _close_over_caller(b, clk)
    clk.t = 14.1
    assert b.yield_over_caller() is False                # 0.15 s in: a simultaneous start, not yet
    clk.t = 13.95 + agent.OVER_YIELD_S + 0.01
    assert b.yield_over_caller() is True                 # still talking over her: she gives way
    assert b.cut and b.carry is not None and b.carry["how"] == "playing" and b.over_yields == 1
    assert b.carry_text("Send your details to the office.")[0] == "rejoin"   # one turn, answered (the close again)
    assert agent.OVER_YIELD_S <= 0.4                     # a beat, as people do (not the 8 s close)


def test_a_caller_who_has_just_finished_keeps_her_talking(ctx, switch):
    switch(True)
    clk = Clock()
    b = _bridge(ctx, clk)
    _close_over_caller(b, clk)
    clk.t = 14.0
    b.vad_stopped()                                      # their last word ended as she began
    clk.t = 14.6
    assert b.yield_over_caller() is False and not b.cut


def test_a_caller_who_starts_after_her_goes_by_the_barge_in_rules_not_this_one(ctx, switch):
    switch(True)
    clk = Clock()
    b = _bridge(ctx, clk)
    clk.t = 10.0
    b.vad_started()
    clk.t = 13.0
    b.vad_stopped()
    b.turn_heard("Yes, go on.")
    clk.t = 14.0
    b.audio_started()
    b.audio_out(int(6.0 * RATE) * 2, RATE)               # her answer, heard from 14.15
    clk.t = 16.0
    b.vad_started()                                      # a 'mm' / a barge-in: the EchoGuard and BARGE_IN_S decide
    clk.t = 16.5
    assert b.yield_over_caller() is False and not b.cut


def test_her_clips_and_backchannels_never_count_as_her_reply(ctx, switch):
    switch(True)
    clk = Clock()
    b = _bridge(ctx, clk)
    clk.t = 10.0
    b.vad_started()
    clk.t = 11.0
    b.audio_out(int(0.4 * RATE) * 2, RATE, clip=True)    # her 'Mm.' while they talk: they keep the floor, she too
    clk.t = 11.6
    assert b.yield_over_caller() is False and not b.cut


def test_robot_only_by_default_and_off_switches_it_off(ctx, switch):
    clk = Clock()
    b = _bridge(ctx, clk)                                # a real call, the live default ('robot')
    _close_over_caller(b, clk)
    clk.t = 14.5
    assert b.yield_over_caller() is False and not b.cut  # as before on real calls until the lead / Ray decide
    clk2 = Clock()
    r = _bridge(ctx, clk2, robot=True)
    _close_over_caller(r, clk2)
    clk2.t = 14.5
    assert r.yield_over_caller() is True                 # robot calls: measured first
    switch(False)
    clk3 = Clock()
    o = _bridge(ctx, clk3, robot=True)
    _close_over_caller(o, clk3)
    clk3.t = 14.5
    assert o.yield_over_caller() is False


def test_a_yield_is_counted_in_the_calls_metrics(ctx, switch):
    switch(True)
    clk = Clock()
    b = _bridge(ctx, clk)
    _close_over_caller(b, clk)
    clk.t = 14.5
    assert b.yield_over_caller()
    got = {}
    b.session.add_metrics = lambda m: got.update(m)
    b.closed()
    assert got["over_yields"] == 1 and got["barge_ins"] >= 1


def test_the_pipeline_yields_on_the_callers_speaking_frames():
    src = inspect.getsource(agent.build_pipeline)
    i = src.index("elif bridge.yield_over_caller():")
    assert "await interrupt(self, bridge)" in src[i:i + 200]
    body = inspect.getsource(agent.TurnBridge.yield_over_caller)
    assert "self.start_carry(\"playing\")" in body and "self.barge_in()" in body


def test_the_live_setting_is_robot_only():
    import yaml
    assert yaml.safe_load(open("config/limits.yaml"))["voice"]["yield_over_caller"] == "robot"
