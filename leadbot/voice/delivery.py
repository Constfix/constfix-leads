"""SARAH-VOICE 18 Dec 2026 (Ray: "give her voice lessons, give her emotions"): how her sentence is DELIVERED, from the
turn's own feeling - on the locked voice (Grace, eleven_v4_turbo), with the v4 audio tags and punctuation only.

  feeling(social_mood, md_mood, heard, pitching) -> 'calm' | 'brisk' | 'clear' | 'empathy' | 'light' | 'enthusiasm'
      | None, from SARAH-MOOD's reading (mood.read: annoyed, rushed, busy, confused ...), HUMAN2's words (social.mood:
      annoyed, sad, stressed, joking, happy ...) and ACKS' reaction type (acks.heard_kind: 'trouble' = a problem of
      theirs). Order: their comfort first (annoyed > rushed > unsure > a problem > a joke), the pitch last.
  apply(tag, words, feel, first, state, pitch_line) -> (tag, words for the voice)
      calm        annoyed: '[calm]' on her first sentence, no '!' anywhere, never cheer / laugh / warmth-play
      brisk       rushed / busy / holding on: no tag, no '!'
      clear       confused / unsure: no tag, no '!' (plain and even)
      empathy     a problem of theirs ('the last lot never turned up', 'we've got a leak'): '[warmly]' on her
                  first sentence (HUMAN2's '[sympathetic]' for a stressed / sad caller stays first)
      light       a joke: HUMAN2's soft laugh once a call stays; nothing more (never a laugh track)
      enthusiasm  her pitch to a caller who isn't annoyed / rushed / unsure: '[cheerfully]' on the pitch sentence,
                  once a call (shared with HUMAN2's cheer: one bright line a call, never theatrical)
Subtle by rule: one tag a sentence, two a turn (naturalness.TAGS_PER_TURN), none next to a number / price / email,
never on Ray's fixed lines (they never pass here), and the transcript never sees a tag or a changed '!'.
limits voice.expressive: true | 'robot' (the default: robot calls AND Ray's own test phone, never a firm yet) |
false. Nothing here touches the AI disclosure, the AI answer, the persona gates or the close."""
from __future__ import annotations

import re

SWITCH = "expressive"
DEFAULT = "robot"
CALM = "[calm]"                                          # ElevenLabs' v4 vocabulary: calm / reassuring
EXTRA_TAGS = (CALM,)                                     # spoken only where the switch is on (VoicePolicy.allow)
FEELINGS = ("calm", "brisk", "clear", "empathy", "light", "enthusiasm")
_BANG = re.compile(r"!+")
_BRIGHT = ("[cheerfully]", "[laughs softly]", "[chuckles]", "[warmly]", "[relieved]")


def feeling(social_mood: str | None, md_mood: str | None, heard: str | None, pitching: bool = False) -> str | None:
    """The turn's delivery (see the module notes), or None: her plain, friendly voice."""
    if social_mood == "annoyed" or md_mood == "annoyed":
        return "calm"
    if social_mood == "rushed" or md_mood in ("rushed", "busy", "holding") or heard == "busy":
        return "brisk"
    if md_mood in ("confused", "hesitant"):
        return "clear"
    if social_mood in ("sad", "stressed") or heard == "trouble":
        return "empathy"
    if social_mood == "joking":
        return "light"
    if pitching and heard != "no":
        return "enthusiasm"
    return None


def voice_words(words: str, feel: str | None) -> str:
    """The sentence as the voice gets it: no '!' for a calm / brisk / clear delivery (an even tune)."""
    if feel in ("calm", "brisk", "clear") and "!" in words:
        return _BANG.sub(".", words).replace("?.", "?").replace("..", ".")
    return words


def apply(tag: str | None, words: str, feel: str | None, first: bool, state: dict,
          pitch_line: bool = False) -> tuple[str | None, str]:
    """(the tag, the words for the voice) for one of her model sentences. state: the call's tag memory
    (HUMAN2's social_state: 'laughed', 'cheered')."""
    if feel in ("calm", "brisk", "clear"):
        if tag in _BRIGHT:
            tag = None
        if feel == "calm" and first and tag is None:
            tag = CALM
    elif feel == "empathy":
        if first and tag is None:
            tag = "[warmly]"
    elif feel == "enthusiasm":
        if pitch_line and tag in (None, "[warmly]") and not state.get("cheered"):
            tag = "[cheerfully]"
    if tag == "[cheerfully]":
        state["cheered"] = True
    return tag, voice_words(words, feel)


def on(session) -> bool:
    """limits voice.expressive for this call (session._switch: true / 'robot' (+ Ray's test phone) / false)."""
    try:
        return bool(session._switch(SWITCH, DEFAULT))
    except Exception:                                    # noqa: BLE001 - no switch: off
        return False
