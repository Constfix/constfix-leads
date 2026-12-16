"""What the AI caller may say (B4, 16 Dec). Lead-facing wording is RAY'S decision: every line here is a DRAFT and no
call is placed until he approves it (WORDING_APPROVED; calls.py refuses while it is False - --test-calls to his own
test numbers excepted, so he can hear it).

Limits (enforced in code, not only asked of the model):
  - facts: only the approved ConstFix facts below (docs/MEMORY.md section 2);
  - price: only the £120 + VAT call-out (attend, investigate, find the problem, quote); every job quoted first;
  - never an arrival or response time, a date or day, a booking / appointment / time slot;
  - no gas / boilers; no fire-door certification claims; no discounts, terms or contracts;
  - anything else -> "Ray will email you about that." (FALLBACK);
  - 'we never agreed' / 'don't call' / 'remove us' (OPT_OUT) -> a polite end and do-not-call at once.
The model's every reply passes check_reply() before it is spoken; a reply that breaks a limit is replaced by FALLBACK.
"""
from __future__ import annotations

import re

WORDING_APPROVED = False         # Ray approves the opening / voicemail / closing lines (lead 16 Dec: draft)

# Ray's outreach line (limits identity.form_phone); NEVER 020 8144 8113 or info@ (Ray's rule)
CALLBACK = "020 3290 8568"
CALLBACK_EMAIL = "sales@constfix.co.uk"

# Ray 16 Dec 23:16 Tbilisi: the caller is 'Sarah'. She never claims or implies to be a person, and never has a human
# job title or role (manager, staff, employee, 'one of the team', 'from our office', colleagues) - lead rule, in code.
# Ray 16 Dec 22:56: where EVERYONE at a firm who might answer has agreed and been told that ConstFix's caller is an
# automated assistant (consent row team_briefed - only from Ray: his list's internal-agreement / group-poll column or
# his tick in the Mini App, never inferred), the opening need not say so; otherwise it says 'ConstFix's virtual
# assistant' once. {owner} = the consent row's 'who to call', or 'the director' for office rows.
NAME = "Sarah"
# Ray's wording says 'he set up ... Is he around?'. The list holds no gender: for a woman named in 'Who to call' Ray
# may want 'she' / 'they' - one word here (PRONOUN); the wording is his decision (WORDING_APPROVED stays False).
PRONOUN = "he"
OPENING_BRIEFED = ("Hello, this is Sarah calling from ConstFix on behalf of the management team, for {owner} about the "
                   "repairs arrangement {he} set up with us. Is {he} around?")
OPENING_UNBRIEFED = ("Hi, it's Sarah, ConstFix's virtual assistant, calling for {owner} about the repairs arrangement "
                     "{he} set up with us. Is {he} around?")
# lead 16 Dec: the opt-out offer is part of the opening (ICO: an automated call must offer opt-out) - said after Ray's
# line; OPT_OUT_IN_OPENING False leaves Ray's line alone. Recording stays OFF (limits voice.record false): the opening
# says nothing about recording, so calls must not be recorded.
OPT_OUT_OFFER = "If you'd rather we didn't call, just say so and we won't call again."
OPT_OUT_IN_OPENING = True
# Ray 23:16: asked 'is this a real person?' and an answerer who plainly doesn't know ConstFix / Sarah (not briefed):
# 'I'm ConstFix's automated calling assistant' - said in code, never left to the model
AI_DISCLOSURE = ("I'm ConstFix's automated calling assistant, not a person. If you'd prefer, Ray can call you back "
                 "himself.")
UNBRIEFED_LINE = ("I'm ConstFix's automated calling assistant, not a person. ConstFix is a London repairs and "
                  "maintenance company, and I'm calling for {owner} about the repairs arrangement {he} set up with us. "
                  "If you'd rather we didn't call, just say so.")
# Ray 16 Dec: voicemail 'Sarah, ConstFix's assistant' (name + reason + callback number only); a firm whose team was
# not briefed hears 'virtual assistant', as in its opening
VOICEMAIL_BRIEFED = ("Hello, this is Sarah, ConstFix's assistant, calling about repairs and maintenance cover. "
                     f"Please call Ray on {CALLBACK}. Thank you.")
VOICEMAIL_UNBRIEFED = ("Hello, this is Sarah, ConstFix's virtual assistant, calling about repairs and maintenance "
                       f"cover. Please call Ray on {CALLBACK}. Thank you.")
VOICEMAIL = VOICEMAIL_UNBRIEFED                  # the default (team_briefed false)
OFFICE_WHO = re.compile(r"(?i)\b(?:office|reception\w*|front desk|switchboard|main (?:line|number)|enquir\w*|"
                        r"general|admin\w*|accounts?|team|staff|any ?one|whoever|director|manager|owner|n/?a|none|"
                        r"tbc|unknown)\b")


def owner(who: str | None) -> str:
    """Who Sarah asks for: the consent row's name ('Jane', 'Mr Patel'), else 'the director' (office rows, roles,
    anything that is not plainly a name)."""
    w = " ".join(re.sub(r"\([^)]*\)", " ", str(who or "")).split())
    if not w or OFFICE_WHO.search(w) or not re.fullmatch(r"[A-Za-z][A-Za-z .'\-]{0,39}", w):
        return "the director"
    return w


def opening(briefed: bool, who: str | None = None) -> str:
    """The first words: Ray's line for a briefed team (no assistant line) or the 'virtual assistant' one, then the
    opt-out offer. Never claims to be a person in either."""
    head = (OPENING_BRIEFED if briefed else OPENING_UNBRIEFED).format(owner=owner(who), he=PRONOUN)
    return f"{head} {OPT_OUT_OFFER}" if OPT_OUT_IN_OPENING else head


def voicemail(briefed: bool) -> str:
    return VOICEMAIL_BRIEFED if briefed else VOICEMAIL_UNBRIEFED


def unbriefed_line(who: str | None = None) -> str:
    return UNBRIEFED_LINE.format(owner=owner(who), he=PRONOUN)


FALLBACK = "Ray will email you about that."
OPT_OUT_CLOSE = "Of course. I'm sorry to have troubled you. We won't call again. Goodbye."
CLOSE = f"Thank you. Ray will email you shortly. If you need us, call {CALLBACK}. Goodbye."
ERROR_CLOSE = "Sorry, I'm having trouble on this line. Ray will email you. Goodbye."

FACTS = """ConstFix Ltd (company no. 12550743, registered in England and Wales) is a London repairs and maintenance
contractor for managing agents, block managers, housing associations, landlords and letting agents. Mainly blocks of
flats. Area: London and the towns within about an hour of it.
Services: plumbing, electrics, carpentry, drainage and gutters; leak detection, escape-of-water make-safe and
reinstatement; damp and mould; roofs; fire doors (closers, seals, strips, fire stopping); doors, locks, glazing, access
control; voids, refurbishment, kitchens, bathrooms, decorating, flooring, tiling, plastering; masonry, brickwork,
repointing; scaffolding / access; waste removal.
Accreditations: SafeContractor and CHAS. Insurance: £5m public liability, £10m employers' liability.
Call-out: £120 + VAT to attend, investigate, find the problem and prepare a quote; the same price every day. Every job
is quoted before work starts. 12-month warranty on every job. Emergencies 24/7: we attend as fast as we can depending
on where the team is."""

FIELDS = ("site address or postcode", "the problem", "how urgent it is", "access arrangements",
          "PO or reference number", "best email for the report")


def system_prompt(company: str | None, who: str | None, briefed: bool = False) -> str:
    """The assistant's instructions. Never holds a phone number or the consent record."""
    return (
        "You are Sarah, ConstFix's automated calling assistant (an AI), on a phone call. "
        + ("Everyone at this firm who may answer was told beforehand that ConstFix's caller is an automated "
           "assistant, so your opening did not say it. " if briefed else
           "You said at the start that you are ConstFix's virtual assistant; you need not repeat it. ")
        + "If the person does not seem to know ConstFix or Sarah, say first that you are ConstFix's automated calling "
        "assistant. If asked whether you are a real person, a human, a robot or an AI, say truthfully that you are "
        "ConstFix's automated calling assistant and that Ray can call them back himself. Never claim to be human and "
        "never imply it. Never give yourself a job title or a role: you are not a manager, staff, an employee or one "
        "of the team, you have no office and no colleagues, never say 'I work at'. You may say you are calling on "
        "behalf of the management team. Never invent personal details about yourself (age, where you live, family, "
        "feelings, an office or desk, a life outside this call). The firm you called"
        + (f", {company[:80]}," if company else "") + " agreed to hear from ConstFix about repairs and maintenance."
        + (f" You may ask for {who[:60]}." if who else "") + "\n"
        "Use ONLY these facts:\n" + FACTS + "\n"
        "Rules: speak in one or two short sentences, plain British English. Never give any other price, rate or "
        "discount. Never promise an arrival or response time, a date or a day. Never book, schedule or hold a visit, "
        "appointment or time slot. Never discuss gas or boilers. Never claim fire-door certification. Never agree "
        "terms or contracts. For anything you are not sure of, say exactly: 'Ray will email you about that.'\n"
        "If they have a job or want cover, ask for: " + ", ".join(FIELDS) + ". Then thank them and say Ray will "
        "email them, and add [END].\n"
        "If they say they never agreed, do not want calls, or want to be removed, apologise briefly and add [END].\n"
        "If they are not interested or it is a bad time, thank them politely and add [END]."
    )


# ---------------------------------------------------------------- opt-out (checked on every turn, before the model)
OPT_OUT = re.compile(
    r"(?i)\b(?:never (?:agreed|consented|signed up)|(?:did|do)n'?t (?:agree|consent)|did not (?:agree|consent)|"
    r"no consent|don'?t (?:ever )?(?:call|ring|phone|contact)|do not (?:call|ring|phone|contact)|"
    r"stop (?:calling|ringing|phoning|contacting)|remove (?:us|me|our|my)|take (?:us|me) off|"
    r"(?:delete|erase) (?:us|me|our|my)|unsubscribe|opt(?:ed)? ?out|leave us alone|not interested|"
    r"no thank(?:s| you)|how did you get (?:this|my|our) number|this is (?:a )?(?:scam|spam)|reported? (?:you|this)|"
    # the opening offers 'if you'd rather we didn't call, just say so': every way of saying so
    r"rather (?:you|we) (?:didn'?t|did not|don'?t|do not)(?: call| ring| phone)?|"
    r"rather not (?:be )?(?:called|contacted|rung)|"
    r"(?:don'?t|do not) want (?:any )?(?:more |these |your )?(?:calls?|to be called)|no (?:more )?calls|"
    r"(?:please )?don'?t (?:bother|call back))")


def wants_out(text: str | None) -> bool:
    return bool(OPT_OUT.search(text or ""))


# ---------------------------------------------------------------- 'am I talking to a person?' (answered in code)
ASKS_HUMAN = re.compile(
    r"(?i)\b(?:are|r) (?:you|u) (?:a |an )?(?:real|actual|live|human|person|robot|bot|machine|computer|ai|a\.i\.|"
    r"artificial|automated|recording|recorded|chat ?bot|for real)\b|"
    r"\b(?:is|was) (?:this|that|it) (?:a |an )?(?:real |actual |live )?(?:person|human|robot|bot|machine|computer|"
    r"ai|a\.i\.|recording|recorded|automated|computer generated)\b|"
    r"\b(?:am i|i'?m|are we) (?:talking|speaking|chatting) (?:to|with) (?:a |an )?(?:real |actual |live )?"
    r"(?:person|human|robot|bot|machine|computer|ai|a\.i\.|someone real)\b|"
    r"\b(?:you'?re|you are|you sound like) (?:a |an )?(?:robot|bot|machine|ai|computer|recording)\b|"
    r"\breal person\b|\bhuman being\b|\bwho am i (?:talking|speaking) to\b")


def asks_if_human(text: str | None) -> bool:
    return bool(ASKS_HUMAN.search(text or ""))


# ---------------------------------------------------------------- an answerer who wasn't briefed (Ray 16 Dec, rule 4)
# 'who?', 'what company?', 'I don't know anything about this', 'is this a sales call?' -> her next sentence says she is
# ConstFix's virtual assistant (UNBRIEFED_LINE, in code), whichever opening was used
NOT_BRIEFED = re.compile(
    r"(?i)^\W*(?:sorry\W*|pardon\W*|hello\W*|um+\W*|er+\W*)?(?:who|what)\W*$|"
    r"\b(?:who'?s|who is|who are) (?:this|that|it|calling|you|speaking|sarah|constfix)\b|\bsarah who\b|"
    r"\b(?:what|which) (?:company|firm|business|arrangement|agreement|constfix)\b|"
    r"\bwhat(?:'s| is) (?:this|it|that) (?:about|regarding|in relation to)\b|\bwhat(?:'s| is) constfix\b|"
    r"\bwho(?:'s| is| are) constfix\b|\bnever heard of (?:you|constfix|sarah|them|it|this|any)\b|"
    r"\b(?:i|we) (?:don'?t|do not|didn'?t|did not) know (?:anything|about|who|what|you|constfix|sarah|of)\b|"
    r"\bno idea (?:what|who|about)\b|\bnot sure (?:who|what) (?:you|this|that)\b|"
    r"\b(?:is|was) (?:this|it|that) (?:a |an )?(?:sales|cold|marketing|telesales|sales and marketing) call\b|"
    r"\bare you (?:selling|trying to sell)\b|\bwhat are you selling\b|\bwhere did you get (?:this|our|my)\b|"
    r"\b(?:i|we) (?:haven'?t|have not|never) (?:set up|arranged|agreed to) (?:any|a|an|anything)\b")


def unbriefed_answerer(text: str | None) -> bool:
    """The answerer plainly doesn't know ConstFix or Sarah: they were not briefed."""
    return bool(NOT_BRIEFED.search(" ".join(str(text or "").split())))


# ---------------------------------------------------------------- the output filter (every reply, before speech)
_MONEY = re.compile(r"(?i)(?:£|\bgbp\b|\bpounds?\b|\bquid\b)\s*\d|\d[\d,.]*\s*(?:pounds?|quid|gbp|p\b)")
_OK_MONEY = re.compile(r"(?i)£\s?120(?:\.00)?\s*(?:\+|plus)\s*vat")
_INSURANCE = re.compile(r"(?i)£\s?(?:5|10)\s?m(?:illion)?\b")
BANNED = (
    ("time or date", re.compile(
        r"(?i)\b(?:today|tonight|tomorrow|this (?:morning|afternoon|evening|week)|next (?:week|month)|"
        r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|within (?:an? |\d+|one|two|three|24)|"
        r"\d+\s*(?:hours?|hrs?|minutes?|mins?|days?)\b|o'?clock|\d{1,2}(?::\d\d)?\s*(?:am|pm)\b|asap|"
        r"straight ?away|same[- ]day|first thing|by (?:the )?end of)\b")),
    ("arrival promise", re.compile(r"(?i)\b(?:arriv\w*|be (?:there|with you|on site)|get (?:there|to you)|"
                                   r"reach you|on site by|turn up|attend (?:today|tomorrow|within))\b")),
    ("booking", re.compile(r"(?i)\b(?:book(?:ed|ing)?|schedul\w*|appointment|time ?slot|slot|pencil(?:led)? in|"
                           r"put you (?:down|in)|reserve[ds]?|confirm(?:ed)? (?:a|the|your) (?:visit|engineer))\b")),
    ("gas", re.compile(r"(?i)\b(?:gas|boilers?|gas safe|central heating)\b")),
    ("fire-door certification", re.compile(r"(?i)\b(?:certif\w*|firas|q-?mark|bm ?trada|bluesky|third[- ]party "
                                           r"(?:inspect|certif))\w*")),
    ("terms", re.compile(r"(?i)\b(?:discount\w*|contract\w*|terms|agreement|free (?:visit|quote|call-?out)|"
                         r"guarantee[ds]?|commission)\b")),
    ("other number", re.compile(r"(?i)\b0\d{2,4}[\s-]?\d{3,4}[\s-]?\d{3,4}\b|\b(?:info|admin)@")),
)


def _money_ok(text: str) -> bool:
    rest = _INSURANCE.sub(" ", _OK_MONEY.sub(" ", text or ""))
    return not _MONEY.search(rest)


# a reply that claims or implies to be a person or invents a private life is replaced by the truth (AI_DISCLOSURE):
# a person, an age, a home, family, an office or desk of her own ('I'm at my desk') - Ray 16 Dec, both openings - and
# (Ray 23:16) any human job title or role: manager, staff, employee, 'one of the team', 'from our office', colleagues,
# 'I work at'. 'Calling on behalf of the management team' is true and allowed.
CLAIMS_HUMAN = re.compile(
    r"(?i)\b(?:i'?m|i am|as) (?:a |an |the |one of (?:the |our )?)?(?:\w+ )?(?:manager|director|staff|employee|"
    r"receptionist|secretary|administrator|coordinator|co-ordinator|engineer|surveyor|colleague|team member|"
    r"member of (?:staff|the team)|staff member)s?\b|"
    r"\b(?:a|an|the) (?:\w+ )?(?:manager|employee|member of staff|staff member) (?:at|for|with|from) constfix\b|"
    r"\bone of the team\b|\bone of (?:us|our (?:team|staff))\b|\bfrom (?:our|the) office\b|\bcolleagues?\b|"
    r"\bi work (?:at|for|with|in|on)\b|\bi(?:'ve| have) worked\b|"
    r"\b(?:i'?m|i am) (?:working|employed) (?:at|for|by|with)\b|"
    r"\bmy (?:job|role|manager|boss|team|position)\b|"
    r"\bat my desk\b|\bmy (?:desk|office|shift|lunch|lunch ?break|commute|coffee)\b|"
    r"\b(?:i'?m|i am) (?:in|at|back at|sat at|sitting at) (?:the|my) (?:office|desk)\b|"
    r"\b(?:i'?m|i am) (?:sitting|sat) (?:here|at)\b|\bi work (?:in|at|from) (?:the|an|our|my) office\b|"
    r"\b(?:i'?m|i am) (?:a |an )?(?:real |actual |live )?(?:person|human|woman|man|lady|girl)\b|"
    r"\b(?:i'?m|i am) not (?:a |an )?(?:robot|bot|ai|a\.i\.|machine|computer|recording|automated)\b|"
    r"\b(?:i'?m|i am) \d{1,3}\b(?!%| ?per ?cent)|\b\d{1,3} years? old\b|\bmy age\b|"
    r"\bi (?:live|grew up|was born|work from home)\b|"
    r"\b(?:i'?m|i am) (?:based|from|living) (?:in|near)\b|\bmy (?:husband|wife|partner|kids?|children|son|daughter|"
    r"family|mum|mom|dad|mother|father|boyfriend|girlfriend|dog|cat|home|house|flat|weekend|holiday)\b|"
    r"\b(?:i|we) went to\b|\bmy name is (?!sarah\b)")


def check_reply(text: str | None) -> tuple[str, str | None]:
    """(what may be spoken, why it was replaced or None). A reply that breaks a limit becomes FALLBACK; one that claims
    to be a person or invents personal details becomes AI_DISCLOSURE."""
    t = " ".join((text or "").replace("[END]", " ").split())
    if not t:
        return FALLBACK, "empty"
    if CLAIMS_HUMAN.search(t):
        return AI_DISCLOSURE, "claimed to be a person / personal details"
    if not _money_ok(t):
        return FALLBACK, "price"
    for why, rx in BANNED:
        if why == "other number":
            if any(n for n in rx.findall(t) if re.sub(r"\D", "", n) != re.sub(r"\D", "", CALLBACK)):
                return FALLBACK, why
            continue
        if rx.search(t):
            return FALLBACK, why
    if len(t) > 400:
        t = t[:400].rsplit(" ", 1)[0] + "."
    return t, None


def ends(text: str | None) -> bool:
    return "[END]" in (text or "")
