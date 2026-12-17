"""OPENING-FIX 17 Dec: Ray's 11:13 test call heard 'ConstFix's virtual assistant' (his test phone's row was not the
'test' line), and Ray's prompt (14:44): 'Silence for a few seconds? "Hello? You still there?"'. Fake data only."""
from leadbot.voice import agent, calls, consent, script

SETTINGS = "+442079460999"                               # fake test phone (Ofcom drama range), never a real number


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def at(self, t):
        self.t = t


def _row(ctx, line="landline", number=SETTINGS, briefed=0, test=1):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    return ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                         "imported_at) VALUES (?, 'Ray (test phone)', 'ok', ?, ?, ?, 'x', datetime('now'))",
                         (number, test, line, briefed))


def _call(ctx, cid, test=1):
    tok = f"tok{cid}"
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                  "VALUES (?, ?, 'sip', 'c1', ?, 'dialing', datetime('now'))", (cid, tok, test))
    return tok


# ------------------------------------------------------------ 1. Ray's test phone hears the signed-firm opening
def test_the_settings_number_row_is_rays_test_phone_whatever_its_line(ctx, monkeypatch):
    monkeypatch.setenv("VOICE_TEST_NUMBER", "020 7946 0999")
    tok = _call(ctx, _row(ctx, line="landline"))         # made before the number was set: line 'landline'
    s = agent.TurnBridge(ctx, tok, amd="HUMAN").session
    assert s.ray_test_phone() and s.briefed()
    assert s.opening() == "Hi, it's Sarah from ConstFix, have you got two minutes?"
    assert "virtual assistant" not in s.opening()
    assert "so your opening did not say it" in script.system_prompt(None, None, s.briefed())   # each turn's prompt


def test_sync_makes_the_settings_number_row_the_test_line(ctx, monkeypatch):
    monkeypatch.setenv("VOICE_TEST_NUMBER", "020 7946 0999")
    cid = _row(ctx, line="landline", test=0)
    assert calls.sync_test_phone(ctx) == cid
    r = ctx.db.one("SELECT line, test FROM call_consent WHERE id=?", (cid,))
    assert r["line"] == "test" and r["test"] == 1


def test_a_firms_row_on_a_test_call_still_hears_the_assistant_line(ctx, monkeypatch):
    monkeypatch.setenv("VOICE_TEST_NUMBER", "020 7946 0999")
    tok = _call(ctx, _row(ctx, line="landline", number="+442079460123"))
    s = agent.TurnBridge(ctx, tok, amd="HUMAN").session
    assert not s.ray_test_phone() and "virtual assistant" in s.opening()


def test_a_real_call_never_uses_the_test_switch(ctx, monkeypatch):
    monkeypatch.setenv("VOICE_TEST_NUMBER", "020 7946 0999")
    tok = _call(ctx, _row(ctx, line="landline"), test=0)
    assert not agent.TurnBridge(ctx, tok, amd="HUMAN").session.ray_test_phone()


# ------------------------------------------------------------ 2. 'Hello? You still there?'
def _bridge(ctx, clk):
    tok = _call(ctx, _row(ctx, line="test"))
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=lambda s, u: "Ok.", clock=clk, cfg={"tts_provider": "piper"})
    b.media_started()
    return b


def _sarah_speaks(b, clk, start, end):
    clk.at(start)
    b.audio_started()
    clk.at(end)
    b.audio_stopped()


def test_silence_after_sarah_gets_still_there_once_then_the_close_if_they_never_spoke(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    _sarah_speaks(b, clk, 0.5, 3.0)                      # the opening
    clk.at(8.9)
    assert b.tick() is None                              # 5.9 s of silence: not yet
    clk.at(9.1)
    assert b.tick() == (script.STILL_THERE, False)
    _sarah_speaks(b, clk, 9.3, 10.3)
    clk.at(16.4)                                         # TIMING 17 Dec: they never said a word - once only, then
    text, end = b.tick()                                 # the close
    assert end and script.says_bye_already(text) and "if you'd rather we didn't call again" in text.lower()   # BRAIN2: one goodbye
    assert b.session.done and b.session.outcome == "no_conversation"
    b.closed()
    import json
    m = json.loads(ctx.db.one("SELECT metrics FROM voice_calls ORDER BY id DESC LIMIT 1")["metrics"])
    assert m["still_there_count"] == 1


def test_after_the_caller_has_spoken_still_there_once_then_the_close(ctx):
    """SARAH-FLOW (lead 18 Dec, robot #179 / #218: 'still there?' twice word for word on a dead line): silence right
    after her 'still there?' is the close."""
    clk = Clock()
    b = _bridge(ctx, clk)
    _sarah_speaks(b, clk, 0.5, 3.0)
    clk.at(4.0)
    b.heard("Yes, I look after the contractors.")        # they spoke (more than a greeting)
    _sarah_speaks(b, clk, 5.0, 7.0)
    clk.at(13.1)
    assert b.tick() == (script.STILL_THERE, False)
    _sarah_speaks(b, clk, 13.3, 14.3)
    clk.at(20.4)
    text, end = b.tick()
    assert end and script.says_bye_already(text) and b.session.outcome == "talked"


def test_the_caller_talking_resets_the_silence(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    _sarah_speaks(b, clk, 0.5, 3.0)
    clk.at(7.0)
    b.vad_started()                                      # they answer
    clk.at(8.0)
    b.vad_stopped()
    clk.at(12.0)
    assert b.tick() is None                              # Sarah hasn't spoken since: no 'still there?'


def test_never_on_hold_while_talking_or_while_a_reply_is_coming(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    _sarah_speaks(b, clk, 0.5, 3.0)
    b.on_hold = 3.5
    clk.at(10.0)
    assert b.tick() is None                              # on hold: silence
    b.on_hold = None
    b.speaking = True
    assert b.still_there() is None                       # she is talking
    b.speaking = False
    b.turn = {"end": 3.0, "heard": True}                 # their words are being answered (an ack may have played)
    assert b.still_there() is None


def test_never_in_the_first_seconds_after_media_start(ctx):
    clk = Clock()
    tok = _call(ctx, _row(ctx, line="test"))
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=lambda s, u: "Ok.", clock=clk, cfg={"tts_provider": "piper",
                                                                                          "still_there_s": 3})
    assert b.still_there_s == 3.0
    clk.at(0.0)
    b.audio_stopped()                                    # no MEDIA_START yet
    clk.at(5.0)
    assert b.still_there() is None
    b.media_started()                                    # media at 5.0
    b.quiet_from = 5.0
    clk.at(7.5)
    assert b.still_there() is None                       # within MEDIA_GRACE_S of MEDIA_START
    clk.at(8.5)
    assert b.still_there() == (script.STILL_THERE, False)


def test_never_after_the_close(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    clk.at(1.0)
    b.session._close()                                   # the close was the last thing said
    _sarah_speaks(b, clk, 1.0, 2.0)
    clk.at(10.0)
    assert b.still_there() is None


# ------------------------------------------------------------ 3. call #7: wait for their 'Hello?' before opening
def test_the_opening_waits_for_their_hello_to_finish(ctx):
    clk = Clock()
    tok = _call(ctx, _row(ctx, line="test"))
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=lambda s, u: "Ok.", clock=clk, cfg={"tts_provider": "piper"})
    b.media_started()                                    # answered at 0.0
    clk.at(0.2)
    assert not b.open_due()                              # never 0.19 s after pick-up any more
    clk.at(0.4)
    b.vad_started(wait=False)                            # 'Hello?'
    clk.at(1.6)
    assert not b.open_due()                              # still talking
    clk.at(1.9)
    b.vad_stopped()
    assert b.open_due()                                  # their hello finished: open now
    b.mark_opened()
    first, end = b.first_words()
    assert first == script.OPENING_BRIEFED and not end
    clk.at(2.3)
    assert b.pre_open_words("Hello?")                    # their 'Hello?' is answered by the opening itself
    assert not b.pre_open_words("Yes, speaking.")        # only the one utterance from before


def test_the_opening_comes_after_open_wait_if_they_say_nothing(ctx):
    clk = Clock()
    tok = _call(ctx, _row(ctx, line="test"))
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=lambda s, u: "Ok.", clock=clk, cfg={"tts_provider": "piper"})
    b.media_started()
    clk.at(1.6)
    assert not b.open_due()                              # TIMING 17 Dec: 1.7 s for their 'Hello?' (was 1.5)
    clk.at(1.7)
    assert b.open_due()                                  # Ofcom: a live voice within ~2 s
    assert b.pre_open == 0 and not b.pre_open_words("Hello?")


def test_a_long_greeting_never_holds_the_opening_past_the_cap(ctx):
    clk = Clock()
    tok = _call(ctx, _row(ctx, line="test"))
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=lambda s, u: "Ok.", clock=clk, cfg={"tts_provider": "piper"})
    b.media_started()
    b.vad_started(wait=False)
    clk.at(5.9)
    assert not b.open_due()
    clk.at(6.0)
    assert b.open_due()


def test_a_dropped_segment_never_eats_a_later_turn(ctx):
    clk = Clock()
    tok = _call(ctx, _row(ctx, line="test"))
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=lambda s, u: "Ok.", clock=clk, cfg={"tts_provider": "piper"})
    b.media_started()
    b.vad_started(wait=False)
    clk.at(1.0)
    b.vad_stopped()                                      # speech-to-text drops this one (noise)
    b.mark_opened()
    b.first_words()
    clk.at(5.0)
    assert not b.pre_open_words("Yes, I look after contractors.")   # a real answer, well after the opening


def test_a_bare_hello_right_after_the_opening_repeats_it_once(ctx):
    tok = _call(ctx, _row(ctx, line="test"))
    s = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=lambda *a: "Sorry, who's this?").session
    first = s.opening()
    assert s.hear("Hello?") == (script.REOPEN_SHORT, False)   # BRAIN6: said again once, short (never the full line)
    said, _ = s.hear("Hello?")
    assert said != first                                 # once only
