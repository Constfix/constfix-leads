"""HUMAN-D3 17 Dec: each call next to Ray's benchmark agent "Erica" (Hexcode): reply gap median / max / count over
3 s, the pitch movement within each sentence of Sarah's own TTS audio (p10-p90 F0 in semitones, autocorrelation on
8 kHz PCM, measured after the call), pace in words per second and ums per turn. Synthetic tones only."""
import inspect
import json

import pytest

from leadbot.voice import agent, liveliness, quality
from tests.test_humand_quality import Clock, _call, _metrics


def _tone(f0_from, f0_to, rate=24000, s=1.5):
    np = pytest.importorskip("numpy")
    n = int(rate * s)
    f0 = np.geomspace(f0_from, f0_to, n)
    ph = 2 * np.pi * np.cumsum(f0) / rate
    x = sum((0.5 / k) * np.sin(k * ph) for k in range(1, 8))
    return (np.clip(x, -1, 1) * 12000).astype("<i2").tobytes()


def test_a_flat_voice_and_a_lively_one():
    flat, lively = _tone(200, 202), _tone(160, 300)            # ~0 st vs ~11 st across the sentence
    spreads = liveliness.pitch_spreads([(24000, flat), (24000, lively)])
    assert len(spreads) == 2 and spreads[0] < 1.0 and 7.5 < spreads[1] < 10.5
    silence = bytes(24000)                                     # 0.5 s pause inside one TTS run: two sentences
    assert len(liveliness.pitch_spreads([(24000, flat + silence + lively)])) == 2
    assert liveliness.pitch_spreads([(8000, bytes(16000))]) == []          # silence: nothing voiced


def test_the_numbers_next_to_ericas():
    b = liveliness.benchmarks([0.9, 2.1, 1.8, 3.4], ["Hi, um, it's Sarah from ConstFix.", "Lovely, thank you."], 3.0)
    assert b == {"reply_gap_median_s": 1.95, "reply_gap_fastest_s": 0.9, "reply_gap_max_s": 3.4, "gaps_over_3s": 1,
                 "words_per_s": 3.0, "ums_per_turn": 0.5}
    line = quality.erica_line(b)
    assert line.startswith("vs Erica: reply gap median 1.95 s, fastest 0.9 s, max 3.4 s, over 3 s: 1 (Erica ~2")
    assert "pace 3.0 words/s (Erica 3-4)" in line and "ums 0.5 per turn" in line
    assert quality.erica_line({}) is None


def test_a_call_measures_sarahs_own_audio_after_the_call_and_drops_it(ctx):
    pytest.importorskip("numpy")
    tok, clk = _call(ctx), Clock()
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=lambda s, u: "Lovely. Who looks after your contractors?",
                         clock=clk, cfg={"tts_provider": "elevenlabs"})
    clk.at(0.3)
    b.media_started()
    b.first_words()
    for i in range(3):                                         # three flat sentences: a robotic voice
        b.tts_sentence()
        b.tts_audio_in(_tone(190, 192, rate=16000), 16000)
    clk.at(0.8)
    b.audio_started()
    clk.at(5.0)
    b.audio_stopped()
    b.caller_started()
    clk.at(6.0)
    b.caller_stopped()
    b.heard("Yes, that's fine.")
    clk.at(9.5)
    b.audio_started()                                          # a 3.5 s gap: over Erica's ~3 s
    clk.at(11.0)
    b.audio_stopped()
    b.closed()
    m = _metrics(ctx)
    assert m["pitch_st_median"] < 1.0 and m["pitch_sentences"] == 3
    assert m["reply_gap_max_s"] == 3.5 and m["gaps_over_3s"] == 1 and m["words_per_s"] > 0
    assert any(p.startswith("flat voice: pitch moves") for p in m["problems"])
    assert any("after more than 3 s of silence" in p for p in m["problems"])
    assert b.tts_segments == []                                # the audio copy is never kept
    assert "audio" not in json.dumps(m).lower().replace("first_audio", "").replace("audio start", "")


def test_the_audio_copy_is_capped_and_safe_on_a_bare_bridge(ctx):
    tok = _call(ctx)
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=lambda s, u: "x")
    chunk = bytes(8000 * 2)                                    # 1 s at 8 kHz
    for _ in range(liveliness.MAX_AUDIO_S + 20):
        b.tts_audio_in(chunk, 8000)
    assert sum(len(seg[1]) for seg in b.tts_segments) == liveliness.MAX_AUDIO_S * 8000 * 2
    bare = agent.TurnBridge.__new__(agent.TurnBridge)          # tests build bridges without __init__
    bare.tts_sentence()
    bare.tts_audio_in(b"\x00\x01", 8000)


def test_the_pipeline_copies_tts_audio_without_measuring_it_live():
    src = inspect.getsource(agent.build_pipeline)
    import re
    assert re.search(r"tts, (?:Watch\(\), )?Tap\(\),\n\s+(?:Playout\(\), )?transport\.output\(\)", src)   # after the voice (HUMAN-A's Watch may sit between)
    tap = src[src.index("class Tap"):src.index("class Bridge")]
    assert "bridge.tts_audio_in" in tap and "pitch" not in tap and "benchmarks" not in tap


def test_report_and_calls_show_the_erica_line(ctx):
    from leadbot import tg_lookups
    cid = _call(ctx)
    m = {"reply_gaps_s": [1.2, 2.2], "reply_gap_median_s": 1.7, "reply_gap_fastest_s": 1.2, "reply_gap_max_s": 2.2,
         "gaps_over_3s": 0, "pitch_st_median": 5.6, "pitch_sentences": 4, "words_per_s": 3.4, "ums_per_turn": 0.0}
    ctx.db.execute("UPDATE voice_calls SET metrics=?, state='done', outcome='talked' WHERE token=?",
                   (json.dumps(m), cid))
    rep = quality.report(ctx)
    assert "   vs Erica: reply gap median 1.7 s" in rep and "pitch 5.6 st in a sentence over 4 sentences" in rep
    text = tg_lookups.calls_text(ctx)
    assert "🎙 Last measured call #" in text and "(test) vs Erica: reply gap median 1.7 s" in text
    assert "7700" not in rep and "7700" not in text.split("Last calls:")[0]
