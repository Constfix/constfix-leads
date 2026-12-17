"""SMART-TURN 17 Dec: the end of the caller's turn by Pipecat's Smart Turn v3 (a short VAD pause + the model), held
back while a sentence sounds unfinished, never more than turn_cap_s of silence; the plain VAD pause when the model is
off or missing. Stand-ins only (pipecat is not installed here)."""
import asyncio
import inspect
import types

from leadbot.voice import agent
from leadbot.voice.naturalness import turn_settings


class Clock:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


class FakeAnalyzer:
    """Smart Turn stand-in: analyze_end_of_turn answers from `answers` ('COMPLETE' / 'INCOMPLETE' / an exception)."""

    def __init__(self, answers=(), append_states=()):
        self.answers = list(answers)
        self.append_states = list(append_states)
        self.audio = []
        self.cleared = 0
        self.vad_start = None

    def update_vad_start_secs(self, s):
        self.vad_start = s

    def append_audio(self, audio, is_speech):
        self.audio.append((len(audio), is_speech))
        return self.append_states.pop(0) if self.append_states else "INCOMPLETE"

    async def analyze_end_of_turn(self):
        a = self.answers.pop(0) if self.answers else "COMPLETE"
        if isinstance(a, BaseException):
            raise a
        if a == "SLOW":
            await asyncio.sleep(1.0)
            return "COMPLETE", None
        return a, None

    def clear(self):
        self.cleared += 1


def gate(answers=(), append_states=(), clock=None):
    ends = []
    g = agent.TurnGate(FakeAnalyzer(answers, append_states), 0.25, 1.5, clock=clock or Clock(),
                       on_end=lambda at, held: ends.append((round(at, 2), held)))
    return g, ends


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------- settings
def test_turn_settings_default_to_smart_with_a_short_pause_and_a_cap():
    ts = turn_settings({})
    assert ts == {"detector": "smart", "vad_stop_s": 0.25, "cap_s": 1.5, "short_answer_s": 0.6,   # LATENCY: + short
                  "short_nowords_s": 0.9, "short_voice_s": 0.8,
                  "greet_pause_s": 0.5, "greet_voice_s": 2.0}             # SARAH-TIMING: their 'Hello?'
    assert turn_settings({"turn_detector": "vad"})["detector"] == "vad"
    assert turn_settings({"turn_detector": "nonsense"})["detector"] == "vad"
    clamped = turn_settings({"smart_vad_stop_s": 0.01, "turn_cap_s": 9})
    assert clamped["vad_stop_s"] == 0.15 and clamped["cap_s"] == 2.0
    assert turn_settings({"smart_vad_stop_s": 0.5, "turn_cap_s": 0.6})["cap_s"] >= 0.8


# ---------------------------------------------------------------- the gate
def test_a_finished_sentence_ends_the_turn_at_the_short_pause():
    c = Clock(100.0)
    g, ends = gate(["COMPLETE"], clock=c)
    assert g.on_started(0.2) is True and g.analyzer.vad_start == 0.2
    assert run(g.on_stopped()) is True
    assert ends == [(99.75, False)]                       # the last sound: the VAD's pause before the 'stopped'
    assert g.holds == 0 and g.timeouts == 0


def test_an_unfinished_sentence_is_held_and_the_turn_carries_on_when_they_speak_again():
    c = Clock(100.0)
    g, ends = gate(["INCOMPLETE", "COMPLETE"], clock=c)
    g.on_started()
    assert run(g.on_stopped()) is False and g.holding     # 'so the thing is...' - held back
    c.t = 100.4
    assert g.on_audio(b"\x00" * 320) is False             # still inside the cap
    assert g.on_started() is False and not g.holding      # they carry on: the same turn, nothing passed on
    c.t = 102.0
    assert run(g.on_stopped()) is True
    assert ends == [(101.75, False)] and g.holds == 1


def test_a_held_turn_ends_at_the_silence_cap_even_if_the_model_never_says_finished():
    c = Clock(100.0)
    g, ends = gate(["INCOMPLETE"], clock=c)
    g.on_started()
    assert run(g.on_stopped()) is False
    c.t = 101.0
    assert g.on_audio(b"\x00" * 320) is False
    c.t = 100.0 + 1.5 - 0.25                              # turn_cap_s of silence in all (the pause counts)
    assert g.on_audio(b"\x00" * 320) is True
    assert ends == [(99.75, True)] and g.timeouts == 1 and g.analyzer.cleared == 1
    assert g.on_audio(b"\x00" * 320) is False             # released once


def test_the_models_own_silence_timeout_also_releases_the_held_turn():
    g, ends = gate(["INCOMPLETE"], append_states=["COMPLETE"])
    g.on_started()
    assert run(g.on_stopped()) is False
    assert g.on_audio(b"\x00" * 320) is True and ends[0][1] is True


def test_a_slow_or_failed_prediction_never_hangs_the_turn():
    g, ends = gate(["SLOW"])
    assert run(g.on_stopped()) is True and g.timeouts == 1 and g.analyzer.cleared == 1
    g2, _ = gate([RuntimeError("onnx")])
    assert run(g2.on_stopped()) is True and g2.timeouts == 1


def test_audio_is_fed_with_the_vads_speaking_flag():
    g, _ = gate(["COMPLETE"])
    g.on_audio(b"\x00" * 320)
    g.on_started()
    g.on_audio(b"\x00" * 640)
    run(g.on_stopped())
    g.on_audio(b"\x00" * 320)
    assert g.analyzer.audio == [(320, False), (640, True), (320, False)]


# ---------------------------------------------------------------- the bridge: gaps from the real last sound
def bridge_stub(clock, hint=None):
    return types.SimpleNamespace(turn=None, turn_log=[], nat={}, clock=clock, turn_end_hint=hint, eot_ms=[],
                                 _over_sarah=False)


def test_the_turn_gap_counts_from_the_callers_real_last_sound():
    c = Clock(200.0)
    b = bridge_stub(c, hint=199.5)                        # Smart Turn held a pause: the turn ended 0.5 s after
    agent.TurnBridge._new_turn(b)
    assert b.turn["end"] == 199.5 and b.eot_ms == [500] and b.turn_end_hint is None
    plain = bridge_stub(c)                                # the plain VAD: its pause (0.7 s)
    agent.TurnBridge._new_turn(plain)
    assert round(plain.turn["end"], 2) == 199.3 and plain.eot_ms == [700]


def test_turn_metrics_give_the_median_and_the_gates_counts():
    b = types.SimpleNamespace(eot_ms=[300, 250, 1500, 260, 280],
                              turn_gate=types.SimpleNamespace(holds=2, timeouts=1))
    m = agent.TurnBridge.turn_metrics(b)
    assert m == {"eot_ms_median": 280, "eot_ms_max": 1500, "smart_holds": 2, "smart_timeouts": 1}
    assert agent.TurnBridge.turn_metrics(types.SimpleNamespace(eot_ms=[], turn_gate=None)) == {}


# ---------------------------------------------------------------- wiring
def test_no_analyzer_when_turned_off_or_the_model_is_missing(monkeypatch):
    assert agent.make_turn_analyzer({"turn_detector": "vad"}) is None
    monkeypatch.setattr(agent, "smart_turn_session", lambda cfg=None: None)
    assert agent.make_turn_analyzer({}) is None


def test_the_session_loader_records_why_and_never_raises(monkeypatch):
    saved = dict(agent.SMART_TURN)
    try:
        agent.SMART_TURN.update({"session": None, "ok": None, "why": None})
        assert agent.smart_turn_session({}) is None      # pipecat isn't installed here: the plain VAD
        assert agent.SMART_TURN["ok"] is False and agent.SMART_TURN["why"]
        assert agent.smart_turn_session({}) is None      # tried once per process
    finally:
        agent.SMART_TURN.clear()
        agent.SMART_TURN.update(saved)


def test_services_carry_the_calls_analyzer_only_when_there_is_one(monkeypatch):
    monkeypatch.setattr(agent, "make_stt", lambda ps, cfg=None, ctx=None: "stt")
    monkeypatch.setattr(agent, "tts_service", lambda cfg, ctx=None: "tts")
    monkeypatch.setattr(agent, "make_turn_analyzer", lambda cfg: "turn")
    assert asyncio.run(agent.build_services({})) == {"stt": "stt", "tts": "tts", "turn": "turn"}
    monkeypatch.setattr(agent, "make_turn_analyzer", lambda cfg: None)
    assert asyncio.run(agent.build_services({})) == {"stt": "stt", "tts": "tts"}


def test_the_pipeline_puts_the_gate_between_the_vad_and_speech_to_text():
    src = inspect.getsource(agent.build_pipeline)
    for must in ("TurnGate(analyzer", "vad_stage(cfg, stop_s=ts[\"vad_stop_s\"])", "class Gate(FrameProcessor)",
                 "*vad_and_gate, stt, bp", "bridge.turn_end_hint = speech_end", "FrameDirection.DOWNSTREAM"):
        assert must in src, must
    assert "smart_turn_session(cfg)" in inspect.getsource(agent.warm_models)
    assert "\"turn_detector\": self.turn_detector" in inspect.getsource(agent.TurnBridge.closed)
