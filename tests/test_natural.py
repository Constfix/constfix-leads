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
    assert any(x.startswith("Naturalness: median 60/100 vs a skilled human caller (goal 100, 3 calls judged; "
                            "real people not yet scored on this judge). What keeps her below real people: 1) timing "
                            "(2 calls): real people come in about a second after the other stops") for x in lines)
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


# ---------------------------------------------------------------- 4. SARAH-CALIBRATE: is the scale right?
def _judged_robot_calls(ctx, scores):
    """Robot calls the judge already scored (stored n.natural), each with Sarah's transcript and timing."""
    rdb = lb.robot_db(ctx)
    from leadbot.voice import calls
    calls.ensure(rdb)
    ids = []
    for s in scores:
        sid = rdb.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at, transcript, "
                         "outcome) VALUES (1, ?, 'sip', 1, 'done', datetime('now'), ?, 'talked')",
                         (f"rb-c{next(_TOK)}", json.dumps(TALK)))
        sc = {"n": {"natural": {"natural": s, "weakest": "wording", "fix": "x"}, "gap_median_s": 1.7, "gap_max_s": 3.1},
              "fails": []}
        ids.append(rdb.insert("INSERT INTO voice_robot_calls(created_at, day, mode, persona, tts, state, scores, spec, "
                              "sarah_call_id) VALUES (datetime('now'), ?, 'local', 'game', 'piper', 'done', ?, '{}', ?)",
                              (ctx.now().date().isoformat(), json.dumps(sc), sid)))
    return rdb, ids


class _Judge:
    """A stand-in judge: real exchanges get `human`; a robot call its stored score + `shift`, and + `noise` more on
    the second scoring of the same call."""
    model = "fake-judge"

    def __init__(self, human=60, shift=0, stored=None, noise=0):
        self.human, self.shift, self.stored, self.noise, self.seen = human, shift, stored or {}, noise, []

    def __call__(self, user, purpose):
        self.seen.append((user, purpose))
        if purpose.split("#")[1].startswith("h-"):
            return json.dumps({"natural": self.human, "weakest": "wording", "fix": "Shorter."})
        tag = purpose.split("#r")[1]
        rid = int(tag.rstrip("b"))
        return json.dumps({"natural": self.stored[rid] + self.shift + (self.noise if tag.endswith("b") else 0),
                           "weakest": "timing", "fix": ""})


def test_the_calibration_line_passes_the_diag_allowlist_and_n_is_capped_there():
    from deploy.updater import core
    cmd = core.parse_request("leadbot voice.robot_natural --report --calibrate 20\n")[0]
    assert cmd.args == ["voice.robot_natural", "--report", "--calibrate", "20"]
    assert core.parse_request("leadbot voice.robot_natural --report\n")[0].args == ["voice.robot_natural", "--report"]
    for bad in ("--calibrate 21", "--calibrate 0", "--calibrate 5 --force", "--calibrate=999"):
        with pytest.raises(core.RequestRejected):
            core.parse_request(f"leadbot voice.robot_natural --report {bad}")


def test_calibration_judges_real_people_and_re_scores_recent_robot_calls_at_most_20_each(ctx):
    from leadbot.voice import human_reference as hr
    rdb, ids = _judged_robot_calls(ctx, [40 + i for i in range(25)])       # stamped with this prompt's version
    for i in ids:
        sc = json.loads(rdb.one("SELECT scores FROM voice_robot_calls WHERE id=?", (i,))["scores"])
        sc["n"]["natural"]["v"] = rn.JUDGE_VERSION
        rdb.execute("UPDATE voice_robot_calls SET scores=? WHERE id=?", (json.dumps(sc), i))
    j = _Judge(human=66, shift=4, stored={r: 40 + i for i, r in enumerate(ids)})
    res = rn.calibrate(ctx, 50, ask=j)                    # asked for 50: capped at 20 in code
    assert len(res["humans"]) == 20 and len(res["robots"]) == 20 and len(j.seen) == 40
    assert len({x["kind"] for x in res["humans"]}) == len(hr.KINDS)        # every kind of real exchange is in
    assert all(p.startswith("voice_robot_natural_cal#") for _, p in j.seen)
    # the judged exchange is never one of the prompt's own examples, and its speaker A is in Sarah's place
    for user, purpose in j.seen[:20]:
        ex = next(e for e in hr.exchanges() if e["id"] == purpose.split("#h-")[1])
        call = user.split("The call (Sarah and the person she rang):\n")[1]
        assert f"Sarah: {ex['lines'][0][1]}" in call
        assert hr.fmt(ex) not in user.split("The call (Sarah")[0]
    # the robot re-scores are the most recent judged calls, with the timing and examples the judge saw first time
    assert [x["call"] for x in res["robots"]] == sorted(ids, reverse=True)[:20]
    user, purpose = j.seen[20]
    assert purpose == f"voice_robot_natural_cal#r{ids[-1]}" and user == rn.prompt(TALK, {
        "natural": {"natural": 64, "weakest": "wording", "fix": "x", "v": rn.JUDGE_VERSION}, "gap_median_s": 1.7,
        "gap_max_s": 3.1}, seed=ids[-1])
    assert res["human"]["median"] == 66 and res["drift"]["median"] == 4 and res["drift_signed_mean"] == 4
    assert rn.last_calibration(rdb)["human"]["median"] == 66                # kept: --report prints it again free


def test_the_report_names_the_human_median_spread_and_drift(ctx):
    rdb, ids = _judged_robot_calls(ctx, [30, 50, 70])        # scored by an older prompt: each one scored twice now
    j = _Judge(human=58, shift=-6, noise=12, stored=dict(zip(ids, [30, 50, 70])))
    res = rn.calibrate(ctx, 6, ask=j)
    assert [p.rsplit("#", 1)[1] for _, p in j.seen[6:]] == [f"r{ids[2]}", f"r{ids[2]}b", f"r{ids[1]}", f"r{ids[1]}b",
                                                           f"r{ids[0]}", f"r{ids[0]}b"]
    text = rn.calibration_text(res)
    assert "real people (short real exchanges from human_reference.json, speaker A in Sarah's place; target 90-100):" \
           " median 58" in text
    assert "drift (the same call and prompt scored twice): |difference| median 12" in text
    assert "3 of 3 moved 10+ points; signed mean -12" in text
    assert "3 of 3 were first scored by an older prompt (each scored twice now): this prompt scores them -6" in text
    assert f"#{ids[2]} 70->64/76" in text
    assert "verdict: humans score LOW: the scale's top is out of reach; re-scores DRIFT: one score is noisy" in text
    assert "cost: $0.0000 for 0 judge calls" in text      # the fake judge writes no spend; the real one does
    assert rn.calibration_text(None).startswith("naturalness judge calibration: none run yet")


def test_one_calibration_per_judge_version_and_never_past_the_robot_budget(ctx, monkeypatch):
    _judged_robot_calls(ctx, [50])
    rn.calibrate(ctx, 2, ask=lambda u, p: '{"natural": 90}')
    again = []
    res = rn.calibrate(ctx, 2, ask=lambda u, p: again.append(p) or '{"natural": 1}')
    assert not again and "calibrated 0.0 h ago" in res["refused"] and res["last"]["human"]["median"] == 90
    monkeypatch.setattr(rn, "JUDGE_VERSION", "next")      # a changed judge may be calibrated again
    monkeypatch.setattr(lb, "usage", lambda *a, **k: {"llm_usd": 9.99, "llm_calls": 0})
    res = rn.calibrate(ctx, 20, ask=lambda u, p: again.append(p) or '{"natural": 1}')
    assert not again and "robot model budget" in res["refused"]


def test_a_failing_model_stops_the_run_after_three_errors(ctx):
    _judged_robot_calls(ctx, [50, 60])
    tries = []

    def broken(u, p):
        tries.append(p)
        raise RuntimeError("anthropic 529")
    res = rn.calibrate(ctx, 10, ask=broken)
    assert len(tries) == 3 and res["errors"] == 3 and res["human"] == {"n": 0}
    assert rn.calibrate(ctx, 1, ask=lambda u, p: '{"natural": 93}')["human"]["median"] == 93   # a failed run: no lock


def test_the_live_judge_and_the_calibration_use_the_same_system_line(ctx, monkeypatch):
    seen = []

    class Fake:
        def complete(self, system, user, **k):
            seen.append(system)
            return '{"natural": 50}'
    monkeypatch.setattr(lb, "_llm", lambda ctx, model=None: Fake())
    lb._natural(ctx, {}, 9, TALK, {})
    rn._asker(ctx, {})("x", "voice_robot_natural_cal#h-x")
    assert seen == [rn.SYSTEM, rn.SYSTEM]


def test_each_score_is_stamped_with_the_prompt_version_and_re_scores_prefer_that_version(ctx):
    rdb, rid = _robot_call(ctx)
    lb.score_row(ctx, rdb, rdb.one("SELECT * FROM voice_robot_calls WHERE id=?", (rid,)),
                 natural=lambda *a: {"natural": 58, "weakest": "timing", "fix": ""})
    stored = json.loads(rdb.one("SELECT scores FROM voice_robot_calls WHERE id=?", (rid,))["scores"])
    assert stored["n"]["natural"] == {"natural": 58, "weakest": "timing", "fix": "", "v": rn.JUDGE_VERSION}
    rdb, ids = _judged_robot_calls(ctx, [41, 42])                 # newer, but unstamped (before versions)
    got = rn.recent_judged(rdb, 2)
    assert [x["call"] for x in got] == [rid, ids[-1]] and got[0]["v"] == rn.JUDGE_VERSION
    asked = []
    res = rn.calibrate(ctx, 3, ask=lambda u, p: asked.append(p.rsplit("#", 1)[1]) or '{"natural": 50}')
    assert asked[3:] == [f"r{rid}", f"r{ids[-1]}", f"r{ids[-1]}b"]   # same version once, older twice: 3 = n
    assert "1 of 2 were first scored by an older prompt" in rn.calibration_text(res)


# ---------------------------------------------------------------- 5. SARAH-CALIBRATE: the coach line in plain words
NAT = {"n": 34, "median": 42, "areas": [["listening", 12], ["timing", 2], ["warmth", 1]],
       "fixes": [["answer what the caller said before pitching", 2]]}


def test_the_coach_line_names_the_gap_to_real_people_on_the_same_judge_for_the_top_two_areas():
    line = rn.coach_line(NAT, {"sent_median": 9.8, "over10_pct": 50, "gap_median_s": 1.51}, {"human": {"median": 93}})
    assert line.startswith("Naturalness: median 42/100 vs a skilled human caller (goal 100, 34 calls judged; real "
                           "people score 93 on this judge). What keeps her 51 points below real people: ")
    assert ("1) listening (12 calls): real people answer what was just said and ask again when they miss something; "
            "she answers what she thought she heard or goes back to her script. 2) timing (2 calls): real people come "
            "in about a second after the other stops and stop when talked over; she comes in late or talks over them "
            "(she replies 1.51 s after they stop; their pauses are 1.24 s).") in line
    assert "warmth" not in line                                            # the top 2 areas only
    assert "Robots' top fix: 'answer what the caller said before pitching'." in line
    # the sentence gap the two areas didn't name is still there (her median is under LOW)
    assert line.endswith("Also vs real people on the phone: her sentences 9.8 words vs humans 5 (median), 50% of "
                         "hers over 10 words vs humans 25%.")


def test_level_with_real_people_names_no_gap_and_every_area_has_plain_words():
    assert rn.coach_line({**NAT, "median": 94}, {}, {"human": {"median": 93}}).endswith("she is level with real people")
    assert set(rn.HUMAN_DOES) == set(rn.AREAS)
    for people, her in rn.HUMAN_DOES.values():
        assert not rn._HUMAN_CLAIM.search(people + " " + her)              # plain advice, never 'act human'


def test_the_daily_coach_uses_the_stored_calibration(ctx):
    from datetime import timedelta
    day = (ctx.now().date() - timedelta(days=1)).isoformat()
    _scored(ctx, [({"natural": 40, "weakest": "listening", "fix": "Answer what they asked."}, "no_thanks"),
                  ({"natural": 44, "weakest": "listening", "fix": "Answer what they asked."}, "no_thanks")], day)
    lb.robot_db(ctx).kv_set(rn.CAL_KEY, json.dumps({"human": {"median": 91}, "version": rn.JUDGE_VERSION}))
    line = [x for x in lb.coach(ctx)["lines"] if x.startswith("Naturalness")][0]
    assert "real people score 91 on this judge). What keeps her 49 points below real people: 1) listening (2 calls)" \
           in line


# ---------------------------------------------------------------- 6. SARAH-CALIBRATE: the judge sees the call as the
# caller had it (its biggest blind spot: it read only Sarah's transcript, where the caller's words are what she heard)
HEARD = [{"who": "ai", "text": "Hi, it's Sarah from ConstFix, who looks after your contractors there?"},
         {"who": "them", "text": "either. Sorry."},                   # robot call #285: what her hearing made of it
         {"who": "ai", "text": "Sorry, I didn't quite catch that, what was that?"},
         {"who": "them", "text": "We'll step."},                      # never said: line noise
         {"who": "ai", "text": "Got it, thanks. Would you be open to adding us to your contractor list?"}]
LINE = {"events": [{"who": "robot", "t": 0.6, "end": 1.4, "text": "Hello?"},
                   {"who": "sarah", "t": 2.5, "end": 9.6, "text": "Hi, it's Sarah from Const Fix."},
                   {"who": "robot", "t": 10.2, "end": 12.9, "text": "Hello? Sorry, who's that?"},
                   {"who": "sarah", "t": 13.4, "end": 16.2, "text": "Yes please, milk no sugar."},   # a background voice
                   {"who": "robot", "t": 3.0, "end": 4.4, "text": "Hello?  Hello?"}]}


def test_the_judge_gets_what_the_caller_actually_said_next_to_what_she_heard():
    said = rn.caller_said(LINE)
    assert said == ["Hello?", "Hello? Hello?", "Hello? Sorry, who's that?"]      # the robot's own lines, in order
    p = rn.prompt(HEARD, {"caller_said": said}, seed=285)
    block = p.split("What the caller actually said, in order (the robot caller's own words).")[1]
    assert "Them: We'll step." in p and "- Hello? Sorry, who's that?" in block and "milk" not in p
    assert "The 'Them' lines above are what Sarah HEARD" in block and "is not listening" in block
    assert p.index("Them: We'll step.") < p.index("What the caller actually said") < p.index("Reply ONLY with JSON")
    assert "What the caller actually said" not in rn.prompt(HEARD, {}, seed=285)      # no robot record: as before
    # the AI honesty clause is untouched
    assert "never lower the score for it" in p and "never treat hiding it as more natural" in p


def test_the_judge_is_told_what_she_misheard_missed_and_how_long_she_talked_unbroken():
    t = rn.timing_words({"gap_median_s": 1.1, "gap_max_s": 1.9, "phantom_turns": 10, "phantom_answered": 7,
                         "robot_lines_unheard": 5, "sarah_audio_s_max": 16.3})
    assert "she took noise for words 10 times and answered 7 of them" in t
    assert "5 of the caller's lines she never heard" in t and "her longest stretch without a pause 16.3 s" in t
    assert "replies to noise" not in t


def test_a_scored_robot_call_sends_the_callers_real_lines_to_the_judge_but_does_not_store_them(ctx, monkeypatch):
    rdb, rid = _robot_call(ctx, transcript=HEARD)
    rdb.execute("UPDATE voice_robot_calls SET line=? WHERE id=?", (json.dumps({**LINE, "ended_s": 30}), rid))
    sent = []

    class Fake:
        def complete(self, system, user, **k):
            sent.append(user)
            return '{"natural": 30, "weakest": "listening", "fix": "Ask again when what she heard makes no sense."}'
    monkeypatch.setattr(lb, "_llm", lambda ctx, model=None: Fake())
    res = lb.score_row(ctx, rdb, rdb.one("SELECT * FROM voice_robot_calls WHERE id=?", (rid,)))
    assert "- Hello? Sorry, who's that?" in sent[0] and "Them: We'll step." in sent[0]
    assert res["n"]["natural"]["natural"] == 30 and "caller_said" not in res["n"]
    stored = json.loads(rdb.one("SELECT scores FROM voice_robot_calls WHERE id=?", (rid,))["scores"])
    assert "caller_said" not in stored["n"]
    # the calibration's re-score sees the same view
    got = [x for x in rn.recent_judged(rdb, 5) if x["call"] == rid][0]
    assert rn.prompt(got["transcript"], got["n"], seed=rid) == sent[0]


# ---------------------------------------------------------------- 7. Teacher's #13: garbled lines - asking once is right
def test_the_judge_knows_caller_lines_are_speech_to_text_asking_once_is_right_pretending_is_the_fault():
    for p in (rn.prompt(HEARD, {}, seed=285), rn.prompt(HEARD, {"caller_said": rn.caller_said(LINE)}, seed=285)):
        assert "The 'Them' lines are speech-to-text of a phone line" in p
        assert "asking once ('Sorry, what was that?') is what a real person does: that is good listening, never a " \
               "fault" in p
        assert "The fault is pretending to understand - answering garbled words as if they made sense" in p
        assert "asking the same thing again and again" in p
        assert p.index("speech-to-text") < p.index("The call (Sarah and the person she rang)")
    block = rn.prompt(HEARD, {"caller_said": rn.caller_said(LINE)}, seed=285).split("What the caller actually said")[1]
    assert "answering words they never said as if they made sense" in block
    assert "asking once when what she heard made no sense is right" in block
    assert rn.JUDGE_VERSION not in ("teach-1", "cal-4")   # a changed prompt is a new version (calibrated anew)


# ---------------------------------------------------------------- 8. SARAH-CALIBRATE lesson 2: the scale is anchored
# 0sarahcalibrate-cal1 (release 0043, prompt cal-4): 18 short real exchanges scored median 58 (range 22-72) - marked
# down for 'restate and lead back to the business', 'acknowledge before moving on'; same call twice: median 0 apart.
def test_the_scale_is_anchored_on_the_real_exchanges_with_fixed_points_off():
    from leadbot.voice import human_reference as hr
    p = rn.prompt(TALK, {}, seed=212)
    assert "The real exchanges above each score 95: talk like them (short plain lines that react to what was just " \
           "said) scores 90-100, however short, plain or unpolished, and whether or not it sells anything." in p
    assert "Start at 95 and take points off ONLY for faults you can point to" in p
    for rule in ("- pretending to understand, or answering something nobody said: -15 each",
                 "- passing over a question or what they just told her: -10 each",
                 "- saying the same line again: -10 each", "- a monologue, a list, or a turn over 30 words: -8 each",
                 "- stock salesy or scripted wording: -5 each", "- no reaction to their mood or small talk: -5 each",
                 "- no goodbye, or a long one: -5"):
        assert rule in p
    # what the old judge marked real people down for is named as never a fault
    assert "so they are NEVER faults: one-word turns, 'Okay', asking again once, not restating what was said, not " \
           "steering back to the business, plain or flat wording, short goodbyes" in p
    assert "A call too short to show a fault scores what is there: no fault seen = 90 or more." in p
    assert "strict" not in p and "strict" not in rn.SYSTEM
    # the anchor sits between the real exchanges and the call, and still only those 3 exchanges are shown
    assert p.index("HOW REAL PEOPLE TALK") < p.index("THE SCALE") < p.index("The call (Sarah and the person")
    assert sum(1 for e in hr.exchanges() if hr.fmt(e) in p) == 3
    assert "never lower the score for it" in p and "never treat hiding it as more natural" in p


@pytest.mark.parametrize("text, want", [
    ('{"natural": 62, "weakest": "listening", "fix": "Acknowledge what they said before moving on, e.g. \'Oh, just one',
     {"natural": 62, "weakest": "listening", "fix": ""}),                # cut off mid-fix: the score is kept
    ('```json\n{"natural": 88, "weakest": "tim', {"natural": 88, "weakest": "other", "fix": ""}),
    ('I would say "natural": 50 here', None),                            # prose, not an answer
    ('{"weakest": "timing", "fix": "x', None),                           # no score: no guess
])
def test_a_cut_off_answer_keeps_its_score(text, want):
    assert rn.parse(text) == want


def test_the_new_scale_is_a_new_judge_version_so_it_can_be_calibrated_again(ctx):
    rdb = lb.robot_db(ctx)
    rdb.kv_set(rn.CAL_KEY, json.dumps({"at": "2099-01-01T00:00:00+00:00", "version": "cal-4", "human": {"n": 18,
                                                                                                      "median": 58}}))
    asked = []
    res = rn.calibrate(ctx, 1, ask=lambda u, p: asked.append(p) or '{"natural": 95}')
    assert asked and res["version"] == rn.JUDGE_VERSION != "cal-4" and res["human"]["median"] == 95


# ---------------------------------------------------------------- 9. Ray's own test calls on the same judge (the lead)
RAY = [{"who": "ai", "text": "Hi, it's Sarah from ConstFix, have you got two minutes?"},
       {"who": "them", "text": "Yeah, go on."},
       {"who": "ai", "text": "We do repairs for block managers in London. Who sorts your contractors?"},
       {"who": "them", "text": "That's me. Send me an email."},
       {"who": "ai", "text": "Okay, will do. Thanks, bye."}]


def _test_call(ctx, transcript=RAY, test=1, token=None, state="done", metrics=None):
    from leadbot.voice import calls
    calls.ensure(ctx.db)
    return ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at, transcript, "
                         "metrics, outcome) VALUES (1, ?, 'sip', ?, ?, '2026-12-17 21:00:00', ?, ?, 'talked')",
                         (token or f"t-{next(_TOK)}", test, state, json.dumps(transcript),
                          json.dumps(metrics or {"media_to_first_audio_ms": 1900, "reply_gaps_s": [1.2, 2.8, 1.6]})))


def test_the_score_test_calls_line_passes_the_allowlist_capped_at_10():
    from deploy.updater import core
    assert core.parse_request("leadbot voice.robot_natural --report --score-test-calls 10\n")[0].args == [
        "voice.robot_natural", "--report", "--score-test-calls", "10"]
    for bad in ("11", "0"):
        with pytest.raises(core.RequestRejected):
            core.parse_request(f"leadbot voice.robot_natural --report --score-test-calls {bad}")


def test_rays_test_calls_are_judged_newest_first_once_per_judge_version_read_only(ctx, monkeypatch):
    ids = [_test_call(ctx) for _ in range(12)]
    _test_call(ctx, test=0)                                          # not a test call
    _test_call(ctx, token="rb-x1")                                   # a robot call: never
    _test_call(ctx, transcript=RAY[:1])                              # nobody answered: nothing to judge
    _test_call(ctx, state="in_call")
    before = [tuple(r) for r in ctx.db.all("SELECT * FROM voice_calls ORDER BY id")]
    seen = []

    def ask(user, purpose):
        seen.append((user, purpose))
        return '{"natural": 71, "weakest": "wording", "fix": "Shorter sentences."}'
    res = rn.score_test_calls(ctx, 50, ask=ask)                      # asked for 50: capped at 10 in code
    assert [p for _, p in seen] == [f"voice_robot_natural_test#c{i}" for i in sorted(ids, reverse=True)[:10]]
    user = seen[0][0]
    assert "Sarah: We do repairs for block managers in London." in user and "Them: That's me." in user
    assert "first words 1.9 s after pick-up" in user and "reply gap median 1.6 s, longest 2.8 s" in user
    assert "What the caller actually said" not in user                # a real call has no robot record
    assert "The 'Them' lines are speech-to-text" in user and "never lower the score for it" in user
    assert res["waiting"] == 2 and len(res["new"]) == 10
    stored = rn.test_scores(lb.robot_db(ctx))[rn.JUDGE_VERSION]
    assert stored[str(ids[-1])] == {"natural": 71, "weakest": "wording", "fix": "Shorter sentences.",
                                    "v": rn.JUDGE_VERSION, "at": "2026-12-17 21:00", "said_twice": 0}
    assert [tuple(r) for r in ctx.db.all("SELECT * FROM voice_calls ORDER BY id")] == before     # read-only
    seen.clear()
    rn.score_test_calls(ctx, 10, ask=ask)                            # only the 2 left; nothing judged twice
    assert [p for _, p in seen] == [f"voice_robot_natural_test#c{i}" for i in sorted(ids)[:2][::-1]]
    seen.clear()
    assert rn.score_test_calls(ctx, 10, ask=ask)["new"] == [] and not seen
    monkeypatch.setattr(rn, "JUDGE_VERSION", "next")                 # a new judge scores them again
    assert len(rn.score_test_calls(ctx, 3, ask=ask)["new"]) == 3


def test_the_report_prints_each_calls_score_and_top_fault_and_the_median(ctx, monkeypatch):
    a, b = _test_call(ctx), _test_call(ctx)
    scores = iter(['{"natural": 64, "weakest": "listening", "fix": "Answer what Ray asked before pitching."}',
                   '{"natural": 80, "weakest": "timing", "fix": "Reply a bit sooner."}'])
    res = rn.score_test_calls(ctx, 10, ask=lambda u, p: next(scores))
    rdb = lb.robot_db(ctx)
    text = rn.test_calls_text(res, rdb)
    assert f"  #{b} 2026-12-17 21:00: 64/100  (new); top fault: listening (missed what they said) - Answer what " \
           "[name] asked before pitching." in text                 # SARAH-CALIBRATE 7: no names stored
    assert f"  #{a} 2026-12-17 21:00: 80/100  (new); top fault: timing (gaps, talking over)" in text
    assert "real-phone naturalness: median 72, " in text and "(2 scored)" in text
    assert "robot calls on the same judge: none scored by this prompt version yet" in text
    assert "cost: $0.0000 for 2 judged now" in text
    monkeypatch.setattr(lb, "usage", lambda *a, **k: {"llm_usd": 9.999, "llm_calls": 0})
    _test_call(ctx)
    res = rn.score_test_calls(ctx, 10, ask=lambda u, p: 1 / 0)
    assert "robot model budget" in res["refused"] and res["new"] == []


# ---------------------------------------------------------------- 10. calibrate-7: Ray's test calls score themselves
# and no firm, client or person name is ever stored in a fault
CALL19 = [{"who": "ai", "text": "Who do you use for repairs at the moment?"}, {"who": "them", "text": "Urang."},
          {"who": "ai", "text": "Sorry, what was that name again?"}, {"who": "them", "text": "oakfield."},
          {"who": "ai", "text": "Okay. The team will confirm that for you."}, {"who": "them", "text": "Speaking."}]


@pytest.mark.parametrize("fix, want", [
    ("After 'Urang' was repeated, ask once more or confirm it back.",          # Ray's #19 (an excluded client)
     "After '[name]' was repeated, ask once more or confirm it back."),
    ("Vary the clarifying question instead of rephrasing the same 'did you say ReactiQ' ask.",       # Ray's #13
     "Vary the clarifying question instead of rephrasing the same 'did you say [name]' ask."),
    ("after 'oakfield.' she should acknowledge the name before pitching again",          # robot fix, lower case
     "after '[name].' she should acknowledge the name before pitching again"),
    ("Mention that we work with Crabtree and Rendall less.", "Mention that we work with [name] and [name] less."),
    ("Answer what Ray asked before pitching.", "Answer what [name] asked before pitching."),
    ("Acknowledge Kestrel by name.", "Acknowledge [name] by name."),                       # the firm on the call
    ("Urang came up twice: confirm it back.", "[name] came up twice: confirm it back."),
    ("Read back john.smith@kestrel.co.uk once, then give sales@constfix.co.uk.",       # a person's address: masked
     "Read back [email] once, then give sales@constfix.co.uk."),
])
def test_names_are_stripped_from_a_fault_before_it_is_stored(fix, want):
    assert rn.clean_fault(fix, CALL19, names=["Kestrel Lettings Ltd"]) == want


@pytest.mark.parametrize("fix", [
    "Say 'Okay' and answer in under ten words.", "Ask again when she mishears instead of guessing.",
    "Stop repeating the email line verbatim; answer their 'why should I email you?' and address what they said.",
    "Reply to 'Excuse me?' with a short plain line, such as 'Sorry, I'm Sarah from ConstFix, an AI assistant'.",
    "Answer their 'what's the benefit' question directly in one short line before asking anything else."])
def test_ordinary_fixes_keep_their_words(fix):
    assert rn.clean_fault(fix, CALL19) == fix


def _ray_call(ctx, transcript=CALL19, line="test", test=1, token=None, company="Kestrel Lettings Ltd"):
    from leadbot.voice import calls
    calls.ensure(ctx.db)
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, consent_source, line, test, state, imported_at) "
                        "VALUES (?, ?, 'test', ?, ?, 'ok', datetime('now'))", (f"+4470000{next(_TOK):05d}", company,
                                                                                 line, test))
    return ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at, transcript, "
                         "metrics, outcome) VALUES (?, ?, 'sip', ?, 'done', '2026-12-18 09:00:00', ?, ?, 'talked')",
                         (cid, token or f"t-{next(_TOK)}", test, json.dumps(transcript),
                          json.dumps({"media_to_first_audio_ms": 1500, "reply_gaps_s": [1.1, 2.0]})))


def test_a_call_to_rays_test_phone_scores_itself_once_with_no_names_stored(ctx):
    rid = _ray_call(ctx)
    before = [tuple(r) for r in ctx.db.all("SELECT * FROM voice_calls ORDER BY id")]
    seen = []

    def ask(user, purpose):
        seen.append(purpose)
        return '{"natural": 44, "weakest": "listening", "fix": "Confirm \'Urang\' back to Kestrel once."}'
    got = rn.after_call(ctx, rid, ask=ask)
    assert seen == [f"voice_robot_natural_test#c{rid}"]
    assert got == {"natural": 44, "weakest": "listening", "fix": "Confirm '[name]' back to [name] once.",
                   "v": rn.JUDGE_VERSION, "at": "2026-12-18 09:00", "said_twice": 0}
    raw = lb.robot_db(ctx).kv_get(rn.TEST_KEY)
    assert "Urang" not in raw and "Kestrel" not in raw and json.loads(raw)[rn.JUDGE_VERSION][str(rid)] == got
    assert rn.after_call(ctx, rid, ask=ask) == got and len(seen) == 1           # once per judge version
    assert [tuple(r) for r in ctx.db.all("SELECT * FROM voice_calls ORDER BY id")] == before   # read-only


def test_only_rays_test_phone_never_firms_or_robots_and_the_switch_and_cap_hold(ctx, monkeypatch):
    def boom(u, p):
        raise AssertionError("judge not expected")
    assert rn.after_call(ctx, _ray_call(ctx, line="landline", test=0), ask=boom) is None        # a firm's call
    assert rn.after_call(ctx, _ray_call(ctx, line="landline"), ask=boom) is None    # a test row that isn't Ray's
    assert rn.after_call(ctx, _ray_call(ctx, token="rb-77"), ask=boom) is None                  # a robot call
    assert rn.after_call(ctx, _ray_call(ctx, transcript=CALL19[:1]), ask=boom) is None          # nobody talked
    rid = _ray_call(ctx)
    live = ctx.limits

    class Off:
        def get(self, *k, default=None):
            return False if k[-1] == "score_test_calls" else live.get(*k, default=default)
    monkeypatch.setattr(ctx, "limits", Off(), raising=False)
    assert rn.after_call(ctx, rid, ask=boom) is None                                           # switched off
    monkeypatch.setattr(ctx, "limits", live, raising=False)
    ctx.db.execute("INSERT INTO spend(provider, units, cost_usd, note) VALUES ('llm_robot', 1, 0.999, ?)",
                   (f"{rn.TEST_PURPOSE}#c1",))
    assert rn.after_call(ctx, rid, ask=boom) is None                                           # its $1 a day is used
    import yaml
    v = yaml.safe_load(open("config/limits.yaml"))["voice"]
    assert v["score_test_calls"] is True and v["score_test_calls_usd_per_day"] == 1


def test_older_stored_faults_lose_their_names_and_the_robots_fixes_are_cleaned_too(ctx):
    rdb = lb.robot_db(ctx)
    rdb.kv_set(rn.TEST_KEY, json.dumps({"cal-6": {"19": {"natural": 62, "weakest": "listening", "v": "cal-6",
                                                         "fix": "After 'Urang' was repeated, ask once more."}}}))
    assert rn.test_scores(rdb)["cal-6"]["19"]["fix"] == "After '[name]' was repeated, ask once more."
    rn.score_test_calls(ctx, 1, ask=lambda u, p: '{"natural": 50}')
    assert "Urang" not in rdb.kv_get(rn.TEST_KEY)                                # rewritten cleaned
    rrdb, rid = _robot_call(ctx, transcript=CALL19)
    res = lb.score_row(ctx, rrdb, rrdb.one("SELECT * FROM voice_robot_calls WHERE id=?", (rid,)),
                       natural=lambda *a: {"natural": 30, "weakest": "listening", "fix": "Say 'oakfield' back."})
    assert res["n"]["natural"]["fix"] == "Say '[name]' back."


def test_the_report_gives_the_board_the_median_of_the_newest_ten(ctx):
    calls = {str(i): {"natural": i * 5, "weakest": "timing", "fix": "", "v": rn.JUDGE_VERSION, "at": ""}
             for i in range(1, 13)}                                               # #1..#12: the newest 10 = #3..#12
    assert rn.board_numbers(calls) == {"ray_natural": 37.5, "ray_calls": 10, "ids": list(range(12, 2, -1))}
    text = rn.test_calls_text({"version": rn.JUDGE_VERSION, "calls": calls})
    assert "board: ray_natural=37.5 ray_calls=10 (median of the newest 10 scored test calls: #12, #11," in text


def test_the_agent_scores_rays_test_call_after_the_call_closes_in_the_background(monkeypatch):
    import inspect

    from leadbot.voice import agent
    cls = next(c for c in vars(agent).values() if inspect.isclass(c) and hasattr(c, "judge_test_call"))
    src = inspect.getsource(cls.closed)
    assert src.index("self.session.add_metrics(extra)") < src.index("self.judge_test_call()")
    started = []
    monkeypatch.setattr(rn, "after_call_async", lambda ctx, cid: started.append(cid))

    class S:
        ctx, call_id = object(), 23

        def __init__(self, ray):
            self.ray = ray

        def ray_test_phone(self):
            return self.ray

    class B:
        pass
    b = B()
    b.session = S(True)
    cls.judge_test_call(b)
    b.session = S(False)
    cls.judge_test_call(b)
    assert started == [23]


def test_the_background_judge_never_raises_and_needs_a_model(ctx):
    rid = _ray_call(ctx)
    assert rn.after_call_async(ctx, rid) is None                 # no model key (tests): no thread, nothing judged
    t = rn.after_call_async(ctx, rid, ask=lambda u, p: 1 / 0)
    t.join(5)
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='voice_error' AND data LIKE '%natural%'", (), 0) == 1
    t = rn.after_call_async(ctx, rid, ask=lambda u, p: '{"natural": 66, "weakest": "timing", "fix": ""}')
    t.join(5)
    assert rn.test_scores(lb.robot_db(ctx))[rn.JUDGE_VERSION][str(rid)]["natural"] == 66


# ---------------------------------------------------------------- 11. calibrate-8: said twice, word for word
EMAIL = "You can email us at sales@constfix.co.uk, and if you'd rather we didn't call again, just say."
CALL22 = [{"who": "ai", "text": "Hi, it's Sarah from ConstFix, have you got two minutes?"},
          {"who": "them", "text": "Why should I email you?"},
          {"who": "ai", "text": EMAIL},
          {"who": "them", "text": "That's not what I asked."},
          {"who": "ai", "text": "[softly] Sorry. " + EMAIL + " Thanks, bye."},      # v4 tag, then the same line
          {"who": "them", "text": "You said that already."},
          {"who": "ai", "text": "you can email us at Sales@ConstFix.co.uk, and if you'd rather we didn't call "
                                "again, just say!"},                                # case and end mark differ only
          {"who": "ai", "text": "Okay, thanks. Okay, thanks. Is Kestrel Lettings still on your list? Is Kestrel "
                                "Lettings still on your list?"}]


def test_said_twice_counts_every_verbatim_repeat_of_a_five_word_sentence_in_the_call():
    st = rn.said_twice(CALL22, names=["Kestrel Lettings Ltd"])
    assert st["count"] == 3                       # the email line 3 times (+2), the firm question twice (+1)
    assert st["top"][0] == (EMAIL[:80], 3)                                   # (kept short)
    assert st["top"][1] == ("Is [name] [name] still on your list?", 2)       # no firm name kept
    assert "Okay, thanks" not in str(st["top"])                               # under 5 words: never counted
    assert rn.said_twice(TALK)["count"] == 0 and rn.said_twice([])["count"] == 0


def test_robot_calls_store_it_and_the_summary_names_it(ctx):
    rdb, rid = _robot_call(ctx, transcript=CALL22)
    res = lb.score_row(ctx, rdb, rdb.one("SELECT * FROM voice_robot_calls WHERE id=?", (rid,)), natural=False)
    assert res["n"]["said_twice"] == 3 and res["n"]["said_twice_top"][0][1] == 3
    rdb2, rid2 = _robot_call(ctx)
    lb.score_row(ctx, rdb2, rdb2.one("SELECT * FROM voice_robot_calls WHERE id=?", (rid2,)), natural=False)
    rdb.execute("UPDATE voice_robot_calls SET state='done'")
    day = ctx.now().date().isoformat()
    s = lb.summary(ctx, day)
    assert s["said_twice"]["calls"] == 2 and s["said_twice"]["with"] == 1 and s["said_twice"]["repeats"] == 3
    text = lb.summary_text(ctx, day)
    assert (f"said twice word for word (a sentence of 5+ words, same call): 1 of 2 calls, 3 repeats; worst: #{rid} x3 "
            f"'{EMAIL[:60]}'") in text


def test_rays_calls_show_it_per_call_in_the_report(ctx):
    rid = _ray_call(ctx, transcript=CALL22)
    rn.after_call(ctx, rid, ask=lambda u, p: '{"natural": 12, "weakest": "repetition", "fix": "Say it once."}')
    calls = rn.test_scores(lb.robot_db(ctx))[rn.JUDGE_VERSION]
    assert calls[str(rid)]["said_twice"] == 3
    text = rn.test_calls_text({"version": rn.JUDGE_VERSION, "calls": calls}, lb.robot_db(ctx))
    assert f"#{rid} 2026-12-18 09:00: 12/100; top fault: repeating herself - Say it once.; said twice word for " \
           "word: 3" in text
    assert "Ray's calls with a sentence said twice word for word: 1 of 1 (3 repeats)" in text
