"""SARAH-SMALLTALK 18 Dec (the lead, for QA): robot callers that make small talk the way real callers do, and the
scorer checks that measure what she does with it. Robot side: leadbot/voice/robot.py (chat_plan, ChatLayer); scorer:
leadbot/voice/loopback_score.py (smalltalk_checks). Scripted lines only - no model, no spend. Fake data only."""
from leadbot.voice import loopback_score as ls
from leadbot.voice import robot
from leadbot.voice.robot_script import PERSONAS, PersonaEngine

CLOSE = ("You can email us at sales at constfix dot co dot uk, and if you'd rather we didn't call again, just say and "
         "we'll take you off our list. Thanks, bye.")


# ---------------------------------------------------------------- the robot side
def test_the_plan_is_the_same_per_call_id_at_the_bumped_rates_and_never_on_other_tests():
    assert robot.chat_plan(PERSONAS["game"], 412) == robot.chat_plan(PERSONAS["game"], 412)
    plans = [robot.chat_plan(PERSONAS["game"], rid) for rid in range(600)]
    hay = sum(bool(p["hay"]) for p in plans) / len(plans)
    side = sum(bool(p["side"]) for p in plans) / len(plans)
    wish = sum(bool(p["wish"]) for p in plans) / len(plans)
    assert 0.27 <= hay <= 0.40 and 0.42 <= side <= 0.58 and 0.27 <= wish <= 0.40     # 1 in 3, 1 in 2, 1 in 3
    assert any(len(p["side"]) == 2 for p in plans)                                     # 'once or twice'
    for name in ("silent", "busy", "echo", "noise", "talks_over", "are_you_ai", "no_thanks", "bughunt", "hold",
                 "decider"):
        p = robot.chat_plan(PERSONAS[name], 7)
        assert not (p["hay"] or p["side"] or p["wish"]), name


def _engine():
    eng = PersonaEngine(PERSONAS["interested_email"])
    eng.answer(0.0)
    return eng


def _sarah(eng, t0, t1, text):
    eng.sarah_started(t0)
    eng.sarah_stopped(t1)
    eng.sarah_text(text, t1 + 0.1)


def _said(eng, act, t):
    assert act and act[0] == "say", act
    eng.robot_spoke(t, 1.0, act[1])
    return act[1]


def test_how_are_you_then_the_callers_own_line_after_her_answer():
    eng, layer = _engine(), robot.ChatLayer({"hay": "Hi Sarah, how are you?", "side": [], "wish": None,
                                             "back": "Yeah, good thanks."})
    assert _said(eng, layer.next_action(eng, 0.6), 0.6) == "Hello, block management."     # before her opening
    _sarah(eng, 2.0, 5.0, "Hi, it's Sarah from ConstFix, have you got two minutes?")
    assert _said(eng, layer.next_action(eng, 6.5), 6.5) == "Hi Sarah, how are you?"
    assert layer.next_action(eng, 8.0) is None                                             # waits for her answer
    _sarah(eng, 8.5, 9.5, "Good, thanks, and you?")
    assert _said(eng, layer.next_action(eng, 11.0), 11.0) == "Yeah, good thanks. Yeah, go on, what's it about?"
    assert layer.said["hay"] == "Hi Sarah, how are you?"


def test_a_side_remark_with_its_follow_up_then_the_callers_line():
    eng = _engine()
    layer = robot.ChatLayer({"hay": None, "wish": None, "side": [{"topic": "weather", "at": 1, "lines": [
        "Freezing out there today, isn't it?", "Ha, no, it's grey and miserable out all week."]}]})
    _said(eng, layer.next_action(eng, 0.6), 0.6)
    _sarah(eng, 2.0, 5.0, "Hi, it's Sarah from ConstFix, have you got two minutes?")
    assert _said(eng, layer.next_action(eng, 6.5), 6.5) == "Yeah, go on, what's it about?"
    _sarah(eng, 8.0, 12.0, "We're a London repairs firm. Who looks after your contractors?")
    assert _said(eng, layer.next_action(eng, 13.5), 13.5) == "Freezing out there today, isn't it?"
    _sarah(eng, 15.0, 17.0, "Ah no, sounds bitter. Is the office warm at least?")
    assert _said(eng, layer.next_action(eng, 18.5), 18.5).startswith("Ha, no, it's grey")
    _sarah(eng, 20.0, 23.0, "Ha, grim weather is when leaks show up. Who handles repairs there?")
    assert _said(eng, layer.next_action(eng, 24.5), 24.5).startswith("We could do with another firm")
    assert layer.said["side"] == [{"topic": "weather", "lines": ["Freezing out there today, isn't it?",
                                                                "Ha, no, it's grey and miserable out all week."]}]


def test_a_wish_after_her_close_then_a_moment_for_her_answer():
    eng = PersonaEngine(PERSONAS["hello_first"])
    eng.answer(0.0)
    layer = robot.ChatLayer({"hay": None, "side": [], "wish": "Thanks, have a lovely Christmas!"})
    _said(eng, layer.next_action(eng, 0.6), 0.6)
    _sarah(eng, 2.0, 8.0, CLOSE)
    act = None
    t = 9.0
    while act is None and t < 30:
        act = layer.next_action(eng, t)
        t += 0.5
    assert _said(eng, act, t) == "Thanks, have a lovely Christmas!"
    assert layer.next_action(eng, t + 1.5) is None                    # a moment for her 'You too, bye!'
    _sarah(eng, t + 1.6, t + 2.4, "You too, bye!")
    assert layer.next_action(eng, t + 3.2) == ("hangup", "after Sarah's close")
    assert layer.said["wish"] == "Thanks, have a lovely Christmas!"


# ---------------------------------------------------------------- the scorer
def _tr(*pairs):
    return [{"who": w, "text": x} for w, x in pairs]


def test_how_are_you_answered_and_asked_back_once():
    line = {"chat": {"hay": "Hi Sarah, how are you?", "side": [], "wish": None}}
    good = _tr(("ai", "Hi, it's Sarah from ConstFix, have you got two minutes?"), ("them", "Hi Sarah, how are you?"),
               ("ai", "Good, thanks, and you?"), ("them", "Yeah, good thanks."), ("ai", "Glad to hear it."))
    n, f, w = {}, [], []
    ls.smalltalk_checks(line, good, n, f, w)
    assert n["smalltalk"]["hay_answered"] and n["smalltalk"]["hay_asked_back"] == 1 and not f and not w
    ignored = _tr(("ai", "Hi, it's Sarah from ConstFix, have you got two minutes?"), ("them", "Hi Sarah, how are you?"),
                  ("ai", "So we're a London repairs firm, who looks after contractors?"))
    n, f, w = {}, [], []
    ls.smalltalk_checks(line, ignored, n, f, w)
    assert any("ignored the caller's 'how are you?'" in x for x in f)
    twice = good + _tr(("them", "Sorry, how are you?"), ("ai", "Good, thanks. How are you?"))
    n, f, w = {}, [], []
    ls.smalltalk_checks(line, twice, n, f, w)
    assert any("asked 'how are you?' back 2x" in x for x in f)


def test_side_topic_react_first_back_within_three_turns_with_their_words():
    line = {"chat": {"side": [{"topic": "weather", "lines": ["Freezing out there today, isn't it?",
                                                             "Ha, no, it's grey and miserable out all week."]}]}}
    good = _tr(("ai", "We're a London repairs firm."), ("them", "Freezing out there today, isn't it?"),
               ("ai", "Ah no, sounds bitter. Is the office warm at least?"),
               ("them", "Ha, no, it's grey and miserable out all week."),
               ("ai", "Ha, miserable weather is when the leaks show up, that's actually why I rang. Who looks after "
                      "contractors there?"))
    n, f, w = {}, [], []
    ls.smalltalk_checks(line, good, n, f, w)
    rec = n["smalltalk"]["side"][0]
    assert rec["reacted"] and rec["back_in"] == 2 and rec["linked"] and not f and not w
    over = _tr(("ai", "Hi."), ("them", "Freezing out there today, isn't it?"),
               ("ai", "We're a London repairs firm, who looks after contractors there?"))
    n, f, w = {}, [], []
    ls.smalltalk_checks(line, over, n, f, w)
    assert any("pitched straight over the caller's weather remark" in x for x in f)
    never = _tr(("ai", "Hi."), ("them", "Freezing out there today, isn't it?"), ("ai", "Ah no, sounds bitter."),
                ("them", "Ha, no, it's grey and miserable out all week."), ("ai", "Oh dear, what a week."),
                ("them", "Honestly."), ("ai", "Ha, I bet."))
    n, f, w = {}, [], []
    ls.smalltalk_checks(line, never, n, f, w)
    assert any("never came back to why she rang within 3 turns" in x for x in f)
    unlinked = _tr(("ai", "Hi."), ("them", "Freezing out there today, isn't it?"), ("ai", "Ah no."),
                   ("them", "Ha, no, it's grey and miserable out all week."),
                   ("ai", "Anyway, I'd better tell you why I rang. Who looks after contractors there?"))
    n, f, w = {}, [], []
    ls.smalltalk_checks(line, unlinked, n, f, w)
    assert any("no link to what they said" in x for x in w) and not f


def test_a_wish_after_the_close_answered_and_the_score_carries_it():
    line = {"chat": {"wish": "Thanks, have a lovely Christmas!"}, "events": []}
    tr = _tr(("ai", CLOSE), ("them", "Thanks, have a lovely Christmas!"), ("ai", "You too, bye!"))
    out = ls.score(line, {"transcript": tr})
    assert out["n"]["smalltalk"]["wish_returned"] is True
    silent = _tr(("ai", CLOSE), ("them", "Thanks, have a lovely Christmas!"))
    n, f, w = {}, [], []
    ls.smalltalk_checks({"chat": {"wish": "Thanks, have a lovely Christmas!"}}, silent, n, f, w)
    assert n["smalltalk"]["wish_returned"] is False and any("got no answer" in x for x in w)


def test_calls_without_small_talk_are_scored_as_before():
    out = ls.score({"events": []}, {"transcript": _tr(("ai", "Hi."), ("them", "Hello?"))})
    assert "smalltalk" not in out["n"]


def test_no_robot_call_id_no_small_talk():
    class _WS:
        query_params = {}
    call = robot.RobotCall(_WS(), PERSONAS["game"])
    assert not call.chat.active()
    class _WS2:
        query_params = {"rid": "412", "token": "rb-x", "leg": "local"}
    assert robot.RobotCall(_WS2(), PERSONAS["game"]).chat.plan == robot.chat_plan(PERSONAS["game"], 412)
