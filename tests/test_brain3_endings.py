"""BRAIN3 17 Dec - CALL-TEST on release 1929: 'No thanks, we're not interested. Bye.' still heard the whole postal
address (~13 s) - the opt-out and line-failure endings embedded CONTACT. Ray 15:18 UK ('Lawyer says the short version
is fine: no address unless asked') now holds for every ending; his opt-out words stay. And never an acknowledgement
clip and a backchannel in one gap, nor either in front of 'not interested' / 'bye' (HUMAN-A). Fake data only."""
import pytest

from leadbot.voice import agent, calls, consent, script
from leadbot.voice.session import CallSession


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


class WithAddress:
    def __init__(self, limits):
        self.limits = limits

    def get(self, *keys, default=None):
        return True if keys == ("voice", "close_with_address") else self.limits.get(*keys, default=default)


def _ids(ctx, tok):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES ('+442079460997', 'T', 'ok', 1, 'test', 1, 'x', datetime('now'))")
    return ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                         "VALUES (?, ?, 'sip', 'c1', 1, 'dialing', datetime('now'))", (cid, tok))


# ---------------------------------------------------------------- 1. the opt-out / line-failure endings: email only
def test_not_interested_bye_hears_the_email_not_the_address(ctx):
    s = CallSession(ctx, _ids(ctx, "tokO"), llm=lambda *a: pytest.fail("no model after an opt-out"))
    s.opening()
    bye, end = s.hear("No thanks, we're not interested. Bye.")
    assert end and bye == ("Of course. I'm sorry to have troubled you. We won't call again. You can email us at sales "
                           "at constfix dot co dot uk. Goodbye.")
    assert "Shelton" not in bye and len(bye.split()) <= 25                  # ~13 s before; ~8 s now
    assert ctx.db.scalar("SELECT state FROM call_consent") == "withdrawn"   # the opt-out itself is unchanged


def test_a_line_failure_gives_the_email_only(ctx):
    s = CallSession(ctx, _ids(ctx, "tokE"), llm=lambda *a: (_ for _ in ()).throw(RuntimeError("model down")))
    s.opening()
    bye, end = s.hear("Yes, go on.")
    assert end and bye == script.error_close(ctx.limits) and "Shelton" not in bye
    assert "sales at constfix dot co dot uk" in bye


def test_the_switch_puts_the_address_back_in_every_ending(ctx):
    w = WithAddress(ctx.limits)
    for text in (script.opt_out_close(w), script.error_close(w), script.close(w)):
        assert "71 to 75 Shelton Street, London WC2H 9JQ" in text
    assert script.opt_out_close(w) == script.OPT_OUT_CLOSE.format(email=script.CALLBACK_EMAIL,
                                                                  address=script.office_address(ctx.limits))


def test_rays_opt_out_words_are_kept_and_pinned():
    assert script.OPT_OUT_CLOSE_SHORT.startswith("Of course. I'm sorry to have troubled you. We won't call again. ")
    assert script.OPT_OUT_CLOSE in script.APPROVED_TEXTS and script.OPT_OUT_CLOSE_SHORT in script.APPROVED_TEXTS
    assert script.wording_approved()


def test_the_close_docstring_names_the_real_default(ctx):
    assert "the default since 15:18 UK" in script.close.__doc__ and not script.close_with_address(ctx.limits)


# ---------------------------------------------------------------- 2. acknowledgements and backchannels
def _bridge(ctx, clk, tok):
    _ids(ctx, tok)
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=lambda s, u: "Ok.", clock=clk, cfg={"tts_provider": "piper"})
    b.media_started()
    b.clips = {p: b"\0\0" for p in (*agent.ACK_PHRASES, agent.HOLD_PHRASE)}
    b.turns_since_ack = b.turns_since_filler = 99
    return b


def _caller_turn(b, clk, start, end, words, partial=None):
    clk.t = start
    b.vad_started(wait=False)
    if partial:
        b.partial_words(partial)
    clk.t = end
    b.vad_stopped()
    b.turn_heard(words)


def test_no_ack_after_a_backchannel_in_the_same_gap(ctx):
    clk = Clock()
    b = _bridge(ctx, clk, "tokB1")
    clk.t = 1.0
    b.vad_started(wait=False)
    clk.t = 6.0                                           # they've talked 5 s: 'Mm.'
    assert b.backchannel_due() is not None
    clk.t = 8.0
    b.vad_stopped()
    b.turn_heard("We've got a couple of firms we use already, but one of them is pretty slow these days.")
    clk.t = 9.5
    assert b.gap_filler("ack") is None                    # 'Mm.' then 'Mm, okay.' - never both


def test_no_backchannel_once_the_gap_has_its_ack(ctx):
    clk = Clock()
    b = _bridge(ctx, clk, "tokB2")
    _caller_turn(b, clk, 1.0, 3.0, "We've got a couple of firms already, to be honest.")
    clk.t = 4.5
    assert b.gap_filler("ack") in agent.ACK_PHRASES
    b.backchannel.started = 0.0                           # the VAD hears something again in the same gap
    clk.t = 10.0
    assert b.backchannel_due() is None


@pytest.mark.parametrize("partial", ["No thanks, we're not interested", "Okay, that's fine, thanks. Bye",
                                     "Not today, thanks", "Please take us off your list"])
def test_no_ack_or_backchannel_before_an_ending(ctx, partial):
    clk = Clock()
    b = _bridge(ctx, clk, "tokB3")
    clk.t = 1.0
    b.vad_started(wait=False)
    b.partial_words(partial)                              # Scribe's partial words while they talk
    clk.t = 6.0
    assert b.backchannel_due() is None
    clk.t = 7.0
    b.vad_stopped()
    b.turn_heard(partial + ".")
    clk.t = 8.5
    assert b.gap_filler("ack") is None and b.gap_filler("hold") is None


def test_an_ordinary_turn_still_gets_its_ack(ctx):
    clk = Clock()
    b = _bridge(ctx, clk, "tokB4")
    _caller_turn(b, clk, 1.0, 3.0, "We use a couple of firms, but one never turns up.", partial="We use a couple")
    clk.t = 4.5
    assert b.gap_filler("ack") in agent.ACK_PHRASES
