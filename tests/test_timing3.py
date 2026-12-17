"""TIMING3 17 Dec (CALL-TEST bench on int-r14): (1) 'waits' - one caller sentence split by the VAD into two segments
0.17 s apart became two turns ('on.' got its own reply); (2) a caller ~8 dB over a loud echo could never barge in -
the expected-echo detector (her own outgoing audio at the measured echo delay vs the line). Fake data only."""
import asyncio
import inspect
import math
import random
import struct

from leadbot.voice import agent, calls, consent, hearing

RATE = 16000
FRAME = 0.02


class Clock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t

    def at(self, t):
        self.t = t


def tone(dbfs: float, secs: float = FRAME, hz: float = 300.0, phase: int = 0) -> bytes:
    n = int(secs * RATE)
    if dbfs <= -90:
        return b"\x00\x00" * n
    amp = 32768.0 * 10 ** (dbfs / 20.0) * math.sqrt(2)
    return b"".join(struct.pack("<h", max(-32768, min(32767, int(amp * math.sin(2 * math.pi * hz * (i + phase) / RATE)))))
                    for i in range(n))


def speech_levels(secs: float, seed: int = 3, loud: float = -20.0) -> list[float]:
    """20 ms levels of speech-like audio: syllables of random length and level, random pauses (no period, so the
    echo's delay has one answer)."""
    rng = random.Random(seed)
    out = []
    while len(out) * FRAME < secs:
        out += [loud + rng.uniform(-8, 4)] * rng.randint(4, 12)      # a syllable, 80-240 ms
        out += [-70.0] * rng.randint(1, 8)                            # a gap, 20-160 ms
    return out[: int(secs / FRAME)]


def line_frames(levels, lag_s=0.2, gain_db=-10.0, noise=-60.0, tail_db_s=None):
    """Her levels as echo on the line: delayed, attenuated, + noise; tail_db_s: each frame rings on, decaying."""
    lag = round(lag_s / FRAME)
    out = [noise] * len(levels)
    ring = -96.0
    for i in range(len(levels)):
        src = levels[i - lag] + gain_db if i >= lag else -96.0
        if tail_db_s:
            ring = max(src, ring - tail_db_s * FRAME)
            src = ring
        out[i] = 10 * math.log10(10 ** (src / 10) + 10 ** (noise / 10))
    return out


def _model_and_guard(levels, line, caller=None, clk=None):
    """Feed her audio (as Playout would, from t=0) and the line (frame by frame) through EchoModel + EchoGuard.
    caller: {frame index: caller level} added on top of the line. Returns (guard, model, barge frame or None)."""
    clk = clk or Clock()
    m = hearing.EchoModel(clock=clk)
    ref = b"".join(tone(x, phase=i) for i, x in enumerate(levels))
    m.add_ref(0.0, ref, RATE)
    g = hearing.EchoGuard({}, audible=lambda now: True, clock=clk, model=m)
    barge = None
    for i, lv in enumerate(line):
        clk.at(i * FRAME)
        x = lv
        if caller and i in caller:
            x = 10 * math.log10(10 ** (lv / 10) + 10 ** (caller[i] / 10))
        _, b = g.frame(tone(x, hz=440.0, phase=i), RATE)
        if b and barge is None:
            barge = i
            g.barged = False                             # keep listening (a second barge-in would show too)
    return g, m, barge


# ------------------------------------------------------------ 2. the expected echo
def test_the_echo_model_measures_delay_and_gain_on_the_call():
    levels = speech_levels(8.0)
    line = line_frames(levels, lag_s=0.24, gain_db=-12.0)
    g, m, barge = _model_and_guard(levels, line)
    assert barge is None
    assert abs(m.lag - 0.24) <= 0.021 and abs(m.gain - (-12.0)) < 1.5 and m.corr >= hearing.REF_MIN_CORR
    assert {"echo_lag_ms", "echo_gain_db", "echo_corr"} <= set(g.metrics())
    runs, i = [], 100                                    # her longest pause after the model is measured
    while i < len(levels):
        j = i
        while j < len(levels) and levels[j] <= -69:
            j += 1
        if j > i:
            runs.append((j - i, i, j))
        i = j + 1
    _, a, b = max(runs)
    lag = round(m.lag / FRAME)
    in_pause = m.expected((b - 1 + lag) * FRAME)          # the end of her pause, as it reaches the line
    in_word = m.expected((a - 2 + lag) * FRAME)           # her last syllable before it
    assert in_word - in_pause >= 6                       # in her pauses the line should carry much less echo


def test_bench_a_caller_8_db_over_a_loud_echo_now_barges_in():
    levels = speech_levels(9.0, loud=-20.0)
    line = line_frames(levels, lag_s=0.15, gain_db=-10.0, noise=-55.0)       # her echo at ~-30 dBFS
    start = int(5.0 / FRAME)
    rng = random.Random(9)
    caller = {start + k: -22.0 + rng.uniform(-4, 3) for k in range(int(1.2 / FRAME)) if k % 9 not in (7, 8)}
    g, _, barge = _model_and_guard(levels, line, caller)
    assert barge is not None and (barge - start) * FRAME <= 1.0
    assert g.metrics()["echo_barges"][0]["rule"] in ("expected_echo", "window", "run")
    # the old rules alone (no model) on the same line: never
    clk = Clock()
    old = hearing.EchoGuard({}, audible=lambda now: True, clock=clk)
    hits = []
    for i, lv in enumerate(line):
        clk.at(i * FRAME)
        x = 10 * math.log10(10 ** (lv / 10) + 10 ** (caller[i] / 10)) if i in caller else lv
        hits.append(old.frame(tone(x, hz=440.0, phase=i), RATE)[1])
    assert not any(hits)


def test_her_echo_never_barges_in_however_loud_or_ringing():
    levels = speech_levels(10.0, seed=5)
    for gain, tail in ((-3.0, None), (-6.0, 40.0), (-10.0, 60.0)):          # loud echo; a ringing room
        g, _, barge = _model_and_guard(levels, line_frames(levels, lag_s=0.15, gain_db=gain, noise=-55.0,
                                                           tail_db_s=tail))
        assert barge is None and g.barge_ins == 0, (gain, tail)


def test_a_flush_forgets_audio_that_never_played():
    m = hearing.EchoModel()
    m.add_ref(10.0, tone(-20, 2.0), RATE)
    assert m.rt[-1] > 11.9
    m.flushed(10.5)
    assert m.rt[-1] <= 10.5


def test_the_agent_hands_her_audio_to_the_echo_model():
    src = inspect.getsource(agent.build_pipeline)
    assert "bridge.echo_model = _hearing.EchoModel(" in src and "model=bridge.echo_model" in src
    assert "pcm=getattr(frame, \"audio\", None)" in src[src.index("class Playout"):]
    b = agent.TurnBridge.__new__(agent.TurnBridge)
    b.echo_model, b.media_on, b.clock = hearing.EchoModel(), True, (lambda: 5.0)
    b.audio_out(len(tone(-20, 1.0)), RATE, pcm=tone(-20, 1.0))
    assert len(b.echo_model.rt) == 50 and b.echo_model.rt[0] == 5.0
    b.flushed(True)                                      # a barge-in's FLUSH_MEDIA: the rest never played
    assert len(b.echo_model.rt) == 1


# ------------------------------------------------------------ 1. one sentence, split by the VAD
def _bridge(ctx, clk):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    n = ctx.db.scalar("SELECT COUNT(*) FROM call_consent")
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES (?, 'Oak Block Management', 'ok', 0, 'landline', 1, 'x', "
                        "datetime('now'))", (f"+44207946097{n}",))
    tok = f"tok3{cid}"
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                  "VALUES (?, ?, 'sip', 'c1', 0, 'dialing', datetime('now'))", (cid, tok))
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=lambda s, u: "Ok.", clock=clk,
                         cfg={"tts_provider": "piper", "fillers": 0})
    b.defer = lambda fn: None
    b.media_started()
    return b


def _segment(b, clk, start, end):
    clk.at(start)
    b.vad_started()
    clk.at(end)
    b.vad_stopped()


def test_bench_waits_the_second_piece_of_a_split_sentence_is_no_new_turn(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    _segment(b, clk, 7.98, 10.70)                        # 'Yes, I look after the contractors here. Go-'
    _segment(b, clk, 10.87, 11.39)                       # '-on.' (0.17 s later)
    clk.at(12.23)
    assert not b.split_repeat("Yes, I look after the contractors here. Go on.")
    b.turn_heard("Yes, I look after the contractors here. Go on.")
    clk.at(13.09)
    assert b.split_repeat("on.") and b.split_dropped == 1
    assert b.split_repeat("Go on.")                      # however speech-to-text cut it
    b.closed()
    import json
    m = json.loads(ctx.db.one("SELECT metrics FROM voice_calls ORDER BY id DESC LIMIT 1")["metrics"])
    assert m["split_dropped"] == 2


def test_new_words_or_a_real_pause_are_a_turn_of_their_own(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    _segment(b, clk, 1.0, 3.0)
    _segment(b, clk, 3.2, 4.0)
    b.turn_heard("Yes, I look after the contractors here.")
    assert not b.split_repeat("And the cleaning too.")   # new words: their turn
    _segment(b, clk, 6.0, 7.0)                           # 2 s later: a new sentence, even if the same words
    assert not b.split_repeat("here.")


def test_a_reply_never_starts_while_the_caller_talks_again_and_waits_not_at_all_otherwise(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)

    async def tick(s):
        clk.t += s
        if clk.t >= 0.4:
            b.caller_talking = False                     # they stop after 0.4 s

    b.caller_talking = False
    assert asyncio.run(b.hold_for_caller(sleep=tick)) == 0.0       # quiet: no added latency at all
    b.caller_talking = True
    waited = asyncio.run(b.hold_for_caller(sleep=tick))
    assert 0.35 <= waited <= 0.5 and b.held_for_caller_ms == [round(waited * 1000)]
    b.caller_talking = True
    clk.t = 0.0

    async def never(s):
        clk.t += s
    assert asyncio.run(b.hold_for_caller(sleep=never)) >= agent.HOLD_FOR_CALLER_S - 0.06   # bounded


def test_the_pipeline_drops_split_repeats_and_holds_the_first_words():
    src = inspect.getsource(agent.build_pipeline)
    assert src.index("bridge.screen_words(frame.text)") < src.index("bridge.split_repeat(frame.text)") < \
        src.index("bridge.carry_text(frame.text)") < src.index("bridge.turn_heard(text)")
    say = src[src.index("async def say(text):"):src.index("await speak_turn(")]
    assert "await bridge.hold_for_caller()" in say and say.index("hold_for_caller") < say.index("answer_chunk")
