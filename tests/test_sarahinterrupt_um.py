"""SARAH-INTERRUPT 18 Dec, lesson 8 (Teacher's #13): she waits out 'um' and half-finished sentences.

Ray's test call #22: T20 'Well, I was...' got 'Mm, okay. Did you want to ask about something in particular?'; T24
'Okay Well, as-' got 'Did you want to say something about it?' - he then had to say it again ('I said, "What else
do you do? Tell me everything."'); T30 'Um...' fired the close. #20: 'I said, um-', 'Okay. What has...'. Each was a
thinking pause after words that leave the thought open, and the turn ended at the 1.5 s turn cap. Real calls: pauses
between turns are p75 1.3-1.9 s and p90 1.7-2.3 s (11,285 home-service and 4,004 outbound calls; SARAH-TEACH: 'a
pause of 1.8-1.9 s between turns is still p75'). With limits voice.wait_out_open_words on ('robot' = robot calls +
Ray's test phone), open words wait up to OPEN_CAP_S (2.5 s) from their last sound; finished words keep the 1.5 s cap
and every fast path (a short answer, a goodbye) as before. Fake data only."""
import asyncio
import inspect
import types
from concurrent.futures import ThreadPoolExecutor

import yaml

from leadbot.voice import agent


class Clock:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


class Unsure:
    """Smart Turn stand-in: never sure the turn is finished (a thinking pause), so the turn cap decides."""

    def __init__(self):
        self._audio_buffer = []
        self._model_executor = ThreadPoolExecutor(max_workers=1)

    def update_vad_start_secs(self, s):
        pass

    def append_audio(self, audio, is_speech):
        self._audio_buffer.append(audio)
        return "INCOMPLETE"

    def _process_speech_segment(self, buf):
        return "INCOMPLETE", types.SimpleNamespace(probability=0.1)

    def clear(self):
        self._audio_buffer = []


def _turn_ends_after(words, open_cap_s):
    """Seconds of silence after their last sound before the turn is over (the gate releases the VAD's 'stopped')."""
    c = Clock()
    g = agent.TurnGate(Unsure(), 0.25, 1.5, clock=c, quick=lambda: words, quick_s=0.6)
    g.open_cap_s = open_cap_s
    g.on_started(0.2)
    g.voiced_s = 1.5
    c.t += 1.0                                           # they talk
    assert asyncio.run(g.on_stopped()) is False          # Smart Turn: not finished - held
    waited = 0.25                                        # the VAD's own stop delay
    while waited < 5.0:
        c.t += 0.05
        waited += 0.05
        if g.on_audio(b"\x00" * 1600):
            return round(waited, 2), g
    return None, g


RAY = ["Well, I was...", "Okay Well, as-", "Um...", "I said, um-", "Okay. What has..."]


def test_ray_22_and_20_thinking_pauses_are_waited_out():
    for w in RAY:
        after, g = _turn_ends_after(w, agent.OPEN_CAP_S)
        assert after is not None and after >= agent.OPEN_CAP_S - 0.06, w
        assert g.open_waits == 1


def test_before_the_turn_ended_at_the_15_s_cap():
    for w in RAY:
        after, _ = _turn_ends_after(w, 0.0)              # switched off: as before
        assert after is not None and after <= 1.5 + 0.06, w


def test_finished_words_keep_the_usual_cap_and_short_answers_their_fast_path():
    after, g = _turn_ends_after("We use our own team for the blocks in Croydon.", agent.OPEN_CAP_S)
    assert after <= 1.5 + 0.06 and g.open_waits == 0
    after, _ = _turn_ends_after("Yes.", agent.OPEN_CAP_S)
    assert after <= 0.6 + 0.06                           # LATENCY's short answer, unchanged


def test_the_wait_is_bounded_by_real_turn_gaps_and_the_live_setting_is_robot_only():
    assert 2.0 <= agent.OPEN_CAP_S <= 3.0                # p90 of real gaps 1.7-2.3 s; never an endless wait
    src = inspect.getsource(agent.build_pipeline)
    assert 'gate.open_cap_s = OPEN_CAP_S if bridge.session._switch("wait_out_open_words", "robot") else 0.0' in src
    assert yaml.safe_load(open("config/limits.yaml"))["voice"]["wait_out_open_words"] == "robot"
