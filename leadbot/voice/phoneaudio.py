"""PHONE-AUDIO 17 Dec: how Grace sounds down a real phone line, measured, and her level kept steady.

The audio path (traced 17 Dec; see docs in the PHONE-AUDIO report):
  ElevenLabs PCM 16 kHz (output_format pcm_16000: v4 on Text to Dialogue and the Flash standby alike; acknowledgement
  clips the same) -> Pipecat at 16 kHz in and out (no resampling: the voices' sample_rate is the pipeline's) ->
  Asterisk chan_websocket c(slin16) -> the Telnyx trunk's G.711 (allow=alaw,ulaw): Asterisk's one 16 -> 8 kHz
  resample and the A-law / mu-law encode. One resample, done once. pipecat-asterisk only speaks slin at 12 kHz and
  up, so ElevenLabs can't hand over the line's own 8 kHz A-law / mu-law without replacing that serializer (and STT,
  VAD and Smart Turn would then run on 8 kHz): not worth it - the band above 4 kHz is cut by the phone network anyway.

Here (pure Python - the bot's container has no numpy; numpy is used when present):
- measurements: BS.1770 loudness (LUFS, any sample rate), active speech level, peak, clipping, sibilance;
- phone_line: 300-3400 Hz, a steep anti-alias filter, 8 kHz, G.711 round trip - what a caller hears;
- LevelMatch: Sarah's live voice kept at limits voice.out_level_dbfs (active speech, dBFS on the same scale as the
  callers' caller_dbfs_* metrics), gain changed only between sentences (no pumping), at most +-out_level_max_db,
  peaks held under out_peak_dbfs (the codec never clips);
- normalise_clip: the acknowledgement / holding clips brought to the same level, so they match the voice.
"""
from __future__ import annotations

import math
from array import array

FS_SQUARE = 32768.0                                      # dBFS here: RMS re full-scale square (agent.dbfs's scale)
ACTIVE_FLOOR_DBFS = -45.0                                # 20 ms frames above this count as speech
CLIP_AT = 32600


# ---------------------------------------------------------------------------------------------- samples
def samples(pcm: bytes) -> array:
    a = array("h")
    a.frombytes(pcm[: len(pcm) // 2 * 2])
    return a


def _to_db(ms: float) -> float:
    return 10 * math.log10(ms / (FS_SQUARE * FS_SQUARE)) if ms > 0 else -96.0


def peak_dbfs(x) -> float:
    p = max((abs(v) for v in x), default=0)
    return 20 * math.log10(p / FS_SQUARE) if p else -96.0


def clip_pct(x, at: int = CLIP_AT) -> float:
    n = len(x)
    return round(100.0 * sum(1 for v in x if v >= at or v <= -at) / n, 3) if n else 0.0


def active_level_dbfs(x, rate: int = 16000, floor: float = ACTIVE_FLOOR_DBFS) -> float | None:
    """RMS level of the speech only (20 ms frames above floor) - None if there is no speech."""
    step = max(1, rate // 50)
    tot, n = 0.0, 0
    for i in range(0, len(x) - step + 1, step):
        fr = x[i:i + step]
        ms = sum(v * v for v in fr) / step
        if _to_db(ms) > floor:
            tot += ms * step
            n += step
    return round(_to_db(tot / n), 2) if n else None


# ---------------------------------------------------------------------------------------------- filters
def biquad(x, b0, b1, b2, a1, a2) -> list:
    y, x1, x2, y1, y2 = [], 0.0, 0.0, 0.0, 0.0
    ap = y.append
    for s in x:
        o = b0 * s + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        x2, x1, y2, y1 = x1, s, y1, o
        ap(o)
    return y


def rbj(kind: str, f0: float, rate: int, q: float = 0.7071) -> tuple:
    """RBJ cookbook high-pass / low-pass (b0, b1, b2, a1, a2), normalised."""
    w = 2 * math.pi * f0 / rate
    cw, alpha = math.cos(w), math.sin(w) / (2 * q)
    if kind == "hp":
        b = ((1 + cw) / 2, -(1 + cw), (1 + cw) / 2)
    else:
        b = ((1 - cw) / 2, 1 - cw, (1 - cw) / 2)
    a0 = 1 + alpha
    return b[0] / a0, b[1] / a0, b[2] / a0, -2 * cw / a0, (1 - alpha) / a0


def k_weighting(rate: int) -> tuple[tuple, tuple]:
    """ITU-R BS.1770 K-weighting (shelf + RLB high-pass) for any sample rate (the analogue prototype through the
    bilinear transform, as pyloudnorm does; equals the standard's 48 kHz coefficients at 48 kHz)."""
    g, q, fc = 3.999843853973347, 0.7071752369554196, 1681.974450955533
    k = math.tan(math.pi * fc / rate)
    vh, vb = 10 ** (g / 20), (10 ** (g / 20)) ** 0.4996667741545416
    a0 = 1 + k / q + k * k
    shelf = ((vh + vb * k / q + k * k) / a0, 2 * (k * k - vh) / a0, (vh - vb * k / q + k * k) / a0,
             2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0)
    q2, fc2 = 0.5003270373238773, 38.13547087602444
    k = math.tan(math.pi * fc2 / rate)
    a0 = 1 + k / q2 + k * k
    hp = (1.0, -2.0, 1.0, 2 * (k * k - 1) / a0, (1 - k / q2 + k * k) / a0)
    return shelf, hp


def lufs(x, rate: int = 16000) -> float | None:
    """Integrated loudness (BS.1770-4: 400 ms blocks, 75% overlap, absolute gate -70 LUFS, relative gate -10 LU).
    16-bit samples are scaled to +-1 first. None for silence / too short."""
    shelf, hp = k_weighting(rate)
    y = biquad(biquad([v / FS_SQUARE for v in x], *shelf), *hp)
    blk, hop = int(0.4 * rate), int(0.1 * rate)
    if len(y) < blk:
        return None
    sq = [v * v for v in y]
    pre = [0.0]
    for v in sq:
        pre.append(pre[-1] + v)
    zs = [(pre[i + blk] - pre[i]) / blk for i in range(0, len(y) - blk + 1, hop)]

    def loud(z):
        return -0.691 + 10 * math.log10(z) if z > 0 else -200.0
    gated = [z for z in zs if loud(z) > -70.0]
    if not gated:
        return None
    rel = loud(sum(gated) / len(gated)) - 10.0
    final = [z for z in gated if loud(z) > rel]
    return round(loud(sum(final) / len(final)), 2) if final else None


def band_energy_db(x, rate: int, lo: float | None, hi: float | None) -> float:
    y = [float(v) for v in x]
    if lo:
        for _ in range(2):
            y = biquad(y, *rbj("hp", lo, rate))
    if hi and hi < rate / 2:
        for _ in range(2):
            y = biquad(y, *rbj("lp", hi, rate))
    ms = sum(v * v for v in y) / len(y) if y else 0.0
    return _to_db(ms)


def sibilance_db(x, rate: int = 16000) -> float:
    """Hiss: energy above 4 kHz against the 0.3-4 kHz speech band (16 kHz audio), or 2.5-3.4 kHz against
    0.3-3.4 kHz on the 8 kHz phone line. Higher (closer to 0) = more 's' hiss."""
    if rate >= 16000:
        return round(band_energy_db(x, rate, 4000, None) - band_energy_db(x, rate, 300, 4000), 2)
    return round(band_energy_db(x, rate, 2500, 3400) - band_energy_db(x, rate, 300, 3400), 2)


def _ulaw_round_trip(v: int) -> int:
    from .samples import ulaw_decode, ulaw_encode
    return ulaw_decode(ulaw_encode(v))


def phone_line(pcm16k: bytes) -> bytes:
    """16 kHz -> what a caller hears: 300-3400 Hz, a steep anti-alias low-pass (12th order, like a real resampler -
    the 4th order of samples.phone_line lets 4.6-5.5 kHz hiss fold back into the 2.5-3.4 kHz band and would count it
    as hiss on the line), 8 kHz, a G.711 mu-law round trip. PCM16 at 8 kHz."""
    x = [float(v) for v in samples(pcm16k)]
    if not x:
        return b""
    for _ in range(2):
        x = biquad(x, *rbj("hp", 300.0, 16000))
    for q in (0.5176, 0.7071, 1.9319):                   # Butterworth 6th order, twice
        x = biquad(x, *rbj("lp", 3400.0, 16000, q))
        x = biquad(x, *rbj("lp", 3400.0, 16000, q))
    return array("h", (_ulaw_round_trip(int(max(-32768, min(32767, round(v))))) for v in x[::2])).tobytes()


def measure(pcm16k: bytes) -> dict:
    """The numbers for one render: as made (16 kHz) and as a caller hears it (phone_line: 8 kHz G.711)."""
    x = samples(pcm16k)
    ph = samples(phone_line(pcm16k))
    return {"secs": round(len(x) / 16000, 2), "lufs": lufs(x, 16000), "lufs_phone": lufs(ph, 8000),
            "active": active_level_dbfs(x, 16000), "active_phone": active_level_dbfs(ph, 8000),
            "peak": round(peak_dbfs(x), 2), "clip_pct": clip_pct(x), "clip_pct_phone": clip_pct(ph),
            "sib": sibilance_db(x, 16000), "sib_phone": sibilance_db(ph, 8000)}


# ---------------------------------------------------------------------------------------------- level
def settings(cfg: dict | None) -> dict:
    c = cfg or {}

    def num(k, d, lo, hi):
        try:
            return max(lo, min(hi, float(c.get(k, d))))
        except (TypeError, ValueError):
            return d
    return {"on": c.get("out_level", True) not in (False, "false", "off", 0),
            "target": num("out_level_dbfs", -20.0, -40.0, -6.0), "max_db": num("out_level_max_db", 6.0, 0.0, 12.0),
            "ceiling": num("out_peak_dbfs", -1.0, -12.0, 0.0)}


def gain_pcm(pcm: bytes, gain_db: float, ceiling_dbfs: float = -1.0) -> bytes:
    """pcm x gain, peaks held under the ceiling (the whole buffer turned down just enough - never clipped)."""
    if abs(gain_db) < 0.05 or not pcm:
        return pcm
    g = 10 ** (gain_db / 20)
    lim = FS_SQUARE * 10 ** (ceiling_dbfs / 20)
    try:
        import numpy as np
        a = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16).astype(np.float32)
        p = float(np.abs(a).max()) if a.size else 0.0
        if p * g > lim:
            g = lim / p
        return np.clip(np.rint(a * g), -32768, 32767).astype(np.int16).tobytes()
    except ImportError:
        x = samples(pcm)
        p = max((abs(v) for v in x), default=0)
        if p * g > lim:
            g = lim / p
        return array("h", (max(-32768, min(32767, round(v * g))) for v in x)).tobytes()


def normalise_clip(pcm: bytes, cfg: dict | None = None, max_db: float = 9.0) -> bytes:
    """An acknowledgement / holding clip at the voice's target level (at most +-max_db; unchanged when off)."""
    s = settings(cfg)
    if not s["on"] or not pcm:
        return pcm
    lv = active_level_dbfs(samples(pcm), 16000)
    if lv is None:
        return pcm
    return gain_pcm(pcm, max(-max_db, min(max_db, s["target"] - lv)), s["ceiling"])


class LevelMatch:
    """Sarah's live level: each sentence's speech level measured; the gain for the NEXT sentences moves toward
    target (smoothed, +-max_db), so a sentence is never turned up or down halfway through. prior: the voice's
    measured level from earlier calls (kv), so the first sentence of a call is already right."""

    def __init__(self, cfg: dict | None = None, prior_dbfs: float | None = None, rate: int = 16000):
        s = settings(cfg)
        self.on, self.target, self.max_db, self.ceiling = s["on"], s["target"], s["max_db"], s["ceiling"]
        self.rate = rate
        self.est = prior_dbfs
        self.gain_db = self._gain()
        self._ms, self._n = 0.0, 0
        self.sentences = 0

    def _gain(self) -> float:
        if self.est is None:
            return 0.0
        return round(max(-self.max_db, min(self.max_db, self.target - self.est)), 2)

    def process(self, pcm: bytes) -> bytes:
        """One frame of the voice: measured (speech frames only), then the current gain under the ceiling."""
        if not self.on or not pcm:
            return pcm
        step = max(1, self.rate // 50)
        try:
            import numpy as np
            a = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16).astype(np.float64)
            for i in range(0, a.size, step):
                fr = a[i:i + step]
                if fr.size:
                    self._add(float((fr * fr).mean()), int(fr.size))
        except ImportError:
            x = samples(pcm)
            for i in range(0, len(x), step):
                fr = x[i:i + step]
                if fr:
                    self._add(sum(v * v for v in fr) / len(fr), len(fr))
        return gain_pcm(pcm, self.gain_db, self.ceiling)

    def _add(self, ms: float, n: int) -> None:
        if _to_db(ms) > ACTIVE_FLOOR_DBFS:
            self._ms += ms * n
            self._n += n

    def sentence_done(self) -> None:
        """A sentence ended (TTSStoppedFrame): its level moves the estimate; at least 0.3 s of speech counts."""
        if self._n >= int(0.3 * self.rate):
            lv = _to_db(self._ms / self._n)
            self.est = lv if self.est is None else round(0.6 * self.est + 0.4 * lv, 2)
            self.gain_db = self._gain()
            self.sentences += 1
        self._ms, self._n = 0.0, 0

    def metrics(self) -> dict:
        return {"out_level_raw_dbfs": self.est, "out_gain_db": self.gain_db} if self.on and self.est is not None \
            else {}


KV_LEVEL = "voice.out_level_measured"                    # json {"<voice>|<model>": raw speech level, dBFS}


def prior(ctx, voice: str, model: str) -> float | None:
    import json
    try:
        d = json.loads(ctx.db.kv_get(KV_LEVEL) or "{}")
        v = d.get(f"{voice}|{model}")
        return float(v) if v is not None else None
    except Exception:                                    # noqa: BLE001 - no database / bad value: no prior
        return None


def remember(ctx, voice: str, model: str, level: LevelMatch) -> None:
    """After a call: the voice's measured level kept for the next call's first sentence (smoothed)."""
    import json
    if level.est is None or not level.sentences:
        return
    try:
        d = json.loads(ctx.db.kv_get(KV_LEVEL) or "{}")
        k = f"{voice}|{model}"
        old = d.get(k)
        d[k] = round(level.est if old is None else 0.7 * float(old) + 0.3 * level.est, 2)
        ctx.db.kv_set(KV_LEVEL, json.dumps(d))
    except Exception as e:                               # noqa: BLE001 - never stops a call
        import logging
        logging.getLogger("leadbot.voice.phoneaudio").debug("level not kept: %s", type(e).__name__)
