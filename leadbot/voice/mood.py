"""SARAH-MOOD 18 Dec 2026: how the caller sounds, read from their words AND the length of their turns, so her turn
fits them the way a person's does. Pure code: no extra model call, no new spend.

  read(callers, her) -> Reading(mood, budget, note)
    callers: the caller's lines so far (oldest first); her: her own lines so far.
    mood:   'curt' | 'chatty' | None (more moods are added lesson by lesson, see NOTES-sarahmood.md)
    budget: the most words her turn should run this time (session lowers limits voice.turn_max_words to it), or None
    note:   one short line for the model (session._notes), or None

What real people do (AIxBlock home-service calls, 4,000 sampled, numbers only - nothing copied; see
NOTES-sarahmood.md): after a one- or two-word answer, the asker's next turn is median 8 words (p75 14); after an
answer of 15 words or more it is median 10 (p75 20). People follow the other side's length a little, and stay short
either way. Sarah on robot calls #266-#308: median 14 words after a curt answer, 21-25 after a longer one.

Matching mood is for comfort and clarity, never for pressure: no note says to push, flatter or hurry anyone, and
nothing here touches the AI disclosure, the AI answer, the persona gates or the close.
limits voice.mood: true | robot (the default: robot calls only, measured before a real caller hears it) | false.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

CURT_MAX_WORDS = 3            # 'Yeah.' 'Okay.' 'Go on.' 'Block management.'
CHATTY_MIN_WORDS = 15         # a long, friendly turn
CURT_BUDGET = 14              # real calls: the asker's next turn after a 1-2 word answer is <= 14 words 3 times in 4
QUESTION_ROOM = 6             # words kept for her question: a statement before it is cut at a comma past budget - 6
STATEMENT_MIN = 8             # ... but never below this (shorten() never leaves a fragment; it keeps 5+ words)
_WORD = re.compile(r"[A-Za-z0-9']+")
# a short line that is a question, a greeting, a goodbye or her name / who - other code handles those
_NOT_CURT = re.compile(r"(?i)\?|\b(?:hello|hi|hiya|bye|goodbye|who|what|sarah|sorry|pardon)\b")


def words(text: str | None) -> int:
    return len(_WORD.findall(str(text or "")))


@dataclass(frozen=True)
class Reading:
    mood: str | None = None
    budget: int | None = None
    note: str | None = None


NOTE = {
    "curt": "They're answering in a word or two: keep yours short too - one short line and one question, about a "
            "dozen words in all.",
    "chatty": "They're chatty and friendly: be a touch warmer - react to one thing they said, in a few words - then "
              "steer back with one question. No extra length.",
}
BUDGET = {"curt": CURT_BUDGET}


def _curt(last: str, before: str | None) -> bool:
    """A reply of a word or two (not a question, a greeting or 'who's this'), and the one before it short too."""
    return 0 < words(last) <= CURT_MAX_WORDS and not _NOT_CURT.search(last) and \
        (before is None or words(before) <= 5)


def _chatty(last: str) -> bool:
    """A long turn that tells her things and asks nothing: 15+ words with no question in them (a long turn that ends
    in a question is them pressing for an answer, not chatting)."""
    return words(last) >= CHATTY_MIN_WORDS and "?" not in last


def read(callers: list[str] | None, her: list[str] | None = None) -> Reading:
    """The mood of the caller's last turn, the most words her reply should run, and the note for the model."""
    lines = [" ".join(str(x or "").split()) for x in (callers or []) if str(x or "").strip()]
    if not lines:
        return Reading()
    last, before = lines[-1], (lines[-2] if len(lines) > 1 else None)
    m = "curt" if _curt(last, before) else "chatty" if _chatty(last) else None
    if m is None:
        return Reading()
    return Reading(m, BUDGET.get(m), NOTE[m])

