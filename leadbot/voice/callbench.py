"""CALL-TEST 17 Dec: Sarah's whole call on a bench, offline - `python -m leadbot.voice.callbench --report`.

Why: until now a fix to how Sarah listens and when she talks was only proven when Ray rang his own phone (call 9,
13:02 UTC: "sarah keeps talking and dont even listen"). This runs the REAL agent code end to end with audio, in real
time, with no phone, no keys and no credits:

  agent._run() itself (on_call: the opening wait, the ticker, still-there, build_services, build_pipeline, Pipecat's
  worker + runner) - only its edges are swapped (patched in this process only):
  - the line: pipecat-asterisk's real AsteriskWebsocketTransport (flow controller included) talks to FakeAsterisk, a
    stand-in for Asterisk's chan_websocket: MEDIA_START, the caller's audio at real time (16 kHz slin16, 20 ms
    frames), Sarah's audio into a buffer that PLAYS at real time (the playback clock), FLUSH_MEDIA / HANGUP;
  - line effects: echo of what Sarah's audio actually played back into the caller's audio (delay, level), comfort
    noise, the caller's scripted lines (speech clips) at set moments, or silence;
  - the voice: Pipecat's real ElevenLabsDialogueTTSService (v4 Text to Dialogue, with agent.dialogue_watchdog and
    agent.spoken_voice as on a call) whose websocket is FakeTTD: ~80 ms to first audio, then the audio in bursts
    FASTER than real time (like v4). The audio: the text spoken by flite (ffmpeg) at ~150 wpm when available, else
    syllable-shaped noise of the same length;
  - hearing: Silero VAD + Smart Turn v3 are the real models; speech-to-text is the real Pipecat whisper service +
    agent.make_stt's wrapper (phantom filter, no-speech threshold) with faster-whisper itself replaced by an ORACLE
    that knows what audio went into each segment (the caller's line / echo of Sarah's words / noise) and returns what
    whisper would - unless real faster-whisper and its model are on disk (--stt whisper);
  - the model: a scripted stand-in (no key, no spend), ~0.75 s to its first words like call 9.

Every run happens on a throwaway database (one made-up test row) - never the live one. Each scenario prints a
timeline (what was actually audible, what speech-to-text heard and where it came from, the transcript, the bridge's
view) and PASS / FAIL checks. tests/test_callbench.py runs the same scenarios (one subprocess each).
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path

RATE = 16000
FRAME_S = 0.02
FRAME_BYTES = 640                                        # 20 ms of 16-bit mono at 16 kHz (Asterisk's slin16 ptime)
ALIGN = 1280                                             # 40 ms: Pipecat's output chunk - utterances stay frame-aligned
ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "callbench"
SHIM = FIXTURES / "shim"
PIPECAT_SRC = ("/home/claude/ext/pipecat/src", "/home/claude/ext/pipecat-asterisk/src")
WPM = 150
BENCH: "Bench | None" = None                             # the running bench (the oracle and the fake sockets read it)


# ---------------------------------------------------------------- runtime: real Pipecat, from site-packages or source
def runtime() -> tuple[bool, str]:
    """Make Pipecat 1.18 + pipecat-asterisk importable: installed (the voice-agent image), else the source trees named
    in CALLBENCH_PIPECAT_SRC (os.pathsep-separated) or the build sandbox's checkouts, with the small stand-ins in
    tests/fixtures/callbench/shim for the few pure-Python packages PyPI-less sandboxes lack (appended LAST to
    sys.path: an installed package always wins). (ok, why-not)."""
    def have(mod):
        try:
            __import__(mod)
            return True
        except Exception:                                # noqa: BLE001
            return False
    if not (have("pipecat") and have("pipecat_asterisk")):
        srcs = [p for p in (os.environ.get("CALLBENCH_PIPECAT_SRC") or "").split(os.pathsep) if p] or list(PIPECAT_SRC)
        for p in srcs:
            if Path(p).is_dir() and p not in sys.path:
                sys.path.insert(0, p)
        if SHIM.is_dir() and str(SHIM) not in sys.path:
            sys.path.append(str(SHIM))
        for m in [m for m in list(sys.modules) if m == "pipecat" or m.startswith("pipecat.")]:
            sys.modules.pop(m, None)
    missing = [m for m in ("numpy", "onnxruntime", "pipecat.pipeline.pipeline", "pipecat.audio.vad.silero",
                           "pipecat.processors.audio.vad_processor", "pipecat_asterisk",
                           "pipecat.services.elevenlabs.dialogue.tts", "pipecat.services.whisper.stt")
               if not _importable(m)]
    if missing:
        return False, "not importable: " + ", ".join(missing)
    try:
        import importlib.resources as ir
        if not ir.files("pipecat.audio.vad.data").joinpath("silero_vad.onnx").is_file():
            return False, "Silero VAD model file missing"
    except Exception as e:                               # noqa: BLE001
        return False, f"Silero VAD model check failed ({type(e).__name__})"
    return True, ""


def _importable(mod: str) -> bool:
    if mod == "pipecat.services.whisper.stt" and "faster_whisper" not in sys.modules:
        try:
            __import__("faster_whisper")
        except Exception:                                # noqa: BLE001 - the oracle stands in (installed per run)
            return True
    try:
        __import__(mod)
        return True
    except Exception:                                    # noqa: BLE001
        return False


# ---------------------------------------------------------------- audio helpers
def _np():
    import numpy as np
    return np


def dbfs(pcm: bytes) -> float:
    np = _np()
    a = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16).astype(np.float64)
    ms = float((a * a).mean()) if a.size else 0.0
    return max(-96.0, 20 * math.log10(math.sqrt(ms) / 32768.0)) if ms > 0 else -96.0


def _hash(b: bytes) -> bytes:
    return hashlib.blake2b(b, digest_size=10).digest()


def _pad_align(pcm: bytes, seed: int) -> bytes:
    """Dither (+-2 LSB) over the whole clip (every 20 ms frame unique: the played audio is recognised by content) and
    pad to a whole number of 40 ms chunks (Pipecat never pads mid-call: frames stay aligned)."""
    np = _np()
    a = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16).astype(np.int32)
    n = int(math.ceil(max(len(a), 1) * 2 / ALIGN) * ALIGN // 2)
    out = np.zeros(n, dtype=np.int32)
    out[: len(a)] = a
    rng = np.random.default_rng(seed)
    out += rng.integers(-2, 3, size=n)
    return np.clip(out, -32768, 32767).astype(np.int16).tobytes()


def _trim(pcm: bytes, floor_dbfs: float = -45.0) -> bytes:
    """A clip from its first to its last 10 ms above floor_dbfs (flite pads with silence)."""
    np = _np()
    a = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16)
    w = 160
    if len(a) < w:
        return pcm
    blocks = a[: len(a) // w * w].reshape(-1, w).astype(np.float64)
    lv = 20 * np.log10(np.sqrt((blocks ** 2).mean(axis=1)) / 32768.0 + 1e-9)
    on = np.nonzero(lv > floor_dbfs)[0]
    if not len(on):
        return pcm
    return a[on[0] * w:(on[-1] + 1) * w].tobytes()


def _gain_to(pcm: bytes, target_dbfs: float) -> bytes:
    np = _np()
    a = np.frombuffer(pcm, dtype=np.int16).astype(np.float64)
    g = 10 ** ((target_dbfs - dbfs(pcm)) / 20.0)
    return np.clip(a * g, -32768, 32767).astype(np.int16).tobytes()


def read_wav(path: Path) -> bytes:
    with wave.open(str(path)) as w:
        if w.getframerate() != RATE or w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise ValueError(f"{path.name}: not 16 kHz mono 16-bit")
        return w.readframes(w.getnframes())


class Voice:
    """Sarah's stand-in voice: the text spoken by flite through ffmpeg (female 'slt'), stretched to ~WPM words a
    minute; without ffmpeg + flite, noise shaped like syllables (4 Hz) of the same length. Cached by text."""

    def __init__(self, cache_dir: Path | None = None, wpm: int = WPM):
        self.wpm = wpm
        self.cache = Path(cache_dir or Path(tempfile.gettempdir()) / "leadbot-callbench-voice")
        self.kind = "flite" if _flite_ok() else "noise"
        self._lock = threading.Lock()

    def target_s(self, text: str) -> float:
        words = max(1, len(re.findall(r"[A-Za-z0-9']+", text)))
        return max(0.4, words * 60.0 / self.wpm)

    def pcm(self, text: str) -> bytes:
        text = " ".join(str(text or "").split()) or "."
        key = hashlib.sha1(f"{self.kind}|{self.wpm}|{text}".encode()).hexdigest()[:20]
        f = self.cache / f"{key}.pcm"
        with self._lock:
            if f.is_file() and f.stat().st_size:
                return f.read_bytes()
            raw = self._flite(text) if self.kind == "flite" else None
            if raw is None:
                raw = self._noise(text)
            raw = _gain_to(raw, -20.0)
            self.cache.mkdir(parents=True, exist_ok=True)
            tmp = f.with_suffix(".tmp")
            tmp.write_bytes(raw)
            tmp.replace(f)
            return raw

    def _flite(self, text: str) -> bytes | None:
        with tempfile.TemporaryDirectory(prefix="cb-") as d:
            tf = Path(d) / "t.txt"
            tf.write_text(re.sub(r"\[[^\]]*\]", "", text))         # emotion tags are not words
            try:
                raw = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                                      f"flite=textfile={tf}:voice=slt", "-ar", str(RATE), "-ac", "1", "-f", "s16le",
                                      "-"], capture_output=True, timeout=30, check=True).stdout
            except Exception:                            # noqa: BLE001
                return None
            raw = _trim(raw)
            have = len(raw) / 2 / RATE
            want = self.target_s(text)
            tempo = min(2.0, max(0.5, have / want)) if have > 0 else 1.0
            if abs(tempo - 1.0) < 0.03:
                return raw
            src = Path(d) / "a.raw"
            src.write_bytes(raw)
            try:
                return subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "s16le", "-ar", str(RATE),
                                       "-ac", "1", "-i", str(src), "-af", f"atempo={tempo:.3f}", "-f", "s16le", "-"],
                                      capture_output=True, timeout=30, check=True).stdout
            except Exception:                            # noqa: BLE001
                return raw

    def _noise(self, text: str) -> bytes:
        np = _np()
        n = int(self.target_s(text) * RATE)
        rng = np.random.default_rng(int(hashlib.sha1(text.encode()).hexdigest()[:8], 16))
        t = np.arange(n) / RATE
        env = np.clip(np.sin(2 * np.pi * 4.0 * t) ** 2, 0, 1)                  # ~4 syllables a second
        x = rng.standard_normal(n)
        x = np.convolve(x, np.ones(8) / 8, mode="same")                          # darker than white noise
        return np.clip(x * env * 6000, -32768, 32767).astype(np.int16).tobytes()


def _flite_ok() -> bool:
    if not shutil.which("ffmpeg"):
        return False
    try:
        out = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True, timeout=10).stdout
        return " flite " in out
    except Exception:                                    # noqa: BLE001
        return False


# ---------------------------------------------------------------- scenarios
@dataclass
class Line:
    echo_ms: float | None = None                         # None: no echo; else Sarah's played audio comes back this late
    echo_db: float = -20.0                               # ... this much quieter
    noise_dbfs: float | None = -60.0                     # comfort noise (RMS); None: digital silence (+-1 LSB dither)
    caller_dbfs: float = -22.0                           # the caller's speech level


@dataclass
class Say:
    """One thing the caller says: `clip` (tests/fixtures/callbench/<clip>.wav) at `at` s after the answer, or `delay`
    s after Sarah's turn number `after_turn` (1 = her first run of audio) ended, or `delay` s into the first of her
    utterances whose text matches `into_text` (a regex) once it is audible."""
    clip: str
    text: str
    at: float | None = None
    after_turn: int | None = None
    into_text: str | None = None
    after_clip: str | None = None                        # `delay` s after the caller's own line `after_clip` ended
    delay: float = 0.0


@dataclass
class Scenario:
    name: str
    title: str
    says: list = field(default_factory=list)
    line: Line = field(default_factory=Line)
    run_s: float = 40.0                                  # the caller hangs up after this (if the call is still on)
    replies: list = field(default_factory=list)          # the stand-in model's replies, in order
    checks: tuple = ()


OPENING = "Hi, it's Sarah from ConstFix, have you got two minutes?"
PITCH = ("Brilliant, thanks. I'm calling to see whether ConstFix could go on your approved contractors list, for repairs "
         "and maintenance across your blocks. We do the day-to-day jobs, leaks, doors, that sort of thing. Is that "
         "something you look after?")
SHORT = "Lovely. Who looks after your contractors at the moment?"

SCENARIOS: dict[str, Scenario] = {
    "silent": Scenario(
        "silent", "silent callee (call 9: Ray picked up and said nothing)", says=[],
        line=Line(noise_dbfs=-60.0), run_s=45.0,
        checks=("opens_within_2s", "still_there_once_after_real_silence", "closes_politely", "no_phantom_them")),
    "hello": Scenario(
        "hello", "callee says 'Hello?' at 0.8 s, then nothing",
        says=[Say("hello", "Hello?", at=0.8)], line=Line(noise_dbfs=-60.0), run_s=9.0,
        checks=("opens_after_hello_not_over_it", "opening_said_once", "no_phantom_them")),
    "hello_over_opening": Scenario(
        "hello_over_opening", "callee says 'Hello?' 0.8 s into her opening (Ray's calls 13 / 14), then waits",
        says=[Say("hello_dip", "Hello?", at=2.6)], line=Line(noise_dbfs=-60.0), run_s=16.0,
        checks=("reopens_after_hello", "never_over_caller", "no_phantom_them")),
    "hello_over_opening_lost": Scenario(
        "hello_over_opening_lost", "callee's voice over her opening that speech-to-text never turns into words",
        says=[Say("hello_dip", "", at=2.6)], line=Line(noise_dbfs=-60.0), run_s=16.0,
        checks=("reopens_after_hello", "never_over_caller")),
    "echo": Scenario(
        "echo", "echo on (250 ms, -15 dB): 'Hello?', one real answer, then silence",
        says=[Say("hello", "Hello?", at=0.8), Say("go_on", "Yes, go on.", after_turn=1, delay=1.2)],
        line=Line(echo_ms=250, echo_db=-15.0, noise_dbfs=-60.0), run_s=30.0, replies=[PITCH, SHORT],
        checks=("no_echo_as_caller", "no_phantom_them")),
    "waits": Scenario(
        "waits", "caller answers her question 1.5 s after she finishes",
        says=[Say("hello", "Hello?", at=0.8), Say("contractors", "Yes, I look after the contractors here. Go on.",
                                                  after_turn=1, delay=1.5)],
        line=Line(noise_dbfs=-60.0), run_s=16.0, replies=[SHORT],
        checks=("silent_until_answer", "answers_after_caller", "never_over_caller", "one_turn_per_line",
                "no_phantom_them")),
    "barge": Scenario(
        "barge", "caller barges in 1.5 s into her pitch",
        says=[Say("hello", "Hello?", at=0.8), Say("go_on", "Yes, go on.", after_turn=1, delay=1.0),
              Say("stop", "Sorry, can I just stop you there?", into_text=r"approved contractors", delay=1.5)],
        line=Line(noise_dbfs=-60.0), run_s=26.0, replies=[PITCH, SHORT],
        checks=("stops_on_barge_in", "never_over_caller", "history_only_what_was_heard", "no_phantom_them")),
    "backchannel": Scenario(
        "backchannel", "caller says 'Yeah.' 1.5 s into her pitch (not a barge-in)",
        says=[Say("hello", "Hello?", at=0.8), Say("go_on", "Yes, go on.", after_turn=1, delay=1.0),
              Say("yeah", "Yeah.", into_text=r"approved contractors", delay=1.5)],
        line=Line(noise_dbfs=-60.0), run_s=26.0, replies=[PITCH, SHORT],
        checks=("talks_through_backchannel", "no_phantom_them")),
    "barge_echo15": Scenario(
        "barge_echo15", "caller (-22 dBFS) barges in over her pitch while her echo comes back at -15 dB (250 ms)",
        says=[Say("hello", "Hello?", at=0.8), Say("go_on", "Yes, go on.", after_turn=1, delay=1.0),
              Say("stop", "Sorry, can I just stop you there?", into_text=r"approved contractors", delay=1.5)],
        line=Line(echo_ms=250, echo_db=-15.0, noise_dbfs=-60.0), run_s=26.0, replies=[PITCH, SHORT],
        checks=("stops_on_barge_in", "never_over_caller", "history_only_what_was_heard", "no_echo_as_caller",
                "no_phantom_them")),
    "barge_echo10": Scenario(
        "barge_echo10", "caller (-22 dBFS) barges in over her pitch while her echo comes back at -10 dB (150 ms)",
        says=[Say("hello", "Hello?", at=0.8), Say("go_on", "Yes, go on.", after_turn=1, delay=1.0),
              Say("stop", "Sorry, can I just stop you there?", into_text=r"approved contractors", delay=1.5)],
        line=Line(echo_ms=150, echo_db=-10.0, noise_dbfs=-55.0), run_s=26.0, replies=[PITCH, SHORT],
        checks=("stops_on_barge_in", "never_over_caller", "history_only_what_was_heard", "no_echo_as_caller",
                "no_phantom_them")),
    "bare_yes": Scenario(
        "bare_yes", "a bare 'Yes.' 0.8 s after her opening question",
        says=[Say("hello", "Hello?", at=0.8), Say("yes", "Yes.", after_turn=1, delay=0.8)],
        line=Line(noise_dbfs=-60.0), run_s=18.0, replies=[PITCH, SHORT],
        checks=("opening_said_once", "answers_after_caller", "on_with_the_call_after_yes", "one_turn_per_line",
                "no_phantom_them")),
    "goodbye": Scenario(
        "goodbye", "'No thanks, we're not interested. Bye.' after her opening, then the caller waits",
        says=[Say("hello", "Hello?", at=0.8), Say("no_bye", "No thanks, we're not interested. Bye.", after_turn=1,
                                                  delay=1.0)],
        line=Line(noise_dbfs=-60.0), run_s=40.0, replies=[PITCH, SHORT],
        checks=("answers_after_caller", "no_pitch_after_no", "ends_after_no", "no_phantom_them")),
    "pause": Scenario(
        "pause", "caller pauses 0.9 s mid-sentence: 'We do use a couple of firms, ... but only for the bigger blocks.'",
        says=[Say("hello", "Hello?", at=0.8),
              Say("pause_a", "We do use a couple of firms,", after_turn=1, delay=1.0),
              Say("pause_b", "but only for the bigger blocks.", after_clip="pause_a", delay=0.9)],
        line=Line(noise_dbfs=-60.0), run_s=20.0, replies=[SHORT, SHORT],
        checks=("waits_through_pause", "pause_one_turn", "answers_after_caller", "no_phantom_them")),
    # extra line conditions (not in the default set)
    "echo_strong": Scenario(
        "echo_strong", "strong echo (150 ms, -10 dB), callee silent after 'Hello?'",
        says=[Say("hello", "Hello?", at=0.8)], line=Line(echo_ms=150, echo_db=-10.0, noise_dbfs=-55.0), run_s=30.0,
        checks=("no_echo_as_caller", "no_phantom_them")),
    "echo_faint": Scenario(
        "echo_faint", "faint late echo (400 ms, -30 dB) + noise -50 dBFS, one answer",
        says=[Say("hello", "Hello?", at=0.8), Say("go_on", "Yes, go on.", after_turn=1, delay=1.2)],
        line=Line(echo_ms=400, echo_db=-30.0, noise_dbfs=-50.0), run_s=30.0, replies=[PITCH, SHORT],
        checks=("no_echo_as_caller", "no_phantom_them")),
}
DEFAULT_SET = ("silent", "hello", "echo", "echo_strong", "waits", "barge", "backchannel", "barge_echo15",
               "barge_echo10", "bare_yes", "goodbye", "pause")


# ---------------------------------------------------------------- the bench: ground truth of what was audible
class Bench:
    def __init__(self, sc: Scenario, voice: Voice | None = None, stt: str = "oracle"):
        np = _np()
        self.sc, self.voice, self.stt_kind = sc, voice or Voice(), stt
        self.t0: float | None = None                     # MEDIA_START (the answer)
        self.events: list[dict] = []
        self.rng = np.random.default_rng(1234)
        self.utts: dict[str, dict] = {}                  # key -> {'text', 'frames', 'words': [(f0, f1, word)]}
        self.frame_of: dict[bytes, tuple[str, int]] = {}  # hash of a 20 ms frame of Sarah's audio -> (utt, index)
        self.order: list[str] = []                       # utterance keys, as registered
        self.last_lab: tuple | None = None               # the last played frame's label (for continuation)
        self.in_frames: dict[bytes, int] = {}            # hash of a caller-input frame -> its index
        self.in_labels: list[dict] = []                  # per caller-input frame: what was in it
        self.clips = {s.clip: _gain_to(_trim(read_wav(FIXTURES / f"{s.clip}.wav")), sc.line.caller_dbfs)
                      for s in sc.says}
        self.pending = [dict(say=s, start=None) for s in sc.says]
        self.bridge = None
        self.hangup_at: float | None = None
        self.unplayed_at_hangup = 0.0
        self.lock = threading.Lock()

    # ---- time and events
    def now(self) -> float:
        return time.monotonic() - self.t0 if self.t0 is not None else -(1e-3)

    def ev(self, kind: str, **kw) -> None:
        if self.t0 is None and kind == "stt":
            return                                       # the agent's warm-up transcription (before any call)
        with self.lock:
            self.events.append({"t": round(self.now(), 3), "kind": kind, **kw})

    # ---- Sarah's utterances (as the TTS sent them): recognised again by content when they play
    def register(self, key: str, text: str, pcm: bytes) -> None:
        u = self.utts.setdefault(key, {"text": "", "frames": 0, "words": [], "pcm": bytearray()})
        if key not in self.order:
            self.order.append(key)
        u["pcm"] += pcm[: len(pcm) // FRAME_BYTES * FRAME_BYTES]
        f0 = u["frames"]
        n = len(pcm) // FRAME_BYTES
        for i in range(n):
            self.frame_of[_hash(pcm[i * FRAME_BYTES:(i + 1) * FRAME_BYTES])] = (key, f0 + i)
        words = re.findall(r"\S+", re.sub(r"\[[^\]]*\]", "", text))
        speech = max(1, n)
        for j, w in enumerate(words):
            a = f0 + int(j * speech / max(1, len(words)))
            b = f0 + int((j + 1) * speech / max(1, len(words)))
            u["words"].append((a, b, w))
        u["text"] = (u["text"] + " " + text).strip()
        u["frames"] = f0 + n

    def label(self, frame: bytes):
        """Which utterance / frame of Sarah's this played frame is: by exact content, else (a branch may change her
        level between the voice and the line: phone-audio's LevelMatch) by shape - cosine similarity with the frame
        expected next, or with the first frames of recent utterances. Call once per played frame, in order."""
        hit = self.frame_of.get(_hash(frame))
        if hit is None:
            hit = self._by_shape(frame)
        self.last_lab = hit
        return hit

    def _ref(self, key: str, idx: int):
        u = self.utts.get(key)
        if not u or idx < 0 or (idx + 1) * FRAME_BYTES > len(u["pcm"]):
            return None
        np = _np()
        return np.frombuffer(bytes(u["pcm"][idx * FRAME_BYTES:(idx + 1) * FRAME_BYTES]), dtype=np.int16).astype(float)

    def _by_shape(self, frame: bytes):
        np = _np()
        x = np.frombuffer(frame, dtype=np.int16).astype(float)
        nx = float(np.sqrt((x * x).sum()))
        cands = []
        if self.last_lab is not None:
            cands.append((self.last_lab[0], self.last_lab[1] + 1))
        for k in self.order[-12:]:
            cands += [(k, i) for i in range(4)]
        for key, idx in cands:
            ref = self._ref(key, idx)
            if ref is None:
                continue
            nr = float(np.sqrt((ref * ref).sum()))
            if self.last_lab is not None and (key, idx) == (self.last_lab[0], self.last_lab[1] + 1) and \
                    nx < 40 * math.sqrt(len(x)) and nr < 40 * math.sqrt(len(x)):
                return key, idx                          # a quiet frame where the utterance carries on
            if nx > 0 and nr > 0 and float((x * ref).sum()) / (nx * nr) > 0.97:
                return key, idx
        return None

    def words_upto(self, key: str, frame_idx: int) -> list[str]:
        """The words of utterance `key` fully played once frame `frame_idx` has played."""
        u = self.utts.get(key)
        if not u:
            return []
        return [w for a, b, w in u["words"] if b <= frame_idx + 1]


class FakeAsterisk:
    """Asterisk's chan_websocket as pipecat-asterisk sees it (a starlette WebSocket): MEDIA_START, then a 20 ms
    caller frame per tick in real time; Sarah's binary audio goes into a buffer that plays one frame per tick (what
    plays is what the caller hears, and what echoes back); FLUSH_MEDIA empties it; HANGUP ends the call."""

    def __init__(self, bench: Bench):
        from starlette.websockets import WebSocketState
        self.b = bench
        self.client_state = self.application_state = WebSocketState.CONNECTED
        self._State = WebSocketState
        self.query_params = {"token": "callbench", "amd": ""}
        self.headers = {"sec-websocket-protocol": "media"}
        self.remote = bytearray()                        # Asterisk's media buffer (unplayed audio)
        self.k = 0                                       # caller frames sent
        self.started = False
        self.closed = False
        self.echo_line: list = []                        # played frames (or None), newest last
        self.cur: tuple | None = None                    # (utt key, first frame idx, start t) of what plays now
        self.last_idx: int | None = None
        self.turns = 0                                   # Sarah's turns (audio runs, gaps < TURN_GAP_S)
        self.turn_start: float | None = None
        self.turn_end: float | None = None
        self.quiet_frames = 0
        self.t_next = None

    TURN_GAP_S = 0.6

    # ---- starlette WebSocket surface
    async def accept(self, subprotocol=None):
        return None

    async def receive(self):
        b = self.b
        if not self.started:
            self.started = True
            b.t0 = time.monotonic()
            self.t_next = b.t0
            self.inq: asyncio.Queue = asyncio.Queue()
            self.clock = asyncio.ensure_future(self._clock())
            b.ev("answer", note="MEDIA_START (slin16, ptime 20)")
            return {"type": "websocket.receive", "text": json.dumps(
                {"event": "MEDIA_START", "connection_id": "bench", "channel": "bench", "format": "slin16",
                 "optimal_frame_size": FRAME_BYTES, "ptime": 20})}
        frame = await self.inq.get()
        if frame is None:
            self.inq.put_nowait(None)
            return {"type": "websocket.disconnect", "code": 1000}
        return {"type": "websocket.receive", "bytes": frame}

    async def _clock(self):
        """Asterisk's own clock: plays Sarah's buffer and sends the caller's audio every 20 ms, whether or not the
        agent is reading (after the agent's EndFrame it stops reading; the line still plays until HANGUP)."""
        b = self.b
        try:
            while True:
                if self.closed or b.hangup_at is not None:
                    break
                if b.now() >= b.sc.run_s:
                    b.ev("caller_hangs_up", note=f"scenario time {b.sc.run_s:.0f} s")
                    self._end_cur(cut=bool(self.remote))
                    self.closed = True
                    break
                self.t_next += FRAME_S
                delay = self.t_next - time.monotonic()
                if delay > 0:
                    await asyncio.sleep(delay)
                self.inq.put_nowait(self._tick())
        finally:
            self.inq.put_nowait(None)

    async def send_bytes(self, data: bytes):
        self.remote += data

    async def send_text(self, data: str):
        try:
            cmd = str(json.loads(data).get("command") or "")
        except ValueError:
            cmd = str(data).split(" ")[0]
        if cmd == "FLUSH_MEDIA":
            self.b.ev("flush", unplayed_s=round(len(self.remote) / 2 / RATE, 2))
            self.remote.clear()
            self._end_cur(cut=True)
        elif cmd == "HANGUP":
            self.b.hangup_at = self.b.now()
            self.b.unplayed_at_hangup = len(self.remote) / 2 / RATE
            self.b.ev("hangup", unplayed_s=round(self.b.unplayed_at_hangup, 2))
            self._end_cur(cut=bool(self.remote))
        elif cmd and cmd != "GET_STATUS":
            self.b.ev("command", cmd=cmd)

    async def send_json(self, data):
        await self.send_text(json.dumps(data))

    async def close(self, code: int = 1000, reason=None):
        self.closed = True
        self.client_state = self.application_state = self._State.DISCONNECTED

    # ---- one 20 ms tick: play a frame of Sarah, build the caller's frame
    def _tick(self) -> bytes:
        np = _np()
        b, line = self.b, self.b.sc.line
        now = b.now()
        played = None
        if len(self.remote) >= FRAME_BYTES:
            played = bytes(self.remote[:FRAME_BYTES])
            del self.remote[:FRAME_BYTES]
        elif self.remote:                                # a partial tail plays padded
            played = bytes(self.remote) + bytes(FRAME_BYTES - len(self.remote))
            self.remote.clear()
        plab = self._track_play(played, now)
        self.echo_line.append((played, plab) if played is not None else None)
        if len(self.echo_line) > 64:
            del self.echo_line[0]
        out = np.zeros(FRAME_BYTES // 2, dtype=np.float64)
        lab: dict = {}
        if line.echo_ms is not None:
            d = int(round(line.echo_ms / 1000 / FRAME_S))
            if len(self.echo_line) > d and self.echo_line[-1 - d] is not None:
                e, elab = self.echo_line[-1 - d]
                out += np.frombuffer(e, dtype=np.int16) * (10 ** (line.echo_db / 20.0))
                lab["echo"] = elab
        for p in b.pending:                              # the caller's scripted lines
            s = p["say"]
            if p["start"] is None:
                due = self._due(p, now)
                if due is not None and now >= due:
                    p["start"] = now
                    p["k0"] = self.k
                    pcm = b.clips[s.clip]
                    b.ev("caller_start", clip=s.clip, text=s.text, dur=round(len(pcm) / 2 / RATE, 2))
            if p["start"] is not None and not p.get("ended"):
                pcm = b.clips[s.clip]
                off = (self.k - p["k0"]) * FRAME_BYTES
                if off < len(pcm):
                    seg = pcm[off:off + FRAME_BYTES]
                    a = np.frombuffer(seg, dtype=np.int16).astype(np.float64)
                    out[: len(a)] += a
                    lab["caller"] = (s.clip, off // FRAME_BYTES, len(pcm) // FRAME_BYTES)
                else:
                    p["ended"] = True
                    p["ended_at"] = now
                    b.ev("caller_end", clip=s.clip, text=s.text)
        if line.noise_dbfs is not None:
            out += b.rng.standard_normal(len(out)) * (32768 * 10 ** (line.noise_dbfs / 20.0))
        else:
            out += b.rng.integers(-1, 2, size=len(out))
        frame = np.clip(np.round(out), -32768, 32767).astype(np.int16).tobytes()
        b.in_frames[_hash(frame)] = self.k
        b.in_labels.append(lab)
        self.k += 1
        return frame

    def _due(self, p: dict, now: float):
        """When this line is due (None: not yet known). Once known it stays (the caller answers even if Sarah adds a
        'Mm-hm.' meanwhile)."""
        s = p["say"]
        if p.get("due") is not None:
            return p["due"]
        if s.at is not None:
            p["due"] = s.at
        elif s.after_turn is not None:
            if self.turns == s.after_turn and self.cur is None and self.turn_end is not None and \
                    self.quiet_frames * FRAME_S >= min(self.TURN_GAP_S, s.delay):
                p["due"] = self.turn_end + s.delay
        elif s.after_clip is not None:
            prev = next((q for q in self.b.pending if q["say"].clip == s.after_clip), None)
            if prev is not None and prev.get("ended_at") is not None:
                p["due"] = prev["ended_at"] + s.delay
        elif s.into_text is not None and self.cur is not None:
            u = self.b.utts.get(self.cur[0], {})
            if re.search(s.into_text, u.get("text", ""), re.I):
                p["due"] = self.cur[2] + s.delay
        return p.get("due")

    def _track_play(self, played: bytes | None, now: float) -> None:
        b = self.b
        lab = b.label(played) if played is not None else None
        if played is None:
            b.last_lab = None
        audible = played is not None and (lab is not None or dbfs(played) > -55)
        if not audible:
            self.quiet_frames += 1
            if self.cur is not None:
                self._end_cur()
            return lab
        if self.quiet_frames * FRAME_S >= self.TURN_GAP_S or self.turn_start is None:
            self.turns += 1
            self.turn_start = now
        self.quiet_frames = 0
        self.turn_end = now + FRAME_S
        key, idx = lab if lab else ("?", 0)
        if self.cur is None or self.cur[0] != key or (self.last_idx is not None and idx != self.last_idx + 1):
            if self.cur is not None:
                self._end_cur()
            self.cur = (key, idx, now)
            u = b.utts.get(key, {})
            b.ev("play_start", utt=key, text=u.get("text", "(unrecognised audio)"), from_frame=idx)
        self.last_idx = idx
        return lab

    def _end_cur(self, cut: bool = False) -> None:
        if self.cur is None:
            return
        key, first, t = self.cur
        b = self.b
        u = b.utts.get(key, {})
        last = self.last_idx if self.last_idx is not None else first
        total = u.get("frames", 0)
        heard = b.words_upto(key, last)
        b.ev("play_end", utt=key, started=round(t, 3), frames=last - first + 1, of=total,
             cut=bool(cut or (total and last + 1 < total - 2)), heard=" ".join(heard))
        self.cur, self.last_idx = None, None


# ---------------------------------------------------------------- the voice: real Pipecat v4 dialogue service, fake socket
class FakeTTD:
    """ElevenLabs' Text to Dialogue multi-stream websocket, as Pipecat's ElevenLabsDialogueTTSService uses it: a
    context's text is spoken FIRST_AUDIO_S after it arrives, its audio sent in CHUNK_S pieces SPEEDUP x faster than
    real time; close_context -> the rest, then is_final."""
    FIRST_AUDIO_S = 0.08
    CHUNK_BYTES = 7680                                   # 0.24 s (a whole number of 40 ms chunks)
    SPEEDUP = 4.0

    def __init__(self, bench: Bench):
        from websockets.protocol import State
        self.b, self._State, self.state = bench, State, State.OPEN
        self.q: asyncio.Queue = asyncio.Queue()
        self.ctx: dict[str, dict] = {}

    async def send(self, data):
        msg = json.loads(data)
        if msg.get("close_socket"):
            await self.close()
            return
        cid = msg.get("context_id")
        if not cid or cid == "keepalive" or msg.get("keep_alive"):
            return
        c = self.ctx.get(cid)
        if c is None:
            if "voices" not in msg:
                return
            c = self.ctx[cid] = {"q": asyncio.Queue(), "n": 0}
            c["task"] = asyncio.ensure_future(self._speak(cid, c))
        for inp in msg.get("inputs") or []:
            if str(inp.get("text") or "").strip():
                c["q"].put_nowait(str(inp["text"]))
        if msg.get("close_context"):
            c["q"].put_nowait(None)

    async def _speak(self, cid: str, c: dict) -> None:
        b = self.b
        while True:
            text = await c["q"].get()
            if text is None:
                break
            c["n"] += 1
            key = f"s{cid[:6]}"
            t = time.monotonic()
            b.ev("tts_text", utt=key, text=text.strip())
            pcm = _pad_align(await asyncio.to_thread(b.voice.pcm, text), seed=hash(text) & 0xFFFF)
            b.register(key, text.strip(), pcm)
            await asyncio.sleep(max(0.0, self.FIRST_AUDIO_S - (time.monotonic() - t)))
            for i in range(0, len(pcm), self.CHUNK_BYTES):
                chunk = pcm[i:i + self.CHUNK_BYTES]
                await self.q.put(json.dumps({"context_id": cid, "audio": base64.b64encode(chunk).decode()}))
                await asyncio.sleep(len(chunk) / 2 / RATE / self.SPEEDUP)
        await self.q.put(json.dumps({"context_id": cid, "is_final": True}))

    def __aiter__(self):
        return self

    async def __anext__(self):
        m = await self.q.get()
        if m is None:
            raise StopAsyncIteration
        return m

    async def recv(self):
        return await self.__anext__()

    async def ping(self):
        return None

    async def close(self, *a, **k):
        if self.state is not self._State.CLOSED:
            self.state = self._State.CLOSED
            for c in self.ctx.values():
                c["task"].cancel()
            self.q.put_nowait(None)

    async def wait_closed(self):
        return None


def bench_voice(cfg: dict, ctx=None):
    """The call's voice as on a real call when v4 is picked (agent.dialogue_tts's lead voice: dialogue_watchdog +
    spoken_voice around Pipecat's ElevenLabsDialogueTTSService), its socket FakeTTD."""
    from pipecat.services.elevenlabs.dialogue.tts import ElevenLabsDialogueTTSService

    from . import agent

    class BenchDialogueTTS(ElevenLabsDialogueTTSService):
        async def _websocket_connect(self, uri, **kw):
            return FakeTTD(BENCH)
    D = agent.dialogue_watchdog(BenchDialogueTTS)
    S = D.Settings
    model = "eleven_v4_turbo"
    return agent.spoken_voice(D, cfg, tts_model=model, api_key="callbench-no-key", sample_rate=RATE,
                              settings=S(**agent._only_known(S, {"voice": "callbench-voice", "model": model})))


# ---------------------------------------------------------------- hearing: whisper's model -> an oracle
class _OSeg:
    def __init__(self, text: str, nsp: float):
        self.text, self.no_speech_prob = text, nsp
        self.avg_logprob, self.compression_ratio, self.start, self.end = -0.3, 1.2, 0.0, 1.0


class OracleWhisper:
    """faster_whisper.WhisperModel's surface. Knows, from the bench's record of every caller frame, what audio a
    segment holds: the caller's line -> its words (cut short if only part was in the segment); echo of Sarah -> the
    words of hers that echoed (whisper transcribes an echo as speech); noise alone -> ' you' at no-speech 0.7 (the
    hallucination agent.phantom drops). Takes about as long as base.en on the VPS (~0.6 s + 0.2 s per second)."""
    supported_languages = ["en"]

    def __init__(self, *a, **k):
        pass

    def transcribe(self, audio, **kw):
        np = _np()
        b = BENCH
        pcm = np.clip(np.round(np.asarray(audio, dtype=np.float32) * 32768.0), -32768, 32767).astype(np.int16).tobytes()
        dur = len(pcm) / 2 / RATE
        text, src = oracle_text(b, find_frames(b, pcm))
        if text:
            nsp = 0.1 if src.startswith("caller") or (b.sc.line.echo_db >= -25) else 0.5
            segs = [_OSeg(" " + text, nsp)]
        else:
            segs = [_OSeg(" you", 0.7)]
            src = src if src != "none" else "noise"
        time.sleep(min(2.0, 0.6 + 0.2 * dur))
        b.ev("stt", text=text or "(you: noise)", src=src, audio_s=round(dur, 2))
        return iter(segs), {"language": "en"}


def find_frames(b: Bench, pcm: bytes) -> list[int]:
    """Every 20 ms of the caller's line that reached speech-to-text unchanged, wherever it sits in the audio (a
    branch may silence parts - her echo - or replay a barge-in's start: frame boundaries can move). Indices, sorted."""
    if len(pcm) == FRAME_BYTES:
        k = b.in_frames.get(_hash(pcm))
        if k is not None:
            return [k]
    found: set = set()
    for off in range(0, FRAME_BYTES, 2):
        for pos in range(off, len(pcm) - FRAME_BYTES + 1, FRAME_BYTES):
            k = b.in_frames.get(_hash(pcm[pos:pos + FRAME_BYTES]))
            if k is not None:
                found.add(k)
    return sorted(found)


def oracle_text(b: Bench, frames) -> tuple[str, str]:
    """What a speech-to-text would make of these caller-line frames: the caller's words (cut short if only part of
    a line is there), else the words of Sarah's that echoed, else nothing. (text, source)."""
    labels = [b.in_labels[k] for k in sorted(set(frames)) if k < len(b.in_labels)]
    callers: dict = {}
    echo: dict = {}
    for lab in labels:
        if "caller" in lab:
            c, i, tot = lab["caller"]
            callers.setdefault(c, set()).add(i)
            callers[c].add(-tot - 1)
        if lab.get("echo"):
            key, idx = lab["echo"]
            echo.setdefault(key, set()).add(idx)
    parts = []
    for c, idxs in callers.items():
        tot = -min(idxs) - 1
        got = sorted(i for i in idxs if i >= 0)
        say = next(s for s in b.sc.says if s.clip == c)
        words = say.text.split()
        if len(got) / max(1, tot) >= 0.6:
            parts.append(say.text)
        else:
            lo = int(got[0] / max(1, tot) * len(words))
            hi = max(lo + 1, int(math.ceil((got[-1] + 1) / max(1, tot) * len(words))))
            parts.append(" ".join(words[lo:hi]))
    if parts:
        return " ".join(parts).strip(), "caller:" + ",".join(callers)
    for key, idxs in echo.items():
        u = b.utts.get(key)
        if not u:
            continue
        lo, hi = min(idxs), max(idxs)
        ws = [w for a, z, w in u["words"] if z > lo and a <= hi]
        if ws:
            parts.append(" ".join(ws))
    if parts:
        return " ".join(parts).strip(), "echo"
    return "", "none"


class FakeScribe:
    """ElevenLabs Scribe v2 Realtime as Pipecat's ElevenLabsRealtimeSTTService uses it (manual commit): every audio
    chunk is heard; while there is speech since the last commit a partial_transcript comes every PARTIAL_EVERY_S (the
    words so far); a commit (the VAD's 'stopped') -> committed_transcript COMMIT_S later. Words from the oracle."""
    PARTIAL_EVERY_S = 0.25
    COMMIT_S = 0.3

    def __init__(self, bench: Bench, uri: str = ""):
        from websockets.protocol import State
        self.b, self._State, self.state = bench, State, State.OPEN
        self.ts = "include_timestamps=true" in uri or "include_language_detection=true" in uri
        self.q: asyncio.Queue = asyncio.Queue()
        self.q.put_nowait(json.dumps({"message_type": "session_started", "session_id": "callbench"}))
        self.frames: list[int] = []
        self.last_partial = ""
        self.task = asyncio.ensure_future(self._partials())

    async def send(self, data):
        msg = json.loads(data)
        if msg.get("message_type") != "input_audio_chunk":
            return
        if msg.get("audio_base_64"):
            self.frames += find_frames(self.b, base64.b64decode(msg["audio_base_64"]))
        if msg.get("commit"):
            frames, self.frames, self.last_partial = self.frames, [], ""
            asyncio.ensure_future(self._commit(frames))

    async def _commit(self, frames):
        await asyncio.sleep(self.COMMIT_S)
        text, src = oracle_text(self.b, frames)
        self.b.ev("stt", text=text or "(nothing)", src=src if text else "noise", audio_s=round(len(frames) * FRAME_S, 2),
                  via="scribe commit")
        kind = "committed_transcript_with_timestamps" if self.ts else "committed_transcript"
        await self.q.put(json.dumps({"message_type": kind, "text": text, "language_code": "en",
                                     **({"words": []} if self.ts else {})}))

    async def _partials(self):
        while self.state is not self._State.CLOSED:
            await asyncio.sleep(self.PARTIAL_EVERY_S)
            if not self.frames:
                continue
            text, src = oracle_text(self.b, self.frames)
            if text and text != self.last_partial:
                self.last_partial = text
                self.b.ev("stt_partial", text=text, src=src)
                await self.q.put(json.dumps({"message_type": "partial_transcript", "text": text}))

    def __aiter__(self):
        return self

    async def __anext__(self):
        m = await self.q.get()
        if m is None:
            raise StopAsyncIteration
        return m

    async def recv(self):
        return await self.__anext__()

    async def ping(self):
        return None

    async def close(self, *a, **k):
        if self.state is not self._State.CLOSED:
            self.state = self._State.CLOSED
            self.task.cancel()
            self.q.put_nowait(None)

    async def wait_closed(self):
        return None


def install_scribe(hearing) -> None:
    """Calls hear through Scribe (as live since release 1702): hearing.choice picks it, its socket is FakeScribe."""
    from pipecat.services.elevenlabs.stt import ElevenLabsRealtimeSTTService

    async def connect(self, uri, **kw):
        return FakeScribe(BENCH, uri)
    ElevenLabsRealtimeSTTService._websocket_connect = connect
    hearing.choice = lambda *a, **k: {"provider": "scribe", "why": "call bench (fake Scribe socket)"}
    real_key = hearing.key
    hearing.key = lambda env=None, provider="deepgram": "callbench-no-key" if provider == "scribe" else \
        real_key(env, provider)


def install_oracle() -> None:
    import types
    m = types.ModuleType("faster_whisper")
    m.WhisperModel = OracleWhisper
    u = types.ModuleType("faster_whisper.utils")
    u._MODELS = {}
    m.utils = u
    sys.modules["faster_whisper"] = m
    sys.modules["faster_whisper.utils"] = u


# ---------------------------------------------------------------- the model: scripted
class ScriptedLLM:
    def __init__(self, replies, opening: str = OPENING, first_s: float = 0.75, per_word_s: float = 0.02):
        self.replies, self.opening, self.first_s, self.per_word_s = list(replies or []), opening, first_s, per_word_s
        self.calls = 0

    def __call__(self, system, user):
        self.calls += 1
        if "Say your opening now" in str(user):
            return self.opening
        text = self.replies.pop(0) if self.replies else SHORT

        def stream():
            time.sleep(self.first_s)
            for w in text.split(" "):
                yield w + " "
                time.sleep(self.per_word_s)
        return stream()


# ---------------------------------------------------------------- one scenario through agent._run
class _Done(Exception):
    pass


def _bench_ctx(tmp: Path):
    os.environ["LEADBOT_DATA_DIR"] = str(tmp / "run")
    os.environ["DRY_RUN"] = "1"
    for k in list(os.environ):
        if k.startswith(("ELEVENLABS", "DEEPGRAM", "CARTESIA", "LLM_", "TELEGRAM_", "OUTREACH_", "SALES_")):
            os.environ.pop(k, None)
    from ..context import build_context
    from . import calls
    ctx = build_context()
    calls.ensure(ctx.db)
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, what_they_do, who, consent_source, consent_date, "
                        "line, test, state, imported_at, imported_by, team_briefed, team_briefed_source) "
                        "VALUES (?,?,?,?,?,date('now'),?,?,?,datetime('now'),?,?,?)",
                        ("+440000000001", "Bench Test Ltd", "Block management", "office manager", "call bench (no call)",
                         "test", 1, "ok", "callbench", 1, "callbench"))
    call_id = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) "
                            "VALUES (?,?,?,?,?,datetime('now'))", (cid, "callbench", "sip", 1, "dialing"))
    return ctx, call_id


def run_scenario(name: str, stt: str = "oracle", voice: Voice | None = None, overrides: dict | None = None) -> dict:
    """One scenario through the real agent._run (in this process: run it in its own process, the patches stay)."""
    global BENCH
    import logging
    sc = SCENARIOS[name]
    ok, why = runtime()
    if not ok:
        return {"scenario": name, "skipped": why}
    if stt in ("oracle", "scribe") or not _real_whisper():
        install_oracle()                                 # whisper's model (also Scribe's fallback) -> the oracle
        stt = stt if stt == "scribe" else "oracle"
    b = Bench(sc, voice, stt)
    BENCH = b
    logging.basicConfig(level=logging.WARNING)
    from . import agent, session as S
    llm = ScriptedLLM(sc.replies)
    tmp = Path(tempfile.mkdtemp(prefix="leadbot-callbench-"))
    try:
        ctx, call_id = _bench_ctx(tmp)
        if overrides:
            _override(ctx, overrides)
        S.make_llm = lambda c: llm                       # every CallSession of this call gets the stand-in
        pre = S.CallSession(ctx, call_id, llm=llm)       # the dialler prepares the natural opening while it rings
        try:
            pre.prepare_opening()
        except Exception as e:                           # noqa: BLE001
            b.ev("note", text=f"prepare_opening: {type(e).__name__}")
        _prewarm(b, ctx, sc)
        if stt == "scribe":
            from . import hearing
            install_scribe(hearing)
        _hook(b, agent, S)
        import leadbot.context as C
        C.build_context = lambda *a, **k: ctx
        from . import credits as K
        K.refresh_in_background = lambda *a, **k: False
        from pipecat_asterisk import AsteriskWebsocketTransport
        agent.selftest = lambda: []
        agent.prewarm_voice = lambda *a, **k: None
        agent.stt_autoselect = lambda *a, **k: None
        agent.dialler_round = lambda *a, **k: None
        agent.tts_service = bench_voice
        agent.resolve_transport = lambda configured=None: ("callbench", AsteriskWebsocketTransport)
        acks = {t: _pad_align(b.voice.pcm(t), seed=i + 77) for i, t in enumerate((*agent.ACK_PHRASES,
                                                                                  agent.HOLD_PHRASE))}
        try:                                             # a branch that levels the clips (phone-audio): the same here
            from .phoneaudio import normalise_clip
            from .calls import cfg as _vcfg
            acks = {t: _pad_align(normalise_clip(p, _vcfg(ctx)), seed=i + 177) for i, (t, p) in enumerate(acks.items())}
        except ImportError:
            pass
        agent.ack_clips = lambda cfg, *a, **k: dict(acks)
        for t, p in acks.items():
            b.register(f"ack:{t}", t, p)

        async def no_events(*a, **k):
            await asyncio.Event().wait()
        agent.ari_events = no_events
        result: dict = {}

        async def serve(transport_cls, on_call, host, port, **kw):
            fake = FakeAsterisk(b)
            try:
                await asyncio.wait_for(on_call(transport_cls(websocket=fake), {"token": "callbench", "amd": None}),
                                       timeout=sc.run_s + 30)
            except asyncio.TimeoutError:
                result["timeout"] = True
            raise _Done()
        agent.serve_asterisk = serve
        try:
            agent._run()
        except _Done:
            pass
        except BaseException as e:                       # noqa: BLE001 - reported, never hidden
            if not isinstance(e, _Done) and type(e).__name__ != "_Done":
                result["error"] = f"{type(e).__name__}: {str(e)[:200]}"
        row = ctx.db.one("SELECT transcript, metrics, outcome FROM voice_calls WHERE id=?", (call_id,))
        tr = json.loads((row["transcript"] if row else None) or "[]")
        metrics = json.loads((row["metrics"] if row else None) or "{}")
        out = {"scenario": name, "title": sc.title, "stt": stt, "voice": b.voice.kind, "events": b.events,
               "transcript": tr, "outcome": row["outcome"] if row else None, "metrics": _metrics_of(metrics),
               "still_there_s": getattr(b.bridge, "still_there_s", None), "line": sc.line.__dict__,
               "barge_hold_s": _barge_hold(agent, ctx), **result}
        out["checks"] = evaluate(out, sc)
        out["passed"] = all(c["ok"] for c in out["checks"]) and "error" not in out and "timeout" not in out
        return out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _prewarm(b: Bench, ctx, sc: Scenario) -> None:
    """Synthesise the lines she is likely to say before the call (flite takes ~0.2 s a line: that time is the
    stand-in's, not the voice's), as written and as the voice's text transform sends them."""
    from . import script
    lines = [OPENING, script.STILL_THERE, script.GOODBYE, script.close(ctx.limits), script.FALLBACK, *sc.replies]
    try:
        lines.append(script.opening(True))
        lines.append(f"{script.close(ctx.limits)} {script.GOODBYE}")
    except Exception:                                    # noqa: BLE001
        pass
    try:
        from .naturalness import speak_text
        lines += [speak_text(x) for x in list(lines)]
    except Exception:                                    # noqa: BLE001
        pass
    from .naturalness import split_sentences
    for x in list(lines):
        try:
            lines += split_sentences(x + " ")[0]
        except Exception:                                # noqa: BLE001
            pass
    for x in dict.fromkeys(lines):
        try:
            b.voice.pcm(x)
        except Exception:                                # noqa: BLE001
            pass


def _real_whisper() -> bool:
    try:
        from faster_whisper import WhisperModel  # noqa: F401
        from . import agent
        return agent.whisper_cached("base.en")
    except Exception:                                    # noqa: BLE001
        return False


def _override(ctx, overrides: dict) -> None:
    from . import calls
    base = calls.cfg

    def cfg(c):
        return {**base(c), **overrides}
    calls.cfg = cfg


def _barge_hold(agent, ctx) -> float:
    """The code's own rule for how long a caller talks over Sarah before she stops: the VAD's start delay + the
    bridge's BARGE_IN_S (0 if a branch removed it)."""
    from .calls import cfg
    from .naturalness import pipeline_settings
    try:
        vs = float(pipeline_settings(cfg(ctx))["vad_start_s"])
    except Exception:                                    # noqa: BLE001
        vs = 0.2
    return round(vs + float(getattr(agent, "BARGE_IN_S", 0.0) or 0.0), 2)


def _metrics_of(m: dict) -> dict:
    keep = ("speech_segments", "transcripts", "stt_dropped_no_speech", "barge_ins", "still_there_count", "acks",
            "holds", "reply_gaps_s", "first_word_ms", "sarah_talk_s", "caller_talk_s", "caller_dbfs_p50",
            "caller_dbfs_p95", "turn_detector", "problems")
    return {k: m[k] for k in keep if k in m}


def _hook(b: Bench, agent, S) -> None:
    """Watch, never change: the transcript as written, and the bridge's view of who is speaking."""
    say = S.CallSession._say

    def _say(self, who, text, note=None):
        b.ev("say", who=who, text=str(text or ""), note=note)
        return say(self, who, text, note=note)
    S.CallSession._say = _say
    init = agent.TurnBridge.__init__

    def __init__(self, *a, **k):
        init(self, *a, **k)
        b.bridge = self
    agent.TurnBridge.__init__ = __init__
    for fn in ("vad_started", "vad_stopped", "audio_started", "audio_stopped", "media_started", "mark_opened"):
        orig = getattr(agent.TurnBridge, fn, None)
        if orig is None:
            continue

        def wrap(orig=orig, fn=fn):
            def w(self, *a, **k):
                r = orig(self, *a, **k)
                b.ev("bridge", fn=fn, ret=r if isinstance(r, bool) else None)
                return r
            return w
        setattr(agent.TurnBridge, fn, wrap())


# ---------------------------------------------------------------- checks (on what was audible, not on what code thinks)
def _plays(out: dict) -> list[dict]:
    """Sarah's audible utterances: [{utt, text, start, end, cut, heard, frames, of}]."""
    starts: dict = {}
    res = []
    for e in out["events"]:
        if e["kind"] == "play_start":
            starts[e["utt"]] = e
        elif e["kind"] == "play_end":
            s = starts.pop(e["utt"], None)
            res.append({"utt": e["utt"], "text": (s or {}).get("text", ""), "start": e["started"], "end": e["t"],
                        "cut": e["cut"], "heard": e["heard"], "frames": e["frames"], "of": e["of"]})
    for k, s in starts.items():                          # still playing when the call ended
        res.append({"utt": k, "text": s.get("text", ""), "start": s["t"], "end": None, "cut": True, "heard": "",
                    "frames": 0, "of": 0})
    return sorted(res, key=lambda p: p["start"])


def _run_at(plays: list[dict], t: float, gap: float = 0.2) -> dict | None:
    """Sarah's continuous audible run (gaps < `gap`) going on at time t: {'start', 'end', 'plays'}."""
    runs: list[dict] = []
    for p in plays:
        if runs and runs[-1]["end"] is not None and p["start"] - runs[-1]["end"] < gap:
            runs[-1]["end"] = p["end"]
            runs[-1]["plays"].append(p)
        else:
            runs.append({"start": p["start"], "end": p["end"], "plays": [p]})
    for r in runs:
        if r["start"] <= t and (r["end"] is None or r["end"] > t):
            r["plays"] = [p for p in r["plays"] if p["end"] is None or p["end"] > t]
            return r
    return None


def _caller(out: dict) -> list[dict]:
    res, cur = [], {}
    for e in out["events"]:
        if e["kind"] == "caller_start":
            cur[e["clip"]] = {"clip": e["clip"], "text": e["text"], "start": e["t"], "end": e["t"] + e["dur"]}
            res.append(cur[e["clip"]])
        elif e["kind"] == "caller_end" and e["clip"] in cur:
            cur[e["clip"]]["end"] = e["t"]
    return res


def _them(out: dict) -> list[dict]:
    """The caller turns written to the transcript, each with what speech-to-text heard it from."""
    stts = [e for e in out["events"] if e["kind"] == "stt"]
    res = []
    for e in out["events"]:
        if e["kind"] == "say" and e["who"] == "them":
            src = next((s["src"] for s in reversed(stts) if s["t"] <= e["t"] + 0.05 and
                        _norm(s["text"]) and _norm(s["text"]) in _norm(e["text"])), None)
            clips = []
            if src is None:                                  # real whisper: match the caller's lines by words
                clips = [c["clip"] for c in _caller(out) if _overlap(e["text"], c["text"]) >= 0.5]
                src = "caller" if clips else "unknown"
            elif src.startswith("caller:"):
                src, clips = "caller", src.split(":", 1)[1].split(",")
            res.append({"t": e["t"], "text": e["text"], "src": src, "clips": clips})
    return res


def _norm(s: str) -> str:
    return " ".join(re.findall(r"[a-z0-9']+", str(s or "").lower().replace("-", "")))


def _overlap(a: str, b: str) -> float:
    wa, wb = set(_norm(a).split()), set(_norm(b).split())
    return len(wa & wb) / max(1, len(wa))


def _is(p: dict, what: str) -> bool:
    t = _norm(p["text"])
    if what == "still":
        return "still there" in t
    if what == "close":
        return "sales" in t or "constfix dot co dot uk" in t or "reach us" in t or "goodbye" in t
    if what == "ack":
        return p["utt"].startswith("ack:")
    return False


def evaluate(out: dict, sc: Scenario) -> list[dict]:
    plays, caller, them = _plays(out), _caller(out), _them(out)
    res = []

    def check(name, ok, detail):
        res.append({"name": name, "ok": bool(ok), "detail": detail})
    for name in sc.checks:
        if name == "opens_within_2s":
            first = plays[0]["start"] if plays else None
            check("opens within ~2 s of the answer", first is not None and first <= 2.2,
                  f"first audio at {first:.2f} s" if first is not None else "she never spoke")
        elif name == "still_there_once_after_real_silence":
            st = [p for p in plays if _is(p, "still")]
            gaps = []
            for p in st:
                prev = [q for q in plays if q["end"] is not None and q["end"] <= p["start"] + 1e-6 and q is not p]
                gaps.append(round(p["start"] - max(q["end"] for q in prev), 2) if prev else None)
            need = float(out.get("still_there_s") or 6.0)
            ok = len(st) <= 1 and all(g is not None and g >= need - 0.25 for g in gaps)
            check("still-there at most once, after >= still_there_s of real silence", ok,
                  f"said {len(st)}x; silence before each (from her playback end): {gaps} s (still_there_s {need})")
        elif name == "closes_politely":
            cl = [p for p in plays if _is(p, "close")]
            hung = next((e for e in out["events"] if e["kind"] == "hangup"), None)
            full = bool(cl) and not cl[-1]["cut"]
            unplayed = hung["unplayed_s"] if hung else None
            ok = bool(cl) and hung is not None and full and (unplayed or 0) <= 0.3
            check("closes politely (close fully heard, then hangs up)", ok,
                  f"close heard: {'yes' if cl else 'no'}{' (cut off)' if cl and not full else ''}; hangup: "
                  f"{'%.1f s' % hung['t'] if hung else 'none'}; unplayed at hangup {unplayed} s")
        elif name == "no_phantom_them":
            real = [t for t in them if t["src"] == "caller"]
            ph = [t for t in them if t["src"] != "caller"]
            check("no phantom caller turns", not ph,
                  f"{len(real)} real, {len(ph)} phantom: " + "; ".join(f"{t['t']:.1f}s '{t['text']}' ({t['src']})"
                                                                      for t in ph)[:400])
        elif name == "opens_after_hello_not_over_it":
            hello = caller[0] if caller else None
            op = plays[0] if plays else None
            ok = bool(hello and op and op["start"] >= hello["end"] - 0.02 and op["start"] <= hello["end"] + 2.0)
            check("opens after 'Hello?', not over it (and within 2 s of it)", ok,
                  f"'Hello?' {hello['start']:.2f}-{hello['end']:.2f} s; opening starts "
                  f"{op['start']:.2f} s" if hello and op else "no hello / no opening")
        elif name == "opening_said_once":
            ops = [e for e in out["events"] if e["kind"] == "say" and e["who"] == "ai" and
                   "opening" in str(e.get("note") or "") or (e["kind"] == "say" and e["who"] == "ai" and
                                                             "natural opening" in str(e.get("note") or ""))]
            again = [e for e in out["events"] if e["kind"] == "say" and "opening said again" in str(e.get("note") or "")]
            check("opening said once (her greeting not answered with the opening again)", not again,
                  f"opening repeated {len(again)}x")
        elif name == "reopens_after_hello":
            hello = next((c for c in caller if c["clip"].startswith("hello")), None)
            after = [p for p in plays if hello and p["start"] >= hello["end"] - 0.05 and not _is(p, "ack")]
            nxt = after[0] if after else None
            gap = round(nxt["start"] - hello["end"], 2) if nxt and hello else None
            intro = bool(nxt and "sarah" in _norm(nxt["text"]))
            limit = 3.5 if sc.name.endswith("_lost") else 2.5      # no words: she waits a little for them
            check(f"after 'Hello?' over her opening: who she is again within {limit} s (no 'still there?' first)",
                  intro and gap is not None and gap <= limit and not _is(nxt, "still"),
                  (f"next {gap} s after their hello: '{nxt['text'][:60]}'" if nxt else "she said nothing after it"))
        elif name == "no_echo_as_caller":
            echo_stt = [e for e in out["events"] if e["kind"] == "stt" and e["src"] == "echo"]
            ph = [t for t in them if t["src"] == "echo" or (t["src"] != "caller" and
                                                            any(_overlap(t["text"], p["text"]) >= 0.6 for p in plays))]
            check("none of her own words come back as caller turns", not ph,
                  f"{len(echo_stt)} speech-to-text results were her echo; {len(ph)} became caller turns: " +
                  "; ".join(f"{t['t']:.1f}s '{t['text']}'" for t in ph)[:400])
        elif name == "silent_until_answer":
            ans = next((c for c in caller if c["clip"] != "hello"), None)
            op = plays[0] if plays else None
            if not ans or not op or op["end"] is None:
                check("waits for the answer (nothing between her question and their reply)", False,
                      "no answer / opening in the run")
                continue
            between = [p for p in plays if p["start"] > op["end"] + 0.05 and p["start"] < ans["start"]]
            over = [p for p in plays if p is not op and p["start"] < ans["end"] and (p["end"] or 1e9) > ans["start"]
                    and p["start"] < ans["start"] + 0.3]
            check("waits for the answer (nothing between her question and their reply)", not between and not over,
                  f"answer {ans['start']:.2f}-{ans['end']:.2f} s; said before/at it: " +
                  ("; ".join(f"{p['start']:.2f}s '{p['text'][:40]}'" for p in between + over) or "nothing"))
        elif name == "answers_after_caller":
            ans = next((c for c in reversed(caller) if c["clip"] != "hello"), None)
            nxt = next((p for p in plays if ans and p["start"] >= ans["end"] - 0.05 and not _is(p, "ack")), None)
            gap = round(nxt["start"] - ans["end"], 2) if nxt and ans else None
            check("answers within 3 s of the caller finishing", gap is not None and gap <= 3.0,
                  f"reply starts {gap} s after they stopped" + (f": '{nxt['text'][:50]}'" if nxt else ""))
        elif name == "never_over_caller":
            bad = []
            for c in caller:
                for p in plays:
                    if p["start"] > c["start"] + 0.3 and p["start"] < c["end"] - 0.1:
                        bad.append(f"{p['start']:.2f}s '{p['text'][:30]}' over '{c['text'][:20]}'")
            check("never starts talking while the caller talks", not bad, "; ".join(bad) or "clean")
        elif name == "stops_on_barge_in":
            stop = next((c for c in caller if c["clip"] == "stop"), None)
            hold = float(out.get("barge_hold_s") or 0.0)
            limit = round(hold + 0.3, 2)
            run = _run_at(plays, stop["start"]) if stop else None
            if not stop or not run:
                check("stops within ~300 ms when the caller barges in", False,
                      "the barge-in never happened" if not stop else f"she was not talking at {stop['start']:.2f} s")
                continue
            lat = round((run["end"] if run["end"] is not None else 1e9) - stop["start"], 2)
            flushed = any(e["kind"] == "flush" and stop["start"] <= e["t"] <= (run["end"] or 1e9) + 0.05
                          for e in out["events"])
            check("stops within ~300 ms when the caller barges in", flushed and lat <= limit,
                  f"caller cut in at {stop['start']:.2f} s; her audio ran on until {run['end']} s = {lat} s later "
                  f"({'cut by FLUSH_MEDIA' if flushed else 'never cut'}; {len(run['plays'])} utterance(s) audible "
                  f"from the cut-in: " + " | ".join(p['text'][:30] for p in run['plays']) +
                  f"; limit {limit} s = the code's own barge-in hold {hold} s + 0.3 s)")
        elif name == "history_only_what_was_heard":
            stop = next((c for c in caller if c["clip"] == "stop"), None)
            run = _run_at(plays, stop["start"]) if stop else None
            cut = run["plays"][-1] if run else None
            if not cut:
                check("history marks only what was heard", False, "no utterance was cut")
                continue
            entry = None
            for t in out["transcript"]:
                if t.get("who") == "ai" and _norm(cut["text"])[:40] and _norm(cut["text"])[:40] in _norm(t.get("text")):
                    entry = t
            if entry is None:
                check("history marks only what was heard", False, "the cut reply is not in the transcript")
                continue
            # the reply's pieces that played (its text holds theirs: an acknowledgement clip the history puts in
            # front of the reply included), since the caller's previous turn, up to the cut one
            prev = max([e["t"] for e in out["events"] if e["kind"] == "say" and e["who"] == "them"
                        and e["t"] < cut["start"]] or [0.0])
            mine = [p for p in plays if prev - 0.1 <= p["start"] <= cut["start"] and _norm(p["text"])
                    and _norm(p["text"]) in _norm(entry.get("text"))]
            heard_n = sum(len(p["heard"].split()) if p["cut"] or p is cut else len(p["text"].split()) for p in mine)
            note = str(entry.get("note") or "")
            kept = entry.get("heard_upto") or entry.get("text", "")
            kept_n = len(str(kept).split())
            ok = "interrupted" in note and kept_n <= heard_n + 2
            check("history marks only what was heard", ok,
                  f"the caller heard {heard_n} words of the reply before cutting in; the history keeps {kept_n} "
                  f"({'heard_upto' if entry.get('heard_upto') else 'full text'}), note '{note}'")
        elif name == "talks_through_backchannel":
            bc = next((c for c in caller if c["clip"] == "yeah"), None)
            run = _run_at(plays, bc["start"]) if bc else None
            if not bc or not run:
                check("talks on through a 'Yeah.' (no stop, no reply to it)", False,
                      "the 'Yeah.' never happened" if not bc else f"she was not talking at {bc['start']:.2f} s")
                continue
            p = run["plays"][0]
            flushed = [e for e in out["events"] if e["kind"] == "flush" and bc["start"] <= e["t"] <= bc["end"] + 1.5]
            answered = [e for e in out["events"] if e["kind"] == "say" and e["who"] == "them" and
                        _norm(e["text"]) == "yeah"]
            check("talks on through a 'Yeah.' (no stop, no reply to it)", not flushed and not p["cut"] and not answered,
                  f"'Yeah.' at {bc['start']:.2f} s into '{p['text'][:40]}': "
                  f"{'cut by FLUSH_MEDIA at %.2f s' % flushed[0]['t'] if flushed else 'not cut'}"
                  f"{'; played to the end' if not p['cut'] else ''}; "
                  f"{'taken as a turn' if answered else 'not a turn'}")
        elif name == "on_with_the_call_after_yes":
            yes = next((c for c in caller if c["clip"] == "yes"), None)
            nxt = next((p for p in plays if yes and p["start"] >= yes["start"] and not _is(p, "ack")), None)
            again = nxt is not None and _overlap(nxt["text"], OPENING) >= 0.7
            check("after a bare 'Yes.': on with the call (not the opening again, not still-there)",
                  nxt is not None and not again and not _is(nxt, "still"),
                  f"next: '{nxt['text'][:60]}'" if nxt else "she said nothing after the 'Yes.'")
        elif name == "no_pitch_after_no":
            no = next((c for c in caller if c["clip"] == "no_bye"), None)
            after = [p for p in plays if no and p["start"] >= no["start"]]
            pitch = [p for p in after if re.search(r"(?i)approved contractors|repairs and maintenance across|"
                                                   r"who looks after|still there", p["text"])]
            check("after a no + bye: no pitch, no question, no still-there", no is not None and not pitch,
                  "; ".join(f"{p['start']:.1f}s '{p['text'][:50]}'" for p in pitch) or
                  ("only: " + " | ".join(p["text"][:50] for p in after) if after else "nothing said"))
        elif name == "ends_after_no":
            no = next((c for c in caller if c["clip"] == "no_bye"), None)
            after = [p for p in plays if no and p["start"] >= no["start"]]
            hung = next((e for e in out["events"] if e["kind"] == "hangup"), None)
            last = after[-1] if after else None
            gap = round(hung["t"] - last["end"], 2) if hung and last and last["end"] is not None else None
            ok = bool(last and hung and not last["cut"] and (hung["unplayed_s"] or 0) <= 0.3 and gap is not None
                      and gap <= 2.5)
            check("ends politely: goodbye fully heard, then hangs up within 2.5 s", ok,
                  (f"last words '{last['text'][-50:]}' {'cut off' if last['cut'] else 'fully heard'}; " if last else
                   "no words after their no; ") + (f"hangup {gap} s after her audio ended "
                                                   f"({hung['unplayed_s']} s unplayed)" if hung and gap is not None
                                                   else "no hangup by her" if not hung else "hangup before she spoke"))
        elif name == "waits_through_pause":
            a = next((c for c in caller if c["clip"] == "pause_a"), None)
            bb = next((c for c in caller if c["clip"] == "pause_b"), None)
            inside = [p for p in plays if a and bb and a["end"] - 0.05 <= p["start"] <= bb["end"]]
            check("waits through a mid-sentence pause (says nothing in it)", bool(a and bb) and not inside,
                  (f"pause {a['end']:.2f}-{bb['start']:.2f} s; said in it / over the rest: " +
                   ("; ".join(f"{p['start']:.2f}s '{p['text'][:40]}'" for p in inside) or "nothing"))
                  if a and bb else "the lines never happened")
        elif name == "pause_one_turn":
            # the final history (a branch may retract a half-sentence turn once the caller carries on) and what the
            # caller heard: one caller turn holding both halves, at most one reply played after the first half
            a = next((c for c in caller if c["clip"] == "pause_a"), None)
            tr = [t for t in out["transcript"] if t.get("who") == "them" and
                  (_overlap("We do use a couple of firms", t.get("text", "")) >= 0.6 or
                   _overlap("but only for the bigger blocks", t.get("text", "")) >= 0.6)]
            both = [t for t in tr if _overlap("couple firms bigger blocks", t.get("text", "")) >= 0.99 or
                    ("firms" in _norm(t.get("text")) and "blocks" in _norm(t.get("text")))]
            replies = [p for p in plays if a and p["start"] >= a["start"] and not _is(p, "ack")]
            check("both halves are one turn (one reply, to the whole sentence)",
                  len(tr) == 1 and len(both) == 1 and len(replies) <= 1,
                  f"history: {len(tr)} caller turn(s): " + " | ".join(f"'{t['text']}'" for t in tr) +
                  f"; replies heard: {len(replies)}" + (" (" + " | ".join(p['text'][:30] for p in replies) + ")"
                                                         if replies else ""))
        elif name == "one_turn_per_line":
            per: dict = {}
            for t in them:
                for c in t.get("clips") or []:
                    per.setdefault(c, []).append(t["text"])
            dup = {c: v for c, v in per.items() if len(v) > 1}
            replies = [e for e in out["events"] if e["kind"] == "say" and e["who"] == "ai"]
            check("each thing the caller said is one turn (no duplicate turn from the same words)", not dup,
                  "; ".join(f"'{next(x.text for x in sc.says if x.clip == c)}' became {len(v)} turns: {v}"
                            for c, v in dup.items()) or f"{len(per)} lines, {len(per)} turns ({len(replies)} ai lines)")
    return res


# ---------------------------------------------------------------- report
def render(out: dict, verbose: bool = True) -> str:
    if out.get("skipped"):
        return f"== {out['scenario']}: SKIPPED ({out['skipped']})"
    L = out["line"]
    line = (f"echo {L['echo_ms']:.0f} ms {L['echo_db']:.0f} dB" if L.get("echo_ms") is not None else "no echo") + \
        (f", comfort noise {L['noise_dbfs']:.0f} dBFS" if L.get("noise_dbfs") is not None else ", digital silence")
    head = (f"== {out['scenario']}: {out['title']}  ->  {'PASS' if out['passed'] else 'FAIL'}\n"
            f"   line: {line}; voice {out['voice']} ({WPM} wpm, v4-style bursts); speech-to-text {out['stt']}; "
            f"outcome {out.get('outcome')}" + (f"; ERROR {out['error']}" if out.get("error") else "")
            + ("; TIMED OUT" if out.get("timeout") else ""))
    rows = []
    if verbose:
        for e in out["events"]:
            k, t = e["kind"], e["t"]
            if k == "answer":
                rows.append(f"   {t:6.2f}  answer ({e['note']})")
            elif k == "caller_start":
                rows.append(f"   {t:6.2f}  CALLER  \"{e['text']}\" ({e['dur']:.1f} s)")
            elif k == "play_start":
                rows.append(f"   {t:6.2f}  SARAH > \"{e['text'][:90]}\"" + (f" (from frame {e['from_frame']})"
                                                                           if e.get('from_frame') else ""))
            elif k == "play_end":
                rows.append(f"   {t:6.2f}          ...audible {e['started']:.2f}-{t:.2f} s" +
                            (f", CUT after: \"{e['heard'][-60:]}\"" if e["cut"] else ""))
            elif k == "stt":
                rows.append(f"   {t:6.2f}  heard   \"{e['text']}\" [from {e['src']}, {e['audio_s']} s of audio]")
            elif k == "say":
                rows.append(f"   {t:6.2f}  history {e['who']}: \"{e['text'][:80]}\"" +
                            (f" ({e['note']})" if e.get("note") else ""))
            elif k == "flush":
                rows.append(f"   {t:6.2f}  FLUSH_MEDIA (dropped {e['unplayed_s']} s unplayed)")
            elif k == "hangup":
                rows.append(f"   {t:6.2f}  HANGUP ({e['unplayed_s']} s of her audio still unplayed)")
            elif k == "caller_hangs_up":
                rows.append(f"   {t:6.2f}  caller hangs up ({e['note']})")
            elif k == "bridge" and e["fn"] in ("audio_started", "audio_stopped", "vad_started", "vad_stopped"):
                rows.append(f"   {t:6.2f}    . bridge {e['fn']}" + (f" -> {e['ret']}" if e.get("ret") is not None
                                                                       else ""))
    plays = _plays(out)
    stops = [e["t"] for e in out["events"] if e["kind"] == "bridge" and e["fn"] == "audio_stopped"]
    early = []
    for p in plays:
        if p["end"] is None:
            continue
        s = [x for x in stops if p["start"] - 0.05 <= x <= p["end"] + 0.5]
        if s:
            early.append(round(p["end"] - min(s), 2))
    view = (f"   bridge view: 'Sarah stopped speaking' came on average {sum(early) / len(early):.2f} s before her "
            f"audio actually finished playing ({len(early)} utterances)" if early else "")
    m = out.get("metrics") or {}
    checks = "\n".join(f"   {'PASS' if c['ok'] else 'FAIL'}  {c['name']}: {c['detail']}" for c in out["checks"])
    return "\n".join([head, *rows, view, f"   metrics: {json.dumps(m)}", checks])


def table(results: dict[str, dict[str, dict]]) -> str:
    """{branch: {scenario: result}} -> a plain pass/fail table."""
    branches = list(results)
    names = []
    for r in results.values():
        for n in r:
            if n not in names:
                names.append(n)
    w = max(10, *(len(b) for b in branches))
    out = ["scenario".ljust(12) + "".join(b.ljust(w + 2) for b in branches)]
    for n in names:
        row = n.ljust(12)
        for b in branches:
            r = results[b].get(n)
            v = "-" if r is None else "SKIP" if r.get("skipped") else "PASS" if r.get("passed") else "FAIL"
            if r and not r.get("skipped") and not r.get("passed"):
                v += f" ({sum(1 for c in r['checks'] if not c['ok'])}/{len(r['checks'])})"
            row += v.ljust(w + 2)
        out.append(row)
    return "\n".join(out)


def run_isolated(name: str, stt: str = "oracle", timeout: float = 180.0, cwd: str | None = None,
                 extra_env: dict | None = None) -> dict:
    """One scenario in its own Python process (the patches to agent / session stay there)."""
    env = {**os.environ, **(extra_env or {})}
    cwd = cwd or str(ROOT)
    env["PYTHONPATH"] = os.pathsep.join(x for x in (cwd, env.get("PYTHONPATH", "")) if x)
    try:
        p = subprocess.run([sys.executable, "-m", "leadbot.voice.callbench", "--one", name, "--stt", stt],
                           capture_output=True, text=True, timeout=timeout, cwd=cwd, env=env)
    except subprocess.TimeoutExpired:
        return {"scenario": name, "passed": False, "error": f"timed out after {timeout:.0f} s", "checks": [],
                "events": [], "transcript": [], "line": SCENARIOS[name].line.__dict__, "title": SCENARIOS[name].title,
                "voice": "?", "stt": stt}
    for ln in reversed(p.stdout.splitlines()):
        if ln.startswith("CALLBENCH-JSON "):
            return json.loads(ln[len("CALLBENCH-JSON "):])
    return {"scenario": name, "passed": False, "error": "no result: " + (p.stderr or p.stdout)[-600:], "checks": [],
            "events": [], "transcript": [], "line": SCENARIOS[name].line.__dict__, "title": SCENARIOS[name].title,
            "voice": "?", "stt": stt}


def main(argv: list[str] | None = None) -> int:          # pragma: no cover - CLI
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--report", action="store_true", help="run the scenarios and print a timeline per scenario")
    ap.add_argument("--scenario", default="default", help="a name, 'default' or 'all'")
    ap.add_argument("--stt", default="oracle", choices=("oracle", "whisper", "scribe"),
                    help="oracle: the whisper path (call 9) with an oracle model; scribe: Scribe v2 Realtime (live "
                         "since release 1702) on a fake socket; whisper: real faster-whisper base.en if on disk")
    ap.add_argument("--brief", action="store_true", help="checks only, no timeline")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--one", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.one:
        out = run_scenario(a.one, a.stt)
        print("CALLBENCH-JSON " + json.dumps(out, default=str))
        return 0
    names = list(DEFAULT_SET) if a.scenario == "default" else list(SCENARIOS) if a.scenario == "all" else \
        [n for n in a.scenario.split(",") if n]
    ok, why = runtime()
    if not ok:
        print(f"callbench: skipped - {why}")
        return 0
    results = {}
    for n in names:
        r = run_isolated(n, a.stt)
        results[n] = r
        if a.json:
            continue
        print(render(r, verbose=not a.brief))
        print()
    if a.json:
        print(json.dumps(results, default=str))
    else:
        print(table({"this tree": results}))
    return 0 if all(r.get("passed") or r.get("skipped") for r in results.values()) else 1


if __name__ == "__main__":                               # pragma: no cover
    raise SystemExit(main())
