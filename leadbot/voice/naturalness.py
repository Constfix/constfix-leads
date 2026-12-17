"""How Sarah sounds natural on a call (B4, 16 Dec; Ray 23:31: on his own test calls it should be hard to tell the caller
is automated - a QUALITY target only: the always-rules in script.py / session.py are unchanged - truth when asked, no
personal life or job title, no prices, the PECR close).

Pure pieces, unit-tested without Pipecat or Twilio:
  - split_sentences(): the model's streamed words -> whole sentences, each checked (script.check_reply) and spoken as
    soon as it is complete (the first sentence is heard while the model is still writing the rest);
  - FillerPolicy: an occasional short, neutral acknowledgement ('Right.', 'Okay.') said at once while the model
    thinks - never two turns running, never before a fixed line (the truth, the close ...), about one turn in four;
  - Backchannel: 'Mm.', 'Yeah.', 'Right.' while the caller talks for a while (SIP line only: Twilio's
    ConversationRelay sends us the caller's words only when they stop);
  - pipeline_settings(): the speech settings (limits voice.*) - barge-in on (the caller can interrupt: Sarah stops
    within ~300 ms: VAD start <= 0.2 s), a short end-of-turn pause, the speech-to-text model, the voice;
  - Latency: per-turn timings (ms) for voice_calls.metrics and the test-call report. No audio is stored (unless
    limits voice.record, which stays false).
"""
from __future__ import annotations

import random
import re
import time

# lead 16 Dec 23:31: the most natural British female voice on each transport (limits voice.tts_voice /
# voice.twilio_voice). Piper en_GB 'cori' (high quality model); 'en_GB-cori-medium' is the faster fallback if the
# CPU can't keep the first-audio target. Twilio ConversationRelay: Amazon Polly 'Amy' (British English, generative).
DEFAULTS = {"tts_voice": "en_GB-cori-high", "stt_model": "base.en", "vad_start_s": 0.2, "vad_stop_s": 0.7,
            "fillers": 0.25, "backchannels": True, "twilio_tts_provider": "Amazon", "twilio_voice": "Amy-Generative",
            "first_audio_target_ms": 800, "tts_provider": "auto",
            "cartesia_voice": "79a125e8-cd45-4c13-8a67-188112f4dd22",     # Cartesia 'British Lady'
            "elevenlabs_voice": "pFZP5JQG7iQjIQuC4Bku",                    # ElevenLabs 'Lily' (British, warm)
            "elevenlabs_model": "eleven_flash_v2_5",                      # the low-latency model
            "deepgram_voice": "aura-2-pandora-en"}                        # Deepgram Aura-2 'Pandora' (British)
# lead 16 Dec (Ray's test calls): the built-in Piper voice may sound robotic. A natural British voice from a hosted
# text-to-speech service is used when Ray has saved its key on the Settings page (he signs up himself); the first key
# present wins, in this order, unless limits voice.tts_provider names one ('piper' = never a hosted one). Only Sarah's
# words go to the service - the caller's audio stays on the server (faster-whisper). Voice ids: limits voice.*_voice.
TTS_KEYS = (("cartesia", "CARTESIA_API_KEY"), ("elevenlabs", "ELEVENLABS_API_KEY"), ("deepgram", "DEEPGRAM_API_KEY"))


def tts_choice(cfg: dict | None, env=None) -> dict:
    """{'provider', 'voice', 'key_env'}: the hosted voice whose key is saved, else Piper (no key needed)."""
    import os
    c, env = settings(cfg), (os.environ if env is None else env)
    want = str(c.get("tts_provider") or "auto").lower()
    if want != "piper":
        for name, key in TTS_KEYS:
            if want in ("auto", name) and str(env.get(key) or "").strip():
                return {"provider": name, "voice": str(c[f"{name}_voice"]), "key_env": key}
    return {"provider": "piper", "voice": str(c["tts_voice"]), "key_env": None}
FILLERS = ("Right.", "Okay.", "Mm, okay.", "I see.", "Right, okay.")
BACKCHANNELS = ("Mm.", "Yeah.", "Right.", "Mm-hm.")
_END = re.compile(r"(?<=[.!?])[\"')\]]?\s+")


def settings(cfg: dict | None) -> dict:
    c = dict(DEFAULTS)
    for k in DEFAULTS:
        if cfg and cfg.get(k) not in (None, ""):
            c[k] = cfg[k]
    return c


def pipeline_settings(cfg: dict | None) -> dict:
    """What the SIP agent's Pipecat pipeline is built with. Barge-in: allow_interruptions + a VAD that notices the
    caller within vad_start_s (<= 0.2 s) -> the bot's speech is cut within ~300 ms; vad_stop_s: how long a pause ends
    the caller's turn (HUMAN-A 17 Dec: 0.7 s, kept to 0.5-1.0 - 0.35 s cut callers off mid-sentence and Sarah answered
    half a thought; much longer feels slow)."""
    c = settings(cfg)
    return {"allow_interruptions": True, "vad_start_s": min(float(c["vad_start_s"]), 0.2),
            "vad_stop_s": min(max(float(c["vad_stop_s"]), 0.5), 1.0), "stt_model": str(c["stt_model"]), "stt_beam_size": 1,
            "tts_voice": str(c["tts_voice"]), "backchannels": bool(c["backchannels"])}


def split_sentences(buf: str) -> tuple[list[str], str]:
    """(the whole sentences in buf, what is left over). '[END]' stays with its sentence for the caller to strip."""
    parts = _END.split(buf)
    if len(parts) == 1:
        return [], buf
    done = [p.strip() for p in parts[:-1] if p.strip()]
    return done, parts[-1]


class FillerPolicy:
    """An occasional neutral acknowledgement before a model reply - masks the model's thinking time."""

    def __init__(self, rate: float = 0.25, rng: random.Random | None = None):
        self.rate = max(0.0, min(float(rate or 0), 0.5))
        self.rng = rng or random.Random()
        self.last_turn: int | None = None

    def pick(self, turn: int) -> str | None:
        if self.rate <= 0 or turn <= 1 or (self.last_turn is not None and turn - self.last_turn < 2):
            return None
        if self.rng.random() >= self.rate:
            return None
        self.last_turn = turn
        return self.rng.choice(FILLERS)


class Backchannel:
    """'Mm.' / 'Yeah.' while the caller has been talking for after_s, at most every every_s."""

    def __init__(self, clock=time.monotonic, after_s: float = 4.0, every_s: float = 6.0,
                 rng: random.Random | None = None, on: bool = True):
        self.clock, self.after_s, self.every_s, self.on = clock, after_s, every_s, on
        self.rng = rng or random.Random()
        self.started: float | None = None
        self.last: float | None = None
        self.count = 0

    def caller_started(self) -> None:
        if self.started is None:
            self.started = self.clock()

    def caller_stopped(self) -> None:
        self.started = None

    def due(self) -> str | None:
        if not self.on or self.started is None:
            return None
        now = self.clock()
        if now - self.started < self.after_s or (self.last is not None and now - self.last < self.every_s):
            return None
        self.last = now
        self.count += 1
        return self.rng.choice(BACKCHANNELS)


class Latency:
    """Per-turn timings in ms: heard (the caller's words reached us) -> first words ready; and, on the SIP line,
    caller stopped -> first audio out. Summarised in voice_calls.metrics; never audio, never words."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.turns: list[dict] = []
        self._cur: dict | None = None

    def stopped(self) -> None:
        self._cur = {"stopped": self.clock()}

    def heard(self) -> None:
        if self._cur is None:
            self._cur = {}
        self._cur["heard"] = self.clock()

    def first_words(self) -> None:
        if self._cur is not None and "words" not in self._cur:
            self._cur["words"] = self.clock()

    def first_audio(self) -> None:
        c = self._cur
        if c is None or "words" not in c:
            return
        c["audio"] = self.clock()
        self._done()

    def turn_done(self) -> None:
        """Twilio: their side does speech; our part ends when the first words are sent."""
        if self._cur is not None and "words" in self._cur:
            self._done()

    def _done(self) -> None:
        c, out = self._cur or {}, {}
        if "heard" in c and "words" in c:
            out["reply_ms"] = round((c["words"] - c["heard"]) * 1000)
        if "stopped" in c and "audio" in c:
            out["first_audio_ms"] = round((c["audio"] - c["stopped"]) * 1000)
        if "stopped" in c and "heard" in c:
            out["stt_ms"] = round((c["heard"] - c["stopped"]) * 1000)
        if out:
            self.turns.append(out)
        self._cur = None

    def summary(self, target_ms: int = 800) -> dict:
        def stats(key):
            v = sorted(t[key] for t in self.turns if key in t)
            if not v:
                return {}
            return {f"{key}_median": v[len(v) // 2], f"{key}_max": v[-1],
                    **({f"{key}_over_target": sum(1 for x in v if x > target_ms)} if key == "first_audio_ms" else {})}
        return {"latency_turns": len(self.turns), **stats("reply_ms"), **stats("first_audio_ms"), **stats("stt_ms")}
