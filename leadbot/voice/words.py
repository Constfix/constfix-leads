"""SARAH-WORDS 18 Dec: the wording of Sarah's own MODEL sentences, after check_reply / script.british and the
SARAH-STYLE reply shape, before the voice (limits voice.words_tidy: true, 'robot' (default: robot calls only) or false).

Measured on robot calls since #266 against 11,407 real home-service calls (AIxBlock; counts only, no sentence from
the set is used anywhere): see NOTES-sarahwords.md. What this does, one lesson at a time:
  1. AI tells the earlier filters let through ('I appreciate that', 'Just to confirm', "That's a great question",
     'makes total sense', 'rest assured', 'feel free to', 'ensure' ...) become what a British office caller says, or
     go; the clause goes, the point stays.

Never touched (the sentence is returned as it came): Ray's fixed lines (APPROVED_TEXTS, RAY_PROMPT - they never pass
through here anyway), anything about being an AI / automated / an assistant / a real person, the opt-out and do-not-
call words, the sales email. The first reaction of a reply ('Fair enough.', 'Got it.') is the ACKS lane's: nothing
here changes it. Nothing is invented: words are only dropped or swapped for a plainer word with the same meaning.
"""
from __future__ import annotations

import re

# ---------------------------------------------------------------- never touched
_PROTECT = re.compile(
    r"(?i)\b(?:a\.?i\.?|artificial|automated|assistant|virtual|robot|bot|recording|recorded|machine|human|"
    r"(?:real|actual|a|not a) person|computer)\b|"
    r"\btake (?:you|your (?:number|details)) off\b|\boff (?:our|the|your) (?:list|system|database)\b|"
    r"\b(?:didn'?t|won'?t|not|never|don'?t|stop) (?:to )?(?:call|ring|contact) (?:you )?again\b|"
    r"\bdo[- ]not[- ]call\b|\bopt(?:-| )?out\b|\bsales (?:at|@) ?const ?fix\b|sales@")


def _norm(s: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9' ]", " ", (s or "").lower()).split())


def protected(text: str | None) -> bool:
    """A sentence the tidy never changes: the AI truth / disclosure, the opt-out, the email, or a piece of one of Ray's
    fixed lines (APPROVED_TEXTS, RAY_PROMPT)."""
    t = str(text or "")
    if _PROTECT.search(t):
        return True
    n = _norm(t)
    if not n:
        return False
    from . import script
    fixed = [_norm(x) for x in tuple(script.APPROVED_TEXTS) + (script.RAY_PROMPT,) if x]
    return any(n == x or (len(n.split()) >= 3 and n in x) for x in fixed)


# ---------------------------------------------------------------- 1. AI tells
# (pattern, replacement); applied in order, case kept at a sentence start. '' drops the clause.
_TELLS = tuple((re.compile(rx, re.I), rep) for rx, rep in (
    # "That's a great question." / "What a good question, ..." (a bare 'Great question.' at the start is the reaction
    # slot: script.british already drops it)
    (r"(?:^|(?<=[.!?,]\s))(?:that'?s|that is|what|it'?s|it is|such) (?:a |such a )?(?:really |very |super )?"
     r"(?:great|good|excellent|brilliant|smart|important) (?:question|point)(?: to ask)?[.!,:]?(?:\s+|$)", ""),
    (r"\bthanks? (?:you )?(?:so much |very much )?for (?:the |that |such a )?(?:great|good) question\b[.!,]?\s*", ""),
    # 'I appreciate that' -> 'thanks for that' (British: 'thanks', not the call-centre 'I appreciate')
    (r"\bI (?:really |do |truly |totally |genuinely )?appreciate (?:that|it|this)(?! you)\b", "thanks for that"),
    (r"\bI (?:really |do |truly |genuinely )?appreciate you (?:taking|giving)\b", "thanks for taking"),
    (r"\bI (?:really |do |truly |genuinely )?appreciate you(?:'re| are)? (\w+ing)\b", r"thanks for \1"),
    (r"\bI (?:really |do |truly |genuinely )?appreciate your\b", "thanks for your"),
    (r"\bI (?:really |do |truly |genuinely )?appreciate the\b", "thanks for the"),
    (r"\bI (?:really |do |truly |genuinely )?appreciate (?=how|that you|you'?re|it'?s|you'?ve)", "I know "),
    (r"\b(?:I )?appreciate it\b", "thanks"),
    # 'Just to confirm' -> 'Just to check' (the read-back itself is code; this is her own check)
    (r"\bjust to (?:confirm|clarify)\b", "just to check"),
    (r"\b(can|could|may) I (?:just )?(?:confirm|clarify)\b", r"\1 I just check"),
    (r"^(?:so,? )?to (?:confirm|clarify),\s*", "Just to check, "),
    # 'I completely understand.' -> 'That makes sense.' (only the whole clause: 'I understand why ...' stays)
    (r"\bI (?:completely |totally |fully |do |really |absolutely )?understand(?= *(?:[.,!;]|$| and\b| but\b| so\b))",
     "that makes sense"),
    (r"\bthat makes (?:total|complete|perfect|a lot of) sense\b|\bmakes (?:total|complete|perfect) sense\b",
     "makes sense"),
    (r"\b(?:that'?s )?(?:totally|completely) (?:fair|understandable)\b", "fair enough"),
    (r"^really fair\b", "fair enough"),                 # script.british makes 'Totally fair.' 'Really fair.'
    (r"\b(that'?s|it'?s|that is|it is) really (fine|okay|ok|fair)\b", r"\1 \2"),
    # service-desk stock phrases
    (r"\brest assured,?\s*", ""),
    (r"\b(?:please )?feel free to\b", "you can"),
    (r"\b(?:please )?(?:don'?t|do not) hesitate to\b", "just"),
    (r"\bthank(?:s| you)(?: so much| very much)? for sharing(?: that| this| all that)?\b", "thanks for that"),
    (r"\bthank(?:s| you)(?: so much| very much)? for your patience\b", "thanks for bearing with me"),
    (r"\b(?:I'?m )?(?:always )?happy to help(?: with that)?[.!,]?\s+(?=\S)", ""),
    (r"\bif you have any (?:other |further )?questions\b", "if there's anything else"),
    # written-English connectors nobody says on the phone
    (r"^(?:that (?:being )?said|having said that|with that (?:being )?said),?\s*", "but "),
    (r"^(?:additionally|in addition),?\s*", "also, "),
    (r"^(?:furthermore|moreover),?\s*", "and "),
    (r"^however,\s*", "but "),
    (r"\bensures\b", "makes sure"), (r"\bensuring\b", "making sure"), (r"\bensured\b", "made sure"),
    (r"\bensure\b", "make sure"),
    (r"\bassist(?:ing)? (?:you )?with\b", "help with"), (r"\bassist you\b", "help you"),
    (r"\bregarding\b", "about"), (r"\butili[sz](?:e|ing)\b", "use"), (r"\bprior to\b", "before"),
    (r"\bin order to\b", "to"), (r"\bcommenc(?:e|ing)\b", "start"),
    (r"\b(?:a )?(?:wide|full|broad|whole) range of\b", "all sorts of"),
    (r"\b(?:we )?pride ourselves on\b", "we're good at"),
))


def ai_tells(text: str) -> str:
    """Lesson 1: "I appreciate that, and just to confirm, you look after contractors?" -> 'Thanks for that, and just
    to check, you look after contractors?'; "That's a great question. We're insured with Zurich." -> "We're insured
    with Zurich."; 'Rest assured, we send photos.' -> 'We send photos.'"""
    t = text
    for rx, rep in _TELLS:
        t = rx.sub(rep, t)
    return t


# ---------------------------------------------------------------- the tidy step
def _clean(t: str) -> str:
    t = " ".join(t.split())
    t = re.sub(r"\s+([,.!?;:])", r"\1", t)
    t = re.sub(r"([,;:])\s*([,.!?;:])", r"\2", t)
    t = re.sub(r"^[,;:.\s]+", "", t)
    t = re.sub(r"((?<!\.\.)[.!?]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), t)
    t = t[:1].upper() + t[1:] if t else t
    if t and not re.search(r"[A-Za-z]{2}", t):
        return ""
    return t


class Tidy:
    """One model turn's wording tidy, sentence by sentence as the reply streams (built per turn from the call's
    transcript, like style.TurnStyle; it keeps no state between turns)."""

    def __init__(self, transcript: list | None = None):
        self.mine = [str(t.get("text") or "") for t in (transcript or []) if t.get("who") == "ai"]
        self.changed = 0

    def sentence(self, words: str) -> str:
        """The sentence as she says it ('' = nothing of it is said)."""
        if not words or protected(words):
            return words
        t = ai_tells(words)
        if t == words:
            return words
        out = _clean(t)
        self.changed += 1
        return out


def tidy(words: str, transcript: list | None = None) -> str:
    """One sentence, outside a turn (tests, replays)."""
    return Tidy(transcript).sentence(words)
