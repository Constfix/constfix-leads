"""PROMPT-35 17 Dec (research 3.5: LiveKit / AssemblyAI / OpenAI voice-prompting guides): spoken-naturalness tips on
top of Ray's prompt (which stays word for word), two more examples in his style, and - in code - never two replies in
a row that start the same way (the repeated 'So, um,' / 'Yeah,' is dropped; content words never are)."""
import pytest

from leadbot.voice import script


def test_tips_sit_after_rays_text_and_before_emotion_and_rays_text_is_verbatim():
    p = script.system_prompt("Oak Block Management Ltd", None, True)
    assert script.RAY_PROMPT in p and script.RAY_FACTS in p                           # Ray's words, unchanged
    assert script.SPOKEN_TIPS in p and script.TALK_EXAMPLES in p
    assert p.index(script.RAY_FACTS) < p.index(script.SPOKEN_TIPS) < p.index("Emotion (")
    for want in ("Never start two replies in a row the same way.",
                 "never in a fact, a number or an email, or when they're busy or annoyed",
                 "'Sorry, could you spell that for me?'", "never '!!!'"):   # BRAIN4: no made-up bad line
        assert want in script.SPOKEN_TIPS, want
    # about 2,000 words at most; BRAIN 17 Dec: + ~190 for the listening rules (Ray's call 9: 'dont even listen');
    # STYLE 17 Dec: + ~35 (a short reaction then one point in 8-18 words; the tag goes on the reaction)
    assert len(p.split()) <= 2350          # BRAIN2 17 Dec: + ~20 for wrap-ups and names (robot calls); BRAIN4: + ~15
                                           # for firms they mention (Ray's call 13); BRAIN5: + ~30 (why-us, checks);
                                           # FIRM-BRIEF: + ~26 ('you know nothing about this firm', call's own tail)
    assert script.wording_approved()                                                  # no approved text changed


def test_new_examples_obey_every_limit():
    for line in ("Yeah, we can, well, the team can send that over.",
                 "Sorry, could you spell that for me?"):
        assert line in script.TALK_EXAMPLES
        assert script.check_reply(line) == (line, None), line


@pytest.mark.parametrize("text,last,want", [
    ("So, um, who do you use at the moment?", "So, um, we do repairs.", "Who do you use at the moment?"),
    ("Yeah, so how does that work your side?", "Yeah, so we're a London firm.", "How does that work your side?"),
    ("Right, so who looks after contractors?", "Right, so, lovely.", "Who looks after contractors?"),
    ("So who looks after it?", "Yeah, fine.", "So who looks after it?"),                 # different start: kept
    ("We can send it over.", "We can help with that.", "We can send it over."),          # content words: kept
    ("So, um, okay.", "So, um, right.", "So, um, okay."),                                # would leave too little
    ("So, um, who's best to ask?", None, "So, um, who's best to ask?"),                  # first reply: kept
])
def test_a_repeated_opener_is_dropped_never_content(text, last, want):
    assert script.vary_opener(text, last) == want


def test_the_call_never_starts_two_replies_the_same_way(ctx):
    from leadbot.voice import consent
    from leadbot.voice.session import CallSession
    consent.ensure(ctx.db)
    from tests.test_b4_voice_briefed import call, load, BRIEFED_LIST
    load(ctx, BRIEFED_LIST)
    replies = iter(["So, um, how does getting on your list work?", "So, um, who looks after contractors there?"])
    s = CallSession(ctx, call(ctx), llm=lambda *a: next(replies))
    s.opening()
    first, _ = s.hear("Yeah, go on then.")
    second, _ = s.hear("We've got a few contractors already.")
    assert first.startswith("So, um,")
    assert second == "Who looks after contractors there?"
