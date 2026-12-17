"""PHONE-AUDIO 17 Dec: Grace's voice settings compared as a caller hears them.

    python -m leadbot.voice.phonecheck --report [--max-credits 2500]

Six of Sarah's real lines (script.py's approved wording, in the spoken form the calls use) are rendered in Sarah's
voice through each preset - Eleven v4 Turbo on Text to Dialogue (stability, similarity: the only settings it reads)
and the Flash standby (stability, similarity_boost, style, speed, speaker boost) - through agent._eleven_fetch (the
call clips' own helper: PCM 16 kHz; a refused v4 render is reported, never swapped for Flash). Each render is kept on
disk (<data>/voice-cache/phonecheck), so a second run costs nothing. Every render goes through the phone line
(samples.phone_line: 300-3400 Hz, 8 kHz, G.711) and is measured: BS.1770 loudness (LUFS) as made and on the line,
active speech level, peak, clipping, sibilance, and the gain the level matching would use. The callers' own line
level (voice_calls.metrics caller_dbfs_p95) is printed for comparison. Credits used are printed and logged in spend.
Never prints a key. Every line is diag-safe (letters, digits, space and _|.:'- only, 80 characters at most).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
from pathlib import Path

log = logging.getLogger("leadbot.voice.phonecheck")

FLASH, V4 = "eleven_flash_v2_5", "eleven_v4_turbo"
CREDITS_PER_CHAR = {"eleven_v4_turbo": 0.5, "eleven_flash_v2_5": 0.5, "eleven_v4": 1.0}   # ElevenLabs API pricing
# Sarah's lines (script.py / Ray's prompt): opening, gas, AI disclosure, recording, price, the email ask
PRICE_LINE = ("It depends on the job, to be honest. The team quotes properly once they know what's needed, and every "
              "job comes with an itemised invoice.")
EMAIL_LINE = "Oh, lovely. What's the best email address for your supplier form?"


def lines() -> list[str]:
    from . import script as S
    from .naturalness import speak_text, strip_tags
    raw = [S.OPENING_BRIEFED, S.GAS_LINE, S.AI_DISCLOSURE, S.RECORDING_NO, PRICE_LINE, EMAIL_LINE]
    return [speak_text(strip_tags(t)) for t in raw]


def presets(cfg: dict) -> list[tuple[str, str, dict]]:
    """(name, model, settings): what calls use now on each model, then a few candidates."""
    from .agent import ttd_extra, ttd_voice_settings
    from .naturalness import elevenlabs_voice_settings
    vs = elevenlabs_voice_settings(cfg)
    v4_now = {**ttd_voice_settings(vs), **ttd_extra(cfg)}
    return [("v4-now", V4, v4_now),
            ("v4-steady", V4, {**v4_now, "stability": 0.55}),
            ("v4-closer", V4, {**v4_now, "similarity": 0.9}),
            ("flash-now", FLASH, dict(vs)),
            ("flash-phone", FLASH, {**vs, "stability": 0.5, "similarity_boost": 0.8, "style": 0.0, "speed": 0.95}),
            ("flash-noboost", FLASH, {**vs, "use_speaker_boost": False})]


def voice_id(ctx, cfg: dict) -> str:
    """Sarah's voice as calls use it: kv voice.locked (VOICE-LOCK), else the resolved pick, else limits."""
    from .naturalness import elevenlabs_voice_id, settings
    for k in ("voice.locked", "voice.elevenlabs_resolved"):
        try:
            raw = ctx.db.kv_get(k)
        except Exception:                                # noqa: BLE001
            raw = None
        if not raw:
            continue
        try:
            d = json.loads(raw)
        except ValueError:
            d = raw
        v = (d.get("voice_id") or d.get("voice") or d.get("id")) if isinstance(d, dict) else d
        if isinstance(v, str) and v.strip():
            return elevenlabs_voice_id(v.strip())
    return elevenlabs_voice_id(str(settings(cfg)["elevenlabs_voice"]))


def _cache(ctx) -> Path:
    base = getattr(getattr(ctx, "settings", None), "data_dir", None) or os.environ.get("LEADBOT_DATA_DIR", "/data")
    p = Path(base) / "voice-cache" / "phonecheck"
    p.mkdir(parents=True, exist_ok=True)
    return p


def render_all(ctx, cfg: dict, key: str, fetch_for=None, max_credits: float = 2500.0, folder: Path | None = None):
    """{preset: (pcm or None, why)}, chars rendered now, credits now. Cached renders cost nothing."""
    if fetch_for is None:
        from .agent import _eleven_fetch
        def fetch_for(v, m, s, k):
            return _eleven_fetch(v, m, s, k, fallback=False)
    folder = folder or _cache(ctx)
    vid = voice_id(ctx, cfg)
    texts = lines()
    out, chars, credits = {}, 0, 0.0
    for name, model, vs in presets(cfg):
        pcm, why = b"", None
        fetch = None
        for t in texts:
            h = hashlib.sha1(json.dumps([vid, model, vs, t], sort_keys=True).encode()).hexdigest()[:16]
            f = folder / f"{h}.pcm"
            if f.is_file() and f.stat().st_size:
                part = f.read_bytes()
            else:
                cost = len(t) * CREDITS_PER_CHAR.get(model, 1.0)
                if credits + cost > max_credits:
                    why = "skipped: credit cap for this run"
                    break
                try:
                    fetch = fetch or fetch_for(vid, model, vs, key)
                    part = fetch(t)
                except Exception as e:                   # noqa: BLE001 - ElevenRefused: status + code, never the key
                    from .agent import _clip_why
                    why = f"refused {_clip_why(e)}"
                    break
                chars += len(t)
                credits += cost
                tmp = f.with_suffix(".tmp")
                tmp.write_bytes(part)
                tmp.replace(f)
            pcm += part + b"\x00\x00" * 4800             # 0.3 s between lines
        out[name] = (pcm if why is None else None, why)
    return out, chars, round(credits), vid


def _callers(ctx, n: int = 30) -> tuple[float | None, int]:
    try:
        rows = ctx.db.all("SELECT metrics FROM voice_calls WHERE metrics IS NOT NULL ORDER BY id DESC LIMIT ?", (n,))
    except Exception:                                    # noqa: BLE001
        return None, 0
    vals = []
    for r in rows:
        try:
            v = (json.loads(r["metrics"]) or {}).get("caller_dbfs_p95")
        except (TypeError, ValueError):
            continue
        if isinstance(v, (int, float)) and v > -90:
            vals.append(float(v))
    vals.sort()
    return (vals[len(vals) // 2] if vals else None), len(vals)


_SAFE = re.compile(r"[^A-Za-z0-9 _|.:'-]")


def safe(line: str) -> str:
    return _SAFE.sub(" ", line)[:80].rstrip() or "-"


def _n(v, w: int = 6) -> str:
    return f"{v:.1f}".rjust(w) if isinstance(v, (int, float)) else "n/a".rjust(w)


def report(ctx, key: str | None = None, fetch_for=None, max_credits: float = 2500.0, folder: Path | None = None,
           cfg: dict | None = None) -> str:
    from .calls import cfg as voice_cfg
    from .naturalness import tts_choice
    from .phoneaudio import measure, prior
    from .phoneaudio import settings as lvl_settings
    cfg = voice_cfg(ctx) if cfg is None else cfg
    if key is None:
        ch = tts_choice(cfg)
        key = os.environ.get(ch["key_env"] or "", "") if ch["provider"] == "elevenlabs" else ""
    out = ["phonecheck: Sarah's voice as a caller hears it",
           "path: ElevenLabs pcm_16000 | Pipecat 16k | Asterisk slin16 | trunk alaw ulaw 8k",
           "one resample 16k to 8k in Asterisk then G.711: none doubled"]
    if not key:
        out.append("no ElevenLabs key saved: nothing rendered")
        return "\n".join(safe(x) for x in out)
    res, chars, credits, vid = render_all(ctx, cfg, key, fetch_for, max_credits, folder)
    lv = lvl_settings(cfg)
    out.append(f"voice {vid[:20]} | 6 lines | new chars {chars} | credits used {credits}")
    out.append(f"level target {lv['target']:.1f} dBFS active | max {lv['max_db']:.0f} dB | ceiling "
               f"{lv['ceiling']:.1f}")
    out.append("preset        | LUFS   line   | active line   | peak  clip  | hiss   line")
    rows = {}
    for name, (pcm, why) in res.items():
        if pcm is None:
            out.append(f"{name:<13} | {why}")
            continue
        m = measure(pcm)
        rows[name] = m
        out.append(f"{name:<13} |{_n(m['lufs'])} {_n(m['lufs_phone'])} |{_n(m['active'])}{_n(m['active_phone'])} |"
                   f"{_n(m['peak'], 5)} {m['clip_pct_phone']:.2f} |{_n(m['sib'])} {_n(m['sib_phone'])}")
    for name, m in rows.items():
        if m["active"] is not None:
            g = max(-lv["max_db"], min(lv["max_db"], lv["target"] - m["active"]))
            out.append(f"{name:<13} level match: {'up' if g >= 0 else 'down'} {abs(g):.1f} dB | "
                       f"{m['secs']:.1f} s for the 6 lines")
    if rows:
        quiet = min(rows, key=lambda k: rows[k]["sib_phone"])
        out.append(f"least hiss on the line: {quiet}")
    med, n = _callers(ctx)
    out.append(f"callers loud frames p95 median {_n(med, 0).strip()} dBFS over {n} calls" if n else
               "callers: no measured calls yet")
    pr = prior(ctx, "grace", V4)
    if pr is not None:
        out.append(f"live calls: Grace v4 raw speech level {pr:.1f} dBFS")
    try:                                                 # spend: units = characters (as voice.samples does)
        if chars:
            ctx.db.execute("INSERT INTO spend(provider, units, cost_usd, note) VALUES (?, ?, ?, ?)",
                           ("elevenlabs", chars, 0.0, "phonecheck renders"))
        ctx.db.log_event("voice_phonecheck", data={"chars": chars, "credits": credits,
                                                    "presets": {k: (v[1] or "ok") for k, v in res.items()}})
    except Exception:                                    # noqa: BLE001 - an older database: the report stands
        log.debug("phonecheck: spend not logged")
    return "\n".join(safe(x) for x in out)


def main(argv: list[str] | None = None) -> int:          # pragma: no cover - CLI
    ap = argparse.ArgumentParser(description="Grace's voice presets as heard on the phone line")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--max-credits", type=int, default=2500)
    a = ap.parse_args(argv)
    from ..context import build_context
    print(report(build_context(), max_credits=float(a.max_credits)))
    return 0


if __name__ == "__main__":                               # pragma: no cover
    raise SystemExit(main())
