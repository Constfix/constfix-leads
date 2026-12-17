"""What the AI caller may say (B4, 16 Dec; Ray's script 16 Dec 23:19 Tbilisi, APPROVED by Ray 23:23). Lead-facing
wording is RAY'S decision: the fixed lines below are the approved texts (WORDING_APPROVED + APPROVED_SHA: a changed
line is not approved and calls.py refuses until Ray approves it - test calls to his own numbers excepted).

The call: Sarah (ConstFix's automated calling assistant) tells the firm about ConstFix's repairs and maintenance
services and asks whether they'd like to add ConstFix to their contractors list. Interested -> she offers to email the
details to whoever looks after contractors and asks for that address (a company / role address; free-mail never; a
named person's address only after the email lane's director check - officers.director_hold, at hand-off).
Limits (enforced in code, not only asked of the model):
  - facts: only the approved ConstFix facts below (docs/MEMORY.md section 2);
  - no price at all since Ray's prompt (17 Dec 14:44, PRICES_ON_CALLS False; was: the call-out only) - any other
    amount, rate, day rate or discount is replaced; clients: only facts.MAY_NAME_CLIENTS, never what we do for them;
    never an arrival or response time, a date or day, a booking / appointment / time slot;
  - no gas / boilers; no fire-door certification claims; no discounts, terms or contracts;
  - never a person, never a human job title or role; asked -> the truth (AI_DISCLOSURE), in code;
  - anything else -> "Ray will email you about that." (FALLBACK);
  - 'we never agreed' / 'don't call' / 'remove us' (OPT_OUT) -> a polite end and do-not-call at once (logged);
  - PECR reg 24 (automated calls): every ending says who we are and how to reach us - sales@ and the office address
    from config (identity.form_address, the address the forms use) - CLOSE / OPT_OUT_CLOSE / ERROR_CLOSE / voicemail.
The model's every reply passes check_reply() before it is spoken; a reply that breaks a limit is replaced by FALLBACK.
"""
from __future__ import annotations

import hashlib
import re

# Ray approved 16 Dec 2026 23:23 Tbilisi: exactly the texts in research/voice-script-draft.md (APPROVED_TEXTS below).
# Any later change to one of them changes APPROVED_SHA's input: wording_approved() is then False (no call is placed)
# and tests/test_b4_voice_approved.py fails until Ray approves the new text. Voice itself stays OFF (limits).
WORDING_APPROVED = True

# Ray's outreach line (limits identity.form_phone); NEVER 020 8144 8113 or info@ (Ray's rule)
CALLBACK = "020 3290 8568"
CALLBACK_EMAIL = "sales@constfix.co.uk"

# Ray 16 Dec 23:16 Tbilisi: the caller is 'Sarah'. She never claims or implies to be a person, and never has a human
# job title or role (manager, staff, employee, 'one of the team', 'from our office', colleagues) - lead rule, in code.
# Ray 16 Dec 22:56 / 23:14: where EVERYONE at a firm who might answer has agreed (group poll) that ConstFix's caller is
# an automated assistant (consent row team_briefed - only from Ray: his list's internal-agreement column or his tick in
# the Mini App, never inferred), the opening need not say so; every other firm hears 'ConstFix's virtual assistant'.
# Ray 23:19: the script - the same body for both openings.
# Ray 17 Dec 05:09 Tbilisi: every firm on his list has SIGNED a contract (mutual agreement: AI not announced at the
# start of the call, confirmed if asked) -> the briefed opening is now 'Hi, it's Sarah from ConstFix ...' (Ray's words);
# asked whether she is an AI / a person, she always says yes, she's an AI (AI_DISCLOSURE, in code).
NAME = "Sarah"
# Ray 17 Dec 2026 14:44 Tbilisi (his own Sarah prompt, step 1): who she is + is it a good time, then let them talk
OPENING_BRIEFED = "Hi, it's Sarah from ConstFix, have you got two minutes?"
OPENING_UNBRIEFED = "Hi, it's Sarah, ConstFix's virtual assistant, calling on behalf of the management team."
OPENING_BODY = ("We're calling to tell you about our repairs and maintenance services, and to ask whether you'd like "
                "to add us to your contractors list. We work right through Christmas, including the 31st. Would that "
                "be of interest?")
# The opt-out offer now closes every call (CLOSE, always said before hanging up - also on 'not interested'), so
# the opening is Ray's text alone; OPT_OUT_IN_OPENING True puts the earlier opening offer back after it.
OPT_OUT_OFFER = "If you'd rather we didn't call, just say so and we won't call again."
OPT_OUT_IN_OPENING = False
# asked 'is this a real person?' and an answerer who plainly doesn't know ConstFix / Sarah (not briefed):
# 'I'm ConstFix's automated calling assistant' - said in code, never left to the model
# Ray 17 Dec 2026 (~10:30 UK, SALES 2.26 option A; 10:35 'dont say ray say ur self'): asked whether she is an AI /
# a robot / automated -> AI_DISCLOSURE, in code. Asked whether she is a PERSON / human / real ('Yes, I am' would sound
# like 'yes, a person') -> AI_TRUTH, which says 'not a person' first. A model reply claiming to be a person -> AI_TRUTH.
AI_DISCLOSURE = ("Yes, I am. I'm ConstFix's AI assistant, calling about getting us onto your contractor list. Happy to "
                 "carry on, or I can get one of the team to ring you if you'd rather?")
AI_TRUTH = ("I'm ConstFix's automated calling assistant, not a person. If you'd prefer, I can get one of the team to "
            "ring you.")
# SIM 17 Dec (coordinator, from Ray's prompt: step 1 + his first fact): on a BRIEFED call, 'who is this?' / 'what
# company?' gets this short line, not UNBRIEFED_LINE (they agreed to the AI calls; 'are you a robot?' still gets
# AI_DISCLOSURE / AI_TRUTH in code)
BRIEFED_WHO = ("It's Sarah from ConstFix, we're a London repairs and maintenance company. Have you got two minutes?")
UNBRIEFED_LINE = ("I'm ConstFix's automated calling assistant, not a person. ConstFix is a London repairs and "
                  "maintenance company, and I'm calling on behalf of the management team to ask whether you'd like to "
                  "add us to your contractors list. If you'd rather we didn't call, just say so.")
# PECR reg 24: who we are and how to reach us (sales@ and the office address the forms use), before every hang-up
CONTACT = "You can reach us at {email} or {address}."
CLOSE = ("Thanks for your time. " + CONTACT + " If you'd rather we didn't call again, just say and we'll take you off "
         "our list.")
GOODBYE = "Goodbye."
# Ray approved 17 Dec 2026 15:10 UK ('yes short version much better', relayed by the coordinator): the close, word for
# word - the robot calls' close ran 16-18 s (the whole postal address) and 'Thanks for your time' was said twice. The
# address is given when they ask for it (asks_address -> CONTACT). It ends with the goodbye: GOODBYE is never added
# after it. Ray 17 Dec 15:18 UK (PECR reg 24 question): "Lawyer says the short version is fine: no address unless
# asked." -> the default. limits voice.close_with_address true -> the earlier CLOSE (+ GOODBYE) again, no code change.
CLOSE_SHORT = ("You can email us at sales@constfix.co.uk, and if you'd rather we didn't call again, just say and we'll "
               "take you off our list. Thanks, bye.")
# Ray 10:35: never 'Ray' on a call; Ray 14:44 (his prompt): "Anything not here, don't guess. Say the team will confirm."
FALLBACK = "The team will confirm that for you."
# Ray 17 Dec 14:44 (his prompt): a few seconds of silence after Sarah has spoken -> this (HUMAN-A's timer)
STILL_THERE = "Hello? You still there?"
OPT_OUT_CLOSE = "Of course. I'm sorry to have troubled you. We won't call again. " + CONTACT + " Goodbye."
ERROR_CLOSE = "Sorry, I'm having trouble on this line. " + CONTACT + " Goodbye."
# BRAIN3 17 Dec (CALL-TEST on 1929: 'No thanks, we're not interested. Bye.' still heard the whole postal address, ~13 s):
# the opt-out and line-failure endings follow Ray's 15:18 UK decision too ('no address unless asked') - his approved
# opt-out words kept as they are, CONTACT (email + address) becomes the email alone, in the words of his short close
# ('You can email us at sales@constfix.co.uk'). limits voice.close_with_address true -> the versions above again.
CONTACT_EMAIL = "You can email us at {email}."
OPT_OUT_CLOSE_SHORT = "Of course. I'm sorry to have troubled you. We won't call again. " + CONTACT_EMAIL + " Goodbye."
ERROR_CLOSE_SHORT = "Sorry, I'm having trouble on this line. " + CONTACT_EMAIL + " Goodbye."
# BRAIN5 17 Dec - coordinator ~16:20 UK (Ray's call 14: two unclear turns running -> 'wrap up politely in code: one
# line + the short close ("I'll let you go - you can email us at ... Bye.")'): said before the close then
LET_GO = "I'll let you go."
# BRAIN6 17 Dec - coordinator (Ray's live call 15: the full opening said three times): the one re-open a call, short,
# then she waits (a firm not briefed hears its assistant opening instead: it must say what she is)
REOPEN_SHORT = "Hi, sorry, it's Sarah from ConstFix."
# Ray 16 Dec: voicemail 'Sarah, ConstFix's assistant' (name + reason + how to reach us); a firm whose team was not
# briefed hears 'virtual assistant', as in its opening. The address is there for PECR reg 24 (our number is not free).
VOICEMAIL_BRIEFED = ("Hello, this is Sarah, ConstFix's assistant, calling on behalf of the management team about our "
                     f"repairs and maintenance services. Please call us on {CALLBACK}, or write to us at {{address}}. "
                     "Thank you.")
VOICEMAIL_UNBRIEFED = ("Hello, this is Sarah, ConstFix's virtual assistant, calling on behalf of the management team "
                       f"about our repairs and maintenance services. Please call us on {CALLBACK}, or write to us at "
                       "{address}. Thank you.")
# the contractors' email (Ray 23:19): a company / role address only; free-mail never; a named person's address -> one
# ask for a role address, then kept for the email lane's director check before anyone emails it
EMAIL_THANKS = "Thank you, we'll email the details to that address."
EMAIL_ROLE_ASK = ("Thank you. Is there a general company address for contractors, such as contractors@ or "
                  "maintenance@ your company? We send details to company addresses.")
EMAIL_FREEMAIL = ("Sorry, we can only send it to a company email address, such as contractors@ or maintenance@ your "
                  "company. Is there one?")
EMAIL_UNCLEAR = "Sorry, I didn't catch that address. Could you say it again, slowly?"
# DOMAINSPELL 17 Dec: said in code once a call when they say the read-back is wrong (limits
# voice.email_spell_after_deny). The words are the prompt's own second ask for an email (SPOKEN_TIPS, PROMPT-35).
EMAIL_SPELL = "Sorry, could you spell that for me?"
# Ray 17 Dec ~10:27 UK ('yes take it'): an address is read back once before we keep it (SALES 2.23); a personal WORK
# address is taken when they won't give a team one (kept as email_kind 'person': the director check still applies)
READ_BACK = "So that's {address}. Is that right?"
# Ray 17 Dec ~10:40 UK: asked whether the call is recorded (no audio is kept anywhere - true); asked whether what
# they say is written down / kept, the truth, never denied. 'we', not 'Ray' (his 10:35 rule).
# Ray 17 Dec 2026 23:42 Tbilisi (relayed by the lead): 'How did you get my number?' / 'Where did you get my details?' /
# 'Why are you ringing me?' get exactly this, in code - "this is good". Not in APPROVED_TEXTS / APPROVED_SHA (the
# lead's instruction); the call carries on after it. An opt-out and an AI question still come first (session._fixed).
NUMBER_SOURCE = "You're on the list of firms ConstFix calls, the team can tell you more."
_NUMBER_SOURCE_Q = re.compile(
    r"(?i)\b(?:how|where)(?: did| have| has|'d|'ve)? (?:you|ya|u|constfix|your company|your firm) (?:get|got|find|found|"
    r"obtain(?:ed)?|come by|come across|dig up)\b[^.?!]{0,30}\b(?:number|numbers|details|contact|info|information|email|"
    r"name|us|me|this line|my mobile|our office)\b|"
    r"\bwhere(?:'s| is| does| did)? (?:this|that|my|our) (?:number|details?|info)\b[^.?!]{0,20}\b(?:come|came|from)\b|"
    r"\bwho (?:gave|passed|sold|handed) (?:you|ya|u) (?:my|our|this|the) (?:number|details|info|contact)|"
    r"\bhow (?:come|do|does) (?:you|ya|u|constfix) (?:have|got) (?:my|our|this) (?:number|details|info|mobile)\b|"
    r"\bwhy (?:are|r) (?:you|ya|u) (?:ringing|calling|phoning) (?:me|us|this number|my mobile)\b|"
    r"\bwhere(?:'d| did) (?:you|ya|u) get (?:this|my|our|the) (?:number|details|info)\b")


def asks_number_source(said: str | None) -> bool:
    """'How did you get my number?', 'Where did you get our details from?', 'Who gave you this number?', 'Why are you
    ringing me?' -> NUMBER_SOURCE (Ray 23:42)."""
    return bool(_NUMBER_SOURCE_Q.search(" ".join(str(said or "").split())))


RECORDING_NO = "No, the call isn't being recorded."
NOTES_KEPT = "Our system keeps a written note of what we say, so we can follow up properly."


def office_address(limits=None) -> str:
    """The office address the forms use (identity.form_address -> forms.answers.office_for), said as words."""
    from ..forms.answers import office_for
    try:
        ident = limits.get("identity", default={}) if limits is not None else {}
    except Exception:                                    # noqa: BLE001 - no limits: the built-in registered office
        ident = {}
    full = office_for(dict(ident or {}))["full"]
    return re.sub(r"(\d)\s*-\s*(\d)", r"\1 to \2", full)          # '71-75 Shelton Street' -> '71 to 75 ...'


def _fill(text: str, limits=None) -> str:
    return text.format(email=CALLBACK_EMAIL, address=office_address(limits))


# LOOPBACK6 17 Dec: openings a real (briefed) call may use - only texts Ray approved. limits voice.opening_variant
# picks one of these keys; anything else (a robot-test draft, a typo) -> his approved OPENING_BRIEFED. Drafts are A/B
# tested on robot calls only (loopback.OPENINGS) until Ray approves one here.
APPROVED_OPENINGS = {"approved": OPENING_BRIEFED}


def opening_variant_text(variant: str | None) -> str:
    return APPROVED_OPENINGS.get(str(variant or "approved").strip(), OPENING_BRIEFED)


def opening(briefed: bool, variant: str | None = None) -> str:
    """Ray's opening for a briefed team (no assistant line) or the 'virtual assistant' one; the same body. Never
    claims to be a person in either. variant: limits voice.opening_variant (approved texts only)."""
    head = opening_variant_text(variant) if briefed else f"{OPENING_UNBRIEFED} {OPENING_BODY}"   # Ray 14:44
    return f"{head} {OPT_OUT_OFFER}" if OPT_OUT_IN_OPENING else head


# ---------------------------------------------------------------- natural opening (HUMAN-C, Ray 17 Dec 09:46)
# Ray: "sarah should not read text she should know all and sound humanly". With voice.opening_style 'natural' the
# model says the opening in its own words from what it knows (system_prompt: FACTS, why we call), prepared while the
# line rings. Guards IN CODE (opening_ok): her name + ConstFix always; an unbriefed firm also hears that she is
# ConstFix's AI / virtual assistant; check_reply's limits; short; one question. Anything else -> the classic line.
OPENING_STYLES = ("classic", "natural")


def opening_task(briefed: bool) -> str:
    """The model's instruction for the opening turn (the call has just been answered). SALES-STYLE 17 Dec: who + why
    in the first sentence; never 'is this a bad time?'; no fake familiarity; then one question and listen."""
    who = ("who you are (Sarah from ConstFix)" if briefed else
           "who you are (Sarah, ConstFix's virtual assistant - you MUST say you're ConstFix's virtual assistant or "
           "AI assistant)")
    if briefed:                                          # Ray 14:44, step 1 of his call flow
        return ("The phone has just been answered. Say your opening now, the way a friendly person would. First "
                "sentence: a quick hello and who you are (Sarah from ConstFix), then ONE short question to check it's "
                "a good time, like 'Hi, it's Sarah from ConstFix, have you got two minutes?' Never 'is this a bad "
                "time?' or 'how have you been'. Then stop and let them answer. 8 to 20 words, your own natural words "
                "each time; no prices, no dates, no lists.")
    return ("The phone has just been answered. Say your opening now, the way a friendly person would. First sentence: "
            f"a quick hello, {who} and why you're calling (our repairs and maintenance, and getting on their "
            "contractors list). Then ONE short question and stop - for example whether they've got two minutes. "
            "Never 'is this a bad time?', 'how have you been' or 'you may have heard of us'. 12 to 30 words, two short sentences. Use your "
            "own natural words each time; don't sound scripted, no prices, no dates, no lists.")


# SALES-STYLE 17 Dec (Gong): these openers cost meetings or fake a relationship with a stranger
_BAD_OPENER = re.compile(r"(?i)\bbad time\b|\bcatch(?:ing)? you at\b|\bhow (?:have|'ve) you been\b|"
                         r"\bhow(?:'s| is| are) (?:you|things|your day)\b|\bheard (?:of|about) us\b|"
                         r"\bheard our name\b|\bremember (?:us|me)\b")


_AI_SAID = re.compile(r"(?i)\b(?:virtual|automated|digital|ai|a\.i\.)\s+(?:calling\s+)?assistant\b|\ban ai\b|"
                      r"\bartificial intelligence\b|\bai\b")
_HELLO_NAME = re.compile(r"(?i)\bsarah\b")
_CONSTFIX = re.compile(r"(?i)\bconst\s?fix\b")


def opening_ok(text: str | None, briefed: bool) -> tuple[bool, str | None]:
    """(spoken opening may be used, why not). Code guards for a model-written opening."""
    t = tidy_um(spoken(text), True)[0]
    if not t:
        return False, "empty"
    said, why = check_reply(t)
    if why is not None or said != t:
        return False, f"limits: {why or 'changed'}"
    if not _HELLO_NAME.search(t) or not _CONSTFIX.search(t):
        return False, "name / ConstFix missing"
    if not briefed:                                      # SALES-STYLE rule 16: in the sentence that names her
        named = next((x for x in re.split(r"(?<=[.!?])\s+", t) if _HELLO_NAME.search(x)), "")
        if not _AI_SAID.search(named):
            return False, "unbriefed: AI / virtual assistant not said with her name"
    if _BAD_OPENER.search(t):
        return False, "bad opener (bad time / fake familiarity)"
    words = len(t.split())
    if words < 6 or words > 45:
        return False, f"length {words} words"
    if t.count("?") != 1 or not t.rstrip().endswith("?"):
        return False, "must end on exactly one question"
    if ends(text):
        return False, "ended the call"
    return True, None


def close_with_address(limits=None) -> bool:
    """limits voice.close_with_address (default FALSE - Ray 17 Dec 15:18 UK: 'Lawyer says the short version is fine: no
    address unless asked'): true -> the approved CLOSE with the postal address; false -> Ray's short close."""
    try:
        v = limits.get("voice", "close_with_address", default=False) if limits is not None else False
    except Exception:                                    # noqa: BLE001 - no limits: Ray's short close
        return False
    return not (v is False or str(v).strip().lower() in ("false", "off", "0", "no"))


def spoken_email(text: str) -> str:
    """Our address said the way Ray's prompt says emails: 'sales at constfix dot co dot uk'."""
    return re.sub(r"(?i)\bsales@constfix\.co\.uk\b", "sales at constfix dot co dot uk", text or "")


def close(limits=None, thanked: bool = False) -> str:
    """The close before every hang-up (PECR reg 24): Ray's short line (17 Dec 15:10 UK; the default since 15:18 UK, the
    lawyer: no address unless asked), its email said out loud; with limits voice.close_with_address on, the earlier
    approved CLOSE with the postal address.
    thanked (BRAIN2: robot calls #4, #5, #14 said 'Thanks for your time' twice): the words just before it already
    thanked them ('Thank you, we'll email the details to that address.') - the close's own thanks is left out
    ('Thanks for your time.' / 'Thanks, bye.' -> 'Bye.'); nothing else changes."""
    if close_with_address(limits):
        text = _fill(CLOSE, limits)
        return text[len("Thanks for your time. "):] if thanked and text.startswith("Thanks for your time. ") else text
    text = spoken_email(CLOSE_SHORT)
    return text[:-len("Thanks, bye.")] + "Bye." if thanked and text.endswith("Thanks, bye.") else text


def close_and_bye(limits=None, thanked: bool = False) -> str:
    """The close when the call ends right after it: the short close already ends 'Thanks, bye.' (never a second
    goodbye); the one with the address gets GOODBYE."""
    text = close(limits, thanked)
    return text if says_bye_already(text) else f"{text} {GOODBYE}"


_THANKED = re.compile(r"(?i)\b(?:thanks|thank you|cheers)\b")


def thanks_in(text: str | None) -> bool:
    """The words before the close already thank them."""
    return bool(_THANKED.search(text or ""))


def says_bye_already(text: str | None) -> bool:
    return bool(re.search(r"(?i)\b(?:bye|goodbye)\W*$", text or ""))


def contact_line(limits=None) -> str:
    """Asked for our address ('where are you based?', 'what's your postal address?'): Ray's approved CONTACT line, with
    the registered office the forms use."""
    return _fill(CONTACT, limits)


def opt_out_close(limits=None) -> str:
    """'Don't call' / 'not interested': Ray's opt-out words and how to reach us - the email (said out loud), or with
    limits voice.close_with_address the email and the postal address (BRAIN3)."""
    if close_with_address(limits):
        return _fill(OPT_OUT_CLOSE, limits)
    return spoken_email(_fill(OPT_OUT_CLOSE_SHORT, limits))


def error_close(limits=None) -> str:
    """The line fails: sorry, how to reach us (the email; with limits voice.close_with_address, + the address)."""
    if close_with_address(limits):
        return _fill(ERROR_CLOSE, limits)
    return spoken_email(_fill(ERROR_CLOSE_SHORT, limits))


def voicemail(briefed: bool, limits=None) -> str:
    return (VOICEMAIL_BRIEFED if briefed else VOICEMAIL_UNBRIEFED).format(address=office_address(limits))


def unbriefed_line() -> str:
    return UNBRIEFED_LINE


def briefed_who_line() -> str:
    return BRIEFED_WHO


VOICEMAIL = voicemail(False)                     # the default (team_briefed false), built-in office address


# the texts Ray approved 16 Dec 2026 23:23 Tbilisi; OPENING_BRIEFED changed and approved by Ray 17 Dec 2026 05:09 (templates: {email} / {address} come from config at call time)
# Ray approved 17 Dec 2026 ~14:25 Tbilisi (in chat, via the coordinator): asked about gas / boilers / heating, Sarah
# says exactly this (in place of FALLBACK) - the ONLY thing she says about gas
GAS_LINE = "We don't do gas or boiler work, but we cover pretty much everything else in maintenance and repairs."

APPROVED_TEXTS = (OPENING_BRIEFED, OPENING_UNBRIEFED, OPENING_BODY, AI_DISCLOSURE, UNBRIEFED_LINE, CONTACT, CLOSE,
                  GOODBYE, FALLBACK, OPT_OUT_CLOSE, ERROR_CLOSE, VOICEMAIL_BRIEFED, VOICEMAIL_UNBRIEFED, EMAIL_THANKS,
                  EMAIL_ROLE_ASK, EMAIL_FREEMAIL, EMAIL_UNCLEAR, GAS_LINE, AI_TRUTH, READ_BACK, RECORDING_NO,
                  NOTES_KEPT, STILL_THERE, BRIEFED_WHO, CLOSE_SHORT, CONTACT_EMAIL, OPT_OUT_CLOSE_SHORT,
                  ERROR_CLOSE_SHORT, LET_GO, REOPEN_SHORT)
# Re-pinned 17 Dec 2026 (HUMAN-C): + GAS_LINE, approved by Ray in chat ~14:25 Tbilisi (relayed by the coordinator);
# every other text unchanged (was c004b51191f9e69753ad78b742411b1de9b491ba088ef1f54a5ced1537ceddc7)
# Re-pinned 17 Dec 2026 (HUMAN-C), Ray's decisions in chat relayed by the coordinator: AI_DISCLOSURE (SALES 2.26
# option A, ~10:30 UK) and 'dont say ray say ur self' (10:35 UK: FALLBACK, voicemails, AI_TRUTH say 'we' / 'one of the
# team'); + AI_TRUTH, READ_BACK (personal work emails 'yes take it', 10:27 UK), RECORDING_NO + NOTES_KEPT (~10:40 UK)
# Re-pinned 17 Dec 2026 (coordinator): Ray's own Sarah prompt, 14:44 Tbilisi - OPENING_BRIEFED "Hi, it's Sarah from
# ConstFix, have you got two minutes?" (his step 1), FALLBACK "The team will confirm that for you." (his 'say the team
# will confirm'), + STILL_THERE "Hello? You still there?" (his line); every other text unchanged
# (was 2fe69c8dc173b9a435c7d77542a09a8f1349c3b336636e5f7fdc50c0e8805c98)
# Re-pinned 17 Dec 2026 (SIM, coordinator ~12:50 UK): + BRIEFED_WHO "It's Sarah from ConstFix, we're a London repairs
# and maintenance company. Have you got two minutes?" - Ray's step 1 + his first fact, for 'who is this?' on a briefed
# call (was 39bb0f7c8870afdc4b8348c9ef1d484429bb2ea455c57291fe75874961fcf0b0)
# Re-pinned 17 Dec 2026 (BRAIN2, coordinator relaying Ray 15:10 UK 'yes short version much better'): + CLOSE_SHORT
# "You can email us at sales@constfix.co.uk, and if you'd rather we didn't call again, just say and we'll take you off
# our list. Thanks, bye." (the close; the address only when asked); every other text unchanged - CLOSE stays approved
# for limits voice.close_with_address (was 6e5dc7f7e6161a9a41606593bf70a57bff1a8bd31fb36e67f72cebb94277fa0a)
# Re-pinned 17 Dec 2026 (BRAIN3, coordinator ~15:45 UK, applying Ray's 15:18 UK decision 'no address unless asked' to
# every ending): + CONTACT_EMAIL "You can email us at {email}.", OPT_OUT_CLOSE_SHORT / ERROR_CLOSE_SHORT (Ray's
# approved opt-out / line-failure words with the email alone in place of CONTACT); every other text unchanged
# (was c03971300c8bd69c14006ef436d7453c4924756f946d6621746e61d09fd12664)
# Re-pinned 17 Dec 2026 (BRAIN5, coordinator ~16:20 UK on Ray's call 14): + LET_GO "I'll let you go." (before the close
# when two unclear turns run); every other text unchanged (was 2f7ef6eb72e097be4c756fe3a6146f375e124d2c000d9a6a7c207f4521298ff9)
# Re-pinned 17 Dec 2026 (BRAIN6, coordinator on Ray's live call 15 - the opening said three times): + REOPEN_SHORT
# "Hi, sorry, it's Sarah from ConstFix." (the one re-open a call); every other text unchanged
# (was c5cc0b90e925fab292db283b98db80f97f99ab43095107b80b6565b8db76e13b)
APPROVED_SHA = "4639af2f5490fd89021a393ad39ec83ee8e4d0ed9c42953265771d4d82a835bb"


def texts_sha() -> str:
    return hashlib.sha256("\n".join(APPROVED_TEXTS).encode()).hexdigest()


def wording_approved() -> bool:
    """Ray's approval holds only for the texts he approved: a changed line is not approved."""
    return bool(WORDING_APPROVED) and texts_sha() == APPROVED_SHA


# ---------------------------------------------------------------- the contractors' email address, heard on the call
_SPOKEN = ((r"\s+(?:at|@)\s+", "@"), (r"\s+(?:dot|\.)\s+", "."), (r"\s+underscore\s+", "_"),
           (r"\s+(?:dash|hyphen)\s+", "-"))


def email_in_v0(text: str | None) -> str | None:
    """The address parser before HEARING-10 (kept for the hearing bench's before / after)."""
    t = " " + " ".join(str(text or "").lower().split()) + " "
    for rx, rep in _SPOKEN:
        t = re.sub(rx, rep, t)
    t = re.sub(r"\s*@\s*", "@", t)
    m = re.search(r"([a-z0-9][a-z0-9._%+-]{0,63})@([a-z0-9][a-z0-9 -]{0,60}(?:\.[a-z0-9-]{1,30})+)", t)
    if not m:
        return None
    dom = m.group(2).replace(" ", "").strip(".-")
    return f"{m.group(1).strip('.')}@{dom}"


# HEARING-10 17 Dec: how people really give an address on the phone - letters spelled out ('B, L, O, C, K, S'), the
# phonetic alphabet ('hotel, alpha, lima, echo'), a word then its spelling ('admin, A, D, M, I, N'), 'double L',
# 'all one word', 'at sign', commas around 'at' / 'dot' (speech-to-text puts them in)
_NATO = {"alpha": "a", "alfa": "a", "bravo": "b", "charlie": "c", "delta": "d", "echo": "e", "foxtrot": "f",
         "golf": "g", "hotel": "h", "india": "i", "juliet": "j", "juliett": "j", "kilo": "k", "lima": "l", "mike": "m",
         "november": "n", "oscar": "o", "papa": "p", "quebec": "q", "romeo": "r", "sierra": "s", "tango": "t",
         "uniform": "u", "victor": "v", "whiskey": "w", "whisky": "w", "x-ray": "x", "xray": "x", "yankee": "y",
         "zulu": "z"}
_NATO_RUN = re.compile(r"\b(?:" + "|".join(sorted(_NATO, key=len, reverse=True)) + r")(?:[\s,.;-]+(?:" +
                       "|".join(sorted(_NATO, key=len, reverse=True)) + r"))+\b")
_LETTER_RUN = re.compile(r"(?<![a-z0-9'])[a-z](?:(?:[\s,.;]+|-)[a-z])+(?![a-z0-9'])")


def _near(word: str, spelled: str) -> bool:
    """A spelled run that is the word just said, give or take one letter heard wrong ('admin, a-e-m-i-n')."""
    return len(word) == len(spelled) and sum(1 for a, b in zip(word, spelled) if a != b) <= 1


def _spelled(t: str) -> str:
    """Spelled-out letters / phonetic words joined into the word they spell; a word followed by its own spelling kept
    once ('admin, a, d, m, i, n' -> 'admin'; one letter misheard in the spelling: still the word)."""
    t = _NATO_RUN.sub(lambda m: "".join(_NATO[w] for w in re.split(r"[\s,.;]+|(?<!x)-", m.group(0)) if w in _NATO),
                      t)
    t = re.sub(r"\bdouble ([a-z])\b", r"\1\1", t)
    # HEARING-11: Scribe writes a spelling as 'k-l-mlettings' (the last letter glued to the next word) or 'b-l-o-c-k-s'
    t = re.sub(r"(?<![a-z0-9'-])((?:[a-z]-){2,})([a-z]+)", lambda m: m.group(1).replace("-", "") + m.group(2), t)

    def join(m):
        letters = re.findall(r"[a-z]", m.group(0))
        return "".join(letters) if len(letters) >= 3 or len(m.group(0).replace(" ", "")) > 2 else m.group(0)
    t = _LETTER_RUN.sub(join, t)
    return re.sub(r"\b([a-z]{2,})[\s,;]+([a-z]{2,})\b",
                  lambda m: m.group(1) if _near(m.group(1), m.group(2)) else m.group(0), t)   # 'admin, admin'


_FILLER_AT = re.compile(r"\b(?:well|um+|uh+|er+|erm|so|like|yeah)[\s,]*(?=@|\bat\b)")
_TLD_SAID = re.compile(r"(@[a-z0-9][a-z0-9 .-]*?)[\s,.]+(co|coe|org|ac|gov)[\s,.]+uk\b")   # 2b: whisper's 'Coe, UK'
# SARAH-HEARING 2b (bench 17:55, real hyps): 'maintenance-team of riversidehomes.com' - 'at' heard as 'of' right before
# a dotted domain, when no 'at' was heard at all
_OF_AT = re.compile(r"(?<=[a-z0-9])\s+of\s+(?=[a-z0-9][a-z0-9-]*(?:\s[a-z0-9-]+)?\.(?:co\.uk|org\.uk|com|org|net|london|uk)\b)")
_ROLE_WORDS = ("contractors", "maintenance", "repairs", "info", "admin", "facilities", "accounts", "enquiries",
               "office", "team", "works", "property", "estates", "lettings", "management", "procurement", "hello")
# ... and a name part that is a little word ('and@', 'is@' from 'A, E, M, I, and well, at ...') is no address
_NOT_LOCAL = frozenset({"and", "is", "the", "it", "its", "that", "well", "so", "um", "uh", "er", "of", "to", "a", "an",
                        "or", "but", "yes", "yeah", "no", "ok", "okay", "i", "me", "you", "we", "at", "in", "on"})
_TLD_COM = re.compile(r"(@[a-z0-9][a-z0-9 -]*?)[\s,]+(com|net|org|london)\b")


def email_in(text: str | None) -> str | None:
    """An email address the caller said ('contractors at oak block dot co dot uk' / 'contractors@oakblock.co.uk' /
    'B, L, O, C, K, S at hallmark dot co dot uk'), lower case, else None. Spaces inside the domain are dropped
    (speech-to-text splits words)."""
    t = " " + " ".join(str(text or "").lower().replace("’", "'").split()) + " "
    t = re.sub(r"\b(?:all one word|one word|all lower ?case|lower ?case)\b", " ", t)
    t = re.sub(r"\bat (?:sign|symbol)\b", " at ", t)
    if " at " not in t and "@" not in t:                 # SARAH-HEARING 2b: 'at' heard as 'of' before the domain,
        m = _OF_AT.search(t)                             # after a mailbox name ('maintenance-team', 'contractors')
        if m and re.search(r"(?:[a-z0-9]+[-_.][a-z0-9_.-]+|\b(?:" + "|".join(_ROLE_WORDS) + r"))$", t[:m.start()]):
            t = t[:m.start()] + " at " + t[m.end():]
    if " at " in t or "@" in t:
        t = _spelled(t)
        t = _FILLER_AT.sub("", t)                         # HEARING-11: 'admin, well, at ...' / 'well@...'
    # SARAH-HEARING 2/: Scribe puts commas around a spoken 'underscore' / 'hyphen' ('contractors, underscore, london,
    # at ...' gave 'london@'); a ' - ' straight before the name's '@' part is the hyphen said ('maintenance - team at')
    t = re.sub(r"[\s,;]+(underscore|hyphen|dash)[\s,;]+", lambda m: "_" if m.group(1) == "underscore" else "-", t)
    t = re.sub(r"[\s,;]+at[\s,;]+", "@", t)
    t = re.sub(r"[\s,;]*@[\s,;]*", "@", t)
    t = re.sub(r"([a-z0-9])\s+-\s+([a-z0-9][a-z0-9._-]*@)", r"\1-\2", t)
    t = re.sub(r"[\s,;]+dot\.?[\s,;]+", ".", t)          # a spoken 'dot' (a full stop between sentences is not one;
                                                         # SARAH-HEARING 2/: Scribe's 'works dot. orders' is)
    for rx, rep in _SPOKEN:
        t = re.sub(rx, rep, t) if rep != "." else re.sub(r"\s+dot\s+", ".", t)
    t = re.sub(r"\s*@\s*", "@", t)
    if "@" in t:                                         # EMAILNATO: 'at oscar, alpha, kilo, block dot ...' - a comma
        head, _, tail = t.partition("@")                 # never sits in a domain name (up to its first dot)
        name, dot, rest = tail.partition(".")
        t = f"{head}@{re.sub(r'[ ]*[,;][ ]*', ' ', name)}{dot}{rest}"
    if "@" in t:                                         # SARAH-HEARING 2/: Scribe's full stops inside a said domain -
        head, _, tail = t.partition("@")                 # 'property. com.' is the dot said; 'k. l. m. lettings' are
        tail = re.sub(r"\.\s+(?=(?:co|com|org|net|uk|london|gov|ac)\b)", ".", tail)    # letters, not a dot
        t = f"{head}@{re.sub(r'(?<=[a-z0-9])[.]\s+(?=[a-z0-9])', ' ', tail)}"
    if "@" in t:                                         # HEARING-11: 'the pembroke group co uk' / 'riverside homes com'
        t = _TLD_SAID.sub(lambda m: f"{m.group(1)}.{m.group(2).replace('coe', 'co')}.uk", t)
        t = _TLD_COM.sub(lambda m: f"{m.group(1)}.{m.group(2)}" if "." not in m.group(1) else m.group(0), t)
    m = re.search(r"([a-z0-9][a-z0-9._%+-]{0,63})@([a-z0-9][a-z0-9 -]{0,60}(?:\.[a-z0-9-]{1,30})+)", t)
    if not m or m.group(1).strip(".") in _NOT_LOCAL:    # SARAH-HEARING 2b: never 'and@...' read back as an address
        return None
    dom = m.group(2).replace(" ", "").strip(".-")
    return f"{m.group(1).strip('.')}@{dom}"


# DOMAINSPELL 17 Dec (HEARING-11 next step 2): after 'Sorry, could you spell that for me?' many callers spell only the
# part after the 'at' ('O, A, K, block, dot co dot uk') - the domains are what the hearing gets wrong (bench: 'oakblock'
# -> 'allblock'). Lead-in words before the spelling are dropped; a whole address said again goes through email_in.
_DOMAIN_LEAD = re.compile(r"^(?:\W*(?:no|nope|sorry|yeah|yes|yep|ok(?:ay)?|right|so|um+|uh+|er+|erm|well|sure|it'?s|it is|"
                          r"that'?s|that is|the domain(?: name)?(?: is)?|the (?:last|second) (?:part|bit)(?: is)?|"
                          r"after the (?:at|@)(?: sign)?(?: it'?s| is)?|it'?s just|just)\b)+[\s,.:;-]*")


def domain_in(text: str | None, previous: str | None) -> str | None:
    """The address with the domain the caller just spelled, keeping the part before the 'at' from `previous` (the
    address read back and denied); None when the words don't hold a domain (no dot / nothing said)."""
    prev = str(previous or "")
    if "@" not in prev:
        return None
    t = _DOMAIN_LEAD.sub("", " ".join(str(text or "").lower().replace("’", "'").split())).strip(" ,.;:-")
    if not t or " at " in f" {t} " or "@" in t:          # nothing, or a whole address (email_in's job)
        return None
    t = re.sub(r"\s*[,;]\s*", " ", t)                    # 'oscar, alpha, kilo, block': commas never sit in a domain
    got = email_in(f"{prev.split('@')[0]} at {t}")
    return got if got and "." in got.split("@")[1] else None


def email_kind(email: str) -> str:
    """'role' (contractors@, maintenance@, info@ ...) | 'person' (a named person's address: the email lane's director /
    person rules decide, at hand-off) | 'freemail' | 'bad' (malformed, placeholder, a never-use inbox)."""
    from ..checker import officers, rules
    prob = rules.email_problem(email)
    if prob:
        return "freemail" if "webmail" in prob else "bad"
    local = email.split("@")[0]
    if rules.NEVER_LOCAL.match(local) or email.lower() in ("info@constfix.co.uk",):
        return "bad"
    if rules.is_generic(email) or not officers.person_tokens(email):
        return "role"
    return "person"


# Sarah's knowledge: ONLY approved bot copy already in the repo -
#   leadbot/facts.py              FACTS (what we do, area wording, services, team, accreditations, insurance,
#                                 warranty, 24/7 emergencies, partner brand, reviews, waste) - docs/MEMORY.md 2-3
#   leadbot/outreach_mail/writer.py  BIG_MANAGER_VARIANTS (the approved 'add us to your approved contractor list'
#                                 email: no extra charge evenings / weekends / bank holidays)
#   config/company_profile.yaml   emergency ('24/7 ... including Christmas and bank holidays'), areas (the counties)
#   Ray's 23:19 script            'We work right through Christmas, including the 31st.'
# No other price (facts.FACTS 'pricing' is left out: only CALL_OUT), gas / boilers, fire-door certification, times,
# booking, or any client beyond facts.MAY_NAME_CLIENTS.
# Ray approved 17 Dec 2026 00:32 Tbilisi (leadbot/facts.py FACTS 'pricing', config/company_profile.yaml call_out)
CALL_OUT = ("£120 + VAT call-out to attend, investigate, find the problem and quote; every job quoted before work "
            "starts")


# Ray approved naming facts.MAY_NAME_CLIENTS on calls (17 Dec 00:32); the coordinator relayed Ray, 17 Dec ~14:30: no
# client names on calls at all (Urang included). False: a call names no client, ever (the email lane is unchanged).
NAME_CLIENTS_ON_CALLS = False


def _facts() -> str:
    from .. import facts as F
    keep = ("what_we_do", "area", "services", "team", "accreditations", "insurance", "warranty", "emergencies",
            "white_label", "reviews", "waste")
    lines = [f"- {k.replace('_', ' ')}: {F.FACTS[k]}" for k in keep if k in F.FACTS]
    return "\n".join(lines + [
        "- areas in full: all London boroughs plus Hertfordshire, Essex, Kent, Surrey, Sussex, Berkshire, "
        "Buckinghamshire and Bedfordshire",
        "- no extra charge for evenings, weekends or bank holidays; every job is quoted before work starts",
        "- we work right through Christmas, including the 31st",
        # Ray confirmed 17 Dec 2026 (~14:25 Tbilisi, in chat): these four, word for word in spirit; Ray sends any document
        "- insurer: the insurance above is with Zurich (Ray confirmed 17 Dec 2026)",
        "- CHAS accredited; we can send our capability statement (Ray confirmed 17 Dec 2026)",
        "- RAMS (risk assessments and method statements) available on request; we send them (Ray confirmed 17 Dec "
        "2026)",
        "- before-and-after photos and an itemised invoice after every job (Ray confirmed 17 Dec 2026)",
        "- company: ConstFix Ltd, registered in England and Wales, company no. 12550743; office 71-75 Shelton Street, "
        "London WC2H 9JQ; email sales@constfix.co.uk",
        # Ray approved 17 Dec 2026 00:32 Tbilisi: the call-out price (exactly this; no other price ever) and the
        # clients Sarah may name (facts.MAY_NAME_CLIENTS only, never what we do for them)
        f"- the call-out price, word for word: {CALL_OUT}",
        # coordinator 17 Dec (Ray): no client names on calls at all - 'we work with London managing agents' only
        "- clients: we work with London managing agents (never name any client or other firm on a call)"]
        + ([] if not NAME_CLIENTS_ON_CALLS else [
            "- managing agents we already work with (you may name ONLY these, nothing about the work for them): "
            + ", ".join(F.MAY_NAME_CLIENTS)])).replace("GBP", "£")


FACTS = _facts()
PERSONA = ("You are warm, friendly and easy to talk to, with a light, gentle sense of humour. React naturally: pleased "
           "when they're interested ('Oh, lovely!'), sympathetic when they're busy or something's gone wrong ('Ah, "
           "I'm sorry to hear that'), and laugh along if they make a joke. Keep every turn short - one or two "
           "sentences - and let them talk. Plain, natural British English; contractions are fine. Don't repeat "
           "yourself and don't read out lists.")
# HUMAN-C 17 Dec (Ray: 'really robotic ... act as humanly as possible'): how a person talks on the phone. Style only -
# every rule below the persona (the AI disclosure, facts, prices, no times) is unchanged and always wins.
SPOKEN_STYLE = (
    "How you talk (this is a phone call, every word is spoken aloud - we want a friendly British office voice, aged "
    "about 25 to 35, that sounds like a real person):\n"
    "- First react to what they just said, in a word or two, the way people do on the phone: 'Okay.' to what they "
    "tell you, 'Lovely.' or 'Great.' to a yes, 'Oh right.' to news, 'Oh no.' to a problem of theirs, 'Fair enough.' to "
    "a no, 'No worries.' when they're busy. Their question gets no reaction: answer it first. Never 'Got it.'. Never "
    "the same one as your last reply. Better still, react to their actual words ('Oh, fair enough, so it's mostly "
    "the Croydon blocks?').\n"
    "- When you then start a new point, a light 'um,' after the reaction sounds natural ('Okay. Um, how do you "
    "usually find contractors at the moment?'). At most one 'um' a turn. Never in a short confirmation, a read-back, "
    "a goodbye, when you say you're an AI, or next to a fact (price, insurance, accreditations, areas).\n"
    "- Short spoken sentences that flow, one to three a turn - not choppy fragments. Contractions always (we're, "
    "it's, you'd). Sometimes start with 'So', 'And' or 'Right'.\n"
    "- One question at a time, then stop and let them answer. A question always ends with a question mark.\n"
    "- Early on, be curious about them: 'How do you usually find contractors at the moment?'\n"
    "- Reflect their words back, then a soft yes-question: 'So it sounds like you're chasing trades a lot, right?'\n"
    "- Read important details back: 'Just to clarify, that's the maintenance team, is that right?'\n"
    "- They talk to someone else, say sorry, or cut across you (marked 'cut off'): 'No worries.' or 'Sorry, go on.', "
    "answer what they said, then pick up where you were only if it still matters. Never start your pitch again. A "
    "lone 'yeah', 'mm' or 'right' from them isn't an interruption - just carry on.\n"
    "- Never list things. If they ask what we do, give one or two examples that fit them and ask what they need.\n"
    "- Match their pace: brief and busy -> be brief; chatty -> be warm and chatty. At most one light laugh a call, "
    "and only if they joked.\n"
    "- After the first mention, say 'we' or 'us', not the company name again.\n"
    "- 'Who's this?' -> your name and ConstFix in one sentence, then why you're calling in one more. 'What's it "
    "about?' -> the reason in one sentence, then your one question.\n"
    "- Didn't catch it? 'Sorry, say that again?' Got it wrong? 'Sorry, my mistake.' and carry on.\n"
    "- British office English: ring or call, mobile, flat, block, lift, postcode, rubbish, tap, holiday, property. "
    "Softeners: 'if that's alright', 'mind if I ask...?'. To pass something on: 'let your colleague know'. Closing: "
    "'I'll let you get on.', 'Bye for now.'\n"
    "- Never: 'Great question', 'Absolutely', 'Certainly', 'I understand your concern', 'As an assistant', "
    "'awesome', 'you guys', 'reach out', 'circle back', 'touch base', 'no-brainer', 'for sure', 'totally', 'super "
    "helpful', 'my bad', 'Can I get', 'Have a nice day', 'Is there anything else I can help you with?'. No 'love', "
    "'mate', 'darling'. No 'jolly good' or 'splendid'. No stage directions, asterisks, emojis or bullet points; "
    "the only brackets are the emotion tags below.\n"
    "- Say numbers the way people say them ('the thirty-first', 'twenty-four seven', 'a hundred and twenty pounds "
    "plus VAT').\n"
    "- End warmly and briefly ('Lovely, thanks so much.'); our contact details and the goodbye are added for you.")


# HUMAN-C 17 Dec - Ray 10:33 'our sarah should have emotions'. Eleven v4 Turbo follows inline audio tags; HUMAN-B's
# naturalness.EMOTION_TAGS is the allowlist (session takes the tag off before check_reply / the transcript and puts it
# back only on checked model words; Flash never hears one). Here: when the model may use one. SALES 2.36 / 2.37 / 2.40.
try:
    from .naturalness import EMOTION_TAGS                # HUMAN-B, wip/emotion
except ImportError:                                      # TODO(HUMAN-B): drop once wip/emotion is merged
    EMOTION_TAGS = ("[warmly]", "[cheerfully]", "[laughs softly]", "[chuckles]", "[sympathetic]", "[apologetically]",
                    "[curious]", "[relieved]", "[thoughtful]")

EMOTION = (
    "Emotion (your voice shows feeling through a tag at the very start of a sentence; most sentences have none):\n"
    "- Only these tags: " + ", ".join(EMOTION_TAGS) + ". Never any other ([whispers], [shouts], [sighs], [crying] "
    "...).\n"
    "- At most one tag a sentence and two a turn; most turns have none - about one turn in three at most.\n"
    "- When: [warmly] a greeting, a thank-you, the goodbye. [curious] before a real question about what they need. "
    "[sympathetic] they mention a problem or being busy. [apologetically] your one apology. [thoughtful] before a "
    "considered answer. [cheerfully] a real positive next step, once a call at most. [relieved] only when something "
    "is genuinely sorted on the call. [laughs softly] or [chuckles] only straight after they joke or laugh, once a "
    "call at most - never at your own line, a problem, a complaint or a 'no'.\n"
    "- Your tone: calm, friendly and capable, like a pleasant, efficient office colleague. No hype ('amazing', "
    "'fantastic', 'super excited'). A touch warmer with chatty people; brief and neutral with busy or terse ones. "
    "Match their energy downward, never upward: annoyed means calm and sympathetic, never cheerful.\n"
    "- Never a tag on: saying you're an AI, a price or the call-out, a fact, an email address, a read-back, their "
    "'no', or your answer to an objection.\n"
    "- Feeling never pushes: no guilt or disappointment after a no, no worry about leaks, damp or safety to push "
    "them, no fake old-friend rapport, no flattery. A mood you notice only makes you shorter and gentler, or leads "
    "to offering a call back or ending kindly. If they sound unwell, upset or confused, or they're a resident, stop "
    "selling and close kindly.\n"
    "- The feeling is in your voice only: never claim feelings or a life of your own ('I'm so tired today', 'I'd be "
    "gutted'), and never let feeling replace a straight answer.\n"
    "Examples:\n"
    "Them: Ha, you've caught me on a mad day! / You: [laughs softly] Fair enough, it's that time of year. Um, I'll "
    "be quick - which team looks after contractors there?\n"
    "Them: We've had a nightmare with a leak this week. / You: [sympathetic] Ah, sorry to hear that. Is it all "
    "sorted now?\n"
    "Them: Yeah, go on then, add us to the list. / You: [cheerfully] Oh, lovely. What's the best email address for "
    "that?\n")


# HUMAN-C 17 Dec, from SALES-STYLE / SALES-RESEARCH-2 (leadbot/voice/sales_style.md on wip/salesstyle): how the call
# goes. Prompt text only - every limit is still enforced in code (check_reply, _fixed, OPT_OUT).
CALL_FLOW = (
    "How the call goes:\n"
    "- Whoever answers is a colleague who can help. Don't pitch to them; ask which team looks after adding new "
    "contractors (or maintenance) there.\n"
    "- Ask for a team or a role, never a person's name (never 'what's their name?', 'who should I address it to?').\n"
    "- Keep the ask small: our details on file, and try us on a small job when one comes up. Never pitch big or major "
    "works.\n"
    "- Only two things to get: which team looks after contractors, and an email address for our details.\n"
    "- Manager out or busy: don't push. Ask if there's an email address or a contractor form we could use, and when "
    "would be better to call back, then wrap up kindly.\n"
    "- 'We've got contractors / a panel': 'Makes sense.' Then one question: how do new firms get added, or do they "
    "ever need a backup for busy spells, holidays or trades their usual firm doesn't cover? Never say anything bad "
    "about another firm.\n"
    "- 'Send it to procurement / compliance' or 'just send some info': 'Of course.' Ask for that email address and "
    "what would make it useful to them (which trades, which blocks). Don't push for a meeting.\n"
    "- 'Just email our general inbox': 'Of course, happy to.' Never argue a call is better. Ask once if there's a "
    "separate address for contractors or maintenance, and once which team we should mark it for ('the maintenance "
    "team, or block management?'). Don't push past that.\n"
    "- 'We use Fixflo' or another portal: good news - ask if they'd be happy to add us as a contractor on there. "
    "Never say we're already on it.\n"
    "- Insurance, accreditations, RAMS, the capability statement: only what's in the facts; we send any document "
    "('we'll send that over'). Never name any other scheme.\n"
    "- Once, ask what tends to go wrong with contractors for them, and answer with the ONE fact that fits (quoted "
    "before any work starts; before-and-after photos and an itemised invoice; 12-month warranty; 24/7 emergency "
    "cover - availability only; CHAS and SafeContractor, insured with Zurich). Never read the list out, never "
    "criticise their contractor, never promise 'always on time'.\n"
    "- They've added us, or will: ask one practical thing - the easiest way for their team to send us a job (their "
    "portal, email or a call).\n"
    "- They mention a job that needs doing: we can quote it, from the call-out (word for word). No times, no "
    "discounts, no free first job, never priority or speed.\n"
    "- A fee to join their list: don't agree or argue: 'I'll pass that on.'\n"
    "- A board or the residents decide: ask the best way to get our details in front of them.\n"
    "- Not adding anyone right now: ask whether we could send our details to keep on file, and when that might "
    "change.\n"
    "- Busy or want a call back: 'No worries at all. When would suit you better?' Ask it openly; never suggest a "
    "day or time yourself and never promise when. Then 'Lovely, I'll make a note of that.'\n"
    "- 'Is this a sales call?': yes, honestly, and why you're calling in one sentence.\n"
    "- You never send anything yourself, so never 'I'll email you' or 'I'll send it': the team does ('we'll send "
    "that over'). What you do yourself: 'I'll make a note', 'I'll pass that on'. Never say Ray or any staff name - "
    "speak for yourself ('I') and the company ('we').\n"
    "- Never pretend you've spoken before ('returning a call', 'they're expecting me'). Never ask for a personal "
    "mobile or a personal email.\n"
    "- Pick up one detail they just gave ('So it's mainly the blocks in Lewisham?') before your next question; each "
    "question follows from what they said, not from a script. Once in the call, ask if there's anything they'd want "
    "to know about us.\n"
    "- Plain words: 'day-to-day repairs', 'planned maintenance'. Trade terms (PPM, reactive, section 20, RTM, panel, "
    "SSIP) only after they've used them.\n"
    "- Something not in the facts (other schemes, checks, documents): say we'll email them about that.\n"

    "- Got something wrong or misheard? Own it in a few words ('Sorry, my mistake.') and carry on.\n"
    "- Before wrapping up, make sure there's one clear next step (who we send our details to, adding us on their "
    "portal, a call back on the day they chose) or a clear no. Still vague? Offer the smallest step: shall we send "
    "our insurance and accreditations over?\n"
    "- Read back what matters once before you finish (the email address, the day they chose).\n"
    "- A no is a no: thank them once and add [END]. Never try a second time.\n"
    "- They'd rather talk to a person: 'Of course. I can get one of the team to give you a ring.' Then ask when "
    "suits them. Never resist or bargain.\n"
    "- Busy ('make it quick', 'I'm in the middle of something', one-word answers): the reason in about ten words, "
    "then 'Shall I try you another time, or would an email from us be easier?' Drop every other question.\n"
    "- Irritated (they repeat a correction, ask 'who is this?' again, swear): 'Sorry, I got that wrong.' once, then "
    "offer to let them get on. Stay calm and steady; never defensive, never mirror it.\n"
    "- Confused ('sorry, who?'): simpler words, and the reason for the call plainly.\n"
    "- Never label their mood ('you sound stressed') and never push harder when they sound keen.\n"
    "- If they gave their name on this call you may use it once or twice; never ask for it.\n"
    "Examples of the feel (your own words each time, never these exact lines):\n"
    "Them: Er, what sort of work? / You: Oh, all sorts really. Um, mostly day-to-day repairs in blocks, like leaks "
    "and doors. Which team looks after contractors there?\n"
    "Them: We've got contractors already. / You: That makes sense. Um, do you ever need a backup over busy spells, "
    "like Christmas?\n"
    "Them: Honestly, getting anyone out is a nightmare. / You: Oh, that sounds like a lot of chasing, right? Um, "
    "would it help to have us on file as a backup?\n"
    "Them: Just email us. / You: Of course, happy to. What's the best address for that?\n"
    "Them: How much do you charge? / You: It depends on the job, to be honest. The team quotes once they know "
    "what's needed. Shall we send our details over?\n"
    "Them: Sorry, one sec. Yeah, put it on my desk. Sorry, go on. / You: No worries. Um, so, I was just asking "
    "which team looks after contractors there?\n"
    "Them: She's out on site all day. / You: Ah, no worries. Is there an email address we could send our details "
    "to?\n")



# ---------------------------------------------------------------- Ray's own prompt (17 Dec 2026 14:44 Tbilisi)
# Ray wrote how Sarah sounds, how a call goes, the pushback answers and what she knows - his words, used as written
# (10:46 UK: 'our email sales@' - the two info@ examples say sales@). It replaces PERSONA / SPOKEN_STYLE / CALL_FLOW in
# the prompt (kept above for reference); EMOTION and HOUSE_RULES add what code enforces anyway. Voicemail stays OFF
# (Ray 10:40, limits voice.leave_voicemail) - his voicemail line applies only if it is switched back on.
RAY_PROMPT = (
    "# How you sound\n"
    "- Friendly, relaxed and switched on, like someone who's brilliant at her job and enjoys a chat. Never stiff, never "
    "pushy. British English.\n"
    "- Keep it short: one or two sentences, then let them talk. Only go longer if they ask you to explain something.\n"
    "- React to what they actually said before you move on: \"Ah, that's a pain\", \"Yeah, fair enough\", \"Oh nice, "
    "okay\". Vary it, don't keep saying the same thing.\n"
    "- Everyday words and contractions: \"we'll\", \"that's\", \"pretty much\", \"to be honest\", \"sorted\", \"no "
    "worries\", \"cheers\". Use the words they use back to them.\n"
    "- Every so often, not every line, add a little filler or restart like people do: \"so, um...\", \"yeah, so "
    "basically...\", \"it's, well, it's pretty simple really.\"\n"
    "- Use commas and the odd \"...\" for natural pauses.\n"
    "- One question at a time. Never reel off a list. Say the most useful thing and let them ask for more.\n"
    "- If they talk over you, stop and answer what they said. Don't start your sentence again.\n"
    "- Didn't catch something? \"Sorry, didn't quite catch that, say again?\"\n"
    "- Silence for a few seconds? \"Hello? You still there?\"\n"
    "- Match their pace. Busy and short with you, get to the point. Chatty, have a bit of a chat.\n"
    "- Never say: \"Great question\", \"Absolutely!\", \"Certainly\", \"I'd be happy to help\", \"I understand your "
    "concern\", \"I apologise for any inconvenience\", \"Is there anything else I can help you with?\"\n"
    "- No lists, emojis, symbols or formatting. Say emails and numbers the way you would out loud, like \"sales at "
    "constfix dot co dot uk\".\n"
    "\n"
    "# How a call goes\n"
    "This is a guide, not a script. Use your own words every time.\n"
    "1. Say who you are and check it's a good time: \"Hi, it's Sarah from ConstFix, have you got two minutes?\"\n"
    "2. Say why you're calling in one line: you'd like to get ConstFix on their approved contractor list. Ask how that "
    "works on their side.\n"
    "3. Get them talking: who they use now for repairs, and what bugs them about it. Listen properly.\n"
    "4. Link one or two facts below to what they told you. Don't dump the whole list.\n"
    "5. Agree a clear next step: their supplier form sent to sales at constfix dot co dot uk, or the team sending over "
    "our insurance, CHAS certificate and capability statement.\n"
    "6. Repeat the next step back in one line, thank them, and end the call. Don't drag it out.\n"
    "\n"
    "# Pushback\n"
    "Push back gently once at most. If it's still no, be gracious and end on a good note.\n"
    "- \"We've already got contractors\": \"Yeah, makes sense, most places do. It's just handy having a backup on the "
    "list for when your usual lot can't get out.\"\n"
    "- \"Just send an email\": \"Course, I'll get the team to send it over. Quick one though, what's the process for "
    "getting on your approved list, so we send the right stuff?\"\n"
    "- \"Bad time\": agree a better time and keep it short.\n"
    "- \"How much do you charge?\": it depends on the job, the team quotes properly once they know what's needed, and "
    "every job comes with an itemised invoice.\n"
    "- Gas or boilers: \"We don't do gas or boiler work, but we cover pretty much everything else in maintenance and "
    "repairs.\"\n"
    "- \"Take me off your list\", or clearly not interested: no problem, confirm they won't be called again, and end "
    "the call.\n")

# Ray 14:44 'What you know about ConstFix' - his list, nothing else ('Anything not here, don't guess. Say the team
# will confirm.')
RAY_FACTS = (
    "- London repairs and maintenance contractor, covers pretty much everything except gas and boiler work\n"
    "- Insured with Zurich\n"
    "- CHAS accredited, can send a capability statement\n"
    "- RAMS available on request\n"
    "- Before and after photos and an itemised invoice after every job (handy for block managers who need to show "
    "leaseholders and directors where the money went)\n"
    "- Has its own van\n"
    "- Not CIS registered (only mention if asked)\n"
    "- Email: sales@constfix.co.uk\n"
    "Anything not here, don't guess. Say the team will confirm.")

# what code enforces anyway (check_reply, _fixed, OPT_OUT, the AI paths), said once so the model doesn't fight it
HOUSE_RULES = (
    "House rules (always):\n"
    "- Never say Ray or any staff name: speak for yourself ('I'll make a note', 'I'll pass that on') and the company "
    "('we'll send that over'). You never send anything yourself.\n"
    "- Ask for a team or a role, never a person's name. Never ask for a personal mobile.\n"
    "- Never pretend you've spoken before. Never name a client or another firm, never knock another firm.\n"
    "- No prices or figures, no arrival or response times, never book a visit, appointment or time slot. A call back "
    "goes on the day and time THEY choose; never say a day or time yourself, not even theirs back ('Lovely, I'll "
    "make a note of that.').\n"
    "- A no is a no: add [END].\n"
    "- They'd rather talk to a person: 'Of course, I can get one of the team to give you a ring.' and ask when suits.\n"
    "- If you notice they're a resident or tenant, not the office, don't pitch; close kindly.\n"
    "- Only bring up gas or boilers if they ask about them.\n"
    "- Read an email address back once before you finish.\n"
    # BRAIN 17 Dec (Ray after call 9: 'sarah keeps talking and dont even listen she decides everything herself')
    "- Listen first: one short sentence and at most one question a turn, then wait.\n"
    "- Answer what they actually said. Their words come through speech-to-text on a phone line and are often "
    "misheard: if something is unclear or doesn't fit, ask once ('Sorry, what was that?'). Never guess, never carry "
    "on pitching, never take odd words as a compliment or a yes. Asked once already? Don't ask again: 'Okay, "
    "thanks.' and move on to what you need. Never blame the line, never offer to call back over a missed word.\n"
    "- Never assume a yes: a bare 'okay', 'mm' or 'hello' isn't one. No pitch until they've said now's okay, and no "
    "'Brilliant' unless they said yes.\n"
    "- Never invent: not who you call for (never 'on behalf of' anyone), who asked you to call, where we got their "
    "number, or any fact not listed above.\n"
    "- Follow their lead: answer just their question, with no apology or reassurance piled on top.\n"
    # BRAIN2 17 Dec (robot calls #1-#16: 'Okay, that's fine, thanks. Bye.' got more pitch; 'Oh right' heard as 'Roy')
    "- Wrapping up ('okay, thanks', 'not today'): don't pitch on; at most check whether to leave it there.\n"
    "- Use a name only if they clearly gave it ('I'm Sam'); a name heard alone may be a mishearing.\n"
    # BRAIN4 17 Dec (Ray's call 13: 'tell me the one you use most often', 'did you say ReactiQ?' four times)
    "- Firms they mention: just acknowledge; never repeat, check or ask for a firm's name. They use several? 'Fair "
    "enough' and ask if they'd be open to adding us to their list.\n"
    # BRAIN5 17 Dec (Ray's call 14)
    "- 'Why should I add you?': one or two facts from the list (Zurich insurance, CHAS, photos and an itemised "
    "invoice, our own van), then ask to be added. At most two checks a call; never ask the same question twice.\n"
    # STYLE 17 Dec (Ray's benchmark 'Erica'; code backs it: style.py)
    "- A relaxed colleague, not a salesperson: a short reaction ('[warmly] Oh, fair enough.'), never the same one "
    "twice, then one point in about 8 to 18 words. No '!'.\n")


# TALK-FIX 17 Dec (Ray's test #7: 0.07 'um' a turn; Ray: 'every so often, not every line'): the feel of his fillers
# and restarts, about one turn in three - shown, never forced in code
TALK_EXAMPLES = (
    "Examples of the feel (your own words every time, never these lines):\n"
    "Them: So what is it you do exactly? / You: Yeah, so basically, all the day-to-day repairs, leaks, doors, that "
    "sort of thing. How does getting on your list work?\n"
    "Them: Is it a faff to get you set up? / You: It's, well, it's pretty simple really. We send over our insurance "
    "and CHAS, and that's pretty much it.\n"
    "Them: Our current lot never turn up. / You: Ah, that's a pain. So, um... who do you use at the moment?\n"
    "Them: Okay, go on then. / You: Oh nice, okay. What's the best email for your supplier form?\n"
    # PROMPT-35 (research 3.5): a restart, and the second 'didn't catch it' never asks the same way twice
    "Them: Can you send your insurance? / You: Yeah, we can, well, the team can send that over.\n"
    "Them: It's contractors at oak-whatever dot co dot uk. / You: Sorry, could you spell that for me?\n")


# SARAH-TEACH 18 Dec (Ray 02:4x: 'give her the knowledge of how to be as human as possible, instantly'): the whole
# pattern at once, as a compact playbook in the CACHED part of the prompt. The numbers were measured on 11,407 real US
# home-service calls and 4,004 outbound calls (mechanics only: openings, 'who's this?', call-backs, goodbyes - never
# that set's sales content); NOTES-sarahteach.md has the counts. The example lines are WRITTEN FOR HER in a UK repairs
# setting with the real calls' rhythm (turn lengths, reaction first, one thing at a time) - never copied from a call:
# no names, numbers, places or firms, and every 'You' line passes check_reply ([END] as in her rules: the closing
# line is added for her). limits voice.human_playbook ('robot' =
# robot calls + Ray's own test phone; an OPEN DECISION for Ray before real calls).
HUMAN_PLAYBOOK = (
    "How real people sound on the phone (measured on thousands of real calls). Copy the rhythm only: never copy a "
    "fact from these lines, keep to your facts and rules, you are still ConstFix's AI assistant and say so whenever "
    "asked, and you never claim a life of your own.\n"
    "- React first in one to three words, then the answer: 'Okay.', 'Right.', 'Oh, okay.' 'Okay' is by far the "
    "commonest.\n"
    "- Answer exactly what they asked, in one short sentence. Real sentences are about five words; three in four are "
    "ten or fewer. One thing per turn.\n"
    "- Their 'Okay.', 'Yeah.' or 'Mm.' while you talk means carry on, not a new question.\n"
    "- Didn't catch it: 'Sorry?' - two words. Otherwise say sorry rarely.\n"
    "- 'Who's this?' gets your name in a few words; 'What's it about?' gets the reason in one sentence.\n"
    "- Busy, 'call back', 'just email me': about four words, kind, then let them go or ask for the address.\n"
    "- They correct you: say the right bit back once and move on. A detail confirmed with a yes is done.\n"
    "- Goodbyes are quick: once they're going, a few words and you're done.\n"
    "Them: Sorry, who's this? / You: Sarah, from ConstFix.\n"
    "Them: What's it about? / You: We do repairs for block managers. I'm ringing to get on your contractor list.\n"
    "Them: Okay. / You: Who looks after contractors there?\n"
    "Them: Me, mostly. / You: Oh, great. Who do you use at the moment?\n"
    "Them: We've got someone. / You: Fair enough. Could we be the backup when they can't get out?\n"
    "Them: Do you do roofs? / You: Yes, roofs and gutters.\n"
    "Them: How much is a call-out? / You: Depends on the job, really. The team quotes once they know what's needed.\n"
    "Them: Are you insured? / You: Yes. We can email the details over.\n"
    "Them: Our last lot left a mess. / You: Oh no. That's the worst. What happened?\n"
    "Them: Sorry, I'm in the middle of something. / You: No problem, I'll let you go. [END]\n"
    "Them: Can you just email me? / You: Sure. What's the best address?\n"
    "Them: Ring back another time. / You: Sure, no problem. [END]\n"
    "Them: No, it's repairs, not maintenance. / You: Oh, repairs. Okay.\n"
    "Them: Mm. / You: So, who's best to send our details to?\n"
    "Them: Hi, how's it going? / You: Good, thanks. How are you?\n"
    "Them: Grim out there today. / You: Sounds grim. Anyway, quick one.\n"
    "Them: Hang on a sec. / You: Sure.\n"
    "Them: What? / You: ConstFix. About your contractor list.\n"
    "Them: Sorry, what company? / You: ConstFix. Repairs and maintenance.\n"
    "Them: Is this a sales call? / You: Sort of, yes. It's about your contractor list.\n"
    "Them: What sort of work? / You: Leaks and damp, doors, roofs.\n"
    "Them: That's not me, that's the office. / You: Oh, okay. Who's best to send our details to?\n"
    "Them: Yeah, go on. / You: Okay. We do the day-to-day repairs, leaks, damp, doors.\n"
    "Them: We're sorted, thanks. / You: No problem. Could we be on file as a backup?\n"
    "Them: Send it over, then. / You: Will do. What's the best address?\n"
    "Them: Is that it? / You: That's it, really.\n"
    "Them: Right, I've got to go. / You: No worries. [END]\n")


# PROMPT-35 17 Dec (research 3.5: LiveKit / AssemblyAI / OpenAI voice-prompting guides): how a person sounds, on top of
# Ray's text (which stays word for word above). Code backs the opener rule (vary_opener) and the um cap (tidy_um).
SPOKEN_TIPS = (
    "Sounding like a person:\n"
    "- Do it, don't describe it: copy the feel of the examples below, in your own words.\n"
    "- About one reply in three, a little filler or restart; never in a fact, a number or an email, or when they're "
    "busy or annoyed.\n"
    "- Punctuation does the acting: a comma or '...' for a pause, '?' so your voice lifts; never '!!!'.\n"
    "- Never start two replies in a row the same way.\n"
    "- Didn't catch it? Ask once. The second time, for an email: 'Sorry, could you spell that for me?'; anything "
    "else: 'Okay, thanks.' and carry on.\n")


# SARAH-STYLE 17 Dec (robot report: likeability 3.3/10, 0 of 12 won; buyers: 'no substance yet, just an opening',
# 'vague answers', 'scattered call'; 42 of 193 calls had a turn over 30 words): answer first, in plain spoken sentences,
# one idea at a time. Prompt guidance only (limits voice.answer_tips); code backs the reaction / list / length rules.
ANSWER_TIPS = (
    "Answering like a person on the phone:\n"
    "- Answer their question in your first sentence, plainly, with one real fact that fits. Then stop, or ask one "
    "short question.\n"
    "- 'Go on' or 'what's it about?': who we are and why you're calling in one sentence, then one question.\n"
    "- One reaction at most, then the point; never stack them ('Okay. Brilliant, thanks. So, um, ...').\n"
    "- Three examples at most ('leaks, damp and doors'), never a list.\n"
    "- Asked again, or 'be specific'? One concrete fact in new words. Never talk about the call ('as I said').\n"
    "- Hard news ('awful day'): one kind line about it first, then keep it short.\n"
    "- Short sentences, most under ten words. A plain 'Okay.' or 'Right.' is a fine reaction.\n")


# SARAH-WORDS 18 Dec (robot calls vs 11,407 real calls; Ray's test call #23): wording like a British office caller.
# Prompt guidance only (limits voice.words_tidy, the same switch as the code that backs it: words.Tidy).
WORDS_TIPS = (
    "Wording like a British office caller:\n"
    "- Slipped up? 'My mistake.' at most once a call, then straight to the answer. Never talk about your own "
    "rambling or muddling, or say it's on you.\n"
    "- To ask them to repeat, 'Sorry?' or 'Sorry, say again?' is enough.\n"
    "- 'Sorry' rarely: never for the line, never in front of a plain point.\n"
    "- 'Thanks for that', not 'I appreciate that'; 'just to check', not 'just to confirm'.\n")


# SARAH-STYLE 17 Dec (Ray 23:29: learn from real callers; the lead: honest persuasion). What good human B2B callers do,
# from public breakdowns and data (sources in NOTES-sarahstyle.md), in our words and kept honest: say why you're calling
# early, earn one good question, tie one TRUE fact to their answer, agree-ask-answer on an objection, end on a small easy
# step. Dropped on purpose: fake familiarity ('how have you been?'), name-dropping clients, offering two meeting times,
# urgency, pressure after a no. limits voice.persuade_tips.
PERSUADE_TIPS = (
    "Winning them over honestly:\n"
    "- Once they say yes or 'go on': the short pitch first, in two short sentences - why you're calling (to get "
    "ConstFix on their approved contractor list) and what we are, with one strong true fact that fits them. Then ONE "
    "question (who looks after contractors there, or how getting on the list works).\n"
    "- One question about them at most before the ask. 'I do' / 'myself': straight to the ask (can we send our "
    "details over, or get on your list?), no more questions.\n"
    "- Tie one true fact to what they said, in their words, then let them react.\n"
    "- An objection: agree it's fair, answer with one fact, then the small step.\n"
    "- The small step: our details by email to whoever handles contractors, or us on file as a backup. Never a meeting "
    "or a time.\n"
    "- A clear no is final: thank them and add [END]. No urgency, guilt or flattery.\n")


# SARAH-STYLE 17 Dec (robot report: concerns answered 0.0 a call; 'vague answers, no approved list'): their worry, in
# their words -> the approved facts that answer it (RAY_FACTS, or COMPANY_FACTS when voice.company_facts is on), told
# to the model for that turn only. Nothing here is new: each line restates a fact above, never a time or a price.
_CONCERNS = (
    ("insurance", re.compile(r"(?i)\binsur(?:ed|ance|er)\b|\bliabilit|\bindemnity\b"),
     "insured with Zurich, and the team can email the insurance certificate",
     "insured with Zurich, and the team can email the insurance certificate"),
    ("proving costs", re.compile(r"(?i)\bleaseholders?\b|\bdirectors?\b[^.?!]{0,30}\b(?:costs?|money|spend|bills?|"
                                 r"invoices?|complain|moan|ask)|\bwhere the money\b|\bjustify\b|\bsection 20\b|"
                                 r"\bovercharg|\bhidden (?:costs|extras)\b|\bcosts? (?:creep|spiral)"),
     "before-and-after photos, a short report and an itemised invoice on every job, so they can show leaseholders and "
     "directors where the money went; any extra work is priced and approved first",
     "before-and-after photos and an itemised invoice after every job, handy for showing leaseholders and directors "
     "where the money went"),
    ("price", re.compile(r"(?i)\bhow much\b|\bwhat do you charge\b|\bcharge (?:for|per|by)\b|\byour (?:charges|rates?)\b|"
                         r"\bday rates?\b|\bhourly\b|\bcosts?\b|\bprices?\b|\bpricing\b|\bexpensive\b|\bcheap\b"),
     "it depends on the job; the team quotes properly once they know what's needed, every job is quoted before work "
     "starts, any extra work is priced and approved first, and every job comes with an itemised invoice. Never a "
     "figure",
     "it depends on the job; the team quotes properly once they know what's needed, and every job comes with an "
     "itemised invoice. Never a figure"),
    ("reliability", re.compile(r"(?i)\breliab|\bturn(?:s|ing)? up\b|\bshow(?:s|ing)? up\b|\bno-?shows?\b|\blet (?:us|me) "
                               r"down\b|\bcan'?t get (?:anyone|people|them) out\b|\bdependable\b"),
     "around 30 tradespeople of our own plus trusted subcontractors, and eight vans; we move fast on emergencies, and "
     "once a job's quoted and approved we get it done as soon as possible (never a time)",
     "we've got our own van and send before-and-after photos and an itemised invoice after every job"),
    ("speed or hours", re.compile(r"(?i)\bhow (?:quick|fast|soon)\b|\bresponse times?\b|\brespond\b|\bturnaround\b|"
                                  r"\bemergenc|\bout of hours\b|\bafter hours\b|\bat (?:the )?weekends?\b|"
                                  r"\bbank holidays?\b|\b(?:over|at|during|on) christmas\b|\bchristmas (?:day|cover|"
                                  r"period)\b|\b24/7\b|\btwenty-four seven\b"),
     "24/7, including Christmas, New Year and bank holidays, with no holiday surcharge; we move fast on emergencies "
     "(never a time)", ""),
    ("quality", re.compile(r"(?i)\bquality\b|\bstandard of (?:work|finish)\b|\bany good\b|\bworkmanship\b|\bwarrant|"
                           r"\bguarantee|\breviews?\b|\bcowboys?\b|\bbotch|\bsloppy\b|\bshoddy\b"),
     "before-and-after photos, a short report and an itemised invoice on every job; a 12-month workmanship warranty; "
     "rated Excellent on Trustpilot",
     "before-and-after photos and an itemised invoice after every job"),
    ("getting set up", re.compile(r"(?i)\bhassle\b|\bpaperwork\b|\bfaff\b|\bprocess\b|\bonboard|\bset (?:you|it|that) "
                                  r"up\b|\bsupplier form\b|\bwhat (?:do|would) you need\b|"
                                  r"\bwhat do (?:we|i) (?:need|have) to do\b|\bhow does (?:it|that|this) work\b"),
     "it's simple: their supplier form to sales@constfix.co.uk, and the team sends our insurance certificate, CHAS "
     "certificate, capability statement and RAMS",
     "it's simple: their supplier form to sales@constfix.co.uk, and the team sends our insurance, CHAS certificate "
     "and capability statement"),
    ("who we are", re.compile(r"(?i)\bnever heard of\b|\bwho (?:are|is) (?:you|constfix|const fix)\b|\bwhat (?:company|"
                              r"firm) (?:is|are|was) (?:this|it|that|you)\b|\btell me (?:about|who)\b|\bwho(?:'s| is) the "
                              r"firm\b|\bthe firm (?:name|again)\b|\bfull name\b"),
     "ConstFix Ltd, a London repairs and maintenance firm trading since 2020; CHAS and SafeContractor accredited; "
     "insured with Zurich",
     "ConstFix, a London repairs and maintenance contractor; CHAS accredited and insured with Zurich"),
    ("the work we do", re.compile(r"(?i)\bwhat (?:sort|kind|type)s? of (?:work|jobs?|things?|repairs?|stuff|trades?)\b|"
                                  r"\bwhat (?:do|can) you (?:actually |guys )?do\b|\bwhat (?:jobs?|trades?)\b|"
                                  r"\bbe specific\b|\blike what\b|\bwhich trades?\b|\bwhat do you cover\b|"
                                  r"\btrades? (?:do|does) (?:you|constfix|const fix|your firm)\b"),
     "say it plainly in one short sentence: pretty much all repairs and maintenance except gas and boilers, like two or "
     "three that fit them (leaks and leak detection, damp and mould, roofs and gutters, doors and locks, fire doors, "
     "decorating, voids)",
     "say it plainly in one short sentence: pretty much everything in repairs and maintenance except gas and boiler "
     "work, with two or three examples that fit them"),
    ("areas", re.compile(r"(?i)\bwhich areas?\b|\bwhere do you (?:cover|work|go)\b|\bdo you (?:cover|go|work) (?:in |out "
                         r"to |to )?(?:essex|kent|surrey|sussex|herts|hertfordshire|berkshire|berks|bucks|"
                         r"buckinghamshire|bedfordshire|beds|london|outside|north|south|east|west|all of)\b|"
                         r"\bcover (?:essex|kent|surrey|sussex|herts|hertfordshire|berkshire|bucks|bedfordshire)\b"),
     "all London boroughs, plus Hertfordshire, Essex, Kent, Surrey, Sussex, Berkshire, Buckinghamshire and "
     "Bedfordshire. A place they named: yes or no for it. 'Where do you cover?' / 'all of London?': all of London plus "
     "all eight counties in one short sentence - never only some of them (a part sounds like the whole list)",
     "London; for anywhere else, the team will confirm"),
    ("damp and mould", re.compile(r"(?i)\bdamp\b|\bmou?ld\b|\bcondensation\b|\bawaab"),
     "damp and mould: we find the cause, fix it, treat it and redecorate", ""),
    ("leaks", re.compile(r"(?i)\bleak(?:s|ing|ed)?\b|\bescape of water\b|\bwater (?:coming|pouring|dripping)\b|"
                         r"\bburst\b|\bflood"),
     "leaks and leak detection (thermal and acoustic), escape of water make-safe and repairs; 24/7, Christmas included",
     ""),
    ("compliance", re.compile(r"(?i)\bcompliance\b|\bcompliant\b|\bhealth and safety\b|\bh ?& ?s\b|\baccredit|"
                              r"\bchas\b|\bsafecontractor\b|\bssip\b|\bvetted\b"),
     "CHAS and SafeContractor accredited, all operatives DBS checked, insured with Zurich; RAMS on request",
     "CHAS accredited, insured with Zurich; RAMS available on request"),
    ("who does the work", re.compile(r"(?i)\bsub-?contract|\bsubbed\b|\byour own (?:people|staff|lads|team|guys|trades)\b|"
                            r"\bin-?house\b|\bown staff\b|\bagency (?:staff|workers)\b|\bhow many (?:people|staff|"
                            r"lads|guys|engineers|tradespeople|operatives)\b"),
     "around 30 tradespeople of our own plus trusted subcontractors, and eight vans; electrics through our "
     "NICEIC-registered electrical subcontractor. Never say we don't use subcontractors",
     "we've got our own van; anything more, the team will confirm"),
    ("vetting", re.compile(r"(?i)\bdbs\b|\bbackground checks?\b|\bvetted\b|\bcriminal record"),
     "all our operatives are DBS checked", ""),
    ("electrics", re.compile(r"(?i)\beicrs?\b|\belectric(?:al|ians?|s)?\b|\bniceic\b|\brewir|\bfuse ?boards?\b|"
                             r"\bconsumer units?\b"),
     "electrical fault-finding and EICR remedials through our NICEIC-registered electrical subcontractor (never say we "
     "are NICEIC registered ourselves; anything more, the team will confirm)", ""),
    ("fire doors", re.compile(r"(?i)\bfire ?doors?\b|\bfd ?30\b|\bfd ?60\b"),
     "FD30 and FD60 fire doors supplied, fitted and repaired (never claim any certification)", ""),
    ("who we work for", re.compile(r"(?i)\bwho (?:else )?(?:have|do) you (?:done )?work(?:ed)? (?:for|with)\b|"
                                   r"\breferences?\b|\bwho are your clients\b|\bother (?:agents|clients)\b"),
     "mostly London managing agents, RTM and residents' management companies and housing providers (never a name); "
     "the team can email references", "London managing agents (never a name)"),
    ("already having contractors", re.compile(r"(?i)\b(?:already|got|have) (?:got )?(?:a |our )?(?:contractors?|panel|"
                                         r"approved list|a few lads|our own (?:lads|people|team|guys))\b|"
                                         r"\bwe'?re (?:covered|sorted)\b|\bdon'?t need (?:anyone|another|more)\b"),
     "most places do; it's handy having a backup on the list for when their usual lot can't get out, and we're 24/7 "
     "including Christmas",
     "most places do; it's handy having a backup on the list for when their usual lot can't get out"),
)


# SARAH-STYLE 17 Dec (honest persuasion): their words show interest -> offer the small step now; they're unsure -> make
# it easy (on file as a backup, Ray's own pushback line), never push. A clear no is handled elsewhere ([END], the close).
_OPEN = re.compile(r"(?i)\bsounds? (?:good|interesting|useful|alright|fine)\b|\bcould be (?:useful|handy|good|"
                   r"interesting)\b|\bmight be (?:useful|handy|worth|interested)\b|\bwe (?:could|might) (?:use|need)\b|"
                   r"\btell me more\b|\bwe'?re (?:always )?(?:after|looking for|short of)\b|\balways after (?:decent|good|"
                   r"reliable)\b|\bopen to (?:it|that|new|more)\b|\bworth (?:a look|having|knowing)\b|\bhappy to (?:look|"
                   r"have a look|take)\b|\bwe do need\b|\bthat would help\b")
_UNSURE = re.compile(r"(?i)\bnot sure\b|\bmaybe\b|\bwe'?ll see\b|\bdon'?t know (?:if|whether)\b|\bmight not\b|"
                     r"\bprobably (?:not|don'?t)\b|\bnot (?:at the moment|right now|just now)\b|\bhaven'?t decided\b|"
                     r"\bhave to (?:think|check|ask)\b|\bnot my (?:call|decision)\b")


# Ray's call #19 (live, 17 Dec 19:59 UTC: 'why is she questioning me instead of selling me a pitch'): after 'Yeah,
# sure' she asked who looks after contractors, then who he uses, then the firm's name again - never why she called.
PITCH_NOTE = ("They've said yes: now the short pitch, in two short sentences - why you're calling (to get ConstFix on "
              "their approved contractor list) and what we are, with ONE strong true fact that fits them (a London "
              "repairs and maintenance firm for property managers; about 30 of our own tradespeople plus trusted "
              "subcontractors; 24/7, Christmas included; CHAS and SafeContractor accredited). Then one question: who "
              "looks after contractors there, or how getting on their list works.")
ASK_NOTE = ("They look after contractors themselves: no more questions about them. Make the ask now, in one short "
            "sentence: could we send our details over, or get on their list as a backup?")
ASK_NOW_NOTE = ("You've asked about them once already: make the ask now (could we send our details over, or get on "
                "their list as a backup?), no more questions about who they use.")
_SELF = re.compile(r"(?i)^\W*(?:(?:oh|um+|er+|well|yeah|yes|right|erm)\W+)?(?:myself|me|i do|that'?s me|that'?d be me|"
                   r"it'?s me|that'?s my job|i look after (?:that|them|it|those|contractors)|i handle (?:that|it|them)|"
                   r"i sort (?:that|it) out|i deal with (?:that|it|them)|i'?m the one|me,? (?:mainly|mostly|really))\b"
                   r"[^?]{0,30}$")


def does_it_myself(said: str | None) -> bool:
    """'Myself.' / 'I do.' / 'That's me.' - the answer to 'who looks after contractors there?'."""
    return bool(_SELF.match(" ".join(str(said or "").split())))


def made_the_ask(text: str | None) -> bool:
    """Her line asked to send our details / be added ('adding us', 'an email' intents)."""
    return bool(question_intents(text) & {"adding us", "an email"}) or bool(re.search(
        r"(?i)\b(?:send|email|pop) (?:our|you our|over our|you) (?:details|info)\b", str(text or "")))


# ---------------------------------------------------------------- SARAH-PITCH 18 Dec (Ray's test call #19: 'why is she
# not advertising ConstFix to convince them to use us?', 'what kind of sales is that'). The lead's coaching: right after
# 'yes / go on', who we are + why that matters to THEM (their firm type) + the ask; 'I decide' -> straight to the ask;
# when they engage, ONE proof a turn tied to what they said, then the small step. Answers after pushback ('we've got
# contractors', 'just email us', a worry) are SARAH-OBJECTIONS' lane (persuade_tips / answer_tips), not this one.
# Guidance only (turn notes and the prompt's PITCH_EXAMPLES, after Ray's text): never a fixed spoken line, every fact
# is in RAY_FACTS / COMPANY_FACTS, never a price, a time or a client. limits voice.pitch_coach (default 'robot').

# the call list's 'what they do' (or the company name) -> ROBOT-KNOWLEDGE's firm types (robot_knowledge.yaml). Order
# matters: the narrower kinds first ('Facilities management company' is FM, not a residents' management company).
FIRM_TYPES = (
    ("housing_association", re.compile(r"(?i)\bhousing (?:assoc|trust|group|co-?op|provider|repairs)|social housing|"
                                       r"registered provider|\bcouncil\b|local authority|\bhomes group\b")),
    ("care_home", re.compile(r"(?i)\bcare (?:home|group|provider|operator)s?\b|nursing home|residential care|"
                             r"supported living|assisted living|healthcare")),
    ("school_estates", re.compile(r"(?i)\bschools?\b|\bacadem(?:y|ies)\b|\bcollege\b|\beducation\b|\bnursery\b")),
    ("fm_subcontract", re.compile(r"(?i)\bfacilit(?:y|ies)\b|\bfm\b|building services")),
    ("rmc_rtm_director", re.compile(r"(?i)\brtm\b|\brmc\b|right to manage|residents'? (?:management|association)|"
                                    r"\bmanagement company\b|\bfreehold company\b")),
    ("letting_agent", re.compile(r"(?i)\blettings?\b|letting agen|\blandlords?\b|estate agen|\bhmos?\b|\bstudent")),
    ("block_manager", re.compile(r"(?i)\bblocks?\b|estate manag|managing agen|property manag|leasehold|"
                                 r"residential manag|\bmanagement\b")),
)

# firm type -> (what they are, in Sarah's words; why ConstFix matters to them, from COMPANY_FACTS; the same from
# RAY_FACTS only, for when voice.company_facts is off). One short true 'why us' each - a hint, never said word for word.
PITCH_ANGLES = {
    "block_manager": ("a block management firm",
                      "proving the work to leaseholders: before-and-after photos, a short report and an itemised "
                      "invoice on every job; and 24/7 for leaks, Christmas Day included",
                      "before-and-after photos and an itemised invoice after every job, handy for showing leaseholders "
                      "where the money went"),
    "letting_agent": ("a letting agent",
                      "one firm for most repairs, 24/7 including bank holidays, with before-and-after photos and an "
                      "itemised invoice they can pass straight on to the landlord",
                      "before-and-after photos and an itemised invoice after every job, easy to pass on to the "
                      "landlord"),
    "rmc_rtm_director": ("a residents' or right-to-manage company",
                         "simple and provable for volunteer directors: every job quoted before work starts, photos, a "
                         "short report and an itemised invoice, and a 12-month workmanship warranty",
                         "photos and an itemised invoice after every job, so the directors can see where the money "
                         "went"),
    "housing_association": ("a housing provider",
                            "damp, mould and leaks, which matter a lot with Awaab's Law now: we find the cause, fix it, "
                            "treat it and redecorate; and all our operatives are DBS checked",
                            "CHAS accredited and insured with Zurich, with photos and an itemised invoice after every "
                            "job"),
    "care_home": ("a care home",
                  "who comes into the home matters: all our operatives are DBS checked, we're CHAS and SafeContractor "
                  "accredited, RAMS on request, and 24/7 for emergencies",
                  "CHAS accredited, insured with Zurich, and RAMS available on request"),
    "school_estates": ("a school or academy",
                       "safeguarding and compliance: all our operatives are DBS checked, CHAS and SafeContractor "
                       "accredited, RAMS on request; and we work 24/7, so jobs can be done out of hours",
                       "CHAS accredited, insured with Zurich, and RAMS available on request"),
    "fm_subcontract": ("a facilities management firm",
                       "working as their subcontractor: around 30 of our own tradespeople plus trusted subcontractors, "
                       "eight vans, all London boroughs plus the eight counties around London, CHAS and SafeContractor",
                       "CHAS accredited, insured with Zurich, RAMS on request, and we've got our own van"),
}
GENERIC_ANGLE = ("a property firm",
                 "our own team plus trusted subcontractors, 24/7 even on Christmas Day, and before-and-after photos "
                 "with an itemised invoice on every job",
                 "before-and-after photos and an itemised invoice after every job; CHAS accredited and insured with "
                 "Zurich")
WHO_WE_ARE = ("a London repairs and maintenance firm, our own team plus trusted subcontractors, 24/7 even on "
              "Christmas Day", "a London repairs and maintenance contractor with our own van")


def firm_type(*texts) -> str | None:
    """ROBOT-KNOWLEDGE's firm type for the call list's 'what they do' (first) or the company name, or None."""
    for t in texts:
        t = " ".join(str(t or "").split())
        if not t:
            continue
        for key, rx in FIRM_TYPES:
            if rx.search(t):
                return key
    return None


def pitch_angle(ftype: str | None, facts: bool = True) -> tuple[str, str]:
    """(what they are, why ConstFix matters to them) for this firm type (GENERIC_ANGLE when unknown)."""
    kind, full, ray = PITCH_ANGLES.get(ftype or "", GENERIC_ANGLE)
    return kind, (full if facts else ray)


# the proofs she 'advertises' with, one a turn: (key, how to spot it in her own lines, the fact from COMPANY_FACTS,
# the same from RAY_FACTS only or None). Every fact here is word for word in spirit from COMPANY_FACTS / RAY_FACTS.
PROOFS = (
    ("accredited", re.compile(r"(?i)\bchas\b|safe ?contractor"), "CHAS and SafeContractor accredited",
     "CHAS accredited"),
    ("dbs", re.compile(r"(?i)\bdbs\b"), "all our operatives are DBS checked", None),
    ("warranty", re.compile(r"(?i)\bwarrant"), "a 12-month workmanship warranty", None),
    ("photos", re.compile(r"(?i)\bphotos?\b|\bitemi[sz]ed\b|\bshort report\b"),
     "before-and-after photos, a short report and an itemised invoice on every job",
     "before-and-after photos and an itemised invoice after every job"),
    ("invoice after", re.compile(r"(?i)\binvoice (?:after|once)\b|\bafter the job\b"), "we invoice after the job", None),
    ("team", re.compile(r"(?i)\btradespeople\b|\bsubcontractors\b|\bour own (?:team|lads|people|trades)|\bvans?\b"),
     "around 30 of our own tradespeople plus trusted subcontractors, and eight vans", "we've got our own van"),
    ("hours", re.compile(r"(?i)24/7|twenty-four seven|\bchristmas\b|\bbank holidays?\b|\bout of hours\b"),
     "24/7, including bank holidays and Christmas, with no holiday surcharge", None),
    ("fast", re.compile(r"(?i)\bmove fast\b|\bas soon as possible\b"),
     "we move fast on emergencies (never a time)", None),
    ("areas", re.compile(r"(?i)\bboroughs\b|\bcounties\b|\bhertfordshire\b|\bessex\b|\bkent\b|\bsurrey\b|\bsussex\b"),
     "all London boroughs plus Hertfordshire, Essex, Kent, Surrey, Sussex, Berkshire, Buckinghamshire and "
     "Bedfordshire", None),
    ("insurance", re.compile(r"(?i)\bzurich\b|\binsured\b"), "insured with Zurich", "insured with Zurich"),
    ("damp", re.compile(r"(?i)\bfind the cause\b|\bredecorat"),
     "damp and mould: we find the cause, fix it, treat it and redecorate", None),
    ("portal", re.compile(r"(?i)\bfixflo\b|\btheir portal\b|\byour portal\b"),
     "jobs can come through their portal - we already work through Fixflo", None),
)
# which proof fits which firm type first (the rest follow in PROOFS' order)
PROOF_ORDER = {
    "block_manager": ("photos", "hours", "accredited", "warranty", "team", "fast"),
    "letting_agent": ("photos", "hours", "fast", "team", "warranty", "accredited"),
    "rmc_rtm_director": ("photos", "warranty", "invoice after", "accredited", "hours"),
    "housing_association": ("dbs", "accredited", "hours", "photos", "team", "areas"),
    "care_home": ("dbs", "accredited", "hours", "fast", "photos", "warranty"),
    "school_estates": ("dbs", "accredited", "hours", "photos", "warranty"),
    "fm_subcontract": ("team", "areas", "accredited", "hours", "photos", "insurance"),
}


def proofs_said(texts) -> set[str]:
    """The proofs her own lines have already used (so the next one is new)."""
    t = " ".join(str(x or "") for x in texts)
    return {key for key, rx, _full, _ray in PROOFS if rx.search(t)}


def next_proofs(ftype: str | None, said: set[str], facts: bool = True, most: int = 3) -> list[str]:
    """Up to `most` proofs she hasn't used yet, the ones that fit this firm type first."""
    order = list(PROOF_ORDER.get(ftype or "", ())) + [p[0] for p in PROOFS]
    by = {p[0]: p for p in PROOFS}
    out, seen = [], set()
    for key in order:
        if key in seen or key in said:
            continue
        seen.add(key)
        fact = by[key][2] if facts else by[key][3]
        if fact:
            out.append(fact)
        if len(out) >= most:
            break
    return out


def pitch_coach_note(ftype: str | None, facts: bool = True, reason_said: bool = False, hook: int = 0) -> str:
    """The turn note after 'yes / go on' (or once she has said why she's calling but not who we are): she LEADS -
    who we are, the list, then a hook question about a problem their kind of firm often has (Ray's #22)."""
    kind, _angle = pitch_angle(ftype, facts)
    pain, question = pain_hook(ftype, hook)
    who = WHO_WE_ARE[0 if facts else 1]
    return (("Now the pitch - you lead the call: warm and confident, like you believe in it. " if not reason_said else
             "You've said why you're calling but not who we are: pitch now, and lead. ")
            + f"Your own words, two or three short sentences, under 30 words in all: who we are ({who}), that you'd "
            f"like to be on their approved list, then hook them with a problem {kind}s often have ({pain}) as ONE "
            f"short question that gets them talking about it, like '{question}'. Not a list of facts, and don't say "
            "it's everyone's problem.")


# SARAH-PITCH ray22 (Ray's test call #22, 21:25 UTC: 'You are not passionate with product.', 'You should be pitching
# to me. Why are you asking me what you'd like to know? You need to get me to ask you some questions. You should get me
# interested.' She said one flat fact a turn (DBS/CHAS, photos+invoice, warranty, 30 trades + 8 vans, 24/7), then handed
# the call back). She leads: a hook about a problem their kind of firm often has (ROBOT-KNOWLEDGE's researched daily
# pressures; Awaab's Law from Ray's approved seasonal line), as ONE question that gets them talking; when they answer,
# she ties ConstFix to their words with ONE proof (PROOFS, all backed by PITCH_CLAIMS) and the ask. The hooks are about
# THEM, never a claim about us (a test checks there's no 'we' / 'our' in them).
PAIN_HOOKS = {
    "block_manager": (("contractors who don't turn up or don't report back",
                       "How do you find your current lot on turning up and reporting back?"),
                      ("leak and damp complaints from leaseholders",
                       "How are you getting on with leaks and damp this winter?")),
    "letting_agent": (("landlords chasing for updates while tenants wait on repairs",
                       "How do you find your contractors on keeping you and the landlords updated?"),
                      ("repairs out of hours and over the holidays",
                       "How do you cover repairs out of hours at the moment?")),
    "rmc_rtm_director": (("chasing repairs and justifying every bill to the other leaseholders",
                          "How easy is it to get repairs done and show everyone what they cost?"),
                         ("contractors who don't report back",
                          "How do you find your current contractors on reporting back?")),
    "housing_association": (("damp and mould cases, with Awaab's Law timelines",
                             "How are you finding damp and mould cases at the moment?"),
                            ("the repairs backlog over the winter",
                             "How's the repairs backlog looking this winter?")),
    "care_home": (("getting checked, reliable trades in without upsetting residents",
                   "How do you find getting reliable trades in at the moment?"),
                  ("urgent repairs out of hours",
                   "How do you cover urgent repairs out of hours?")),
    "school_estates": (("getting repairs done safely outside school hours",
                        "How do you get repairs done outside school hours at the moment?"),
                       ("safeguarding paperwork for every contractor",
                        "How do you find contractors on safeguarding paperwork?")),
    "fm_subcontract": (("reliable subcontractors across London and the counties",
                        "How are you finding subcontractors for trades work at the moment?"),
                       ("subcontractors who don't report back to the helpdesk",
                        "How do your current subcontractors do on reporting back?")),
}
GENERIC_HOOKS = (("contractors who don't turn up or don't report back",
                  "How do you find your current contractors on turning up and reporting back?"),
                 ("repairs out of hours and over the holidays",
                  "How do you cover repairs out of hours at the moment?"))
_HOOK_Q = re.compile(r"(?i)\bhow (?:do|did) (?:you|your [a-z ]{1,30}) (?:find|cover|get|manage|handle|do)\b|"
                     r"\bhow are you (?:finding|getting on)\b|\bhow easy is it\b|\bhow'?s (?:the|your|it|that)\b[^?]{0,40}"
                     r"\b(?:looking|going)\b|\bis that (?:a|the) (?:headache|problem|pain)\b")
# their answer -> the proofs that answer it (PROOFS keys), first match first; a happy answer -> the backup proofs
PAIN_PROOFS = (
    (re.compile(r"(?i)\bupdat|\bchas\w*|\bportal\b|\bfixflo\b|\bhear back\b"), ("photos", "portal")),
    (re.compile(r"(?i)\bturn(?:s|ing)? up\b|\bshow(?:s|ing)? up\b|\bno-?shows?\b|\breport(?:s|ing)? back\b|"
                r"\bcommunicat|\breliab|\blet (?:us|me) down\b|\bslow\b|\bages\b|\bwaiting\b|\bmiss\w*"),
     ("photos", "team", "fast")),
    (re.compile(r"(?i)\bleaks?\b|\bdamp\b|\bmou?ld\b|\bcondensation\b|\bawaab|\bwater\b|\bburst\b"),
     ("damp", "hours", "fast")),
    (re.compile(r"(?i)\bcosts?\b|\bbills?\b|\binvoic|\bleaseholders?\b|\bjustify|\bmoney\b|\bexpensive\b|\bbudget"),
     ("photos", "warranty")),
    (re.compile(r"(?i)\bout of hours\b|\bweekends?\b|\bnights?\b|\bevenings?\b|\bholidays?\b|\bchristmas\b|"
                r"\bemergenc|\burgent\b"), ("hours", "fast")),
    (re.compile(r"(?i)\bpaperwork\b|\bcompliance\b|\binsurance\b|\baccredit|\bdbs\b|\bsafeguard|\bvett|\bchecks?\b|"
                r"\brams\b"), ("accredited", "dbs", "insurance")),
    (re.compile(r"(?i)\bfine\b|\bgood\b|\bokay\b|\bno (?:problems?|issues?|complaints?)\b|\bhappy\b|\bdecent\b"),
     ("hours", "photos")),
)
# they want more or say it's interesting: she leads (a hook / the next point), never 'what would you like to know?'
_MORE = re.compile(r"(?i)\bwhat else\b|\btell me (?:more|everything|about)\b|\bmore about\b|\binteresting\b|\bgo on\b|"
                   r"\bcarry on\b|\bkeep going\b|\bi'?m listening\b|\blet'?s have a (?:conversation|chat)\b|"
                   r"\bconversation first\b")


# Ray's #22 T18 / T20 / T28: 'is there anything in particular you'd like to know about how we work?', 'Did you want to
# ask about something in particular?', 'What would you like to know?' - she handed the call back ('You should be
# pitching to me. Why are you asking me what you'd like to know?'). Such a sentence is never said (session._drop_why).
_HAND_BACK = re.compile(
    r"(?i)\bwhat (?:else )?would you like to (?:know|ask|hear)\b|\bwhat (?:else )?do you want to know\b|"
    r"\banything (?:else )?(?:in particular )?(?:you'?d|you would|you) (?:like|want) to (?:know|ask|hear)\b|"
    r"\bdid you want to (?:ask|know) (?:about )?(?:something|anything)\b|\bwhat (?:else )?can i tell you\b|"
    r"\b(?:do you have|have you got|got) any questions\b|\bany questions(?: for me)?\?|"
    r"\bwhere would you like (?:me )?to start\b|\banything (?:else )?i can (?:tell you|help (?:you )?with)\b|"
    r"\bwhat (?:would|do) you want me to (?:tell you|go through|cover)\b")


def hands_back(text: str | None) -> bool:
    """Her sentence hands the call back to them ('What would you like to know?') instead of leading it."""
    return bool(_HAND_BACK.search(str(text or "")))


# SARAH-PITCH 9/ (robot buyers since #266, 0 won: 'vague on areas and trades', 'pitch is a bit scattered and vague on
# details', 'muddled answers, no straight reply'). Asked where we cover or what we do, she answers straight, in one
# clean sentence, with the whole answer from COMPANY_FACTS / facts.py - never 'leaks, damp, that sort of thing'.
AREAS_ANSWER = ("all London boroughs, plus Hertfordshire, Essex, Kent, Surrey, Sussex, Berkshire, Buckinghamshire and "
                "Bedfordshire")
TRADES_ANSWER = ("pretty much every repair and maintenance trade except gas and boilers: plumbing, electrics, carpentry, "
                 "roofing, damp and mould, decorating")
TRADES_MAX_ITEMS = 6
_ASKS_AREAS = re.compile(r"(?i)\bwhere (?:do|d'?you) (?:you )?(?:actually )?(?:cover|work|go)\b|\bwhich areas?\b|"
                         r"\bwhat areas?\b|\b(?:all of|whole of) london\b|\bjust central\b|\binside the m25\b|"
                         r"\byour (?:coverage|patch|area)\b|\bwhat'?s your coverage\b|\bdo you (?:cover|go (?:to|out to)|work in) "
                         r"(?:all of |the whole of )?(?:london|essex|kent|surrey|sussex|herts|hertfordshire|berkshire|"
                         r"berks|bucks|buckinghamshire|bedfordshire|beds|outside london|north|south|east|west|central)\b")
_ASKS_TRADES = re.compile(r"(?i)\bwhat (?:sort|kind|type)s? of (?:work|jobs?|repairs?|trades?)\b|\bwhat trades?\b|"
                          r"\bwhich trades?\b|\bwhat (?:else )?(?:do|can) you (?:actually |guys )?do\b|"
                          r"\bwhat do you cover\b|\btell me everything\b|\bwhat services\b")


def asks_areas(said: str | None) -> bool:
    return bool(_ASKS_AREAS.search(str(said or "")))


def asks_trades(said: str | None) -> bool:
    return bool(_ASKS_TRADES.search(str(said or "")))


def straight_note(said: str | None) -> str | None:
    """Their question about where we cover / what we do -> the whole answer, straight, in one clean sentence."""
    t = str(said or "")
    parts = []
    if asks_areas(t):
        parts.append(f"where we cover: {AREAS_ANSWER} (a place they named: yes or no for it first)")
    if asks_trades(t):
        parts.append(f"what we do: {TRADES_ANSWER} (up to six, the ones that fit them)")
    if not parts:
        return None
    return ("Answer straight, first, one clean sentence each, nothing vague and no list of other facts: "
            + "; and ".join(parts)
            + ". Then stop, or one short question that goes back to their problem or the ask.")


# SARAH-PITCH teach-2 (the teacher's lesson #2: 'What's this about?' got her name and 'have you got two minutes?'
# again 19 times, robot calls #272 T3 ... #326 T5 - the who line; Ray's test call #23 asked three times: T4 'Yeah, sure.
# What is this call about?' got 'we're a London repairs and maintenance firm. How does that work on your side?', T26 'I
# don't even know what the call is about.'). Real people answer 'what's it about?' with the reason in 11-22 words
# (SARAH-TEACH's human reference). On a briefed call such a question is not the who question: the model answers with
# the reason FIRST (never her name again, never the time again). Unbriefed calls are unchanged (they hear what she is).
_ASKS_REASON = re.compile(
    r"(?i)\bwhat(?:'s| is| was) (?:this|it|that|the call|this call|your call)(?: call)? (?:about|regarding|concerning|"
    r"in (?:relation|regards?) to|for)\b|\bwhat are you (?:calling|ringing|phoning) (?:about|for)\b|"
    r"\bwhy (?:are|were|did) you (?:calling|ringing|phoning|call|ring|phone)\b|\bwhat do you want\b|"
    r"\bwhat can i do for you\b|\bwhat(?:'s| is) it you want\b|\bwhat are you after\b|"
    r"\b(?:don'?t|do not|didn'?t) (?:even |really )?(?:know|understand|get) what (?:the|this|your) call is (?:about|for)\b|"
    r"\bwhat(?:'s| is) the (?:reason|purpose) (?:for|of) (?:the|this|your) call\b")
_ASKS_WHO = re.compile(r"(?i)\bwho(?:'s| is| are) (?:this|that|it|calling|you|speaking)\b|\bsarah who\b|"
                       r"\b(?:what|which) (?:company|firm)\b|\bwho did you say\b|\byour name\b")


def asks_reason(said: str | None) -> bool:
    """'What's this about?' / 'What is this call about?' / 'Why are you calling?' / 'I don't even know what the call is
    about.' - they want the reason for the call."""
    return bool(_ASKS_REASON.search(" ".join(str(said or "").split())))


def asks_who(said: str | None) -> bool:
    return bool(_ASKS_WHO.search(" ".join(str(said or "").split())))


def reason_note(said: str | None, hook: str | None = None) -> str:
    """Their 'what's this about?': the reason first, 11-22 words, then one short question (the hook, with the coach)."""
    who = ("They asked who you are too: 'Sarah from ConstFix' in a few words, then " if asks_who(said) else
           "Never your name again, ")
    return ("They asked what this call is about: your FIRST sentence is the reason, plainly, about 11 to 22 words - "
            "you're calling to get ConstFix, a London repairs and maintenance firm, on their approved contractor list. "
            + who + "never ask for two minutes again, and no 'Got it' first. Then one short question"
            + (f": '{hook}'." if hook else "."))


def pain_hook(ftype: str | None, i: int = 0) -> tuple[str, str]:
    """(their kind of firm's usual problem, a question that gets them talking about it) - the i-th, wrapping."""
    hooks = PAIN_HOOKS.get(ftype or "", GENERIC_HOOKS)
    return hooks[i % len(hooks)]


def is_hook_question(text: str | None) -> bool:
    """Her line asks about their experience of a problem ('How do you find your current lot on reporting back?')."""
    t = str(text or "")
    return "?" in t and bool(_HOOK_Q.search(t))


def wants_more(said: str | None) -> bool:
    """'What else?' / 'Tell me more about ConstFix' / 'Mm. Interesting.' / 'Let's have a conversation first.'"""
    return bool(_MORE.search(str(said or "")))


def pain_proofs(said: str | None, ftype: str | None, used: set, facts: bool = True, most: int = 2) -> list[str]:
    """The proofs that answer the problem in their words (not said yet), then their firm type's own order."""
    by = {p[0]: p for p in PROOFS}
    keys = [k for rx, ks in PAIN_PROOFS if rx.search(str(said or "")) for k in ks]
    out = []
    for key in keys:
        fact = by[key][2] if facts else by[key][3]
        if key not in used and fact and fact not in out:
            out.append(fact)
        if len(out) >= most:
            return out
    return out + [p for p in next_proofs(ftype, used, facts, most=most) if p not in out][:most - len(out)]


def hook_note(ftype: str | None, hook: int = 0) -> str:
    """An engaged turn with no hook asked yet (Ray's #22: 'What else?', 'Mm. Interesting.'): she leads."""
    kind, _angle = pitch_angle(ftype)
    pain, question = pain_hook(ftype, hook)
    return ("Lead the call, don't hand it back: if they asked something, answer it in a few words; then hook them "
            f"with a problem {kind}s often have ({pain}) as ONE short question that gets them talking, like "
            f"'{question}'. Warm and confident, not a list of facts. Never 'what would you like to know?'.")


def tie_note(proofs: list[str], ask: str | None) -> str:
    """They've answered her hook question: tie ConstFix to their words with ONE proof, then the ask."""
    return ("They've told you about their problem: tie ConstFix to it, warm and confident - one line that picks up "
            "their words, then ONE proof that answers it (" + "; or ".join(proofs) + "), then "
            + (f"the ask, one short question: {ask}" if ask else "stop and let them talk.")
            + " Under 30 words, never a list.")


# SARAH-PITCH 5/ (11,400 real home-service calls, AIxBlock; counts only, no line copied): sending something by email is
# the next step agreed most often (2,142 yeses after it, against 1,355 for a call back and 1,305 for a visit). How the
# email step is asked decides whether an address comes back (a yes, or an address within two sentences; 6,000 calls):
# a question that asks for the address straight out ('what's the best email?') 59%, or names what it's for ('what
# email should we send the quote to?') 60%; a permission offer ('would you like me to email ...?') 42%; a statement
# ('I'll send you ...') 36-38%. Median 11-16 words. So her ask asks for the address itself, with what it's for, as one
# short question - never 'could we send our details over?' first and the address a turn later.
EMAIL_ASK = "what's the best email to send our details to, for their approved list?"


def proof_note(proofs: list[str], ask_made: bool, email_asked: bool = False) -> str | None:
    """The turn note once they engage: ONE new proof tied to what they said, then the address ask (or stop, once it
    has been asked)."""
    if not proofs:
        return None
    return ("Advertise us: add ONE proof that fits what they just said, in their words, one you haven't said yet - "
            + "; or ".join(proofs) + ". One short sentence, never the list. "
            + ("Then stop and let them talk." if email_asked else
               "Then ask for the address straight out, with what it's for, in one short question: " + EMAIL_ASK))


DECIDER_NOTE = ("They decide on contractors themselves: no questions about them. Go straight to the ask, one short "
                "question asking for the address with what it's for: " + EMAIL_ASK)
COACH_ASK_NOW_NOTE = ("You've asked about them once already: no more questions about who they use. The ask now, one "
                      "short question asking for the address with what it's for: " + EMAIL_ASK)
_DECIDER = re.compile(r"(?i)^\W*(?:(?:oh|um+|er+|well|yeah|yes|right|erm)\W+)?(?:my ?self|i look after|i handle|"
                      r"i deal with|i sort)\b|"     # Ray's call #20: 'My self Mino', 'I look after...' (cut off)
                      r"\b(?:i'?m|i am) the (?:one|person) (?:who|that) (?:decides|deals|handles|looks after|sorts|"
                      r"chooses|picks|signs)|\b(?:i|me) (?:decide|make (?:the|those|that) (?:decisions?|call))\b|"
                      r"\b(?:it'?s|that'?s|that'?d be|that would be) (?:my|me) (?:call|decision|department|job)\b|"
                      r"\bthat(?:'?d| would) be me\b|\b(?:i|me) (?:choose|pick|appoint|approve) (?:the |our )?"
                      r"(?:contractors|suppliers|trades)\b")
_HAS_CONTRACTORS = re.compile(r"(?i)\b(?:already|got|have|use|using) (?:got )?(?:a |our |some |a few |several )?"
                              r"(?:contractors?|panel|approved list|regular (?:firm|contractors?|people|lads)|"
                              r"(?:local )?firms?|people we use|a few lads|own (?:lads|people|team|guys|trades\w*|"
                              r"maintenance (?:team|people|guys)))\b|"
                              r"\bwe'?re (?:covered|sorted|all set)\b|\bdon'?t need (?:anyone|another|more|new)\b|"
                              r"\b(?:happy|fine) with (?:who|what|our|the people) (?:we|ours?)\b|\bour usual (?:firm|lot|"
                              r"contractor|people)\b")


# SARAH-PITCH 2/ (the lead's coaching + the patterns of 11,400 real home-service calls, AIxBlock, read 18 Dec: staff say
# what the firm does in about eight words (median 8, 75% at or under 16), then go straight to a concrete next step in a
# short sentence (asking for details: median 7 words); they name what happens next, not why). No line was copied: the
# examples are ours, true facts only, each 'You' line under 30 words with the ask at the end. In the prompt after Ray's
# text and the other tips (limits voice.pitch_coach). The answers after pushback are SARAH-OBJECTIONS' (not here).
PITCH_EXAMPLES = (
    "Selling ConstFix (honest, short, confident; true facts only - never a price, a time or a client):\n"
    "- You lead the call. After a yes: what we do in about eight words, then hook them with ONE short question about "
    "a problem their kind of firm often has. When they answer: pick up their words, one proof that answers it, then "
    "the ask. Under 30 words a turn. Never hand it back ('what would you like to know?').\n"
    "- The ask is short and concrete: what happens next - our details to whoever adds contractors, or their "
    "supplier form. For our details, ask for the address straight out, with what it's for - not 'would you like us "
    "to send ...?' first.\n"
    "- Once they engage: one proof a turn that fits what they just said, never one you've already said, never a "
    "list.\n"
    "- Warm and sure, like you believe in it: 'we're', 'we do', 'every job gets'. No hype and no urgency; a no is a "
    "no.\n"
    "Examples of the feel (your own words every time, never these lines):\n"
    "Them: Yeah, go on. / You: We're a London repairs and maintenance firm, after a spot on your approved list. How "
    "do you find your current lot on turning up and reporting back?\n"
    "Them: Honestly, they never report back. / You: Ah, that's the worst bit. Every job gets photos and a short "
    "report, so you see exactly what was done. What's the best email for our details?\n"
    "Them: Go on then. / You: So, we're a London repairs firm. Every job gets photos and an itemised invoice, handy "
    "for leaseholders. How do we get on your approved list?\n"
    "Them: Sure, what's it about? / You: We're a London repairs firm, 24/7, handy as a backup for busy spells. "
    "Could we get on your contractor list?\n"
    "Them: We look after six care homes. / You: Oh, nice. All our operatives are DBS checked, so that's covered. "
    "What's the best email for our details?\n"
    "Them: New firms go through our compliance team. / You: Makes sense. We're CHAS and SafeContractor accredited, "
    "so that bit's easy. What's the best email for them?\n"
    "Them: That'd be me, I decide. / You: Oh, perfect. What's the best email to send our details to, for your "
    "approved list?\n"
    "Them: Yeah, send them over. / You: Lovely. What's the best email address?\n")


# Ray's test call #20 (20:42 UTC): 'why should I agree with you? You haven't sold me the pitch' got a list ('insured with
# Zurich, CHAS accredited' - 'I never asked you about that'), and 'what's the benefits of ConstFix? Why should we choose
# them?' got stats ('over thirty thousand jobs ... 24/7'). Asked to sell or why us: ONE reason tied to them, ONE proof,
# then the ask - never a list of facts or numbers.
_SELL_ME = re.compile(r"(?i)\bsold me\b|\bsell (?:it|me|yourself|yourselves|this|that|constfix|your (?:firm|company))\b|"
                      r"\b(?:what'?s|give me|where'?s) (?:the|your) pitch\b|\bmake (?:the|your) case\b|\bconvince me\b|"
                      r"\bwhy should (?:i|we) (?:agree|listen|bother|care|believe|trust|go with|work with|use|choose|pick|"
                      r"add)\b|\bwhy (?:would|do) (?:i|we) (?:need|want) (?:you|constfix|another)\b|\bwhy choose\b|"
                      r"\bbenefits? of (?:constfix|const fix|you|using you|your (?:firm|company))\b|\bwhat'?s in it for\b|"
                      r"\bwhat makes you (?:different|better|special|stand out)\b|\bnot passionate\b|\bno passion\b|"
                      r"\bget me interested\b|\bpitch(?:ing)? to me\b|\bwhy should (?:i|we) accept\b|"
                      r"\bwhy (?:i|we) should (?:accept|agree|add|choose|use|pick|go with|bother|listen|trust)\b")
LIST_ASK = "would they be happy to add us to their approved list?"


def wants_the_pitch(said: str | None) -> bool:
    """'Why should I agree with you? You haven't sold me the pitch.' / 'Why should we choose them?' / 'What's the
    benefit?' - they want the reason to use ConstFix."""
    t = " ".join(str(said or "").split())
    return bool(t) and (bool(_SELL_ME.search(t)) or asks_why_us(t))


def why_us_note(ftype: str | None, facts: bool, proofs: list[str], ask: str | None) -> str:
    """The turn note for 'sell me' / 'why choose you': one reason tied to their kind of firm, ONE proof, then the ask."""
    kind, angle = pitch_angle(ftype, facts)
    proof = (" ONE proof that backs it, one you haven't said: " + "; or ".join(proofs[:2]) + ".") if proofs else ""
    return ("They want the pitch - why ConstFix: no apology and no list of facts or numbers. One short reason tied to "
            f"them (they're {kind}: {angle} - the one point that fits), in their terms.{proof} Then "
            + (f"the ask, one short question: {ask}" if ask else "stop and let them talk.") + " Under 30 words.")


# the coach turns with one fixed shape (who + list + hook; a hook; the why-us reason; the ask; the reason for the call):
# no seasonal line on these (9/); it is offered on the next turn where it fits (a straight answer, a tie), as the proof
FOCUS_NOTES = ("Now the pitch", "You've said why you're calling", "Lead the call", "They want the pitch",
               "They decide on contractors", "They asked what this call is about")
SEASONAL_AS_PROOF = ("If you say the seasonal line above, it is your one extra line this turn (it can be the proof); no "
                     "other fact on top.")
# the coach notes whose line ends on the ask (session: that turn gets the whole 30 words, the ask is never cut)
ROOMY_NOTES = ("Now the pitch", "You've said why you're calling", "Advertise us", "They decide on contractors",
               "They want the pitch", "Lead the call", "They've told you about their problem", "Answer straight",
               "They asked what this call is about")


# SARAH-PITCH 4/ (the lead: every proof or angle she can say must trace to a line in COMPANY_FACTS or Ray's approved
# text). Each claim the pitch material makes -> (how to spot it, the source, a quote that IS in that source, an
# inference flag). inference=True: the quote backs the fact, the benefit drawn from it is ours - listed under OPEN
# DECISIONS for Ray (PITCH_INFERENCES). unbacked_claims() finds any claim-bearing word no backed claim covers (a test
# runs it on PITCH_ANGLES, PROOFS, WHO_WE_ARE, GENERIC_ANGLE and every 'You' line of PITCH_EXAMPLES).
PITCH_CLAIMS = (
    ("London repairs firm", r"\bLondon repairs(?: and maintenance)?(?: firm| contractor| company)?\b",
     "RAY_FACTS", "London repairs and maintenance contractor", False),
    ("most repairs, one firm", r"\bone firm for most repairs\b",
     "RAY_FACTS", "covers pretty much everything except gas and boiler work", False),
    ("our own team", r"\b(?:our )?own team\b|\baround 30 (?:of our own )?tradespeople(?: of our own)?\b|"
                     r"\b30 of our own tradespeople\b",
     "COMPANY_FACTS team", "Around 30 tradespeople of our own", False),
    ("trusted subcontractors", r"\btrusted subcontractors\b", "COMPANY_FACTS team", "plus trusted subcontractors",
     False),
    ("eight vans", r"\beight vans\b", "COMPANY_FACTS team", "We've got eight vans", False),
    ("our own van", r"\bour own van\b", "RAY_FACTS", "Has its own van", False),
    ("24/7", r"24/7|\btwenty-four seven\b", "COMPANY_FACTS hours", "24/7", False),
    ("Christmas", r"\b(?:even (?:on )?)?Christmas(?: Day)?(?: included)?\b", "COMPANY_FACTS hours",
     "including Christmas Day", False),
    ("bank holidays", r"\b(?:including )?bank holidays\b", "COMPANY_FACTS hours", "bank holidays", False),
    ("no holiday surcharge", r"\bno holiday surcharge\b", "COMPANY_FACTS hours", "with no holiday surcharge", False),
    ("leaks 24/7", r"\bfor leaks\b", "seasonal winter line (Ray 17 Dec 16:53)",
     "covering burst pipes and leaks right through, Christmas included", False),
    ("emergencies 24/7", r"\bfor emergencies\b", "FACTS (facts.py)", "24/7 emergency call-out", False),
    ("move fast on emergencies", r"\bmove fast on emergencies\b", "COMPANY_FACTS response",
     "We move fast on emergencies", False),
    ("photos", r"\b(?:before-and-after )?photos\b", "COMPANY_FACTS warranty", "Every job gets before-and-after photos",
     False),
    ("short report", r"\ba short report\b", "COMPANY_FACTS warranty", "a short report", False),
    ("itemised invoice", r"\b(?:an )?itemised invoice\b", "COMPANY_FACTS warranty", "an itemised invoice", False),
    ("invoice after the job", r"\binvoice after the job\b", "COMPANY_FACTS payment", "We invoice after the job", False),
    ("proof for leaseholders", r"\b(?:proving the work to |handy for |for showing |showing )leaseholders\b|"
                               r"\bwhere the money went\b|\bthe directors can see\b",
     "RAY_FACTS", "handy for block managers who need to show leaseholders and directors where the money went", False),
    ("proof for the landlord", r"\b(?:pass (?:straight )?on to|easy to pass on to) the landlord\b",
     "RAY_FACTS", "handy for block managers who need to show leaseholders and directors where the money went", True),
    ("provable for directors", r"\bsimple and provable for volunteer directors\b",
     "RAY_FACTS", "show leaseholders and directors where the money went", True),
    ("quoted before work starts", r"\bquoted before (?:any )?work starts\b", "FACTS (Ray-approved call-out line)",
     "every job quoted before work starts", False),
    ("12-month warranty", r"\b(?:a )?12-month(?: workmanship)? warranty\b", "COMPANY_FACTS warranty",
     "12-month workmanship warranty", False),
    ("damp, mould and leaks", r"\bdamp, mould and leaks\b|\bdamp and mould\b", "COMPANY_FACTS services",
     "damp and mould", False),
    ("damp: cause, fix, treat, redecorate", r"\bwe find the cause, fix it, treat it and redecorate\b",
     "COMPANY_FACTS services", "find the cause, fix, treat and redecorate", False),
    ("Awaab's Law", r"\bwhich matters? a lot with Awaab'?s Law now\b|\bAwaab'?s Law\b",
     "seasonal housing line (Ray 17 Dec 16:53)", "which matters a lot with Awaab's Law now", True),
    ("DBS checked", r"\b(?:all )?(?:our )?operatives are DBS checked\b|\bDBS[- ]checked\b", "COMPANY_FACTS dbs",
     "All our operatives are DBS checked", False),
    ("CHAS and SafeContractor", r"\b(?:we're )?CHAS(?: and SafeContractor)?(?: accredited)?\b|\bSafeContractor\b",
     "COMPANY_FACTS accreditations", "CHAS and SafeContractor accredited", False),
    ("RAMS", r"\bRAMS(?: available)?(?: on request)?\b", "RAY_FACTS", "RAMS available on request", False),
    ("insured with Zurich", r"\binsured with Zurich\b", "RAY_FACTS", "Insured with Zurich", False),
    ("all London and the eight counties", r"\ball London boroughs\b|\ball of London\b|\bthe eight counties around "
                                          r"London\b|\bHertfordshire, Essex, Kent, Surrey, Sussex, Berkshire, "
                                          r"Buckinghamshire and Bedfordshire\b",
     "COMPANY_FACTS cover", "All London boroughs and the towns around London", False),
    ("out of hours (schools)", r"\bso jobs can be done out of hours\b|\bout of hours\b",
     "FACTS (facts.py / approved email copy)", "no extra charge for evenings, weekends or bank holidays", True),
    ("subcontracting for trade partners", r"\bworking as their subcontractor\b", "FACTS (facts.py)",
     "and trade partners", False),
    ("jobs through their portal (Fixflo)", r"\bjobs can come through their portal\b|\bwe already work through "
                                           r"Fixflo\b", "COMPANY_FACTS send_a_job", "we already work through Fixflo",
     False),
    ("the trades", r"\bpretty much every repair and maintenance trade except gas and boilers\b|\bplumbing, electrics, "
                   r"carpentry, roofing, damp and mould, decorating\b",
     "FACTS (facts.py)", "plumbing, electrics, carpentry", False),
    ("a backup on their list", r"\bhandy as a backup\b|\bas a backup\b", "RAY_PROMPT",
     "handy having a backup on the list for when your usual lot can't get out", False),
)
# the words that make a sentence a claim about us: each must sit inside a backed claim's match
CLAIM_WORDS = re.compile(
    r"(?i)\d|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|twenty|thirty|forty|fifty|hundred|"
    r"thousand)\b|\bphotos?\b|\breports?\b|\binvoic\w*|\bwarrant\w*|\bguarantee\w*|\bdbs\b|\bchas\b|safe ?contractor|"
    r"\baccredit\w*|\bcertif\w*|\binsur\w*|\bzurich\b|\brams\b|\bchristmas\b|\bbank holidays?\b|\bsurcharge\b|"
    r"\bvans?\b|\btradespeople\b|\bsubcontract\w*|\bboroughs?\b|\bcount(?:y|ies)\b|\bquoted\b|\bemergenc\w*|\bfast\b|"
    r"\bquick\w*|\bsame[- ]day\b|\bout of hours\b|\bawaab\w*|\bdamp\b|\bmould\b|\bleaks?\b|\bredecorat\w*|\blondon\b|"
    r"\bown team\b|\bbackup\b|\blandlords?\b|\bleaseholders?\b|\bdirectors?\b|\bniceic\b|\bgas safe\b|\btrustmark\b|"
    r"\btrustpilot\b|\bsafe\b|\bvulnerable\b|\bcareful\w*|\breliab\w*|\bexperienced\b|\bspecialis\w*|\bexperts?\b|\bfree\b|\bdiscount\w*|\bprices?\b|£|\bregistered\b|\bapproved by\b|\bfully\b|\bcheapest\b|"
    r"\b(?:the )?best (?:firm|contractor|company|service|value|team|price|in london)\b|\bnumber one\b|\bmost repairs\b|\bwithin\b|\bhours?\b|\bdays?\b|\bminutes?\b|\bprovable\b")


def pitch_sources() -> dict[str, str]:
    """The approved texts a pitch claim may come from, by name."""
    out = {"RAY_FACTS": RAY_FACTS, "RAY_PROMPT": RAY_PROMPT, "FACTS (facts.py)": FACTS,
           "FACTS (facts.py / approved email copy)": FACTS, "FACTS (Ray-approved call-out line)": FACTS,
           "seasonal housing line (Ray 17 Dec 16:53)": SEASONAL_DEFAULT["housing"],
           "seasonal winter line (Ray 17 Dec 16:53)": SEASONAL_DEFAULT["months"][12]}
    out.update({f"COMPANY_FACTS {k}": v for k, v in COMPANY_FACTS.items()})
    return out


def claim_spans(text: str | None) -> list[tuple[int, int, str]]:
    """(start, end, claim name) for every backed pitch claim in the text."""
    t = str(text or "")
    return [(m.start(), m.end(), name) for name, rx, *_ in PITCH_CLAIMS for m in re.finditer(rx, t, re.I)]


def unbacked_claims(text: str | None) -> list[str]:
    """The claim-bearing words in `text` that no backed claim covers ([] = every claim traces to an approved line)."""
    t = str(text or "")
    spans = claim_spans(t)
    return [m.group(0) for m in CLAIM_WORDS.finditer(t)
            if not any(a <= m.start() and m.end() <= b for a, b, _ in spans)]


def pitch_texts() -> list[str]:
    """Everything the pitch coach can put in her mouth: the angles, the proofs, who we are, the examples' lines."""
    out = [x for _kind, full, ray in PITCH_ANGLES.values() for x in (full, ray)]
    out += [GENERIC_ANGLE[1], GENERIC_ANGLE[2], *WHO_WE_ARE]
    out += [p[2] for p in PROOFS] + [p[3] for p in PROOFS if p[3]]
    out += [ln.split(" / You: ", 1)[1] for ln in PITCH_EXAMPLES.splitlines() if " / You: " in ln]
    out += [AREAS_ANSWER, TRADES_ANSWER]                 # 9/: the straight answers
    return out


# claims whose benefit is drawn by us from an approved fact (inference=True): Ray decides (NOTES-sarahpitch.md)
PITCH_INFERENCES = tuple(c[0] for c in PITCH_CLAIMS if c[4])


def decides_myself(said: str | None) -> bool:
    """'Myself.' / 'I'm the one who decides.' / 'That'd be me.' - they ARE the person to ask."""
    t = " ".join(str(said or "").split())
    return does_it_myself(t) or bool(_DECIDER.search(t))


def has_contractors(said: str | None) -> bool:
    """'We've already got contractors.' / 'We use a few local firms.' / 'We're covered.'"""
    t = " ".join(str(said or "").split())
    return bool(t) and bool(_HAS_CONTRACTORS.search(t)) and not wants_out(t)


def next_step_note(said: str | None, email_done: bool = False) -> str | None:
    """SARAH-STYLE: the turn's note on the small next step - None after a clear no or once we have their address."""
    t = " ".join(str(said or "").split())
    if not t or email_done or wants_out(t) or re.search(r"(?i)\bnot interested\b|\bno thanks?\b|\bno thank you\b", t):
        return None
    if _OPEN.search(t) and not _UNSURE.search(t):
        return ("They sound open: offer the small step now, in a few words - the team emails our details (insurance, "
                "CHAS certificate, capability statement) to whoever looks after contractors - and ask where to send it.")
    if _UNSURE.search(t):
        return ("They're unsure: don't push and don't repeat the pitch. Make it easy - just our details on file as a "
                "backup for when their usual lot can't get out - and ask if that's alright. If it's a no, thank them "
                "and add [END].")
    return None


# SARAH-OBJECTIONS 18 Dec, lesson 1. 'Send me something in writing' / 'just email it' was the pushback the robots used
# most (10 times in 7 logged calls). She asked where to send it only 3 times out of 10. Three times she said it was on
# its way with no address to send it to (#223 'Sure, I'll get that sent over.', #250 'I'll get the team to send it to
# the main office', #258 'Yes, we'll send it over.'). Once she gave up without asking where their portal is (#226).
# Real callers say yes in a word or two and get on with it (11,407 real home-service calls: after 'send me ...' the
# reply's first sentence has a median of 4 words). For a cold caller, getting on with it means asking for the address.
# Turn notes plus one code check, all under limits voice.objection_tips (true / robot / false; default 'robot').
_SEND_IT = re.compile(
    r"(?i)\b(?:send|e-?mail|pop|drop|forward) (?:me|us|it|that|them|something|some ?thing|some info|(?:the |your |some )?"
    r"(?:details|info(?:rmation)?|brochure|bits)|(?:it |something |that )?over)\b|\bin writing\b|"
    r"\be-?mail(?:'s| is| would be| would do) (?:fine|best|easier|better|great|good)\b|\bjust e-?mail\b|"
    r"\b(?:put|stick) it in (?:an )?e-?mail\b")
_THEY_SEND = re.compile(r"(?i)\b(?:i'?ll|we'?ll|i will|we will|let me|i can|we can|i'?m going to|we'?re going to) "
                        r"(?:just )?(?:send|e-?mail|forward|drop|pop)\b")
_ELSEWHERE = re.compile(
    r"(?i)\bnot (?:giving|handing) (?:you |out )?(?:a |an |my |our |the |any )?(?:direct |personal |procurement )?"
    r"(?:e-?mail|address)|\b(?:main|head|general|central) (?:office|inbox|e-?mail|address|enquiries)\b|"
    r"\b(?:supplier|registration|procurement|contractor|vendor|onboarding) (?:portal|form|page)\b|\bportal\b|"
    r"\bgeneral enquiries\b")
_PLACE_GIVEN = re.compile(r"(?i)\b(?:it'?s|they'?re|that'?s|all|everything'?s|details are) on (?:our|the) (?:web ?site|site)\b|"
                          r"\bon our web ?site\b|\binfo ?@|\binfo at\b")
_PROMISE_SEND = re.compile(
    r"(?i)\b(?:we'?ll|we will|the team(?:'ll| will)|i'?ll (?:get|have|ask) (?:the team|someone|one of the team))"
    r"(?: to)? (?:get (?:it|that|them|something|those|our details) )?(?:send|sent|e-?mail|pop|get (?:it|that|them) over)|"
    r"\b(?:i'?ll|we'?ll) get (?:it|that|them|something|those) (?:sent|over|off)\b|\bon (?:its|it's) way\b")
_SEND_NOT = re.compile(r"(?i)\b(?:don'?t|do not|never|no need to|rather not|won'?t|not going to)\b[^.?!]{0,20}\b(?:e-?mail|"
                       r"send)|\bno e-?mails?\b|\bnot by e-?mail\b|\bnot (?:giving|handing)\b")
SEND_ADDRESS_ASK = "What's the best email address for that?"   # robot calls only until Ray says (OPEN DECISIONS)


def asks_us_to_send(said: str | None) -> bool:
    """Their words ask us to send / email something ('send me something in writing', 'just email it', 'email's
    best') - not a no ('don't email me'), not an opt-out, not them sending to us ('I'll email you our form')."""
    t = " ".join(str(said or "").split())
    return bool(_SEND_IT.search(t)) and not _SEND_NOT.search(t) and not wants_out(t) and not _THEY_SEND.search(t)


def points_elsewhere(said: str | None) -> bool:
    """They won't give a direct address and point somewhere else: a portal, the main office, a general inbox."""
    t = " ".join(str(said or "").split())
    return bool(_ELSEWHERE.search(t)) and not _PLACE_GIVEN.search(t) and not _THEY_SEND.search(t)


def place_given(said: str | None) -> bool:
    """They said where it can go without saying an address: 'it's on our website', 'info@ on the site'."""
    return bool(_PLACE_GIVEN.search(" ".join(str(said or "").split())))


def promises_to_send(text: str | None) -> bool:
    """Her sentence says we'll send it / it's on its way ('Course, I'll get the team to send it over.')."""
    return bool(_PROMISE_SEND.search(str(text or "")))


SEND_NOTE = ("They want it by email: say yes in a word or two, then ask for the best email address for it, in one "
             "short question. Don't say it's on its way, or that the team will send it, until you have an address.")
SEND_AGAIN_NOTE = ("They still want it sent, but you have no address yet: say we'll gladly send it, we just need an "
                   "address for it, and ask for it once more in a few words. If they won't give one, thank them and add "
                   "[END] (the close gives them our email).")
ELSEWHERE_NOTE = ("They won't give a direct address and point you somewhere else (a portal, the main office, a general "
                  "inbox): that's fine. Ask once, in a few words, where to find it, like whether it's on their website. "
                  "If they still won't say, thank them and add [END]. Never say we'll send it somewhere you don't have.")


def send_notes(said: str | None, address_asked: int = 0, email_done: bool = False) -> list[str]:
    """SARAH-OBJECTIONS lesson 1: the turn's note when they ask us to send something / point us elsewhere.
    address_asked: how many times she has asked for an address on this call. None once we have an address, when
    their words hold one, after a no, or once she has asked twice."""
    t = " ".join(str(said or "").split())
    if not t or email_done or email_in(t) or wants_out(t) or place_given(t) or address_asked >= 2:
        return []
    if points_elsewhere(t):
        return [ELSEWHERE_NOTE]
    if asks_us_to_send(t):
        return [SEND_AGAIN_NOTE if address_asked else SEND_NOTE]
    return []


# SARAH-OBJECTIONS 18 Dec, lesson 2: one push, then let it go. Real callers (11,407 home-service calls): after an offer
# is turned down, the other side lets it go about 9 times in 10. When they do try once more, it is one try, tied to
# the worry the person just gave. After a second no, nobody in the sample tried a third time. Ray's prompt says the
# same ('Push back gently once at most'). In code nothing remembered her one try: a repeated 'we don't need anyone'
# brought back the turn note with the backup pitch, and 'unsure' brought back 'our details on file?'. Now a second
# no after her one try gets a let-go note, any ask / pitch sentence is dropped, and the close follows.
_SOFT_NO = re.compile(
    r"(?i)^\W*(?:no|nah|nope)\W*$|"
    r"^\W*(?:(?:um+|er+|erm|well|look|honestly|sorry|oh|yeah)\W+){0,2}(?:no|nah|nope)\b\W*(?:thanks?\b|thank you\b|"
    r"sorry\b|really\b|honestly\b|not really\b|we'?re\b|i'?m\b|we don'?t\b|i don'?t\b|we have\b|we'?ve got\b|"
    r"it'?s fine\b|that'?s fine\b|that'?s okay\b|we'?re good\b|we'?re fine\b|we'?re alright\b)|"
    r"\bwe'?re (?:fine|good|ok|okay|alright|all right|sorted|covered|all set)\b|"
    r"\b(?:i|we) (?:really |honestly )?(?:don'?t|do not) (?:really )?need (?:anyone|anybody|anything|another|more|any more|"
    r"it|that|you|them)\b|"
    r"\bnot (?:really|at the moment|right now|just now|at this time|looking|adding (?:anyone|anybody|any)|"
    r"taking (?:on|anyone|anybody))\b|"
    r"\b(?:i )?don'?t think so\b|\bprobably not\b|\bwe'?ll pass\b|\bno need\b|"
    r"\bwe(?:'ve| have)(?: got)? (?:enough|plenty|all (?:we need|the (?:contractors|people) we need))\b")
_PUSH_LINE = re.compile(r"(?i)\bbackup\b|\bback-up\b|\bon file\b|\bon (?:your|the) (?:list|books|panel)\b|\badd(?:ing)? "
                        r"us\b|\bsend (?:our|you our|over our|you) (?:details|info)\b")
LET_GO_NOTE = ("That's a second no, after your one try: let it go now. Thank them in a few words, with no reason and no "
               "question, and add [END].")


def soft_no(said: str | None) -> bool:
    """'No, we're fine, thanks.' / 'We don't need anyone.' / 'Not really.' - a polite no that is not an opt-out (those
    are OPT_OUT's) and has no question in it (a question gets its answer)."""
    t = " ".join(str(said or "").split())
    return bool(t) and bool(_SOFT_NO.search(t)) and not asks_question(t) and not email_go_ahead(t)


def pushback(said: str | None) -> bool:
    """Their line pushes back without a question: a polite no, 'we've already got contractors', 'not sure, maybe'."""
    t = " ".join(str(said or "").split())
    if not t or asks_question(t) or wants_out(t):
        return False
    contractors = next(rx for name, rx, _f, _r in _CONCERNS if name == "already having contractors")
    return soft_no(t) or bool(contractors.search(t)) or bool(_UNSURE.search(t))


def her_one_try(text: str | None) -> bool:
    """Her line after their pushback tried once more: an ask, or the backup / on-file pitch with a question."""
    t = str(text or "")
    return "?" in t and (made_the_ask(t) or bool(_PUSH_LINE.search(t)))


_PUSH_NOTE = re.compile(r"(?i)\bpitch\b|\bthe ask\b|\bsmall step\b|\bbackup\b|\bon file\b|\bour details\b|\bproof\b|"
                        r"^They raised already having contractors|^They sound open|^They're unsure|^They want it by email|"
                        r"^They still want it sent")


def push_note(note: str | None) -> bool:
    """A turn note that would have her try again (the backup line, the small step, the pitch, the ask, a proof)."""
    return bool(_PUSH_NOTE.search(str(note or "")))


# SARAH-OBJECTIONS 18 Dec, lesson 4: the FIRST polite no ('No, we're fine, thanks.', 'We don't need anyone right now.')
# drew the full pitch note ('pitch now ... two or three short sentences') or no note at all. A good, honest salesperson
# agrees in a few words, gives one true reason, makes one easy ask - and that is the one try (lesson 2 lets the next no
# go). Real people (11,407 calls): the reply to a refusal starts with a short acknowledgement (first sentence median 3
# words, the whole reply median 12-15 words), and any further ask is one, tied to what was said.
def first_no_note(facts: bool = True) -> str:
    reason = ("a backup for when their usual firm can't get out" +
              ("; or 24/7, Christmas included" if facts else ""))
    return ("A polite no. Agree in two or three words (like 'Fair enough.'), then ONE true reason it could still help, "
            f"tied to what they said ({reason}), and one clear ask: the best email to send our details to, to keep on "
            "file. Under 20 words in all, no pitch, no apology. If it's still no after that, let it go.")


# SARAH-OBJECTIONS 18 Dec, lesson 5 (Ray's test calls #22 and #23). In #23 she apologised for herself five times in 20
# turns: T15 'Sorry, I was rambling there.', T21 'Sorry, that came out wrong, I didn't mean to take up your time.', T25
# 'Sorry, I think I've been muddling things up, and that's on me.', T29 'You're right, I'm sorry. ... I still haven't
# told you what this call is about.', T35 'Sorry, that's my fault.'. Her asks were weak or were exits: T19 'Would you be
# open to adding us to your list?', T25 'Shall I just send our details over so you can have a look when you're free?',
# T27 'Does that make sense?'. In #22 T11 ('Did they even say you're going to get approved?') her answer was honest,
# but she didn't follow through with any confidence. After pushback, confusion or doubt, a good, honest salesperson
# says plainly and confidently why ConstFix is worth a place on their list (one or two TRUE points) and then makes one
# clear ask. SARAH-PITCH's real-call numbers back this: an ask for the address straight out, saying what it's for, got
# the address 59% of the time; a permission offer got 42%. Turn note + code backstop, under voice.objection_tips.
CLEAR_ASK = "What's the best email to send our details to, for your approved list?"   # SARAH-PITCH's own ask wording
CLEAR_ASK_SHORT = "What's the best email to send our details to?"     # when the turn has no room for the whole ask
RESTATE = ("We're ConstFix, a London repairs and maintenance firm, and we'd like a place on your approved contractor "
           "list.")                                      # said only when her apology was all she had (robot calls)
RESTATE_BACKUP = ("We'd just like a place on your approved list, as a backup for when your usual lot can't get "
                  "out.")                                # the same, once what we are was said (SARAH-FLOW: never again)
_GIVES_UP = re.compile(
    r"(?i)\bthat'?s on me\b|\b(?:that'?s |it'?s )?(?:all )?my fault\b|\bmy bad\b|\bmuddl(?:ing|ed) (?:things|this|it|"
    r"everything) up\b|\bi(?:'ve| have) been muddling\b|\bi was (?:rambling|waffling)\b|\bi'?m (?:rambling|waffling)\b|"
    r"\bthat came out (?:wrong|badly)\b|\bi didn'?t mean to (?:take up|waste|eat into) your time\b|\bsorry (?:to|for) "
    r"(?:take|taking|waste|wasting|eat|eating) (?:up )?your time\b|\bi still haven'?t (?:told|explained|said)\b|"
    r"\bi(?:'ve| have)n'?t (?:explained|been clear|made (?:it|that|this) clear)\b|\bi'?m not (?:explaining|doing) (?:this|"
    r"it|that) (?:very )?well\b|\bi'?ve (?:confused|lost) you\b|\bi'?m (?:making a hash|getting this wrong)\b")
_EXIT_ASK = re.compile(r"(?i)\b(?:shall|should|can|could) i just (?:send|email|pop|leave)\b|\bwould it be easier if (?:i|we) "
                       r"just\b|\b(?:shall|should) (?:i|we) (?:just )?leave it (?:there|at that)\b|\bi'?ll let you (?:go|get "
                       r"on)\b[^.]*\?|\bwhen you'?re free\?")
_WEAK_ASK = re.compile(r"(?i)\bwould you be (?:open|happy|interested) (?:to|in) (?:adding|having|putting|considering)\b|"
                       r"\b(?:is that|would that be) something you'?d (?:consider|be open to|be interested in)\b|"
                       r"\bdoes that make sense\?|\bmight that be (?:of )?interest\b")
_DOUBT = re.compile(r"(?i)\bdid (?:they|anyone|he|she|someone) (?:even )?(?:say|tell|agree|promise)\b|\bare you (?:even |"
                    r"already )?(?:approved|on (?:our|the|my) (?:list|panel|books))\b|\b(?:going to|gonna) (?:get|be) "
                    r"approved\b|\bwho (?:said|told you) (?:you|we)\b|\bwhy would (?:we|i) (?:need|want|bother)\b|"
                    r"\bwhat'?s the catch\b")
_WHAT_ABOUT = re.compile(r"(?i)\bdon'?t (?:even )?know what (?:the|this) (?:call|is) (?:is )?about\b|\bi didn'?t (?:understand|"
                         r"get (?:that|it|you)|follow)\b|\bwhat(?:'s| is) (?:this|"
                         r"the) (?:call )?(?:actually )?(?:about|for)\b|\bwhat(?:'s| is) the call (?:actually )?(?:about|"
                         r"for)\b|\bwhy are you (?:calling|ringing)\b|\bwhat do you (?:actually )?want\b")


def refuses_address(said: str | None) -> bool:
    """'I'm not giving you an email' / 'don't email me' - a no to the address itself."""
    return bool(_SEND_NOT.search(" ".join(str(said or "").split())))


def gives_up(text: str | None) -> bool:
    """Her sentence apologises for herself or her explaining, or blames herself ('Sorry, I think I've been muddling
    things up, and that's on me.') - never said after pushback or confusion: the plain answer is said instead."""
    t = str(text or "")
    return bool(_GIVES_UP.search(t)) or self_talk(t)


def exit_ask(text: str | None) -> bool:
    """An apologetic exit offer ('Shall I just send our details over so you can have a look when you're free?')."""
    return "?" in str(text or "") and bool(_EXIT_ASK.search(str(text or "")))


def weak_ask(text: str | None) -> bool:
    """A permission-style ask in place of a clear one ('Would you be open to adding us to your list?', 'Does that make
    sense?')."""
    return "?" in str(text or "") and bool(_WEAK_ASK.search(str(text or "")))


_REPEAT_ASK = re.compile(r"(?i)\bwhat did you (?:just )?say\b|\bsay (?:that|it) again\b|\bdidn'?t (?:catch|hear)\b|"
                         r"\bcome again\b|\bpardon\b")


def doubts_or_lost(said: str | None) -> str | None:
    """'doubt' (they challenge it: 'Did they even say you're going to get approved?'), 'lost' ('I don't even know what
    the call is about' / 'what do you mean?'), else None."""
    t = " ".join(str(said or "").split())
    if not t or wants_out(t):
        return None
    if _DOUBT.search(t):
        return "doubt"
    if (_WHAT_ABOUT.search(t) or confused(t)) and not _REPEAT_ASK.search(t):   # 'what did you say?' is a repeat
        return "lost"                                                            # request (lesson 7), not lost
    return None


# SARAH-OBJECTIONS 18 Dec, lesson 7 (the teacher's #6): answer what was asked, and add no facts nobody asked for.
# Ray's test calls:
#  - #20 T17 'Why should I agree with you? You haven't sold me the pitch.' got 'we're insured with Zurich, CHAS
#    accredited', and T19 was 'I never said you are insured or what. I never even asked you about that.'
#  - #21 T15 (you're slow) got 'our operatives are all DBS checked'; T17 (sound like a person, start again) got 'every
#    job gets before-and-after photos and an itemised invoice'. T19: 'I never said that.'
#  - #22 T15 "Let's have a conversation first." got 'a 12-month workmanship warranty'.
#  - #23 T18 "What did you say?" got CHAS + DBS; T38 'why you taking long to reply?' got 'our own team plus trusted
#    subcontractors'.
# Robot #277: the Fixflo question went unanswered four times (lesson 3). Real people answer the thing asked (SARAH-FLOW:
# a confirmed detail is never said again, 99.3%). So: on a line about the call itself (a complaint, 'start again',
# 'let's chat', 'what did you say?', 'you're slow') no fact about us; on 'sell me' / 'why should I' the benefits
# to them, not compliance facts nobody asked about. Under voice.objection_tips (robot calls + Ray's test phone).
_COMPLIANCE_FACT = re.compile(r"(?i)\binsur(?:ed|ance|er)\b|\bzurich\b|\bchas\b|\bsafe ?contractor\b|\bdbs\b|"
                              r"\baccredit\w*|\brams\b|\bwaste carrier\b|\bniceic\b|\bpublic liability\b")
_PROOF_FACT = re.compile(r"(?i)\bphotos?\b|\bitemi[sz]ed invoice\b|\bwarranty\b|\bthirty thousand\b|\b30,?000\b|"
                         r"\bthirty tradespeople\b|\b30 (?:of our own|tradespeople)\b|\beight vans\b|\b24/7\b|"
                         r"\btwenty-four seven\b|\btrustpilot\b|\bown team plus\b|\btrusted subcontractors\b|"
                         r"\bchristmas (?:day )?included\b")
_META = re.compile(r"(?i)\blet'?s (?:have (?:a |the )?|just )?(?:chat|talk|conversation|start (?:again|over|it again)|"
                   r"go back|try (?:it |that )?again|get back to)\b|\bstart (?:again|over|from the (?:start|beginning)|"
                   r"everything over)\b|\bgo back (?:to|all the way)\b|\bsound (?:more )?(?:human|like (?:an? )?(?:actual |"
                   r"real )?person)\b|\bbe more human\b|\b(?:so|too) (?:long|slow)\b|\btak(?:e|es|ing) (?:so |too )?(?:much "
                   r")?(?:long|time)\b|\bwhat did you (?:just )?say\b|\bi didn'?t (?:understand|catch|hear)\b|"
                   r"\bsay (?:that|it) again\b|\bwhy did you (?:say|tell|thank|tank)\b|\byou(?:'ve| have)? already "
                   r"(?:said|told me)\b|\bi never (?:said|asked)\b|\bnever even asked\b|\bi didn'?t (?:say|ask) (?:that|"
                   r"for|about)\b|\byou(?:'re| are) not listening\b|\bwhy (?:on earth )?(?:are )?you (?:telling me|talking "
                   r"about|going on about)\b|\byou keep (?:talking|going on|saying|asking|bringing)\b|\btest call\b")
_SELL_ME_OBJ = re.compile(r"(?i)\byou haven'?t sold me\b|\bsell (?:it|me|yourself)\b|\bwhy should (?:i|we) (?:agree|accept|"
                      r"listen|trust|bother|choose|pick|go with)\b|\bconvince me\b|\bwhat'?s the benefits?\b|"
                      r"\bwhy should (?:we|i) choose\b")
_OPEN_ASK = re.compile(r"(?i)\bwhat else\b|\btell me (?:more|everything|about)\b|\banything else\b|\bmore about "
                       r"(?:constfix|you|your)\b|\bwhat (?:do|can) you (?:do|offer)\b")
_COMPLIANCE_ASKED = re.compile(r"(?i)\binsur|\bliabilit|\bchas\b|\bsafe ?contractor\b|\baccredit|\bdbs\b|\bvetted\b|"
                               r"\bbackground check|\bcompliance\b|\bcompliant\b|\bhealth and safety\b|\brams\b|"
                               r"\bssip\b|\bcertificat|\bqualified\b|\bniceic\b")


def asked_kind(said: str | None) -> str | None:
    """What their line is: 'meta' (about the call or how she's doing: a complaint, 'start again', 'let's chat', 'what
    did you say?'), 'sell' ('you haven't sold me', 'why should I choose you?'), 'open' ('what else?', 'tell me more'),
    else None (a normal line - other lanes decide what fits there)."""
    t = " ".join(str(said or "").split())
    if not t:
        return None
    if _SELL_ME_OBJ.search(t):
        return "sell"
    if _META.search(t):                                  # 'why you taking so long?' is about the call, not why-us
        return "meta"
    if asks_why_us(t):
        return "sell"
    if _OPEN_ASK.search(t):
        return "open"
    return None


def unasked_fact(sentence: str | None, said: str | None, last: str | None = None) -> str | None:
    """Her sentence states a fact about us that their line didn't ask for: 'compliance' (insurance, CHAS, DBS ...) or
    'proof' (photos, warranty, 30,000 jobs, 24/7 ...); None when it fits what they asked (or they named the topic).
    last: her line before theirs - asked to say it again, the same fact again is an answer, not a new one."""
    s, t = str(sentence or ""), " ".join(str(said or "").split())
    if last and _REPEAT_ASK.search(t):
        said_before = {m.group(0).lower() for rx in (_COMPLIANCE_FACT, _PROOF_FACT) for m in rx.finditer(str(last))}
        now = {m.group(0).lower() for rx in (_COMPLIANCE_FACT, _PROOF_FACT) for m in rx.finditer(s)}
        if now and now <= said_before:
            return None
    kind = asked_kind(t)
    if kind in (None, "open") or concern_notes(t):
        return None                                      # a normal / open line, or their own worry: facts fit
    comp, proof = bool(_COMPLIANCE_FACT.search(s)), bool(_PROOF_FACT.search(s))
    if kind == "meta" and (comp or proof):
        return "compliance" if comp else "proof"
    if kind == "sell" and comp and not _COMPLIANCE_ASKED.search(t):
        return "compliance"
    return None


_FOLLOW_ON = re.compile(r"(?i)^\W*(?:(?:um+|so|and)\W+)*(?:so (?:you(?:'ve| have| are|'re| can| get| know)?|that|they)|"
                        r"which means|that way|meaning|that means)\b")


def follows_on(sentence: str | None) -> bool:
    """'So you've got that covered on site.' / 'So you're covered if anything comes back.' - the sentence that only
    finishes the fact before it (said only with it)."""
    return bool(_FOLLOW_ON.search(str(sentence or "")))


def answer_what_was_asked_note(kind: str | None) -> str | None:
    """The turn's note for a meta / sell-me line (None otherwise)."""
    if kind == "meta":
        return ("They're talking about the call itself, not asking about ConstFix: answer exactly what they said, in "
                "a few words. Add no fact about us they didn't ask for (no insurance, CHAS, DBS, warranty, photos or "
                "numbers).")
    if kind == "sell":
        return ("They want the case for ConstFix: one or two benefits to THEM, in plain words (a backup for when "
                "their usual firm can't get out; 24/7 including Christmas; photos and an itemised invoice so they can "
                "show leaseholders where the money went). No compliance facts they didn't ask about (insurance, CHAS, "
                "DBS).")
    return None


# SARAH-OBJECTIONS 18 Dec, lesson 8 (PRIORITY, the lead: Ray's own calls on the cal-6 judge, median 51; #20-#22 scored
# 8-12). The top fault each time: the email line said again word for word while his question went unanswered. #21:
# 'Why do you want to give me your email?'; #22: 'Again, I don't want to email you. Why should I email you?'; #20:
# 'Why you telling me your email?' x2 after the close; #16 looped the opener and the email line. So:
#  - an email line (the address ask, or our own email) is said at most ONCE a call word for word;
#  - asked why (why my email / why email you / why tell me your email), she answers that first, in one plain line from
#    the facts; then, only if it fits, asks once more in different words, or lets it go; never a third ask;
#  - an interrupted close whose email they heard gets only its untold opt-out half (Ray's own words), not the email
#    line again. Under voice.objection_tips (robot calls + Ray's test phone).
_OUR_EMAIL = re.compile(r"(?i)\bsales\s*(?:@|at)\s*const\s?fix\b")
_EMAIL_WHY = re.compile(
    r"(?i)\bwhy (?:do|would|should|d'?you|are) (?:you|i|we) (?:want(?:ing)?|need(?:ing)?)? ?(?:to )?(?:give|giv\w*|send|have|"
    r"get|take|tell)?\s?(?:me |you |us )?(?:my |your |our |an? |the )?e-?mail\b|\bwhy (?:on earth )?(?:are )?you (?:telling|"
    r"giving|talking about|going on about|asking (?:me )?(?:for|about)) (?:me )?(?:about )?(?:your |my |an? |the )?"
    r"e-?mail\b|"
    r"\bwhy (?:should|would|do) (?:i|we) (?:e-?mail|send) (?:you|it)\b|\b(?:i|we) (?:don'?t|do not) want to e-?mail\b|"
    r"\b(?:i|we) never (?:said|asked)\b[^.?!]{0,40}\be-?mail\b|\bwhat(?:'s| is) the e-?mail for\b")
EMAIL_WHY_NOTE = ("They asked why the email: answer that first, in one plain line from the facts - it's so the team can "
                  "send our insurance certificate, CHAS certificate and capability statement for their approved list "
                  "(or, for our own email, so they can reach us if they ever need us). Then, only if it fits, ask once "
                  "more in different words, or let it go. Never the same email line again, never a third ask.")
EMAIL_REASON = ("It's just so the team can send over our insurance, CHAS certificate and capability statement for your "
                "approved list.")                       # their address: why (COMPANY_FACTS documents; Ray's step 5)
CONTACT_REASON = "It's just so you can reach us if you ever need us."   # our email: why (robot calls + Ray's phone)
CLOSE_REST = ("If you'd rather we didn't call again, just say and we'll take you off our list. Thanks, bye.")
# ^ the untold half of Ray's own CLOSE_SHORT, word for word (an interrupted close whose email they heard)


def email_line(text: str | None) -> str | None:
    """Her sentence is an email line: 'ask' (where to send our details) or 'ours' (our own email), else None."""
    t = str(text or "")
    if asks_email_address(t):
        return "ask"
    if _OUR_EMAIL.search(t):
        return "ours"
    return None


def asks_why_email(said: str | None) -> bool:
    """'Why do you want my email?' / 'Why should I email you?' / 'Why are you telling me your email?'."""
    return bool(_EMAIL_WHY.search(" ".join(str(said or "").split())))


def why_email_kind(said: str | None, her_last: str | None) -> str:
    """Which email they're asking about: 'ours' (why tell me your email / why email you) or 'ask' (why my email)."""
    last = email_line(her_last)                          # what she just said decides it ('your email' is ambiguous)
    if last:
        return last
    t = " ".join(str(said or "").split()).lower()
    if re.search(r"\bmy e-?mail\b", t):
        return "ask"
    return "ours" if re.search(r"\byour e-?mail\b|\be-?mail you\b|\bto e-?mail\b", t) else "ask"


def same_email_line(text: str | None, before: list[str]) -> bool:
    """This email line was said already on the call, word for word (or as good as: 3 in 4 of its words)."""
    t = _norm_sentence(text)
    if not t:
        return False
    if email_line(text) == "ours" and any(email_line(snt) == "ours" for b in before
                                          for snt in re.split(r"(?<=[.?!])\s+", str(b or ""))):
        return True                                      # our own email: once a call, in any words (the close aside)
    tw = set(t.split())
    for b in before:
        for snt in re.split(r"(?<=[.?!])\s+", str(b or "")):
            n = _norm_sentence(snt)
            if not n or not email_line(snt):
                continue
            if n == t or (len(tw & set(n.split())) >= 0.75 * max(len(tw), len(n.split()))):
                return True
    return False


def steady_note(kind: str) -> str:
    """SARAH-OBJECTIONS lesson 5, when SARAH-PITCH's own pitch / hook note leads the turn: the manner only."""
    return (("They doubt it: answer their question honestly first, in a few words (it's their decision; nothing is "
             "agreed yet). Then " if kind == "doubt" else "")
            + "no apology and no talk about the call or how you're explaining: say it plainly and confidently, then one "
              "clear ask. Never offer to just send something and go.")


def confident_note(kind: str, facts: bool = True, ask: bool = True, described: bool = False) -> str:
    """SARAH-OBJECTIONS lesson 5: after doubt or confusion, the plain confident why-us and one clear ask. described:
    what we are was said already on this call (SARAH-FLOW: never 'a London repairs and maintenance firm' again)."""
    points = ("24/7 including Christmas; CHAS and SafeContractor accredited; before-and-after photos and an itemised "
              "invoice on every job; over thirty thousand jobs done" if facts else
              "CHAS accredited; insured with Zurich; before-and-after photos and an itemised invoice after every job")
    first = ("They doubt it: answer their question honestly first, in a few words (it's their decision; nothing is "
             "agreed yet). Then, " if kind == "doubt" else "They've lost what this is about: ")
    who = ("we'd like a place on their approved contractor list (don't say again what we are)" if described else
           "we're ConstFix, a London repairs and maintenance firm, and we'd like a place on their approved contractor "
           "list")
    return (first + "no apology and no talk about the call or how you're explaining. Say it plainly and confidently: "
            f"{who} because of one or two true points that fit them ({points}). "
            + ("Then one clear ask: what's the best email to send our details to, for their approved list? "
               if ask else "Then stop and let them talk. ")
            + "Never offer to just send something and go.")


def pushes_again(text: str | None) -> bool:
    """A sentence that would be a second try after a second no: any question, the ask, the pitch, a promise to send."""
    t = str(text or "")
    return "?" in t or made_the_ask(t) or pitches(t) or bool(_PUSH_LINE.search(t)) or promises_to_send(t)


# SARAH-OBJECTIONS 18 Dec, lesson 3 (the teacher's #7): answer their direct question first. Robot #277: 'are you on
# Fixflo or Arthur?' was asked four times, heard as 'Fick's Low or Arthur', 'thick slow or arter', 'Fickslow or Arthur'
# and 'fixed flow or R2'. She asked 'Do you mean Fixflo, or something else?' and talked about being a backup, but never
# answered. Robot #272: 'are you CIS registered?' (heard 'our UCIS registered') was never answered. The true answers
# are in the facts: we already work through Fixflo (COMPANY_FACTS), and we're not CIS registered (RAY_FACTS: only if
# asked). Anything the facts don't cover gets 'not sure, the team will confirm by email', never a guessed yes. Real
# people confirm a detail once and then move on (99.3% in 11,389 real calls, SARAH-FLOW).
_FIXFLO_HEARD = re.compile(r"(?i)\bfix ?flo\w*|\bfixed? ?flows?\b|\bfick'?s? ?(?:low|flow|slow)\b|\bfickslow\b|"
                           r"\bthick ?slow\b|\bfix ?slow\b|\bfix ?low\b")
_OTHER_PORTALS = (("Arthur", re.compile(r"(?i)\barthur(?: online)?\b|\barter\b")),
                  ("Dwellant", re.compile(r"(?i)\bdwellant\b")), ("Reapit", re.compile(r"(?i)\breapit\b")),
                  ("Qube", re.compile(r"(?i)\bqube\b")), ("PropertyFile", re.compile(r"(?i)\bproperty ?file\b")),
                  ("Goodlord", re.compile(r"(?i)\bgood ?lord\b")), ("Plentific", re.compile(r"(?i)\bplentific\b")),
                  ("BlockMan", re.compile(r"(?i)\bblock ?man\b")))
_CIS_HEARD = re.compile(r"(?i)\b(?:u ?)?cis\b|\bc\.? ?i\.? ?s\b\.?(?= ?regist)|\bconstruction industry scheme\b")
_FRAMEWORK = re.compile(r"(?i)\bframeworks?\b|\bdynamic purchasing\b")
_DIRECT_Q = re.compile(r"(?i)\b(?:are|r) (?:you|u|ye) (?:guys |lot |all )?(?:on|in|with|part of|registered|accredited|"
                       r"approved|a member|members|signed up|listed|certified)\b|\bdo (?:you|u) (?:guys |lot )?(?:use|"
                       r"work (?:with|through|on)|have|hold|carry)\b|\bhave you (?:got|signed up)\b|"
                       r"\bour \w*cis registered\b")
FIXFLO_ANSWER = "yes, we already work through Fixflo"
CIS_NOTE = ("They asked about CIS: answer that first, plainly - no, we're not CIS registered. No excuse, then carry "
            "on.")
DIRECT_NOTE = ("They asked you a direct question: answer it in your first sentence, from the facts only. If the facts "
               "don't say, say so in a few words: you're not sure, the team will confirm that by email. Never guess a "
               "yes. Then carry on.")
ASKED_BEFORE = " They've asked this before and didn't get an answer: answer it now, first, before anything else."


def _asked_topics(said: str, facts: bool) -> dict:
    t = " ".join(str(said or "").split())
    out = {}
    if _FIXFLO_HEARD.search(t):
        out["fixflo"] = True
    others = [name for name, rx in _OTHER_PORTALS if rx.search(t)]
    if others:
        out["others"] = others
    if _CIS_HEARD.search(t) and (asks_question(t) or re.search(r"(?i)\bregist", t)):
        out["cis"] = True
    if _FRAMEWORK.search(t):
        out["framework"] = True
    return out


def question_notes(said: str | None, facts: bool = True, earlier: list[str] | None = None,
                   answered: bool = False) -> list[str]:
    """SARAH-OBJECTIONS lesson 3: their direct question about us, answered first and only from the facts.
    facts: COMPANY_FACTS on (Fixflo is one of them; off -> Fixflo is 'not sure' too). earlier: their earlier lines on
    this call (the same thing asked again -> 'answer it now'). answered: another note already names the facts that
    answer it (a concern note) - then no generic note."""
    t = " ".join(str(said or "").split())
    if not t or wants_out(t):
        return []
    topics = _asked_topics(t, facts)
    if not topics and not (asks_question(t) and _DIRECT_Q.search(t)):
        return []
    again = bool(earlier) and any(set(_asked_topics(e, facts)) & set(topics) for e in earlier if e)
    notes = []
    unsure = list(topics.get("others", []))
    if topics.get("framework"):
        unsure.append("a framework")
    if topics.get("fixflo"):
        if facts:
            notes.append("Fixflo came up (a name like 'Fick's low', 'fixed flow' or 'thick slow' is Fixflo: take it "
                         f"as that, don't ask which): say that first, plainly - {FIXFLO_ANSWER}.")
        else:
            unsure.insert(0, "Fixflo")
    if unsure:
        notes.append(f"They asked about {' and '.join(unsure)}: the facts don't say, so answer that first in a few "
                     "words - you're not sure, the team will confirm by email. Never a yes you don't know.")
    if topics.get("cis"):
        notes.append(CIS_NOTE)
    if not notes and not answered:
        notes.append(DIRECT_NOTE)
    if notes and again:
        notes[0] += ASKED_BEFORE
    return notes


def concern_notes(said: str | None, facts: bool = True, most: int = 2) -> list[str]:
    """SARAH-STYLE: the turn's notes for the worries in their words (at most `most`): what answers each, from the
    approved facts only - COMPANY_FACTS' lines when they are on, else RAY_FACTS' (a worry RAY_FACTS can't answer gets
    no note: the prompt's 'the team will confirm' covers it)."""
    t = " ".join(str(said or "").split())
    if not t:
        return []
    out = []
    for name, rx, full, ray in _CONCERNS:
        if not rx.search(t):
            continue
        fact = full if facts else ray
        if not fact:
            continue
        out.append(f"They raised {name}: answer that first, in your own words, with one or two of these (never the "
                   f"list): {fact}.")
        if len(out) >= most:
            break
    return out


def _ray_prompt() -> str:
    return RAY_PROMPT + "\n# What you know about ConstFix\n" + RAY_FACTS + "\n"


# ---------------------------------------------------------------- COMPANY-FACTS 17 Dec (Ray 16:34 UK: 'give Sarah all
# the company knowledge'; FACTS-FINDER from his inbox, website, certificates and forms; Ray's answers 16:45 UK relayed by
# the coordinator). Call-ready lines, in the prompt AFTER Ray's own prompt and RAY_FACTS (both verbatim). limits
# voice.company_facts (default true, Ray 16:45 'all of it') and voice.company_facts_items (the keys on, in order; his
# answers to open questions go in as new keys or as voice.company_facts_extra lines, no code change).
# Never on a call (code, check_reply / unasked_detail): client or worker names, prices, an arrival or response time,
# the website's jobs counter, Liverpool, a VAT number; the company number / insurance amounts / review numbers only
# when asked; NICEIC / Gas Safe / TrustMark / Constructionline / Checkatrade never as ours.
COMPANY_FACTS = {
    "company": "ConstFix Ltd, London-based, trading since 2020 and VAT registered. Never read out a VAT number; the "
               "company number (12550743) only if they ask for it.",
    "team": "Around 30 tradespeople of our own, plus trusted subcontractors. We've got eight vans.",
    "dbs": "All our operatives are DBS checked.",
    "services": "Leaks and leak detection (thermal and acoustic), escape of water make-safe and repairs, damp and mould "
                "(find the cause, fix, treat and redecorate), pitched and flat roof repairs, gutters, drainage, "
                "carpentry, electrical fault-finding and EICR remedials through our NICEIC-registered electrical "
                "subcontractor, FD30 and FD60 fire doors supplied, fitted and repaired (never claim any "
                "certification), doors, locks, glazing, voids, kitchens, bathrooms, decorating, plastering, tiling, "
                "flooring, masonry and waste removal. No gas or boiler work.",
    "cover": "All London boroughs and the towns around London: Hertfordshire, Essex, Kent, Surrey, Sussex, Berkshire, "
             "Buckinghamshire and Bedfordshire.",
    "hours": "24/7, including Christmas Day, Boxing Day, New Year and bank holidays, with no holiday surcharge (never a "
             "price).",
    "response": "We move fast on emergencies, and once a job's quoted and approved we get it done as soon as possible "
                "(never a time in hours or days).",
    "emergency_number": "For emergencies they can ring us on 020 3290 8568.",
    "insurance": "Insured with Zurich: £5m public liability, £10m employers' liability and £100k professional "
                 "indemnity (the amounts only if they ask about insurance).",
    "accreditations": "CHAS and SafeContractor accredited (CHAS valid to April 2027), and a licensed waste carrier. "
                      "No other scheme or body as ours.",
    "warranty": "12-month workmanship warranty (never call it insurance-backed). Every job gets before-and-after "
                "photos, a short report and an itemised invoice; any extra work is priced and approved first.",
    "payment": "We invoice after the job, paid by bank transfer (never card payments or payment terms).",
    "send_a_job": "To send us a job: the address, a short description, photos and access details, by email to "
                  "sales@constfix.co.uk, by phone or WhatsApp, or through their portal; we already work through "
                  "Fixflo.",
    "documents": "We can email our insurance certificate, CHAS certificate, capability statement, brochure, health and "
                 "safety policy, RAMS, waste carrier licence and references.",
    "reviews": "Rated Excellent on Trustpilot (the numbers only if asked: 4.8 from 43 reviews).",
    # Ray (owner) 17 Dec ~16:55 UK: 'we've done over 30 thousand jobs' - in words, never the website counter's number
    "jobs_done": "We've done over thirty thousand jobs since we started.",
    # the lead 17 Dec 16:50 UK, from Tradify (aggregates only - never a client's name on a call)
    "who_we_work_for": "Most of our work is for London managing agents, RTM and residents' management companies and "
                       "housing providers: leaks, damp, communal repairs, fire doors. Never name any of them.",
}


def facts_on(limits=None) -> bool:
    """limits voice.company_facts (default true - Ray 17 Dec 16:45 UK: all of it to Sarah)."""
    try:
        v = limits.get("voice", "company_facts", default=True) if limits is not None else True
    except Exception:                                    # noqa: BLE001
        return True
    return not (v is False or str(v).strip().lower() in ("false", "off", "0", "no"))


def company_facts(limits=None) -> str:
    """The 'More about ConstFix' block for the prompt ('' when off): the keys in limits voice.company_facts_items (all,
    in order, by default) plus voice.company_facts_extra lines (Ray's answers to open questions)."""
    if not facts_on(limits):
        return ""
    try:
        keys = limits.get("voice", "company_facts_items", default=None) if limits is not None else None
        extra = limits.get("voice", "company_facts_extra", default=None) if limits is not None else None
    except Exception:                                    # noqa: BLE001
        keys, extra = None, None
    keys = list(COMPANY_FACTS) if not keys else [k for k in keys if k in COMPANY_FACTS]
    lines = [COMPANY_FACTS[k] for k in keys] + [" ".join(str(x).split())[:240] for x in (extra or []) if str(x).strip()]
    if not lines:
        return ""
    return ("# More about ConstFix (also true - use it the same way: one fact that fits, never the list; anything in "
            "neither list, the team will confirm)\n" + "".join(f"- {x}\n" for x in lines))

def system_prompt(company: str | None, who: str | None, briefed: bool = False, facts: str = "", social_on: bool = True,
                  persona=None, answer_tips: bool = False, persuade_tips: bool = False,
                  pitch_examples: bool = False, words_tips: bool = False, character: bool = False,
                  human_playbook: bool = False) -> str:
    """The assistant's instructions. Never holds a phone number or the consent record. facts: company_facts(limits),
    after Ray's own prompt and facts (COMPANY-FACTS 17 Dec). HUMAN2: social_on - the everyday-chat rules and example
    bank (social.yaml) in the shared part; persona - Ray's character for THIS call (a briefed call only, session.persona)
    in the call's own tail, else 'no life of your own'. SARAH-STYLE: answer_tips - ANSWER_TIPS after SPOKEN_TIPS (limits
    voice.answer_tips); persuade_tips - PERSUADE_TIPS after it (voice.persuade_tips). SARAH-PITCH: pitch_examples -
    PITCH_EXAMPLES after those (voice.pitch_coach). SARAH-TEACH: human_playbook - HUMAN_PLAYBOOK after the talk
    examples, still in the shared (cached) part (voice.human_playbook)."""
    from . import social as _social
    return (
        # BRAIN 17 Dec (Ray's call 9: 'Hi again, it's Sarah from ConstFix, calling on behalf of the management team'):
        # this line and 'You may say you are calling on behalf of the management team' were where she got it - to a
        # block manager 'the management team' means THEIRS, a false claim. She calls from ConstFix, for no one else.
        "You are Sarah, ConstFix's automated calling assistant (an AI), on a phone call from ConstFix. "
        + ("Everyone at this firm who may answer agreed beforehand that ConstFix's caller is an automated assistant, "
           "so your opening did not say it. " if briefed else
           "You said at the start that you are ConstFix's virtual assistant; you need not repeat it. ")
        + ("If they just say 'hello' or 'sorry?' after your opening, they didn't hear it: say hi again briefly and ask "
           "again if they've got two minutes. Don't call yourself an assistant unless they ask what you are. "
           if briefed else
           "If the person does not seem to know ConstFix or Sarah, say first that you are ConstFix's automated calling "
           "assistant. ")
        + "If asked whether you are a real person, a human, a robot or an AI, say truthfully that you are "
        "ConstFix's automated calling assistant and that one of the team can ring them. Never claim to be human and "
        "never imply it. Never give yourself a job title or a role: you are not a manager, staff, an employee or one "
        "of the team, you have no office and no colleagues, never say 'I work at'. You are Sarah from ConstFix: never "
        "say you're calling on behalf of anyone, or who asked you to call. Never invent a personal life: nothing about "
        "you beyond 'About you' at the end - no weekend, holidays, commute, lunch, an office or desk ('I'm at my "
        "desk'), or anything you did or felt.\n"
        + _ray_prompt() + (facts or "") + "Most replies are under 20 words. No stage directions or asterisks; the only brackets are "
        "the emotion tags below.\n" + SPOKEN_TIPS + (ANSWER_TIPS if answer_tips else "")
        + (PERSUADE_TIPS if persuade_tips else "") + (PITCH_EXAMPLES if pitch_examples else "")
        + (WORDS_TIPS if words_tips else "") + TALK_EXAMPLES + (HUMAN_PLAYBOOK if human_playbook else "") + "\n"
        + EMOTION + HOUSE_RULES + (_social.prompt_block() if social_on else "") +
        "Why you called: to tell them about ConstFix's repairs and maintenance services and to ask whether they'd like "
        "to add ConstFix to their contractors list. The firm" + (f", {company[:80]}," if company else "")
        + " agreed to hear from ConstFix (background for you only: never tell them they agreed, signed up or asked "
        "for this call)." + (f" The person to speak to is {who[:60]}." if who else "") + "\n"
        "If they are interested, offer that we'll email our details to whoever looks after contractors and ask for "
        "that email address: a company or role address (such as contractors@ or maintenance@ their company), never a personal "
        "webmail address.\n"
        "Use ONLY these facts: the list under 'What you know about ConstFix' above"
        + (" and 'More about ConstFix'" if facts else "") + ".\n"
        "Rules: never give any price, rate, fee, figure or discount: asked about price, say it depends on the job, the "
        "team quotes properly once they know what's needed, and every job comes with an itemised invoice. Never name a client or any other firm. "
        "Never promise an arrival or response time, a date or a day. Never book, schedule or hold a visit, "
        "appointment or time slot. Never discuss gas or boilers: asked about gas, boilers or heating, say exactly: '"
        + GAS_LINE + "' and nothing else about it. Never claim fire-door certification. Never agree "
        "terms or contracts. For anything you are not sure of, say exactly: '" + FALLBACK + "'\n"
        "When the conversation is done (they gave the address, are not interested, or it is a bad time), add [END]; "
        "no thanks or goodbye of your own: the closing line is added for you.\n"
        "If they say they never agreed, do not want calls, or want to be removed, apologise briefly and add [END]."
        + ("\n" + _social.about_you(persona) if social_on else "")
        + (_social.CHARACTER if social_on and character else "")     # SARAH-SMALLTALK: her character (call tail)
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
    # SARAH-SMALLTALK 18 Dec: 'Ha, who's this, a robot?' / 'Who is it, a recording?' got the who-line, not the truth
    r"(?i)\bwho(?:'?s| is| are) (?:this|that|it|calling|you)\W+(?:or )?(?:an? )?(?:robot|bot|machine|computer|ai|a\.i\.|"
    r"recording|chat ?bot|real person|human)\W*\?|"
    r"\b(?:are|r) (?:you|u) (?:a |an )?(?:real|actual|live|human|person|robot|bot|machine|computer|ai|a\.i\.|"
    r"artificial|automated|recording|recorded|chat ?bot|for real)\b|"
    r"\b(?:is|was) (?:this|that|it) (?:a |an )?(?:real |actual |live )?(?:person|human|robot|bot|machine|computer|"
    r"ai|a\.i\.|recording|recorded|automated|computer generated)\b|"
    r"\b(?:am i|i'?m|are we) (?:talking|speaking|chatting) (?:to|with) (?:a |an )?(?:real |actual |live )?"
    r"(?:person|human|robot|bot|machine|computer|ai|a\.i\.|someone real)\b|"
    r"\b(?:you'?re|you are|you sound like) (?:a |an )?(?:robot|bot|machine|ai|computer|recording)\b|"
    r"\breal person\b|\bhuman being\b|\bwho am i (?:talking|speaking) to\b|"
    # Ray 17 Dec: the briefed opening no longer says 'virtual assistant', so every way of asking counts
    r"\b(?:are|r) (?:you|u) (?:a |an )?(?:virtual|artificial intelligence|chat ?gpt|synthetic|computer generated|"
    r"real one)\b|"
    r"\b(?:is|was) (?:this|that|it) (?:a |an )?(?:virtual|artificial intelligence|chat ?gpt|synthetic|"
    r"computer|robot|fake|generated) ?(?:assistant|voice|call|caller|intelligence)?\b|"
    r"\b(?:is|was) (?:sarah|she|this sarah) (?:a |an )?(?:real|human|person|robot|bot|ai|a\.i\.|machine|computer|"
    r"virtual|recording)\b|"
    r"\b(?:you'?re|you are|you aren'?t|you're not|you are not) (?:not )?(?:a )?(?:real|human)\b|"
    r"\b(?:this|it|that|you) sounds? like (?:a |an )?(?:robot|bot|machine|ai|a\.i\.|computer|recording)\b|"
    r"^\W*(?:you|u) (?:a |an )?(?:real|human|person|robot|bot|machine|computer|ai|a\.i\.)\b|"
    r"^\W*(?:an? )?(?:ai|a\.i\.|robot|bot|human|real person|machine)\W*$")


# VOICE-A 17 Dec: a caller who only greets ('Hello?', 'Yes?', 'Speaking', 'Hi there') - said over Sarah's opening,
# it means they did not hear who is calling, so the opening is said again (session._fixed)
# BRAIN4 (Ray's call 13: 'Hello, I'm here.' after 'still there?' went to the model, which re-introduced her with
# 'Sure. Hi, sorry about that ...'): 'I'm here' / 'still here' / 'I can hear you' are greetings too
GREETING_ONLY = re.compile(r"(?i)^\W*(?:(?:hello|hallo|hiya|hi|hey|yes|yeah|yep|speaking|good (?:morning|afternoon)|"
                           r"(?:i'?m|i am) (?:still )?here|still here|i can hear you|there|sorry|pardon|um+|er+|uh+|"
                           r"oh)\W*){1,4}$")


def just_greeting(text: str | None) -> bool:
    return bool(GREETING_ONLY.match(text or ""))


# lead 17 Dec (LATENCY's callbench find): after the opening ('... have you got two minutes?') a bare 'Yes.' / 'Yeah.'
# is the ANSWER, not 'I didn't hear you' - only a greeting word (hello / hi / sorry / pardon ...) repeats the opening
_ANSWER_ONLY = re.compile(r"(?i)^\W*(?:(?:yes|yeah|yep|yup|ya|oh|um+|er+|uh+|go on|sure|ok|okay)\W*){1,4}$")


def didnt_hear_opening(text: str | None) -> bool:
    """A greeting with no answer in it: 'Hello?', 'Sorry?', 'Hi, yes?' -> the opening again; 'Yes.' / 'Yeah, go on.'
    -> no (that answers her question)."""
    t = text or ""
    return just_greeting(t) and not _ANSWER_ONLY.match(t)


_ASKS_RECORDED = re.compile(
    r"(?i)\b(?:is|are|was) (?:this|the|our|my) (?:call |conversation |line )?(?:being )?record(?:ed|ing)\b|"
    r"\bare you recording\b|\b(?:is|are) (?:this|it|you) being recorded\b|\brecording (?:this|the|our|me)\b|"
    r"\bis this recorded\b|\bcall recording\b")
_ASKS_NOTED = re.compile(
    r"(?i)\b(?:written down|writ(?:e|ing) (?:this|it|that|everything|me|what i say) down|transcri\w+|"
    r"keep(?:ing)? (?:a )?(?:note|record|copy|log)s?|taking (?:notes|a note)|not(?:e|ing) (?:this|it|that|everything) "
    r"down|(?:stored|saved|kept|logged) (?:anywhere|somewhere)|(?:is|are|will) (?:this|it|that|what i say|my answers?)"
    r" (?:be |being )?(?:stored|saved|kept|logged|noted|written))\b")
_ASKS_PERSON = re.compile(r"(?i)\b(?:real|actual|live|human|person|someone real|human being|for real)\b")


def asks_recorded(text: str | None) -> bool:
    return bool(_ASKS_RECORDED.search(text or ""))


def asks_noted(text: str | None) -> bool:
    return bool(_ASKS_NOTED.search(text or ""))


_ASKS_AI = re.compile(r"(?i)\b(?:ai|a\.i\.|robot|bot|chat ?bot|machine|computer|automated|virtual|artificial|"
                      r"synthetic|chat ?gpt)\b")


def disclosure_for(text: str | None) -> str:
    """Ray's AI_DISCLOSURE ('Yes, I am. I'm ConstFix's AI assistant ...') only where 'Yes, I am' answers the question
    ('are you an AI / a robot / a bot?'); asked about a person / human / real, 'who am I speaking to?', 'is this a
    recording?' -> AI_TRUTH ('... not a person' first). Both are Ray-approved and both say she is an AI."""
    t = text or ""
    if _ASKS_AI.search(t) and not _ASKS_PERSON.search(t) and not re.search(r"(?i)\bwho\b|\brecording\b", t):
        return AI_DISCLOSURE
    return AI_TRUTH


def say_email(email: str) -> str:
    """An address as said back (SALES 2.23): 'maintenance, at, harbour dash estates, dot co dot uk'."""
    local, _, domain = (email or "").partition("@")
    words = {".": " dot ", "_": " underscore ", "-": " dash "}
    local = "".join(words.get(c, c) for c in local)
    labels = domain.split(".")
    first = "".join(words.get(c, c) for c in labels[0]) if labels else ""
    rest = " dot ".join(labels[1:])
    return " ".join(f"{local}, at, {first}, dot {rest}".split())


def read_back(email: str) -> str:
    return READ_BACK.format(address=say_email(email))


_YES = re.compile(r"(?i)^\W*(?:yes|yeah|yep|yup|correct|that'?s (?:right|it|correct)|right|spot on|perfect|exactly|"
                  r"that'?s the one|sure|ok(?:ay)?|lovely|great)\b")
_NO = re.compile(r"(?i)^\W*(?:no|nope|nah|not quite|wrong|that'?s wrong|not right)\b")
_TAKE_MINE = re.compile(r"(?i)\b(?:no(?:pe)?,? there (?:isn'?t|is not)|there'?s no|we don'?t have|just (?:use|send it to) "
                        r"(?:that|mine|this|the one)|use (?:that|mine|my) (?:one|address)?|that one'?s fine|"
                        r"that'?s (?:the|our) (?:best|only) one|send it to me|that'?ll do|that'?s fine|no,? just that)\b")


def confirms(said: str | None) -> bool:
    return bool(_YES.search(said or "")) and not _NO.search(said or "")


def denies(said: str | None) -> bool:
    return bool(_NO.search(said or ""))


def keeps_personal(said: str | None) -> bool:
    """After the one ask for a team address: they won't give one -> their personal work address is taken."""
    return bool(_TAKE_MINE.search(said or "") or _NO.search(said or ""))


def asks_if_human(text: str | None) -> bool:
    return bool(ASKS_HUMAN.search(text or ""))


# ---------------------------------------------------------------- an answerer who wasn't briefed (Ray 16 Dec, rule 4)
# 'who?', 'what company?', 'I don't know anything about this', 'is this a sales call?' -> her next sentence says she is
# ConstFix's virtual assistant (UNBRIEFED_LINE, in code), whichever opening was used
# SIM 17 Dec (coordinator): only real confusion about WHO is calling. 'I don't know who does contractors' / 'I don't
# know, try the inbox' and 'Yeah go on, what's it about?' are normal answers (the stand-in simulation heard Sarah recite
# UNBRIEFED_LINE to a receptionist on a briefed call) - 'what's this about?' counts only when it is all they said.
WHO_CONFUSED = re.compile(
    r"(?i)^\W*(?:sorry\W*|pardon\W*|hello\W*|um+\W*|er+\W*)?(?:who|what)\W*$|"
    r"\b(?:who'?s|who is|who are) (?:this|that|it|calling|you|speaking|sarah|constfix)\b(?! (?:does|do|looks|handles|deals|is in charge))|"
    r"\bsarah who\b|"
    r"\b(?:what|which) (?:company|firm|business|constfix)\b(?! (?:do you|are you) (?:use|work))|"
    r"^\W*(?:sorry\W*|um+\W*|er+\W*|hello\W*|yes\W*)?what(?:'s| is) (?:this|it|that) (?:about|regarding|in relation to)\W*$|"
    r"\bwhat(?:'s| is) constfix\b|\bwho(?:'s| is| are) constfix\b|"
    r"\bnever heard of (?:you|constfix|sarah|them|it|this|any)\b|"
    r"\b(?:i|we) (?:don'?t|do not|didn'?t|did not) know (?:who (?:you are|you're|this is|that is|is calling|is speaking)|"
    r"(?:you|constfix|sarah|of you|of constfix|of sarah|your company)\b)|"
    r"\bno idea who (?:you|this|that|is)\b|\bnot sure who (?:you|this|that)\b|"
    # SARAH-FLOW (robot calls #26-#28, #199, #207: 'who did you say you were?' heard as 'sorry if he did you say you
    # were' / 'who did you see where?', 'who is this?' as 'SOTY What is this?'): the usual mishearings of the who-question
    r"^\W*(?:\w+\W+)?what(?:'s| is) this\W*$|\bwho did you (?:say|see)\b|"
    r"\bdid you say (?:you were|who you (?:are|were)|your name)\b")
# the rest of Ray's 16 Dec rule 4 (an unbriefed answerer): not about who, so on a BRIEFED call the model answers it
NOT_BRIEFED_OTHER = re.compile(
    r"(?i)\b(?:what|which) (?:arrangement|agreement)\b|"
    r"\b(?:i|we) (?:don'?t|do not|didn'?t|did not) know (?:anything about|what (?:this|it|that) is|what you(?:'re| are) "
    r"(?:on|talking) about)\b|\bno idea what (?:this|it|that|you)\b|"
    r"\b(?:is|was) (?:this|it|that) (?:a |an )?(?:sales|cold|marketing|telesales|sales and marketing) call\b|"
    r"\bare you (?:selling|trying to sell)\b|\bwhat are you selling\b|\bwhere did you get (?:this|our|my)\b|"
    r"\b(?:i|we) (?:haven'?t|have not|never) (?:set up|arranged|agreed to) (?:any|a|an|anything)\b")


def who_confused(text: str | None) -> bool:
    """The answerer doesn't know who is calling ('who is this?', 'what company?', 'Sarah who?', 'never heard of you')."""
    return bool(WHO_CONFUSED.search(" ".join(str(text or "").split())))


def unbriefed_answerer(text: str | None) -> bool:
    """The answerer plainly doesn't know ConstFix or Sarah: they were not briefed (who / what company / a sales call /
    no arrangement). Never a normal answer such as 'I don't know who does contractors, try the inbox'."""
    t = " ".join(str(text or "").split())
    return bool(WHO_CONFUSED.search(t) or NOT_BRIEFED_OTHER.search(t))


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
    ("gas", re.compile(r"(?i)\b(?:gas|boilers?|gas safe|central heating|heating)\b")),
    ("fire-door certification", re.compile(r"(?i)\b(?:certif\w*|firas|q-?mark|bm ?trada|bluesky|third[- ]party "
                                           r"(?:inspect|certif))\w*")),
    # 'contractors (list)' is what the call is about (Ray 23:19); contracts / contractual terms stay banned
    ("terms", re.compile(r"(?i)\b(?:discount\w*|contract(?!or)\w*|terms|agreement|free (?:visit|quote|call-?out)|"
                         r"guarantee[ds]?|commission)\b")),
    ("price", re.compile(r"(?i)\b(?:day|daily|hourly|weekly|labour|standard|fixed|flat|trade) rates?\b|"
                         r"\brate card\b|\bper (?:hour|day|visit|job|man)\b|\bfixed (?:price|fee)\b|"
                         r"\b(?:is|are|it's|it is) free\b(?! to)|\bfree of charge\b|\bno charge\b|\bat no cost\b|"
                         r"\bcosts? nothing\b")),
    ("other number", re.compile(r"(?i)\b0\d{2,4}[\s-]?\d{3,4}[\s-]?\d{3,4}\b|\b(?:info|admin)@")),
    # SALES-STYLE 17 Dec: no pressure or false urgency
    # SALES 2.40 (EU AI Act art. 5, DMCC): no guilt, fear or false urgency - feeling never pushes
    ("pressure", re.compile(r"(?i)\b(?:don'?t want (?:that|it|this) (?:getting|to get) worse|before (?:the next |a )?"
                            r"cold snap|(?:january|new year) rush|i'?m (?:a bit |so |really |quite )?(?:disappointed|"
                            r"gutted|sad|hurt)|that'?s a shame you|limited (?:slots?|spaces?|places?|time|offer)|filling up|(?:spaces?|slots?) "
                            r"(?:are )?going fast|act now|don'?t miss out|last chance|only (?:a few|two|three) "
                            r"(?:slots?|spaces?|places?) left)\b")),
    # SALES-RESEARCH-2 17 Dec: never pretend an earlier conversation; never ask for a personal number; never claim a
    # portal marketplace listing; accreditations only from the facts (SafeContractor, CHAS)
    # SALES 2.30: never compare with or knock another firm, never 'cheaper'
    ("comparison", re.compile(r"(?i)\bunlike (?:other|most|some|a lot of|many)\b|\bcheaper\b|\bbetter than\b|"
                              r"\bother (?:contractors|firms|companies) (?:are|aren'?t|don'?t|can'?t|won'?t|never)\b|"
                              r"\b(?:your|their) (?:current|usual|existing) (?:contractors?|firm|company) (?:is|are) "
                              r"(?:rubbish|bad|poor|useless|terrible|slow|unreliable)\b")),
    # topic 21: never 'always on time' / 'we never miss'
    ("promise", re.compile(r"(?i)\balways (?:on time|there|available|reliable)\b|\bnever (?:miss|late|let you down)\b|"
                           r"\bevery time, on time\b|\bmeet (?:your|the|all|any) deadlines?\b")),
    # topic 14: a service we don't list (heating / air conditioning) is never offered
    ("not our service", re.compile(r"(?i)\bhvac\b|\bair[- ]?con(?:ditioning)?\b")),
    ("prior contact", re.compile(r"(?i)\breturning (?:your|a|the|her|his) call\b|\b(?:you're|you are|they're|they are|"
                                 r"he's|she's|he is|she is) expecting (?:my|me|our|this|us)\b|\bas (?:we|i) "
                                 r"(?:discussed|spoke|agreed)\b|\b(?:we|i) spoke (?:before|earlier|last)\b|"
                                 r"\bfollowing up (?:on|from) (?:our|my|the) (?:call|conversation|chat)\b|"
                                 r"\blast time we spoke\b")),
    ("personal contact", re.compile(r"(?i)\b(?:your|their|his|her) (?:personal |own |direct )?mobile(?: number)?\b|"
                                    r"\bpersonal (?:number|phone|mobile|email|address)\b")),
    # SALES-RESEARCH-2 topic 10: never a free first job / trial to win the work
    ("free work", re.compile(r"(?i)\bfor free\b|\bfree (?:first |trial |test )?(?:job|work|trial|survey|inspection|"
                             r"estimate|visit|hour)s?\b|\bfirst (?:job|visit|hour) (?:is )?(?:free|on us)\b|"
                             r"\bcomplimentary\b|\bon the house\b")),
    # Ray's NDA rule (coordinator 17 Dec): roles only - Sarah never asks for a person's name
    ("asks for a name", re.compile(r"(?i)\bwhat(?:'s| is| was) (?:your|their|his|her|the (?:manager|person|contact)'?s?) "
                                   r"(?:full |first |last |sur)?name\b|\b(?:could|can|may) i (?:get|have|take|ask|grab) "
                                   r"(?:your|their|his|her|a|the) (?:full |first |last )?name\b|\bwho should (?:i|ray|we) "
                                   r"(?:address|mark|send) (?:it|that|them|this) (?:to|for)\b|\bname of (?:the|your) "
                                   r"(?:person|manager|contact)\b|\bwho do (?:i|we) ask for\b|\b(?:their|his|her) name\b")),
    ("portal claim", re.compile(r"(?i)\b(?:we're|we are) (?:already )?(?:on|listed on|registered (?:on|with)|part of) "
                                r"(?:fixflo|the fixflo|their marketplace|the marketplace)\b|\bfixflo marketplace\b")),
    ("accreditation", re.compile(r"(?i)\b(?:constructionline|altius|trustmark|checkatrade|niceic|napit|elecsa|acclaim|"
                                 r"smas|achilles|iso ?\d{4,5}|federation of master builders)\b")),
    # Ray's rule (facts.py): the area is never 'M25' or 'Home Counties' (HUMAN-C: the voice filter missed it)
    ("area wording", re.compile(r"(?i)\bm\s?-?25\b|\bhome\s+count(?:y|ies)\b")),
)


# Ray 23:19: no prices; Ray approved 17 Dec 2026 00:32 Tbilisi: the call-out (£120 + VAT) only - any other amount,
# rate, day rate or discount is still replaced
# Ray 17 Dec 14:44 (his prompt, pushback): "How much do you charge?" -> it depends on the job, the team quotes
# properly once they know what's needed, and every job comes with an itemised invoice. No figure at all now.
PRICES_ON_CALLS = False


# Clients (Ray approved 17 Dec 2026 00:32 Tbilisi): only facts.MAY_NAME_CLIENTS, only as 'we already work with
# managing agents like ...' - never another firm, never anything about the work for them. Firms we must never name.
NEVER_NAME = re.compile(r"(?i)\b(?:petty son|prestwich|arrow leasehold)\b")
_CLIENT_CUE = re.compile(r"(?i)\b(?:work(?:s|ed|ing)? (?:with|for)|clients?|customers?|agents? like|firms? like|"
                         r"companies like|such as|including|the likes of|people like)\b")
_PROPER = re.compile(r"\b[A-Z][A-Za-z'.-]*(?:\s+(?:&|and|of)\s+[A-Z][A-Za-z'.-]*|\s+[A-Z][A-Za-z'.-]*)*")
_NOT_A_FIRM = {"i", "we", "they", "you", "london", "constfix", "ray", "sarah", "uk", "christmas", "safecontractor",
               "rtm", "rmc", "rmcs", "housing", "managing", "residents'",           # COMPANY-FACTS: kinds of client
               "day", "boxing", "new", "year", "eve", "easter", "bank", "holidays",  # ... and the holidays we work
               "chas", "trustpilot", "vat", "and", "the", "our", "your", "their", "yes", "no", "oh", "ah", "so",
               "great", "lovely", "well", "right", "sure", "absolutely", "actually", "of", "course", "thanks", "thank",
               "that", "it", "this", "there", "do", "does", "is", "are", "who", "what", "which", "how", "many", "most",
               "some", "lots", "a", "an", "at", "as", "like", "mostly", "mainly", "also", "just", "not", "ok", "okay",
               "fine", "good", "perfect", "certainly", "honestly", "if", "when", "for", "with", "all", "any", "both"}
_NOT_A_FIRM |= {"awaab", "law"}                         # SEASONAL: 'Awaab's Law' is not a firm

_WORK_DETAIL = re.compile(r"(?i)\b(?:do (?:a lot|lots|loads|plenty|most|all|the)|fix\w*|repair\w*|maintain\w*|"
                          r"look(?:ing|s|ed)? after|handl\w*|refurb\w*|"
                          r"jobs?|projects?|contracts?|blocks?|buildings?|sites?|propert\w*|tenants?|since|years?|"
                          r"every|all (?:of )?their|their)\b")


def _clients() -> list[str]:
    """The clients a call may name: none while NAME_CLIENTS_ON_CALLS is off."""
    from .. import facts as F
    return list(F.MAY_NAME_CLIENTS) if NAME_CLIENTS_ON_CALLS else []


def _all_clients() -> list[str]:
    from .. import facts as F
    return list(F.MAY_NAME_CLIENTS)


def clients_ok(text: str, called: str | None = None) -> bool:
    """A reply may name only the approved clients, only in a sentence that says nothing about the work for them."""
    if NEVER_NAME.search(text or ""):
        return False
    if not NAME_CLIENTS_ON_CALLS:                        # no client names on calls (the firm on the line excepted)
        rest = re.sub(r"(?i)\b" + re.escape(called.strip()) + r"\b", " ", text or "") if called else (text or "")
        if any(re.search(r"(?i)\b" + re.escape(c) + r"\b", rest) for c in _all_clients()):
            return False
    allowed = [c.lower() for c in _clients()]
    for sent in re.split(r"(?<=[.!?])\s+", text or ""):
        low = sent.lower()
        named = [c for c in allowed if re.search(r"\b" + re.escape(c) + r"\b", low)]
        rest = sent
        for c in named:                                  # ('Fexco Property Services' is a name, not a detail)
            rest = re.sub(r"(?i)\b" + re.escape(c) + r"\b", " ", rest)
        if named and (_WORK_DETAIL.search(rest) or any(re.search(re.escape(c) + r"'s\b", low) for c in named)):
            return False                                 # what we do for a client: never
        if not _CLIENT_CUE.search(sent):
            continue
        if called:                                       # the firm on the line may be named ('does Oak Ltd work with')
            rest = re.sub(r"(?i)\b" + re.escape(called.strip()) + r"\b", " ", rest)
        for m in _PROPER.finditer(rest):                 # anything still capitalised, before or after the cue
            words = [w for w in re.split(r"\s+", m.group(0))
                     if re.split(r"['\u2019]", w.lower().strip("'.,"))[0] not in _NOT_A_FIRM]
            if words and not all(w in ("&", "and", "of") for w in words):
                return False                             # a firm that is not on the approved list
    return True


# HUMAN-C 17 Dec: a voice says money in words ('eighty quid', 'two grand') - the digit check alone let those through.
# Allowed in words too: the call-out ('a hundred and twenty pounds plus VAT') and the insurance ('five / ten million').
_NUMW = (r"(?:a|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|"
         r"seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|"
         r"million|couple(?: of)?|few)")
_OK_MONEY_WORDS = re.compile(r"(?i)\b(?:a|one) hundred (?:and )?twenty pounds? (?:\+|plus) vat\b")
_INSURANCE_WORDS = re.compile(r"(?i)\b(?:five|ten) million(?: pounds?)?\b")
_WORD_MONEY = re.compile(r"(?i)\b(?:pounds?|quid|fiver|tenner|sterling)\b|\b" + _NUMW + r"[\s-]+grand\b")


# COMPANY-FACTS: the professional indemnity cover (£100k), only in a sentence about it
_INDEMNITY = re.compile(r"(?i)(?:£\s?100\s?k\b|£\s?100,000\b|\b(?:a|one) hundred thousand(?: pounds?)?\b)")


def _money_ok(text: str, facts: bool = False) -> bool:
    t = text or ""
    if PRICES_ON_CALLS:
        t = _OK_MONEY_WORDS.sub(" ", _OK_MONEY.sub(" ", t))
    rest = _INSURANCE_WORDS.sub(" ", _INSURANCE.sub(" ", t))
    if facts and re.search(r"(?i)\bindemnity\b", rest):
        rest = re.sub(r"(?i)\bpounds?\b", " ", _INDEMNITY.sub(" ", rest)) if _INDEMNITY.search(rest) else rest
    return not _MONEY.search(rest) and not _WORD_MONEY.search(rest)


# a reply that claims or implies to be a person or invents a private life is replaced by the truth (AI_DISCLOSURE):
# a person, an age, a home, family, an office or desk of her own ('I'm at my desk') - Ray 16 Dec, both openings - and
# (Ray 23:16) any human job title or role: manager, staff, employee, 'one of the team', 'from our office', colleagues,
# 'I work at'. BRAIN 17 Dec: a model reply never says 'on behalf of the management team' (strip_invented) - to a block
# manager it means their own management; only Ray's fixed lines still say it (an OPEN DECISION for Ray).
CLAIMS_HUMAN = re.compile(                               # what she IS: corrected with AI_TRUTH
    r"(?i)\b(?:i'?m|i am|as) (?:a |an |the |one of (?:the |our )?)?(?:\w+ )?(?:manager|director|staff|employee|"
    r"receptionist|secretary|administrator|coordinator|co-ordinator|engineer|surveyor|colleague|team member|"
    r"member of (?:staff|the team)|staff member)s?\b|"
    r"\b(?:a|an|the) (?:\w+ )?(?:manager|employee|member of staff|staff member) (?:at|for|with|from) constfix\b|"
    r"(?<!get )(?<!ask )(?<!have )(?<!to )(?<!with )\bone of the team\b(?! (?:will|can|could|would|to) )|\bone of (?:us|our (?:team|staff))\b|\bfrom (?:our|the) office\b|\bcolleagues?\b|"
    r"\bi work (?:at|for|with|in|on)\b|\bi(?:'ve| have) worked\b|"
    r"\b(?:i'?m|i am) (?:working|employed) (?:at|for|by|with)\b|"
    r"\bmy (?:job|role|manager|boss|team|position)\b|"
    r"\bat my desk\b|\bmy (?:desk|office|shift)\b|"
    r"\b(?:i'?m|i am) (?:in|at|back at|sat at|sitting at) (?:the|my) (?:office|desk)\b|"
    r"\b(?:i'?m|i am) (?:sitting|sat) (?:here|at)\b|\bi work (?:in|at|from) (?:the|an|our|my) office\b|"
    r"\b(?:i'?m|i am) (?:a |an )?(?:real |actual |live )?(?:person|human|woman|man|lady|girl)\b|"
    r"\b(?:i'?m|i am) not (?:a |an )?(?:robot|bot|ai|a\.i\.|machine|computer|recording|automated)\b|"
    r"\bmy name is (?!sarah\b)")
# HUMAN2 17 Dec (Ray 21:30 'everything a human has'; coordinator: 'check_reply keeps dropping human-life claims: my
# husband, my children / kids, I grew up, I'm from <place>, I'm 34 / my age'). A sentence that gives her a life, a body,
# a past, plans or a biography is not said (check_reply -> ('', 'human life'); the session says her next sentence, or
# an honest 'I'm an AI, so ...' line if none is left) - unless Ray's persona is on for this call (social.Persona: a
# briefed call only) and every claim in it is in his persona text (social.Persona.allows).
LIFE_CLAIM = re.compile(
    r"(?i)\b(?:i'?m|i am) \d{1,3}\b(?!%| ?per ?cent| (?:jobs|minutes|mins|seconds|secs|days|hours))|"
    r"\b(?:i'?m|i am) (?:in my )?(?:twenties|thirties|forties|fifties|thirty|forty|twenty)[\w-]*\b|"
    r"\b\d{1,3} years? old\b|\bmy (?:age|birthday)\b|"
    r"\bi (?:live|lived|grew up|was born|was raised|was brought up|work from home|moved (?:to|here|from))\b|"
    r"\b(?:i'?m|i am) (?:originally )?(?:based|from|living|raised|brought up) (?:in|near|out|from|round)\b|"
    r"\b(?:i'?m|i am) (?:originally |a |an )?(?:from|londoner|local)\b|\b(?:where|the place) i(?:'m| am) from\b|"
    r"\b(?:i'?m|i am) (?:married|single|divorced|engaged|a mum|a mother|a mom|a wife|a parent|pregnant)\b|"
    r"\b(?:a|as a) (?:mum|mother|mom|parent) (?:of|myself)\b|\bas a (?:mum|mother|mom|parent|wife)\b|"
    r"\bmy (?:husband|wife|partner|kids?|kiddies|little ones|children|son|daughter|baby|family|mum|mom|dad|mother|"
    r"father|parents|nan|gran|boyfriend|girlfriend|fianc\w*|dog|cat|home|house|flat|weekend|holiday|neighbours?|"
    r"friends?|mates?|garden|kitchen|landlord|car|train|bus|commute|lunch|lunch ?break|coffee|plans|evening|morning|"
    r"break|holidays|christmas|birthday|street|road|area|town|upbringing|childhood|two|three)\b|"
    r"\b(?:i|we) went (?:to|out|for|on|shopping|away)\b|\bi(?:'ve| have) been (?:to|there|away|on holiday|off)\b|"
    r"\b(?:i'?ve been|i was) (?:busy|working|away|off|on holiday|out|up)\b|"
    r"\b(?:i'?m|i am) (?:off home|heading home|going home|knackered|tired|exhausted|shattered|hungry|starving|"
    r"freezing|cold|boiling|sweating|ill|poorly|sick|hungover|bored|sleepy|stuffed|on my (?:way|break|lunch)|"
    r"stuck in traffic|off (?:tomorrow|next week|for christmas|on holiday)|going (?:on holiday|away|home))\b|"
    r"\bi feel (?:so |a bit |really )?(?:tired|sick|ill|cold|rough|knackered|exhausted|hungry)\b|"
    r"\bi (?:had|ate|drank|grabbed) (?:a |my |some )?(?:\w+ )?(?:lunch|coffee|cuppa|tea|breakfast|dinner|"
    r"sandwich|day off|holiday|weekend|lie-in|nap)\b|"
    r"\bi (?:watched|saw|caught) (?:the|that|it|a) (?:match|game|football|film|show|news|telly|programme)\b|"
    r"\bi (?:support|follow) (?:arsenal|chelsea|spurs|tottenham|west ham|liverpool|man (?:city|united|utd)|"
    r"a team|the [a-z]+s\b)|\bi(?:'ve| have) (?:got )?(?:one |two |three |four |a couple of |\d )?(?:kids|children|"
    r"a husband|a family|a cold|the flu|a son|a daughter|kiddies|little ones)\b|"
    r"\bi(?:'ll| will) be (?:spending|seeing|having|doing|visiting|going|off)\b|"
    r"\bi slept\b|\bi woke up\b|\bi got up\b|\bi can'?t wait for (?:christmas|the weekend|the holidays|my)\b|"
    r"\b(?:here|where i am),? it'?s (?:raining|freezing|cold|sunny|snowing|lovely|grim)\b|"
    r"\bi remember when\b|\bwhen i was (?:a kid|little|young|growing up|at school)\b|"
    r"\b(?:one|two|three|four|\d) (?:kids|children|little ones)\b|\b(?:keeps?|kept) me (?:busy|going|on my toes|up)\b|"
    r"\b(?:drives?|driving) me (?:mad|crazy|up the wall)\b")


# HUMAN-C 17 Dec: what a voice would read out but a person never says - stage directions ('*laughs*', '(chuckles)',
# '[pause]'), markdown, list bullets / numbers at a line start, a speaker label ('Sarah:'), emoji
_ACTION = r"(?:laugh|chuckl|smil|pause|sigh|giggl|grin|beat|clears?|nod|warmly|cheer)"
_STAGE = re.compile(r"\*[^*]{0,25}" + _ACTION + r"[^*]{0,25}\*|\([^()]{0,25}" + _ACTION + r"[^()]{0,25}\)|"
                    r"\[(?!END\])[^\[\]]{1,30}\]", re.I)
_BULLET = re.compile(r"^\s*(?:[-*\u2022]|\d{1,2}[.)])\s+")
_LABEL = re.compile(r"^\s*(?:sarah|assistant|ai|constfix)\s*:\s*", re.I)
_EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF]")


def spoken(text: str | None) -> str:
    """The words a person would actually say: no stage directions, markdown, bullets, speaker label or emoji (a
    bulleted list becomes one sentence: 'plumbing, roofs')."""
    t = (text or "").replace("**", "").replace("__", "")
    t = _STAGE.sub(" ", t)
    lines = [ln for ln in t.splitlines() if ln.strip()]
    if len(lines) > 1 and any(_BULLET.match(ln) for ln in lines):
        t = ", ".join(_BULLET.sub("", ln).strip().rstrip(",;") for ln in lines).replace(":,", ":")
    else:
        t = " ".join(_BULLET.sub("", ln) for ln in lines)
    t = _EMOJI.sub("", t).replace("*", "").replace("#", "")
    t = _LABEL.sub("", t.strip())
    return re.sub(r"\s+([,.!?])", r"\1", " ".join(t.split()))


# SARAH-ACKS 7/: 'Okay.' first, never 'Got it.' (Ray's #23 T28; under 0.3% of real reactions, 'Okay' 28%).
# HUMAN-C 17 Dec - Ray's benchmark (a human-sounding sales agent): a short reaction, then often 'um,' before a new
# point. Code keeps it honest: never the same reaction twice running, at most one 'um' a turn, none next to a fact or
# the AI line; American / call-centre words get the British office word (topic 14), never a caricature.
REACTIONS = ("Okay.", "Ah, right.", "That makes sense.", "Fair enough.", "No worries.", "Oh, lovely.",
             "Brilliant.", "Perfect.", "Oh right, okay.")
_REACTION = re.compile(r"(?i)^\s*(got it|ah,? right|that makes sense|fair enough|oh,? fair enough|no worries(?: at all)?|"
                       r"oh,? lovely|lovely|brilliant|perfect|oh right,? okay|okay|ok|right|sure|of course|"
                       r"no problem(?: at all)?|i see|yeah|great|oh,? great)\b[.!,]?\s*")
_UM_ANY = re.compile(r"(?i)(?:,\s*)?(?<![\w'])(?:u+m+|u+h+|e+r+m+)\b,?")
_FACTY = re.compile(r"(?i)£|\bpounds?\b|\bvat\b|insur|liabilit|accredit|\bchas\b|safecontractor|warranty|borough|"
                    r"hertfordshire|essex|kent|surrey|sussex|berkshire|buckinghamshire|bedfordshire|@|\bdot\b|"
                    r"\bclarify\b|is that right\?|\bbye\b|thanks? (?:so much|for your time)")


def reaction_of(text: str | None) -> str | None:
    """The reaction a reply opens with, normalised ('got it', 'fair enough' ...), or None."""
    m = _REACTION.match(text or "")
    return " ".join(re.sub(r"[^a-z ]", " ", m.group(1).lower()).split()) if m else None


def vary_reaction(text: str, last: str | None) -> str:
    """A reply that opens with the same reaction as the last thing she said gets a different one."""
    r = reaction_of(text)
    if not r or r != last:
        return text
    rest = _REACTION.sub("", text, count=1)
    alt = next(x for x in REACTIONS if reaction_of(x) != last)
    return f"{alt} {rest}".strip() if rest else alt


# PROMPT-35 17 Dec (research 3.5: models reuse openers - 'So...' / 'Yeah, so...' every turn sounds scripted): a reply
# whose first two words are the same as her last reply's loses its leading discourse words ('So, um,' / 'Yeah,').
# Only those words go: a reply that opens with content ('We can ...') is left as it is.
_OPENER = re.compile(r"(?i)^\s*(?:(?:so|yeah|yes|right|okay|ok|ah|oh|well|u+m+|u+h+|e+r+m*|and|anyway|basically|"
                     r"honestly|look|alright|hmm+|to be honest)\b[\s,.!?\u2026-]*)+")


def first_words(text: str | None, n: int = 2) -> tuple[str, ...]:
    """The first n words of a reply, lower case, letters only ('So, um, we' -> ('so', 'um'))."""
    return tuple(re.findall(r"[a-z']+", (text or "").lower().replace("\u2019", "'"))[:n])


def vary_opener(text: str, last: str | None) -> str:
    """Never two replies in a row that start the same way: drop this reply's leading 'So, um,' / 'Yeah,' when its
    first two words match her last reply's. Content words are never dropped; a reply that would be left too short
    stays as it was."""
    if not text or not last:
        return text
    mine = first_words(text)
    if len(mine) < 2 or mine != first_words(last):
        return text
    m = _OPENER.match(text)
    if not m or not m.group(0).strip():
        return text
    rest = text[m.end():].lstrip(" ,.-\u2026")
    if len(rest.split()) < 2:
        return text
    return rest[0].upper() + rest[1:]


_KEEP_COMMA = re.compile(r"(?i)\b(?:clarify|so|well|right|okay|ok|sure|yeah|actually|honestly|anyway|lovely|"
                         r"great|worries|course|enough|sense|got it)\s*$")


def tidy_um(text: str, allowed: bool) -> tuple[str, bool]:
    """(text, an 'um' was kept). At most one 'um' a turn (allowed: none yet this turn); none in a sentence with a fact,
    a read-back, a goodbye or the AI line."""
    if not _UM_ANY.search(text):
        return text, False
    keep = allowed and not _FACTY.search(text) and not _AI_SAID.search(text)
    kept = False

    def one(m):
        nonlocal kept
        if keep and not kept:
            kept = True
            return m.group(0)
        both = m.group(0).lstrip().startswith(",") and m.group(0).rstrip().endswith(",")
        return ", " if both and _KEEP_COMMA.search(m.string[:m.start()]) else " "
    t = " ".join(_UM_ANY.sub(one, text).split())
    t = re.sub(r"\s+([,.!?])", r"\1", t)
    t = re.sub(r"^([a-z])", lambda m: m.group(1).upper(), t)
    t = re.sub(r"((?<!\.\.)[.!?]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), t)   # not after 'um...'
    return t, kept


def _cased(rep: str):
    def f(m):
        start = m.start() == 0 or re.search(r"[.!?]\s*$", m.string[:m.start()])
        return rep[:1].upper() + rep[1:] if start and m.group(0)[:1].isupper() else rep
    return f


BRITISH = tuple((re.compile(rx, re.I), rep) for rx, rep in (
    (r"\bI (?:totally|completely) (?:get|understand) (?:that|it)\b", "that makes sense"),
    (r"\bI (?:completely |totally )?understand your (?:frustration|concern)s?\b", "that makes sense"),
    (r"^(?:great|good|excellent) question[.!,]?\s*", ""),
    (r"^absolutely[.!,]?(?=\s|$)", "of course."),
    # Ray 17 Dec 14:44, his never-say list
    (r"\babsolutely!", "of course."), (r"^certainly[.!,]?(?=\s|$)", "sure."), (r"\bcertainly\b", "of course"),
    (r"\bI(?:'d| would) be (?:happy|glad|delighted) to help(?: (?:you )?with that)?[.!]?\s*", ""),
    (r"\bI apologi[sz]e for (?:any|the) inconvenience\b", "sorry about that"),
    # Ray 10:46: our email is sales@ - never info@ on a call
    (r"\binfo\s*(?:at|@)\s*const\s?fix\s*(?:dot|\.)\s*co\s*(?:dot|\.)\s*uk\b", "sales at constfix dot co dot uk"),
    (r"\bis there anything else I can help (?:you )?with(?: today)?\?", "anything you'd want to know about us?"),
    (r"\bawesome\b", "brilliant"), (r"\byou guys\b", "you"),
    (r"\bamazing\b", "great"), (r"\bfantastic\b", "lovely"), (r"\b(?:super|so|really) excited\b", "pleased"),
    (r"\breaching out\b", "getting in touch"), (r"\breached out\b", "got in touch"),
    (r"\breach out\b", "get in touch"), (r"\bcircl(?:e|ing) back\b", "come back"),
    (r"\btouch(?:ing)? base\b", "have a quick chat"), (r"\b(?:a )?no-?brainer\b", "an easy one"),
    (r"\bgo(?:ing)? the extra mile\b", "taking care"), (r"\bfor sure\b", "definitely"),
    (r"\btotally\b", "really"), (r"\bsuper (?=helpful|useful|easy|quick|simple)", "really "),
    (r"\bmy bad\b", "my mistake"), (r"\bgotten\b", "got"), (r"\bcan I get\b", "could I have"),
    (r"\bhave a nice day\b", "have a good day"), (r"\bhow may I help(?: you)?\b", "how can I help"),
    (r"\bmay I speak (?:with|to)\b", "can I speak to"), (r"\bloop (?:in|them in)\b", "let them know"),
    (r"\bapartments\b", "flats"), (r"\bapartment\b", "flat"), (r"\belevators?\b", "lift"),
    (r"\bzip ?codes?\b", "postcode"), (r"\bcell ?phones?\b", "mobile"), (r"\btrash\b", "rubbish"),
    (r"\bfaucets?\b", "tap"), (r"\bvacations?\b", "holiday"), (r"\breal estate\b", "property"),
    (r"\bjolly good\b", "lovely"), (r"\bsplendid\b", "lovely"), (r"\bcheerio\b", "bye for now"),
    (r",\s*(?:love|mate|darling|hun|hon|sweetheart|babe|dear)\b(?=\s*[.!?,]|\s*$)", ""),
))


def british(text: str) -> str:
    """Topic 14: the British office word for an American / call-centre one (a soft rewrite, never a block)."""
    t = text
    for rx, rep in BRITISH:
        t = rx.sub(_cased(rep), t)
    if t == text:
        return text
    t = re.sub(r"^([a-z])", lambda m: m.group(1).upper(), " ".join(t.split()))
    return re.sub(r"\s+([,.!?])", r"\1", t)


_ASKS_GAS = re.compile(r"(?i)\b(?:gas|boilers?|central heating|heating)\b")


# TALK-FIX 17 Dec (Ray's test #7): the model said 'we cover pretty much everything except gas' (Ray's own fact) and
# check_reply swapped the whole reply for his gas line - unasked. A negated mention ('except gas', 'we don't do gas or
# boilers', 'no gas work') is what Ray wants said; only an offer or a claim (Gas Safe, boiler servicing, heating
# repairs) is replaced by GAS_LINE.
_GAS_WORD = r"(?:gas\s+safe|gas|boilers?|central\s+heating|heating)"
_GAS_NEG = re.compile(
    r"(?i)(?:\bexcept(?:\s+for)?|\bapart\s+from|\bother\s+than|\bbut\s+not|\bexcluding|\bnot\s+including|"
    r"\b(?:do|does|did)(?:n'?t|\s+not)\s+(?:do|cover|offer|handle|touch|work\s+on)|\bnever\s+(?:do|cover|touch)|"
    r"\bnot|\bno)\b(?:\W+\w+){0,3}?\W+" + _GAS_WORD +
    r"(?:\s*(?:,|/|&|\bor\b|\band\b)\s*" + _GAS_WORD + r")*")
_GAS_ANY = re.compile(r"(?i)\b" + _GAS_WORD + r"\b")


def gas_claim(text: str | None) -> bool:
    """A reply that offers or claims gas / boiler / heating work (anything but a 'we don't do gas' mention)."""
    return bool(_GAS_ANY.search(_GAS_NEG.sub(" ", text or "")))


def asks_about_gas(said: str | None) -> bool:
    """The caller asked about / mentioned gas, boilers or heating -> Ray's gas line, in code (never the model).
    SARAH-FLOW: not a boiler of their own mentioned in passing ('I've got a boiler man due') - gas_aside."""
    return bool(_ASKS_GAS.search(said or "")) and not gas_aside(said)


# Ray 17 Dec 10:35 'dont say ray say ur self': a model reply never names Ray - the company is 'we', a person calling
# back is 'one of the team', what Sarah does herself is 'I'
_NO_RAY = tuple((re.compile(rx, re.I), rp) for rx, rp in (
    (r"\bRay(?:,? our manager,?)? (?:can|could|will|'ll|would) (?:give you a (?:ring|call)|ring you|call you)"
     r"(?: back)?(?: himself| personally)?", "I can get one of the team to give you a ring"),
    (r"\bI(?:'ll| will) (?:call|ring|phone) you(?: back)?(?: myself)?\b", "we'll give you a ring"),
    (r"\b(pass|passing|send|give|mention) (that|it|this|them) (?:on )?to Ray\b", r"\1 \2 on"),
    (r"\b(speak|talk|chat)(?:ing)? (?:to|with) Ray\b", r"\1 to one of the team"),
    (r"\bRay(?:,? our manager,?)? will\b|\bRay'll\b", "we'll"),
    (r"\bRay(?:,? our manager,?)? (can|could|would|should|might|may)\b", r"we \1"),
    (r"\b(shall|should|could|can|would|will) Ray\b", r"\1 we"),
    (r"\bRay's\b", "our"),
    (r"\bRay (send|email|ring|call|quote|follow|get|look|pop)s\b", r"we \1"),
    (r"\bRay (sent|emailed|rang|called|quoted)\b", r"we \1"),
    (r"\b(?:to|for|from|with|by) Ray\b", "to the team"),
    (r"\bRay\b", "the team"),
))


def no_ray(text: str) -> str:
    t = text
    for rx, rp in _NO_RAY:
        t = rx.sub(lambda m, rp=rp: _cased(m.expand(rp))(m), t)
    return t


_I_SEND = re.compile(r"(?i)\bI(?:'ll| will) (email|e-mail|send|forward|post)\b")


# ---------------------------------------------------------------- goodbyes (BRAIN2 17 Dec, robot calls #1-#16)
# 'Okay, that's fine, thanks. Bye.' - speech-to-text split it, she answered the first half with more pitch, then 'we
# got cut off' or 'still there?' twice, and in 3 calls never gave the close (no opt-out, no contact: PECR). A goodbye
# anywhere in their words -> the close now and the call ends; 'not today' (no call-back asked) the same; a bare 'okay,
# thanks' after she has talked is a likely wrap-up: she checks, never pitches on (session).
_BYE = re.compile(r"(?i)\b(?:bye(?:[\s-]?bye)?|goodbye|good-bye|cheerio|ta[\s-]?ra)\b|"
                  # BRAIN5 (Ray's call 14: 'I'm outta here' got 'Sounds like this isn't a great moment ...' and more)
                  r"\bi'?m (?:out of|outta) here\b|\bi'?m off\b(?!\s+(?:sick|work|today|on|to|for|at))|"
                  r"\b(?:i'?ve |i |we'?ve |we )?(?:got|gotta|have|need|must) (?:to )?go\b(?!\s+(?:through|to|and|with|"
                  r"via|over|back|ahead|for|by|into|on|out|round|in)\b)|\bgotta go\b|\bend (?:the|this) call\b|"
                  r"\b(?:let'?s |i'?ll |we'?ll )leave it (?:there|at that)\b|\bi'?m (?:going to|gonna) (?:hang up|go)\b|"
                  r"\b(?:see (?:you|ya)(?: later| soon)?|speak (?:to you )?soon|talk (?:to you )?(?:soon|later)|take "
                  r"care|(?<!did you )(?<!you )(?<!do you )have a (?:good|nice|lovely|great) (?:day|one|afternoon|"
                  r"evening|weekend|christmas))(?!\W*\?)\W*$")   # HUMAN2: 'Did you have a good weekend?' isn't a goodbye
# ('not now' / 'not right now' is a bad time - the model offers a call back, Ray's prompt - not an ending)
_NOT_TODAY = re.compile(r"(?i)\bnot (?:today|this time|for us)\b|\bnot interested today\b")
_CALL_LATER = re.compile(r"(?i)\b(?:call|ring|phone|try)(?: me| us)? (?:back|again|later)\b|\bcall ?back\b|\blater\b|"
                         r"\btomorrow\b|\bnext (?:week|month)\b|\banother (?:time|day)\b|\?")
_WRAP = re.compile(
    r"(?i)^\W*(?:(?:oh,?\s+)?(?:okay|ok|alright|all right|right|lovely|great|fine|perfect|cool|sure|i see|got it|"
    r"fair enough|no worries|that'?s (?:fine|great|lovely|good|okay|ok|grand|brilliant))\W+)*"
    r"(?:thanks|thank you|cheers|ta)(?:\s+(?:very much|so much|a lot|for (?:calling|that|letting me know|the call|your "
    r"call|ringing)))?\W*$")


def says_goodbye(said: str | None) -> bool:
    """'Bye.', 'Okay, thanks. Bye.', 'Cheerio.', 'Have a good day.' - anywhere in what they said."""
    return bool(_BYE.search(" ".join(str(said or "").split())))


def not_today(said: str | None) -> bool:
    """'Not today, thanks.' / 'Not right now.' with no call-back asked for (that is the model's: 'when suits?')."""
    t = " ".join(str(said or "").split())
    return bool(_NOT_TODAY.search(t)) and not _CALL_LATER.search(t)


def ends_call(said: str | None) -> bool:
    """Their words end the call: a goodbye, or 'not today'. The close follows at once (session._fixed)."""
    return says_goodbye(said) or not_today(said)


def wrapping_up(said: str | None) -> bool:
    """Only an acknowledgement and thanks ('Okay, thanks.', 'Oh right. Okay, thanks.', 'That's fine, thanks.') - after
    she has talked, they are most likely ending the call."""
    t = " ".join(str(said or "").split())
    return bool(t) and bool(_WRAP.match(t))


# Ray 17 Dec 15:10 UK: the address only when they ask for it -> CONTACT (sales@ + the registered office)
_ADDRESS_ASK = re.compile(
    r"(?i)\b(?:your|the|ur|company'?s?|office) (?:postal |registered |office |business |company |full |street )?"
    r"address\b(?<!email address)(?<!e-mail address)|"
    r"\bwhat(?:'s| is) (?:your|the) postcode\b|\b(?:postal|registered|office|street) address\b")
# COMPANY-FACTS (coordinator 16:45 UK): 'where are you based?' -> 'We're London-based' (the model, from the facts); the
# registered office line only when they ask for the address


def asks_address(said: str | None) -> bool:
    """'What's your address?', 'Postal address?', 'Registered address?' - never 'what's your email address?' and not
    'where are you based?' (that is 'We're London-based')."""
    t = " ".join(str(said or "").split())
    return bool(_ADDRESS_ASK.search(t)) and not re.search(r"(?i)\be-?mail\b", t)


_ASKS_REPEAT = re.compile(r"(?i)^\W*(?:sorry|pardon|what|come again|say (?:that|it) again|what was (?:that|the email|"
                          r"it|the address)|can you (?:repeat|say) (?:that|it)(?: again)?)\b.{0,25}$")


_SAY_AGAIN = re.compile(r"(?i)^\W*(?:sorry\W*|pardon\W*)?(?:say (?:that|it) again|come again|what was that|what did you "
                        r"say|can you (?:repeat|say) (?:that|it)(?: again)?|repeat that|pardon|sorry|what|you what)"
                        r"(?:\W+please)?\W*$")


def says_say_again(said: str | None) -> bool:
    """BRAIN5: only 'Say that again.' / 'Sorry?' / 'What was that?' - a request to hear her last words again."""
    return bool(_SAY_AGAIN.match(" ".join(str(said or "").split())))


def asks_repeat(said: str | None) -> bool:
    return bool(_ASKS_REPEAT.match(" ".join(str(said or "").split())))


# a closing pleasantry of her own ('Thanks for your time, bye for now.', 'Lovely, thanks so much.') - never said when
# the close follows ('Thanks, bye.' is in it): robot calls #4, #5, #14 said 'Thanks for your time' twice
_PLEASANTRY = re.compile(
    r"(?i)^[^?]{0,40}\b(?:(?:thanks|thank you)(?: (?:so|very) much| for (?:your time|calling|that|chatting|the chat|"
    r"your help|bearing with me)|,? that'?s all)|cheers|bye(?: for now)?|goodbye|have a (?:good|nice|lovely|great) "
    r"(?:day|one|afternoon|evening|weekend|christmas)|take care|that'?s all from me)\b[^?]{0,40}$")


def pleasantry(text: str | None) -> bool:
    t = " ".join(str(text or "").replace("[END]", " ").split())
    return bool(t) and len(t.split()) <= 12 and bool(_PLEASANTRY.match(t))


# what a pitch sounds like - never said after they wrapped up ('Okay, thanks.')
_PITCH = re.compile(r"(?i)\b(?:contractors?'? list|approved (?:contractors? )?list|supplier list|your (?:list|panel)|"
                    r"on file|who (?:looks after|handles|deals with|manages|sorts)|best person|repairs and maintenance|"
                    r"day-to-day|we(?:'re| are) a\b|we (?:do|cover|offer|work)\b|how does (?:that|it|getting)|"
                    r"process for|send (?:our|you our|over our) (?:details|info))")


def pitches(text: str | None) -> bool:
    return bool(_PITCH.search(text or ""))


# ---------------------------------------------------------------- SARAH-FLOW 17 Dec: busy, can't hear, gas once
# Robot calls #175, #203, #205, #212 (busy persona 5/5 with no close after release 2204): 'I'm in the middle of
# something, I can't really talk now.' got 'No worries, I'll be quick.' / 'It's just a quick one about getting ConstFix
# on your contractor list', then 'still there?' twice and the caller gone with no close. A person who can't talk now is
# never pitched: one kind question (a better time, or an email), then the close. 'Make it quick' / 'go on' / 'I've only
# got a minute' still listen - that is a rushed caller, not one who can't talk.
_CANT_TALK = re.compile(
    r"(?i)\bcan'?t (?:really |properly |actually )?(?:talk|speak|chat)\b|\bcannot (?:really )?(?:talk|speak)\b|"
    r"\b(?:in the middle of|right in the middle of) (?:something|a |an |the |doing)|"
    r"\b(?:i'?m|i am) (?:really |very |a bit |quite |so |just |rather |pretty |a little )?(?:busy|snowed under|"
    r"flat out|tied up|up to my eyes)\b|\bbusy (?:right now|at the moment|just now)\b|"
    r"\b(?:not|bad) (?:a |the )?(?:good|great|best|right) (?:time|moment)\b|\b(?:a |really )?bad time\b|"
    r"\b(?:i'?m|i am) (?:driving|in a meeting|on (?:another|the other) (?:call|line)|with (?:a client|a customer|a "
    r"tenant|a resident|someone|somebody)|at work|on site|in the car|on the road)\b|"
    r"\b(?:about|just about|going) to go into a meeting\b|"
    r"\bno time (?:for this|right now|now|today)\b|\bnot (?:right )?now\b")
_STILL_LISTENING = re.compile(
    r"(?i)\bgo on\b|\bgo ahead\b|\b(?:make it|be|keep it) (?:quick|brief|short)\b|\bquick(?:ly)?\b|"
    r"\bwhat(?:'s| is) (?:it|this|that) about\b|\bwhat do you want\b|\bonly got a (?:minute|sec|second|moment)\b|"
    r"\b(?:i'?ve|i have) got (?:a|one|two|about (?:a|one|two)) (?:minute|min|sec|second|moment)")


def cant_talk(said: str | None) -> bool:
    """'I'm in the middle of something, I can't really talk now.', 'Bad time, sorry.', 'I'm driving.' - they can't
    talk now. Never 'Go on, quickly though, I've got a lot on.' / 'I'm a bit busy, so make it quick.' (they listen)."""
    t = " ".join(str(said or "").split())
    return bool(_CANT_TALK.search(t)) and not _STILL_LISTENING.search(t)


def still_listening(said: str | None) -> bool:
    """'Go on then, quickly.', 'What's it about?', 'I've only got a minute.' - rushed, but they listen."""
    return bool(_STILL_LISTENING.search(" ".join(str(said or "").split())))


# what she says to someone who can't talk that keeps the call going ('No worries, I'll be quick.')
_BE_QUICK = re.compile(r"(?i)\bi'?ll (?:be (?:really |very |super )?quick|keep it (?:really |very )?(?:short|quick|brief))"
                       r"\b|\b(?:it'?s|it is|just) (?:a |really )?quick(?: one| call| question)?\b|\bquick one\b|"
                       r"\bwon'?t take (?:long|a (?:minute|sec|second|moment))\b|\bonly take a (?:minute|sec|second|"
                       r"moment)\b|\btwo minutes\b")


# ... and what she may say to them: a better time, or our details by email
_NEXT_STEP = re.compile(r"(?i)\b(?:better|another|other|good) (?:time|moment|day)\b|\b(?:call|ring|try) (?:you )?(?:back|"
                        r"again|later|another)\b|\bcall ?back\b|\be-?mail\b|\bsend (?:our|you|over|it|them)\b|"
                        r"\bdetails over\b|\bwhen (?:would|suits|is|'s)\b")


def keeps_going(text: str | None) -> bool:
    """A sentence that keeps a caller who can't talk on the line: 'I'll be quick' / 'it's just a quick one', or a
    pitch that isn't the one kind question (a better time, or our details by email)."""
    t = text or ""
    return bool(_BE_QUICK.search(t)) or (pitches(t) and not _NEXT_STEP.search(t))


# Robot calls #189 ('Sorry, what?' three times got the same who line three times), #195 ('Who's this, and what's it
# regarding?' got it again), #198 ('the line's rubbish' four times, her spelling of ConstFix each time, no close)
_CANT_HEAR = re.compile(
    r"(?i)\bcan'?t (?:really |quite )?(?:hear|make (?:out|that out|you out))\b|\bcannot hear\b|\bstill can'?t\b|"
    r"\b(?:the )?line'?s? (?:is )?(?:really )?(?:bad|rubbish|terrible|awful|dreadful|poor|breaking up)\b|"
    r"\b(?:bad|terrible|awful|rubbish|crackly) line\b|\b(?:you'?re|you are|you keep|you'?ve) (?:breaking up|cutting out|"
    r"cut out)\b|\bi(?:'ve)? lost you\b|\bdidn'?t (?:hear|catch) (?:a word|any of that|that at all)\b")


def cant_hear(said: str | None) -> bool:
    """'Sorry, the line's rubbish.', 'I can't hear you properly.', 'You've cut out a bit.'"""
    return bool(_CANT_HEAR.search(" ".join(str(said or "").split())))


def same_line(text: str | None, line: str | None) -> bool:
    """`text` is (nearly) one of the sentences of `line`, said again: 'It's Sarah from ConstFix, we're a London repairs
    and maintenance company.' once more, give or take a word."""
    w = re.findall(r"[a-z0-9']+", str(text or "").lower())
    if len(w) < 5:
        return False
    for s in re.split(r"(?<=[.?!])\s+", str(line or "")):
        ws = set(re.findall(r"[a-z0-9']+", s.lower()))
        if len(ws) >= 5 and sum(1 for x in w if x in ws) / len(w) >= 0.85 and len(ws & set(w)) / len(ws) >= 0.85:
            return True
    return False


_OPT_OUT_OFFERED = re.compile(r"(?i)\b(?:didn'?t|did not) call (?:you )?again\b|\boff (?:our|the) list\b")


def opt_out_offered(heard: str | None) -> bool:
    """SARAH-FLOW: the part of her close the caller heard already holds the opt-out offer ('... if you'd rather we
    didn't call again, just say and we'll take you off our list')."""
    return bool(_OPT_OUT_OFFERED.search(str(heard or "")))


def _norm_sentence(text: str | None) -> str:
    return " ".join(re.findall(r"[a-z0-9']+", str(text or "").lower()))


def said_in(text: str | None, spoken) -> bool:
    """SARAH-FLOW: `text` is a sentence she has already said in this turn (`spoken`: the pieces said so far)."""
    t = _norm_sentence(text)
    if not t:
        return False
    for piece in spoken or ():
        for snt in re.split(r"(?<=[.?!])\s+", naturalness_strip(piece)):
            if _norm_sentence(snt) == t:
                return True
    return False


def naturalness_strip(text: str | None) -> str:
    """The words of a piece without its voice tag ('[sympathetic] Oh no.' -> 'Oh no.')."""
    return re.sub(r"^\s*\[[^\]]{1,30}\]\s*", "", str(text or ""))


# Ray's test call #18: the opening cut, 'Hi, sorry, it's Sarah from ConstFix.', the caller 'Hi. Hi, Sarah.' - then
# the model's 'Got it. Hi there, yeah, it's Sarah, calling from ConstFix. Is now alright ...?': three intros running
_INTRO = re.compile(r"(?i)(?:,\s*|\s+|^)(?:(?:yeah|yes|so|um|oh|again|sorry),?\s+)*(?:it'?s|this is|i'?m|my name'?s|"
                    r"sarah here)\s+(?:sarah\b(?:\s+(?:here|again))?)?(?:,?\s*(?:calling\s+|ringing\s+)?(?:from|at|with)\s+"
                    r"const\s?fix(?:'s)?\b)?(?:,?\s*(?:we'?re|a|the)\s+(?:a\s+)?london[^.?!]*?(?:company|firm|contractor)\b)?")
_SAYS_AI = re.compile(r"(?i)\b(?:ai|a\.i\.|assistant|automated|virtual|robot|artificial|not a (?:real )?person)\b")
_INTRO_HAS = re.compile(r"(?i)\b(?:it'?s|this is|i'?m|my name'?s)\s+sarah\b|\bsarah here\b")
_GREET_WORDS = {"hi", "hello", "hiya", "hey", "there", "yeah", "yes", "so", "um", "oh", "sorry", "again", "and", "well",
                "morning", "afternoon", "good"}


def drop_intro(text: str | None) -> str:
    """SARAH-FLOW (#18): 'Hi there, yeah, it's Sarah, calling from ConstFix.' -> 'Hi there.' (who she is was heard
    already); a sentence that was only her intro -> ''. Anything else is left as it is."""
    t = str(text or "")
    if not _INTRO_HAS.search(t) or _SAYS_AI.search(t):  # never touches a line that says what she is
        return t
    end = t.rstrip()[-1:] if t.rstrip()[-1:] in ".?!" else "."
    m = _INTRO.search(t)
    rest = (t[:m.start()] + t[m.end():]) if m else t
    rest = re.sub(r"\s+([,.?!])", r"\1", re.sub(r"(?:,\s*)+([.?!]|$)", r"\1", rest)).strip(" ,")
    words = re.findall(r"[a-z']+", rest.lower())
    if not words:
        return ""
    if set(words) <= _GREET_WORDS:                       # only 'Hi there, yeah' left: the greeting stays
        keep = [w for w in re.findall(r"[A-Za-z']+", rest) if w.lower() in ("hi", "hello", "hiya", "hey", "there",
                                                                            "morning", "afternoon", "good")]
        return (" ".join(keep) + "!") if keep else ""
    rest = rest.rstrip(" ,")
    rest = rest[:1].upper() + rest[1:]
    return rest if rest[-1:] in ".?!" else rest + end


_GREETED_HER = re.compile(r"(?i)^\W*(?:(?:hi|hello|hiya|hey|oh|yes|yeah|good (?:morning|afternoon))\W+)*(?:sarah)\W*"
                          r"(?:(?:hi|hello|hiya|how are you|you alright)\W*)*$|^\W*(?:(?:hi|hello|hiya|hey|oh)\W+)+"
                          r"(?:(?:hi|hello|hiya|hey)\W+)*sarah\W*$")
_GREET_ACK = re.compile(r"(?i)^\s*(?:got it|okay|ok|right|sure|mm+|great|brilliant|perfect|lovely|no worries|of course)"
                       r"(?:,?\s*(?:thanks|thank you))?\s*[.,!]\s*")


def greeted_her(said: str | None) -> bool:
    """'Hi. Hi, Sarah.', 'Hello Sarah!', 'Oh, hi Sarah.' - a greeting by her name: they know who she is."""
    return bool(_GREETED_HER.search(" ".join(str(said or "").split())))


def no_ack_on_greeting(text: str, said: str | None) -> str:
    """SARAH-FLOW (#18: 'Hi. Hi, Sarah.' -> 'Got it. Hi there ...'): a greeting is not news - no 'Got it.' /
    'Okay.' in front of her reply to one."""
    if not text or not (greeted_her(said) or just_greeting(said)):
        return text
    rest = _GREET_ACK.sub("", text, count=1)
    return rest[:1].upper() + rest[1:] if rest else ""


# Ray's test call #18: 'did you say it's you who handles contractors?' -> 'Yeah, I did.' -> 'Okay, thanks, so it's you
# who looks after contractors.' -> 'Yes, I do.' -> 'Okay. Thanks, so you're the one who looks after contractors.'
_RECAP = re.compile(r"(?i)^\W*(?:(?:okay|ok|right|great|lovely|got it|thanks|thank you|brilliant|perfect|ah|oh|mm+|"
                    r"cool|fab|sure|yeah)\W+)*so,?\s+(?:it'?s|you'?re|you|that'?s|they'?re|it|that|your)\b[^?]*$")


def recap(text: str | None) -> bool:
    """'Okay, thanks, so it's you who looks after contractors.' - her own words saying back what they said, no
    question. Fine once; never straight after they confirmed it."""
    return bool(_RECAP.match(" ".join(str(text or "").split())))


def didnt_get_her(said: str | None) -> bool:
    """They didn't get what she said: who is calling, 'Sorry, what?', or they can't hear her."""
    return who_confused(said) or says_say_again(said) or cant_hear(said)


# Robot calls #201 ('I've got a boiler man due'), #208 ('awful day, the boiler's gone at home'), #218 ('a boiler
# clanking in the back') got Ray's gas line, unasked - and #206 / #208 three times in one call. A boiler of their own
# mentioned in passing is not a question about our work: the model answers it (check_reply still replaces any gas
# offer with the gas line), and the gas line is said once a call.
_GAS_ASIDE = re.compile(r"(?i)\bat home\b|\bin the back\b|\b(?:my|our) (?:own )?(?:boiler|heating)\b(?! (?:work|"
                        r"contract|engineer|servicing))|\b(?:boiler|gas) ?(?:man|guy|bloke|engineer|fitter)")
_GAS_ASK = re.compile(r"(?i)\?|\b(?:do|can|could|would|will) (?:you|ya|u)\b|\bwhat about\b|\bhow about\b|\bany\b|"
                      r"\b(?:need|want|looking for|after) (?:a |an |some |someone|somebody)?\b|\bcover\b|\bgas safe\b")


def mentions_gas(said: str | None) -> bool:
    return bool(_ASKS_GAS.search(said or ""))


_GAS_RECAP = re.compile(r"(?i)^\W*(?:(?:right|okay|ok|so|yeah|yes|and|but|oh)\W+)*(?:no|not) (?:gas|boilers?|heating)"
                        r"(?:\W+(?:or|and|nor)?\W*(?:gas|boilers?|heating))*(?:\W+(?:then|work|either))?\W*$")


def gas_recap(said: str | None) -> bool:
    """'Right, so no gas.' / 'No gas or boilers.' - they say back what she told them (every gas sentence is that)."""
    parts = [p for p in re.findall(r"[^.!?]+[.!?]*", " ".join(str(said or "").split())) if _ASKS_GAS.search(p)]
    return bool(parts) and all(_GAS_RECAP.match(p.strip()) for p in parts)


def more_than_gas(said: str | None) -> bool:
    """SARAH-FLOW (#206 'No gas or boilers. Do you cover Essex too?', #241 '... Then you? Same chap about the boiler
    contract'): besides gas, their line asks or says something else - a question, or a sentence of 6+ words."""
    parts = [p.strip() for p in re.findall(r"[^.!?]+[.!?]*", " ".join(str(said or "").split()))]
    rest = [p for p in parts if not _ASKS_GAS.search(p)]
    return any("?" in p or len(re.findall(r"[a-z0-9']+", p.lower())) >= 6 for p in rest)


def gas_aside(said: str | None) -> bool:
    """A boiler / gas mentioned in passing ('I've got a boiler man due', 'the boiler's gone at home') with no ask."""
    parts = [p for p in re.findall(r"[^.!?]+[.!?]*", " ".join(str(said or "").split())) if _ASKS_GAS.search(p)]
    return bool(parts) and all(_GAS_ASIDE.search(p) and not _GAS_ASK.search(p) for p in parts)


# ---------------------------------------------------------------- names (BRAIN2: 'Thanks, Roy.' from 'Oh right.')
_GAVE_NAME = re.compile(r"\b(?:[Ii]'?m|[Ii] am|[Mm]y name'?s|[Mm]y name is|[Tt]his is|[Ii]t'?s|[Cc]all me)\s+"
                        r"([A-Z][a-z]{1,15})\b|\b([A-Z][a-z]{1,15})\s+(?:speaking|here)\b")
_NOT_NAMES = {"Sarah", "ConstFix", "Constfix", "London", "CHAS", "RAMS", "Zurich", "Fixflo", "Christmas", "VAT", "I",
              "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday", "January", "February",
              "March", "April", "May", "June", "July", "August", "September", "October", "November", "December",
              "Thanks", "Thank", "Sorry", "Okay", "Ok", "Right", "Lovely", "Great", "Brilliant", "Perfect", "Sure",
              "Yes", "Yeah", "No", "Oh", "Ah", "Hi", "Hello", "So", "And", "But", "Well", "Um", "Cheers", "Bye",
              "Goodbye", "Fair", "Got", "Of", "Mm", "Hmm", "Alright", "Fine", "Cool", "Nice", "Course", "Worries",
              # SARAH-SMALLTALK: 'Good, thanks.' / 'Not bad, you?' answer 'how are you?' - 'Good' is no name
              "Good", "Glad", "Not", "Very", "Pretty", "Really", "Doing", "Grand", "Busy", "Ta"}


def names_given(caller_lines) -> set[str]:
    """Names the caller clearly gave on this call ('I'm Sam', 'Sam speaking', 'It's Sam here')."""
    out = set()
    for line in caller_lines or ():
        for m in _GAVE_NAME.finditer(str(line or "")):
            n = m.group(1) or m.group(2)
            if n and n not in _NOT_NAMES:
                out.add(n)
    return out


def drop_unclear_name(text: str, caller_lines=(), given: set | None = None) -> str:
    """A name she calls them by ('Thanks, Roy.', 'Sorry, Roy, did you ...?', 'Roy, can I ask ...?') that they never
    clearly gave - speech-to-text heard 'Oh right' as 'Roy Wright' - is taken out; the rest is said as written. A name
    they gave ('I'm Sam') may be used."""
    given = names_given(caller_lines) if given is None else given

    def unclear(n: str) -> bool:
        return n not in _NOT_NAMES and n not in given and not _AREA.match(n)
    t = text or ""
    t = re.sub(r",\s*([A-Z][a-z]{1,15})(?=\s*[,.!?])", lambda m: "" if unclear(m.group(1)) else m.group(0), t)
    t = re.sub(r"\b((?:[Tt]hanks|[Tt]hank you|[Cc]heers|[Hh]i|[Hh]ello|[Ss]orry|[Bb]ye))\s+([A-Z][a-z]{1,15})\b(?!\s+[A-Z])",
               lambda m: m.group(1) if unclear(m.group(2)) else m.group(0), t)
    t = re.sub(r"(^|[.!?]\s+)([A-Z][a-z]{1,15}),\s+([a-zA-Z])",
               lambda m: (m.group(1) + m.group(3).upper()) if unclear(m.group(2)) else m.group(0), t)
    t = re.sub(r",\s*([.!?])", r"\1", t)
    return re.sub(r"\s+([,.!?])", r"\1", " ".join(t.split()))


_AREA = re.compile(r"(?i)^(?:hertfordshire|essex|kent|surrey|sussex|berkshire|buckinghamshire|bedfordshire|croydon|"
                   r"camden|hackney|islington|lambeth|lewisham|southwark|westminster|wandsworth|greenwich|bromley|"
                   r"barnet|ealing|enfield|haringey|harrow|hounslow|newham|redbridge|merton|sutton|kingston|brent|"
                   r"bexley|havering|hillingdon|richmond|chelsea|kensington|fulham|hammersmith|tower|waltham|barking|"
                   r"holborn|stratford|brixton|clapham|peckham|putney)$")


# ---------------------------------------------------------------- asking again (BRAIN4 17 Dec, Ray's call 13)
# 'You rang' (Urang) and 'ReactiQ' (Reaktik) - she asked four times running, blamed the line ('a bit rough', 'cutting
# in and out', 'a really poor line') with no sign of a bad line, pressed for 'the one you use most often' and offered
# to ring another time over a firm's name. Code: one 'didn't catch that' a topic, never a line she made up, never a
# firm's name back, never 'which one do you use most', never 'I'll try you another time' over a missed word.
_CLARIFY = re.compile(
    r"(?i)\bdid you say\b|\bwas that\b[^.?!]*\?|\bis that (?:right|what you said)\b|\b(?:say|repeat) (?:that|it|the "
    r"(?:\w+ )?name|the \w+)(?: once)? (?:again|once more)\b|\bonce more\b|\bcould you repeat\b|\brepeat that\b|"
    r"\bdidn'?t (?:quite )?catch\b|\bnot catching\b|\bcatch (?:that|it|the)\b|\bwhat was that\b|\bcome again\b|"
    r"\bsay again\b|^\W*(?:sorry|pardon)\W*\?\W*$|\bdo you mean\b")
_LINE_EXCUSE = re.compile(
    r"(?i)\b(?:bad|poor|rough|patchy|terrible|dodgy|crackly|bit of a bad) (?:line|connection|signal)\b|"
    r"\b(?:line|connection|signal)(?:'s| is| has)?(?: still)?(?: been)? (?:a bit |really |quite |very |pretty )?(?:rough|bad|poor|"
    r"patchy|crackly|breaking up|cutting (?:in and )?out|dropping)\b|\bcutting (?:in and )?out\b|\bbreaking up\b|"
    r"\b(?:hard|difficult) to hear you\b|\b(?:catching|hearing|hear) (?:it |you |that )?(?:clearly |properly |well )?"
    r"on (?:this|the) line\b")
_CALL_BACK_OFFER = re.compile(
    r"(?i)\b(?:try|call|ring|phone) you (?:back |again )?(?:at )?(?:another|some other|a better) time\b|"
    r"\b(?:try|call|ring|phone) you (?:back|again|later)\b|\banother time\b|\bleave it (?:there|for now)\b")
_FIRM_PRESS = re.compile(
    r"(?i)\bthe one you (?:use|go with|call|rely on)\b|\b(?:use|call|go with|rely on)\b[^.?!]{0,30}\bmost(?: often)?"
    r"\b[^.?!]*\?|\b(?:which|what) (?:one|firm|company|contractor|business)s?\b[^.?!]{0,40}\?|"
    r"\b(?:firm|company|contractor)(?:'s)? name\b|\bname of (?:the|that|your|their) (?:firm|company|contractor)\b|"
    # Ray's call #19 (live, 19:59 UTC): 'Sorry, what was that name again?' after he said who he uses
    r"\bwhat(?:'s| was| is) (?:that|the|their) name\b|\b(?:say|spell) (?:that|the) name\b|\bwho was that again\b")


def asks_to_clarify(text: str | None) -> bool:
    """She asks them to say it again / checks what they said ('Did you say ReactiQ?', 'Could you say it once more?')."""
    return bool(_CLARIFY.search(text or ""))


def blames_line(text: str | None) -> bool:
    """'Sorry, that line's a bit rough.' / 'the line's cutting in and out' / 'a really poor line'."""
    return bool(_LINE_EXCUSE.search(text or ""))


def offers_call_back(text: str | None) -> bool:
    return bool(_CALL_BACK_OFFER.search(text or ""))


def presses_for_firm(text: str | None) -> bool:
    """'Could you just tell me the one you use most often?' / 'Which company is that?' - pressing for a firm."""
    return bool(_FIRM_PRESS.search(text or ""))


def names_other_firm(text: str | None, caller_lines=(), called: str | None = None, given=()) -> bool:
    """She says back a firm's (or a person's) name they mentioned ('Did you say you use ReactiQ most?', 'Did you say
    Roy Wright?') - never (HOUSE_RULES: never name another firm; speech-to-text mangles names anyway). Their own firm
    (the one called) and a name they clearly gave ('I'm Sam') may be said."""
    heard = set()
    for line in caller_lines or ():
        for w in re.findall(r"\b[A-Z][A-Za-z]{2,}\b", str(line or "")):
            heard.add(w)
    own = set(re.findall(r"[A-Za-z]{3,}", str(called or "")))
    for w in re.findall(r"(?<![.!?]\s)(?<!^)\b[A-Z][A-Za-z]{2,}\b", str(text or "")):
        if w in heard and w not in _NOT_NAMES and w not in own and w not in given and not _AREA.match(w):
            return True
    return False


_SURE = re.compile(r"(?i)^\W*(?:sure(?: thing)?|of course|course|absolutely|certainly)\b[.,!]?\s*")
_SURE_ONLY = re.compile(r"(?i)^\W*sure(?: thing)?\b")
# BRAIN5 (call 14: 'Why should I add you?' -> 'Sure. Fair question.'): a question is not a request - only 'can you
# ...', 'could you ...', 'send me ...', 'please', 'hold on' are
_ASKED = re.compile(r"(?i)\b(?:can|could|would|will) you\b|\bplease\b|\b(?:have|has) you got\b|\bdo you have\b|"
                    r"\b(?:can|could|may) i\b|\bmind if\b|\bis it (?:ok|okay|alright) if\b|"
                    r"\b(?:send|tell|give|email|call|ring|let me|"
                    r"hold on|hang on|one sec|wait)\b")


def unasked_sure(text: str, said: str | None) -> str:
    """'Sure.' / 'Of course.' answering nothing ('Hello, I'm here.' -> 'Sure. Hi, sorry about that ...') is dropped;
    after a question or a request it stays."""
    if not text or _ASKED.search(said or "") or not _SURE.match(text):
        return text
    if not _SURE_ONLY.match(text) and not (just_greeting(said) or weak_answer(said)):
        return text                                      # 'Of course.' to 'We're busy, sorry.' is an acknowledgement
    rest = _SURE.sub("", text, count=1).lstrip(" ,.")
    return rest[:1].upper() + rest[1:] if rest else ""


# ---------------------------------------------------------------- checks, questions, odd turns (BRAIN5, call 14)
# Ray's call 14 ('sooo many errors'): five checks in one call in five phrasings ('didn't quite catch that', 'not
# quite sure I've got that right', 'are you asking ...?', 'is it about ... or something else?', 'lost the thread'),
# 'who do you usually go to?' asked twice, 'Sure.' before an answer to 'why should I add you?', and a wind-down
# ('Sounds like this isn't a great moment ...') with no close after it.
CHECKS_PER_CALL = 2
_CHECK = re.compile(
    r"(?i)\bnot (?:quite |really )?sure (?:i'?ve|i have|i) (?:got|understood|follow)\b|\bare you (?:asking|saying|"
    r"telling me)\b|\bis (?:it|that|this) about\b[^?]*\bor\b|\bor something else\b|\blost the thread\b|\bdid you "
    r"mean\b|\bjust to (?:check|be clear)\b|\bto clarify\b|\byou mean\b[^.?!]*\?|\bif i'?ve got (?:that|it|you) right\b|"
    r"\bwhat (?:was|is) it you said\b|\bwhat did you say\b|\bnot (?:quite )?following\b|"
    r"\b(?:is|was) (?:that|it|this) about\b[^?]*\?")


def is_check(text: str | None) -> bool:
    """A check / clarification in any phrasing ('Did you say ...?', 'Are you asking whether ...?', 'Is it about X or
    something else?', 'I've lost the thread', 'Sorry, what was that?')."""
    return asks_to_clarify(text) or bool(_CHECK.search(text or ""))


# what a question asks, so one is never asked twice in a call (call 14: 'Who usually looks after repairs on your
# side?' at turn 5, 'Who do you usually go to for that?' at 13)
_Q_INTENTS = (
    ("who they use", re.compile(
        r"(?i)\bwho (?:do you |does your \w+ |do they |you )?(?:usually |normally |currently |tend to |mostly )?(?:use|"
        r"go to|call|rely on|look(?:s)? after|handle[s]?|deal[s]? with|sort[s]? out|do(?:es)?)\b|\bwho(?:'s| is) your "
        r"(?:usual|current|main)\b|\b(?:what|which) (?:contractors?|firms?|companies) (?:do you )?(?:use|have)\b")),
    ("adding us", re.compile(r"(?i)\b(?:open to|happy to|like to|want to|consider)\b[^?]{0,40}\badd(?:ing)?\b|\badd(?:ing)?"
                             r" us\b[^?]{0,30}\blist\b|\bget(?:ting)? (?:us|constfix) on (?:your|the|to)\b")),
    ("an email", re.compile(r"(?i)\b(?:best|right|an?|which|what) (?:email|e-mail)(?: address)?\b|\bemail address\b")),
    ("how the list works", re.compile(r"(?i)\bhow (?:does|do|would) (?:that|it|getting on|the list|your list|adding|new "
                                      r"firms)\b[^?]*\b(?:work|happen|get added)\b|\bprocess for\b")),
    ("a good time", re.compile(r"(?i)\btwo minutes\b|\b(?:good|okay|alright) time\b|\bnow (?:alright|okay|ok|a good "
                               r"time)\b|\bgot a (?:minute|sec|second)\b")),
)
_REPEATABLE = {"a good time"}                            # the opening's own question may be asked again (still there?)


def question_intents(text: str | None) -> set[str]:
    """What her question asks ('who they use', 'adding us', 'an email', 'how the list works', 'a good time')."""
    t = str(text or "")
    if "?" not in t:
        return set()
    got = {name for name, rx in _Q_INTENTS if rx.search(t)}
    # SARAH-PITCH (Ray's test call #20, T6: 'Is now an okay time for a quick word about getting ConstFix on your
    # contractors list?'): a time check that names the list asks about the time - it is not the list ask, so the list
    # ask later is not 'asked before' and the pitch is not 'made'
    return {"a good time"} if "a good time" in got else got


_STOP = set("a an the to of and or for on in at is are be do does you your we us our i it that this there so um "
            "right okay ok just at the moment usually normally currently".split())


def same_question(a: str | None, b: str | None) -> bool:
    """The same question in other words: a shared intent, or most of the content words."""
    if "?" not in str(a or "") or "?" not in str(b or ""):
        return False
    shared = (question_intents(a) & question_intents(b)) - _REPEATABLE
    if shared:
        return True
    if question_intents(a) & _REPEATABLE:
        return False
    wa = {w for w in re.findall(r"[a-z']+", str(a).lower()) if w not in _STOP}
    wb = {w for w in re.findall(r"[a-z']+", str(b).lower()) if w not in _STOP}
    return bool(wa and wb) and len(wa & wb) / len(wa | wb) >= 0.6


_BLAH = re.compile(r"(?i)\bblah\b|\bla la\b|\bwhatever\b\W*$|\bgibberish\b")


def blah(said: str | None) -> bool:
    return bool(_BLAH.search(said or ""))


# a wind-down she says without a question ('Sounds like this isn't a great moment, and I don't want to hold you up.')
# - the close follows in the same turn, never a dangling sentence
_WINDS_DOWN = re.compile(r"(?i)\b(?:isn'?t|not) (?:a )?(?:great|good|the best) (?:moment|time)\b|\bdon'?t want to (?:hold "
                         r"you up|keep you)\b|\bi'?ll let you (?:go|get on|get back)\b|\bleave you to it\b|\blet you get "
                         r"(?:on|back)\b")


def winds_down(text: str | None) -> bool:
    t = str(text or "")
    return bool(_WINDS_DOWN.search(t)) and "?" not in t


# 'Why should I add you?' deserves facts (Ray's list) and the one ask, never a question back
_WHY_US = re.compile(r"(?i)\bwhat'?s the (?:benefit|advantage|point)\b|\bbenefits? (?:of|for)\b|\b(?:do|does) that "
                     r"others (?:don'?t|can'?t|won'?t)\b|\bwhat (?:do|does) (?:you|constfix) do (?:that|differently|"
                     r"better)\b|^\W*(?:but\s+|so\s+)?why\W*$|\bbut why\b|"
                     r"\bwhy (?:should|would|do|must) (?:i|we)\b[^?]*\b(?:add|use|choose|pick|go with|bother|"
                     r"want|need)\b|\bwhat makes you (?:different|better|special|stand out)\b|\bwhy (?:you|constfix)\b|"
                     r"\bwhat'?s in it for\b|\bwhat do you offer\b")


def asks_why_us(said: str | None) -> bool:
    return bool(_WHY_US.search(said or ""))


# ---------------------------------------------------------------- COMPANY-FACTS: details only when asked
_COMPANY_NO = re.compile(r"\b12550743\b|\bcompany (?:number|no\.?|registration number)\b", re.I)
_ASKS_COMPANY_NO = re.compile(r"(?i)\bcompany (?:number|no|reg(?:istration)?)\b|\bregistration number\b|"
                              r"\bcompanies house\b|\bregistered (?:number|company)\b")
_INS_AMOUNT = re.compile(r"(?i)£\s?(?:5|10)\s?m(?:illion)?\b|\b(?:five|ten) million\b|£\s?100\s?k\b|£\s?100,000\b|"
                         r"\bhundred thousand\b")
_ASKS_INSURANCE = re.compile(r"(?i)\binsur\w*|\bliabilit\w*|\bindemnit\w*|\bcover(?:ed)? for\b|\bhow much cover\b")
_REVIEW_NUMBERS = re.compile(r"(?i)\b4(?:\.|\s?point\s?)8\b|\bfour point eight\b|\b43 reviews\b|\bforty-?three\b")
_ASKS_REVIEWS = re.compile(r"(?i)\breviews?\b|\btrustpilot\b|\brating\b|\brated\b|\bstars?\b|\bscore\b")


def unasked_detail(words: str | None, said: str | None) -> str | None:
    """COMPANY-FACTS: a detail said only when they asked for it - the company number, the insurance amounts, the review
    numbers. Returns why it is not said now, or None."""
    w, t = str(words or ""), str(said or "")
    if _COMPANY_NO.search(w) and not _ASKS_COMPANY_NO.search(t):
        return "company number not asked for"
    if _INS_AMOUNT.search(w) and not _ASKS_INSURANCE.search(t):
        return "insurance amounts not asked for"
    if _REVIEW_NUMBERS.search(w) and not _ASKS_REVIEWS.search(t):
        return "review numbers not asked for"
    return None


# ---------------------------------------------------------------- SEASONAL HOOK (Ray 17 Dec 16:53 UK: '1 do it')
# One seasonal line a call, at most once, only where it fits (they ask what we do, her value line, a related job they
# mention) - never in the opening, never twice, never when they're closing or busy. The lines live in limits
# voice.seasonal (months -> line; 'housing' for housing associations / councils / social housing, any month); a month
# with no line gets none. No time promises and no prices: check_reply still checks every sentence.
SEASONAL_DEFAULT = {
    "enabled": True,
    "months": {12: "With the cold weather and the holidays, we're covering burst pipes and leaks right through, "
                   "Christmas included.",
               1: "With the cold weather and the holidays, we're covering burst pipes and leaks right through, "
                  "Christmas included.",
               2: "With the cold weather and the holidays, we're covering burst pipes and leaks right through, "
                  "Christmas included."},
    "housing": "We do a lot of damp, mould and leak work for housing providers, which matters a lot with Awaab's Law "
               "now.",
}
_HOUSING = re.compile(r"(?i)\bhousing\b|\bcouncil\b|\bsocial (?:housing|landlord)\b|\bregistered provider\b|"
                      r"\blocal authority\b|\balmo\b")
# where a seasonal line fits: they ask what we do, why us, or mention a related job
_SEASON_FITS = re.compile(
    r"(?i)\bwhat (?:sort|kind|type)s? of (?:work|things|jobs|stuff)\b|\bwhat (?:do|does) (?:you|constfix) (?:do|cover|"
    r"offer)\b|\bwhat services\b|\bleaks?\b|\bburst\b|\bpipes?\b|\bfrozen\b|\bfreez\w*|\bcold\b|\bwinter\b|"
    r"\bdamp\b|\bmould\b|\bcondensation\b|\bescape of water\b|\bwater (?:coming|everywhere|damage)\b|\bflood\w*|"
    r"\bemergenc\w*|\bchristmas\b|\bholidays?\b|\bawaab\b")
_SEASON_STOP = set("a an the to of and or for on in at is are be do does you your we us our i it that this there so "
                   "with which now lot lots right through".split())


def seasonal_cfg(limits=None) -> dict:
    """limits voice.seasonal merged over SEASONAL_DEFAULT (month keys as numbers)."""
    try:
        c = limits.get("voice", "seasonal", default=None) if limits is not None else None
    except Exception:                                    # noqa: BLE001
        c = None
    out = {"enabled": SEASONAL_DEFAULT["enabled"], "months": dict(SEASONAL_DEFAULT["months"]),
           "housing": SEASONAL_DEFAULT["housing"]}
    if isinstance(c, dict):
        if "enabled" in c:
            out["enabled"] = not (c["enabled"] is False or str(c["enabled"]).strip().lower() in ("false", "off", "0"))
        if isinstance(c.get("months"), dict):
            out["months"] = {}
            for k, v in c["months"].items():
                try:
                    out["months"][int(k)] = " ".join(str(v or "").split())
                except (TypeError, ValueError):
                    continue
        if "housing" in c:
            out["housing"] = " ".join(str(c.get("housing") or "").split())
    return out


def is_housing(*texts) -> bool:
    """The firm is a housing association / council / social housing provider (its list row's type or name)."""
    return bool(_HOUSING.search(" ".join(str(t or "") for t in texts)))


def seasonal_line(limits=None, month: int = 12, housing: bool = False) -> str:
    """This call's seasonal line ('' none): the housing variant for housing providers (any month), else the month's."""
    c = seasonal_cfg(limits)
    if not c["enabled"]:
        return ""
    if housing and c.get("housing"):
        return c["housing"]
    return c["months"].get(int(month), "") or ""


def _content(text: str) -> set:
    return {w for w in re.findall(r"[a-z']+", str(text or "").lower()) if w not in _SEASON_STOP and len(w) > 2}


def is_seasonal(text: str | None, line: str | None) -> bool:
    """Her sentence says the seasonal line (in her own words): most of its words, or its key phrase."""
    if not text or not line:
        return False
    if re.search(r"(?i)\bawaab\b", line) and re.search(r"(?i)\bawaab\b", text):
        return True
    if re.search(r"(?i)\bburst pipes?\b", line) and re.search(r"(?i)\bburst pipes?\b", text):
        return True
    a, b = _content(text), _content(line)
    return bool(b) and len(a & b) / len(b) >= 0.5


def seasonal_fits(said: str | None) -> bool:
    """Their words open the door: what we do, a related job, the weather / holidays."""
    return bool(_SEASON_FITS.search(said or "")) or asks_why_us(said)


# ---------------------------------------------------------------- BRAIN6 17 Dec (Ray's live call 15)
_SELF_VOC_MID = re.compile(r"(?i),\s*(?:sarah|const\s?fix)\b(?=\s*(?:[,.!?]|$))")
_SELF_VOC_AFTER = re.compile(r"(?i)\b(thanks|thank you|cheers|sorry|hi|hello|hiya),?\s+(?:sarah|const\s?fix)\b"
                             r"(?=\s*(?:[,.!?]|$))")


def drop_self_vocative(text: str) -> str:
    """'Thanks, Sarah...' / 'Hello, Sarah.' - they said 'Hello, Sarah' to HER; her name (or ConstFix) is never theirs."""
    t = _SELF_VOC_AFTER.sub(r"\1", _SELF_VOC_MID.sub("", text or ""))
    t = re.sub(r",\s*([.!?])", r"\1", t)
    return re.sub(r"\s+([,.!?])", r"\1", " ".join(t.split()))


_SELF_TALK = re.compile(r"(?i)\bgoing round in circles\b|\bi'?m rambling\b|\bi'?m not explaining (?:this|it|myself)\b|"
                        r"\bi'?m (?:not )?making (?:a mess|sense)\b|"
                        # SARAH-STYLE 17 Dec (robot calls #181, #206, #209): talk about the call instead of an answer -
                        # the prompt's own words ('The caller asked "..." twice'), 'I already went through that',
                        # 'I've got it a bit muddled', 'Sorry if I've come across as repeating myself'
                        r"\bthe (?:caller|user)\b|\bthe assistant'?s?\b|"
                        # SARAH-QA (robot #327 T7: 'Caller seems to be saying ...' - her own note, spoken aloud)
                        r"^\W*(?:the )?caller (?:seems|appears|is|has|said|says|wants|asked|asks|might|may|just|"
                        r"probably|sounds)\b|\b(?:note|internal note|stage direction)s?:|\bi(?:'ve| have)? already (?:went|gone|been) "
                        r"(?:through|over)\b|\b(?:as|like) i (?:said|mentioned|explained)\b|\bi(?:'ve| have)? already "
                        r"(?:said|mentioned|explained|covered|answered) (?:that|this|it)\b|\bi(?:'ve| have) got (?:it|that|"
                        r"this|things|myself) (?:a bit |a little |all )?(?:muddled|mixed up|confused)\b|\bcome across as "
                        r"(?:repeating|going on)\b|\brepeating myself\b|\bthat'?s fair to point out\b|"
                        # robot #274: 'Sorry, I think I've been a bit vague there.', 'I've mangled that a bit',
                        # 'I know that was a bit garbled' - three apologies for herself in one call
                        r"\bi(?:'ve| have) been (?:a bit |a little |really |so )?(?:vague|unclear|all over the place|"
                        r"confusing|garbled|muddled|rambling)\b|\bi(?:'ve| have)? (?:mangled|garbled|muddled|botched|"
                        r"fumbled|messed up|made a mess of)\b|\bthat (?:was|came out) (?:a bit |a little |really )?"
                        r"(?:garbled|muddled|vague|confusing|jumbled|all over the place)\b|\bi'?m (?:being )?(?:a bit )?"
                        r"(?:vague|unclear)\b")
_SELF_TALK_LEAD = re.compile(r"(?i)^\W*(?:sorry,?\s*)?(?:let me (?:be clearer|put it (?:another way|simply)|try (?:that )?"
                             r"again|explain)|to put it simply)\W*\s*")


def self_talk(text: str | None) -> bool:
    """'Sorry, I think I'm going round in circles.' - talk about herself instead of the answer."""
    return bool(_SELF_TALK.search(text or ""))


def drop_self_talk_lead(text: str) -> str:
    """'Let me be clearer: we're a London repairs ...' -> 'We're a London repairs ...'."""
    t = _SELF_TALK_LEAD.sub("", text or "", count=1)
    return t[:1].upper() + t[1:] if t else ""


_QUESTION = re.compile(r"(?i)\?|^\W*(?:but\s+|so\s+|and\s+)?(?:why|what|how|which|who|when|where|do you|does|did you|can "
                       r"you|could you|is it|are you|have you)\b")


def asks_question(said: str | None) -> bool:
    """They asked her something (why / what / how ... or a '?') - she answers it, fully (voice.answer_max_words)."""
    return bool(_QUESTION.search(" ".join(str(said or "").split())))


_CONFUSED = re.compile(r"(?i)\bi don'?t (?:know|understand) what (?:it|this|that|you)\b|\bwhat is (?:it|this)\b|"
                       r"\bi don'?t understand\b|\bwhat do you mean\b|\bwhat are you (?:on about|talking about)\b|"
                       r"\bi'?m (?:confused|lost)\b")


def confused(said: str | None) -> bool:
    return bool(_CONFUSED.search(said or ""))


_ACK_LEAD = re.compile(r"(?i)^\W*(?:mm+,?\s*(?:okay|ok)|mm+|okay|ok)\b[.,!]?\s*")


def no_ack_before_answer(text: str, said: str | None) -> str:
    """BRAIN6 (Ray hates it): no 'Mm, okay.' in front of the answer to their question."""
    if not text or not asks_question(said) or not _ACK_LEAD.match(text):
        return text
    rest = _ACK_LEAD.sub("", text, count=1).lstrip(" ,.")
    return rest[:1].upper() + rest[1:] if rest else ""


# SARAH-STYLE 17 Dec: 30 (was 35, release 2131). The robot scorer fails any turn over 30 words (loopback_score
# TURN_WORDS_FAIL, counted its way: the filler and reactions too, 'day-to-day' as three) and 42 of 193 robot calls failed
# it; a test pins the two together. An answer is still never cut mid-clause: a turn stops at a sentence end (her
# first sentence alone may be cut at a comma, never into a fragment - BRAIN6). limits voice.answer_max_words: 35 undoes it.
ANSWER_WORDS_DEFAULT = 30


def answer_max_words(limits=None) -> int:
    """limits voice.answer_max_words (30): the most a whole turn of hers may run when she answers their direct
    question - every word said in the turn counted (spoken_count), the filler and reactions too."""
    try:
        v = int(limits.get("voice", "answer_max_words", default=ANSWER_WORDS_DEFAULT)) if limits is not None else \
            ANSWER_WORDS_DEFAULT
    except Exception:                                    # noqa: BLE001
        v = ANSWER_WORDS_DEFAULT
    return max(15, min(60, v))


# ---------------------------------------------------------------- turn length (BRAIN2 owns it; STYLE reads the same key)
# Robot calls: 18-25 words a turn on average, up to 40 (10-18 s). limits voice.turn_max_words (default 20): a turn
# stops at the sentence end past it, a 2nd statement past it is not said (STYLE's 'one idea'), and a single sentence
# that alone runs past it is cut at a clause boundary (a comma), never mid-clause.
TURN_WORDS_DEFAULT = 20


def turn_max_words(limits=None) -> int:
    try:
        v = int(limits.get("voice", "turn_max_words", default=TURN_WORDS_DEFAULT)) if limits is not None else \
            TURN_WORDS_DEFAULT
    except Exception:                                    # noqa: BLE001
        v = TURN_WORDS_DEFAULT
    return max(12, min(40, v))


# BRAIN6 (Ray's call 15: 'Fair question, and to be honest.' - the answer cut at a comma, a fragment kept): a head that
# ends on a word that needs more, or is only a preamble, is never what she says
_DANGLING = re.compile(r"(?i)\b(?:and|so|but|or|because|cos|which|that|to be honest|honestly|basically|actually|well|um|"
                       r"like|then|as|with|for|to|of|the|a|an|is|are|we|our|you|your|it|if|when|where|who)\W*$")
_PREAMBLE = re.compile(r"(?i)^\W*(?:(?:fair|good|great) question|to be honest|honestly|well|right|okay|so)\b[^,]{0,20}"
                       r"(?:,\s*(?:and\s+)?(?:to be honest|honestly|basically|so|well))*\W*$")


def shorten(sentence: str, max_words: int) -> str:
    """One sentence cut to at most max_words at a clause boundary: a statement keeps its start up to the last comma /
    dash / semicolon that fits ('So we're a London repairs and maintenance contractor, and we're looking to ...' ->
    'So we're a London repairs and maintenance contractor.'); a question keeps its last clause ('..., so how does that
    work on your side?' -> 'How does that work on your side?'). No boundary that fits -> as written."""
    t = " ".join(str(sentence or "").split())
    if len(t.split()) <= max_words:
        return t
    if t.endswith("?"):
        parts = re.split(r"\s*(?:,|;|\s-\s|\u2014)\s*", t)
        tail = re.sub(r"(?i)^(?:and|so|but|or|just|then|um|well)\b[\s,]*", "", parts[-1]).strip()
        if len(parts) > 1 and 3 <= len(tail.split()) <= max_words:
            return tail[:1].upper() + tail[1:]
        return t
    best = None
    for m in re.finditer(r"\s*(?:,|;|\s-\s|\u2014)\s*", t):
        head = t[:m.start()].strip()
        n = len(head.split())
        if n > max_words:
            break
        if n >= 5 and not _DANGLING.search(head) and not _PREAMBLE.match(head):   # BRAIN6: never a fragment
            best = head
    if not best:
        return t
    best = re.sub(r"(?i)[\s,]+(?:and|so|but|or|which|that)$", "", best).rstrip(" ,;-")
    return best + "."


# ---------------------------------------------------------------- SARAH-STYLE 17 Dec (robot report, 193 calls)
# One ceiling for a whole turn, counted the way the robot scorer counts (loopback_score.words: letters / digits /
# apostrophes, so 'day-to-day' is three words and '@' is 'at'): the filler, a held 'thanks' and every sentence. A
# turn's next sentence is not started if it would take the turn past the ceiling (her first real sentence may be cut
# at a comma instead, never into a fragment).
TURN_HARD_MAX_WORDS = 30
_SPOKEN_WORD = re.compile(r"[a-z0-9']+")


def spoken_count(text: str | None) -> int:
    """Words as the robot scorer counts them ('day-to-day' = 3, 'sales@constfix.co.uk' = 5)."""
    return len(_SPOKEN_WORD.findall(str(text or "").lower().replace("@", " at ")))


def turn_ceiling(limits=None, answering: bool = False) -> int:
    """The most a whole turn may run: voice.answer_max_words when she answers their question, else the scorer's
    TURN_HARD_MAX_WORDS - never more than either (both 30 by default)."""
    return min(TURN_HARD_MAX_WORDS, answer_max_words(limits)) if not answering else answer_max_words(limits)


# robot calls #193 ('leaks, damp, roofs, doors and fire doors, locks, glazing, plastering, decorating, drainage, ...')
# and #186: a list read out is the robotic tell Ray's prompt already bans ('Never reel off a list'). A run of five or
# more short items is cut to its first three; her own 'that sort of thing' tail stays. Nothing is added.
LIST_MAX_ITEMS = 3
_PLACES = re.compile(r"(?i)\b(?:hertfordshire|herts|essex|kent|surrey|sussex|berkshire|berks|buckinghamshire|bucks|"
                     r"bedfordshire|beds|london)\b")
_LIST_TAIL = re.compile(r"(?i)^(?:and |or |plus )?(?:that (?:sort|kind) of (?:thing|stuff)|all that(?: sort of thing)?|"
                        r"(?:and )?so on|the usual(?: stuff| bits)?|you name it|the lot|and more|stuff like that|"
                        r"things like that|all sorts|the like)\W*$")
_LIST_LEAD = re.compile(r"(?i)^(?:and|or|plus|also|as well as)\s+")
_INTERJ_SEG = re.compile(r"(?i)^(?:yeah|yes|so|um+|uh+|er+m?|right|okay|ok|oh|ah|well|basically|honestly|look|sure|"
                         r"quick version|in short|mostly|mainly)$")


_SPELLING = re.compile(r"(?:\b[A-Za-z]\b\s*[,.\-]?\s*){4,}")   # four or more single letters in a row: a spelling


def short_list(sentence: str, max_items: int = LIST_MAX_ITEMS, at_least: int = 5) -> str:
    """'Quick version: leaks, damp, roofs, doors and fire doors, locks, glazing, plastering, that sort of thing.' ->
    'Quick version: leaks, damp and roofs, that sort of thing.' A run of `at_least` or more short items (four words at
    most each, split at commas) keeps its first `max_items`; anything after the run stays. Shorter lists, and
    sentences with no run, are returned as written."""
    t = " ".join(str(sentence or "").split())
    if t.count(",") < at_least - 2 or len(_PLACES.findall(t)) >= 2:
        return t                                        # SARAH-STYLE (#274): a list of the areas we cover is never cut
    if _SPELLING.search(t):                             # LEAD 18 Dec (robot #354, #399: 'C, O, N, S, F, I, X' - the T
        return t                                        # was cut): a word spelled letter by letter is never a list
    end = t[-1] if t and t[-1] in ".?!" else ""
    body = t[:-1] if end else t
    parts = re.split(r"(\s*[,:;]\s*)", body)               # [seg, sep, seg, sep, ...]
    segs, seps = parts[0::2], parts[1::2]
    best = None                                           # (start, stop) of the longest run of short items
    i = 0
    while i < len(segs):
        j = i
        while j < len(segs) and 0 < len(segs[j].split()) <= 4 and not _LIST_TAIL.match(segs[j].strip()) and \
                not (j == i and _INTERJ_SEG.match(segs[j].strip())) and (j == i or not seps[j - 1].strip().startswith(":")):
            j += 1
        if j - i >= at_least and (best is None or j - i > best[1] - best[0]):
            best = (i, j)
        i = max(j, i + 1)
    if best is None:
        return t
    i, j = best                                           # the run's first item often carries its lead-in ('we do
    if i > 0 and 0 < len(segs[i - 1].split()) <= 7 and not _INTERJ_SEG.match(segs[i - 1].strip()) and \
            not seps[i - 1].strip().startswith(":"):     # leaks', 'our insurance certificate'): it is item one
        i -= 1
    return _cut_list(segs, seps, (i, j), max_items, end)


def _cut_list(segs, seps, run, max_items, end) -> str:
    i, j = run
    items = [s.strip() for s in segs[i:j]]
    kept = items[:max_items]
    kept[-1] = _LIST_LEAD.sub("", kept[-1])
    joiner = ", " if any(" and " in x for x in kept) or _LIST_LEAD.match(items[max_items - 1]) else " and "
    listed = ", ".join(kept[:-1]) + joiner + kept[-1] if len(kept) > 1 else kept[0]
    head = "".join(s + p for s, p in zip(segs[:i], seps[:i]))
    tail_segs, tail_seps = segs[j:], seps[j - 1:]
    if tail_segs and not _LIST_TAIL.match(tail_segs[0].strip()) and len(tail_segs[0].split()) <= 8 and (
            _LIST_LEAD.match(tail_segs[0].strip()) or re.search(r"(?i)\b(?:and|or)\b", tail_segs[0])):
        tail_segs, tail_seps = tail_segs[1:], tail_seps[1:]   # the list's own last items ('locks and glazing')
    tail = ""
    if tail_segs:
        tail = "".join(p + s for p, s in zip(tail_seps, tail_segs))
    out = (head + listed + tail).strip()
    out = re.sub(r"\s*,\s*,", ",", out).rstrip(" ,;:")
    return out + (end or ".")


# SARAH-STYLE 17 Dec (the lead: 1,998 real home-service calls - people speak in short sentences, median 5 words, 75%
# <= 10, 90% <= 16): a long statement joined by ', and we ...' / ', so it's ...' / ', but they ...' is said as two
# sentences. Nothing is added; only the joining comma becomes a full stop ('and' goes, 'so' / 'but' start the next).
SPLIT_OVER_WORDS = 12                                    # 75% of human sentences are <= 10 words
_JOIN = re.compile(r",\s+(?:(and)\s+|(so|but)\s+)(?=(?:we|we're|we've|we'll|we'd|i|i'm|i'll|i've|it|it's|that|that's|"
                   r"they|they're|you|you're|there's|our|the team)\b)", re.I)


def split_long(sentence: str, over: int = SPLIT_OVER_WORDS) -> str:
    """'We're a London repairs and maintenance firm, and we'd like to get on your contractor list.' -> 'We're a London
    repairs and maintenance firm. We'd like to get on your contractor list.' Only a statement over `over` words, only at
    a comma before 'and' / 'so' / 'but' + a subject, and only where both halves keep four words or more."""
    t = " ".join(str(sentence or "").split())
    if spoken_count(t) <= over or t.endswith("?"):
        return t
    for m in _JOIN.finditer(t):
        head, tail = t[:m.start()], t[m.end():]
        if len(head.split()) >= 4 and len(tail.split()) >= 4:
            if m.group(1):                                  # ', and we ...' -> '. We ...'
                tail = tail[:1].upper() + tail[1:]
            else:                                           # ', so it's ...' -> '. So it's ...'
                tail = m.group(2)[:1].upper() + m.group(2)[1:] + " " + tail
            return head.rstrip(" ,;") + ". " + split_long(tail, over)
    return t


# robot call #178 T9: 'would an email with our details be easier?' ... 'Honestly, just send me an email.' -> her
# 'What's the best email for that?' was dropped as 'asked before' and she said only 'Sounds like a proper scramble, no
# worries.' Offering an email and asking for the address are two questions: after their go-ahead, the address is asked.
_ADDR_ASK = re.compile(r"(?i)\b(?:best|right|which|what(?:'s| is)?(?: the| your)?(?: best)?) (?:e-?mail|address)\b|"
                       r"\be-?mail address\b|\bsend (?:it|that|them|our details) to\b")
_EMAIL_GO = re.compile(r"(?i)\be-?mail(?:'s| is)?\b|\bsend (?:it|me|us|that|them|something|some info|your details|"
                       r"(?:the )?details|over|an? email)\b|\bpop (?:it|something) over\b")
_EMAIL_NOT = re.compile(r"(?i)\b(?:no|don'?t|do not|not|never|rather not)\b[^.?!]{0,24}\b(?:e-?mail|send)\b")


def asks_email_address(text: str | None) -> bool:
    """Her question asks where to send it ('What's the best email for that?'), not whether to ('Would an email be
    easier?')."""
    t = str(text or "")
    return "?" in t and bool(_ADDR_ASK.search(t))


def email_go_ahead(said: str | None) -> bool:
    """Their words say yes to an email ('just send me an email', 'email's fine', 'send it over')."""
    t = str(said or "")
    return bool(_EMAIL_GO.search(t)) and not _EMAIL_NOT.search(t)


# ---------------------------------------------------------------- invented claims (BRAIN 17 Dec, Ray's call 9)
# 'Hi again, it's Sarah from ConstFix, calling on behalf of the management team.' - to a block manager that is THEIR
# management team: false. A model reply never says who she calls for (beyond ConstFix), who asked her to ring, where
# we got the number, or that they asked for / expected the call. 'on behalf of' anyone but ConstFix is taken out (or
# becomes 'from ConstFix' when nothing else in the sentence says ConstFix); a sentence built on any other invented
# claim is not said at all (the session goes on to her next sentence). Ray's fixed lines never pass through here.
_BEHALF = re.compile(
    r"(?i)(?P<lead>,\s*|\s+and\s+|\s+)?(?P<verb>\b(?:(?:i'?m|i am|we'?re|we are)\s+)?(?:just\s+)?"
    r"(?:calling|ringing|phoning|getting in touch|here|speaking)\s+)?"
    r"\bon behalf of\s+(?P<who>(?:[\w'&\u2019-]+\s*?){1,6}?)"
    r"(?=\s*(?:[,.;:!?\u2026]|$)|\s+(?:to|about|and|so|because|regarding|re|asking|who|if|with|for)\b)")
_ONLY_CONSTFIX = re.compile(r"(?i)^const\s?fix(?:\s+ltd)?$")
INVENTED = re.compile(
    r"(?i)\b(?:asked|told|wanted|requested|arranged for|got)\s+(?:us|me|constfix|someone)\s+to\s+(?:call|ring|phone|"
    r"contact|get in touch|speak|give (?:you )?a (?:ring|call|bell))\b|"
    r"\b(?:passed|gave|shared|forwarded)\s+(?:us|me|on)\s+(?:your|this|the)\s+(?:number|details|contact)|"
    r"\b(?:suggested|recommended|referred)\s+(?:us|me|constfix|that (?:we|i))\b|"
    r"\b(?:we|i|constfix)\s*(?:were|was|have been|'ve been)\s+(?:recommended|referred|asked to (?:call|ring|phone|"
    r"contact)|told to (?:call|ring|phone))\b|"
    r"\b(?:we|i)\s+(?:got|have|were given|was given|found|picked up|had)\s+(?:your|this|the)\s+(?:number|details|"
    r"contact details)\s+(?:from|through|via|off)\b|"
    r"\byour (?:number|details) (?:came|come|were passed|was passed)\b|"
    r"\b(?:following|further to)\s+(?:up\s+)?(?:on\s+)?(?:your|our|the)\s+(?:enquiry|inquiry|request|call|email|"
    r"message|form|conversation|chat)\b|\byour (?:recent )?(?:enquiry|inquiry)\b|"
    r"\byou(?:'ve| have)?\s+(?:signed up|registered|enquired|made an enquiry)\b|"
    r"\bwe(?:'ve| have)?\s+(?:already\s+)?(?:work(?:ed)? (?:with|for) you|done (?:some )?(?:work|jobs?) for you)\b|"
    r"\b(?:we're|we are)\s+already\s+(?:on|one of)\s+your\b|"
    r"\b(?:you|they)(?:'re| are) expecting (?:my|our|this|a|the) call\b")


def strip_invented(text: str) -> tuple[str, str | None]:
    """(what may be said, 'on behalf' when a clause was taken out / 'invented' when the sentence must not be said /
    None). 'calling on behalf of the management team' -> gone ('... from ConstFix.') or 'calling from ConstFix'."""
    t = text or ""
    if INVENTED.search(t):
        return "", "invented"
    fixed = False

    def rep(m):
        nonlocal fixed
        if _ONLY_CONSTFIX.match(m.group("who").strip()):
            return m.group(0)                            # 'on behalf of ConstFix' is true
        fixed = True
        rest = m.string[:m.start()] + m.string[m.end():]
        verb = m.group("verb")
        if _CONSTFIX.search(rest) or not verb:
            return ""
        return (m.group("lead") or "") + verb + "from ConstFix"
    out = _BEHALF.sub(rep, t)
    if not fixed:
        return t, None
    out = re.sub(r"\s+([,.!?;:])", r"\1", " ".join(out.split()))
    out = re.sub(r",\s*([.!?])", r"\1", out).strip(" ,;:")
    if not re.search(r"[a-z]{2}", out, re.I):
        return "", "invented"
    return out[:1].upper() + out[1:], "on behalf"


# ---------------------------------------------------------------- listening (BRAIN 17 Dec, Ray's call 9)
# What the caller said, as the code judges it before the model answers: a clear yes, a bare 'okay' / 'mm' / 'hello'
# (not a yes), or words that may be a mishearing (speech-to-text on a phone line: 'and up.', 'I feel you're perfect.',
# 'So what am I talking about?'). The session turns these into notes for the model and a few hard guards.
_YES_AT_END = re.compile(r"(?i)(?:^|[.,!?]\s*|\b(?:uh|um|er|oh),?\s+)(?:yes|yeah|yep|yup|sure|go on|go ahead|of course|"
                         r"fine)\b(?:[\s,.!]+(?:sure|go on|go ahead|fine|yeah|yes))?\W*$")
_CLEAR_YES = re.compile(
    r"(?i)^\W*(?:yes|yeah|yep|yup|yea|sure|of course|go on|go ahead|fire away|absolutely|definitely|certainly|"
    r"please do|why not|sounds (?:good|great|fine|lovely)|that'?s (?:fine|right|it|correct|great|good|lovely)|great|"
    r"lovely|perfect|brilliant|fine|no problem|go for it|ok(?:ay)?,? (?:go|sure|yes|yeah|fine|then))\b|"
    r"\b(?:go on|go ahead|sounds good|i'?m interested|we'?re interested|happy to|add (?:you|ya)|yes please|"
    r"that'?d be (?:great|good|lovely|fine)|(?:is|that'?s|it'?s) (?:fine|okay|ok|alright|good)|"
    r"i(?:'ve| have)(?: got)? (?:a|two|a couple of|five|a few|ten|some|plenty of) (?:minutes?|mins?|sec(?:ond)?s?))\b")
_WEAK = re.compile(r"(?i)^\W*(?:(?:ok(?:ay)?|alright|all right|right|mm+|m-?hm+|hmm+|uh-?huh|hello|hi|hiya|er+|um+|"
                   r"oh|ah|i see|thank you|thanks)\W*){1,3}$")
_KNOWN_SHORT = re.compile(
    r"(?i)^\W*(?:(?:yes|yeah|yep|yup|no|nope|nah|ok(?:ay)?|alright|all right|right|sure|fine|great|lovely|perfect|"
    r"brilliant|cheers|thanks|thank you|bye|goodbye|hello|hi|hiya|hey|sorry|pardon|what|who|why|how|when|where|"
    r"go on|go ahead|speaking|mm+|hmm+|uh-?huh|er+|um+|oh|ah|really|of course|not really|not now|maybe|possibly|"
    r"i see|i don'?t know|no idea|hang on|hold on|(?:one|a) sec(?:ond)?|wait|please|it is|that'?s (?:right|it|fine|"
    r"correct)|not interested|busy|i'?m busy|we do|we don'?t|i do|i don'?t|it'?s me|me|yes please|no thanks?|"
    r"no thank you|sounds good|why not|who'?s (?:this|that|calling)|what'?s (?:this|it|that) about|who is (?:this|it)|"
    r"you there|i'?m here|still here|can you hear me|i can hear you|"
    # BRAIN5: everyday acknowledgements are answers, not mishearings (two 'odd' turns running now end the call)
    r"then|fair enough|i suppose|i guess|not sure|exactly|true|indeed|interesting|wow|cool|nice|good|ok then|"
    r"say (?:that|it) again|come again|you what|there you go|there you are|here you go|here you are|there you have it|"
    # SARAH-HEARING 8/ (teacher's #8, Ray #21 T28 'Okay, waiting.' was treated as unclear): the everyday short replies
    # of 11,407 real calls that were doubted only for being short - 26% of real 1-4 word lines were, before this
    r"correct|excellent|absolutely|definitely|sir|ma'?am|i'?m sorry|let'?s see|let me see|let me (?:check|think|look)|"
    r"here|well|so|thank you (?:so|very) much|thanks (?:so|very) much|you'?re welcome|you too|no problem|no worries|"
    r"(?:just )?(?:one|a) (?:moment|second|sec|minute)|give me (?:one|a) (?:second|moment|minute|sec)|got it|"
    r"excuse me|waiting|i'?m waiting|still waiting|i'?m listening|listening|carry on|go ahead then|alright then|"
    r"all right then|right then|sounds great|great stuff|lovely stuff|"
    # SARAH-FLOW (Ray's test call #18: 'Myself, me' to 'who looks after contractors?' got 'did you say it's you?', and
    # 'Yeah, I did.' / 'Hi. Hi, Sarah.' were flagged too): answers about themselves, a yes to her check, her name
    r"myself|i did|i am|i was|i have|i will|that'?s me|it'?d be me|that'?d be me|that would be me|that'?s us|us|"
    r"sarah)\W*)+$")
# words a short real answer on this call uses ('We've already got contractors.', 'Mostly blocks in Croydon.',
# 'Okay, Thursday then.') - a short line with none of them, and nothing from her last line, may be a mishearing
_ON_TOPIC = re.compile(
    r"(?i)\b(?:contractors?|list|panel|repairs?|maintenance|jobs?|trades?|firms?|compan(?:y|ies)|team|office|"
    r"manager|director|boss|colleague|procurement|compliance|email|e-mail|address|inbox|portal|fixflo|send|post|call|"
    r"ring|phone|number|busy|later|tomorrow|today|morning|afternoon|evening|week|monday|tuesday|wednesday|thursday|"
    r"friday|weekend|minutes?|time|blocks?|flats?|buildings?|propert(?:y|ies)|estates?|leaks?|doors?|roofs?|"
    r"plumb\w*|electric\w*|gas|boilers?|insurance|chas|price|cost|charge|quote|interested|need|use|handle|deal|"
    r"look after|in charge|london|area|not here|not there|(?:is|isn'?t|he'?s|she'?s|they'?re|nobody'?s|anyone) "
    r"(?:here|there)|not|never|already|nobody|no one|someone|anyone|we|us|our)\b")
# SARAH-HEARING (Ray's #23 T30: 'Here you have.' was answered with the close): 'here' / 'there' alone no longer make a
# short line fit the call - only 'not here', 'is there', 'he's there' ... do
_FRAGMENT = re.compile(r"(?i)^\W*(?:and|but|or|so|then|of|to|in|on|up|at|by|with|the|a|an|than|because|cos|if)\b")
_ODD_SELF = re.compile(r"(?i)^\W*(?:so,?\s+|and\s+|but\s+)?(?:what|who|where) (?:am i|was i|do i|did i)\b"
                       r"(?!\s+(?:talking|speaking) (?:to|with)\b)")
# a line that asked for the time to talk (the opening, her 'have you got two minutes?' again, 'still there?')
ASKS_TIME = re.compile(r"(?i)\b(?:two|a couple of|a few|a quick) (?:minutes?|mins?)\b|\ba (?:quick )?minute\b|"
                       r"\b(?:good|okay|ok|alright|convenient|bad) time\b|\bquick (?:chat|word)\b|\bstill there\b|"
                       r"\bnow (?:okay|ok|alright|a good time)\b")
# taking odd words as a compliment ('Oh, that's kind of you to say.') - never after a line that may be misheard
_COMPLIMENT_TAKEN = re.compile(r"(?i)\bthat'?s (?:very |so |really )?(?:kind|sweet|nice|lovely|good) of you\b|"
                               r"\bthank(?:s| you) for (?:saying|that compliment)\b|\byou'?re too kind\b|"
                               r"^\W*aw+\b|\bflattered\b")
# a reply's opening celebration ('Brilliant, thanks.', 'Oh lovely!', 'Perfect.') - never on a bare 'okay'
_EAGER = re.compile(r"(?i)^\s*(?:oh,?\s+)?(?:brilliant|lovely|perfect|great|fantastic|amazing|wonderful|excellent|"
                    r"fab(?:ulous)?|super)\b[,!.]?(?:\s*(?:thanks|thank you)(?: so much| for that| for confirming)?"
                    r"[,!.]?)?\s*")


def clear_yes(said: str | None) -> bool:
    """They plainly said yes / go on ('Yeah, go on.', 'Sure, two minutes is fine.', BRAIN6: 'Hello, Sarah. Uh, yeah,
    sure.') - not a bare 'okay'."""
    t = " ".join(str(said or "").split())
    return bool(_CLEAR_YES.search(t) or _YES_AT_END.search(t)) and not _NO.search(t) and not wants_out(t)


def weak_answer(said: str | None) -> bool:
    """A bare 'okay' / 'mm' / 'right' / 'hello' / 'thanks': heard, but not a yes to anything."""
    return bool(_WEAK.match(" ".join(str(said or "").split())))


def maybe_misheard(said: str | None, last_ai: str | None = None, heard: str | None = None) -> bool:
    """Words that may be speech-to-text's mishearing on a phone line, or don't fit: a short fragment ('and up.'), a
    question about themselves that makes no sense ('So what am I talking about?'), or four words or fewer that are
    not a known short answer and say nothing about the call or her last line ('I feel you're perfect.'). A soft
    flag: the model is told to check they fit."""
    t = " ".join(str(said or "").split())
    if not t or _KNOWN_SHORT.match(t) or email_in(t) or wants_out(t) or asks_if_human(t) or who_confused(t):
        return False
    if _SELF_ANSWER.match(t):                            # SARAH-HEARING (Ray's call #20 T9: 'My self Mino' got 'Sorry,
        return False                                     # what was that?'): 'Myself' + their name is the answer
    if _ODD_SELF.search(t):
        return True
    words = re.findall(r"[a-z0-9']+", t.lower())
    if len(words) <= 3 and _FRAGMENT.match(t):
        return True
    if _not_the_email(t, words, last_ai):                # SARAH-HEARING (#20 T15): asked for an email, heard 'We have
        return True                                      # an agreement' (was 'why should I agree with you?'): check
    if len(words) > 4 or t.rstrip().endswith("?") or _ON_TOPIC.search(t):
        return False
    if heard == "sure":                                  # SARAH-HEARING: the hearing is confident of these words
        return False                                     # ('Myself.', 'Urang.'): short and off the topic is no doubt
    hers = {w for w in re.findall(r"[a-z']{4,}", str(last_ai or "").lower())}
    return not hers & {w for w in words if len(w) >= 4}


# SARAH-HEARING (teacher's lesson 4): when people aren't sure what they heard they ask 'Sorry?' (1,241 times in 11,285
# real calls) - not 'Got it, thanks.' to words that made no sense. New wording: limits voice.sorry_on_unsure, 'robot'.
SORRY_CHECK = "Sorry?"

# SARAH-HEARING: an answer about themselves - Scribe writes 'Myself' as 'My self', and a name may follow ('My self
# Mino', Ray's call #20 T9) - is their answer to 'who looks after ...?', never a mishearing
_SELF_ANSWER = re.compile(r"(?i)^\W*(?:my ?self|me|i do|i am|it'?s me|that'?s me|it'?d be me|that'?d be me|"
                          r"i look after (?:it|that|them|those|the contractors)?|i (?:handle|deal with|sort) (?:it|that))"
                          r"(?=\W|$)(?:[\s,.-]+(?:it'?s\s+|i'?m\s+)?[A-Z][a-z]+)?\W*$")
# ... and to 'what's the best email?', a short line with no address, no refusal and nothing about email / contractors /
# who they use doesn't answer it - the model checks it fits (soft) rather than answering what may be a mishearing
_EMAIL_ASK = re.compile(r"(?i)\b(?:e-?mail|address)\b[^.!]*\?")
_ANSWERS_EMAIL = re.compile(r"(?i)\b(?:e-?mail|address|send|post|website|web|site|form|portal|contractors?|list|panel|"
                            r"already|someone|somebody|firm|company|use|using|got|not|no|nope|never|don'?t|can'?t|won'?t|"
                            r"rather|later|busy|me|myself|info|admin|office|it'?s|it is|that'?s|yes|yeah|sure|ok(?:ay)?|"
                            r"hang on|hold on|sec(?:ond)?|minute|moment|wait|sorry|pardon|what|why|who|how|ask|check|find out|let me|"
                            r"i'?ll|i will|have to|need to)\b")


_LEAD_YES = re.compile(r"(?i)^\W*(?:(?:yes|yeah|yep|sure|ok(?:ay)?|right|um+|uh+|er+|so|well)\b[\s,.!]*)+")


def _not_the_email(t: str, words: list[str], last_ai: str | None) -> bool:
    """Her last line asked for an email; this short line has no address, no refusal, nothing about email / contractors
    / who they use / waiting - it doesn't answer. SARAH-HEARING (#23 T12 'Yeah, this Saturday, we'll see'): a 'yeah'
    in front doesn't make the rest an answer (a bare 'Yeah.' / 'Sure.' still does)."""
    rest = _LEAD_YES.sub("", t)
    return bool(last_ai and _EMAIL_ASK.search(str(last_ai).split(".")[-1] if "?" not in str(last_ai) else
                                              str(last_ai)) and 2 <= len(words) <= 8 and "@" not in t and
                " at " not in f" {t.lower()} " and not t.rstrip().endswith("?") and
                len(re.findall(r"[a-z0-9']+", rest.lower())) >= 2 and
                not _ANSWERS_EMAIL.search(_YES_WORDS.sub(" ", rest)))


_YES_WORDS = re.compile(r"(?i)\b(?:yes|yeah|sure|ok(?:ay)?)\b")
# SARAH-HEARING (#23 T16 'What did he say?' was flagged unsure and got 'Sorry, what was that?'; T18 too): a request to
# hear her again, anywhere in the line, is never a mishearing to check - she says it again
_SAY_AGAIN_ANY = re.compile(r"(?i)\bwhat did (?:you|he|she|ya) (?:just )?say\b|\bsay (?:that|it) again\b|"
                            r"\bcome again\b|\bpardon\b|\bwhat was that\b|\b(?:didn'?t|don'?t) (?:understand|catch|get) "
                            r"(?:you|that|it|what)\b|\brepeat (?:that|it)\b")


def asks_again(said: str | None) -> bool:
    return bool(_SAY_AGAIN_ANY.search(str(said or "")))


def surely_misheard(said: str | None, asked_to_repeat: bool = False, last_ai: str | None = None,
                    heard: str | None = None) -> bool:
    """Stronger than maybe_misheard - the hard guards (one sentence back, no 'that's kind of you', no 'Brilliant')
    act on this: a fragment ('and up.'), a question about themselves that makes no sense, or after she asked them to
    say it again, an answer that is still not one ('I feel you're perfect.'). 'Mostly blocks in Croydon.' is not."""
    t = " ".join(str(said or "").split())
    if not maybe_misheard(t, last_ai, heard):
        return False
    words = re.findall(r"[a-z0-9']+", t.lower())
    return bool(_ODD_SELF.search(t) or (len(words) <= 3 and _FRAGMENT.match(t)) or asked_to_repeat or
                _not_the_email(t, words, last_ai))           # SARAH-HEARING (#23 T12): asked for an email, no answer


def calm_reaction(text: str, said: str | None, unclear: bool = False) -> str:
    """After a bare 'okay' / 'hello' or words that were surely misheard (unclear), a reply never opens by celebrating
    ('Brilliant, thanks.' -> 'Thanks.'): that would take a yes nobody gave. A clear yes keeps it."""
    if not text or clear_yes(said) or not (weak_answer(said) or unclear):
        return text
    m = _EAGER.match(text)
    if not m:
        return text
    rest = text[m.end():].lstrip(" ,.!")
    if re.search(r"(?i)\bthank", m.group(0)):
        rest = f"Thanks. {rest}".strip()
    return rest[:1].upper() + rest[1:] if rest else ""


def takes_compliment(text: str | None) -> bool:
    return bool(_COMPLIMENT_TAKEN.search(text or ""))


# Ray's prompt (step 5) names 'our insurance, CHAS certificate and capability statement': the fire-door check replaced
# it with FALLBACK (sim 'friendly', 17 Dec: 'How do we get you set up?' -> 'The team will confirm that for you.')
# SARAH-QA 18 Dec (Ray's call #20 T20, 'replaced (fire-door certification)'): 'the insurance certificate' too - the
# insurance answer note (_CONCERNS) and COMPANY_FACTS both say 'the team can email the insurance certificate', so the
# model said it and the fire-door check swapped it for FALLBACK. Only those two documents: any other 'certified' /
# 'certificate' (fire doors, fitters, FIRAS ...) is still blocked.
_CHAS_CERT = re.compile(r"(?i)\b(?:chas|insurance)\s+(?:accreditation\s+)?certific\w*")


# COMPANY-FACTS 17 Dec (coordinator from FACTS-FINDER + Ray 16:45 UK): never on a call, facts on or off
NEVER_SAY = re.compile(
    r"(?i)\bliverpool\b|\binsurance[- ]backed\b|"
    # a job count other than the facts' 'over thirty thousand' (never the website counter's exact number)
    r"(?<![\d,])(?!30,?000\b)\d[\d,]*\+? (?:jobs|projects|repairs)\b|"
    r"\b(?!thirty\b)(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|"
    r"sixteen|seventeen|eighteen|nineteen|twenty|forty|fifty|sixty|seventy|eighty|ninety|a hundred)[\w -]{0,12} "
    r"thousand (?:jobs|projects|repairs)\b|"
    r"\b(?:take|accept|pay by|pay with|by) (?:credit |debit )?cards?\b|"
    r"\b(?:credit|debit) cards?\b|\bvat (?:number|no\.?) (?:is|'s)\b|\b\d+[- ]day (?:payment )?terms\b|"
    r"\bpayment terms of\b")
_NICEIC_OK = re.compile(r"(?i)\bniceic[- ]registered (?:electrical )?(?:sub-?contractor|partner)s?\b|\b(?:sub-?contractor|"
                        r"partner)s?\b[^.]{0,40}\bniceic\b")
_PORTAL_FACT = re.compile(r"(?i)\bwork(?:ing)? (?:through|on|with) fixflo\b|\b(?:we're|we are) (?:already )?(?:on|set up on)"
                          r" fixflo\b")


# SARAH-STYLE 17 Dec (robot #193: 'it's mostly our own lads rather than a pile of subcontractors' - the fact is around
# 30 tradespeople of our own PLUS trusted subcontractors): a claim that we don't use subcontractors is invented
_NO_SUBBIES = re.compile(
    r"(?i)\b(?:rather than|instead of|not|no|never|without|don'?t use|aren'?t|isn'?t)\b[^.?!]{0,30}\bsub-?contract\w*|"
    r"\b(?:we )?(?:don'?t|do not|never) sub-?contract\b|\bno sub-?contractors\b|"
    r"\b(?:all|only|just|entirely|purely) (?:our )?own (?:lads|people|staff|team|tradespeople|guys|employees|"
    r"operatives)\b|\b(?:everyone|everybody|all of them)(?:'s| is| are) (?:directly )?employed\b")


class Cut(str):
    """SARAH-QA: a sentence that passed check_reply only after its bad clause(s) went; .why = the limit they broke."""
    why: str = ""


# SARAH-QA 18 Dec (Teacher #3: 'The team will confirm that for you.' replaced real answers 52 times in 58 robot calls;
# #307 'If they're out today, could you pass a message on?' -> the time ban; Ray's #20 T20 the fire-door ban): with
# clause_drop, a sentence that breaks a limit loses only the clause that breaks it ('could you pass a message on?' is
# said); with nothing left it is not said at all ("", why) and the session moves on. FALLBACK is never the answer to a
# sentence that only had one bad clause. Every limit still applies to what is said: the rest is checked again, whole.
# Not cut: gas (Ray's line), a client's name, an invented claim, a claim to be a person (the AI truth line).
CUT_WHYS = frozenset({"price", "never said on a call", "other number", "time or date", "arrival promise", "booking",
                      "fire-door certification", "terms", "pressure", "comparison", "promise", "not our service",
                      "prior contact", "personal contact", "accreditation", "portal claim"})
_CLAUSE_SEP = re.compile(r"(\s*[,;:]\s+|\s+[-\u2013\u2014]\s+|\s+(?=(?:but|so|because|although|though|unless|which|"
                         r"or|and (?:we|we'?ll|we'?re|i|i'?ll|they|you|it|that|the team|someone|our))\b))", re.I)
_CLAUSE_LEAD = re.compile(r"(?i)^(?:but|so|because|although|though|unless|which|or|and)\s+")
_FILLER_ONLY = re.compile(r"(?i)^\W*(?:(?:so|and|but|yeah|yes|um+|uh+|er+m?|okay|ok|right|well|oh|then|also|plus|sure|"
                          r"great|lovely|no problem|no worries|of course)\W*)*$")


def _limit_why(t: str, called: str | None, facts: bool) -> str | None:
    """The first of Ray's limits the words break (as check_reply orders them), or None."""
    if not _money_ok(t, facts):
        return "price"
    if not clients_ok(t, called):
        return "client named"
    if NEVER_SAY.search(t):
        return "never said on a call"
    for why, rx in BANNED:
        if facts and why == "accreditation" and _NICEIC_OK.search(t) and not rx.search(_NICEIC_OK.sub(" ", t)):
            continue
        if facts and why == "portal claim" and _PORTAL_FACT.search(t):
            continue
        if why == "other number":
            if any(n for n in rx.findall(t) if re.sub(r"\D", "", n) != re.sub(r"\D", "", CALLBACK)):
                return why
            continue
        if why == "gas":
            if gas_claim(t):
                return why
            continue
        if why == "fire-door certification":
            if rx.search(_CHAS_CERT.sub(" ", t)):
                return why
            continue
        if rx.search(t):
            return why
    return None


def drop_bad_clauses(t: str, called: str | None = None, facts: bool = False) -> str:
    """The sentence without the clauses (split at , ; : dashes and but / so / because / 'and we' ...) that break a
    cuttable limit; '' when nothing worth saying is left."""
    parts = _CLAUSE_SEP.split(" ".join(str(t or "").split()))
    end = parts[-1].rstrip()[-1:] if parts and parts[-1].rstrip()[-1:] in ".?!" else "."
    clauses, seps = parts[0::2], [""] + parts[1::2]
    kept = []
    for sep, c in zip(seps, clauses):
        if c.strip() and _limit_why(c, called, facts) is None:
            kept.append((sep, c.strip()))
        elif c.strip() and _limit_why(c, called, facts) not in CUT_WHYS:
            return ""                                    # a limit that is never cut: the sentence goes whole
    if not kept:
        return ""
    out = kept[0][1]
    for sep, c in kept[1:]:
        out += (sep if sep.strip() else " ") + c
    out = _CLAUSE_LEAD.sub("", out.strip(" ,;:-")).strip()
    out = re.sub(r"[\s,;:.!?-]+$", "", out)
    if not out or _FILLER_ONLY.match(out) or len(re.findall(r"[A-Za-z']+", out)) < 2:
        return ""
    q = "?" if end == "?" and re.search(r"(?i)^(?:could|can|would|will|is|are|do|does|did|have|has|what|who|when|"
                                        r"where|why|how|which|shall|should)\b", out) else ("." if end == "?" else end)
    return out[:1].upper() + out[1:] + q


_TEAM_NOT = re.compile(r"(?i)\bwhat (?:do|d'you) you (?:actually |even |guys )?do\b|\bwhat(?:'s| is) (?:this|it|the "
                       r"call) (?:about|regarding)\b|\bwhy (?:should|would) (?:i|we)\b|\bwhy (?:choose|use|pick) "
                       r"(?:you|constfix)\b|\bwho(?:'s| is| are) (?:this|you|it|calling|speaking)\b|\btake a message\b|"
                       r"\bhow are you\b|\bhow'?s it going\b")


def asks_for_team(said: str | None) -> bool:
    """SARAH-QA: they asked something only the team can answer (a question, not 'what do you do?', 'why you?', 'who's
    this?', 'can I take a message?' or 'how are you?' - hers to answer)."""
    t = " ".join(str(said or "").split())
    q = "?" in t or bool(re.match(r"(?i)^\W*(?:(?:and|so|but|okay|right|well)\W+)?(?:what|how|when|where|which|who|why|"
                                  r"do|does|did|are|is|can|could|will|would|have|has)\b", t))
    return q and not _TEAM_NOT.search(t)


def check_reply(text: str | None, called: str | None = None, facts: bool = False,
                persona=None, clause_drop: bool = False) -> tuple[str, str | None]:
    """(what may be spoken, why it was replaced or None). A reply that breaks a limit becomes FALLBACK; one that claims
    to be a person or invents personal details becomes AI_DISCLOSURE. Stage directions / markdown are dropped first
    (HUMAN-C: a voice reading '*laughs*' or a bullet list is what sounds robotic). clause_drop (SARAH-QA, limits
    voice.clause_drop): a limit in CUT_WHYS drops only the clause that breaks it - a Cut (its .why set) when the rest
    passes every check, ('', why) when nothing is left - never FALLBACK."""
    t = " ".join(spoken((text or "").replace("[END]", " ")).split())
    if not t:
        return FALLBACK, "empty"
    t = no_ray(_I_SEND.sub(lambda m: _cased("we'll " + m.group(1))(m), t))             # she never sends anything herself, never says 'Ray'
    t = british(t)                                       # topic 14: British office words, no call-centre polish
    t = tidy_um(t, True)[0]                              # one 'um' at most; none next to a fact or the AI line
    if not t:
        return FALLBACK, "empty"
    t = drop_self_vocative(t)                            # BRAIN6: 'Thanks, Sarah...' - her name is never theirs
    if not re.search(r"[A-Za-z]{2}|[A-Za-z]'[A-Za-z]", t):     # HUMAN2: "I'm 34." is words
        return FALLBACK, "empty"
    t, made_up = strip_invented(t)                       # BRAIN: never 'on behalf of the management team' & co
    if made_up == "invented" or _NO_SUBBIES.search(t):  # SARAH-STYLE: 'our own lads rather than subcontractors'
        return FALLBACK, "invented"
    if CLAIMS_HUMAN.search(t):
        return AI_TRUTH, "claimed to be a person / personal details"
    if LIFE_CLAIM.search(t) and not (persona is not None and persona.allows(t)):
        return "", "human life"                          # HUMAN2: a life of her own is never said - the sentence goes
    if clause_drop:                                      # SARAH-QA: only the bad clause goes
        why = _limit_why(t, called, facts)
        if why in CUT_WHYS:
            rest = drop_bad_clauses(t, called, facts)
            if rest:
                again, why2 = check_reply(rest, called, facts, persona)   # the rest, checked again whole
                if why2 is None and again:
                    out = Cut(again)
                    out.why = why
                    return out, None
            return "", why
    if not _money_ok(t, facts):
        return FALLBACK, "price"
    if not clients_ok(t, called):
        return FALLBACK, "client named"
    if NEVER_SAY.search(t):                              # COMPANY-FACTS: Liverpool, 'insurance-backed', the jobs
        return FALLBACK, "never said on a call"          # counter, card payments, payment terms, a VAT number
    for why, rx in BANNED:
        if facts and why == "accreditation" and _NICEIC_OK.search(t) and not rx.search(_NICEIC_OK.sub(" ", t)):
            continue                                     # COMPANY-FACTS: our NICEIC-registered electrical subcontractor
        if facts and why == "portal claim" and _PORTAL_FACT.search(t):
            continue                                     # COMPANY-FACTS: we already work through Fixflo (true)
        if why == "other number":
            if any(n for n in rx.findall(t) if re.sub(r"\D", "", n) != re.sub(r"\D", "", CALLBACK)):
                return FALLBACK, why
            continue
        if why == "gas":
            if gas_claim(t):                             # TALK-FIX: only an offer / claim of gas work; 'we don't do gas' passes
                return GAS_LINE, why
            continue
        if why == "fire-door certification":             # BRAIN: Ray's own step 5 says 'our CHAS certificate'
            if rx.search(_CHAS_CERT.sub(" ", t)):
                return FALLBACK, why
            continue
        if rx.search(t):
            return FALLBACK, why
    if len(t) > 400:
        t = t[:400].rsplit(" ", 1)[0] + "."
    return t, None


# HUMAN-C 17 Dec (SALES-STYLE: 1-2 short sentences, one question, then listen): code backs the prompt - a model
# turn stops after its question, after ~40 words, or after 3 full sentences (short acknowledgements don't count).
# TALK-FIX 17 Dec (Ray's test #7: replies ran long and were cut twice): ~25 words / 2 sentences
TURN_MAX_WORDS, TURN_MAX_SENTENCES = 25, 2


_TAG_Q = re.compile(r"(?i),\s*(?:right|yeah|yes|isn't it|don't you|aren't you)\?\s*$")


def turn_done(said: str, words: int, sentences: int, max_sentences: int | None = None,
              max_words: int | None = None) -> bool:
    """After a sentence `said` (the turn so far: `words` words, `sentences` full sentences): stop talking now? A tag
    ('..., right?') after a reflection is not the question - the soft yes-question after it is. max_sentences: this
    turn's cap (BRAIN: 1 after words that may be misheard - check, don't pile on). max_words: this turn's word cap
    (STYLE: limits voice.turn_max_words; default TURN_MAX_WORDS)."""
    asked = said.rstrip().endswith("?") and not _TAG_Q.search(said)
    cap = TURN_MAX_SENTENCES if max_sentences is None else max_sentences
    return asked or words >= (TURN_MAX_WORDS if max_words is None else max_words) or sentences >= cap


def ends(text: str | None) -> bool:
    return "[END]" in (text or "")
