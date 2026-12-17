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

    def __init__(self, name, device="cpu", compute_type="int8", local_files_only=False):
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
    assert agent.call_hearing(bridge) == {"speech_segments": 3, "transcripts": 2, "stt_dropped_no_speech": 1}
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
    assert pipe.count("await interrupt(self)") == 2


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
