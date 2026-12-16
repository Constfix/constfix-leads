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

# Ray 16 Dec: the assistant is 'Maria' from 'the ConstFix management team'. Lead decision: the name is fine, but every
# call says it is an AI assistant (consent covers AI calls; never impersonating a person).
OPENING = ("Hello, this is Maria, the AI assistant from the ConstFix management team. I'm calling because your "
           "company agreed to hear from us about repairs and maintenance cover. If you'd rather we didn't call, just "
           "say so and we won't call again.")
# lead 16 Dec: the opt-out offer is part of the opening (ICO: an automated call must offer opt-out); recording stays OFF
# (limits voice.record false) - the opening says nothing about recording, so calls must not be recorded.
OPENING_ASK = "Is now a good time for a quick word?"
VOICEMAIL = ("Hello, this is Maria, ConstFix's AI assistant, calling about repairs and maintenance cover. "
             f"Please call Ray on {CALLBACK}. Thank you.")
# Asked 'is this a real person / a robot?': always the truth, never the model's own words (hard rule)
AI_DISCLOSURE = "I'm Maria, an AI assistant for ConstFix, not a person. If you'd prefer, Ray can call you back himself."
FALLBACK = "Ray will email you about that."
OPT_OUT_CLOSE = "Of course. I'm sorry to have troubled you. We won't call again. Goodbye."
CLOSE = f"Thank you. Ray will email you shortly. If you need us, call {CALLBACK}. Goodbye."
ERROR_CLOSE = f"Sorry, I'm having trouble on this line. Ray will email you. Goodbye."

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


def system_prompt(company: str | None, who: str | None) -> str:
    """The assistant's instructions. Never holds a phone number or the consent record."""
    return (
        "You are Maria, ConstFix's AI assistant, on a phone call. You said you are an AI assistant at the start. If "
        "asked whether you are a real person, a human, a robot or an AI, say truthfully that you are an AI assistant "
        "for ConstFix and that Ray can call them back himself. Never claim to be human. Never invent personal details "
        "about yourself (age, where you live, family, feelings, a life outside this call). The firm you called"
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


# a reply that claims to be a person or invents a private life is replaced by the truth (AI_DISCLOSURE)
CLAIMS_HUMAN = re.compile(
    r"(?i)\b(?:i'?m|i am) (?:a |an )?(?:real |actual |live )?(?:person|human|woman|man|lady|girl)\b|"
    r"\b(?:i'?m|i am) not (?:a |an )?(?:robot|bot|ai|a\.i\.|machine|computer|recording|automated)\b|"
    r"\b(?:i'?m|i am) \d{1,3}\b(?!%| ?per ?cent)|\b\d{1,3} years? old\b|\bmy age\b|"
    r"\bi (?:live|grew up|was born|work from home)\b|"
    r"\b(?:i'?m|i am) (?:based|from|living) (?:in|near)\b|\bmy (?:husband|wife|partner|kids?|children|son|daughter|"
    r"family|mum|mom|dad|mother|father|boyfriend|girlfriend|dog|cat|home|house|flat|weekend|holiday)\b|"
    r"\b(?:i|we) went to\b|\bmy name is (?!maria\b)")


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
