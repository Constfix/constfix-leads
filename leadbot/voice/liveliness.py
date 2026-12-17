"""How lively Sarah's own voice is (HUMAN-D3, 17 Dec): the pitch movement within each sentence of the TTS audio we
generated, measured after the call (never on the live loop), against Ray's benchmark agent "Erica" (Hexcode).

Pitch: 8 kHz PCM, 40 ms frames every 10 ms, plain autocorrelation (F0 70-400 Hz, voiced when the normalised peak is
at least 0.45), a 5-frame median to drop octave jumps; per sentence the p10-p90 spread of F0 in semitones (12*log2).
Erica moves about 5-8 st within a sentence; a flat voice moves about 2-3 st. Pace is words per second of Sarah's
speech; ums are counted per Sarah turn. Only numbers come out of here: never audio, never words.
"""
from __future__ import annotations

import re

RATE = 8000
FRAME, HOP = 320, 80                                     # 40 ms frames, 10 ms hop at 8 kHz
LAG_MIN, LAG_MAX = RATE // 400, RATE // 70               # F0 400 Hz .. 70 Hz
VOICED_R = 0.45
MIN_VOICED = 12                                          # frames (~0.12 s) for a sentence to count
SILENCE_SPLIT_S = 0.3                                    # a pause this long inside one TTS run = a new sentence
MAX_AUDIO_S = 150                                        # kept per call (a call is capped at 5 minutes)
FLAT_ST = 4.0

ERICA = {"reply_gap_median_s": 2.0, "reply_gap_fastest_s": 0.9, "reply_gap_max_s": 3.0, "pitch_st": (5, 8),
         "wps": (3.0, 4.0)}

UMS = re.compile(r"(?i)\b(?:u+m+|u+h+|e+r+m+|e+r+)\b")


def _np():
    try:
        import numpy as np
        return np
    except ImportError:                                  # the leadbot container may not have numpy: no pitch then
        return None


def to_8k(pcm: bytes, rate: int):
    """16-bit mono PCM at `rate` -> float samples at 8 kHz (linear interpolation; F0 is far below 4 kHz)."""
    np = _np()
    x = np.frombuffer(bytes(pcm[: len(pcm) // 2 * 2]), dtype="<i2").astype(np.float32) / 32768.0
    if not rate or rate == RATE or not len(x):
        return x
    n = int(len(x) * RATE / rate)
    return np.interp(np.arange(n) * (rate / RATE), np.arange(len(x)), x).astype(np.float32)


def _split_on_silence(x):
    """A TTS run -> sentences, cut at pauses of SILENCE_SPLIT_S or more."""
    np = _np()
    if len(x) < FRAME:
        return []
    hop = HOP
    n = 1 + (len(x) - FRAME) // hop
    idx = np.arange(FRAME)[None, :] + hop * np.arange(n)[:, None]
    rms = np.sqrt((x[idx] ** 2).mean(axis=1))
    loud = rms > max(0.01, 0.15 * float(np.percentile(rms, 90)))
    out, start, quiet = [], None, 0
    need = int(SILENCE_SPLIT_S * RATE / hop)
    for i, on in enumerate(loud):
        if on:
            if start is None:
                start = i
            quiet = 0
        elif start is not None:
            quiet += 1
            if quiet >= need:
                out.append(x[start * hop:(i - quiet + 1) * hop + FRAME])
                start, quiet = None, 0
    if start is not None:
        out.append(x[start * hop:])
    return out


def f0_track(x):
    """Voiced-frame F0 values (Hz) of one sentence at 8 kHz."""
    np = _np()
    if len(x) < FRAME:
        return np.zeros(0)
    n = 1 + (len(x) - FRAME) // HOP
    idx = np.arange(FRAME)[None, :] + HOP * np.arange(n)[:, None]
    fr = x[idx]
    fr = fr - fr.mean(axis=1, keepdims=True)
    rms = np.sqrt((fr ** 2).mean(axis=1))
    loud = rms > max(0.005, 0.2 * float(np.percentile(rms, 90)))
    fr = fr * np.hanning(FRAME)[None, :]
    spec = np.fft.rfft(fr, n=2 * FRAME, axis=1)
    ac = np.fft.irfft(np.abs(spec) ** 2, axis=1)[:, : LAG_MAX + 2]
    r0 = ac[:, 0] + 1e-12
    seg = ac[:, LAG_MIN:LAG_MAX + 1]
    k = seg.argmax(axis=1)
    peak = seg[np.arange(n), k] / r0
    lag = (k + LAG_MIN).astype(np.float64)
    a, b, c = (ac[np.arange(n), np.clip(lag.astype(int) + d, 0, LAG_MAX + 1)] for d in (-1, 0, 1))
    den = a - 2 * b + c
    lag = lag + np.where(np.abs(den) > 1e-12, 0.5 * (a - c) / np.where(den == 0, 1, den), 0.0)   # parabolic peak
    f0 = np.where(loud & (peak >= VOICED_R), RATE / np.maximum(lag, 1.0), np.nan)
    v = f0[~np.isnan(f0)]
    if len(v) >= 5:                                      # 5-frame running median over the voiced frames
        pad = np.pad(v, 2, mode="edge")
        v = np.median(np.stack([pad[i:i + len(v)] for i in range(5)]), axis=0)
    return v


def sentence_spread_st(x) -> float | None:
    np = _np()
    v = f0_track(x)
    if len(v) < MIN_VOICED:
        return None
    st = 12 * np.log2(v / np.median(v))
    st = st[np.abs(st) <= 12]                            # an octave off the sentence's median: a tracking error
    if len(st) < MIN_VOICED:
        return None
    return float(np.percentile(st, 90) - np.percentile(st, 10))


def pitch_spreads(segments) -> list[float]:
    """[(rate, pcm bytes), ...] (one per TTS run) -> the p10-p90 semitone spread of each sentence found."""
    if _np() is None:
        return []
    out = []
    for rate, pcm in segments or []:
        if not pcm:
            continue
        for snt in _split_on_silence(to_8k(pcm, rate)):
            s = sentence_spread_st(snt)
            if s is not None:
                out.append(round(s, 1))
    return out


def benchmarks(reply_gaps, ai_texts: list[str], sarah_talk_s: float | None, segments=None) -> dict:
    """The call's numbers next to Erica's: reply gap median / fastest / max and the count over 3 s, the pitch spread
    per sentence (median, and how many sentences), words per second, ums per turn. None where not measured."""
    gaps = sorted(g for g in (reply_gaps or []) if isinstance(g, (int, float)))
    out: dict = {}
    if gaps:
        mid = len(gaps) // 2
        med = gaps[mid] if len(gaps) % 2 else (gaps[mid - 1] + gaps[mid]) / 2
        out.update({"reply_gap_median_s": round(med, 2), "reply_gap_fastest_s": round(gaps[0], 2),
                    "reply_gap_max_s": round(gaps[-1], 2), "gaps_over_3s": sum(1 for g in gaps if g > 3.0)})
    try:
        spreads = pitch_spreads(segments)
    except Exception:                                    # noqa: BLE001 - a measurement never breaks a call
        spreads = []
    if spreads:
        s = sorted(spreads)
        mid = len(s) // 2
        out.update({"pitch_st_median": round(s[mid] if len(s) % 2 else (s[mid - 1] + s[mid]) / 2, 1),
                    "pitch_sentences": len(s)})
    words = sum(len(re.findall(r"[A-Za-z0-9']+", t or "")) for t in ai_texts)
    if words and sarah_talk_s and sarah_talk_s > 0.5:
        out["words_per_s"] = round(words / sarah_talk_s, 1)
    if ai_texts:
        out["ums_per_turn"] = round(sum(len(UMS.findall(t or "")) for t in ai_texts) / len(ai_texts), 2)
    return out
