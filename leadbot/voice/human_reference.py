"""SARAH-TEACH 18 Dec 2026 (Ray 23:58 Tbilisi: the robot teachers should learn from REAL human phone calls, so they
coach Sarah toward how real people talk). Reference material for the TEACHERS only: the robot callers (GameMind /
BugMind system prompts), the naturalness judge (robot_natural) and the daily coach line (loopback.coach). Sarah's own
model is not retrained, and these lines are NEVER put in her prompt, her fixed lines or her example bank (a test pins
that no Sarah-side module imports this file and no line appears in her prompt).

Source: AIxBlock CallCenterEN, subset home_service_inbound - 11,407 real US home-service phone calls (people ringing
glass, appliance, plumbing and similar firms), licensed CC BY-NC 4.0 and used by ConstFix with AIxBlock's permission
(per Ray, 17 Dec 2026). The set's own redaction had already replaced names, companies, numbers and addresses with tags
([PERSON_NAME] ...); any exchange with a tag, a digit or a number was left out. The set has no speaker labels: speakers
were split from punctuation and pause timing, and only exchanges whose turns clearly alternate were kept (A and B are
two different people). Words are verbatim; a turn may be cut to whole sentences, casing and punctuation are tidied in a
few places. `src` traces each exchange back to the set (file id prefix @ start ms). The insurance_outbound subset
(US Medicare telemarketing) is NOT used.

STATS were measured on 1,998 of the calls (sentences median 5 words, 75% <= 10, 90% <= 16; 'Okay' about 4x any other
short reaction; pauses of 0.7-4 s median 1.24 s; ~182 words a minute). The calls are American: the teachers take the
rhythm from them (short sentences, quick reactions, mishearing, corrections, details given bit by bit), never the
accent, the words or the business. Sounding like these people never means claiming to be one: Sarah says she's an AI
whenever that is the rule, and that is never a fault."""
from __future__ import annotations

import json
import random
import re
import statistics
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).with_name("human_reference.json")
KINDS = ("acknowledging", "detail", "correcting", "confused", "busy", "warmth", "greeting", "ending")


@lru_cache(maxsize=1)
def load() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))


def stats() -> dict:
    return load()["stats"]


def exchanges(kind: str | None = None) -> list[dict]:
    return [e for e in load()["exchanges"] if kind is None or e["kind"] == kind]


def sample(seed, n: int = 3, kinds=None) -> list[dict]:
    """n exchanges for one call, the same for the same seed (the call id), each of a different kind while kinds last."""
    rng = random.Random(f"sarahteach:{seed}")
    pool = [k for k in (kinds or KINDS) if exchanges(k)]
    rng.shuffle(pool)
    out = []
    for k in pool[:n]:
        out.append(rng.choice(exchanges(k)))
    rest = [e for e in exchanges() if e not in out and (kinds is None or e["kind"] in kinds)]
    while len(out) < n and rest:
        out.append(rest.pop(rng.randrange(len(rest))))
    return out


def fmt(ex: dict) -> str:
    return "\n".join(f"{who}: {text}" for who, text in ex["lines"])


def numbers_text() -> str:
    """The measured numbers, in a sentence a model can use."""
    s = stats()
    sw, p = s["sentence_words"], s["pause_s"]
    return (f"Measured on {s['calls_measured']:,} real phone calls: sentences median {sw['median']} words, 75% of them "
            f"{sw['p75']} words or fewer, 90% {sw['p90']} or fewer; the commonest short reactions are "
            + ", ".join(f"'{r}'" for r in s["reactions"][:6])
            + f" ('{s['reactions'][0]}' about {s['okay_times_next']}x more than any other); pauses between turns "
            f"median {p['median']} s (most {p['p25']}-{p['p75']} s); about {s['speech_wpm']} words a minute.")


def judge_block(seed) -> str:
    """For the naturalness judge: the numbers + 3 real exchanges picked for this call (seed = the robot call id)."""
    ex = "\n\n".join(fmt(e) for e in sample(seed, 3))
    return ("HOW REAL PEOPLE TALK ON THE PHONE (the yardstick for 100). " + numbers_text() + "\n"
            "Three real exchanges (US home-service calls; A and B are two different people). Judge Sarah's rhythm, "
            "sentence length, reactions and listening against them - not the accent, the words or the business:\n"
            + ex)


CALLER_RULES = (
    "TALK LIKE A REAL CALLER (from real phone calls; keep your British English, and the mood and style you were "
    "given come first):\n"
    "- Short turns: about half your sentences 5 words or fewer, three in four 10 or fewer. A turn can be just "
    "'Okay.', 'Yeah.', 'Right.', 'Sure.' or 'Sorry?'.\n"
    "- React first ('Okay.', 'Oh, right.'), then answer - or don't answer at all if you're not interested.\n"
    "- Now and then cut in or correct her ('No, it's ...', 'Sorry, what?'), and ask again when something was "
    "unclear or you misheard it.\n"
    "- Give details bit by bit, only when asked - never your whole situation in one go.\n"
    "- You may drift off topic for a moment (what's going on around you, the last contractor), then come back.\n"
    "- You're busy and a bit distracted: hold on a sec, someone's at the door, you need to go soon.")


def card_seed(card: dict | None):
    """A stable seed for a persona card when the robot call id isn't known (tests, a card used outside a call)."""
    c = card or {}
    return f"{c.get('key') or ''}|{c.get('email') or ''}"


def caller_block(seed) -> str:
    """For the model-played robot callers: how real callers talk + 2 real exchanges for the feel (seed = call id)."""
    ex = "\n\n".join(fmt(e) for e in sample(seed, 2))
    return (CALLER_RULES + "\nTwo real exchanges, for the feel only (US calls, A and B are two different people; never "
            "copy their words, facts or accent):\n" + ex)


# ---------------------------------------------------------------- Sarah's own numbers, for the coach
_SENT = re.compile(r"(?<=[.?!])\s+")
_TAG = re.compile(r"\[[a-z ]{2,30}\]\s*", re.I)


def _norm(s: str) -> str:
    return " ".join(re.findall(r"[a-z0-9@.']+", str(s or "").lower())).strip(" .")


def measure(transcript: list, fixed=()) -> dict | None:
    """Sarah's sentences on one call, counted the way the human numbers were (split at . ? !): median words, the share
    over 10 words, p90. Sentences of Ray's fixed lines (fixed: script.APPROVED_TEXTS) are left out - they can't change.
    None when she said fewer than 3 sentences of her own."""
    fx = {_norm(s) for t in fixed if t for s in _SENT.split(str(t).strip())}
    lens = []
    for t in transcript or []:
        if not isinstance(t, dict) or t.get("who") != "ai":
            continue
        for s in _SENT.split(_TAG.sub("", str(t.get("text") or "")).strip()):     # v4 tags ([softly]) aren't words
            k = len(s.split())
            n = _norm(s)
            if not k or not n or n in fx:
                continue
            lens.append(k)
    if len(lens) < 3:
        return None
    lens.sort()
    return {"sentences": len(lens), "sent_median": statistics.median(lens),
            "over10_pct": round(100 * sum(1 for k in lens if k > 10) / len(lens)),
            "sent_p90": lens[min(len(lens) - 1, int(len(lens) * 0.9))]}


def aggregate(items: list, gap_median_s=None) -> dict:
    """The day's calls: medians of the per-call numbers (+ the line's reply-gap median)."""
    xs = [i for i in items if isinstance(i, dict) and i.get("sentences")]
    out: dict = {"calls": len(xs)}
    if xs:
        for k in ("sent_median", "over10_pct", "sent_p90"):
            out[k] = round(statistics.median(float(i[k]) for i in xs), 1)
    if gap_median_s is not None:
        out["gap_median_s"] = gap_median_s
    return out


def _n(x) -> str:
    return f"{x:g}" if isinstance(x, (int, float)) else str(x)


def gaps(talk: dict, all_of_them: bool = False) -> list[str]:
    """Where Sarah is off the human numbers, worst-first, in a few words each ('her sentences 14 words vs humans 5').
    Only real gaps (beyond a small margin) unless all_of_them."""
    s = stats()
    sw, p = s["sentence_words"], s["pause_s"]
    out = []
    if talk.get("sent_median") is not None and (all_of_them or talk["sent_median"] >= sw["median"] + 2):
        out.append(f"her sentences {_n(talk['sent_median'])} words vs humans {sw['median']} (median)")
    if talk.get("over10_pct") is not None and (all_of_them or talk["over10_pct"] >= s["over_10_words_pct"] + 10):
        out.append(f"{_n(talk['over10_pct'])}% of hers over 10 words vs humans {s['over_10_words_pct']}%")
    if talk.get("gap_median_s") is not None and (all_of_them or talk["gap_median_s"] >= p["median"] * 1.25):
        out.append(f"her replies {_n(talk['gap_median_s'])} s after they stop vs humans' pauses {p['median']} s")
    return out


def summary_line(talk: dict) -> list[str]:
    """For --summary: Sarah's numbers next to the human ones, every time there are any."""
    if not talk.get("calls") and talk.get("gap_median_s") is None:
        return []
    return [f"vs real people on the phone ({talk.get('calls', 0)} calls measured; her own sentences, fixed lines not "
            "counted): " + "; ".join(gaps(talk, all_of_them=True))]
