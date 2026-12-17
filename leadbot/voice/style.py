"""How Sarah's own words sound (STYLE 17 Dec; Ray's benchmark 'Erica': a short reaction first ('Oh, fair enough.'),
an 'um' right after it on most turns, plain friendly British office words, questions that rise, short turns).

Code on each MODEL sentence as it streams (session.hear_stream), never on Ray's fixed lines, the opening, the AI
lines, the read-back or the PECR close - those never pass through here. Meaning never changes; nothing is invented:
  - contractions forced ('do not' -> 'don't', 'we are happy' -> 'we're happy'; never at a clause end: 'Yes, we are.');
  - plain words: no sales polish ('solutions', 'I'd be happy to', 'we'd love to', 'absolutely', 'I hear you' ...), and
    '!' becomes '.' (a calm office voice, not hype) - at most one short reaction a call keeps its '!';
  - a question written without '?' ('Could you spell that for me.') gets one, so the voice lifts at the end;
  - reactions: never the same one twice in a call ('Brilliant.' on every turn is the tell) - a fresh one of the same
    kind (a positive one only replaces a positive one: no warmth nobody earned), else none;
  - 'um': on about um_rate of her model turns, right after the reaction ('Fair enough. Um, how do ...?'), never two
    turns running (um_run), never in a check of what they said, next to a fact / email / number, in a goodbye, when
    they're busy or annoyed, or in the AI line;
  - a light emotion tag on the reaction now and then ('[warmly] Oh, lovely.'): only v4 speaks it (the voice layer
    strips it on Flash); never on a fixed line, never next to a fact;
  - fake familiarity or urgency ('good to speak to you again', 'only a few slots left') is never said.
score(): the style counts for voice.simulate (words / reactions / ums / questions per turn, salesy words, openers ...).
Settings: limits voice.style (on/off), style_um_rate, style_um_run, style_tag_rate, style_exclaim, turn_max_words
(with the style on: the words after which a turn stops at its next sentence end - TALK-FIX's 25 by default).
"""
from __future__ import annotations

import re

DEFAULTS = {"style": True, "style_um_rate": 0.6, "style_um_run": 1, "style_tag_rate": 0.34, "style_exclaim": 1,
            "turn_max_words": 25}


def settings(cfg: dict | None) -> dict:
    """limits voice.style* (a dict like limits['voice']); missing or bad values -> DEFAULTS, clamped."""
    c = dict(DEFAULTS)
    for k in DEFAULTS:
        v = (cfg or {}).get(k)
        if v is not None and v != "":
            c[k] = v
    on = c["style"]
    c["style"] = not (on is False or str(on).strip().lower() in ("false", "off", "0", "no"))

    def num(k, lo, hi, kind=float):
        try:
            return max(lo, min(hi, kind(c[k])))
        except (TypeError, ValueError):
            return kind(DEFAULTS[k])
    c["style_um_rate"] = num("style_um_rate", 0.0, 1.0)
    c["style_um_run"] = num("style_um_run", 0, 3, int)
    c["style_tag_rate"] = num("style_tag_rate", 0.0, 1.0)
    c["style_exclaim"] = num("style_exclaim", 0, 3, int)
    c["turn_max_words"] = num("turn_max_words", 12, 40, int)
    return c


# ---------------------------------------------------------------- contractions
_SUBJ_SKIP = r"(?<!\bhow )(?<!\bwhat )(?<!\bwho )(?<!\bwhere )(?<!\bwhich )(?<!\bwhen )(?<!\bwhy )(?<!\bhere )" \
             r"(?<!\bthere )(?<!\bas )(?<!\bthan )(?<!\bwhatever )(?<!\bwhoever )"
_NEG = (("do not", "don't"), ("does not", "doesn't"), ("did not", "didn't"), ("is not", "isn't"),
        ("are not", "aren't"), ("was not", "wasn't"), ("were not", "weren't"), ("cannot", "can't"),
        ("can not", "can't"), ("will not", "won't"), ("would not", "wouldn't"), ("could not", "couldn't"),
        ("should not", "shouldn't"), ("have not", "haven't"), ("has not", "hasn't"), ("had not", "hadn't"))
# subject + be / will / would: only when a word follows ('we are happy' -> 'we're happy'; 'Yes, we are.' stays) and
# never after how / what / who ... ('that's how it is with them', 'who you are' stay)
_SUBJ = (("i am", "I'm"), ("you are", "you're"), ("we are", "we're"), ("they are", "they're"), ("it is", "it's"),
         ("that is", "that's"), ("there is", "there's"), ("what is", "what's"), ("who is", "who's"),
         ("here is", "here's"), ("where is", "where's"), ("he is", "he's"), ("she is", "she's"),
         ("i will", "I'll"), ("we will", "we'll"), ("you will", "you'll"), ("they will", "they'll"),
         ("it will", "it'll"), ("that will", "that'll"), ("i would", "I'd"), ("we would", "we'd"),
         ("you would", "you'd"), ("they would", "they'd"))
_WH = ("what", "who", "where", "here", "there")
_NOT_PRON = r"(?!\s+(?:it|that|this|he|she|they|you|we|there|i)\b)"      # 'What is it?' / 'Who is that?' stay
_PERFECT = r"(?:been|got|had|done|seen|sent|spoken|heard|made|put|added|asked|noted|written|passed|told|tried|used|" \
           r"worked|found|already|just|never|ever)"
_CONTRACT = tuple(                                      # subjects first: 'they are not' -> "they're not"
    [(re.compile(r"(?i)" + _SUBJ_SKIP + r"\b" + a.replace(" ", r"\s+") + r"\b" + (_NOT_PRON if a.split()[0] in _WH
                                                                                    else "") + r"(?=\s+[a-z])"), b)
     for a, b in _SUBJ] +
    [(re.compile(r"(?i)" + _SUBJ_SKIP + r"\b(i|we|you|they)\s+have\b(?=\s+" + _PERFECT + r"\b)"), r"\1've")] +
    [(re.compile(r"(?i)\b(should|would|could|must)\s+have\b(?=\s+(?:been|done|said|had|got|seen|sent|asked|known|"
                 r"called|rung|told|mentioned|made|put|checked|explained)\b)"), r"\1've")] +
    [(re.compile(r"(?i)\b" + a.replace(" ", r"\s+") + r"\b"), b) for a, b in _NEG])


def _keep_case(rep: str):
    def f(m):
        out = m.expand(rep)
        return out[:1].upper() + out[1:] if m.group(0)[:1].isupper() else out
    return f


def contract(text: str) -> str:
    """'We are happy to' -> 'We're happy to', 'we do not' -> 'we don't'; 'Yes, we are.' / 'who you are' stay."""
    t = text or ""
    for rx, rep in _CONTRACT:
        t = rx.sub(_keep_case(rep), t)
    return re.sub(r"\bi(?=')", "I", t)


# ---------------------------------------------------------------- plain words (on top of script.british)
_PLAIN = tuple((re.compile(rx, re.IGNORECASE), rep) for rx, rep in (
    (r"\b((?:repairs?|maintenance|property|building|facilities)(?: and (?:repairs?|maintenance))?) solutions\b", r"\1"),
    (r"\bI(?:'d| would) be (?:more than )?(?:happy|glad|delighted) to\b", "I can"),
    (r"\b(we|I)(?:'d| would) love to\b", r"\1'd like to"),
    (r"\b(we|I)(?:'d| would) love (?:it )?if\b", r"\1'd like it if"),
    (r"\bpartner(?:ing)? with\b", "work with"), (r"\bseamless(?:ly)?\b", "easy"),
    (r",?\s*\bI hear you\b,?", ","), (r"\bthanks? (?:you )?(?:so much )?for confirming(?: that)?\b", "thanks"),
    (r"\bI guess\b", "I suppose"), (r"\breal quick\b", "quickly"), (r"\banytime\b", "any time"),
    (r"\bwonderful\b", "lovely"), (r"\bfolks\b", "people"), (r"\byou bet\b", "of course"),
    (r"^(\s*(?:oh|yeah|yes|ah),?\s+)absolutely\b", r"\1of course"),
    (r"^\s*absolutely[,.!]?\s*$", "Of course."), (r"^\s*absolutely[,.!]\s*", "Of course, "),
    (r",?\s*\babsolutely\b", ""),
    (r"\bhigh[- ]quality (?=service|work)", ""), (r"\btop[- ]notch\b", "good"),
))


def plain(text: str) -> str:
    """No sales polish: 'repairs and maintenance solutions' -> 'repairs and maintenance', "I'd be happy to" -> 'I can',
    "we'd love to" -> "we'd like to", 'absolutely' gone, 'I hear you' gone ..."""
    t = text or ""
    for rx, rep in _PLAIN:
        t = rx.sub(rep, t)
    t = re.sub(r"\s+([,.!?])", r"\1", " ".join(t.split()))
    t = re.sub(r",\s*([.!?])", r"\1", t)
    t = re.sub(r"^[,\s]+", "", t)
    return t[:1].upper() + t[1:] if t else t


# never said by her (rules: no fake familiarity, no fake urgency): the clause - or the sentence - goes
FAKE = re.compile(
    r"(?i)\b(?:(?:good|nice|lovely|great) to (?:speak|talk|hear from) (?:to |with )?you again|(?:speak|talk) to you again|"
    r"how have you been|as (?:we|I) (?:discussed|mentioned|promised|agreed) (?:before|last time|earlier|previously)|"
    r"last time we spoke|you might remember (?:me|us)|remember (?:me|us)\?|"
    r"(?:only|just) (?:got |have )?(?:a few|a couple of|one|two|three|limited) (?:slots?|spaces?|places?|spots?|"
    r"openings?)(?: left| remaining| available)?|(?:slots?|spaces?|spots?) (?:left|remaining) (?:this|next)|"
    r"(?:filling|booking) up (?:fast|quickly)|limited time|this week only|today only|act (?:now|fast)|"
    r"before (?:it'?s|they'?re) gone|(?:high|huge) demand|(?:won'?t|don'?t) want to miss (?:out|this)|"
    r"spaces? (?:are )?(?:going|limited)|last chance)\b")


def fake(text: str | None) -> bool:
    return bool(FAKE.search(text or ""))


# ---------------------------------------------------------------- questions rise
_ASKS = re.compile(r"(?i)^(?:(?:so|and|um|oh|ah|right|okay|sorry|yeah)\W+){0,3}"
                   r"(?:(?:could|would|can|do|does|did|is|are|shall|have|has|will|should)\s+(?:you|we|they|it|there|"
                   r"that|i|your|the|someone|anyone|somebody)\b|(?:who|what|which|where|when|how)(?:'s|\s+(?:is|are|"
                   r"do|does|did|would|could|should|can|will|was|were)\b))")


def ask_rises(sentence: str) -> str:
    """'Could you spell that for me.' -> 'Could you spell that for me?' (the voice lifts on '?')."""
    s = (sentence or "").rstrip()
    if s.endswith(".") and not s.endswith("..") and _ASKS.match(s) and len(s.split()) >= 3:
        return s[:-1] + "?"
    return sentence


# ---------------------------------------------------------------- reactions
# kinds: a reaction is only ever swapped for one of the same kind (never warmer than the one the model chose)
GOOD = ("Oh, lovely.", "Oh nice, okay.", "Great.", "Brilliant.", "Perfect.")
UNDERSTAND = ("Fair enough.", "Ah, right.", "That makes sense.", "Oh, okay.", "Ah, I see.", "Oh right, okay.")
NEUTRAL = ("Got it.", "Okay.", "Right.", "Sure.")
EASY = ("No worries.", "Of course.", "No problem.", "Sure.")
_KIND = {}
for _kind, _xs in (("good", GOOD), ("understand", UNDERSTAND), ("neutral", NEUTRAL), ("easy", EASY)):
    for _x in _xs:
        _KIND.setdefault(" ".join(re.sub(r"[^a-z ]", " ", _x.lower()).split()), _kind)
_REACT = re.compile(
    r"(?i)^\s*(?P<r>oh,? lovely|lovely|oh nice,? okay|oh nice|great|oh,? great|brilliant|perfect|fair enough|"
    r"oh,? fair enough|yeah,? fair enough|ah,? right|that makes sense|makes sense|yeah,? makes sense|oh,? okay|"
    r"ah,? okay|ah,? i see|i see|oh right,? okay|oh,? right|got it|okay|ok|right|sure|no worries(?: at all)?|"
    r"of course|course|no problem(?: at all)?|ah,? that'?s a pain|oh no|ah,? no worries|mm,? okay|yeah)"
    r"(?P<p>[.!,]|\s[-\u2013\u2014](?=\s)|$)(?=\s|$)")
_FREE = {"okay", "ok", "right", "yeah", "sure", "mm okay", "course", "of course"}   # may come back (never twice running)


def _norm(r: str) -> str:
    return " ".join(re.sub(r"[^a-z ]", " ", (r or "").lower()).split())


_SAME = {"that makes sense": "makes sense", "no worries at all": "no worries", "no problem at all": "no problem",
         "ah no worries": "no worries", "course": "of course"}


def canon(r: str | None) -> str:
    """One key per reaction however it's dressed: 'Oh, lovely' = 'Lovely', 'Yeah, fair enough' = 'Fair enough'."""
    n = _norm(r or "")
    n = _SAME.get(n, n)
    m = re.match(r"^(?:oh|ah|yeah) (.+)$", n)
    if m and m.group(1) not in _FREE and m.group(1) != "okay":
        n = _SAME.get(m.group(1), m.group(1))
    return n


def reaction(text: str | None) -> str | None:
    """The reaction a sentence opens with, normalised ('fair enough', 'oh lovely' ...), or None."""
    m = _REACT.match(text or "")
    return _norm(m.group("r")) if m else None


def kind(r: str | None) -> str | None:
    n = _norm(r or "")
    if n in _KIND:
        return _KIND[n]
    if n in ("lovely", "oh great", "oh nice"):
        return "good"
    if n in ("oh fair enough", "yeah fair enough", "makes sense", "yeah makes sense", "ah okay", "i see",
             "oh right", "ah that s a pain", "oh no", "ah no worries"):
        return "understand" if "worries" not in n else "easy"
    if n in ("no worries at all", "no problem at all", "course"):
        return "easy"
    if n in ("ok", "mm okay", "yeah"):
        return "neutral"
    return None


def fresh_reaction(text: str, used: set) -> tuple[str, str | None]:
    """(text, the reaction it now opens with): a reaction already said on this call ('Brilliant.' again) becomes one
    of the same kind not said yet; none left -> the reaction goes (the rest stays). 'Okay' / 'Right' / 'Yeah' may
    come back (people say them all the time)."""
    m = _REACT.match(text or "")
    if not m:
        return text, None
    r = _norm(m.group("r"))
    used = {canon(u) for u in used}
    if canon(r) not in used or r in _FREE:
        return text, r
    rest = text[m.end():].lstrip(" ,.!-\u2013\u2014")
    k = kind(r)
    pool = {"good": GOOD, "understand": UNDERSTAND, "neutral": NEUTRAL, "easy": EASY}.get(k, ())
    fresh = [x for x in pool if canon(x) not in used and canon(x) != canon(r)]
    if m.group("p") == ",":                              # 'Brilliant, thanks.' -> 'Great, thanks.', not 'Oh, lovely, thanks.'
        fresh.sort(key=lambda x: "," in x)
    alt = fresh[0] if fresh else None
    if alt is None:
        if not rest:
            return text, r                               # a reaction alone stays (better than nothing)
        return rest[:1].upper() + rest[1:], None
    if not rest:
        return alt, _norm(alt)
    if m.group("p") == ",":                              # 'Brilliant, thanks.' -> 'Great, thanks.'
        return alt.rstrip(".") + ", " + rest, _norm(alt)
    return alt + " " + rest[:1].upper() + rest[1:], _norm(alt)


# SARAH-STYLE 17 Dec (robot calls #1, #2, #190, #209: 'Got it. Brilliant, thanks. So, um, quick question: ...',
# 'Sure. Hi, no worries. Um, ...', 'Mm, okay. Cheers, no worries. ...'): one reaction a turn, then the point. Once a
# reaction (or the filler) is said, the reactions, thanks and greetings stacked at the start of what follows go.
_STACK_EXTRA = re.compile(r"(?i)^\s*(?:thanks|thank you|cheers|ta|hi|hiya|hello|hi there|great stuff|nice one|"
                          r"right then|okay then|ok then|alright|all right|mm+|hmm+|mm-?hm)"
                          r"(?: (?:so much|a lot|very much|for that|again))?(?P<p>[.!,]|\s[-\u2013\u2014](?=\s)|$)(?=\s|$)|"
                          r"^\s*(?:ah|oh|aw)\s*,(?=\s)")


_OH = re.compile(r"(?i)^\s*(?:ah|oh|aw)\s*,(?=\s)")


def strip_stacked(text: str | None) -> str:
    """'Brilliant, thanks. So, um, quick question: who ...?' -> 'So, um, quick question: who ...?'; 'Hi, no worries.'
    -> ''. Only the reactions / thanks / greetings at the very start go; 'Yes, we do.' and 'No, sorry.' (answers)
    stay, and so does everything after the first word of substance."""
    t = str(text or "").strip()
    while t:
        m = _REACT.match(t) or _STACK_EXTRA.match(t)
        if not m:
            break
        rest = t[m.end():].lstrip(" ,.!-\u2013\u2014")
        if _OH.match(t) and not (_REACT.match(rest) or _STACK_EXTRA.match(rest)):
            break                                        # 'Ah, that's fair, ...' is one reaction: kept (BRAIN4 call 13)
        t = rest
    return t[:1].upper() + t[1:] if t else ""


def opens_with_reaction(text: str | None) -> bool:
    """A reaction / thanks / greeting at the start ('Got it.', 'Brilliant, thanks.', 'Hi, no worries.')."""
    return bool(_REACT.match(text or "") or _STACK_EXTRA.match(text or ""))


def reaction_slot(text: str | None) -> bool:
    """A first piece that works as her reaction: a reaction alone ('Fair enough.') or a short line of up to 5 words
    that asks nothing and holds no fact ('Thanks for that.', 'Brilliant, thanks.', 'Ah, right, that makes sense.')."""
    t = (text or "").strip()
    return is_reaction_only(t) or (0 < len(t.split()) <= 5 and not t.endswith("?") and not _NO_UM.search(t)
                                   and not has_filler(t))


def is_reaction_only(text: str | None) -> bool:
    """The whole piece is a reaction ('Fair enough.', 'Oh nice, okay,'): the 'um' goes at the start of the next."""
    t = (text or "").strip()
    m = _REACT.match(t)
    return bool(m) and not t[m.end():].strip(" .,!") and not t.endswith("?")


# ---------------------------------------------------------------- 'um'
_UM = re.compile(r"(?i)(?<![\w'])(?:u+m+|u+h+|e+r+m+|e+r+)(?![\w'])")
_NO_UM = re.compile(r"(?i)£|\d|@|\bdot\b|\bpounds?\b|\bvat\b|insur|zurich|\bchas\b|accredit|\brams\b|warranty|"
                    r"\bcis\b|\bgas\b|boiler|\bbye\b|goodbye|thanks? (?:so much|for your time)|\bi'?m (?:an? )?"
                    r"(?:ai|automated|virtual)|assistant|\bclarify\b|is that right\?|so that'?s|\bsorry\b|catch|"
                    r"say (?:that |it )?again|what was that|bad line|breaking up|spell|\bpardon\b|\[end\]|"
                    r"\bjust to check\b|\bdid you say\b|\bdo you mean\b")
_BUSY = re.compile(r"(?i)\b(?:busy|driving|in a meeting|make it quick|quickly|no time|not a good time|bad time|"
                   r"call (?:me )?back|ring (?:me )?back|later|already told you|told you|i said|leave (?:it|me)|"
                   r"go away|not interested|stop|annoy|fuck|shit|bloody|damn|for god'?s sake)\b")


def has_um(text: str | None) -> bool:
    return bool(_UM.search(text or ""))


# a filler or restart the model already wrote (Ray's 'yeah, so basically...', 'it's, well, it's ...'): no 'um' on top
_FILLER = re.compile(r"(?i)\bso,? basically\b|\bi mean\b|\bso,? yeah\b|\byou know\b|\.\.\.|\u2026|"
                     r"\b(\w+'?\w*), well, \1\b|^\s*well,")
_INTERJ = re.compile(r"(?i)^\s*(?:oh|ah|yeah|yes|no|right|okay|ok|well|sorry|thanks|thank you|hi|hello|mm|hmm|great|"
                     r"lovely|brilliant|perfect|sure|of course|course|that makes sense|makes sense|fair enough|"
                     r"take your time|no rush)\b")
_Q_START = re.compile(r"(?i)^\s*(?:who|what|which|where|when|how|could|would|can|do|does|did|is|are|shall|have|has|"
                      r"will|should|any|anything)\b")


def has_filler(text: str | None) -> bool:
    """An 'um' or another filler / restart is already in it."""
    return bool(_UM.search(text or "") or _FILLER.search(text or ""))


def um_ok(sentence: str, after_reaction: bool = True) -> bool:
    """A sentence an 'um' may open: a real point of 4+ words, no fact, number, email, check, goodbye or AI line; with
    no reaction before it, only a question or a 'So ...' / 'And ...' (an 'um' before a plain statement sounds unsure
    of it)."""
    s = (sentence or "").strip()
    if len(s.split()) < 4 or _NO_UM.search(s) or has_um(s) or has_filler(s):
        return False
    if after_reaction:
        return not _INTERJ.match(s)
    m = _REACT.match(s)
    if m:                                                # 'Fair enough, how ...' -> 'Fair enough, um, how ...'
        rest = s[m.end():].lstrip(" ,-\u2013\u2014")   # a new point after it: a question, 'so ...', or 5+ words
        return m.group("p").strip() in (",", "-", "\u2013", "\u2014", ".", "!") and not _INTERJ.match(rest) and \
            not reaction(rest) and (rest.endswith("?") or bool(_LEAD_SO.match(rest)) or len(rest.split()) >= 4)
    return bool(_LEAD_SO.match(s)) or (s.endswith("?") and bool(_Q_START.match(s)))


def caller_busy(said: str | None) -> bool:
    return bool(_BUSY.search(said or ""))


_LEAD_SO = re.compile(r"(?i)^(so|and|well|right),?\s+")


def add_um(sentence: str, after_reaction: bool, last_opener: tuple = ()) -> str:
    """'How do new firms get added?' -> 'Um, how do new firms get added?' (after a reaction) or 'So, um, how ...?' (a
    turn without one, varied against her last opener); 'Fair enough, how ...?' -> 'Fair enough, um, how ...?'."""
    s = (sentence or "").strip()
    m = _REACT.match(s)
    if m and m.group("p").strip() in (",", "-", "\u2013", "\u2014") and s[m.end():].strip():
        rest = s[m.end():].lstrip(" ,")
        return s[:m.end()] + " um, " + _lower_first(rest)
    if m and m.group("p") in (".", "!") and s[m.end():].strip():     # 'Got it. It's simple.' -> 'Got it. Um, it's ...'
        return s[:m.end()] + " Um, " + _lower_first(s[m.end():].lstrip())
    ms = _LEAD_SO.match(s)
    if ms:                                               # 'So who looks after ...?' -> 'So, um, who looks after ...?'
        return ms.group(1)[:1].upper() + ms.group(1)[1:].lower() + ", um, " + _lower_first(s[ms.end():])
    if after_reaction or tuple(last_opener[:1]) == ("so",):
        return "Um, " + _lower_first(s)
    return "So, um, " + _lower_first(s)


def _lower_first(s: str) -> str:
    if not s:
        return s
    w = s.split(None, 1)[0]
    if w in ("I", "I'm", "I'll", "I'd", "I've") or re.match(r"[A-Z][a-z]*[A-Z]", w) or w.isupper() and len(w) > 1:
        return s
    if w in ("ConstFix", "London", "CHAS", "Fixflo", "Zurich", "Christmas"):
        return s
    return s[:1].lower() + s[1:]


# ---------------------------------------------------------------- the light tag on a reaction
_SAD = re.compile(r"(?i)\b(?:pain|nightmare|sorry to hear|oh no|that'?s rough|frustrating|annoying)\b")


def reaction_tag(text: str, allow: tuple) -> str | None:
    """The light tag for a reaction: '[sympathetic]' on 'Ah, that's a pain.', '[warmly]' on the rest. Only a tag in
    `allow` (limits voice.emotion_tags)."""
    r = reaction(text)
    if not r:
        return None
    want = "[sympathetic]" if _SAD.search(text) else "[warmly]"
    return want if want in allow else None


# ---------------------------------------------------------------- the call's style memory (from its transcript)
MODEL_NOTES = ("trimmed", "replaced", "interrupted")


def model_turn(entry: dict) -> bool:
    """An AI transcript line the model wrote (Ray's fixed lines, the close, still-there, the AI line are not)."""
    note = str(entry.get("note") or "")
    return entry.get("who") == "ai" and (not note or note.startswith(MODEL_NOTES))


class TurnStyle:
    """One model turn's style decisions, made sentence by sentence as the reply streams (nothing waits for the
    whole reply). Built by the session from the call's transcript, so it keeps no state of its own between turns."""

    def __init__(self, cfg: dict | None, transcript: list, said: str = "", unclear: bool = False, allow: tuple = ()):
        c = settings(cfg)
        self.on = c["style"]
        ai = [t for t in transcript if t.get("who") == "ai"]
        mine = [str(t.get("text") or "") for t in ai if model_turn(t)]
        self.used = set()                                # reactions said on this call (fixed lines and clips too)
        for t in ai:
            for snt in re.split(r"(?<=[.!?,])\s+", str(t.get("text") or ""))[:3]:
                r = reaction(snt)
                if r:
                    self.used.add(r)
        run = 0
        for x in reversed(mine):
            if not has_um(x):
                break
            run += 1
        rate = c["style_um_rate"]
        rate_ok = rate > 0 and sum(1 for x in mine if has_um(x)) / (len(mine) + 1) < rate
        self.um_allowed = (run < max(1, c["style_um_run"])) if self.on else True      # the model's own 'um' too
        self.um_wanted = self.on and rate_ok and run < c["style_um_run"] and not unclear and not caller_busy(said)
        self.um_done = self.after_reaction = self.after_comma = False
        self.last_opener = tuple(re.findall(r"[a-z']+", (mine[-1] if mine else "").lower())[:2])
        self.allow = tuple(allow or ())
        self.tag_ok = self.on and bool(self.allow) and not unclear and _tag_due(len(mine), c["style_tag_rate"])
        self.exclaim_left = max(0, c["style_exclaim"] - sum(x.count("!") for x in mine))
        self.first = True
        self.max_words = c["turn_max_words"] if self.on else None     # None: script.TURN_MAX_WORDS

    def sentence(self, words: str, model_tag: str | None = None) -> tuple[str, str | None]:
        """(the sentence as she says it, the tag for the voice). words: already checked (check_reply), one
        sentence or a first clause (LATENCY may hand over 'Fair enough,' on its own)."""
        if not self.on or not words:
            return words, model_tag
        first, self.first = self.first, False
        w = plain(contract(words))
        if not w:
            return w, model_tag
        w = re.sub(r"((?<!\.\.)[.!?]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), w)   # 'Got it. it's
        if first:
            w, r = fresh_reaction(w, self.used)
            if r:
                self.used.add(r)
        w = ask_rises(w)
        if "!" in w:                                     # calm: '!' -> '.'; one short happy reaction a call keeps it
            r = reaction(w)
            keep = first and self.exclaim_left > 0 and is_reaction_only(w) and kind(r) == "good"
            if keep:
                self.exclaim_left -= 1
            else:
                w = w.replace("!", ".")
        tag = model_tag
        if first and tag is None and self.tag_ok and reaction(w) and reaction(w) not in _FREE:
            tag = reaction_tag(w, self.allow)
        if has_filler(w):
            self.um_done = True
        elif self.um_wanted and not self.um_done:
            if first and reaction_slot(w):
                self.after_reaction, self.after_comma = True, w.rstrip().endswith(",")
            elif (first or self.after_reaction) and um_ok(w, self.after_reaction):
                w = add_um(w, self.after_reaction or bool(reaction(w)), self.last_opener)
                if self.after_comma and w.startswith("Um, "):
                    w = "um, " + w[4:]                   # 'Fair enough,' + 'um, how do ...?' (one sentence, split)
                self.um_done = True
            else:
                self.um_wanted = False                   # Erica: right after the reaction, or not at all
        return w, tag


def _tag_due(n_model_turns: int, rate: float) -> bool:
    """A light reaction tag on about `rate` of her model turns, spread out (turns 2, 5, 8 ... at 0.34)."""
    if rate >= 1:
        return True
    every = max(1, round(1 / rate)) if rate > 0 else 0
    return bool(every) and (n_model_turns + 1) % every == 2 % every


# ---------------------------------------------------------------- the counts (voice.simulate)
SALESY = re.compile(r"(?i)\b(?:amazing|absolutely|fantastic|awesome|i'?d be (?:happy|glad|delighted) to|solutions?|"
                    r"reach(?:ing)? out|touch(?:ing)? base|circle back|(?:we|i)(?:'d| would) love|super excited|"
                    r"no-?brainer|great question|certainly|i hear you|thanks for confirming)\b")
_UNCONTRACTED = re.compile(r"(?i)\b(?:do|does|did|is|are|was|were|will|would|could|should|have|has) not\b|\bcannot\b|"
                           r"\b(?:i am|we are|you are|they are|it is|that is|there is|i will|we will|i would|"
                           r"we would)\b(?=\s+[a-z])")
_CONTRACTED = re.compile(r"(?i)\b\w+'(?:s|re|m|ll|d|ve|t)\b")
_BRITISH = re.compile(r"(?i)\b(?:lovely|brilliant|cheers|sorted|no worries|fair enough|pretty much|to be honest|"
                      r"ring|mobile|flat|lift|postcode|rubbish|holiday|bit of a|on file|the team|a quick one|"
                      r"if that'?s alright|your end|whereabouts|bits and bobs|reckon)\b")


def score(turns: list[str]) -> dict:
    """Style counts over ONE call's model turns (tags taken off)."""
    return score_calls([turns])


def score_calls(calls: list[list[str]]) -> dict:
    """Style counts over her MODEL turns of several calls (tags taken off): per-turn averages over all turns; repeats
    (reactions, openers, 'um' turns running) counted within each call."""
    from .naturalness import strip_tags
    calls = [[strip_tags(t) for t in c if t and t.strip()] for c in calls]
    ts = [t for c in calls for t in c]
    n = len(ts) or 1
    words = [len(t.split()) for t in ts]
    repeat_r = repeat_o = best = 0
    for c in calls:
        seen, run = set(), 0
        openers = [tuple(re.findall(r"[a-z']+", t.lower())[:2]) for t in c]
        repeat_o += sum(1 for a, b in zip(openers, openers[1:]) if a and a == b)
        for t in c:
            r = reaction(t)
            if r and r not in _FREE:
                repeat_r += canon(r) in seen
                seen.add(canon(r))
            run = run + 1 if has_um(t) else 0
            best = max(best, run)
    ums = [len(_UM.findall(t)) for t in ts]
    return {"calls": len(calls), "turns": len(ts), "words_per_turn": round(sum(words) / n, 1),
            "turns_8_18_words": sum(1 for w in words if 8 <= w <= 18),
            "turns_over_18_words": sum(1 for w in words if w > 18),
            "reactions_per_turn": round(sum(1 for t in ts if reaction(t)) / n, 2),
            "repeated_reactions": repeat_r,
            "ums_per_turn": round(sum(ums) / n, 2),
            "um_after_reaction": sum(1 for t in ts if reaction(t) and re.search(r"(?i)^[^?]{0,30}?[.,]\s+um\b", t)),
            "fillers_per_turn": round(sum(1 for t in ts if has_filler(t)) / n, 2),
            "um_turns_in_a_row_max": best,
            "questions_per_turn": round(sum(t.count("?") for t in ts) / n, 2),
            "salesy": sum(len(SALESY.findall(t)) for t in ts),
            "exclaims": sum(t.count("!") for t in ts),
            "repeated_openers": repeat_o,
            "uncontracted": sum(len(_UNCONTRACTED.findall(t)) for t in ts),
            "contractions_per_turn": round(sum(len(_CONTRACTED.findall(t)) for t in ts) / n, 2),
            "british_per_turn": round(sum(len(_BRITISH.findall(t)) for t in ts) / n, 2)}
