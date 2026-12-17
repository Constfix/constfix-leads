"""SARAH-INTERRUPT 18 Dec, lesson 3: 'Hello? Hello?' over her opening stops her.

Robot calls #250 / #285 (bug-hunt 'Hello? Hello?' 0.5 s into her opening): she said the whole 7 s opening over it
(yield 4.9 s / 6.6 s, 0 barge-ins on #285). Offline EchoGuard bench (the bench clips, her echo -30 dB, caller -22 dBFS):
never stopped. Why: the first 'Hello?' (0.38 s of voice) was too short for a barge-in, and a loud run that dies away
with no barge-in is learned as her echo - so her echo level jumped ~20 dB to the caller's own, the threshold with it,
and the second 'Hello?' could not stop her (nor anything else for seconds). Real calls (lead / SARAH-TEACH): the
person who answers speaks first in 79% of calls - a 'Hello?' over the start of her opening is the commonest overlap
there is. Now (limits voice.echo_ignores_caller_words: 'robot' | true | false) a run whose middle is clear speech
(BARGE_SURE_DB over the threshold, which her echo almost never is) is not learned as her echo once her echo has been
measured; while it is still being measured (her first ~0.5 s) everything is learned as before, so a loud echo line
never cuts her off. Bench after: stops 0.76 s after the first 'Hello?'; no false stop on echo -10 / -15 / -30 dB.
Fake data only (synthetic audio)."""
import inspect
import math
import struct

import yaml

from leadbot.voice import agent, hearing

RATE = 16000
FRAME = 0.02


class Clock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


def tone(dbfs: float, secs: float = FRAME, hz: float = 300.0) -> bytes:
    n = int(secs * RATE)
    amp = 32768.0 * 10 ** (dbfs / 20.0) * math.sqrt(2)
    return b"".join(struct.pack("<h", max(-32768, min(32767, int(amp * math.sin(2 * math.pi * hz * i / RATE)))))
                    for i in range(n))


def _feed(g, clk, level, secs):
    out = []
    for _ in range(int(round(secs / FRAME))):
        out.append(g.frame(tone(level), RATE)[1])
        clk.t += FRAME
    return any(out)


def _hello_hello(clean: bool, echo=-52.0):
    """Her opening on a quiet-echo line; 0.52 s in, 'Hello?' (0.36 s), 0.3 s pause, 'Hello?' (0.36 s), then quiet."""
    clk = Clock()
    g = hearing.EchoGuard({}, audible=lambda now: True, clock=clk)
    g.clean_echo = clean
    assert not _feed(g, clk, echo, 0.52)                 # her echo measured (26 frames)
    first = _feed(g, clk, -22.0, 0.36)                   # too short for a barge-in on its own
    pause = _feed(g, clk, echo, 0.3)
    second = _feed(g, clk, -22.0, 0.36)
    return first, pause, second, g


def test_hello_hello_over_her_opening_stops_her():
    first, pause, second, g = _hello_hello(clean=True)
    assert not first and not pause and second           # the second 'Hello?' stops her
    assert g.metrics()["echo_words_not_echo"] == 1 and g.echo_dbfs() < -45


def test_before_the_first_hello_was_learned_as_her_echo_and_locked_her_in():
    first, pause, second, g = _hello_hello(clean=False)
    assert not second and g.echo_dbfs() > -30            # the old way: her 'echo' is now the caller's voice


def test_a_loud_echo_line_is_still_learned_and_never_cuts_her_off():
    clk = Clock()
    g = hearing.EchoGuard({}, audible=lambda now: True, clock=clk)
    g.clean_echo = True
    for _ in range(40):                                  # her echo -26 dBFS from her first word (a speakerphone),
        assert not _feed(g, clk, -26.0, 0.3)             # syllables with short dips, for 12 s
        assert not _feed(g, clk, -48.0, 0.14)
    assert g.echo_dbfs() > -30 and g.barge_ins == 0


def test_only_clear_speech_is_kept_out_of_her_echo_level():
    clk = Clock()
    g = hearing.EchoGuard({}, audible=lambda now: True, clock=clk)
    g.clean_echo = True
    _feed(g, clk, -52.0, 0.6)
    thr = g.threshold()
    g.run_lv = [thr + 2.0] * 10                          # a little over the threshold: may be her echo - learned
    assert g._learn_run(thr) is True
    g.run_lv = [thr + hearing.BARGE_SURE_DB + 1.0] * 10  # clearly over: their word - not learned
    assert g._learn_run(thr) is False


def test_the_pipeline_sets_it_from_the_switch_and_the_live_setting_is_robot_only():
    src = inspect.getsource(agent.build_pipeline)
    assert 'guard.clean_echo = bool(bridge.session._switch("echo_ignores_caller_words", "robot"))' in src
    assert yaml.safe_load(open("config/limits.yaml"))["voice"]["echo_ignores_caller_words"] == "robot"
