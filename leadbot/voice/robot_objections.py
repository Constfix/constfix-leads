"""SARAH-OBJECTIONS 18 Dec, lesson 6: the robot callers raise the pushback real callers raise, so lessons 1-5 can be
measured. Robot calls since #266 hardly objected: 1 'have contractors', 2 'send an email' and 1 price in ~70 calls.

The common objections, and how often they come up in the 11,407 real home-service calls (AIxBlock, numbers only,
scripts in /home/claude/scripts/sarahobj). These are per-call rates, by regex: price 5.5%, 'send me something' 3.4%,
a no to an offer about 0.7%, 'already have someone' 0.2%, 'not the right person' 0.1%. Those calls are inbound, and on
a cold B2B call pushback is the norm, not the exception. So the robots raise one at a bumped rate (GAME_SHARE of
model-played 'game' buyers, 30% of Ray-style 'decider' calls). The mix follows the real order, but every
kind gets at least 10% so each one is tested. The lines are our own words; no real sentence is used.

Robot calls only. There is no new spend: a game buyer's prompt gets one short paragraph, and the decider is scripted
(no model). The game rate can be overridden with limits voice.loopback.objection_share."""
from __future__ import annotations

import random

GAME_SHARE = 0.6                                         # bumped for testing (real: ~10% of calls carry one)
# decider calls: robot_script.DECIDER_FLOWS gives the 'obj' flow 30% (Ray's #19 / #20 flows 35% each)
KINDS = (("price", 0.25), ("email", 0.22), ("not_now", 0.18), ("have", 0.15), ("wrong", 0.10), ("question", 0.10))

# what a model-played buyer is told (in its own words, never these exact lines)
GAME = {
    "price": "early on, ask what ConstFix charges; if she won't give a figure, ask for a rough price once more",
    "email": "once she's said why she's calling, brush her off with 'just send me something in writing'",
    "not_now": "once she's said why she's calling, say you don't need anyone right now; if she tries once more "
               "and it doesn't change your mind, say no again, plainly",
    "have": "once she's said why she's calling, say you've already got contractors you're happy with; if she "
            "tries once more and it doesn't change your mind, say no again, plainly",
    "wrong": "once she's said why she's calling, say you're not the right person for contractors",
    "question": "early on, ask her one direct yes/no question about ConstFix - are they on Fixflo, are they CIS "
                "registered, or are they on a framework - and notice whether she answers it first",
}

# the scripted decider's lines: the first pushback, then a second no after her one try (None: no second no)
DECIDER = {
    "price": ("How much do you charge, roughly?", "Right. We're fine for now, thanks."),
    "email": ("Just send me something in writing.", None),
    "not_now": ("We don't need anyone right now, to be honest.", "No, really, we're fine for now."),
    "have": ("We've already got contractors we're happy with.", "No, honestly, we're fine with who we've got."),
    "wrong": ("I'm not the right person for that, to be honest.", None),
    "question": ("Before that, are you on Fixflo?", None),
}


def pick(rng: random.Random | None = None, share: float = GAME_SHARE) -> str | None:
    """One objection kind for this call (or None), at `share` of calls, by KINDS' weights."""
    rng = rng or random.Random()
    if rng.random() >= float(share):
        return None
    return rng.choices([k for k, _ in KINDS], weights=[w for _, w in KINDS], k=1)[0]


def game_block(kind: str | None) -> str:
    """The paragraph a game buyer's system prompt gets for its objection ('' for none)."""
    what = GAME.get(str(kind or ""))
    if not what:
        return ""
    return ("\nYOUR PUSHBACK ON THIS CALL (in your own words, short, like a real person): " + what + ". Judge her "
            "answer like a real buyer: a plain, honest answer with one real reason and one easy ask can warm you; a "
            "dodge, a list, pressure after your no, or a second try after your second no cools you a lot.\n")


def decider_steps(kind: str, S) -> list[dict]:
    """The decider's 'obj' flow: 'Yeah, sure.', its pushback (said even if she asked something - a real objector
    does), a second no after her one try, then goodbye. 'email': it gives its address when she asks for it.
    'question' / 'wrong': a direct question / 'not the right person' (it names who is), then 'send me something'
    unless she has asked for the address already (it gives it when asked)."""
    first, second = DECIDER.get(kind) or DECIDER["not_now"]
    steps = [S("answer", "Hello?", 0.6), S("done", "Yeah, sure."), S("done", first, react=False)]
    if kind in ("question", "wrong"):                   # after her answer / her ask for the right team's email
        steps.append(S("done", "Okay. Send me something, then.", unless="email"))
    elif second:
        steps.append(S("done", second, react=False))
    steps += [S("done", "Okay, thanks. Bye."), S("close", "Bye.")]
    return steps
