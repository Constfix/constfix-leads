"""ROBOT-PLUS 17 Dec (Ray 16:19 UK: "use all types of emotions all types of accents, 2 robots talk 1 in the background so
sarah can pick up background noises"; 16:22: "so many nationality accents"): the robot caller's voices, moods and
background sounds - all local and free (Piper voices from the same Hugging Face path as the robot's own voice, sounds
generated in code; no downloaded sound files).

  ACCENTS  - Piper voices / speakers with the accent they carry. Multi-speaker models (VCTK: ~100 speakers with
             English regional, Scottish, Irish, Northern Irish, Welsh, Indian, American, Canadian, South African,
             Australian and NZ accents; Semaine: 4 British characters) cost one download each. Non-English voices
             reading English (Spanish, Italian, Portuguese, Polish, Romanian, Russian, Swahili) only after an
             intelligibility check: the voice says a test sentence, the local whisper must get most of it back.
  MOODS    - speed (Piper length_scale), variation (noise scales), pitch (resampling), 'um's and pauses, how fast the
             caller comes in after Sarah stops.
  BACKGROUND - a second voice talking nearby (another accent, -15 to -25 dB under the caller, office chat with trap
             words like 'yes' / 'no' / 'bye' that are NOT for Sarah), office babble, traffic, line hiss, keyboard,
             a TV / radio in the room.

Memory: at most `max_loaded` Piper models are kept loaded (least recently used is dropped); downloads only when a voice
is first picked, inside a disk budget.
"""
from __future__ import annotations

import logging
import math
import random
import re
import threading
from collections import OrderedDict
from pathlib import Path

log = logging.getLogger("leadbot.voice.robot_voices")

RATE = 8000

# (key, Piper voice, speaker name in its .onnx.json or None, accent, gender, model size MB, needs the check)
ACCENTS: list[tuple] = [
    ("scottish_m", "en_GB-alan-medium", None, "Scottish", "M", 63, False),
    ("scottish_f", "en_GB-alba-medium", None, "Scottish", "F", 63, False),
    ("northern_m", "en_GB-northern_english_male-medium", None, "Northern English", "M", 63, False),
    ("southern_f", "en_GB-southern_english_female-low", None, "Southern English", "F", 20, False),
    ("english_f", "en_GB-jenny_dioco-medium", None, "English", "F", 63, False),
    ("semaine_poppy", "en_GB-semaine-medium", "poppy", "English (bright)", "F", 77, False),
    ("semaine_spike", "en_GB-semaine-medium", "spike", "English (gruff)", "M", 77, False),
    ("semaine_obadiah", "en_GB-semaine-medium", "obadiah", "English (low)", "M", 77, False),
    ("semaine_prudence", "en_GB-semaine-medium", "prudence", "English", "F", 77, False),
    ("aru_0", "en_GB-aru-medium", None, "English (ARU)", "M", 77, False),
    ("london_m", "en_GB-vctk-medium", "p243", "London", "M", 77, False),
    ("birmingham_m", "en_GB-vctk-medium", "p256", "Birmingham", "M", 77, False),
    ("manchester_f", "en_GB-vctk-medium", "p236", "Manchester", "F", 77, False),
    ("yorkshire_f", "en_GB-vctk-medium", "p267", "Yorkshire", "F", 77, False),
    ("newcastle_f", "en_GB-vctk-medium", "p269", "Newcastle", "F", 77, False),
    ("essex_m", "en_GB-vctk-medium", "p274", "Essex", "M", 77, False),
    ("edinburgh_m", "en_GB-vctk-medium", "p252", "Scottish (Edinburgh)", "M", 77, False),
    ("aberdeen_f", "en_GB-vctk-medium", "p249", "Scottish (Aberdeen)", "F", 77, False),
    ("welsh_f", "en_GB-vctk-medium", "p253", "Welsh", "F", 77, False),
    ("dublin_m", "en_GB-vctk-medium", "p245", "Irish (Dublin)", "M", 77, False),
    ("cork_f", "en_GB-vctk-medium", "p283", "Irish (Cork)", "F", 77, False),
    ("belfast_f", "en_GB-vctk-medium", "p238", "Northern Irish", "F", 77, False),
    ("belfast_m", "en_GB-vctk-medium", "p292", "Northern Irish", "M", 77, False),
    ("indian_f", "en_GB-vctk-medium", "p248", "Indian", "F", 77, False),
    ("indian_m", "en_GB-vctk-medium", "p251", "Indian", "M", 77, False),
    ("american_f", "en_GB-vctk-medium", "p294", "American", "F", 77, False),
    ("american_m", "en_GB-vctk-medium", "p311", "American", "M", 77, False),
    ("canadian_m", "en_GB-vctk-medium", "p302", "Canadian", "M", 77, False),
    ("southafrican_f", "en_GB-vctk-medium", "p314", "South African", "F", 77, False),
    ("southafrican_m", "en_GB-vctk-medium", "p347", "South African", "M", 77, False),
    ("australian_m", "en_GB-vctk-medium", "p326", "Australian", "M", 77, False),
    ("nz_f", "en_GB-vctk-medium", "p335", "New Zealand", "F", 77, False),
    ("us_f", "en_US-lessac-medium", None, "American", "F", 63, False),
    ("us_m", "en_US-ryan-medium", None, "American", "M", 63, False),
    # other languages' voices reading English: kept only if the intelligibility check passes on the server
    ("spanish_m", "es_ES-davefx-medium", None, "Spanish", "M", 63, True),
    ("italian_m", "it_IT-riccardo-x_low", None, "Italian", "M", 28, True),
    ("portuguese_m", "pt_BR-faber-medium", None, "Portuguese (Brazil)", "M", 63, True),
    ("polish_m", "pl_PL-darkman-medium", None, "Polish", "M", 63, True),
    ("romanian_m", "ro_RO-mihai-medium", None, "Romanian", "M", 63, True),
    ("russian_m", "ru_RU-dmitri-medium", None, "Russian", "M", 63, True),
    ("swahili_m", "sw_CD-lanfrica-medium", None, "East African (Swahili)", "M", 63, True),
]
ACCENT = {a[0]: a for a in ACCENTS}
CHECK_TEXT = "Hello, who is this? We already have a contractor for repairs, so send me an email."

# speed (length_scale > 1 = slower), Piper noise scales, pitch (x), how fast they come in after Sarah stops (s),
# share of phrases given an 'um' / 'well', share of commas made into a pause
MOODS: dict[str, dict] = {
    "neutral": {"ls": 1.0, "ns": 0.667, "nw": 0.8, "pitch": 1.0, "gap": 0.9, "fillers": 0.05, "pauses": 0.1},
    "cheerful": {"ls": 0.95, "ns": 0.8, "nw": 0.9, "pitch": 1.06, "gap": 0.7, "fillers": 0.05, "pauses": 0.05},
    "annoyed": {"ls": 0.85, "ns": 0.55, "nw": 0.6, "pitch": 1.03, "gap": 0.45, "fillers": 0.0, "pauses": 0.0},
    "rude": {"ls": 0.85, "ns": 0.5, "nw": 0.6, "pitch": 0.98, "gap": 0.35, "fillers": 0.0, "pauses": 0.0},
    "tired": {"ls": 1.25, "ns": 0.5, "nw": 0.6, "pitch": 0.95, "gap": 1.4, "fillers": 0.2, "pauses": 0.3},
    "hesitant": {"ls": 1.1, "ns": 0.7, "nw": 1.0, "pitch": 1.0, "gap": 1.2, "fillers": 0.6, "pauses": 0.5},
    "rushed": {"ls": 0.8, "ns": 0.6, "nw": 0.7, "pitch": 1.02, "gap": 0.4, "fillers": 0.0, "pauses": 0.0},
    "suspicious": {"ls": 1.05, "ns": 0.6, "nw": 0.7, "pitch": 0.98, "gap": 1.0, "fillers": 0.1, "pauses": 0.2},
}
FILLERS = ("um,", "er,", "well,", "uh,", "you know,", "erm,")

# what the second voice in the room says - some of it the very words Sarah must NOT take from the caller
BACKGROUND_LINES = (
    "Has anyone seen the keys for flat twelve?", "Yes, I'll do it after lunch.", "No, not that one, the other folder.",
    "Can you print the service charge letters?", "Right, I'm off. Bye!", "Okay thanks, bye.",
    "Is the lift engineer coming today?", "Yeah, put him through to me.", "No, tell them I'm in a meeting.",
    "Who's got the stapler?", "The fire door at Maple Court is broken again.", "Yes please, milk no sugar.",
    "Bye Sue, see you tomorrow.", "Did the leaseholder call back?", "Not interested, they said.",
)
BACKGROUNDS = ("none", "voice", "babble", "traffic", "keyboard", "tv", "hiss")


def _np():
    import numpy as np
    return np


def gain(db: float) -> float:
    return 10 ** (db / 20.0)


def humanise(text: str, mood: dict, rng: random.Random) -> list[tuple[str, float]]:
    """The words split into spoken chunks with a pause after each (s), 'um's added per the mood."""
    parts = [p.strip() for p in re.split(r"(?<=[,.?!])\s+", str(text or "").strip()) if p.strip()]
    out = []
    for i, p in enumerate(parts):
        if rng.random() < float(mood.get("fillers") or 0) and len(p.split()) > 2:
            p = f"{rng.choice(FILLERS)} {p[0].lower() + p[1:] if p[:1].isupper() and not p.startswith('I ') else p}"
        pause = 0.0
        if i < len(parts) - 1:
            pause = rng.uniform(0.35, 0.8) if rng.random() < float(mood.get("pauses") or 0) else rng.uniform(0.05, 0.15)
        out.append((p, pause))
    return out or [(str(text or ""), 0.0)]


def pitch_shift(x, factor: float):
    """Pitch up / down by `factor` (duration changes by 1/factor; length_scale makes up for it)."""
    from .robot import resample
    if abs(factor - 1.0) < 0.005 or not len(x):
        return x
    return resample(x, int(RATE * factor), RATE)


# ---------------------------------------------------------------- loaded Piper models (least recently used dropped)
class VoiceBank:
    """Piper models for the robot's accents: fetched once into the voice cache (inside disk_mb), at most max_loaded in
    memory. synth() -> int16 at 8 kHz."""

    def __init__(self, cache_dir: str | Path | None = None, max_loaded: int = 3, disk_mb: int = 1200, fetch=None,
                 loader=None):
        import os
        self.dir = Path(cache_dir or Path(os.environ.get("XDG_CACHE_HOME") or "/data/voice-cache") / "piper")
        self.max_loaded, self.disk_mb, self.fetch, self.loader = max_loaded, disk_mb, fetch, loader
        self.loaded: OrderedDict = OrderedDict()
        self.lock = threading.Lock()
        self.ok: dict[str, bool] = {}                    # intelligibility check results (non-English voices)

    def _rv(self, name: str):
        from .robot import RobotVoice
        return RobotVoice(name, cache_dir=self.dir, fetch=self.fetch, loader=self.loader)

    def disk_used_mb(self) -> float:
        try:
            return sum(p.stat().st_size for p in self.dir.glob("*.onnx")) / 1e6
        except OSError:
            return 0.0

    def can_fetch(self, name: str) -> bool:
        rv = self._rv(name)
        if rv.has_files():
            return True
        size = next((a[5] for a in ACCENTS if a[1] == name), 80)
        return self.disk_used_mb() + size <= self.disk_mb

    def voice(self, name: str):
        """The loaded PiperVoice (loads / fetches it; drops the least recently used beyond max_loaded)."""
        with self.lock:
            v = self.loaded.get(name)
            if v is not None:
                self.loaded.move_to_end(name)
                return v
        if not self.can_fetch(name):
            raise RuntimeError(f"voice {name}: over the robot voices' disk budget ({self.disk_mb} MB)")
        v = self._rv(name).ensure()
        with self.lock:
            self.loaded[name] = v
            self.loaded.move_to_end(name)
            while len(self.loaded) > self.max_loaded:
                self.loaded.popitem(last=False)
        return v

    def speaker_id(self, name: str, speaker: str | None) -> int | None:
        if speaker is None:
            return None
        import json
        try:
            cfg = json.loads((self.dir / f"{name}.onnx.json").read_text())
            return (cfg.get("speaker_id_map") or {}).get(speaker)
        except (OSError, ValueError):
            return None

    def synth(self, name: str, text: str, speaker: str | None = None, ls: float = 1.0, ns: float | None = None,
              nw: float | None = None):
        np = _np()
        from .robot import resample
        v = self.voice(name)
        sid = self.speaker_id(name, speaker)
        if hasattr(v, "synthesize_stream_raw"):          # piper-tts 1.2
            kw = {"length_scale": ls, **({"speaker_id": sid} if sid is not None else {})}
            pcm, sr = b"".join(v.synthesize_stream_raw(text, **kw)), int(v.config.sample_rate)
        else:                                            # piper-tts 1.3+: SynthesisConfig
            try:
                from piper import SynthesisConfig
                cfg = SynthesisConfig(speaker_id=sid, length_scale=ls,
                                      **({"noise_scale": ns} if ns is not None else {}),
                                      **({"noise_w_scale": nw} if nw is not None else {}))
                chunks = list(v.synthesize(text, syn_config=cfg))
            except (ImportError, TypeError):
                chunks = list(v.synthesize(text))
            pcm = b"".join(c.audio_int16_bytes for c in chunks)
            sr = int(chunks[0].sample_rate) if chunks else 22050
        x = np.frombuffer(pcm[: len(pcm) - len(pcm) % 2], dtype=np.int16)
        return resample(x, sr, RATE)

    def intelligible(self, key: str, hear, min_score: float = 0.6) -> bool:
        """A non-English voice reading English: kept only if whisper gets >= min_score of the words back."""
        if key in self.ok:
            return self.ok[key]
        a = ACCENT[key]
        try:
            x = self.synth(a[1], CHECK_TEXT, a[2])
            got = hear(x) or ""
        except Exception as e:                           # noqa: BLE001
            log.warning("accent %s not usable: %s", key, type(e).__name__)
            self.ok[key] = False
            return False
        from .loopback_score import similar
        self.ok[key] = similar(CHECK_TEXT, got) >= min_score
        log.info("accent %s: intelligibility %.2f -> %s", key, similar(CHECK_TEXT, got),
                 "kept" if self.ok[key] else "dropped")
        return self.ok[key]


_BANK: dict = {}


def bank(cfg: dict | None = None) -> VoiceBank:
    c = cfg or {}
    b = _BANK.get("bank")
    if b is None:
        b = _BANK["bank"] = VoiceBank(max_loaded=int(c.get("voices_loaded") or 3),
                                      disk_mb=int(c.get("voices_disk_mb") or 1200))
    return b


_SHARED: dict = {}


class MoodVoice:
    """One caller's voice for a call: an accent + a mood. Duck-typed like robot.RobotVoice (synth, _cache)."""

    def __init__(self, accent: str, mood: str = "neutral", seed: int = 0, vb: VoiceBank | None = None):
        a = ACCENT.get(accent) or ACCENT["northern_m"]
        self.key, self.name, self.speaker = a[0], a[1], a[2]
        self.mood_name = mood if mood in MOODS else "neutral"
        self.mood = MOODS[self.mood_name]
        self.rng = random.Random(seed)
        self.vb = vb or bank()
        self._cache: dict = {}

    def synth(self, text: str):
        np = _np()
        if text in self._cache:
            return self._cache[text]
        shared = (self.key, self.mood_name, text)
        if self.mood_name == "neutral" and shared in _SHARED:   # background lines: the same audio every call
            self._cache[text] = _SHARED[shared]
            return _SHARED[shared]
        m = self.mood
        p = float(m.get("pitch") or 1.0)
        out = [np.zeros(int(RATE * 0.05), dtype=np.int16)]
        for chunk, pause in humanise(text, m, self.rng):
            x = self.vb.synth(self.name, chunk, self.speaker, ls=float(m["ls"]) * p, ns=m.get("ns"), nw=m.get("nw"))
            out.append(pitch_shift(x, p))
            if pause:
                out.append(np.zeros(int(RATE * pause), dtype=np.int16))
        out.append(np.zeros(int(RATE * 0.05), dtype=np.int16))
        y = np.concatenate(out).astype(np.int16)
        self._cache[text] = y
        if self.mood_name == "neutral":
            _SHARED[shared] = y
            while len(_SHARED) > 200:                    # ~200 short lines at 8 kHz: a few MB at most
                _SHARED.pop(next(iter(_SHARED)))
        return y


# ---------------------------------------------------------------- the room behind the caller
class Background:
    """What else is on the line: frame(n) -> float samples to add; `events` = the background voice's lines (with
    their times) so scoring can tell when Sarah took them for the caller."""

    def __init__(self, kind: str = "none", db: float = -20.0, seed: int = 0, voice: MoodVoice | None = None,
                 lines: tuple = BACKGROUND_LINES, every: tuple = (4.0, 9.0)):
        np = _np()
        self.kind, self.rng = kind, random.Random(seed)
        self.nrng = np.random.default_rng(seed)
        self.n = 0
        self.level = 32768 * gain(-22.0 + db)            # under a caller at about -22 dBFS
        self.voice_gain = gain(db)                       # the second voice: db under the caller's own voice
        self.events: list[dict] = []
        self.voice, self.lines, self.every = voice, list(lines), every
        self.queue: list = []                            # (start sample, pcm, text)
        self.next_line = int(RATE * self.rng.uniform(2.0, 5.0))
        self.babble = None
        self._brown = 0.0
        self.key_next = int(RATE * self.rng.uniform(1.0, 3.0))

    def prepare(self, voices: list[MoodVoice] | None = None) -> None:
        """Pre-render what needs a voice (the background voice's lines, the babble) before the call."""
        np = _np()
        if self.kind == "voice" and self.voice is not None:
            self.lines = self.rng.sample(list(self.lines), min(6, len(self.lines)))   # a few, made before it rings
            for t in self.lines:
                self.voice.synth(t)
        if self.kind in ("babble", "tv") and voices:
            parts = []
            for i, v in enumerate(voices[:4]):
                x = np.concatenate([v.synth(t) for t in self.rng.sample(self.lines, 3)]).astype(np.float64)
                parts.append(np.roll(np.pad(x, (0, RATE * 2)), int(RATE * 1.3 * i)))
            n = max(len(p) for p in parts)
            mix = sum(np.pad(p, (0, n - len(p))) for p in parts)
            self.babble = mix / (np.max(np.abs(mix)) or 1.0)

    def frame(self, n: int, t: float | None = None):
        np = _np()
        x = np.zeros(n)
        k = self.kind
        if k == "hiss":
            x = self.nrng.normal(0, self.level * 0.5, n)
        elif k == "traffic":                             # brown noise, slow swell, now and then a passing car
            w = self.nrng.normal(0, 1, n)
            b = np.empty(n)
            acc = self._brown
            for i in range(n):
                acc = 0.995 * acc + 0.05 * w[i]
                b[i] = acc
            self._brown = acc
            swell = 0.6 + 0.4 * math.sin(2 * math.pi * self.n / (RATE * 7.0))
            x = b / 3.0 * self.level * 1.5 * swell
        elif k == "keyboard":                            # bursts of key clicks
            if self.n + n >= self.key_next:
                i = max(0, self.key_next - self.n)
                ln = min(n - i, 40)
                x[i:i + ln] += self.nrng.normal(0, self.level * 2.5, ln) * np.exp(-np.arange(ln) / 8.0)
                gap = self.rng.choice((0.12, 0.15, 0.2, 0.25, 0.6, 1.5))
                self.key_next = self.n + n + int(RATE * gap)
        elif k in ("babble", "tv") and self.babble is not None:
            idx = (np.arange(n) + self.n) % len(self.babble)
            x = self.babble[idx] * self.level * (0.8 if k == "babble" else 1.0)
            if k == "tv":                                # music-like tones under the talk
                tt = (np.arange(n) + self.n) / RATE
                note = 220 * 2 ** (int(self.n / (RATE * 0.5)) % 5 / 12)
                x = x + 0.4 * self.level * np.sin(2 * np.pi * note * tt)
        elif k == "voice" and self.voice is not None:    # someone in the office talking, now and then
            if self.n >= self.next_line and not self.queue:
                text = self.rng.choice(self.lines)
                pcm = self.voice.synth(text)
                self.queue.append([0, pcm])
                start = (t if t is not None else self.n / RATE)
                self.events.append({"who": "background", "t": round(start, 3),
                                    "end": round(start + len(pcm) / RATE, 3), "text": text})
                self.next_line = self.n + len(pcm) + int(RATE * self.rng.uniform(*self.every))
            if self.queue:                               # their speech, db under the caller's
                pos, pcm = self.queue[0]
                take = min(n, len(pcm) - pos)
                x[:take] += pcm[pos:pos + take].astype(np.float64) * self.voice_gain
                self.queue[0][0] += take
                if self.queue[0][0] >= len(pcm):
                    self.queue.pop(0)
        self.n += n
        return x


def pick(rng: random.Random, weights: dict | None = None, allowed=None) -> str:
    keys = [k for k in (allowed or list(ACCENT))]
    w = [float((weights or {}).get(k, 1.0)) for k in keys]
    return rng.choices(keys, weights=w, k=1)[0]
