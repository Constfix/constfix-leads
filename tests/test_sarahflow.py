"""SARAH-FLOW 17 Dec - the shape of a call, from the robot calls after release 2204 (#190-#220) and before:
  - busy ('I'm in the middle of something, I can't really talk now'): 5/5 calls with no close - 'No worries, I'll be
    quick.' / 'It's just a quick one about getting ConstFix on your contractor list', then 'still there?' twice and the
    caller gone (#175, #203, #205, #212);
  - 'Sorry, what?' three times got the same who line three times (#189); 'Who's this, and what's it regarding?' got it
    again (#195); 'the line's rubbish' four times, no close (#198);
  - Ray's gas line for a boiler mentioned in passing (#201, #208, #218) and three times in one call (#206, #208);
  - 'who is this?' misheard ('SOTY What is this?', 'Who did you see where?') answered without her name (#199, #207);
  - the scorer: 'no close' when the robot itself hung up at its 120 s limit or 0.8 s after its own last words (no turn
    for her), and a line said again because the caller asked 'Sorry, what?' counted as repeating herself;
  - the bug judge marked Ray's approved short close as 'no_close' (#179, #218).
Every reply below uses only Ray's approved fixed lines (LET_GO, the short close, BRIEFED_WHO, GAS_LINE) or the model's
own words. Fake data only: no network."""
import pytest

from leadbot.voice import agent, calls, consent, script
from leadbot.voice.session import CallSession

SHORT = ("You can email us at sales at constfix dot co dot uk, and if you'd rather we didn't call again, just say and "
         "we'll take you off our list. Thanks, bye.")
LET_GO_CLOSE = "I'll let you go. " + SHORT


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def _row(ctx, number="+442079460997"):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    return ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                         "imported_at) VALUES (?, 'Oakfield Block Management', 'ok', 1, 'test', 1, 'x', "
                         "datetime('now'))", (number,))


def _session(ctx, replies, seen=None):
    cid = _row(ctx)
    call_id = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                            "(?, ?, 'sip', 1, 'dialing', datetime('now'))", (cid, f"tokF{cid}"))
    replies = list(replies)

    def llm(system, user):
        if seen is not None:
            seen.append((system, user))
        return replies.pop(0) if replies else pytest.fail("the model was not expected here")
    return CallSession(ctx, call_id, llm=llm)


# ---------------------------------------------------------------- 1. busy: let them go, kindly and fast
@pytest.mark.parametrize("said", ["Sorry, I'm in the middle of something, I can't really talk now.",
                                  "Sorry. I'm in the middle of something.", "Bad time, sorry.", "I'm driving.",
                                  "Hello Sarah. Not really, I'm at work.", "Not now, sorry."])
def test_cant_talk_is_heard(said):
    assert script.cant_talk(said)


@pytest.mark.parametrize("said", ["Look, I'm a bit busy, so make it quick.", "Go on then, quickly. I've got about four "
                                  "viewings.", "Yeah, go on, I've got a minute.", "We're busy with lots of jobs.",
                                  "Right, two minutes. What's ConstFix do?", "Hello, yes, who's this? Sorry, I've only "
                                  "got a minute. I'm just about to go into a meeting."])
def test_a_rushed_caller_who_still_listens_is_not_cant_talk(said):
    assert not script.cant_talk(said)


def test_busy_robot_212_her_pitch_is_never_said_and_she_lets_them_go(ctx):
    seen = []
    s = _session(ctx, ["Right. No worries, sorry to catch you mid-something. It's quick, just about getting ConstFix "
                       "on your contractor list, so who looks after that?"], seen)
    s.opening()
    reply, end = s.hear("Sorry, I am in the middle of something. I can't really talk now.")
    assert "contractor list" not in reply and "quick" not in reply
    assert reply.endswith(LET_GO_CLOSE) and not end                  # one more turn to hear 'don't call' / 'bye'
    assert s.transcript[-1]["note"].startswith("close")
    assert "can't talk now" in seen[-1][1] and "I'll be quick" in seen[-1][1]   # the model was told
    assert s.hear("Okay, bye.") == ("", True)                       # 'Thanks, bye.' said: the line goes down


def test_busy_robot_175_ill_be_quick_goes_and_the_question_stays(ctx):
    s = _session(ctx, ["No worries, I'll be quick. Is there a better time I could ring back?"])
    s.opening()
    reply, end = s.hear("Sorry, I'm in the middle of something, I can't really talk now.")
    assert "quick" not in reply and reply.endswith("Is there a better time I could ring back?") and not end


def test_busy_offer_to_send_our_details_is_kept(ctx):
    s = _session(ctx, ["Got it, sorry to catch you mid-something. Would you rather I just send our details over by "
                       "email?"])
    s.opening()
    reply, _ = s.hear("Sorry, I'm in the middle of something, I can't really talk now.")
    assert reply.endswith("send our details over by email?")


def test_busy_twice_robot_203_she_lets_them_go_in_code(ctx):
    s = _session(ctx, ["Got it, thanks. Sorry to catch you mid-something. Would a call back suit better, or shall we "
                       "just email our details over?"])              # the second reply is never asked for
    s.opening()
    s.hear("Sorry, I'm in the middle of something.")
    reply, end = s.hear("I can't really talk now.")
    assert (reply, end) == (LET_GO_CLOSE, True) and s.done
    assert s.transcript[-1]["note"] == "close: still can't talk after her one question"


def test_after_her_busy_question_their_answer_ends_the_call(ctx):
    seen = []
    s = _session(ctx, ["No worries. Is there a better time to try you?", "Lovely, I'll make a note of that. [END]"],
                 seen)
    s.opening()
    s.hear("Bad time, sorry.")
    reply, end = s.hear("Try tomorrow.")
    assert "add [END]" in seen[-1][1] and "can't talk now" in seen[-1][1]
    assert reply.endswith(SHORT)                                     # the close, at once


def test_silence_after_busy_and_her_question_is_the_close_not_still_there(ctx):
    """Robot #205: 'Is there a better time I could ring back?' then silence -> 'still there?' twice, robot gone."""
    clk = Clock()
    cid = _row(ctx, "+442079460996")
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                  "VALUES (?, 'tokB', 'sip', 'c1', 1, 'dialing', datetime('now'))", (cid,))
    replies = ["Got it. Of course, no problem at all. Is there a better time I could ring back?"]
    b = agent.TurnBridge(ctx, "tokB", amd="HUMAN", llm=lambda s, u: replies.pop(0), clock=clk,
                         cfg={"tts_provider": "piper"})
    b.media_started()
    b.session.opening()
    b.session.hear("Sorry, I'm in the middle of something. I can't really talk now.")
    assert b.session.wrapped_up() and b.session.busy_wrapped()
    clk.t = 5.0
    b.audio_started()
    clk.t = 7.0
    b.audio_stopped()
    clk.t = 30.0
    text, end = b.tick()
    assert (text, end) == (LET_GO_CLOSE, True) and b.still_there_count == 0
    assert b.session.transcript[-1]["note"] == "close: silence after they said they can't talk"


# ---------------------------------------------------------------- 2. who / 'Sorry, what?' / a bad line: never a loop
def test_sorry_what_three_times_robot_189(ctx):
    seen = []
    s = _session(ctx, ["It's Sarah from ConstFix, we're a London repairs and maintenance company. Just about getting "
                       "us on your contractor list. Can you hear me okay?"], seen)
    s.opening()
    assert s.hear("Sorry. What?") == (script.briefed_who_line(), False)
    reply, end = s.hear("Sorry, what?")                              # the same line again before: never now
    assert script.briefed_who_line() not in reply and "London repairs and maintenance company" not in reply
    assert reply.endswith("Can you hear me okay?") and not end
    assert "Don't say that line again" in seen[-1][1]
    reply, end = s.hear("Sorry, what?")                              # three times running: she lets them go
    assert (reply, end) == (LET_GO_CLOSE, True)
    assert s.transcript[-1]["note"] == "close: they couldn't hear her three times running"


def test_who_and_what_again_robot_195_gets_what_it_is_about(ctx):
    s = _session(ctx, ["Sorry, I'm calling about getting ConstFix on your approved contractor list. Who looks after "
                       "that there?"])
    s.opening()
    assert s.hear("Hello? Sorry. Who's that?")[0] == script.briefed_who_line()
    reply, _ = s.hear("Hello Who's this? and what's it regarding?")
    assert reply != script.briefed_who_line() and "contractor list" in reply


def test_a_bad_line_three_times_robot_198_ends_kindly(ctx):
    s = _session(ctx, ["Yes, Sarah from ConstFix. Is now a bad time?"])
    s.opening()
    s.hear("Hello. Yes, who's this?")
    s.hear("Sorry, you've cut out a bit. Did you say Sarah from ConstFix?")
    reply, end = s.hear("Sorry, the line's rubbish. Did you say ConstFix?")
    assert (reply, end) == (LET_GO_CLOSE, True)


def test_an_ai_question_in_the_third_sorry_is_still_answered_first(ctx):
    s = _session(ctx, ["Yes, Sarah from ConstFix. Is now a bad time?"])
    s.opening()
    s.hear("Who's this?")
    s.hear("Sorry, the line's rubbish.")
    reply, end = s.hear("I can't hear you properly. Is this a robot?")
    assert reply.startswith(script.disclosure_for("Is this a robot?")) and reply.endswith(LET_GO_CLOSE) and end


@pytest.mark.parametrize("said", ["SOTY What is this?", "Who did you see where?",
                                  "Sorry, sorry if he did you say you were.", "What is this?"])
def test_misheard_who_questions_get_her_name_robot_199_207(ctx, said):
    s = _session(ctx, [])                                            # in code: the model is never asked
    s.opening()
    assert s.hear(said) == (script.briefed_who_line(), False)


def test_whats_that_about_a_word_she_used_is_not_a_who_question():
    assert not script.who_confused("What's that?") and not script.who_confused("And what's it about?")


# ---------------------------------------------------------------- 3. Ray's gas line: asked, once a call
@pytest.mark.parametrize("said", ["Right, go on then, what do you want? Be quick, I've got a boiler mandu.",
                                  "Sorry, awful day, the boiler's gone at home. Who looks after the contracts, anyway?",
                                  "Go on then, quickly. I've got about four viewings and a boiler clanking in the "
                                  "back."])
def test_a_boiler_of_their_own_in_passing_is_not_a_gas_question(said):
    assert script.gas_aside(said) and not script.asks_about_gas(said)


@pytest.mark.parametrize("said", ["Do you do boilers?", "The central heating's playing up.",
                                  "Our boiler's broken in block B, can you do that?", "We need a gas engineer.",
                                  "My boiler's gone at home, can you sort it?"])
def test_a_gas_question_still_gets_rays_line(said):
    assert script.asks_about_gas(said) and not script.gas_recap(said)


def test_said_back_is_a_recap():
    assert script.gas_recap("Right So no gas.") and script.gas_recap("No gas or boilers. Do you cover Essex too?")
    assert not script.gas_recap("Do you do gas?")


def test_said_back_after_the_gas_line_is_not_answered_with_it_again_robot_206(ctx):
    seen = []
    s = _session(ctx, ["That's right, no gas or boilers, I'm afraid. Is it mostly lettings work you need covering?"],
                 seen)
    s.opening()
    assert s.hear("Do you do gas or boilers?") == (script.GAS_LINE, False)
    reply, _ = s.hear("Right, so no gas.")
    assert script.GAS_LINE not in reply and reply.startswith("That's right, no gas or boilers")
    assert "don't say that line again" in seen[-1][1]


def test_a_gas_offer_after_the_gas_line_is_dropped_not_the_line_again_robot_208(ctx):
    s = _session(ctx, ["Oh no, we can sort your boiler out too. Who looks after contractors there?"])
    s.opening()
    s.hear("Do you do boilers?")
    reply, _ = s.hear("Sorry, awful day, the boiler's gone at home. Who looks after the contracts, anyway?")
    assert script.GAS_LINE not in reply and "sort your boiler" not in reply
    assert reply.endswith("Who looks after contractors there?")


def test_a_boiler_man_due_is_answered_by_the_model_not_the_gas_line_robot_201(ctx):
    seen = []
    s = _session(ctx, ["Course, I'll keep it short. We'd like to be on your approved contractor list, how does that "
                       "work there?"], seen)
    s.opening()
    reply, _ = s.hear("Right, go on then, what do you want? Be quick, I've got a boiler mandu.")
    assert script.GAS_LINE not in reply and "contractor list" in reply
    assert "don't mention gas, boilers or heating yourself" in seen[-1][1]


# ---------------------------------------------------------------- 4. an interrupted close: never twice once heard
def test_a_close_heard_up_to_the_opt_out_is_not_said_again_robot_165(ctx):
    s = _session(ctx, ["[END]"])
    s.opening()
    s.hear("We're fine for contractors, thanks.")
    s.interrupted("You can email us at sales at constfix dot co dot uk, and if you'd rather we didn't call again, just "
                  "say")
    assert s.transcript[-1]["note"] == "interrupted close"
    assert s.hear("That's right.") == (script.GOODBYE, True)        # it used to be the whole close again
    assert s.done and SHORT not in s.transcript[-1]["text"]


def test_a_close_cut_before_the_opt_out_is_still_said_again(ctx):
    s = _session(ctx, ["[END]"])
    s.opening()
    s.hear("We're fine for contractors, thanks.")
    s.interrupted("You can email us at sales at")
    assert s.hear("That's right.") == (SHORT, False)                 # PECR: the opt-out offer must be heard
    s.interrupted(SHORT)                                             # heard in full this time, 'Thanks, bye.' too
    assert s.hear("Okay.") == ("", True)


# ---------------------------------------------------------------- 5. never the same sentence twice in one turn
def test_the_move_on_reply_does_not_say_got_it_thanks_again_robot_235(ctx):
    s = _session(ctx, ["Sorry, didn't quite catch that, did you say luck management?",
                       "Got it, thanks. Sorry, did you say luck management?",              # asked again: dropped
                       "Got it, thanks. Is it you who looks after contractors there?"])    # the move-on reply
    s.opening()
    s.hear("Luck management.")
    reply, end = s.hear("Yeah.")
    assert reply == "Okay, thanks. Is it you who looks after contractors there?" and not end   # ACKS 7/: no 'Got it' 
    assert ls_repeated(s) == []


def test_a_sentence_already_said_in_the_turn_is_dropped(ctx):
    s = _session(ctx, ["Fair enough. We do day-to-day repairs across London. We do day-to-day repairs across London. "
                       "How does your list work?"])
    s.opening()
    s.hear("Yeah, go on.")
    reply = s.transcript[-1]["text"]
    assert reply.count("day-to-day repairs across London") == 1


def ls_repeated(s):
    from leadbot.voice import loopback_score
    return loopback_score.repeated(s.transcript)


# ---------------------------------------------------------------- 6. gas plus another question: both answered
def test_gas_and_another_question_get_rays_line_then_the_answer_robot_206(ctx):
    seen = []
    s = _session(ctx, ["Yes, we cover Essex too."], seen)
    s.opening()
    reply, end = s.hear("No gas or boilers. Do you cover Essex too?")
    assert reply == script.GAS_LINE + " Yes, we cover Essex too." and not end
    her = [t for t in s.transcript if t["who"] == "ai"]
    assert her[-2]["text"] == script.GAS_LINE and her[-1]["text"] == "Yes, we cover Essex too."   # two lines
    assert script.GAS_LINE in seen[-1][1] and "answer only the rest" in seen[-1][1]   # the model saw it


def test_a_false_history_with_a_boiler_contract_is_answered_too_robot_241(ctx):
    s = _session(ctx, ["No, I don't think we've spoken before. Who looks after contractors there?"])
    s.opening()
    reply, _ = s.hear("Right. Urang yesterday. Then you? Same chap about the boiler contract.")
    assert reply.startswith(script.GAS_LINE) and "we've spoken before" in reply


def test_gas_said_again_by_the_model_after_the_line_goes_and_nothing_else_is_added(ctx):
    s = _session(ctx, ["We can look at your boilers though.", "We can look at your boilers though."])
    s.opening()
    reply, end = s.hear("Do you do boilers? We need a plumber for block C as well.")
    assert reply == script.GAS_LINE and not end                     # no offer, no 'The team will confirm'


def test_a_gas_question_alone_is_still_rays_line_in_code(ctx):
    s = _session(ctx, [])                                            # the model is never asked
    s.opening()
    assert s.hear("Do you do boilers?") == (script.GAS_LINE, False)


def test_busy_a_blocked_call_back_time_is_not_replaced_by_the_fallback_robot_256(ctx):
    s = _session(ctx, ["Right, of course, no problem at all. I'll give you a ring back tomorrow at ten."])
    s.opening()
    reply, end = s.hear("Sorry, I'm in the middle of something. I can't really talk now.")
    assert script.FALLBACK not in reply and "tomorrow" not in reply
    assert reply.endswith(LET_GO_CLOSE) and not end


# ---------------------------------------------------------------- 7. Ray's test call #18 (live, 19:38 UTC, his phone)
def test_ray_18_no_third_intro_after_the_reopen_and_hi_sarah(ctx):
    seen = []
    s = _session(ctx, ["Got it. Hi there, yeah, it's Sarah, calling from ConstFix. Is now alright for a quick chat?",
                       "I'm calling about getting ConstFix on your approved contractor list."], seen)   # (move-on)
    s.opening()
    s.interrupted("Hi, it's")                                        # [0] the opening, cut after 'Hi, it's'
    assert s.reopen_opening() == script.REOPEN_SHORT                 # [1] 'Hi, sorry, it's Sarah from ConstFix.'
    reply, end = s.hear("Hi. Hi, Sarah.")                            # [2]
    # [3] was her third intro; since #23 the time is never asked twice either (the opening asked it): straight to why
    assert reply == "Hi there! I'm calling about getting ConstFix on your approved contractor list." and not end
    assert "they know who you are" in seen[-1][1] and "may be misheard" not in seen[-1][1]


def test_ray_18_myself_me_is_an_answer_not_a_mishearing(ctx):
    seen = []
    s = _session(ctx, ["Brilliant, thanks for making time. So, um, who looks after contractors on your side at the "
                       "moment?", "Ah, lovely. How does someone usually get set up on your approved list?"], seen)
    s.opening()
    s.hear("Yeah, sure. Let's have a talk.")                         # [4] -> [5]
    reply, _ = s.hear("Myself, me")                                  # [6]
    assert "may be misheard" not in seen[-1][1]                      # [7] was 'did you say it's you who ...?'
    assert reply == "Ah, lovely. How does someone usually get set up on your approved list?"


def test_ray_18_after_yes_i_did_no_saying_back_she_moves_on(ctx):
    seen = []
    s = _session(ctx, ["Who looks after contractors on your side at the moment?",
                       "Okay, thanks, so it's you who looks after contractors.",                    # [9] as said
                       "Great. How does someone usually get set up on your approved list?"], seen)  # the move-on
    s.opening()
    s.hear("Yeah, go on.")
    s._say("them", "Myself, me")                                     # [6] and [7] as they were (lesson 5 now drops
    s._say("ai", "Sorry, I didn't quite catch that, did you say it's you who handles contractors?")   # that check)
    reply, end = s.hear("Yeah, I did.")                              # [8]
    assert reply == "Great. How does someone usually get set up on your approved list?" and not end
    assert "don't say it back" in seen[-2][1]


def test_ray_18_yes_i_do_after_her_saying_back_gets_the_next_question_only(ctx):
    s = _session(ctx, ["Who looks after contractors on your side at the moment?",
                       "Okay, thanks, so it's you who looks after contractors.",
                       "Okay. Thanks, so you're the one who looks after contractors. Quick one then: how does someone "
                       "usually get set up on your approved list?"])
    s.opening()
    s.hear("Yeah, go on.")
    s.hear("Myself, me")                                             # a saying-back once, after an answer: fine
    reply, _ = s.hear("Yes, I do.")                                  # [10]
    assert "you're the one" not in reply and reply.endswith("how does someone usually get set up on your approved "
                                                             "list?")


def test_her_intro_stays_when_they_ask_who_or_her_name_and_an_ai_line_is_never_touched(ctx):
    assert script.drop_intro("I'm Sarah, ConstFix's AI assistant.") == "I'm Sarah, ConstFix's AI assistant."
    s = _session(ctx, ["It's Sarah, from ConstFix."])
    s.opening()
    assert s.hear("Sorry, what was your name again?")[0] == "It's Sarah, from ConstFix."


# ---------------------------------------------------------------- 8. Ray's test call #19 (live, 19:59 UTC, Scribe)
def test_ray_19_urang_is_their_answer_not_a_mishearing(ctx):
    seen = []
    s = _session(ctx, ["Right. Who are you using at the moment for repairs?",                       # [4]
                       "Ah, right. Do you ever need a backup for when they can't get out?"], seen)
    s.opening()
    s.hear("Yeah, go on.")
    reply, _ = s.hear("Urang.")                                      # [5] (it was 'what was that name again?')
    assert "may be misheard" not in seen[-1][1] and "the firm they use" in seen[-1][1]
    assert reply == "Ah, right. Do you ever need a backup for when they can't get out?"


def test_ray_19_a_blocked_client_name_drops_only_that_sentence_never_the_fallback(ctx):
    s = _session(ctx, ["Right. Who are you using at the moment for repairs?",                       # [4]
                       "Got it, thanks. We do a lot of work alongside Urang, actually.",            # [8] as written
                       "Do you ever need a backup for when they can't get out?"])                   # the next step
    s.opening()
    s.hear("Yeah, go on.")
    reply, end = s.hear("Urang.")
    assert script.FALLBACK not in reply and "Urang" not in reply and not end
    assert reply == "Okay, thanks. Do you ever need a backup for when they can't get out?"   # ACKS 7/: no 'Got it' 


def test_ray_19_a_client_name_dropped_while_moving_on_never_ends_the_call(ctx):
    """With SARAH-STYLE's 'what was that name again?' dropped as pressing, the move-on reply named the client: the
    merged code closed the call (lead, release 0010)."""
    s = _session(ctx, ["Right. Who are you using at the moment for repairs?", "Sorry, what was that name again?",
                       "Got it, thanks. We work with Urang too."])
    s.opening()
    s.hear("Yeah, go on.")
    reply, end = s.hear("Urang.")
    assert reply == "Okay, thanks." and not end and not s.done and script.FALLBACK not in reply   # ACKS 7/


def test_ray_19_nothing_left_but_the_client_name_is_a_plain_got_it(ctx):
    s = _session(ctx, ["Right. Who are you using at the moment for repairs?", "We work with Urang too.",
                       "Urang are great."])                          # the move-on try names them again
    s.opening()
    s.hear("Yeah, go on.")
    reply, end = s.hear("Urang.")
    assert reply == "Okay." and not end and not s.done               # never 'The team will confirm that for you.'


# ---------------------------------------------------------------- 9. a dead line: 'still there?' once, then the close
def test_silence_after_still_there_is_the_close_never_still_there_twice_robot_179_218(ctx):
    clk = Clock()
    cid = _row(ctx, "+442079460995")
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                  "VALUES (?, 'tokD', 'sip', 'c1', 1, 'dialing', datetime('now'))", (cid,))
    b = agent.TurnBridge(ctx, "tokD", amd="HUMAN", llm=lambda s, u: "Sorry, what was that?", clock=clk,
                         cfg={"tts_provider": "piper"})
    b.media_started()
    b.session.opening()
    b.session.hear("Yeah. Hello. He's safe.")                        # robot #179: 'Who's this?' misheard
    clk.t = 2.0
    b.audio_started()
    clk.t = 3.0
    b.audio_stopped()
    clk.t = 12.0
    assert b.tick() == (script.STILL_THERE, False)                   # T4
    clk.t = 12.5
    b.audio_started()
    clk.t = 13.5
    b.audio_stopped()
    clk.t = 22.0
    text, end = b.tick()                                             # T5 was 'Hello? You still there?' again
    assert (text, end) == (SHORT, True) and b.still_there_count == 1
    assert b.session.transcript[-1]["note"] == "close: no answer after 'still there?'"


def test_a_boiler_at_home_never_gets_the_gas_line_even_if_the_model_mentions_it_robot_271(ctx):
    s = _session(ctx, ["Oh, a dead boiler at four in the morning is the worst. Who looks after contractors there?"])
    s.opening()
    reply, _ = s.hear("Yeah, go on, but make it quick. Awful morning, the boiler's gone at home.")
    assert script.GAS_LINE not in reply and "boiler" not in reply, reply
    assert reply == "Who looks after contractors there?"


# ---------------------------------------------------------------- 10. never one stock line on a loop
def test_no_usable_reply_twice_running_lets_them_go_never_the_stock_line_again_robots_310_312_316(ctx):
    s = _session(ctx, ["", "", ""])                                 # the model gave nothing usable (robot #316)
    s.opening()
    assert s.hear("I get about 10 of these calls a day. So make it quick. Right.") == (script.FALLBACK, False)
    reply, end = s.hear("So what's this about then? Get on with it.")
    assert reply == LET_GO_CLOSE and end and s.done                  # it was the stock line 6 times more
    assert s.transcript[-1]["note"] == "close: no usable reply twice running"


def test_one_stock_line_after_a_real_reply_is_still_fine(ctx):
    s = _session(ctx, ["", "Right, so we'd like to be on your contractor list. Who looks after that?", ""])
    s.opening()
    assert s.hear("Do you do EICRs?") == (script.FALLBACK, False)
    assert s.hear("Okay, go on then.")[0].endswith("Who looks after that?")
    assert s.hear("Are you insured?") == (script.FALLBACK, False)   # not twice running: still the line


# ---------------------------------------------------------------- 11. teacher's #1: who's this? short; time asked once
WHO_FIRST = "It's Sarah from ConstFix, we're a London repairs and maintenance company."


def _robot_session(ctx, replies, seen=None):
    from leadbot.voice import loopback
    s = _session(ctx, replies, seen)
    tok = loopback.TOKEN_PREFIX + "flowtest"
    ctx.db.execute("UPDATE voice_calls SET token=? WHERE id=?", (tok, s.call_id))
    s.call = dict(s.call, token=tok)
    return s


def test_who_after_a_yes_never_asks_for_time_again_robots_273_279_296(ctx):
    s = _session(ctx, ["Lovely. We'd like to get ConstFix on your approved contractor list. Who looks after that?"])
    s.opening()
    s.hear("Yeah, go on.")                                           # a yes to 'have you got two minutes?'
    reply, _ = s.hear("Sorry, who's this again?")
    assert reply == WHO_FIRST and "two minutes" not in reply         # was the whole line + 'Have you got two minutes?'


def test_who_before_any_yes_still_asks_once(ctx):
    s = _session(ctx, [])
    s.opening()
    assert s.hear("Sorry, who is this?") == (script.briefed_who_line(), False)   # real calls: Ray's line as it is


def test_robot_calls_get_the_short_who_answer(ctx):
    s = _robot_session(ctx, ["Lovely. We'd like to get ConstFix on your approved contractor list. Who looks after that?"])
    s.opening()
    assert s.hear("Sorry, who is this?") == ("It's Sarah from ConstFix. Have you got two minutes?", False)
    s.hear("Yeah, go on.")
    assert s.hear("Who did you say you were?") == ("It's Sarah from ConstFix.", False)


def test_her_own_time_question_after_a_yes_is_dropped_in_any_words_robot_285(ctx):
    s = _session(ctx, ["Great. We'd like to get on your contractor list. Is now still okay for a quick chat?",
                       "Have you got a sec? Who looks after contractors?"])
    s.opening()
    reply, _ = s.hear("Yeah, go on, make it quick.")
    assert "still okay" not in reply and "contractor list" in reply
    reply, _ = s.hear("Right.")
    assert "got a sec" not in reply and reply.endswith("Who looks after contractors?")


# ---------------------------------------------------------------- 12. lesson 5: never re-ask what they already said
def test_ray_18_a_check_of_what_they_just_told_her_is_dropped(ctx):
    s = _session(ctx, ["Who looks after contractors on your side at the moment?",
                       "Sorry, I didn't quite catch that, did you say it's you who handles contractors?",   # [7]
                       "Great. How does someone usually get set up on your approved list?"])
    s.opening()
    s.hear("Yeah, go on.")
    reply, _ = s.hear("Myself, me")                                  # [6]
    assert reply == "Great. How does someone usually get set up on your approved list?"


def test_ray_19_the_firm_they_named_is_never_asked_again_in_other_words(ctx):
    seen = []
    s = _session(ctx, ["Right. Who are you using at the moment for repairs?",
                       "Got it. And which firm do you usually call out for repairs?",
                       "Do you ever need a backup for when they can't get out?"], seen)
    s.opening()
    s.hear("Yeah, go on.")
    reply, _ = s.hear("Urang.")
    assert "which firm" not in reply and reply.endswith("Do you ever need a backup for when they can't get out?")
    assert "already told you" in seen[1][1] and "who they use" in seen[1][1]


def test_we_use_our_own_team_means_she_never_asks_if_they_use_contractors(ctx):
    s = _session(ctx, ["Makes sense. What kind of properties do you look after?",
                       "Lovely. Do you use any outside contractors at all?",
                       "Would it help to have a backup on file for busy spells?"])
    s.opening()
    s.hear("Yeah, go on.")
    s.hear("We mostly use our own team for repairs.")
    reply, _ = s.hear("We manage blocks of flats in Croydon.")
    assert "outside contractors" not in reply and reply.endswith("busy spells?")


def test_what_kind_of_properties_is_never_asked_after_they_said(ctx):
    s = _session(ctx, ["Nice. What kind of properties are they, mostly?", "Who looks after repairs for those?"])
    s.opening()
    reply, _ = s.hear("Go on. We're a lettings agency, mostly flats in Lewisham.")
    assert "kind of properties" not in reply and reply.endswith("Who looks after repairs for those?")


# ---------------------------------------------------------------- 13. Ray's test call #20 (20:42 UTC): endings
def _ray20(ctx, replies, seen=None, turns=2):
    s = _session(ctx, ["Brilliant, thanks. So, um, we do repairs and maintenance across London. Who looks after your "
                       "contractors at the moment?", *replies], seen)
    s.max_turns = turns                                              # (the call reached the 14-turn cap at [29])
    s.opening()
    s.hear("Yeah, sure.")                                            # [7]
    return s


def test_ray_20_an_unfinished_question_at_the_cap_is_not_closed_on(ctx):
    s = _ray20(ctx, ["Fair question. We've done over thirty thousand jobs since we started.",          # [28]
                     "Sorry, go on?",                                                                  # to [29]
                     "We also do damp and mould, leaks and doors, all with photos and an itemised invoice."])
    s.hear("Yeah. So what's the benefits of ConstFix? Why should we choose them?")                     # [27]
    reply, end = s.hear("Okay. What has...")                                                           # [29]
    assert reply == "Sorry, go on?" and not end                      # it was the whole close, mid-question
    reply, end = s.hear("What else do you do?")                      # his question: answered, then the close
    assert reply.startswith("We also do damp and mould") and reply.endswith(SHORT)


def test_ray_20_never_the_close_again_when_they_talk_over_it(ctx):
    s = _ray20(ctx, ["Sorry, I meant you can email us anytime. We also cover roofs, drains and electrics.",
                     "Sorry, that's only if you want to send something over. What else can I tell you?"])
    s._close()                                                       # [30] the close ...
    s.interrupted("You can email us at sales at constfix dot co dot uk, and")       # ... cut by Ray
    reply, end = s.hear('I never said you, I need to email you. I said, "What else?"')                # [31]
    assert SHORT not in reply and "roofs, drains and electrics" in reply and not end   # it was the close again
    reply, end = s.hear("Why you telling me your email?")                                              # [33]
    assert SHORT not in reply and not end


def test_ray_20_a_question_after_a_heard_close_is_answered_never_goodbye(ctx):
    s = _ray20(ctx, ["Sorry, that's only if you want to send something over. What else can I tell you?"])
    s._close()
    s.interrupted(SHORT)                                             # heard in full, opt-out included
    reply, end = s.hear("Why you telling me your email?")
    assert reply.startswith("Sorry, that's only if") and not end    # was 'Goodbye.' and the line down
    reply, end = s.hear("Okay, bye.")
    assert end and SHORT not in reply                                # the close is never said twice


def test_ray_20_opt_out_and_goodbye_after_a_cut_close_stay_as_they_were(ctx):
    s = _ray20(ctx, [])
    s._close()
    s.interrupted("You can email us at sales at")
    reply, end = s.hear("Please don't call us again.")              # do-not-call: exactly as before (hard line)
    assert reply == script.opt_out_close(ctx.limits) and end and s.outcome == "opted_out"


def test_ray_20_a_goodbye_over_a_cut_close_still_gets_the_close(ctx):
    s = _ray20(ctx, [])
    s._close()
    s.interrupted("You can email us at sales at")
    assert s.hear("Okay, bye.")[0] == SHORT                          # the opt-out offer wasn't heard yet: said


# ---------------------------------------------------------------- 14. Ray's test call #23 (21:34 UTC, release 0122)
def _ray23(ctx, replies, seen=None):
    s = _session(ctx, replies, seen)
    s.opening()                                                      # [0] 'Hi, it's Sarah ..., have you got two minutes?'
    s.interrupted("Hi, it's Sarah from")
    s.reopen_opening()                                               # [1] 'Hi, sorry, it's Sarah from ConstFix.'
    return s


def test_ray_23_after_hi_sarah_never_a_second_time_check(ctx):
    s = _ray23(ctx, ["Sure. Hi. Um, is now alright for a quick two minutes?",                        # [3] as said
                     "I'm calling to see about getting ConstFix on your approved contractor list."])  # the move-on
    reply, _ = s.hear("Hi, Sarah")                                   # [2]
    assert "two minutes" not in reply and "alright" not in reply
    assert reply.endswith("I'm calling to see about getting ConstFix on your approved contractor list.")


def test_ray_23_a_busy_caller_may_still_be_asked_for_a_better_time(ctx):
    s = _session(ctx, ["No worries at all. Is there a better time to try you?"])
    s.opening()
    reply, _ = s.hear("Sorry, I'm in the middle of something.")
    assert reply.endswith("Is there a better time to try you?")     # a call-back question, not a time check


def test_ray_23_how_does_that_work_never_comes_before_the_reason(ctx):
    s = _ray23(ctx, ["Got it. So we're a London repairs and maintenance firm. How does that work on your side?",   # [5]
                     "I'm calling to see about getting us on your approved contractor list. Who looks after that there?"])
    reply, _ = s.hear("Yeah, sure. What is this call about?")       # [4]
    assert "How does that work" not in reply                         # [6] was Ray's 'What do you mean?'
    assert "approved contractor list" in reply and reply.endswith("Who looks after that there?")


def test_ray_23_what_we_are_is_said_once_and_a_second_what_about_gets_a_fuller_answer(ctx):
    seen = []
    s = _ray23(ctx, ["So we're a London repairs and maintenance firm, for property managers. Who looks after your "
                     "contractors?",                                                                   # first: fine
                     "Got it. So, um, we're a London repairs and maintenance firm. I'm calling to see about getting us "
                     "on your approved list. Does that make sense?",                                    # [27] as said
                     "Quick version: we're a London repairs firm, our own team plus trusted subcontractors.",  # [39]
                     "We'd be a backup for leaks, damp and doors when your usual firm can't get out."],  # (move-on)
                seen)
    s.hear("Yeah, sure. What is this call about?")
    reply, _ = s.hear("I don't even know what the call is about.")  # [26]
    assert "London repairs" not in reply and "I'm calling to see about getting us on your approved list" in reply
    assert "new, fuller answer" in seen[-1][1]
    reply, _ = s.hear("So, why you taking long to reply back, like, you know?")   # [38]
    assert "London repairs" not in reply and "trusted subcontractors" not in reply


# ---------------------------------------------------------------- 15. Ray's test calls #21 / #23: a real restart
def _unbriefed_session(ctx, replies):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES ('+442079460991', 'Elm Lettings', 'ok', 0, 'landline', 0, 'x', "
                        "datetime('now'))")
    call_id = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                            "(?, 'tokU', 'sip', 0, 'dialing', datetime('now'))", (cid,))
    replies = list(replies)
    return CallSession(ctx, call_id, llm=lambda s, u: replies.pop(0) if replies else pytest.fail("no model here"))


def test_ray_21_start_everything_over_gets_the_real_opening_again(ctx):
    s = _session(ctx, ["Yeah, um, not bad, thanks for asking. Who looks after contractors there?",
                       "Fair point, I'll be quicker. Our operatives are all DBS checked."])
    first = s.opening()
    s.hear("Hi, Sarah. Yeah, how's it going?")                                               # [1]
    s.hear("You need to be quicker, you keep going over to the emails.")                     # [15]
    reply, end = s.hear("Mm-hmm ... person. You need to sound like an actual person, you know? So, um, let's start "
                        "everything over again, and let's try it again.")                    # [17]
    assert (reply, end) == (first, False)                            # was 'That makes sense, let's start again.' + more
    assert "assistant" not in reply and s.turns == 0                 # briefed: exactly the first opening
    assert s.transcript[-1]["note"].startswith("team briefed (Ray): no assistant line; restart")


@pytest.mark.parametrize("said", ["I never said that. I never said that. Listen to myself. Go back to how we started the "
                                  "conversation.",                                           # [19]
                                  "No, no, no, no. Go back all the way. Introduce yourself first, then start",   # [21]
                                  "So go at the start again and start.",                     # [25]
                                  "So, okay, I'm waiting for you to start."])                # [29]
def test_ray_21_every_way_he_asked_restarts(ctx, said):
    s = _session(ctx, [])                                            # in code: the model is never asked
    first = s.opening()
    assert s.hear(said) == (first, False)


def test_ray_21_after_a_restart_the_turn_cap_and_time_check_start_again(ctx):
    s = _session(ctx, ["Brilliant, thanks. Who looks after contractors there?", "Right. We do leaks, damp and doors.",
                       "Brilliant. We'd like to get ConstFix on your approved contractor list. Who looks after that?",
                       "Lovely. What's the best email for our details?"])
    s.max_turns = 3
    s.opening()
    s.hear("Yeah, sure.")
    s.hear("Okay.")
    s.hear("Let's start everything over again.")                     # turn 3: the restart, the count starts again
    reply, end = s.hear("Yeah, go on.")                              # it would have been the cap's close
    assert reply.startswith("Brilliant.") and not end and s._said_yes_to_time()
    reply, end = s.hear("Me.")
    assert "email" in reply and not end


def test_ray_21_a_waiting_after_her_close_restarts_never_the_close_again(ctx):
    s = _session(ctx, [])
    first = s.opening()
    s._close()                                                       # [30] the close, cut
    s.interrupted("You can email us at sales at")
    assert s.hear("So, okay, I'm waiting for you to start.") == (first, False)


def test_restart_on_a_call_not_briefed_is_its_own_opening_with_the_ai_disclosure(ctx):
    s = _unbriefed_session(ctx, [])
    first = s.opening()
    assert "virtual assistant" in first                              # hard line: the disclosure up front
    reply, _ = s.hear("Sorry, can you start again from the beginning?")
    assert reply == first and "virtual assistant" in reply


def test_an_ai_question_with_the_restart_is_answered_truthfully_first(ctx):
    s = _session(ctx, [])
    first = s.opening()
    reply, _ = s.hear("Are you a robot? Let's start again.")
    assert reply.startswith(script.disclosure_for("Are you a robot?")) and reply.endswith(first)


# ---------------------------------------------------------------- 16. teacher's sweep #1: never the goodbye on a hesitation
@pytest.mark.parametrize("said", ["Here you have.", "Okay, waiting.", "Hmm.", "I'm listening."])
def test_a_hesitation_at_the_turn_cap_never_starts_the_goodbye_ray_23_t30(ctx, said):
    s = _session(ctx, ["Brilliant, thanks. Who looks after contractors there?",
                       "So, we'd like to get ConstFix on your approved contractor list, as a backup."])
    s.max_turns = 1
    s.opening()
    s.hear("Yeah, sure.")
    reply, end = s.hear(said)                                        # [30] was the close
    assert reply.startswith("So, we'd like") and not end and SHORT not in reply


def test_okay_waiting_is_heard_fine_and_she_goes_on_ray_21_t27(ctx):
    seen = []
    s = _session(ctx, ["Brilliant, thanks. Who looks after contractors there?",
                       "So, we'd like to get ConstFix on your approved contractor list, as a backup."], seen)
    s.opening()
    s.hear("Yeah, sure.")
    reply, _ = s.hear("Okay, waiting.")                              # [27] got 'Sorry, I'm not sure I caught that'
    assert "may be misheard" not in seen[-1][1] and "waiting for you to go on" in seen[-1][1]


def test_two_hesitations_running_are_not_two_unclear_turns(ctx):
    s = _session(ctx, ["Brilliant, thanks. Who looks after contractors there?", "Sorry, did you say waiting?",
                       "So, we'd like to get ConstFix on your approved contractor list.", "As a backup, I mean."])
    s.opening()
    s.hear("Yeah, sure.")
    s.hear("Okay, waiting.")
    s.hear("Here you have.")
    reply, end = s.hear("Okay, waiting.")
    assert not end and SHORT not in reply                            # never 'I'll let you go' + the close
