"""VOICE-LOCK 17 Dec 2026 - Ray 12:52 UK: "voice should never be switched - we aim at the best voice and keep improving
it and making it better for us". Sarah speaks in ONE voice, kept in kv voice.locked = {voice_id, name, since, by}.

- Seeded once, automatically: Grace (her added copy's id when there is one) the first time she passes the spoken check
  (agent.resolve_chain). No other voice is ever seeded automatically.
- Changed only by Ray: /voice <name> confirm or /voice design-X confirm (without 'confirm' he is told it changes
  Sarah's voice for good and nothing changes).
- The resolver tries ONLY the locked voice: v4 Turbo over Text to Dialogue, then Flash in the same voice - never Alice,
  Lily or Piper instead.
- The locked voice can't speak on any model -> kv voice.unavailable: no call starts (calls.gate and agent.dial_queued
  say "Sarah's voice unavailable"), Ray is told at most once an hour, the voice is checked again every 10 minutes and
  calls resume by themselves once it speaks.
- Mid-call: v4 -> Flash in the same voice; Flash failing too ends the call (metrics voice_failed_midcall).
- Credits: the only cheaper voice is Flash in the SAME voice (kv voice.credits_saver = '1', for the credits guard).
Pure kv helpers (no Pipecat): calls, samples, design and the agent all read them."""
from __future__ import annotations

import json
import logging
import re
import time

log = logging.getLogger("leadbot.voice.voicelock")

KV_LOCKED = "voice.locked"                               # json {voice_id, name, since, by}
KV_UNAVAILABLE = "voice.unavailable"                     # json {name, why, since, at} while the voice can't speak
KV_ALERTED = "voice.unavailable_alerted_at"              # epoch s of the last note to Ray (once an hour at most)
KV_CREDITS_SAVER = "voice.credits_saver"                 # '1': Flash in the same voice (never another voice)
UNAVAILABLE_WHY = "Sarah's voice unavailable"
ALERT_EVERY_S = 3600
RECHECK_S = 600
CHANGES_FOR_GOOD = "this changes Sarah's voice for good"
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{5,60}")


def _db(x):
    db = getattr(x, "db", x)
    return db if db is not None and hasattr(db, "kv_get") else None


def _get(x, key: str):
    db = _db(x)
    try:
        return db.kv_get(key) if db is not None else None
    except Exception:                                    # noqa: BLE001 - no database (tools / tests)
        return None


def _set(x, key: str, value: str) -> None:
    db = _db(x)
    try:
        if db is not None:
            db.kv_set(key, value)
    except Exception:                                    # noqa: BLE001
        log.warning("could not save %s", key)


def _event(x, name: str, data: dict) -> None:
    db = _db(x)
    try:
        if db is not None:
            db.log_event(name, None, "voice", data)
    except Exception:                                    # noqa: BLE001
        pass


def _json(raw):
    try:
        d = json.loads(raw) if raw else None
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def get_lock(x) -> dict | None:
    """Sarah's one voice ({voice_id, name, since, by}) or None before the first spoken check seeded it."""
    d = _json(_get(x, KV_LOCKED))
    if not d or not _ID.fullmatch(str(d.get("voice_id") or "")):
        return None
    return d


def set_lock(x, voice_id: str, name: str, by: str, now=time.time) -> dict:
    """Make voice_id Sarah's voice for good (Ray's confirm, or Grace's first spoken check)."""
    if not _ID.fullmatch(str(voice_id or "")):
        raise ValueError("not an ElevenLabs voice id")
    old = get_lock(x)
    d = {"voice_id": str(voice_id), "name": str(name)[:60], "since": int(now()), "by": str(by)[:80]}
    _set(x, KV_LOCKED, json.dumps(d))
    _event(x, "voice_locked", {"name": d["name"], "by": d["by"], "was": (old or {}).get("name")})
    log.info("Sarah's voice locked: %s (by %s)%s", d["name"], d["by"], f", was {old['name']}" if old else "")
    return d


def unavailable(x) -> dict | None:
    return _json(_get(x, KV_UNAVAILABLE))


def mark_unavailable(x, name: str, why: str, now=time.time) -> dict:
    old = unavailable(x) or {}
    d = {"name": str(name)[:60], "why": str(why)[:300], "since": int(old.get("since") or now()), "at": int(now())}
    _set(x, KV_UNAVAILABLE, json.dumps(d))
    if not old:
        _event(x, "voice_unavailable", {"name": d["name"], "why": d["why"][:160]})
    return d


def clear_unavailable(x) -> bool:
    """The voice spoke again: calls may start. True when it had been unavailable."""
    old = unavailable(x)
    if not old:
        return False
    _set(x, KV_UNAVAILABLE, "")
    _event(x, "voice_available", {"name": old.get("name"), "down_s": int(time.time()) - int(old.get("since") or 0)})
    log.info("Sarah's voice %s speaks again: calls resume", old.get("name"))
    return True


def gate_why(x) -> str | None:
    """calls.gate / the dialler: why no call may start (None = the voice is fine)."""
    d = unavailable(x)
    if not d:
        return None
    return (f"{UNAVAILABLE_WHY}: {d.get('name') or 'her voice'} didn't speak on ElevenLabs - checked again every "
            f"10 min, calls resume by themselves (never another voice)")


def credits_saver(x) -> bool:
    return str(_get(x, KV_CREDITS_SAVER) or "").strip() == "1"


def alert_ray(ctx, name: str, why: str, now=time.time) -> bool:
    """Tell Ray the voice can't speak (his queue + Telegram), at most once an hour. True when told now."""
    try:
        last = float(_get(ctx, KV_ALERTED) or 0)
    except ValueError:
        last = 0.0
    if now() - last < ALERT_EVERY_S:
        return False
    _set(ctx, KV_ALERTED, str(int(now())))
    title = "Sarah's voice unavailable - calls paused"
    text = (f"🎙 {UNAVAILABLE_WHY}: {name} didn't speak on ElevenLabs on v4 or Flash ({why[:160]}). No calls start "
            "and no other voice is used. I check again every 10 minutes and calls resume by themselves once she "
            "speaks. If it lasts, check the ElevenLabs plan / credits and the API key in Settings.")
    db = _db(ctx)
    try:
        if db is not None and hasattr(db, "queue_for_ray"):
            db.queue_for_ray("voice_unavailable", title, text)
    except Exception:                                    # noqa: BLE001
        log.warning("could not queue the voice note for Ray")
    try:
        n = getattr(ctx, "notifier", None)
        if n is not None and callable(getattr(n, "send", None)):
            n.send(text, kind="alert")                  # TG-TIDY: calls stopped = urgent, never app-only
    except Exception:                                    # noqa: BLE001
        log.warning("could not send the voice note to Ray")
    log.warning(text)
    return True


def confirm_needed(name: str, cmd: str) -> str:
    """The reply to /voice <name> (or design-X) without 'confirm': nothing changes."""
    return (f"⚠️ Heads up: {CHANGES_FOR_GOOD}. Every call from now on would speak as {name}, and Sarah never "
            f"switches voices by herself. Nothing is changed yet - to do it, send: {cmd} confirm")
