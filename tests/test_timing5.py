"""TIMING5 17 Dec (Ray's live calls 13 and 14): he said 'Hello?' over the opening - she stopped (the opening's note
'interrupted') but his words never became a turn, so she waited 6.4 s for 'Hello? You still there?' before saying
who she was. Now the cut opening is said again, short, as soon as his voice ends; and after a barge-in nothing of the
cut reply is ever said afterwards. Fake data only."""
import asyncio
import inspect

from leadbot.voice import agent, calls, consent, script

RATE = 16000


class Clock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


def _bridge(ctx, clk, briefed=1):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    n = ctx.db.scalar("SELECT COUNT(*) FROM call_consent")
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES (?, 'Oak Block Management', 'ok', 0, 'landline', ?, 'x', "
                        "datetime('now'))", (f"+44207946095{n}", briefed))
    tok = f"tok5{cid}"
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                  "VALUES (?, ?, 'sip', 'c1', 0, 'dialing', datetime('now'))", (cid, tok))
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=lambda s, u: "Lovely.", clock=clk,
                         cfg={"tts_provider": "piper", "fillers": 0})
    b.defer = lambda fn: None
    b.media_started()
    return b


def _open_and_cut(b, clk, cut_at=2.9):
    clk.t = 1.75
    b.mark_opened()
    first, _ = b.first_words()
    b.audio_started()
    b.audio_out(int(4.4 * RATE) * 2, RATE)               # the opening, 4.4 s
    clk.t = cut_at
    b.barge_in()                                         # 'Hello?' over it: the EchoGuard stops her
    b.flushed(True)
    return first


# ------------------------------------------------------------ the cut opening, said again
def test_calls_13_14_no_turn_came_of_their_hello_she_reopens_right_after_it(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    _open_and_cut(b, clk)
    assert b.reopen is not None
    b.loud_at = 3.3                                      # their voice ended (the line, Ear)
    clk.t = 3.3 + agent.REOPEN_AFTER_S - 0.05
    assert b.reopen_due() is None
    b.quiet_from = 0.0                                   # (as if the silence timer had started at the cut)
    assert b.still_there() is None                       # never 'still there?' while the cut opening is pending
    clk.t = 3.3 + agent.REOPEN_AFTER_S + 0.01
    assert b.reopen_due() == script.REOPEN_SHORT and b.reopen is None and b.reopens == 1    # BRAIN6: short
    last = b.session.transcript[-1]
    assert last["who"] == "ai" and last["note"] == "opening said again (the caller greeted over it)"


def test_a_segment_whose_words_never_came_waits_for_them_first(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    _open_and_cut(b, clk)
    clk.t = 3.0
    b.vad_started()
    clk.t = 3.5
    b.vad_stopped()                                      # speech-to-text drops it ('you' - noise)
    clk.t = 3.5 + agent.REOPEN_STT_WAIT_S - 0.1
    assert b.reopen_due() is None                        # their words may still come
    clk.t = 3.5 + agent.REOPEN_STT_WAIT_S + 0.01
    assert b.reopen_due() == script.REOPEN_SHORT                       # BRAIN6: the short re-open


def test_their_words_answer_it_first_and_nothing_is_said_twice(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    _open_and_cut(b, clk)
    clk.t = 3.0
    b.vad_started()
    clk.t = 3.5
    b.vad_stopped()
    clk.t = 4.3
    b.turn_heard("Hello?")                               # VOICE-A answers it with the opening again
    clk.t = 9.0
    assert b.reopen_due() is None and b.reopen is None


def test_a_firm_not_briefed_hears_its_assistant_opening(ctx):
    clk = Clock()
    b = _bridge(ctx, clk, briefed=0)
    first = _open_and_cut(b, clk)
    b.loud_at = 3.2
    clk.t = 5.0
    said = b.reopen_due()
    assert said == first and "virtual assistant" in said


def test_a_barge_in_over_a_later_reply_is_no_reopen(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    b.mark_opened()
    b.first_words()
    clk.t = 6.0
    b.vad_started()
    clk.t = 7.0
    b.vad_stopped()
    b.turn_heard("Yes, go on.")                          # a turn of theirs: the opening is over
    clk.t = 10.0
    b.audio_started()
    b.audio_out(int(5 * RATE) * 2, RATE)
    clk.t = 11.0
    b.barge_in()
    assert b.reopen is None


def test_the_ticker_says_it_and_still_there_waits():
    run = inspect.getsource(agent._run)
    tick = run[run.index("async def ticker"):]
    assert tick.index("bridge.reopen_due") < tick.index("bridge.backchannel_due()")
    assert "getattr(self, \"reopen\", None) is not None" in inspect.getsource(agent.TurnBridge.still_there)


# ------------------------------------------------------------ the barge-in's start reaches the VAD frame by frame
def test_a_replayed_barge_in_start_goes_to_the_vad_as_line_sized_frames():
    audio = bytes(range(256)) * 25                       # 6400 bytes = 0.2 s
    pieces = agent.replay_frames(audio, 640)
    assert len(pieces) == 10 and all(len(p) == 640 for p in pieces) and b"".join(pieces) == audio
    assert agent.replay_frames(audio + b"\x01\x02", 640)[-1] == b"\x01\x02"
    src = inspect.getsource(agent.build_pipeline)
    guard = src[src.index("class EchoGuard(FrameProcessor)"):src.index("class Meter(FrameProcessor)")]
    assert "replay_frames(out, len(pcm))" in guard and "for piece in pieces[:-1]:" in guard


# ------------------------------------------------------------ after a barge-in: never the cut reply's leftovers
def test_after_a_barge_in_none_of_the_cut_reply_is_said_and_a_cut_close_is_not_hung_up_on():
    src = inspect.getsource(agent.build_pipeline)
    say = src[src.index("async def say(text):"):src.index("await speak_turn(")]
    assert say.index("if bridge.cut:                       # TIMING5") < say.index("bridge.answer_chunk(chunk)")
    assert "if not bridge.cut:                   # TIMING5" in src and "await speak_turn(q, say, finish," in src


def test_a_barge_in_leaves_no_sentence_owed_to_say_again_on_flash():
    class Base:
        def __init__(self, *a, **kw):
            self.interrupted = []

        async def on_audio_context_interrupted(self, context_id):
            self.interrupted.append(context_id)

    D = agent.dialogue_watchdog(Base, stall_s=0.01)
    d = D()
    d._lb_wait = {"c1": (1.0, "I'm calling to see whether ConstFix could go on your list."),
                  "c2": (1.1, "We do repairs and maintenance.")}
    asyncio.run(d.on_audio_context_interrupted("c1"))
    assert d._lb_wait == {} and d.interrupted == ["c1"]
