"""VOICE-SAMPLES 17 Dec 2026 (Ray can't hear a voice option until a test call): /voices sends Ray, and only Ray, a
short phone-line sample of Sarah in each voice + model his ElevenLabs key can use; /voice <name> picks one.

- The words: two lines (her opening and a typical reply), the same spoken form the calls use (naturalness.speak_text).
- The voices (Ray on ElevenLabs Creator since 12:33: library voices work through the API; RESEARCH-3's A/B set): Grace
  (her added copy first) on Flash and on Eleven v4 Turbo, then Lucy, Georgia K, Amelia and Alice on Flash, then any of
  Ray's own designed voices (kv voice.custom_voices, {name: voice id}) on Flash - at most 8 variants x 2 lines. A
  variant ElevenLabs refuses is listed with its reason, never retried.
- The sound: what a caller hears - 300-3400 Hz band, 8 kHz, a mu-law round trip (the phone network's codec), sent as a
  small 8 kHz WAV with a caption like 'Grace · Flash · phone'.
- Speech through agent._eleven_fetch (the call clips' own helper: the same voice settings and PCM 16 kHz), so a sample
  sounds like the call would. Characters count against Ray's plan: logged in spend (units = characters) and events.
- Once per 10 minutes. Files only under <data>/voice-cache/samples, deleted straight after sending. Never the key.
- /voice grace|lucy|georgia|amelia|alice|lily|<custom name> [flash|v4]: kv voice.elevenlabs_voice_override (+ model
  override) which calls.cfg() reads (a custom name becomes its voice id there), and kv voice.reresolve so the voice
  check runs again (the next start-up at the latest)."""
from __future__ import annotations

import io
import logging
import math
import os
import struct
import threading
import time
import wave
from pathlib import Path

log = logging.getLogger("leadbot.voice.samples")

LINES = ("Hi, it's Sarah from ConstFix, have you got two minutes?",
         "Oh nice, okay. Um, so basically, we'd love to get on your approved contractor list. How does that work "
         "on your side?")
FLASH, V4 = "eleven_flash_v2_5", "eleven_v4_turbo"
# (voice name, model label, model id): Grace on both, the A/B set on Flash (RESEARCH-3, coordinator 17 Dec)
LINEUP = (("grace", "Flash", FLASH), ("grace", "v4", V4), ("lucy", "Flash", FLASH), ("georgia", "Flash", FLASH),
          ("amelia", "Flash", FLASH), ("alice", "Flash", FLASH))
TITLES = {"georgia": "Georgia K"}
MAX_VARIANTS = 8
KV_CUSTOM = "voice.custom_voices"                        # {name: voice id} - VOICE-DESIGN's 'design-a' ... (extensible)
EVERY_S = 600
KV_AT = "voice.samples_at"
KV_VOICE = "voice.elevenlabs_voice_override"
KV_MODEL = "voice.elevenlabs_model_override"
KV_RERESOLVE = "voice.reresolve"
RATE_IN, RATE_OUT = 16000, 8000


# ---------------------------------------------------------------- the phone line (pure Python, no numpy needed)
def _biquad(x: list[float], b0, b1, b2, a1, a2) -> list[float]:
    y, x1, x2, y1, y2 = [], 0.0, 0.0, 0.0, 0.0
    for s in x:
        o = b0 * s + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        x2, x1, y2, y1 = x1, s, y1, o
        y.append(o)
    return y


def _coeffs(kind: str, f0: float, rate: int, q: float = 0.7071) -> tuple:
    """RBJ cookbook high-pass / low-pass, normalised (b0, b1, b2, a1, a2)."""
    w = 2 * math.pi * f0 / rate
    cw, alpha = math.cos(w), math.sin(w) / (2 * q)
    if kind == "hp":
        b0, b1, b2 = (1 + cw) / 2, -(1 + cw), (1 + cw) / 2
    else:
        b0, b1, b2 = (1 - cw) / 2, 1 - cw, (1 - cw) / 2
    a0, a1, a2 = 1 + alpha, -2 * cw, 1 - alpha
    return b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0


_BIAS, _CLIP = 0x84, 32635


def ulaw_encode(sample: int) -> int:
    """G.711 mu-law: one 16-bit sample -> one byte."""
    sign = 0x80 if sample < 0 else 0
    s = min(_CLIP, -sample if sample < 0 else sample) + _BIAS
    exp, mask = 7, 0x4000
    while exp > 0 and not s & mask:
        exp, mask = exp - 1, mask >> 1
    mant = (s >> (exp + 3)) & 0x0F
    return ~(sign | (exp << 4) | mant) & 0xFF


def ulaw_decode(byte: int) -> int:
    b = ~byte & 0xFF
    sign, exp, mant = b & 0x80, (b >> 4) & 0x07, b & 0x0F
    s = (((mant << 3) + _BIAS) << exp) - _BIAS
    return -s if sign else s


def phone_line(pcm16k: bytes) -> bytes:
    """16 kHz mono PCM16 -> what a caller hears: 300-3400 Hz, 8 kHz, through the mu-law codec and back (PCM16)."""
    n = len(pcm16k) // 2
    if not n:
        return b""
    x = [float(v) for v in struct.unpack(f"<{n}h", pcm16k[:n * 2])]
    x = _biquad(x, *_coeffs("hp", 300.0, RATE_IN))
    for _ in range(2):                                   # 4th-order low-pass: no aliasing at 8 kHz
        x = _biquad(x, *_coeffs("lp", 3400.0, RATE_IN))
    out = []
    for v in x[::2]:                                     # 16 kHz -> 8 kHz
        s = int(max(-32768, min(32767, round(v))))
        out.append(ulaw_decode(ulaw_encode(s)))
    return struct.pack(f"<{len(out)}h", *out)


def wav8k(pcm8k: bytes) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE_OUT)
        w.writeframes(pcm8k)
    return buf.getvalue()


# ---------------------------------------------------------------- the variants
def _kv(ctx, key: str):
    try:
        return ctx.db.kv_get(key) if ctx is not None else None
    except Exception:                                    # noqa: BLE001 - no database (tools / tests)
        return None


def custom_voices(ctx) -> dict:
    """Ray's own voices ({name: voice id}, kv voice.custom_voices: VOICE-DESIGN's design-a ...); {} if none / bad."""
    import json
    import re
    try:
        d = json.loads(_kv(ctx, KV_CUSTOM) or "{}")
    except ValueError:
        return {}
    if not isinstance(d, dict):
        return {}
    return {str(k).lower(): str(v) for k, v in d.items()
            if re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,30}", str(k).lower()) and re.fullmatch(r"[A-Za-z0-9]{8,40}", str(v))}


def all_voices(ctx) -> dict:
    """Every name /voice accepts: the built-in British voices plus Ray's custom ones (custom names can't shadow)."""
    from .naturalness import ELEVENLABS_VOICES
    return {**custom_voices(ctx), **ELEVENLABS_VOICES}


def _title(name: str) -> str:
    return TITLES.get(name, name.replace("-", " ").title() if not name.startswith("design") else name.title())


def variants(ctx=None) -> list[tuple[str, str, str, str]]:
    """[(label, voice id, model id, file stem)]: LINEUP (Grace's added copy first), then custom voices on Flash -
    at most MAX_VARIANTS."""
    from .naturalness import ELEVENLABS_VOICES
    added = _kv(ctx, "voice.elevenlabs_added_id")
    out = []
    for name, mlabel, mid in LINEUP:
        vid = (added or ELEVENLABS_VOICES[name]) if name == "grace" else ELEVENLABS_VOICES[name]
        out.append((f"{_title(name)} · {mlabel} · phone", vid, mid, f"sarah-{name}-{mlabel.lower()}-phone"))
    for name, vid in custom_voices(ctx).items():
        if name not in ELEVENLABS_VOICES:
            out.append((f"{_title(name)} · Flash · phone", vid, FLASH, f"sarah-{name}-flash-phone"))
    return out[:MAX_VARIANTS]


def _cache_dir(ctx) -> Path:
    base = getattr(getattr(ctx, "settings", None), "data_dir", None) or os.environ.get("LEADBOT_DATA_DIR", "/data")
    p = Path(base) / "voice-cache" / "samples"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _spoken_lines() -> list[str]:
    from .naturalness import speak_text, strip_tags
    return [speak_text(strip_tags(t)) for t in LINES]


def make_samples(ctx, key: str, fetch_for=None, send=None) -> dict:
    """Synthesise, phone-simulate and send every variant; {'sent': [...], 'refused': {label: why}, 'chars': n}.
    fetch_for(voice, model, vs, key) -> fetch(text) -> PCM16 16 kHz (agent._eleven_fetch); send(path, caption)."""
    from .calls import cfg as voice_cfg
    from .naturalness import elevenlabs_voice_settings
    if fetch_for is None:
        from .agent import _eleven_fetch as fetch_for
    send = send or ctx.notifier.send_file
    vs = elevenlabs_voice_settings(voice_cfg(ctx))
    lines = _spoken_lines()
    gap = b"\x00\x00" * (RATE_IN * 6 // 10)                # 0.6 s between the two lines
    sent, refused, chars = [], {}, 0
    folder = _cache_dir(ctx)
    for label, vid, model, stem in variants(ctx):
        try:
            fetch = fetch_for(vid, model, vs, key)
            pcm = b""
            for i, t in enumerate(lines):
                pcm += (gap if i else b"") + fetch(t)
                chars += len(t)
        except Exception as e:                           # noqa: BLE001 - ElevenRefused names status + code only
            from .agent import _clip_why
            refused[label] = _clip_why(e)
            continue
        path = folder / f"{stem}.wav"
        try:
            path.write_bytes(wav8k(phone_line(pcm)))
            if send(str(path), label):
                sent.append(label)
            else:
                refused[label] = "Telegram didn't take the file"
        finally:
            try:
                path.unlink()
            except OSError:
                pass
    try:
        ctx.db.execute("INSERT INTO spend(provider, units, cost_usd, note) VALUES (?, ?, ?, ?)",
                       ("elevenlabs", chars, 0.0, f"voice samples for Ray ({len(sent)} sent)"))
    except Exception:                                    # noqa: BLE001 - an older database: the event still says it
        pass
    ctx.db.log_event("voice_samples", data={"sent": sent, "refused": refused, "chars": chars})
    return {"sent": sent, "refused": refused, "chars": chars}


def summary(res: dict) -> str:
    lines = [f"🎧 Sarah's voice samples: {len(res['sent'])} sent (as a caller hears her on the phone)."]
    for label, why in res["refused"].items():
        lines.append(f"• {label}: ElevenLabs said no ({why})")
    lines.append("Pick one with /voice and its name: /voice grace, /voice lucy, /voice georgia, /voice amelia or "
                 "/voice alice. Add v4 for the expressive model, e.g. /voice grace v4.")
    return "\n".join(lines)


def voices_command(ctx, key_env: str = "ELEVENLABS_API_KEY", now=time.time, start=None, **kw) -> str:
    """/voices: at once a line back; the samples follow from a thread (a few seconds each)."""
    key = str(os.environ.get(key_env) or "").strip()
    if not key:
        return "There's no ElevenLabs key saved yet (Settings > AI calls), so there's nothing to play."
    last = ctx.db.kv_get(KV_AT)
    try:
        wait = EVERY_S - (now() - float(last)) if last else 0
    except ValueError:
        wait = 0
    if wait > 0:
        return f"Samples were sent a few minutes ago. Try again in {max(1, round(wait / 60))} min."
    ctx.db.kv_set(KV_AT, str(now()))

    def run():
        try:
            res = make_samples(ctx, key, **kw)
            ctx.notifier.send(summary(res))
        except Exception as e:                           # noqa: BLE001 - never the key
            log.warning("voice samples failed: %s", type(e).__name__)
            ctx.notifier.send(f"Voice samples failed ({type(e).__name__}). Nothing was changed.")
    (start or (lambda fn: threading.Thread(target=fn, name="voice-samples", daemon=True).start()))(run)
    n = len(variants(ctx))
    return f"Making {n} short samples of Sarah (2 lines each, as heard on a phone). They'll arrive in about a minute."


def voice_command(ctx, arg: str) -> str:
    """/voice grace [flash|v4]: Ray's pick, read by calls.cfg(); the voice check runs again."""
    voices = all_voices(ctx)
    parts = (arg or "").lower().split()
    if parts and parts[0] == "georgia-k":
        parts[0] = "georgia"
    if not parts or parts[0] not in voices:
        names = ", ".join(sorted(voices))
        cur = ctx.db.kv_get(KV_VOICE) or "the default (Grace)"
        return f"Send it like: /voice grace (or {names}); add v4 for the expressive model. Now: {cur}."
    name = parts[0]
    model = None
    if len(parts) > 1:
        model = {"v4": "eleven_v4_turbo", "flash": "eleven_flash_v2_5"}.get(parts[1])
        if model is None:
            return "The model is flash or v4, e.g. /voice grace v4."
    ctx.db.kv_set(KV_VOICE, name)
    ctx.db.kv_set(KV_MODEL, model or "")
    ctx.db.kv_set(KV_RERESOLVE, "1")
    ctx.db.log_event("voice_pick", data={"voice": name, "model": model or "default"})
    return (f"✅ Sarah's voice set to {_title(name)}" + (f" on {'v4' if 'v4' in (model or '') else 'Flash'}"
            if model else "") + ". If ElevenLabs won't speak it on a call she falls back to Alice, then Lily, "
            "never silence. It applies after the voice check runs again (at the latest when Sarah next restarts).")


def apply_override(ctx, c: dict) -> dict:
    """calls.cfg(): Ray's /voice pick over limits (kv), when set."""
    try:
        v = ctx.db.kv_get(KV_VOICE)
        m = ctx.db.kv_get(KV_MODEL)
    except Exception:                                    # noqa: BLE001 - no database (tests / tools)
        return c
    if v:
        c["elevenlabs_voice"] = custom_voices(ctx).get(v, v)   # a custom name -> its id (naturalness knows the rest)
    if m:
        c["elevenlabs_model"] = m
    return c

