"""SARAH-FLOW 17 Dec - the robot scorer, the bug judge and the robot caller, from the robot calls after release 2204
(#190-#245): 'no close' when the robot itself hung up at its 120 s limit (#193, #198, #200, #206, #208) or 0.8 s after
its own last words (#173, #178) - no turn left for her; a line said again because the caller asked 'Sorry, what?'
counted as repeating herself; the bug judge marked Ray's approved short close as 'no_close' (#179, #218). FAILs only
for what she could have done. Fake data only: no network."""
from leadbot.voice import loopback_score as ls, robot_bugs, robot_script as rs, script


# ---------------------------------------------------------------- 4. the scorer: real fails only
def _line(events, ended=40.0, by="sarah"):
    return {"events": events, "ended_s": ended, "hangup_by": by}


def R(t, end, text):
    return {"who": "robot", "t": t, "end": end, "text": text}


def SG(t, end, text=""):
    return {"who": "sarah", "t": t, "end": end, "text": text}


def test_no_close_when_the_robots_own_limit_cut_the_call_is_a_warning():
    line = _line([R(0.6, 1.7, "Hello?"), SG(3.0, 6.0), R(110.0, 119.0, "What's the rough cost per job?")], 120.0,
                 "robot: max call length")
    tr = [{"who": "ai", "text": "Hi, it's Sarah from ConstFix, have you got two minutes?"}]
    s = ls.score(line, {"transcript": tr}, {"closes": True})
    assert not any(f.startswith("no close") for f in s["fails"])
    assert any("120 s limit ended the call mid-conversation" in w for w in s["warns"])


def test_no_close_when_the_caller_hung_up_straight_after_speaking_is_a_warning():
    line = _line([R(0.6, 1.7, "Hello?"), SG(3.0, 6.0), R(55.9, 61.4, "Hmm, that's not very reassuring.")], 62.2,
                 "robot: the caller ended the call")
    s = ls.score(line, {"transcript": [{"who": "ai", "text": "Hi."}]}, {"closes": True})
    assert not any(f.startswith("no close") for f in s["fails"])
    assert any("hung up 0.8 s after its last words (no turn for her)" in w for w in s["warns"])


def test_no_close_when_she_had_her_turn_is_still_a_fail():
    """Busy robot #205: she spoke, 'still there?' twice, the robot gave up - her fail."""
    line = _line([R(0.5, 2.8, "Hello, Oakfield."), SG(3.6, 9.5), R(10.5, 16.4, "Sorry, I'm in the middle of "
                 "something, I can't really talk now."), SG(17.3, 24.7), SG(31.8, 33.0, "Hello, you still there?"),
                  SG(39.8, 41.0, "Hello, you still there?")], 42.1, "robot: nothing left to say (Sarah kept going)")
    s = ls.score(line, {"transcript": [{"who": "ai", "text": "Hi."}]}, {"closes": True})
    assert "no close (contact details + opt-out) before the end" in s["fails"]
    line2 = _line([R(0.6, 1.7, "Hello?"), SG(3.0, 6.0), R(50.0, 55.0, "Not interested. Bye.")], 60.0,
                  "robot: the caller ended the call")            # 5 s of room for her close: none came
    tr2 = [{"who": "ai", "text": "Hi."}, {"who": "them", "text": "Not interested. Bye."}]
    assert "no close (contact details + opt-out) before the end" in \
        ls.score(line2, {"transcript": tr2}, {"closes": True})["fails"]


def test_saying_it_again_when_asked_is_not_repeating_herself_but_three_times_is():
    who = script.briefed_who_line()
    tr = [{"who": "ai", "text": "Hi, it's Sarah from ConstFix, have you got two minutes?"},
          {"who": "them", "text": "Sorry. What?"}, {"who": "ai", "text": who},
          {"who": "them", "text": "Sorry, what?"}, {"who": "ai", "text": who}]
    assert ls.repeated(tr) == []                                     # once more on request: what a person does
    tr += [{"who": "them", "text": "Sorry, what?"}, {"who": "ai", "text": who}]
    assert ls.repeated(tr)                                           # robot #189: the third time is a loop
    tr2 = [{"who": "ai", "text": who}, {"who": "them", "text": "Who's this, and what's it regarding?"},
           {"who": "ai", "text": who}]
    assert ls.repeated(tr2)                                          # robot #195: a new question, the same line
    assert ls.repeated([{"who": "ai", "text": who}, {"who": "ai", "text": who}])    # her lines alone: as before


def test_the_bug_judge_knows_rays_approved_close():
    assert "approved close" in robot_bugs.RULES and "need not say it again" in robot_bugs.RULES
    assert script.CLOSE_SHORT.replace("sales@constfix.co.uk", "") in robot_bugs.RULES.replace(
        "sales@constfix.co.uk", "")


# ---------------------------------------------------------------- 5. the robot: a person's goodbye, never cut off
def _engine(max_call_s=120.0, cap=6):
    e = rs.PersonaEngine(rs.PERSONAS["bughunt"], max_call_s=max_call_s, llm_cap=cap)
    e.answer(0.0)
    assert e.next_action(0.6) == ("say", "Hello?")
    e.robot_spoke(0.6, 0.5, "Hello?")
    return e


def test_the_robot_says_it_has_to_go_before_its_limit_and_waits_for_her_close():
    e = _engine()
    t = 2.0
    while t < 104.0:                                                 # a long call: she talks, it thinks and answers
        e.sarah_started(t)
        e.sarah_stopped(t + 3.0)
        e.sarah_text("We do repairs.", t + 3.1)
        act = e.next_action(t + 3.0 + e.gap + 0.01)
        assert act and act[0] == "think"
        e.llm_reply("Right, go on.")
        assert e.next_action(t + 3.0 + e.gap + 0.4) == ("say", "Right, go on.")
        e.robot_spoke(t + 3.0 + e.gap + 0.4, 1.0, "Right, go on.")
        t += 6.0
        e.llm_calls = 0                                              # (the model cap is not what this test is about)
    e.sarah_started(t)
    e.sarah_stopped(t + 3.0)
    assert e.next_action(t + 3.7) == ("say", rs.GOT_TO_GO)          # 105 s on: it has to go - not cut at 120 s
    e.robot_spoke(t + 3.7, 1.5, rs.GOT_TO_GO)
    e.sarah_started(t + 6.6)                                         # her close
    assert e.next_action(t + 8.0) is None
    e.sarah_stopped(t + 13.0)
    e.sarah_text("You can email us at sales at constfix dot co dot uk ... Thanks, bye.", t + 13.1)
    assert e.next_action(t + 13.7) == ("hangup", "the caller had to go (call length)")


def test_the_robots_model_cap_bye_waits_for_her_instead_of_hanging_up_at_once():
    e = _engine(cap=1)
    e.sarah_started(2.0)
    e.sarah_stopped(4.0)
    assert e.next_action(4.0 + e.gap + 0.01)[0] == "think"
    e.llm_reply("Right.")
    e.next_action(5.5)
    e.robot_spoke(5.5, 0.5, "Right.")
    e.sarah_started(7.0)
    e.sarah_stopped(9.0)
    assert e.next_action(9.0 + e.gap + 0.01) == ("say", rs.GOT_TO_GO)
    e.robot_spoke(10.0, 1.5, rs.GOT_TO_GO)
    assert e.next_action(12.0) is None                               # it used to go 0.5 s after its own bye
    assert e.next_action(14.6) == ("hangup", "the caller had to go (model replies used)")   # she said nothing


def test_a_caller_who_just_puts_the_phone_down_still_does_so_at_once():
    e = _engine()
    e.sarah_started(2.0)
    e.sarah_stopped(4.0)
    assert e.next_action(4.0 + e.gap + 0.01)[0] == "think"
    e.llm_reply("Hmm, that's not very reassuring.", hang_up=True)
    assert e.next_action(5.2) == ("say", "Hmm, that's not very reassuring.")
    e.robot_spoke(5.2, 2.0, "Hmm, that's not very reassuring.")
    assert e.next_action(8.1) == ("hangup", "the caller ended the call")   # no goodbye: the phone goes down


def test_scripted_personas_are_never_cut_short_by_the_limit_wrap():
    e = rs.PersonaEngine(rs.PERSONAS["silent"], max_call_s=10)
    e.answer(0.0)
    assert all(e.next_action(x / 10) is None for x in range(0, 99))
    assert e.next_action(10.0) == ("hangup", "max call length")


def test_her_close_said_again_after_being_talked_over_is_not_a_repeat_robot_165():
    close = script.close_and_bye()
    tr = [{"who": "ai", "text": "Thank you, we'll email the details to that address. " + close,
           "note": "interrupted close"}, {"who": "them", "text": "That's right."},
          {"who": "ai", "text": close, "note": "close: contact details + opt-out offer"}]
    assert ls.repeated(tr) == []
    tr += [{"who": "them", "text": "Okay."}, {"who": "ai", "text": close}]
    assert ls.repeated(tr)                                           # a third time is


def test_a_lone_bye_heard_from_her_before_any_close_is_not_her_close_robot_196():
    e = rs.PersonaEngine(rs.PERSONAS["hello_first"], max_call_s=60)
    e.answer(0.0)
    assert e.next_action(0.6) == ("say", "Hello?")
    e.robot_spoke(0.6, 1.0, "Hello?")
    e.sarah_started(3.6)
    e.sarah_stopped(9.6)
    e.sarah_text("Hi, it's Sarah from ConstFix. Have you got a minute?", 9.7)
    assert e.next_action(10.6) == ("say", "Yeah, go on.")
    e.robot_spoke(10.8, 2.5, "Yeah, go on.")
    e.sarah_started(12.6)
    e.sarah_stopped(12.9)
    e.sarah_text("Bye.", 13.0)                                       # her 'Mm.' as its whisper heard it
    assert e.close_at is None and e.next_action(14.0) != ("say", "Bye.")
    e.sarah_text("You can email us at sales at constfix dot co dot uk ... Thanks, bye.", 20.0)
    assert e.close_at == 20.0                                        # her real close still counts
