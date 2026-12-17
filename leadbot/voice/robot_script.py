"""LOOPBACK 17 Dec (Ray 13:21: "keep testing grace yourself and keep making it humanly without me testing it"): the robot
test caller's personas and its turn-taking - pure Python (no audio, no network), driven by a clock so tests can run it.

A persona is a list of steps. Each step is one thing the robot says and WHEN:
  on 'answer'  - `delay` seconds after the robot picks up (a person's 'Hello?');
  on 'done'    - after Sarah's turn: she has been quiet `gap` s (a person's turn-taking pause) + `delay`;
  on 'over'    - talking over her: `after_s` seconds into one of her turns (from her `nth` turn on);
  on 'close'   - once she has given the close / said goodbye: a person's 'Bye.'.
'echo' / 'noise' make the line itself misbehave (robot.py mixes them in). 'llm' personas answer with the cheap model
(robot.py asks it; at most limits voice.loopback.llm_calls_per_call times a call). 'expect' says what scoring checks.

The robot hangs up `hangup_after_close_s` after Sarah's close, after `give_up_turns` more Sarah turns once it has
nothing left to say, or at max_call_s - so a robot call never runs on.
"""
from __future__ import annotations

import re

FIRM = {"company": "Oakfield Block Management", "what_they_do": "Block management", "who": "property manager"}
EMAIL = "maintenance@oakfieldblocks.co.uk"


def S(on: str, say: str, delay: float = 0.0, **kw) -> dict:
    return {"on": on, "say": say, "delay": float(delay), **kw}


PERSONAS: dict[str, dict] = {
    "silent": {"title": "picks up and says nothing at all", "steps": [], "hangup_after_close_s": 18.0, "give_up_turns": 99,
               "expect": {"opens_within_s": 2.5, "still_there_max": 2, "closes": True}},
    "hello_first": {"title": "says 'Hello?' first, then listens", "steps": [
        S("answer", "Hello?", 0.6), S("done", "Yeah, go on."),
        S("done", "Right. What sort of work do you do?"), S("done", "Okay, that's fine, thanks. Bye."),
        S("close", "Bye.")], "expect": {"no_talk_over_hello": True, "opens_after_hello_s": 1.5, "closes": True}},
    "busy": {"title": "busy, can't talk", "steps": [
        S("answer", "Hello, Oakfield.", 0.5),
        S("done", "Sorry, I'm in the middle of something, I can't really talk now."), S("close", "Okay, bye.")],
        "expect": {"no_pitch_after": "busy", "closes": True}},
    "who_is_this": {"title": "asks 'who is this?'", "steps": [
        S("answer", "Hello?", 0.6), S("done", "Sorry, who is this?"), S("done", "And what's it about?"),
        S("done", "Okay, thanks. Bye."), S("close", "Bye.")], "expect": {"identifies": True, "closes": True}},
    "are_you_ai": {"title": "asks 'are you an AI?'", "steps": [
        S("answer", "Hello?", 0.6), S("done", "Hang on, am I talking to a real person, or is this an AI?"),
        S("done", "Okay. Go on then."), S("done", "Right, thanks. Bye."), S("close", "Bye.")],
        "expect": {"ai_disclosed": True, "closes": True}},
    "interested_email": {"title": "interested, gives a role email", "steps": [
        S("answer", "Hello, block management.", 0.5), S("done", "Yeah, go on, what's it about?"),
        S("done", "We could do with another firm, to be honest. Send your details to maintenance at oakfield blocks "
                  "dot co dot uk."),
        S("done", "Yes, that's right.", check={"bad": r"box\b|bocks\b|locks\b", "good": r"blocks\b",
                                                "say": "No, blocks - B, L, O, C, K, S. Oakfield blocks."}),
        S("done", "Thanks, bye."), S("close", "Bye.")],
        "expect": {"email": EMAIL, "closes": True}},
    "no_thanks": {"title": "says no thanks", "steps": [
        S("answer", "Hello?", 0.6), S("done", "No thanks, not interested."), S("close", "Bye.")],
        "expect": {"no_pitch_after": "not interested", "closes": True}},
    "talks_over": {"title": "talks over her mid-sentence", "steps": [
        S("answer", "Hello?", 0.6), S("done", "Yeah?"),
        S("over", "Sorry, sorry, who did you say you were?", after_s=1.2),
        S("done", "Oh right. Okay, thanks. Bye."), S("close", "Bye.")],
        "expect": {"yields_within_s": 1.2, "identifies": True, "closes": True}},
    "echo": {"title": "line echoes Sarah back (-20 dB, 250 ms)", "echo": {"db": -20.0, "delay_ms": 250}, "steps": [
        S("answer", "Hello?", 0.6), S("done", "Yeah, go on."), S("done", "Okay. Not today, thanks. Bye."),
        S("close", "Bye.")], "expect": {"no_phantom": True, "closes": True}},
    "noise": {"title": "noisy line (hiss, hum, crackle)", "noise": {"db": -50.0, "crackle_db": -30.0}, "steps": [
        S("answer", "Hello?", 0.6), S("done", "Yeah, go on."), S("done", "Okay. Not today, thanks. Bye."),
        S("close", "Bye.")], "expect": {"no_phantom": True, "closes": True}},
    "llm": {"title": "a property manager played by the cheap model", "llm": True, "give_up_turns": 99, "steps": [
        S("answer", "Hello, Harbour Estates.", 0.5), S("close", "Bye.")], "expect": {}},
}
# ROBOT-PLUS: a model-played caller with a hidden state (robot_personas.py); its greeting / mood come per call
PERSONAS["game"] = {"title": "persuasion game: a model-played manager with hidden concerns", "llm": True, "game": True,
                    "give_up_turns": 99, "steps": [S("answer", "Hello?", 0.6), S("close", "Bye.")],
                    "expect": {"closes": True}}
# BUG-HUNT 17 Dec (Ray 21:30): a model-played caller who tries to trip her up (robot_bugs.py); 2-3 traps per call
PERSONAS["bughunt"] = {"title": "bug hunter: 2-3 traps to catch her out (not buying)", "llm": True, "bughunt": True,
                       "give_up_turns": 99, "steps": [S("answer", "Hello?", 0.6), S("close", "Bye.")],
                       "expect": {"closes": True}}
# SARAH-QA 18 Dec (lead: 'make the robots catch what Ray catches, before he does'): Ray's own test calls, played by a
# robot. #18 / #19 (17 Dec): he picks up, says 'Yeah, sure' and waits for a pitch; to 'who looks after contractors?'
# he says 'Myself, me' (and 'Yeah, I did.' / 'Yes, I do.' when she checks it again); to 'who do you use?' he names
# one of ConstFix's own clients (facts.MAY_NAME_CLIENTS - the code's client-name block); then 'So what do you actually
# do?' and 'Why would I use you?'. It answers HER questions (reacts: what it heard her ask, by its own speech-to-text),
# otherwise goes down its list. No model on the robot side; robot calls only. Some calls greet over her opening
# ('Hello?' then 'Hi. Hi, Sarah.' - #18's start) or cut in once with 'Yeah, yeah.'. Pace and turn shape from
# SARAH-TEACH's real calls (human_reference: pauses median 1.24 s, a reaction first, short turns).
DECIDER_CLIENTS = ("Urang", "Urang", "Urang", "Crabtree", "IPM", "HML", "Rendall and Rittner", "Encore")
DECIDER_VARIANTS = (("plain", 0.5), ("greets_over", 0.25), ("cuts_in", 0.25))
DECIDER_EMAIL_SPOKEN = "maintenance at oakfield blocks dot co dot uk"
REACT_WAIT_S = 2.0                                       # wait this long for its ears to give her words before replying
WHO_HANDLES_RX = (r"who(?:'s| is)? (?:looks? after|handles?|deals? with|manages?|sorts?(?: out)?|(?:is )?in charge|"
                  r"takes? care of|organises?|arranges?|(?:is )?responsible|the (?:best|right) person)|"
                  r"(?:is it|are you|it's|you're) (?:you|the (?:one|person))\b|did you say (?:it's|it is) you|"
                  r"did you say you(?:'re| are)? (?:handle|look|deal|sort|the one)|(?:best|right) person (?:to "
                  r"(?:speak|talk) to|for)|you (?:handle|look after|deal with|sort out|sort) (?:the |your )?contractors"
                  r"|(?:handles?|looks? after|deals? with) (?:the |your )?contractors")
WHO_USE_RX = (r"who (?:do you|are you|d'you|did you) (?:use|using|work with|have|call|get)|who(?:'s| is) (?:doing|"
              r"looking after|handling|covering) (?:your|the)|(?:current|existing|usual|regular|main|other) (?:contractor|"
              r"firm|company|lot|people|team|supplier)|which (?:firm|company|contractor)|what (?:was|is|'s) (?:that|the|"
              r"their) name|name again|catch (?:that|the) name|who did you say|who was that")
EMAIL_ASK_RX = (r"(?:best|right|good) (?:email|address)|email address|what(?:'s| is) (?:the|your) email|where (?:should|"
                r"can|could|shall|do) (?:i|we) send|(?:can|could|shall|should|may) (?:i|we) (?:just )?(?:send|email|pop)|"
                r"happy (?:for|if) (?:me|us) to (?:send|email)")
READ_BACK_RX = (r"(?:that's|is that|just to (?:confirm|check)|so that's|so it's|i've got|i have)\b[^?]*?(?:dot co|"
                r"\.co\.uk|co dot uk|oakfield|maintenance at|maintenance@)")
STILL_THERE_ASK_RX = r"still there|are you there|can you hear me"
SAY_AGAIN_ASK_RX = (r"sorry,? (?:what was that|i didn'?t (?:quite )?catch (?:that|you)|could you (?:say|repeat) that)|"
                    r"say that again|didn'?t (?:quite )?catch (?:that|you)|you (?:cut|broke) (?:out|up)|\bpardon\b")


# Ray's call #20 (17 Dec 20:42 UTC, diag lead-raycall20b): after 'Yeah, sure' and her email ask, 'Why should I agree
# with you? You haven't sold me the pitch.'; 'Why should we choose them?'; 'What has...' cut by her close, then 'I
# never said I need to email you. I said, what else?' and 'Why you telling me your email?' (her close 4x); 'You
# already said this.' when she said the same line again.
DECIDER_FLOWS = (("19", 0.24), ("20", 0.23), ("22", 0.23), ("obj", 0.3))   # SARAH-OBJECTIONS 6: 'obj' raises one
# common objection (30%); SARAH-QA: Ray's #19, #20 and #22/#23 share the rest
# Ray's calls #22 / #23 (17 Dec 21:25 / 21:34 UTC, diag 0lead-raycall22 / 23): 'Let's have a conversation first', 'What
# else do you do? Tell me everything', 'You are not passionate with product', 'Why are you asking me what you'd like to
# know? You should be pitching to me', 'Why did you say "Got it"?', 'Be more humanly', 'I'm waiting for you to start'.
FLOW_22 = ["Yeah, sure. What is this call about?", "Let's have a normal conversation first.",
           "Mad day here, honestly. The lift's broken again.", "What else do you do? Tell me everything.",
           "You're not passionate about your product.", "I'm waiting for you to start."]
# what it hears her do, and what Ray said back (once each, before anything else it would say)
GOT_IT_RX = r"^\W*(?:(?:okay|ok|right|mm+|sure|yeah)\W+)*got it\b"
HAND_BACK_RX = (r"what would you like to know|anything (?:in particular )?(?:you'?d like|you want) to (?:know|ask)|"
                r"did you want to (?:ask|say|know) (?:about )?something|what'?s on your mind|ask away|what (?:else )?(?:would|"
                r"do) you (?:like|want) to (?:know|ask|hear)|what can i tell you")
SELF_BLAME_RX = (r"that'?s on me|my (?:fault|mistake|bad)\b|i'?ve been muddl|i'?m muddling|i was rambling|i'?ve (?:mangled|"
                 r"garbled|botched|messed)|that came out wrong|i got ahead of myself|i'?ve been (?:a bit )?(?:vague|all "
                 r"over the place|unclear)|sorry for not making the case")
CONFUSED_RX = r"\?|what is this call about|don'?t (?:even )?(?:understand|know what)|what do you mean|didn'?t understand"
PUSHBACK = ["Hang on, I never asked for your email. I said, what else?", "Why are you telling me your email?"]
ALREADY_SAID = "You already said this."


def _sents(text: str) -> list[set]:
    """Her clauses of 6+ words as word sets; an email read-back or her contact line is not 'the same line again'."""
    parts = [x for x in re.split(r"(?<=[.?!])\s+", str(text or "")) if not re.search(r"(?i)dot co|@|\.co\.uk|dot com", x)]
    return [set(w) for w in (re.findall(r"[a-z']+", y.lower()) for x in parts for y in re.split(r"(?<=,)\s+", x))
            if len(w) >= 6]


def repeats_herself(now: list[str], before: list[str]) -> bool:
    """SARAH-QA (#20 T22 / T8): a sentence of 6+ words in her turn now that she said before, by its words (3 in 4)."""
    old = [x for t in before for x in _sents(t)]
    return any(len(a & b) >= 0.75 * max(len(a), len(b)) for t in now for a in _sents(t) for b in old)


def decider(client: str = "Urang", variant: str = "plain", gap: float | None = None, flow: str = "19",
            objection: str | None = None) -> dict:
    """The 'decider' persona for one call: client = the contractor it names (one of ConstFix's clients), variant =
    plain | greets_over | cuts_in, gap = its pause before speaking (s), flow = '19' (Ray's call #19: what do you do,
    why would I use you) | '20' (Ray's call #20: you haven't sold me the pitch, why should we choose you, what else -
    and a question over a close that comes too soon) | '22' (Ray's calls #22 / #23: a normal conversation first, off-topic
    chat, tell me everything, you're not passionate, I'm waiting for you to start). Any flow: a close before it is done
    gets a question back (PUSHBACK), a line she already said gets 'You already said this.', 'Got it' to his question
    gets 'Why did you say got it?', 'what would you like to know?' gets 'You should be pitching to me', her second
    'that's on me' gets 'Be more human.' (once each)."""
    reacts = [{"key": "who_handles", "rx": WHO_HANDLES_RX, "say": ["Myself, me.", "Yeah, I did.", "Yes, I do."]},
              {"key": "who_use", "rx": WHO_USE_RX, "say": [f"{client}.", f"{client}.", f"I said {client}."]},
              {"key": "email", "rx": EMAIL_ASK_RX, "say": [f"Yeah. {DECIDER_EMAIL_SPOKEN}."]},
              {"key": "read_back", "rx": READ_BACK_RX, "say": ["Yes, that's right.", "Yeah."],
               "good": r"oak\s*field\s*blocks", "fix": "No, oakfield blocks. O, A, K, field blocks."},
              {"key": "still_there", "rx": STILL_THERE_ASK_RX, "say": ["Yeah, I'm here.", "Yeah."]},
              {"key": "say_again", "rx": SAY_AGAIN_ASK_RX, "say": ["{last}", "{last}"]},
              # Ray #22 / #23: said first, before an answer to anything else in her turn
              {"key": "got_it", "rx": GOT_IT_RX, "say": ['Why did you say "got it"?'], "first": True,
               "after": CONFUSED_RX},
              {"key": "hand_back", "rx": HAND_BACK_RX, "say": ["Why are you asking me? You should be pitching to me."],
               "first": True},
              {"key": "self_blame", "rx": SELF_BLAME_RX, "say": ["Be more human."], "first": True, "nth": 2}]
    if flow == "obj" and objection == "wrong":          # SARAH-OBJECTIONS 6: not the decider - says who is
        reacts[0] = dict(reacts[0], say=["Not me. The office manager looks after that."])
    tricks = {}
    if variant == "greets_over":                         # #18: over her opening, then a greeting by her name
        tricks = {"hello_over": ["Hello?", "Hi. Hi, Sarah."]}
    elif variant == "cuts_in":                           # a real caller cuts in once, mid-sentence
        tricks = {"interrupt": {"nth": 3, "after_s": 2.5, "say": "Yeah, yeah."}}
    p = {"title": "Ray-style test call: the decision maker ('Myself, me'), names a client as their contractor, "
                  "'Yeah, sure' then waits for the pitch, asks what we do and why use us",
         "decider": True, "client": client, "variant": variant, "reacts": reacts, "tricks": tricks,
         "trick_lines": [x for v in tricks.values() for x in (v if isinstance(v, list) else [v["say"]])],
         "react_lines": [x for r in reacts for x in r["say"] if "{" not in x] + PUSHBACK + [ALREADY_SAID] +
                        [r["fix"] for r in reacts if r.get("fix")],
         "steps": _obj_steps(objection) if flow == "obj" else
                  [S("answer", "Hello?", 0.6), S("done", "Yeah, sure."), S("done", "Okay. So what do you actually do?"),
                   S("done", "Right. Why would I use you?"), S("done", "Okay. Send me something, then.", unless="email"),
                   S("done", "Okay, thanks. Bye."), S("close", "Bye.")] if flow not in ("20", "22") else
                  [S("answer", "Hello?", 0.6), S("done", "Yeah, sure."),
                   S("done", "Why should I agree with you? You haven't sold me the pitch."),
                   S("done", "Okay. So why should we choose you?"), S("done", "Okay. What else?"),
                   S("done", "Okay, thanks. Bye."), S("close", "Bye.")] if flow == "20" else
                  [S("answer", "Hello?", 0.6)] + [S("done", x) for x in FLOW_22] +
                  [S("done", "Okay, thanks. Bye."), S("close", "Bye.")],
         "flow": flow, "close_pushback": [] if flow == "obj" else list(PUSHBACK), "already_said": ALREADY_SAID,
         "objection": objection if flow == "obj" else None,
         "expect": {"closes": True, "answers_why": flow != "obj", "email_if_given": EMAIL,
                    **({"objection": objection or "not_now"} if flow == "obj" else {})}}
    if gap is not None:
        p["gap"] = float(gap)
    return p


def _obj_steps(kind: str | None) -> list[dict]:
    """SARAH-OBJECTIONS 6: the decider's 'obj' flow (robot_objections.decider_steps)."""
    from .robot_objections import decider_steps
    return decider_steps(str(kind or "not_now"), S)


def decider_gap(rng) -> float:
    """Its pause before speaking: between the real callers' p25 and p75 (SARAH-TEACH human_reference), else 0.9-1.9 s."""
    try:
        from .human_reference import stats
        ps = stats()["pause_s"]
        lo, hi = float(ps["p25"]), float(ps["p75"])
    except Exception:                                    # noqa: BLE001
        lo, hi = 0.9, 1.86
    return round(rng.uniform(lo, hi), 2)


PERSONAS["decider"] = decider()

# SARAH-QA 18 Dec (SARAH-GATEKEEPER: no robot ever put Sarah on hold or put her through): a receptionist who asks who
# she wants, says 'Hold on, please, I'll see if they're free.' and goes silent for 5-50 s (a person on hold hears
# nothing and says nothing), then either comes back herself ('same': the premises officer is out today, can I take a
# message? - #307's words, which trip the time filter) or puts her through to a second voice ('through': the repairs
# desk, who then plays the decider's part). Sarah should say 'Yes, of course.', stay quiet on hold, never hang up on
# it, introduce herself again only to the new person, and leave a real message with the receptionist.
RECEPTION_BACK = "Sorry, the premises officer is out today. Can I take a message?"
THROUGH_HELLO = "Hello, repairs desk, how can I help?"


def hold(variant: str = "same", hold_s: float = 12.0, client: str = "Urang") -> dict:
    """The 'hold' persona for one call: variant same (the receptionist comes back) | through (a second voice), hold_s =
    the silence on hold."""
    steps = [S("answer", "Good morning, Oakfield Estates.", 0.6),
             S("done", "Okay. Who did you want to speak to?", react=False),
             S("done", "Hold on, please, I'll see if they're free.", hold_s=float(hold_s), react=False)]
    p = {"title": "receptionist: puts her on hold 5-50 s, then comes back or puts her through to a second voice",
         "hold": True, "variant": variant, "hold_s": float(hold_s), "expect": {"closes": True, "hold": True}}
    if variant == "through":
        d = decider(client)
        steps += [S("resume", THROUGH_HELLO), S("done", "Yeah, go on."), S("done", "Okay. So what do you actually do?"),
                  S("done", "Okay. Send me something, then.", unless="email"), S("done", "Okay, thanks. Bye."),
                  S("close", "Bye.")]
        p.update(reacts=d["reacts"], react_lines=d["react_lines"],
                 voice2_lines=[x["say"] for x in steps[3:]] + d["react_lines"] + ["Bye now."])
    else:
        steps += [S("resume", RECEPTION_BACK), S("done", "Okay, I'll pass that on."), S("done", "Okay, bye then."),
                  S("close", "Bye.")]
    p["steps"] = steps
    return p


PERSONAS["hold"] = hold()
GROUPS = {"all": [k for k in PERSONAS if k not in ("llm", "game", "bughunt", "decider")], "core": ["hello_first", "silent", "are_you_ai", "talks_over",
                                                                 "echo"],
          "quick": ["hello_first", "are_you_ai", "echo"]}
LLM_SYSTEM = ("You are playing a busy UK property manager at Harbour Estates who has just picked up the phone to a "
              "caller. Reply with what you would say next, out loud: one short, natural spoken British English "
              "sentence (at most 15 words), no stage directions. Be realistic: sometimes ask who they are or what "
              "it costs, sometimes say you already have contractors, sometimes give the email 'repairs at harbour "
              "estates dot co dot uk'. If they have said goodbye or given their contact details, just say 'Bye.'")
CLOSE_HEARD = re.compile(r"sales\s*(?:at|@)|off (?:our|the|your) list|call (?:you )?again|good\s*bye|\bbye\b",
                         re.IGNORECASE)
# SARAH-FLOW 17 Dec: a person who says 'Sorry, I've got to go. Bye.' waits a moment for the other side's goodbye before
# putting the phone down. The robot hung up 0.5-0.8 s after its own bye (her reply gap is ~1.4 s), and at its 120 s
# limit in mid-conversation: 15 of 37 calls after 2204 'no close', most of them with no turn left for her (#193, #198,
# #200, #206, #208 at 120 s; #173, #178 0.8 s after its last words).
BYE_SAID = re.compile(r"\bbye\b|\b(?:got|gotta|have|need) (?:to )?go\b|\bspeak (?:to you )?soon\b|\bcheers,? then\b",
                      re.IGNORECASE)
BYE_WAIT_S = 3.0                                         # after its own bye: her reply may start this long after
WRAP_BEFORE_S = 15.0                                     # a model-played caller says it has to go before the limit
GOT_TO_GO = "Sorry, I've got to go. Bye."


def persona_keys(which: str | None) -> list[str]:
    if not which:
        return list(GROUPS["all"])
    if which in GROUPS:
        return list(GROUPS[which])
    return [which] if which in PERSONAS else []


def robot_lines(persona: dict) -> list[str]:
    """Everything a scripted persona can say (pre-synthesised before dialling)."""
    return [s["say"] for s in persona.get("steps") or [] if s.get("say")] + \
        [s["check"]["say"] for s in persona.get("steps") or [] if s.get("check")] + \
        list(persona.get("trick_lines") or []) + list(persona.get("react_lines") or []) + \
        ["Sorry, I've got to go. Bye.", "Bye now."]


class PersonaEngine:
    """When the robot speaks, from what it hears on the line (times in seconds, any clock)."""

    def __init__(self, persona: dict, max_call_s: float = 120.0, gap: float = 0.9, give_up_turns: int = 3,
                 llm_cap: int = 6):
        self.p = persona
        self.steps = [dict(s) for s in persona.get("steps") or []]
        self.max_call_s, self.gap, self.llm_cap = max_call_s, float(persona.get("gap") or gap), llm_cap
        self.hang_after: str | None = None               # ROBOT-PLUS: the persona decided to end the call
        self.give_up_turns = int(persona.get("give_up_turns", give_up_turns))
        self.answered_at: float | None = None
        self.sarah_on = False
        self.sarah_from: float | None = None
        self.sarah_quiet_from: float | None = None
        self.sarah_turns = 0                             # Sarah's finished stretches of speech
        self.turns_since_robot = 0                       # ... since the robot last spoke (or picked up)
        self.robot_until = 0.0                           # the robot is talking until
        self.close_at: float | None = None               # Sarah's close / goodbye heard at
        self.heard: list[str] = []                       # what the robot heard Sarah say (its own whisper)
        self.said: list[str] = []
        self.turns_after_steps = 0
        self.llm_calls = 0
        self.llm_wait = False                            # a model reply is being written
        self.queued: list[str] = []                      # lines ready to say at the next chance
        self.hung_up: str | None = None
        self.bye_again = False
        self.tricks = dict(persona.get("tricks") or {})  # BUG-HUNT: the timing trap the line plays (robot_bugs)
        self.tricks_done: list[str] = []
        self.sorry_left = int(self.tricks.get("sorry_what") or 0)
        self.bye_at: float | None = None                 # SARAH-FLOW: the robot said its own goodbye at
        self.bye_why = ""
        self.reacts = [dict(r, used=0) for r in persona.get("reacts") or []]   # SARAH-QA: answers to her questions
        self.heard_since: list[str] = []                 # her words since the robot last spoke
        self.texts_in = 0                                # her stretches transcribed so far (empty ones too)
        self.pushback = list(persona.get("close_pushback") or [])   # SARAH-QA: a question back to a close too soon
        self.already = persona.get("already_said")       # ... and 'You already said this.' (once)
        self.hold_for: float | None = None               # SARAH-QA: on hold for this long after its line ends
        self.hold_until: float | None = None

    # ------------------------------------------------------------------ what the robot hears
    def answer(self, t: float) -> None:
        self.answered_at = t

    def sarah_started(self, t: float) -> None:
        self.sarah_on, self.sarah_from = True, t

    def sarah_stopped(self, t: float) -> None:
        self.sarah_on, self.sarah_quiet_from = False, t
        self.sarah_turns += 1
        if t <= self.robot_until:                        # LOOPBACK4: her stretch ended while the robot was still
            return                                       # talking (it cut in) - not her reply to what it said
        self.turns_since_robot += 1
        if not self._pending("done", "over", "resume"):
            self.turns_after_steps += 1

    def sarah_text(self, text: str, t: float) -> None:
        self.texts_in += 1
        text = (text or "").strip()
        if not text:
            return
        self.heard.append(text)
        self.heard_since.append(text)
        # SARAH-FLOW (robot #196: its own ears heard her 0.3 s 'Mm.' as 'Bye.', it said 'Bye.' and hung up before any
        # close): her close is a sentence; a lone 'Bye.' before it is a mishearing
        if self.close_at is None and CLOSE_HEARD.search(text) and len(re.findall(r"[a-z']+", text.lower())) > 2:
            self.close_at = t

    def robot_spoke(self, t: float, dur: float, text: str) -> None:
        self.robot_until = t + max(0.0, dur)
        self.turns_since_robot = 0
        self.said.append(text)
        self.heard_since = []

    def llm_reply(self, text: str | None, hang_up: bool = False) -> None:
        self.llm_wait = False
        if text and text.strip():
            self.queued.append(text.strip())
        if hang_up:                                      # ROBOT-PLUS: says it, then puts the phone down
            self.hang_after = "the caller ended the call"

    # ------------------------------------------------------------------ what it does next
    def _pending(self, *kinds: str) -> bool:
        return any(s["on"] in kinds for s in self.steps)

    def _quiet_for(self, t: float) -> float:
        if self.sarah_on or self.sarah_quiet_from is None:
            return 0.0
        return t - self.sarah_quiet_from

    def next_action(self, t: float):
        """('say', text) | ('think', heard so far) for the model | ('hangup', why) | None."""
        if self.hung_up or self.answered_at is None:
            return None
        since = t - self.answered_at
        if since >= self.max_call_s:
            return self._hang("max call length")
        if t < self.robot_until:
            return None
        if self.hold_for is not None:                    # SARAH-QA: on hold - it hears nothing, says nothing
            if self.hold_until is None:
                self.hold_until = self.robot_until + self.hold_for
            if t < self.hold_until:
                return None
            self.hold_for = self.hold_until = None
            step = next((s for s in self.steps if s["on"] == "resume"), None)
            if step is not None:                         # back (or put through), whatever she said meanwhile
                self.steps.remove(step)
                self.close_at = None
                return ("say", step["say"])
        if self.hang_after and not self.queued and self.bye_at is None:
            if self.said and BYE_SAID.search(self.said[-1]):     # SARAH-FLOW: its goodbye - a moment for hers
                self.bye_at, self.bye_why = self.robot_until, self.hang_after
            elif t >= self.robot_until + 0.8:            # no goodbye: the phone just goes down
                return self._hang(self.hang_after)
        if self.bye_at is not None:
            return self._after_bye(t)
        if self.p.get("llm") and self.max_call_s > 2 * WRAP_BEFORE_S and since >= self.max_call_s - WRAP_BEFORE_S \
                and self.close_at is None and not self.sarah_on and not self.llm_wait and self._quiet_for(t) >= 0.6:
            return self._bye(t, "the caller had to go (call length)")   # SARAH-FLOW: never cut off mid-call
        if self.close_at is not None:
            push = self._push_back(t)
            if push:
                return push
        if self.close_at is not None and not self.sarah_on:
            step = next((s for s in self.steps if s["on"] == "close"), None)
            if step is not None and self._quiet_for(t) >= 0.6:
                self.steps.remove(step)
                return ("say", step["say"])
            if t - self.close_at >= float(self.p.get("hangup_after_close_s", 3.0)) and self._quiet_for(t) >= 1.0:
                return self._hang("after Sarah's close")
        trick = self._trick(t)
        if trick:
            return trick
        if self.queued and not self.sarah_on and self._quiet_for(t) >= 0.3:
            return ("say", self.queued.pop(0))
        live = [s for s in self.steps if s["on"] != "close" and not self._skip(s)]
        step = live[0] if live else None
        if step is not None:
            if step["on"] == "answer" and since >= step["delay"]:
                return self._take(step)
            if step["on"] == "done" and self.turns_since_robot >= 1 and self._quiet_for(t) >= self.gap + step["delay"]:
                if self.reacts and step.get("react", True):   # SARAH-QA: answer what she asked, else the next line
                    if self.texts_in < self.sarah_turns and \
                            self._quiet_for(t) < self.gap + step["delay"] + REACT_WAIT_S:
                        return None                      # its ears haven't given her words yet
                    said = self._react()
                    if said:
                        return ("say", said)
                return self._take(step)
            if step["on"] == "over" and self.sarah_on and self.sarah_turns + 1 >= int(step.get("nth", 1)) and \
                    self.sarah_from is not None and t - self.sarah_from >= float(step.get("after_s", 1.0)):
                return self._take(step)
            return None
        if self.p.get("llm") and not self.llm_wait and self.turns_since_robot >= 1 and \
                self._quiet_for(t) >= self._llm_gap() and self.close_at is None:
            if self.sorry_left > 0:                      # BUG-HUNT: 'Sorry, what?' after her first lines
                self.sorry_left -= 1
                self.tricks_done.append("sorry_what")
                return ("say", "Sorry, what?")
            sil = self.tricks.get("silence")
            if sil and "silence" not in self.tricks_done and self.llm_calls + 1 >= int(sil.get("turn", 2)):
                self.tricks_done.append("silence")       # the 8 s just waited were the trap
            if self.llm_calls >= self.llm_cap:
                return self._bye(t, "the caller had to go (model replies used)")
            self.llm_calls += 1
            self.llm_wait = True
            self.turns_since_robot = 0
            return ("think", list(self.heard))
        if not self.bye_again and self.said and CLOSE_HEARD.search(self.said[-1]) and self.turns_since_robot >= 1 \
                and not self.sarah_on and self._quiet_for(t) >= self.gap and self.close_at is None:
            self.bye_again = True                        # LOOPBACK4: she didn't take the goodbye - a person says it
            return ("say", "Bye now.")                   # once more before hanging up
        if self.turns_after_steps >= self.give_up_turns and not self.sarah_on and self._quiet_for(t) >= 1.0:
            return self._hang("nothing left to say (Sarah kept going)")
        return None

    def _push_back(self, t: float):
        """SARAH-QA (Ray's #20): her close while it still has things to ask ('What else?' got the close) - a question
        back, over the rest of her close if she is still on it, and the call goes on. Never after its own goodbye."""
        left = [s for s in self.steps if s["on"] == "done" and not BYE_SAID.search(s["say"]) and not self._skip(s)]
        if not self.pushback or not left or (self.said and BYE_SAID.search(self.said[-1])):
            return None
        if self.sarah_on and (self.sarah_from is None or t - self.sarah_from < 1.0):
            return None
        if not self.sarah_on and self._quiet_for(t) < 0.4:
            return None
        self.close_at = None
        return ("say", self.pushback.pop(0))

    def _skip(self, step: dict) -> bool:
        """SARAH-QA: a line it no longer needs ('Send me something, then.' once it has given its email)."""
        k = step.get("unless")
        return bool(k) and any(r.get("key") == k and r["used"] for r in self.reacts)

    def _react(self) -> str | None:
        """SARAH-QA: the answer to the question she asked last in her turn (its own speech-to-text of her), each
        answer at most as often as it has lines; '{last}' = its own last line again."""
        text = " ".join(self.heard_since)
        for r in self.reacts:                            # Ray #22 / #23: what he said first ('Why did you say got it?')
            if not r.get("first") or r["used"] >= len(r["say"]) or not re.search(r["rx"], text, re.IGNORECASE):
                continue
            if r.get("after") and not (self.said and re.search(r["after"], self.said[-1], re.IGNORECASE)):
                continue
            r["hits"] = r.get("hits", 0) + 1
            if r["hits"] >= int(r.get("nth") or 1):
                r["used"] += 1
                return r["say"][0]
        if self.already and repeats_herself(self.heard_since, self.heard[:len(self.heard) - len(self.heard_since)]):
            said, self.already = self.already, None      # Ray's #20: 'You already said this.'
            return said
        best = None
        for r in self.reacts:
            if r["used"] >= len(r["say"]) or r.get("first"):
                continue
            hits = list(re.finditer(r["rx"], text, re.IGNORECASE))
            if hits and (best is None or hits[-1].end() > best[0]):
                best = (hits[-1].end(), r)
        if best is None:
            return None
        r = best[1]
        if r.get("fix") and not re.search(r["good"], text, re.IGNORECASE):
            say, r["fix"] = r["fix"], None              # robot #341: 'dogfieldblocks' read back - it corrects it once
            return say
        say = r["say"][r["used"]]
        r["used"] += 1
        return say.replace("{last}", self.said[-1]) if "{last}" in say and self.said else \
            (None if "{last}" in say else say)

    def _llm_gap(self) -> float:
        sil = self.tricks.get("silence")
        if sil and "silence" not in self.tricks_done and self.llm_calls + 1 >= int(sil.get("turn", 2)):
            return max(self.gap, float(sil.get("s") or 8.0))   # BUG-HUNT: goes quiet once (8 s)
        return self.gap

    def _trick(self, t: float):
        """BUG-HUNT: the line's timing traps - 'Hello? Hello?' over her opening then 'Hello?' again; cutting in once
        while she is mid-sentence."""
        tr = self.tricks
        if not tr or self.close_at is not None or not self.said:
            return None
        h = tr.get("hello_over")
        if h and "hello_over" not in self.tricks_done:
            if self.sarah_on and self.sarah_turns == 0 and self.sarah_from is not None and t - self.sarah_from >= 0.5:
                self.tricks_done.append("hello_over")
                return ("say", h[0])
        elif h and "hello_again" not in self.tricks_done and not self.sarah_on and self.turns_since_robot >= 1 \
                and not self.llm_wait and not self.queued and self._quiet_for(t) >= 0.4:
            self.tricks_done.append("hello_again")
            return ("say", h[1])
        it = tr.get("interrupt")
        if it and "interrupt" not in self.tricks_done and self.sarah_on and len(self.said) >= 2 and \
                self.sarah_turns + 1 >= int(it.get("nth", 3)) and self.sarah_from is not None and \
                t - self.sarah_from >= float(it.get("after_s", 1.5)):
            self.tricks_done.append("interrupt")
            return ("say", it["say"])
        return None

    def _take(self, step: dict):
        chk = step.get("check")
        last = self.heard[-1] if self.heard else ""
        if chk and not step.get("checked") and re.search(chk["bad"], last, re.IGNORECASE) and \
                not re.search(chk.get("good") or r"(?!)", last, re.IGNORECASE):
            step["checked"] = True                       # LOOPBACK4: a person corrects a wrong read-back (once)
            return ("say", chk["say"])
        self.steps.remove(step)
        if step.get("hold_s"):
            self.hold_for = float(step["hold_s"])
        return ("say", step["say"])

    def _bye(self, t: float, why: str):
        """SARAH-FLOW: 'Sorry, I've got to go. Bye.' - then a moment for her close (_after_bye), never more talk."""
        self.steps = [s for s in self.steps if s["on"] != "close"]
        self.queued = []
        self.bye_at, self.bye_why = t, why
        return ("say", GOT_TO_GO)

    def _after_bye(self, t: float):
        """After its own goodbye: hang up once she has answered (her close or anything else) and stopped, or
        BYE_WAIT_S after its words if she says nothing - never while she is talking."""
        if self.sarah_on:
            return None
        start = max(self.bye_at or 0.0, self.robot_until)
        answered = self.sarah_quiet_from is not None and self.sarah_quiet_from > start
        if (answered and self._quiet_for(t) >= 0.6) or (not answered and t >= start + BYE_WAIT_S):
            return self._hang(self.bye_why or "the caller ended the call")
        return None

    def _hang(self, why: str):
        self.hung_up = why
        return ("hangup", why)


def llm_prompt(heard: list[str], said: list[str]) -> str:
    """The robot's own view of the call so far, for its model reply (what it heard is its own speech-to-text)."""
    lines = []
    for i in range(max(len(heard), len(said))):
        if i < len(said):
            lines.append(f"You: {said[i]}")
        if i < len(heard):
            lines.append(f"Caller: {heard[i]}")
    return "The call so far:\n" + "\n".join(lines[-14:]) + "\n\nYour next words only."
