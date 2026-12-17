"""SARAH-TIMING 18 Dec (Teacher #11: slow replies the top fail - 5 of 15 robot calls since #343, Ray #21's worst gap
6.1 s; SARAH-INTERRUPT: the carry-on rule fires ~40 times in 20 minutes and holds replies up to 2 s). TIMING4 holds her
answer while the caller 'carries on' after their turn; when that sound gave no words (a breath, a cough, an 'mm' the
speech-to-text returned nothing for), the hold ran to CARRY_RELEASE_S (2 s) after it - call bench: a wordless 'mm' 1.2 s
after the caller's answer put her real reply at 3.46 s instead of ~1.6 s. Now her answer goes CARRY_NOWORDS_S (0.9 s)
after the sound ends when no words came (whisper, slower: +0.5 s); words that come later are a turn of their own.
Fake data only."""
import asyncio
from types import SimpleNamespace as NS

from leadbot.voice import agent, calls, consent


class Clock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


def _bridge(ctx, clk, hosted=True):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    n = ctx.db.scalar("SELECT COUNT(*) FROM call_consent")
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES (?, 'Oak Block Management', 'ok', 0, 'landline', 1, 'x', "
                        "datetime('now'))", (f"+44207946095{n}",))
    tok = f"tokcarry{cid}"
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                  "VALUES (?, ?, 'sip', 'c1', 0, 'dialing', datetime('now'))", (cid, tok))
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=lambda s, u: "Lovely.", clock=clk,
                         cfg={"tts_provider": "piper", "fillers": 0})
    b.defer = lambda fn: None
    b.media_started()
    b.mark_opened()
    b.hearing = NS(dead=False) if hosted else None
    return b


def _carry_then_nothing(b, clk):
    clk.t = 10.0
    b.vad_started()
    clk.t = 13.0
    b.vad_stopped()
    b.turn_heard("Yes, I look after the contractors here. Go on.")
    clk.t = 14.2
    b.vad_started()                                       # a wordless 'mm' 1.2 s later, her answer not out yet
    assert b.carry is not None and b.carry["how"] == "pending"
    clk.t = 14.5
    b.vad_stopped()                                       # ... the speech-to-text gives nothing for it


def _hold(b, clk):
    async def sleep(s):
        clk.t = round(clk.t + s, 3)
    return asyncio.run(b.hold_for_carry(sleep=sleep))


def test_a_carried_on_sound_with_no_words_holds_her_answer_under_a_second_not_two(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    _carry_then_nothing(b, clk)
    _hold(b, clk)
    assert abs(clk.t - (14.5 + agent.CARRY_NOWORDS_S)) < 0.06      # old: 14.5 + CARRY_RELEASE_S (2.0)
    assert b.carry is None and b.carry_released == 1
    how, text = b.carry_text("Sorry, one more thing.")              # late words: a turn of their own
    assert how == "turn"


def test_on_the_whisper_backup_it_waits_a_little_longer(ctx):
    clk = Clock()
    b = _bridge(ctx, clk, hosted=False)
    _carry_then_nothing(b, clk)
    _hold(b, clk)
    assert abs(clk.t - (14.5 + agent.CARRY_NOWORDS_S + 0.5)) < 0.06


def test_their_words_in_time_still_make_one_turn(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    _carry_then_nothing(b, clk)
    clk.t = 14.8
    how, rest = b.carry_text("but only for the bigger blocks.")     # the rest came 0.3 s after: as before (TIMING4)
    assert how == "rejoin" and b.cut


def test_the_setting_is_clamped_and_counted():
    b = NS(hearing=NS(dead=False), nat={"carry_nowords_s": 0.1})
    assert agent.TurnBridge.carry_nowords_s(b) == 0.4
    b.nat = {"carry_nowords_s": 9}
    assert agent.TurnBridge.carry_nowords_s(b) == agent.CARRY_RELEASE_S
    import inspect
    assert '"carry_released"' in inspect.getsource(agent.TurnBridge)
