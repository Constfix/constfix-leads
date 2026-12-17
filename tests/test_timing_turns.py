"""TIMING 17 Dec (Ray's call 9, 13:04-13:05 UK: 'sarah keeps talking and dont even listen', 'i didnt even say
anything she keeps talking'): every silence timer runs from when the callee HEARD her finish (the Playout clock), the
opening waits for their 'Hello?' (read from the line, not only the VAD), 'still there?' once before they've spoken,
fillers never two in a row, the re-introduction after 'still there?' is Ray's short line, a long turn still ends at
its question, and the call's timeline is in its metrics. Fake data only."""
import json

from leadbot.voice import agent, calls, consent, naturalness, script

SETTINGS = "+442079460990"                               # fake test phone (Ofcom drama range), never a real number
RATE = 16000
CLIPS = {p: b"\x01\x02" * 8000 for p in (*agent.ACK_PHRASES, agent.HOLD_PHRASE)}   # 0.5 s each


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def at(self, t):
        self.t = t


def _bridge(ctx, clk, llm=None, briefed=1, cfg=None):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    n = ctx.db.scalar("SELECT COUNT(*) FROM call_consent")
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES (?, 'Oak Block Management', 'ok', 0, 'landline', ?, 'x', "
                        "datetime('now'))", (SETTINGS[:-1] + str(n), briefed))
    tok = f"tok{cid}"
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                  "VALUES (?, ?, 'sip', 'c1', 0, 'dialing', datetime('now'))", (cid, tok))
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=llm or (lambda s, u: "Ok."), clock=clk,
                         cfg={"tts_provider": "piper", **(cfg or {})})
    b.media_started()
    return b


def _secs(s):
    return int(s * RATE) * 2


def _say(b, clk, at, secs, bot_s=0.2, clip=False):
    """Sarah speaks at `at`: Pipecat's start, the audio sent in one go, Pipecat's stop bot_s later (v4 + flow control)."""
    clk.at(at)
    b.audio_started()
    b.audio_out(_secs(secs), RATE, clip=clip)
    clk.at(at + bot_s)
    b.audio_stopped()


def _metrics(ctx):
    return json.loads(ctx.db.one("SELECT metrics FROM voice_calls ORDER BY id DESC LIMIT 1")["metrics"])


# ------------------------------------------------------------ 1. 'still there?' from the real end of her audio
def test_call9_still_there_waits_for_six_seconds_of_real_silence(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    b.mark_opened()
    b.first_words()
    _say(b, clk, 1.6, 3.2)                               # call 9: the opening, heard ~1.75-4.95 s; Pipecat 'stopped' 1.8
    clk.at(8.5)
    assert b.tick() is None                              # the old timer fired here (6 s after Pipecat's 'stopped')
    clk.at(1.6 + 3.2 + b.line_delay_s + 5.9)
    assert b.still_there() is None                       # 5.9 s of real silence: not yet
    clk.at(1.6 + 3.2 + b.line_delay_s + 6.05)
    assert b.tick() == (script.STILL_THERE, False)
    b.closed()
    m = _metrics(ctx)
    assert m["still_there_after_silence_ms"][0] >= 6000 and m["still_there_after_play_end_ms"][0] >= 6000
    assert m["timer_start_vs_play_end_ms"] == [0]        # the timer started exactly when she was heard to stop
    assert m["bot_stop_early_ms_median"] >= 3000         # how early Pipecat's 'stopped' came (what the old code used)


def test_never_while_her_queued_audio_still_plays(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    _say(b, clk, 1.0, 12.0)                              # a long close-like line, handed over in 0.2 s
    for t in (7.5, 10.0, 12.9):
        clk.at(t)
        assert b.speaking and b.still_there() is None
    clk.at(13.0 + b.line_delay_s + 6.1)
    assert b.still_there() == (script.STILL_THERE, False)


def test_still_there_once_before_they_have_spoken_then_the_close(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    _say(b, clk, 1.7, 3.0)
    clk.at(11.0)
    assert b.tick() == (script.STILL_THERE, False)
    _say(b, clk, 11.2, 1.4)
    clk.at(12.8 + 6.1)
    text, end = b.tick()
    assert end and script.says_bye_already(text) and b.session.outcome == "no_conversation"
    assert b.still_there_count == 1


def test_their_hello_after_the_opening_stops_the_timer(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    _say(b, clk, 1.7, 3.0)
    clk.at(5.5)                                          # they answer as soon as she has finished
    b.vad_started()
    clk.at(6.2)
    b.vad_stopped()
    clk.at(20.0)
    assert b.still_there() is None                       # nothing from Sarah since: never 'still there?' over them


# ------------------------------------------------------------ 2. the opening: after their hello, never over it
def test_the_opening_waits_for_a_voice_starting_on_the_line(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    for i in range(80):                                  # 1.6 s of a quiet line
        clk.at(i * 0.02)
        b.audio_in(-70.0)
    clk.at(1.65)
    b.audio_in(-32.0)                                    # 'He-' : the VAD has not said 'speech' yet
    clk.at(1.7)
    assert not b.open_due()                              # the old code opened here, over their hello
    clk.at(1.85)
    b.vad_started()
    clk.at(2.4)
    assert not b.open_due()
    b.vad_stopped()                                      # '...llo?' finished
    assert b.open_due() and b.open_reason == "callee_spoke"
    b.mark_opened()
    b.first_words()
    clk.at(2.5)
    b.audio_out(_secs(3.0), RATE)
    m = b.opening_metrics()
    assert m["open_after_callee_ms"] == round((2.5 + b.line_delay_s - 2.4) * 1000)
    assert m["callee_first_sound_ms"] == 1650 and m["open_reason"] == "callee_spoke"


def test_a_noisy_line_without_speech_still_hears_her_within_ofcoms_two_seconds(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    for i in range(80):
        clk.at(i * 0.02)
        b.audio_in(-70.0)
    t = 1.6
    while t < 1.89:                                      # loud crackle, never speech (no VAD)
        clk.at(t)
        b.audio_in(-30.0)
        assert not b.open_due()
        t += 0.02
    clk.at(agent.OPEN_ONSET_MAX_S)
    b.audio_in(-30.0)
    assert b.open_due() and b.open_reason == "silence"
    assert agent.OPEN_ONSET_MAX_S + agent.LINE_DELAY_S < 2.1


def test_a_silent_callee_hears_her_by_about_two_seconds(ctx):
    clk = Clock()
    b = _bridge(ctx, clk, cfg={"open_wait_s": 3})
    assert b.open_wait_s == agent.OPEN_WAIT_MAX_S        # never configured past Ofcom's limit
    b = _bridge(ctx, clk)
    clk.at(1.69)
    assert not b.open_due()
    clk.at(1.7)
    assert b.open_due() and b.open_reason == "silence"
    assert calls.DEFAULTS["open_wait_s"] == agent.OPEN_WAIT_S == 1.7


def test_talking_over_the_opening_is_counted(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    clk.at(1.7)
    b.open_due()
    b.mark_opened()
    b.first_words()
    _say(b, clk, 1.75, 3.0)
    clk.at(3.0)
    b.vad_started()
    assert b.opening_metrics()["callee_over_opening"] == 1


# ------------------------------------------------------------ 3. acknowledgements / holding lines
def _turn(b, clk, at, said="We manage about forty blocks in Croydon."):
    clk.at(at)
    b.vad_started()
    clk.at(at + 1.5)
    b.vad_stopped()
    b.turn_heard(said)


def test_fillers_wait_for_her_audio_to_finish_at_the_phone(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    b.clips = CLIPS
    _say(b, clk, 1.0, 9.0)                               # still playing at the phone until ~10.15
    clk.at(6.0)
    b.vad_started()
    clk.at(7.0)
    b.vad_stopped()
    b.turn_heard("Yes, that's us.")
    b.turn["no_ack"] = False                             # (said over her: let the timing alone decide here)
    assert abs(b.due_in(agent.ACK_AT_S) - (10.0 + b.line_delay_s + agent.ACK_AT_S - 7.0)) < 1e-9   # from her end
    clk.at(8.5)
    assert b.gap_filler("ack") is None                   # she is still audible: never a clip over her
    clk.at(10.0 + b.line_delay_s + agent.ACK_AT_S)
    assert b.gap_filler("ack") in agent.ACK_PHRASES


def test_no_filler_when_nothing_was_said_and_never_two_in_a_row(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    b.clips = CLIPS
    _turn(b, clk, 10.0, said="   ")
    clk.at(15.0)
    assert b.gap_filler("ack") is None and b.gap_filler("hold") is None
    _turn(b, clk, 20.0)
    clk.at(23.0)
    assert b.gap_filler("ack") in agent.ACK_PHRASES
    assert b.gap_filler("hold") is None                  # one a turn: no 'Bear with me' after 'Mm, okay.'
    _turn(b, clk, 30.0)
    clk.at(35.0)
    assert b.gap_filler("hold") is None and b.gap_filler("ack") is None     # the next turn: nothing
    b.closed()
    m = _metrics(ctx)
    pause = naturalness.pipeline_settings(b.nat)["vad_stop_s"]      # the VAD reports a turn's end this late
    assert m["fillers_after_caller_ms"] == [round((23.0 - (21.5 - pause)) * 1000)]


# ------------------------------------------------------------ 4. the reply gap is timed at the phone
def test_call9_reply_gap_is_not_lost_when_pipecat_swallows_bot_started(ctx):
    clk = Clock()
    b = _bridge(ctx, clk, llm=lambda s, u: "Who looks after your contractors at the moment?")
    b.clips = CLIPS
    _say(b, clk, 1.7, 3.0)
    _turn(b, clk, 6.0)                                   # caller stops ~7.5 (VAD)
    clk.at(8.7)
    b.audio_started()                                    # the ack clip: Pipecat 'started'
    b.audio_out(len(CLIPS["Okay."]), RATE, clip=True)                # SARAH-ACKS 7/: 'Okay.' replaced 'Got it.' 
    b.heard("We manage about forty blocks in Croydon.")
    clk.at(9.6)
    b.audio_out(_secs(3.0), RATE)                        # the reply's audio - Pipecat never says 'started' again
    assert b.q["reply_gaps"] == [round(9.6 + b.line_delay_s - 7.5, 2)]     # caller stopped -> reply heard: 2.25 s


# ------------------------------------------------------------ 5. after 'still there?': no whole opening again
def test_call9_hello_after_still_there_hears_rays_short_line_not_an_invented_one(ctx):
    clk = Clock()
    b = _bridge(ctx, clk, llm=lambda s, u: "Hi again, it's Sarah from ConstFix, calling on behalf of the management "
                                          "team. Have you got two minutes?")
    s = b.session
    s.opening()
    _say(b, clk, 1.7, 3.0)
    clk.at(11.0)
    assert b.tick() == (script.STILL_THERE, False)
    said, end = s.hear("Hello")
    assert said == script.OPENING_BRIEFED and not end
    assert "again" not in said and "management team" not in said


def test_back_after_a_mid_call_still_there_she_asks_her_last_question_again(ctx):
    clk = Clock()
    replies = iter(["Oh, that's kind of you to say. So, um... who looks after your contractors at the moment?",
                    "Hi again, it's Sarah from ConstFix, calling on behalf of the management team."])
    b = _bridge(ctx, clk, llm=lambda s, u: next(replies))
    s = b.session
    s.opening()
    s.hear("Yes, go on.")
    _say(b, clk, 5.0, 4.0)
    clk.at(16.0)
    assert b.tick() == (script.STILL_THERE, False)
    said, _ = s.hear("Yeah, hello?")
    assert said == "Who looks after your contractors at the moment?"


def test_a_firm_not_briefed_hears_its_assistant_opening_again(ctx):
    clk = Clock()
    b = _bridge(ctx, clk, briefed=0)
    s = b.session
    first = s.opening()
    _say(b, clk, 1.7, 6.0)
    clk.at(15.0)
    assert b.tick() == (script.STILL_THERE, False)
    said, _ = s.hear("Hello?")
    assert said == first and "virtual assistant" in said


# ------------------------------------------------------------ 6. a long turn still ends at its question
def test_call9_a_long_turn_says_its_question_instead_of_stopping_before_it(ctx):
    clk = Clock()
    reply = ("Yeah, sorry, I should've been clearer. So basically, we do the day-to-day repairs and maintenance, leaks, "
             "doors, that sort of thing, and we'd like to be on your approved list for when you need someone. Who "
             "looks after your contractors at the moment?")
    b = _bridge(ctx, clk, llm=lambda s, u: reply)
    said, end = b.session.hear("So what am I talking about?")
    assert said.endswith("Who looks after your contractors at the moment?") and not end
    assert said.startswith("Yeah, sorry")


def test_statements_after_the_limit_are_skipped_up_to_the_question(ctx):
    clk = Clock()
    reply = ("We do repairs and maintenance across London, from leaks and doors to full refurbishments for blocks. "
             "We work with lots of managing agents already and our team is fully insured. We also do voids. "
             "Who looks after contractors for you?")
    b = _bridge(ctx, clk, llm=lambda s, u: reply)
    said, _ = b.session.hear("What do you do?")
    # BRAIN6 17 Dec (Ray's call 15: an answer cut to a fragment to keep the question): 'What do you do?' is their
    # direct question - the whole answer, up to limits voice.answer_max_words (35), and her question is what goes
    assert said.endswith("our team is fully insured.") and "voids" not in said and "Who looks after" not in said
    t = b.session.transcript[-1]
    assert t["note"].startswith("trimmed")


def test_no_question_in_sight_she_stops_as_before(ctx):
    clk = Clock()
    reply = ("We do repairs and maintenance across London, from leaks and doors to full refurbishments for blocks. "
             "We work with lots of managing agents already and our team is fully insured. We also do voids. "
             "And roofs. And gutters.")
    b = _bridge(ctx, clk, llm=lambda s, u: reply)
    said, _ = b.session.hear("What do you do?")
    assert "voids" not in said and "roofs" not in said


# ------------------------------------------------------------ 7. the whole timeline lands in the call's metrics
def test_the_timeline_is_in_the_calls_metrics(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    b.clips = CLIPS
    clk.at(0.5)
    b.audio_in(-70.0)
    clk.at(1.7)
    assert b.open_due()
    b.mark_opened()
    b.first_words()
    _say(b, clk, 1.75, 3.0)
    _turn(b, clk, 6.0)
    clk.at(9.0)
    b.gap_filler("ack")
    clk.at(20.0)
    b.closed()
    m = _metrics(ctx)
    for k in ("open_reason", "open_wait_ms", "open_heard_ms", "open_end_heard_ms", "callee_line_live_ms",
              "fillers_after_play_end_ms", "fillers_after_caller_ms", "timer_start_vs_play_end_ms",
              "bot_stop_early_ms_median", "sarah_play_s"):
        assert k in m, k
    assert m["open_reason"] == "silence" and m["open_wait_ms"] == 1700
    assert m["open_heard_ms"] == round((1.75 + b.line_delay_s) * 1000) and m["callee_line_live_ms"] == 500
