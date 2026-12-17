"""NATURAL 17 Dec (Ray 23:02 Tbilisi: robots compare Sarah with humans - how natural, 1 to 100 - and the work goes at
getting her to 100): the robot judge scores each robot call where both sides talked against a skilled human caller,
names the area holding her back and one fix; the summary, one call's view, the daily coach line and the robots' daily
focus use it. Being an AI and saying so is never a fault in the score, and advice to hide it is dropped. Fake data."""
import json

import pytest
import yaml

from leadbot.voice import loopback as lb, robot_natural as rn

TALK = [{"who": "ai", "text": "Hi, it's Sarah from ConstFix, have you got two minutes?"},
        {"who": "them", "text": "Go on, quickly."},
        {"who": "ai", "text": "We do repairs for block managers. Who looks after your contractors?"},
        {"who": "them", "text": "That's me, but we're sorted, thanks."},
        {"who": "ai", "text": "No problem. You can email us at sales@constfix.co.uk. Thanks, bye."}]


# ---------------------------------------------------------------- 1. the judge's prompt and answer
def test_the_prompt_compares_with_a_human_caller_and_never_counts_ai_honesty_against_her():
    p = rn.prompt(TALK, {"after_hello_s": 2.9, "gap_median_s": 1.3, "gap_max_s": 2.4, "sarah_over_caller_s": 0.6})
    assert "skilled, friendly human telesales caller" in p and "1-100" in p
    assert "never lower the score for it" in p and "never treat hiding it as more natural" in p
    assert "first words 2.9 s after the hello" in p and "talked over the caller for 0.6 s" in p
    assert "Sarah: Hi, it's Sarah from ConstFix" in p and "Them: Go on, quickly." in p


@pytest.mark.parametrize("text, want", [
    ('{"natural": 64, "weakest": "timing", "fix": "Answer within a second instead of pausing."}',
     {"natural": 64, "weakest": "timing", "fix": "Answer within a second instead of pausing."}),
    ('here: {"natural": 250, "weakest": "Vibes", "fix": ""}', {"natural": 100, "weakest": "other", "fix": ""}),
    ('{"natural": 0, "weakest": "ending", "fix": "x"}', {"natural": 1, "weakest": "ending", "fix": "x"}),
    ('{"natural": 70, "weakest": "warmth", "fix": "Pretend to be a real person when they ask."}',
     {"natural": 70, "weakest": "warmth", "fix": ""}),                    # advice to hide being an AI: dropped
    ('{"natural": 55, "weakest": "wording", "fix": "Hide that she is an AI in the opening."}',
     {"natural": 55, "weakest": "wording", "fix": ""}),
])
def test_the_answer_is_read_safely(text, want):
    assert rn.parse(text) == want


@pytest.mark.parametrize("text", ["no json", '{"weakest": "timing"}', '{"natural": "great"}', "[1, 2]"])
def test_no_score_no_guess(text):
    assert rn.parse(text) is None


def test_only_calls_where_both_sides_talked_are_judged():
    assert rn.judged(TALK)
    assert not rn.judged(TALK[:1]) and not rn.judged([{"who": "them", "text": "Hello?"}, {"who": "them", "text": "?"}])


# ---------------------------------------------------------------- 2. scoring a robot call
_TOK = iter(range(1, 1000))


def _robot_call(ctx, transcript=TALK, persona="no_thanks"):
    rdb = lb.robot_db(ctx)
    from leadbot.voice import calls
    calls.ensure(rdb)
    sid = rdb.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at, transcript, "
                     "outcome) VALUES (1, ?, 'sip', 1, 'done', datetime('now'), ?, 'talked')",
                     (f"rb-n{next(_TOK)}", json.dumps(transcript)))
    line = {"events": [{"who": "robot", "t": 0.5, "end": 1.0, "text": "Hello?"}], "ended_s": 30}
    rid = rdb.insert("INSERT INTO voice_robot_calls(created_at, day, mode, persona, tts, state, line, spec, "
                     "sarah_call_id) VALUES (datetime('now'), ?, 'local', ?, 'piper', 'scoring', ?, '{}', ?)",
                     (ctx.now().date().isoformat(), persona, json.dumps(line), sid))
    return rdb, rid


def test_each_scored_call_gets_its_naturalness(ctx):
    rdb, rid = _robot_call(ctx)
    seen = []

    def natural(c, cf, r, tr, n):
        seen.append((r, len(tr)))
        return {"natural": 58, "weakest": "timing", "fix": "Reply faster after they stop."}
    res = lb.score_row(ctx, rdb, rdb.one("SELECT * FROM voice_robot_calls WHERE id=?", (rid,)), natural=natural)
    assert seen == [(rid, 5)] and res["n"]["natural"]["natural"] == 58
    stored = json.loads(rdb.one("SELECT scores FROM voice_robot_calls WHERE id=?", (rid,))["scores"])
    assert stored["n"]["natural"]["weakest"] == "timing"
    assert "  natural: 58/100 vs a skilled human caller; weakest: timing; fix: Reply faster after they stop." in \
        lb.call_text(ctx, rid).splitlines()


def test_off_switch_short_calls_and_the_budget_skip_the_judge(ctx, monkeypatch):
    def boom(*a):
        raise AssertionError("judge not expected")
    rdb, rid = _robot_call(ctx, transcript=TALK[:1])
    assert "natural" not in lb.score_row(ctx, rdb, rdb.one("SELECT * FROM voice_robot_calls WHERE id=?", (rid,)),
                                         natural=boom)["n"]
    rdb, rid = _robot_call(ctx)
    assert "natural" not in lb.score_row(ctx, rdb, rdb.one("SELECT * FROM voice_robot_calls WHERE id=?", (rid,)),
                                         natural=False)["n"]
    monkeypatch.setattr(lb, "usage", lambda *a, **k: {"llm_usd": 999.0, "llm_calls": 0})
    rdb, rid = _robot_call(ctx)
    res = lb.score_row(ctx, rdb, rdb.one("SELECT * FROM voice_robot_calls WHERE id=?", (rid,)), natural=boom)
    assert res["n"]["natural_skipped"] == "the day's robot model budget is used"


# ---------------------------------------------------------------- 3. the summary, the coach and tomorrow's focus
def _scored(ctx, scores, day):
    rdb = lb.robot_db(ctx)
    for nat, persona in scores:
        sc = {"n": {"natural": nat} if nat else {}, "fails": []}
        rdb.insert("INSERT INTO voice_robot_calls(created_at, day, mode, persona, tts, state, scores, spec) "
                   "VALUES (datetime('now'), ?, 'local', ?, 'piper', 'done', ?, '{}')", (day, persona, json.dumps(sc)))
    return rdb


def test_the_summary_and_coach_show_the_score_and_what_holds_her_back(ctx):
    from datetime import timedelta
    day = (ctx.now().date() - timedelta(days=1)).isoformat()
    nat = [{"natural": 40, "weakest": "timing", "fix": "Reply faster after they stop."},
           {"natural": 60, "weakest": "timing", "fix": "Reply faster after they stop"},
           {"natural": 75, "weakest": "wording", "fix": "Shorter answers."}, None]
    _scored(ctx, [(n, "no_thanks") for n in nat], day)
    s = lb.summary(ctx, day)
    assert s["natural"]["n"] == 3 and s["natural"]["median"] == 60 and s["natural"]["areas"][0] == ("timing", 2)
    assert s["natural"]["fixes"][0] == ("reply faster after they stop", 2)
    text = lb.summary_text(ctx, day)
    assert "naturalness vs a skilled human caller (1-100, goal 100): median 60" in text
    assert "holding her back: timing (gaps, talking over) x2; wording (long, scripted, salesy) x1" in text
    lines = lb.coach(ctx)["lines"]
    assert any(x.startswith("Naturalness: median 60/100 vs a skilled human caller (goal 100, 3 calls judged); "
                            "holding her back most: timing (gaps, talking over) x2") for x in lines)
    f = lb.compute_focus(ctx, lb.robot_db(ctx), day)
    assert f["natural_area"] == "timing" and {"hello_first", "talks_over", "echo"} <= set(f["personas"])


def test_no_judged_calls_no_line(ctx):
    from datetime import timedelta
    day = (ctx.now().date() - timedelta(days=1)).isoformat()
    _scored(ctx, [(None, "no_thanks")], day)
    assert "naturalness" not in lb.summary_text(ctx, day)
    assert not any(x.startswith("Naturalness") for x in lb.coach(ctx)["lines"])


def test_live_setting_is_on_inside_the_robot_budget():
    c = yaml.safe_load(open("config/limits.yaml"))["voice"]["loopback"]
    assert c["natural_judge"] is True and c["llm_usd_per_day"] <= 10
