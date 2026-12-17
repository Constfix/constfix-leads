"""SARAH-WORDS 18 Dec: the wording of Sarah's own MODEL sentences, after check_reply / script.british and the
SARAH-STYLE reply shape, before the voice (limits voice.words_tidy: true, 'robot' (default: robot calls only) or false).

Measured on robot calls since #266 against 11,407 real home-service calls (AIxBlock; counts only, no sentence from
the set is used anywhere): see NOTES-sarahwords.md. What this does, one lesson at a time:
  1. AI tells the earlier filters let through ('I appreciate that', 'Just to confirm', "That's a great question",
     'makes total sense', 'rest assured', 'feel free to', 'ensure' ...) become what a British office caller says, or
     go; the clause goes, the point stays.
  2. Short sentences like real people (real calls: median 4 words, 17% over 10; hers on #266-#308: median 8, 35%
     over 10). A statement glued to its question ('Sorry, I didn't quite catch that, could you say it again?'), a
     colon or a dash between two clauses, or a statement over 10 words joined by ', and we ...' is said as two
     sentences, and so is a statement with its examples tacked on ('We do the day-to-day repairs, leaks, doors, that
     sort of thing.' -> '... repairs. Leaks, doors, that sort of thing.'). Still one question: an either-or question
     ('..., or would ...?') is never split. Nothing is added. Lesson 10 (the lead: hers a median 7 words on robot
     calls #360+ and Ray's #20-#23, humans 5): split from 8 words, also at a comma splice (', it's ...', ', and all our
     ...', ', with ...', ', our own team ...'), and throat-clearing lead-ins go ('So basically what we do is ...',
     'The thing is, ...', 'Quick version: ...', 'Mainly it's that ...').
  3. British, never overdone: the British office word where the meaning is the same ("I'm ringing about", 'Have you
     got a form?', 'pass that on', 'at the weekend'); at most one British marker a turn (brilliant, lovely, cheers, no
     worries, to be honest ...) and each set phrase once a call ('a quick one', 'I'll keep it quick', 'that sort of
     thing', 'basically'): a repeat becomes the plain word or goes.
  4. Fewer 'sorry's (the biggest gap: 39.5 a hundred of her turns on #266-#308 vs 2.1 in real calls). Asking them
     to say it again ('Sorry, what was that?' - Ray's line), sympathy ('sorry to hear that') and owning a mistake
     ('Sorry, my mistake.') stay. Sorry for the line goes (never blame the line). 'Sorry to catch you at a busy
     moment' is said once a call at most. A 'Sorry,' in front of a plain point ('Sorry, I'll keep it quick.') goes,
     and so does any second sorry in a turn.
  5. Asking them to say it again, short (real people: 2 words, 90% use 3 or fewer; hers: median 8, up to 16 -
     #285 T13, #294 T5): a question that only asks for a repeat becomes 'Sorry?', 'Sorry, say again?', 'Sorry, what
     was that?' or 'Pardon?' (not the one she said last), a statement 'Sorry, didn't catch that.'; a long lead before a real check goes ('Sorry, I didn't
     quite catch that last bit, did you say ...?' -> 'Sorry, did you say ...?'); a second ask in a turn goes. A check
     of what they said, an email / name / spelling ask and Ray's own 'Sorry, didn't quite catch that, say again?'
     stay as written.
  6. No self-blame runs (Ray's test call #23: 'Sorry, I was rambling there', 'Sorry, that came out wrong', 'Sorry, I
     think I've been muddling things up, and that's on me', "Sorry, that's my fault. I've been muddling this up").
     People own a slip in two or three words and move on: the first slip of a call is 'My mistake.' (a short one she
     wrote - 'Sorry, my mistake.' - stays as it is), every later one goes; the rest of the sentence (the answer)
     stays. 'My mistake.' has no 'sorry', so SARAH-MOOD's sorry-once budget is untouched.
  7. One plain question (hers on #266-#308: an either/or 9.9 a hundred turns, 'Would you be open to ...?' 7.4; real
     calls: almost none of either). An either/or keeps its first option ('Is there a better time to try you, or would
     an email be easier?' -> 'Is there a better time to try you?'), except: the option that asks for the email address
     (SARAH-PITCH's EMAIL_ASK) wins, and for a caller who can't talk the 'better time' option wins (SARAH-MOOD's busy
     rule, which runs before this and has usually chosen already). 'Would you be open to adding us to your list?' ->
     'Could you add us to your list?'; '... open to us sending our details over?' -> "What's the best email to send
     our details to?" (PITCH's straight ask); 'Would you be open to that?' -> 'Would that be okay?'.
  8. One opener a turn, then the content (Ray's #22: 'Sure. Brilliant, thanks, that's plenty of time', 'Right. Of
     course. Um, we're ...', 'Mm, okay. Sorry, I know that's a lot.', 'Sure. That makes sense, um, I'll stop ...';
     #21: 'Yeah, um, not bad'). The quick acknowledgement clip (TIMING / ACKS) IS the opener: after it, the reply's
     own opening reactions go, and an 'um' glued to them goes too (`after_clip`, called by agent.answer_chunk and
     for the transcript). Inside a turn, after a reaction, a filler line ('I know that's a lot.', 'No worries.',
     'Happy to chat.') goes; and an 'um' is only ever in the first sentence with content. ACKS still chooses which
     word comes first; this only removes the second one.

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
    return any(n == x or (len(n.split()) >= 6 and n in x) for x in fixed)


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


# ---------------------------------------------------------------- 2. short sentences
SHORT_OVER_WORDS = 8                                     # lesson 10: real people's median is 4-5 words (#360+:
                                                         # hers 7, 27% over 10); was 10 in lesson 2
_Q_WORD = (r"(?:could|would|can|shall|should|is|are|do|does|did|will|have|has|what|what's|who|who's|where|how|which|"
           r"when|any chance)")
_GLUED_Q = re.compile(r"(?i),\s+(?:(so|and|but)\s+)?(?=" + _Q_WORD + r"\b)")
_SUBORD = re.compile(r"(?i)^(?:(?:yeah|so|and|but|oh|ah|um|right|okay|well),?\s+)*(?:if|when|whenever|while|as|since|"
                     r"because|although|though|once|before|after|unless|whether|in case|just so|so that|where|what|who|"
                     r"which|how|could|would|can|shall|should|is|are|do|does|did|will|have|has|any)\b")
_HAS_SUBJ = re.compile(r"(?i)\b(?:i|we|you|they|it|that|there|this|he|she)(?:'\w+)?\b")
_DASH = re.compile(r"\s+(?:-|\u2013|\u2014)\s+|\s*\u2014\s*")
_COLON = re.compile(r":\s+(?=\S)")


def _n(s: str) -> int:
    return len(re.findall(r"[A-Za-z0-9']+", s))


def _cap(s: str) -> str:
    s = s.strip()
    return s[:1].upper() + s[1:] if s and not re.match(r"[A-Za-z]+[A-Z]", s) else s


def shorter(text: str, over: int = SHORT_OVER_WORDS) -> str:
    """Lesson 2: 'Sorry, I didn't quite catch that, could you say it again?' -> 'Sorry, I didn't quite catch that.
    Could you say it again?'; 'It's just a quick one about contractors, so would now be alright?' -> 'It's just a
    quick one about contractors. So would now be alright?'; 'We cover all of London \u2014 and we have our own van.'
    -> 'We cover all of London. And we have our own van.' Only where both halves keep 3+ words (the head 4+) and the
    sentence runs past `over` words; never an either-or question, never inside a list of places."""
    t = " ".join(str(text or "").split())
    if _n(t) <= over:
        return t
    from . import script
    if t.endswith("?") and ", or " not in t and " or " not in t.split("?")[0][-40:]:
        for m in _GLUED_Q.finditer(t):                   # the statement, then its question
            head, tail = t[:m.start()], t[m.end():]
            if "?" in head or _n(head) < 4 or _n(tail) < 3 or not tail.endswith("?") or _SUBORD.match(head) or \
                    not _HAS_SUBJ.search(head) or re.search(r"(?i)\bor$", head):
                continue
            lead = (m.group(1) + " ") if m.group(1) and m.group(1).lower() != "and" else ""
            return shorter(head.rstrip(" ,;") + ".", over) + " " + _cap(lead + tail)
    if not t.endswith("?"):                              # 'We do the day-to-day repairs, leaks, doors, that sort of
        for m in re.finditer(r",\s+", t):                # thing.' -> '... repairs. Leaks, doors, that sort of thing.'
            head, tail = t[:m.start()], t[m.end():]
            if _n(head) < 5 or _SUBORD.match(head) or not _HAS_SUBJ.search(head) or len(script._PLACES.findall(t)) >= 2:
                continue
            body = re.sub(r"(?i)^(?:so|like|things like|mainly|mostly|mostly things like|stuff like)\s+", "", tail)
            if body == tail and not re.search(r"(?i)\b(?:stuff|work|repairs|maintenance|firm|company|things|jobs|"
                                              r"bits)$", head):
                break                                    # 'We send photos, an invoice and a report.' is one list
            items = [x for x in re.split(r"(?i)\s*,\s*|\s+(?:and|or)\s+", body.rstrip(".!")) if x.strip()]
            if len(items) >= 2 and all(_n(x) <= 4 for x in items) and not re.search(
                    r"(?i)\b(?:is|are|was|were|do|does|did|have|has|can|will|would|we|i|you|they|it's|that's)\b",
                    re.sub(r"(?i)that (?:sort|kind) of (?:thing|stuff)|that sort of day-to-day \w+(?: \w+)?", "", body)):
                return shorter(head.rstrip(" ,;") + ".", over) + " " + _cap(tail)
            break
    for rx in (_COLON, _DASH):                           # 'I'll be quick: would you ...?' / 'X \u2014 and Y'
        m = rx.search(t)
        if m:
            head, tail = t[:m.start()], t[m.end():]
            if _n(head) >= 3 and _n(tail) >= 3 and not _SUBORD.match(head) and \
                    len(script._PLACES.findall(tail)) < 2:
                return shorter(head.rstrip(" ,;") + ".", over) + " " + shorter(_cap(tail), over)
    for m in (_SPLICE.finditer(t) if not t.endswith("?") else ()):   # lesson 10: '..., it's just us asking' /
        head, tail = t[:m.start()], t[m.end():]                       # '..., and all our operatives are ...'
        if _n(head) >= 4 and _n(tail) >= 3 and _HAS_SUBJ.search(head) and not _SUBORD.match(head) and \
                len(script._PLACES.findall(t)) < 2 and not re.search(r"(?i)\b(?:between|both|either)\b", head):
            lead = m.group("keep") or ""
            if lead.strip().lower() == "with" and re.match(r"(?i)no\b", tail):
                lead = ""                                # ', with no extra charge' -> '. No extra charge.'
            return shorter(head.rstrip(" ,;") + ".", over) + " " + shorter(_cap(lead + tail), over)
    for m in (_AND_JOIN.finditer(t) if not t.endswith("?") else ()):
        head, tail = t[:m.start()], t[m.end():]
        if _n(head) >= 4 and _n(tail) >= 4 and _HAS_SUBJ.search(head) and not _SUBORD.match(head) and \
                not re.search(r"(?i)\b(?:between|both|either)\b", head):
            conj = m.group(1).lower()
            tail = (conj.capitalize() + " " + tail) if conj in ("but", "so") else _cap(tail)
            return shorter(head.rstrip(" ,;") + ".", over) + " " + shorter(tail, over)
    return script.split_long(t, over)


# lesson 10: '... firm and I'm ringing to ...' (no comma): two sentences when both halves stand on their own
_AND_JOIN = re.compile(r"(?i)\s+(and|but|so)\s+(?=(?:i'?m|i'?ll|i'?ve|we'?re|we'?ve|we'?ll|it'?s|that'?s|they'?re|"
                       r"you'?re|there'?s)\s)")
# lesson 10: comma splices and tacked-on descriptions said as their own short sentence
_SPLICE = re.compile(
    r"(?i),\s+(?:(?:and|but)\s+)?(?P<keep>(?:it'?s|that'?s|i'?m|i'?ll|we'?re|we'?ve|we'?ll|you'?ve|you'?re|there'?s|"
    r"they'?re|all our|every job|everything|our own|our|around|with|plus|even|as a|as an)\s+)(?=\S)")
# throat-clearing lead-ins nobody needs ('So basically what we do is ...', 'The thing is, ...', 'Quick version: ...')
_LEAD_INS = tuple((re.compile(rx, re.I), rep) for rx, rep in (
    (r"^(?:(?:so|yeah|um|okay|right),?\s+)*basically,?\s+what we do is,?\s+(?=(?:fix|cover|handle|look after|take on|"
     r"do)\b)", "we "),
    (r"^(?:(?:so|yeah|um|okay|right),?\s+)*(?:basically,?\s+)?what we do is,?\s+(?=(?:fix|cover|handle|look after|take "
     r"on|do)\b)", "we "),
    (r"^(?:(?:so|yeah|um|okay|right),?\s+)*(?:basically,?\s+)?what we do is,?\s+", "we do "),
    (r"^(?:(?:so|yeah|um),?\s+)*basically,?\s+(?=\S)", ""),
    (r"^(?:(?:so|yeah),?\s+)*(?:the )?(?:main |only )?thing is,?\s+(?:that\s+)?", ""),
    (r"^(?:(?:so|yeah),?\s+)*the reason i'?m (?:calling|ringing) is (?:that |because )?(?:i'?d like |we'?d like )?to\s+",
     "I'm ringing to "),
    (r"^(?:(?:so|yeah),?\s+)*(?:mainly|mostly|really),?\s+it'?s that\s+", ""),
    (r"^(?:just )?to give you (?:a bit of |some )?(?:background|context),?\s+", ""),
    (r"^i just wanted to (?:say|let you know|mention)(?: that)?,?\s+", ""),
    (r"^(?:the )?(?:quick|short) (?:version|answer)(?: is)?[,:]?\s+", ""),
    (r"^(?:in short|long story short|put simply|simply put|in a nutshell),?\s+", ""),
))


def no_lead_in(text: str) -> str:
    """Lesson 10: 'So basically what we do is fix things in blocks.' -> 'We fix things in blocks.'; 'Quick version:
    we're a London repairs firm.' -> "We're a London repairs firm."; 'Mainly it's that we're on call 24/7.' -> "We're on
    call 24/7." Only at the start, and only when something real follows."""
    t = text
    for rx, rep in _LEAD_INS:
        m = rx.match(t)
        if m and _n(t[m.end():]) >= 3:
            t = rep + t[m.end():]
            break
    return _cap(t) if t != text else text


# ---------------------------------------------------------------- 3. British, never overdone
_UK = tuple((re.compile(rx, re.I), rep) for rx, rep in (
    (r"\b(I'?m|I am|we'?re|we are|it'?s Sarah) (just )?calling (about|to|because|from|round)\b", r"\1 \2ringing \3"),
    (r"\bdo you have (a|an|any|someone|anyone|somebody)\b", r"have you got \1"),
    (r"\bpass (that|it|this) along\b", r"pass \1 on"),
    (r"\ba couple (?=things|questions|minutes|bits|of)", "a couple "),
    (r"\ba couple (?=things|questions|minutes|bits)", "a couple of "),
    (r"\bon the weekend\b", "at the weekend"), (r"\bdifferent than\b", "different from"),
    (r"\banyways\b", "anyway"),
))
# a British marker: (its key, pattern, what a repeat becomes)
_MARKERS = tuple((k, re.compile(rx, re.I), rep) for k, rx, rep in (
    ("brilliant", r"\bbrilliant\b", "great"), ("lovely", r"\blovely\b", "great"),
    ("cheers", r"\bcheers\b", "thanks"), ("no worries", r"\bno worries(?: at all)?\b", "no problem"),
    ("to be honest", r",?\s*\bto be honest\b,?", ""), ("bits and bobs", r"\bbits and bobs\b", "bits"),
    ("bread and butter", r"\bour bread and butter\b", "our main work"),
    ("basically", r"\bbasically\b,?\s*", ""),
    ("that sort of thing", r",?\s*(?:and |or )?(?:all )?that (?:sort|kind) of (?:thing|stuff)\b", ""),
    ("quick", r"^quick one(?: then)?[,.:]\s*|\b(?:just )?a quick one (?=about|on|re)|\bquick (?=chat|word|question)", ""),
    ("quick", r"^(?:so,? |okay,? |right,? )?I'?ll (?:keep it (?:quick|short|brief)|be quick)(?: then)?[.!,:]?$", ""),
))
_SET_PHRASES = {"bread and butter", "basically", "that sort of thing", "quick", "to be honest",
                "bits and bobs"}


def uk_words(text: str) -> str:
    """Lesson 3: "I'm calling about getting on your list." -> "I'm ringing about ..."; 'Do you have a contractor
    form?' -> 'Have you got a contractor form?'"""
    t = text
    for rx, rep in _UK:
        t = rx.sub(rep, t)
    return t


def markers(text: str | None) -> set:
    return {k for k, rx, _rep in _MARKERS if rx.search(str(text or ""))}


# ---------------------------------------------------------------- 4. fewer 'sorry's
_SORRY = re.compile(r"(?i)\bsorry\b")
_SORRY_LEAD = re.compile(r"(?i)^(?:(?:oh|ah|yeah|right|okay|ok|so|um|mm),?\s+)*(?:I'?m\s+)?(?:so\s+)?sorry[,.!]?\s+(?=\S)")
_REPAIR = re.compile(r"(?i)\b(?:didn'?t|did not|not|couldn'?t|can'?t|never) (?:quite |really |properly )?(?:catch|hear|"
                     r"get)\b|\b(?:caught|catch|heard|hear|missed) (?:that|it|all|what|the last|the end|your)\b|"
                     r"\bsay (?:that|it) again\b|\bwhat was (?:that|it)\b|\bcome again\b|\brepeat\b|\bpardon\b|"
                     r"\blost you\b|\bcut out\b|\bbroke up\b|\bmistake\b|\bgot (?:that|it) wrong\b|\bmy fault\b|"
                     r"\bmisheard\b|\bspell\b|\bsay (?:\w+ ){0,3}again\b|\bdid you (?:say|mean)\b|\bdo you mean\b|^\W*sorry\W*$|^\W*sorry,? (?:what|who|which|where|how)\b")
_SYMPATHY = re.compile(r"(?i)\bsorry (?:to hear|about (?:that|your|the (?:leak|damp|trouble|hassle|wait|mess)))\b|"
                       r"\bsorry (?:you'?ve|you'?re|it'?s been)\b")
_LINE_SORRY = re.compile(r"(?i)(?:^|,\s*|(?<=[.!?])\s+)(?:(?:oh|ah|and),?\s+)?(?:I'?m\s+)?(?:so\s+)?sorry (?:about|for) "
                         r"(?:the|this|my) (?:line|connection|signal|noise|delay|background)[^.,;!?]*[,.;!?]?\s*")
_INTRUDE = re.compile(r"(?i)(?:^|,\s*|(?<=[.!?])\s+)(?:(?:oh|ah|okay|mm|and),?\s+)*(?:I'?m\s+)?(?:so\s+|really\s+)?"
                      r"sorry,? (?:to|for|I'?ve|I) (?:have )?(?:probably |just )?(?:bother|troubl|catch|caught|disturb|interrupt|"
                      r"call|ring|add|keep|hold|drag|grab|jump)\w*[^.,;!?]*[,.;!?]?\s*")


# ---------------------------------------------------------------- 5. asking again, short
_UNIT = (r"(?:i\s+)?(?:didn'?t|did not|couldn'?t)\s+(?:quite\s+|really\s+|properly\s+)?(?:catch|hear|get)\s+(?:that|it|"
         r"all of that|(?:that|the) last (?:bit|part)|what you said|you)(?:\s+(?:last bit|there|properly|then))?|"
         r"i'?m not (?:quite |totally |really )?sure i (?:caught|heard|got) (?:that|it|all of that|(?:that|the) last "
         r"(?:bit|part))|i (?:think i(?:'ve)? |might have |may have )?missed (?:that|it|(?:that|the) last (?:bit|part))|"
         r"what was (?:that|it)(?: (?:last bit|again|you said))?|what did you say|(?:could|can|would) you (?:just )?"
         r"(?:say|repeat) (?:that|it)(?: (?:again|once more))?(?: for me)?(?:,? please)?|say (?:that |it )?again(?: for "
         r"me)?(?:,? please)?|come again|you (?:cut|broke) (?:out|up)(?: (?:there|a bit|for a (?:second|sec|moment)))*|"
         r"pardon(?: me)?|i(?:'ve| have)? not (?:quite |properly )?(?:caught|heard|got) (?:that|it|you|all of that)"
         r"(?: properly| there)?|i (?:think i(?:'ve)? )?missed what you (?:said|were saying)(?: there)?|"
         r"i lost you(?: there)?(?: for a (?:second|sec|moment))?")
_LEAD = r"(?:(?:oh|ah|right|okay|ok|sorry|um|er|so|yeah|mm|hmm)[,.!]?\s+)*"
_PURE_ASK = re.compile(r"(?i)^" + _LEAD + r"(?:" + _UNIT + r")(?:\s*(?:,|\band\b|[.?]\s)\s*(?:" + _UNIT +
                       r"))*\s*[.?!]*$")
_ASK_LEAD = re.compile(r"(?i)^" + _LEAD + r"(?:" + _UNIT + r")\s*(?:,|\.|-|\u2014)\s+(?=\S)")
_NOT_A_REPEAT = re.compile(r"(?i)\b(?:spell|e-?mail|address|name|number|postcode|dot)\b")
SHORT_ASKS = ("Sorry?", "Sorry, say again?", "Sorry, what was that?", "Pardon?")


def _short_ask(said: list[str], sorry_said: bool) -> str:
    if sorry_said:
        return "Say again?"
    last = [a for x in said for a in SHORT_ASKS if _norm(a) == _norm(x)[-len(_norm(a)):]]
    for a in SHORT_ASKS:
        if a not in last[-1:]:
            return a
    return SHORT_ASKS[0]


# ---------------------------------------------------------------- 6. no self-blame runs
_BLAME = re.compile(
    r"(?i)\bi (?:was|'?m|am|have been|'?ve been|keep) (?:just )?(?:rambling|going on|waffling|babbling|all over the place|"
    r"going round in circles|muddling|confusing (?:things|you|this))\b|\brambl(?:ing|ed) (?:on|there|a bit)\b|"
    r"\b(?:that|it) (?:came|come|has come) out (?:wrong|badly|all wrong|a bit wrong)\b|"
    r"\b(?:that|it) didn'?t come out (?:right|well)\b|"
    r"\b(?:i'?ve|i have|i)(?: think i'?ve| think i)? (?:been |gone and )?(?:muddl|mix|mess|muck)(?:ed|ing) (?:things|this|"
    r"it|that|everything|you) up\b|\b(?:muddl|mix)(?:ed|ing) (?:things|this|it) up\b|\bthat'?s (?:all |totally )?on me\b|"
    r"\b(?:that'?s|it'?s|totally|entirely|all) my (?:fault|bad|mistake)\b|\bmy (?:fault|bad|mistake)\b|"
    r"\bi (?:got|'?ve got|have got) (?:that|it|this|things) (?:wrong|muddled|mixed up)\b|"
    r"\bi(?:'ve| have)? (?:made|'?ve made) a (?:mess|hash|muddle) of (?:that|it|this|things)\b|"
    r"\bi (?:put|said) (?:that|it) badly\b|\bbadly put\b|\bthat was (?:a bit )?(?:clumsy|confusing|unclear) of me\b|"
    r"\bi (?:wasn'?t|haven'?t been|'?ve not been) (?:very |at all |being )?clear\b|"
    r"\bi (?:haven'?t|didn'?t|'?ve not) explained (?:that|it|this|myself|things) (?:well|properly|very well|clearly)\b|"
    r"\bi didn'?t mean to (?:take up|waste) your time\b|"
    r"\bi (?:still )?haven'?t (?:told you|said|explained) what (?:this|the|my) call is (?:about|for)\b|"
    r"\bi (?:apologi[sz]e|'?m sorry) (?:for|if|about) (?:the|any|that|my|all) (?:confusion|muddle|rambling|mix-up)\b")
_BARE_SORRY = re.compile(r"(?i)^(?:(?:oh|ah|okay|ok|right|mm|look|and|but|so),?\s+)*(?:i'?m\s+)?(?:so\s+|really\s+|very\s+)?"
                         r"sorry(?: about that| for that| for the confusion)?$|^(?:i )?apologi[sz]e$|^apologies$")
_OWN_SHORT = re.compile(r"(?i)^(?:(?:oh|ah|sorry),?\s+)?(?:my (?:mistake|fault|bad)|i got that wrong|that'?s my mistake)[.!]?$")
MY_MISTAKE = "My mistake."


# ---------------------------------------------------------------- 7. one plain question
_EITHER = re.compile(r"(?i)^(.*?\w.*?)\s*(?:,|\s-|\s\u2014)\s*or (?:would|should|shall|is|are|do|does|did|can|could|"
                     r"will|maybe|perhaps|if|i could|we could|an?|just|who|who's|what|what's|which|where|when|how|"
                     r"something else|anything else)\b([^?]*)\?\s*$")
_TIME_OPT = re.compile(r"(?i)\b(?:better|another|other|later|good) time\b|\b(?:try|ring|call) (?:you )?(?:back|later|again)\b|"
                       r"\bwhen (?:would|might|is) (?:be )?(?:better|good|best)\b")
_GERUND = {"adding": "add", "putting": "put", "having": "have", "getting": "get", "taking": "take", "keeping": "keep",
           "giving": "give", "trying": "try", "using": "use", "looking": "look", "considering": "consider",
           "passing": "pass", "sharing": "share", "receiving": "receive", "chatting": "chat", "speaking": "speak",
           "talking": "talk", "seeing": "see", "checking": "check", "letting": "let", "including": "include",
           "popping": "pop", "forwarding": "forward"}
_OPEN = r"(?:would|are|were) you (?:be )?(?:at all )?open to"
_OPEN_WHOLE = tuple((re.compile(r"(?i)^(" + _LEAD + r")" + rx + r"\s*\??$"), rep) for rx, rep in (
    (_OPEN + r" (?:us |me )?(?:sending|emailing|popping|getting) (?:you )?(?:over )?our (?:details|info|information)"
             r"(?: over| across)?(?: by email| to you)?",
     "What's the best email to send our details to?"),                        # SARAH-PITCH: ask for the address
    (_OPEN + r" hearing (?:a (?:bit|little) )?more(?: about (?:us|what we do|constfix))?", "Can I tell you a bit more?"),
    (_OPEN + r" (?:that|it|this|the idea)", "Would that be okay?"),
    (r"(?:is )?that something you'?d be open to", "Would that be okay?"),
    (_OPEN + r" a (quick )?(chat|word)(?: about (?:it|that|this))?", r"Could we have a \2\3?"),
))
_OPEN_PART = tuple((re.compile(r"(?i)\b" + rx), rep) for rx, rep in (
    (_OPEN + r" having (?:us|constfix) (on|as)\b", r"could we go \1"),
    (_OPEN + r" (?:us )?(?:being|going|getting) (on|onto|added to)\b", r"could we go \1"),
))
_OPEN_GERUND = re.compile(r"(?i)\b" + _OPEN + r" (\w+ing)\b")


def _cased_q(lead: str, rep: str) -> str:
    return (lead + rep[:1].lower() + rep[1:]) if lead.strip() else rep


def plain_question(text: str) -> str:
    """Lesson 7: 'Would you be open to adding us to your contractor list?' -> 'Could you add us to your contractor
    list?'; 'Would you be open to that?' -> 'Would that be okay?'"""
    t = text
    if not re.search(r"(?i)\bopen to\b", t):
        return t
    for rx, rep in _OPEN_WHOLE:
        m = rx.match(t.strip())
        if m:
            return _cased_q(m.group(1), m.expand(rep))
    for rx, rep in _OPEN_PART:
        t = rx.sub(rep, t)
    m = _OPEN_GERUND.search(t)
    if m and m.group(1).lower() in _GERUND:
        t = t[:m.start()] + "could you " + _GERUND[m.group(1).lower()] + t[m.end():]
    return t


# ---------------------------------------------------------------- 8. one opener a turn
_FILL_LINE = re.compile(
    r"(?i)^(?:(?:sorry|oh|ah|yeah|right|okay),?\s+)?(?:i know|i get (?:that|it)|i understand|i hear you|i can imagine)"
    r"(?:,? (?:that'?s|it'?s) (?:a lot|loads|plenty|a bit much|busy|hectic|a pain))?[.!]?$|"
    r"^(?:(?:sorry|oh|ah),?\s+)?(?:that'?s|it'?s) (?:a lot|totally fine|fine|understandable|no problem|"
    r"completely fine)[.!]?$|^happy to (?:chat|help)[.!]?$|^no (?:worries|problem)(?: at all)?[.!]?$|"
    r"^let'?s have a (?:chat|quick chat)[.!]?$|^(?:sure|of course),? (?:no problem|happy to)[.!]?$")
_UM_LEAD = re.compile(r"(?i)^(?:u+m+|u+h+|e+r+m*)(?:\.\.\.|,)?\s+")


def after_clip(text: str | None) -> str:
    """Lesson 8: after the acknowledgement clip ('Sure.', 'Right.', 'Mm, okay.', 'Got it.') the reply's own opening
    reactions go: 'Brilliant, thanks, that's plenty of time.' -> "That's plenty of time."; 'Of course.' -> '';
    'That makes sense, um, I'll stop the sales patter.' -> "I'll stop the sales patter."; 'Sorry, I know that's a
    lot. We cover ...' -> 'We cover ...'. An AI / opt-out / fixed line is never touched."""
    from . import style
    t = " ".join(str(text or "").split())
    if not t or protected(t):
        return t
    m = re.match(r"^(.*?[.!?])(?:\s+|$)", t)
    first, rest = (m.group(1), t[m.end():]) if m else (t, "")
    out = style.strip_stacked(first)
    oh = re.match(r"(?i)^(?:ah|oh),\s+(.*?),\s+(?=\S)", out)
    if oh and _FILL_LINE.match(oh.group(1) + "."):       # 'Ah, I get that, ...' after the clip: the rest
        out = out[oh.end():]
        out = out[:1].upper() + out[1:]
    if out != first and not first[:len(first) - len(out)].rstrip().endswith((".", "!", "?")):
        out = _UM_LEAD.sub("", out)                      # 'That makes sense, um, I'll ...' -> "I'll ..."
    if _FILL_LINE.match(out.strip()):
        out = ""
    if out == first:
        return t
    out = (out + " " + rest).strip()
    return out[:1].upper() + out[1:] if out else ""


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

    def __init__(self, transcript: list | None = None, busy: bool = False, opened: bool = False):
        self.mine = [str(t.get("text") or "") for t in (transcript or []) if t.get("who") == "ai"]
        self.call_markers = set().union(*(markers(x) for x in self.mine)) if self.mine else set()
        self.turn_markers: set = set()
        self.intruded = any(_INTRUDE.search(x) for x in self.mine)     # 'sorry to catch you ...' said on this call
        self.turn_sorry = False
        self.asked_again = self.kept_sorry = False
        self.blamed = any(_BLAME.search(x) for x in self.mine)        # a slip owned already on this call
        self.blame_dropped = False
        self.busy = busy                                 # they can't talk now (script.cant_talk)
        self.opened = opened                             # a reaction (or the quick filler) opened this turn
        self.content = False                             # a sentence with content was said this turn
        self.first = True
        self.changed = 0

    def _british(self, t: str, first: bool) -> str:
        """Lesson 3: the British word; one marker a turn, each set phrase once a call. The reaction a turn opens with
        is ACKS's: it counts, but is never changed here."""
        from . import style
        head, body = "", t
        m = style._REACT.match(t) if first else None
        if m:
            head, body = t[:m.end()], t[m.end():]
        body = uk_words(body)
        self.turn_markers |= markers(head)
        for k, rx, rep in _MARKERS:
            if not rx.search(body):
                continue
            again = k in self.call_markers if k in _SET_PHRASES else (k in self.call_markers or bool(self.turn_markers))
            if again:
                body = rx.sub(rep, body)
            else:
                self.turn_markers.add(k)
        out = head + body
        return out if _n(out) else ""

    def _sorry(self, t: str) -> str:
        """Lesson 4: "Sorry about the line, it's Sarah from ConstFix." -> "It's Sarah from ConstFix."; 'Sorry, I'll
        keep it quick.' -> "I'll keep it quick."; a second 'sorry to catch you ...' in a call goes."""
        if not _SORRY.search(t) or self.kept_sorry:
            self.kept_sorry = False
            return t
        if _SYMPATHY.search(t) or (_REPAIR.search(t) and not self.turn_sorry):
            self.turn_sorry = True                       # asking again, sympathy, owning a mistake: kept
            return t
        t = _LINE_SORRY.sub(" ", t).strip()
        m = _INTRUDE.search(t)
        if m:
            if self.intruded or self.turn_sorry:
                t = (t[:m.start()] + " " + t[m.end():]).strip()
            else:
                self.intruded = self.turn_sorry = True
                return t
        lead = _SORRY_LEAD.match(t)
        if lead and _n(t[lead.end():]) >= 2:
            t = t[lead.end():]
        if _SORRY.search(t):
            self.turn_sorry = True
        return t

    def _one_question(self, t: str) -> str:
        """Lesson 7: an either/or keeps one option (the first; the email ask or, for a busy caller, the better time
        if that's the other one); 'would you be open to ...' becomes a plain question."""
        m = _EITHER.match(t.strip()) if "?" in t else None
        if m and _n(m.group(1)) >= 3:
            from . import script
            first = m.group(1).rstrip(" ,;-\u2014") + "?"
            second = t.strip()[len(m.group(1)):].lstrip(" ,;-\u2014")
            second = re.sub(r"(?i)^or\s+", "", second)
            second = second[:1].upper() + second[1:]
            keep = first
            if _n(second) >= 3 and not re.match(r"(?i)(?:something|anything) else\b|an?\b|just\b|if\b|maybe\b|"
                                                   r"perhaps\b", second):
                if script.asks_email_address(second) and not script.asks_email_address(first):
                    keep = second                        # SARAH-PITCH: the address ask wins
                elif self.busy and _TIME_OPT.search(second) and not _TIME_OPT.search(first):
                    keep = second                        # SARAH-MOOD's busy rule: the better time
            t = keep
        return plain_question(t)

    def _self_blame(self, t: str) -> str:
        """Lesson 6: 'Sorry, I think I've been muddling things up, and that's on me.' -> 'My mistake.' the first time
        on a call, '' after that; "Sorry, I was rambling there, we're a backup for ..." -> "We're a backup for ..."."""
        if not _BLAME.search(t):
            return t
        if _OWN_SHORT.match(t.strip()) and not self.blamed:
            self.blamed = True                           # her own short 'Sorry, my mistake.' - the one a call
            return t
        end = "?" if t.rstrip().endswith("?") else "."
        parts = [x.strip() for x in re.split(r"\s*[,;:]\s*|(?<=[.!?])\s+|\s+-\s+", t.strip()) if x.strip()]
        kept = []
        for x in parts:
            y = re.sub(r"[.!?]+$", "", x).strip()
            if _BLAME.search(y) or _BARE_SORRY.match(y):
                continue
            kept.append(re.sub(r"(?i)^(?:and|so|but)\s+", "", y) if not kept else y)
        if kept and _n(" ".join(kept)) >= 2:
            out = ", ".join(kept)
            return out[:1].upper() + out[1:] + ("" if out[-1:] in ".?!" else end)
        self.blame_dropped = True
        if self.blamed:
            return ""
        self.blamed = True
        return MY_MISTAKE

    def _ask_again(self, t: str) -> str:
        """Lesson 5: 'Sorry, I didn't quite catch that last bit, could you say it again?' -> 'Sorry?' (or another
        short ask, not the one she said last); 'Sorry, I didn't quite catch that, did you say X?' -> 'Sorry, did you
        say X?'"""
        if _NOT_A_REPEAT.search(t):
            return t
        if _PURE_ASK.match(t):
            if self.asked_again:
                return ""                                # one ask a turn
            self.asked_again = True
            if _n(t) <= 4:
                out = t                                  # already short ('Sorry, what was that?')
            elif not t.rstrip().endswith("?"):           # a statement stays one (its turn may still ask something)
                out = "Didn't catch that." if self.turn_sorry else "Sorry, didn't catch that."
            else:
                out = _short_ask(self.mine, self.turn_sorry)
            if "sorry" in out.lower():
                self.turn_sorry = self.kept_sorry = True
            return out
        m = _ASK_LEAD.match(t)
        rest = t[m.end():] if m else ""
        if m and rest.rstrip().endswith("?") and _n(rest) >= 3 and not _PURE_ASK.match(rest):
            self.asked_again = True
            if self.turn_sorry:
                return rest
            self.turn_sorry = self.kept_sorry = True     # 'Sorry, is this the office ...?': lesson 4 keeps it
            return "Sorry, " + (rest if re.match(r"I\b|I'", rest) else rest[:1].lower() + rest[1:])
        return t

    def _one_opener(self, t: str) -> str:
        """Lesson 8: after a reaction, no filler line before the content; an 'um' only in the first sentence with
        content."""
        from . import style
        if not self.content and self.opened and _FILL_LINE.match(t.strip()):
            return ""                                    # 'Mm, okay.' + 'I know that's a lot.' -> 'Mm, okay.'
        if self.content and not style.strip_stacked(t) and style._REACT.match(t):
            return ""                                    # 'We cover London. Got it, thanks. Could you ...?' (#274)
        if style.is_reaction_only(t) or not style.strip_stacked(t) or (not self.content and _FILL_LINE.match(t.strip())):
            self.opened = True
            return t
        if self.content and style.has_um(t):             # 'um' after the first sentence with content: it goes
            t = re.sub(r"(?i)(?:,\s*)?(?<![\w'])(?:u+m+|u+h+|e+r+m+)(?![\w'])(?:\.\.\.|,)?\s*", " ", t)
            t = re.sub(r"\s+([,.!?])", r"\1", " ".join(t.split()))
        self.content = True
        return t

    def sentence(self, words: str) -> str:
        """The sentence as she says it ('' = nothing of it is said)."""
        first, self.first = self.first, False
        if not words or protected(words):
            self.turn_markers |= markers(words)
            self.turn_sorry = self.turn_sorry or bool(_SORRY.search(words or ""))
            self.content = self.content or bool(words)
            return words
        t = ai_tells(words)
        if t != words:
            t = _clean(t)
        t = self._self_blame(t) if t else t
        t = self._ask_again(t) if t else t
        if not t:
            self.changed += 1
            return ""
        t = self._british(t, first) if t else t
        t = _clean(self._sorry(t)) if t else t
        t = _clean(self._one_question(t)) if t else t
        t = _clean(self._one_opener(t)) if t else t
        t = no_lead_in(_clean(t)) if t else t
        t = shorter(_clean(t)) if t else t
        self.call_markers |= markers(t)
        if t == words:
            return words
        out = _clean(t)
        if out and words.rstrip()[-1:] in ".!?" and out[-1:] not in ".!?":
            out += "."                                   # a dropped last clause ('..., sorry to add to the pile.')
        self.changed += 1
        return out


def tidy(words: str, transcript: list | None = None) -> str:
    """One sentence, outside a turn (tests, replays)."""
    return Tidy(transcript).sentence(words)


# ---------------------------------------------------------------- the no-repeat guard (limits voice.no_repeat)
# The lead, 18 Dec (Ray's test calls score 51; his worst, #20-#22 at 8-12, and #16 fail on ONE thing: she says a line
# again word for word - the email line, the opener, "we're a London repairs firm" five times on #23). A safety net
# under every lane's own once-only rule: a sentence of hers of 5+ words (case, punctuation and fillers aside) that she
# already said on this call is not said again - nor one made only of clauses she has said. Only her MODEL sentences
# come here: what the code says on purpose (Ray's fixed lines, the AI answers, the opt-out, the close, her last
# question said again when they ask) never does, and the AI truth, the opt-out / do-not-call words and a goodbye are
# exempt even when the model writes them.
REPEAT_MIN_WORDS = 5
_FILLER_WORDS = {"um", "umm", "uh", "er", "erm", "so", "yeah", "yes", "oh", "ah", "well", "okay", "ok", "right", "just",
                 "basically", "actually", "really", "quickly", "again", "look", "mm"}
_NO_REPEAT_EXEMPT = re.compile(
    r"(?i)\b(?:a\.?i\.?|artificial|automated|assistant|virtual|robot|bot|recording|human|(?:real|actual|a|not a) "
    r"person)\b|\btake (?:you|your (?:number|details)) off\b|\boff (?:our|the|your) (?:list|system|database)\b|"
    r"\b(?:didn'?t|won'?t|not|never|don'?t|stop) (?:to )?(?:call|ring|contact) (?:you )?again\b|\bdo[- ]not[- ]call\b|"
    r"\bopt(?:-| )?out\b|\b(?:good)?bye\b|\btake care\b|\bhave a (?:good|nice|lovely|great) (?:day|one|afternoon|"
    r"evening|weekend|christmas)\b")
_CLAUSE_SPLIT = re.compile(r"\s*(?:[,;:]|\s-\s|\u2014)\s*|\s+(?:and|so|but|plus)\s+")
# when every sentence she wrote was said before and nothing else is left: ONE of these (the first not said yet) -
# short, true (RAY_FACTS / Ray's own pushback line) and an answer, never the same line again. New lead-facing words:
# robot calls + Ray's test phone only (voice.no_repeat 'robot'), an OPEN DECISION.
_LEAD_IN = re.compile(r"(?i)^(?:(?:so|okay|right|yeah|well),?\s+)*(?:you asked (?:what|who|why|how)\b[^.?!]*|quick version|"
                      r"in short|(?:so,? )?quickly|basically|to put it simply|the short version|long story short|"
                      r"(?:let me|i'?ll) (?:explain|be quick|keep it (?:short|quick)))[,.:!]*$")
EMAIL_ASK_AGAIN = "Which email address should we use for that?"   # the address ask once more, in new words
NO_REPEAT_FALLBACKS = (
    "In short, we'd like to be a backup on your contractor list.",
    "Every job comes with before-and-after photos and an itemised invoice.",
    "What would be most useful to know?",
)


def _norm_words(text: str | None) -> list[str]:
    t = re.sub(r"^\s*\[[^\]]{1,40}\]\s*", "", str(text or "")).lower().replace("\u2019", "'")
    return [w for w in re.findall(r"[a-z0-9']+", t) if w not in _FILLER_WORDS]


def _sentences(text: str | None) -> list[str]:
    return [x for x in re.split(r"(?<=[.?!])\s+", " ".join(str(text or "").split())) if x.strip()]


def _clauses(sentence: str) -> list[str]:
    out = []
    for c in _CLAUSE_SPLIT.split(sentence):
        n = _norm_words(c)
        while n and n[0] in ("and", "but", "plus", "or", "then"):
            n = n[1:]
        if len(n) >= 3:
            out.append(" ".join(n))
    return out


class RepeatGuard:
    """What she has said on this call (her transcript lines, fixed ones too), and the check for a model sentence."""

    def __init__(self, her_lines: list[str] | None = None):
        self.said: set[str] = set()
        self.clauses: set[str] = set()
        self.dropped = 0
        for line in her_lines or ():
            self.add(line)

    def add(self, text: str | None) -> None:
        for s in _sentences(text):
            n = _norm_words(s)
            if len(n) >= REPEAT_MIN_WORDS:
                self.said.add(" ".join(n))
            self.clauses.update(_clauses(s))

    def repeats(self, sentence: str) -> bool:
        """A sentence of 5+ words she said already (word for word, fillers aside), or one made only of her clauses."""
        if _NO_REPEAT_EXEMPT.search(sentence):
            return False
        n = _norm_words(sentence)
        if len(n) < REPEAT_MIN_WORDS:
            return False
        if " ".join(n) in self.said:
            return True
        cl = _clauses(sentence)
        return bool(cl) and sum(len(c.split()) for c in cl) >= REPEAT_MIN_WORDS and all(c in self.clauses for c in cl)

    def keep(self, words: str) -> str:
        """The piece without the sentences she has said already ('' = all of it was a repeat)."""
        from . import script
        kept, gone = [], 0
        for s in _sentences(words):
            if self.repeats(s):
                gone += 1
                if script.asks_email_address(s) and not self.repeats(EMAIL_ASK_AGAIN):
                    kept.append(EMAIL_ASK_AGAIN)         # an ask made again on purpose (SARAH-OBJECTIONS: the first
                    self.add(EMAIL_ASK_AGAIN)            # went unanswered) - in new words, never word for word
            else:
                kept.append(s)
        if not gone:
            return words
        self.dropped += gone
        if all(_LEAD_IN.match(k.strip()) for k in kept):
            kept = []                                    # 'You asked what this is about, so, quickly.' + a repeat
        return " ".join(kept)

    def fallback(self) -> str | None:
        """The first stand-by line not said on this call yet (None: all said)."""
        return next((x for x in NO_REPEAT_FALLBACKS if not self.repeats(x) and " ".join(_norm_words(x)) not in
                     self.said), None)
