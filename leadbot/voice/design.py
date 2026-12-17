"""VOICE-DESIGN 17 Dec (Ray 12:34: 'use all the $11 plan features that make us more human'): a bespoke 'Sarah' voice.

/designvoices (Ray only, at most once per 30 min): ElevenLabs Voice Design makes ONE preview for each of the three
prompts below (RESEARCH-3, leadbot/voice/sales_style.md 3.2 on wip/research3) speaking the same preview text; each is
phone-simulated (phone_sim: 8 kHz, 300-3400 Hz, mu-law) and sent to Ray as 'Design A/B/C'. Nothing is saved.
/voice design-A confirm (or B / C): only then the chosen preview is saved as an ElevenLabs voice ('Sarah - ConstFix', one
of Creator's custom voice slots); its voice_id goes in kv voice.designed_id and becomes Sarah's ONE voice (VOICE-LOCK,
kv voice.locked; Ray 17 Dec 12:52: never switched), kv voice.reresolve is set so the agent checks it by speaking.
Without 'confirm' Ray is told it changes Sarah's voice for good and nothing is saved.
The API key is read from Ray's saved keys (secrets.env) and never logged or printed.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import time
from pathlib import Path

log = logging.getLogger(__name__)

API = "https://api.elevenlabs.io"
KV_PREVIEWS = "voice.design_previews"      # json {letter: {gid, model, at, simulated}}
KV_LAST = "voice.design_last_at"           # epoch seconds of the last /designvoices run
KV_DESIGNED = "voice.designed_id"          # the saved designed voice's voice_id (a record: the lock decides)
KV_RERESOLVE = "voice.reresolve"           # epoch seconds: the voice agent re-runs its spoken check
EVERY_S = 30 * 60
PREVIEW_MAX_AGE_S = 24 * 3600              # an unsaved preview's generated_voice_id is not kept for ever
MODELS = ("eleven_ttv_v4", "eleven_ttv_v3")  # v4 matches the v4 TTS model; v3 if v4 design is refused
SEED = 1712
GUIDANCE = 6.0
VOICE_NAME = "Sarah - ConstFix"

# RESEARCH-3 (sales_style.md 3.2, ElevenLabs voice design guide): no FX words like 'phone' - they bake the effect in
PROMPTS = {
    "A": ("Native English, British (South East England, neutral London). Female, late 20s to early 30s. Studio "
          "quality. Persona: friendly office coordinator. Emotion: warm, relaxed, upbeat. A clear, mid-pitched, "
          "slightly bright voice with a natural smile in it; conversational pace that speeds up a touch when chatty "
          "and slows on details; easy, unforced delivery with natural rises on questions."),
    "B": ("Native English, British (Home Counties, soft Received Pronunciation). Female, early 30s. Studio quality. "
          "Persona: capable operations manager. Emotion: calm, friendly, confident. Smooth mid-low timbre with crisp "
          "consonants; steady, unhurried pace with short natural pauses between ideas; sounds like someone who is "
          "good at her job and enjoys a chat."),
    "C": ("Native English, British (Greater London, light Estuary). Female, mid 20s to early 30s. Good quality. "
          "Persona: chatty receptionist who knows everyone. Emotion: cheerful, relaxed, genuine. Light, bright timbre "
          "with lively intonation; quick, flowing pace with the odd relaxed \"so\" or \"yeah\" lead-in; laughs easily "
          "but never sounds rushed."),
}
LABELS = {"A": "warm office all-rounder", "B": "calm and switched-on", "C": "chatty, light Estuary"}
PREVIEW_TEXT = ("Hi, it's Sarah from ConstFix, have you got two minutes? Oh brilliant, thanks. So, um, we're a London "
                "repairs and maintenance firm, and we'd love to get on your approved contractor list. How does that "
                "usually work on your side? Ah, fair enough. Would it help if the team sent over our insurance and "
                "CHAS certificate?")


def api_key(ctx) -> str:
    """Ray's ElevenLabs key: secrets.env (saved in Settings / the Mini App), else the environment. Never logged."""
    try:
        from ..config import secrets_path
        from ..settings_page import read_secrets
        v = read_secrets(secrets_path(ctx.settings.data_dir)).get("ELEVENLABS_API_KEY", "")
        if v:
            return v
    except Exception:                                    # noqa: BLE001
        pass
    return os.environ.get("ELEVENLABS_API_KEY", "")


def _why(r) -> str:
    try:
        d = r.json().get("detail")
        if isinstance(d, dict):
            return str(d.get("status") or d.get("code") or "")[:60]
        return str(d or "")[:60]
    except Exception:                                    # noqa: BLE001
        return ""


def _kv_json(db, key: str) -> dict:
    try:
        d = json.loads(db.kv_get(key) or "{}")
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def _client(client):
    if client is not None:
        return client, False
    import httpx
    return httpx.Client(timeout=90.0), True


MAX_REQUESTS = 6                           # design requests per /designvoices run (3 prompts + a few format/model retries)


def _design_one(c, key: str, letter: str, budget: list | None = None, seen: dict | None = None
                ) -> tuple[dict | None, str]:
    """(preview, why not): the first preview for one prompt, as 16 kHz PCM if ElevenLabs allows it. `seen` carries
    what earlier prompts learned (PCM refused, a model refused) so the next prompt doesn't spend requests on it."""
    last = ""
    budget = budget if budget is not None else [MAX_REQUESTS]
    seen = seen if seen is not None else {}
    for model in MODELS:
        if model in seen.get("bad_models", ()):
            continue
        for fmt in ((None,) if seen.get("no_pcm") else ("pcm_16000", None)):
            if budget[0] <= 0:
                return None, last or "request cap reached"
            budget[0] -= 1
            params = {"output_format": fmt} if fmt else {}
            r = c.post(f"{API}/v1/text-to-voice/design", params=params, headers={"xi-api-key": key},
                       json={"voice_description": PROMPTS[letter], "model_id": model, "text": PREVIEW_TEXT,
                             "loudness": 0.5, "seed": SEED, "guidance_scale": GUIDANCE})
            if r.status_code == 200:
                prev = (r.json().get("previews") or [None])[0]
                if not prev or not prev.get("generated_voice_id") or not prev.get("audio_base_64"):
                    return None, "no preview returned"
                return {"gid": prev["generated_voice_id"], "model": model, "fmt": fmt or "",
                        "media": str(prev.get("media_type") or ""), "audio": prev["audio_base_64"]}, ""
            last = f"{model}{' ' + fmt if fmt else ''}: HTTP {r.status_code} {_why(r)}".strip()
            if r.status_code in (401, 402, 403, 429):     # the key / plan / rate: another format won't help
                return None, last
            if r.status_code == 422 and fmt:              # the format refused: try the default (mp3)
                seen["no_pcm"] = True
                continue
            seen.setdefault("bad_models", set()).add(model)
            break                                         # this model refused: the next model
    return None, last


def design_previews(ctx, notifier, client=None, now=time.time) -> str:
    """Ray's /designvoices: one phone-simulated preview per prompt, sent as audio. Returns the reply text."""
    db = ctx.db
    t = int(now())
    last = int(db.kv_get(KV_LAST) or 0)
    if t - last < EVERY_S:
        return f"🎙 Voice designs were made {max(1, (t - last) // 60)} min ago - once every 30 min. Listen to those first."
    key = api_key(ctx)
    if not key:
        return "🎙 No ElevenLabs key saved (Mini App → Settings → AI calls)."
    db.kv_set(KV_LAST, str(t))                            # the cap holds even if a design fails half-way
    from .phone_sim import phone_wav
    out_dir = Path(ctx.settings.data_dir) / "voice-cache" / "design"
    out_dir.mkdir(parents=True, exist_ok=True)
    c, own = _client(client)
    kept, lines, budget, seen = {}, [], [MAX_REQUESTS], {}
    try:
        for letter in ("A", "B", "C"):
            try:
                prev, why = _design_one(c, key, letter, budget, seen)
            except Exception as e:                       # noqa: BLE001 - never the key
                prev, why = None, type(e).__name__
            if prev is None:
                log.warning("voice design %s failed: %s", letter, why)
                lines.append(f"Design {letter}: not made ({why})")
                continue
            raw = base64.b64decode(prev["audio"])
            simulated = prev["fmt"] == "pcm_16000" and "mp" not in prev["media"].lower()
            if simulated:
                path, data = out_dir / f"Sarah design {letter} (phone).wav", phone_wav(raw, 16000)
            else:                                        # mp3 only: sent as is, said so
                path, data = out_dir / f"Sarah design {letter}.mp3", raw
            path.write_bytes(data)
            caption = (f"Design {letter}: {LABELS[letter]}" + (" - as heard on a phone line" if simulated else
                                                                " - full quality, not phone-simulated")
                       + f". To make it Sarah's voice for good: /voice design-{letter} confirm")
            sent = notifier.send_audio(str(path), caption) if hasattr(notifier, "send_audio") else False
            kept[letter] = {"gid": prev["gid"], "model": prev["model"], "at": t, "simulated": simulated}
            lines.append(f"Design {letter}: {'sent' if sent else 'made, but sending failed'}")
    finally:
        if own:
            c.close()
    if kept:
        old = _kv_json(db, KV_PREVIEWS)
        old.update(kept)
        db.kv_set(KV_PREVIEWS, json.dumps(old))
    try:
        db.log_event("voice_design", data={"made": sorted(kept), "failed": [x for x in "ABC" if x not in kept]})
    except Exception:                                    # noqa: BLE001
        pass
    head = "🎙 Sarah voice designs (one preview each, same script). Nothing is saved until you choose."
    return head + "\n" + "\n".join(lines) + ("\nThese are only to listen to. To make one Sarah's voice for good: "
                                             "/voice design-A confirm (or B / C)."
                                             if kept else "")


def save_design(ctx, letter: str, client=None, now=time.time, confirm: bool = False) -> str:
    """Ray's /voice design-X confirm: save that preview as an ElevenLabs voice and make it Sarah's ONE voice
    (VOICE-LOCK, kv voice.locked). Without 'confirm' he is told it changes her voice for good; nothing is saved."""
    from .voicelock import confirm_needed, set_lock
    db = ctx.db
    words = (letter or "").strip().split()
    letter = (words[0] if words else "").upper()
    confirm = confirm or any(w.lower() == "confirm" for w in words[1:])
    if letter not in PROMPTS:
        return "🎙 Use /voice design-A confirm, /voice design-B confirm or /voice design-C confirm."
    prevs = _kv_json(db, KV_PREVIEWS)
    p = prevs.get(letter)
    if not p or int(now()) - int(p.get("at") or 0) > PREVIEW_MAX_AGE_S:
        return f"🎙 No recent Design {letter} preview - send /designvoices first."
    if not confirm:
        return confirm_needed(f"Design {letter}", f"/voice design-{letter}")
    key = api_key(ctx)
    if not key:
        return "🎙 No ElevenLabs key saved (Mini App → Settings → AI calls)."
    others = [v["gid"] for k, v in prevs.items() if k != letter and isinstance(v, dict) and v.get("gid")]
    c, own = _client(client)
    try:
        r = c.post(f"{API}/v1/text-to-voice", headers={"xi-api-key": key},
                   json={"voice_name": VOICE_NAME, "voice_description": PROMPTS[letter], "generated_voice_id": p["gid"],
                         "labels": {"accent": "british", "use": "phone agent", "design": letter},
                         "played_not_selected_voice_ids": others or None})
        ok = r.status_code == 200 and bool((r.json() or {}).get("voice_id"))
        why = "" if ok else f"HTTP {r.status_code} {_why(r)}".strip()
        vid = r.json().get("voice_id") if ok else None
    except Exception as e:                               # noqa: BLE001 - never the key
        ok, why, vid = False, type(e).__name__, None
    finally:
        if own:
            c.close()
    try:
        db.log_event("voice_design_saved", data={"design": letter, "ok": ok, "why": why[:80]})
    except Exception:                                    # noqa: BLE001
        pass
    if not ok:
        log.warning("saving voice design %s failed: %s", letter, why)
        return f"🎙 Couldn't save Design {letter} ({why}). Nothing changed."
    db.kv_set(KV_DESIGNED, str(vid))
    set_lock(ctx, str(vid), f"Sarah (Design {letter})", f"Ray (/voice design-{letter} confirm)", now)
    db.kv_set(KV_RERESOLVE, str(int(now())))
    return (f"🎙 Design {letter} saved as '{VOICE_NAME}' and is now Sarah's voice, for good - she never switches to "
            "another voice. It's checked by speaking within a minute; if ElevenLabs won't speak it, calls pause (no "
            "other voice) and you're told. Make a test call to hear it.")
