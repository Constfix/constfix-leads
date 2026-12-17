"""SARAH-GATEKEEPER 18 Dec 2026 (lane YOU): the front desk, before the right person is on the line.

Who's calling / what's it regarding, 'they're not in / in a meeting', 'can I take a message?', 'hold on, I'll put
you through', hold silence or music, and a new voice after a transfer. Her goal here is what a good human caller
does: a short, clear reason; quiet on hold; a fresh short intro to a new person (never the whole pitch again); a
brief message or the best email when the person is out. She never invents a name or a reason and never pushes past a
no.

Only detection and notes for the model live here: no fixed lead-facing wording. Every line she says is either one of
Ray's approved lines (script.APPROVED_TEXTS, agent.HOLD_OK) or the model's own words under these notes and
script.check_reply. Contact names are never asked for, stored or prompted (the notes say so; 'asks for a name' stays
banned in check_reply).

Numbers behind it (AIxBlock home-service calls, 11,405 real calls, measured with /home/claude/scripts/gatekeeper/
gk_measure.py; numbers only, no sentence copied):
  - 14,412 hold / check / transfer phrases. Most common: 'one moment / just a sec' 6,511, 'let me check / I'll check'
    4,943, 'can you hold / put you on hold' 1,860, 'bear with me' 481, 'hang on' 308, 'transfer / put through' 309.
  - When the line really goes quiet (>= 3 s) after one: median ~10 s ('one moment' 9.6 s, 'can you hold' 10.2 s,
    'let me check' 7.3 s), p75 14-24 s, p90 24-52 s. 29% of these phrases are followed by >= 6 s of silence (the
    still-there timer), 5% by >= 30 s, 2% by >= 60 s, ~0% by >= 180 s (HOLD_MAX_S).
  - First words back after a >= 6 s hold: mostly 'okay / so / right' or straight to the point (3,900 of 4,238);
    a bare 'hello' 116, 'this is / speaking' 96, 'thanks for holding' 83, 'still there?' 17.
  - After a transfer, the new person opens with 'this is / speaking / how can I help'; the caller's re-intro to them is
    short (median 15 words), not the whole story again.
  - Answers to 'who's calling / what's it regarding': median 6 words, p75 11, p90 17.
  - After 'not available / can I take a message': 'okay / thanks', leaving a short message (name + reason), or asking
    for the best email / number.
"""
from __future__ import annotations

import re

# ---------------------------------------------------------------- the person she needs isn't free
_WHO3 = (r"(?:he|she|they|(?:the|our) (?:\w+ )?(?:manager|managers|team|side|department|office|person|people|lot|"
         r"director|surveyor|officer|lead|coordinator))")
AWAY = re.compile(
    r"(?i)\b" + _WHO3 + r"(?:'s|'re| is| are)(?: (?:currently|just|all|both|still|unfortunately|actually))* "
    r"(?:not (?:in|here|around|about|available|at (?:his|her|their) desks?|in the office|on site)(?!\w)|"
    r"out(?: of (?:the )?office)?\b(?! of\b)|away\b|off (?:today|sick|this week|work)|"
    r"on (?:holiday|leave|annual leave|lunch|(?:a|her|his|their) break|another call|the other line|the phone|a call|"
    r"site|inspections?|a viewing|viewings|appointments?)|in (?:a )?meetings?|in with (?:someone|a client)|"
    r"with (?:a client|someone|a customer|a resident)|tied up|unavailable|working from home|"
    r"(?:gone|left) for the day)|"
    r"\b(?:nobody|no one|no-one)(?:'s| is) (?:in|here|around|available)(?!\w)|"
    r"\bout (?:on|at|doing) (?:inspections?|site visits?|site|a viewing|viewings|appointments?)\b|"
    r"\b(?:isn'?t|aren'?t) (?:in|here|around|available)(?!\w)")
MESSAGE = re.compile(
    r"(?i)\b(?:(?:can|could|shall|should) i (?:take|pass on|leave) (?:a|the) message|take a message|"
    r"leave (?:a|her|him|them) (?:a )?message|(?:i'?ll|i will|i can|i could|happy to) (?:pass|hand) "
    r"(?:it|that|this|them|the message|your details|that message|a message)(?: \w+)? (?:on|over|along)|"
    r"(?:i'?ll|i will|i can) let (?:him|her|them) know|(?:i'?ll|i will) (?:tell|get) (?:him|her|them) (?:you|to)|"
    r"pass (?:it|that|this) on)\b")
INBOX = re.compile(
    r"(?i)\b(?:general|main|office|enquiries|info|admin) (?:inbox|email|e-mail|mailbox|address)\b|"
    r"\b(?:best|easiest) (?:thing|way|bet) (?:is|would be) (?:to )?(?:email|e-mail|send)\b|"
    r"\b(?:send|drop|pop) (?:us |it |them )?(?:an )?(?:email|e-mail)\b|\bput it in (?:an )?(?:email|writing)\b")
NO_SALES = re.compile(
    r"(?i)\b(?:we|i) (?:don'?t|do not|can'?t|cannot|won'?t) (?:really |usually |normally )?(?:put|take|accept|pass) "
    r"(?:any )?(?:sales|cold|marketing|supplier|unsolicited) calls?\b|\bno (?:sales|cold) calls\b|"
    r"\b(?:i'?m|i am) not (?:allowed|able) to put (?:you|calls?) through\b|"
    r"\b(?:we'?re|we are) not (?:taking on|looking for|accepting) (?:any )?(?:new )?(?:suppliers|contractors)\b")


def away(text: str | None) -> bool:
    """The person she'd need isn't free ('she's out on inspections today', 'he's in a meeting', 'nobody's in')."""
    return bool(AWAY.search(" ".join(str(text or "").split())))


def offers_message(text: str | None) -> bool:
    """'Can I take a message?' / 'I'll pass it on.' / 'I'll let her know.'"""
    return bool(MESSAGE.search(" ".join(str(text or "").split())))


def points_to_inbox(text: str | None) -> bool:
    """'Best thing is to email the general inbox.'"""
    return bool(INBOX.search(" ".join(str(text or "").split())))


def refuses(text: str | None) -> bool:
    """'We don't put sales calls through, sorry.' - a no from the desk: never pushed past."""
    return bool(NO_SALES.search(" ".join(str(text or "").split())))


def front_desk(text: str | None) -> bool:
    """Their words are the front desk's: the person is out, a message is offered, an inbox is pointed to, or they
    won't put the call through."""
    return away(text) or offers_message(text) or points_to_inbox(text) or refuses(text)


# robot #307 T5 / T9 ('Who looks after contractors there?' after 'the premises side is out today'): pushing past the
# desk - who handles it, someone else, putting her through, or when the person is back / to ring again (that answer
# is a day or a time, which she may never say back: check_reply's 'time or date')
PUSH = re.compile(
    r"(?i)\bwho (?:\w+ )?(?:looks after|handles|deals with|is in charge of|manages|sorts out|takes care of|"
    r"decides on|is responsible for|would be (?:the )?(?:best|right))\b|"
    r"\b(?:could|can|may|might) i (?:speak|talk|have a word) (?:to|with)\b|\bput me through\b|"
    r"\b(?:is there|would there be) (?:anyone|someone|somebody) else\b|\bsomeone else (?:i|who)\b|"
    r"\bwhen (?:will|would|is|are|might|do you think|'?s|'?d) (?:\w+ )?(?:he|she|they|be|back|free|around|in)\b|"
    r"\b(?:a )?(?:better|good) time to (?:call|ring|try|catch|reach)\b|\b(?:call|ring|try) (?:back|again)\b|"
    r"\b(?:is|was) (?:now|this) (?:a good|an ok|an okay|alright|all right|okay)\b|\btwo minutes\b")

# a blocked sentence on a front-desk turn just goes (the rest is said; with nothing left, Ray's close) - never
# 'The team will confirm that for you.' as an answer to 'she's out today, can I take a message?' (robot #307 T4/T6)
DROP_ON_DESK = ("time or date", "booking", "asks for a name", "arrival promise")


def asks_email(words: str | None) -> bool:
    """Her sentence asks them for an email address (lesson 7: on a message turn our email is given instead)."""
    t = " ".join(str(words or "").split())
    return "?" in t and bool(re.search(r"(?i)\b(?:e-?mail|inbox|address)\b", t))


def pushes(words: str | None) -> bool:
    """A sentence of hers that pushes past the desk."""
    return bool(PUSH.search(" ".join(str(words or "").split())))


# Lesson 5 (SARAH-TEACH #10; robot #307 T9 'Sure, um, I can pass it on.'): the front desk passes the message on, not
# her. Real calls: after a desk offers to take a message (408 offers found in 11,405 calls) the caller's reply is
# median 15 words (p75 20), one sentence in 46% and two in 21%, and NEVER says 'I'll pass it on / take a message /
# let him know' back (0 of 408). Asking THEM to pass it on ('Could you pass on that ...?') is fine.
ROLE = re.compile(
    r"(?i)\bi(?:'ll|'d| will| can| could| would| am happy to|'m happy to)? (?:just |gladly |happily )?"
    r"(?:pass (?:it|that|this|the message|that message|your message|them)(?: \w+)? (?:on|along|over)|"
    r"pass on (?:the|your|that|a) message|take (?:a|the|your) message|leave (?:it|that) with me|"
    r"let (?:him|her|them) know|tell (?:him|her|them) you (?:called|rang)|make sure (?:he|she|they) gets? (?:it|this|that))\b")


def takes_role(words: str | None) -> bool:
    """A sentence of hers that takes the front desk's role ('I can pass it on.', 'I'll let her know.')."""
    return bool(ROLE.search(" ".join(str(words or "").split())))


def desk_note(said: str, email_taken: bool = False, email_asked: bool = False) -> str | None:
    """What the model is told on a front-desk turn (None: not one). email_asked: she has already asked this person
    for an email (lesson 6, the 'hold' robot: 'Okay, I'll pass that on.' after her message and email ask)."""
    if refuses(said):
        return ("This is the front desk and they won't put calls like this through. Don't push and don't ask again for "
                "anyone. Thank them in a few words, and add [END]; the close (our email and the opt-out) follows.")
    if not (away(said) or offers_message(said) or points_to_inbox(said)):
        return None
    head = ("This is the front desk: the person you'd need isn't free" if away(said) else
            "This is the front desk, offering to pass a message on" if offers_message(said) else
            "They've pointed you to an email inbox")
    if email_taken:
        return (head + ", and you already have an email for our details. Thank them in a few words and add [END]. "
                "No pitch, no new question.")
    if offers_message(said):                             # lesson 7 (SARAH-TEACH #15): who, what, our email, thanks
        return (head + ". They pass it on, not you: never say you'll pass it on, take a message or let them know. "
                "Give the message as ONE statement of about 15 words, your own words, not a question: Sarah from "
                "ConstFix, London repairs and maintenance, hoping to get on their approved contractor list. Nothing "
                "else - no pitch, no question, don't ask for an email: our email and the thanks follow in code. Never "
                "a day or a time, and never anyone's name.")
    if email_asked:                                      # lesson 6: never the email ask twice
        return (head + ", and you've already left your message and asked for an email. Don't ask again and don't "
                "repeat the message: thank them in a few words and add [END]; the close (our email and the opt-out) "
                "follows. Never say you'll pass anything on yourself.")
    return (head + ". Don't pitch, don't ask who looks after contractors, to speak to anyone else, when they're back "
            "or when to ring again. They pass the message on, not you: never say you'll pass it on, take a message or "
            "let them know. Give the message in ONE sentence of about 15 words, your own words: Sarah from ConstFix, "
            "London repairs and maintenance, hoping to get on their approved contractor list. Then ask for the best "
            "email to send our details to, and thank them. Never a day or a time, and never ask for anyone's name.")


# ---------------------------------------------------------------- screening: who's calling and what's it regarding?
# The front desk screens: 'Hello, X, reception. Who's calling, please?' / 'Who's calling, and what's it regarding?'.
# On a briefed call the who-question gets Ray's BRIEFED_WHO ('It's Sarah from ConstFix, we're a London repairs and
# maintenance company. Have you got two minutes?', 15 words), which gives no reason and asks a screener for their time.
# Real answers to 'who's calling / what's it regarding' run median 6 words, p90 17. SCREEN_WHO is NEW lead-facing
# wording: limits voice.gatekeeper_who, default 'robot' (robot calls only) until Ray / the lead approve it (OPEN
# DECISIONS in NOTES-sarahgatekeeper.md). It names her and ConstFix (the who-line's job) and the reason, in 16 words.
SCREEN_WHO = "It's Sarah from ConstFix, a London repairs firm. It's about getting us onto your contractor list."
SCREENS = re.compile(
    r"(?i)\bwhat(?:'s| is| was) (?:it|this|the call|that) (?:about|regarding|in (?:connection|relation|regards?) "
    r"(?:with|to)|concerning|for)\b|\b(?:may|can) i (?:ask|say) what (?:it'?s|it is|this is) (?:about|regarding)\b|"
    r"\bwhat (?:the call|this call|this|it)(?:'s| is) (?:about|regarding|for)\b|"
    r"\b(?:reception|front desk|switchboard|front office)\b|\bhow (?:can|may) i direct your call\b|"
    r"\bwho (?:shall|should) i say\b")


def screens(text: str | None) -> bool:
    """The answerer screens the call: asks what it's about / regarding too, or is the reception / switchboard."""
    return bool(SCREENS.search(" ".join(str(text or "").split())))


def regarding_note(said: str) -> str | None:
    """'And what's it regarding?' on its own (no who-question: that one is answered in code): one short reason."""
    t = " ".join(str(said or "").split())
    if not re.search(r"(?i)\bwhat(?:'s| is| was) (?:it|this|the call|that) (?:about|regarding|in (?:connection|"
                     r"relation|regards?) (?:with|to)|concerning)\b", t):
        return None
    return ("They asked what the call is about: say it in one short sentence, about ten words - getting ConstFix "
            "onto their contractor list for repairs. No 'have you got two minutes?' and no pitch; then stop.")


# ---------------------------------------------------------------- hold / put through
# agent.HOLD_ASK covers 'can you hold', 'hold on', 'one moment / a sec', 'bear with me', 'I'll put you through'. The
# real calls add 'let me check / I'll just check' (4,943 of 14,412 hold phrases), 'hang on' and 'put you on hold'.
# Before, those went to the model and, ~6 s into the silence, 'Hello? You still there?' went out over the hold
# (the median real hold is ~10 s).
HOLD_MORE = re.compile(
    r"(?i)\bhang on\b(?! to)|\b(?:put|pop|place) you on (?:a )?(?:quick |brief |short )?hold\b|"
    r"\b(?:let me|i'?ll|i will|i'?m going to|i'?m just going to) (?:just |quickly |go and |go |nip and )?"
    r"(?:check|see|find out|have a look|look|grab|get|fetch|ask|try)(?: \w+)?(?: \w+)? "
    r"(?:if|whether|for you|with (?:him|her|them|the team|someone|my)|who|where|(?:him|her|them)(?: for you)?)\b|"
    r"\b(?:let me|i'?ll|i will) (?:just )?(?:check|see|have a look)\W*$|"
    r"\b(?:two|couple of|a couple of|a few) (?:secs?|seconds)\b")
# a hold ask with another question in the same line is answered first (the model / the in-code who and AI lines)
_OTHER_Q = re.compile(
    r"(?i)\bwho(?:'s| is| are)? (?:calling|this|speaking|you)\b|\bwhat(?:'s| is) (?:it|this|the call) "
    r"(?:about|regarding|in (?:connection|relation|regards?) (?:with|to))\b|\bwhich (?:company|firm)\b|"
    r"\bwhere (?:are you|is it) (?:calling )?from\b|\byour name\b|\bwhat (?:company|firm)\b")
TRANSFER = re.compile(r"(?i)\b(?:put(?:ting)? you through|transfer(?:ring)? you|connect(?:ing)? you|pass(?:ing)? you "
                      r"(?:over|through|on))\b")
# the same person back: their news about the one she wants, a message offer, an apology for the wait, 'still there?'
_SAME_BACK = re.compile(
    r"(?i)\b(?:sorry (?:about|for) (?:that|the wait|keeping you)|still there|you there\?|still with me|"
    r"(?:he|she|they)(?:'s| is| are|'re) (?:just |currently )?(?:not|out|away|off|on|in|with|tied|busy|free|"
    r"available|here|around)|(?:he|she|they) (?:says?|said|can'?t|won'?t|will|'ll)|"
    r"isn'?t (?:in|here|around|available)|(?:can|could|shall) i take|pass (?:it|that|this) on)\b")
_NEW_INTRO = re.compile(r"(?i)\b(?:speaking|this is \w+|my name(?:'s| is)|how (?:can|may) i (?:help|assist)|"
                        r"you'?re (?:through|speaking) to|(?:\w+ )?here\W*$)\b|\b\w+ here,")


def hold_ask(text: str | None, base: re.Pattern | None = None) -> bool:
    """They're putting her on hold, checking, or putting her through: agent.HOLD_ASK (base) or the real calls'
    'let me check / hang on / put you on hold'; never when the same line asks who she is or what it's about."""
    t = " ".join(str(text or "").split())
    if not t or _OTHER_Q.search(t):
        return False
    if base is not None and base.search(t):
        return True
    # the real calls' wider phrases only as the line's last clause ('Let me check if she's in.', 'Hang on, I'll just
    # get her for you.') - never 'I'll see if we need anyone, send me an email.' (a turn that wants her answer)
    return len(t.split()) <= 20 and any(len(t[m.end():].split()) <= 4 and "?" not in t[m.end():]
                                        for m in HOLD_MORE.finditer(t))


def transfer(text: str | None) -> bool:
    return bool(TRANSFER.search(" ".join(str(text or "").split())))


def new_person(text: str | None, transferred: bool, base: re.Pattern | None = None) -> bool:
    """After a hold, are these words a NEW person's (who hears who she is again) or the same one back?
    New: they say who they are / 'speaking' / 'how can I help', or only greet after a transfer. The same one back
    ('Hi, sorry, she's in a meeting, can I take a message?', 'Hello? You still there?', 'Okay, so ...'): never the
    opening again - an ordinary turn (the front-desk note applies)."""
    t = " ".join(str(text or "").split())
    if not t or len(t.split()) > 20 or _SAME_BACK.search(t) or front_desk(t):
        return False
    if _NEW_INTRO.search(t):
        return True                                      # 'Hello, Jane speaking.' / 'Facilities, how can I help?'
    return transferred and len(t.split()) <= 12 and base is not None and bool(base.search(t))   # 'Hello?' after
    # 'I'll put you through' is whoever picked up; after 'let me check' it is the same person back


# ---------------------------------------------------------------- lesson 6: SARAH-QA's 'hold' receptionist
# Robot #366: 'Hold on, please, I'll see if they're free.' came in as 'Hold on there.' (-> 'Yes, of course.', on hold)
# and then a second segment, 'Teeth, I'll see you there, freeze.' (the rest of it, misheard), which ended the hold:
# 'Sorry, didn't quite catch that, say again?' into the hold, 'Hello? You still there?' 13 s in, then the close and a
# hang-up while still on hold. Robot #367: 'Hold on.' / 'Please.' / 'I'll see if they're free.' - 'Thanks.' into the
# hold and 'Yes, of course.' twice. The rest of a hold line, a few seconds after it, keeps her quiet on hold.
HOLD_TAIL_S = 5.0
_ASKS = re.compile(r"(?i)\?|\b(?:who|what|which|where|why|how|are you|is (?:it|this)|can you|could you|do you)\b")


def hold_tail(text: str | None, transferred: bool = False, base: re.Pattern | None = None) -> bool:
    """A short caller segment just after they put her on hold is the rest of their hold line (or the hearing's noise):
    never news (front desk), a new person, a question or a goodbye."""
    t = " ".join(str(text or "").split())
    if not t or len(t.split()) > 12 or _ASKS.search(t) or front_desk(t) or new_person(t, transferred, base):
        return False
    return not re.search(r"(?i)\b(?:bye|goodbye|cheers|thanks|thank you|not interested|don'?t call|remove)\b", t)


# Robot #367: back from the hold, 'Sorry. The premises officer is up today.' (misheard 'out') got a 17 s pitch to the
# receptionist ('every job gets before-and-after photos and an itemised invoice ...'). The same person back from
# putting her on hold is the front desk whatever the hearing made of their words.
SELLING = re.compile(
    r"(?i)\b(?:accredit\w*|chas|safe ?contractor|dbs|before[- ]and[- ]after|photos?|itemi[sz]ed|warrant\w*|insur\w*|"
    r"thirty thousand|30,?000|24/7|round the clock|right through christmas|worth mentioning|eight vans|"
    r"emergenc\w*|we also (?:do|cover|offer)|quick to (?:respond|quote))\b")


def selling(words: str | None) -> bool:
    """A sentence that sells (proof points, extras) - never to a front desk that is taking a message."""
    return bool(SELLING.search(" ".join(str(words or "").split())))


def back_from_hold(transcript: list) -> bool:
    """Their last line is the same person back from putting her on hold (her line before it was 'Yes, of course.'
    for a hold, with only their hold-line tail in between)."""
    them = [k for k, t in enumerate(transcript) if t.get("who") == "them"]
    if not them:
        return False
    before = next((t for t in reversed(transcript[:them[-1]]) if t.get("who") == "ai"), None)
    return before is not None and str(before.get("note") or "").startswith("asked to hold")


BACK_NOTE = ("They've just come back to the phone after putting you on hold: it's the same person, not the one you "
             "asked for. Answer what they said in a few words. If the person you wanted isn't free, give a message in "
             "ONE sentence (Sarah from ConstFix, London repairs and maintenance, hoping to get on their approved "
             "contractor list) and ask for the best email. Don't pitch to them, never a day or a time, never a name.")


# ---------------------------------------------------------------- a new person after a transfer
PUT_THROUGH_NOTE = "opening said again after being put through"


def since_put_through(transcript: list) -> list:
    """The transcript from the last put-through (the new person's part of the call; all of it when there was none):
    what she asked the front desk is not 'already asked' of the new person."""
    i = max((k for k, t in enumerate(transcript) if t.get("who") == "ai"
             and str(t.get("note") or "").startswith(PUT_THROUGH_NOTE)), default=None)
    return transcript if i is None else transcript[i:]


def transfer_note(transcript: list) -> str | None:
    """Their first words after she was put through to someone new."""
    them = [k for k, t in enumerate(transcript) if t.get("who") == "them"]
    if not them:
        return None
    before = next((t for t in reversed(transcript[:them[-1]]) if t.get("who") == "ai"), None)
    if before is None or not str(before.get("note") or "").startswith(PUT_THROUGH_NOTE):
        return None
    return ("You've just been put through to someone new: they've heard only your name and ConstFix. Don't repeat "
            "what you told the person who put you through and never give the whole pitch: in one short sentence "
            "say why you're calling (getting ConstFix on their approved contractor list for repairs), then one "
            "simple question.")
