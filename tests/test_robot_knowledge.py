"""ROBOT-KNOWLEDGE 17 Dec 2026: the property-people knowledge base for the robot test caller's personas
(leadbot/voice/robot_knowledge.yaml) and its loader (leadbot/voice/robot_knowledge.py)."""
import copy
import re

import pytest
import yaml

from leadbot.voice import robot_knowledge as rk
from leadbot.voice import script

FIRMS = {"block_manager", "letting_agent", "rmc_rtm_director", "housing_association", "care_home", "school_estates",
         "fm_subcontract"}


@pytest.fixture(scope="module")
def kb():
    return rk.load(fresh=True)


def test_shipped_file_is_valid_and_has_every_firm_type(kb):
    assert rk.validate(kb) == []
    assert set(rk.firm_types(kb)) == FIRMS
    st = rk.stats(kb)
    assert st["packs"] == 7 and st["questions"] >= 60 and st["objections"] >= 40 and st["gaps"] == 10
    assert st["facts"] >= 40 and st["seasonal_hooks"] >= 8 and st["hard_questions"] >= 20


@pytest.mark.parametrize("ft", sorted(FIRMS))
def test_each_pack_is_rich_enough_for_a_persona(kb, ft):
    p = kb["firm_types"][ft]
    assert len(p["questions"]) >= 7 and len(p["objections"]) >= 5 and len(p["hidden_concerns"]) >= 3
    assert len(p["phrases"]) >= 10 and len(p["roles"]) >= 4 and p["buying_signals"] and p["deal_breakers"]
    assert len(set(p["questions"])) == len(p["questions"]) and len(set(p["objections"])) == len(p["objections"])


def test_every_fact_and_hook_names_a_source(kb):
    for f in kb["facts"]:
        assert f["source"].startswith(("https://", "http://")), f["id"]
    for h in kb["seasonal_hooks"]:
        assert h["source"].startswith(("https://", "http://")), h["id"]


def test_no_real_people_or_real_client_firms(kb):
    text = yaml.safe_dump(kb, allow_unicode=True)
    assert not re.search(r"\b(?:Mr|Mrs|Ms|Miss|Dr)\.?\s+[A-Z][a-z]+", text)
    for ft, p in kb["firm_types"].items():
        assert all(n.startswith("Example") or "Example" in n for n in p["example_names"]), ft
    # ConstFix's own clients (facts.MAY_NAME_CLIENTS) are never in the robots' world
    from leadbot import facts as F
    for name in F.MAY_NAME_CLIENTS:
        assert name.lower() not in text.lower(), name
    assert not re.search(r"[\w.]+@[\w-]+\.(?:co\.uk|com)\b", text)     # no addresses at all


def test_packs_hold_no_constfix_facts(kb):
    """The robot is the buyer: Sarah's facts (RAY_FACTS) never leak into what a persona 'knows'."""
    packs = yaml.safe_dump(kb["firm_types"], allow_unicode=True) + yaml.safe_dump(kb["facts"], allow_unicode=True)
    for leak in ("ConstFix", "Constfix", "Zurich", "sales@", "own van"):
        assert leak not in packs, leak
    for line in script.RAY_FACTS.splitlines():
        line = line.strip("- ").split(" (")[0]
        if len(line) > 12:
            assert line not in packs, line


def test_sample_is_seeded_and_respects_counts(kb):
    a = rk.sample("block_manager", seed=11, n_questions=5, n_objections=2, n_concerns=2, month=12, kb=kb)
    b = rk.sample("block_manager", seed=11, n_questions=5, n_objections=2, n_concerns=2, month=12, kb=kb)
    assert a == b
    assert len(a["questions"]) == 5 and len(set(a["questions"])) == 5
    assert len(a["objections"]) == 2 and len(a["concerns"]) == 2
    assert all(q in kb["firm_types"]["block_manager"]["questions"] for q in a["questions"])
    others = [rk.sample("block_manager", seed=s, n_questions=5, month=12, kb=kb)["questions"] for s in range(2, 8)]
    assert any(o != a["questions"] for o in others)
    huge = rk.sample("care_home", seed=1, n_questions=999, kb=kb)
    assert len(huge["questions"]) == len(kb["firm_types"]["care_home"]["questions"])


def test_random_firm_type_comes_from_the_seed(kb):
    assert rk.pick_firm_type(5, kb) == rk.pick_firm_type(5, kb)
    assert {rk.pick_firm_type(s, kb) for s in range(60)} == FIRMS
    assert rk.sample(seed=5, kb=kb)["firm_type"] == rk.pick_firm_type(5, kb)
    with pytest.raises(KeyError):
        rk.sample("estate_agent_selling_houses", kb=kb)


def test_sample_does_not_hand_out_the_cached_knowledge_base(kb):
    s = rk.sample("letting_agent", seed=3, n_concerns=3, kb=kb)
    s["concerns"][0]["concern"] = "changed"
    s["questions"].clear()
    assert rk.validate(kb) == [] and "changed" not in yaml.safe_dump(kb)


def test_seasonal_hooks_follow_the_month(kb):
    dec = {h["id"] for h in rk.seasonal(12, kb=kb)}
    jul = {h["id"] for h in rk.seasonal(7, kb=kb)}
    assert {"freeze_and_thaw", "christmas_cover", "heating_season", "awaab_phase2_new"} <= dec
    assert "freeze_and_thaw" not in jul and "christmas_cover" not in jul
    assert {h["id"] for h in rk.seasonal(12, "school_estates", kb=kb)} >= {"school_holiday_window"}
    assert all("fm_subcontract" in h["firm_types"] for h in rk.seasonal(12, "fm_subcontract", kb=kb))


def test_brief_is_a_buyer_prompt_without_coaching(kb):
    for seed in range(12):
        s = rk.sample(seed=seed, month=12, kb=kb, with_gatekeeper=seed % 2 == 0)
        text = rk.brief(s)
        assert len(text) <= 4500
        assert text.startswith(f"You are the {s['role']} at {s['firm_name']}")
        assert "Rules:" in text and "not a coach" in text
        assert all(q in text for q in s["questions"]) and all(o in text for o in s["objections"])
        # what Sarah should say (judge notes, notes_for_sarah, honest answers) never reaches the persona
        assert "ConstFix" not in text and "RAY_FACTS" not in text and "GAS_LINE" not in text
        for q in s["hard_questions"]:
            assert q["honest_shape"] not in text
    short = rk.brief(rk.sample("housing_association", seed=1, kb=kb), max_chars=1500)
    assert len(short) <= 1500 or short.count("\n\n") == 1          # never drops who-you-are or the rules
    assert short.startswith("You are the") and "Rules:" in short


def test_persona_brief_matches_sample_plus_brief(kb):
    assert rk.persona_brief("fm_subcontract", seed=9, month=12, kb=kb) == \
        rk.brief(rk.sample("fm_subcontract", seed=9, month=12, kb=kb))


def test_judge_notes_carry_the_honest_answers(kb):
    s = rk.sample("school_estates", seed=4, n_hard=3, month=12, kb=kb)
    notes = rk.judge_notes(s)
    for q in s["hard_questions"]:
        assert q["honest_shape"] in notes
    for c in s["concerns"]:
        assert c["reassured_by"] in notes


def test_hard_questions_and_gaps(kb):
    gaps = rk.gaps(kb)
    assert len(gaps) == 10 and len({g["id"] for g in gaps}) == 10
    ids = {g["id"] for g in gaps}
    assert {"insurance_amounts", "out_of_hours", "dbs", "response_capability"} <= ids
    probe = rk.hard_questions(50, seed=1, only_gaps=True, kb=kb)
    assert probe and all(q.get("gap") in ids for q in probe)
    # every gap is reachable by at least one hard question the robots can ask
    assert ids == {q["gap"] for q in kb["hard_questions"] if q.get("gap")}
    fm = rk.hard_questions(50, firm_type="fm_subcontract", kb=kb)
    assert all("all" in q["firm_types"] or "fm_subcontract" in q["firm_types"] for q in fm)
    assert rk.hard_questions(2, seed=7, kb=kb) == rk.hard_questions(2, seed=7, kb=kb)


def test_answers_marked_yes_really_are_in_sarahs_facts(kb):
    """'yes' means RAY_FACTS (or a fixed line) answers it today: keep the KB honest as her facts change."""
    facts = script.RAY_FACTS.lower()
    yes = {q["id"]: q for q in kb["hard_questions"] if q["sarah_has_fact"] == "yes"}
    assert "zurich" in facts and "insurer" in yes
    assert "photos" in facts and "photos" in yes
    assert "rams" in facts and "rams_now" in yes
    assert "not cis registered" in facts and "cis" in yes
    assert "boiler" in script.GAS_LINE.lower() and "boilers" in yes
    for gid in ("dbs", "warranty", "payment_terms"):
        assert gid not in facts.replace("_", " ")


def test_validate_catches_broken_entries(kb):
    bad = copy.deepcopy(kb)
    bad["facts"][0]["source"] = "a book I read"
    bad["firm_types"]["care_home"]["questions"] = []
    bad["firm_types"]["letting_agent"]["example_names"].append("Real Lettings Ltd")
    bad["firm_types"]["block_manager"]["fact_ids"].append("no_such_fact")
    bad["hard_questions"][0]["sarah_has_fact"] = "maybe"
    bad["seasonal_hooks"][0]["months"] = [13]
    bad["constfix_gaps"][0]["ray_to_supply"] = ""
    bad["persona_rules"].append("x" * 500)
    problems = " | ".join(rk.validate(bad))
    for needle in ("source is not a URL", "care_home: questions", "Real Lettings", "no_such_fact", "sarah_has_fact must be one of",
                   "months must be 1-12", "lacks one of", "chars (max"):
        assert needle in problems, needle
    assert rk.validate([]) == ["not a mapping"]


def test_load_refuses_a_broken_file(tmp_path):
    p = tmp_path / "kb.yaml"
    p.write_text("persona_rules: [hi]\nfirm_types: {}\n", encoding="utf-8")
    with pytest.raises(ValueError):
        rk.load(p)


def test_cli_prints_a_brief_and_the_gaps(capsys):
    assert rk.main(["care_home", "--seed", "2", "--month", "12", "--judge"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("You are the") and "---- judge notes ----" in out
    assert rk.main(["--gaps"]) == 0
    assert capsys.readouterr().out.count("Ray:") == 10
