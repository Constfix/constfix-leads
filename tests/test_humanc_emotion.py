"""HUMAN-C 17 Dec - Ray 10:33 'our sarah should have emotions' (HUMAN-B: Eleven v4 Turbo + naturalness.EMOTION_TAGS).
The prompt says when a tag fits (SALES 2.36 / 2.37 / 2.40): rarely, at the start of a sentence, only the allowlist,
never on the AI line, prices, facts, emails, read-backs or a 'no'; laughs only after theirs; calm and capable, no
hype; feeling never pushes. check_reply never blocks a reply for a tag - every tag is removed from what it checks (the
session gives the allowlisted one back to the voice). Guilt / fear / urgency and comparisons are replaced."""
import re

import pytest

from leadbot.voice import script


def test_the_prompt_has_an_emotion_section_with_the_allowlist_and_the_limits():
    p = script.system_prompt("Oak Block Management Ltd", None, False)
    assert p.index("# How you sound") < p.index("Emotion (") < p.index("House rules")       # Ray's prompt first
    for tag in script.EMOTION_TAGS:
        assert tag in script.EMOTION
    assert set(script.EMOTION_TAGS) == {"[warmly]", "[cheerfully]", "[laughs softly]", "[chuckles]", "[sympathetic]",
                                        "[apologetically]", "[curious]", "[relieved]", "[thoughtful]"}
    for want in ("At most one tag a sentence and two a turn", "only straight after they joke or laugh",
                 "Never a tag on: saying you're an AI, a price", "No hype", "Match their energy downward",
                 "Feeling never pushes", "stop selling and close kindly", "never claim feelings or a life of your own",
                 "the only brackets are the emotion tags below"):
        assert want in p, want
    shown = re.findall(r"You: (\[[a-z ]+\])", script.EMOTION)
    assert len(shown) == 3 and set(shown) <= set(script.EMOTION_TAGS)


@pytest.mark.parametrize("raw,want", [
    ("[warmly] Oh, lovely. Which team looks after contractors?", "Oh, lovely. Which team looks after contractors?"),
    ("[whispers] Okay, go on then.", "Okay, go on then."),                     # outside the allowlist: removed
    ("[sighs] Okay then.", "Okay then."), ("[laughs softly] Fair enough.", "Fair enough."),
])
def test_a_tag_is_removed_never_a_reason_to_replace_the_reply(raw, want):
    assert script.check_reply(raw) == (want, None)


@pytest.mark.parametrize("raw,why", [
    ("You don't want that getting worse before the next cold snap.", "pressure"),
    ("Oh, I'm a bit disappointed.", "pressure"),
    ("[sympathetic] That's a shame you won't try us.", "pressure"),
    ("Unlike other contractors, we reply quickly.", "comparison"), ("Between us, we're cheaper.", "comparison"),
    ("Your current contractors are rubbish.", "comparison"),
])
def test_feeling_never_pushes_and_never_knocks_another_firm(raw, why):
    assert script.check_reply(raw) == (script.FALLBACK, why)


def test_no_hype():
    assert script.check_reply("That's amazing, I'm super excited!") == ("That's great, I'm pleased!", None)
    assert script.check_reply("Fantastic.") == ("Lovely.", None)


def test_fixed_lines_never_carry_a_tag():
    for t in script.APPROVED_TEXTS:
        assert "[" not in t.replace("[END]", ""), t
