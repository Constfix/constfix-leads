"""TIMING4 17 Dec: mid-sentence pauses. LATENCY's clips: Smart Turn said 'finished' 290-650 ms into a mid-sentence
pause (5 runs in 10); live robot call #3 (release 1818): Sarah talked 2.5 s over the caller after '... to be honest.'
- they carried on 'Send your details ...'. (a) fewer false ends: an unsure 'finished' waits a moment, open words wait
longer, LATENCY's short-answer fast paths unchanged; (b) the caller carrying on: she yields (even quietly, in her
answer's first second), and the whole sentence is answered once. Stand-ins only, fake data."""
import asyncio
import inspect
import math
import struct
import types
from concurrent.futures import ThreadPoolExecutor

from leadbot.voice import agent, calls, consent, hearing
from leadbot.voice import session as S

RATE = 16000
FRAME = 0.02


class Clock:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


class ProbAnalyzer:
    """Smart Turn stand-in with its probability (Pipecat 1.18's private segment API, as TurnGate._analyze uses it)."""

    def __init__(self, answers):
        self.answers = list(answers)                     # (state, probability)
        self._audio_buffer = []
        self._model_executor = ThreadPoolExecutor(max_workers=1)
        self.cleared = 0

    def update_vad_start_secs(self, s):
        pass

    def append_audio(self, audio, is_speech):
        self._audio_buffer.append(audio)
        return "INCOMPLETE"

    def _process_speech_segment(self, buf):
        state, p = self.answers.pop(0) if self.answers else ("COMPLETE", 0.99)
        return state, types.SimpleNamespace(probability=p)

    def clear(self):
        self.cleared += 1
        self._audio_buffer = []


def gate(answers, words=None, asked=False, voiced=None, clock=None):
    ends = []
    c = clock or Clock()
    g = agent.TurnGate(ProbAnalyzer(answers), 0.25, 1.5, clock=c, on_end=lambda at, held: ends.append(held),
                       quick=(lambda: words), quick_s=0.6)
    g.asked, g.nowords_s, g.short_voice_s = (lambda: asked), 0.9, 0.8
    if voiced is not None:
        g.voiced_s = voiced
    return g, ends, c


def run(coro):
    return asyncio.run(coro)


# ------------------------------------------------------------ (a) fewer false ends
def test_an_unsure_finished_waits_a_moment_and_the_sentence_carries_on():
    g, ends, c = gate([("COMPLETE", 0.62), ("COMPLETE", 0.95)], voiced=2.5)
    g.on_started(0.2)
    g.voiced_s = 2.5
    assert run(g.on_stopped()) is False and g.soft and g.soft_holds == 1     # 290-650 ms 'finished': not yet
    assert g.analyzer.cleared == 0                       # its audio kept: the whole sentence is judged next time
    c.t += 0.2
    assert g.on_audio(b"\x00" * 640) is False
    assert g.on_started(0.2) is False and g.soft_saves == 1                  # they carried on: the same turn
    c.t += 2.0
    assert run(g.on_stopped()) is True and ends == [False] and g.probs == [0.62, 0.95]


def test_an_unsure_finished_with_nobody_carrying_on_ends_after_the_short_wait():
    g, ends, c = gate([("COMPLETE", 0.6)], voiced=2.5)
    g.on_started(0.2)
    g.voiced_s = 2.5
    assert run(g.on_stopped()) is False
    c.t += agent.SOFT_WAIT_S - 0.01
    assert g.on_audio(b"\x00" * 640) is False
    c.t += 0.02
    assert g.on_audio(b"\x00" * 640) is True and ends == [True] and g.analyzer.cleared == 1
    assert agent.SOFT_WAIT_S <= 0.4                      # at most this on top of an unsure end


def test_sure_ends_and_latencys_fast_paths_add_nothing():
    for answers, kw in (([("COMPLETE", 0.9)], {}),                         # sure
                        ([("COMPLETE", 0.55)], {"words": "Yes."}),         # a whole short answer
                        ([("COMPLETE", 0.55)], {"words": "Who's calling?"}),   # a question to her
                        ([("COMPLETE", 0.55)], {"asked": True, "voiced": 0.4})):   # no words: a short reply
        g, ends, _ = gate(answers, **kw)
        g.on_started(0.2)
        if "voiced" in kw:
            g.voiced_s = kw["voiced"]
        assert run(g.on_stopped()) is True and ends == [False], (answers, kw)


def test_open_words_wait_like_an_unfinished_sentence_even_when_the_model_is_sure():
    g, _, c = gate([("COMPLETE", 0.97)], words="We look after forty blocks, to be honest.")
    g.on_started(0.2)
    assert run(g.on_stopped()) is False
    c.t += agent.SOFT_WAIT_S + 0.1
    assert g.on_audio(b"\x00" * 640) is False            # open: no short wait
    c.t = 100.0 + 1.5 - 0.25
    assert g.on_audio(b"\x00" * 640) is True             # the turn cap, as for any unfinished sentence


def test_what_leaves_a_thought_open():
    for w in ("to be honest.", "and", "We do, but", "I think the", "so um", "we'll send it,", "well..."):
        assert agent.leaves_open(w), w
    for w in ("Yes.", "Go on.", "We use our own team.", "That's it.", "Who is this?", "", None):
        assert not agent.leaves_open(w), w


# ------------------------------------------------------------ (b) the caller carries on
def _bridge(ctx, clk, llm=None):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    n = ctx.db.scalar("SELECT COUNT(*) FROM call_consent")
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES (?, 'Oak Block Management', 'ok', 0, 'landline', 1, 'x', "
                        "datetime('now'))", (f"+44207946096{n}",))
    tok = f"tok4{cid}"
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                  "VALUES (?, ?, 'sip', 'c1', 0, 'dialing', datetime('now'))", (cid, tok))
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=llm or (lambda s, u: "Lovely. Who looks after it?"), clock=clk,
                         cfg={"tts_provider": "piper", "fillers": 0})
    b.defer = lambda fn: None
    b.media_started()
    b.mark_opened()
    return b


def _turn(b, clk, start, end, words=None):
    clk.t = start
    b.vad_started()
    clk.t = end
    b.vad_stopped()
    if words is not None:
        b.turn_heard(words)


def test_robot_call_3_carrying_on_before_her_answer_is_out_is_one_turn(ctx):
    clk = Clock(10.0)
    b = _bridge(ctx, clk)
    _turn(b, clk, 10.0, 13.0, "We look after about forty blocks, to be honest.")
    assert b.carry_window(13.5) == "pending"
    clk.t = 13.8
    b.vad_started()                                      # 'Send your details ...' 0.8 s later
    assert b.carry is not None and b.carry["how"] == "pending" and b.carry_ons == 1
    clk.t = 15.5
    b.vad_stopped()
    assert b.carry["stopped_at"] == 15.5
    how, rest = b.carry_text("Send your details to the office.")
    assert how == "rejoin" and rest == "Send your details to the office." and b.cut and b.carry is None


def test_her_held_answer_waits_for_the_rest_and_goes_on_if_it_was_heard_already(ctx):
    clk = Clock(10.0)
    b = _bridge(ctx, clk)
    _turn(b, clk, 10.0, 13.0)                            # words not back yet
    clk.t = 13.3
    b.vad_started()
    assert b.carry["skip"]                               # the next words are the first part
    assert b.carry_text("Yes, I look after the contractors here. Go on.") == \
        ("turn", "Yes, I look after the contractors here. Go on.")
    clk.t = 13.6
    b.vad_stopped()

    async def tick(s):
        clk.t += s
        if clk.t >= 14.0:
            assert b.carry_settled() == "go"             # the rest ('on.') was heard already: her answer goes on
    waited = asyncio.run(b.hold_for_carry(sleep=tick))
    assert 0.35 <= waited <= 0.5 and b.carry is None and not b.cut
    b.carry = None
    assert asyncio.run(b.hold_for_carry()) == 0.0        # nobody carried on: no wait at all


def test_carrying_on_as_her_answer_starts_makes_her_yield_and_after_a_second_it_is_a_barge_in(ctx):
    clk = Clock(10.0)
    b = _bridge(ctx, clk)
    _turn(b, clk, 10.0, 13.0, "We look after about forty blocks, to be honest.")
    clk.t = 15.0
    b.audio_started()
    b.audio_out(int(3.0 * RATE) * 2, RATE)               # her answer, heard from 15.15
    assert b.carry_window(15.6) == "playing" and b.carry_window(16.3) is None
    clk.t = 15.6
    b.start_carry("playing")
    assert b.cut and b.carry_yields == 1 and b.carry_text("Send your details.")[0] == "rejoin"


def test_a_new_turn_long_after_is_never_a_carry_on(ctx):
    clk = Clock(10.0)
    b = _bridge(ctx, clk)
    _turn(b, clk, 10.0, 13.0, "Yes.")
    clk.t = 13.0 + agent.CARRY_PENDING_S + 0.1
    b.vad_started()
    assert b.carry is None


def test_rejoin_takes_back_their_first_part_and_her_dropped_answer(ctx):
    clk = Clock(10.0)
    b = _bridge(ctx, clk)
    s = b.session
    s.opening()
    s.hear("We look after about forty blocks, to be honest. Send your")
    assert s.transcript[-1]["who"] == "ai" and s.turns == 1
    joined = s.rejoin("Send your details to the office.")
    assert joined == "We look after about forty blocks, to be honest. Send your details to the office."
    assert [t["who"] for t in s.transcript] == ["ai"] and s.turns == 0
    assert S.join_words("Yes, go on.", "on.") == "Yes, go on."
    assert S.join_words("I look after", "the contractors") == "I look after the contractors"


# ------------------------------------------------------------ (b) the guard: a quiet carry-on stops her
def tone(dbfs: float, secs: float = FRAME, hz: float = 300.0) -> bytes:
    n = int(secs * RATE)
    amp = 32768.0 * 10 ** (dbfs / 20.0) * math.sqrt(2)
    return b"".join(struct.pack("<h", max(-32768, min(32767, int(amp * math.sin(2 * math.pi * hz * i / RATE)))))
                    for i in range(n))


def test_in_her_answers_first_second_a_quiet_carry_on_stops_her():
    for relaxed, barge in ((True, True), (False, False)):
        clk = Clock(0.0)
        g = hearing.EchoGuard({}, audible=lambda now: True, clock=clk, relaxed=lambda now, r=relaxed: r)
        for _ in range(50):                              # her echo measured at ~-52 dBFS: threshold -42
            g.frame(tone(-52), RATE)
            clk.t += FRAME
        got = []
        for _ in range(15):                              # their voice at -44: under the barge-in threshold (-42)
            got.append(g.frame(tone(-44), RATE)[1])
            clk.t += FRAME
        assert any(got) is barge, relaxed
        if barge:
            assert g.last_rule == "carry_on" and got.index(True) * FRAME <= hearing.CARRY_BARGE_S + 0.05


# ------------------------------------------------------------ the pipeline
def test_the_pipeline_answers_on_its_own_and_reacts_to_a_carry_on():
    src = inspect.getsource(agent.build_pipeline)
    assert "answer_soon(self, text, rejoin=how == \"rejoin\")" in src
    assert "bridge.session.rejoin" in src and "await bridge.hold_for_carry()" in src
    assert "elif had is None and bridge.carry is not None:" in src
    assert "relaxed=lambda now: bridge.carry is None and bridge.carry_window(now) == \"playing\"" in src
    assert "if guard.last_rule == \"carry_on\":" in src and "bridge.start_carry(\"playing\")" in src
    assert "bridge.carry_settled() == \"again\"" in src
