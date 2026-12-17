"""BYE-TURN 17 Dec (CALL-TEST bench 'goodbye'): after 'No thanks, we're not interested. Bye.' Smart Turn held the turn
~1.5 s before the words were even transcribed, so her goodbye came ~3 s later on whisper. A goodbye / opt-out now ends
the caller's turn at once: Scribe's partial words, or on whisper the held turn transcribed early (and those words
reused by the transcription, never whisper twice). Stand-ins only (pipecat is not installed here)."""
import asyncio
import inspect

from leadbot.voice import agent
from leadbot.voice.naturalness import farewell


class Clock:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


class Analyzer:
    """Smart Turn stand-in that always hears an unfinished sentence (the hold this is about)."""

    def __init__(self):
        self.asked = 0
        self.cleared = 0

    def update_vad_start_secs(self, s):
        pass

    def append_audio(self, audio, is_speech):
        return "INCOMPLETE"

    async def analyze_end_of_turn(self):
        self.asked += 1
        return "INCOMPLETE", None

    def clear(self):
        self.cleared += 1


def gate(words=None, early=None):
    ends = []
    box = {"words": words}
    c = Clock()
    g = agent.TurnGate(Analyzer(), 0.25, 1.5, clock=c, on_end=lambda at, held: ends.append(held),
                       quick=lambda: box["words"], quick_s=0.6)
    g.early = early
    return g, ends, c, box


SPEECH = b"\x10\x00" * 16000                              # 1 s of (non-zero) audio


def test_goodbye_and_opt_out_words_are_recognised():
    for t in ("No thanks, we're not interested. Bye.", "Bye.", "bye-bye", "Okay, cheers, bye now.", "Goodbye",
              "Not today, take me off your list", "Please don't call again.", "Have a good day.", "No thanks."):
        assert farewell(t), t
    for t in ("Yes, go on.", "No, go on.", "Hang on, let me get a pen", "We do use a couple of firms,",
              "Who is this?", "", None, "Bye the way we do use a few firms"):
        assert not farewell(t), t


def test_scribe_words_saying_goodbye_end_the_turn_at_the_first_pause():
    g, ends, c, _ = gate(words="No thanks, we're not interested. Bye.")
    assert g.on_started(0.2) is True
    assert asyncio.run(g.on_stopped()) is True            # no hold, no prediction
    assert ends == [False] and g.bye_ends == 1 and g.analyzer.asked == 0 and not g.holding


def test_unfinished_words_are_still_held_and_a_goodbye_said_later_releases_at_once():
    g, ends, c, box = gate(words="We do use a couple of firms,")
    g.on_started(0.2)
    assert asyncio.run(g.on_stopped()) is False and g.holding     # mid-sentence: held, as before
    c.t += 0.1
    assert g.on_audio(b"\x00" * 640) is False
    box["words"] = "We do use a couple of firms, but no thanks, bye."   # Scribe's next partial
    c.t += 0.05
    assert g.on_audio(b"\x00" * 640) is True and ends == [True] and g.bye_ends == 1


def test_switched_off_the_goodbye_waits_for_smart_turn_as_before():
    g, ends, c, _ = gate(words="Bye.")
    g.bye_on = False
    g.on_started(0.2)
    assert asyncio.run(g.on_stopped()) is False and g.holding and g.analyzer.asked == 1


def test_whisper_the_held_turn_is_transcribed_early_and_a_goodbye_ends_it():
    heard = []

    def early(pcm):
        heard.append(len(pcm))
        return " No thanks, we're not interested. Bye. "

    async def scenario():
        g, ends, c, _ = gate(words=None, early=early)
        g.on_started(0.2)
        g.on_audio(SPEECH)                                # their words go into the turn's audio
        assert await g.on_stopped() is False and g.holding     # Smart Turn: not finished -> held ...
        for _ in range(50):                               # ... while whisper hears it (a thread)
            await asyncio.sleep(0.01)
            if g.early_words:
                break
        assert g.early_words == "No thanks, we're not interested. Bye."
        c.t += 0.02
        assert g.on_audio(b"\x00" * 640) is True and ends == [True] and g.bye_ends == 1
        assert await g.reuse_words() == "No thanks, we're not interested. Bye."    # the transcription reuses them
        assert await g.reuse_words() is None              # ... once
        return heard
    assert asyncio.run(scenario()) and heard[0] >= len(SPEECH)


def test_whisper_early_words_that_are_no_goodbye_change_nothing():
    async def scenario():
        g, ends, c, _ = gate(words=None, early=lambda pcm: "We do use a couple of firms,")
        g.on_started(0.2)
        g.on_audio(SPEECH)
        assert await g.on_stopped() is False
        await asyncio.sleep(0.05)
        c.t += 0.1
        assert g.on_audio(b"\x00" * 640) is False and g.holding and ends == []
        c.t += 2.0                                        # the silence cap ends it, as before
        assert g.on_audio(b"\x00" * 640) is True
        assert await g.reuse_words() == "We do use a couple of firms,"   # ... and whisper is not run twice
    asyncio.run(scenario())


def test_early_words_of_a_turn_that_carried_on_are_dropped():
    gate_box = {}

    def early(pcm):
        g = gate_box["g"]
        g.on_started(0.2)                                 # they carry on while whisper works
        return "Bye."

    async def scenario():
        g, ends, c, _ = gate(words=None, early=early)
        gate_box["g"] = g
        g.on_started(0.2)
        g.on_audio(SPEECH)
        assert await g.on_stopped() is False
        await asyncio.sleep(0.05)
        assert g.early_words is None and ends == []       # stale: the turn went on
    asyncio.run(scenario())


def test_no_early_transcription_when_scribe_gives_words():
    calls = []

    async def scenario():
        g, ends, c, _ = gate(words="We do use a couple of firms,", early=lambda pcm: calls.append(1) or "")
        g.on_started(0.2)
        g.on_audio(SPEECH)
        assert await g.on_stopped() is False
        await asyncio.sleep(0.05)
    asyncio.run(scenario())
    assert calls == []


def test_the_transcription_waits_for_early_words_still_on_their_way():
    import threading
    go = threading.Event()

    def early(pcm):                                       # whisper slower than Smart Turn's hold
        go.wait(2)
        return "Not interested, bye."

    async def scenario():
        g, ends, c, _ = gate(words=None, early=early)
        g.on_started(0.2)
        g.on_audio(SPEECH)
        assert await g.on_stopped() is False
        c.t += 2.0
        assert g.on_audio(b"\x00" * 640) is True        # the cap ends the turn before whisper is done
        later = asyncio.get_running_loop().call_later(0.05, go.set)
        assert await g.reuse_words() == "Not interested, bye."     # ... and its words are waited for, not redone
        later.cancel()
    asyncio.run(scenario())


def test_no_reuse_once_they_spoke_again():
    async def scenario():
        g, ends, c, _ = gate(words=None, early=lambda pcm: "Bye.")
        g.on_started(0.2)
        g.on_audio(SPEECH)
        assert await g.on_stopped() is False
        g.on_started(0.2)                                 # they carried on: a longer turn, transcribed as usual
        assert await g.reuse_words() is None
    asyncio.run(scenario())


def test_wired_into_the_pipeline_and_the_whisper_service():
    src = inspect.getsource(agent.build_pipeline)
    assert "gate.bye_on = bye_turn_on(cfg)" in src and "gate.early = " in src
    assert "stt.leadbot_reuse = gate.reuse_words" in src
    ms = inspect.getsource(agent.make_stt)
    assert "leadbot_reuse = None" in ms and "await take() if callable(take)" in ms
    assert agent.bye_turn_on({}) is True and agent.bye_turn_on({"bye_turn": "off"}) is False
