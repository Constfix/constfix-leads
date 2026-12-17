"""SARAH-TEACH 18 Dec (Ray 23:58 Tbilisi): the robot teachers - the robot callers, the naturalness judge and the daily
coach line - learn from REAL human phone calls (AIxBlock CallCenterEN home-service calls, CC BY-NC 4.0, used with
AIxBlock's permission per Ray), so they coach Sarah toward how real people talk. Reference for the teachers only:
never in Sarah's prompt or her fixed lines. Being an AI and saying so stays never a fault. Fake calls only."""
import json
import re
from pathlib import Path

import pytest

from leadbot.voice import human_reference as hr

VOICE = Path("leadbot/voice")


# ---------------------------------------------------------------- 1. the reference: numbers + real exchanges
def test_the_measured_human_numbers_are_kept_as_measured():
    s = hr.stats()
    assert s["calls_measured"] == 1998 and s["calls_in_set"] == 11407
    assert s["sentence_words"] == {"median": 5, "p75": 10, "p90": 16} and s["over_10_words_pct"] == 25
    assert s["reactions"][:9] == ["Okay", "Yes", "Thank you", "Yeah", "All right", "Right", "Oh", "Perfect", "Sure"]
    assert s["okay_times_next"] == 4 and s["speech_wpm"] == 182
    assert s["pause_s"] == {"median": 1.24, "p25": 0.9, "p75": 1.86, "from": 0.7, "to": 4.0}
    t = hr.numbers_text()
    assert "sentences median 5 words" in t and "75% of them 10 words or fewer" in t and "90% 16 or fewer" in t
    assert "'Okay'" in t and "about 4x" in t and "median 1.24 s (most 0.9-1.86 s)" in t and "182 words a minute" in t


def test_the_source_and_licence_are_recorded():
    doc = hr.__doc__
    assert "AIxBlock CallCenterEN" in doc and "CC BY-NC 4.0" in doc and "AIxBlock's permission" in doc
    assert "insurance_outbound" in doc and "NOT used" in doc
    src = hr.load()["source"]
    assert src["dataset"] == "AIxBlock CallCenterEN" and "CC BY-NC 4.0" in src["licence"]


_TAG = re.compile(r"\[[A-Z_]+\]")
_PII = re.compile(r"\d|@|\b(?:street|avenue|road|drive|lane|zip|dollars?)\b", re.I)


def _names(text: str) -> list[str]:
    """Capitalised words inside a sentence (not its first word, not I / I'm ...): a name the redaction missed."""
    out = []
    for s in re.split(r"(?<=[.?!])\s+", text):
        out += [w for w in s.split()[1:] if re.match(r"[A-Z][a-z]", w) and not re.match(r"I(?:'|$)", w)]
    return out


def test_about_forty_short_clean_exchanges_covering_the_behaviours():
    ex = hr.exchanges()
    assert 38 <= len(ex) <= 45 and len({e["id"] for e in ex}) == len(ex)
    assert {"acknowledging", "correcting", "confused", "busy", "detail", "warmth"} <= {e["kind"] for e in ex}
    assert all(len(hr.exchanges(k)) >= 5 for k in ("acknowledging", "correcting", "confused", "busy", "detail",
                                                    "warmth"))
    for e in ex:
        assert e["kind"] in hr.KINDS and re.fullmatch(r"[0-9a-f]{8}@\d+", e["src"])
        assert 2 <= len(e["lines"]) <= 4, e["id"]
        assert sum(len(t.split()) for _, t in e["lines"]) <= 40, e["id"]
        assert any(a != b for (a, _), (b, _) in zip(e["lines"], e["lines"][1:])), e["id"]     # two people talk
        for who, text in e["lines"]:
            assert who in ("A", "B") and text.strip()
            assert not _TAG.search(text) and "[" not in text, (e["id"], text)    # no redaction tags
            assert not _PII.search(text) and not _names(text), (e["id"], text)     # no numbers, addresses, names


def test_sampling_is_seeded_by_the_call_and_mixes_kinds():
    a, b = hr.sample(171, 3), hr.sample(171, 3)
    assert a == b and len(a) == 3 and len({e["kind"] for e in a}) == 3
    seen = {tuple(e["id"] for e in hr.sample(i, 3)) for i in range(40)}
    assert len(seen) >= 30                                                   # different calls, different examples
    assert hr.sample(5, 2, kinds=("busy",)) and all(e["kind"] == "busy" for e in hr.sample(5, 2, kinds=("busy",)))
    assert hr.fmt(hr.exchanges("acknowledging")[0]).splitlines() == [
        "A: Is it for commercial or residential?", "B: Residential.", "A: Okay."]


# ---------------------------------------------------------------- teachers only: never Sarah's words
_SARAH_SIDE = ("script.py", "session.py", "social.py", "social.yaml", "style.py", "agent.py", "calls.py", "relay.py",
               "consent.py", "tags.py", "sales_style.md", "pronounce.py", "hearing.py", "liveliness.py",
               "naturalness.py", "transports.py", "phoneaudio.py", "handoff.py")


def test_no_sarah_side_module_reads_the_reference():
    for f in _SARAH_SIDE:
        p = VOICE / f
        if p.exists():
            assert "human_reference" not in p.read_text(encoding="utf-8"), f


def _lines():
    return {t for e in hr.exchanges() for _, t in e["lines"] if len(t.split()) >= 4}


def test_no_reference_line_is_in_her_prompt_or_her_fixed_lines():
    from leadbot.voice import script
    prompts = [script.system_prompt("Oak Ltd", None, b, answer_tips=True, persuade_tips=True) for b in (True, False)]
    prompts += [" ".join(script.APPROVED_TEXTS), (VOICE / "social.yaml").read_text(encoding="utf-8"),
                (VOICE / "sales_style.md").read_text(encoding="utf-8")]
    for line in _lines():
        for p in prompts:
            assert line not in p, line


# ---------------------------------------------------------------- her own numbers vs the human ones
def test_her_sentences_are_measured_the_human_way_without_her_fixed_lines():
    from leadbot.voice import script
    tr = [{"who": "ai", "text": script.OPENING_BRIEFED},
          {"who": "them", "text": "Go on then, what's it about?"},
          {"who": "ai", "text": "[softly] We're a London repairs and maintenance firm working with block managers "
                                "across the city on leaks, damp and communal repairs. Who looks after your contractors?"},
          {"who": "ai", "text": "Okay. That makes sense, and we can be a backup for when your usual team can't get out."},
          {"who": "ai", "text": script.CLOSE_SHORT}]
    m = hr.measure(tr, fixed=script.APPROVED_TEXTS)
    assert m == {"sentences": 4, "sent_median": 11.0, "over10_pct": 50, "sent_p90": 20}
    assert hr.measure(tr[:2], fixed=script.APPROVED_TEXTS) is None                # too little of her own


def test_the_gap_is_named_against_the_human_numbers_only_where_she_is_off():
    talk = {"calls": 9, "sent_median": 14, "over10_pct": 62, "sent_p90": 24, "gap_median_s": 2.1}
    assert hr.gaps(talk) == ["her sentences 14 words vs humans 5 (median)", "62% of hers over 10 words vs humans 25%",
                             "her replies 2.1 s after they stop vs humans' pauses 1.24 s"]
    assert hr.gaps({"sent_median": 6, "over10_pct": 30, "gap_median_s": 1.3}) == []       # close enough: no gap
    assert len(hr.gaps({"sent_median": 6, "over10_pct": 30, "gap_median_s": 1.3}, all_of_them=True)) == 3
    agg = hr.aggregate([{"sentences": 5, "sent_median": 12, "over10_pct": 60, "sent_p90": 20},
                        {"sentences": 4, "sent_median": 8, "over10_pct": 20, "sent_p90": 14}, None, {}], 1.9)
    assert agg == {"calls": 2, "sent_median": 10.0, "over10_pct": 40.0, "sent_p90": 17.0, "gap_median_s": 1.9}


# ---------------------------------------------------------------- 2. the naturalness judge: 100 = like these people
TALK = [{"who": "ai", "text": "Hi, it's Sarah from ConstFix, have you got two minutes?"},
        {"who": "them", "text": "Go on, quickly."},
        {"who": "ai", "text": "We do repairs for block managers. Who looks after your contractors?"},
        {"who": "them", "text": "That's me, but we're sorted, thanks."},
        {"who": "ai", "text": "No problem. You can email us at sales@constfix.co.uk. Thanks, bye."}]


def _shown(p: str) -> list[str]:
    return [e["id"] for e in hr.exchanges() if hr.fmt(e) in p]


def test_the_judge_compares_her_with_the_real_numbers_and_three_real_exchanges():
    from leadbot.voice import robot_natural as rn
    p = rn.prompt(TALK, {"gap_median_s": 1.3}, seed=212)
    assert hr.numbers_text() in p and "100 = as natural as these real people" in p
    assert "Don't score against an imagined perfect speaker" in p
    assert len(_shown(p)) == 3 and _shown(p) == [e["id"] for e in sorted(hr.sample(212, 3), key=lambda e: hr.exchanges().index(e))]
    assert "not the accent, the words or the business" in p
    # the AI honesty clause is kept, and 'natural' never means a human life
    assert "never lower the score for it" in p and "never treat hiding it as more natural" in p
    assert "Natural never means pretending to be human" in p
    assert p.index("HOW REAL PEOPLE TALK") < p.index("The call (Sarah and the person she rang)")


def test_the_examples_are_seeded_by_the_call_id():
    from leadbot.voice import robot_natural as rn
    assert rn.prompt(TALK, {}, seed=7) == rn.prompt(TALK, {}, seed=7)
    assert len({tuple(_shown(rn.prompt(TALK, {}, seed=i))) for i in range(20)}) >= 12


def test_the_robot_judge_gets_this_calls_examples(ctx):
    from leadbot.voice import loopback as lb
    seen = []

    class Fake:
        def complete(self, system, user, **k):
            seen.append((user, k.get("purpose")))
            return '{"natural": 61, "weakest": "wording", "fix": "Shorter sentences."}'
    import leadbot.voice.loopback as mod
    orig = mod._llm
    mod._llm = lambda ctx, model=None: Fake()
    try:
        got = lb._natural(ctx, {}, 305, TALK, {"gap_median_s": 1.4})
    finally:
        mod._llm = orig
    assert got == {"natural": 61, "weakest": "wording", "fix": "Shorter sentences."}
    user, purpose = seen[0]
    assert purpose == "voice_robot_natural#305" and set(_shown(user)) == {e["id"] for e in hr.sample(305, 3)}


@pytest.mark.parametrize("fix", ["Share a personal story about her weekend.", "Mention her family to build rapport.",
                                 "Talk about her kids when they ask how she is.", "Use her own life experience more."])
def test_advice_to_give_her_a_human_life_is_dropped(fix):
    from leadbot.voice import robot_natural as rn
    got = rn.parse(json.dumps({"natural": 50, "weakest": "warmth", "fix": fix}))
    assert got == {"natural": 50, "weakest": "warmth", "fix": ""}


def test_ordinary_fixes_still_pass():
    from leadbot.voice import robot_natural as rn
    for fix in ("Say 'Okay' and answer in under ten words.", "Ask again when she mishears instead of guessing.",
                "Mention the backup offer once, then stop."):
        assert rn.parse(json.dumps({"natural": 50, "weakest": "wording", "fix": fix}))["fix"] == fix
