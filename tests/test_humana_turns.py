"""HUMAN-A 17 Dec (Ray's test call 5: 'really robotic'): Sarah answered ~8 s late (a fresh faster-whisper load and a
Hugging Face round trip on every call), never heard Ray (turns=0), talked over him and cut people off mid-sentence.
Fakes only: no Pipecat, no faster-whisper, no network."""
import asyncio
import inspect
import logging
import sys
import types

import pytest

from leadbot.voice import agent, naturalness


# ---------------------------------------------------------------- fakes
class FakeSeg:
    def __init__(self, text, p):
        self.text, self.no_speech_prob = text, p


class FakeWhisperModel:
    loads = []
    calls = []

    def __init__(self, name, device="cpu", compute_type="int8", local_files_only=False, cpu_threads=0):
        FakeWhisperModel.loads.append((name, device, compute_type, local_files_only))
        self.is_multilingual = False

    def transcribe(self, audio, **kw):
        FakeWhisperModel.calls.append(kw)
        return iter([FakeSeg(" Hello?", 0.55), FakeSeg(" (noise)", 0.95)]), None


class FakeWhisperSTTService:
    """The shape of pipecat 1.18's WhisperSTTService: Settings, _load() in __init__, _settings / _device."""

    class Settings:
        def __init__(self, model=None, no_speech_prob=None, **kw):
            self.model, self.no_speech_prob = model, no_speech_prob

    def __init__(self, *, settings=None, device="auto", compute_type="default", **kw):
        self._settings, self._device, self._compute_type, self._model = settings, device, compute_type, None
        self._load()

    def _load(self):
        raise AssertionError("the per-call load must not run")

    def _unsupported_language(self):
        return None


@pytest.fixture()
def fake_whisper(monkeypatch):
    fw = types.ModuleType("faster_whisper")
    fw.WhisperModel = FakeWhisperModel
    stt = types.ModuleType("pipecat.services.whisper.stt")
    stt.WhisperSTTService = FakeWhisperSTTService
    for name in ("pipecat", "pipecat.services", "pipecat.services.whisper"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    monkeypatch.setitem(sys.modules, "pipecat.services.whisper.stt", stt)
    monkeypatch.setitem(sys.modules, "faster_whisper", fw)
    monkeypatch.setattr(agent, "_WHISPER", {})
    monkeypatch.setattr(agent, "whisper_cached", lambda name: True)
    FakeWhisperModel.loads, FakeWhisperModel.calls = [], []
    return FakeWhisperModel


# ---------------------------------------------------------------- 1) one model, loaded once, offline
def test_whisper_loads_once_for_every_call_and_offline_when_cached(fake_whisper):
    ps = naturalness.pipeline_settings({})
    a, b = agent.make_stt(ps), agent.make_stt(ps)
    assert len(fake_whisper.loads) == 1                  # call 2 reuses call 1's model: no 8 s reload
    name, device, compute, local = fake_whisper.loads[0]
    assert (name, device, compute) == ("base.en", "cpu", "int8") and local is True   # no Hugging Face round trip
    assert a._model._m is b._model._m


def test_an_uncached_model_downloads_once(fake_whisper, monkeypatch):
    monkeypatch.setattr(agent, "whisper_cached", lambda name: False)
    agent.shared_whisper("base.en")
    agent.shared_whisper("base.en")
    assert [x[3] for x in fake_whisper.loads] == [False]


def test_phone_speech_is_kept_and_transcription_is_beam_one(fake_whisper):
    stt = agent.make_stt(naturalness.pipeline_settings({}))
    assert stt._settings.no_speech_prob == agent.NO_SPEECH_MAX == 0.8     # pipecat's 0.4 dropped 'Hello?' on a phone line
    segs, _ = stt._model.transcribe([0.0], language="en", hotwords=None, initial_prompt=None)
    kept = [s.text for s in segs if s.no_speech_prob < stt._settings.no_speech_prob]
    assert kept == [" Hello?"]
    kw = fake_whisper.calls[-1]
    assert kw["beam_size"] == 1 and kw["without_timestamps"] is True and kw["condition_on_previous_text"] is False
    assert agent._WHISPER_STATS["kept"] >= 1 and agent._WHISPER_STATS["dropped_no_speech"] >= 1


def test_models_are_warmed_at_agent_start_not_per_call(fake_whisper, monkeypatch, caplog):
    vads = []
    monkeypatch.setattr(agent, "vad_analyzer", lambda cfg: vads.append(cfg) or "vad")
    with caplog.at_level(logging.INFO, logger="leadbot.voice.agent"):
        agent.warm_models({})
    assert len(fake_whisper.loads) == 1 and len(fake_whisper.calls) == 1 and vads == [{}]
    assert "warm-up: speech models ready" in caplog.text
    assert agent._WHISPER_STATS == {"segments": 0, "kept": 0, "dropped_no_speech": 0}
    src = inspect.getsource(agent._run)
    assert src.index("warm_models(c)") < src.index("async def on_call")


def test_a_failed_warm_up_never_stops_the_agent(monkeypatch, caplog):
    def boom(*a, **k):
        raise OSError("offline")
    monkeypatch.setattr(agent, "shared_whisper", boom)
    monkeypatch.setattr(agent, "vad_analyzer", boom)
    with caplog.at_level(logging.INFO, logger="leadbot.voice.agent"):
        agent.warm_models({})
    assert "warm-up: whisper OSError" in caplog.text and "warm-up: VAD OSError" in caplog.text


# ---------------------------------------------------------------- 2) was the caller heard?
def test_each_call_logs_how_many_speech_segments_were_heard():
    bridge = types.SimpleNamespace(vad_segments=3, transcripts=2)
    agent._WHISPER_STATS.update({"segments": 3, "kept": 2, "dropped_no_speech": 1})
    got = agent.call_hearing(bridge)
    assert {k: got[k] for k in ("speech_segments", "transcripts", "stt_dropped_no_speech")} == \
        {"speech_segments": 3, "transcripts": 2, "stt_dropped_no_speech": 1}
    assert got["sarah_spoke"] is False and got["amd_result"] == "off" and got["machine_by"] is None
    src = inspect.getsource(agent._run)
    assert "heard %d speech segments" in src and "on_lane(bridge.session.add_metrics, heard)" in src
    pipe = inspect.getsource(agent.build_pipeline)
    assert "bridge.vad_started(" in pipe and "bridge.transcripts += 1" in pipe


def test_selftest_explains_hearing(monkeypatch):
    lines = agent._hearing_report({})
    joined = " ".join(lines)
    assert "silero-vad' pip package is not needed" in joined or "VAD model check failed" in joined
    assert "0.70 s of silence" in joined and "beam 1" in joined and "shared by every call" in joined
    assert any(ln.startswith("hearing: whisper base.en") for ln in lines)


# ---------------------------------------------------------------- 3) barge-in and endpointing
def test_barge_in_broadcasts_an_interruption():
    got = []

    class New:
        async def broadcast_interruption(self):
            got.append("broadcast")

    class Old:
        async def push_interruption_task_frame_and_wait(self):
            got.append("old")

    class Broken:
        async def broadcast_interruption(self):
            raise RuntimeError("x")
    for p in (New(), Old(), Broken(), object()):
        asyncio.run(agent.interrupt(p))                  # never raises
    assert got == ["broadcast", "old"]
    pipe = inspect.getsource(agent.build_pipeline)
    assert "if bridge.vad_started(wait=speaking is not None):" in pipe and "if bridge.vad_speaking():" in pipe
    assert pipe.count("await interrupt(self, bridge)") >= 2


def test_the_turn_ends_after_a_natural_pause():
    assert 0.6 <= naturalness.pipeline_settings({})["vad_stop_s"] <= 0.9
    assert naturalness.pipeline_settings({"vad_stop_s": 0.2})["vad_stop_s"] == 0.5   # never cuts people off again
    assert naturalness.pipeline_settings({"vad_stop_s": 3})["vad_stop_s"] == 1.0
    assert naturalness.pipeline_settings({})["vad_start_s"] <= 0.2                     # barge-in stays quick
    import yaml
    with open("config/limits.yaml") as f:
        voice = yaml.safe_load(f)["voice"]
    assert 0.6 <= float(voice["vad_stop_s"]) <= 0.9



def test_the_first_word_is_timed_from_media_start(ctx):
    from leadbot.voice import calls, consent
    consent.import_rows(ctx, consent.rows_from_upload(
        "l.csv", b"Number,Company,consent,Internal agreement\n020 7946 0000,Oak Block Management Ltd,yes,\n"))
    calls.ensure(ctx.db)
    cid = ctx.db.scalar("SELECT id FROM call_consent")
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                  "(?, 'tokH', 'sip', 1, 'dialing', datetime('now'))", (cid,))
    now = [100.0]
    b = agent.TurnBridge(ctx, "tokH", amd="HUMAN", llm=lambda s, u: "Lovely.", cfg={"fillers": 0},
                         clock=lambda: now[0])
    b.media_started()
    now[0] += 0.62
    b.audio_started()
    now[0] += 5
    b.audio_stopped()
    b.audio_started()                                    # later replies never overwrite the first word's time
    assert b.first_word_ms == 620
    assert agent.call_hearing(b)["first_word_ms"] == 620


def _talking_bridge(ctx, now):
    from leadbot.voice import calls, consent
    consent.import_rows(ctx, consent.rows_from_upload(
        "l.csv", b"Number,Company,consent,Internal agreement\n020 7946 0000,Oak Block Management Ltd,yes,\n"))
    calls.ensure(ctx.db)
    cid = ctx.db.scalar("SELECT id FROM call_consent")
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                  "(?, 'tokM', 'sip', 1, 'dialing', datetime('now'))", (cid,))
    b = agent.TurnBridge(ctx, "tokM", amd="HUMAN", llm=lambda s, u: "Lovely.", cfg={"fillers": 0},
                         clock=lambda: now[0])
    b.defer = lambda fn: None
    b.audio_started()                                    # Sarah is talking
    return b


def test_a_short_mm_over_sarah_does_not_cut_her_off(ctx):
    now = [10.0]
    b = _talking_bridge(ctx, now)
    assert b.vad_started() is False and b.vad_segments == 1
    now[0] += 0.2
    assert b.vad_speaking() is False                     # 'mm' - still under BARGE_IN_S
    b.vad_stopped()
    assert b.speaking is True and b.cut is False and b.barge_at is None   # she carries on
    now[0] += 1
    assert b.vad_speaking() is False                     # a stray 'still speaking' frame later does nothing


def test_talking_on_over_sarah_stops_her(ctx):
    now = [10.0]
    b = _talking_bridge(ctx, now)
    b.vad_started()
    now[0] += agent.BARGE_IN_S + 0.01
    assert b.vad_speaking() is True                      # -> the Bridge broadcasts the interruption
    assert b.cut is True and b.speaking is False
    assert b.vad_speaking() is False                     # once only


def test_no_barge_in_when_she_is_quiet_or_already_finished(ctx):
    now = [10.0]
    b = _talking_bridge(ctx, now)
    b.vad_started()
    b.audio_stopped()                                    # she finished her sentence on her own
    now[0] += 1
    assert b.vad_speaking() is False and b.cut is False
    b.vad_stopped()
    assert b.vad_started() is False                      # an ordinary turn: nothing to interrupt


def test_without_still_speaking_frames_a_barge_in_stops_her_at_once(ctx):
    now = [10.0]
    b = _talking_bridge(ctx, now)
    assert b.vad_started(wait=False) is True and b.cut is True


def test_whispers_noise_inventions_are_dropped_but_real_thanks_count():
    assert agent.phantom(" Thank you.", 0.6) and agent.phantom(" you", 0.5) and agent.phantom("Thanks for watching!", 0.45)
    assert not agent.phantom(" Thank you.", 0.1)        # whisper was sure it was speech: the caller said it
    assert not agent.phantom(" Hello?", 0.7) and not agent.phantom(" No thanks.", 0.6)


def test_phantom_segments_are_marked_no_speech(fake_whisper, monkeypatch):
    class M(FakeWhisperModel):
        def transcribe(self, audio, **kw):
            return iter([FakeSeg(" Thank you.", 0.6), FakeSeg(" Yes, go on.", 0.5)]), None
    monkeypatch.setattr(sys.modules["faster_whisper"], "WhisperModel", M)
    segs, _ = agent.shared_whisper("base.en").transcribe([0.0])
    got = [(s.text, s.no_speech_prob) for s in segs]
    assert got == [(" Thank you.", 1.0), (" Yes, go on.", 0.5)]


# ---------------------------------------------------------------- 4) the gap after the caller stops (Ray's benchmark)
CLIPS = {p: b"\x01\x02" * 400 for p in (*agent.ACK_PHRASES, agent.HOLD_PHRASE)}


def _turn(ctx, now, clips=CLIPS, said="We manage about forty blocks in Croydon."):
    b = _talking_bridge(ctx, now)
    b.audio_stopped()                                    # Sarah finished; the caller talks
    b.clips = clips
    b.vad_started()
    now[0] += 2
    b.vad_stopped()                                      # the VAD reports the end 0.7 s after their last sound
    b.turn_heard(said)
    return b


def test_an_acknowledgement_plays_when_the_reply_is_late(ctx):
    now = [10.0]
    b = _turn(ctx, now)
    assert b.due_in(agent.ACK_AT_S) == pytest.approx(agent.ACK_AT_S - 0.7)    # measured from their last sound
    phrase = b.gap_filler("ack")
    assert phrase in agent.ACK_PHRASES and b.gap_filler("ack") is None        # once per turn
    # TIMING 17 Dec (call 9): one filler a turn - never 'Mm, okay.' and then 'Bear with me one sec.' as well
    assert b.gap_filler("hold") is None
    assert b.answer_chunk("Got it. And how many of those are in London?") == "And how many of those are in London?"
    assert b.answer_chunk("Okay, and when?") == "Okay, and when?"            # only the reply's first piece
    assert b.gap_filler("ack") is None


def test_no_acknowledgement_once_the_reply_is_on_its_way(ctx):
    now = [10.0]
    b = _turn(ctx, now)
    assert b.answer_chunk("Right, lovely.") == "Right, lovely."             # nothing played: said as written
    assert b.gap_filler("ack") is None and b.gap_filler("hold") is None


def test_a_reply_that_is_only_a_reaction_is_not_said_twice(ctx):
    now = [10.0]
    b = _turn(ctx, now)
    b.gap_filler("ack")
    assert b.answer_chunk("Right.") == ""                                    # no 'Right. Right.'


def test_never_over_the_disclosure_an_opt_out_a_greeting_or_talk(ctx):
    now = [10.0]
    for said in ("Am I talking to a real person?", "Take me off your list please", "Hello?"):
        b = _turn(ctx, now, said=said)
        assert b.gap_filler("ack") is None, said
        ctx.db.execute("DELETE FROM voice_calls WHERE token='tokM'")
    b = _turn(ctx, now)
    b.caller_talking = True                              # they started again: barge-in wins
    assert b.gap_filler("ack") is None
    b.caller_talking, b.speaking = False, True           # Sarah is talking
    assert b.gap_filler("ack") is None
    b.speaking = False
    b.clips = {}                                         # no clips (another voice provider): nothing
    assert b.gap_filler("ack") is None


def test_acknowledgements_rotate_never_the_same_twice_running(ctx):
    now = [10.0]
    b = _turn(ctx, now)
    seen = []
    for _ in range(12):
        seen.append(b.gap_filler("ack"))
        b.vad_started()
        now[0] += 1
        b.vad_stopped()
        b.turn_heard("And the rest of the portfolio is in Sutton.")
    # STT-LATENCY 17 Dec (Ray's call 7: 9 clips in 14 turns sounded canned): at most one turn in three, never two
    # turns running, never the same clip twice running
    played = [x for x in seen if x]
    assert seen[0] and len(played) == 4 and all(x != y for x, y in zip(played, played[1:]))
    assert all(not (a and b) for a, b in zip(seen, seen[1:]))
    b.ack_every = 1                                      # limits voice.ack_every 1: more often, but TIMING 17 Dec
    more = []                                            # (call 9): still never two turns running
    for _ in range(4):
        more.append(b.gap_filler("ack"))
        b.vad_started()
        now[0] += 1
        b.vad_stopped()
        b.turn_heard("We look after about forty blocks.")
    assert [bool(x) for x in more] == [True, False, True, False] and more[0] != more[2]


def test_the_holding_line_alone_still_covers_a_slow_reply_but_never_two_turns_running(ctx):
    now = [10.0]
    b = _turn(ctx, now)
    b.turns_since_ack = 0                                # no acknowledgement due this turn
    assert b.gap_filler("ack") is None and b.gap_filler("hold") == agent.HOLD_PHRASE
    b.vad_started()
    now[0] += 1
    b.vad_stopped()
    b.turn_heard("About ten of them.")
    assert b.gap_filler("hold") is None and b.gap_filler("ack") is None     # the very next turn: nothing


def test_gap_metrics_with_and_without_an_acknowledgement(ctx):
    now = [10.0]
    b = _turn(ctx, now)                                  # turn 1: late reply, acknowledged
    now[0] += 0.15
    b.gap_filler("ack")
    b.audio_started()                                    # the clip: 0.85 s after their last sound
    now[0] += 0.9
    b.answer_chunk("And how many are in London?")
    now[0] += 0.2
    b.answer_audio()                                     # the answer's audio: 1.95 s
    b.audio_stopped()
    b.vad_started()
    now[0] += 1
    b.vad_stopped()                                      # turn 2: quick reply
    b.turn_heard("About ten.")
    now[0] += 0.1
    b.answer_chunk("Lovely.")
    now[0] += 0.2
    b.audio_started()
    b.answer_audio()
    m = b.turn_summary()
    assert m["gap_turns"] == 2 and m["acks"] == 1 and m["holds"] == 0
    assert m["gap_first_audio_ack_ms_median"] == 850 and m["gap_first_audio_noack_ms_median"] == 1000
    assert m["gap_answer_audio_ms_max"] == 1950 and m["gap_answer_audio_over_1500"] == 1
    assert agent.call_hearing(b)["acks"] == 1


def test_a_mm_hm_over_sarah_is_not_answered_while_she_talks_on(ctx):
    now = [10.0]
    b = _talking_bridge(ctx, now)
    b.vad_started()
    now[0] += 0.3
    b.vad_stopped()                                      # 'mm-hm' - she carried on
    assert b.backchannel_only("Mm-hm.") and b.backchannel_only("Yeah, yeah.")
    assert not b.backchannel_only("Yeah, but we already have a contractor.")
    assert b.gap_filler("ack") is None                   # and no acknowledgement for it
    b.audio_stopped()                                    # she finished: a 'yes' now may answer her question
    assert not b.backchannel_only("Yes.")


def test_the_reply_is_trimmed_of_only_its_opening_reaction():
    assert agent.strip_reaction("Got it. So you manage forty blocks?") == "So you manage forty blocks?"
    assert agent.strip_reaction("Okay, okay. great") == "Great"
    assert agent.strip_reaction("Mm, okay. Thanks for that.") == "Thanks for that."
    assert agent.strip_reaction("Rightmove listed it.") == "Rightmove listed it."     # a word, not a reaction
    assert agent.strip_reaction("Surely not.") == "Surely not."
    assert agent.strip_reaction("Sure thing, I'll send it.") == "Sure thing, I'll send it."
    assert agent.strip_reaction("Right.") == ""


# SARAH-ACKS 7/: 'Okay.' replaced 'Got it.' (Ray's #23 T28); a NEW clip is made only once limits voice.ack_okay_clip
# is true (ElevenLabs characters - the lead sets it after UK midnight)
OKAY_ON = {"ack_okay_clip": True}


def test_clips_are_made_once_per_voice_and_kept_on_disk(tmp_path, caplog):
    made = []

    def fetch(text):
        made.append(text)
        return b"\x00\x00" * 3200 + b"\x10\x27" * 4000 + b"\x00\x00" * 8000    # 0.2 s silence, voice, 0.5 s silence
    env = {"ELEVENLABS_API_KEY": "k-test", "LEADBOT_DATA_DIR": str(tmp_path)}
    with caplog.at_level(logging.INFO, logger="leadbot.voice.agent"):
        clips = agent.ack_clips(OKAY_ON, fetch=fetch, cache_dir=str(tmp_path), env=env)
    assert set(clips) == {*agent.ACK_PHRASES, agent.HOLD_PHRASE} and len(made) == 5
    assert all(len(c) < 2 * (3200 + 4000 + 8000) for c in clips.values())   # the silences are trimmed
    again = agent.ack_clips(OKAY_ON, fetch=fetch, cache_dir=str(tmp_path), env=env)
    assert again == clips and len(made) == 5                                 # from disk: no new request
    other = agent.ack_clips({**OKAY_ON, "elevenlabs_voice": "OtherVoice123"}, fetch=fetch, cache_dir=str(tmp_path),
                            env=env)
    assert len(made) == 10 and set(other) == set(clips)                     # a new voice: its own clips
    assert "k-test" not in caplog.text
    assert agent.ack_clips({}, fetch=fetch, cache_dir=str(tmp_path), env={}) == {}    # Piper: no acknowledgements


def test_a_failed_clip_is_skipped_never_the_call(tmp_path):
    def fetch(text):
        if text == "Right.":
            raise OSError("down")
        return b"\x10\x27" * 4000
    clips = agent.ack_clips(OKAY_ON, fetch=fetch, cache_dir=str(tmp_path), env={"ELEVENLABS_API_KEY": "k"})
    assert "Right." not in clips and "Okay." in clips


def test_the_pipeline_plays_clips_and_times_the_answer():
    pipe = inspect.getsource(agent.build_pipeline)
    for must in ("bridge.answer_chunk(chunk)", "fill_gap(proc, bridge.turn)", "fill.cancel()", "Watch(),",
                 "bridge.answer_audio()", "type(\"AckAudio\", (tts_audio,), {})", "tts_stopped()", "bridge.backchannel_only(frame.text)"):
        assert must in pipe, must
    assert "_ACKS.update(ack_clips(cfg))" in inspect.getsource(agent.warm_models)



# ---------------------------------------------------------------- 5) Ofcom: never silent, never hang up on a person
def test_the_dialplan_no_longer_holds_the_line_for_amd():
    conf = open("deploy/voice/asterisk/extensions.conf").read()
    live = [ln for ln in conf.splitlines() if ln.strip() and not ln.strip().startswith(";")]
    assert not any("AMD(" in ln for ln in live)
    assert any("Dial(WebSocket/constfix-agent" in ln for ln in live)


def test_only_a_clear_machine_counts_from_amd():
    for amd, why in (("NOTSURE", "TOOLONG-5000"), ("MACHINE", "LONGGREETING-2000-1500"), ("MACHINE", "MAXWORDS-3-3"),
                     ("MACHINE", "TOOLONG-5000"), ("MACHINE", "INITIALSILENCE-2500-2500"), ("MACHINE", "")):
        assert not agent.is_machine(amd, why), (amd, why)
    assert agent.is_machine("MACHINE", "MAXWORDLENGTH-5000-5000")
    assert not agent.is_machine("MACHINE", "MAXWORDLENGTH-5000-5000", test=True)
    assert not agent.is_machine("HUMAN", "HUMAN-1-1") and not agent.is_machine(None)


def test_a_machine_is_known_by_its_greetings_words(ctx):
    b = _talking_bridge(ctx, [10.0])
    b.transcripts = 1
    for vm in ("Hi, you've reached Oak Block Management. Please leave a message after the tone.",
               "The person you are calling is not available. Please record your message.",
               "Sorry I can't take your call right now",
               "Welcome to the voicemail of Jane Smith",
               "Hi, this is Dave, I'm not available right now, back on Monday"):
        assert b.voicemail_greeting(vm), vm
    for person in ("Good morning, Oak Block Management, how can I help?",
                   "Sorry, she's not available at the moment, can I take a message?",
                   "Hello?", "Who's calling please?"):
        assert not b.voicemail_greeting(person), person
    b.transcripts = 3                                    # later on, 'not available' is a person talking
    assert not b.voicemail_greeting("He's not available today, he's out on site all afternoon")


def test_a_machine_is_hung_up_on_with_no_message_by_default(ctx):
    import json
    b = _talking_bridge(ctx, [10.0])                     # limits voice.leave_voicemail: false (Ray 17 Dec)
    assert b.leave_voicemail is False
    assert b.machine_heard() == ""                       # nothing said: the Bridge only ends the call
    assert b.machine and b.machine_by == "transcript" and b.session.done
    row = ctx.db.one("SELECT outcome, transcript FROM voice_calls WHERE token='tokM'")
    assert row["outcome"] == "voicemail" and "no message left" in json.dumps(json.loads(row["transcript"]))
    b.after_machine("Hello? Hello?")
    b.after_machine("after the tone please record your message")      # the machine itself: not counted
    m = agent.call_hearing(b)
    assert m["machine_by"] == "transcript" and m["voicemail_left"] is False and m["human_after_machine"] == 1


def test_with_voicemail_on_the_approved_message_is_left(ctx):
    from leadbot.voice import calls, consent, script
    consent.import_rows(ctx, consent.rows_from_upload(
        "l.csv", b"Number,Company,consent,Internal agreement\n020 7946 0000,Oak Block Management Ltd,yes,\n"))
    calls.ensure(ctx.db)
    cid = ctx.db.scalar("SELECT id FROM call_consent")
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                  "(?, 'tokV', 'sip', 1, 'dialing', datetime('now'))", (cid,))
    b = agent.TurnBridge(ctx, "tokV", amd="HUMAN", llm=lambda s, u: "Ok.", cfg={"fillers": 0, "leave_voicemail": True})
    text = b.machine_heard()
    assert text == script.voicemail(b.session.briefed(), ctx.limits) and agent.call_hearing(b)["voicemail_left"]


def test_a_person_is_never_hung_up_on_silently(ctx):
    b = _talking_bridge(ctx, [10.0])
    b.transcripts = 1
    for person in ("Hello?", "Good morning, Oak Block Management, Jane speaking", "Yes?", "Who is this?",
                   "Sorry, he's not available, can I take a message?", "Can you hold please?"):
        assert not b.voicemail_greeting(person), person
    src = inspect.getsource(agent.build_pipeline)
    assert "if words:" in src and "bridge.voicemail_greeting(frame.text)" in src


def test_report_shows_machines_false_hang_up_rate_and_silent_calls(ctx):
    import json
    from leadbot.voice import calls
    _talking_bridge(ctx, [10.0])                         # creates the tables
    rows = [{"machine_by": "transcript", "sarah_spoke": True, "first_word_ms": 900},
            {"machine_by": "transcript", "human_after_machine": 2, "sarah_spoke": True, "first_word_ms": 1100},
            {"sarah_spoke": True, "first_word_ms": 700}, {"sarah_spoke": False}]
    cid = ctx.db.scalar("SELECT id FROM call_consent")
    for i, m in enumerate(rows):
        ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at, metrics) VALUES "
                      "(?, ?, 'sip', 1, 'done', datetime('now'), ?)", (cid, f"r{i}", json.dumps(m)))
    rep = calls.report(ctx.db)
    assert ("answering machines: 2 (AMD 0, by their words 2; machine, no message left 2; message left 0); "
            "possibly a person: 1 (false hang-up rate 50%)") in rep
    assert "Sarah never spoke: 1 of 4" in rep and "first word after answering: median 900 ms" in rep


def test_hold_is_silent_and_a_new_person_hears_who_she_is_again(ctx):
    from leadbot.voice import script
    now = [10.0]
    b = _talking_bridge(ctx, now)
    b.audio_stopped()
    assert b.hold_turn("We manage about forty blocks.") is None           # an ordinary turn
    assert b.hold_turn("Can you hold on a moment, I'll put you through") == (agent.HOLD_OK, False)
    assert b.on_hold is not None and b.backchannel_due() is None
    for noise in ("[music]", "Your call is important to us, please continue to hold.", "\u266a\u266a", ""):
        assert b.hold_turn(noise) == ("", False), noise                   # never answered
    now[0] += 40
    assert b.tick() is None                                               # silence on hold, no close over music
    said, end = b.hold_turn("Hello, Jane speaking.")
    assert said == script.opening(b.session.briefed()) and end is False and b.on_hold is None
    assert round(b.held_s) == 40


def test_the_same_person_back_from_hold_is_answered_normally(ctx):
    b = _talking_bridge(ctx, [10.0])
    b.hold_turn("Bear with me one second")
    assert b.hold_turn("Right, sorry about that, so what was it you needed?") is None and b.on_hold is None


def test_a_person_asking_if_she_is_ai_is_never_treated_as_hold_chatter(ctx):
    b = _talking_bridge(ctx, [10.0])
    b.hold_turn("Hold on a sec")
    assert b.hold_turn("Hello, am I talking to a real person?") is None     # -> the in-code AI disclosure


def test_hold_ends_the_call_after_three_minutes(ctx):
    now = [10.0]
    b = _talking_bridge(ctx, now)
    b.hold_turn("Could you hold please")
    now[0] += agent.HOLD_MAX_S + 1
    assert b.tick() == ("", True)
    assert ctx.db.scalar("SELECT outcome FROM voice_calls WHERE token='tokM'") == "held_too_long"


def test_no_acknowledgement_on_hold(ctx):
    now = [10.0]
    b = _turn(ctx, now)
    b.on_hold = now[0]
    assert b.gap_filler("ack") is None


def test_the_pipeline_checks_machines_and_hold_before_answering():
    pipe = inspect.getsource(agent.build_pipeline)
    i = {k: pipe.index(k) for k in ("bridge.voicemail_greeting(", "bridge.hold_turn", "bridge.turn_heard(",
                                    "bridge.heard_stream(")}
    assert i["bridge.voicemail_greeting("] < i["bridge.hold_turn"] < i["bridge.turn_heard("] < i["bridge.heard_stream("]
    assert "bridge.after_machine(frame.text)" in pipe and "transport.input(), Ear()," in pipe


# ---------------------------------------------------------------- 6) a quiet phone line is still heard
def test_the_vad_gate_suits_a_phone_line():
    assert agent.vad_gate({}) == {"min_volume": 0.5, "confidence": 0.6}          # PHANTOM: -60 LUFS, a real floor
    assert agent.vad_gate({"vad_min_volume": 0.4, "vad_confidence": 0.7}) == {"min_volume": 0.4, "confidence": 0.7}
    assert agent.vad_gate({"vad_min_volume": "x", "vad_confidence": 2}) == {"min_volume": 0.5, "confidence": 0.95}
    import yaml
    with open("config/limits.yaml") as f:
        voice = yaml.safe_load(f)["voice"]
    assert agent.vad_gate(voice) == {"min_volume": 0.5, "confidence": 0.6}


def test_the_callers_line_level_is_measured_and_logged():
    import math
    assert agent.dbfs(b"\x00\x00" * 320) == -96.0
    full = (b"\xff\x7f" + b"\x01\x80") * 160                            # +/- full scale square wave
    assert agent.dbfs(full) == pytest.approx(0.0, abs=0.01)
    half = (b"\x00\x40" + b"\x00\xc0") * 160
    assert agent.dbfs(half) == pytest.approx(20 * math.log10(0.5), abs=0.01)
    b = types.SimpleNamespace(levels=[-60.0] * 50 + [-25.0] * 50)
    m = agent.call_hearing(b)
    assert m["caller_dbfs_p50"] == -25.0 and m["caller_dbfs_p95"] == -25.0
    assert "caller line level p50" in inspect.getsource(agent._run)


def test_ack_clips_use_the_verified_voice_and_model_and_warm_tags_on_v4(tmp_path, monkeypatch):
    """EMOTION 17 Dec: the clips are made in the voice + model the calls use (agent.eleven_resolved, wip/emotion) and
    'Mm, okay.' / 'Okay.' (SARAH-ACKS 7/: was 'Got it.') carry [warmly] on v4 (naturalness.ack_tts_text); a new model or tag -> new clips."""
    from leadbot.voice import naturalness as nat
    asked, made = [], []
    monkeypatch.setattr(agent, "eleven_resolved", lambda cfg, key, voice: asked.append(voice) or
                        ("grace-copy", "eleven_v4_turbo"), raising=False)
    monkeypatch.setattr(nat, "ack_tts_text", lambda t, m, c=None: f"[warmly] {t}" if t in ("Mm, okay.", "Okay.")
                        and m.startswith("eleven_v4") else t, raising=False)

    def fake_fetch(voice, model, vs, key):
        def fetch(text):
            made.append((voice, model, text))
            return b"\x10\x27" * 4000
        return fetch
    monkeypatch.setattr(agent, "_eleven_fetch", fake_fetch)
    clips = agent.ack_clips(OKAY_ON, cache_dir=str(tmp_path), env={"ELEVENLABS_API_KEY": "k"})
    assert asked and {(v, m) for v, m, _t in made} == {("grace-copy", "eleven_v4_turbo")}
    texts = {t for _v, _m, t in made}
    assert "[warmly] Okay." in texts and ("[warmly] Mm, okay." in texts or "Mm, okay." not in agent.ACK_PHRASES)
    assert "Okay." in clips                                                # looked up by the phrase, as before
    assert not any(t.startswith("[") for t in texts if t not in ("[warmly] Mm, okay.", "[warmly] Okay."))



# ---------------------------------------------------------------- STT-LATENCY 17 Dec
def test_whisper_gets_all_cpu_threads_and_the_phone_prompt(fake_whisper, monkeypatch):
    agent._STT_ACTIVE.clear()
    agent._STT_ACTIVE["threads"] = 8
    m = agent.shared_whisper("base.en")
    list(m.transcribe([0.0])[0])
    assert FakeWhisperModel.calls[-1]["initial_prompt"] == agent.STT_PROMPT
    assert agent.stt_threads({"stt_threads": 3}) == 3 and 1 <= agent.stt_threads({}) <= 8
    agent._STT_ACTIVE.clear()


def test_whisper_echoing_its_prompt_on_noise_is_dropped_but_real_words_stay():
    assert agent.phantom("block management", 0.6)                       # unsure + the prompt's own words
    assert not agent.phantom("block management", 0.1)                   # sure: the caller said it
    assert not agent.phantom("we manage twenty blocks in Sutton", 0.6)


def test_auto_stt_picks_the_most_accurate_model_within_the_budget():
    agent._STT_ACTIVE.clear()
    speed = {"small.en": 0.52, "distil-small.en": 0.30, "base.en": 0.12}
    now = [0.0]

    class M:
        def __init__(self, n):
            self.n = n

        def transcribe(self, audio, **kw):
            now[0] += speed[self.n]
            return iter([]), None
    pick = agent.stt_autoselect({}, audio=[0.0] * 48000, load=M, clock=lambda: now[0])
    assert pick == "distil-small.en" and agent.resolve_stt("auto") == "distil-small.en"
    assert agent._STT_ACTIVE["bench"] == {"small.en": 520, "distil-small.en": 300}
    assert agent.resolve_stt("small.en") == "small.en" and agent.resolve_stt("nonsense") == "base.en"
    agent._STT_ACTIVE.clear()
    assert agent.resolve_stt("auto") == "base.en"                       # until the benchmark has run
    assert agent.stt_autoselect({}, audio=None) == "base.en" or agent._bench_audio({}) is None


def test_turn_stages_split_the_gap():
    t = {"end": 10.0, "vad_at": 10.7, "heard_at": 11.0, "chunk_at": 11.6, "answer_at": 11.85}
    assert agent.turn_stages(t) == {"stt_ms": 300, "llm_first_ms": 600, "tts_first_ms": 250, "answer_ms": 1850}
    assert agent.turn_stages({"end": 1.0}) == {}
