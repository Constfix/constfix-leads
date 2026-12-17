"""LEAD 18 Dec: a spelled word is never cut as a list (robot #354, #399 lost the T of ConstFix)."""
from leadbot.voice import script


def test_a_spelling_is_never_cut():
    for said in ("ConstFix, that's C, O, N, S, T, F, I, X.", "That's C-O-N-S-T-F-I-X, ConstFix.",
                 "It's sales at ConstFix: C, O, N, S, T, F, I, X, dot co dot uk."):
        assert script.short_list(said) == said
        assert "T" in script.short_list(said).replace("That's", "").replace("It's", "")


def test_a_real_list_is_still_cut():
    said = "We do leaks, damp, roofs, doors, locks, glazing, plastering, that sort of thing."
    assert script.short_list(said) != said
