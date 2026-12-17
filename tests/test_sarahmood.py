"""SARAH-MOOD 18 Dec 2026: Sarah reads the caller's mood from their words and the length of their turns, and fits her
length, pace and warmth to it the way a person does (leadbot/voice/mood.py). No extra model call, no new spend.
limits voice.mood: true | robot (default: robot calls only) | false. Fake data only: no network, no phone."""
import pytest

from leadbot.voice import calls, consent, mood, script
from leadbot.voice import session as session_mod
from leadbot.voice.session import CallSession

_N = iter(range(10 ** 6))


def _session(ctx, replies, token="rb-mood", seen=None):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES (?, 'Oak Block Management Ltd', 'ok', 0, 'landline', 1, 'x', "
                        "datetime('now'))", (f"+44207946{next(_N):04d}",))
    call_id = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                            "(?, ?, 'sip', 0, 'dialing', datetime('now'))", (cid, f"{token}-{cid}"))
    replies = list(replies)

    def llm(system, user):
        if seen is not None:
            seen.append((system, user))
        return replies.pop(0) if replies else "Sorry, what was that?"
    return CallSession(ctx, call_id, llm=llm)


def _started(ctx, replies, token="rb-mood", seen=None):
    s = _session(ctx, replies, token, seen)
    s.opening()
    s._say("them", "Yes, go on.")                         # they said now's fine (no time checks in the way)
    s._say("ai", "Lovely, thanks. Is it alright if I tell you a bit about us?")
    return s


def _limit(monkeypatch, key, value):
    """Set one limits voice.<key> for the test (the live file keeps its own)."""
    real = session_mod._vlimit
    monkeypatch.setattr(session_mod, "_vlimit", lambda ctx, k, default: value if k == key else real(ctx, k, default))


# ---------------------------------------------------------------- lesson 1: her length follows theirs (curt / chatty)
LONG_PITCH = ("Brilliant, thanks. Um, we do repairs and maintenance across London, things like leaks, damp and doors. "
              "Who looks after your contractors at the moment?")                      # 24 words, robot call #273


@pytest.mark.parametrize("callers, want", [
    (["Yeah."], "curt"), (["Okay."], "curt"), (["Go on."], "curt"), (["Yes, go on.", "Mm, okay."], "curt"),
    (["Block management."], "curt"),
    (["Who's this?"], None), (["Hello?"], None), (["Sorry?"], None), (["Bye."], None),       # other code has those
    (["We use a couple of firms but they're slow, so we've had a rough few months with leaks.", "Yeah."], None),
    (["Oh, we've had a nightmare with the last lot, honestly, nobody turned up to a leak in Camden for a week."],
     "chatty"),
    (["Right, so you want onto our list, but you haven't said what you do. What trades does ConstFix cover?"], None),
    (["Yes, we do use outside contractors for most of the repairs."], None),
])
def test_curt_and_chatty_are_read_from_their_turn_lengths(callers, want):
    assert mood.read(callers).mood == want


def test_a_curt_answer_gets_a_short_turn_back_with_its_question(ctx):
    s = _started(ctx, [LONG_PITCH])
    said, end = s.hear("Yeah.")
    assert not end and said.rstrip().endswith("?")
    assert len(said.split()) <= 16, said                  # was 22: humans after a 1-2 word answer, p75 14
    assert "Who looks after your contractors" in said


def test_the_model_is_told_to_match_a_curt_or_a_chatty_caller(ctx):
    seen = []
    s = _started(ctx, ["Got it. Who sorts your contractors?", "Oh, that sounds a pain. Who sorts new firms?"],
                 seen=seen)
    s.hear("Yeah.")
    assert "answering in a word or two" in seen[-1][1]
    s.hear("Oh, we've had a nightmare with the last lot, honestly, nobody turned up to a leak in Camden for a week.")
    assert "touch warmer" in seen[-1][1] and "No extra length" in seen[-1][1]
    assert "answering in a word or two" not in seen[-1][1]


def test_mood_is_robot_calls_only_by_default_and_can_be_switched(ctx, monkeypatch):
    s = _started(ctx, [LONG_PITCH], token="tok-real")     # a real call: as before until Ray says
    said, _ = s.hear("Yeah.")
    assert len(said.split()) > 18
    _limit(monkeypatch, "mood", True)
    s = _started(ctx, [LONG_PITCH], token="tok-real")
    said, _ = s.hear("Yeah.")
    assert len(said.split()) <= 18
    _limit(monkeypatch, "mood", False)
    s = _started(ctx, [LONG_PITCH])
    said, _ = s.hear("Yeah.")
    assert len(said.split()) > 18


def test_a_direct_question_still_gets_a_whole_answer(ctx):
    answer = ("We cover all of London, plus Hertfordshire and Essex, for leaks, damp and doors. Who looks after your "
              "contractors?")
    s = _started(ctx, [answer])
    said, _ = s.hear("Which areas?")
    assert said == answer


def test_the_mood_notes_never_push_and_never_touch_the_ai_answer(ctx):
    for n in mood.NOTE.values():
        assert not any(w in n.lower() for w in ("hurry", "urgent", "push", "flatter", "person", "human"))
    s = _started(ctx, [LONG_PITCH])
    said, _ = s.hear("Okay. Am I talking to a real person?")
    assert script.AI_TRUTH in said or "AI" in said
