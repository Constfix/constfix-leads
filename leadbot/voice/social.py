"""Sarah's social skills, kept honest (HUMAN2 17 Dec; Ray 21:30: "sarah should have all types of knowledge, real life
daily tasks, everything a human has: expressions, emotions, feelings, humour, happy, sad").

Pure pieces, unit-tested without a phone:
  - mood(said): the caller's mood from their words - annoyed, sad, joking, stressed, rushed, happy (or None);
  - small_talk(said) / personal(said) / sensitive(said): everyday chat they started, a personal question about HER,
    politics or religion;
  - notes(said, ...): what the session tells the model this turn (match the mood, one small-talk line then back to
    business, an honest AI answer to a personal question, no opinion);
  - tag_for(mood, ...) / tag_ok(tag, mood, ...): the v4 emotion tag that fits their mood ([sympathetic] when they're
    stressed or sad, [laughs softly] once a call after a joke, [cheerfully] once a call when they're happy, none when
    they're annoyed or rushed) and the model tags that clash with it (a laugh nobody joked for, cheer at an annoyed
    caller) - dropped;
  - changing_fact / opinion / put_down / repeats_phrase: model sentences never said (a score, a forecast or news
    stated as true; a view on politics or religion; a joke at someone's expense; a stock phrase said twice a call);
    one_small_talk(): at most one small-talk sentence a turn;
  - honest_line(said): said in code only when every sentence the model wrote claimed a life of her own;
  - prompt_block(): the rules and the example bank (social.yaml) for the prompt's shared, cached part.
Her human-life claims are dropped in script.check_reply (LIFE_CLAIM -> 'human life'). limits voice.social (on/off).
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

PATH = Path(__file__).with_name("social.yaml")
MOODS = ("annoyed", "sad", "joking", "stressed", "rushed", "happy")      # the order a mixed line is read in

_MOOD = {
    "annoyed": re.compile(
        r"(?i)\b(?:another (?:sales|cold) call|not (?:this |you )?again|how many times|(?:i'?ve )?already (?:told|said)|"
        r"i (?:just )?said\b|waste of (?:my )?time|for (?:god'?s|christ'?s|pete'?s) sake|bloody|fed up|sick of|"
        r"(?:don'?t|do not) have time for this|get to the point|what do you want|annoying|irritat\w*|ridiculous|"
        r"seriously\?|piss\w*|f+u+c+k\w*|shit\w*|damn|ugh+|cold call(?:er|ing)?)\b"),
    "sad": re.compile(
        r"(?i)\b(?:bereave\w*|passed away|funeral|(?:has |have |just )?died|lost (?:my|our|her|his|a) (?:mum|dad|"
        r"colleague|friend|husband|wife|son|daughter|brother|sister|nan|grandad|dog|cat)|sad (?:news|week|day|time)|"
        r"(?:i'?m|we'?re|feeling|feel) (?:so |a bit |really )?(?:sad|upset|down|low|poorly|unwell|rough)|"
        r"bad news|terrible news|heartbroken|in (?:the )?hospital|not (?:feeling|been) (?:great|well|good)|grieving)\b"),
    "joking": re.compile(
        r"(?i)(?:^|\W)(?:ha(?:ha)+|ha ha\b|hah\b|heh\b|lol\b|ha[,!.])|\b(?:(?:only|just) (?:kidding|joking)|i'?m joking|"
        r"you'?re joking|having a laugh|can you (?:fix|sort) (?:my|me|the) (?:life|husband|wife|boss|kids|monday|"
        r"brain|head|love life|car)|(?:fix|sort) my (?:life|monday|husband|wife|boss)|win(?:ning)? the lottery|"
        r"(?:you|that) made me laugh)\b"),
    "stressed": re.compile(
        r"(?i)\b(?:nightmare|manic|mad (?:day|week|here|busy|at the moment|today)|(?:a |it'?s )?mad (?:one|in here)|"
        r"chaos|chaotic|hectic|swamped|snowed under|stress(?:ed|ful)?|one of those days|run off (?:my|our) feet|up to "
        r"(?:my|our) eyes|drowning|flat out|crazy (?:busy|day|week)|overwhelmed|struggling|long day|rough (?:day|week)|"
        r"tough (?:day|week)|(?:so|really) busy|busy (?:day|week)|everything'?s going wrong)\b"),
    "rushed": re.compile(
        r"(?i)\b(?:quick(?:ly)?(?! question| one\b)|in a (?:rush|hurry)|hurry|make it (?:quick|fast)|(?:got|have|in) a meeting|"
        r"(?:i'?m )?driving|on the road|on site|about to (?:go|leave|head|jump)|(?:haven'?t|not) got (?:long|much time)|"
        r"only (?:got|have) (?:a|one|two|a couple of) (?:minutes?|secs?|seconds?)|running late|be quick|"
        r"(?:can'?t|cannot) talk (?:long|now|right now)|(?:bit |very |too )?busy (?:right )?now)\b"),
    "happy": re.compile(
        r"(?i)\b(?:good mood|great (?:day|mood|news)|lovely day|brilliant news|good news|can'?t complain|"
        r"really well|(?:i'?m |feeling )?(?:happy|chuffed|thrilled|delighted|over the moon|buzzing)|"
        r"last day (?:before|at)|off (?:on|for) (?:holiday|christmas|the holidays)|finish(?:ed|ing) early|"
        r"(?:it'?s|happy|thank god it'?s) friday|tgif)\b"),
}


def mood(said: str | None) -> str | None:
    """The caller's mood from their words, or None. A laugh about a mad day is a joke ('Ha, you've caught me on a mad
    day!'); anything with annoyance in it is annoyance; sad comes before a joke."""
    t = " ".join(str(said or "").split())
    if not t:
        return None
    for m in MOODS:
        if _MOOD[m].search(t):
            return m
    return None


_TOPIC = {
    "weather": r"weather|freezing (?:out|today|outside|cold)|cold (?:out|today|outside|one|morning|snap)|"
               r"(?:it'?s |been )?(?:raining|pouring|snowing|chucking it down)|\bsnow\b|sunny|chilly|windy|"
               r"grey (?:day|out)|miserable (?:out|day)|nice day|lovely day (?:out|today)|frosty|cold out",
    "christmas": r"christmas|xmas|festive|new year|santa|party season|secret santa|mince pies?",
    "traffic": r"traffic|the roads|stuck in traffic|the tube|train strike|strikes?|congestion|m25|north circular|"
               r"commute",
    "school": r"kids (?:are )?off|school holidays|half term|school run|inset day|nativity",
    "week": r"monday blues|mondays|(?:it'?s|happy|thank god it'?s) (?:monday|friday)|long week|(?:nearly|almost) "
            r"the weekend|roll on (?:the weekend|friday)|(?:good|nice|lovely) weekend",
    "football": r"football|the match|the game (?:last night|yesterday|tonight|on)|arsenal|chelsea|spurs|tottenham|"
                r"west ham|man (?:city|united|utd)|liverpool|crystal palace|fulham|brentford|premier league|"
                r"world cup|the euros|the cup|derby",
}
SMALL_TALK = {k: re.compile(r"(?i)\b(?:" + v + r")\b") for k, v in _TOPIC.items()}
_SENSITIVE = re.compile(
    r"(?i)\b(?:government|politic\w*|election|voting|labour party|tor(?:y|ies)|conservatives?|lib ?dems?|reform uk|"
    r"starmer|sunak|farage|badenoch|trump|brexit|immigra\w*|parliament|prime minister|"
    r"religio\w*|allah|church|mosque|synagogue|pray(?:er|ers|ing)?|bible|quran|atheis\w*)\b")
# a line about the job, the building or our cover is business, not small talk ('frozen pipes', 'open over Christmas?')
_PROPERTY = re.compile(
    r"(?i)\b(?:pipes?|boilers?|heating|leaks?|damp|mould|roofs?|gutters?|flats?|blocks?|tenants?|residents?|"
    r"leaseholders?|repairs?|maintenance|contractors?|jobs?|open|closed|cover|available|emergenc\w*|call[- ]?outs?|"
    r"quote|price|engineers?|plumbers?|electricians?)\b")
_PERSONAL = {
    "weekend": r"(?:how was|did you have|had) (?:a |your )?(?:good |nice )?weekend|your weekend",
    "christmas": r"(?:what are you|are you) (?:doing|up to) (?:for|over) christmas|your christmas|christmas plans|"
                 r"(?:off|going away) for christmas",
    "lunch": r"(?:had|have you had|having) (?:your |a )?(?:lunch|coffee|cuppa|tea|break)|your lunch",
    "football": r"(?:did you|have you) (?:see|watch|catch) the (?:match|game|football)|who do you support|"
                r"(?:are you|you) (?:a |into )?(?:football|arsenal|chelsea|spurs|west ham|liverpool)",
    "holiday": r"(?:going|off) (?:anywhere|on holiday)|your holidays?|any holidays? (?:planned|coming)",
    "family": r"(?:have you got|do you have|got any) (?:kids|children|a family|a husband|a partner)|are you married",
    "where": r"where are you (?:based|from|calling from)|where did you grow up|are you from (?:london|round here)",
    "age": r"how old are you|your age",
    "weather_there": r"(?:what'?s|how'?s) the weather (?:like )?(?:there|where you are|your end)",
    "tired": r"are you (?:tired|knackered|busy|having a good day)|(?:have )?you been busy",
    "how_are_you": r"how are you|how'?s it going|how'?s your day|you (?:alright|ok(?:ay)?)\?|how are things|"
                   r"how you doing",
}
PERSONAL = {k: re.compile(r"(?i)\b(?:" + v + r")") for k, v in _PERSONAL.items()}
_THING = {"weekend": "weekend", "christmas": "Christmas plans", "lunch": "lunch breaks", "football": "football",
          "holiday": "holidays", "family": "family", "tired": "tiredness", "weather_there": "weather",
          "where": "home town", "age": "age"}


def small_talk(said: str | None) -> str | None:
    """The everyday topic they brought up ('weather', 'christmas', 'traffic', 'school', 'week', 'football'), or None."""
    t = str(said or "")
    if _PROPERTY.search(t):
        return None
    return next((k for k, rx in SMALL_TALK.items() if rx.search(t)), None)


def personal(said: str | None) -> str | None:
    """A personal question about HER ('weekend', 'how_are_you', 'christmas' ...), or None."""
    t = str(said or "")
    return next((k for k, rx in PERSONAL.items() if rx.search(t)), None)


def sensitive(said: str | None) -> bool:
    """Politics or religion: she never gives an opinion."""
    return bool(_SENSITIVE.search(str(said or "")))


# ---------------------------------------------------------------- what the model is told this turn
_MOOD_NOTE = {
    "annoyed": "They sound annoyed: calm, brief and polite - no chat, no cheer, no laugh, no 'um'; say sorry once if "
               "it fits and get straight to the point, or offer to leave it.",
    "sad": "They sound sad or upset: one gentle, warm line first ([sympathetic]), no selling; offer to leave it for "
           "now or try another time.",
    "joking": "They're joking: a soft laugh ([laughs softly]) and one light line back - never at anyone's expense, "
              "never sarcasm - then why you called.",
    "stressed": "They sound stressed or busy: one warm line first ([sympathetic], like 'Oh no, sounds like a rough "
                "one.'), then be quick and to the point.",
    "rushed": "They're in a hurry: no chat at all, one short point or question, or offer to try another time.",
    "happy": "They sound happy: a touch brighter back, one short line, then why you called.",
}


def notes(said: str | None, small_talk_turns: int = 0, laughed: bool = False, cheered: bool = False,
          smalltalk: bool = False, side_stage: int = 0) -> list[str]:
    """The notes for the model on this turn (session._notes). smalltalk (limits voice.smalltalk): a plain 'how are
    you?' gets session's greeting note (greeting_note) instead of the personal-question one, and an off-topic turn
    gets side_note(side_stage) - chat a turn, then back to ConstFix - instead of 'one line, then why you called'."""
    out = []
    chat_now = smalltalk and side_stage == 1             # SARAH-SMALLTALK lesson 6: this turn they may chat
    m = mood(said)
    if m:
        n = _MOOD_NOTE[m]
        if m == "joking" and laughed:
            n = "They're joking again: a light line back, no laugh tag this time (one a call), then why you called."
        if m == "happy" and cheered:
            n = n.replace("a touch brighter back", "friendly back (no [cheerfully] again)")
        if chat_now and m in ("joking", "happy"):
            n = re.sub(r",? then why you called\.?$", ".", n)
        out.append(n)
    p = personal(said)
    if p == "how_are_you" and smalltalk and greeting_q(said):
        p = None                                         # SARAH-SMALLTALK: a hello, answered the usual way
    if p:
        out.append("They asked about you personally: answer warmly and honestly - you're an AI, so no " +
                   (_THING.get(p, "life") if p != "how_are_you" else "life") + " of your own"
                   + (" (for 'how are you', 'I'm good, thanks' is fine)" if p == "how_are_you" else "")
                   + " - never invent one; then turn it back to them" + ("." if chat_now else ", and why you called."))
    if sensitive(said):
        out.append("Politics or religion came up: no opinion at all - one neutral, friendly line ('Ha, I'll stay out "
                   "of that one.') and back to why you called.")
    elif smalltalk and side_stage:
        out.append(side_note(side_topic(said) or "that", side_stage))
    elif small_talk(said) and not personal(said):
        if small_talk_turns >= 2:
            out.append("More small talk: just a word back this time, then why you called.")
        else:
            out.append("They made small talk (" + small_talk(said) + "): one short friendly line back - nothing that "
                       "changes stated as true (no scores, results, forecasts or news) and nothing you've done or "
                       "felt yourself - then why you called, in the same turn.")
    return out


# ---------------------------------------------------------------- emotion tags that fit the mood
_LAUGH = ("[laughs softly]", "[chuckles]")


def tag_for(m: str | None, allow: tuple, laughed: bool = False, cheered: bool = False) -> str | None:
    """The reaction tag their mood calls for (from `allow`), or None: sympathy for stressed / sad, a soft laugh once
    a call after a joke, cheer once a call when they're happy; nothing when they're annoyed or rushed."""
    want = {"sad": "[sympathetic]", "stressed": "[sympathetic]",
            "joking": None if laughed else "[laughs softly]", "happy": None if cheered else "[cheerfully]"}.get(m or "")
    return want if want and want in allow else None


def tag_ok(tag: str | None, m: str | None, laughed: bool = False, cheered: bool = False) -> bool:
    """A model tag that fits their mood: never a laugh unless they joked (once a call), never cheer at an annoyed,
    sad, stressed or rushed caller (once a call otherwise), never warmth-play at an annoyed one."""
    if not tag:
        return True
    if tag in _LAUGH:
        return m == "joking" and not laughed
    if tag == "[cheerfully]":
        return m not in ("annoyed", "sad", "stressed", "rushed") and not cheered
    if m == "annoyed" and tag in ("[warmly]", "[relieved]"):
        return False
    return True


# ---------------------------------------------------------------- sentences she never says
_CHANGING = re.compile(
    r"(?i)\b(?:\d+\s*[-\u2013]\s*\d+|(?:won|lost|beat|drew|thrashed|smashed|got (?:beaten|thrashed))\b.{0,30}\b(?:"
    r"match|game|last night|yesterday|weekend|cup|league|derby|them|us)|top of the (?:league|table)|relegat\w*|"
    r"sacked|(?:it'?s|it is) (?:going to|gonna|meant to|supposed to) (?:rain|snow|be (?:sunny|cold|warm|wet|dry|"
    r"freezing|nice|lovely|grim|miserable))|(?:the )?forecast (?:says|is|'s)|(?:tomorrow|later|this weekend) "
    r"(?:it'?ll|will) (?:be|rain|snow)|(?:did you )?(?:see|hear) the news|on the news|in the news|(?:the )?"
    r"(?:strike|strikes) (?:is|are|'s) (?:on|off|over)|(?:prices?|petrol|energy bills?|interest rates?|inflation) "
    r"(?:are|is|have|has) (?:gone )?(?:up|down|rising|falling)|(?:it'?s|it is) (?:freezing|raining|snowing|sunny|"
    r"lovely|grim) (?:here|outside|out there|where I am))\b")
_OPINION = re.compile(
    r"(?i)\b(?:(?:i|we) (?:think|reckon|feel|believe|agree)|(?:they'?re|he'?s|she'?s|it'?s) (?:useless|hopeless|"
    r"rubbish|a joke|a disgrace|right|wrong|brilliant|great))\b[^.?!]{0,40}\b(?:government|politic\w*|labour|tor(?:y|"
    r"ies)|conservatives?|reform uk|starmer|sunak|farage|badenoch|trump|brexit|immigra\w*|parliament|religio\w*|god|"
    r"church|mosque|prime minister)\b|\b(?:government|labour|tor(?:y|ies)|starmer|sunak|farage|trump|brexit)"
    r"\b[^.?!]{0,30}\b(?:useless|hopeless|rubbish|a joke|a disgrace|doing (?:well|badly|great|a good job))\b")
_PUT_DOWN = re.compile(
    r"(?i)\b(?:idiots?|stupid|lazy|clueless|morons?|dumb|pathetic|cowboys?|incompetent|hopeless (?:lot|bunch)|"
    r"haven'?t a clue|can'?t do (?:their|his|her) job|yeah,? right|oh,? great,? just what)\b")
_BUSINESS = re.compile(
    r"(?i)\b(?:contractors?|list|repairs?|maintenance|constfix|email|details|insurance|chas|blocks?|jobs?|leaks?|"
    r"doors?|team|quick one|why I'?m calling|calling about|the reason|we (?:do|fix|cover|can)|I'?ll be quick)\b")


def changing_fact(text: str | None) -> bool:
    """A score, result, forecast, news or price movement stated as true - or weather she 'sees' herself."""
    return bool(_CHANGING.search(str(text or "")))


def opinion(text: str | None) -> bool:
    """A view on politics or religion (she has none)."""
    return bool(_OPINION.search(str(text or "")))


def put_down(text: str | None) -> bool:
    """A joke or remark at someone's expense, or sarcasm."""
    return bool(_PUT_DOWN.search(str(text or "")))


def is_chat(sentence: str | None) -> bool:
    """A sentence that is chat, not business: nothing about why she called, and not a question (on a small-talk turn
    the first such line is her one line back; more are not said)."""
    s = str(sentence or "").strip()
    return bool(s) and not _BUSINESS.search(s) and not s.endswith("?")


def is_small_talk(sentence: str | None) -> bool:
    """A sentence of chat (an everyday topic, nothing about why she called)."""
    s = str(sentence or "")
    return bool(small_talk(s)) and not _BUSINESS.search(s) and not s.rstrip().endswith("?")


@lru_cache(maxsize=1)
def bank() -> dict:
    """social.yaml (rules, examples, honest lines, once-a-call phrases); an empty bank if it can't be read."""
    try:
        import yaml
        with PATH.open(encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
    except Exception:                                    # noqa: BLE001 - no file: no bank, the rest still works
        data = {}
    clean = lambda s: " ".join(str(s or "").split())     # noqa: E731
    return {"character": clean(data.get("character")), "rules": [clean(r) for r in data.get("rules") or []],
            "examples": {k: clean(v) for k, v in (data.get("examples") or {}).items()},
            "honest": {k: clean(v) for k, v in (data.get("honest") or {}).items()},
            "once_a_call": [clean(p).lower() for p in data.get("once_a_call") or []]}


def repeats_phrase(sentence: str | None, said_before: str) -> str | None:
    """A once-a-call stock phrase in this sentence that she already said on this call, or None."""
    s, before = str(sentence or "").lower(), str(said_before or "").lower()
    return next((p for p in bank()["once_a_call"] if p in s and p in before), None)


def honest_line(said: str | None) -> str:
    """Her honest answer when the model's only answer claimed a life of her own."""
    h = bank()["honest"]
    p = personal(said)
    if p == "how_are_you":
        return h.get("how_are_you") or "I'm good, thanks for asking."
    if p in _THING and h.get("thing"):
        return h["thing"].format(thing=_THING[p])
    return h.get("default") or "Ha, I'm an AI, so nothing like that for me, but thanks for asking."


def prompt_block() -> str:
    """The rules and examples for the prompt's shared (cached) part: the feel, in her own words every time."""
    b = bank()
    if not b["rules"] and not b["examples"]:
        return ""
    return ("Everyday chat, feelings and humour (you're an AI: warm and human in manner, never a life of your own):\n"
            + (f"- {b['character']}\n" if b["character"] else "")
            + "".join(f"- {r}\n" for r in b["rules"])
            + ("Examples of the feel (your own words every time, never these lines):\n"
               + "".join(f"{v}\n" for v in b["examples"].values()) if b["examples"] else ""))


# ---------------------------------------------------------------- SARAH-SMALLTALK 18 Dec: 'how are you?' and back
# Real calls (AIxBlock home_service_inbound, 2,475 calls read, numbers only): 'how are you?' comes in the first turns
# of 8% of calls; the answer is short ('Good.', 'I'm good.', 1-4 words; the whole turn median 7 words), 73% say good /
# fine / well, about half ask it back, and nobody pitches in the same breath; after an ask-back the answer starts
# 'good / fine' 84% of the time, and business follows within 2 turns (median). In Sarah's code the question counted as
# a yes to 'have you got two minutes?' (session._time_ok: any question did), so the model was told to pitch now - three
# notes pulling three ways - and the personal-question note ('you're an AI, so no life of your own') pushed a stiff
# 'I'm an AI, so no days for me' at a plain hello. limits voice.smalltalk (default 'robot': robot calls only).
_HAY = re.compile(
    r"(?i)\b(?:how (?:are|r) (?:you|ya|u)(?: doing| keeping| getting on)?|how(?:'s| is) it going|how (?:you|ya) doing|"
    r"how(?:'s| is| are) (?:things|life|your (?:day|morning|afternoon|week)(?: going)?)|how(?:'ve| have) you been|"
    r"(?:are )?(?:you|ya|u) (?:alright|all right|ok|okay|keeping well)|are you (?:well|good)|"
    r"(?:i )?hope (?:you'?re|you are) (?:well|ok|okay|good|keeping well))"
    r"(?:,? (?:today|then|this morning|this afternoon|mate|love|sarah|there))*\s*(?:[?.!,]|$)")
_FINE_CORE = (r"(?:good|fine|great|grand|lovely|brilliant|surviving|not (?:too )?bad|alright|all right|can'?t complain|"
              r"(?:very|pretty|really|all|keeping|doing) (?:well|good|fine|alright|okay|ok)|i'?m (?:well|okay|ok)|"
              r"not (?:great|so good|too good|brilliant)|could be better|(?:i'?ve )?been better)")
_HOW_I_AM = re.compile(r"(?i)(?:^|[.,!?]\s*|\b(?:hi|hiya|hello|hey|yeah|yes|oh|ah|yep)\W+)(?:i'?m |i am |we'?re |"
                       r"yeah,? |all )?(?:very |pretty |really )?" + _FINE_CORE +
                       r"(?![ -](?:to|for|with|at|idea|question|time|news|morning|afternoon|evening|stuff|point|one))\b")
_ASK_BACK_TAIL = re.compile(
    r"(?i)(?:^|,\s*|\s+)(?:(?:and|so|but) )?(?:how (?:are|r) (?:you|ya)(?: doing)?(?: today)?|how about (?:you|yourself)|"
    r"what about you|(?:and )?(?:you|yourself)|how(?:'s| is) (?:your day|things|it going)(?: going)?|"
    r"(?:are )?you (?:alright|all right|well|okay|ok))\s*\?\s*$")
_ANSWERS_HOW = re.compile(r"(?i)\b(?:good|fine|well|great|grand|lovely|brilliant|not bad|alright|all right|thanks|"
                          r"thank you|cheers|ai|a\.i\.)\b")
_ONLY_HELLO = re.compile(r"(?i)^\W*(?:(?:oh|ah|hi|hiya|hello|hey|there|again|good (?:morning|afternoon))\W*){1,4}$")
# a day of her own, said in answer to 'how are you?' ('Good thanks, busy day here!', 'I've had a lovely morning')
_OWN_DAY = re.compile(
    r"(?i)\bmy (?:day|week|afternoon)\b|\b(?:i'?m|i am|i'?ve been|i have been) having an? (?:\w+ )?(?:day|morning|week|"
    r"afternoon|one)\b|\bi(?:'ve| have) had an? (?:\w+ )?(?:day|morning|week|afternoon)\b|\b(?:it'?s|it has|it'?s been|"
    r"it has been) (?:been )?an? (?:\w+ )?(?:day|morning|week|afternoon) (?:for me|here|so far|my end|this end|at my end)\b|"
    r"\b(?:busy|long|good|great|lovely|quiet|mad|hectic|slow) (?:day|morning|week|afternoon) (?:for me|here|my end|this "
    r"end|so far)\b")
GOOD_THANKS = "Good, thanks."                           # said in code only when a 'how are you?' would go unanswered
# lesson 4: a plain 'how are you?' answered in code at once (2-4 words + the ask-back, like the real calls); one per
# call, picked by the call id so calls don't all sound the same
HELLO_BACK = ("Good, thanks, and you?", "I'm good, thanks. How are you?", "Good thanks, you?")


def hello_back(call_id: int | None) -> str:
    return HELLO_BACK[int(call_id or 0) % len(HELLO_BACK)]


def greeting_q(said: str | None) -> bool:
    """'Hi Sarah, how are you?', 'How's it going?', 'You alright?', 'Hope you're well.' - a greeting asked of HER."""
    return bool(_HAY.search(" ".join(str(said or "").split())))


def real_question(said: str | None) -> bool:
    """A question in their words besides the greeting ('Hi, how are you? What's this about?')."""
    rest = _HAY.sub(" ", " ".join(str(said or "").split()))
    return "?" in rest


def says_how(said: str | None) -> bool:
    """They said how they are ('Yeah, not bad, how are you?', 'Good thanks, what's it about?', 'Not great, to be
    honest.')."""
    t = " ".join(str(said or "").split())
    return bool(_HOW_I_AM.search(_HAY.sub(" ", t)))


def asks_how(text: str | None) -> bool:
    """Her sentence asks how they are ('How are you?', 'Good thanks, and you?')."""
    t = " ".join(str(text or "").split())
    return bool(t) and (bool(_ASK_BACK_TAIL.search(t)) or (greeting_q(t) and t.rstrip().endswith("?")))


def strip_ask_back(text: str | None) -> str:
    """'Good thanks, and you?' -> 'Good thanks.'; 'How are you?' -> ''."""
    t = " ".join(str(text or "").split())
    rest = _ASK_BACK_TAIL.sub("", t).strip(" ,")
    if rest == t:
        rest = _HAY.sub(" ", t).strip(" ,")
    if not re.search(r"[A-Za-z]", rest):
        return ""
    rest = re.sub(r"\s+([,.!?])", r"\1", rest)
    return rest if rest[-1:] in ".!?" else rest + "."


def answers_how(text: str | None) -> bool:
    """Her sentence answers a 'how are you?' ('Good, thanks.', 'I'm well.', even an honest 'I'm an AI, ...')."""
    return bool(_ANSWERS_HOW.search(str(text or "")))


def only_hello(text: str | None) -> bool:
    """'Hi!', 'Oh, hello there!' - a greeting and nothing else (the answer may still follow)."""
    return bool(_ONLY_HELLO.match(str(text or "")))


def own_day(text: str | None) -> bool:
    """A day / week of her own ('busy day here', 'my week's been good', 'I've had a lovely morning'): she has none."""
    return bool(_OWN_DAY.search(str(text or "")))


def greeting_note(said: str | None, asked_before: bool, time_ok: bool) -> str:
    """The note for a turn where they asked how she is (session._notes, voice.smalltalk on)."""
    head = ("They asked how you are - a normal greeting, not a question about your life. Answer it the usual way in "
            "two to four words, like people do ('Good, thanks.'); nothing about your day or what you've done, and no "
            "need to bring up being an AI for a hello. ")
    if real_question(said):
        return head + "Then answer their question. Don't ask how they are."
    if says_how(said) or asked_before:
        return head + ("Don't ask it back. " + ("Then why you called, in one line." if time_ok else
                                                "Then check it's a good time, in a few words."))
    return head + ("Then ask it back in two or three words ('And you?' or 'How are you?') and stop there: no pitch "
                   "and no other question this turn.")


def after_greeting_note(said: str | None) -> str | None:
    """The note for their answer to her 'and you?' (session._notes, voice.smalltalk on); None when it isn't one.
    Teacher's #14 (Ray's call #21 T3: 'That's good. What do you want me to do?' after her ask-back): they skipped it and
    asked what she wants - a straight answer, no 'Good stuff'."""
    if not says_how(said):
        if "?" in str(said or ""):
            return ("They went straight past the 'how are you?' and asked what you want: answer it straight - why you "
                    "rang, in a sentence - with no 'Good stuff' or 'Glad to hear it'.")
        return None
    bad = re.search(r"(?i)\bnot (?:great|so good|too good|brilliant)\b|\bcould be better\b|\bbeen better\b|"
                    r"\b(?:awful|terrible|rough|rubbish|shattered)\b", str(said or ""))
    return ("They've answered your 'how are you?'. " +
            ("They're not great: one kind word first ('Oh no, sorry to hear that.'). " if bad else
             "A couple of warm words back ('Good stuff.' or 'Glad to hear it.'). ") +
            "Don't ask how they are again. Then on to why you called.")


# ---------------------------------------------------------------- SARAH-SMALLTALK 18 Dec: goodbyes
# Real calls (same set, 2,499 read): 61% end with a bye in the last six sentences; those last sentences are tiny (median
# 2 words, p90 6; the very last one 1 word), each side mirrors the other ('Thank you.' / 'Bye.'), and a wish ('have a
# good day', 'take care') is wished back in the next sentence about a third of the time ('You too.'). Sarah's goodbye
# turn opened straight on the close ('You can email us at ...') whatever they said - no thanks back, no wish back (the
# robots' bug judge: 'rude_or_cold', #276) - and a wish said AFTER her close got silence and the line going down. The
# close itself (Ray's words, the opt-out) is unchanged; only these few words are new (limits voice.smalltalk).
_WISH = re.compile(
    r"(?i)\b(?:have a (?:good|nice|lovely|great|wonderful|brilliant|good rest of the|merry|happy) (?:day|one|afternoon|"
    r"evening|night|weekend|christmas|holiday|holidays|new year|rest of (?:the|your) (?:day|week))|enjoy (?:your|the) "
    r"(?:day|weekend|christmas|holidays?|rest of (?:the|your) (?:day|week))|merry christmas|happy (?:christmas|new year|"
    r"holidays)|(?:take care|all the best)(?=\W*(?:$|[.!,]|then\b|now\b|bye\b|love\b|mate\b)))\b(?!\W*\?)")
_THANKS = re.compile(r"(?i)\b(?:thanks|thank you|cheers|ta)\b")
YOU_TOO = "You too."
BYE_BACK = "You too, bye!"


def wishes(said: str | None) -> bool:
    """'Have a good day.', 'Take care.', 'Merry Christmas!' - a wish to her (never a question: 'Have a good weekend?')."""
    return bool(_WISH.search(" ".join(str(said or "").split())))


def bye_lead(said: str | None) -> str:
    """The few words before Ray's close when THEY say goodbye: their thanks / wish mirrored ('Thank you.', 'You too.',
    'Thank you, you too.'), else 'No problem.' (a 'not today' or a plain 'bye')."""
    th, wi = bool(_THANKS.search(str(said or ""))), wishes(said)
    return ("Thank you, you too." if th and wi else YOU_TOO if wi else "Thank you." if th else "No problem.")


# ---------------------------------------------------------------- SARAH-SMALLTALK 18 Dec: a remark / joke, then the
# fixed line. Robot #292 (bug judge: missed_humour + ignored_question): 'who's this? Sorry, bad morning, my boiler's
# packed in at home' got Ray's who-line in code ('It's Sarah from ConstFix ...') and nothing else - in-code answers
# never see the model, so a joke or a rough day said in the same breath went unheard. Real calls (same set, 2,999 read):
# after a trouble remark the other side opens with a short reaction or none (the reaction sentence median 3 words;
# 'oh no / sorry' only 2%) - so a word or two, never a speech. Their own rough day (not MOOD's list: 'bad morning',
# 'awful day') counts too.
_ROUGH = re.compile(r"(?i)\b(?:bad|awful|terrible|horrible|rubbish|nightmare|stressful|manic|crazy|mad|long) "
                    r"(?:day|morning|afternoon|week|one)\b|\b(?:packed in|gone|broken|died) at home\b")


def react_first(said: str | None) -> str | None:
    """The few words before an in-code line when they joked or told her about a rough day ('Ha!', 'Oh no.', 'Oh, I'm
    sorry.'), or None. Never for annoyed / rushed callers (they want the point)."""
    m = mood(said)
    if m in ("annoyed", "rushed"):
        return None
    if m == "joking":
        return "Ha!"
    if m == "sad":
        return "Oh, I'm sorry."
    if m == "stressed" or _ROUGH.search(str(said or "")):
        return "Oh no."
    return None


# ---------------------------------------------------------------- SARAH-SMALLTALK 18 Dec (Teacher's #14): one ask
# Robot #288: 'Oh, the weather's dreadful today, isn't it?' got one line back (good), then 'I'll be quick: would you be
# open to adding us to your contractor list, or who's the best email for our details?' - two asks in one question
# (script.question_intents: 'adding us' + 'an email'). After small talk she makes ONE ask a turn: the second goes.
_SECOND_ASK = re.compile(r"(?i),?\s+(?:or|and)\s+(?=(?:who|what|where|which|when|how|is|are|can|could|would|do|does|"
                         r"shall|should|will|have|has)\b)")
ONE_ASK_NOTE = ("After your line back: one ask only - a single short question about one thing, never two asks joined by "
                "'or' / 'and'.")


def one_ask(text: str | None) -> str:
    """'Would you be open to adding us to your list, or who's the best email for our details?' -> 'Would you be open
    to adding us to your list?'. Only a question holding two asks (script.question_intents) is cut; 'Is it leaks or
    damp mostly?' stays."""
    from . import script
    t = " ".join(str(text or "").split())
    if not t.endswith("?") or len(script.question_intents(t)) < 2:
        return t
    m = _SECOND_ASK.search(t)
    if not m:
        return t
    first = t[:m.start()].rstrip(" ,;:")
    if len(first.split()) < 3 or "?" in first or not script.question_intents(first + "?"):
        return t
    return first + "?"


# ---------------------------------------------------------------- SARAH-SMALLTALK lesson 6 (Ray 18 Dec 01:40): off topic
# Ray: "if the call goes off topic, let her carry on talking like a human, but always bring it back to ConstFix - use
# those skills for sales". Real calls (3,953 read, numbers only): a side topic comes up mid-call in 9% of calls and runs
# a median 2 speaker turns (p75 4, p90 7; 4 sentences, 27 words) before business is back; a question is asked inside
# it 36% of the time; 65% of the time the way back goes straight in, with no 'anyway' / 'so' in front (that sentence
# median 12 words). HUMAN2 had her give one line and pitch in the same breath, every time. Now: the first off-topic
# turn is chat (a real reaction and a short follow-up, no pitch); the second brings it back to ConstFix with a link
# made of their own words and one ask; past that, a word back and straight on - and if a reply still has nothing about
# why she rang, code adds BRIDGE.
BRIDGE = "Anyway, I'd better tell you why I rang."


def side_topic(said: str | None) -> str | None:
    """What took the call off topic this turn ('weather', 'football', 'a joke', 'a question about you' ...), or None.
    Never a plain 'how are you?' (lesson 1), politics (no chat: back at once) or anything about the job."""
    if not str(said or "").strip() or sensitive(said):
        return None
    p = personal(said)
    if p and p != "how_are_you":
        return "a question about you"
    t = small_talk(said)
    if t:
        return t
    return "a joke" if mood(said) == "joking" else None


def side_note(topic: str, stage: int) -> str:
    """The note for an off-topic turn: stage 1 chat, stage 2 back to ConstFix, past that straight back."""
    if stage <= 1:
        return (f"They've gone off topic ({topic}). Chat like a person for this turn: react for real to what they "
                "said - a feeling about it is fine ('Oh, that's brilliant', 'Ah no, that's a pain') - and add one "
                "short, light follow-up about it (a question about them, or a line that keeps it going). No pitch "
                "this turn. Nothing that changes stated as fact (scores, forecasts, news), and nothing you did, have "
                "or felt in a life of your own.")
    if stage == 2:
        return (f"You've chatted a turn about {topic}: now bring it back to ConstFix. A warm word on what they just "
                "said, then a natural link built from their own words (like 'Ha, well, speaking of things breaking at "
                "the worst time, that's actually why I rang...'), then one ask. Most people go straight back in - "
                "no 'anyway' needed.")
    return "Still off topic: just a word back, then straight back to why you rang, with one ask."


def on_business(text: str | None) -> bool:
    """Her sentence is about why she rang (our work, their contractors, the list, an email ...)."""
    from . import script
    t = str(text or "")
    return bool(_BUSINESS.search(t) or script.question_intents(t) or script.pitches(t))


# ---------------------------------------------------------------- SARAH-SMALLTALK lesson 7 (Ray 01:42): her character
# Ray: "a life, feelings, a brain of her own"; the lead agreed personality and emotion, never an invented human life.
# Real calls (3,984 read, numbers only): 'sorry' comes 1.1 times per 100 sentences (both sides), mostly sympathy or
# 'sorry, what was that?'; a softener ('sorry to bother you', 'sorry, I'll be quick') 0.02 per 100. Sarah on robot
# calls #266-#308: 14.5 per 100 of her own sentences, 11.4 without Ray's re-open line - about ten times the people's
# rate, a third of them softeners. A confident caller doesn't apologise for ringing. In the call's own prompt tail
# (robot calls, Ray's test phone) - the shared, cached part is the same for every call.
CHARACTER = ("Your character, the same on every call: warm and upbeat, genuinely interested in them and their "
             "buildings, a bit of dry British humour when it fits, and confident - you're glad to be ringing, so never "
             "apologise for calling or for their time ('sorry' only when you missed what they said, when something's "
             "gone wrong for them, or once if they're annoyed at the call). Show how you feel about the conversation "
             "itself, the way people do: 'Oh, that's brilliant', 'Ah no, that's a pain', 'Ha, fair enough'. Feelings "
             "about the call only - never a life, body, family, home or weekend of your own; asked if you're an AI, "
             "say so plainly.\n")


def on(cfg) -> bool:
    """limits voice.social (default on)."""
    from collections.abc import Mapping
    v = (cfg or {}).get("social", True) if isinstance(cfg, Mapping) else True
    return not (v is False or str(v).strip().lower() in ("false", "off", "0", "no"))


# ---------------------------------------------------------------- Ray's persona (a known character, gated per call)
# Coordinator 17 Dec (Ray: everyone on the call list signed a contract and knows Sarah is an AI; lawyers agreed):
# limits voice.persona {enabled, text}. On a BRIEFED call only (session.persona(): off on an unbriefed call, and off for
# the rest of a call once the AI intro / the automated-assistant line / the AI disclosure was said). She may say only
# what the text says, only when they ask something personal or in one small-talk line, one detail a call unless they
# ask more, never next to a pitch; 'are you a real person / an AI?' is still answered in code with the AI line.
PERSONA_DEFAULT = ("Sarah is 34, married with two kids, originally from Chechnya and raised in London.")
_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
_NUM_WORDS = {v: k for k, v in _NUM.items()}
_FAMILY = r"(?:husband|kids|children|little ones|eldest|youngest|two)"
_FAMILY_DETAIL = re.compile(                            # anything said ABOUT them is beyond the persona text
    r"(?i)\bmy " + _FAMILY + r"\b(?:'s|s')?(?!\s*(?:[.,!?;:\u2026-]|$|(?:and|myself|too|as well|so|but|yes|yeah|ha|"
    r"actually|though|at home)\b))|\b(?:kids|children|little ones)\b(?:'s|s')? (?!(?:and|myself|too|as well|so|but|"
    r"yes|yeah|ha|actually|though|at home)\b)(?=[a-z])|\bmy husband and i\b|\b(?:called|named)\b|\b(?:aged|age) \d|"
    r"\b(?:he'?s|she'?s|they'?re) (?:\d|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b|"
    r"\bmy (?:son|daughter|boy|girl|baby)\b|\b\d{1,2} and \d{1,2}\b")
_LEVER = re.compile(r"(?i)\bas a (?:mum|mother|mom|parent|wife|londoner|local)\b|\bi know (?:the area|the patch|the "
                    r"roads|london|the city|it well|how it is round)\b|\bso i know\b")


def _decade(n: int) -> str:
    return {2: "twenties", 3: "thirties", 4: "forties", 5: "fifties"}.get(n // 10, "")


class Persona:
    """Ray's persona text, read into the few things she may say about 'herself' (age, married, how many kids, where
    she's originally from, where she was raised) - nothing else."""

    def __init__(self, text: str | None):
        self.text = " ".join(str(text or "").split())
        t = self.text
        m = re.search(r"\b(\d{1,3})\b", t)
        self.age = int(m.group(1)) if m else None
        self.married = bool(re.search(r"(?i)\bmarried\b|\bhusband\b", t))
        k = re.search(r"(?i)\b(one|two|three|four|five|\d) (?:kids|children)\b", t)
        self.kids = (_NUM.get(k.group(1).lower()) or int(k.group(1))) if k else None
        o = re.search(r"(?i)\b(?:originally )?from ([A-Z][\w'-]+)", t)
        self.origin = o.group(1) if o else None
        r = re.search(r"(?i)\b(?:raised|grew up|brought up)(?: up)? in ([A-Z][\w'-]+)", t)
        self.raised = r.group(1) if r else None
        alts = []
        if self.age:
            from .naturalness import num_words
            a = rf"(?:{self.age}|{num_words(self.age)}|{num_words(self.age).replace('-', ' ')})"
            alts += [rf"\b(?:i'?m|i am) {a}(?: years old)?\b", rf"\b{a} years old\b",
                     rf"\b(?:i'?m|i am) in my (?:early |mid[- ]|late )?{_decade(self.age)}\b"]
        if self.married:
            alts += [r"\b(?:i'?m|i am) married\b", r"\bmarried with\b", r"\bmy husband\b"]
        if self.kids:
            n = rf"(?:{self.kids}|{_NUM_WORDS.get(self.kids, self.kids)})"
            alts += [rf"\b(?:i(?:'ve| have) (?:got )?)?{n} (?:kids|children|little ones)\b", r"\bmy (?:kids|children)\b",
                     rf"\b(?:i'?m|i am) a (?:mum|mother)(?: of {n})?\b", rf"\ba (?:mum|mother) of {n}\b",
                     rf"\bmy {n}\b"]
        if self.origin:
            alts += [rf"\b(?:i'?m|i am) (?:originally )?from {re.escape(self.origin)}\b",
                     rf"\boriginally from {re.escape(self.origin)}\b"]
        if self.raised:
            pl = re.escape(self.raised)
            alts += [rf"\b(?:i was |i'?m |i am )?(?:raised|brought up) in {pl}\b", rf"\bi grew up in {pl}\b",
                     rf"\b{pl}[- ]raised\b"]
            if self.raised.lower() == "london":
                alts += [r"\b(?:i'?m|i am) a londoner\b"]
        self._ok = re.compile("(?i)" + "|".join(alts)) if alts else None

    def __bool__(self) -> bool:
        return bool(self.text and self._ok is not None)

    def allows(self, sentence: str | None) -> bool:
        """Every life claim in the sentence is in the persona text, with nothing added (no names, ages, jobs, events,
        stories) and nothing to sell with ('as a mum ...', a pitch in the same sentence)."""
        from . import script
        s = str(sentence or "")
        if not self or _FAMILY_DETAIL.search(s) or _LEVER.search(s) or _BUSINESS.search(s):
            return False
        if re.search(r"(?i)\b(?:husband|kids|children|little ones|mum of|my two)\b", s) and \
                re.search(r"(?i)\b(?:they|he|she|them|him|her|their|his)\b", s):
            return False                                 # 'they keep me on my toes': about them = beyond the text
        return not script.LIFE_CLAIM.search(self._ok.sub(" ", s))

    def claims(self, sentence: str | None) -> bool:
        """The sentence says something from the persona (to count them: one a call unless they ask more)."""
        return bool(self and self._ok.search(str(sentence or "")))


def persona_from(cfg) -> Persona | None:
    """limits voice.persona ({enabled, text}) -> a Persona, or None when off / empty."""
    from collections.abc import Mapping
    p = (cfg or {}).get("persona") if isinstance(cfg, Mapping) else None
    if not isinstance(p, Mapping) or p.get("enabled") is False or str(p.get("enabled", True)).lower() in ("false", "off",
                                                                                                       "0", "no"):
        return None
    out = Persona(p.get("text") or PERSONA_DEFAULT)
    return out if out else None


def about_you(persona: Persona | None) -> str:
    """The prompt's per-call 'About you' (after 'Why you called:', so the shared cached part is the same for every
    call): Ray's persona on a briefed call, else no life of her own at all."""
    if not persona:
        return ("About you: you're an AI with no life of your own - never claim a family, an age, a home town, a "
                "weekend, plans, or anything you did, ate or felt.\n")
    return ("About you: this firm knows you're ConstFix's AI caller; Sarah is a character with this background: "
            f"\"{persona.text}\" Use it only if they ask something personal, or for one natural small-talk line; at most "
            "one detail a call unless they ask more; never to sell ('as a mum ...'); never add to it (no names, ages, "
            "jobs, events, stories, nothing you did or felt today). Asked if you're a real person, an AI or a robot: "
            "you're an AI, plainly.\n")
