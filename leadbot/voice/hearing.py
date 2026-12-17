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

import json
import logging
import re
import time
from collections import deque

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
CONNECT_WAIT_S = 1.0            # SARAH-HEARING (Ray's #24, zero caller turns): the hosted service not connected this
                                # long after the call's first audio -> whisper for the whole call (stt_fallback)
RECHECK_S = 600                 # a failed start-up check is tried again after 10 minutes
PREROLL_S = 0.4                 # audio kept from just before the VAD noticed the caller (the first syllable)
MAX_TURN_S = 30                 # at most this much of one turn's audio is kept (memory) - never written anywhere

_STATE: dict = {}               # provider -> {'ok': True/False/None, 'why', 'at' (time.time), 'running'}


def settings(cfg: dict | None) -> dict:
    from .naturalness import settings as nat
    return nat(cfg)


def _on(v) -> bool:
    return v is True or str(v).strip().lower() in ("1", "true", "on", "yes")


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


def record_spend(ctx, seconds: float, call_id=None, provider: str = "deepgram", premium: float = 1.0,
                 usd_h: float | None = None) -> float:
    """The seconds of caller audio sent to the hosted speech-to-text on one call -> spend (USD). Returns the cost.
    premium: HEARING-VOCAB - ElevenLabs adds 20% to audio transcribed with keyterms. usd_h: HEARING-10 - another price
    per hour (Scribe batch, the second listens)."""
    if ctx is None or getattr(ctx, "db", None) is None or seconds <= 0:
        return 0.0
    if usd_h is not None:
        cost = round(seconds / 3600.0 * float(usd_h), 6)
    else:
        cost = round(seconds / 60.0 * USD_PER_MIN[provider] * max(1.0, float(premium or 1.0)), 6)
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


def check_scribe(key_: str, c: dict, timeout: float = 6.0, terms: list[str] | None = None) -> tuple[bool, str]:
    """(ElevenLabs' realtime speech-to-text answered?, why not): opens the same endpoint a call uses (Scribe v2
    Realtime, pcm_16000, commit manual, terms as keyterms), waits for session_started, sends a quarter second of
    silence. Never the key."""
    import asyncio
    import base64
    import json
    from urllib.parse import urlencode

    q = urlencode({"model_id": str(c.get("scribe_model") or "scribe_v2_realtime"), "audio_format": "pcm_16000",
                   "commit_strategy": "manual", "language_code": str(c.get("scribe_language") or "en"),
                   **({"keyterms": list(terms)} if terms else {})}, doseq=True)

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


def check_scribe_vocab(key_: str, c: dict, timeout: float = 6.0, check=None) -> tuple[bool, str]:
    """HEARING-VOCAB: the start-up check with our keyterms. Refused with them but fine without -> Scribe is used and
    calls send no keyterms (_STATE['scribe']['keyterms_ok'] False), so a keyterm ElevenLabs dislikes never costs the
    hosted hearing."""
    check = check or check_scribe
    terms = vocab_terms(c)
    ok, why = check(key_, c, timeout, terms=terms)
    if ok:
        _st("scribe")["keyterms_ok"] = True
        return ok, f"{why}, {len(terms)} keyterms"
    ok2, why2 = check(key_, c, timeout, terms=None)
    if ok2:
        _st("scribe")["keyterms_ok"] = False
        log.warning("speech-to-text: scribe refused our keyterms (%s) - calls send none", why)
        return True, f"{why2} (keyterms refused: {why})"
    return False, why2


CHECKS = {"scribe": check_scribe_vocab, "deepgram": check_deepgram}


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
                 finalize_wait_s: float = FINALIZE_WAIT_S, miss_limit: int = MISS_LIMIT, provider: str = "deepgram",
                 at_once: bool = False):
        self.clock, self.rate, self.provider = clock, int(sample_rate or 16000), provider
        self.model = provider                            # SARAH-TIMING: the hosted model that hears (make_stt sets it)
        self.settle_s, self.finalize_wait_s, self.miss_limit = settle_s, finalize_wait_s, miss_limit
        # LATENCY 17 Dec: Scribe (commit 'manual') answers each commit - our VAD's stop - with ONE final: let it
        # through the moment it arrives (no settle wait, no 50 ms poll); commit_ms: stop -> its words, per turn
        self.at_once = bool(at_once)
        self.commit_ms: list[int] = []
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
        self.keyterms = 0                                # HEARING-VOCAB: keyterms sent with this call's audio
        self.premium = 1.0                               # ... and what they add to the audio's price
        self.second_tried = self.second_used = self.second_late = 0      # HEARING-10: two-pass final words
        self.second_ms: list[int] = []
        self.second_s = 0.0                              # audio sent for a second listen (Scribe batch: spend)
        self.context_updates = 0                         # HEARING-10: per-turn context keyterms sent
        self.probs: list = []                            # SARAH-HEARING: this turn's (word, probability) so far
        self.last_heard: tuple | None = None             # ... the last turn let through: (its words, doubt())
        self.heard_sure = self.heard_unsure = 0
        self.heard_used = 0                              # SARAH-HEARING 8/: judgements the call really used
        self.vad_stops = 0                               # SARAH-HEARING 9/: the VAD's 'stopped' seen by the hearing
        self.connected: bool | None = None               # ... the hosted socket seen open (None: not checked)
        self.short_conf: list = []                       # ... and each short turn's numbers (never its words)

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
        self.vad_stops += 1

    def final(self, text: str | None, probs=None) -> None:
        t = " ".join(str(text or "").split())
        if t:
            self.parts.append(t)
            self.got_words = True
            self.probs.extend(probs or ())               # SARAH-HEARING: the words' confidence, when the service gave it
        self.last_final_at = self.clock()
        if t and self.stopped_at is not None and not self.speaking and len(self.commit_ms) < 60:
            self.commit_ms.append(round((self.last_final_at - self.stopped_at) * 1000))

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
            if self.at_once and self.stopped_at is not None and (self.last_final_at or 0) >= self.stopped_at:
                return "flush"                           # LATENCY: the commit's answer - at once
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
        self.heard(text, self.probs)
        self.parts, self.stopped_at, self.last_final_at, self.probs = [], None, None, []
        self.buf = bytearray()
        self.got_words, self.misses = False, 0
        self.turns_hosted += 1
        return text

    def heard(self, text: str, probs=None) -> str | None:
        """SARAH-HEARING: how sure the hearing is of the turn it lets through (doubt()); kept for doubt_for()."""
        d = doubt(text, probs) if text else None
        got = _split_conf(text, probs) if text else None
        if got is not None and len(self.short_conf) < 30:    # SARAH-HEARING 8/: [words, lowest ordinary, lowest name]
            names, plain = got
            self.short_conf.append([len(names) + len(plain), round(min(plain), 2) if plain else None,
                                    round(min(names), 2) if names else None])
        self.last_heard = (text, d) if text else None
        self.heard_sure += d == "sure"
        self.heard_unsure += d == "unsure"
        return d

    def doubt_for(self, text: str | None) -> str | None:
        """'sure' / 'unsure' for the words the agent is about to answer, if they are the last turn's words as heard
        (fixed or joined words: None - the text rules decide)."""
        got = self.last_heard
        if not got or not got[1] or norm_text(text or "") != norm_text(got[0]):
            return None
        self.heard_used += 1
        return got[1]

    def take_audio(self) -> bytes:
        """This turn's audio for whisper (a turn the service gave no words for); counts the miss."""
        self.probs, self.last_heard = [], None
        pcm = bytes(self.buf)
        self.buf, self.stopped_at = bytearray(), None
        self.turns_whisper += 1
        if not self.dead:
            self.misses += 1
            if self.misses >= self.miss_limit:
                self.die(f"no words for {self.misses} turns running")
        return pcm

    def diagnose(self) -> dict:
        """SARAH-HEARING 9/ (Ray's #24): numbers that say where the words were lost - no audio sent, the VAD's 'stopped'
        never reached the hearing, the socket never open, or turns that gave nothing. Never words."""
        return {"provider": self.provider, "dead": self.dead, "why": self.dead_why, "audio_s": round(self.sent_s, 1),
                "vad_stops": self.vad_stops, "connected": self.connected, "turns_hosted": self.turns_hosted,
                "turns_whisper": self.turns_whisper, "misses": self.misses, "buffered_s":
                round(len(self.buf) / 2.0 / max(1, self.rate), 1)}

    def metrics(self) -> dict:
        out = {"stt_provider": f"whisper ({self.provider} failed)" if self.dead else self.provider,
               f"{self.provider}_s": round(self.sent_s, 1), "stt_turns_hosted": self.turns_hosted,
               "stt_turns_whisper": self.turns_whisper}
        if self.commit_ms:                               # LATENCY: the caller's turn over -> the service's words
            c = sorted(self.commit_ms)
            out.update({"stt_commit_ms_median": c[len(c) // 2], "stt_commit_ms_max": c[-1],
                        "stt_commit_ms": self.commit_ms[:20]})
        if self.dead_why:
            out["stt_fallback"] = self.dead_why
        if self.keyterms:
            out["stt_keyterms"] = self.keyterms
        if self.second_tried:                            # HEARING-10
            out.update({"stt_second_tried": self.second_tried, "stt_second_used": self.second_used,
                        "stt_second_late": self.second_late, "stt_second_ms": self.second_ms[:20],
                        "stt_second_s": round(self.second_s, 1)})
        if self.context_updates:
            out["stt_context_updates"] = self.context_updates
        if self.heard_sure or self.heard_unsure:         # SARAH-HEARING: short turns judged by word confidence
            out.update({"stt_heard_sure": self.heard_sure, "stt_heard_unsure": self.heard_unsure,
                        "stt_heard_used": self.heard_used})
        if self.short_conf:                              # SARAH-HEARING 8/: Scribe's calibration on real calls
            out["stt_short_conf"] = self.short_conf
        return out


# ---------------------------------------------------------------- the Pipecat services (only built with a key)
def _lang(code: str):
    """Pipecat's Language for 'en' / 'en-GB' (its settings take the enum; ElevenLabs gets 'eng'), else the string."""
    try:
        from pipecat.transcriptions.language import Language
        return Language(code)
    except Exception:                                    # noqa: BLE001 - an older Pipecat takes the plain code
        return code


def word_conf_on(c: dict | None) -> bool:
    """SARAH-HEARING: Scribe sends each turn's words with their confidence (include_timestamps; no extra cost) -
    limits voice.stt_word_conf, default on."""
    return _on((c or {}).get("stt_word_conf", True))


def _base(provider: str, c: dict, key_: str, terms: list[str] | None = None, filter_bg: bool = False):
    """(Pipecat's service class, a function that calls its __init__ on an instance) for the provider. terms: the
    call's vocabulary (HEARING-VOCAB, vocab_terms) - Scribe keyterms, Deepgram keyterm; None = KEYTERMS."""
    terms = list(KEYTERMS) if terms is None else list(terms)
    if provider == "scribe":
        from pipecat.services.elevenlabs.stt import ElevenLabsRealtimeSTTService as Svc
        try:
            from pipecat.services.elevenlabs.stt import CommitStrategy
            manual = CommitStrategy.MANUAL
        except ImportError:
            manual = None
        opts = {"model": str(c.get("scribe_model") or "scribe_v2_realtime"),
                "language": _lang(str(c.get("scribe_language") or "en")),
                **({"keyterms": terms[:SCRIBE_MAX_TERMS]} if terms else {}),
                **({"filter_background_audio": True} if filter_bg else {})}   # HEARING-11 (bench: rt_v2_fb)

        def init(self):
            kw = {"api_key": key_, "sample_rate": 16000, **({"commit_strategy": manual} if manual else {}),
                  **({"include_timestamps": True} if word_conf_on(c) else {})}    # SARAH-HEARING: word confidence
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
            "endpointing": int(c.get("deepgram_endpointing_ms") or 300), "keyterm": terms[:DEEPGRAM_MAX_TERMS]}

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


def make_stt(c: dict, key_: str, whisper_text, provider: str = "deepgram", terms: list[str] | None = None,
             second: dict | None = None):
    """The provider's Pipecat service wrapped so a call gets ONE transcript per turn, falls back to whisper_text(pcm)
    for a turn the service didn't answer and for the rest of the call once it fails, and never passes an error on as
    fatal. .leadbot_hearing is the call's TurnCollector (metrics, spend). terms: the call's vocabulary. second:
    HEARING-10 second_settings() - the two-pass final words and the per-turn context keyterms (Scribe only)."""
    import asyncio

    from pipecat.frames import frames as F
    from pipecat.processors.frame_processor import FrameDirection

    started = tuple(x for x in (getattr(F, "UserStartedSpeakingFrame", None),
                                getattr(F, "VADUserStartedSpeakingFrame", None)) if x)
    stopped = tuple(x for x in (getattr(F, "UserStoppedSpeakingFrame", None),
                                getattr(F, "VADUserStoppedSpeakingFrame", None)) if x)
    audio_cls = getattr(F, "InputAudioRawFrame", None) or getattr(F, "AudioRawFrame")
    error_cls = getattr(F, "ErrorFrame", None)
    interim_cls = getattr(F, "InterimTranscriptionFrame", None)
    tf_cls = F.TranscriptionFrame
    if provider == "scribe" and _st("scribe").get("keyterms_ok") is False:
        terms = []                                       # HEARING-VOCAB: its start-up check refused our keyterms
    sp = {**SECOND_DEFAULTS, **(second or {})} if provider == "scribe" else dict(SECOND_DEFAULTS, stt_second_pass=False,
                                                                                 stt_context_terms=False)
    Svc, init = _base(provider, c, key_, terms, filter_bg=bool(sp.get("stt_filter_background")))
    n_terms = len(list(KEYTERMS) if terms is None else terms)
    base_terms = list(KEYTERMS if terms is None else terms)

    class HearingSTT(Svc):
        def __init__(self):
            init(self)
            self.leadbot_hearing = TurnCollector(settle_s=SETTLE_S[provider], provider=provider,
                                                 at_once=provider == "scribe" and _on(c.get("stt_flush_at_once", True)))
            self.leadbot_hearing.keyterms = n_terms      # HEARING-VOCAB: the call's vocabulary (metrics, spend)
            self.leadbot_hearing.model = str(c.get("scribe_model") or "scribe_v2_realtime") if provider == "scribe" \
                else str(c.get("deepgram_model") or "nova-3")    # SARAH-TIMING: metrics stt_model
            if provider == "scribe" and n_terms:
                self.leadbot_hearing.premium = KEYTERM_PREMIUM
            self._leadbot_tick = None
            self._leadbot_last = None
            self.leadbot_kind = None                     # HEARING-10: () -> what Sarah just asked (agent sets it)
            self._lb_partial = ""                        # the service's latest partial words this turn
            self._lb_second = None                       # (task, started at) - this turn's second listen
            self._lb_ctx = None                          # the context keyterms now in force
            self._lb_audio_at = None                     # SARAH-HEARING: the call's first audio (connect watchdog)
            self._lb_connected = False

        def _kind(self):
            fn = self.leadbot_kind
            try:
                return fn() if callable(fn) else None
            except Exception:                            # noqa: BLE001
                return None

        def _second_start(self):
            """At the caller's 'stopped': a second, more accurate listen to this turn's audio (Scribe batch) when it
            holds a name / address / number, or Sarah just asked for one."""
            col = self.leadbot_hearing
            if not sp["stt_second_pass"] or col.dead or not key_:
                return
            kind = self._kind()
            pcm = bytes(col.buf)
            if len(pcm) < int(0.3 * col.rate) * 2:
                return
            if kind in ("email", "firm") or needs_second_pass(self._lb_partial):
                wait = True                              # a name / address: worth waiting for (up to the budget)
            elif len(pcm) <= int(SHORT_TURN_S * col.rate) * 2:
                wait = False                             # a short answer: only if the realtime words never come
            else:
                return
            col.second_tried += 1
            col.second_s += len(pcm) / 2.0 / col.rate
            self._lb_second = (asyncio.get_running_loop().create_task(asyncio.to_thread(
                batch_text, pcm, key_, sp["stt_second_model"], context_terms(base_terms, kind))), col.clock(), kind,
                wait)

        async def _second_pass(self, text: str) -> str:
            """The realtime words, or the second listen's if it came within the budget (and suits what was asked)."""
            got, self._lb_second = self._lb_second, None
            self._lb_partial = ""
            if got is None:
                return text
            task, at, kind, wait = got
            col = self.leadbot_hearing
            if not wait and text.strip() and not task.done() and not _TAIL_END.search(text):
                return text                              # a short answer heard in time: never held for the batch
            budget = sp["stt_second_budget_email_ms"] if kind == "email" else sp["stt_second_budget_ms"]
            left = budget / 1000.0 - (col.clock() - at)
            try:
                other = await asyncio.wait_for(asyncio.shield(task), max(0.0, left))
            except (asyncio.TimeoutError, TimeoutError):
                col.second_late += 1
                return text
            except Exception as e:                       # noqa: BLE001 - the realtime words stand
                log.info("speech-to-text: second listen failed (%s)", type(e).__name__)
                return text
            if len(col.second_ms) < 30:
                col.second_ms.append(round((col.clock() - at) * 1000))
            pick, which = choose_words(text, other, kind, base_terms)
            if which == "second":
                col.second_used += 1
            return pick

        async def _context(self):
            """HEARING-10: Sarah asked for an address / a firm / a yes-no: the keyterms for the answer stress it. Sent
            between turns (any waiting silence committed first, so they apply to the very next turn)."""
            col = self.leadbot_hearing
            if not sp["stt_context_terms"] or col.dead or col.speaking or col.parts or col.stopped_at is not None:
                return
            kind = self._kind() or "open"
            if kind == self._lb_ctx:
                return
            ws = getattr(self, "_websocket", None)
            if ws is None:
                return
            self._lb_ctx = kind
            try:
                await ws.send(json.dumps({"message_type": "input_audio_chunk", "audio_base_64": "", "commit": True,
                                          "sample_rate": 16000}))
                await ws.send(json.dumps({"message_type": "update_keyterms",
                                          "keyterms": context_terms(base_terms, kind)}))
                col.context_updates += 1
            except Exception as e:                       # noqa: BLE001 - the call's vocabulary stays
                log.info("speech-to-text: context keyterms not sent (%s)", type(e).__name__)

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

        def _connect_check(self):
            """SARAH-HEARING (Ray's #24: audio came in, no words ever reached a turn): the hosted service's socket is
            not open CONNECT_WAIT_S after the call's first audio -> whisper hears the whole call (logged)."""
            col = self.leadbot_hearing
            if col.dead or self._lb_connected or self._lb_audio_at is None or not hasattr(self, "_websocket"):
                return
            ws = getattr(self, "_websocket", None)
            if ws is not None and getattr(getattr(ws, "state", None), "name", "OPEN") == "OPEN":
                self._lb_connected = col.connected = True
                return
            if col.clock() - self._lb_audio_at >= CONNECT_WAIT_S:
                col.connected = False
                col.die(f"{provider} not connected {CONNECT_WAIT_S:g} s after the call's audio began")

        async def _leadbot_loop(self):
            col = self.leadbot_hearing
            while True:
                await asyncio.sleep(0.05)
                self._connect_check()
                act = col.due()
                if act == "flush":
                    text = await self._second_pass(col.take())
                    if text:
                        await self._leadbot_out(text)
                elif act == "whisper":
                    pcm = col.take_audio()
                    text = await self._second_pass("")       # HEARING-10: Scribe batch beats whisper when it came
                    if not text:
                        try:
                            text = await asyncio.to_thread(whisper_text, pcm)
                        except Exception as e:           # noqa: BLE001 - a lost turn, never a dead call
                            log.warning("speech-to-text: whisper fallback %s", type(e).__name__)
                            text = ""
                    if text:
                        await self._leadbot_out(text)
                else:
                    await self._context()

        async def process_frame(self, frame, direction):
            col = self.leadbot_hearing
            self._tick_running()
            if isinstance(frame, audio_cls) and direction == FrameDirection.DOWNSTREAM:
                if self._lb_audio_at is None:
                    self._lb_audio_at = col.clock()      # SARAH-HEARING: the connect watchdog starts here
                col.audio(getattr(frame, "audio", b"") or b"", getattr(frame, "sample_rate", None))
                if col.dead:                             # the service is gone: whisper hears this call from now on
                    return
            elif started and isinstance(frame, started):
                col.started()
            elif stopped and isinstance(frame, stopped):
                col.stopped()
                self._second_start()                     # HEARING-10: a second listen, in parallel with the commit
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
                res = getattr(frame, "result", None)     # SARAH-HEARING: Scribe's words with their logprob
                col.final(getattr(frame, "text", ""),    # held until the turn is over (one transcript a turn)
                          word_probs(res.get("words")) if isinstance(res, dict) else None)
                if col.at_once and col.due() == "flush":     # LATENCY: the turn is over and these are its words
                    text = await self._second_pass(col.take())
                    if text:
                        await self._leadbot_out(text)
                return
            if interim_cls is not None and isinstance(frame, interim_cls):
                self._lb_partial = str(getattr(frame, "text", "") or "")      # HEARING-10: decides a second listen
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


# ---------------------------------------------------------------- PHANTOM 17 Dec: what Sarah 'heard' that nobody said
# Ray's test call 9 (13:02 UK): 'she keeps talking and doesn't even listen', 'I didn't even say anything'. Pipecat's
# 'bot stopped speaking' comes when the voice has finished MAKING the audio, not when the phone has finished PLAYING it
# (pipecat-asterisk hands Asterisk up to ~16 s at once), so while most of Sarah's sentence was still playing the line
# counted as open: her own voice coming back down the line (echo) and line noise were transcribed ('and up.', 'I feel
# you're perfect.') and answered, each reply queued behind the last (reply gaps 10.9 s and 15.9 s), so she talked on
# without a break. What is heard now (limits voice.*, ECHO_DEFAULTS):
#   - EchoGuard (before the VAD): while her audio is audible at the phone (the playout clock, bridge.audible) the caller's
#     audio is replaced by silence - the VAD, Smart Turn and speech-to-text (Scribe included) get nothing to hear - unless
#     it is clearly louder than her echo (barge_margin_db over the echo level measured on this call, never under
#     barge_floor_dbfs) for barge_in_s: a real barge-in, which stops her; the start of their words is replayed.
#   - SegmentMeter (after the VAD): each caller segment's voiced time and level.
#   - screen(): a segment that began while she was audible and was no barge-in is never a turn (echo); words that match
#     what she just said are echo; a segment under the speech floor (min_speech_s / min_speech_dbfs) is not a turn; the
#     speech-to-text's stock inventions ('Thank you.', 'you', 'Bye.', 'and up.') from a short, quiet segment are dropped.
#   - every segment's numbers (never words) -> the call's metrics (hearing_segments), counts echo_dropped /
#     phantom_dropped / barge_ins, and the echo level, so the next test call shows what happened.
ECHO_DEFAULTS = {
    "echo_gate": True,           # False: caller audio is never replaced while Sarah talks (the text checks still run)
    "barge_margin_db": 8.0,      # caller audio over Sarah counts only this much louder than her echo on this line ...
    "barge_floor_dbfs": -42.0,   # ... and never quieter than this (Ray's voice on call 9: p95 -35.7 dBFS)
    "barge_in_s": 0.4,           # ... kept up this long (gaps up to BARGE_GAP_S bridged): then she stops
    "echo_text_ratio": 0.78,     # words this close to what she just said (0-1) are her echo
    "min_speech_s": 0.2,         # a segment with less audio at or over min_speech_dbfs than this is not a turn
    "min_speech_dbfs": -55.0,
    "phantom_dbfs": -48.0,       # the speech-to-text's stock phrases from a segment quieter than this (90th pct) ...
    "phantom_max_s": 1.5,        # ... and with no more voiced audio than this are dropped
    # SARAH-TIMING 17 Dec (robot call #212: 'Can you print the service charge letters?' from someone in the caller's
    # office, ~15-25 dB under the caller - Sarah answered it twice): a segment this much quieter (90th pct) than the
    # caller's own voice on this call is someone in the background, not a turn (0 = off; opt-outs and 'are you a
    # robot?' always count)
    "background_db": 12.0,
}
BACKGROUND_MIN_TURNS = 2         # the caller's own level is known after this many of their turns
BACKGROUND_KEEP = 6              # ... from their last this many
BARGE_GAP_S = 0.12               # a dip this short inside a barge-in (between syllables) does not restart it
# TIMING2 17 Dec (CALL-TEST bench: 'Sorry, can I just stop you there?' stopped her 1.09 s after they began - the pause
# after 'Sorry' restarted the count): clear speech is counted over a short window instead, pauses between words allowed
BARGE_WINDOW_S = 0.8             # barge_in_s of the caller's audio within this long ...
BARGE_SURE_DB = 6.0              # ... at least half of it this much over the threshold (her echo almost never is)
BARGE_CONF = 0.6                 # ... and, where a speech model scores the line, speech in it (not a bang or a cough)
# TIMING4 17 Dec: in the first second of her answer (the caller carrying on after a pause) a lower bar
CARRY_BARGE_S = 0.2              # this much of their voice ...
CARRY_WINDOW_S = 0.4             # ... within this long ...
CARRY_DB = 3.0                   # ... this much over the expected echo (or within this of the barge-in threshold) ...
CARRY_FLOOR_DB = 6.0             # ... and never quieter than barge_floor_dbfs minus this
# SARAH-INTERRUPT lesson 7: on a line that carries (almost) none of her echo, clear speech stops her sooner
QUIET_ECHO_DBFS = -60.0          # her echo's level (75th percentile) at or under this: a line with no echo of her
QUICK_BARGE_S = 0.2              # ... this much clear speech ...
QUICK_WINDOW_S = 0.3             # ... within this long stops her
BARGE_WARMUP_N = 25              # frames (~0.5 s) of her echo measured before the echo level is trusted
PREROLL_MAX_S = 1.0              # the start of a barge-in kept and replayed (the first words), at most
FLUSH_MAX_S = 0.3                # ... and of words begun just as her echo tail ended
SHORT_PLAY_S = 1.5               # SARAH-TIMING: her audio this short ('Got it.', 'Mm.') - words under it ...
SHORT_PLAY_MIN_S = 0.15          # ... this much over her expected echo come through once it ends
FRAME_S = 0.02
ECHO_AFTER_S = 1.5               # words starting this long after she was last audible can't be her echo
ECHO_MIN_WORDS = 4               # shorter words match her by chance ('Yeah, go on' / '... go on your list')
SEGMENTS_KEPT = 40               # per-segment numbers kept for the call's metrics
# the speech-to-text's inventions on near-silence (whisper was trained on subtitled video); only from a short, quiet
# segment, so a caller's real 'Thank you.' at speaking level still counts
HALLUCINATIONS = frozenset({
    "you", "thank you", "thanks", "thank you very much", "thank you so much", "thanks a lot", "bye", "bye bye",
    "goodbye", "and up", "and", "so", "oh", "uh", "um", "hmm", "mm", "i", "the", "a", "and so", "thanks for watching",
    "thank you for watching", "thank you very much for watching", "please subscribe", "subscribe",
    "subtitles by the amara org community", "transcribed by", "music", "applause", "laughter", "silence", "inaudible",
    "foreign", "blank audio", "the end", "see you next time", "i'll see you next time", "you know", "and then",
})


def echo_settings(cfg: dict | None) -> dict:
    """ECHO_DEFAULTS with limits voice.* overrides, clamped to sane ranges."""
    c = cfg or {}
    out = dict(ECHO_DEFAULTS)
    ranges = {"barge_margin_db": (0.0, 30.0), "barge_floor_dbfs": (-70.0, -10.0), "barge_in_s": (0.15, 1.5),
              "echo_text_ratio": (0.5, 1.0), "min_speech_s": (0.0, 1.0), "min_speech_dbfs": (-80.0, -20.0),
              "phantom_dbfs": (-80.0, -20.0), "phantom_max_s": (0.0, 5.0), "background_db": (0.0, 40.0)}
    for k, (lo, hi) in ranges.items():
        try:
            v = c.get(k)
            out[k] = min(max(float(v), lo), hi) if v not in (None, "") else out[k]
        except (TypeError, ValueError):
            pass
    g = c.get("echo_gate")
    if g not in (None, ""):
        out["echo_gate"] = str(g).strip().lower() not in ("0", "false", "no", "off")
    return out


def level_dbfs(pcm: bytes) -> float:
    """16-bit PCM -> RMS level in dBFS (-96 for silence)."""
    import math
    n = len(pcm) // 2
    if not n:
        return -96.0
    try:
        import numpy as np
        a = np.frombuffer(pcm[: n * 2], dtype=np.int16).astype(np.float64)
        ms = float((a * a).mean())
    except ImportError:                                  # pragma: no cover - numpy is a core dependency
        from array import array
        a = array("h")
        a.frombytes(pcm[: n * 2])
        ms = sum(x * x for x in a) / n
    return max(-96.0, 20 * math.log10(math.sqrt(ms) / 32768.0)) if ms > 0 else -96.0


def _pct(xs, p: float):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(len(xs) * p))] if xs else None


class EchoGuard:
    """Between the caller's line and the VAD. While Sarah is audible at the phone (audible(now): the playout clock +
    its echo tail) the caller's audio is replaced by silence - unless it is a barge-in: louder than her echo on this
    line by barge_margin_db (never under barge_floor_dbfs), kept up for barge_in_s. Then frame() says so once (the caller
    stops her) and returns the barge-in's start plus this frame, and the line stays open until her audio is over. If
    the caller was already talking when her audio started (a short 'Mm.' from her), they keep the floor while they
    talk. No barge-in before her echo on this line has been measured (BARGE_WARMUP_N quiet frames under her audio): a
    loud echo must never cut her off. Pure logic: the agent's EchoGuard stage calls frame() for every caller audio frame.

    Two ways a barge-in is heard (TIMING2 17 Dec, CALL-TEST bench: 'Sorry, can I just stop you there?' - the comma
    after 'Sorry' restarted the old count, so she stopped 1.09 s after they began):
      - clear speech: in the last BARGE_WINDOW_S, barge_in_s of audio over the threshold, at least half of it
        BARGE_SURE_DB clearer still, and (when a speech model scores the line: confidence) speech somewhere in it.
        Pauses between words don't restart it; her echo can't do it (it sits under its own 75th percentile + margin
        most of the time, and almost never BARGE_SURE_DB over that);
      - the old rule: barge_in_s of audio over the threshold with no dip longer than BARGE_GAP_S."""

    def __init__(self, s: dict | None = None, audible=None, caller_talking=None, clock=time.monotonic,
                 confidence=None, model: EchoModel | None = None, relaxed=None, caller_floor=None):
        self.s = {**ECHO_DEFAULTS, **(s or {})}
        self.caller_floor = caller_floor                 # SARAH-INTERRUPT: () -> dBFS the caller's own voice reaches
        self.clean_echo = False                          # SARAH-INTERRUPT: never learn their short words as her echo
        self.quick_yield = False                         # SARAH-INTERRUPT lesson 7: stop sooner on a line with no echo
        self.words_not_echo = 0                          # ... runs kept out of her echo level
        self.audible = audible or (lambda now: False)
        self.caller_talking = caller_talking or (lambda: False)
        self.clock = clock
        self.confidence = confidence                     # pcm -> speech confidence 0-1 or None (a Silero scorer)
        self.model = model                               # TIMING3: her own audio -> the echo expected now
        self.relaxed = relaxed                           # TIMING4: now -> True in the first second of her answer
        self.last_rule: str | None = None                # the rule of the last barge-in
        self.levels: deque = deque(maxlen=500)          # the line while she is audible (~10 s): her echo + noise
        self.win: deque = deque()                        # [pcm, level, s, at, over echo] - last PREROLL_MAX_S
        self.win_s = 0.0
        self.confs: deque = deque()                      # (at, confidence) over the last BARGE_WINDOW_S
        self.run_s = 0.0                                 # the old rule: loud audio in the current run ...
        self.gap_s = 0.0                                 # ... and quiet since its last loud frame
        self.run_lv: list = []                           # ... its loud levels: her echo, if it dies away
        self.was_audible = False
        self.floor = "sarah"                             # who had the floor when her audio started
        self.barged = False                              # a barge-in let through: open until her audio is over
        self.guarded_s = 0.0                             # caller audio replaced by silence (seconds)
        self.barge_ins = 0
        self.barge_log: list = []                        # per barge-in: its level and the threshold it beat
        self.bursts = 0                                  # stretches of speech-level sound kept from the VAD (proof)
        self._burst_s = 0.0                              # ... the one going on (over min_speech_dbfs)
        self._burst_gap = 0.0
        self.last_barge_at: float | None = None
        self.audible_since: float | None = None          # her audio became audible at
        self.audible_until: float | None = None          # ... and was last audible at

    def echo_dbfs(self) -> float | None:
        """Her echo's level on this line (75th percentile while audible), once measured."""
        return _pct(self.levels, 0.75) if len(self.levels) >= BARGE_WARMUP_N else None

    def threshold(self) -> float:
        est = self.echo_dbfs()
        floor = float(self.s["barge_floor_dbfs"])
        return floor if est is None else max(floor, est + float(self.s["barge_margin_db"]))

    def _drop_window(self) -> None:
        """Forget the held frames and the run (a barge-in, or her audio started / ended)."""
        self.win.clear()
        self.win_s, self.run_s, self.gap_s, self.run_lv = 0.0, 0.0, 0.0, []
        self.confs.clear()

    def _background(self, levels) -> bool:
        """SARAH-INTERRUPT 18 Dec (robot call #297: 'Bye Sue, see you tomorrow' from someone in the callee's office,
        0.1 s into her opening, stopped it; her short re-open then answered the callee's 'I can't really talk now'): the
        voice that would stop her is someone in the background - its loud end (90th percentile, as the segment screen
        measures) under caller_floor() (the caller's own level less background_db; while the opening is live, from
        their greeting). Then it is no barge-in (counted in background_held). False when the caller's level is not
        known or the check is off (caller_floor() None)."""
        try:
            cf = self.caller_floor() if callable(self.caller_floor) else None
        except Exception:                                # noqa: BLE001 - as before
            cf = None
        if cf is None or not levels or _pct(levels, 0.9) >= float(cf):
            return False
        self.background_held = getattr(self, "background_held", 0) + 1
        return True

    def _quick(self, now: float, thr: float) -> bool:
        """SARAH-INTERRUPT 18 Dec, lesson 7 (Ray's test calls #20-#23: he talked over her 29 times; his line carries
        almost none of her echo - 'line under Sarah p90' -70 / -69 dBFS): on a line where her echo, once measured, sits
        at or under QUIET_ECHO_DBFS, nothing loud on it can be her - so clear speech (BARGE_SURE_DB over the threshold,
        and speech by the speech model where it scores the line) stops her after QUICK_BARGE_S, not barge_in_s (0.4 s).
        Real calls: a lone 'okay' / 'yeah' lasts 0.68 s (median) - nearly all already longer than 0.4 s, so this adds
        almost no stops for a backchannel (lesson 4 picks her line up after one), and takes ~0.2 s off every real one."""
        est = self.echo_dbfs()
        if est is None or est > QUIET_ECHO_DBFS:
            return False
        sure = thr + BARGE_SURE_DB
        got = sum(w[2] for w in self.win if now - w[3] <= QUICK_WINDOW_S and w[1] >= sure)
        if got + 1e-9 < QUICK_BARGE_S:
            return False
        if self.confidence is not None and self.confs:   # speech somewhere in it (not a bang or a cough)
            return max(c for _, c in self.confs) >= BARGE_CONF
        return True

    def _learn_run(self, thr: float) -> bool:
        """A loud run that died away with no barge-in: her echo after all - learned as such (her echo's level), as
        before. SARAH-INTERRUPT 18 Dec (robot calls #250 / #285: 'Hello? Hello?' 0.5 s into her opening, she talked the
        whole 7 s opening over it; offline bench: on a quiet-echo line she never stopped): a short word of the caller's
        - too short for a barge-in, like a 0.4 s 'Hello?' - was learned as her echo, so her echo level jumped ~20 dB to
        the caller's own and nothing they said could stop her for seconds. With clean_echo on (the pipeline sets it from
        limits voice.echo_ignores_caller_words) a run whose middle is BARGE_SURE_DB over the threshold - clear speech by
        the window rule's own measure, which her echo almost never is - is not learned, once her echo is measured."""
        if not self.clean_echo or self.echo_dbfs() is None or not self.run_lv:
            return True
        if _pct(self.run_lv, 0.5) >= thr + BARGE_SURE_DB:
            self.words_not_echo += 1
            return False
        return True

    def _speech_conf(self, pcm: bytes, now: float) -> None:
        if self.confidence is None:
            return
        try:
            c = self.confidence(pcm)
        except Exception:                                # noqa: BLE001 - level alone, as before
            c = None
        if c is not None:
            self.confs.append((now, float(c)))
        while self.confs and now - self.confs[0][0] > BARGE_WINDOW_S:
            self.confs.popleft()

    def _short_play_words(self, now: float, pcm: bytes) -> bytes:
        """SARAH-TIMING 17 Dec (robot call #194: the caller's 'Bye.' came under her 0.95 s 'Got it.' clip, was too
        short / soft for a barge-in, and was silenced - no turn, 'still there?' 6 s later, the close only after a
        second 'Bye now.'): when a short piece of her audio (<= SHORT_PLAY_S: an acknowledgement, a backchannel, a
        one-word reply) ends, the caller's words under it come through after all - the frames REF_MARGIN_DB over the
        echo her own audio should have made (EchoModel, measured on this call), at least SHORT_PLAY_MIN_S of them,
        replayed from the first (within PREROLL_MAX_S). Without a measured echo nothing is replayed (her echo must
        never become a turn)."""
        since = getattr(self, "audible_since", None)
        if since is None or now - since > SHORT_PLAY_S or not self.win:
            return pcm
        win = list(self.win)
        over = [i for i, w in enumerate(win) if w[4] and w[3] >= since - FRAME_S]
        got = sum(win[i][2] for i in over)
        if not over or got + 1e-9 < SHORT_PLAY_MIN_S:
            return pcm
        if self.confs and self.confidence is not None and max(c for _, c in self.confs) < BARGE_CONF:
            return pcm                                   # not speech (a bang, a cough)
        self.short_replays = getattr(self, "short_replays", 0) + 1
        return b"".join(w[0] for w in win[over[0]:]) + pcm

    def _over_echo(self, now: float) -> bool:
        """TIMING3: the expected-echo rule - barge_in_s of the line REF_MARGIN_DB over the echo her own audio should
        have made (EchoModel, measured on this call) within BARGE_WINDOW_S, pauses allowed, and speech in it."""
        need = float(self.s["barge_in_s"])
        got = sum(w[2] for w in self.win if w[4] and now - w[3] <= BARGE_WINDOW_S)
        if got + 1e-9 < need:
            return False
        if self.confidence is not None and self.confs:
            return max(c for _, c in self.confs) >= BARGE_CONF
        return True

    def _carry_on(self, now: float, thr: float) -> bool:
        """TIMING4: in the first second of her answer the caller carrying on stops her even quietly: CARRY_BARGE_S of
        their voice within CARRY_WINDOW_S - CARRY_DB over the expected echo (her own audio) or within CARRY_DB of the
        barge-in threshold, never under CARRY_FLOOR_DBFS - and speech in it.
        SARAH-INTERRUPT 18 Dec (SARAH-TIMING's call bench 'background': an office voice 18 dB under the caller, starting
        as her answer began, stopped her - she yielded and answered the same turn again): once the caller's own level
        on this call is known (caller_floor(): their level less background_db), the voice's loud end (90th percentile,
        as the segment screen measures) must reach it. A quieter voice is someone in the background; the caller
        carrying on quietly - their quiet syllables included - still stops her."""
        floor = float(self.s["barge_floor_dbfs"]) - CARRY_FLOOR_DB
        got, lvs = 0.0, []
        for _, lv, d, at, _, exp in self.win:
            if now - at > CARRY_WINDOW_S or lv < floor:
                continue
            if (exp is not None and lv >= exp + CARRY_DB) or (exp is None and lv >= thr - CARRY_DB):
                got += d
                lvs.append(lv)
        if got + 1e-9 < CARRY_BARGE_S:
            return False
        try:
            cf = self.caller_floor() if callable(self.caller_floor) else None
        except Exception:                                # noqa: BLE001 - as before
            cf = None
        if cf is not None and _pct(lvs, 0.9) < float(cf):
            self.background_held = getattr(self, "background_held", 0) + 1
            return False
        if self.confidence is not None and self.confs:
            return max(c for _, c in self.confs) >= BARGE_CONF
        return True

    def _clear_speech(self, now: float, thr: float) -> bool:
        """The windowed rule: clear speech over her echo in the last BARGE_WINDOW_S (pauses between words allowed)."""
        need = float(self.s["barge_in_s"])
        sure = thr + BARGE_SURE_DB
        voiced = clear = 0.0
        for _, lv, d, at, _, _ in self.win:
            if now - at > BARGE_WINDOW_S:
                continue
            if lv >= thr:
                voiced += d
                if lv >= sure:
                    clear += d
        if voiced + 1e-9 < need or clear + 1e-9 < need / 2:
            return False
        if self.confidence is not None and self.confs:   # a speech model scores the line: speech somewhere in it
            return max(c for _, c in self.confs) >= BARGE_CONF
        return True

    def frame(self, pcm: bytes, rate: int = 16000) -> tuple[bytes, bool]:
        """(audio to pass on, barge-in now?) for one frame of the caller's audio."""
        now = self.clock()
        rate = int(rate or 16000)
        dur = len(pcm) / 2.0 / rate
        aud = bool(self.audible(now))
        if not aud:
            out = pcm
            # her audio (and its echo tail) just ended and the caller is already talking - a loud run still going on:
            # their first syllables (the last FLUSH_MAX_S of it: anything older could be her echo) go on with this frame
            if self.was_audible and self.run_s > 0 and self.gap_s == 0.0 and not self.barged:
                keep, got = [], 0.0
                for chunk, _, d, _, _, _ in reversed(self.win):
                    if got >= FLUSH_MAX_S:
                        break
                    keep.insert(0, chunk)
                    got += d
                out = b"".join(keep) + pcm
            elif self.was_audible and not self.barged:
                out = self._short_play_words(now, pcm)   # SARAH-TIMING: 'Bye.' said under her 'Got it.'
            self.was_audible, self.barged = False, False
            self._drop_window()
            return out, False
        self.audible_until = now
        if not self.was_audible:                         # her audio starts reaching the phone
            self.was_audible, self.barged, self.audible_since = True, False, now
            self.floor = "caller" if self.caller_talking() else "sarah"
            self._drop_window()
        if self.floor == "caller" and not self.caller_talking():
            self.floor = "sarah"                         # they stopped: her echo from here on is guarded
        if not self.s.get("echo_gate", True) or self.floor == "caller" or self.barged:
            return pcm, False
        lv = level_dbfs(pcm)
        self._burst(lv, dur)
        thr = self.threshold()
        self._speech_conf(pcm, now)
        exp = self.model.expected(now) if self.model is not None else None
        over = exp is not None and lv >= max(exp + REF_MARGIN_DB, float(self.s["barge_floor_dbfs"]))
        if self.model is not None and not over:
            self.model.add_line(now, lv)                 # the line as her echo (a caller's words left out)
        # her echo's level, as before: the quiet line at once, a loud run once it dies away (no barge-in came of it -
        # her echo after all) or once it is longer than any barge-in's start (PREROLL_MAX_S)
        if lv >= thr:                                    # the old rule's run (dips up to BARGE_GAP_S bridged)
            self.run_s += dur
            self.gap_s = 0.0
            self.run_lv.append(lv)
            if len(self.run_lv) * dur > PREROLL_MAX_S:
                self.levels.append(self.run_lv.pop(0))
        else:
            self.levels.append(lv)
            if self.run_s > 0:
                self.gap_s += dur
                if self.gap_s > BARGE_GAP_S:
                    if self._learn_run(thr):
                        self.levels.extend(self.run_lv)
                    self.run_s, self.gap_s, self.run_lv = 0.0, 0.0, []
        self.win.append([pcm, lv, dur, now, over, exp])  # the last PREROLL_MAX_S: the windowed rules + the replay
        self.win_s += dur
        while self.win_s > PREROLL_MAX_S and len(self.win) > 1:
            self.win_s -= self.win.popleft()[2]
        # never before her echo on this line is measured (~0.5 s of her first words): a loud echo must not cut her off
        thr = self.threshold()
        rule = None
        if lv >= thr and self.echo_dbfs() is not None:
            rule = "run" if self.run_s >= float(self.s["barge_in_s"]) else \
                "window" if self._clear_speech(now, thr) else None
        if rule is None and over and self._over_echo(now):
            rule = "expected_echo"                       # TIMING3: clearly over the echo her own audio makes now
        if rule is None and self.quick_yield and self._quick(now, thr):
            rule = "quick"                               # SARAH-INTERRUPT lesson 7: a line with no echo of her
        if rule is None and self.relaxed is not None and self.echo_dbfs() is not None:
            try:
                soft = bool(self.relaxed(now))
            except Exception:                            # noqa: BLE001
                soft = False
            if soft and self._carry_on(now, thr):
                rule = "carry_on"                        # TIMING4: they carried on as her answer began
        if rule is not None:
            start = next((i for i, w in enumerate(self.win)
                          if (w[1] >= thr or w[4] or rule == "carry_on" and w[1] >= float(self.s["barge_floor_dbfs"])
                              - CARRY_FLOOR_DB) and now - w[3] <= BARGE_WINDOW_S), len(self.win) - 1)
            held = list(self.win)[start:]                # from their first loud frame (within the window)
            if rule != "carry_on" and self._background(
                    [w[1] for w in held if w[1] >= thr or w[4]] or [lv]):
                rule = None                              # SARAH-INTERRUPT: someone in the background - she goes on
        if rule is not None:
            out = b"".join(w[0] for w in held)
            if len(self.barge_log) < 10:                 # what the barge-in looked like (numbers: tuning)
                self.barge_log.append({"dbfs": round(_pct([w[1] for w in held if w[1] >= thr or w[4]] or [lv], 0.5), 1),
                                       "threshold": round(thr, 1), "rule": rule,
                                       **({"expected_echo": round(exp, 1)} if exp is not None else {}),
                                       "after_s": round(now - held[0][3] + held[0][2], 2)})
            self.barged, self.last_barge_at, self.last_rule = True, now, rule
            self.barge_ins += 1
            self._drop_window()
            return out, True
        self.guarded_s += dur
        return b"\x00" * len(pcm), False

    def _burst(self, lv: float, dur: float) -> None:
        """Counts stretches of >= 0.2 s at speech level (min_speech_dbfs) under her audio: each one the old line would
        have handed the VAD as a possible 'turn'."""
        if lv >= float(self.s["min_speech_dbfs"]):
            self._burst_s += dur
            self._burst_gap = 0.0
            return
        self._burst_gap += dur
        if self._burst_gap > BARGE_GAP_S:
            if self._burst_s >= 0.2:
                self.bursts += 1
            self._burst_s = 0.0

    def metrics(self) -> dict:
        if self._burst_s >= 0.2:                         # one still going on at the end
            self.bursts, self._burst_s = self.bursts + 1, 0.0
        lv = list(self.levels)
        out = {"echo_guarded_s": round(self.guarded_s, 1), "echo_barge_ins": self.barge_ins,
               "echo_bursts": self.bursts}
        if getattr(self, "background_held", 0):          # SARAH-INTERRUPT: carry-on frames from a background voice
            out["echo_background_held"] = self.background_held
        if getattr(self, "words_not_echo", 0):           # SARAH-INTERRUPT: their short words, not learned as echo
            out["echo_words_not_echo"] = self.words_not_echo
        if lv:
            out["echo_dbfs_p50"] = round(_pct(lv, 0.5), 1)
            out["echo_dbfs_p90"] = round(_pct(lv, 0.9), 1)
        if self.barge_log:
            out["echo_barges"] = self.barge_log
        if getattr(self, "short_replays", 0):            # SARAH-TIMING: words under a short clip, let through
            out["echo_short_replays"] = self.short_replays
        if self.model is not None:                       # TIMING3: the echo path measured on this call
            out.update(self.model.metrics())
        return out


# TIMING3 17 Dec: the expected echo. The EchoGuard's threshold is her echo's 75th percentile + barge_margin_db over the
# whole time she talks, so on a loud-echo line a caller only ~8 dB over her echo could never barge in (bench sim:
# echo -10 dB: never; -15 dB: 2.3 s). Her own outgoing audio is known (the Playout stage hands it over with the time
# Asterisk plays it): the echo on the line is that audio, some delay later, some dB quieter. EchoModel measures the
# delay and gain on this call (level envelopes, 20 ms) and says what echo level the line should carry right now - in
# her pauses between words it is little more than the line's noise, so a caller talking stands out at once.
REF_FRAME_S = 0.02
REF_MAX_LAG_S = 0.8              # echo delays looked for: 0 - 0.8 s (carrier round trip + the phone)
REF_MIN_CORR = 0.6               # the line's level follows her own this closely before the model is trusted
REF_MIN_FRAMES = 60              # ... over at least this many frames (1.2 s) of her talking
REF_MARGIN_DB = 6.0              # a frame this much over the expected echo is the caller
REF_SPREAD_S = (0.06, 0.02)      # the expected echo: her level (power) from lag-0.06 s to lag+0.02 s (jitter) ...
REF_TAIL_S = 0.4                 # ... and what louder audio up to this much earlier could still be ringing,
REF_DECAY_DB_S = 80.0            # ... decaying this fast (RT60 ~0.75 s; bench sims of 0.5 s and 1.0 s rooms: no
                                 # false barge-in with echo up to -3 dB)
REF_EVERY_S = 0.5                # the delay / gain re-measured this often while she talks


class EchoModel:
    """Her outgoing audio (20 ms levels at the time Asterisk plays them) against the caller's line while she is
    audible: the echo's delay and gain on this call (best correlation of the level envelopes over 0-REF_MAX_LAG_S),
    and expected(t) - the echo level the line should carry at t (None until measured). Pure logic, numbers only."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.rt: list = []                               # reference: times (Asterisk plays it) ...
        self.rl: list = []                               # ... and levels (dBFS)
        self.line: deque = deque(maxlen=200)             # (t, level) of the line while she is audible (~4 s)
        self.lag: float | None = None
        self.gain: float | None = None
        self.corr: float | None = None
        self._next = 0.0
        self.measured = 0

    def add_ref(self, t0: float, pcm: bytes, rate: int = 16000) -> None:
        """Her audio frame that Asterisk plays from t0: its 20 ms levels."""
        step = int(REF_FRAME_S * int(rate or 16000)) * 2
        if step <= 0:
            return
        for k, i in enumerate(range(0, len(pcm) - step + 1, step)):
            t = t0 + k * REF_FRAME_S
            if self.rt and t < self.rt[-1]:
                continue                                 # never out of order (a clock step): skipped
            self.rt.append(t)
            self.rl.append(level_dbfs(pcm[i:i + step]))
        if len(self.rt) > 1500:                          # ~30 s kept
            del self.rt[:500], self.rl[:500]

    def flushed(self, now: float) -> None:
        """FLUSH_MEDIA: what was queued after now never played."""
        import bisect
        i = bisect.bisect_right(self.rt, now)
        del self.rt[i:], self.rl[i:]

    def add_line(self, t: float, lv: float) -> None:
        self.line.append((t, lv))
        if t >= self._next:
            self._next = t + REF_EVERY_S
            self._estimate()

    def _ref_at(self, np, times):
        rt = np.asarray(self.rt)
        idx = np.searchsorted(rt, times, side="right") - 1
        ok = (idx >= 0) & (times - rt[np.clip(idx, 0, None)] < REF_FRAME_S * 1.5)
        rl = np.asarray(self.rl)
        return np.where(ok, rl[np.clip(idx, 0, None)], -96.0), ok

    def _estimate(self) -> None:
        if len(self.line) < REF_MIN_FRAMES or len(self.rt) < REF_MIN_FRAMES:
            return
        try:
            import numpy as np
        except ImportError:                              # pragma: no cover
            return
        lt = np.asarray([x for x, _ in self.line])
        lv = np.asarray([y for _, y in self.line])
        best = (-1.0, None, None)
        for lag in np.arange(0.0, REF_MAX_LAG_S + 1e-9, REF_FRAME_S):
            r, ok = self._ref_at(np, lt - lag)
            loud = ok & (r > -60.0)                      # where she was talking (the echo has something to follow)
            if loud.sum() < REF_MIN_FRAMES // 2 or float(np.std(r[ok])) < 1.0:
                continue
            c = float(np.corrcoef(lv[ok], r[ok])[0, 1])
            if np.isfinite(c) and c > best[0]:
                gain = float(np.median(lv[loud] - r[loud]))
                best = (c, float(lag), gain)
        if best[1] is not None and best[0] >= REF_MIN_CORR:
            self.corr, self.lag, self.gain = round(best[0], 3), best[1], best[2]
            self.measured += 1

    def expected(self, t: float) -> float | None:
        """The echo level (dBFS) the line should carry at t: her level around t - lag (power over REF_SPREAD_S) +
        the gain, and never under what her louder audio just before could still be ringing (a tail decaying
        REF_DECAY_DB_S - a speakerphone in a room). None until measured; -96 when she wasn't playing at all."""
        if self.lag is None or not self.rt:
            return None
        import bisect
        import math
        c = t - self.lag
        a = bisect.bisect_left(self.rt, c - REF_SPREAD_S[0])
        b = bisect.bisect_right(self.rt, c + REF_SPREAD_S[1])
        core = -96.0
        if a < b:
            seg = self.rl[a:b]
            core = 10 * math.log10(sum(10 ** (x / 10) for x in seg) / len(seg))
        z = bisect.bisect_left(self.rt, c - REF_TAIL_S)
        tail = max((self.rl[i] - (c - self.rt[i]) * REF_DECAY_DB_S for i in range(z, a)), default=-96.0)
        level = max(core, tail)
        return -96.0 if level <= -95.0 else level + self.gain

    def metrics(self) -> dict:
        if self.lag is None:
            return {}
        return {"echo_lag_ms": round(self.lag * 1000), "echo_gain_db": round(self.gain, 1),
                "echo_corr": self.corr}


def speech_scorer(rate: int = 16000, analyzer=None):
    """TIMING2: a callable pcm -> speech confidence (0-1) for the EchoGuard, from a Silero VAD of its own (the
    pipeline's VAD only ever hears the guarded line). Frames are buffered to Silero's 32 ms windows; the latest score
    is returned (None until the first window). None if Silero can't be loaded (the level rules alone, as before)."""
    try:
        if analyzer is None:
            from pipecat.audio.vad.silero import SileroVADAnalyzer
            analyzer = SileroVADAnalyzer(sample_rate=int(rate))
            analyzer.set_sample_rate(int(rate))
        need = int(analyzer.num_frames_required()) * 2
    except Exception as e:                               # noqa: BLE001 - no model: level alone
        log.info("echo guard: no speech scorer (%s)", type(e).__name__)
        return None
    state = {"buf": b"", "last": None}

    def score(pcm: bytes):
        state["buf"] += pcm
        while len(state["buf"]) >= need:
            chunk, state["buf"] = state["buf"][:need], state["buf"][need:]
            try:
                state["last"] = float(analyzer.voice_confidence(chunk))
            except Exception:                            # noqa: BLE001
                state["last"] = None
        return state["last"]
    return score


class SegmentMeter:
    """After the VAD (and Smart Turn): each caller segment's length, voiced audio (frames at or over min_speech_dbfs) and
    level (90th percentile, dBFS), from the VAD's 'started' (minus the speech it needed to notice) to its 'stopped'.
    Never audio, never words."""

    def __init__(self, s: dict | None = None, clock=time.monotonic):
        self.s = {**ECHO_DEFAULTS, **(s or {})}
        self.clock = clock
        self.pre: deque = deque(maxlen=20)               # (level, seconds) before the VAD noticed them
        self.cur: dict | None = None

    def audio(self, pcm: bytes, rate: int = 16000) -> None:
        item = (level_dbfs(pcm), len(pcm) / 2.0 / int(rate or 16000))
        if self.cur is not None:
            self.cur["frames"].append(item)
        else:
            self.pre.append(item)

    def started(self, start_secs: float = 0.0) -> None:
        if self.cur is not None:
            return
        need = max(0.0, float(start_secs or 0.0))
        seed, got = [], 0.0
        for lv, d in reversed(self.pre):                 # the speech the VAD needed before it said 'started'
            if got >= need:
                break
            seed.insert(0, (lv, d))
            got += d
        self.cur = {"t0": self.clock() - need, "frames": seed}
        self.pre.clear()

    def stopped(self) -> dict | None:
        cur, self.cur = self.cur, None
        if cur is None:
            return None
        fr = cur["frames"]
        floor = float(self.s["min_speech_dbfs"])
        lv = [x for x, _ in fr]
        return {"t0": cur["t0"], "dur_s": round(self.clock() - cur["t0"], 2),
                "voiced_s": round(sum(d for x, d in fr if x >= floor), 2),
                "p90_dbfs": round(_pct(lv, 0.9), 1) if lv else -96.0}


_WORD = re.compile(r"[a-z0-9']+")


def _words(text: str) -> list[str]:
    return _WORD.findall(str(text or "").lower().replace("’", "'"))


def norm_text(text: str) -> str:
    return " ".join(w.strip("'") for w in _words(text))


def echo_similarity(text: str, said: list[str] | tuple) -> float:
    """0-1: how closely the caller's words match a stretch of what Sarah said (her echo, transcribed): word by word
    against each run of her words as long as theirs (+-1), the best match. Her last few lines only - cheap enough for
    the event loop."""
    from difflib import SequenceMatcher
    hw = norm_text(text).split()
    if not hw:
        return 0.0
    sm = SequenceMatcher(None, autojunk=False)
    sm.set_seq2(hw)                                      # the caller's words: compared with many stretches of hers
    best, seen = 0.0, set()
    for s in list(said or ())[-8:]:
        sw = norm_text(s).split()
        for n in sorted({max(1, len(hw) - 1), len(hw), len(hw) + 1}):
            for i in range(0, max(1, len(sw) - n + 1)):
                w = tuple(sw[i:i + n])
                if not w or w in seen:
                    continue
                seen.add(w)
                sm.set_seq1(w)
                if sm.real_quick_ratio() <= best or sm.quick_ratio() <= best:
                    continue
                best = max(best, sm.ratio())
                if best >= 0.999:
                    return 1.0
    return round(best, 3)


def is_hallucination(text: str) -> bool:
    return norm_text(text) in HALLUCINATIONS


def caller_level(levels) -> float | None:
    """SARAH-TIMING: the caller's own speaking level on this call - the median 90th-percentile dBFS of their last
    BACKGROUND_KEEP turns - once BACKGROUND_MIN_TURNS are known (None before)."""
    xs = [float(x) for x in list(levels or [])[-BACKGROUND_KEEP:] if x is not None]
    if len(xs) < BACKGROUND_MIN_TURNS:
        return None
    xs.sort()
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2.0


def screen(text: str, seg: dict | None, s: dict | None = None, over_sarah: bool = False, barge: bool = False,
           since_sarah_s: float | None = None, said=(), urgent=None, caller_dbfs: float | None = None,
           keep=None) -> dict:
    """What to do with the caller's words for one segment: {'verdict': None (a turn) | 'echo' | 'phantom', 'why',
    'similarity'}. seg: the SegmentMeter's numbers (None: not measured); over_sarah: the segment began while Sarah was
    audible; barge: it was a real barge-in; since_sarah_s: seconds since she was last audible when it began (None: not
    yet this call); said: what she said lately; urgent(text): words that always count unless they are her own (an
    opt-out, 'are you a robot?'). caller_dbfs (SARAH-TIMING): the caller's own level (caller_level) - a segment
    background_db under it is a voice in the background unless keep(text) (an opt-out / 'are you a robot?')."""
    s = {**ECHO_DEFAULTS, **(s or {})}
    words = norm_text(text).split()
    out = {"verdict": None, "why": None, "similarity": None}
    recent = over_sarah or (since_sarah_s is not None and since_sarah_s <= ECHO_AFTER_S)
    if recent and said:
        sim = echo_similarity(text, list(said))
        out["similarity"] = sim
        if sim >= float(s["echo_text_ratio"]) and (len(words) >= ECHO_MIN_WORDS or (over_sarah and not barge)):
            out.update(verdict="echo", why="her own words")
            return out
    if over_sarah and not barge:
        if urgent is not None and urgent(text):
            out["why"] = "said over her, kept (opt-out / AI question)"
            return out
        out.update(verdict="echo", why="began while she was audible, no barge-in")
        return out
    if seg:
        if float(seg.get("voiced_s") or 0) < float(s["min_speech_s"]) or \
                float(seg.get("p90_dbfs") if seg.get("p90_dbfs") is not None else -96) < float(s["min_speech_dbfs"]):
            out.update(verdict="phantom", why="under the speech floor")
            return out
        if is_hallucination(text) and float(seg.get("voiced_s") or 0) <= float(s["phantom_max_s"]) and \
                float(seg.get("p90_dbfs") if seg.get("p90_dbfs") is not None else -96) < float(s["phantom_dbfs"]):
            out.update(verdict="phantom", why="stock phrase from a short, quiet segment")
            return out
        bg = float(s.get("background_db") or 0.0)
        lv = float(seg.get("p90_dbfs") if seg.get("p90_dbfs") is not None else -96)
        if bg > 0 and caller_dbfs is not None and lv < float(caller_dbfs) - bg and \
                not (keep is not None and keep(text)):
            out.update(verdict="phantom", why="a voice well under the caller's own (someone in the background)")
            return out
    return out


# ---------------------------------------------------------------- HEARING-VOCAB 17 Dec: the words calls are about
# Ray's live call 13 (Scribe v2 Realtime): 'contractors' came back as 'containers', the firm Urang as 'You rang' (4
# times), Reactik as 'ReactiQ'. Each speech-to-text is told the words and firm names these calls use:
#   - Scribe v2 Realtime: `keyterms` on the websocket (ElevenLabs: at most 100 keyterms and 1,000 characters in all;
#     the audio of a call with keyterms costs 20% more) - context-aware biasing, not a forced spelling;
#   - Deepgram Nova-3 (dormant): `keyterm` (500 tokens a request at most; Deepgram: the most important 20-50 terms);
#   - whisper (fallback): the words in its initial_prompt (whisper reads ~224 tokens of prompt at most).
# Then fix_words() maps the few known mishearings back, only where the context says so (careful: a wrong 'fix' puts
# words in the caller's mouth). limits voice.stt_vocab (default on; off = the four original keyterms, no fixes).
TRADE_TERMS = ("ConstFix", "contractors", "approved contractors list", "repairs and maintenance", "maintenance",
               "block management", "managing agent", "property management", "RMC", "RTM", "leasehold",
               "leaseholders", "EICR", "asbestos", "damp and mould", "fire door", "fire risk assessment", "CHAS",
               "RAMS", "SafeContractor", "Constructionline", "section 20", "service charge")
# firms callers are likely to name: Ray's job-givers and clients, firms in talks, the biggest competitors. Firm names
# only - never a person's name (contact names are under NDA).
COMPANY_TERMS = ("Urang", "Reactik", "GPPM", "XL Property", "Mayfords", "Northwood", "Fuller Gilbert", "Rightio",
                 "Serviceteam", "Crabtree", "IPM", "Rendall & Rittner", "HML Group", "Fexco", "Encore",
                 "Xtra Maintenance", "Dayco", "FirstPort", "Foxtons")
SCRIBE_MAX_TERMS, SCRIBE_MAX_CHARS = 100, 1000           # ElevenLabs realtime keyterm limits
DEEPGRAM_MAX_TERMS = 50                                  # Deepgram: 20-50 terms work best (500 tokens at most)
TERM_MAX_CHARS, TERM_MAX_WORDS = 50, 5                   # ElevenLabs' batch limits per keyterm: kept for realtime too
VOCAB_FIRMS_DEFAULT = 10                                 # firm names from our own data (the firms table)
KEYTERM_PREMIUM = 1.2                                    # ElevenLabs: +20% on audio transcribed with keyterms
_ODD = re.compile(r"[^A-Za-z0-9&'.\- ]")
_SUFFIX = re.compile(r"(?i)[\s,]+(?:ltd\.?|limited|llp|plc|l\.l\.p\.|co\.?|company|uk|\(uk\))$")


def vocab_on(cfg: dict | None) -> bool:
    v = (cfg or {}).get("stt_vocab")
    return v in (None, "") or str(v).strip().lower() not in ("0", "false", "no", "off")


def firm_term(name: str | None) -> str | None:
    """A firm's name as a keyterm: no '(...)', no Ltd / Limited / LLP, at most TERM_MAX_WORDS words and TERM_MAX_CHARS
    characters; None for anything that isn't a usable firm name (blank, a test phone)."""
    raw = str(name or "")
    if not raw.strip() or "test" in raw.lower() or "@" in raw:
        return None
    n = re.sub(r"\([^)]*\)", " ", raw)
    n = " ".join(n.replace("’", "'").split()).strip(" ,.-")
    for _ in range(3):
        n = _SUFFIX.sub("", n).strip(" ,.-")
    if not n or len(n) < 2:
        return None
    if len(n.split()) > TERM_MAX_WORDS or len(n) > TERM_MAX_CHARS:
        return None
    return n


def _firms_from_db(ctx, n: int) -> list[str]:
    """Up to n firm names from our own data: the block / property managers we found, best scored first."""
    if ctx is None or getattr(ctx, "db", None) is None or n <= 0:
        return []
    try:
        rows = ctx.db.all("SELECT name FROM firms WHERE status NOT IN ('rejected','dnc') AND name IS NOT NULL "
                          "AND (firm_type LIKE '%block%' OR firm_type LIKE '%manag%' OR segment='core') "
                          "ORDER BY COALESCE(score, 0) DESC, id LIMIT ?", (int(n) * 3,))
    except Exception:                                    # noqa: BLE001 - no firms table (tests, a fresh database)
        return []
    out = []
    for r in rows:
        t = firm_term(r["name"] if hasattr(r, "keys") else r[0])
        if t and t.lower() not in {x.lower() for x in out}:
            out.append(t)
        if len(out) >= n:
            break
    return out


def vocab_terms(cfg: dict | None = None, ctx=None, company: str | None = None, max_terms: int = SCRIBE_MAX_TERMS,
                max_chars: int = SCRIBE_MAX_CHARS) -> list[str]:
    """The call's vocabulary, most important first, within the limits (count, total characters): our trade words, the
    firm being called, the firms callers name (COMPANY_TERMS), limits voice.stt_vocab_extra, then firm names from our
    data (voice.stt_vocab_firms, default 10). Off (voice.stt_vocab false): the four original keyterms."""
    c = cfg or {}
    if not vocab_on(c):
        return list(KEYTERMS)
    extra = c.get("stt_vocab_extra") or []
    if isinstance(extra, str):
        extra = [x for x in extra.split(",")]
    try:
        nf = int(c.get("stt_vocab_firms", VOCAB_FIRMS_DEFAULT))
    except (TypeError, ValueError):
        nf = VOCAB_FIRMS_DEFAULT
    cands = [*TRADE_TERMS, firm_term(company), *COMPANY_TERMS, *(firm_term(x) for x in extra),
             *_firms_from_db(ctx, max(0, min(nf, 40)))]
    out, seen, used = [], set(), 0
    for t in cands:
        t = " ".join(_ODD.sub(" ", str(t or "")).split()).strip(" &'.-")    # letters, digits, & ' . - only
        if not t or t.lower() in seen or len(t) > TERM_MAX_CHARS or len(t.split()) > TERM_MAX_WORDS:
            continue
        if len(out) >= max_terms or used + len(t) > max_chars:
            continue
        out.append(t)
        seen.add(t.lower())
        used += len(t)
    return out


def use_terms(svc, terms: list[str] | tuple | None, prompt: str | None = None) -> None:
    """The call's own vocabulary (with the firm being called) on a speech-to-text that has not connected yet: Scribe's
    keyterms / Deepgram's keyterm (sent when it connects), and whisper's prompt (the fallback, or whisper itself).
    Never raises."""
    if svc is None or not terms:
        return
    try:
        terms = list(terms)
        st = getattr(svc, "_settings", None)
        col = getattr(svc, "leadbot_hearing", None)
        prov = getattr(col, "provider", None)
        if prov == "scribe" and st is not None and hasattr(st, "keyterms") and \
                _st("scribe").get("keyterms_ok") is not False:
            st.keyterms = terms[:SCRIBE_MAX_TERMS]
            col.keyterms, col.premium = len(st.keyterms), KEYTERM_PREMIUM
        elif prov == "deepgram" and st is not None and hasattr(st, "keyterm"):
            st.keyterm = terms[:DEEPGRAM_MAX_TERMS]
            col.keyterms = len(st.keyterm)
        if prompt:
            holder = getattr(svc, "leadbot_vocab", None)
            if isinstance(holder, dict):
                holder["prompt"] = prompt
            model = getattr(svc, "_model", None)
            if model is not None and hasattr(model, "_prompt"):
                model._prompt = prompt
    except Exception as e:                               # noqa: BLE001 - the vocabulary it was built with stays
        log.warning("speech-to-text: call vocabulary not set (%s)", type(e).__name__)


def whisper_prompt(base: str, terms: list[str] | tuple, max_chars: int = 700) -> str:
    """whisper's initial_prompt: the call described, then the words and names it may hear (whisper reads ~224 tokens
    of prompt at most, so it stays under ~700 characters)."""
    words = [t for t in terms if t.lower() not in base.lower()]
    tail = ""
    for t in words:
        nxt = (tail + ", " if tail else "") + t
        if len(base) + len(" Words and names: ") + len(nxt) + 1 > max_chars:
            break
        tail = nxt
    return f"{base} Words and names: {tail}." if tail else base


# the mishearings seen live, mapped back only in their context. (pattern, replacement, guard) - guard(text, match,
# expect_company) says whether this one is a mishearing.
_NOT_CONTRACTORS = re.compile(r"(?i)\b(?:bins?|waste|rubbish|skips?|storage|shipping|recycling|refuse|food|plastic|"
                              r"garden|paint|chemical|oil|water|sharps|clinical|wheelie)\b")
_FIRM_BEFORE = re.compile(r"(?i)\b(?:use|uses|using|used|with|from|for|at|called|through|via|by|it'?s|its|it is|"
                          r"was|were|work|works|worked|contract|contracts|and|or|like|named|go to|goes to|got)[ ,]*$")
# VOCAB2 (Ray's call 14: 'You're wrong.' / 'We got it all wrong.' for Urang): 'you're wrong' is an ordinary objection,
# so it is Urang only after words that need a firm's name ('we use', 'we've got', 'it's', 'from'...), before a firm's
# words ('... management', '... do all our repairs'), or as the whole answer to 'who / which company...?' - never
# after 'no' / 'but' / 'actually' or before 'about' / 'there' / 'again'
_FIRM_BEFORE_STRICT = re.compile(r"(?i)\b(?:use|uses|using|used|with|from|through|via|called|named|it'?s|its|it is|"
                                 r"got|go to|goes to|contract|contracts|contracted)[ ,]*$")
_FIRM_AFTER_STRICT = re.compile(r"(?i)^[ ,]*(?:property|properties|management|managing|ltd|limited|group|services|"
                                r"lettings|estates|do (?:all|most|our|the|everything|it)|does (?:all|most|our|the)|"
                                r"handles?|looks? after|manages?|have been|has been)\b")
_OBJECTION_BEFORE = re.compile(r"(?i)\b(?:no|nope|nah|but|well|sorry|actually|honestly|think|afraid|that'?s not|"
                               r"not right|i'?m sorry|mate|love|and|so)\W*$")
_OBJECTION_AFTER = re.compile(r"(?i)^\W*(?:about|there|again|on that|on this|mate|love|sorry|though|actually|that|"
                              r"it|to|i|we|you|because|cos|'cause)\b")
_FILLER = re.compile(r"(?i)\b(?:um+|er+|uh+|oh|yeah|yes|yep|well|so|it'?s|it is|we|they|use|using|that'?s|mostly|"
                     r"usually|mainly|normally|at the moment|currently|got|we'?ve got|have got)\b")
_FIRM_AFTER = re.compile(r"(?i)^[ ,]*(?:property|properties|management|managing|ltd|limited|group|services|lettings|"
                         r"estates|homes|do|does|did|handle|handles|look|looks|manage|manages|have|has)\b")
_ASKS_FIRM = re.compile(r"(?i)\bwho\b(?=[^.?!]*\byou)[^.?!]{0,40}\b(?:look|looks|handle|handles|does|use|uses|deal|"
                        r"deals|call|calls|manage|manages|sort|sorts)\b|\bwhich (?:company|firm|contractor|contractors|agent)\b|"
                        r"\bwho(?:'s| is| are) (?:your|you with)\b|\bwhat(?:'s| is) the (?:company|firm)\b")


def asks_for_firm(said: str | None) -> bool:
    """Sarah's last line asks who / which firm ('who looks after your contractors at the moment?'): a firm's name is
    the likely answer."""
    return bool(_ASKS_FIRM.search(str(said or "")))


def _waste_near(text: str, m) -> bool:
    words = text[max(0, m.start() - 40):m.end() + 40]
    return bool(_NOT_CONTRACTORS.search(words))


def _whole_answer(before: str, after: str) -> bool:
    """Nothing but fillers ('um', 'yeah', 'mostly', 'we use') around the match: it is their whole answer."""
    return not re.search(r"[A-Za-z]{2,}", _FILLER.sub("", before + " " + after))


def _firm_context(text: str, m, expect: bool) -> bool:
    before, after = text[:m.start()], text[m.end():]
    if _FIRM_BEFORE.search(before) or _FIRM_AFTER.search(after):
        return True
    return expect and _whole_answer(before, after)       # their whole answer, after 'who looks after...?'


def _wrong_is_firm(text: str, m, expect: bool) -> bool:
    """'you're wrong' is Urang only where nothing else makes sense: never as an objection (after 'no' / 'but' /
    'actually', before 'about' / 'there' / 'again'); after 'we use' / 'we've got' / 'it's' / 'from', before a firm's
    words, or as the whole answer when Sarah just asked who / which company."""
    before, after = text[:m.start()], text[m.end():]
    if _OBJECTION_BEFORE.search(before) or _OBJECTION_AFTER.search(after):
        return False
    if _FIRM_BEFORE_STRICT.search(before) or _FIRM_AFTER_STRICT.search(after):
        return True
    return expect and _whole_answer(before, after)


_ALL_WRONG_BEFORE = re.compile(r"(?i)\b(?:we(?:'ve| have)? got|we use|we're using|it'?s|it is)[ ,]*$")


def _all_wrong_is_firm(text: str, m, expect: bool) -> bool:
    """'We got it all wrong.' (call 14) is 'We got Urang.' only as the whole answer to 'who / which company...?'."""
    before, after = text[:m.start()], text[m.end():]
    return expect and bool(_ALL_WRONG_BEFORE.search(before)) and _whole_answer(before, after)


FIXES = (
    (re.compile(r"(?i)\bcontainers\b"), "contractors", lambda t, m, e: not _waste_near(t, m)),
    (re.compile(r"(?i)\bcontainer\b"), "contractor", lambda t, m, e: not _waste_near(t, m)),
    (re.compile(r"(?i)\byoo[ -]?rang\b"), "Urang", lambda t, m, e: True),     # not English: always (call 14)
    (re.compile(r"(?i)\b(?:you|your|u)[ -]?rang\b"), "Urang", _firm_context),
    (re.compile(r"(?i)\b(?:you'?re|you are|your)[ -]wrong\b"), "Urang", _wrong_is_firm),
    (re.compile(r"(?i)\b(?:it\s+)?all[ -]wrong\b"), "Urang", _all_wrong_is_firm),
    (re.compile(r"(?i)\b(?:react[ -]?i[qk]|react[ -]?ick|react[ -]?tick|reaktik|reactiq|reactic)\b"), "Reactik",
     lambda t, m, e: True),
    (re.compile(r"(?i)\bcon(?:st?)?[ -]?fix\b"), "ConstFix", lambda t, m, e: True),
    # SARAH-HEARING (robot #307, gatekeeper): 'Who's calling, please?' heard as 'Please call in.' - only as the whole
    # turn (nobody says that alone on a call they picked up)
    (re.compile(r"(?i)^\W*(?:please,?\s+call(?:\s+in|ing)|who'?s\s+call\s+in|whose\s+calling)\W*$"),
     "Who's calling, please?", lambda t, m, e: True),
    # SARAH-HEARING (Ray's #23 T20 'Why did you tank me?' after her 'Right, thanks.'): 'tank you / me' is 'thank' -
    # never a water / header / fish tank ('the tank you mentioned')
    (re.compile(r"(?i)\btank(?=\s+(?:you|me)\b)"), "thank", lambda t, m, e: not _A_TANK.search(t[:m.start()])),
    (re.compile(r"(?i)\btanked(?=\s+(?:you|me)\b)"), "thanked", lambda t, m, e: not _A_TANK.search(t[:m.start()])),
    # ... and T16 'What did he say?' as the whole turn: two people on the line - 'he' is a mishearing of 'you'
    (re.compile(r"(?i)^\W*what did (?:he|she) (?:just )?say(?=\W*$)"), "What did you say",
     lambda t, m, e: True),
)
_A_TANK = re.compile(r"(?i)\b(?:the|a|an|that|this|water|header|cold|hot|fish|septic|oil|storage|our|their|your)\s*$")


def fix_words(text: str | None, expect_firm: bool = False) -> tuple[str, list[str]]:
    """(the caller's words with the known mishearings of our vocabulary mapped back, the terms fixed). Only the
    FIXES above, each in its own context: 'containers' unless bins / waste / storage are near; 'you rang' / 'your
    rang' / 'u rang' only where a firm's name fits (after 'we use', 'it's', 'from'...; before 'do', 'handle',
    'management'...; or as their whole answer when Sarah just asked who looks after it); 'you're wrong' and 'we got it
    all wrong' only where nothing but a firm's name makes sense, never as an objection; 'YooRang', 'ReactiQ' and
    their spellings always."""
    t = str(text or "")
    fixed: list[str] = []
    for pat, rep, guard in FIXES:
        out, pos = [], 0
        for m in pat.finditer(t):
            if m.group(0).lower() == rep.lower() or not guard(t, m, expect_firm):
                continue
            new = rep
            if rep[0].islower() and m.group(0)[:1].isupper():
                new = rep[0].upper() + rep[1:]            # sentence start stays capitalised
            out.append(t[pos:m.start()] + new)
            pos = m.end()
            fixed.append(rep)
        if out:
            t = "".join(out) + t[pos:]
    return t, fixed


# ---------------------------------------------------------------- HEARING-10 17 Dec: the final words, made surer
# Ray 16:44 UK: "Hearing needs to be 10/10". Measured on the hearing bench (hearbench.py) before a default changes:
#   - two-pass final words (limits voice.stt_second_pass): at the caller's 'stopped', a turn with a name / address /
#     number in its partial words - or any answer to 'who looks after...?' / 'what's the best email?' - is also sent
#     to Scribe batch (more accurate on names and spelled letters), in parallel with the realtime commit; its words
#     are used if they come within voice.stt_second_budget_ms of the stop and suit what was asked (choose_words);
#   - per-turn context keyterms (voice.stt_context_terms): when Sarah asks for an address / a firm / a yes-no, the
#     keyterms for the answer put those words first (Scribe update_keyterms, sent between turns).
# hearing bench run 1 (17 Dec 17:28 UTC, 126 clips): Scribe v2 Realtime 11.5% word errors / 72% entities (firms 83%,
# postcodes 58%) at 176 ms; Scribe batch v2 5.6% / 87% (firms 100%, postcodes 92%) at 573 ms median, 808 ms p90; the
# two-pass at 400 ms almost never got the batch words in time, at 800 ms nearly always (7.2% / 84.5%). Context keyterms
# did not help (11.9% / 71%): off.
SHORT_TURN_S = 1.6                                       # a turn this short (with its pre-roll) is a short answer
# HEARING-11 (bench run 1, office babble behind the caller): realtime added the room's words to short answers - 'No,
# thanks. Bye.', 'Sorry. Hang up.', 'Okay. Not there.' (batch never did). A short answer that ends in a goodbye-like
# sentence of its own waits for the batch words (up to the budget) - it could end the call.
_TAIL_END = re.compile(r"(?i)[.!?,]\s+(?:bye|bye-bye|bye bye|goodbye|cheers|thank you|thanks|ta|hang up|"
                       r"not there|see you|take care)\W*$")
SECOND_DEFAULTS = {"stt_second_pass": True, "stt_second_model": "scribe_v2", "stt_second_budget_ms": 800,
                   "stt_context_terms": False, "stt_filter_background": False,
                   # HEARING-11: an address (after Sarah asked for one) is longer; batch took 0.7-1.0 s on spelled ones -
                   # 800 ms: 55% of bench addresses right, 1,000+ ms: 60% (realtime alone 40%; she reads it back anyway)
                   "stt_second_budget_email_ms": 1200}
BATCH_URL = "https://api.elevenlabs.io/v1/speech-to-text"
BATCH_USD_H = 0.20 + 0.05                                # Scribe batch + keyterms, per hour of audio


def second_settings(cfg: dict | None) -> dict:
    c = cfg or {}
    out = dict(SECOND_DEFAULTS)
    for k in ("stt_second_pass", "stt_context_terms", "stt_filter_background"):
        v = c.get(k)
        if v not in (None, ""):
            out[k] = str(v).strip().lower() not in ("0", "false", "no", "off")
    m = str(c.get("stt_second_model") or "").strip()
    if m in ("scribe_v2", "scribe_v3"):
        out["stt_second_model"] = m
    for k, d in (("stt_second_budget_ms", 800), ("stt_second_budget_email_ms", 1200)):
        try:
            out[k] = int(min(max(float(c.get(k, d)), 100), 3000))
        except (TypeError, ValueError):
            pass
    return out


_SELF = {"I", "I'm", "I'll", "I've", "I'd"}


def needs_second_pass(text: str, ctx: str | None = None) -> bool:
    """A segment worth a second, more accurate listen: an address / number / spelled letters / an acronym / a name
    mid-sentence is in it, or Sarah just asked for a firm or an address."""
    if ctx in ("email", "firm"):
        return True
    t = str(text or "")
    if "@" in t or re.search(r"\d", t) or re.search(r"(?i)\bat\b.*\bdot\b|\b(?:underscore|hyphen)\b", t):
        return True
    if re.search(r"\b[A-Z]{2,}\b", t) or re.search(r"(?i)\b[a-z](?:[ ,.-]+[a-z]\b){2,}", t):
        return True
    return any(w[:1].isupper() and w.strip(",.?!") not in _SELF for w in t.split()[1:])


CTX_TERMS = {
    # what Sarah just asked -> keyterms to stress for the answer (the call's vocabulary follows them)
    "email": ["at", "dot", "dot co dot uk", "dot com", "underscore", "hyphen", "all one word", "info", "contractors",
              "maintenance", "repairs", "admin", "accounts"],
    "firm": [],                                          # the firm names come first instead
    "yesno": ["yes", "no", "go on", "not interested"],
}


def context_terms(base: list[str] | tuple, ctx: str | None) -> list[str]:
    """The call's vocabulary re-ordered / topped up for what Sarah just asked (within Scribe's 100 / 1,000 limits)."""
    base = list(base or [])
    extra = CTX_TERMS.get(ctx or "", [])
    if ctx == "firm":
        firms = [t for t in base if t not in TRADE_TERMS]
        first = firms + [t for t in base if t not in firms]
    else:
        first = extra + [t for t in base if t not in extra]
    out, used = [], 0
    for t in first:
        if len(out) >= SCRIBE_MAX_TERMS or used + len(t) > SCRIBE_MAX_CHARS:
            continue
        out.append(t)
        used += len(t)
    return out


_ASKS_EMAIL = re.compile(r"(?i)\b(?:e-?mail|address)\b[^.!]*\?|\bwhere (?:should|can|could) (?:i|we) send\b|"
                         r"\bwho should (?:i|we) (?:send|email)\b")
_YESNO = re.compile(r"(?i)(?:^|[.!?]\s+)(?:so,?\s+|and\s+|um,?\s+)?(?:have|has|do|does|did|is|are|was|were|can|could|"
                    r"would|will|shall|should|may|might)\b[^?]*\?\s*$")


def turn_kind(said: str | None) -> str:
    """What Sarah's last line asked for: 'email' | 'firm' | 'yesno' | 'open'."""
    t = str(said or "")
    if _ASKS_EMAIL.search(t):
        return "email"
    if asks_for_firm(t):
        return "firm"
    if _YESNO.search(t):
        return "yesno"
    return "open"


def batch_text(pcm: bytes, key_: str, model: str = "scribe_v2", terms: list[str] | None = None, http=None,
               timeout: float = 4.0) -> str:
    """One turn's 16 kHz audio through Scribe batch (the second listen). Never the key in an error."""
    import io
    import wave

    import httpx
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(pcm)
    data = {"model_id": model, "language_code": "en", "tag_audio_events": "false", "timestamps_granularity": "none"}
    files = [("file", ("turn.wav", b.getvalue(), "audio/wav"))] + [("keyterms", (None, k)) for k in (terms or [])[:100]]
    r = (http or httpx).post(BATCH_URL, headers={"xi-api-key": key_}, data=data, files=files, timeout=timeout)
    if r.status_code >= 400:
        raise RuntimeError(f"Scribe batch HTTP {r.status_code}")
    return str((r.json() or {}).get("text") or "").strip()


def choose_words(first: str, second: str, kind: str | None, terms: list[str] | tuple = ()) -> tuple[str, str]:
    """(the words to use, 'first' | 'second'): the second listen, unless it is empty, or the first one fits what was
    asked and the second does not (an address that parses, a firm that is in our vocabulary)."""
    a, b = str(first or "").strip(), str(second or "").strip()
    if not b:
        return a, "first"
    if not a:
        return b, "second"
    if kind == "email":
        from .script import email_in
        ea, eb = email_in(a), email_in(b)
        if ea and not eb:
            return a, "first"
        return b, "second"
    if kind == "firm":
        names = [t for t in terms if t not in TRADE_TERMS] or list(COMPANY_TERMS)

        def has(x):
            low = x.lower()
            return any(n.lower() in low for n in names)
        if has(a) and not has(b):
            return a, "first"
    return b, "second"


# ---------------------------------------------------------------- SARAH-HEARING 18 Dec: how sure the hearing is
# Ray's call #19: 'Myself' and 'Urang.' were checked as possible mishearings - only because they were short and off
# the topic words (script.maybe_misheard). The speech-to-text's own word confidence now says whether a short line was
# heard. Thresholds measured on 11,407 real US home-service calls (AIxBlock, per-word ASR confidence 0-1, 6.4 M words,
# turns split at 0.7 s pauses; 'heard right' = the other person carried on without asking for it again):
#   - one-word answers that fit a question: median 0.87, p5 0.36, p1 0.23 (2.7% under 0.30, 0.5% under 0.20);
#     all words: median 0.98, p5 0.46 - so a threshold set on ordinary words would doubt 1 in 9 real one-word answers.
#   - a name said on its own (a person / firm / place, 13,372 lines): median 0.66, p10 0.20, p5 0.13 - one in three
#     right names are under 0.5: low confidence says little about a name.
#   - the lines a person asked to have said again (<= 6 words): median 0.57, p25 0.34.
CONF_MAX_WORDS = 6               # only short lines are judged (long ones: one odd word is normal - p1 of all words 0.22)
SURE_P = 0.50                    # every ordinary word at least this: heard (89% of right one-word answers; ...
NAME_SURE_P = 0.20               # ... and every name at least this: 90% of right names said alone)
UNSURE_P = 0.20                  # an ordinary word under this: may be misheard (0.5% of right one-word answers) ...
NAME_UNSURE_P = 0.10             # ... a name under this (4% of right names said alone)
_CONF_EVERYDAY = re.compile(
    r"(?i)^(?:yes|yeah|yep|yup|no|nope|nah|ok(?:ay)?|alright|right|sure|fine|great|lovely|perfect|brilliant|cheers|"
    r"thanks|thank|you|bye|goodbye|hello|hi|hiya|hey|sorry|pardon|what|who|why|how|when|where|go|on|ahead|speaking|"
    r"mm+|hmm+|uh-?huh|m-?hm+|er+|um+|uh|oh|ah|really|of|course|not|now|maybe|possibly|myself|me|mine|i|i'?m|we|us|"
    r"it|it'?s|is|that|that'?s|this|do|did|does|don'?t|am|was|have|will|correct|exactly|true|good|wait|hang|hold|"
    r"please|interested|busy|the|a|an|and|but|or|so|then|there|here|yes,|our|my|your)$")


def word_probs(words) -> list[tuple[str, float]]:
    """Scribe's words for a turn (realtime 'committed_transcript_with_timestamps' / batch with word timestamps) ->
    [(word, probability)] - probability = exp(logprob); spacing and audio events skipped; [] when none came."""
    import math
    out = []
    for w in words or ():
        if not isinstance(w, dict) or w.get("type", "word") != "word":
            continue
        t = str(w.get("text") or "").strip()
        lp = w.get("logprob")
        if not t or not isinstance(lp, (int, float)):
            continue
        out.append((t, max(0.0, min(1.0, math.exp(min(0.0, float(lp)))))))
    return out


def _name_like(words: list[str], i: int) -> bool:
    """A name (a person, firm or place) by its form: capitalised inside a sentence ('We use Urang.'), or a capitalised
    word that is not an everyday short answer in a line of three words or fewer ('Urang.' / 'Croydon.' alone)."""
    w = words[i].strip(",.?!;:\"'")
    if not w or _CONF_EVERYDAY.match(w):
        return False
    if any(t.lower() == w.lower() for t in COMPANY_TERMS):
        return True
    starts = i == 0 or words[i - 1].rstrip().endswith((".", "?", "!"))
    if w[:1].isupper() and not starts and w not in _SELF:
        return True
    return len(words) <= 3 and w[:1].isupper()           # 8/: a lower-case word ('use', 'waiting') is never a name


def _split_conf(text: str | None, probs) -> tuple[list, list] | None:
    """(names' probabilities, ordinary words' probabilities) of a short line, or None (no confidence, a long line, or
    words that changed after the hearing)."""
    ps = [(w, p) for w, p in (probs or ()) if str(w).strip()]
    said = str(text or "").split()
    if not ps or not said or len(ps) > CONF_MAX_WORDS:
        return None
    if [norm_text(w) for w, _ in ps] != [norm_text(w) for w in said if norm_text(w)]:
        return None                                      # the words changed after the hearing (fixed / joined)
    words = [w for w, _ in ps]
    return ([p for i, (_, p) in enumerate(ps) if _name_like(words, i)],
            [p for i, (_, p) in enumerate(ps) if not _name_like(words, i)])


def doubt(text: str | None, probs) -> str | None:
    """'sure' (a short line the hearing is confident of - not a mishearing just for being short or off the topic),
    'unsure' (a word in a short line under its threshold - the model checks it) or None (no word confidence, a long
    line, the words don't match, or in between: the text rules decide as before). Names get their own, lower
    thresholds (real names are heard with low confidence: see the numbers above)."""
    got = _split_conf(text, probs)
    if got is None:
        return None
    names, plain = got
    if (plain and min(plain) < UNSURE_P) or (names and min(names) < NAME_UNSURE_P):
        return "unsure"
    if (not plain or min(plain) >= SURE_P) and (not names or min(names) >= NAME_SURE_P):
        return "sure"
    return None


class WhisperHeard:
    """SARAH-HEARING 4/: whisper's own confidence for the turn it just heard - each kept segment's exp(avg_logprob)
    given to its words, judged by doubt(). Only ever 'unsure' (whisper is often confidently wrong: 'Caron.' for 'Go
    on.' on the bench), never 'sure'. Robot calls hear with whisper base 80% of the time; the robots' 'listening'
    fails are mostly whisper mishearings answered as if they made sense."""

    def __init__(self):
        self.last: tuple | None = None
        self.unsure = 0

    def heard(self, segs) -> None:
        """segs: [(text, avg_logprob)] of the segments whisper kept for one turn."""
        import math
        probs, texts = [], []
        for text, lp in segs or ():
            t = str(text or "").strip()
            if not t:
                continue
            try:
                p = math.exp(min(0.0, float(lp)))
            except (TypeError, ValueError):
                p = None
            texts.append(t)
            probs += [(w, p) for w in t.split()] if p is not None else []
        text = " ".join(texts)
        d = doubt(text, probs) if text and len(probs) == len(text.split()) else None
        self.last = (text, d) if text else None
        self.unsure += d == "unsure"

    def doubt_for(self, text: str | None) -> str | None:
        got = self.last
        if not got or got[1] != "unsure" or norm_text(text or "") != norm_text(got[0]):
            return None
        return "unsure"


def whisper_doubt_on(c: dict | None, robot: bool) -> bool:
    """limits voice.stt_whisper_doubt: 'robot' (default - robot calls only, measured before a real call hears it with
    whisper) | true | false."""
    v = (c or {}).get("stt_whisper_doubt", "robot")
    if str(v).strip().lower() == "robot":
        return bool(robot)
    return _on(v)


def use_kind(svc, fn) -> None:
    """The agent tells the speech-to-text how to read what Sarah just asked (turn_kind of her last line)."""
    if svc is not None and fn is not None and hasattr(svc, "leadbot_kind"):
        svc.leadbot_kind = fn
