"""LEAD 18 Dec (Ray's test call #26, 23:45 UTC): twice a barge-in stopped Sarah and no words ever came of it - a
sound too short to become a segment, or one the speech-to-text gave nothing for - so she stayed silent 5-6 s until
Ray said 'You cut out.' / 'Why are you stopping?'. The word-based resume (SARAH-INTERRUPT lesson 4) only runs when
words come back. Now the ticker (stall_resume_due) picks her cut line up STALL_RESUME_S after the sound (or
STALL_STT_WAIT_S after its segment) when nothing came of it. Same switch: voice.resume_after_false_stop. Fake data."""
import pytest

from leadbot.voice import agent, calls, consent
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


def _bridge(ctx, clk):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    n = ctx.db.scalar("SELECT COUNT(*) FROM call_consent")
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES (?, 'Oak Block Management', 'ok', 0, 'landline', 1, 'x', "
                        "datetime('now'))", (f"+44207946097{n}",))
    tok = f"tokstall{cid}"
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                  "VALUES (?, ?, 'sip', 'c1', 0, 'dialing', datetime('now'))", (cid, tok))
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=lambda s, u: "Lovely. Who looks after it?", clock=clk,
                         cfg={"tts_provider": "piper", "fillers": 0})
    b.defer = lambda fn: fn()
    b.media_started()
    b.mark_opened()
    return b


def _cut_pitch(b, clk, segment=False):
    """Her pitch, cut 2 s in by a loud sound; with segment=True the VAD made a segment of it (words to come)."""
    s = b.session
    s.opening()
    s.hear("Yeah, go on.")
    s._say("ai", PITCH)
    b._opening_live = False                              # (their 'Yeah, go on.' was a turn: the opening is over)
    clk.t = 20.0
    b.audio_started()
    b.audio_out(int(12.0 * 16000) * 2, 16000)
    clk.t = 22.15
    b.loud_at = clk.t
    b.barge_in()
    b.flushed(True)
    if segment:
        b.vad_started()
        clk.t += 0.5
        b.vad_stopped()


def test_ray_26_a_cut_no_words_came_of_she_picks_up_her_line(ctx, switch):
    switch(True)
    clk = Clock()
    b = _bridge(ctx, clk)
    _cut_pitch(b, clk)
    assert b.stall is not None
    clk.t = 22.15 + agent.STALL_RESUME_S - 0.05
    assert b.stall_resume_due() is None                  # a breath's wait: their words may be starting
    clk.t = 22.15 + agent.STALL_RESUME_S + 0.05
    rest = b.stall_resume_due()
    assert rest == PITCH and b.stall is None and b.stall_resumes == 1
    assert b.session.transcript[-1]["note"].startswith("said again")
    assert b.stall_resume_due() is None                  # once


def test_a_segment_waits_for_its_words_first(ctx, switch):
    switch(True)
    clk = Clock()
    b = _bridge(ctx, clk)
    _cut_pitch(b, clk, segment=True)
    end = clk.t
    clk.t = end + agent.STALL_STT_WAIT_S - 0.1
    assert b.stall_resume_due() is None
    clk.t = end + agent.STALL_STT_WAIT_S + 0.05
    assert b.stall_resume_due() == PITCH


def test_their_words_came_so_it_is_their_turn_not_a_resume(ctx, switch):
    switch(True)
    clk = Clock()
    b = _bridge(ctx, clk)
    _cut_pitch(b, clk, segment=True)
    b.transcripts += 1                                   # a TranscriptionFrame arrived: the usual paths answer it
    clk.t += 5.0
    assert b.stall_resume_due() is None and b.stall is None


def test_never_while_the_caller_is_talking(ctx, switch):
    switch(True)
    clk = Clock()
    b = _bridge(ctx, clk)
    _cut_pitch(b, clk)
    b.caller_talking = True
    clk.t += 3.0
    assert b.stall_resume_due() is None and b.stall is not None


def test_switch_off_stays_as_before(ctx, switch):
    switch(False)
    clk = Clock()
    b = _bridge(ctx, clk)
    _cut_pitch(b, clk)
    clk.t += 3.0
    assert b.stall_resume_due() is None and b.stall is None


def test_the_cut_opening_is_left_to_the_reopen(ctx, switch):
    switch(True)
    clk = Clock()
    b = _bridge(ctx, clk)
    b._opening_live = True
    b.session.opening()
    b.audio_started()
    clk.t = 3.0
    b.barge_in()
    assert b.reopen is not None and b.stall is None
