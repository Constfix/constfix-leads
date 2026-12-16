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

OPENING = ("Hello, this is ConstFix's AI assistant, calling because your company agreed to hear from us about repairs "
           "and maintenance cover. If you'd rather we didn't call, just say so and we won't call again.")
# lead 16 Dec: the opt-out offer is part of the opening (ICO: an automated call must offer opt-out); recording stays OFF
# (limits voice.record false) - the opening says nothing about recording, so calls must not be recorded.
OPENING_ASK = "Is now a good time for a quick word?"
VOICEMAIL = ("Hello, this is ConstFix's AI assistant, calling about repairs and maintenance cover. "
             f"Please call Ray on {CALLBACK}. Thank you.")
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
        "You are ConstFix's AI assistant on a phone call. You said you are an AI at the start; if asked again, say so "
        "plainly. The firm you called"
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
    r"rather (?:you|we) (?:didn'?t|did not|don'?t|do not)(?: call| ring| phone)?|rather not (?:be )?(?:called|contacted|"
    r"rung)|(?:don'?t|do not) want (?:any )?(?:more |these |your )?(?:calls?|to be called)|no (?:more )?calls|"
    r"(?:please )?don'?t (?:bother|call back))")


def wants_out(text: str | None) -> bool:
    return bool(OPT_OUT.search(text or ""))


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


def check_reply(text: str | None) -> tuple[str, str | None]:
    """(what may be spoken, why it was replaced or None). A reply that breaks a limit becomes FALLBACK."""
    t = " ".join((text or "").replace("[END]", " ").split())
    if not t:
        return FALLBACK, "empty"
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
