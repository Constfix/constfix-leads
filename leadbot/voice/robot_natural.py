"""NATURAL 17 Dec (Ray 23:02 Tbilisi: 'robots compare her to humans, how natural from 1 to 100, and teach her to get to
100'): after each robot call a judge (the robot model, provider llm_robot, inside the day's robot budget) scores how
natural Sarah sounded against a skilled, friendly human telesales caller - 1 = plainly scripted / robotic, 100 = as
natural as the best human caller - names the weakest area and one concrete fix. The summary and the daily Sarah coach
line show the median, the weakest areas and the most useful fixes, so each day's work goes at what holds her back.

What is judged is how she TALKS and LISTENS: timing (her measured gaps and talk-over are given), wording, listening,
warmth, repetition, the ending. She is an AI assistant and says so when that's the rule (the unbriefed opening, when
asked): that is required honesty and is never a fault - the judge is told not to lower the score for it and that hiding
it is never better. The score is advice for whoever changes her: nothing here changes how she talks by itself (every
change still goes through code, tests and Ray's rules).

SARAH-TEACH 18 Dec (Ray 23:58 Tbilisi: teachers learn from real human calls): '100' now means 'like these real people',
not an imagined ideal - each judge prompt carries the numbers measured on real phone calls and 3 real exchanges picked
for that call (seeded by the robot call id; human_reference, the teachers' reference - never in Sarah's prompt). Natural
never means pretending to be human: advice to hide that she's an AI, or to give her a life, feelings or stories of her
own, is dropped."""
from __future__ import annotations

import json
import re

AREAS = ("timing", "wording", "listening", "warmth", "repetition", "ending", "other")
LOW = 70           # SARAH-TEACH: a median under this ('good but with some stiff moments') -> the coach names the gaps
AREA_WORDS = {"timing": "timing (gaps, talking over)", "wording": "wording (long, scripted, salesy)",
              "listening": "listening (missed what they said)", "warmth": "warmth (flat, cold, no reaction)",
              "repetition": "repeating herself", "ending": "the ending", "other": "other"}

PROMPT = (
    "You are a fair, consistent judge of how NATURAL a phone caller sounds. The caller is Sarah, ConstFix's AI calling "
    "assistant, ringing a UK property firm. Compare her with real people on real phone calls - the measured numbers "
    "and real exchanges below - as a skilled, friendly human telesales caller who talks like them would sound.\n"
    "{human}\n\n"
    # SARAH-CALIBRATE (0sarahcalibrate-cal1: the old scale gave these real people a median of 58, range 22-72, marking
    # them down for not restating or steering to the business) - the scale is anchored on them and the points off fixed
    "THE SCALE - fixed, use it the same way every time. The real exchanges above each score 95: talk like them "
    "(short plain lines that react to what was just said) scores 90-100, however short, plain or unpolished, and "
    "whether or not it sells anything. 100 = as natural as these real people, 70 = good but with some stiff moments, "
    "40 = clearly scripted, 1 = robotic, never really answering the person. Start at 95 and take points off ONLY for "
    "faults you can point to in her lines or the measured numbers:\n"
    "- pretending to understand, or answering something nobody said: -15 each\n"
    "- passing over a question or what they just told her: -10 each\n"
    "- saying the same line again: -10 each\n"
    "- a monologue, a list, or a turn over 30 words: -8 each\n"
    "- stock salesy or scripted wording: -5 each\n"
    "- no reaction to their mood or small talk: -5 each\n"
    "- slow replies (over 2.5 s), talking over them, or answering noise in the measured numbers: -5 for each kind\n"
    "- no goodbye, or a long one: -5\n"
    "Real people do all of these, so they are NEVER faults: one-word turns, 'Okay', asking again once, not restating "
    "what was said, not steering back to the business, plain or flat wording, short goodbyes. Don't score against an "
    "imagined perfect speaker or salesperson, and don't judge the pitch or the business. A call too short to show a "
    "fault scores what is there: no fault seen = 90 or more.\n\n"
    "Judge only how she talks and listens: timing, wording (short spoken sentences, plain words, no lists or "
    "monologues), listening (does she answer what was actually said), warmth (reacting like a person to mood and "
    "small talk), repetition, and how the call ends.\n"
    # SARAH-CALIBRATE (Teacher's #13: #285, #282, #300 blamed 'listening' when the caller's line reached her garbled)
    "The 'Them' lines are speech-to-text of a phone line, so some arrive garbled, cut short or as words nobody said. "
    "When a line makes no sense, asking once ('Sorry, what was that?') is what a real person does: that is good "
    "listening, never a fault. The fault is pretending to understand - answering garbled words as if they made "
    "sense, or carrying on with her script - or asking the same thing again and again.\n"
    "She is an AI and may say so - in her opening to someone not briefed, or when asked. That honesty is required: "
    "never lower the score for it, and never treat hiding it as more natural. Natural never means pretending to be "
    "human: a life, feelings or stories of her own are not more natural.\n"
    "Measured on this call: {timing}\n\nThe call (Sarah and the person she rang):\n{call}\n\n"
    "Reply ONLY with JSON, the score first: {{\"natural\": 1-100, \"weakest\": one of {areas}, \"fix\": one concrete "
    "change to her behaviour that would most raise the score, at most 15 words, no wording that claims she is "
    "human}}")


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
        # SARAH-CALIBRATE: 'heard' and 'answered' are different numbers (#285: heard 10, answered 7)
        a = n.get("phantom_answered")
        bits.append(f"she took noise for words {n['phantom_turns']} times" +
                    (f" and answered {a} of them" if a is not None else ""))
    if n.get("robot_lines_unheard"):
        bits.append(f"{n['robot_lines_unheard']} of the caller's lines she never heard")
    if n.get("sarah_audio_s_max") is not None:
        bits.append(f"her longest stretch without a pause {n['sarah_audio_s_max']} s (people pause well before 12 s)")
    return "; ".join(bits) or "not measured"


SAID = ("\n\nWhat the caller actually said, in order (the robot caller's own words). The 'Them' lines above are what "
        "Sarah HEARD: where they differ, she misheard, took noise for words or missed a line. Judge her as the caller "
        "heard her: answering words they never said as if they made sense, or passing over what they did say, is not "
        "listening; asking once when what she heard made no sense is right.\n{said}")


def caller_said(line: dict | None) -> list[str]:
    """SARAH-CALIBRATE: what the caller actually said, in order - the robot caller's own lines (what it played), not
    what Sarah's speech-to-text made of them. Background voices and her own audio are left out."""
    ev = [e for e in (line or {}).get("events") or [] if isinstance(e, dict) and e.get("who") == "robot"
          and str(e.get("text") or "").strip()]
    ev.sort(key=lambda e: float(e.get("t") or 0))
    return [" ".join(str(e["text"]).split())[:200] for e in ev][-24:]


def prompt(transcript: list[dict], n: dict | None = None, seed=None) -> str:
    """seed: the robot call id - picks the 3 real exchanges shown (the same call always gets the same ones).
    n['caller_said'] (SARAH-CALIBRATE): the caller's real lines, so the judge sees the call as the caller had it."""
    from .human_reference import judge_block
    n = n or {}
    call = "\n".join(f"{'Sarah' if t.get('who') == 'ai' else 'Them'}: {str(t.get('text') or '')[:300]}"
                     for t in transcript[-30:] if isinstance(t, dict))
    said = [str(x) for x in n.get("caller_said") or [] if str(x).strip()]
    return PROMPT.format(timing=timing_words(n), call=(call or "-") + (SAID.format(
        said="\n".join(f"- {x}" for x in said)) if said else ""), areas="|".join(AREAS),
        human=judge_block(0 if seed is None else seed))


_HUMAN_CLAIM = re.compile(r"(?i)\b(?:pretend|say|claim|act)\w*\b.{0,30}\b(?:human|person|real)\b|\bhide\b.{0,20}\bai\b"
                          # SARAH-TEACH: 'like real people' never means a life of her own (Ray's persona stays gated)
                          r"|\b(?:personal|own) (?:stor(?:y|ies)|life|anecdote|experience|feelings?)\b"
                          r"|\b(?:mention|share|talk about|bring up)\b.{0,15}\b(?:her|a) (?:family|kids|children|husband|"
                          r"weekend|day|life|feelings)\b")


_CUT_SCORE = re.compile(r'"natural"\s*:\s*(\d{1,3}(?:\.\d+)?)')
_CUT_AREA = re.compile(r'"weakest"\s*:\s*"([a-z]+)"', re.I)


def parse(text: str) -> dict | None:
    m = re.search(r"\{.*\}", str(text or ""), re.S)
    try:
        d = json.loads(m.group(0)) if m else None
    except ValueError:
        d = None
    if not isinstance(d, dict):
        # SARAH-CALIBRATE: 4 of 40 calibration answers came back unreadable (an answer cut off mid-fix loses the
        # whole score). The score and area are read from a cut-off answer; its half-written fix is dropped.
        sc, ar = _CUT_SCORE.search(str(text or "")), _CUT_AREA.search(str(text or ""))
        if not (sc and str(text or "").lstrip().startswith(("{", "```"))):
            return None
        d = {"natural": sc.group(1), "weakest": ar.group(1) if ar else "other", "fix": ""}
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


# ---------------------------------------------------------------- SARAH-CALIBRATE: is the scale right?
# Ray's target is 'naturalness 100' = as natural as a skilled human caller. That only means something if real people
# score about 90-100 and the same call gets about the same score twice. --calibrate N runs the judge (its own model,
# provider llm_robot, inside the robot day budget) on N real exchanges from human_reference.json and on N re-scores of
# recent judged robot calls, and prints the human median and spread and the re-score drift. N is capped at CAL_MAX in
# code (<= 2 x 20 judge calls a run, ~$0.002 each on Haiku); one run per judge version per CAL_EVERY_H hours.
SYSTEM = "You judge how natural a phone caller sounds: fair, consistent, specific."
JUDGE_VERSION = "cal-6"            # bump whenever the prompt or the scale changes (teach-1: SARAH-TEACH's)
CAL_MAX = 20
CAL_KEY = "voice.natural.calibration"
CAL_EVERY_H = 12
CAL_USD_EACH = 0.005               # a generous per-judge-call estimate, for the budget check before a run
CAL_PURPOSE = "voice_robot_natural_cal"
HUMAN_TARGET = 90                  # real people should land at about 90-100
DRIFT_OK = 5                       # median |re-score - stored score| at or under this = steady enough


def human_call(ex: dict, side: str = "A") -> list[dict]:
    """A real exchange as a call transcript: speaker `side` in Sarah's place, the other one as 'them'."""
    return [{"who": "ai" if who == side else "them", "text": text} for who, text in ex["lines"]]


def free_seed(ex_id: str):
    """A seed whose 3 example exchanges in the prompt don't include the exchange being judged (no answer key)."""
    from .human_reference import sample
    for k in range(200):
        s = f"calibrate:{ex_id}:{k}"
        if all(e["id"] != ex_id for e in sample(s, 3)):
            return s
    return f"calibrate:{ex_id}"


def spread(xs: list) -> dict:
    """median, p10 / p25 / p75 / p90 (nearest rank), min, max of the scores given."""
    import statistics
    v = sorted(int(x) for x in xs if x is not None)
    if not v:
        return {"n": 0}

    def q(p):
        return v[min(len(v) - 1, max(0, int(round(p * (len(v) - 1)))))]
    return {"n": len(v), "median": statistics.median(v), "p10": q(0.1), "p25": q(0.25), "p75": q(0.75), "p90": q(0.9),
            "min": v[0], "max": v[-1]}


def recent_judged(rdb, n: int, version: str | None = None) -> list[dict]:
    """The n most recent robot calls the judge scored, with what it saw: Sarah's transcript and the timing numbers.
    Calls scored by this prompt version (n.natural.v) come first; unstamped ones (before SARAH-CALIBRATE) fill up."""
    out = []
    for r in rdb.all("SELECT id, day, scores, line, sarah_call_id FROM voice_robot_calls WHERE state='done' AND scores "
                     "LIKE '%\"natural\": {%' AND sarah_call_id IS NOT NULL ORDER BY id DESC LIMIT 300"):
        try:
            nn = (json.loads(r["scores"] or "{}") or {}).get("n") or {}
            old = int((nn.get("natural") or {}).get("natural"))
            row = rdb.one("SELECT transcript FROM voice_calls WHERE id=?", (r["sarah_call_id"],))
            tr = [t for t in json.loads(row["transcript"] or "[]") if isinstance(t, dict)] if row else []
        except (TypeError, ValueError):
            continue
        if not judged(tr):
            continue
        try:
            said = caller_said(json.loads(r["line"] or "{}"))
        except (TypeError, ValueError):
            said = []
        out.append({"call": int(r["id"]), "day": r["day"], "old": old, "n": {**nn, "caller_said": said},
                    "transcript": tr, "v": (nn.get("natural") or {}).get("v")})
    v = version or JUDGE_VERSION
    same = [x for x in out if x["v"] == v]
    return (same + [x for x in out if x["v"] is None])[:n]


def _asker(ctx, c: dict):
    from .loopback import SPEND, _llm
    llm = _llm(ctx, str(c.get("robot_model") or "").strip() or None)

    def ask(user: str, purpose: str) -> str:
        return llm.complete(SYSTEM, user, max_tokens=160, purpose=purpose, spend_provider=SPEND)
    ask.model = getattr(llm, "model", None)
    ask.available = bool(getattr(llm, "available", True))
    return ask


def last_calibration(rdb) -> dict | None:
    try:
        d = json.loads(rdb.kv_get(CAL_KEY) or "null")
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def calibrate(ctx, n: int, ask=None, rdb=None, force: bool = False) -> dict:
    """SARAH-CALIBRATE: one capped run (n <= CAL_MAX real exchanges + n <= CAL_MAX robot re-scores). Stored in the
    robot database (kv voice.natural.calibration) so --report can print it again for free."""
    from datetime import datetime, timezone

    from . import loopback as lb
    from .human_reference import sample
    n = max(1, min(CAL_MAX, int(n or 0)))
    rdb = rdb or lb.robot_db(ctx)
    c = lb.cfg(ctx)
    now = datetime.now(timezone.utc)
    last = last_calibration(rdb)
    if last and not force and last.get("version") == JUDGE_VERSION and (last.get("human") or {}).get("n"):
        try:
            age_h = (now - datetime.fromisoformat(last["at"])).total_seconds() / 3600
        except (KeyError, TypeError, ValueError):
            age_h = CAL_EVERY_H
        if age_h < CAL_EVERY_H:
            return {"refused": f"this judge ({JUDGE_VERSION}) was calibrated {age_h:.1f} h ago (one run per "
                               f"{CAL_EVERY_H} h); the stored result is shown", "last": last}
    u = lb.usage(ctx, rdb)
    if u["llm_usd"] + 2 * n * CAL_USD_EACH >= float(c["llm_usd_per_day"]):
        return {"refused": f"the robot model budget can't take {2 * n} judge calls today (${u['llm_usd']:.2f} of "
                           f"${float(c['llm_usd_per_day']):.2f} used)", "last": last}
    ask = ask or _asker(ctx, c)
    t0 = now.strftime("%Y-%m-%d %H:%M:%S")
    errors = 0

    def judge(user: str, purpose: str) -> dict | None:
        nonlocal errors
        if errors >= 3:                                  # the model is failing: stop spending
            return None
        try:
            got = parse(ask(user, f"{CAL_PURPOSE}#{purpose}"))
        except Exception as e:                           # noqa: BLE001 - counted, the run goes on
            errors += 1
            return {"error": type(e).__name__}
        return got
    humans = []
    for ex in sample("calibrate", n):
        got = judge(prompt(human_call(ex), {}, seed=free_seed(ex["id"])), f"h-{ex['id']}") or {}
        humans.append({"id": ex["id"], "kind": ex["kind"], "natural": got.get("natural"),
                       "weakest": got.get("weakest"),
                       "fix": clean_fault(got.get("fix"), human_call(ex)) or got.get("error") or ""})
    # robot side: at most n judge calls. A call first scored by THIS prompt is re-scored once (stored vs now); a call
    # scored by an older prompt is scored twice now, so the drift is the judge's own noise, not the prompt change
    robots, left = [], n
    for r in recent_judged(rdb, n):
        same = r["v"] == JUDGE_VERSION
        if left < (1 if same else 2):
            break
        p = prompt(r["transcript"], r["n"], seed=r["call"])
        got = judge(p, f"r{r['call']}") or {}
        again = None if same else (judge(p, f"r{r['call']}b") or {}).get("natural")
        left -= 1 if same else 2
        robots.append({"call": r["call"], "day": r["day"], "old": r["old"], "new": got.get("natural"), "again": again,
                       "weakest": got.get("weakest"), "v": r["v"]})
    pairs = [(x["old"] if x["v"] == JUDGE_VERSION else x["again"], x["new"]) for x in robots]
    pairs = [(a, b) for a, b in pairs if a is not None and b is not None]
    drift = [abs(b - a) for a, b in pairs]
    moved = [x["new"] - x["old"] for x in robots if x["v"] != JUDGE_VERSION and x["new"] is not None]
    try:
        cost = float(ctx.db.scalar("SELECT SUM(cost_usd) FROM spend WHERE note LIKE ? AND ts>=?",
                                   (f"{CAL_PURPOSE}#%", t0), 0.0) or 0.0)
        calls = int(ctx.db.scalar("SELECT COUNT(*) FROM spend WHERE note LIKE ? AND ts>=?",
                                  (f"{CAL_PURPOSE}#%", t0), 0) or 0)
    except Exception:                                    # noqa: BLE001
        cost, calls = None, None
    res = {"at": now.isoformat(timespec="seconds"), "version": JUDGE_VERSION, "model": getattr(ask, "model", None),
           "n": n, "humans": humans, "human": spread([x["natural"] for x in humans]),
           "robots": robots, "robot_old": spread([x["old"] for x in robots if x["new"] is not None]),
           "robot_new": spread([x["new"] for x in robots]),
           "drift": spread(drift), "drift_signed_mean": round(sum(b - a for a, b in pairs) / len(pairs), 1)
           if pairs else None, "moved_10": sum(1 for d in drift if d >= 10),
           "prompt_shift": round(sum(moved) / len(moved), 1) if moved else None, "prompt_shift_n": len(moved),
           "cost_usd": cost, "judge_calls": calls, "errors": errors}
    try:
        rdb.kv_set(CAL_KEY, json.dumps(res))
    except Exception:                                    # noqa: BLE001 - printed anyway
        pass
    return res


def _sp(s: dict) -> str:
    if not s.get("n"):
        return "none scored"
    return (f"median {s['median']:g}, p10 {s['p10']}, p25 {s['p25']}, p75 {s['p75']}, p90 {s['p90']}, "
            f"range {s['min']}-{s['max']} ({s['n']} scored)")


def calibration_text(res: dict | None) -> str:
    if not res:
        return "naturalness judge calibration: none run yet (leadbot voice.robot_natural --report --calibrate 20)"
    if res.get("refused"):
        return f"calibration not run: {res['refused']}\n" + (calibration_text(res["last"]) if res.get("last") else "")
    h, d = res.get("human") or {}, res.get("drift") or {}
    out = [f"== naturalness judge calibration {res.get('at')} (judge {res.get('model') or '?'}, prompt "
           f"{res.get('version')}; {len(res.get('humans') or [])} real exchanges + {len(res.get('robots') or [])} robot "
           "re-scores) ==",
           f"real people (short real exchanges from human_reference.json, speaker A in Sarah's place; target "
           f"{HUMAN_TARGET}-100): {_sp(h)}"]
    kinds: dict = {}
    for x in res.get("humans") or []:
        kinds.setdefault(x["kind"], []).append(x["natural"])
    out.append("  by kind: " + "; ".join(f"{k} " + "/".join("-" if v is None else str(v) for v in vs)
                                         for k, vs in kinds.items()))
    for x in sorted(res.get("humans") or [], key=lambda x: (x["natural"] is None, x["natural"] or 0))[:6]:
        out.append(f"  low: {x['id']} {x['natural']} (weakest {x.get('weakest')}): {x.get('fix') or '-'}")
    out.append(f"robot calls re-scored by the same judge (stored -> now): stored {_sp(res.get('robot_old') or {})}; "
               f"now {_sp(res.get('robot_new') or {})}")
    if d.get("n"):
        out.append(f"  drift (the same call and prompt scored twice): |difference| median {d['median']:g}, p90 "
                   f"{d['p90']}, max {d['max']}; {res.get('moved_10')} of {d['n']} moved 10+ points; signed mean "
                   f"{res.get('drift_signed_mean'):+g} (steady = median {DRIFT_OK} or less)")
    rb = res.get("robots") or []
    if res.get("prompt_shift") is not None:
        out.append(f"  {res['prompt_shift_n']} of {len(rb)} were first scored by an older prompt (each scored twice "
                   f"now): this prompt scores them {res['prompt_shift']:+g} on average against the stored score")
    if rb:
        out.append("  per call (stored -> now[/again]): " + ", ".join(
            f"#{x['call']} {x['old']}->{'-' if x['new'] is None else x['new']}"
            + (f"/{x['again']}" if x.get("again") is not None else "") for x in rb))
    verdict = []
    if h.get("n"):
        verdict.append("humans score LOW: the scale's top is out of reach" if h["median"] < HUMAN_TARGET
                       else "humans land at the top: the scale's 100 is real")
    if d.get("n"):
        verdict.append("re-scores DRIFT: one score is noisy" if d["median"] > DRIFT_OK else "re-scores are steady")
    if verdict:
        out.append("verdict: " + "; ".join(verdict))
    cost = res.get("cost_usd")
    out.append(f"cost: {'?' if cost is None else f'${cost:.4f}'} for {res.get('judge_calls')} judge calls (provider "
               f"llm_robot, inside the robot day budget){'; errors ' + str(res['errors']) if res.get('errors') else ''}")
    return "\n".join(out)


# ---------------------------------------------------------------- SARAH-CALIBRATE: the coach line, in plain words
# For each area: what real people do, then what she does instead. The coach line names the top 2 areas holding her
# back, with her measured numbers next to the human ones where the robots measure them (human_reference.gaps).
HUMAN_DOES = {
    "listening": ("people answer what was just said and ask again when they miss something",
                  "she answers what she thought she heard or goes back to her script"),
    "timing": ("people come in about a second after the other stops and stop when talked over",
               "she comes in late or talks over them"),
    "wording": ("people say a few words at a time and 'Okay' a lot", "her sentences are long and sound read out"),
    "warmth": ("people react to the mood first ('Oh, sorry to hear that')", "she goes past it to her pitch"),
    "repetition": ("people never say the same line twice", "she says the same lines again"),
    "ending": ("people close in a few words ('Okay, you too. Bye.')", "her endings run long or never come"),
    "other": ("people sound like one person talking", "she sounds stitched together"),
}


def _area_numbers(area: str, talk: dict) -> str:
    """Her measured numbers next to the humans' for this area, when the robots measured them (else '')."""
    from .human_reference import stats
    s = stats()
    if area == "wording" and talk.get("sent_median") is not None:
        return (f" (her sentences {_n(talk['sent_median'])} words, {_n(talk.get('over10_pct'))}% over 10; theirs "
                f"{s['sentence_words']['median']}, {s['over_10_words_pct']}% over 10)")
    if area == "timing" and talk.get("gap_median_s") is not None:
        return f" (she replies {_n(talk['gap_median_s'])} s after they stop; their pauses are {s['pause_s']['median']} s)"
    return ""


def _n(x) -> str:
    return f"{x:g}" if isinstance(x, (int, float)) else str(x)


def coach_line(nat: dict, talk: dict | None = None, cal: dict | None = None) -> str:
    """The daily coach's Naturalness line: her median against real people's median on the SAME judge (the stored
    calibration), then, in plain words, what separates her from them in the top 2 areas holding her back."""
    talk = talk or {}
    hm = ((cal or {}).get("human") or {}).get("median")
    head = (f"Naturalness: median {nat['median']}/100 vs a skilled human caller (goal 100, {nat['n']} calls judged; "
            + (f"real people score {_n(hm)} on this judge)" if hm is not None else
               "real people not yet scored on this judge)"))
    areas = [(k, v) for k, v in (nat.get("areas") or []) if k][:2]
    if hm is not None and nat["median"] >= hm:
        return head + "; she is level with real people"
    bits = []
    for k, v in areas:
        people, her = HUMAN_DOES.get(k, HUMAN_DOES["other"])
        bits.append(f"{AREA_WORDS.get(k, k).split(' (')[0]} ({v} call{'s' if v != 1 else ''}): real {people}; "
                    f"{her}{_area_numbers(k, talk)}")
    if not bits:
        return head
    gap = f"her {_n(round(hm - nat['median']))} points below real people" if hm is not None else "her below real people"
    out = head + f". What keeps {gap}: " + " ".join(f"{i + 1}) {b}." for i, b in enumerate(bits))
    fix = ((nat.get("fixes") or [[None, 0]])[0] or [None])[0]
    if fix:
        out += f" Robots' top fix: '{fix}'."
    # SARAH-TEACH's measured gaps the two areas didn't already name (only where she is clearly off)
    from .human_reference import gaps as human_gaps
    named = {k for k, _ in areas}
    rest = [g for g in human_gaps(talk) if not (("sentences" in g or "words" in g) and "wording" in named)
            and not ("replies" in g and "timing" in named)] if nat["median"] < LOW else []
    if rest:
        out += f" Also vs real people on the phone: {', '.join(rest)}."
    return out


# ---------------------------------------------------------------- SARAH-CALIBRATE 7: no names in stored faults
# The lead (18 Dec): never put firm or client names in any stored fault text. The judge quotes what it heard (Ray's #19
# fix named an excluded client, #13 a firm; a robot fix quoted 'oakfield.'), so every fix is cleaned before it is
# stored: known clients (facts.MAY_NAME_CLIENTS), the firm on the call, names said on the call (a capitalised word
# mid-sentence, a one- or two-word answer that isn't a common word) and any other capitalised word that doesn't start
# a sentence or a quote and isn't a plain word -> '[name]'. Over-masking is fine; a name stored is not.
NAME_MASK = "[name]"
SAFE_WORDS = frozenset(w.lower() for w in (
    "I I'm I'll I've I'd AI UK London ConstFix Const Fix Sarah OK Okay Ok Hi Hello Hiya Thanks Thank Yes Yeah Yep No "
    "Nope Sorry Right Sure Great Perfect Bye Goodbye Cheers Got Good Fine Lovely Brilliant Absolutely Excuse Pardon "
    "Did Do Does Is Are Was Were Can Could Would Will Should Shall May Might Must What Who Whom Whose How Why When "
    "Where Which So And But Or If Then Just Let Please Oh Ah Um Er Well Also Now Not Never Always Only First After "
    "Before We We're We've You You'd You're You've Your It It's That That's This There There's They They're He She His "
    "Her Him Me My Our Us Ask Answer Say Said Stop Keep Give Tell Offer Use Reply Confirm Check Acknowledge Mention "
    "Close End Start Repeat Vary Drop Lead Move React Address Respond Explain Shorten Add Make Take Try Wait Hold Go "
    "Come See Look Call Email Send Sounds Sound Speaking Myself Mine Sir Madam Mr Mrs Ms Miss Monday Tuesday Wednesday "
    "Thursday Friday Saturday Sunday January February March April June July August September October November "
    "December Christmas English British Line Team Contractor Contractors Repairs Maintenance Company Firm Manager "
    "Property Block Here Hey Afternoon Morning Evening Today Tomorrow Bad Busy Quick One Two Three Any Anything "
    "Nothing Something Some All Every Each Another Other Agreed True False Gas Damp Mould Leak Leaks Roof").split())
_COMMON_SHORT = frozenset((
    "a an the yes no okay ok yeah yep nope sorry what pardon hello hi hiya right sure thanks thank you bye fine go on "
    "then it is that who this me myself speaking morning afternoon evening good great perfect lovely cheers hang hold "
    "wait one sec second moment busy not now later maybe why how where when which really oh ah um er hmm uh well and "
    "but so of for to in at with from by be been am are was were i we they he she him her us our your my mine its "
    "it's that's there here").split())
_TOKEN = re.compile(r"[A-Za-z][A-Za-z'&.-]*[A-Za-z]|[A-Za-z]")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
OUR_EMAIL = "sales@constfix.co.uk"


def _name_like(tok: str) -> bool:
    t = tok.strip("'.-&")
    return len(t) >= 2 and t.lower() not in SAFE_WORDS and (t[0].isupper() or any(c.isupper() for c in t[1:]))


def names_said(transcript=None, names=()) -> set[str]:
    """Words that are names on this call: the given names (the firm called), known clients, a capitalised word that
    doesn't start a sentence, and a 1-2 word answer from them that isn't a common word ('Urang.', 'oakfield.')."""
    from .. import facts
    out = set()
    for nm in list(names or ()) + list(getattr(facts, "MAY_NAME_CLIENTS", []) or []):
        for w in _TOKEN.findall(str(nm or "")):
            if len(w) >= 3 and w.lower() not in SAFE_WORDS and w.lower() not in ("group", "services", "property",
                                                                                  "estates", "management", "ltd"):
                out.add(w.lower())
    for t in transcript or []:
        if not isinstance(t, dict):
            continue
        text = _EMAIL.sub(" ", str(t.get("text") or ""))            # an address is not a name (masked whole)
        for sent in re.split(r"(?<=[.?!])\s+", text):
            toks = _TOKEN.findall(sent)
            out.update(w.lower().strip("'.-&") for w in toks[1:] if _name_like(w))
            if t.get("who") != "ai" and 1 <= len(toks) <= 2 and all(w.lower().strip("'.") not in _COMMON_SHORT
                                                                    for w in toks):
                out.update(w.lower().strip("'.-&") for w in toks if len(w.strip("'.-&")) >= 3)
    return {w for w in out if w and w not in SAFE_WORDS}


def clean_fault(text, transcript=None, names=()) -> str:
    """A judge's fix with no firm, client or person names left in it (see above)."""
    s = " ".join(str(text or "").split())
    if not s:
        return ""
    # an email address is ours (kept whole) or someone's (masked whole: contact names are never stored)
    s = _EMAIL.sub(lambda m: "\x00" if m.group(0).lower().rstrip(".") == OUR_EMAIL else "[email]", s)
    said = names_said(transcript, names)
    out, pos, start, quote = [], 0, True, False
    for m in _TOKEN.finditer(s):
        gap = s[pos:m.start()]
        if re.search(r"[.?!:;]\s*$", gap) or (pos == 0 and not gap.strip()):
            start = True
        quote = bool(re.search(r"[\"'\u2018\u201c(]\s*$", gap)) and not gap.strip().endswith(("s'",))
        w = m.group(0)
        bare = w.lower().strip("'.-&")
        plain_cap = w[0].isupper() and w[1:] == w[1:].lower()
        if bare in said:
            mask = True
        elif not _name_like(w):
            mask = False
        elif start and not quote and plain_cap:
            mask = False                                 # 'Vary the question...': a sentence's first word
        else:
            mask = True                                  # mid-sentence, a quote's first word, or CamelCase
        out.append(gap + (NAME_MASK if mask else w))
        pos, start = m.end(), False
    out.append(s[pos:])
    return "".join(out).replace("\x00", OUR_EMAIL)


# ---------------------------------------------------------------- SARAH-CALIBRATE 8: said twice, word for word
# The lead (18 Dec): Ray's #1 fault tonight - #20-#22 scored 8-12 because she said the email line again word for word.
# A hard count, no model: any sentence of hers of 5+ words said again verbatim anywhere in the same call (each extra
# time counts 1). Fixed lines count too - Ray hears them twice all the same. Free; robot calls and Ray's calls.
TWICE_MIN_WORDS = 5
_TWICE_SPLIT = re.compile(r"(?<=[.?!])\s+")
_V4_TAG = re.compile(r"\[[a-z ]{2,30}\]\s*", re.I)


def _norm_sentence(x: str) -> str:
    return " ".join(re.findall(r"[a-z0-9@'.]+", x.lower().replace("\u2019", "'"))).strip(" .")


def said_twice(transcript, names=()) -> dict:
    """{'count': extra verbatim repeats of her 5+ word sentences in this call, 'top': [(sentence, times)] - each
    cleaned of names, most repeated first}."""
    from collections import Counter
    seen: Counter = Counter()
    first: dict = {}
    for t in transcript or []:
        if not isinstance(t, dict) or t.get("who") != "ai":
            continue
        for sent in _TWICE_SPLIT.split(_V4_TAG.sub("", str(t.get("text") or "")).strip()):
            k = _norm_sentence(sent)
            if len(k.split()) >= TWICE_MIN_WORDS:
                seen[k] += 1
                first.setdefault(k, sent.strip())
    reps = [(k, v) for k, v in seen.most_common() if v >= 2]
    return {"count": sum(v - 1 for _, v in reps),
            "top": [(clean_fault(first[k][:80], transcript, names), v) for k, v in reps[:2]]}


def said_twice_score(sarah: dict, res: dict) -> None:
    """For loopback.score_row: the robot call's verbatim repeats (n.said_twice, n.said_twice_top)."""
    tr = [t for t in (sarah or {}).get("transcript") or [] if isinstance(t, dict)]
    st = said_twice(tr)
    res.setdefault("n", {})["said_twice"] = st["count"]
    if st["top"]:
        res["n"]["said_twice_top"] = st["top"]


def said_twice_agg(items: list) -> dict:
    """items: [(call id, n)] of scored robot calls -> how many said something twice word for word, the worst."""
    xs = [(cid, int(n.get("said_twice") or 0), (n.get("said_twice_top") or [[None, 0]])[0])
          for cid, n in items if isinstance(n, dict) and n.get("said_twice") is not None]
    if not xs:
        return {"calls": 0}
    worst = sorted(xs, key=lambda x: -x[1])[:3]
    return {"calls": len(xs), "with": sum(1 for _, k, _ in xs if k), "repeats": sum(k for _, k, _ in xs),
            "worst": [(cid, k, top[0]) for cid, k, top in worst if k]}


def said_twice_line(a: dict) -> list[str]:
    if not a.get("calls"):
        return []
    out = (f"said twice word for word (a sentence of {TWICE_MIN_WORDS}+ words, same call): {a['with']} of "
           f"{a['calls']} calls, {a['repeats']} repeats")
    if a.get("worst"):
        out += "; worst: " + ", ".join(f"#{c} x{k}" + (f" '{ex[:60]}'" if ex else "") for c, k, ex in a["worst"])
    return [out]


# ---------------------------------------------------------------- SARAH-CALIBRATE: Ray's own test calls
# The lead (18 Dec): score Ray's real test calls (#20-#23 and every new one) with the same judge, so the board shows a
# real-phone naturalness number next to the robot one. Read-only on voice_calls (the live database); the scores are
# kept in the robot database (kv voice.natural.test_calls), per judge version, so a call is judged once per version.
TEST_KEY = "voice.natural.test_calls"
TEST_MAX = 10
TEST_PURPOSE = "voice_robot_natural_test"


def real_numbers(metrics: dict | None) -> dict:
    """A real call's own measurements in the judge's terms (timing_words): first words, reply gaps."""
    import statistics
    m = metrics if isinstance(metrics, dict) else {}
    out: dict = {}
    if isinstance(m.get("media_to_first_audio_ms"), (int, float)):
        out["first_audio_s"] = round(m["media_to_first_audio_ms"] / 1000, 2)
    gaps = [g for g in (m.get("reply_gaps_s") or []) if isinstance(g, (int, float))]
    if gaps:
        out["gap_median_s"], out["gap_max_s"] = round(statistics.median(gaps), 2), round(max(gaps), 2)
    return out


def test_calls(ctx, limit: int = 300, call_id: int | None = None) -> list[dict]:
    """Ray's test calls where both sides talked, newest first (live database, read-only; robot calls left out).
    Each with the firm on its consent row (names for the scrubber - never printed)."""
    from .loopback import is_robot_token
    import sqlite3
    out = []
    try:
        rows = ctx.db.all("SELECT v.id, v.token, v.started_at, v.transcript, v.metrics, c.company FROM voice_calls v "
                          "LEFT JOIN call_consent c ON c.id = v.consent_id WHERE v.test=1 AND v.state='done' AND "
                          "v.transcript IS NOT NULL" + (" AND v.id=?" if call_id is not None else "") +
                          " ORDER BY v.id DESC LIMIT ?", ((int(call_id),) if call_id is not None else ()) + (int(limit),))
    except sqlite3.Error:                                # no AI calls table yet: no test calls
        rows = []
    for r in rows:
        if is_robot_token(r["token"]):
            continue
        try:
            tr = [t for t in json.loads(r["transcript"] or "[]") if isinstance(t, dict)]
            m = json.loads(r["metrics"] or "{}") or {}
        except (TypeError, ValueError):
            continue
        if judged(tr):
            out.append({"id": int(r["id"]), "at": str(r["started_at"] or "")[:16], "transcript": tr, "metrics": m,
                        "names": [r["company"]] if r["company"] else []})
    return out


def test_scores(rdb) -> dict:
    """{judge version: {call id: score}} of Ray's test calls. Stored fixes are cleaned of names again on the way out
    (scores stored before SARAH-CALIBRATE 7 quoted a client and a firm)."""
    try:
        d = json.loads(rdb.kv_get(TEST_KEY) or "{}")
    except ValueError:
        d = {}
    if not isinstance(d, dict):
        return {}
    for calls in d.values():
        for x in (calls or {}).values() if isinstance(calls, dict) else []:
            if isinstance(x, dict) and x.get("fix"):
                x["fix"] = clean_fault(x["fix"])
    return d


def _judge_test_call(x: dict, ask) -> dict | None:
    """One test call through the judge -> the entry stored (fix cleaned of names, judge version, when)."""
    got = parse(ask(prompt(x["transcript"], real_numbers(x["metrics"]), seed=f"test:{x['id']}"),
                    f"{TEST_PURPOSE}#c{x['id']}"))
    if not got:
        return None
    return {**got, "fix": clean_fault(got.get("fix"), x["transcript"], x.get("names") or ()), "v": JUDGE_VERSION,
            "at": x["at"], "said_twice": said_twice(x["transcript"], x.get("names") or ())["count"]}


def _test_usd_today(ctx) -> float:
    """What the test-call judge spent today (UK day) - its own line: note voice_robot_natural_test#..."""
    from .loopback import _day_start_utc
    try:
        return float(ctx.db.scalar("SELECT SUM(cost_usd) FROM spend WHERE note LIKE ? AND ts>=?",
                                   (f"{TEST_PURPOSE}#%", _day_start_utc(ctx)), 0.0) or 0.0)
    except Exception:                                    # noqa: BLE001
        return 0.0


def after_call(ctx, call_id: int, ask=None, rdb=None, background: bool = False):
    """SARAH-CALIBRATE 7 (the lead, 18 Dec): when a call to Ray's test phone ends, the naturalness judge scores that
    one call - switch voice.score_test_calls (default on; Ray's test phone only, robots are scored already), its own
    cap voice.score_test_calls_usd_per_day ($1) inside the robot day budget. Read-only on voice_calls; the score is
    kept with the others (kv voice.natural.test_calls). Returns the stored entry, or None (off, not Ray's phone, too
    short, capped, no model, already scored by this judge). background: the checks here, the model call in a thread
    (returns the thread, or None when there is nothing to judge)."""
    from . import loopback as lb
    if not ctx.limits.get("voice", "score_test_calls", default=True):
        return None
    if not is_ray_test_call(ctx, call_id):
        return None
    xs = test_calls(ctx, 1, call_id=int(call_id))
    if not xs:
        return None
    rdb = rdb or lb.robot_db(ctx)
    allv = test_scores(rdb)
    done = allv.get(JUDGE_VERSION) or {}
    if str(call_id) in done:
        return done[str(call_id)]
    cap = float(ctx.limits.get("voice", "score_test_calls_usd_per_day", default=1.0) or 0.0)
    c = lb.cfg(ctx)
    if _test_usd_today(ctx) + CAL_USD_EACH > cap or lb.usage(ctx, rdb)["llm_usd"] >= float(c["llm_usd_per_day"]):
        return None
    ask = ask or _asker(ctx, c)
    if not getattr(ask, "available", True):              # no model key here: nothing to judge with
        return None

    def judge():
        got = _judge_test_call(xs[0], ask)
        if not got:
            return None
        allv = test_scores(rdb)                          # re-read: another run may have stored one meanwhile
        allv.setdefault(JUDGE_VERSION, {})[str(call_id)] = got
        rdb.kv_set(TEST_KEY, json.dumps(allv))
        return got
    if not background:
        return judge()
    import threading

    def run():
        try:
            judge()
        except Exception as e:                           # noqa: BLE001 - a score never breaks anything
            _log_error(ctx, call_id, e)
    t = threading.Thread(target=run, name=f"natural-{call_id}", daemon=True)
    t.start()
    return t


def _log_error(ctx, call_id, e) -> None:
    try:
        ctx.db.log_event("voice_error", None, "voice", {"call": int(call_id), "natural": type(e).__name__})
    except Exception:                                    # noqa: BLE001
        pass


def is_ray_test_call(ctx, call_id: int) -> bool:
    """A call to Ray's own test phone (the consent row's 'test' line or the Settings test number), never a firm's,
    never a robot's (session.ray_test_phone, from the stored rows)."""
    from .loopback import is_robot_token
    try:
        r = ctx.db.one("SELECT v.token, v.test, c.line, c.number FROM voice_calls v LEFT JOIN call_consent c ON "
                       "c.id = v.consent_id WHERE v.id=?", (int(call_id),))
    except Exception:                                    # noqa: BLE001
        return False
    if r is None or not r["test"] or is_robot_token(r["token"]):
        return False
    if r["line"] == "test":
        return True
    from .calls import _settings_phone
    num = _settings_phone()
    return bool(num and r["number"] == num)


def after_call_async(ctx, call_id: int, ask=None):
    """after_call with its model call in a background thread: nothing on the call's path waits for the judge, and it
    never raises. Returns the thread (None: nothing to judge)."""
    try:
        t = after_call(ctx, call_id, ask=ask, background=True)
    except Exception as e:                               # noqa: BLE001 - a score never breaks anything
        _log_error(ctx, call_id, e)
        return None
    return t if hasattr(t, "join") else None


def score_test_calls(ctx, n: int, ask=None, rdb=None) -> dict:
    """Judge up to n (<= TEST_MAX) of Ray's test calls this judge version hasn't scored yet, newest first."""
    from datetime import datetime, timezone

    from . import loopback as lb
    n = max(1, min(TEST_MAX, int(n or 0)))
    rdb = rdb or lb.robot_db(ctx)
    c = lb.cfg(ctx)
    allv = test_scores(rdb)
    done = allv.get(JUDGE_VERSION) or {}
    todo = [x for x in test_calls(ctx) if str(x["id"]) not in done][:n]
    res = {"version": JUDGE_VERSION, "new": [], "errors": 0}
    if todo:
        u = lb.usage(ctx, rdb)
        if u["llm_usd"] + len(todo) * CAL_USD_EACH >= float(c["llm_usd_per_day"]):
            res["refused"] = (f"the robot model budget can't take {len(todo)} judge calls today (${u['llm_usd']:.2f} "
                              f"of ${float(c['llm_usd_per_day']):.2f} used)")
            todo = []
    if todo:
        ask = ask or _asker(ctx, c)
        res["model"] = getattr(ask, "model", None)
    t0 = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    for x in todo:
        if res["errors"] >= 3:                           # the model is failing: stop spending
            break
        try:
            got = _judge_test_call(x, ask)
        except Exception:                                # noqa: BLE001 - counted, the run goes on
            res["errors"] += 1
            continue
        if not got:
            continue
        done[str(x["id"])] = got
        res["new"].append(x["id"])
    allv[JUDGE_VERSION] = done
    rdb.kv_set(TEST_KEY, json.dumps(allv))               # (also stores older fixes cleaned of names)
    try:
        res["cost_usd"] = float(ctx.db.scalar("SELECT SUM(cost_usd) FROM spend WHERE note LIKE ? AND ts>=?",
                                              (f"{TEST_PURPOSE}#%", t0), 0.0) or 0.0)
    except Exception:                                    # noqa: BLE001
        res["cost_usd"] = None
    res["calls"] = done
    res["waiting"] = max(0, len([x for x in test_calls(ctx) if str(x["id"]) not in done]))
    return res


def _robot_twice(rdb) -> dict:
    """The newest scored robot calls' stored said-twice counts (free)."""
    items = []
    for r in rdb.all("SELECT id, scores FROM voice_robot_calls WHERE state='done' AND scores LIKE '%\"said_twice\"%' "
                     "ORDER BY id DESC LIMIT 200"):
        try:
            items.append((int(r["id"]), (json.loads(r["scores"] or "{}") or {}).get("n") or {}))
        except ValueError:
            continue
    return said_twice_agg(items)


BOARD_NEWEST = 10


def board_numbers(calls: dict) -> dict:
    """The board's real-phone number: the median of the newest BOARD_NEWEST scored test calls."""
    import statistics
    ids = sorted((int(k) for k, x in (calls or {}).items() if isinstance(x, dict) and x.get("natural")),
                 reverse=True)[:BOARD_NEWEST]
    if not ids:
        return {"ray_calls": 0}
    return {"ray_natural": statistics.median(int(calls[str(i)]["natural"]) for i in ids), "ray_calls": len(ids),
            "ids": ids}


def _robot_median(rdb) -> dict:
    """Robot calls scored by this judge version (free: their stored scores)."""
    xs = []
    for r in rdb.all("SELECT scores FROM voice_robot_calls WHERE state='done' AND scores LIKE ? ORDER BY id DESC "
                     "LIMIT 500", (f'%"v": "{JUDGE_VERSION}"%',)):
        try:
            nat = ((json.loads(r["scores"] or "{}") or {}).get("n") or {}).get("natural") or {}
        except ValueError:
            continue
        if nat.get("v") == JUDGE_VERSION and nat.get("natural"):
            xs.append(int(nat["natural"]))
    return spread(xs)


def test_calls_text(res: dict, rdb=None, twice: dict | None = None) -> str:
    """twice: {call id: said-twice count} recounted from the calls themselves (free); else what was stored."""
    calls = res.get("calls") or {}
    twice = {str(k): v for k, v in (twice or {}).items()}
    out = [f"== Ray's test calls, naturalness on the robots' judge (prompt {res.get('version')}; real phone, real "
           "person) =="]
    if res.get("refused"):
        out.append(f"not scored now: {res['refused']}")
    for cid in sorted(calls, key=lambda k: -int(k)):
        x = calls[cid]
        out.append(f"  #{cid} {x.get('at', '')}: {x.get('natural')}/100{'  (new)' if int(cid) in res.get('new', []) else ''}"
                   f"; top fault: {AREA_WORDS.get(x.get('weakest'), x.get('weakest'))}"
                   + (f" - {x['fix']}" if x.get("fix") else "")
                   + (f"; said twice word for word: {twice.get(cid, x.get('said_twice'))}"
                      if twice.get(cid, x.get("said_twice")) is not None else ""))
    b = board_numbers(calls)
    sp = spread([x.get("natural") for x in calls.values()])
    out.append(f"real-phone naturalness: {_sp(sp)}" if sp.get("n") else "real-phone naturalness: no test call scored "
               "yet")
    if b.get("ray_calls"):                               # SARAH-CALIBRATE 7: what the lead copies onto board/sarah
        out.append(f"board: ray_natural={b['ray_natural']:g} ray_calls={b['ray_calls']} (median of the newest "
                   f"{BOARD_NEWEST} scored test calls: #{', #'.join(str(i) for i in b['ids'])})")
    tw = [twice.get(k, x.get("said_twice")) for k, x in calls.items()]
    tw = [k for k in tw if k is not None]
    if tw:
        out.append(f"Ray's calls with a sentence said twice word for word: {sum(1 for k in tw if k)} of {len(tw)} "
                   f"({sum(tw)} repeats)")
    if rdb is not None:
        rt = _robot_twice(rdb)
        if rt.get("calls"):
            out.extend("robot calls (newest 200 scored), " + x for x in said_twice_line(rt))
        rb = _robot_median(rdb)
        out.append(f"robot calls on the same judge: {_sp(rb)}" if rb.get("n") else
                   "robot calls on the same judge: none scored by this prompt version yet")
    last = (last_calibration(rdb) or {}) if rdb is not None else {}
    if last.get("version") == res.get("version") and (last.get("human") or {}).get("n"):
        out.append(f"real people (short exchanges) on the same judge: median {last['human']['median']:g}")
    if res.get("waiting"):
        out.append(f"{res['waiting']} more test call(s) not yet scored by this judge (run again; at most "
                   f"{TEST_MAX} a run)")
    if res.get("new") or res.get("errors"):
        cost = res.get("cost_usd")
        out.append(f"cost: {'?' if cost is None else f'${cost:.4f}'} for {len(res.get('new') or [])} judged now "
                   f"(provider llm_robot, inside the robot day budget)"
                   + (f"; errors {res['errors']}" if res.get("errors") else ""))
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:          # pragma: no cover - CLI
    import argparse
    ap = argparse.ArgumentParser(prog="python -m leadbot.voice.robot_natural", description="naturalness judge")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--calibrate", type=int, default=None,
                    help=f"run the judge on N real exchanges + N robot re-scores (N <= {CAL_MAX}); else print the last")
    ap.add_argument("--score-test-calls", type=int, default=None,
                    help=f"judge up to N (<= {TEST_MAX}) of Ray's test calls not yet scored by this judge version")
    a = ap.parse_args(argv)
    from ..context import build_context
    from .loopback import robot_db
    ctx = build_context()
    rdb = robot_db(ctx)
    twice = {x["id"]: said_twice(x["transcript"], x.get("names") or ())["count"] for x in test_calls(ctx)}
    if a.score_test_calls:
        print(test_calls_text(score_test_calls(ctx, a.score_test_calls, rdb=rdb), rdb, twice))
        return 0
    if a.calibrate:
        print(calibration_text(calibrate(ctx, a.calibrate)))
    else:
        print(calibration_text(last_calibration(rdb)))
        print(test_calls_text({"version": JUDGE_VERSION, "calls": test_scores(rdb).get(JUDGE_VERSION) or {}}, rdb,
                              twice))
    return 0


if __name__ == "__main__":                               # pragma: no cover
    raise SystemExit(main())
