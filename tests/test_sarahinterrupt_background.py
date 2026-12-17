"""SARAH-INTERRUPT 18 Dec, lesson 2 (SARAH-TIMING's fix, handed to this lane): a background voice in the first second
of her answer no longer stops her. Call bench 'background' (whisper path): an office voice 18 dB under the caller
began as her answer started; TIMING4's quieter carry-on barge-in took it for the caller carrying on, she yielded and
answered the same turn again. Once the caller's own level is known (2+ turns), the carry-on rule needs the voice's
loud end (90th percentile, as the segment screen measures a background voice) within background_db (12 dB) of it.
Unlike a per-frame floor, the caller carrying on quietly - quiet syllables between louder ones - still stops her.
limits voice.barge_ignores_background: 'robot' (robot calls only) | true | false. Fake data only (synthetic audio)."""
import inspect
import math
import struct
from types import SimpleNamespace as NS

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


def _carry(levels, floor):
    """Her echo at ~-52 dBFS (barge-in threshold -42), then the caller's line at `levels` (cycled), in her answer's
    first second (relaxed). Did it stop her?"""
    clk = Clock(0.0)
    g = hearing.EchoGuard({}, audible=lambda now: True, clock=clk, relaxed=lambda now: True,
                          caller_floor=lambda: floor)
    for _ in range(50):
        g.frame(tone(-52), RATE)
        clk.t += FRAME
    got = []
    for i in range(15):
        got.append(g.frame(tone(levels[i % len(levels)]), RATE)[1])
        clk.t += FRAME
    return any(got), g


def test_a_background_voice_in_her_first_second_does_not_stop_her():
    stopped, g = _carry([-44], floor=-22.0 - 12.0)       # caller at -22 (p90): -44 is someone else in the room
    assert stopped is False and g.metrics()["echo_background_held"] >= 1


def test_the_caller_carrying_on_quietly_still_stops_her():
    assert _carry([-30], floor=-22.0 - 12.0)[0] is True  # within 12 dB of their own voice: them
    assert _carry([-44], floor=None)[0] is True          # their level not known yet (or switched off): as before


def test_their_quiet_syllables_between_louder_ones_still_count():
    # one frame in three near their own level, the rest quiet: a per-frame floor at -34 counts only 0.13 s of it in
    # the 0.4 s window (no stop); the voice's loud end (-26) is the caller's, so she yields
    assert _carry([-26, -40, -40], floor=-22.0 - 12.0)[0] is True


def test_the_bridge_gives_the_floor_once_the_callers_level_is_known_and_only_with_the_switch():
    b = NS(echo=hearing.echo_settings({}), caller_levels=[-22.0], _bg_barge_on=True)
    assert agent.TurnBridge.caller_floor(b) is None      # one turn: not known
    b.caller_levels = [-22.0, -24.0]
    assert agent.TurnBridge.caller_floor(b) == -23.0 - 12.0
    b.echo = hearing.echo_settings({"background_db": 0})
    assert agent.TurnBridge.caller_floor(b) is None      # background_db 0: off
    b = NS(echo=hearing.echo_settings({}), caller_levels=[-22.0, -24.0], _bg_barge_on=None,
           session=NS(_switch=lambda key, default: False if key == "barge_ignores_background" else default))
    assert agent.TurnBridge.caller_floor(b) is None      # the switch off (a real call while it is 'robot')
    b = NS(echo=hearing.echo_settings({}), caller_levels=[-22.0, -24.0], _bg_barge_on=None,
           session=NS(_switch=lambda key, default: key == "barge_ignores_background"))
    assert agent.TurnBridge.caller_floor(b) == -35.0


def test_the_pipeline_hands_the_guard_the_callers_floor_and_the_live_setting_is_robot_only():
    assert "caller_floor=bridge.caller_floor)" in inspect.getsource(agent.build_pipeline)
    assert yaml.safe_load(open("config/limits.yaml"))["voice"]["barge_ignores_background"] == "robot"


# ---------------------------------------------------------------- lesson 5: every barge-in rule, and her opening
def _barge(level, floor, secs=0.8):
    """Her echo measured (~-52 dBFS), then a voice at `level` for `secs` while she talks (not her answer's first
    second: the ordinary barge-in rules). Did it stop her?"""
    clk = Clock(0.0)
    g = hearing.EchoGuard({}, audible=lambda now: True, clock=clk, relaxed=lambda now: False,
                          caller_floor=lambda: floor)
    for _ in range(50):
        g.frame(tone(-52), RATE)
        clk.t += FRAME
    got = []
    for _ in range(int(secs / FRAME)):
        got.append(g.frame(tone(level), RATE)[1])
        clk.t += FRAME
    return any(got), g


def test_robot_call_297_a_background_voice_no_longer_cuts_her_off_by_the_ordinary_rules():
    stopped, g = _barge(-38, floor=-22.0 - 12.0)         # 16 dB under the caller: over the barge-in threshold (-42)
    assert stopped is False and g.metrics()["echo_background_held"] >= 1 and g.barge_ins == 0
    assert _barge(-38, floor=None)[0] is True            # the caller's level not known (or off): as before


def test_the_caller_still_stops_her_and_a_quieter_caller_too():
    assert _barge(-22, floor=-34.0)[0] is True           # their own level
    assert _barge(-31, floor=-34.0)[0] is True           # 9 dB quieter than usual: still them


def test_during_her_opening_the_callers_greeting_gives_their_level():
    b = NS(echo=hearing.echo_settings({}), caller_levels=[-21.0], _bg_barge_on=True, _opening_live=True)
    assert agent.TurnBridge.caller_floor(b) == -33.0     # 'Hello, Oakfield.' heard before the opening
    b._opening_live = False
    assert agent.TurnBridge.caller_floor(b) is None      # after the opening: two turns, as before
