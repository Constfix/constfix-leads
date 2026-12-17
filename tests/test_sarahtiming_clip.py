"""SARAH-TIMING 18 Dec (robot call #194, release 2204): the caller's 'Bye.' came under Sarah's 0.95 s 'Got it.' clip.
The EchoGuard silences the line while she is audible unless it is a barge-in, and a short 'Bye.' is no barge-in - so
it was never heard: 'still there?' 6 s later, the close only after a second 'Bye now.'. Now, when a short piece of her
audio (<= SHORT_PLAY_S) ends, the caller's words under it (frames clearly over the echo her own audio should have
made) come through after all. Her echo itself never does; nothing is replayed before the echo path is measured.
Fake data only (synthetic audio)."""
import math
import struct

from leadbot.voice import hearing

RATE = 16000
FRAME = 0.02


class Clock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


class Model:
    """EchoModel stand-in: the echo the line should carry is `echo` dBFS while she plays (None: not measured)."""

    def __init__(self, echo=-50.0):
        self.echo = echo

    def expected(self, t):
        return self.echo

    def add_line(self, t, lv):
        pass

    def metrics(self):
        return {}


def tone(dbfs: float, secs: float = FRAME, hz: float = 300.0) -> bytes:
    n = int(secs * RATE)
    amp = 32768.0 * 10 ** (dbfs / 20.0) * math.sqrt(2)
    return b"".join(struct.pack("<h", max(-32768, min(32767, int(amp * math.sin(2 * math.pi * hz * i / RATE)))))
                    for i in range(n))


def feed(g, clk, dbfs, secs):
    out = []
    for _ in range(int(round(secs / FRAME))):
        out.append(g.frame(tone(dbfs), RATE))
        clk.t += FRAME
    return out


def _guard(until, echo=-50.0, model=True):
    clk = Clock()
    g = hearing.EchoGuard({}, audible=lambda now: now < until, clock=clk, model=Model(echo) if model else None)
    return g, clk


def test_robot_194_a_bye_under_her_short_clip_comes_through_when_it_ends():
    g, clk = _guard(1.3)                                  # 'Got it.' 0.95 s + echo tail: audible 1.3 s
    feed(g, clk, -50, 0.6)                                # her echo only
    got = feed(g, clk, -36, 0.25)                         # 'Bye.' under it: short, no barge-in
    assert not any(b for _, b in got) and all(o == b"\x00" * len(tone(-36)) for o, _ in got)
    feed(g, clk, -50, 0.45)                               # (their word ended; her echo tail)
    clk.t = 1.31
    out, barge = g.frame(tone(-60), RATE)                 # she is no longer audible
    assert not barge and len(out) >= len(tone(-36)) * 12  # 'Bye.' goes on to the VAD with this frame
    assert g.metrics()["echo_short_replays"] == 1


def test_her_echo_alone_is_never_replayed():
    g, clk = _guard(1.3)
    feed(g, clk, -50, 1.3)
    clk.t = 1.31
    pcm = tone(-60)
    assert g.frame(pcm, RATE) == (pcm, False)
    assert "echo_short_replays" not in g.metrics()


def test_nothing_is_replayed_after_a_long_utterance_or_before_the_echo_is_measured():
    g, clk = _guard(4.0)                                  # a long sentence of hers: the barge-in rules decide
    feed(g, clk, -50, 3.5)
    feed(g, clk, -36, 0.25)
    feed(g, clk, -50, 0.25)
    clk.t = 4.01
    pcm = tone(-60)
    assert g.frame(pcm, RATE) == (pcm, False)
    g2, clk2 = _guard(1.3, model=False)                   # the echo path not measured yet: never
    feed(g2, clk2, -50, 0.6)
    feed(g2, clk2, -36, 0.25)
    feed(g2, clk2, -50, 0.45)
    clk2.t = 1.31
    assert g2.frame(pcm, RATE) == (pcm, False)


def test_a_blip_too_short_to_be_a_word_is_not_replayed():
    g, clk = _guard(1.3)
    feed(g, clk, -50, 0.6)
    feed(g, clk, -36, 0.1)                                # 0.1 s: a click, not a word
    feed(g, clk, -50, 0.6)
    clk.t = 1.31
    pcm = tone(-60)
    assert g.frame(pcm, RATE) == (pcm, False)

