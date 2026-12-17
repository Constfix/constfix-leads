"""SARAH-INTERRUPT 18 Dec, lesson 11 (part): a wordless sound no longer throws away her ready answer.

SARAH-TIMING's call bench: a sound with no words (a cough, a click, a breath) right after her answer was synthesized
started a VAD segment within CARRY_PENDING_S of the caller's turn, so TIMING4 took it for them carrying on and
flushed everything of hers that was queued (interrupt() at the VAD's start); the segment had no words, the answer
went on - and had to be made again: ~1.9 s more silence. With limits voice.carry_flush_on_voice on ('robot' = robot
calls + Ray's test phone) the flush waits until their voice has gone on CARRY_FLUSH_S past the VAD's start (and the
line is loud now), or until their words carry the sentence on ('rejoin'). Fake data only."""
import inspect

import pytest
import yaml

from leadbot.voice import agent, calls, consent
from leadbot.voice import session as S

RATE = 16000


class Clock:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def switch(monkeypatch):
    real = S._vlimit

    def setter(value):
        monkeypatch.setattr(S, "_vlimit", lambda ctx, key, default:
                            value if key == "carry_flush_on_voice" else real(ctx, key, default))
    return setter


def _bridge(ctx, clk):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    n = ctx.db.scalar("SELECT COUNT(*) FROM call_consent")
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES (?, 'Oak Block Management', 'ok', 0, 'landline', 1, 'x', "
                        "datetime('now'))", (f"+44207946092{n}",))
    tok = f"tokflush{cid}"
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                  "VALUES (?, ?, 'sip', 'c1', 0, 'dialing', datetime('now'))", (cid, tok))
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=lambda s, u: "Lovely.", clock=clk,
                         cfg={"tts_provider": "piper", "fillers": 0})
    b.defer = lambda fn: None
    b.media_started()
    b.mark_opened()
    b._opening_live = False
    for _ in range(40):                                  # the line's quiet floor (Ear)
        b.audio_in(-70.0)
    clk.t = 10.0
    b.vad_started()
    clk.t = 13.0
    b.vad_stopped()
    b.turn_heard("We use a couple of firms for the bigger jobs.")
    return b


def test_a_wordless_sound_after_her_answer_was_made_never_flushes_it(ctx, switch):
    switch(True)
    clk = Clock()
    b = _bridge(ctx, clk)
    clk.t = 13.6
    b.audio_in(-30.0)                                    # a cough
    b.vad_started()
    assert b.carry is not None and b.carry["how"] == "pending"
    assert b.carry_flush_now() is False                  # not at the VAD's start any more
    clk.t = 13.8
    b.vad_stopped()                                      # over in a moment
    for _ in range(10):
        clk.t += 0.05
        b.audio_in(-70.0)
        assert b.carry_flush_due() is False
    assert b.carry_settled() == "go"                     # no words came: her answer, never flushed, goes on


def test_their_voice_going_on_flushes_after_a_moment(ctx, switch):
    switch(True)
    clk = Clock()
    b = _bridge(ctx, clk)
    clk.t = 13.6
    b.audio_in(-25.0)
    b.vad_started()
    assert b.carry_flush_now() is False
    got = []
    while clk.t < 14.3:
        clk.t += 0.05
        b.audio_in(-25.0)                                # 'Send your details to the office ...'
        got.append(b.carry_flush_due())
    assert got.count(True) == 1                          # once
    first = got.index(True)
    assert abs((13.6 + (first + 1) * 0.05) - (13.6 + agent.CARRY_FLUSH_S)) <= 0.06
    assert b.carry_flushes == 1 and b.take_unflushed() is False


def test_words_that_carry_the_sentence_on_flush_it_if_the_voice_never_did(ctx, switch):
    switch(True)
    clk = Clock()
    b = _bridge(ctx, clk)
    clk.t = 13.6
    b.vad_started()
    b.carry_flush_now()
    clk.t = 13.8
    b.vad_stopped()
    assert b.carry_text("to be honest.")[0] == "rejoin"
    assert b.take_unflushed() is True and b.take_unflushed() is False


def test_switched_off_it_flushes_at_the_start_as_before(ctx, switch):
    switch(False)
    clk = Clock()
    b = _bridge(ctx, clk)
    clk.t = 13.6
    b.vad_started()
    assert b.carry is not None and b.carry_flush_now() is True


def test_the_pipeline_and_the_live_setting():
    src = inspect.getsource(agent.build_pipeline)
    assert "elif had is None and bridge.carry is not None:\n                    if bridge.carry_flush_now():" in src
    assert "elif bridge.carry_flush_due():" in src and 'if how == "rejoin" and bridge.take_unflushed():' in src
    assert yaml.safe_load(open("config/limits.yaml"))["voice"]["carry_flush_on_voice"] == "robot"
    assert 0.3 <= agent.CARRY_FLUSH_S <= 0.5


# ---------------------------------------------------------------- 'closed while they were still asking'
@pytest.fixture
def words_switch(monkeypatch):
    real = S._vlimit

    def setter(value):
        monkeypatch.setattr(S, "_vlimit", lambda ctx, key, default:
                            value if key == "carry_waits_for_words" else real(ctx, key, default))
    return setter


def _split_question(ctx, clk):
    """Robot #374: 'Sorry, what? Email where, though?' - the VAD ends a turn after 'Sorry,' and the rest starts 0.4 s
    later; whisper takes ~2.6 s to give the rest's words back (#369's median: 2637 ms)."""
    b = _bridge(ctx, clk)                                # her line, then their 'Sorry,' (13.0 s)
    clk.t = 13.4
    b.vad_started()                                      # 'what? Email where, though?'
    clk.t = 15.0
    b.vad_stopped()
    return b


def _held_for(b, clk):
    import asyncio
    t0 = clk.t

    async def tick(s):
        clk.t += s
    asyncio.run(b.hold_for_carry(sleep=tick))
    return round(clk.t - t0, 2)


def test_robot_374_her_answer_to_sorry_waits_for_the_rest_of_their_words(ctx, words_switch):
    words_switch(True)
    clk = Clock()
    b = _split_question(ctx, clk)
    waited = _held_for(b, clk)
    assert waited >= agent.CARRY_WORDS_S - 0.06          # words due at ~17.6 s: she is still waiting for them
    assert b.carry is not None                           # ... and the carry is alive when they come:
    assert b.carry_text("what? Email where, though?")[0] == "rejoin"   # one turn: 'Sorry, what? Email where, though?'


def test_before_her_answer_went_out_after_2_s_and_the_rest_came_too_late(ctx, words_switch):
    words_switch(False)
    clk = Clock()
    b = _split_question(ctx, clk)
    assert _held_for(b, clk) <= agent.CARRY_RELEASE_S + 0.06
    clk.t += 1.2                                         # the words at ~17.6 s
    assert b.carry_text("what? Email where, though?")[0] == "turn"     # forgotten: answered as a turn of its own


def test_the_word_wait_is_bounded_and_robot_only():
    assert agent.CARRY_RELEASE_S < agent.CARRY_WORDS_S <= 4.0
    assert yaml.safe_load(open("config/limits.yaml"))["voice"]["carry_waits_for_words"] == "robot"
