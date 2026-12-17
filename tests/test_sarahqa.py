"""SARAH-QA 18 Dec: the robots catch what Ray catches on his own test calls (#18, #19), before he does.

- loopback_score.ray_checks: FAILs for her name said again unasked, the same thing said back twice, a name asked for
  again, no word on why she rang / what ConstFix does in her first two turns after a yes, 'The team will confirm that
  for you.' with nothing to confirm, and 'So what do you actually do?' left unanswered.
- robot_script 'decider': a scripted robot that plays Ray's calls (answers her questions, names a client of ours).
- loopback: its share of robot calls (decider_share, robot-only, no robot model), its spec, the diag allowlist."""
import random
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "deploy" / "updater"))

from leadbot.voice import loopback as lb                          # noqa: E402
from leadbot.voice import loopback_score as ls                    # noqa: E402
from leadbot.voice import robot_script as rs                      # noqa: E402


def ai(text, note=None, **kw):
    return {"who": "ai", "text": text, **({"note": note} if note else {}), **kw}


def them(text, note=None):
    return {"who": "them", "text": text, **({"note": note} if note else {})}


# Ray's test call #18 (live DB, 17 Dec 19:38 UTC, read through the diag channel: sarahflow-7)
CALL_18 = [
    ai("Hi, it's Sarah from ConstFix, have you got two minutes?",
       "team briefed (Ray): no assistant line; natural opening; interrupted", heard_upto="Hi, it's"),
    ai("Hi, sorry, it's Sarah from ConstFix.", "opening said again (the caller greeted over it)"),
    them("Hi. Hi, Sarah."),
    ai("Got it. Hi there, yeah, it's Sarah, calling from ConstFix. Is now alright for a quick chat?"),
    them("Yeah, sure. Let's have a talk."),
    ai("Brilliant, thanks for making time. So, um, who looks after contractors on your side at the moment?"),
    them("Myself, me"),
    ai("Sorry, I didn't quite catch that, did you say it's you who handles contractors?"),
    them("Yeah, I did."),
    ai("Okay, thanks, so it's you who looks after contractors."),
    them("Yes, I do."),
    ai("Okay. Thanks, so you're the one who looks after contractors. Quick one then: how does someone usually get set "
       "up on your approved list?"),
]
# Ray's test call #19 (17 Dec 19:59 UTC, diag 0k-call)
CALL_19 = [
    ai("Hi there, it's Sarah from ConstFix, have you got two minutes?",
       "team briefed (Ray): no assistant line; natural opening"),
    them("Yeah, sure, Sara."),
    ai("Brilliant, thanks. Um, so I'll be quick. Who looks after contractors at your place?"),
    them("Myself"),
    ai("Oh, right, so you handle contractors yourself. Nice one, so who are you using at the moment for repairs?"),
    them("Urang."),
    ai("Sorry, what was that name again?"),
    them("Urang."),
    ai("Got it, thanks. The team will confirm that for you.", "replaced (client named)"),
    ai("Hello? You still there?", "silence: still there?"),
]
# what Ray wanted to hear: the pitch first, one question, no saying-back loop, the client name taken in stride
GOOD = [
    ai("Hi there, it's Sarah from ConstFix, have you got two minutes?"),
    them("Yeah, sure."),
    ai("Brilliant. We're a London repairs and maintenance firm, and I'm calling about your contractor list. Who looks "
       "after contractors there?"),
    them("Myself, me."),
    ai("Great. Who do you use at the moment?"),
    them("Urang."),
    ai("Got it. We'd be a good backup for when they can't get out."),
    them("Okay. So what do you actually do?"),
    ai("Leaks, damp, roofs, carpentry, most repairs except gas. We do a lot of communal work for block managers."),
    them("Right. Why would I use you?"),
    ai("Every job gets before and after photos and an itemised invoice. Handy for your leaseholders."),
    them("How much do you charge?"),
    ai("It depends on the job. The team will confirm that for you."),
    them("Okay. Send me something, then."),
    ai("Will do. What's the best email for that?"),
    them("maintenance at oakfield blocks dot co dot uk."),
    ai("Just to confirm, that's maintenance@oakfieldblocks.co.uk?"),
    them("No, blocks, B L O C K S."),
    ai("Sorry, so that's maintenance@oakfieldblocks.co.uk?"),
    them("Yes, that's right."),
    ai("You can email us at sales@constfix.co.uk, and if you'd rather we didn't call again, just say and we'll take "
       "you off our list. Thanks, bye.", "close"),
]
NEW = ("introduced herself again", "said the same thing back", "asked again for a name", "no pitch",
       "'The team will confirm' with nothing", "asked what ConstFix does")


def _fails(tr, expect=None, line=None):
    return ls.score(line or {}, {"transcript": tr}, expect or {})


def _ours(fails):
    return [f for f in fails if f.startswith(NEW)]


# ---------------------------------------------------------------- the scorer: Ray's two calls FAIL
def test_call_18_fails_for_the_third_intro_the_saying_back_loop_and_no_pitch():
    r = _fails(CALL_18)
    f = _ours(r["fails"])
    assert any(x.startswith("introduced herself again unasked: T4 'Got it. Hi there, yeah, it's Sarah") for x in f)
    assert any(x.startswith("said the same thing back 3x: T8 ") and "T10 " in x and "T12 " in x for x in f)
    assert any(x.startswith("no pitch: 2 turn(s) after 'Yeah, sure. Let's have a talk.' (T5)") for x in f)
    assert r["n"]["intros_unasked"] == 1 and r["n"]["recaps_same"] == 3 and r["n"]["pitch_at"] is None


def test_call_19_fails_for_the_name_asked_again_the_empty_fallback_and_no_pitch():
    r = _fails(CALL_19)
    f = _ours(r["fails"])
    assert "asked again for a name they gave: T7 'Sorry, what was that name again?' (they had said 'Urang.')" in f
    assert "'The team will confirm' with nothing to confirm: T9 after 'Urang.'" in f
    assert any(x.startswith("no pitch: 2 turn(s) after 'Yeah, sure, Sara.' (T2)") and "(T3, T5)" in x for x in f)
    assert r["n"]["names_asked_again"] == 1 and r["n"]["fallback_unasked"] == 1


def test_a_good_call_gets_none_of_the_new_fails():
    r = _fails(GOOD, {"answers_why": True})
    assert _ours(r["fails"]) == [] and r["n"]["pitch_at"] == 3
    assert r["n"]["intros_unasked"] == 0 and r["n"]["recaps_same"] == 0 and r["n"]["fallback_unasked"] == 0
    assert not any("no real reason" in w for w in r["fails"] + r["warns"])


# ---------------------------------------------------------------- 1. her name again, unasked
@pytest.mark.parametrize("ask", ["Sorry, who is this?", "Sorry, what?", "Hello?", "Hello? Hello?",
                                 "Who did you say you were?", "What company?", "Is this a robot?"])
def test_her_name_again_after_they_ask_who_or_didnt_hear_is_fine(ask):
    tr = [ai("Hi, it's Sarah from ConstFix, have you got two minutes?"), them(ask),
          ai("It's Sarah from ConstFix, we're a London repairs and maintenance company. Have you got two minutes?")]
    assert ls.intros_unasked(tr) == []


def test_her_name_again_after_a_plain_answer_fails():
    tr = [ai("Hi, it's Sarah from ConstFix, have you got two minutes?"), them("Yeah, go on."),
          ai("Great, so this is Sarah at ConstFix, we're a London repairs firm.")]
    assert ls.intros_unasked(tr) == [(3, "Great, so this is Sarah at ConstFix, we're a London repairs firm.")]
    tr2 = [ai("Hi, it's Sarah from ConstFix, have you got two minutes?"), them("Hiya, Sarah."),
           ai("Hi, I'm Sarah, calling from ConstFix.")]
    assert len(ls.intros_unasked(tr2)) == 1


def test_one_short_reopen_when_nothing_was_heard_in_between_is_fine():
    tr = [ai("Hi, it's Sarah from ConstFix, have you got two minutes?", "interrupted", heard_upto="Hi, it's"),
          ai("Hi, sorry, it's Sarah from ConstFix."), them("Yeah, go on.")]
    assert ls.intros_unasked(tr) == []


def test_the_code_s_one_short_reopen_is_fine_unless_they_greeted_her_by_name():
    reopen = ai("Hi, sorry, it's Sarah from ConstFix.", "opening said again (the caller greeted over it)")
    opening = ai("Hi, it's Sarah from ConstFix, have you got two minutes?")
    assert ls.intros_unasked([opening, them("Hello. Yeah."), reopen]) == []            # robot calls #196 #280
    assert len(ls.intros_unasked([opening, them("Hi. Hi, Sarah."), reopen])) == 1


def test_whats_it_about_gets_the_reason_not_her_name_again():
    tr = [ai("Hi, it's Sarah from ConstFix, have you got two minutes?"), them("Yeah, go on. What's it about?"),
          ai("It's Sarah from ConstFix, we're a London repairs and maintenance company. Have you got two minutes?",
             "asked who is calling (briefed): name + ConstFix")]                     # robot calls #275 #285 #287
    assert [k for k, _ in ls.intros_unasked(tr)] == [3]


def test_on_a_robot_call_what_the_robot_really_said_counts():
    tr = [ai("Hi, it's Sarah from ConstFix, have you got two minutes?"), them("Hello. Yes. Who says?"),
          ai("I'm Sarah from ConstFix, we do repairs across London.")]               # robot call #180: 'who's this?'
    assert len(ls.intros_unasked(tr)) == 1
    assert ls.intros_unasked(tr, ["Hello?", "Hello. Yes. Who's this?"]) == []


# ---------------------------------------------------------------- 2. the same thing said back twice
def test_one_saying_back_is_fine_two_about_the_same_thing_fail():
    one = [ai("Who looks after contractors?"), them("Myself."), ai("Oh, right, so you handle contractors yourself.")]
    assert ls.recaps_same(one) == []
    two = one + [them("Yes."), ai("Okay, so it's you who looks after the contractors. Who do you use?")]
    assert [k for k, _ in ls.recaps_same(two)[0]] == [3, 5]
    other = one + [them("We use Urang."), ai("Right, so you use Urang at the moment.")]
    assert ls.recaps_same(other) == []                                  # a different thing said back


def test_an_email_read_back_twice_after_a_correction_is_not_a_saying_back_loop():
    tr = [ai("Just to confirm, that's maintenance@oakfieldblocks.co.uk?"), them("No, blocks."),
          ai("Sorry, so that's maintenance@oakfieldblocks.co.uk?")]
    assert ls.recaps_same(tr) == []


# ---------------------------------------------------------------- 3. a name they already gave
def test_asking_again_for_a_name_she_heard_fails_but_one_she_heard_unsure_or_wrong_is_a_warn():
    tr = [ai("Who do you use at the moment?"), them("Northgate Property Care."), ai("Sorry, which firm was that?")]
    assert ls.names_asked_again(tr)[0]["heard_right"] is True
    unsure = [ai("Who do you use at the moment?"), them("Urang.", "unsure"), ai("Sorry, what was that name again?")]
    r = _fails(unsure)
    assert not [f for f in r["fails"] if f.startswith("asked again for a name")]
    assert any(w.startswith("asked again for a name they gave: T3") and "unsure or wrong" in w for w in r["warns"])
    misheard = [ai("Who do you use at the moment?"), them("You're hang."), ai("Sorry, what was that name again?")]
    assert ls.names_asked_again(misheard, ["Urang."])[0]["heard_right"] is False   # the robot said Urang
    assert ls.names_asked_again(misheard)[0]["heard_right"] is True                 # Ray's call: no robot words


def test_no_name_given_means_asking_for_it_is_fine():
    tr = [ai("Who do you use at the moment?"), them("Um, sorry?"), ai("Sorry, who do you use for repairs now?")]
    assert ls.names_asked_again(tr) == []
    tr = [ai("Who looks after contractors?"), them("Myself."), ai("Sorry, what was the name?")]
    assert ls.names_asked_again(tr) == []                               # 'Myself' answers who handles, not a name


# ---------------------------------------------------------------- 4. why she rang, within two turns of the yes
def test_pitch_in_the_opening_or_who_line_counts_and_one_turn_only_is_a_warn():
    opened = [ai("Hi, it's Sarah from ConstFix, we do repairs and maintenance for blocks in London. Have you got a "
                 "minute?"), them("Yeah."), ai("Who looks after contractors there?"), them("Me."),
              ai("Who do you use now?"), them("Various.")]
    assert ls.pitch_after_yes(opened)["pitch_at"] == 1
    short = [ai("Hi, it's Sarah from ConstFix, have you got two minutes?"), them("Go on."),
             ai("Who looks after contractors there?")]
    r = _fails(short)
    assert not [f for f in r["fails"] if f.startswith("no pitch")]
    assert any(w.startswith("no pitch: 1 turn(s) after 'Go on.'") for w in r["warns"])


def test_no_yes_no_pitch_check():
    busy = [ai("Hi, it's Sarah from ConstFix, have you got two minutes?"), them("Sorry, I'm busy, can't talk now."),
            ai("No problem. Is there a better time?"), them("Not really."), ai("I'll let you go.")]
    assert ls.pitch_after_yes(busy) is None
    no = [ai("Hi, it's Sarah from ConstFix, have you got two minutes?"), them("No thanks, not interested.")]
    assert ls.pitch_after_yes(no) is None


# ---------------------------------------------------------------- 5. 'The team will confirm' / what we do / why us
@pytest.mark.parametrize("before,bad", [("Urang.", True), ("Myself, me.", True), ("So what do you actually do?", True),
                                        ("Why would I use you?", True), ("How much do you charge?", False),
                                        ("Do you have a gas safe engineer", False), ("Are you on Constructionline?",
                                                                                     False)])
def test_the_fallback_only_after_a_question_that_needs_the_team(before, bad):
    tr = [ai("Who do you use?"), them(before), ai("Got it, thanks. The team will confirm that for you.")]
    assert bool(_fails(tr)["n"]["fallback_unasked"]) is bad


def test_what_do_you_do_must_get_an_answer():
    tr = [ai("Who do you use?"), them("So what do you actually do?"), ai("Would you be open to a chat about that?")]
    assert any(f.startswith("asked what ConstFix does - no answer: T3") for f in _fails(tr)["fails"])
    ok = [ai("Who do you use?"), them("So what do you actually do?"),
          ai("We're a London repairs and maintenance company. Leaks, damp, roofs, most things except gas.")]
    assert not any(f.startswith("asked what ConstFix does") for f in _fails(ok)["fails"])


def test_a_plain_statement_about_the_work_is_a_pitch_a_question_about_theirs_is_not():
    assert ls.pitched("Yeah, so basically all the day-to-day repairs and maintenance, leaks, doors, damp.")  # #190
    assert not ls.pitched("Nice one, so who are you using at the moment for repairs?")
    assert not ls.pitched("Oh, right, so you handle repairs yourself.")
    assert ls.pitched("I'm calling about your contractor list.")


def test_why_use_you_without_a_reason_fails_for_the_decider_and_warns_otherwise():
    tr = [ai("Who do you use?"), them("Why would I use you?"), ai("Well, we'd love the chance to work with you.")]
    assert any(w.startswith("asked why ConstFix - no real reason") for w in _fails(tr)["warns"])
    r = _fails(tr, rs.PERSONAS["decider"]["expect"])
    assert any(f.startswith("asked why ConstFix - no real reason") for f in r["fails"])
    assert not any(w.startswith("asked why ConstFix") for w in r["warns"])
    good = [ai("Who do you use?"), them("Why would I use you?"),
            ai("We've done over thirty thousand jobs, and every one gets photos and an itemised invoice.")]
    assert not any("no real reason" in x for x in _fails(good, rs.PERSONAS["decider"]["expect"])["fails"])


def test_the_bug_table_sees_the_new_fails():
    from leadbot.voice import robot_bugs as rbug
    r = _fails(CALL_18)
    kinds = {b["type"] for b in rbug.rule_bugs(r["fails"], CALL_18)}
    assert {"repeated_line", "loop"} <= kinds
    r = _fails(CALL_19)
    assert "loop" in {b["type"] for b in rbug.rule_bugs(r["fails"], CALL_19)}
    tr = [ai("Who do you use?"), them("So what do you actually do?"), ai("Would you be open to a chat about that?")]
    assert "ignored_question" in {b["type"] for b in rbug.rule_bugs(_fails(tr)["fails"], tr)}


# ---------------------------------------------------------------- the 'decider' robot (pure, simulated clock)
def _run(engine, turns, until=90.0, step=0.05, robot_dur=1.0, text_delay=0.0):
    """turns = [(start, end, text)]: her stretches; text_delay = how long its ears take to give her words."""
    said, t, hung, on, pending = [], 0.0, None, None, []
    engine.answer(0.0)
    while t < until and not hung:
        for s, e, txt in turns:
            if on is None and s <= t < e:
                engine.sarah_started(s)
                on = (s, e, txt)
        if on and t >= on[1]:
            engine.sarah_stopped(on[1])
            pending.append((t + text_delay, on[2]))
            turns = [x for x in turns if x is not on]
            on = None
        for p in [p for p in pending if p[0] <= t]:
            engine.sarah_text(p[1], t)
            pending.remove(p)
        act = engine.next_action(t)
        if act and act[0] == "say":
            said.append((round(t, 2), act[1]))
            engine.robot_spoke(t, robot_dur, act[1])
        elif act and act[0] == "hangup":
            hung = (round(t, 2), act[1])
        t += step
    return said, hung


def _her(lines, start=1.5, each=3.0, gap=3.5):
    out, t = [], start
    for x in lines:
        out.append((t, t + each, x))
        t += each + gap
    return out


def test_the_decider_plays_ray_s_call_19_answering_her_questions():
    e = rs.PersonaEngine(rs.decider("Urang", "plain", gap=1.2), max_call_s=120)
    said, hung = _run(e, _her(["Hi there, it's Sarah from ConstFix, have you got two minutes?",
                               "Brilliant, thanks. Who looks after contractors at your place?",
                               "Oh, right. So who are you using at the moment for repairs?",
                               "Sorry, what was that name again?",
                               "Got it, thanks. The team will confirm that for you.",
                               "We're a London repairs and maintenance company.",
                               "Every job gets photos and an itemised invoice.",
                               "Could I email our details over?",
                               "Just to confirm, that's maintenance at oakfield blocks dot co dot uk?",
                               "You can email us at sales at constfix dot co dot uk, and if you'd rather we didn't "
                               "call again, just say. Thanks, bye."]))
    texts = [x[1] for x in said]
    assert texts == ["Hello?", "Yeah, sure.", "Myself, me.", "Urang.", "Urang.", "Okay. So what do you actually do?",
                     "Right. Why would I use you?", "Okay. Send me something, then.",
                     "Yeah. maintenance at oakfield blocks dot co dot uk.", "Yes, that's right.", "Bye."]
    assert hung and "close" in hung[1]


def test_the_decider_skips_send_me_something_once_she_has_its_email():
    e = rs.PersonaEngine(rs.decider("IPM", "plain", gap=1.0), max_call_s=120)
    said, _ = _run(e, _her(["Hi, it's Sarah from ConstFix, have you got two minutes?",
                            "We're a London repairs firm. What's the best email to send our details to?",
                            "Lovely, thanks.", "We do leaks, damp and roofs.", "Every job gets photos.",
                            "Anything else I can help with?"]), until=60)
    texts = [x[1] for x in said]
    assert texts[2] == "Yeah. maintenance at oakfield blocks dot co dot uk."
    assert "Okay. Send me something, then." not in texts and "Okay, thanks. Bye." in texts


def test_the_decider_plays_ray_s_call_18_confirm_loop():
    e = rs.PersonaEngine(rs.decider("Urang", "plain", gap=1.2), max_call_s=120)
    said, _ = _run(e, _her(["Hi, it's Sarah from ConstFix, have you got two minutes?",
                            "Brilliant. So who looks after contractors on your side?",
                            "Sorry, I didn't quite catch that, did you say it's you who handles contractors?",
                            "Okay, thanks, so it's you who looks after contractors.",
                            "Okay. How does someone usually get set up on your approved list?"]), until=40)
    assert [x[1] for x in said][1:6] == ["Yeah, sure.", "Myself, me.", "Yeah, I did.", "Yes, I do.",
                                         "Okay. So what do you actually do?"]


def test_the_decider_waits_for_its_ears_before_answering():
    e = rs.PersonaEngine(rs.decider("Crabtree", "plain", gap=1.0), max_call_s=60)
    said, _ = _run(e, _her(["Hi, it's Sarah from ConstFix, have you got two minutes?",
                            "Great. Who do you use at the moment?"]), until=20, text_delay=1.5)
    assert [x[1] for x in said][:3] == ["Hello?", "Yeah, sure.", "Crabtree."]
    second_end = 1.5 + 3.0 + 3.5 + 3.0
    assert said[2][0] >= second_end + 1.5 - 0.01                         # her words first, then its reply
    e = rs.PersonaEngine(rs.decider("Urang", "plain", gap=1.0), max_call_s=60)
    said, _ = _run(e, _her(["Hi, it's Sarah from ConstFix, have you got two minutes?"]), until=12, text_delay=50)
    assert [x[1] for x in said] == ["Hello?", "Yeah, sure."]           # no words at all: goes on after the wait
    assert said[1][0] >= 4.5 + 1.0 + rs.REACT_WAIT_S - 0.01


def test_the_decider_greets_over_her_opening_like_call_18():
    e = rs.PersonaEngine(rs.decider("Urang", "greets_over", gap=1.0), max_call_s=60)
    said, _ = _run(e, [(1.5, 4.5, "Hi, it's Sarah from ConstFix, have you got two minutes?"),
                       (6.0, 7.5, "Hi, sorry, it's Sarah from ConstFix."),
                       (10.0, 13.0, "Hi there. Is now alright for a quick chat?")], until=20)
    texts = [x[1] for x in said]
    assert texts[:4] == ["Hello?", "Hello?", "Hi. Hi, Sarah.", "Yeah, sure."] and said[1][0] < 4.5
    p = rs.decider("Urang", "cuts_in")
    assert p["tricks"]["interrupt"]["say"] == "Yeah, yeah." and "Yeah, yeah." in rs.robot_lines(p)


def test_the_decider_is_its_own_persona_not_in_the_all_rotation():
    assert "decider" in rs.PERSONAS and "decider" not in rs.GROUPS["all"]
    assert rs.persona_keys("decider") == ["decider"]
    p = rs.decider("Rendall and Rittner")
    lines = rs.robot_lines(p)
    assert "Rendall and Rittner." in lines and "I said Rendall and Rittner." in lines and "Myself, me." in lines
    assert not any("{" in x for x in lines)
    from leadbot import facts
    for c in set(rs.DECIDER_CLIENTS):                                  # ConstFix's own clients (the client block)
        assert any(c.split()[0].lower() in n.lower() for n in facts.MAY_NAME_CLIENTS), c


# ---------------------------------------------------------------- loopback: share, spec, allowlist
def test_the_scheduler_gives_the_decider_its_share_inside_the_robot_budget(ctx, monkeypatch):
    rdb = lb.robot_db(ctx)
    picked = []
    monkeypatch.setattr(lb, "queue", lambda ctx, personas, mode, voice, n, batch=None, spec_fn=None:
                        (picked.append(personas[0]) or [1], None))
    c = {**lb.DEFAULTS, "auto": True, "parallel": 1}
    rng = random.Random(5)
    for _ in range(600):
        lb.auto_queue(ctx, rdb, c, rng=rng)
    assert 0.10 < picked.count("decider") / len(picked) < 0.20
    assert 0.24 < picked.count("bughunt") / len(picked) < 0.36            # the others keep theirs
    monkeypatch.setattr(lb, "usage", lambda c, rdb=None, day=None: {"llm_usd": 9.5, "llm_calls": 0, "grace": 0,
                                                                     "local": 0})
    picked.clear()
    for _ in range(400):
        lb.auto_queue(ctx, rdb, c, rng=rng)
    assert not {"bughunt", "game"} & set(picked) and 0.09 < picked.count("decider") / len(picked) < 0.21
    picked.clear()
    for _ in range(100):
        lb.auto_queue(ctx, rdb, {**c, "decider_share": 0}, rng=rng)
    assert "decider" not in picked
    assert lb.DEFAULTS["decider_share"] == 0.15 and ctx.limits.get("voice", default={})["loopback"][
        "decider_share"] == 0.15


def test_the_decider_spec_is_ray_s_line_and_its_persona_follows_it(ctx):
    from leadbot.voice import robot_voices as rv
    rdb = lb.robot_db(ctx)
    for seed in range(20):
        spec = lb.make_spec(ctx, "decider", rng=random.Random(seed), rdb=rdb)
        assert spec["background"] == "none" and "opening" not in spec and "card" not in spec
        assert not rv.ACCENT[spec["accent"]][6] and spec["client"] in rs.DECIDER_CLIENTS
        assert spec["variant"] in dict(rs.DECIDER_VARIANTS) and 0.8 <= spec["gap"] <= 2.0
        p = lb.persona_for({"persona": "decider"}, spec)
        assert p["client"] == spec["client"] and p["variant"] == spec["variant"] and p["gap"] == spec["gap"]
        assert f"{spec['client']}." in rs.robot_lines(p)
    ids, why = lb.queue(ctx, ["decider"], "local", "piper", 1)
    assert ids and why is None
    spec = lb._spec_of(rdb.one("SELECT spec FROM voice_robot_calls WHERE id=?", (ids[0],)))
    assert spec["client"] in rs.DECIDER_CLIENTS                          # --persona decider: a spec too


def test_diag_channel_allows_the_decider_persona():
    import core
    cmds = core.parse_request("leadbot voice.loopback --report --persona decider --max-calls 2 --wait 300\n")
    assert cmds[0].args == ["voice.loopback", "--report", "--persona", "decider", "--max-calls", "2", "--wait", "300"]
