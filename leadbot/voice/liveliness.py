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
_TAGS = re.compile(r"\[[a-z ]{2,30}\]", re.IGNORECASE)          # v4 tags ([laughs softly]) are not words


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


# ---------------------------------------------------------------- SARAH-VOICE 18 Dec: her pace next to real people's
# Real people (AIxBlock home_service_inbound, 1,500 of the 11,407 calls, ordinary words only - no redacted names or
# numbers): ~194 words a minute (middle half 183-206) counted inside stretches with no gap of 0.7 s or more; about 5
# pauses of 0.15-0.7 s per 100 words, median 0.19 s; after a full stop the pause is longer (median 0.30 s). Her pace
# is measured the same way on the TTS audio she sent (after the call, never on the live loop).
HUMAN_PACE = {"wpm": 194, "wpm_mid": (183, 206), "pauses_per_100w": 5.0, "pause_ms_median": 194, "stop_pause_ms": 300}
PACE_FRAME, PACE_HOP = 160, 80                           # 20 ms frames every 10 ms at 8 kHz
PAUSE_MIN_S, RUN_GAP_S = 0.15, 0.7                       # a pause inside her talk; a gap that ends a stretch


def _loud_runs(x) -> list[tuple[float, float]]:
    """(start s, end s) of the loud stretches of one TTS run at 8 kHz."""
    np = _np()
    if len(x) < PACE_FRAME:
        return []
    n = 1 + (len(x) - PACE_FRAME) // PACE_HOP
    idx = np.arange(PACE_FRAME)[None, :] + PACE_HOP * np.arange(n)[:, None]
    rms = np.sqrt((x[idx] ** 2).mean(axis=1))
    loud = rms > max(0.005, 0.1 * float(np.percentile(rms, 90)))
    runs, start = [], None
    for i, on in enumerate(loud):
        if on and start is None:
            start = i
        elif not on and start is not None:
            runs.append((start * PACE_HOP / RATE, ((i - 1) * PACE_HOP + PACE_FRAME) / RATE))
            start = None
    if start is not None:
        runs.append((start * PACE_HOP / RATE, ((n - 1) * PACE_HOP + PACE_FRAME) / RATE))
    return runs


def _ms_median(xs) -> int:
    p = sorted(xs)
    mid = len(p) // 2
    return round(1000 * (p[mid] if len(p) % 2 else (p[mid - 1] + p[mid]) / 2))


def sentence_gaps(segments, marks) -> dict:
    """SARAH-VOICE lesson 5: every sentence is its own TTS run, so the pause BETWEEN her sentences was never inside a
    run (lesson 1's pauses are within a sentence). For two runs of the same reply (marks equal): the quiet at the end
    of the first + the quiet at the start of the next - the least silence the phone plays between them."""
    if _np() is None or not segments or not marks:
        return {}
    edges = []                                           # (lead s, trail s) per run, None for a silent run
    for i, seg in enumerate(segments):
        rate, pcm = seg[0], seg[1]
        x = to_8k(pcm, rate) if pcm else None
        runs = _loud_runs(x) if x is not None and len(x) else []
        edges.append((runs[0][0], len(x) / RATE - runs[-1][1]) if runs else None)
    gaps = []
    for i in range(min(len(edges), len(marks)) - 1):
        a, b = edges[i], edges[i + 1]
        if a and b and marks[i] is not None and marks[i] == marks[i + 1]:
            gaps.append(min(3.0, max(0.0, a[1]) + max(0.0, b[0])))
    if not gaps:
        return {}
    p = sorted(gaps)
    return {"sentence_gap_ms_median": _ms_median(gaps), "sentence_gap_ms_p75": round(1000 * p[int(len(p) * 0.75)]),
            "sentence_gaps": len(gaps)}


def pace(segments, words: int, marks=None) -> dict:
    """[(rate, pcm), ...] of her TTS runs + how many words she said -> {'pace_wpm', 'pauses_per_100w',
    'pause_ms_median', 'pause_ms_p75'} the way the human numbers were counted (HUMAN_PACE), + the pause between her
    sentences (sentence_gaps, with marks); {} when too little."""
    if _np() is None or not words:
        return {}
    talk, pauses = 0.0, []
    for seg in segments or []:
        rate, pcm = seg[0], seg[1]
        if not pcm:
            continue
        runs = _loud_runs(to_8k(pcm, rate))
        if not runs:
            continue
        talk += runs[-1][1] - runs[0][0]
        for (_a, end), (start, _b) in zip(runs, runs[1:]):
            gap = start - end
            if gap >= RUN_GAP_S:
                talk -= gap                              # a long silence is not talk (as for the human numbers)
            elif gap >= PAUSE_MIN_S:
                pauses.append(gap)
    if words < 5 or talk < 1.0:
        return {}
    out = {"pace_wpm": round(60 * words / talk), "pauses_per_100w": round(100 * len(pauses) / words, 1),
           **sentence_gaps(segments, marks)}
    if pauses:
        p = sorted(pauses)
        mid = len(p) // 2
        out["pause_ms_median"] = round(1000 * (p[mid] if len(p) % 2 else (p[mid - 1] + p[mid]) / 2))
        out["pause_ms_p75"] = round(1000 * p[min(len(p) - 1, int(len(p) * 0.75))])
    return out


def by_delivery(segments, labels: dict | None, words: dict | None) -> dict:
    """SARAH-VOICE: per delivery label (the v4 tag that opened the TTS run - 'calm', 'warmly', 'cheerfully' ... -
    or 'plain'), how much her pitch moves within a sentence (median p10-p90 semitones, as pitch_spreads) and her pace
    (words a minute, the words the voice reported over the run's talk time): {label: {'sentences', 'pitch_st',
    'wpm'}}. Only runs whose words the voice reported count; {} when none (Flash / Piper report no tags: 'plain')."""
    if _np() is None or not segments or not words:
        return {}
    acc: dict = {}
    for i, seg in enumerate(segments):
        n = (words or {}).get(i) or 0
        rate, pcm = seg[0], seg[1]
        if not n or not pcm:
            continue
        x = to_8k(pcm, rate)
        runs = _loud_runs(x)
        if not runs:
            continue
        talk = runs[-1][1] - runs[0][0] - sum(b[0] - a[1] for a, b in zip(runs, runs[1:]) if b[0] - a[1] >= RUN_GAP_S)
        a = acc.setdefault((labels or {}).get(i) or "plain", {"n": 0, "words": 0, "talk": 0.0, "st": []})
        a["n"] += 1
        a["words"] += n
        a["talk"] += max(0.0, talk)
        a["st"] += [sp for sp in (sentence_spread_st(snt) for snt in _split_on_silence(x)) if sp is not None]
    out = {}
    for k, a in acc.items():
        st = sorted(a["st"])
        mid = len(st) // 2
        out[k] = {"sentences": a["n"],
                  "pitch_st": round(st[mid] if len(st) % 2 else (st[mid - 1] + st[mid]) / 2, 1) if st else None,
                  "wpm": round(60 * a["words"] / a["talk"]) if a["talk"] >= 0.5 else None}
    return out


EDGE_S = 0.3                                             # the stretch of voice either side of a pause


def _edge_f0(x, a: float, b: float):
    """Median F0 (Hz) of x[a s : b s], or None when too little of it is voiced."""
    np = _np()
    seg = x[max(0, int(a * RATE)):max(0, int(b * RATE))]
    v = f0_track(seg)
    return float(np.median(v)) if len(v) >= 5 else None


def pitch_resets(segments, marks) -> dict:
    """SARAH-VOICE lesson 7: how far her pitch jumps at each pause of a reply - the median F0 of the 0.3 s after the
    pause over the 0.3 s before it, in semitones. When every sentence is its own utterance, the tune starts afresh
    after each one (an upward jump, the 'reading' sound); a voice that flows across a turn carries on lower.
      reset_st_median / resets: every pause of 0.15-2 s inside a reply (inside a TTS run, or between two runs of the
        same reply); join_reset_st_median / joins: only between two runs of one reply (a sentence a run: the joins).
    {} when nothing is measurable."""
    if _np() is None or not segments:
        return {}
    xs, stretches = [], []
    for seg in segments:
        rate, pcm = seg[0], seg[1]
        x = to_8k(pcm, rate) if pcm else None
        xs.append(x)
        stretches.append(_loud_runs(x) if x is not None and len(x) else [])
    inside, joins = [], []
    for i, (x, runs) in enumerate(zip(xs, stretches)):
        for (a0, a1), (b0, b1) in zip(runs, runs[1:]):
            if PAUSE_MIN_S <= b0 - a1 < 2.0:
                f, g = _edge_f0(x, max(a0, a1 - EDGE_S), a1), _edge_f0(x, b0, min(b1, b0 + EDGE_S))
                if f and g:
                    inside.append(12 * float(_np().log2(g / f)))
        if i + 1 < len(xs) and marks and i + 1 < len(marks) and marks[i] is not None and marks[i] == marks[i + 1] \
                and runs and stretches[i + 1]:
            (a0, a1), (b0, b1) = runs[-1], stretches[i + 1][0]
            f = _edge_f0(x, max(a0, a1 - EDGE_S), a1)
            g = _edge_f0(xs[i + 1], b0, min(b1, b0 + EDGE_S))
            if f and g:
                joins.append(12 * float(_np().log2(g / f)))
    allr = inside + joins
    if not allr:
        return {}

    def med(v):
        v = sorted(v)
        m = len(v) // 2
        return round(float(v[m] if len(v) % 2 else (v[m - 1] + v[m]) / 2), 1)
    out = {"reset_st_median": med(allr), "resets": len(allr)}
    if joins:
        out.update({"join_reset_st_median": med(joins), "joins": len(joins)})
    return out


def pace_gaps(m: dict) -> list[str]:
    """Where her pace is off real people's, in a few words ('speaks 231 words a minute vs people 183-206')."""
    out = []
    w = m.get("pace_wpm")
    lo, hi = HUMAN_PACE["wpm_mid"]
    if isinstance(w, (int, float)) and not (lo - 15 <= w <= hi + 15):
        out.append(f"speaks {w:g} words a minute vs real people {lo}-{hi}")
    pp = m.get("pauses_per_100w")
    if isinstance(pp, (int, float)) and (pp < HUMAN_PACE["pauses_per_100w"] / 2.5 or
                                         pp > HUMAN_PACE["pauses_per_100w"] * 2.5):
        out.append(f"{pp:g} pauses per 100 words vs real people ~{HUMAN_PACE['pauses_per_100w']:g}")
    sg = m.get("sentence_gap_ms_median")
    if isinstance(sg, (int, float)) and (sg > 2 * HUMAN_PACE["stop_pause_ms"] + 100 or sg < 80):
        out.append(f"{sg:g} ms between her sentences vs real people ~{HUMAN_PACE['stop_pause_ms']} ms")
    return out


def benchmarks(reply_gaps, ai_texts: list[str], sarah_talk_s: float | None, segments=None, marks=None) -> dict:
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
    try:                                                 # SARAH-VOICE: her pace counted like real people's
        out.update(pace(segments, sum(len(re.findall(r"[A-Za-z0-9']+", _TAGS.sub(" ", t or ""))) for t in ai_texts),
                        marks))
    except Exception:                                    # noqa: BLE001 - a measurement never breaks a call
        pass
    if ai_texts:
        out["ums_per_turn"] = round(sum(len(UMS.findall(t or "")) for t in ai_texts) / len(ai_texts), 2)
    return out
