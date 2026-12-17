"""What a voice sounds like down a UK phone line, for listening tests (VOICE-DESIGN 17 Dec; VOICE-SAMPLES can share it).

phone_wav(pcm16, rate) -> WAV bytes: mono 16-bit PCM at `rate` -> low-pass + 8 kHz -> 300-3400 Hz band-pass (the
narrowband telephone channel) -> G.711 mu-law encode / decode round trip (what Telnyx / a BT line does) -> 8 kHz WAV.
Pure Python (no numpy / audioop / ffmpeg in the bot image), fast enough for a few seconds of speech.
"""
from __future__ import annotations

import io
import math
import struct
import wave

PHONE_RATE = 8000
BAND = (300.0, 3400.0)


def _biquad(xs: list[float], b0: float, b1: float, b2: float, a1: float, a2: float) -> list[float]:
    out, x1, x2, y1, y2 = [], 0.0, 0.0, 0.0, 0.0
    for x in xs:
        y = b0 * x + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        x2, x1, y2, y1 = x1, x, y1, y
        out.append(y)
    return out


def _coef(kind: str, fs: float, f0: float, q: float = 0.7071) -> tuple[float, float, float, float, float]:
    """RBJ cookbook low-pass / high-pass, normalised (a0 = 1)."""
    w = 2 * math.pi * f0 / fs
    alpha, c = math.sin(w) / (2 * q), math.cos(w)
    if kind == "lp":
        b0, b1, b2 = (1 - c) / 2, 1 - c, (1 - c) / 2
    else:
        b0, b1, b2 = (1 + c) / 2, -(1 + c), (1 + c) / 2
    a0, a1, a2 = 1 + alpha, -2 * c, 1 - alpha
    return b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0


def _filter(xs: list[float], kind: str, fs: float, f0: float, order: int = 2) -> list[float]:
    for _ in range(order):                               # cascaded 2nd-order sections: 12 dB/octave each
        xs = _biquad(xs, *_coef(kind, fs, f0))
    return xs


def resample(xs: list[float], rate: int, to: int = PHONE_RATE) -> list[float]:
    """Anti-aliased (low-pass at 0.45 x the new rate) linear-interpolation resample."""
    if rate == to or not xs:
        return list(xs)
    if to < rate:
        xs = _filter(xs, "lp", rate, 0.45 * to, order=3)
    n = int(len(xs) * to / rate)
    step, last = rate / to, len(xs) - 1
    out = []
    for i in range(n):
        p = i * step
        j = int(p)
        f = p - j
        out.append(xs[j] if j >= last else xs[j] * (1 - f) + xs[j + 1] * f)
    return out


_BIAS, _CLIP = 0x84, 32635


def _ulaw_enc(s: int) -> int:
    sign = 0x80 if s < 0 else 0
    s = min(abs(s), _CLIP) + _BIAS
    exp = 7
    mask = 0x4000
    while exp > 0 and not (s & mask):
        exp -= 1
        mask >>= 1
    mant = (s >> (exp + 3)) & 0x0F
    return ~(sign | (exp << 4) | mant) & 0xFF


def _ulaw_dec(u: int) -> int:
    u = ~u & 0xFF
    sign, exp, mant = u & 0x80, (u >> 4) & 0x07, u & 0x0F
    s = ((mant << 3) + _BIAS) << exp
    s -= _BIAS
    return -s if sign else s


def ulaw_roundtrip(xs: list[float]) -> list[int]:
    return [_ulaw_dec(_ulaw_enc(int(max(-32768, min(32767, round(x)))))) for x in xs]


def phone(pcm16: bytes, rate: int) -> list[int]:
    """Mono 16-bit little-endian PCM at `rate` -> 8 kHz telephone-band samples after a mu-law round trip."""
    n = len(pcm16) // 2
    xs = [float(v) for v in struct.unpack(f"<{n}h", pcm16[: n * 2])]
    xs = resample(xs, rate, PHONE_RATE)
    xs = _filter(xs, "hp", PHONE_RATE, BAND[0])
    xs = _filter(xs, "lp", PHONE_RATE, BAND[1])
    return ulaw_roundtrip(xs)


def wav_bytes(samples: list[int], rate: int = PHONE_RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack(f"<{len(samples)}h", *[max(-32768, min(32767, s)) for s in samples]))
    return buf.getvalue()


def phone_wav(pcm16: bytes, rate: int) -> bytes:
    """WAV (8 kHz, 16-bit, mono) of `pcm16` as heard down a phone line."""
    return wav_bytes(phone(pcm16, rate))
