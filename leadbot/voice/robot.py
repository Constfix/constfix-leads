"""LOOPBACK 17 Dec: the robot test caller on the real phone path. Runs inside the voice-agent (its own WebSocket
route /robot on the agent's loopback server); Asterisk connects it as the CALLED party of Sarah's robot test calls.

  Sarah (agent, slin16) <-> Asterisk <-> Local/<id>@constfix-robot (or a Telnyx round trip) <-> WebSocket/constfix-robot
  with c(alaw): Asterisk transcodes both directions through G.711 a-law 8 kHz, as on a phone line.

The robot answers, plays a persona (robot_script.py) with a LOCAL Piper voice (free; never ElevenLabs), hears Sarah
with an energy detector + the shared local whisper, can add the line faults a persona asks for (her own echo at
-20 dB / 250 ms, hiss / hum / crackle), and writes its timeline of what was really on the line for scoring
(loopback_score.py). It never dials anything: Asterisk brings the call to it.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import time
from pathlib import Path

log = logging.getLogger("leadbot.voice.robot")

RATE = 8000                                              # the robot's own audio: phone-line 8 kHz
ROBOT_VOICE = "en_GB-northern_english_male-medium"       # a British man: plainly not Sarah's voice
PIPER_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main"
SPEECH_DBFS = -42.0                                      # Sarah audible on the line above this
START_FRAMES = 2                                         # 40 ms of sound starts her stretch of speech
END_S = 0.6                                              # 600 ms of quiet ends it
SEND_TIMEOUT_S = 2.0                                     # LOOPBACK3: a socket write longer than this = the line is gone
WATCHDOG_MARGIN_S = 20.0                                 # LOOPBACK3: the call's own limit + this, then hang up
ROBOT_STT_THREADS = 2                                    # LOOPBACK3: the robot's own whisper (tiny.en) - CPU threads


# ---------------------------------------------------------------- G.711 (a-law / mu-law), numpy only
def _np():
    import numpy as np
    return np


_TABLES: dict = {}


def _alaw_dec(i: int) -> int:
    a = i ^ 0x55
    t = (a & 0x0F) << 4
    seg = (a & 0x70) >> 4
    t = t + 8 if seg == 0 else (t + 0x108) << (seg - 1)
    return t if a & 0x80 else -t


def _ulaw_dec(i: int) -> int:
    u = ~i & 0xFF
    t = ((u & 0x0F) << 3) + 0x84
    t <<= (u & 0x70) >> 4
    return 0x84 - t if u & 0x80 else t - 0x84


_A_END = (0x1F, 0x3F, 0x7F, 0xFF, 0x1FF, 0x3FF, 0x7FF, 0xFFF)
_U_END = (0x3F, 0x7F, 0xFF, 0x1FF, 0x3FF, 0x7FF, 0xFFF, 0x1FFF)


def _seg(v: int, ends) -> int:
    for i, e in enumerate(ends):
        if v <= e:
            return i
    return 8


def _alaw_enc(pcm: int) -> int:
    v = pcm >> 3
    if v >= 0:
        mask = 0xD5
    else:
        mask, v = 0x55, -v - 1
    seg = _seg(v, _A_END)
    if seg >= 8:
        return 0x7F ^ mask
    a = seg << 4
    a |= (v >> 1) & 0x0F if seg < 2 else (v >> seg) & 0x0F
    return a ^ mask


def _ulaw_enc(pcm: int) -> int:
    v = pcm >> 2
    if v < 0:
        v, mask = -v, 0x7F
    else:
        mask = 0xFF
    v = min(v, 8159) + (0x84 >> 2)
    seg = _seg(v, _U_END)
    if seg >= 8:
        return 0x7F ^ mask
    return ((seg << 4) | ((v >> (seg + 1)) & 0x0F)) ^ mask


def _tables(law: str):
    t = _TABLES.get(law)
    if t is None:
        np = _np()
        dec, enc = (_alaw_dec, _alaw_enc) if law == "alaw" else (_ulaw_dec, _ulaw_enc)
        t = (np.array([dec(i) for i in range(256)], dtype=np.int16),
             np.array([enc(v) for v in range(-32768, 32768)], dtype=np.uint8))
        _TABLES[law] = t
    return t


def g711_decode(data: bytes, law: str = "alaw"):
    np = _np()
    return _tables(law)[0][np.frombuffer(data, dtype=np.uint8)]


def g711_encode(pcm, law: str = "alaw") -> bytes:
    np = _np()
    x = np.asarray(pcm, dtype=np.int32)
    return _tables(law)[1][np.clip(x, -32768, 32767) + 32768].tobytes()


class Codec:
    """The robot leg's audio format from MEDIA_START: alaw / ulaw (8 kHz, 1 byte a sample) or slinNN (16-bit)."""

    def __init__(self, fmt: str | None):
        f = str(fmt or "alaw").strip().lower()
        self.name = f
        if f in ("alaw", "ulaw"):
            self.rate, self.width = 8000, 1
        elif f.startswith("slin"):
            khz = f[4:]
            self.rate, self.width = (int(khz) * 1000 if khz.isdigit() else 8000), 2
        else:
            raise ValueError(f"robot: unsupported audio format {f!r}")

    def decode(self, data: bytes):
        """-> int16 samples at RATE (8 kHz)."""
        np = _np()
        if self.width == 1:
            return g711_decode(data, self.name)
        x = np.frombuffer(data[: len(data) - len(data) % 2], dtype=np.int16)
        return resample(x, self.rate, RATE) if self.rate != RATE else x

    def encode(self, pcm8k) -> bytes:
        np = _np()
        if self.width == 1:
            return g711_encode(pcm8k, self.name)
        x = pcm8k if self.rate == RATE else resample(pcm8k, RATE, self.rate)
        return np.asarray(x, dtype=np.int16).tobytes()

    def frame_bytes(self, ptime_ms: int = 20) -> int:
        return int(self.rate * ptime_ms / 1000) * self.width


def resample(x, sr_in: int, sr_out: int):
    """Band-limited resampling (FFT): whole utterances, so no streaming state."""
    np = _np()
    x = np.asarray(x, dtype=np.float64)
    if sr_in == sr_out or not len(x):
        return np.asarray(x, dtype=np.int16)
    n_out = max(1, int(round(len(x) * sr_out / sr_in)))
    X = np.fft.rfft(x)
    k = n_out // 2 + 1
    Y = np.zeros(k, dtype=complex)
    m = min(k, len(X))
    Y[:m] = X[:m]
    y = np.fft.irfft(Y, n=n_out) * (n_out / len(x))
    return np.clip(np.round(y), -32768, 32767).astype(np.int16)


def dbfs(pcm) -> float:
    np = _np()
    x = np.asarray(pcm, dtype=np.float64)
    if not len(x):
        return -120.0
    rms = math.sqrt(float(np.mean(x * x)))
    return 20 * math.log10(rms / 32768.0) if rms > 0 else -120.0


def gain(db: float) -> float:
    return 10 ** (db / 20.0)


class LineNoise:
    """A noisy line: hiss at `db` dBFS, a 50 Hz hum 4 dB under it, and short crackles every few seconds."""

    def __init__(self, db: float = -50.0, crackle_db: float = -30.0, seed: int = 7):
        np = _np()
        self.rng = np.random.default_rng(seed)
        self.a, self.c = 32768 * gain(db), 32768 * gain(crackle_db)
        self.n = 0
        self.next_crackle = int(RATE * 2.5)

    def frame(self, n: int):
        np = _np()
        t = (np.arange(n) + self.n) / RATE
        x = self.rng.normal(0, self.a, n) + self.a * 0.6 * np.sin(2 * np.pi * 50 * t)
        if self.n + n >= self.next_crackle:
            k = int(self.rng.integers(RATE * 3 // 100, RATE * 8 // 100))
            x[: min(n, k)] += self.rng.normal(0, self.c, min(n, k))
            self.next_crackle = self.n + n + int(self.rng.integers(RATE * 3, RATE * 6))
        self.n += n
        return x


class Echo:
    """Sarah's own audio coming back down the line: `db` quieter, `delay_ms` later."""

    def __init__(self, db: float = -20.0, delay_ms: int = 250):
        from collections import deque
        self.g = gain(db)
        self.q = deque()
        self.buf_n = 0
        self._pad = int(RATE * delay_ms / 1000)
        self.q.append(_np().zeros(self._pad, dtype=_np().float64))
        self.buf_n = self._pad

    def heard(self, pcm) -> None:
        self.q.append(_np().asarray(pcm, dtype=_np().float64))
        self.buf_n += len(pcm)
        while self.buf_n > self._pad + RATE and len(self.q) > 1:   # never drifts: at most 1 s more than the delay
            self.buf_n -= len(self.q.popleft())

    def frame(self, n: int):
        np = _np()
        out = np.zeros(n)
        got = 0
        while got < n and self.q:
            head = self.q[0]
            take = min(n - got, len(head))
            out[got:got + take] = head[:take]
            if take == len(head):
                self.q.popleft()
            else:
                self.q[0] = head[take:]
            got += take
            self.buf_n -= take
        return out * self.g


# ---------------------------------------------------------------- the robot's voice: Piper, local
class RobotVoice:
    """Piper (local, free). The voice files are fetched once into the voice cache (Hugging Face, as whisper's are)."""

    def __init__(self, name: str = ROBOT_VOICE, cache_dir: str | Path | None = None, fetch=None, loader=None):
        import os
        self.name = name
        base = cache_dir or os.path.join(os.environ.get("XDG_CACHE_HOME") or "/data/voice-cache", "piper")
        self.dir = Path(base)
        self.fetch, self.loader = fetch, loader
        self._voice = None
        self._cache: dict[str, object] = {}

    def _paths(self) -> tuple[Path, Path]:
        return self.dir / f"{self.name}.onnx", self.dir / f"{self.name}.onnx.json"

    def url(self) -> str:
        lang, *spk, quality = self.name.split("-")
        if not spk:
            raise ValueError(f"robot voice name {self.name!r} is not lang-speaker-quality")
        return f"{PIPER_BASE}/{lang.split('_')[0]}/{lang}/{'-'.join(spk)}/{quality}/{self.name}.onnx"

    def has_files(self) -> bool:
        onnx, cfg = self._paths()
        return onnx.exists() and cfg.exists()

    def fetch_files(self) -> None:
        """The voice's two files into the voice cache, once (Hugging Face, as whisper's models)."""
        if self.has_files():
            return
        onnx, cfg = self._paths()
        self.dir.mkdir(parents=True, exist_ok=True)
        get = self.fetch or _http_get
        for path, url in ((onnx, self.url()), (cfg, self.url() + ".json")):
            data = get(url)
            tmp = path.with_suffix(path.suffix + ".part")
            tmp.write_bytes(data)
            tmp.replace(path)

    def ensure(self):
        if self._voice is not None:
            return self._voice
        onnx, _cfg = self._paths()
        self.fetch_files()
        if self.loader is not None:
            self._voice = self.loader(str(onnx))
        else:
            from piper import PiperVoice
            self._voice = PiperVoice.load(str(onnx))
        return self._voice

    def synth(self, text: str):
        """-> int16 samples at 8 kHz (cached per text)."""
        np = _np()
        if text in self._cache:
            return self._cache[text]
        v = self.ensure()
        if hasattr(v, "synthesize_stream_raw"):          # piper-tts 1.2
            pcm, sr = b"".join(v.synthesize_stream_raw(text)), int(v.config.sample_rate)
        else:                                            # piper-tts 1.3+: AudioChunk objects
            chunks = list(v.synthesize(text))
            pcm = b"".join(c.audio_int16_bytes for c in chunks)
            sr = int(chunks[0].sample_rate) if chunks else 22050
        x = np.frombuffer(pcm[: len(pcm) - len(pcm) % 2], dtype=np.int16)
        y = resample(x, sr, RATE)
        pad = np.zeros(int(RATE * 0.05), dtype=np.int16)
        out = np.concatenate([pad, y, pad])
        self._cache[text] = out
        return out


def _http_get(url: str) -> bytes:
    import httpx
    r = httpx.get(url, follow_redirects=True, timeout=60)
    r.raise_for_status()
    return r.content


def whisper_hear(pcm8k, model: str | None = None) -> str:
    """The robot's ears: the shared local faster-whisper (no business prompt - it should hear what was said).
    SCALE: `model` (limits voice.loopback.robot_stt_model, tiny.en: ~2-3x less CPU) once it is on disk, else the
    model Sarah's own whisper uses."""
    np = _np()
    from . import agent
    name = model if model and agent.whisper_cached(model) else agent.resolve_stt(agent._STT_ACTIVE.get("name")
                                                                                 or "base.en")
    # LOOPBACK3: the robot's own model (tiny.en) on 2 CPU threads - 8 threads in a 2.5-CPU container were throttled
    # 20-38 s a call (cgroup cpu.stat); Sarah's own model keeps its threads
    m = agent.shared_whisper(name, threads=ROBOT_STT_THREADS) if model and name == model else agent.shared_whisper(name)
    m = getattr(m, "_m", m)                              # the bare model: never counted in Sarah's hearing numbers
    x = resample(pcm8k, RATE, 16000).astype(np.float32) / 32768.0
    segs, _ = m.transcribe(x, language="en", beam_size=1, without_timestamps=True, condition_on_previous_text=False)
    return " ".join(s.text.strip() for s in segs if getattr(s, "no_speech_prob", 0) < 0.8 and s.text.strip()).strip()


# ---------------------------------------------------------------- one robot call
def parse_event(text: str) -> dict:
    """chan_websocket control message: JSON or plain-text ('MEDIA_START connection_id:x format:alaw ...')."""
    s = (text or "").strip()
    try:
        d = json.loads(s)
        if isinstance(d, dict):
            return d
    except ValueError:
        pass
    parts = s.split()
    out = {"event": parts[0] if parts else ""}
    for p in parts[1:]:
        if ":" in p:
            k, v = p.split(":", 1)
            out[k] = v
    return out


class RobotCall:
    """One robot call over Asterisk's WebSocket channel (chan_websocket, 'media' subprotocol). `ws` is a Starlette
    WebSocket (or a test double with receive / send_bytes / send_text / close)."""

    def __init__(self, ws, persona: dict, voice: RobotVoice | None = None, hear=whisper_hear, think=None,
                 max_call_s: float = 120.0, clock=time.time, llm_cap: int = 6, background=None, voice2=None):
        from .robot_script import PersonaEngine
        self.ws, self.persona, self.voice, self.hear, self.think = ws, persona, voice, hear, think
        self.voice2 = voice2                             # SARAH-QA: the person she is put through to (hold persona)
        self.voice2_lines = set(persona.get("voice2_lines") or [])
        self.through = False                             # a voice2 line has been said: the rest are theirs
        self.clock = clock
        self.engine = PersonaEngine(persona, max_call_s=max_call_s, llm_cap=llm_cap)
        self.codec: Codec | None = None
        self.ptime = 20
        self.t0: float | None = None
        self.events: list[dict] = []
        self.out: list = []                              # robot speech frames still to send
        self.cur: dict | None = None                     # the utterance being sent
        self.background = background                     # ROBOT-PLUS: robot_voices.Background (the room)
        self.persona_state: dict | None = None           # ROBOT-PLUS: the model-played caller's hidden state
        self.echo = Echo(**persona["echo"]) if persona.get("echo") else None
        self.noise = LineNoise(**persona["noise"]) if persona.get("noise") else None
        self.closed = False
        self.hangup_by: str | None = None
        self.media_start: dict = {}
        self._loud = 0
        self._seg: dict | None = None                    # Sarah's stretch of speech being heard
        self._seg_pcm: list = []
        self._last_loud: float | None = None
        self._tasks: set = set()
        self.frames_in = 0
        self.frames_out = 0
        self._synth_busy = False
        self.json_ctrl = False
        try:                                             # SARAH-SMALLTALK: this call's small talk, by robot call id
            seed = robot_params(getattr(ws, "query_params", None) or {}).get("rid")
        except Exception:                                # noqa: BLE001 - a test double
            seed = None
        self.chat = ChatLayer(chat_plan(persona, seed) if seed is not None else {})   # no call id: no small talk

    def command(self, name: str) -> str:
        """A control command in the format Asterisk used for MEDIA_START (plain text, or JSON)."""
        return json.dumps({"command": name}) if self.json_ctrl else name

    def now(self) -> float:
        return self.clock() - (self.t0 or self.clock())

    async def run(self) -> dict:
        try:
            await asyncio.wait_for(self._wait_media_start(), timeout=10)
            self.t0 = self.clock()
            self.engine.answer(0.0)
            recv = asyncio.create_task(self._receiver())
            send = asyncio.create_task(self._sender())
            # LOOPBACK3 17 Dec (robot call #22 hung 5 min and held the line): never longer than the call may last -
            # a socket Asterisk stopped reading / writing can't keep the robot (and the scheduler) waiting
            done, pending = await asyncio.wait({recv, send}, return_when=asyncio.FIRST_COMPLETED,
                                               timeout=self.engine.max_call_s + WATCHDOG_MARGIN_S)
            if not done:
                self.hangup_by = self.hangup_by or "robot: watchdog (the line stopped moving)"
                await self.hangup(self.hangup_by)
            for p in pending:
                p.cancel()
            for d in done:
                if d.exception() is not None and not isinstance(d.exception(), asyncio.CancelledError):
                    log.warning("robot call: %s", type(d.exception()).__name__)
        finally:
            self.closed = True
            if self._seg is not None:                    # her last stretch of speech, cut by the hang-up
                self._end_segment(self._last_loud or self.now())
            if self._tasks:                              # let the last transcriptions land (her close, her goodbye)
                await asyncio.wait(set(self._tasks), timeout=4)
            for t in list(self._tasks):
                t.cancel()
        return self.timeline()

    async def _wait_media_start(self) -> None:
        while True:
            msg = await self.ws.receive()
            if msg.get("type") == "websocket.disconnect":
                raise ConnectionError("closed before MEDIA_START")
            if msg.get("text"):
                ev = parse_event(msg["text"])
                if ev.get("event") == "MEDIA_START" or ev.get("type") == "MEDIA_START":
                    self.media_start = ev
                    self.json_ctrl = msg["text"].lstrip().startswith("{")   # commands back in the same format
                    self.codec = Codec(ev.get("format"))
                    try:
                        self.ptime = int(ev.get("ptime") or 20) or 20
                    except ValueError:
                        self.ptime = 20
                    return

    def timeline(self) -> dict:
        if self._seg is not None:
            self._end_segment(self._last_loud or self.now())
        if self.cur is not None:                         # cut off by the hang-up mid-line
            self.cur["end"] = round(self.now(), 3)
            self.cur["cut"] = True
            self.events.append(self.cur)
            self.cur = None
        bg = list(getattr(self.background, "events", None) or [])
        extra = {}
        if self.background is not None:
            extra["background"] = getattr(self.background, "kind", None)
        if self.persona_state is not None:
            extra["persona_state"] = self.persona_state
        if getattr(self.engine, "tricks_done", None):   # BUG-HUNT: the timing traps the line played
            extra["tricks_done"] = sorted(set(self.engine.tricks_done))
        chat = getattr(self, "chat", None)
        if chat is not None and (chat.said["hay"] or chat.said["side"] or chat.said["wish"]):
            extra["chat"] = chat.said                    # SARAH-SMALLTALK: the small talk it said (for scoring)
        return {**extra, "events": sorted(self.events + bg, key=lambda e: e["t"]), "ended_s": round(self.now(), 2),
                "hangup_by": self.hangup_by or "sarah", "format": self.codec.name if self.codec else None,
                "ptime": self.ptime, "echo": bool(self.echo), "noise": bool(self.noise),
                "frames_in": self.frames_in, "frames_out": self.frames_out}

    # ---- hearing Sarah
    async def _receiver(self) -> None:
        while not self.closed:
            msg = await self.ws.receive()
            if msg.get("type") == "websocket.disconnect":
                self.closed = True
                return
            data = msg.get("bytes")
            if data:
                self.frames_in += 1
                self.heard_audio(self.codec.decode(data), self.now())

    def heard_audio(self, pcm, t: float) -> None:
        if self.echo is not None:
            self.echo.heard(pcm)
        loud = dbfs(pcm) > SPEECH_DBFS
        if loud:
            self._loud += 1
            self._last_loud = t + len(pcm) / RATE
        else:
            self._loud = 0
        if self._seg is None:
            if self._loud >= START_FRAMES:
                start = max(0.0, t - (START_FRAMES - 1) * len(pcm) / RATE)
                self._seg = {"who": "sarah", "t": round(start, 3)}
                self._seg_pcm = []
                self.engine.sarah_started(start)
        if self._seg is not None:
            self._seg_pcm.append(pcm)
            if self._last_loud is not None and t - self._last_loud >= END_S:
                self._end_segment(self._last_loud)

    def _end_segment(self, end: float) -> None:
        seg, pcm = self._seg, self._seg_pcm
        self._seg, self._seg_pcm = None, []
        seg["end"] = round(end, 3)
        self.events.append(seg)
        self.engine.sarah_stopped(end)
        if pcm and self.hear is not None:
            np = _np()
            audio = np.concatenate(pcm)[: int((end - seg["t"] + 0.15) * RATE)]   # not the quiet that ended it
            self._spawn(self._transcribe(seg, audio))

    async def _transcribe(self, seg: dict, audio) -> None:
        try:
            text = await asyncio.to_thread(self.hear, audio)
        except Exception as e:                           # noqa: BLE001 - the call goes on, unheard
            log.warning("robot hearing: %s", type(e).__name__)
            text = ""
        seg["text"] = text
        self.engine.sarah_text(text, self.now())

    def _spawn(self, coro) -> None:
        try:
            t = asyncio.get_running_loop().create_task(coro)
        except RuntimeError:                             # no loop (tests calling heard_audio directly)
            coro.close()
            return
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    # ---- speaking
    async def _sender(self) -> None:
        loop = asyncio.get_running_loop()
        step = self.ptime / 1000.0
        n = int(RATE * step)
        next_t = loop.time()
        for _ in range(3):                               # a little audio ahead: Asterisk retimes it
            await self._send(self.next_frame(n))
        while not self.closed:
            if self._seg is not None and self._last_loud is not None and self.now() - self._last_loud >= END_S:
                self._end_segment(self._last_loud)      # no audio frames arrived to end her stretch: end it here
            await self._act()
            if self.closed:
                break
            await self._send(self.next_frame(n))
            next_t += step
            delay = next_t - loop.time()
            if delay > 0:
                await asyncio.sleep(delay)
            elif delay < -0.25:
                next_t = loop.time()                     # fell far behind: start the clock again

    async def _send(self, frame) -> None:
        try:                                             # LOOPBACK3: a send that can't go out in 2 s = the line is gone
            await asyncio.wait_for(self.ws.send_bytes(self.codec.encode(frame)), timeout=SEND_TIMEOUT_S)
        except asyncio.TimeoutError:
            self.closed = True
            self.hangup_by = self.hangup_by or "robot: the line stopped taking audio"
            return
        self.frames_out += 1

    async def _act(self) -> None:
        if self._synth_busy:                             # a line being synthesised (not cached): no new action yet
            return
        act = self.chat.next_action(self.engine, self.now()) if self.chat.active() else \
            self.engine.next_action(self.now())
        if not act:
            return
        kind, what = act
        if kind == "say":
            await self.say(what)
        elif kind == "think":
            self._spawn(self._think(list(what)))
        elif kind == "hangup":
            await self.hangup(f"robot: {what}")

    async def _think(self, heard: list[str]) -> None:
        text = None
        if self.think is not None and hasattr(self.think, "reply"):   # ROBOT-PLUS: the persuasion game's mind
            try:
                st = await asyncio.to_thread(self.think.reply, heard, list(self.engine.said))
            except Exception as e:                       # noqa: BLE001
                log.warning("robot persona reply: %s", type(e).__name__)
                st = None
            if st:
                self.persona_state = st
                self.engine.llm_reply(st.get("say") or "Sorry, go on.",
                                      hang_up=st.get("decision") in ("hang_up", "refuse") and
                                      bool(re.search(r"\bbye\b", str(st.get("say") or ""), re.I)) or
                                      st.get("decision") == "hang_up")
                return
            self.engine.llm_reply("Sorry, go on.")
            return
        if self.think is not None:
            from .robot_script import llm_prompt
            try:
                text = await asyncio.to_thread(self.think, llm_prompt(heard, self.engine.said))
            except Exception as e:                       # noqa: BLE001
                log.warning("robot model reply: %s", type(e).__name__)
        self.engine.llm_reply(text or "Sorry, go on.")

    def _voice_for(self, text: str):
        """SARAH-QA: once put through, the second voice says its lines (the receptionist never comes back)."""
        if self.voice2 is not None and (text in self.voice2_lines or self.through):
            self.through = True
            return self.voice2, 2
        return self.voice, 1

    async def say(self, text: str) -> None:
        """Start saying `text`: at once when its audio is ready (scripted lines are made before dialling); a line
        that still has to be synthesised (a model reply) is made off the audio loop, then started."""
        if self.voice is None:
            return
        voice, k = self._voice_for(text)
        cached = getattr(voice, "_cache", {}).get(text)
        if cached is not None:
            self._start(text, cached, k)
            return
        self._synth_busy = True
        self._spawn(self._synth_then_say(text, voice, k))

    async def _synth_then_say(self, text: str, voice=None, k: int = 1) -> None:
        voice = voice or self.voice
        try:
            pcm = await asyncio.to_thread(voice.synth, text)
        except Exception as e:                           # noqa: BLE001
            log.warning("robot voice: %s", type(e).__name__)
            pcm = None
        finally:
            self._synth_busy = False
        if pcm is not None and not self.closed:
            self._start(text, pcm, k)

    def _start(self, text: str, pcm, k: int = 1) -> None:
        np = _np()
        n = int(RATE * self.ptime / 1000)
        pad = (-len(pcm)) % n
        pcm = np.concatenate([pcm, np.zeros(pad, dtype=np.int16)]) if pad else pcm
        self.out = [pcm[i:i + n] for i in range(0, len(pcm), n)]
        t = self.now()
        dur = len(pcm) / RATE
        self.cur = {"who": "robot", "t": round(t, 3), "text": text, "planned_end": round(t + dur, 3)}
        if k == 2:
            self.cur["voice"] = 2                        # SARAH-QA: a new person on the line (put through)
        self.engine.robot_spoke(t, dur, text)

    def next_frame(self, n: int):
        np = _np()
        if self.out:
            x = self.out.pop(0).astype(np.float64)
            if not self.out and self.cur is not None:
                self.cur["end"] = round(self.now() + n / RATE, 3)
                self.events.append(self.cur)
                self.cur = None
        else:
            x = np.zeros(n)
        if self.noise is not None:
            x = x + self.noise.frame(n)
        if self.background is not None:
            x = x + self.background.frame(n, self.now())
        if self.echo is not None:
            x = x + self.echo.frame(n)
        return np.clip(np.round(x), -32768, 32767).astype(np.int16)

    async def hangup(self, why: str) -> None:
        if self.closed and self.hangup_by:
            return
        self.hangup_by = self.hangup_by or why
        if self.cur is not None:
            self.cur["end"], self.cur["cut"] = round(self.now(), 3), True
            self.events.append(self.cur)
            self.cur = None
        try:
            await asyncio.wait_for(self.ws.send_text(self.command("HANGUP")), timeout=SEND_TIMEOUT_S)
        except Exception:                                # noqa: BLE001 - a timeout included
            pass
        await asyncio.sleep(0.3)
        self.closed = True
        try:
            await asyncio.wait_for(self.ws.close(), timeout=SEND_TIMEOUT_S)
        except Exception:                                # noqa: BLE001
            pass

# ---------------------------------------------------------------- SARAH-SMALLTALK 18 Dec (the lead, for QA): small talk
# Robot callers never said 'how are you?', never wandered off topic and never wished her well after her close (robot
# calls #266-#316), so the smalltalk lessons could not be measured. Some callers now do what real callers do, at a
# bumped rate (real calls, AIxBlock home-service, numbers only: a side topic mid-call in 9% of calls, 'how are you?' in
# the first turns of 8%): 'how are you?' in 1 call in 3, one side topic in 1 in 2 (a second one in 1 in 5), a wish
# after her close in 1 in 3. Scripted lines, no model: no new spend. The lines said go into the timeline ('chat') for
# loopback_score.smalltalk_checks. Never on the callers whose test is something else (silent, busy, echo, noise, the
# talker-over, the AI question, no-thanks, hold, the bug hunter).
HAY_LINES = ("Hi Sarah, how are you?", "Oh hi Sarah, how's it going?", "Hiya, how are you?")
HAY_BACK = ("Yeah, good thanks.", "Not bad, thanks.", "Good, thanks.")
SIDE_TOPICS = (
    ("weather", "Freezing out there today, isn't it?", "Ha, no, it's grey and miserable out all week."),
    ("football", "Did you see the football last night?", "Ha, we got thrashed, don't ask."),
    ("joke", "Ha, can you fix my Monday too?", "Ha, worth a try."),
    ("you", "Did you have a good weekend?", "Ha, fair enough."),
    ("christmas", "It's mad here with Christmas coming.", "Honestly, half the office has switched off already."),
)
WISHES = ("Thanks, have a lovely Christmas!", "Lovely, thanks, take care!", "Thanks, have a good day!")
CHAT_RATES = {"hay": 1 / 3, "side": 0.5, "side2": 0.2, "follow": 0.5, "wish": 1 / 3}
_CHAT_NOT = re.compile(r"(?i)silent|says nothing|busy|can't talk|echo|noisy|talks over|are you an ai|no thanks|hold|bug hunter|"
                       r"ray-style|receptionist")
_ASKED_BACK = re.compile(r"(?i)\band you\b|\byou\?|\byourself\b|\bhow are you\b|\bhow about you\b|"
                         r"\bhow'?s (?:it going|your day)\b")
_BYE_LINE = re.compile(r"(?i)\bbye\b|\b(?:got|gotta|have|need) (?:to )?go\b|\bspeak (?:to you )?soon\b")


def chat_plan(persona: dict | None, seed) -> dict:
    """This call's small talk (the same for the same robot call id): {'hay': line or None, 'side': [{'topic', 'at',
    'lines'}], 'wish': line or None}. Empty for the callers whose test is something else."""
    import random
    p = persona or {}
    if p.get("bughunt") or p.get("hold") or p.get("hold_s") or _CHAT_NOT.search(str(p.get("title") or "")):
        return {"hay": None, "side": [], "wish": None}
    rng = random.Random(f"smalltalk-{seed}")
    hay = rng.choice(HAY_LINES) if rng.random() < CHAT_RATES["hay"] else None
    topics = rng.sample(range(len(SIDE_TOPICS)), 2)
    side = []
    if rng.random() < CHAT_RATES["side"]:
        name, remark, follow = SIDE_TOPICS[topics[0]]
        side.append({"topic": name, "at": 1, "lines": [remark] + ([follow] if rng.random() < CHAT_RATES["follow"]
                                                                    else [])})
        if rng.random() < CHAT_RATES["side2"]:
            name, remark, follow = SIDE_TOPICS[topics[1]]
            side.append({"topic": name, "at": 3, "lines": [remark]})
    wish = rng.choice(WISHES) if rng.random() < CHAT_RATES["wish"] else None
    return {"hay": hay, "side": side, "wish": wish, "back": rng.choice(HAY_BACK)}


class ChatLayer:
    """Sits between RobotCall and the persona engine: swaps the caller's line for a 'how are you?' / a side remark
    (the swapped line is said later, once she has answered), and wishes her well after her close before hanging up."""

    def __init__(self, plan: dict):
        self.plan = plan or {}
        self.pending: list[dict] = []                    # lines waiting for her answer first
        self.count = 0                                   # the engine's lines after her first words
        self.wish_at: float | None = None
        self.said = {"hay": None, "side": [], "wish": None}

    def active(self) -> bool:
        return bool(self.plan.get("hay") or self.plan.get("side") or self.plan.get("wish"))

    def next_action(self, eng, t: float):
        if eng.hung_up or eng.answered_at is None:
            return eng.next_action(t)
        if self.wish_at is not None:                     # its wish said: a moment for her answer, then the phone down
            if t < eng.robot_until or eng.sarah_on:
                return None
            answered = eng.sarah_quiet_from is not None and eng.sarah_quiet_from > eng.robot_until
            if (answered and eng._quiet_for(t) >= 0.6) or t >= eng.robot_until + 3.0:
                return eng._hang("after Sarah's close")
            return None
        if self.pending:
            if eng.close_at is not None or eng.bye_at is not None:
                self.pending = []
            elif t - eng.answered_at >= eng.max_call_s:
                return eng._hang("max call length")
            elif t >= eng.robot_until and eng.turns_since_robot >= 1 and not eng.sarah_on and \
                    eng._quiet_for(t) >= eng.gap:
                item = self.pending.pop(0)
                text = item["text"]
                if item["kind"] == "hay_back" and _ASKED_BACK.search(" ".join(eng.heard_since)):
                    text = f"{self.plan.get('back') or HAY_BACK[0]} {text}"
                elif item["kind"] == "follow":
                    self.said["side"][-1]["lines"].append(text)
                return ("say", text)
            else:
                return None
        act = eng.next_action(t)
        if not act:
            return act
        kind, what = act
        wish_ok = bool(self.plan.get("wish")) and self.said["wish"] is None and eng.close_at is not None and \
            eng.bye_at is None and not (eng.said and _BYE_LINE.search(eng.said[-1]))
        if kind == "say" and wish_ok and _BYE_LINE.search(what or "") and len(str(what).split()) <= 3:
            self.said["wish"] = self.plan["wish"]        # its 'Bye.' to her close becomes the wish (then it waits)
            self.wish_at = t
            return ("say", self.plan["wish"])
        if kind == "say":
            return ("say", self._shape(eng, what))
        if kind == "hangup" and what == "after Sarah's close" and wish_ok:
            eng.hung_up = None                           # not yet: a person wishes her well first
            self.said["wish"] = self.plan["wish"]
            self.wish_at = t
            return ("say", self.plan["wish"])
        return act

    def _shape(self, eng, text: str) -> str:
        if eng.sarah_turns == 0 or eng.close_at is not None or eng.sarah_on or _BYE_LINE.search(text or "") or \
                eng.bye_at is not None:
            return text
        n, self.count = self.count, self.count + 1
        if n == 0 and self.plan.get("hay") and self.said["hay"] is None:
            self.said["hay"] = self.plan["hay"]
            self.pending = [{"kind": "hay_back", "text": text}]
            return self.plan["hay"]
        side = next((x for x in self.plan.get("side") or [] if x["at"] == n), None)
        if side is not None:
            self.said["side"].append({"topic": side["topic"], "lines": [side["lines"][0]]})
            self.pending = [{"kind": "follow", "text": x} for x in side["lines"][1:]] + [{"kind": "orig", "text": text}]
            return side["lines"][0]
        return text


_RID = re.compile(r"^\d{1,9}$")


def robot_params(query) -> dict:
    """Asterisk's v(rid=...,token=...,leg=...) -> plain values (digits / token characters only)."""
    get = query.get if hasattr(query, "get") else dict(query or {}).get
    rid = str(get("rid") or "")
    tok = re.sub(r"[^A-Za-z0-9_-]", "", str(get("token") or ""))[:64]
    leg = re.sub(r"[^a-z]", "", str(get("leg") or "").lower())[:8]
    return {"rid": int(rid) if _RID.match(rid) else None, "token": tok or None, "leg": leg or "local"}
