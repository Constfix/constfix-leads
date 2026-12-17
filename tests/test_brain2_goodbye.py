"""BRAIN2 17 Dec - the robot calls on the live box (releases 1818/1827/1849, stored calls #1-#16):
  - she didn't hear goodbye: 'Okay, that's fine, thanks.' / 'Bye.' (split by speech-to-text) got more pitch, then 'we
    got cut off' or 'still there?' twice; in #1, #6, #12 no close at all (no contact, no opt-out: PECR);
  - monologues: 18-25 words a turn, up to 40 (10-18 s);
  - the close ran 16-18 s and 'Thanks for your time' was said twice (#4, #5, #14);
  - a misheard name used back ('Thanks, Roy.' from 'Oh right').
Ray approved the short close 17 Dec 15:10 UK; 15:18 UK: 'Lawyer says the short version is fine: no address unless
asked.' The model's words here are the robot calls' own. Fake data only: no network."""
import pytest

from leadbot.voice import agent, calls, consent, loopback_score, script, session as session_mod
from leadbot.voice.session import CallSession

SHORT = ("You can email us at sales at constfix dot co dot uk, and if you'd rather we didn't call again, just say and "
         "we'll take you off our list. Thanks, bye.")


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def _row(ctx, number="+442079460999"):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    return ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                         "imported_at) VALUES (?, 'Ray (test phone)', 'ok', 1, 'test', 1, 'x', datetime('now'))",
                         (number,))


def _session(ctx, replies, seen=None, clock=None):
    cid = _row(ctx)
    call_id = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                            "(?, ?, 'sip', 1, 'dialing', datetime('now'))", (cid, f"tok{cid}"))
    replies = list(replies)

    def llm(system, user):
        if seen is not None:
            seen.append((system, user))
        return replies.pop(0) if replies else pytest.fail("the model was not expected here")
    return CallSession(ctx, call_id, llm=llm, **({"clock": clock} if clock else {}))


def _talk(ctx, replies=(), seen=None, clock=None):
    """The opening, 'Yeah, go on.' and her pitch (robot #15 / #16's first two turns)."""
    s = _session(ctx, ["Right. So we're a repairs and maintenance contractor here in London. How does getting on your "
                       "list work?", "Okay. Yeah, so it's all the day-to-day repairs and maintenance, leaks, doors, "
                       "that sort of thing.", *replies], seen, clock)
    s.opening()
    s.hear("Yeah, go on.")
    s.hear("What sort of work do you do?")
    return s


# ---------------------------------------------------------------- 1. the close: Ray's short line, never twice
def test_the_close_is_rays_short_line_with_the_email_said_out_loud(ctx):
    assert script.close(ctx.limits) == SHORT
    assert script.CLOSE_SHORT == ("You can email us at sales@constfix.co.uk, and if you'd rather we didn't call again, "
                                  "just say and we'll take you off our list. Thanks, bye.")     # Ray 15:10 UK
    assert script.close_and_bye(ctx.limits) == SHORT                       # never 'Thanks, bye. Goodbye.'
    assert "Shelton" not in SHORT and script.wording_approved()            # re-pinned with CLOSE_SHORT


def test_the_switch_brings_back_the_close_with_the_address(ctx):
    class WithAddress:
        def get(self, *keys, default=None):
            return True if keys == ("voice", "close_with_address") else ctx.limits.get(*keys, default=default)
    old = script.close(WithAddress())
    assert old.startswith("Thanks for your time. You can reach us at sales@constfix.co.uk or 71 to 75 Shelton Street")
    assert script.close_and_bye(WithAddress()).endswith(" Goodbye.")
    assert script.close(WithAddress(), thanked=True).startswith("You can reach us at")   # never thanks twice


def test_after_a_thank_you_the_close_does_not_thank_again(ctx):
    assert script.close(ctx.limits, thanked=True).endswith("take you off our list. Bye.")
    s = _talk(ctx, ["Lovely, what's the best email for that?"])
    s.hear("Yes, send it over.")
    s.hear("contractors at oak block dot co dot uk")
    reply, end = s.hear("Yes, that's right.")
    assert reply.count("Thank") == 1 and reply.startswith(script.EMAIL_THANKS) and not end


@pytest.mark.parametrize("model", ["Thanks for your time, bye for now. [END]", "Lovely, thanks so much. [END]",
                                   "Thank you, that's all from me. [END]"])
def test_her_own_thanks_before_the_close_is_not_said(ctx, model):
    # robot #14: 'Thanks for your time, bye for now. Thanks for your time. You can reach us ...'
    s = _talk(ctx, [model])
    reply, _ = s.hear("No, we're all sorted for contractors.")
    assert reply == SHORT
    assert loopback_score.repeated([t for t in s.transcript if t["who"] == "ai"]) == []


def test_a_thanks_with_more_after_it_is_still_said(ctx):
    s = _talk(ctx, ["Thanks so much. Who looks after contractors there?"])
    assert s.hear("We use a couple of firms.")[0] == "Thanks so much. Who looks after contractors there?"


# ---------------------------------------------------------------- 2. goodbye -> the close now, never more pitch
@pytest.mark.parametrize("said", ["Okay, that's fine, thanks. Bye.", "Bye.", "Oh right. Okay, thanks. Bye.",
                                  "Okay. Not today, thanks. Bye.", "Not today, thanks.", "Right, thanks, bye-bye."])
def test_a_goodbye_gets_the_close_at_once_and_the_call_ends(ctx, said):
    s = _talk(ctx)                                        # no more model replies: it must not be asked
    reply, end = s.hear(said)
    assert (reply, end) == (SHORT, True) and s.done and s.outcome == "talked"
    assert s.transcript[-1]["note"] == "close: the caller said goodbye"


def test_split_goodbye_robot_16(ctx):
    """'Okay, that's fine. Thanks.' then 'Bye.' - her pitch after the first half is not said; the close is."""
    seen = []
    s = _talk(ctx, ["Lovely, thanks for that. So, who's the best person to send our details to for contractors?"],
              seen)
    reply, end = s.hear("Okay, that's fine. Thanks.")
    assert "best person" not in reply and "contractors" not in reply
    assert reply == "Lovely, thanks for that. " + script.close(ctx.limits, thanked=True) and not end
    assert "wrapping up" in seen[-1][1]
    assert s.hear("Bye.") == ("", True)                   # the close said 'Bye.' already: no second goodbye


def test_okay_thanks_after_her_pitch_is_never_answered_with_pitch_robot_14(ctx):
    s = _talk(ctx, ["Sure, so basically, we do the day-to-day repairs and maintenance across London. Who looks after "
                    "contractors on your side?"])
    reply, end = s.hear("Okay, thanks.")
    assert reply == SHORT and not end                     # only pitch -> the close (opt-out + goodbye), not FALLBACK


def test_a_check_after_okay_thanks_is_said(ctx):
    s = _talk(ctx, ["No worries. Shall I leave it there?"])
    assert s.hear("Okay, thanks.") == ("No worries. Shall I leave it there?", False)


def test_okay_thanks_right_after_the_opening_is_not_a_wrap_up(ctx):
    seen = []
    s = _session(ctx, ["Thanks. It's a quick one about your contractor list, is now alright?",
                       "Who looks after contractors there?"], seen)   # SARAH-FLOW (#23): no second time check -
    s.opening()                                                        # the move-on reply
    s.hear("Okay, thanks.")
    assert "wrapping up" not in seen[0][1]


def test_silence_after_a_wrap_up_is_the_close_not_still_there(ctx):
    clk = Clock()
    cid = _row(ctx, "+442079460998")
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                  "VALUES (?, 'tokW', 'sip', 'c1', 1, 'dialing', datetime('now'))", (cid,))
    replies = ["Right. We do day-to-day repairs across London. How does your list work?", "No worries. Shall I leave "
               "it there?"]
    b = agent.TurnBridge(ctx, "tokW", amd="HUMAN", llm=lambda s, u: replies.pop(0), clock=clk,
                         cfg={"tts_provider": "piper"})
    b.media_started()
    b.session.opening()
    b.session.hear("Yeah, go on.")
    b.session.hear("Okay, thanks.")                       # robot #15: its 'Bye.' never reached her
    assert b.session.wrapped_up()
    clk.t = 5.0
    b.audio_started()
    clk.t = 7.0
    b.audio_stopped()
    clk.t = 30.0
    text, end = b.tick()
    assert (text, end) == (SHORT, True) and b.still_there_count == 0
    assert b.session.transcript[-1]["note"] == "close: silence after they wrapped up"


def test_the_close_after_silence_says_goodbye_once(ctx):
    clk = Clock()
    s = _session(ctx, [], clock=clk)
    s.opening()
    clk.t = session_mod.CLOSE_AT_S
    assert s.tick() == (SHORT, False)
    clk.t += session_mod.CLOSE_SILENCE_S
    assert s.tick() == ("", True)                         # the line goes down: 'Thanks, bye.' was said


# ---------------------------------------------------------------- 3. the address when asked (Ray 15:10 / 15:18 UK)
# COMPANY-FACTS (coordinator 17 Dec 16:45 UK): 'Where are you based?' is 'We're London-based' (the model, from the
# facts); the registered office line only when they ask for the address
@pytest.mark.parametrize("ask", ["What's your address?", "What's your registered address?",
                                 "Have you got a postal address?"])
def test_the_address_is_given_when_asked(ctx, ask):
    s = _talk(ctx)
    reply, end = s.hear(ask)
    assert reply == script.contact_line(ctx.limits) and "71 to 75 Shelton Street, London WC2H 9JQ" in reply
    assert not end


def test_the_address_after_the_close_then_the_line_goes_down(ctx):
    s = _talk(ctx, ["[END]"])
    assert s.hear("We're fine for contractors.")[0] == SHORT
    assert s.hear("Sorry, what's your address?") == (script.contact_line(ctx.limits), False)
    assert s.hear("Okay, bye.") == ("", True)


def test_an_email_address_question_is_not_the_postal_address():
    assert not script.asks_address("What's your email address?") and script.asks_address("What's your address?")
    assert not script.asks_address("Where are you based?")                   # COMPANY-FACTS: 'We're London-based'


# ---------------------------------------------------------------- 4. names they never gave
def test_a_misheard_name_is_never_used_robot_12(ctx):
    # BRAIN4 (Ray's call 13): a name they said is never checked back ('did you say Roy Wright?') - the model is asked
    # again, and its 'Thanks, Roy.' loses the name
    s = _talk(ctx, ["Sorry, Roy, did you say Roy Wright?", "Thanks, Roy. Who looks after contractors there?"])
    assert s.hear("Roy Wright.")[0] == "Thanks. Who looks after contractors there?"


def test_a_name_they_gave_may_be_used(ctx):
    s = _session(ctx, ["Thanks, Sam. Have you got two minutes?"])
    s.opening()
    assert s.hear("Hi, Sam speaking, who's this?")[0] in ("Thanks, Sam. Have you got two minutes?",
                                                         script.briefed_who_line())


@pytest.mark.parametrize("text, want", [("Thanks, Roy.", "Thanks."), ("Roy, can I ask who that is?",
                                                                         "Can I ask who that is?"),
                                        ("Thanks Roy.", "Thanks."), ("We cover London, Croydon, and Kent.",
                                                                     "We cover London, Croydon, and Kent.")])
def test_drop_unclear_name(text, want):
    assert script.drop_unclear_name(text, ["Roy Wright."]) == want


# ---------------------------------------------------------------- 5. turn length (limits voice.turn_max_words)
def test_a_forty_word_monologue_is_cut_robot_15(ctx):
    s = _session(ctx, ["Got it. Brilliant, thanks. So, um, we're a London repairs and maintenance contractor, and "
                       "we're looking to get onto approved contractor lists for blocks like yours across London and "
                       "the home counties, so how does that usually work on your side?"])
    s.opening()
    said, _ = s.hear("Yeah, go on.")
    assert len(said.split()) <= script.turn_max_words(ctx.limits) + 2
    assert "home counties" not in said and "looking to get" not in said


def test_turn_max_words_comes_from_limits(ctx):
    assert script.turn_max_words(ctx.limits) == 20
    assert script.turn_max_words(None) == script.TURN_WORDS_DEFAULT


def test_shorten_keeps_whole_clauses():
    long = ("So we're a London repairs and maintenance contractor, and we're looking to get on approved contractor "
            "lists for blocks like yours across London.")
    assert script.shorten(long, 16) == "So we're a London repairs and maintenance contractor."
    assert script.shorten("We'd like to get ConstFix on your approved contractors list, so how does that work on "
                          "your side?", 12) == "How does that work on your side?"
    assert script.shorten("Short and sweet.", 5) == "Short and sweet."


# ---------------------------------------------------------------- 6. the scorer agrees
def test_the_loopback_scorer_sees_the_close_after_goodbye(ctx):
    s = _talk(ctx)
    s.hear("Okay, that's fine, thanks. Bye.")
    line = {"events": [{"who": "robot", "t": 1.0, "end": 2.0, "text": "Okay, that's fine, thanks. Bye."}]}
    sc = loopback_score.score(line, {"transcript": s.transcript, "metrics": {}})
    assert sc["n"].get("after_bye") == "close" and sc["n"]["closed"]
    assert not any("kept talking after the caller said goodbye" in f for f in sc["fails"])
