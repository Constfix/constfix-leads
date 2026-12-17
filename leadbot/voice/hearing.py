"""Hearing the caller with a hosted speech-to-text (DEEPGRAM-STT, 17 Dec 2026).

Why: on the voice-agent's CPU, faster-whisper small.en takes ~1.4 s and distil-small.en ~1.1 s per 3 s of speech, so
calls stay on base.en (~0.5 s), which mishears phone audio ('The work is constricts.'). A streaming speech-to-text hears
the caller while they talk; the words are ready ~0.1-0.3 s after the VAD says they stopped.

Providers, best first (limits voice.stt_provider: auto | scribe | deepgram | whisper, default auto):
  - scribe:   ElevenLabs Scribe v2 Realtime, on the SAME ElevenLabs key Sarah's voice uses (Ray upgraded ElevenLabs to
              Creator 12:33 UK; $0.22 an hour of audio on ElevenLabs' API price list). Pipecat's
              ElevenLabsRealtimeSTTService, commit 'manual': our VAD's 'caller stopped' commits the segment.
  - deepgram: Deepgram Nova-3 (en-GB) - dormant unless Ray saves DEEPGRAM_API_KEY.
  - whisper:  the shared faster-whisper on the server (as before).
  auto = the first hosted one whose key is saved AND whose start-up check connected, under the monthly cap for hosted
  hearing (voice.stt_monthly_cap_gbp, default 10); else whisper. A pinned provider is used once its key is saved and its
  check hasn't failed. Mid-call: if the service errors, or twice gives no words for a finished turn, the call switches to
  the shared faster-whisper for the rest of the call, using the turn's own audio (memory only) - never silence.

Turns: agent.Bridge replies to each TranscriptionFrame. A hosted service may send several final pieces for one turn, so
TurnCollector holds them and lets ONE joined transcript through once the VAD says the caller stopped and no new piece came
for the provider's settle time. The VAD's end of turn (vad_stop_s) stays the turn's end (voice.stt_endpointing 'vad').

Keys come from the environment (secrets.env, saved from the Mini App); they are never logged or stored elsewhere.
Spend: the audio seconds sent to the hosted service are written to the spend table (provider 'scribe' / 'deepgram',
their own budget line - budget.OWN_LINES) when a call ends."""
from __future__ import annotations

import logging
import time

log = logging.getLogger("leadbot.voice.agent")

KEYS = {"scribe": "ELEVENLABS_API_KEY", "deepgram": "DEEPGRAM_API_KEY"}
KEY_ENV = KEYS["deepgram"]                               # (kept: the Deepgram key's name)
ORDER = ("scribe", "deepgram")                           # auto: best first
SCRIBE_LISTEN = "wss://api.elevenlabs.io/v1/speech-to-text/realtime"
DG_LISTEN = "wss://api.deepgram.com/v1/listen"
KEYTERMS = ("ConstFix", "block management", "managing agent", "contractors")
USD_PER_MIN = {"scribe": 0.22 / 60, "deepgram": 0.0077}  # ElevenLabs: $0.22/hour; Deepgram Nova-3 streaming: regular
SETTLE_S = {"scribe": 0.05, "deepgram": 0.25}            # scribe commits once per VAD stop; Deepgram sends pieces
FINALIZE_WAIT_S = 1.2           # the caller stopped, no words by then -> this turn through whisper
NO_VAD_FLUSH_S = 1.5            # words arrived but the VAD never said 'stopped' (it missed it): let them through
MISS_LIMIT = 2                  # turns without words before the call switches to whisper for good
RECHECK_S = 600                 # a failed start-up check is tried again after 10 minutes
PREROLL_S = 0.4                 # audio kept from just before the VAD noticed the caller (the first syllable)
MAX_TURN_S = 30                 # at most this much of one turn's audio is kept (memory) - never written anywhere

_STATE: dict = {}               # provider -> {'ok': True/False/None, 'why', 'at' (time.time), 'running'}


def settings(cfg: dict | None) -> dict:
    from .naturalness import settings as nat
    return nat(cfg)


def key(env=None, provider: str = "deepgram") -> str:
    import os
    return str((os.environ if env is None else env).get(KEYS[provider]) or "").strip()


def _st(provider: str) -> dict:
    return _STATE.setdefault(provider, {})


# ---------------------------------------------------------------- spend (the spend table, own budget lines)
def month_spend_gbp(ctx, c: dict) -> float:
    if ctx is None or getattr(ctx, "db", None) is None:
        return 0.0
    from datetime import datetime, timezone
    start = datetime.now(timezone.utc).strftime("%Y-%m-01 00:00:00")
    usd = float(ctx.db.scalar("SELECT SUM(cost_usd) FROM spend WHERE provider IN ('scribe','deepgram') AND ts>=?",
                              (start,), 0.0) or 0.0)
    return usd * float(c.get("usd_gbp") or 0.79)


def record_spend(ctx, seconds: float, call_id=None, provider: str = "deepgram") -> float:
    """The seconds of caller audio sent to the hosted speech-to-text on one call -> spend (USD). Returns the cost."""
    if ctx is None or getattr(ctx, "db", None) is None or seconds <= 0:
        return 0.0
    cost = round(seconds / 60.0 * USD_PER_MIN[provider], 6)
    ctx.db.execute("INSERT INTO spend(provider, units, cost_usd, note) VALUES (?, ?, ?, ?)",
                   (provider, max(1, int(round(seconds))), cost, f"voice call {call_id}" if call_id else "voice call"))
    return cost


# ---------------------------------------------------------------- which speech-to-text a call uses
def choice(cfg: dict | None, ctx=None, env=None, now=time.time) -> dict:
    """{'provider': 'scribe' | 'deepgram' | 'whisper', 'why': str}. Never a key."""
    c = settings(cfg)
    want = str(c.get("stt_provider") or "auto").strip().lower()
    if want not in ("auto",) + ORDER:
        return {"provider": "whisper", "why": "limits voice.stt_provider"}
    cands = ORDER if want == "auto" else (want,)
    saved = [p for p in cands if key(env, p)]
    if not saved:
        return {"provider": "whisper", "why": "no speech-to-text key saved" if want == "auto" else f"no {want} key"}
    cap = float(c.get("stt_monthly_cap_gbp") or c.get("deepgram_monthly_cap_gbp") or 0)
    if cap <= 0:
        return {"provider": "whisper", "why": "hosted speech-to-text monthly cap is £0"}
    if month_spend_gbp(ctx, c) >= cap:
        return {"provider": "whisper", "why": f"hosted speech-to-text monthly cap (£{cap:g}) used"}
    why = []
    for p in saved:
        ok = _st(p).get("ok")
        if ok is True:
            return {"provider": p, "why": "key saved, check passed"}
        if ok is None and want != "auto":
            return {"provider": p, "why": "key saved (check pending)"}
        why.append(f"{p} check {'failed: ' + str(_st(p).get('why') or 'unknown') if ok is False else 'not finished'}")
    return {"provider": "whisper", "why": "; ".join(why)}


def _ws_connect(url: str, hdr: dict, timeout: float):
    import websockets
    try:
        return websockets.connect(url, additional_headers=hdr, open_timeout=timeout)
    except TypeError:                                    # older websockets: extra_headers
        return websockets.connect(url, extra_headers=hdr, open_timeout=timeout)


def _why(e: Exception) -> str:
    status = getattr(getattr(e, "response", None), "status_code", None) or getattr(e, "status_code", None)
    rcvd = getattr(e, "rcvd", None)
    reason = getattr(rcvd, "reason", "") or ""
    return f"{type(e).__name__}{' HTTP ' + str(status) if status else ''}{': ' + reason[:60] if reason else ''}"


def check_scribe(key_: str, c: dict, timeout: float = 6.0) -> tuple[bool, str]:
    """(ElevenLabs' realtime speech-to-text answered?, why not): opens the same endpoint a call uses (Scribe v2
    Realtime, pcm_16000, commit manual), waits for session_started, sends a quarter second of silence. Never the key."""
    import asyncio
    import base64
    import json
    from urllib.parse import urlencode

    q = urlencode({"model_id": str(c.get("scribe_model") or "scribe_v2_realtime"), "audio_format": "pcm_16000",
                   "commit_strategy": "manual", "language_code": str(c.get("scribe_language") or "en")})

    async def go():
        async with _ws_connect(f"{SCRIBE_LISTEN}?{q}", {"xi-api-key": key_}, timeout) as ws:
            while True:
                got = json.loads(await asyncio.wait_for(ws.recv(), timeout))
                kind = str(got.get("message_type") or "")
                if kind == "session_started":
                    await ws.send(json.dumps({"message_type": "input_audio_chunk", "commit": False,
                                              "sample_rate": 16000,
                                              "audio_base_64": base64.b64encode(b"\x00\x00" * 4000).decode()}))
                    return True, kind
                if got.get("error") or kind.endswith("error") or kind in ("quota_exceeded", "rate_limited"):
                    return False, f"{kind}: {str(got.get('error') or '')[:50]}".strip(": ")
    try:
        return asyncio.run(asyncio.wait_for(go(), timeout * 2))
    except Exception as e:                               # noqa: BLE001 - refused: why (never the key)
        return False, _why(e)


def check_deepgram(key_: str, c: dict, timeout: float = 6.0) -> tuple[bool, str]:
    """(Deepgram answered?, why not): the same live endpoint a call uses (Nova-3, linear16 16 kHz), half a second of
    silence, CloseStream, Deepgram's reply. Never logs the key."""
    import asyncio
    import json
    from urllib.parse import urlencode

    q = urlencode({"model": str(c.get("deepgram_model") or "nova-3"),
                   "language": str(c.get("deepgram_language") or "en-GB"),
                   "encoding": "linear16", "sample_rate": 16000, "channels": 1})

    async def go():
        async with _ws_connect(f"{DG_LISTEN}?{q}", {"Authorization": f"Token {key_}"}, timeout) as ws:
            await ws.send(b"\x00\x00" * 8000)
            await ws.send(json.dumps({"type": "CloseStream"}))
            while True:
                got = json.loads(await asyncio.wait_for(ws.recv(), timeout))
                kind = str(got.get("type") or "")
                if kind in ("Results", "Metadata"):
                    return True, kind
                if got.get("err_code") or got.get("error"):
                    return False, str(got.get("err_code") or got.get("error"))[:60]
    try:
        return asyncio.run(asyncio.wait_for(go(), timeout * 2))
    except Exception as e:                               # noqa: BLE001
        return False, _why(e)


CHECKS = {"scribe": check_scribe, "deepgram": check_deepgram}


def ensure_checked(cfg: dict | None, env=None, start=None, probe=None, now=time.time) -> None:
    """At the agent's start-up and at each call start: for every hosted provider with a saved key, run its check in
    the background unless it passed, is running, or failed less than RECHECK_S ago. Never delays anything.
    probe(provider, key, settings) replaces the real checks (tests)."""
    c = settings(cfg)
    want = str(c.get("stt_provider") or "auto").lower()
    if want == "whisper":
        return
    for p in (ORDER if want == "auto" else (want,)) if want in ("auto",) + ORDER else ():
        k = key(env, p)
        st = _st(p)
        if not k or st.get("running") or st.get("ok") is True:
            continue
        if st.get("ok") is False and now() - float(st.get("at") or 0) < RECHECK_S:
            continue
        st["running"] = True

        def run(p=p, k=k, st=st):
            try:
                ok, why = probe(p, k, c) if probe else CHECKS[p](k, c)
            except Exception as e:                       # noqa: BLE001
                ok, why = False, type(e).__name__
            st.update({"ok": bool(ok), "why": why, "at": now(), "running": False})
            if ok:
                log.info("speech-to-text: %s reachable (%s) - calls hear the caller with it", p, why)
            else:
                log.warning("speech-to-text: %s check failed (%s) - tried again in %d min", p, why, RECHECK_S // 60)
        if start is None:
            import threading
            threading.Thread(target=run, name=f"{p}-check", daemon=True).start()
        else:
            start(run)


# ---------------------------------------------------------------- one call's turns (no Pipecat in here: testable)
class TurnCollector:
    """Holds the hosted service's final pieces until the caller's turn is over, then one joined transcript; keeps only
    the current turn's audio (memory) so a turn the service didn't answer goes through whisper; counts the seconds sent
    (spend). Decisions come from due(), polled by the speech-to-text service every ~50 ms."""

    def __init__(self, clock=time.monotonic, sample_rate: int = 16000, settle_s: float = SETTLE_S["deepgram"],
                 finalize_wait_s: float = FINALIZE_WAIT_S, miss_limit: int = MISS_LIMIT, provider: str = "deepgram"):
        self.clock, self.rate, self.provider = clock, int(sample_rate or 16000), provider
        self.settle_s, self.finalize_wait_s, self.miss_limit = settle_s, finalize_wait_s, miss_limit
        self.parts: list[str] = []
        self.speaking = False
        self.stopped_at: float | None = None
        self.last_final_at: float | None = None
        self.got_words = False                           # this turn: the service gave words
        self.buf = bytearray()
        self.pre = bytearray()
        self.dead = False
        self.dead_why: str | None = None
        self.misses = 0
        self.sent_s = 0.0                                # audio seconds sent to the service (spend)
        self.turns_hosted = 0
        self.turns_whisper = 0

    # -- what the pipeline sees
    def audio(self, pcm: bytes, sample_rate: int | None = None) -> None:
        rate = int(sample_rate or self.rate)
        if not self.dead:
            self.sent_s += len(pcm) / 2.0 / rate
        if self.speaking or (self.stopped_at is not None and not self.got_words and not self.dead):
            self.buf += pcm
            cap = MAX_TURN_S * rate * 2
            if len(self.buf) > cap:
                del self.buf[:len(self.buf) - cap]
        else:
            self.pre += pcm
            cap = int(PREROLL_S * rate) * 2
            if len(self.pre) > cap:
                del self.pre[:len(self.pre) - cap]

    def started(self) -> None:
        if not self.speaking and self.stopped_at is None and not self.parts:   # a fresh turn (not a pause in one)
            self.buf = bytearray(self.pre)
            self.got_words = False
        self.speaking = True
        self.stopped_at = None

    def stopped(self) -> None:
        self.speaking = False
        self.stopped_at = self.clock()

    def final(self, text: str | None) -> None:
        t = " ".join(str(text or "").split())
        if t:
            self.parts.append(t)
            self.got_words = True
        self.last_final_at = self.clock()

    def die(self, why: str) -> None:
        if not self.dead:
            self.dead, self.dead_why = True, why[:120]
            log.warning("speech-to-text: %s stopped on this call (%s) - whisper for the rest of the call",
                        self.provider, why)

    # -- what to do now
    def due(self) -> str | None:
        """'flush' (let the joined words through), 'whisper' (this turn's audio through whisper) or None."""
        now = self.clock()
        if self.speaking:
            return None
        if self.parts:
            if self.stopped_at is not None and now - max(self.stopped_at, self.last_final_at or 0) >= self.settle_s:
                return "flush"
            if self.stopped_at is None and self.last_final_at is not None and \
                    now - self.last_final_at >= NO_VAD_FLUSH_S:
                return "flush"
            return None
        if self.stopped_at is None or len(self.buf) < int(0.25 * self.rate) * 2:
            return None
        if self.dead or now - self.stopped_at >= self.finalize_wait_s:
            return "whisper"
        return None

    def take(self) -> str:
        text = " ".join(self.parts).strip()
        self.parts, self.stopped_at, self.last_final_at = [], None, None
        self.buf = bytearray()
        self.got_words, self.misses = False, 0
        self.turns_hosted += 1
        return text

    def take_audio(self) -> bytes:
        """This turn's audio for whisper (a turn the service gave no words for); counts the miss."""
        pcm = bytes(self.buf)
        self.buf, self.stopped_at = bytearray(), None
        self.turns_whisper += 1
        if not self.dead:
            self.misses += 1
            if self.misses >= self.miss_limit:
                self.die(f"no words for {self.misses} turns running")
        return pcm

    def metrics(self) -> dict:
        out = {"stt_provider": f"whisper ({self.provider} failed)" if self.dead else self.provider,
               f"{self.provider}_s": round(self.sent_s, 1), "stt_turns_hosted": self.turns_hosted,
               "stt_turns_whisper": self.turns_whisper}
        if self.dead_why:
            out["stt_fallback"] = self.dead_why
        return out


# ---------------------------------------------------------------- the Pipecat services (only built with a key)
def _lang(code: str):
    """Pipecat's Language for 'en' / 'en-GB' (its settings take the enum; ElevenLabs gets 'eng'), else the string."""
    try:
        from pipecat.transcriptions.language import Language
        return Language(code)
    except Exception:                                    # noqa: BLE001 - an older Pipecat takes the plain code
        return code


def _base(provider: str, c: dict, key_: str):
    """(Pipecat's service class, a function that calls its __init__ on an instance) for the provider."""
    if provider == "scribe":
        from pipecat.services.elevenlabs.stt import ElevenLabsRealtimeSTTService as Svc
        try:
            from pipecat.services.elevenlabs.stt import CommitStrategy
            manual = CommitStrategy.MANUAL
        except ImportError:
            manual = None
        opts = {"model": str(c.get("scribe_model") or "scribe_v2_realtime"),
                "language": _lang(str(c.get("scribe_language") or "en")), "keyterms": list(KEYTERMS)}

        def init(self):
            kw = {"api_key": key_, "sample_rate": 16000, **({"commit_strategy": manual} if manual else {})}
            settings_cls = getattr(Svc, "Settings", None)
            if settings_cls is not None:
                try:
                    return Svc.__init__(self, settings=settings_cls(**opts), **kw)
                except TypeError:
                    pass
            return Svc.__init__(self, **kw)              # older Pipecat: its defaults (scribe_v2_realtime)
        return Svc, init

    from pipecat.services.deepgram.stt import DeepgramSTTService as Svc
    opts = {"model": str(c.get("deepgram_model") or "nova-3"),
            "language": _lang(str(c.get("deepgram_language") or "en-GB")),
            "punctuate": True, "smart_format": True, "interim_results": True,
            "endpointing": int(c.get("deepgram_endpointing_ms") or 300), "keyterm": list(KEYTERMS)}

    def init(self):
        kw = {"api_key": key_, "sample_rate": 16000, "encoding": "linear16"}
        settings_cls = getattr(Svc, "Settings", None)
        if settings_cls is not None:
            try:
                return Svc.__init__(self, settings=settings_cls(**opts), **kw)
            except TypeError:
                pass
        from pipecat.services.deepgram.stt import LiveOptions   # older Pipecat
        lo = {**opts, "language": str(c.get("deepgram_language") or "en-GB")}
        lo["keywords"] = [f"{t}:2" for t in lo.pop("keyterm")]
        return Svc.__init__(self, live_options=LiveOptions(**lo), **kw)
    return Svc, init


def make_stt(c: dict, key_: str, whisper_text, provider: str = "deepgram"):
    """The provider's Pipecat service wrapped so a call gets ONE transcript per turn, falls back to whisper_text(pcm)
    for a turn the service didn't answer and for the rest of the call once it fails, and never passes an error on as
    fatal. .leadbot_hearing is the call's TurnCollector (metrics, spend)."""
    import asyncio

    from pipecat.frames import frames as F
    from pipecat.processors.frame_processor import FrameDirection

    started = tuple(x for x in (getattr(F, "UserStartedSpeakingFrame", None),
                                getattr(F, "VADUserStartedSpeakingFrame", None)) if x)
    stopped = tuple(x for x in (getattr(F, "UserStoppedSpeakingFrame", None),
                                getattr(F, "VADUserStoppedSpeakingFrame", None)) if x)
    audio_cls = getattr(F, "InputAudioRawFrame", None) or getattr(F, "AudioRawFrame")
    error_cls = getattr(F, "ErrorFrame", None)
    tf_cls = F.TranscriptionFrame
    Svc, init = _base(provider, c, key_)

    class HearingSTT(Svc):
        def __init__(self):
            init(self)
            self.leadbot_hearing = TurnCollector(settle_s=SETTLE_S[provider], provider=provider)
            self._leadbot_tick = None
            self._leadbot_last = None

        def _tick_running(self):
            if self._leadbot_tick is None or self._leadbot_tick.done():
                self._leadbot_tick = asyncio.get_running_loop().create_task(self._leadbot_loop())

        async def _leadbot_out(self, text: str):
            last = self._leadbot_last
            try:
                fr = tf_cls(text=text, user_id=getattr(last, "user_id", "") or "",
                            timestamp=getattr(last, "timestamp", "") or "")
            except TypeError:
                fr = tf_cls(text, getattr(last, "user_id", "") or "", getattr(last, "timestamp", "") or "")
            await Svc.push_frame(self, fr, FrameDirection.DOWNSTREAM)

        async def _leadbot_loop(self):
            col = self.leadbot_hearing
            while True:
                await asyncio.sleep(0.05)
                act = col.due()
                if act == "flush":
                    text = col.take()
                    if text:
                        await self._leadbot_out(text)
                elif act == "whisper":
                    pcm = col.take_audio()
                    try:
                        text = await asyncio.to_thread(whisper_text, pcm)
                    except Exception as e:               # noqa: BLE001 - a lost turn, never a dead call
                        log.warning("speech-to-text: whisper fallback %s", type(e).__name__)
                        text = ""
                    if text:
                        await self._leadbot_out(text)

        async def process_frame(self, frame, direction):
            col = self.leadbot_hearing
            self._tick_running()
            if isinstance(frame, audio_cls) and direction == FrameDirection.DOWNSTREAM:
                col.audio(getattr(frame, "audio", b"") or b"", getattr(frame, "sample_rate", None))
                if col.dead:                             # the service is gone: whisper hears this call from now on
                    return
            elif started and isinstance(frame, started):
                col.started()
            elif stopped and isinstance(frame, stopped):
                col.stopped()
            if col.dead and not isinstance(frame, audio_cls):
                await Svc.push_frame(self, frame, direction)   # past the dead service, untouched
                return
            await super().process_frame(frame, direction)

        async def push_frame(self, frame, direction=FrameDirection.DOWNSTREAM):
            col = self.leadbot_hearing
            if error_cls is not None and isinstance(frame, error_cls):
                col.die(f"{provider} error: {str(getattr(frame, 'error', '') or '')[:80]}")
                return                                   # never fatal: whisper takes over
            if isinstance(frame, tf_cls) and direction == FrameDirection.DOWNSTREAM:
                self._leadbot_last = frame
                col.final(getattr(frame, "text", ""))    # held until the turn is over (one transcript a turn)
                return
            await super().push_frame(frame, direction)

        async def push_error(self, *a, **kw):            # every Pipecat version: an error never ends the call
            msg = kw.get("error_msg") or (a[0] if a else "") or kw.get("error") or ""
            self.leadbot_hearing.die(f"{provider} error: {str(getattr(msg, 'error', msg) or '')[:80]}")

        async def cleanup(self):
            t = self._leadbot_tick
            if t is not None and not t.done():
                t.cancel()
            await super().cleanup()

    return HearingSTT()
