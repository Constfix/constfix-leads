"""SARAH-INTERRUPT 18 Dec, lesson 7: on a line with no echo of her, she stops 0.2 s into the caller's words.

Ray's test calls #20-#23: he talked over her 7, 9, 5 and 9 times (voice.quality barge-ins). Where and why, from his
transcripts: 10 were her close said again over 'Why you telling me your email?' (SARAH-FLOW has fixed that on main),
2 her opening colliding with his 'Hello?' (lesson 6), and most of the rest were lines he didn't want (pitch / proof he
hadn't asked for, 'Got it.', 'thanks') - PITCH / WORDS / ACKS. What is this lane's in every one of them: how long she
talks on over him. His line carries almost none of her echo ('line under Sarah p90' -70 / -69 dBFS), yet she needs
0.4 s of loud audio, or 0.4 s within 0.8 s of 'clear speech', before she stops - so a 'Sorry, can I just stop you
there?' / 'No, no, no' ran 0.68-0.74 s under her on the offline bench (CALL-TEST's clips, her echo -54 dB). Now (limits
voice.quick_yield_clear_line: 'robot' = robot calls + Ray's test phone) once her echo on the line is measured at or
under -60 dBFS, 0.2 s of clear speech (and speech by the speech model where it scores the line) stops her: bench 0.18 s.
Real calls: a lone 'okay' / 'yeah' lasts 0.68 s (median), so nearly all already stop her at 0.4 s - this adds only
the shortest 'mm's (lesson 4 picks her line up after them); a cough-like burst and no caller never stop her.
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


def _stops_after(line_dbfs: float, quick: bool, caller=-22.0, secs=0.6):
    """Her echo measured at line_dbfs, then the caller at `caller` dBFS: seconds of their voice before she stops."""
    clk = Clock()
    g = hearing.EchoGuard({}, audible=lambda now: True, clock=clk)
    g.quick_yield = quick
    for _ in range(50):
        g.frame(tone(line_dbfs), RATE)
        clk.t += FRAME
    for i in range(int(secs / FRAME)):
        _, b = g.frame(tone(caller), RATE)
        clk.t += FRAME
        if b:
            return round((i + 1) * FRAME, 2), g.last_rule
    return None, None


def test_ray_line_no_echo_she_stops_within_a_fifth_of_a_second():
    after, rule = _stops_after(-70.0, quick=True)
    assert after is not None and after <= hearing.QUICK_BARGE_S + 0.02 and rule == "quick"


def test_before_she_talked_on_for_the_full_barge_in_time():
    after, rule = _stops_after(-70.0, quick=False)
    assert after is not None and after >= 0.4 - 0.001 and rule == "run"


def test_a_line_with_her_echo_on_it_keeps_the_old_bar():
    after, rule = _stops_after(-45.0, quick=True)        # her echo measurable: nothing changes
    assert after is not None and after >= 0.4 - 0.001 and rule != "quick"


def test_a_tick_shorter_than_the_quick_bar_never_stops_her():
    assert _stops_after(-70.0, quick=True, secs=hearing.QUICK_BARGE_S - 0.06)[0] is None


def test_the_pipeline_sets_it_from_the_switch_and_the_live_setting_is_robot_only():
    src = inspect.getsource(agent.build_pipeline)
    assert 'guard.quick_yield = bool(bridge.session._switch("quick_yield_clear_line", "robot"))' in src
    assert yaml.safe_load(open("config/limits.yaml"))["voice"]["quick_yield_clear_line"] == "robot"
    assert hearing.QUIET_ECHO_DBFS <= -60 and hearing.QUICK_BARGE_S >= 0.2


def _pattern_stop(pattern, quick: bool, line_dbfs=-70.0):
    """pattern: [(dbfs, secs), ...] - a caller's words as loud / quiet stretches. Seconds from their first sound to
    her stop (None: never)."""
    clk = Clock()
    g = hearing.EchoGuard({}, audible=lambda now: True, clock=clk)
    g.quick_yield = quick
    for _ in range(50):
        g.frame(tone(line_dbfs), RATE)
        clk.t += FRAME
    t = 0.0
    for lv, secs in pattern:
        for _ in range(int(round(secs / FRAME))):
            _, b = g.frame(tone(lv), RATE)
            clk.t += FRAME
            t += FRAME
            if b:
                return round(t, 2)
    return None


# Ray's own interruptions (#21 turn 21 'No, no, no, no. Go back all the way.', turn 13 'Stop, stop, stop.'): short
# words with short gaps - each word ~0.2-0.3 s
NO_NO = [(-22.0, 0.2), (-70.0, 0.15)] * 4 + [(-22.0, 0.8)]
STOP_STOP = [(-22.0, 0.3), (-70.0, 0.2)] * 3


def test_ray_21_no_no_no_and_stop_stop_stop_stop_her_on_the_first_word():
    assert _pattern_stop(NO_NO, quick=True) <= 0.22
    assert _pattern_stop(STOP_STOP, quick=True) <= 0.22
    before = _pattern_stop(NO_NO, quick=False), _pattern_stop(STOP_STOP, quick=False)
    assert all(b is None or b >= 0.4 for b in before)    # before: not until the second or third word (or never)
