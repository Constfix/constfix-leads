"""SARAH-TIMING 17 Dec (robot calls #188 / #212: 'Hello, Oakfield.'): the opening went out after 'Hello,', the callee
carried on before any of it was heard, TIMING4 took that for a carried-on turn and dropped the queued opening silently -
her first words were the model's 'Sorry, what was that?' (and on a call not briefed the AI line would never come first).
Now the queued opening is withdrawn (marked unheard in the history) and said again once they have finished: who she is
first, whatever they said; a firm not briefed hears its whole assistant opening. Fake data only."""
from leadbot.voice import agent, calls, consent, script

RATE = 16000


class Clock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


# ---------------------------------------------------------------- 2. 'Hello, Oakfield.': the opening is never lost
def _bridge(ctx, clk, briefed=1):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    n = ctx.db.scalar("SELECT COUNT(*) FROM call_consent")
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES (?, 'Oak Block Management', 'ok', 0, 'landline', ?, 'x', "
                        "datetime('now'))", (f"+44207946097{n}", briefed))
    tok = f"tokst{cid}"
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                  "VALUES (?, ?, 'sip', 'c1', 0, 'dialing', datetime('now'))", (cid, tok))
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=lambda s, u: "Sorry, what was that?", clock=clk,
                         cfg={"tts_provider": "piper", "fillers": 0})
    b.defer = lambda fn: fn()
    b.media_started()
    return b


def _hello_then_opening_queued(b, clk):
    """'Hello,' (before the opening) -> the opening is queued; none of its audio has reached the phone yet."""
    clk.t = 0.8
    b.vad_started()
    clk.t = 1.6
    b.vad_stopped()                                       # their greeting: answered by the opening
    clk.t = 1.65
    b.mark_opened()
    return b.first_words()[0]


def test_robot_188_212_the_callee_carrying_on_their_greeting_withdraws_the_unheard_opening(ctx):
    clk = Clock(0.0)
    b = _bridge(ctx, clk)
    opening = _hello_then_opening_queued(b, clk)
    clk.t = 1.9
    assert b.vad_started() is True                        # '... Oakfield.': the queued opening is stopped, unheard
    assert b.carry is None                                # not a carried-on turn of theirs (TIMING4)
    assert b.reopen is not None and b.opening_withdrawals == 1
    op = next(t for t in b.session.transcript if t["who"] == "ai")
    assert op["text"] == opening and op["heard_upto"] == "" and "interrupted" in op["note"]
    clk.t = 2.8
    b.vad_stopped()
    said, end = b.session.hear("Oakfield.")                # whatever they said: who she is comes first
    assert said == script.REOPEN_SHORT and not end
    assert b.session.transcript[-1]["note"] == "opening said again (the caller greeted over it)"


def test_no_words_come_of_it_the_reopen_still_says_who_she_is(ctx):
    clk = Clock(0.0)
    b = _bridge(ctx, clk)
    _hello_then_opening_queued(b, clk)
    clk.t = 1.9
    b.vad_started()
    clk.t = 2.4
    b.vad_stopped()                                       # a cough: speech-to-text gives nothing
    clk.t = 2.4 + agent.REOPEN_STT_WAIT_S - 0.1
    assert b.reopen_due() is None                         # their words may still be coming
    clk.t = 2.4 + agent.REOPEN_STT_WAIT_S + 0.01
    assert b.reopen_due() == script.REOPEN_SHORT


def test_a_firm_not_briefed_hears_its_whole_assistant_opening_again(ctx):
    clk = Clock(0.0)
    b = _bridge(ctx, clk, briefed=0)
    opening = _hello_then_opening_queued(b, clk)
    assert "virtual assistant" in opening
    clk.t = 1.9
    b.vad_started()
    clk.t = 2.8
    b.vad_stopped()
    said, _ = b.session.hear("Oak Block Management, Sam speaking.")
    assert said == opening                                # the disclosure up front, never skipped


def test_an_opening_already_playing_is_left_to_the_barge_in_rules(ctx):
    clk = Clock(0.0)
    b = _bridge(ctx, clk)
    _hello_then_opening_queued(b, clk)
    b.audio_started()
    b.audio_out(int(4.0 * RATE) * 2, RATE)                # the opening is playing at the phone
    clk.t = 2.2
    assert not b.opening_unheard()
    b.vad_started()
    assert getattr(b, "opening_withdrawals", 0) == 0


def test_once_they_answered_the_opening_nothing_is_withdrawn(ctx):
    clk = Clock(0.0)
    b = _bridge(ctx, clk)
    _hello_then_opening_queued(b, clk)
    b.audio_started()
    b.audio_out(int(3.0 * RATE) * 2, RATE)
    clk.t = 6.0
    b.vad_started()
    clk.t = 6.8
    b.vad_stopped()
    b.turn_heard("Yes, go on.")
    clk.t = 9.0
    b.vad_started()
    assert not getattr(b, "opening_withdrawn", False) and b.reopen is None


def test_a_withdrawn_opening_is_withdrawn_once(ctx):
    clk = Clock(0.0)
    b = _bridge(ctx, clk)
    _hello_then_opening_queued(b, clk)
    clk.t = 1.9
    b.vad_started()
    clk.t = 2.5
    b.vad_stopped()
    b.reopen = None                                       # (said again and answered)
    clk.t = 3.0
    assert b.vad_started() is False and b.opening_withdrawals == 1


def test_only_right_after_the_opening_was_queued(ctx):
    clk = Clock(0.0)
    b = _bridge(ctx, clk)
    _hello_then_opening_queued(b, clk)
    clk.t = 1.65 + agent.PRE_OPEN_GRACE_S + 0.1           # no audio timeline this long after: not their greeting
    assert not b.opening_unheard()
    b.vad_started()
    assert getattr(b, "opening_withdrawals", 0) == 0
