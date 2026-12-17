"""SARAH-ACKS 18 Dec: the first one to three words of Sarah's reply, her reaction, fit what the caller just said, the
way real people react on the phone. Varied, matched, short: 'Lovely.' to a yes, 'Oh right.' to news, 'Okay.' to
plain information, 'Oh no.' to a problem of theirs, nothing in front of the answer to their question.

What was measured (scripts kept outside the repo; numbers only):
  - 11,285 real US home-service calls (AIxBlock home_service_inbound, see human_reference.py for source and licence),
    358,041 turns split the SARAH-TEACH way. 45% of turns open with a reaction. 'Okay' is 28% of those reactions,
    37% with 'Okay, thank you' / 'Okay, perfect' ..., then 'Yes' 15%, 'Yeah' 10%, 'Thank you' 8%, 'All right' 7%.
    'Got it' is under 0.3%. After a yes: 'Okay' 27%, 'Thank you' 7%, 'All right' 6%, 'Perfect' 2%. After a question
    60% of turns open with NO reaction: the answer comes first.
  - Sarah, robot calls #266-#308: 52% of her model turns open with a reaction, but 'Got it' is 17% of them; 'Right.'
    answered 'Awful morning, the boiler's gone at home.' (#271), 'Sure.' answered 'I get ten of these calls a day'
    (#270), 'Mm, okay.' answered 'I'm in the middle of something' (#311 #315).
Only her MODEL sentences pass here (session.hear_stream, first sentence of a turn); Ray's fixed lines, the opening,
the AI lines, the read-back and the close never do. Nothing is invented: a misfit reaction becomes another reaction
or goes; the rest of the sentence is kept as written. limits voice.react_fit: true / 'robot' (default: robot calls
only, until Ray decides; OPEN DECISIONS in NOTES-sarahacks.md) / false.
"""
from __future__ import annotations

import re

from . import script, style

SWITCH = "react_fit"
DEFAULT = "robot"

# a problem of theirs (bad news): 'Oh no.' - never 'Brilliant.' / 'Got it.' / 'Right.' (#271)
_TROUBLE = re.compile(
    r"(?i)\b(?:awful|terrible|horrible|nightmare|stress(?:ed|ful)?|rough (?:day|week|morning)|bad (?:day|week|"
    r"morning)|(?:has|'s|is) (?:gone|broken|packed up|died|flooded)|broke(?:n)? down|burst|flood(?:ed|ing)?|"
    r"leak(?:ing|s|ed)?|(?:water|damp|mould|mold) (?:everywhere|coming|problem)|no (?:heating|hot water|power)|"
    r"(?:off|out) sick|short[- ]staffed|(?:let|letting) us down|(?:didn'?t|never) (?:turn(?:ed)? up|show(?:ed)? up)|"
    r"useless|unreliable|complain(?:t|ts|ing)|struggl(?:e|ing)|chaos|chaotic|manic|hectic|mad (?:here|today|"
    r"at the moment)|snowed under|been a (?:pain|nightmare)|a (?:real )?pain|fed up|sick of)\b")
# news about them, not an answer to her question: 'Oh right.' ('We've just changed contractors.', 'I'm new here.')
_NEWS = re.compile(
    r"(?i)\b(?:actually|just (?:started|joined|moved|changed|switched|taken over|took over|signed|been)|"
    r"(?:i'?m|i am|we'?re|we are) (?:new|only|mostly|just|actually)\b|(?:recently|lately)|new (?:here|to)|"
    r"(?:moved|changed|switched|merged|restructured|taken over)|(?:she|he|they)(?:'s| is|'re| are) (?:left|away|off|"
    r"on holiday|not in|out)|not in (?:today|the office)|on (?:holiday|leave)|different (?:department|office|team)|"
    r"(?:head|main) office (?:does|deals|handles|sorts)|(?:it'?s|that'?s) not (?:me|us|my)|we don'?t (?:do|deal|"
    r"handle|look after))\b")
# a no / a soft no: 'Fair enough.' - never 'Brilliant.' / 'Lovely.' to it
_NO = re.compile(
    r"(?i)^\W*(?:no|nope|nah|not really|not at the moment|not right now|not interested)\b|"
    r"\b(?:not interested|we'?re (?:all )?(?:sorted|fine|covered|good|okay|ok)(?: for| with| thanks|\W*$)|"
    r"(?:we|i)(?:'ve| have)? (?:already )?got (?:someone|somebody|people|a firm|a contractor|our own|enough)|"
    r"(?:we|i) already (?:have|use|work with)|(?:we|i) (?:don'?t|do not) need|no need|no thanks?)\b")
# a yes said as a yes ('Yeah, go on.', 'Sure, two minutes.'), at the start - never 'later So did. Yeah.' (#285,
# misheard): 'Lovely.' is warmth, and nobody gets warmth for words we may not have heard right
_YES_START = re.compile(r"(?i)^\W*(?:(?:hello|hi|hiya|oh|um+|uh+|er+|ah|sarah)\W+)*(?:yes|yeah|yep|yup|yea|sure|of course|"
                        r"go on|go ahead|fire away|absolutely|definitely|certainly|please|fine|that'?s fine|why not|"
                        r"ok(?:ay)?,? (?:go on|sure|yes|yeah|fine|then)|sounds (?:good|great|fine|lovely))\b")
_THANKS = re.compile(r"(?i)^\W*(?:(?:okay|ok|right|alright|all right|oh|ah|yeah|yes)\W+)?(?:thanks|thank you|cheers|ta)"
                     r"\b[^?]{0,20}$")

GOOD = {"lovely", "oh lovely", "oh nice okay", "oh nice", "great", "oh great", "brilliant", "perfect"}
# the reactions that misfit each kind of thing heard -> what she says instead, the first one not said yet on this call
# (None: no reaction - the answer first; none left: the reaction goes, never a warmer or colder one)
MISFIT = {
    "question": (GOOD | {"got it", "mm okay", "okay", "ok", "i see", "ah i see", "fair enough", "oh fair enough",
                         "yeah fair enough", "that makes sense", "makes sense", "yeah makes sense", "no worries",
                         "no worries at all", "ah no worries", "no problem", "no problem at all"}, None),
    "yes": ({"got it", "sure", "fair enough", "oh fair enough", "yeah fair enough", "that makes sense",
             "makes sense", "yeah makes sense", "i see", "ah i see", "no worries", "no worries at all",
             "ah no worries", "of course", "course", "no problem", "no problem at all", "mm okay", "oh no",
             "ah that s a pain", "oh right okay", "oh okay", "ah okay"}, ("Lovely.", "Great.", "Okay.")),
    "no": (GOOD | {"got it", "sure", "of course", "course", "mm okay", "oh okay", "oh no"}, ("Fair enough.", "Okay.")),
    "trouble": (GOOD | {"got it", "sure", "okay", "ok", "mm okay", "right", "fair enough", "oh fair enough",
                        "yeah fair enough", "no worries", "no worries at all", "ah no worries", "of course", "course",
                        "that makes sense", "makes sense", "i see", "ah i see", "yeah", "no problem",
                        "no problem at all", "oh okay", "ah okay"}, ("Oh no.", "Ah, that's a pain.")),
    "busy": (GOOD | {"got it", "mm okay", "i see", "ah i see", "that makes sense", "makes sense", "oh okay",
                     "oh nice"}, ("No worries.", "Of course.", "Okay.")),
    "news": (GOOD | {"got it", "mm okay", "sure", "of course", "course", "no worries", "no worries at all"},
             ("Oh right.", "Ah, right.", "Okay.")),
    "info": ({"got it"}, ("Okay.",)),
}


_NEUTRAL = ("Okay.", "Right.", "Ah, right.", "Oh, okay.")       # plain reactions, where they fit


_REQUEST = re.compile(r"(?i)\b(?:hold on|hang on|one sec(?:ond)?|just a (?:sec|second|minute|moment)|bear with|"
                      r"give me a (?:sec|second|minute|moment)|let me (?:grab|get|find|check|just)|wait a|"
                      r"(?:can|could|would) you (?:send|email|pop|put|tell|give|ring|call)|send (?:it|me|them|that|"
                      r"your|us|over)|please)\b")


def on(session, key: str = SWITCH) -> bool:
    """limits voice.<key> (react_fit, react_vary ...) for this call (session._switch: true / 'robot' / false)."""
    try:
        return bool(session._switch(key, DEFAULT))
    except Exception:                                    # noqa: BLE001 - no switch: off
        return False


def heard_kind(said: str | None, unclear: bool = False) -> str | None:
    """What kind of thing they just said, for the reaction: 'question', 'busy', 'trouble', 'no', 'yes', 'news',
    'thanks', 'info' - or None (a greeting, a bare 'okay' / 'mm', words surely misheard: the other guards decide)."""
    t = " ".join(str(said or "").split())
    if not t or unclear or script.just_greeting(t) or script.weak_answer(t):
        return None
    if script.cant_talk(t):
        return "busy"
    if script.asks_question(t):
        return "question"
    if _TROUBLE.search(t):
        return "trouble"
    if _NO.search(t) or script.wants_out(t):
        return "no"
    if script.clear_yes(t) and _YES_START.match(t):
        return "yes"
    if _THANKS.match(t):
        return "thanks"
    if _NEWS.search(t):
        return "news"
    if _REQUEST.search(t):                               # 'Hang on, let me grab a pen.': 'Sure.' answers it (lesson 8
        return "request"                                 # never turns that 'Sure' into 'Okay')
    return "info"


def misfit(reaction: str | None, kind: str | None) -> bool:
    """A reaction (style.reaction's normalised form) that doesn't fit what they said."""
    if not reaction or kind not in MISFIT:
        return False
    return style._norm(reaction) in MISFIT[kind][0]


_FIXED = frozenset(script.APPROVED_TEXTS)               # Ray's lines, word for word: never touched here
_THANKS_AFTER = re.compile(r"(?i)^(?:thanks|thank you|cheers)(?: (?:so much|for that|a lot))?[.!,]?\s*")


def pick(kind: str | None, used=(), avoid: str | None = None) -> str | None:
    """The reaction that fits `kind`, the first of its list not said yet on this call ('Okay.' may come back, never
    straight after itself: avoid = her last line's first word)."""
    alts = MISFIT.get(kind, (None, None))[1]
    if not alts:
        return None
    said = {style.canon(u) for u in used}
    for a in alts + tuple(x for x in _NEUTRAL if not misfit(style.reaction(x), kind)):   # then a plain one that fits
        r = style.reaction(a)
        if avoid and opener(a) == avoid:
            continue
        if r in style._FREE or style.canon(r) not in said:
            return a
    return None


def fit(text: str, kind: str | None, used=(), avoid: str | None = None) -> str:
    """Her reply's first sentence with a reaction that fits what they said ('Got it. It's me who ...' after 'It's
    Sandra who sorts that.' -> 'Okay. It's me ...'). A reaction that fits, or none, leaves it as written; to a
    question a misfit reaction just goes (and a 'thanks' stuck to it), so the answer comes first. '' when nothing
    is left (the sentence was only that reaction)."""
    if not text or kind not in MISFIT or text in _FIXED:
        return text
    m = style._REACT.match(text)
    if not m or not misfit(m.group("r"), kind):
        return text
    rest = text[m.end():].lstrip(" ,.!-\u2013\u2014")
    alt = pick(kind, used, avoid)
    if alt is None:                                      # their question: the answer first, no reaction (or every
        if kind == "question":                           # fitting one was said already: none)
            rest = _THANKS_AFTER.sub("", rest, count=1)
        return rest[:1].upper() + rest[1:] if rest else ""
    if not rest:
        return alt
    if m.group("p") == ",":                              # 'Got it, so who ...' -> 'Okay, so who ...'
        return alt.rstrip(".") + ", " + style._lower_first(rest)
    return alt + " " + rest[:1].upper() + rest[1:]


# ---------------------------------------------------------------- lesson 2: never the same opener twice in a row
# Robot calls #190-#308: 26 of 296 model turns (8.8%) began with the same word as her line before: 'Sorry' 15 (#227
# three times, #257 three times), 'Hi' 5 ('Hi, sorry, it's Sarah' then 'Hi there, ...'). Real people do say 'Okay'
# turn after turn (i and i+2 open alike 20%, 'Okay' -> 'Okay' 35%), but each one sounds different; hers is the same
# voice rendering every time, and two in a row is a tell.
_DISCOURSE = re.compile(r"(?i)^\W*(?:(?:hi|hello|hiya)(?: there| again)?|sorry(?: about that| about the line)?|so|and|"
                        r"well|yeah|um+|er+|uh+|oh|ah|look|anyway|okay|ok|right|alright|all right)\b[,.!]?\s*")


def opener(text: str | None) -> str | None:
    """Her line's first word, lower case ('Sorry, I ...' -> 'sorry', 'Oh, lovely.' -> 'oh')."""
    w = script.first_words(text, 1)
    return w[0] if w else None


def not_again(text: str, last: str | None, kind: str | None = None, used=()) -> str:
    """Her reply's first sentence never opens with the same word as her line before ('Sorry, ...' / 'Sorry, ...').
    A reaction becomes another that fits (or goes); a leading 'Sorry,' / 'Hi there,' / 'So,' / 'Yeah,' goes when a
    whole sentence of 3+ words is left. Content ('We don't ...') is never touched; nothing is added."""
    if not text or not last or text in _FIXED:
        return text
    avoid = opener(last)
    if not avoid or opener(text) != avoid:
        return text
    m = style._REACT.match(text)
    if m and m.group("r").lower().split()[0].strip(",") == avoid:
        rest = text[m.end():].lstrip(" ,.!-\u2013\u2014")
        alt = pick(kind if kind in MISFIT else "info", used, avoid) if kind != "question" else None
        if alt is None:
            return rest[:1].upper() + rest[1:] if rest else ""
        if not rest:
            return alt
        if m.group("p") == ",":
            return alt.rstrip(".") + ", " + style._lower_first(rest)
        return alt + " " + rest[:1].upper() + rest[1:]
    d = _DISCOURSE.match(text)
    if not d:
        return text
    rest = text[d.end():].lstrip(" ,.!-\u2013\u2014")
    if len(rest.split()) < 3 or opener(rest) == avoid:
        return text
    return rest[:1].upper() + rest[1:]


def fresh_filler(filler: str | None, last: str | None) -> str | None:
    """The agent's quick 'Right.' / 'Okay.' before the model's words (naturalness.FILLERS) never opens with the same
    word as her line before: another of the same list, else none."""
    if not filler or not last:
        return filler
    from .naturalness import FILLERS
    avoid = opener(last)
    if opener(filler) != avoid:
        return filler
    return next((f for f in FILLERS if opener(f) != avoid), None)


# ---------------------------------------------------------------- lesson 3: the quick reaction while she thinks
# Two things already cover her thinking time; SARAH-TIMING decides WHEN and HOW OFTEN (untouched here), this decides
# WHICH words: (1) the agent's filler (naturalness.FillerPolicy, ~1 turn in 4, said at once before the model's words,
# robot calls too) was picked at random from naturalness.FILLERS - 'Mm, okay.' to 'I'm in the middle of something'
# (#311 #315), 'Mm, okay.' to 'Yeah, go on.' (#261 #284), 'Sure.' to 'Yeah. Go on.' (#304), and 'Mm, okay.' / 'Okay.'
# in front of the answer to their question (BRAIN6: Ray hates it); (2) Grace's pre-made clip (agent.gap_filler,
# real calls only) picked at random from agent.ACK_PHRASES, 'Got it.' included (under 0.3% of real reactions).
_Q_FILLERS = ("Right.", "I see.")                       # before the answer to a question: never 'Mm, okay.' / 'Okay.'


def used_in(transcript) -> set:
    """Reactions she has said on this call (her lines' first few pieces), like style.TurnStyle.used."""
    out = set()
    for t in transcript or ():
        if t.get("who") != "ai":
            continue
        for snt in re.split(r"(?<=[.!?,])\s+", str(t.get("text") or ""))[:3]:
            r = style.reaction(snt)
            if r:
                out.add(r)
    return out


def filler_for(filler: str | None, kind: str | None, last: str | None = None, used=()) -> str | None:
    """The quick reaction said before the model's words, fitting what they said: 'Lovely.' to a yes, 'Oh no.' to a
    problem, 'Oh right.' to news, 'Fair enough.' to a no, 'No worries.' when they're busy, 'Right.' before an answer;
    information keeps the agent's plain 'Okay.' / 'Right.' / 'I see.'. Never the word her last line opened with. Only
    when the agent chose to say one (None stays None: when and how often is SARAH-TIMING's)."""
    if not filler:
        return filler
    avoid = opener(last)
    if kind == "question":
        if not _ACK_BEFORE_ANSWER.match(filler) and opener(filler) != avoid:
            return filler
        return next((f for f in _Q_FILLERS if opener(f) != avoid), filler)
    if kind in MISFIT and kind != "info":
        alt = pick(kind, used, avoid)
        if alt:
            return alt
    if misfit(style.reaction(filler), kind) or opener(filler) == avoid:
        return pick(kind if kind in MISFIT else "info", used, avoid) or filler
    return filler


_ACK_BEFORE_ANSWER = re.compile(r"(?i)^\W*(?:mm+,?\s*(?:okay|ok)|mm+|okay|ok)\b")     # script.no_ack_before_answer's


def clip_for(options, said: str | None, last: str | None = None) -> list:
    """Grace's pre-made clips (agent.ACK_PHRASES) that fit what they said, from the options the agent had: never
    'Got it.'; before an answer only 'Right.'; 'Sure.' only when they asked for something. Nothing fits -> the agent's
    options as they were (whether a clip plays is SARAH-TIMING's)."""
    opts = list(options or ())
    kind = heard_kind(said)
    avoid = opener(last)
    keep = [o for o in opts if style._norm(style.reaction(o) or "") != "got it" and opener(o) != avoid]
    if kind == "question":
        keep = [o for o in keep if not _ACK_BEFORE_ANSWER.match(o)]
    if kind != "busy" and script.unasked_sure("Sure.", said) == "":       # 'Sure.' answers a request, nothing else
        keep = [o for o in keep if style._norm(style.reaction(o) or "") != "sure"]
    if kind in MISFIT:
        keep = [o for o in keep if not misfit(style.reaction(o), kind)]
    return keep or opts


# ---------------------------------------------------------------- lesson 4: 'Sorry,' only where a person says it
# The biggest gap between her openers and real people's. Real calls: 0.94% of turns open with 'Sorry' / "I'm sorry",
# and the same person says it two turns running 46 times in 335,306 pairs; when they do, it is mostly to hear
# something again ('Sorry?' alone 19%, 'Sorry, what was ...', 'Sorry, can you ...') or 'sorry about that' / 'sorry to
# hear that'. Sarah, robot calls #190-#308: 'Sorry' opened 21% of her model turns (#266-#308: 28%), and about a third
# of those were not asking anything: 'Sorry, I'll keep it quick.' (to 'What are we talking for?'), 'Sorry, I can't
# say ...', 'Sorry, that wasn't clear: ...'. Asking to hear it again keeps its 'Sorry,' (HEARING's garbled lines make
# those real); 'Sorry about ...' / 'Sorry to hear ...' (the apology is the point) stay; a bare leading 'Sorry,' on
# anything else goes, the sentence after it word for word.
_SORRY_LEAD = re.compile(r"(?i)^\W*(?:(?:ah|oh|um+|er+)\W+)?sorry(?:\s*[,.!\u2013\u2014-]\s*|\s+(?=i\b|i'|we\b|we'|"
                         r"that\b|that'|it'?s\b|it\b|so\b|just\b|yes\b|yeah\b|no\b))")
_ASK_AGAIN = re.compile(
    r"(?i)\?\s*$(?<=\bsorry\?)|\bwhat (?:was|is) (?:that|it)\b|\bwhat did you say\b|\b(?:didn'?t|did not|not sure i|"
    r"couldn'?t) (?:quite |really )?(?:catch|hear|get|follow|make out)\b|\bmissed (?:that|it|the|what|a bit)\b|"
    r"\bsay (?:that|it) again\b|\bcome again\b|\bpardon\b|\brepeat\b|\blost you\b|\bbroke up\b|\bcut out\b|"
    r"\bdid you (?:say|mean)\b|\bdo you mean\b|\bwas (?:that|it) (?:about|a|an|the)\b|\bsay again\b|"
    r"\b(?:garbled|crackly|breaking up|jumble|bad line|the line)\b")


def asks_again(text: str | None) -> bool:
    """Her sentence asks them to say it again ('Sorry, what was that?', 'Sorry, I didn't quite catch that.')."""
    t = " ".join(str(text or "").split())
    return t.lower().rstrip(" ?!.") in ("sorry", "pardon", "sorry what", "sorry, what") or bool(_ASK_AGAIN.search(t))


def sorry_less(text: str) -> str:
    """'Sorry, I'll keep it quick.' -> "I'll keep it quick."; 'Sorry, what was that?' / 'Sorry about the line.' /
    'Sorry to catch you at a busy moment.' stay. Nothing is added; '' when the sentence was only 'Sorry.'."""
    if not text or text in _FIXED or asks_again(text):
        return text
    m = _SORRY_LEAD.match(text)
    if not m:
        return text
    rest = text[m.end():].lstrip(" ,.!-\u2013\u2014")
    if rest and len(rest.split()) < 3:
        return text                                      # too little left to stand alone
    return rest[:1].upper() + rest[1:] if rest else ""


# ---------------------------------------------------------------- lesson 5: 'Okay' is the plain reaction
# Teacher #12: 'Okay' opens 40% of real reaction-led turns but only 7 of Sarah's 47. In the 11,285 real calls 'Okay'
# leads 56% of acknowledgement-led turns that go on after it (yes / no / well / thanks left out); after plain
# information 'Okay' alone is 17% of all turns, more than every other reaction together. Her plain acknowledgements
# ('Got it.', 'I see.', 'Mm, okay.', 'Oh, okay.', 'Right, okay.') to plain information become 'Okay.' - never twice
# running (lesson 2), and 'Right.' / 'Yeah.' / the warm and sympathetic ones stay as they are.
# The 'um' after her reaction (18 of 47) is NOT changed here: these transcripts keep almost no fillers (0.08 'um' /
# 'uh' / 'mm' per 1,000 words; people say several per 100), so they can't say how often a person says 'Okay. Um, ...'.
# It is Ray's 'Erica' benchmark (style.style_um_rate 0.6): see OPEN DECISIONS in NOTES-sarahacks.md.
PLAIN_ACKS = {"got it", "i see", "ah i see", "mm okay", "oh okay", "ah okay", "right okay", "ok"}
# Teacher #10 (lesson 8): 'Okay' still opened too few of her turns (22% of her reaction-led turns after lesson 5, real
# calls 40%). To plain information 'Right.' / 'Sure.' become 'Okay.' too - never twice running, so 'Right.' still comes
# straight after an 'Okay'. 'Yeah' stays: there it agrees with what they said.
INFO_TO_OKAY = {"right", "sure"}
_PLAIN_LEAD = re.compile(r"(?i)^\s*(?P<r>right,? okay|mm+,? okay|ah,? okay|oh,? okay)(?P<p>[.!,]|$)(?=\s|$)")


def okay_first(text: str, kind: str | None, last: str | None = None) -> str:
    """'Got it. Could I send it over?' / 'Mm, okay. Could ...' after plain information -> 'Okay. Could ...'; 'Got it.'
    -> 'Okay.' after anything but a question (lesson 1 takes it off the answer); never when her last line opened
    with 'Okay' (then lesson 2 picks another)."""
    if not text or kind == "question" or text in _FIXED or opener(last) == "okay":
        return text
    m = _PLAIN_LEAD.match(text) or style._REACT.match(text)
    if not m or style._norm(m.group("r")) not in PLAIN_ACKS | INFO_TO_OKAY:
        return text
    if kind != "info" and style._norm(m.group("r")) != "got it":
        return text                                      # 'Got it' (SARAH-WORDS: 11 per 100 of her turns, real
                                                         # calls 0.5) whatever was said; the rest to information only
    rest = text[m.end():].lstrip(" ,.!-\u2013\u2014")
    if not rest:
        return "Okay."
    if m.group("p") == ",":
        return "Okay, " + style._lower_first(rest)
    return "Okay. " + rest[:1].upper() + rest[1:]


def okay_filler(filler: str | None, kind: str | None, last: str | None = None) -> str | None:
    """The agent's plain filler to plain information is 'Okay.' (not 'Mm, okay.' / 'I see.' / 'Right, okay.'),
    unless her last line opened with 'Okay'. None stays None."""
    if not filler or kind != "info" or opener(last) == "okay":
        return filler
    m = _PLAIN_LEAD.match(filler) or style._REACT.match(filler)
    return "Okay." if m and style._norm(m.group("r")) in PLAIN_ACKS else filler


# ---------------------------------------------------------------- lesson 6: 'Got it' at the source
# Ray's test call #23 T28: "Why did you say 'Got it'? Why could you not say something else, like 'Okay, let me explain
# to you'". Real calls: under 0.3% of reactions. The prompt (SPOKEN_STYLE) listed it first and used it in its 'um'
# example, and two notes told the model "Say 'Got it, thanks.'" - all now 'Okay' (the lead approved the wording; none
# of it is Ray's fixed text). Two lines that skip the first-sentence path get the same rule here: the move-on reply
# after a missed word and SARAH-FLOW's 'Got it.' when a firm's name had to go.
_GOT_IT = re.compile(r"(?i)^\W*got it(?P<p>[.!,]|\s[-\u2013\u2014](?=\s)|(?=\s)|$)")


def no_got_it(text: str | None, kind: str | None = None, last: str | None = None, used=()) -> str:
    """'Got it, thanks. Would you ...?' -> 'Okay, thanks. Would you ...?' ('Right, thanks.' when her line before
    opened with 'Okay'); before the answer to their question the 'Got it' just goes. Anything else as it was."""
    m = _GOT_IT.match(text or "")
    if not text or text in _FIXED or not m:
        return text or ""
    rest = text[m.end():].lstrip(" ,.!-\u2013\u2014")
    if kind == "question":                               # their question: the answer first (a 'thanks' with it goes)
        rest = _THANKS_AFTER.sub("", rest, count=1)
        return rest[:1].upper() + rest[1:] if rest else ""
    alt = plain_ack(last)
    if not rest:
        return alt
    if m.group("p") in (",", ""):                       # 'Got it, so ...' / 'Got it so ...' -> 'Okay, so ...'
        return alt.rstrip(".") + ", " + style._lower_first(rest)
    return alt + " " + rest[:1].upper() + rest[1:]


# ---------------------------------------------------------------- lesson 7: 'Got it' gone on every call
_PLAIN_ALTS = ("Okay.", "Right.", "Ah, right.", "Fair enough.")


def plain_ack(last: str | None = None) -> str:
    """A plain reaction said on its own ('Okay.'), never sharing a word with the reaction her line before opened with
    ('Mm, okay.' -> 'Right.', 'Right, okay.' -> 'Fair enough.'). Replaces the code's old 'Got it.' (SARAH-FLOW's
    name-dropped turn, script.REACTIONS, agent.ACK_PHRASES) on every call."""
    lead = _PLAIN_LEAD.match(last or "") or style._REACT.match(last or "")
    taken = set(re.findall(r"[a-z]+", (lead.group("r") if lead else (opener(last) or "")).lower()))
    return next((a for a in _PLAIN_ALTS if not set(re.findall(r"[a-z]+", a.lower())) & taken), "Fair enough.")


# ---------------------------------------------------------------- lesson 8: fewer stock openers (Teacher #10)
# 'Fair point' / 'Fair question' came up 8 times on Ray's own calls; on robot calls #190-#308 they sat right after
# her first reaction ('Mm, okay. Fair question. Um, ...', 'Sure. Fair question.'). Real calls (358,336 turns): 'fair
# point' and 'fair question' open no turn at all, 'good question' 0.009 a hundred, 'that's fair' 0.001; 'Okay' opens
# 16 a hundred (40% of turns that start with a reaction). A stock opener becomes the reaction that fits (the answer
# first, after their question), and one said after her reaction just goes. Ray's fixed lines never come here.
_STOCK = re.compile(r"(?i)^\W*(?P<lead>(?:(?:oh|ah|yeah|yes|well|okay|ok|right|sure|mm+|um+|uh+|thanks|thank you),?\s+)"
                    r"{0,2})"
                    r"(?:that'?s\s+(?:a\s+)?(?:really\s+)?|it'?s\s+a\s+|a\s+)?(?:fair|good|great|reasonable|valid|"
                    r"totally fair|fair enough)\s+(?:point|question|shout|ask)|^\W*(?P<lead2>(?:(?:oh|ah|yeah|yes|well|okay|ok|right|sure|um+|uh+|thanks|thank you),?\s+){0,2})"
                    r"that'?s\s+(?:totally\s+|completely\s+|very\s+)?fair(?=[\s,.!?]|$)")
_STOCK_END = re.compile(r"^(?:\s*(?:,\s*(?:and|but|so)?|\.|!|\s-|\s\u2013|\s\u2014|:)\s*|\s+(?:and|but|so)\s+|\s*$)",
                        re.I)


def stock_opener(text: str | None) -> bool:
    """Her sentence opens with a stock phrase ('Fair question.', 'Yeah, fair point, ...', "That's fair.")."""
    return bool(_STOCK.match(text or ""))


def no_stock(text: str, kind: str | None = None, last: str | None = None, used=(), after_reaction: bool = False) -> str:
    """'Fair question. It's handy to have a backup ...' -> "It's handy to have a backup ..." (their question: the
    answer first); "That's fair, we'd only be the backup." -> 'Fair enough, we'd only be the backup.' (a no) or 'Okay,
    ...'; after her reaction ('Mm, okay.' + 'Fair question.') it just goes. '' when nothing is left."""
    if not text or text in _FIXED:
        return text
    m = _STOCK.match(text)
    if not m:
        return text
    tail = text[m.end():]
    e = _STOCK_END.match(tail)
    rest = tail[e.end():] if e else tail
    rest = rest.lstrip(" ,.!-\u2013\u2014")
    lead_word = ((m.group("lead") or m.group("lead2") or "").split(None, 1) or [""])[0].strip(" ,")
    if after_reaction or kind == "question":
        return rest[:1].upper() + rest[1:] if rest else ""
    alt = pick(kind if kind in MISFIT else "info", used, opener(last))
    if lead_word and style.reaction(lead_word + ".") and lead_word.lower() != "um":   # 'Yeah, fair point, ...':
        alt = lead_word[:1].upper() + lead_word[1:] + "."                              # her own reaction is kept
    if alt is None:
        return rest[:1].upper() + rest[1:] if rest else ""
    if not rest:
        return alt
    if e and "," in e.group(0):
        return alt.rstrip(".") + ", " + style._lower_first(rest)
    return alt + " " + rest[:1].upper() + rest[1:]
