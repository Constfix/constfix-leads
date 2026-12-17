"""TIMING2 17 Dec (CALL-TEST bench on release 1755): a real barge-in heard faster without letting her echo through,
'still there?' once when the caller has only said 'Hello?', and the bridge's 'Sarah stopped speaking' at the playout
clock's end (not 0.6-1.2 s early). Fake data only (synthetic audio, no real numbers)."""
import inspect
import math
import struct

from leadbot.voice import agent, calls, consent, hearing, script

RATE = 16000
FRAME = 0.02


class Clock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t

    def at(self, t):
        self.t = t


def tone(dbfs: float, secs: float = FRAME, hz: float = 300.0) -> bytes:
    n = int(secs * RATE)
    amp = 32768.0 * 10 ** (dbfs / 20.0) * math.sqrt(2)
    return b"".join(struct.pack("<h", max(-32768, min(32767, int(amp * math.sin(2 * math.pi * hz * i / RATE)))))
                    for i in range(n))


def feed(guard, clk, dbfs, secs):
    out = []
    for _ in range(round(secs / FRAME)):
        out.append(guard.frame(tone(dbfs), RATE))
        clk.t += FRAME
    return out


def _guard(clk, conf=None):
    g = hearing.EchoGuard({}, audible=lambda now: True, clock=clk, confidence=conf)
    feed(g, clk, -52, 1.0)                               # her echo on this line measured (~-52 dBFS)
    return g


# ------------------------------------------------------------ 1. a real barge-in, faster
def test_bench_sorry_comma_can_i_stop_you_is_heard_without_waiting_for_a_second_run():
    """'Sorry,' (0.36 s) - a pause (0.28 s) - 'can I just stop you there?': the pause restarted the old count, so she
    stopped 1.06 s after they began (bench). Now: ~0.7 s, the first syllables kept for speech-to-text."""
    clk = Clock()
    g = _guard(clk)
    t0 = clk.t
    got = feed(g, clk, -24, 0.36) + feed(g, clk, -60, 0.28) + feed(g, clk, -24, 0.6)
    i = next(i for i, (_, b) in enumerate(got) if b)
    assert (i + 1) * FRAME <= 0.72                       # old rule: 0.28 + 0.36 + 0.4 = 1.04 s
    assert g.barge_ins == 1 and g.metrics()["echo_barges"][0]["rule"] == "window"
    out = got[i][0]
    assert len(out) >= int(0.6 * RATE) * 2               # 'Sorry,' and the pause and 'can' go on to the VAD
    assert clk.t - t0 > 1.2


def test_her_echo_is_never_a_barge_in_however_its_pauses_fall():
    clk = Clock()
    g = _guard(clk)
    for _ in range(8):                                   # syllables just over the threshold (-44) with pauses:
        assert not any(b for _, b in feed(g, clk, -42, 0.3))     # 0.5 s 'voiced' in 0.8 s, none of it clear
        feed(g, clk, -56, 0.2)
    for _ in range(8):                                   # short clear peaks (stressed syllables), 0.1 s in 0.3 s
        assert not any(b for _, b in feed(g, clk, -30, 0.1))
        feed(g, clk, -56, 0.2)
    assert g.barge_ins == 0


def test_a_loud_bang_or_cough_is_not_speech_when_a_speech_model_scores_the_line():
    clk = Clock()
    g = _guard(clk, conf=lambda pcm: 0.05)               # Silero: not speech
    got = feed(g, clk, -24, 0.3) + feed(g, clk, -60, 0.2) + feed(g, clk, -24, 0.3)
    assert not any(b for _, b in got)                    # clear, but no speech in it: the window rule holds back
    clk2 = Clock()
    g2 = _guard(clk2, conf=lambda pcm: 0.9)              # the same, scored as speech: a barge-in
    got = feed(g2, clk2, -24, 0.3) + feed(g2, clk2, -60, 0.2) + feed(g2, clk2, -24, 0.3)
    assert any(b for _, b in got)


def test_the_speech_scorer_buffers_frames_to_silero_windows():
    class Fake:
        def __init__(self):
            self.n = 0

        def num_frames_required(self):
            return 512

        def voice_confidence(self, buf):
            assert len(buf) == 1024
            self.n += 1
            return 0.8
    f = Fake()
    score = hearing.speech_scorer(RATE, analyzer=f)
    assert score(tone(-30)) is None                      # 320 samples: not yet a 512-sample window
    assert score(tone(-30)) == 0.8 and f.n == 1
    assert "confidence=_hearing.speech_scorer(AUDIO_RATE)" in inspect.getsource(agent.build_pipeline)


# ------------------------------------------------------------ 2. 'Hello?' is not a conversation
def _bridge(ctx, clk, llm=None):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    n = ctx.db.scalar("SELECT COUNT(*) FROM call_consent")
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES (?, 'Oak Block Management', 'ok', 0, 'landline', 1, 'x', "
                        "datetime('now'))", (f"+44207946098{n}",))
    tok = f"tok2{cid}"
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                  "VALUES (?, ?, 'sip', 'c1', 0, 'dialing', datetime('now'))", (cid, tok))
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=llm or (lambda s, u: "Ok."), clock=clk,
                         cfg={"tts_provider": "piper", "fillers": 0})
    b.media_started()
    return b


def _say(b, clk, at, secs):
    clk.at(at)
    b.audio_started()
    b.audio_out(int(secs * RATE) * 2, RATE)
    clk.at(at + 0.2)
    b.bot_stopped()                                      # Pipecat: handed over
    clk.at(at + secs)
    b.audio_stopped()                                    # the phone has played it (the Bridge's playout wait)


def test_bench_hello_then_silence_gets_still_there_once_then_the_close(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    b.session.opening()
    _say(b, clk, 1.8, 3.0)
    clk.at(5.5)
    b.heard("Hello?")                                    # a bare greeting after the opening ...
    _say(b, clk, 6.0, 3.0)                               # (the opening again, in code)
    clk.at(9.0 + b.line_delay_s + 6.1)
    assert b.tick() == (script.STILL_THERE, False)
    _say(b, clk, 15.5, 1.4)
    clk.at(16.9 + b.line_delay_s + 6.1)
    text, end = b.tick()                                 # ... is not a conversation: the close, not a second one
    assert end and script.says_bye_already(text) and b.still_there_count == 1


def test_a_greeting_before_the_opening_is_not_engagement_either(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    b.pre_open_heard = 1                                 # their 'Hello?' before she opened (answered by the opening)
    _say(b, clk, 1.8, 3.0)
    clk.at(11.1)
    assert b.tick() == (script.STILL_THERE, False)
    _say(b, clk, 11.2, 1.4)
    clk.at(18.9)
    assert b.tick()[1] is True


def test_real_words_still_allow_the_second_still_there(ctx):
    """SARAH-FLOW (lead 18 Dec): the second 'still there?' of a call only after they spoke again in between - silence
    straight after one is the close (never the same line twice running, robot #179 / #218)."""
    clk = Clock()
    b = _bridge(ctx, clk)
    b.session.opening()
    _say(b, clk, 1.8, 3.0)
    clk.at(5.5)
    b.heard("Yes, I look after the contractors.")
    assert b.session.engaged() and not b.session.engaged([{"who": "them", "text": "Hello?"}])
    _say(b, clk, 6.0, 3.0)
    clk.at(15.3)
    assert b.tick() == (script.STILL_THERE, False)
    _say(b, clk, 15.5, 1.4)
    clk.at(17.0)
    b.heard("Sorry, I'm here. We use a few firms.")     # back: the next silence may get a 'still there?' again
    _say(b, clk, 18.0, 2.0)
    clk.at(27.5)
    assert b.tick() == (script.STILL_THERE, False)


def test_hello_hello_still_there_hello_hears_who_she_is(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    s = b.session
    s.opening()
    s.hear("Hello?")
    _say(b, clk, 6.0, 3.0)
    clk.at(16.0)
    assert b.tick() == (script.STILL_THERE, False)
    assert s.hear("Hello?") == (script.OPENING_BRIEFED, False)   # never engaged: who she is, Ray's short line


# ------------------------------------------------------------ 3. 'she stopped' when the phone has played it
def test_bench_the_bridge_hears_stopped_when_the_phone_has_played_her_audio(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    clk.at(2.0)
    b.audio_started()
    b.audio_out(int(4.0 * RATE) * 2, RATE)               # 4 s of her, handed over at once
    clk.at(2.3)
    b.bot_stopped()                                      # Pipecat: 'bot stopped' 3.7 s before the phone is done
    assert b.quiet_from is None                          # no silence timer yet: she is still being heard
    assert abs(b.until_played() - 3.7) < 1e-9 and b.speaking
    clk.at(6.0)
    b.audio_stopped()
    assert b.quiet_from == 6.0 + b.line_delay_s
    b.closed()
    import json
    m = json.loads(ctx.db.one("SELECT metrics FROM voice_calls ORDER BY id DESC LIMIT 1")["metrics"])
    assert m["stopped_vs_play_end_ms"] == [0] and m["bot_stop_early_ms_median"] >= 3700


def test_the_pipeline_waits_for_the_playout_end_before_saying_she_stopped():
    src = inspect.getsource(agent.build_pipeline)
    bridge_cls = src[src.index("class Bridge"):src.index("if isinstance(frame, TranscriptionFrame)")]
    assert "bridge.bot_stopped()" in bridge_cls and "asyncio.create_task(stop_when_played())" in bridge_cls
    assert "bridge.audio_stopped()" not in bridge_cls
    wait = src[src.index("async def stop_when_played"):src.index("async def fill_gap")]
    assert "bridge.until_played()" in wait and "bridge.audio_stopped()" in wait


def test_audio_stopped_alone_still_works_where_there_is_no_playout_wait(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    clk.at(1.0)
    b.audio_started()
    clk.at(3.0)
    b.audio_stopped()                                    # tests / another transport: Pipecat's 'stopped' is the end
    assert b.quiet_from == 3.0 and not b.speaking


# ------------------------------------------------------------ 4. a barge-in keeps only the words they heard
def test_bench_heard_words_count_from_when_her_reply_was_first_heard(ctx):
    """Bench: ack clip at 11.50, the reply's audio at 12.66, cut at 16.12 - counted from Pipecat's first 'started'
    (the clip) the history kept 11 words; the caller had heard 8."""
    clk = Clock()
    b = _bridge(ctx, clk)
    got = []
    b.defer = lambda fn: fn()
    b.session.interrupted = lambda heard_upto=None, heard_words=None: got.append(heard_words)
    clk.at(11.48)
    b.audio_started()
    b.audio_out(int(0.64 * RATE) * 2, RATE, clip=True)   # 'Got it.'
    clk.at(12.66)
    b.audio_out(int(9.0 * RATE) * 2, RATE)               # the reply
    clk.at(16.12)
    b.barge_in()
    assert got == [int((16.12 - 12.66 - b.line_delay_s) * agent.HEARD_WORDS_PER_S)]   # 7, never more than 8
