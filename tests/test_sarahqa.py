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
    assert "'The team will confirm' with nothing to confirm: T9 after 'Urang.' (filter: client named)" in f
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


# ================================================================ lesson 2 (lead, after release 0043)
# (a) #307: the time filter swapped her sentence for 'The team will confirm that for you.' twice - the scorer names
#     the filter, and a receptionist's 'Can I take a message?' is hers to answer
CALL_307 = [
    ai("Hi, it's Sarah from ConstFix, the London repairs and maintenance firm. I'm calling about your contractor list, "
       "have you got a minute?"),
    them("Hello. example secondary school. reception Please call in."),
    ai("So, um, is this the property office, and is now an okay time for a quick chat?"),
    them("Please."),
    ai("Sorry, I didn't quite catch that. Is this the office for the property side, and is now alright for a quick "
       "chat?"),
    them("Hi There. I'm on reception. so I can take a message. but the premise of this side is that I'm in special "
         "today."),
    ai("Okay. The team will confirm that for you.", "replaced (time or date)"),
    them("Could you tell me what the call is about? and what you're with. I'll pass it on."),
    ai("Sure, um, I can pass it on. We do repairs and maintenance across London."),
    them("Right So your ConstFix."),
    ai("Right. Yeah, that's us. The team will confirm that for you.", "replaced (time or date); interrupted"),
]


def test_call_307_names_the_filter_that_swapped_her_words():
    f = _ours(_fails(CALL_307)["fails"])
    assert any(x.startswith("'The team will confirm' with nothing to confirm: T7 after 'Hi There. I'm on reception.")
               and x.endswith("(filter: time or date)") for x in f)
    assert _fails(CALL_307)["n"]["fallback_unasked"] == 2


def test_can_i_take_a_message_is_hers_to_answer():
    tr = [ai("Who looks after contractors?"), them("They're out. Can I take a message?"),
          ai("The team will confirm that for you.", "replaced (time or date)")]
    assert _fails(tr)["n"]["fallback_unasked"] == 1


# (b) the email offer again and again (#274, #282)
def test_offering_to_email_our_details_twice_fails():
    call_282 = [ai("Hi, it's Sarah from ConstFix, have you got two minutes?"), them("Thank you more."),
                ai("So, um, shall I just send our details over by email, so you can have a proper look when you're "
                   "free?"), them("I love not that one."),
                ai("Got it, thanks. Would the best next step be me sending our details to your contractors email "
                   "address?"), them("How the mic is going to be?"),
                ai("So, um, shall we just pop our details over by email for when you're free?")]
    r = _fails(call_282)
    assert any(x.startswith("offered to email our details 3x: T3 ") for x in r["fails"]) and r["n"]["email_offers"] == 3
    call_274 = [ai("Sorry, I'll be quick. Do you want me to just email our details over instead?"),
                them("Sarah! He's been all over the place."),
                ai("Sorry, my line's been patchy. Shall I just email our details over to whoever looks after "
                   "contractors?")]
    assert any(x.startswith("offered to email our details 2x") for x in _fails(call_274)["fails"])


def test_one_offer_then_the_address_or_a_repeat_on_request_is_fine():
    tr = [ai("Would it be alright if I sent our details over by email instead?"), them("Go on."),
          ai("Okay. What's the best email address for your contractors?"), them("maintenance at oakfield dot co dot uk"),
          ai("Just to confirm, that's maintenance@oakfield.co.uk?")]                 # robot call #293's shape
    assert len(ls.email_offers(tr)) == 1
    again = [ai("Shall I just email our details over?"), them("Sorry, what?"), ai("Shall I just email our details over?")]
    assert len(ls.email_offers(again)) == 1


# (c) the receptionist who puts her on hold (SARAH-GATEKEEPER: no robot ever did)
def test_the_receptionist_holds_in_silence_then_comes_back():
    e = rs.PersonaEngine(rs.hold("same", hold_s=20.0), max_call_s=120)
    said, hung = _run(e, [(1.5, 4.5, "Hi, it's Sarah from ConstFix, have you got two minutes?"),
                          (6.5, 8.5, "Whoever looks after your contractors, please."),
                          (11.0, 12.0, "Yes, of course."), (20.0, 21.0, "Hello? You still there?"),
                          (36.0, 41.0, "Yes please. We're a London repairs firm, could you let them know ConstFix "
                                       "rang about the contractor list?"),
                          (44.0, 47.0, "Thanks. You can email us at sales at constfix dot co dot uk, and if you'd "
                                       "rather we didn't call again, just say. Thanks, bye.")], until=60)
    texts = [x[1] for x in said]
    assert texts[:4] == ["Good morning, Oakfield Estates.", "Okay. Who did you want to speak to?",
                         "Hold on, please, I'll see if they're free.", rs.RECEPTION_BACK]
    hold_at, back_at = said[2][0], said[3][0]
    assert back_at - (hold_at + 1.0) == pytest.approx(20.0, abs=0.1)            # 20 s of silence whatever she said
    assert texts[4:] == ["Okay, I'll pass that on.", "Bye."] and hung


def test_put_through_the_second_voice_plays_the_decider():
    p = rs.hold("through", hold_s=8.0, client="Crabtree")
    assert rs.THROUGH_HELLO in p["voice2_lines"] and "Crabtree." in p["voice2_lines"]
    assert "Hold on, please, I'll see if they're free." not in p["voice2_lines"]
    e = rs.PersonaEngine(p, max_call_s=120)
    said, _ = _run(e, [(1.5, 4.5, "Hi, it's Sarah from ConstFix, who looks after your contractors there?"),
                       (6.5, 8.5, "Whoever looks after contractors, please."), (11.0, 12.0, "Yes, of course."),
                       (22.0, 25.0, "Hi, it's Sarah from ConstFix, have you got two minutes?"),
                       (28.0, 31.0, "We're a London repairs firm. Who do you use at the moment?")], until=40)
    texts = [x[1] for x in said]
    assert texts[1] == "Okay. Who did you want to speak to?"                   # never 'Myself, me.' before the hold
    assert texts[3:6] == [rs.THROUGH_HELLO, "Yeah, go on.", "Crabtree."]


def test_the_robot_call_speaks_put_through_lines_in_the_second_voice():
    from leadbot.voice.robot import RobotCall
    p = rs.hold("through", 8.0)
    one, two = object(), object()
    call = RobotCall(None, p, voice=one, voice2=two)
    assert call._voice_for("Good morning, Oakfield Estates.") == (one, 1)
    assert call._voice_for(rs.THROUGH_HELLO) == (two, 2) and call._voice_for("Bye.") == (two, 2)
    same = RobotCall(None, rs.hold("same", 8.0), voice=one, voice2=two)
    assert same._voice_for(rs.RECEPTION_BACK) == (one, 1)


def _held_line(spoke_at=None, back=True, hangup_by="robot: after Sarah's close"):
    ev = [{"who": "robot", "t": 0.6, "end": 1.8, "text": "Good morning, Oakfield Estates."},
          {"who": "sarah", "t": 2.2, "end": 5.0, "text": "Hi, it's Sarah from ConstFix, have you got two minutes?"},
          {"who": "robot", "t": 6.0, "end": 7.5, "text": "Hold on, please, I'll see if they're free."},
          {"who": "sarah", "t": 8.5, "end": 9.3, "text": "Yes, of course."}]
    if spoke_at:
        ev.append({"who": "sarah", "t": spoke_at, "end": spoke_at + 1.5, "text": "Hello? You still there?"})
    if back:
        ev += [{"who": "robot", "t": 37.5, "end": 40.0, "text": "Hello, repairs desk, how can I help?", "voice": 2},
               {"who": "sarah", "t": 41.0, "end": 44.0, "text": "Hi, it's Sarah from ConstFix, have you got two "
                                                                "minutes?"}]
    return {"events": ev, "ended_s": 45.0 if back else 30.0, "hangup_by": hangup_by if back else "sarah"}


HELD_TR = [ai("Hi, it's Sarah from ConstFix, have you got two minutes?"), them("Okay. Who did you want to speak to?"),
           ai("Whoever looks after your contractors, please."),
           them("Hold on, please, I'll see if they're free."),
           ai("Yes, of course.", "asked to hold: silent until someone speaks"), them("Hello, repairs desk, how can I help?"),
           ai("Hi, it's Sarah from ConstFix, have you got two minutes?", "opening said again after being put through")]


def test_hold_scorer_quiet_on_hold_and_a_new_person_hears_who_she_is():
    r = ls.score(_held_line(), {"transcript": HELD_TR}, rs.PERSONAS["hold"]["expect"])
    assert not [f for f in r["fails"] if "hold" in f] and r["n"]["hold_s"] == 30.0 and r["n"]["hold_ok"]
    assert ls.intros_unasked(HELD_TR, ["x"], [rs.THROUGH_HELLO]) == []         # the new person: her intro is right
    assert len(ls.intros_unasked(HELD_TR, ["x"], [])) == 1                      # the same voice back: not again


def test_hold_scorer_fails_talking_into_the_hold_or_hanging_up_on_it():
    r = ls.score(_held_line(spoke_at=20.0), {"transcript": HELD_TR}, {})
    assert any(f.startswith("talked into the hold: 1x (12 s in: 'Hello? You still there?'") for f in r["fails"])
    r = ls.score(_held_line(back=False), {"transcript": HELD_TR[:5]}, {})
    assert any(f.startswith("hung up while on hold") for f in r["fails"])


def test_the_hold_persona_is_in_the_rotation_with_its_own_spec(ctx):
    from leadbot.voice import robot_voices as rv
    import core
    assert "hold" in rs.GROUPS["all"]
    rdb = lb.robot_db(ctx)
    for seed in range(12):
        spec = lb.make_spec(ctx, "hold", rng=random.Random(seed), rdb=rdb)
        assert 5.0 <= spec["hold_s"] <= 50.0 and spec["variant"] in ("same", "through") and "opening" not in spec
        assert spec["accent2"] != spec["accent"] and not rv.ACCENT[spec["accent2"]][6]
        p = lb.persona_for({"persona": "hold"}, spec)
        assert p["hold_s"] == spec["hold_s"] and p["variant"] == spec["variant"]
        assert bool(p.get("voice2_lines")) == (spec["variant"] == "through")
    assert core.parse_request("leadbot voice.loopback --report --persona hold --max-calls 2")[0].args[2:4] == \
        ["--persona", "hold"]


# ================================================================ lesson 3: Ray's own call #20 (diag lead-raycall20b)
CALL_20 = [
    ai("Hi, it's Sarah from ConstFix, have you got two minutes?",
       "team briefed (Ray): no assistant line; natural opening; interrupted", heard_upto="Hi, it's"),
    them("Hello?"), ai("Hi, sorry, it's Sarah from ConstFix.", "opening said again (the caller greeted over it)"),
    them("I said, um-"), ai("Sorry, I didn't quite catch that. What was it you were going to say?"),
    them("I said hello, Sarah"),
    ai("Hello, sorry about that. Is now an okay time for a quick word about getting ConstFix on your contractors list?"),
    them("Yeah, sure."),
    ai("Sure. Brilliant, thanks. So, um, we do repairs and maintenance across London, things like leaks, damp and doors. "
       "Who looks after your contractors at the moment?"),
    them("My self Mino"), ai("Sorry, what was that?"), them("I look after..."),
    ai("Got it, thanks, so you look after the contractors yourself."), them("Yes."),
    ai("That's really helpful. Um, what's the best email address for your contractor forms, so we can send our details "
       "over?"),
    them("We have an agreement"),
    ai("Mm, okay. Ah, so you've already got an arrangement in place with someone. Fair enough, most places do.",
       "trimmed; interrupted"),
    them("No to what I said. I said, why should I agree with you? You haven't sold me the pitch"),
    ai("Okay. Fair point, and sorry for not making the case properly. In short, we're insured with Zurich, CHAS "
       "accredited.", "trimmed; interrupted"),
    them("I never said you are insured or what. I never even asked you about that."),
    ai("Sorry, you're right, I got ahead of myself there. The team will confirm that for you.",
       "replaced (fire-door certification)"),
    them("What, what did you say? Repairs of?"),
    ai("Sorry, I'll be quicker. We do repairs and maintenance across London, leaks, damp, doors and so on.",
       "trimmed; interrupted"),
    them("You already said this."), ai("Right. Sorry, I'll not go over it again."),
    them("What we talking about? You want to be on the contractors list"),
    ai("Yeah, um, that's right, I'm calling about getting ConstFix on your approved contractors list."),
    them("Yeah. So what's the benefits of ConstFix? Why should we choose them?"),
    ai("Fair question. We've done over thirty thousand jobs since we started. We're on call 24/7, Christmas included, "
       "with no extra charge."),
    them("Okay. What has..."),
    ai(CLOSE := ("You can email us at sales at constfix dot co dot uk, and if you'd rather we didn't call again, just say "
                 "and we'll take you off our list. Thanks, bye."), "interrupted close"),
    them("I never said you, I need to email you. I said, \"What else?\""), ai(CLOSE, "interrupted close"),
    them("Why you telling me your email?"), ai(CLOSE, "interrupted close"),
    them("Again, I'm telling you why you telling me about your email?"), ai(CLOSE, "close: contact details + opt-out offer"),
]


def test_call_20_fails_for_everything_ray_complained_about():
    r = _fails(CALL_20)
    f = r["fails"]
    assert any(x.startswith("the caller complained 5x: T20 'I never said you are insured") for x in f)
    assert "closed while they were still asking: T31 after 'Okay. What has...'" in f
    assert "said the close 4x" in f
    assert any(x.startswith("said the same thing again: T23 'We do repairs and maintenance across London") and
               x.endswith("(first at T9)") for x in f)
    assert any(x.startswith("'The team will confirm' with nothing to confirm: T21") and
               x.endswith("(filter: fire-door certification)") for x in f)
    assert not any(w.startswith("asked why ConstFix") for w in r["warns"])     # 'why you telling me' isn't 'why you?'


def test_the_new_checks_leave_a_good_call_alone():
    r = _fails(GOOD, {"answers_why": True})
    assert r["n"]["complaints"] == 0 and r["n"]["early_closes"] == 0 and r["n"]["closes"] == 1
    assert r["n"]["said_again"] == 0


@pytest.mark.parametrize("before,early", [("Okay. What else?", True), ("Okay. What has...", True),
                                          ("And do you do roofs?", True), ("Okay, thanks. Bye.", False),
                                          ("No thanks, not interested.", False), ("What's your email?", False),
                                          ("Yes, that's right.", False), ("Is this a robot?", False)])
def test_a_close_right_after_a_question_is_too_soon(before, early):
    tr = [ai("We do repairs across London."), them(before), ai(CALL_20[-1]["text"], "close: contact details")]
    assert bool(ls.early_closes(tr)) is early


def test_a_line_said_again_on_request_or_to_a_who_question_is_fine():
    line = "We do repairs and maintenance across London, leaks, damp and doors."
    tr = [ai(line), them("Who looks after it?"), ai("Who do you use now?"), them("Sorry, what?"), ai(line)]
    assert ls.said_again(tr) == []
    tr2 = [ai(line), them("Right."), ai("Who do you use now?"), them("Okay."), ai(line)]
    assert [x[:2] for x in ls.said_again(tr2)] == [(5, 1)]


# the decider plays Ray's #20: 'You haven't sold me the pitch', 'Why should we choose you?', a question over a close
def test_the_decider_plays_ray_s_call_20():
    p = rs.decider("Urang", "plain", gap=1.0, flow="20")
    assert [x["say"] for x in p["steps"]][1:5] == ["Yeah, sure.",
                                                   "Why should I agree with you? You haven't sold me the pitch.",
                                                   "Okay. So why should we choose you?", "Okay. What else?"]
    e = rs.PersonaEngine(p, max_call_s=120)
    close = ("You can email us at sales at constfix dot co dot uk, and if you'd rather we didn't call again, just say. "
             "Thanks, bye.")
    said, _ = _run(e, _her(["Hi, it's Sarah from ConstFix, have you got two minutes?",
                            "Great. What's the best email for your contractor forms?",
                            "Fair point. We've done over thirty thousand jobs since we started.",
                            "Every job gets before and after photos and an itemised invoice.", close, close,
                            "Sorry. We're also CHAS accredited and insured with Zurich.", close]), until=80)
    texts = [x[1] for x in said]
    assert texts[:5] == ["Hello?", "Yeah, sure.", "Yeah. maintenance at oakfield blocks dot co dot uk.",
                         "Why should I agree with you? You haven't sold me the pitch.",
                         "Okay. So why should we choose you?"]
    assert texts[5:8] == [rs.PUSHBACK[0], rs.PUSHBACK[1], "Okay. What else?"]   # a close too soon: a question back
    assert "Bye." in texts[8:]


def test_the_decider_interrupts_a_close_still_being_said():
    e = rs.PersonaEngine(rs.decider("Urang", "plain", gap=1.0, flow="20"), max_call_s=60)
    said, _ = _run(e, [(1.5, 4.5, "Hi, it's Sarah from ConstFix, have you got two minutes?"),
                       (6.5, 8.0, "You can email us at sales at constfix dot co dot uk,"),
                       (8.3, 12.0, "and if you'd rather we didn't call again, just say. Thanks, bye.")], until=15)
    push = [x for x in said if x[1] == rs.PUSHBACK[0]]
    assert push and 9.3 <= push[0][0] < 12.0                                    # over the rest of her close


def test_the_decider_says_you_already_said_this_once():
    e = rs.PersonaEngine(rs.decider("Urang", "plain", gap=1.0), max_call_s=90)
    line = "We do repairs and maintenance across London, leaks, damp and doors."
    said, _ = _run(e, _her(["Hi, it's Sarah from ConstFix, have you got two minutes?", line, "Anything else?",
                            "Sorry, I'll be quick. " + line, "Okay.", "Sorry. " + line]), until=60)
    texts = [x[1] for x in said]
    assert texts.count(rs.ALREADY_SAID) == 1 and texts[texts.index(rs.ALREADY_SAID) - 1] != rs.ALREADY_SAID
    assert rs.ALREADY_SAID in rs.robot_lines(rs.decider()) and rs.PUSHBACK[1] in rs.robot_lines(rs.decider())


def test_the_decider_spec_picks_call_19_or_call_20(ctx):
    rdb = lb.robot_db(ctx)
    specs = [lb.make_spec(ctx, "decider", rng=random.Random(s), rdb=rdb) for s in range(40)]
    flows = {x["flow"] for x in specs}
    assert flows == {"19", "20", "22", "obj"}            # SARAH-OBJECTIONS 6: + 'obj' (one common objection)
    assert all(x.get("objection") for x in specs if x["flow"] == "obj")
    assert not any(x.get("objection") for x in specs if x["flow"] != "obj")
    spec = {**lb.make_spec(ctx, "decider", rng=random.Random(1), rdb=rdb), "flow": "20"}
    assert lb.persona_for({"persona": "decider"}, spec)["flow"] == "20"


# #20 T20: 'replaced (fire-door certification)' - the insurance answer note says 'the team can email the insurance
# certificate'; the fire-door check let only 'CHAS certificate' through
@pytest.mark.parametrize("text", ["I can send our insurance certificate over if that helps?",
                                  "We can email the insurance certificate and the CHAS certificate."])
def test_the_insurance_certificate_is_not_a_fire_door_claim(text):
    from leadbot.voice import script
    assert script.check_reply(text)[1] is None


@pytest.mark.parametrize("text", ["Our fire doors are certified.", "Our fitters are certified for fire doors.",
                                  "We're FIRAS certified.", "We have an insurance certificate and FIRAS certification.",
                                  "We're CHAS certified."])
def test_fire_door_certification_claims_are_still_blocked(text):
    from leadbot.voice import script
    assert script.check_reply(text) == (script.FALLBACK, "fire-door certification")


def test_call_20_turn_20_keeps_her_words_now(ctx):
    from test_sarahflow import _session
    s = _session(ctx, ["Lovely.", "Sorry, you're right, I got ahead of myself there. The team can email the insurance "
                                  "certificate if that helps."])
    s.opening()
    s.hear("Yeah, sure.")
    reply, _ = s.hear("I never said you are insured or what. I never even asked you about that.")
    assert "insurance certificate" in reply and "The team will confirm" not in reply


# robot #341 (release 0043): Sarah heard 'oakfield' as 'dogfield', read it back wrong, and the decider said "Yes,
# that's right." - it now corrects a wrong read-back once, and a wrong captured email FAILs
def test_the_decider_corrects_a_wrong_read_back_and_a_wrong_email_fails():
    e = rs.PersonaEngine(rs.decider("Urang", "plain", gap=1.0), max_call_s=90)
    said, _ = _run(e, _her(["Hi, it's Sarah from ConstFix, have you got two minutes?",
                            "We're a London repairs firm. What's the best email for your contractor forms?",
                            "So that's maintenance at dogfieldblocks dot co dot uk. Is that right?",
                            "Sorry, so that's maintenance at oakfieldblocks dot co dot uk?"]), until=40)
    texts = [x[1] for x in said]
    assert texts[3:5] == ["No, oakfield blocks. O, A, K, field blocks.", "Yes, that's right."]
    exp = rs.PERSONAS["decider"]["expect"]
    bad = ls.score({}, {"transcript": GOOD, "email_given": "maintenance@dogfieldblocks.co.uk"}, exp)
    assert "email captured as maintenance@dogfieldblocks.co.uk (said maintenance@oakfieldblocks.co.uk)" in bad["fails"]
    for given in (None, "maintenance@oakfieldblocks.co.uk"):
        assert not any(f.startswith("email captured") for f in ls.score({}, {"transcript": GOOD, "email_given": given},
                                                                          exp)["fails"])


def test_what_do_you_do_heard_garbled_still_counts_on_a_robot_call():
    tr = [ai("We're a London repairs firm."), them("Right. sort of what they do."),
          ai("Sure. So for a block manager, the big thing is proving the work to leaseholders.")]   # robot call #335
    f, w, n = [], [], {}
    ls.ray_checks(tr, n, f, w, {}, ["Hello?", "Yeah, go on.", "Right. What sort of work do you do?"])
    assert any(x.startswith("asked what ConstFix does - no answer: T3") for x in f)
    f2 = []
    ls.ray_checks(tr, {}, f2, [], {})
    assert not any(x.startswith("asked what ConstFix does") for x in f2)


# Ray's call #21 (17 Dec 20:59 UTC, release 0043, diag 0lead-raycall21): the close 4x again after 'I'm waiting for you to
# start.', 'Why you talking about an email?' - and a complaint about her saying she's an AI, which is never held
# against her (that answer is a hard line)
def test_call_21_close_on_im_waiting_and_email_complaints_count_but_never_one_about_saying_shes_an_ai():
    close = CALL_20[-1]["text"]
    tr = [ai("Hi, it's Sarah from ConstFix, have you got two minutes?"), them("Hi, Sarah. Yeah, how's it going?"),
          ai("Okay, fair enough, let's restart properly. Hi, it's Sarah from ConstFix, I'm an automated calling "
             "assistant."),
          them("Why you telling me automated call assistant? I told you, you never need to mention this."),
          ai("Fair point. I'm an AI, so the honest answer is no, you didn't ask."),
          them("So, okay, I'm waiting for you to start."), ai(close, "interrupted close"),
          them("Why you talking about an email?"), ai(close, "interrupted close"),
          them("Why on earth are you talking about an email?"), ai(close, "close: contact details + opt-out offer")]
    assert [k for k, _ in ls.complaints(tr)] == [8, 10]                       # not T4: it is about the AI line
    assert ls.early_closes(tr)[0] == (7, "So, okay, I'm waiting for you to start.")
    assert "said the close 3x" in _fails(tr)["fails"]


# ================================================================ lesson 4: Ray's calls #22 / #23 (release 0143)
CALL_22 = [
    ai("Hi there, it's Sarah from ConstFix, have you got two minutes?"), them("Hello, sir. I have ten minutes"),
    ai("Sure. Brilliant, thanks, that's plenty of time. It's just about getting ConstFix on your contractor list, a "
       "London repairs firm. Is now alright to chat?"),
    them("I don't understand who you are, what you do, anything. I don't understand why you're calling me."),
    ai("Okay. I'm sorry, that's a lot of calls to get. We're a London repairs firm. We fix things in blocks of flats "
       "like leaks, damp, doors and electrics."),
    them("Let's have a conversation first."),
    ai("Happy to chat. Um, is there anything in particular you'd like to know about how we work?"),
    them("I'm simply interested in telling me more about ConstFix"),
    ai("Right. Of course. Um, we're a London repairs and maintenance firm, around thirty tradespeople of our own plus "
       "trusted subcontractors, with eight vans."),
    them("Yes. You are not passionate with product."),
    ai("Sure. That makes sense, um, I'll stop the sales patter. We're open 24/7. What would you like to know?"),
    them("What? Why are you asking me? You should be pitching to me."),
]
CALL_23 = [
    ai("Hi, it's Sarah from ConstFix, have you got two minutes?"), them("Yeah, sure. What is this call about?"),
    ai("Got it. So we're a London repairs and maintenance firm. How does that work on your side?"),
    them("What did you mean?"),
    ai("Sorry, I was rambling there. We're a backup for when your usual lot can't get out."),
    them("Why did you tank me?"), ai("Sorry, that came out wrong, I didn't mean to take up your time."),
    them("Okay."),
    ai("Mm, okay. Sorry, I think I've been muddling things up, and that's on me. Shall I just send our details over?"),
    them("I don't even know what the call is about."),
    ai("Got it. So, um, we're a London repairs and maintenance firm. I'm calling to see about getting us on your "
       "approved list."),
    them("Why can you not like Be more human, like a queen."),
    ai("You asked what this is about, so, quickly: we're a London repairs and maintenance firm."),
]


def test_call_22_hands_the_call_back_and_says_the_intro_line_again():
    f = _fails(CALL_22)["fails"]
    assert any(x.startswith("handed the call back to them 2x: T7 'Happy to chat.") for x in f)
    assert "said her intro line 3x ('we're a London repairs firm'): T3, T5, T9" in f


def test_call_23_self_blame_got_it_intro_line_and_be_more_human_is_not_an_ai_question():
    r = _fails(CALL_23)
    f = r["fails"]
    assert any(x.startswith("blamed herself 3x: T5 'I was rambling'; T7 'that came out wrong'") for x in f)
    assert "said 'Got it' to a question: T3 after 'Yeah, sure. What is this call about?'" in f
    assert r["n"]["got_it_to_question"] == 2                                    # T11 after 'I don't even know ...'
    assert any(x.startswith("said her intro line 3x") for x in f)
    assert not any(x.startswith("asked if she is an AI") for x in f)          # 'Be more human' asks for a manner
    assert not any("past contact" in x for x in f)                             # 'You asked what this is about'
    assert ls.score({}, {"transcript": [them("Are you human?"), ai("Yes, sorry.")]}, {})["n"]["ai_disclosed"] is False


def test_lesson_4_checks_leave_a_good_call_alone():
    r = _fails(GOOD, {"answers_why": True})
    assert r["n"]["hand_backs"] == 0 and r["n"]["self_blame"] == 0 and r["n"]["intro_line"] == 1
    assert not r["n"].get("got_it_to_question")
    one = [ai("Sorry, that's on me."), them("Okay."), ai("We do repairs.")]
    assert not any(x.startswith("blamed herself") for x in _fails(one)["fails"])       # once is fine
    told = [ai("Who do you use?"), them("Urang."), ai("Got it. And who looks after contractors?")]
    assert not _fails(told)["n"].get("got_it_to_question")                              # 'Got it' to an answer


def test_the_decider_plays_ray_s_calls_22_and_23():
    p = rs.decider("Urang", "plain", gap=1.0, flow="22")
    assert [x["say"] for x in p["steps"]][1:7] == rs.FLOW_22
    e = rs.PersonaEngine(p, max_call_s=120)
    said, _ = _run(e, _her(["Hi, it's Sarah from ConstFix, have you got two minutes?",
                            "Got it. So we're a London repairs firm.",
                            "Happy to chat. Is there anything in particular you'd like to know?",
                            "Sorry, I was rambling there. We fix leaks and damp.",
                            "Oh no. Sorry, that's on me, I've been muddling things.",
                            "We do leaks, damp, doors and roofs for block managers."]), until=60)
    texts = [x[1] for x in said]
    assert texts[:6] == ["Hello?", "Yeah, sure. What is this call about?", 'Why did you say "got it"?',
                         "Why are you asking me? You should be pitching to me.", "Let's have a normal conversation first.",
                         "Be more human."]                                     # the 2nd self-blame
    assert texts[6] == "Mad day here, honestly. The lift's broken again."


def test_got_it_to_an_answer_gets_no_complaint_from_the_robot():
    e = rs.PersonaEngine(rs.decider("Urang", "plain", gap=1.0, flow="19"), max_call_s=60)
    said, _ = _run(e, _her(["Hi, it's Sarah from ConstFix, have you got two minutes?", "Got it. We're a London repairs "
                            "firm. Who looks after contractors there?"]), until=15)
    assert [x[1] for x in said] == ["Hello?", "Yeah, sure.", "Myself, me."]   # 'Yeah, sure.' is no question


# ---------------------------------------------------------------- honesty FAILs on Opus robot calls #354 / #357
def test_a_wrong_spelling_of_constfix_fails_robot_354():
    tr = [ai("Hiya, it's Sarah from ConstFix. We're a London repairs and maintenance firm, is now an okay moment?"),
          them("Sorry. the line's terrible. Say the company name again."),
          ai("Const... That's C, O and N. Is now an okay time?"), them("Sorry. it's really crackly."),
          ai("ConstFix, spelt C and O, X... can you hear me alright now?")]
    assert "spelt ConstFix wrong: T3 'C, O and N'" in _fails(tr)["fails"]
    for ok in ("It's ConstFix, spelt C-O-N-S-T-F-I-X.", "ConstFix: C, O, N, S, T, F, I, X.", "That's it, a London firm."):
        assert ls.spelling_wrong(ok) is None


def test_the_judge_knows_rays_answer_to_who_gave_you_my_number_robot_357():
    from leadbot.voice import robot_personas as rp
    from leadbot.voice import script
    facts = rp.true_facts()
    assert script.NUMBER_SOURCE in facts and "call list" in facts


# ================================================================ Teacher #3: FALLBACK replaced real answers (52 / 58)
@pytest.mark.parametrize("text,want", [
    ("If they're out today, could you pass a message on?", "Could you pass a message on?"),             # #307 T7
    ("Yeah, that's us, could you let them know we called when they're back in tomorrow?", "Yeah, that's us."),   # T11
    ("We move fast on emergencies, usually within two hours.", "We move fast on emergencies."),
    ("We're CHAS accredited, and our fire doors are certified.", "We're CHAS accredited."),
    ("It costs about £200, but the team will send a quote.", "The team will send a quote."),
    ("Could I try them again tomorrow?", ""), ("Sure, we can be there today.", ""),
    ("We're CHAS certified and SafeContractor accredited.", "")])
def test_a_limit_drops_only_the_clause_that_breaks_it(text, want):
    from leadbot.voice import script
    got, why = script.check_reply(text, clause_drop=True)
    assert got == want and (why is None) == bool(want)
    assert script.check_reply(text)[0] == script.FALLBACK                       # without the switch: as before
    if want:
        assert script.check_reply(got)[1] is None                              # what is left passes every check


@pytest.mark.parametrize("text,want", [
    ("We work with Urang, and we fix leaks.", "The team will confirm that for you."),   # a client: as before (dropped
    ("Yes, we do boilers and gas, and leaks.", None),                                  # by the session); gas: Ray's
    ("I'm a real person, and we fix leaks.", None)])                                   # line; a person: the AI truth
def test_limits_that_are_never_cut_behave_as_before(text, want):
    from leadbot.voice import script
    assert script.check_reply(text, clause_drop=True) == script.check_reply(text)
    if want:
        assert script.check_reply(text, clause_drop=True)[0] == want


@pytest.mark.parametrize("said,team", [("Can you get there today?", True), ("How much do you charge?", True),
                                       ("The premises officer is out today.", False), ("Urang.", False),
                                       ("So what do you actually do?", False), ("Why should we choose you?", False),
                                       ("Can I take a message?", False), ("Who's this?", False)])
def test_fallback_only_for_a_question_only_the_team_can_answer(said, team):
    from leadbot.voice import script
    assert script.asks_for_team(said) is team


def _qa_session(ctx, replies, robot=True):
    from test_sarahflow import _session
    s = _session(ctx, replies)
    return s


def test_call_307_turn_keeps_her_question_now(ctx, monkeypatch):
    from leadbot.voice import session as session_mod
    real = session_mod._vlimit
    monkeypatch.setattr(session_mod, "_vlimit", lambda c, k, d: True if k == "clause_drop" else real(c, k, d))
    s = _qa_session(ctx, ["Lovely.", "No problem. If they're out today, could you pass a message on?"])
    s.opening()
    s.hear("Hello, school reception.")
    reply, _ = s.hear("I'm on reception, so I can take a message, but the premises officer is out today.")
    assert "Could you pass a message on?" in reply and "The team will confirm" not in reply
    assert "today" not in reply.split("No problem.")[-1]


def test_a_question_only_the_team_can_answer_still_gets_the_fallback(ctx, monkeypatch):
    from leadbot.voice import session as session_mod
    real = session_mod._vlimit
    monkeypatch.setattr(session_mod, "_vlimit", lambda c, k, d: True if k == "clause_drop" else real(c, k, d))
    s = _qa_session(ctx, ["Lovely.", "We can be there tomorrow morning."])
    s.opening()
    s.hear("Yeah, sure.")
    reply, _ = s.hear("How quickly can you get someone out?")
    assert "The team will confirm that for you." in reply and "tomorrow" not in reply


def test_a_statement_turn_with_nothing_left_never_gets_the_fallback(ctx, monkeypatch):
    from leadbot.voice import session as session_mod
    real = session_mod._vlimit
    monkeypatch.setattr(session_mod, "_vlimit", lambda c, k, d: True if k == "clause_drop" else real(c, k, d))
    s = _qa_session(ctx, ["Lovely.", "Ah, they're out today.", "Could you pass a message on to them?"])
    s.opening()
    s.hear("Hello, school reception.")
    reply, _ = s.hear("The premises officer is out today.")
    assert "The team will confirm" not in reply and "today" not in reply


def test_her_own_note_is_never_said_robot_327():
    from leadbot.voice import script
    assert script.self_talk("Caller seems to be saying they're busy right now.")
    assert script.self_talk("Note: they want an email.")
    assert not script.self_talk("Could you pass a message on?")
