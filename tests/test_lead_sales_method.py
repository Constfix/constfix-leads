"""LEAD 18 Dec: the pushback method from the Sales plugin + Gong, behind voice.sales_method (robot)."""
import re

from leadbot.voice import answer_bank, script


def test_the_method_keeps_rays_rules():
    m = answer_bank.SALES_METHOD
    assert not re.search(r"£|pound|Ray\b|@", m) and not re.search(r"\d", m.replace("90,000+", ""))                       # no prices, times, numbers, names, emails
    assert not re.search(r"(?i)\b(?:tuesday|thursday|tomorrow|this week|book|appointment|meeting)\b", m)
    assert not re.search(r"(?i)never call (?:you )?again|won't call again", m)   # the opt-out covers that
    assert "never knock them" in m and "never push after a second no" in m


def test_the_method_claims_no_human_life_and_leaves_the_ai_rules_alone():
    m = answer_bank.SALES_METHOD
    assert not script.LIFE_CLAIM.search(m)
    assert script.wording_approved()


def test_in_her_prompt_on_robot_calls_and_rays_phone_only(ctx, monkeypatch):
    from tests.test_sarahobjections import PITCHED, _session
    from leadbot.voice import session as session_mod
    block = answer_bank.SALES_METHOD
    s = _session(ctx, "x", history=PITCHED)
    assert block in s._system() and script.RAY_PROMPT in s._system()
    assert block not in _session(ctx, "x", history=PITCHED, robot=False)._system()   # a firm: not yet (Ray's call)
    real = session_mod._vlimit
    monkeypatch.setattr(session_mod, "_vlimit",
                        lambda c, k, default: False if k == "sales_method" else real(c, k, default))
    assert block not in _session(ctx, "x", history=PITCHED)._system()


def test_no_fake_familiarity_and_no_bad_time_opener():
    m = answer_bank.SALES_METHOD
    assert "Never fake familiarity" in m and "bad time" not in m


def test_the_winners_tactics_stay_inside_rays_rules():
    m = answer_bank.SALES_METHOD
    assert "earn the next minute" in m and "check interest" in m and "try us on that one job" in m
    assert not re.search(r"(?i)calendar|audit|free |discount|hours?\b|within|guarantee", m)   # no booking, no time
    assert "Never promise a time, a price or a booking" in m                                  # promise, no offers


def test_their_email_first_and_ours_spelled_in_full():
    m = answer_bank.SALES_METHOD
    assert "Their email beats ours" in m and "C, O, N, S, T, F, I, X" in m
    assert script.short_list("sales at ConstFix, that's C, O, N, S, T, F, I, X, dot co dot uk.").count(",") >= 8


def test_repair_skills_are_in_her_prompt_on_robot_calls_only(ctx):
    from tests.test_sarahobjections import PITCHED, _session
    r = answer_bank.REPAIR_SKILLS
    assert "stop and let them finish" in r and "Never repeat what you were saying" in r
    assert not re.search(r"\d|£|@|Ray\b", r) and not script.LIFE_CLAIM.search(r)
    assert r in _session(ctx, "x", history=PITCHED)._system()
    assert r not in _session(ctx, "x", history=PITCHED, robot=False)._system()


def test_adlibs_use_only_tags_her_voice_follows_and_never_on_problems(ctx):
    from leadbot.voice import naturalness
    from tests.test_sarahobjections import PITCHED, _session
    a = answer_bank.ADLIBS
    assert all(tag in naturalness.EMOTION_TAGS for tag in re.findall(r"\[[^\]]+\]", a))
    assert "Never laugh at a problem" in a and not script.LIFE_CLAIM.search(a)
    assert a in _session(ctx, "x", history=PITCHED)._system()
    assert a not in _session(ctx, "x", history=PITCHED, robot=False)._system()
