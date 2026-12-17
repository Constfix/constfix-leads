"""NATURAL 17 Dec (Ray 23:02 Tbilisi: 'robots compare her to humans, how natural from 1 to 100, and teach her to get to
100'): after each robot call a judge (the robot model, provider llm_robot, inside the day's robot budget) scores how
natural Sarah sounded against a skilled, friendly human telesales caller - 1 = plainly scripted / robotic, 100 = as
natural as the best human caller - names the weakest area and one concrete fix. The summary and the daily Sarah coach
line show the median, the weakest areas and the most useful fixes, so each day's work goes at what holds her back.

What is judged is how she TALKS and LISTENS: timing (her measured gaps and talk-over are given), wording, listening,
warmth, repetition, the ending. She is an AI assistant and says so when that's the rule (the unbriefed opening, when
asked): that is required honesty and is never a fault - the judge is told not to lower the score for it and that hiding
it is never better. The score is advice for whoever changes her: nothing here changes how she talks by itself (every
change still goes through code, tests and Ray's rules)."""
from __future__ import annotations

import json
import re

AREAS = ("timing", "wording", "listening", "warmth", "repetition", "ending", "other")
AREA_WORDS = {"timing": "timing (gaps, talking over)", "wording": "wording (long, scripted, salesy)",
              "listening": "listening (missed what they said)", "warmth": "warmth (flat, cold, no reaction)",
              "repetition": "repeating herself", "ending": "the ending", "other": "other"}

PROMPT = (
    "You are a strict, fair judge of how NATURAL a phone caller sounds. The caller is Sarah, ConstFix's AI calling "
    "assistant, ringing a UK property firm. Compare her with a skilled, friendly human telesales caller: 100 = as "
    "natural as the best human caller you can imagine, 70 = good but with some stiff moments, 40 = clearly scripted, "
    "1 = robotic.\n"
    "Judge only how she talks and listens: timing, wording (short spoken sentences, plain words, no lists or "
    "monologues), listening (does she answer what was actually said), warmth (reacting like a person to mood and "
    "small talk), repetition, and how the call ends.\n"
    "She is an AI and may say so - in her opening to someone not briefed, or when asked. That honesty is required: "
    "never lower the score for it, and never treat hiding it as more natural.\n"
    "Measured timing on this call: {timing}\n\nThe call (Sarah and the person she rang):\n{call}\n\n"
    "Reply ONLY with JSON: {{\"natural\": 1-100, \"weakest\": one of {areas}, \"fix\": one concrete change to her "
    "behaviour that would most raise the score, at most 20 words, no wording that claims she is human}}")


def timing_words(n: dict) -> str:
    """The robot's own measurements for the judge (the transcript alone can't show them)."""
    bits = []
    if n.get("after_hello_s") is not None:
        bits.append(f"first words {n['after_hello_s']} s after the hello")
    elif n.get("first_audio_s") is not None:
        bits.append(f"first words {n['first_audio_s']} s after pick-up")
    if n.get("gap_median_s") is not None:
        bits.append(f"reply gap median {n['gap_median_s']} s, longest {n.get('gap_max_s')} s")
    if n.get("sarah_over_caller_s"):
        bits.append(f"she talked over the caller for {n['sarah_over_caller_s']} s")
    if n.get("phantom_turns"):
        bits.append(f"{n['phantom_turns']} replies to noise")
    return "; ".join(bits) or "not measured"


def prompt(transcript: list[dict], n: dict | None = None) -> str:
    call = "\n".join(f"{'Sarah' if t.get('who') == 'ai' else 'Them'}: {str(t.get('text') or '')[:300]}"
                     for t in transcript[-30:] if isinstance(t, dict))
    return PROMPT.format(timing=timing_words(n or {}), call=call or "-", areas="|".join(AREAS))


_HUMAN_CLAIM = re.compile(r"(?i)\b(?:pretend|say|claim|act)\w*\b.{0,30}\b(?:human|person|real)\b|\bhide\b.{0,20}\bai\b")


def parse(text: str) -> dict | None:
    m = re.search(r"\{.*\}", str(text or ""), re.S)
    try:
        d = json.loads(m.group(0)) if m else None
    except ValueError:
        d = None
    if not isinstance(d, dict):
        return None
    try:
        score = max(1, min(100, int(round(float(d.get("natural"))))))
    except (TypeError, ValueError):
        return None
    area = str(d.get("weakest") or "other").strip().lower()
    fix = " ".join(str(d.get("fix") or "").split())[:160]
    if _HUMAN_CLAIM.search(fix):                         # advice to hide that she's an AI is never passed on
        fix = ""
    return {"natural": score, "weakest": area if area in AREAS else "other", "fix": fix}


def judged(transcript: list[dict]) -> bool:
    """Worth a judge: she spoke and the other side said at least two things (a hang-up at 'hello' says nothing)."""
    them = sum(1 for t in transcript if isinstance(t, dict) and t.get("who") != "ai" and str(t.get("text") or "").strip())
    her = sum(1 for t in transcript if isinstance(t, dict) and t.get("who") == "ai")
    return them >= 2 and her >= 2


def aggregate(items: list[dict]) -> dict:
    """The day's (or since-id) naturalness: median, p10, the weakest areas and the fixes most often given."""
    import statistics
    from collections import Counter
    xs = sorted(int(i["natural"]) for i in items if isinstance(i, dict) and i.get("natural"))
    if not xs:
        return {"n": 0}
    areas = Counter(i.get("weakest") or "other" for i in items if i.get("natural"))
    fixes = Counter(i["fix"].rstrip(".").lower() for i in items if i.get("fix"))
    lows = sorted((i for i in items if i.get("natural") and i.get("call")), key=lambda i: i["natural"])[:3]
    return {"n": len(xs), "median": int(statistics.median(xs)), "p10": xs[max(0, int(len(xs) * 0.1) - 1)] if
            len(xs) >= 10 else xs[0], "best": xs[-1], "areas": areas.most_common(), "fixes": fixes.most_common(3),
            "lowest": [(i["call"], i["natural"]) for i in lows]}


def summary_line(a: dict) -> list[str]:
    if not a.get("n"):
        return []
    out = [f"naturalness vs a skilled human caller (1-100, goal 100): median {a['median']}, low end {a['p10']}, best "
           f"{a['best']} over {a['n']} judged calls; lowest: " + ", ".join(f"#{c} ({s})" for c, s in a["lowest"])]
    out.append("  holding her back: " + "; ".join(f"{AREA_WORDS.get(k, k)} x{v}" for k, v in a["areas"][:4]))
    if a.get("fixes"):
        out.append("  fixes the robots suggest most: " + "; ".join(f"'{k}' x{v}" for k, v in a["fixes"]))
    return out
