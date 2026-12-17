"""ACK-GUARD 17 Dec - CALL-TEST bench 'goodbye' (whisper path): ~1.5 s after 'No thanks, we're not interested. Bye.'
a backchannel ('Yeah.' / 'Mm-hm.' / 'Right.') went out before the opt-out close: Smart Turn held their last pause as
maybe mid-sentence, and the bridge counted that silence as 'still talking' - so 4 s after they began, the
backchannel timer fired into the silence after their goodbye. Now a backchannel goes out only while their voice is
really on, never in a gap that had its acknowledgement / holding clip, and no clip follows a goodbye or opt-out
whisper heard early. Fake data only."""
import types

from leadbot.voice import agent, calls, consent


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def _bridge(ctx, clk, tok, gate=True):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES ('+442079460998', 'T', 'ok', 1, 'test', 1, 'x', datetime('now'))")
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                  "VALUES (?, ?, 'sip', 'c1', 1, 'dialing', datetime('now'))", (cid, tok))
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=lambda s, u: "Ok.", clock=clk, cfg={"tts_provider": "piper"})
    b.media_started()
    b.clips = {p: b"\0\0" for p in (*agent.ACK_PHRASES, agent.HOLD_PHRASE)}
    b.turns_since_ack = b.turns_since_filler = 99
    if gate:                                              # Smart Turn's gate: the VAD's own state, and its hold
        b.turn_gate = types.SimpleNamespace(speaking=False, holding=False, early_words=None)
    return b


def test_no_backchannel_in_the_silence_smart_turn_holds_after_their_goodbye(ctx):
    clk = Clock()
    b = _bridge(ctx, clk, "tokA1")
    g = b.turn_gate
    clk.t = 1.0
    g.speaking = True
    b.vad_started(wait=False)                             # 'No thanks, we're not interested. Bye.' (2.8 s)
    clk.t = 3.8
    g.speaking, g.holding = False, True                   # their last pause: Smart Turn holds it (the bridge still
    clk.t = 5.3                                           # thinks they talk - its 'stopped' is held back)
    assert b.caller_talking and b.backchannel_due() is None    # 4.3 s after they began: no 'Yeah.' into the silence


def test_a_long_turn_still_gets_its_backchannel_while_they_talk(ctx):
    clk = Clock()
    b = _bridge(ctx, clk, "tokA2")
    g = b.turn_gate
    clk.t = 1.0
    g.speaking = True
    b.vad_started(wait=False)
    clk.t = 6.0                                           # 5 s of them talking, the VAD hears them now
    assert b.backchannel_due() is not None


def test_no_backchannel_after_the_gaps_clip_even_if_they_carry_on(ctx):
    clk = Clock()
    b = _bridge(ctx, clk, "tokA3")
    g = b.turn_gate
    clk.t, g.speaking = 1.0, True
    b.vad_started(wait=False)
    clk.t, g.speaking = 3.0, False
    b.vad_stopped()
    b.turn_heard("We use a couple of firms, but one of them never turns up.")
    clk.t = 4.5
    assert b.gap_filler("ack") in agent.ACK_PHRASES       # 'Mm, okay.'
    b.turn["ready"] = True                                # (even once the reply is on its way)
    clk.t, g.speaking = 5.0, True                         # they carry on talking over the gap
    b.vad_started(wait=False)
    clk.t = 9.6
    assert b.backchannel_due() is None                    # never 'Mm, okay.' then 'Mm.' in one gap
    clk.t = 4.5 + agent.BC_GAP_S + 0.1
    assert b.backchannel_due() is not None                # a later, separate stretch of talk: as before


def test_no_ack_clip_once_whispers_early_words_say_goodbye(ctx):
    clk = Clock()
    b = _bridge(ctx, clk, "tokA4")
    g = b.turn_gate
    clk.t, g.speaking = 1.0, True
    b.vad_started(wait=False)
    clk.t, g.speaking = 3.8, False
    g.early_words = "No thanks, we're not interested. Bye."   # BYE-TURN's early whisper run on the held turn
    b.vad_stopped()
    b.turn_heard("No thanks")                             # (whatever the final words say)
    clk.t = 5.5
    assert b.ending_heard() and b.gap_filler("ack") is None and b.gap_filler("hold") is None


def test_without_smart_turn_the_vads_own_state_decides(ctx):
    clk = Clock()
    b = _bridge(ctx, clk, "tokA5", gate=False)
    clk.t = 1.0
    b.vad_started(wait=False)
    clk.t = 6.0
    assert b.voice_on() and b.backchannel_due() is not None
    b.vad_stopped()
    clk.t = 20.0
    assert not b.voice_on() and b.backchannel_due() is None
