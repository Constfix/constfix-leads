"""SARAH-CALIBRATE 9 (the lead, 18 Dec: sales 0/13 on robot calls #360+): are the sales-game robots winnable? Three
model-perfect calls, written against the game personas' own scripts, played to the real persona prompt and state rules.
Fake model here; the real run is capped at $0.10."""
import json
import random

import pytest

from leadbot.voice import loopback as lb, robot_fair as rf, robot_knowledge as rk, robot_personas as rp, script


def test_the_perfect_calls_say_only_what_sarah_may_say_in_short_turns():
    for p in rf.PERFECT:
        for _, sarah in p["lines"]:
            assert script.check_reply(sarah, facts=True) == (sarah, None) or \
                script.check_reply(sarah, facts=True)[1] is None, sarah        # her own guard passes it as it is
            assert len(sarah.split()) <= 20 and sarah.count("?") <= 1, sarah   # short, one question at most
        assert p["lines"][0][1] == script.APPROVED_OPENINGS["approved"]          # Ray's approved opening
        last = p["lines"][-1][1]
        assert last.startswith("What's the best ") and "email" in last and last.count("?") == 1   # one clear ask
    numbers = [s for p in rf.PERFECT for _, s in p["lines"] if "list of firms" in s]
    assert numbers == [script.NUMBER_SOURCE]                                     # the approved number answer


def test_the_persona_side_is_its_own_script_and_never_agrees():
    for p in rf.PERFECT:
        s = rk.sample(p["firm_type"], seed=p["seed"])
        own = set(s["questions"]) | set(s["objections"])
        worry = rf.card_for(p)["worries"][0].lower()
        for them, _ in p["lines"]:
            short_line = len(them.split()) <= 4
            words = [w for w in worry.replace(",", "").split() if len(w) > 4]
            slip = sum(1 for w in words if w in them.lower()) >= 3                # its hidden worry, in its words
            assert them in own or short_line or slip, them
            assert not any(x in them.lower() for x in ("@", " dot co", "send it", "sounds good", "go ahead",
                                                       "add you to")), them      # the decision is the model's
        assert any(q in own for q, _ in p["lines"])


def test_each_call_is_played_to_the_live_game_persona_with_the_middle_start():
    p = rf.PERFECT[2]
    card = rf.card_for(p)
    assert card["openness"] == 40 and card["rk"]["firm_type"] == p["firm_type"]
    assert card["worries"] == [c["concern"] for c in rk.sample(p["firm_type"], seed=p["seed"])["concerns"]]
    seen = []

    def complete(system, user):
        seen.append((system, user))
        op = 40 + 6 * len(seen)
        return json.dumps({"say": "Yeah, it's office at example dot co dot uk." if len(seen) == len(p["lines"]) else
                           "Okay.", "openness": op, "concerns_addressed": ["1"] if len(seen) > 3 else [],
                           "decision": "give_email" if len(seen) == len(p["lines"]) else "continue",
                           "likeability": 7})
    r = rf.play(p, complete)
    assert seen[0][0] == rp.rk_system(card, seed=f"fair:{p['seed']}")
    assert "You: How did you get my mobile number?\nSarah: You're on the list of firms ConstFix calls" in seen[1][1]
    assert r["verdict"]["converted"] and r["verdict"]["concern_rate"] == 1.0 and r["path"][-1] == 40 + 6 * 7
    # a refusal ends the call there
    r = rf.play(p, lambda s, u: json.dumps({"say": "No thanks.", "openness": 10, "decision": "refuse"}))
    assert not r["verdict"]["converted"] and len(r["path"]) == 1


def test_a_run_reports_won_or_lost_keeps_to_its_cap_and_runs_once_per_version(ctx, monkeypatch):
    def complete(system, user):
        n = user.count("Sarah: ")
        return json.dumps({"say": "Okay.", "openness": min(100, 40 + 8 * n), "decision": "give_email" if n >= 7 else
                           "continue", "likeability": 6})
    res = rf.run(ctx, complete=complete, judge=lambda u: '{"flags": [], "hard_asked": 2, "hard_answered": 2}')
    assert res["played"] == 3 and res["won"] == 2                     # the care home call has 6 turns only
    t = rf.text(res)
    assert "housing_association (fair-1): WON - decision give_email, openness 40 -> 48 -> 56" in t
    assert "care_home (fair-2): LOST - decision continue" in t and "rmc_rtm_director (fair-3): WON" in t
    assert "perfect calls won: 2 of 3 - the game is winnable; the gap is Sarah's" in t
    again = rf.run(ctx, complete=lambda s, u: 1 / 0, judge=lambda u: 1 / 0)
    assert "once per 12 h per version" in again["refused"] and again["last"]["won"] == 2
    monkeypatch.setattr(rf, "FAIR_VERSION", "fair-x")
    monkeypatch.setattr(lb, "usage", lambda *a, **k: {"llm_usd": 9.95, "llm_calls": 0})
    assert "budget" in rf.run(ctx, complete=complete, judge=lambda u: "{}")["refused"]


def test_the_real_model_stops_before_the_cap(ctx, monkeypatch):
    calls = []

    class Fake:
        model = "fake"

        def complete(self, system, user, **k):
            calls.append(k["purpose"])
            ctx.db.execute("INSERT INTO spend(provider, units, cost_usd, note) VALUES ('llm_robot', 1, 0.03, ?)",
                           (k["purpose"],))
            return '{"say": "Okay.", "openness": 50, "decision": "continue"}'
    monkeypatch.setattr(lb, "_llm", lambda ctx, model=None: Fake())
    res = rf.run(ctx)
    assert len(calls) == 3 and all(p.startswith("voice_robot_fair#") for p in calls)     # 3 x $0.03, then stop
    assert res["cost_usd"] <= rf.FAIR_USD and any(x.get("error") == "cap" for x in res["calls"])


def test_the_line_passes_the_diag_allowlist():
    from deploy.updater import core
    assert core.parse_request("leadbot voice.robot_fair --report --run\n")[0].args == ["voice.robot_fair", "--report",
                                                                                      "--run"]
    with pytest.raises(core.RequestRejected):
        core.parse_request("leadbot voice.robot_fair --report --run --force")
