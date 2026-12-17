"""SARAH-INTERRUPT 18 Dec, lesson 4: after a stop that was no turn, she picks up her line.

A barge-in has to be decided in ~0.4 s, before any words are known. Real calls (11,407 home-service calls): a lone
'okay' / 'yes' / 'yeah' lasts 0.68 s (median, p90 0.86 s) - 94% of them longer than 0.35 s; offline EchoGuard bench:
a real-length 'okay' stops her 0.38-0.48 s in. Live (robot calls, voice-agent log 17 Dec 20:18): a background voice
stopped her and its words were then dropped as 'someone in the background (barge-in True)'. What she did next: if the
words were dropped (noise, background, echo), nothing - she stayed silent until 'Hello? You still there?' 6 s later;
if they were a lone 'Okay.', the model wrote a new reply to it. A person picks up where they were. Now (limits
voice.resume_after_false_stop: 'robot' | true | false) she says the rest of her cut line from the start of the
sentence it was cut in - her own words, whole sentences, so Ray's fixed lines stay word for word. Not the opening
(TIMING5's short re-open), not twice for one line, and not for a 'yeah' when the cut fell in her last sentence (it may
answer it). Fake data only."""
import inspect

import pytest
import yaml

from leadbot.voice import agent, calls, consent, loopback
from leadbot.voice import session as S


class Clock:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


PITCH = ("Okay, so we take on the day-to-day repairs for blocks, leaks, damp and doors. "
         "We're happy to be a backup on your list. Who looks after contractors there?")


@pytest.fixture
def switch(monkeypatch):
    real = S._vlimit

    def setter(value):
        monkeypatch.setattr(S, "_vlimit", lambda ctx, key, default:
                            value if key == "resume_after_false_stop" else real(ctx, key, default))
    return setter


def _bridge(ctx, clk, robot=False):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    n = ctx.db.scalar("SELECT COUNT(*) FROM call_consent")
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES (?, 'Oak Block Management', 'ok', 0, 'landline', 1, 'x', "
                        "datetime('now'))", (f"+44207946098{n}",))
    tok = (loopback.TOKEN_PREFIX if robot else "tokres") + f"{cid}"
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                  "VALUES (?, ?, 'sip', 'c1', 0, 'dialing', datetime('now'))", (cid, tok))
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=lambda s, u: "Lovely. Who looks after it?", clock=clk,
                         cfg={"tts_provider": "piper", "fillers": 0})
    b.defer = lambda fn: fn()
    b.media_started()
    b.mark_opened()
    return b


def _cut_pitch(b, clk, heard_s=2.0):
    """Her pitch, cut by a barge-in heard_s after the caller began hearing it; then the barged segment ends."""
    s = b.session
    s.opening()
    s.hear("Yeah, go on.")
    s._say("ai", PITCH)
    clk.t = 20.0
    b.audio_started()
    b.audio_out(int(12.0 * 16000) * 2, 16000)            # heard from 20.15
    clk.t = 20.15 + heard_s
    b.barge_in()                                         # the EchoGuard: something loud, kept up 0.4 s
    b.vad_started()                                      # its replayed start reaches the VAD
    clk.t += 0.5
    b.vad_stopped()


def test_a_sound_that_was_no_turn_and_she_picks_up_her_line(ctx, switch):
    switch(True)
    clk = Clock()
    b = _bridge(ctx, clk)
    _cut_pitch(b, clk)                                   # 2 s in: ~4 words heard, in the first sentence
    assert b.session.transcript[-1]["heard_upto"].split()[0] == "Okay,"
    rest = b.resume_after_false_stop("We'll step.", dropped=True)     # dropped as noise / background
    assert rest == PITCH                                 # from the start of the sentence it was cut in
    last = b.session.transcript[-1]
    assert last["who"] == "ai" and last["note"].startswith("said again") and b.resumes == 1
    assert b.session.resume_cut() is None                # never twice for one line


def test_a_lone_okay_mid_pitch_and_she_carries_on_from_the_cut_sentence(ctx, switch):
    switch(True)
    clk = Clock()
    b = _bridge(ctx, clk)
    _cut_pitch(b, clk, heard_s=6.0)                      # ~14 words heard: cut in the second sentence
    rest = b.resume_after_false_stop("Okay.", dropped=False)
    assert rest == "We're happy to be a backup on your list. Who looks after contractors there?"
    assert [t["who"] for t in b.session.transcript[-2:]] == ["them", "ai"]
    assert b.session.transcript[-2]["note"] == "a backchannel - not a turn"


def test_a_yeah_in_her_last_sentence_is_an_ordinary_turn_and_real_words_are_never_resumed(ctx, switch):
    switch(True)
    clk = Clock()
    b = _bridge(ctx, clk)
    _cut_pitch(b, clk, heard_s=10.0)                     # cut in 'Who looks after contractors there?'
    assert b.resume_after_false_stop("Yeah.", dropped=False) is None   # may answer her question: a turn
    clk2 = Clock()
    b2 = _bridge(ctx, clk2)
    _cut_pitch(b2, clk2)
    assert b2.resume_after_false_stop("Sorry, who is this?", dropped=False) is None   # words for her: a turn


def test_only_after_a_barge_in_and_never_for_the_opening(ctx, switch):
    switch(True)
    clk = Clock()
    b = _bridge(ctx, clk)
    b.session.opening()
    b.session.interrupted(heard_words=1)                 # the opening cut: TIMING5's short re-open, not this
    clk.t = 5.0
    b.barge_in()
    b.vad_started()
    clk.t = 5.5
    b.vad_stopped()
    assert b.resume_after_false_stop("", dropped=True) is None
    clk2 = Clock()
    b2 = _bridge(ctx, clk2)
    b2.session.opening()
    b2.session.hear("Yeah, go on.")
    b2.session._say("ai", PITCH)
    clk2.t = 30.0
    b2.vad_started()                                     # an ordinary segment (no barge-in), its words dropped
    clk2.t = 30.5
    b2.vad_stopped()
    assert b2.resume_after_false_stop("", dropped=True) is None


def test_a_cut_close_is_said_again_whole_and_counts_as_the_close(ctx, switch):
    switch(True)
    clk = Clock()
    b = _bridge(ctx, clk)
    s = b.session
    s.opening()
    s.hear("Yeah, go on.")
    s._close()                                           # the close (as on 'not interested' / a goodbye)
    assert s._closing()
    close = s.transcript[-1]["text"]
    clk.t = 20.0
    b.audio_started()
    b.audio_out(int(8.0 * 16000) * 2, 16000)
    clk.t = 21.0
    b.barge_in()
    b.vad_started()
    clk.t = 21.5
    b.vad_stopped()
    assert s.transcript[-1]["note"] == "interrupted close"
    rest = b.resume_after_false_stop("", dropped=True)
    assert rest and close.startswith(rest.split(".")[0]) and "if you'd rather we didn't call again" in rest
    assert s._closing()                                  # the hang-up after silence follows as for any close


def test_robot_only_by_default(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    _cut_pitch(b, clk)
    assert b.resume_after_false_stop("", dropped=True) is None       # a real call: as before
    clk2 = Clock()
    r = _bridge(ctx, clk2, robot=True)
    _cut_pitch(r, clk2)
    assert r.resume_after_false_stop("", dropped=True) == PITCH


def test_the_pipeline_picks_up_after_a_dropped_or_backchannel_segment():
    src = inspect.getsource(agent.build_pipeline)
    assert "bridge.resume_after_false_stop, frame.text,\n                                                          True)" \
        in src
    assert "bridge.resume_after_false_stop, frame.text, False)" in src
    assert yaml.safe_load(open("config/limits.yaml"))["voice"]["resume_after_false_stop"] == "robot"


def test_the_robot_scorer_does_not_call_a_picked_up_line_a_repeat():
    from leadbot.voice.loopback_score import repeated
    cut = {"who": "ai", "text": PITCH, "note": "interrupted", "heard_upto": "Okay, so we"}
    again = {"who": "ai", "text": PITCH, "note": "said again: what cut her off was not a turn"}
    assert repeated([cut, again]) == []                  # once, after a cut: what a person does
    assert repeated([dict(again, note=""), again]) != []  # twice running, not cut: still a repeat
