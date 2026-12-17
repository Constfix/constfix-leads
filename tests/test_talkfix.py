"""TALK-FIX 17 Dec (Ray's test call #7, scored ~46/100): how she talks.
- gas: Ray's gas line only when the caller asks, or a reply offers / claims gas work - 'we don't do gas' passes
- a bare 'Hello' right after the opening -> the opening again, in code (the model re-introduced itself as an assistant)
- briefed calls: the prompt no longer tells her to announce 'automated calling assistant' to a confused-sounding hello
- turns: ~25 words / 2 sentences, stopping at the question; 'most replies under 20 words'
- fillers in Ray's style are shown (never forced) and survive the code ('So, um... who' keeps its lower case)
"""
import re

import pytest

from leadbot.voice import script


# ---------------------------------------------------------------- gas
@pytest.mark.parametrize("text", [
    "We cover pretty much everything except gas and boiler work.",
    "We don't do gas or boiler work, but we do plumbing.",
    "No gas work, but pretty much everything else.",
    "Pretty much everything apart from gas and boilers, to be honest.",
    "Leaks, doors, roofs, that sort of thing.",
])
def test_a_reply_that_says_we_dont_do_gas_or_never_mentions_it_passes(text):
    assert script.check_reply(text) == (text, None)


@pytest.mark.parametrize("text", [
    "Yes, we can do your boiler service.", "We're Gas Safe registered.", "We do heating repairs too.",
    "We don't do boilers, but we can service your gas boiler.", "Central heating's fine for us.",
])
def test_a_reply_that_offers_or_claims_gas_work_gets_rays_gas_line(text):
    assert script.check_reply(text) == (script.GAS_LINE, "gas")


def test_the_callers_gas_question_still_gets_rays_line_in_code():
    assert script.asks_about_gas("Do you do boilers?") and script.asks_about_gas("what about gas?")
    assert not script.asks_about_gas("Do you do roofs?")


def test_gas_only_if_they_ask_is_in_the_prompt_and_rays_facts_are_unchanged():
    p = script.system_prompt("Oak Ltd", None, True)
    assert "Only bring up gas or boilers if they ask about them." in p
    assert "covers pretty much everything except gas and boiler work" in script.RAY_FACTS


# ---------------------------------------------------------------- the opening, a bare hello, no assistant re-intro
def test_briefed_prompt_says_a_bare_hello_means_say_hi_again_not_assistant():
    p = script.system_prompt("Oak Ltd", None, True)
    assert "If they just say 'hello' or 'sorry?' after your opening, they didn't hear it" in p
    assert "Don't call yourself an assistant unless they ask what you are." in p
    assert "If the person does not seem to know ConstFix or Sarah" not in p
    assert "say truthfully that you are ConstFix's automated calling assistant" in p          # the truth when asked
    u = script.system_prompt("Oak Ltd", None, False)
    assert "If the person does not seem to know ConstFix or Sarah" in u                       # unbriefed unchanged


def test_hello_right_after_the_opening_gets_the_opening_again_in_code(ctx):
    from leadbot.voice import consent
    from leadbot.voice.session import CallSession
    consent.ensure(ctx.db)
    from tests.test_b4_voice_briefed import call, load, BRIEFED_LIST     # the briefed test rows
    load(ctx, BRIEFED_LIST)
    said = []
    s = CallSession(ctx, call(ctx), llm=lambda *a: said.append(a) or "Hi there, it's Sarah, ConstFix's automated "
                    "calling assistant.")
    first = s.opening()
    again, done = s.hear("Hello?")
    assert again == script.REOPEN_SHORT and not done and not said    # in code, not the model; BRAIN6: short
    nxt, _ = s.hear("Hello?")                                        # only once: the next is the model's
    assert said


# ---------------------------------------------------------------- length and fillers
def test_turns_are_cut_at_about_25_words_or_two_sentences():
    assert (script.TURN_MAX_WORDS, script.TURN_MAX_SENTENCES) == (25, 2)
    p = script.system_prompt("Oak Ltd", None, True)
    assert "Most replies are under 20 words." in p
    assert "Keep it short: one or two sentences, then let them talk." in p                  # Ray's line, verbatim


def test_rays_style_fillers_are_shown_and_survive_the_code():
    p = script.system_prompt("Oak Ltd", None, True)
    assert script.TALK_EXAMPLES in p
    you = re.findall(r"You: (.+)", script.TALK_EXAMPLES)
    assert len(you) >= 3
    for line in you:
        said, why = script.check_reply(line)
        assert why is None and said == line, line
        assert len(line.split()) <= script.TURN_MAX_WORDS, line
    assert script.check_reply("Ah, that's a pain. So, um... who do you use at the moment?")[0].endswith(
        "So, um... who do you use at the moment?")
    assert script.wording_approved()                                 # no approved text changed
