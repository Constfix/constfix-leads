"""PHANTOM 17 Dec (Ray's call 9: 'sarah keeps talking and dont even listen', 'i didnt even say anything'). While Sarah's
audio was still playing at the phone, her own voice coming back down the line and line noise were transcribed ('Okay.',
'and up.', 'I feel you're perfect.') and answered as turns. The EchoGuard silences the caller's line while she is
audible unless it is a real barge-in; screen() drops echo / phantom words; the counts go into the call's metrics.
Fake data only (synthetic audio, no real numbers)."""
import inspect
import math
import struct

from leadbot.voice import agent, calls, consent, hearing

RATE = 16000
FRAME = 0.02                                             # 20 ms frames, as Asterisk sends them


class Clock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


def tone(dbfs: float, secs: float = FRAME, hz: float = 300.0) -> bytes:
    """A sine at an RMS level in dBFS (speech stand-in)."""
    n = int(secs * RATE)
    amp = 32768.0 * 10 ** (dbfs / 20.0) * math.sqrt(2)
    return b"".join(struct.pack("<h", max(-32768, min(32767, int(amp * math.sin(2 * math.pi * hz * i / RATE)))))
                    for i in range(n))


def feed(guard, clk, dbfs, secs):
    """secs of 20 ms frames at dbfs; returns [(out, barge)]."""
    out = []
    for _ in range(int(round(secs / FRAME))):
        out.append(guard.frame(tone(dbfs), RATE))
        clk.t += FRAME
    return out


# ---------------------------------------------------------------- 1) the echo guard (before the VAD)
def test_her_echo_never_reaches_the_vad_while_she_is_audible():
    clk = Clock()
    g = hearing.EchoGuard({}, audible=lambda now: now < 5.0, clock=clk)
    got = feed(g, clk, -45, 2.0)                         # her echo on the line, as on call 9 (p95 -35.7 overall)
    assert all(o == b"\x00" * len(tone(-45)) for o, _ in got) and not any(b for _, b in got)
    assert g.guarded_s > 1.9 and g.barge_ins == 0
    m = g.metrics()
    assert m["echo_guarded_s"] >= 1.9 and -46 < m["echo_dbfs_p50"] < -44     # the next call shows her echo's level
    clk.t = 5.1
    pcm = tone(-45)
    assert g.frame(pcm, RATE) == (pcm, False)            # she has finished (+ echo tail): the line is open again


def test_short_loud_echo_peaks_are_not_a_barge_in():
    clk = Clock()
    g = hearing.EchoGuard({}, audible=lambda now: True, clock=clk)
    feed(g, clk, -50, 1.0)                               # her echo measured (~-50 dBFS)
    for _ in range(6):                                   # peaks of 0.1 s every 0.3 s (stressed syllables)
        assert not any(b for _, b in feed(g, clk, -38, 0.1))
        feed(g, clk, -52, 0.2)
    assert g.barge_ins == 0


def test_loud_echo_bursts_are_counted_as_proof():
    clk = Clock()
    g = hearing.EchoGuard({}, audible=lambda now: True, clock=clk)
    feed(g, clk, -62, 1.0)                               # the line under her: quiet
    for _ in range(3):                                   # 0.3 s of her loud echo, then a pause between phrases
        feed(g, clk, -38, 0.3)
        feed(g, clk, -62, 0.3)
    feed(g, clk, -50, 0.1)                               # too short to be taken for speech
    assert g.barge_ins == 0 and g.metrics()["echo_bursts"] == 3


def test_a_real_barge_in_stops_her_and_keeps_the_first_words():
    clk = Clock()
    g = hearing.EchoGuard({}, audible=lambda now: True, clock=clk)
    feed(g, clk, -52, 1.0)                               # her echo measured
    got = feed(g, clk, -30, 0.6)                         # the caller talks over her, clearly louder, kept up
    barges = [i for i, (_, b) in enumerate(got) if b]
    assert len(barges) == 1 and g.barge_ins == 1
    out = got[barges[0]][0]
    assert len(out) >= 0.35 * RATE * 2                   # their first syllables replayed, not lost
    assert all(o != b"\x00" * len(o) for o, _ in got[barges[0] + 1:])   # then the line stays open while she stops


def test_a_loud_echo_from_her_first_word_never_cuts_her_off():
    clk = Clock()
    g = hearing.EchoGuard({}, audible=lambda now: True, clock=clk)
    got = feed(g, clk, -30, 1.5)                         # loud from her first word, continuous: her echo on a loud line
    assert not any(b for _, b in got) and g.barge_ins == 0
    assert g.echo_dbfs() is not None and g.threshold() >= -30 + 8 - 0.5     # measured: it is her echo's level now
    got = feed(g, clk, -30, 1.0)
    assert not any(b for _, b in got)                    # the same level stays echo
    got = feed(g, clk, -12, 0.6)                         # the caller, far louder than her echo, kept up
    assert any(b for _, b in got) and g.metrics()["echo_barges"][0]["dbfs"] > -13


def test_the_caller_keeps_the_floor_under_her_backchannel():
    clk = Clock()
    talking = [True]
    g = hearing.EchoGuard({}, audible=lambda now: True, caller_talking=lambda: talking[0], clock=clk)
    pcm = tone(-40)
    assert g.frame(pcm, RATE) == (pcm, False)            # her 'Mm.' started while they talked: they go on
    talking[0] = False
    assert g.frame(pcm, RATE)[0] == b"\x00" * len(pcm)   # they stopped: her echo is guarded from here


def test_their_reply_starting_as_her_echo_ends_is_not_cut():
    clk = Clock()
    g = hearing.EchoGuard({}, audible=lambda now: now < 1.3, clock=clk)
    feed(g, clk, -55, 1.2)
    feed(g, clk, -30, 0.1)                               # they start just before her echo tail ends
    clk.t = 1.31
    out, barge = g.frame(tone(-30), RATE)
    assert not barge and len(out) > len(tone(-30))       # the start of their words goes on with the next frame


def test_the_gate_can_be_switched_off():
    clk = Clock()
    g = hearing.EchoGuard(hearing.echo_settings({"echo_gate": "false"}), audible=lambda now: True, clock=clk)
    pcm = tone(-45)
    assert g.frame(pcm, RATE) == (pcm, False)


def test_echo_settings_are_clamped():
    s = hearing.echo_settings({"barge_margin_db": 99, "barge_in_s": "x", "min_speech_dbfs": -200})
    assert s["barge_margin_db"] == 30.0 and s["barge_in_s"] == hearing.ECHO_DEFAULTS["barge_in_s"]
    assert s["min_speech_dbfs"] == -80.0 and s["echo_gate"] is True


# ---------------------------------------------------------------- 2) each segment's numbers
def test_the_segment_meter_measures_voiced_time_and_level():
    clk = Clock(10.0)
    m = hearing.SegmentMeter({}, clock=clk)
    for _ in range(10):
        m.audio(tone(-70), RATE)                         # the idle line
    for _ in range(10):
        m.audio(tone(-36), RATE)                         # speech the VAD needed before it said 'started'
        clk.t += FRAME
    m.started(0.2)
    for _ in range(20):
        m.audio(tone(-36), RATE)
        clk.t += FRAME
    for _ in range(15):
        m.audio(tone(-70), RATE)
        clk.t += FRAME
    got = m.stopped()
    assert abs(got["voiced_s"] - 0.6) < 0.03 and -37 < got["p90_dbfs"] < -35
    assert abs(got["dur_s"] - 0.9) < 0.05 and m.stopped() is None


# ---------------------------------------------------------------- 3) what is never a turn (call 9's lines)
SAID = ["Hi again, it's Sarah from ConstFix. Have you got two minutes?",
        "Brilliant, thanks. I'm calling to see whether ConstFix could go on your approved contractors list, for "
        "repairs and maintenance. Is that something you handle?",
        "Yeah, sorry, I should've been clearer. So basically, we do the day-to-day repairs and maintenance, leaks, "
        "doors, that sort of thing, and we'd like to be on your approved list for when you need someone."]
QUIET = {"dur_s": 0.9, "voiced_s": 0.5, "p90_dbfs": -52.0}
LOUD = {"dur_s": 1.2, "voiced_s": 0.9, "p90_dbfs": -34.0}


def test_words_heard_over_her_without_a_barge_in_are_echo():
    for text in ("Okay.", "So what am I talking about?", "I feel you're perfect."):
        assert hearing.screen(text, LOUD, over_sarah=True, said=SAID)["verdict"] == "echo", text


def test_her_own_words_coming_back_are_echo_even_as_a_barge_in():
    got = hearing.screen("I'm calling to see whether ConstFix could go on your approved contractors list", LOUD,
                         over_sarah=False, barge=True, since_sarah_s=0.0, said=SAID)
    assert got["verdict"] == "echo" and got["similarity"] >= 0.9


def test_the_echo_check_is_cheap_enough_for_the_audio_loop():
    import time
    long = "So what am I talking about, I was asking you what it is that you lot actually do for the blocks and flats"
    t = time.perf_counter()
    for _ in range(5):
        hearing.echo_similarity(long, SAID * 3)
    assert (time.perf_counter() - t) / 5 < 0.03


def test_whisper_inventions_from_a_quiet_short_segment_are_dropped():
    for text in ("and up.", "Thank you.", "you", "Bye."):
        assert hearing.screen(text, QUIET, since_sarah_s=5.0, said=SAID)["verdict"] == "phantom", text
    assert hearing.screen("Thank you.", LOUD, since_sarah_s=5.0, said=SAID)["verdict"] is None   # a real one counts


def test_a_segment_under_the_speech_floor_is_not_a_turn():
    seg = {"dur_s": 0.6, "voiced_s": 0.05, "p90_dbfs": -60.0}
    assert hearing.screen("Yes please.", seg, since_sarah_s=4.0, said=SAID)["verdict"] == "phantom"


def test_real_answers_still_count():
    for text in ("Yes, we do, send it over.", "Who is this?", "Approved list?", "No thanks.", "Okay.",
                 "Yeah, we've got an approved list already", "Repairs and maintenance? Yes, that's me."):
        got = hearing.screen(text, LOUD, since_sarah_s=0.8, said=SAID)
        assert got["verdict"] is None, (text, got)
    assert hearing.screen("Yeah go on", LOUD, over_sarah=False, barge=True, since_sarah_s=0.0,
                          said=SAID)["verdict"] is None


def test_an_opt_out_said_over_her_is_never_dropped():
    from leadbot.voice import script

    def urgent(t):
        return script.wants_out(t) or script.asks_if_human(t)
    for text in ("Take me off your list please", "Are you a robot?"):
        assert hearing.screen(text, LOUD, over_sarah=True, said=SAID, urgent=urgent)["verdict"] is None, text
    # ... unless it is her own close coming back
    close = ["If you'd rather we didn't call again, just say and we'll take you off our list. Goodbye."]
    assert hearing.screen("we'll take you off our list", LOUD, over_sarah=True, said=close,
                          urgent=urgent)["verdict"] == "echo"


# ---------------------------------------------------------------- 4) the bridge: call 9 replayed with a fake clock
def _bridge(ctx, clk):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES ('+442079460997', 'Ray (test phone)', 'ok', 1, 'test', 0, 'x', "
                        "datetime('now'))")
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                  "VALUES (?, 'tokP', 'sip', 'c1', 1, 'dialing', datetime('now'))", (cid,))
    b = agent.TurnBridge(ctx, "tokP", amd="HUMAN", llm=lambda s, u: "Ok.", clock=clk,
                         cfg={"tts_provider": "piper", "fillers": 0})
    b.defer = lambda fn: None
    b.media_started()
    return b


def test_call9_echo_while_her_reply_plays_is_never_answered(ctx):
    clk = Clock(9.5)
    b = _bridge(ctx, clk)
    b.audio_started()                                    # Pipecat: her reply starts ...
    b.audio_out(int(5.3 * RATE) * 2, RATE)               # ... 5.3 s of audio handed over at once
    b.note_said(SAID[0])
    clk.t = 9.7
    b.audio_stopped()                                    # Pipecat: 'stopped' 0.2 s later - she is still playing
    clk.t = 10.0
    assert b.vad_started() is False                      # 'Okay.' at 10.2 s on call 9: only a possible barge-in
    clk.t = 10.25
    b.segment_measured({"dur_s": 0.45, "voiced_s": 0.3, "p90_dbfs": -44.0})
    b.vad_stopped()
    turns = b.session.turns
    assert b.screen_words("Okay.") == "echo"
    assert b.session.turns == turns and b.echo_dropped == 1     # nothing went to the model
    clk.t = 16.0                                         # she has finished (+ line delay + echo tail)
    assert not b.sarah_audible()
    b.vad_started()
    clk.t = 17.0
    b.segment_measured({"dur_s": 1.0, "voiced_s": 0.7, "p90_dbfs": -36.0})
    b.vad_stopped()
    assert b.screen_words("Yes, go on then.") is None    # a real answer is a turn
    m = agent.call_hearing(b)
    assert m["echo_dropped"] == 1 and m["phantom_dropped"] == 0
    segs = m["hearing_segments"]
    assert [s["verdict"] for s in segs] == ["echo", "turn"] and segs[0]["over_sarah"] is True
    assert "Okay" not in str(segs) and "go on" not in str(segs)  # numbers only, never words


def test_a_dropped_segment_keeps_the_silence_clock_running(ctx):
    clk = Clock(20.0)
    b = _bridge(ctx, clk)
    b.vad_started()
    clk.t = 20.5
    b.segment_measured({"dur_s": 0.5, "voiced_s": 0.02, "p90_dbfs": -66.0})
    b.vad_stopped()
    assert b.quiet_from is None
    assert b.screen_words("you") == "phantom" and b.phantom_dropped == 1
    assert b.quiet_from == 20.5                          # line noise is no answer: 'still there?' can still come


def test_an_echo_guard_barge_in_counts_and_makes_a_turn(ctx):
    clk = Clock(30.0)
    b = _bridge(ctx, clk)
    b.audio_started()
    b.audio_out(int(6 * RATE) * 2, RATE)
    clk.t = 31.0
    b.barge_in()                                         # the EchoGuard heard them talk over her
    assert b.cut and b.q["barge_ins"] == 1 and not b.sarah_audible()
    clk.t = 31.2
    assert b.vad_started() is False and b.q["barge_ins"] == 1    # not counted twice, not 'over her'
    clk.t = 32.0
    b.segment_measured(LOUD)
    b.vad_stopped()
    assert b.screen_words("Sorry, who did you say you were?") is None


# ---------------------------------------------------------------- 5) the pipeline and the VAD's floor
def test_the_pipeline_guards_the_line_before_the_vad_and_screens_words_first():
    pipe = inspect.getsource(agent.build_pipeline)
    assert "transport.input(), Ear(), EchoGuard(), *vad_and_gate, stt, bp" in pipe
    assert "gate_proc + [Meter()]" in pipe
    assert pipe.index("bridge.screen_words(frame.text)") < pipe.index("if bridge.machine:")
    assert "bridge.barge_in()\n                    await interrupt(self, bridge)" in pipe
    assert "bridge.note_said(chunk)" in pipe and "bridge.note_said(phrase)" in pipe
    assert "h.get(\"echo_dropped\"" in inspect.getsource(agent.call_hearing)


def test_the_vad_has_a_real_loudness_floor():
    g = agent.vad_gate({})
    assert g["min_volume"] == 0.5                        # -60 LUFS: 0.3 was -80 LUFS, under BS.1770's own -70 gate
    assert -110 + 100 * g["min_volume"] > -70
    lines = " ".join(agent._hearing_report({}))
    assert "-60 LUFS" in lines and "echo guard on" in lines


def test_scribe_turns_come_only_from_committed_words():
    src = inspect.getsource(hearing.make_stt)
    assert "isinstance(frame, tf_cls)" in src                               # partials pass by, never a turn
    assert "self._lb_partial = str(" in src and "_leadbot_out(self._lb_partial" not in src  # HEARING-10: only noted
    assert '"commit_strategy": manual' in inspect.getsource(hearing._base)  # our VAD's 'stopped' commits a turn


def test_the_quality_report_shows_the_hearing_counts(ctx):
    import json

    from leadbot.voice import quality
    clk = Clock(5.0)
    b = _bridge(ctx, clk)
    m = {"echo_dropped": 2, "phantom_dropped": 1, "barge_ins": 0, "echo_guarded_s": 12.5, "echo_bursts": 4,
         "echo_dbfs_p90": -41.0, "connect_to_media_ms": 40}
    ctx.db.execute("UPDATE voice_calls SET metrics=? WHERE id=?", (json.dumps(m), b.session.call_id))
    rep = quality.report(ctx)
    for line in ("segments dropped as Sarah's echo: 2", "segments dropped as line noise: 1",
                 "caller line silenced under Sarah (s): 12.5", "echo bursts kept from the VAD: 4"):
        assert line in rep, line


def test_an_echo_guard_barge_in_keeps_only_the_words_they_heard(ctx):
    """lead 17 Dec (CALL-TEST bench on int-r10): a barge-in through the EchoGuard kept all 40 words of her reply in
    the history although the caller heard 8 - barge_in() now passes the same heard-words estimate as caller_started."""
    clk = Clock(40.0)
    b = _bridge(ctx, clk)
    got = []
    b.defer = lambda fn: fn()
    b.session.interrupted = lambda heard_upto=None, heard_words=None: got.append(heard_words)
    b.audio_started()
    b.audio_out(int(16 * RATE) * 2, RATE)                # a long reply, ~40 words
    clk.t = 43.0                                         # cut 3 s into it
    b.barge_in()
    assert got and got[0] is not None and 0 < got[0] <= int(3.0 * agent.HEARD_WORDS_PER_S) + 1
