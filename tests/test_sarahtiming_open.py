"""SARAH-TIMING 17 Dec (robot calls #185-#220, release 2204: hello_first robots heard her 1.6-3.8 s after their hello -
#185 #190 #194 #196 #206 #220): the callee's greeting before the opening is not a sentence for Smart Turn to judge. A
short greeting ('Hello?', 'Hello there!') is over after greet_pause_s (0.5 s) of silence; before, an 'unfinished' verdict
(no partial words on whisper; 'Hello there!' is no short answer on Scribe) held it to the 1.5 s turn cap. Call bench
'Hello there!' (Smart Turn p=0.05): opening 1.74 s -> 0.72 s after it, Scribe and whisper paths. Fake data only."""
import asyncio
import inspect

from leadbot.voice import agent
from leadbot.voice.naturalness import turn_settings


class Clock:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


class FakeAnalyzer:
    """Smart Turn stand-in: analyze_end_of_turn answers from `answers`; append_audio never ends the turn itself."""

    def __init__(self, answers=()):
        self.answers = list(answers)
        self.cleared = 0

    def update_vad_start_secs(self, s):
        pass

    def append_audio(self, audio, is_speech):
        return "INCOMPLETE"

    async def analyze_end_of_turn(self):
        return (self.answers.pop(0) if self.answers else "COMPLETE"), None

    def clear(self):
        self.cleared += 1


def _gate(answers, clock, greeting=True, words=None):
    ends = []
    g = agent.TurnGate(FakeAnalyzer(answers), 0.25, 1.5, clock=clock,
                       on_end=lambda at, held: ends.append((round(at, 2), held)), quick=lambda: words, quick_s=0.6)
    ts = turn_settings({})
    g.greeting = (lambda: greeting) if not callable(greeting) else greeting
    g.greet_s, g.greet_voice_s = ts["greet_pause_s"], ts["greet_voice_s"]
    return g, ends


def _greet(g, c, voice_s=0.8):
    """The callee's greeting: voice_s of voice, then the VAD's short pause (held by Smart Turn)."""
    g.on_started(0.2)
    for _ in range(int((voice_s - 0.2) / 0.02)):
        g.on_audio(b"\x00" * 640)                         # 20 ms frames while they talk
    c.t += voice_s
    return asyncio.run(g.on_stopped())


def _silence_until(g, c, t_end, step=0.02):
    """Silence frames until t_end; the clock time the gate released the turn, or None."""
    while c.t < t_end - 1e-9:
        c.t = round(c.t + step, 4)
        if g.on_audio(b"\x00" * 640):
            return c.t
    return None


# ---------------------------------------------------------------- 1. their 'Hello?' -> the opening, without the cap
def test_greeting_settings_default_and_clamps():
    ts = turn_settings({})
    assert ts["greet_pause_s"] == 0.5 and ts["greet_voice_s"] == 2.0
    assert turn_settings({"greet_pause_s": 0})["greet_pause_s"] == 0.0              # off: the usual rules
    assert turn_settings({"greet_pause_s": 0.05})["greet_pause_s"] == 0.35          # never inside the VAD's pause
    assert turn_settings({"greet_pause_s": 9})["greet_pause_s"] == 1.5              # never past the cap
    assert turn_settings({"greet_voice_s": 99})["greet_voice_s"] == 4.0


def test_a_hello_smart_turn_holds_is_over_after_the_greeting_pause_not_the_cap():
    c = Clock(100.0)
    g, ends = _gate(["INCOMPLETE"], c)                    # 'Hello there!': Smart Turn p=0.05 on the bench voice
    assert _greet(g, c) is False and g.holding            # held at the VAD's short pause (their last sound 100.55)
    released = _silence_until(g, c, 102.0)
    assert released is not None and abs(released - (100.55 + 0.5)) < 0.03     # 0.5 s of silence, not 1.5 s
    assert ends == [(100.55, True)] and g.greet_ends == 1 and g.timeouts == 0 and g.analyzer.cleared == 1


def test_after_the_opening_the_same_pause_is_held_as_before():
    c = Clock(100.0)
    g, ends = _gate(["INCOMPLETE"], c, greeting=False)    # the opening was said: an ordinary turn
    _greet(g, c)
    released = _silence_until(g, c, 103.0)
    assert abs(released - (100.55 + 1.5)) < 0.03 and g.greet_ends == 0 and g.timeouts == 1


def test_a_long_greeting_or_one_that_leaves_the_thought_open_waits_as_before():
    c = Clock(100.0)
    g, _ = _gate(["INCOMPLETE"], c)
    _greet(g, c, voice_s=3.0)                             # 'Good afternoon, Oakfield Property Management, Jane ...'
    assert abs(_silence_until(g, c, 105.0) - (102.75 + 1.5)) < 0.03 and g.greet_ends == 0
    c2 = Clock(100.0)
    g2, _ = _gate(["INCOMPLETE"], c2, words="Hello, Oakfield and")
    _greet(g2, c2)
    assert abs(_silence_until(g2, c2, 103.0) - (100.55 + 1.5)) < 0.03 and g2.greet_ends == 0


def test_they_carry_on_inside_the_greeting_pause_one_turn():
    c = Clock(100.0)
    g, ends = _gate(["INCOMPLETE", "COMPLETE"], c)
    _greet(g, c, voice_s=0.6)                             # 'Hello,'
    assert _silence_until(g, c, c.t + 0.2) is None        # 0.45 s of silence in all: still theirs
    assert g.on_started(0.2) is False                     # '... Oakfield.' - the same turn goes on
    c.t += 0.8
    assert asyncio.run(g.on_stopped()) is True and len(ends) == 1


def test_the_greeting_flag_off_means_the_old_rules():
    c = Clock(100.0)
    g, _ = _gate(["INCOMPLETE"], c)
    g.greet_s = 0.0
    _greet(g, c)
    assert abs(_silence_until(g, c, 103.0) - (100.55 + 1.5)) < 0.03


def test_the_pipeline_tells_the_gate_whether_the_opening_was_said():
    src = inspect.getsource(agent.build_pipeline)
    assert 'gate.greeting = lambda: getattr(bridge, "opened_at", None) is None' in src
    assert 'gate.greet_s = ts.get("greet_pause_s", 0.0)' in src
    assert '"greet_ends"' in inspect.getsource(agent.TurnBridge.turn_metrics)
