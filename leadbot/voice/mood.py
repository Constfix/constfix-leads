"""SARAH-MOOD 18 Dec 2026: how the caller sounds, read from their words AND the length of their turns, so her turn
fits them the way a person's does. Pure code: no extra model call, no new spend.

  read(callers, her) -> Reading(mood, budget, note)
    callers: the caller's lines so far (oldest first); her: her own lines so far.
    mood:   'holding' | 'busy' | 'frustrated' | 'annoyed' | 'trailing' | 'confused' | 'hesitant' | 'rushed' | 'curt' |
            'chatty' | None
            (see NOTES-sarahmood.md)
    budget: the most words her turn should run this time (session lowers limits voice.turn_max_words to it), or None
    note:   one short line for the model (session._notes), or None
    again:  annoyed for the second time (or more) on this call: no pitch, offer to leave it (session treats the turn
            like a wrap-up: one sentence, no pitch, the close if nothing else is left)
    asked:  how many things they asked this turn (rushed callers: each answered in a few words, no question back)
  simpler(mood): for 'confused' / 'hesitant' her sentences are split shorter and a list keeps two items
    (session: script.split_long / short_list with these numbers) - one thing at a time.
  apology(sentence) / drop_apology(sentence): sorry once a call - a second apology of hers is cut out of the sentence
    (or the sentence goes); 'sorry, what was that?', 'sorry to hear that', the re-open line and any AI line are never
    touched or counted.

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

from . import script, social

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
    again: bool = False
    asked: int = 0


# ---------------------------------------------------------------- lesson 2: annoyed (on top of social.mood's words)
# robot calls: 'I get 10 of these calls a day.' (#270), 'Sarah, you've been all over the place.' (#274), 'you're a robot,
# that's a bit odd, honestly' (#308), 'What are we talking for?' (#285), 'Look.' (#288) - none read as annoyed before
_ANNOYED = re.compile(
    r"(?i)\b(?:i|we) (?:get|have|'ve had|had) (?:\w+ )?(?:of these|calls like (?:this|these))\b|"
    r"\b(?:another|one of these|more of these) (?:calls?|people|lot)\b|\ball over the place\b|"
    r"\byou(?:'re| are)(?:n'?t| not) (?:listening|making (?:any )?sense)\b|"
    r"\byou (?:still )?haven'?t (?:even )?(?:said|told me|answered|explained)\b|\bget on with it\b|\bspit it out\b|"
    r"\bwhat (?:is (?:it|this)|are we talking|are you (?:calling|ringing)) for\b|\bwhat'?s the point\b|"
    r"\bwho gave you (?:this|my|our) number\b|\bhow did you get (?:this|my|our) number\b|"
    r"\b(?:that'?s|this is) (?:a bit |really |very |so )?(?:odd|weird|creepy|rubbish|useless|pointless|"
    r"a joke)\b(?! (?:that|how|when|the))|\bis this a joke\b|\bgive me a break\b|^\W*(?:oh,? )?come on\W*$|"
    r"\bfor the (?:second|third|last) time\b|"
    r"\bi (?:just|already) (?:said|told you)\b|^\W*(?:look|listen)\W*$|^\W*(?:look|listen), ")


def annoyed(said: str | None) -> bool:
    """Their words sound annoyed: social.mood's own list (HUMAN2) or the ones robot callers used that it missed."""
    t = " ".join(str(said or "").split())
    if not t:
        return False
    if social.mood(t) == "annoyed":
        return True
    m = _ANNOYED.search(t)
    if m and re.match(r"(?i)^\W*(?:look|listen)\b", m.group(0)) and rushed(t):
        return False                                      # 'Look, I'm really rushed.' is a rush (lesson 7, #320)
    return bool(m)


# sorry once a call: what counts as an apology of hers (never a 'didn't catch that', a 'sorry to hear', her name/the
# re-open line or an AI line - those stay exactly as they are)
_APOLOGY = re.compile(r"(?i)\b(?:sorry|apologi[sz]e|apologies)\b")
_NOT_APOLOGY = re.compile(
    r"(?i)\bsorry to hear\b|\bsorry for your loss\b|\b(?:did ?n'?t|did not|could ?n'?t|not sure i|can'?t) (?:quite )?"
    r"(?:catch|hear|get)\b|\bmissed (?:that|what|the)\b|\bwhat was (?:that|it)\b|\bsay (?:that|it) again\b|"
    r"\bcome again\b|\bpardon\b|\bbroke up\b|\bit'?s sarah\b|\b(?:ai|a\.i\.|assistant|automated|robot|artificial|"
    r"not a (?:real )?person)\b")
_SORRY_LEAD = re.compile(r"(?i)^\W*(?:(?:oh|ah|right|okay|ok|look),?\s+)?(?:i'?m\s+(?:so\s+|really\s+|very\s+)?)?"
                         r"sorry\b[\s,.!-]*(?:about that|for that|for the (?:bother|trouble))?[\s,.!-]*")


def apology(sentence: str | None) -> bool:
    t = str(sentence or "")
    return bool(_APOLOGY.search(t)) and not _NOT_APOLOGY.search(t)


def drop_apology(sentence: str | None) -> str:
    """'Sorry, I'll keep it quick.' -> 'I'll keep it quick.'; 'Ah, I get that, sorry to add to the pile.' -> 'Ah, I get
    that.'; 'I'm sorry to have troubled you.' -> ''. Anything that isn't an apology is returned as it was."""
    t = " ".join(str(sentence or "").split())
    if not apology(t):
        return t
    rest = _SORRY_LEAD.sub("", t, count=1).strip()
    if rest != t and rest and not apology(rest) and words(rest) >= 2 and \
            not re.match(r"(?i)(?:to|for|about|if|that|i)\b", rest):          # 'sorry to bother you' is all apology
        return rest[:1].upper() + rest[1:]
    end = t[-1] if t[-1] in ".?!" else "."
    parts = [x.strip() for x in re.split(r"\s*[,;]\s*|\s+-\s+", t.rstrip(".?!")) if x.strip()]
    kept = [x for x in parts if not _APOLOGY.search(x)]
    if kept and len(kept) < len(parts) and words(" ".join(kept)) >= 2 and \
            not re.search(r"(?i)\b(?:and|so|but|or|to|for|the|a)$", kept[-1]):
        out = ", ".join(kept) + (end if end != "?" or kept[-1] == parts[-1] else ".")
        return out[:1].upper() + out[1:]
    return ""


# ---------------------------------------------------------------- lesson 3: confused / hesitant - slower, simpler
# robot calls: 'Right, I'm getting a bit lost here. Are you actually on Fixflo or Arthur? Or not?' (#277) got 27 words
# of pitch; the robots' confused card says 'Sorry, are you the plumbers?', mishears and asks again, lots of 'um'
_CONFUSED = re.compile(
    r"(?i)\b(?:i'?m|i am) (?:getting |a bit |a little |totally |so |completely )*(?:lost|confused|muddled)\b|"
    r"\byou'?ve lost me\b|\bi'?m not (?:following|with you)\b|\bi don'?t (?:follow|get it|get what|understand)\b|"
    r"\bwhat (?:do|did) you mean\b|\bwhat does that mean\b|\bi'?m not sure what (?:you|this|that|it)\b|"
    r"\b(?:are|is) (?:you|this|it) (?:the|a|from the) (?:plumbers?|council|electricians?|gas|insurance|bank|"
    r"surveyors?|builders?|cleaners?|agents?|landlord)\b|\bwhat (?:is it|are you) (?:exactly|actually)\b|"
    r"\bso what (?:is it|are you) (?:you do|after|selling)\b|\bwhich (?:one|company|firm) (?:are|is) (?:you|this)\b")
_HESITANT = re.compile(r"(?i)\b(?:um+|erm+|er+|uh+|hmm+|i'?m not (?:really )?sure|i'?m really not sure|i don'?t (?:really )?"
                       r"know|maybe|i suppose|i guess|i'?d have to (?:check|ask)|not sure|i'?ll (?:have a )?think)\b")
SPLIT_OVER = 8                # her statements split at ', and / so / but' past this many words (12 otherwise)
LIST_ITEMS = 2                # a list of three or more keeps two items (five-plus keeps three otherwise)


def confused(said: str | None) -> bool:
    """Their words say they're lost: script.confused (BRAIN6) or the ones robot callers used that it missed."""
    t = " ".join(str(said or "").split())
    return bool(t) and (script.confused(t) or bool(_CONFUSED.search(t)))


def hesitant(said: str | None) -> bool:
    """Unsure, feeling their way: two or more hesitations ('um', 'I'm not sure', 'maybe') in one turn; a pause
    written '...' counts as one (lesson 7: 'Right, well... Um, I'm not sure.' / 'I'm really not sure')."""
    t = str(said or "")
    return len(_HESITANT.findall(t)) + (1 if re.search(r"\.\.\.|\u2026", t) else 0) >= 2


# ---------------------------------------------------------------- lesson 7: what a rushed / unsure caller really says
# The lead's robot numbers since #266: misunderstandings a call - rushed 5.0, hesitant 2.33 (neutral 1.14). In the robot
# calls (#320 #325 #334) she misread three things in their turns:
#  - a request under the hedges: 'Right, well... Um, I'm not sure. Look, send me something in writing and I'll think
#    about it.' (#325) got 'Sounds good, I'll get that sent over. For when your usual lot can't get out?' and then
#    'no pressure at all. We're on file as a backup ...?' - never the address; they asked twice. (And this code read the
#    second one as 'chatty': long, no question.)
#  - a half-sentence: 'So what we'd want is, er... the thing is...' (#334) is not a finished turn: let them finish.
#  - 'Look, I'm really rushed.' (#320) was not read as rushed (it read as curt).
_WRITING = re.compile(
    r"(?i)\bin writing\b|\bsend (?:me|us|it|that|them|over|something|some info|the details|your details|details|"
    r"an e-?mail)\b[^.?!]{0,30}\b(?:writing|e-?mail|over|through|info|details)\b|\b(?:just )?(?:e-?mail|send) (?:me|us)"
    r" (?:something|the details|your details|some(?: more)? info|it|that)\b|\bput (?:it|that|something) in an e-?mail\b|"
    r"\bdrop (?:me|us) an e-?mail\b")
_TRAIL = re.compile(r"(?i)(?:\.\.\.|\u2026|\b(?:is|was|the|a|an|and|but|so|or|because|cos|like|that|to|of|with|we|i|"
                    r"er+|erm+|um+|uh+)[,\s]*-?)\s*$")
TRAIL_REPLY = "Go on."                                   # NEW WORDING (voice.mood; OPEN DECISIONS): only if she had
                                                         # nothing of 5 words or fewer of her own


def wants_writing(said: str | None) -> bool:
    """'Send me something in writing', 'just email me the details', 'put it in an email' - a request, even wrapped in
    'um, I'm not sure' (#325: 'I just send me something in writing'). SARAH-OBJECTIONS' SEND_NOTE asks for the
    address; here it only keeps such a turn from reading as 'chatty' (pitch back) and marks a hesitant turn as one
    that asked for something."""
    t = " ".join(str(said or "").split())
    return bool(t) and (script.email_go_ahead(t) or bool(_WRITING.search(t))) and not script.email_in(t)


def trailing(said: str | None) -> bool:
    """They stopped mid-sentence: the turn ends on '...' or on a word that needs more ('the thing is...', 'so we
    want, er'). A question or a short 'go on...' is a finished turn."""
    t = " ".join(str(said or "").split())
    if not t or "?" in t[-3:] or words(t) < 3:
        return False
    return bool(_TRAIL.search(t)) and not re.search(r"(?i)\b(?:go on|yeah|yes|okay|ok|right|sure|bye)\W*$", t)


def simpler(m: str | None) -> bool:
    return m in ("confused", "hesitant")


def plainer(sentence: str) -> str:
    """One thing at a time: a list of three or more keeps two items, and a statement over SPLIT_OVER words is split at
    ', and / so / but + subject' (both halves 4+ words). Questions and fixed wording come out as they went in."""
    if _AI_WORDS.search(str(sentence or "")):
        return sentence                                   # a line about what she is: never touched
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z])", " ".join(str(sentence or "").split()))
    return " ".join(script.split_long(script.short_list(x, LIST_ITEMS, 3), SPLIT_OVER) for x in parts if x)


_AI_WORDS = re.compile(r"(?i)\b(?:ai|a\.i\.|assistant|automated|robot|artificial|not a (?:real )?person|human)\b")
_LIST_NEXT = re.compile(r"^\s*,\s*(?:and |or )?[\w'-]+(?:\s+[\w'-]+){0,2}\s*(?:,|\band\b|\bor\b)")


_LIST_TAIL = re.compile(r"(?i)^\s*,?\s*(?:and |or |plus )?(?:that (?:sort|kind) of (?:thing|stuff|work)|and so on|all that|"
                        r"stuff like that|things like that|the usual|you name it)\b")
_PLACE = re.compile(r"(?i)\b(?:london|hertfordshire|herts|essex|kent|surrey|sussex|berkshire|berks|buckinghamshire|bucks|"
                    r"bedfordshire|beds|middlesex|boroughs?)\b")


def cut(sentence: str, max_words: int) -> str:
    """script.shorten (cut at a comma, never a fragment), but never inside a list: '..., so we do leaks.' (with
    ', damp and doors' or ', that sort of thing' after it) goes back to the comma before the list. A sentence naming
    the areas we cover (two places or more) is never cut: that is their answer (SARAH-STYLE keeps it whole too)."""
    t = " ".join(str(sentence or "").split())
    if len(_PLACE.findall(t)) >= 2:
        return t
    parts = re.split(r"(?<=[.!])\s+(?=[A-Z])", t)        # two sentences in one piece (WORDS / STYLE split them):
    if len(parts) > 1:                                    # whole sentences while they fit, else the first one cut
        kept = []
        for x in parts:
            if words(" ".join(kept + [x])) > max_words:
                break
            kept.append(x)
        return " ".join(kept) if kept else cut(parts[0], max_words)
    out = script.shorten(t, max_words)
    while out != t:
        head = out[:-1]
        last = re.split(r"\s*[,;]\s*", head)[-1]          # the head ends on a list's first item(s) only when its
        rest = t[len(head):]                              # last part is short and more items follow
        if not t.startswith(head) or len(last.split()) > 4 or not (_LIST_NEXT.match(rest) or _LIST_TAIL.match(rest)):
            return out
        shorter = script.shorten(t, len(head.split()) - 1)
        if shorter == out:
            return out
        out = shorter
    return out


# ---------------------------------------------------------------- lesson 4: rushed - their questions first, no detour
# robot #272 (rushed, 10 misunderstandings): 'I've got about two minutes. What trades do you cover, and which London
# areas?' got the trades and HER question ('Which area is your block in?'); they asked 'which areas' three times.
# social.py's rushed note says 'one short point or question' - so she answered one of their two questions.
_RUSHED = re.compile(
    r"(?i)\b(?:i'?m|we'?re|this is|it'?s|i am) (?:really |a bit |so |very |quite )?rushed\b|"
    r"\b(?:i'?ve |i |we'?ve )?(?:only )?got (?:about |maybe |like )?(?:two|a couple of|five|a few|one|a) "
    r"(?:minutes?|mins?|secs?|seconds?)\b|\bquickly\W*$|\bkeep it (?:short|brief|quick)\b|\bshort version\b|"
    r"\bcut to the chase\b|\bbottom line\b|\bmake it snappy\b|\bbetween meetings\b|\bon my way (?:out|in)\b|"
    r"\b(?:got|have) to (?:run|dash|go) (?:soon|in a (?:sec|minute|moment))\b|\bin a (?:rush|hurry)\b")
_QSPLIT = re.compile(r"(?i)\b(?:and|or|also|plus)\s+(?:which|what|where|who|how|when|do you|are you|have you|can you|"
                     r"is it|is there|does it|will you)\b")


def rushed(said: str | None) -> bool:
    """Short of time: social.mood's 'rushed' words or the ones robot callers used that it missed."""
    t = " ".join(str(said or "").split())
    return bool(t) and (social.mood(t) == "rushed" or bool(_RUSHED.search(t)))


def questions(said: str | None) -> int:
    """How many things they asked: each '?' and each 'and which / and do you ...' inside a question."""
    t = " ".join(str(said or "").split())
    qs = re.findall(r"[^.?!]*\?", t)
    return len(qs) + sum(len(_QSPLIT.findall(q)) for q in qs)


# ---------------------------------------------------------------- lesson 5: 'hold on' / 'I'm busy' - a few words
# The teacher (SARAH-TEACH #6): real replies to 'hold on / I'm busy / call me back' are a median 4 words; robot calls
# #280 #298 #299 #306 got 20-29 words plus an either/or question ('Is there a better time to try you, or would an
# email with our details be easier?'). Measured again here (6,000 calls): after a short 'hold on / one sec' turn the
# next turn is median 7 words (p25 3, p75 12); after 'call me back' median 7.5. SARAH-FLOW owns what happens on a busy
# call (one question, then the close); this only makes her one turn short.
_HOLD = re.compile(
    r"(?i)^\W*(?:(?:oh|sorry|right|yeah|okay|ok),?\s+)?(?:hold on|hang on|one sec(?:ond)?|one moment|just a (?:sec|second|"
    r"moment|minute)|bear with me|give me a (?:sec|second|moment|minute)|wait a (?:sec|second|moment|minute))\b"
    r"(?: a (?:sec|second|moment|minute))?(?:,? (?:please|sorry|love|mate))?[\s,.!-]*"
    r"(?:(?:i'?ll|let me|i'?m just|i just need to|someone'?s|there'?s someone)\b[^?]{0,40})?[.!]?\s*$")
_ABOUT_HER = re.compile(r"(?i)\b(?:you'?re|are you|is this|who|what|robot|ai|a\.i\.|machine|real person|recording)\b")
HOLD_REPLY = "No worries."                                # an existing REACTIONS line: said only if she had nothing short
BUSY_REACTION_MAX = 5                                     # words: her one reaction on a busy turn ('Oh, no problem.')
_EITHER = re.compile(r"(?i)^(.*?\w.*?)\s*(?:,|\s-)\s*or (?:would|should|shall|is|are|do|does|can|could|will|maybe|"
                     r"perhaps|if|i could|we could|an?|just)\b[^?]*\?\s*$")


def holding(said: str | None) -> bool:
    """'Hold on.' / 'Hang on, let me grab a pen.' / 'One sec, someone's at the door.' - they'll be back; nothing about
    her (an 'are you a robot?' after 'hang on' is that question, answered in code)."""
    t = " ".join(str(said or "").split())
    return bool(_HOLD.match(t)) and not _ABOUT_HER.search(t)


# lesson 8 (Teacher's #9, the archive sweep): the reply to 'hold on / I'm busy / call me back' is median 4 words, 66% in
# 6 or fewer (n=2,335); hers were 13+ words 11 times (#280 T5 24, #298 T5 25, #299 T5 29, #306 T5 25, #313 T3, #320
# T3) and after lesson 5 still 9-16 ('Oh, no problem at all. Um, is there a better time for me to try you?'). Her one
# question past BUSY_Q_MAX words becomes a short one (NEW WORDING, voice.mood: robot calls + Ray's test phone; OPEN
# DECISIONS), her reaction its core ('Oh, no problem at all.' -> 'No problem.'), no 'um'. SARAH-FLOW's kind exit
# follows as before: their answer or a silence -> 'I'll let you go.' + Ray's close.
BUSY_Q = "When's a better time?"
BUSY_Q_EMAIL = "Shall I email instead?"                   # when a time ask would be dropped (they said yes to the time)
BUSY_Q_MAX = 7


def core_reaction(sentence: str) -> str:
    """'Oh, no problem at all.' -> 'No problem.'; 'No worries at all.' -> 'No worries.'; a short one stays."""
    t = " ".join(str(sentence or "").split())
    if words(t) <= 3:
        return t
    rest = re.sub(r"(?i)^\W*(?:(?:oh|ah|mm+|right|okay|ok)\W+)?", "", t)
    r = script.reaction_of(rest)
    if not r:
        return t
    if words(re.sub(r"(?i)^" + r"\W+".join(map(re.escape, r.split())) + r"\W*(?:at all)?\W*", "", rest)) > 0:
        return t                                          # more than a reaction: left as it is
    core = re.sub(r"(?i)\s+at all$", "", r)
    return core[:1].upper() + core[1:] + "."


def one_option(question: str, second: bool = False) -> str:
    """'Is there a better time to try you, or would an email with our details be easier?' -> 'Is there a better time
    to try you?' (the first option: Ray's prompt asks to agree a better time), or with second=True -> 'Would an email
    with our details be easier?' (session: when a time ask would be dropped - they already said yes to the time).
    Anything else comes back as it was."""
    t = " ".join(str(question or "").split())
    m = _EITHER.match(t)
    if not m or words(m.group(1)) < 4 or _AI_WORDS.search(t):
        return t
    if second:
        rest = re.sub(r"(?i)^\s*(?:,|\s-)?\s*or\s+", "", t[m.end(1):])
        return rest[:1].upper() + rest[1:] if words(rest) >= 3 else t
    return m.group(1).rstrip(" ,;-") + "?"


# ---------------------------------------------------------------- lesson 6: annoyed WITH HER (Ray's call #23)
# 'Why did you say "Got it"? ... be more humanly like we agreed', 'Did I ask you for that? Why are you taking your time
# mumbling, bumbling all these things?', 'I don't even know what the call is about.' She answered with five apologies
# ('Sorry, that's my fault. I've been muddling this up.'), talk about herself ('I said "Got it" and I still haven't
# told you ...') and the same intro line again. A person: one calm, short acknowledgement, then exactly what was asked
# for, given properly - no apology loop, no line said twice. They still want the conversation, so this is not the
# 'annoyed again -> way out' of lesson 2 (that stays for annoyance at the call itself).
_AT_HER = re.compile(
    r"(?i)\bwhy (?:did|do|are|would|have|can'?t|could ?n'?t|can you not|could you not)? ?you\b[^.?!]{0,40}?\b(?:say|said|"
    r"saying|thank|tank|talking about|talk about|keep|taking|take so long|mumbl\w*|bumbl\w*|rambl\w*|repeat\w*|go(?:ing)? "
    r"on about)\b|\bdid i ask (?:you )?(?:for|about) (?:that|this|it)\b|\bwhy did i ask\b|"
    r"\b(?:you'?re|you are) (?:really |so |very |just |being )?(?:annoying|irritating|rambling|mumbling|waffling|"
    r"not listening|not making (?:any )?sense|confusing me)\b|\bbe more (?:human|natural|normal)\w*\b|"
    r"\b(?:mumbling|bumbling|waffling)\b|\bstop (?:saying|repeating|apologi[sz]ing|rambling|waffling)\b|"
    r"\byou keep (?:saying|repeating|apologi[sz]ing|asking)\b|\btaking (?:so |too )?long to (?:reply|answer|respond)\b|"
    r"\bi (?:still )?don'?t (?:even )?know what (?:the|this|your) call is (?:about|for)\b|"
    r"\byou (?:still )?haven'?t (?:even )?(?:said|told me|explained) what (?:you|this|it)\b")
_ASKS_IF_AI = re.compile(r"(?i)\b(?:are|is) (?:you|this|it|she) (?:a |an )?(?:real|human|person|robot|ai|a\.i\.|machine|"
                         r"recording|bot|computer)\b")
_ABOUT_CALL = re.compile(r"(?i)\bwhat(?:'s| is| was)? (?:this|the|your|it) (?:call )?(?:all )?about\b|\bwhat (?:is|was) "
                         r"(?:this|the) call\b|\bwhat(?:'s| is) (?:this|it) about\b|\bwhat do you (?:do|want)\b|\bwhy are "
                         r"you (?:calling|ringing)\b|\bdon'?t (?:even )?know what (?:the|this|your) call is\b|"
                         r"\bhaven'?t (?:even )?(?:said|told me|explained) what you\b")
_SELF_BLAME = re.compile(
    r"(?i)\b(?:that'?s|it'?s|that was) (?:all )?(?:my fault|on me|my bad|my mistake)\b|\bmy (?:fault|bad|mistake)\b|"
    r"\bi (?:was|'?ve been|have been|am|'?m) (?:just |a bit |really )?(?:rambling|muddling|waffling|mumbling|going on|"
    r"confusing (?:you|things)|all over the place)\b|\b(?:that|it) came out wrong\b|\bi didn'?t mean to (?:take up|waste)\b|"
    r"\bi (?:still )?haven'?t (?:told|said|explained)\b|\bi said ['\"]?got it\b|\bi'?ve been muddl\w+\b")
_CHEAP_ACK = re.compile(r"(?i)^\W*(?:got it|no worries(?: at all)?|sure|brilliant|perfect|lovely|great|right,? thanks|"
                        r"thanks|thank you|okay,? thanks|i see)\b[.!,]*\s*")
_FILLER = frozenset("so um uh er erm well right okay ok yeah yes basically quickly quick version just then".split())


def frustrated(said: str | None) -> bool:
    """Annoyed with HER - how she talks or what she said ('why did you say got it?', 'be more human', 'did I ask you
    for that?', 'you're mumbling'). Never a question whether she's an AI / a person: that one is answered in code."""
    t = " ".join(str(said or "").split())
    return bool(t) and bool(_AT_HER.search(t)) and not _ASKS_IF_AI.search(t)


def self_blame(sentence: str | None) -> bool:
    """'Sorry, that's my fault. I've been muddling this up.', 'I said "Got it" and I still haven't told you ...' -
    talk about her own performance. A line about what she is (AI / assistant) never counts."""
    t = str(sentence or "")
    return (bool(_SELF_BLAME.search(t)) or script.self_talk(t)) and not _AI_WORDS.search(t)


_DEFENSIVE = re.compile(r"(?i)^\W*(?:you asked (?:what|me|about|for)|as you asked|like i said|as i said|i did say)\b")


def defensive(sentence: str | None) -> bool:
    """'You asked what this is about, so, quickly.' - arguing the point to a caller annoyed with her (Ray #23)."""
    return bool(_DEFENSIVE.search(str(sentence or ""))) and not _AI_WORDS.search(str(sentence or ""))


def cheap_ack(sentence: str) -> str:
    """'Got it. So we're ...' -> 'So we're ...' for a caller annoyed with her (Ray #23: 'why did you say got it?')."""
    t = " ".join(str(sentence or "").split())
    rest = _CHEAP_ACK.sub("", t, count=1).strip()
    return (rest[:1].upper() + rest[1:]) if rest != t else t


def _content(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9']+", str(text or "").lower()) if w not in _FILLER]


def repeats(sentence: str | None, before) -> bool:
    """She said (nearly) this sentence earlier on the call: 6+ content words, 80% the same both ways, fillers ('so',
    'um', 'quickly') left out - 'So, um, we're a London repairs and maintenance firm.' then 'You asked what this is
    about, so, quickly: we're a London repairs and maintenance firm.'"""
    parts = [x for x in re.split(r"(?<=:)\s+", str(sentence or "")) if x.strip()]
    if len(parts) > 1:                                    # 'You asked what this is about, so, quickly: we're a ...'
        return any(repeats(x, before) for x in parts)
    w = _content(sentence)
    if len(w) < 6:
        return False
    for line in before or ():
        for snt in re.split(r"(?<=[.?!:])\s+", str(line or "")):
            ws = set(_content(snt))
            if len(ws) >= 5 and sum(x in ws for x in w) / len(w) >= 0.8 and len(ws & set(w)) / len(ws) >= 0.8:
                return True
    return False


NOTE = {
    "curt": "They're answering in a word or two: keep yours short too - one short line and one question, about a "
            "dozen words in all.",
    "chatty": "They're chatty and friendly: be a touch warmer - react to one thing they said, in a few words - then "
              "steer back with one question. No extra length.",
}
NOTE["confused"] = ("They're confused: slow down and keep it simple - one thing at a time, short plain sentences "
                    "(under ten words each), no lists. Say plainly what we do or why you called, then one easy "
                    "question.")
NOTE["confused_brain"] = ("Slow down: one thing at a time, short plain sentences (under ten words each), no lists. "
                          "If they asked something, answer just that first.")     # BRAIN6's note says the rest
NOTE["hesitant"] = ("They sound unsure: be patient and simple - one short point, then one easy question they can "
                    "answer without checking anything. No pressure.")
NOTE["rushed"] = ("They're short of time: keep it brief - about a dozen words - or offer to send our details by "
                  "email.")
ANSWER_ALL = ("They're in a hurry and asked {n} things: answer each one, in a few plain words, in the order they asked "
              "- then stop. No question back this time; they'll tell you what they want next.")
NOTE["trailing"] = ("They stopped mid-sentence: let them finish - just a short 'Go on.' or 'Mm?', nothing else.")
NOTE["hesitant_ask"] = ("They sound unsure, but they asked for something: do exactly that first, plainly - then stop. "
                        "No pressure and no pitch.")
NOTE["holding"] = ("They asked you to hold on: a word or two at most, then wait quietly. No question, nothing else.")
NOTE["busy"] = ("Real people answer this in about four words: one tiny reaction and one very short question, like "
                "'When's a better time?' - not an either/or, no apology, no 'um'.")
FRUSTRATED = ("They're annoyed with how you're coming across. One calm, short acknowledgement first - like 'Fair "
              "enough, let me be clearer.' - no 'sorry', no 'Got it', no 'um', nothing about yourself or how you've been "
              "explaining, no arguing. Then exactly what they asked for, given properly: {what}. Never a line you've "
              "already said on this call - say it differently and more simply.")
# said in code only when every sentence of hers was dropped on such a turn (all talk about herself / lines said before):
# NEW WORDING (limits voice.mood, robot calls + Ray's test phone; OPEN DECISIONS). The acknowledgement is the lead's.
CLEARER_ACK = "Fair enough, let me be clearer."
CLEARER = ("We're ConstFix, a London repairs and maintenance firm, and we'd like to be on your contractor list for "
           "repairs in your blocks.")
ACK_ONLY = "Fair enough."                                # an existing REACTIONS line: the clearer line was said already
WHAT_CALL = ("what this call is about - in two plain sentences: we're ConstFix, a London repairs and maintenance firm, "
             "and we'd like to be on their contractor list so they can call us when a block needs a repair; then one "
             "simple question")
# LEAD 18 Dec (release 0244, Ray's #23: 'we're a London repairs firm' x5): once what we are was said on the call, the
# annoyed note never asks for the description again (SARAH-FLOW / SARAH-OBJECTIONS: said once)
WHAT_CALL_DESCRIBED = ("what this call is about - in plain words, without saying again what we are: we'd like a place on "
                       "their contractor list so they can call us when a block needs a repair; then one simple question")
_DESCRIBED = re.compile(r"(?i)\brepairs?\s+(?:and\s+maintenance\s+)?(?:firm|company)\b")
WHAT_THEIRS = "their question, answered straight"
WHAT_NEXT = "why you're calling in one plain sentence, then one simple question"
NOTE["annoyed"] = ("They sound annoyed: stay calm and brief, about a dozen words - no cheer, no 'um', no hard sell "
                   "- and offer to leave it (our details by email, or leave it there).")
NOTE["annoyed_social"] = "Keep it to about a dozen words, calm."       # social.py's annoyed note says the rest
SORRY_DONE = " You've already said sorry once on this call: not again."
SORRY_ONCE = " Say sorry at most once on the whole call."
AGAIN = ("They're still annoyed: don't pitch. One short, calm sentence offering to leave it there or send our details "
         "by email - or add [END]. Never argue.")
BUDGET = {"curt": CURT_BUDGET, "annoyed": CURT_BUDGET, "confused": CURT_BUDGET, "hesitant": CURT_BUDGET,
          "rushed": CURT_BUDGET}


def _curt(last: str, before: str | None) -> bool:
    """A reply of a word or two (not a question, a greeting or 'who's this'), and the one before it short too."""
    return 0 < words(last) <= CURT_MAX_WORDS and not _NOT_CURT.search(last) and \
        (before is None or words(before) <= 5)


def _chatty(last: str) -> bool:
    """A long turn that tells her things and asks nothing: 15+ words with no question in them (a long turn that ends
    in a question is them pressing for an answer, not chatting), no hedging and no request for it in writing
    (lesson 7: '... I'm really not sure, just send me something in writing and I'll have a think.' is not chat)."""
    return words(last) >= CHATTY_MIN_WORDS and "?" not in last and not _HESITANT.search(last) and \
        not wants_writing(last)


def read(callers: list[str] | None, her: list[str] | None = None) -> Reading:
    """The mood of the caller's last turn, the most words her reply should run, and the note for the model."""
    lines = [" ".join(str(x or "").split()) for x in (callers or []) if str(x or "").strip()]
    if not lines:
        return Reading()
    last, before = lines[-1], (lines[-2] if len(lines) > 1 else None)
    if holding(last):
        return Reading("holding", None, NOTE["holding"])
    if script.cant_talk(last):                           # SARAH-FLOW's turn: her one short question, then the close
        return Reading("busy", None, NOTE["busy"])
    if frustrated(last):
        call_q = WHAT_CALL_DESCRIBED if any(_DESCRIBED.search(str(x or "")) for x in (her or [])) else WHAT_CALL
        what = call_q if any(_ABOUT_CALL.search(x) for x in lines[-2:]) else \
            WHAT_THEIRS if re.search(r"\b(?:what|which|how|who|where|when|do you|are you|can you)\b[^?]*\?", last) and \
            not re.search(r"(?i)^\W*(?:why|did i)\b", last) else WHAT_NEXT
        return Reading("frustrated", None, FRUSTRATED.format(what=what), asked=int(what in (WHAT_CALL,
                                                                                         WHAT_CALL_DESCRIBED)))
    if annoyed(last):
        sorry = any(apology(x) for x in (her or []))
        if sum(annoyed(x) and not frustrated(x) for x in lines) >= 2:   # annoyed at the call twice (not at her)
            return Reading("annoyed", CURT_BUDGET, AGAIN + (SORRY_DONE if sorry else ""), again=True)
        base = NOTE["annoyed_social"] if social.mood(last) == "annoyed" else NOTE["annoyed"]
        return Reading("annoyed", CURT_BUDGET, base + (SORRY_DONE if sorry else SORRY_ONCE))
    if trailing(last):
        return Reading("trailing", None, NOTE["trailing"])
    if confused(last):
        return Reading("confused", CURT_BUDGET, NOTE["confused_brain"] if script.confused(last) else NOTE["confused"])
    if hesitant(last):
        asks = wants_writing(last) or "?" in last
        return Reading("hesitant", None if asks else CURT_BUDGET, NOTE["hesitant_ask"] if asks else NOTE["hesitant"])
    if any(rushed(x) for x in lines):                    # short of time stays true for the call
        n = questions(last)
        if n >= 2:
            return Reading("rushed", CURT_BUDGET, ANSWER_ALL.format(n="two" if n == 2 else "a few"), asked=n)
        # social.py already notes a rush said this turn; a rush said earlier gets this one
        return Reading("rushed", CURT_BUDGET, None if social.mood(last) == "rushed" else NOTE["rushed"], asked=n)
    m = "curt" if _curt(last, before) else "chatty" if _chatty(last) else None
    if m is None:
        return Reading()
    return Reading(m, BUDGET.get(m), NOTE[m])

