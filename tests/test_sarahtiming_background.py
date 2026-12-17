"""SARAH-TIMING 17 Dec (robot call #212, release 2204: someone in the caller's office said 'Can you print the service
charge letters?' ~15-25 dB under the caller - Sarah took it for the caller and answered it twice; #201 the same with
'Yes please, milk no sugar.'): once the caller's own voice level is known (2 of their turns), a separate segment
background_db (12 dB) quieter than it is someone in the background, not a turn. An opt-out or 'are you a robot?' always
counts. Fake data only."""
from leadbot.voice import agent, calls, consent, hearing

RATE = 16000


class Clock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


def seg(p90, voiced=1.5):
    return {"t0": 0.0, "dur_s": voiced + 0.3, "voiced_s": voiced, "p90_dbfs": p90}


# ---------------------------------------------------------------- the rule
def test_the_callers_own_level_needs_two_turns_and_uses_the_median():
    assert hearing.caller_level([]) is None and hearing.caller_level([-22.0]) is None
    assert hearing.caller_level([-22.0, -24.0]) == -23.0
    assert hearing.caller_level([-20.0, -22.0, -40.0]) == -22.0          # one odd turn doesn't move it
    assert hearing.caller_level([-60.0] * 10 + [-20.0] * 6) == -20.0     # the last BACKGROUND_KEEP only


def test_a_voice_well_under_the_caller_is_background_not_a_turn():
    r = hearing.screen("Can you print the service charge letters?", seg(-39.0), caller_dbfs=-22.0)
    assert r["verdict"] == "phantom" and "background" in r["why"]


def test_the_caller_a_little_quieter_is_still_the_caller():
    assert hearing.screen("We use a couple of firms.", seg(-30.0), caller_dbfs=-22.0)["verdict"] is None
    assert hearing.screen("We use a couple of firms.", seg(-39.0), caller_dbfs=None)["verdict"] is None   # not known
    off = hearing.echo_settings({"background_db": 0})
    assert hearing.screen("We use a couple of firms.", seg(-39.0), off, caller_dbfs=-22.0)["verdict"] is None


def test_an_opt_out_or_an_ai_question_always_counts_however_quiet():
    from leadbot.voice import script
    keep = (lambda x: script.wants_out(x) or script.asks_if_human(x))
    for words in ("Please take us off your list.", "Are you a robot?"):
        assert hearing.screen(words, seg(-40.0), caller_dbfs=-22.0, keep=keep)["verdict"] is None, words


def test_the_setting_is_clamped():
    assert hearing.echo_settings({})["background_db"] == 12.0
    assert hearing.echo_settings({"background_db": 99})["background_db"] == 40.0
    assert hearing.echo_settings({"background_db": -5})["background_db"] == 0.0


# ---------------------------------------------------------------- on a call
def _bridge(ctx, clk):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    n = ctx.db.scalar("SELECT COUNT(*) FROM call_consent")
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES (?, 'Oak Block Management', 'ok', 0, 'landline', 1, 'x', "
                        "datetime('now'))", (f"+44207946098{n}",))
    tok = f"tokbg{cid}"
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                  "VALUES (?, ?, 'sip', 'c1', 0, 'dialing', datetime('now'))", (cid, tok))
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=lambda s, u: "Lovely.", clock=clk,
                         cfg={"tts_provider": "piper", "fillers": 0})
    b.defer = lambda fn: None
    b.media_started()
    b.mark_opened()
    b.first_words()
    return b


def _segment(b, clk, start, end, p90, words):
    clk.t = start
    b.vad_started()
    clk.t = end
    b.segment_measured(seg(p90, voiced=end - start))
    b.vad_stopped()
    return b.screen_words(words)


def test_robot_212_the_office_voice_is_not_answered_the_caller_still_is(ctx):
    clk = Clock(5.0)
    b = _bridge(ctx, clk)
    assert _segment(b, clk, 6.0, 7.2, -22.5, "Yeah, go on.") is None
    assert _segment(b, clk, 9.0, 11.0, -21.0, "What sort of work do you do?") is None
    assert _segment(b, clk, 14.0, 16.5, -40.0, "Can you print the service charge letters?") == "phantom"
    assert _segment(b, clk, 18.0, 19.5, -25.0, "Right, go on then.") is None       # the caller, a bit quieter
    assert _segment(b, clk, 21.0, 22.0, -41.0, "Not interested, they said.") is None   # an opt-out always counts
    assert b.hearing_counts()["background_dropped"] == 1


def test_before_the_callers_level_is_known_nothing_is_dropped_for_being_quiet(ctx):
    clk = Clock(5.0)
    b = _bridge(ctx, clk)
    assert _segment(b, clk, 6.0, 7.2, -40.0, "Hello?") is None                     # a quiet line from the start
    assert _segment(b, clk, 9.0, 11.0, -41.0, "What's it about?") is None
    assert _segment(b, clk, 14.0, 15.5, -42.0, "Go on then.") is None              # their own level: all quiet
