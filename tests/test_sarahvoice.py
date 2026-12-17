"""SARAH-VOICE 18 Dec 2026: how Sarah's words are spoken by the voice (Grace on eleven_v4_turbo, locked).
Lesson 1: her pace and pauses, measured on her own TTS audio the way real people's were (liveliness.pace)."""
import pytest

from leadbot.voice import agent, liveliness, quality


def _speech(rate, plan):
    """plan: [('w', s) a voiced 'word', ('q', s) quiet] -> 16-bit PCM bytes."""
    np = pytest.importorskip("numpy")
    out = []
    for kind, s in plan:
        n = int(rate * s)
        if kind == "w":
            t = np.arange(n) / rate
            out.append((np.sin(2 * np.pi * 190 * t) * 9000).astype("<i2"))
        else:
            out.append(np.zeros(n, dtype="<i2"))
    return np.concatenate(out).tobytes()


def _sentence(words, gap=0.05, word_s=0.25):
    plan = []
    for i in range(words):
        plan.append(("w", word_s))
        if i < words - 1:
            plan.append(("q", gap))
    return plan


# ---------------------------------------------------------------- lesson 1: pace and pauses like real people's
def test_pace_counts_words_a_minute_and_the_pauses_inside_her_talk():
    # two 5-word sentences with a 0.3 s pause between them (one TTS run), quiet before and after
    run = [("q", 0.2)] + _sentence(5) + [("q", 0.3)] + _sentence(5) + [("q", 0.4)]
    p = liveliness.pace([(16000, _speech(16000, run))], 10)
    talk = 10 * 0.25 + 8 * 0.05 + 0.3                     # 3.2 s from her first sound to her last
    assert abs(p["pace_wpm"] - 60 * 10 / talk) <= 6      # ~188 words a minute
    assert p["pauses_per_100w"] == 10.0                  # one pause (the short gaps between words aren't pauses)
    assert 250 <= p["pause_ms_median"] <= 350


def test_a_long_silence_inside_a_run_is_not_counted_as_talk():
    run = _sentence(5) + [("q", 1.2)] + _sentence(5)
    p = liveliness.pace([(16000, _speech(16000, run))], 10)
    talk = 10 * 0.25 + 8 * 0.05                          # the 1.2 s gap is left out, as for the human numbers
    assert abs(p["pace_wpm"] - 60 * 10 / talk) <= 6
    assert p["pauses_per_100w"] == 0.0 and "pause_ms_median" not in p


def test_pace_needs_enough_to_measure():
    assert liveliness.pace([], 40) == {}
    assert liveliness.pace([(16000, _speech(16000, _sentence(2)))], 2) == {}
    assert liveliness.pace(None, 0) == {}


def test_the_benchmarks_carry_her_pace_and_the_report_shows_it_next_to_real_people():
    seg = (16000, _speech(16000, _sentence(6) + [("q", 0.3)] + _sentence(6)))
    b = liveliness.benchmarks([1.0], ["Lovely, thanks. [softly] Who looks after your contractors at the moment?"],
                              4.0, [seg])
    assert b["pace_wpm"] > 0 and b["pauses_per_100w"] > 0
    line = quality.erica_line(b)
    assert f"{b['pace_wpm']} words a minute" in line and "real people 183-206" in line


def test_pace_off_real_people_is_named_as_a_problem():
    probs = agent.quality_problems({"connect_to_media_ms": 50, "media_to_first_audio_ms": 900, "pace_wpm": 240,
                                    "pauses_per_100w": 0.5})
    assert any("240 words a minute vs real people 183-206" in p for p in probs)
    assert any("0.5 pauses per 100 words" in p for p in probs)
    ok = agent.quality_problems({"connect_to_media_ms": 50, "media_to_first_audio_ms": 900, "pace_wpm": 196,
                                 "pauses_per_100w": 5.5})
    assert not any("words a minute" in p or "pauses per 100" in p for p in ok)
