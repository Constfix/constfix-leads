"""SIP PRIMARY transport, the speech side (B4, 16 Dec; research R1 round 12): runs in the 'voice-agent' container
(docker-compose profile 'voice', OFF by default; image deploy/voice/Dockerfile.agent, CPU-capped).

  Ray's provider <-SIP-> Asterisk (registers like a desk phone; context 'constfix-ai': answering-machine detection,
  then the audio over Asterisk's WebSocket channel to this agent, with CALL_TOKEN and AMD status)
  -> Pipecat: Silero VAD -> faster-whisper (limits voice.stt_model, int8, CPU, beam 1) speech-to-text -> TurnBridge
  (HERE: session.py's rules - opt-out first, Claude Haiku STREAMED, the script filter per sentence) -> Piper
  text-to-speech (limits voice.tts_voice, en_GB 'cori') -> audio back. Barge-in on; backchannels; fillers.

Only TurnBridge is ConstFix logic; Pipecat moves audio. ONE call at a time (the dialer never starts a second).
The turn gap (caller stops -> our first word) is measured per turn and stored in voice_calls.metrics, so Ray's test
calls (calls.py --test-calls, his own phone marked 'test') show the pause before anything goes live.

NOT RUN in the build sandbox (Pipecat, faster-whisper, Piper and Asterisk are not installable there): the Pipecat
wiring below (main / build_pipeline) must be checked against the installed versions during the first test call -
class names of the Asterisk transport (community package 'pipecat-asterisk') are configurable:
limits voice.agent_transport ('module:Class').
"""
from __future__ import annotations

import importlib
import logging
import time

from .session import CallSession

log = logging.getLogger("leadbot.voice.agent")


def find_call(ctx, token: str | None):
    """The call this audio belongs to: by its token (Asterisk passes CALL_TOKEN), else the one call being dialled."""
    if token:
        r = ctx.db.one("SELECT * FROM voice_calls WHERE token=? AND state IN ('dialing','in_call')", (token[:64],))
        if r is not None:
            return r
    return ctx.db.one("SELECT * FROM voice_calls WHERE state IN ('dialing','in_call') AND transport='sip' "
                      "ORDER BY id DESC LIMIT 1")


# VOICE-A 17 Dec: Ray's 12:56 test call - he answered and listened (2.5 s of silence), Asterisk's AMD said
# 'MACHINE (INITIALSILENCE)' and Sarah would have left a voicemail and hung up on him. Voicemail greetings talk; a
# person who picks up and waits is silent - so silence alone never means a machine. Only AMD's greeting-based verdicts
# (a long greeting, too many words, one word too long) do, and never on Ray's own test calls.
MACHINE_CAUSES = ("LONGGREETING", "MAXWORDS", "MAXWORDLENGTH")


def is_machine(amd: str | None, why: str | None = None, test: bool = False) -> bool:
    """Leave a voicemail and hang up? MACHINE with a greeting-based cause (or no cause given) on a real call only."""
    if test or str(amd or "").upper() != "MACHINE":
        return False
    cause = str(why or "").upper().split("-")[0]
    return not cause or cause in MACHINE_CAUSES


class TurnBridge:
    """Text in (what speech-to-text heard), text out (what to speak) with the call's rules - and what makes the call
    sound natural (naturalness.py): replies streamed sentence by sentence, barge-in (the caller talks over Sarah:
    her speech is cut and the rest of that reply dropped), an occasional filler, backchannels ('Mm.') while the
    caller talks for a while, and per-turn latency (caller stopped -> first audio)."""

    def __init__(self, ctx, token: str | None, amd: str | None = None, llm=None, clock=time.monotonic, rng=None,
                 cfg: dict | None = None, amd_why: str | None = None):
        from .calls import cfg as voice_cfg
        from .naturalness import Backchannel, FillerPolicy, Latency, settings
        call = find_call(ctx, token)
        if call is None:
            raise LookupError("no call is being dialled")
        self.session = CallSession(ctx, call["id"], llm=llm, clock=clock)
        self.machine = is_machine(amd, amd_why, test=bool(call["test"]))
        self.clock = clock
        self.heard_at: float | None = None
        self.gaps: list[float] = []
        self.nat = settings(cfg if cfg is not None else voice_cfg(ctx))
        self.fillers = FillerPolicy(float(self.nat["fillers"]), rng)
        self.backchannel = Backchannel(clock, rng=rng, on=bool(self.nat["backchannels"]))
        self.latency = Latency(clock)
        self.speaking = False                            # Sarah's audio is playing
        self.cut = False                                 # barge-in during the current reply
        self.media_on = False                            # Asterisk's MEDIA_START seen (audio can flow both ways)
        self.on_media = None                             # callback (the call's asyncio.Event.set)
        # VOICE-B 17 Dec: the session's database work (transcript, outcome, metrics) blocks; during a live call it
        # runs on this call's own one-thread lane (in order, never two at once), never on the event loop that
        # carries the audio. `defer` (set by the agent) queues a write there; unset (tests), it runs at once.
        self.defer = None
        self._lane = None

    @property
    def lane(self):
        """This call's one worker thread: every session database step runs there, in the order queued."""
        if self._lane is None:
            from concurrent.futures import ThreadPoolExecutor
            self._lane = ThreadPoolExecutor(max_workers=1, thread_name_prefix="call")
        return self._lane

    def close_lane(self) -> None:
        if self._lane is not None:
            self._lane.shutdown(wait=False)
            self._lane = None

    def media_started(self) -> None:
        """VF3 17 Dec: Asterisk's MEDIA_START reached the pipeline. pipecat-asterisk's output starts its flow control
        on it, and audio written before is dropped, so the opening waits for this."""
        if not self.media_on:
            self.media_on = True
            if self.on_media:
                self.on_media()

    def first_words(self) -> tuple[str, bool]:
        """What to say when the line connects: the voicemail (then hang up) or the opening."""
        if self.machine:
            return self.session.voicemail(), True
        return self.session.opening(), False

    # ---- events from the speech pipeline
    def caller_started(self) -> None:
        """The VAD hears the caller. While Sarah speaks this is a barge-in: Pipecat cuts her audio (interruptions on,
        VAD start <= 0.2 s -> within ~300 ms) and the rest of the reply is dropped here."""
        self.backchannel.caller_started()
        if self.speaking:
            self.cut = True                              # at once: the reply being written stops at its next chunk
            self.speaking = False
            (self.defer or (lambda fn: fn()))(self.session.interrupted)    # the transcript note: off the loop

    def caller_stopped(self) -> None:
        """The voice-activity detector says the caller finished speaking (the gap is measured from here)."""
        self.heard_at = self.clock()
        self.backchannel.caller_stopped()
        self.latency.stopped()

    def audio_started(self) -> None:
        self.speaking = True
        self.latency.first_audio()

    def audio_stopped(self) -> None:
        self.speaking = False

    def backchannel_due(self) -> str | None:
        """'Mm.' / 'Yeah.' while the caller has been talking a while (not while Sarah speaks)."""
        return None if self.speaking or self.session.done else self.backchannel.due()

    def tick(self) -> tuple[str, bool] | None:
        """Once a second: the 5-minute cap and 'Goodbye.' after 15 s of silence following the close (session.tick)."""
        return self.session.tick()

    def heard_stream(self, text: str):
        """The caller's words -> yields (sentence to speak now, end); stops at a barge-in."""
        self.cut = False
        self.latency.heard()
        gen = self.session.hear_stream(text, filler=self.fillers.pick(self.session.turns + 1))
        first = True
        for chunk, end in gen:
            if self.cut:
                gen.close()
                return
            if chunk and first:
                first = False
                self.latency.first_words()
                if self.heard_at is not None:
                    self.gaps.append(self.clock() - self.heard_at)
                    self.heard_at = None
            yield chunk, end

    def heard(self, text: str) -> tuple[str, bool]:
        parts, end = [], False
        for chunk, stop in self.heard_stream(text):
            if chunk:
                parts.append(chunk)
            end = end or stop
        return " ".join(parts), end

    def closed(self) -> None:
        """The line closed: the call's outcome, the turn gaps (caller stopped -> our first words ready), the latency
        summary (caller stopped -> first audio, target <= ~800 ms) and the backchannel count -> voice_calls.metrics."""
        self.session.hung_up()
        extra = {"backchannels": self.backchannel.count or None,
                 **self.latency.summary(int(self.nat["first_audio_target_ms"]))}
        if self.gaps:
            extra.update({"turn_gap_s": round(sum(self.gaps) / len(self.gaps), 2),
                          "turn_gap_max_s": round(max(self.gaps), 2)})
        self.session.add_metrics(extra)


# ---------------------------------------------------------------- dialling (voice-agent container, next to Asterisk)
def heartbeat(ctx) -> None:
    from datetime import datetime, timezone
    from .transports import HEARTBEAT_KEY
    ctx.db.kv_set(HEARTBEAT_KEY, datetime.now(timezone.utc).isoformat())


def dial_queued(ctx, originate=None) -> int:
    """Calls the dialer queued for the SIP line (state 'dialing', provider_ref 'queued'): Asterisk places each one.
    The number is read here and handed only to Asterisk. -> calls placed."""
    from .transports import TransportError, ari_originate
    originate = originate or ari_originate
    n = 0
    for c in ctx.db.all("SELECT v.id, v.token, k.number FROM voice_calls v JOIN call_consent k ON k.id=v.consent_id "
                        "WHERE v.transport='sip' AND v.state='dialing' AND v.provider_ref='queued' ORDER BY v.id"):
        try:
            ref = originate(c["number"], c["token"])
        except TransportError as e:
            ctx.db.execute("UPDATE voice_calls SET state='failed', outcome='failed', ended_at=datetime('now') "
                           "WHERE id=?", (c["id"],))
            ctx.db.log_event("voice_call_failed", None, "voice", {"call": c["id"], "why": str(e)[:160]})
            continue
        ctx.db.execute("UPDATE voice_calls SET provider_ref=? WHERE id=?", (ref[:80] or "asterisk", c["id"]))
        n += 1
        prepare_opening(ctx, c["id"])                    # HUMAN-C: the natural opening, written while it rings
    return n


def prepare_opening(ctx, call_id: int, llm=None) -> str | None:
    """Best effort: the model's opening for this call, ready before it is answered (never stops the dialler)."""
    try:
        return CallSession(ctx, call_id, llm=llm).prepare_opening()
    except Exception as e:                               # noqa: BLE001
        log.warning("opening not prepared: %s", type(e).__name__)
        return None


def dialler_round(ctx) -> None:
    """One round of the dialler (a worker thread: each thread has its own database connection)."""
    heartbeat(ctx)
    dial_queued(ctx)
    follow_lines(ctx)                                    # TC1: why a call never rang, and free the lock at once


# TC1 17 Dec: Ray's first test call never rang and the app said 'another call is in progress' for 15 minutes.
LINE_WHY = {
    "refused": "the phone line ended the call before it rang - the provider refused it (check the SIP line on the "
               "Settings page: login, credit, caller ID, number format)",
    "no_answer": "it rang but nobody answered",
    "no_audio": "it was answered but the audio never reached Sarah (Asterisk to voice-agent connection)",
}


# TC1b 17 Dec: why the line refused a call. Asterisk's REST events (ChannelHangupRequest / ChannelDestroyed) carry the
# hang-up cause and, on Asterisk 20.8+/21.3+, the SIP response code (tech_cause). The agent listens (ari_events) and
# follow_lines puts the reason on the call. channel id -> {"cause", "cause_txt", "sip"}.
CAUSES: dict = {}
SIP_WHY = {
    401: "the provider refused the login (401) - check the SIP user / password",
    403: "the provider refused the call (403 Forbidden) - usually the caller ID (must be a number you own or "
         "verified there) or an account limit (a new account may only call verified numbers)",
    404: "the provider says the number does not exist (404) - check the number and its format",
    407: "the provider refused the login (407) - check the SIP user / password",
    408: "no answer from the number (408)",
    480: "the number is not reachable right now (480)",
    484: "the number is incomplete (484) - check its format",
    486: "the number is busy (486)",
    488: "the provider and the bot share no audio format (488)",
    503: "the provider could not place the call (503) - try again later or ask the provider",
    603: "the provider or the called network refused it (603) - on Telnyx usually the connection's allowed countries "
         "(D13: add the country to its Outbound Voice Profile) or the caller ID",
}


def note_ari_event(ev: dict) -> None:
    """One event from Asterisk's REST interface: keep a hanging-up channel's cause (no numbers are kept)."""
    if not isinstance(ev, dict) or ev.get("type") not in ("ChannelHangupRequest", "ChannelDestroyed"):
        return
    ch = (ev.get("channel") or {}).get("id")
    if not ch:
        return
    got = CAUSES.setdefault(str(ch), {})
    for k_in, k_out in (("cause", "cause"), ("cause_txt", "cause_txt"), ("tech_cause", "sip")):
        v = ev.get(k_in)
        if v not in (None, "", 0) and k_out not in got:
            got[k_out] = v
    while len(CAUSES) > 200:                             # never grows without bound
        CAUSES.pop(next(iter(CAUSES)))


def cause_why(info: dict | None) -> str | None:
    """'the provider refused the call (403 Forbidden) ...' from a kept cause, or None."""
    if not info:
        return None
    try:
        sip = int(str(info.get("sip") or "0").split()[0])
    except ValueError:
        sip = 0
    if sip in SIP_WHY:
        return SIP_WHY[sip]
    if sip:
        return f"the provider answered SIP {sip}"
    q850 = {21: 403, 1: 404, 3: 404, 28: 484, 17: 486, 18: 408, 19: 480, 34: 503, 38: 503, 41: 503, 58: 488,
            127: 503}
    try:
        cause = int(info.get("cause") or 0)
    except (TypeError, ValueError):
        cause = 0
    if cause in q850:
        return SIP_WHY[q850[cause]] + f" [cause {cause}]"
    if info.get("cause_txt"):
        return f"Asterisk hang-up cause {info.get('cause')} ({info.get('cause_txt')})"
    return None


async def ari_events(url: str | None = None):        # pragma: no cover - needs Asterisk
    """Listen to Asterisk's REST events (loopback) for hang-up causes; reconnects, never stops the agent."""
    import asyncio
    import base64
    import json
    import os
    import websockets
    url = url or "ws://127.0.0.1:18088/ari/events?app=constfix-watch&subscribeAll=true"
    auth = base64.b64encode(f"constfix:{os.environ.get('ASTERISK_ARI_PASSWORD', '')}".encode()).decode()
    while True:
        try:
            try:
                ws_ctx = websockets.connect(url, additional_headers={"Authorization": f"Basic {auth}"})
            except TypeError:                            # older websockets: extra_headers
                ws_ctx = websockets.connect(url, extra_headers={"Authorization": f"Basic {auth}"})
            async with ws_ctx as ws:
                async for raw in ws:
                    try:
                        note_ari_event(json.loads(raw))
                    except ValueError:
                        pass
        except Exception as e:                           # noqa: BLE001
            log.warning("ari events: %s", type(e).__name__)
        await asyncio.sleep(5)


def follow_lines(ctx, state=None) -> int:
    """Calls Asterisk accepted (its channel id in provider_ref) that the agent has not taken yet (still 'dialing'):
    follow the line's channel. Once Asterisk no longer has it, the call ends at once with why - never rang: 'failed'
    (provider refused); rang: 'no_answer'; answered without audio reaching Sarah: 'no_conversation' - so the app
    shows the reason and the one-call-at-a-time lock frees now, not after stale_minutes. -> calls ended."""
    import json
    from .transports import ari_channel_state
    state = state or ari_channel_state
    n = 0
    for c in ctx.db.all("SELECT id, provider_ref, metrics FROM voice_calls WHERE transport='sip' AND state='dialing' "
                        "AND provider_ref IS NOT NULL AND provider_ref NOT IN ('queued', 'asterisk')"):
        st = state(c["provider_ref"])
        if st == "":                                     # Asterisk can't be asked now: try again next round
            continue
        try:
            m = json.loads(c["metrics"] or "{}") or {}
        except ValueError:
            m = {}
        seen = list(m.get("line_seen") or [])
        if st is not None:                               # still on the line: note each new state ('Ringing', 'Up')
            if not seen or seen[-1] != st:
                seen.append(st)
                m["line_seen"] = seen[-8:]
                ctx.db.execute("UPDATE voice_calls SET metrics=? WHERE id=?", (json.dumps(m), c["id"]))
            continue
        if str(c["provider_ref"]) not in CAUSES and not m.get("gone_seen"):
            m["gone_seen"] = True                        # give Asterisk's hang-up event one more round to arrive
            ctx.db.execute("UPDATE voice_calls SET metrics=? WHERE id=?", (json.dumps(m), c["id"]))
            continue
        m.pop("gone_seen", None)
        if "Up" in seen:
            kind, vstate, outcome = "no_audio", "done", "no_conversation"
        elif any(x in ("Ring", "Ringing") for x in seen):
            kind, vstate, outcome = "no_answer", "no_answer", "no_answer"
        else:
            kind, vstate, outcome = "refused", "failed", "failed"
        m["line_end"] = kind
        info = CAUSES.get(str(c["provider_ref"]))
        why = LINE_WHY[kind]
        if info:
            m["line_cause"] = {k: info[k] for k in ("cause", "cause_txt", "sip") if k in info}
            why = (cause_why(info) or why) if kind != "no_audio" else why
        cur = ctx.db.execute("UPDATE voice_calls SET state=?, outcome=?, ended_at=datetime('now'), metrics=? "
                             "WHERE id=? AND state='dialing'", (vstate, outcome, json.dumps(m), c["id"]))
        if cur.rowcount:
            ctx.db.log_event("voice_call_failed" if kind != "no_answer" else "voice_call_no_answer", None, "voice",
                             {"call": c["id"], "why": why, "line_seen": seen[-8:],
                              "cause": m.get("line_cause")})
            n += 1
    return n


# ---------------------------------------------------------------- Pipecat wiring (voice-agent container only)
def is_media_start(frame) -> bool:
    """pipecat-asterisk hands Asterisk's first message (MEDIA_START: format, ptime, frame size) to the pipeline as an
    InputTransportMessageFrame whose message is the event."""
    msg = getattr(frame, "message", None)
    return isinstance(msg, dict) and str(msg.get("event") or "").upper() == "MEDIA_START"


def build_pipeline(transport, bridge: TurnBridge, cfg: dict, services: dict | None = None):
    """Pipecat: transport audio -> faster-whisper (limits voice.stt_model, beam 1) -> Bridge -> Piper (limits
    voice.tts_voice) -> audio out. The Bridge speaks each checked sentence as soon as it exists (TTSSpeakFrame per
    sentence: Piper starts on the first while Claude writes the next). Barge-in: the task runs with interruptions on
    and the transport's VAD starts within vad_start_s (pipeline_settings). Check class names against the installed
    Pipecat on the first test call."""
    import asyncio

    from pipecat.frames import frames as F
    from pipecat.frames.frames import (BotStartedSpeakingFrame, BotStoppedSpeakingFrame, EndFrame,
                                       TranscriptionFrame, TTSSpeakFrame)
    from pipecat.pipeline.pipeline import Pipeline
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

    from .naturalness import pipeline_settings
    ps = pipeline_settings(cfg)
    # 'the caller started / stopped speaking': the older names, and Pipecat 1.x's VADProcessor frames
    started = tuple(c for c in (getattr(F, "UserStartedSpeakingFrame", None),
                                getattr(F, "VADUserStartedSpeakingFrame", None)) if c)
    stopped = tuple(c for c in (getattr(F, "UserStoppedSpeakingFrame", None),
                                getattr(F, "VADUserStoppedSpeakingFrame", None)) if c)

    class Bridge(FrameProcessor):
        async def process_frame(self, frame, direction: FrameDirection):
            await super().process_frame(frame, direction)
            if started and isinstance(frame, started):
                bridge.caller_started()
            elif stopped and isinstance(frame, stopped):
                bridge.caller_stopped()
            elif isinstance(frame, BotStartedSpeakingFrame):
                bridge.audio_started()
            elif isinstance(frame, BotStoppedSpeakingFrame):
                bridge.audio_stopped()
            elif is_media_start(frame):                  # passed on below: the output transport needs it too
                bridge.media_started()
            if isinstance(frame, TranscriptionFrame):
                loop, q = asyncio.get_running_loop(), asyncio.Queue()

                def produce():                           # the model streams in a thread; sentences come back here
                    try:
                        for item in bridge.heard_stream(frame.text):
                            loop.call_soon_threadsafe(q.put_nowait, item)
                    finally:
                        loop.call_soon_threadsafe(q.put_nowait, None)
                fut = loop.run_in_executor(bridge.lane, produce)     # the call's lane: in order with its writes
                # HUMAN-B: whole sentences to the voice; a reaction ('Right.') goes with the first sentence
                voice = getattr(tts, "leadbot_voice", None)
                await speak_turn(q, lambda chunk: self.push_frame(TTSSpeakFrame(chunk)),
                                 lambda: self.push_frame(EndFrame()), cut=lambda: bridge.cut, voice=voice)
                if voice is not None:                    # model + emotion tags spoken so far -> the call's metrics
                    m = voice.metrics()
                    (bridge.defer or (lambda fn: fn()))(lambda: bridge.session.add_metrics(m))
                await fut
                return
            await self.push_frame(frame, direction)

    stt = (services or {}).get("stt") or make_stt(ps)
    tts = (services or {}).get("tts") or tts_service(cfg)
    vad = vad_stage(cfg)
    return Pipeline([transport.input(), *([vad] if vad is not None else []), stt, Bridge(), tts,
                     transport.output()])


async def speak_turn(q, say, finish, join_s: float | None = None, cut=lambda: False, voice=None) -> None:
    """One reply from the queue ((sentence, end) items, None when done) to the voice: each whole sentence as one
    TTSSpeakFrame (the voice gets the full sentence, so its pitch falls at the end and a question rises). A short
    reaction first ('Right.', 'Got it. Um,' - naturalness.is_reaction) waits up to REACTION_JOIN_S for the first
    sentence and is said with it in one breath; if the sentence is slower, the reaction goes alone, at once.
    voice (VoicePolicy): emotion tags at most two this turn (one a sentence), none on a voice without tags."""
    import asyncio

    from .naturalness import REACTION_JOIN_S, TAGS_PER_TURN, is_reaction, strip_tags
    wait = REACTION_JOIN_S if join_s is None else join_s
    budget = [TAGS_PER_TURN]
    _say = say

    async def say(text):                                 # noqa: F811 - every piece through the tag policy
        await _say(voice.turn(text, budget) if voice is not None else strip_tags(text) if "[" in text else text)
    held, first = None, True
    while True:
        if held is None:
            item = await q.get()
        else:
            try:
                item = await asyncio.wait_for(q.get(), wait)
            except (asyncio.TimeoutError, TimeoutError):
                if not cut():
                    await say(held)
                held = None
                continue
        if item is None:
            break
        chunk, end = item
        if held is not None:
            chunk, held = (held + " " + chunk).strip() if chunk else held, None
        elif chunk and first and not end and is_reaction(strip_tags(chunk)):
            held, first = chunk, False
            continue
        if chunk:
            first = False
            await say(chunk)
        if end:
            await finish()
    if held is not None and not cut():
        await say(held)


def make_stt(ps: dict):
    from pipecat.services.whisper.stt import WhisperSTTService
    return WhisperSTTService(model=ps["stt_model"], device="cpu", compute_type="int8", beam_size=ps["stt_beam_size"])


async def build_services(cfg: dict, ctx=None) -> dict:
    """VOICE-B 17 Dec: speech-to-text (faster-whisper) and the Piper voice load their models when built - seconds of
    CPU per call. Built in a worker thread so the event loop (Asterisk's handshake, the audio) never waits; a
    service that insists on being built on the loop thread is built there instead."""
    import asyncio

    from .naturalness import pipeline_settings
    ps = pipeline_settings(cfg)
    out = {}
    # HUMAN-B: the voice check notes an added ElevenLabs voice in the database (ctx), when the call has one
    for name, make in (("stt", lambda: make_stt(ps)),
                       ("tts", lambda: tts_service(cfg, ctx) if ctx is not None else tts_service(cfg))):
        try:
            out[name] = await asyncio.to_thread(make)
        except RuntimeError as e:                        # e.g. 'no current event loop in thread'
            log.warning("built %s on the loop (%s)", name, type(e).__name__)
            out[name] = make()
    return out


def tts_service(cfg: dict, ctx=None):
    """The voice: a hosted natural British voice when Ray saved its key (naturalness.tts_choice), else Piper."""
    import os

    from .naturalness import tts_choice
    ch = tts_choice(cfg)
    key = os.environ.get(ch["key_env"] or "", "")
    if ch["provider"] == "cartesia":
        from pipecat.services.cartesia.tts import CartesiaTTSService
        return spoken_voice(CartesiaTTSService, cfg, api_key=key, voice_id=ch["voice"])
    if ch["provider"] == "elevenlabs":
        return elevenlabs_tts(cfg, key, ch["voice"], ctx=ctx)
    if ch["provider"] == "deepgram":
        from pipecat.services.deepgram.tts import DeepgramTTSService
        return spoken_voice(DeepgramTTSService, cfg, api_key=key, voice=ch["voice"])
    from pipecat.services.piper.tts import PiperTTSService
    return spoken_voice(PiperTTSService, cfg, voice_id=ch["voice"])   # the fallback voice says '£120' right too


# Asterisk's Dial(WebSocket/constfix-agent/c(slin16)...) sends 16 kHz signed-linear audio (extensions.conf): the
# pipeline runs at that rate in and out, so nothing is resampled twice
AUDIO_RATE = 16000


# ---------------------------------------------------------------- ElevenLabs (HUMAN-B 17 Dec: 'really robotic')
_ELEVEN_OK: dict = {}                                    # (what, id) -> True/False, per process: one check per pick
_ELEVEN_ADDED: dict = {}                                 # library voice id -> its id in Ray's account (this process)
_ELEVEN_ADD_TRIED: dict = {}                             # library voice id -> when this process last tried adding it
ELEVEN_DEFAULT_MODEL = "eleven_flash_v2_5"               # proven on Ray's key (live 17 Dec); any other is checked
ELEVEN_API = "https://api.elevenlabs.io"
ADD_EVERY_S = 86400                                      # a failed add is tried again once a day at most
KV_ADDED_ID, KV_ADDED_FOR, KV_ADD_TRIED = ("voice.elevenlabs_added_id", "voice.elevenlabs_added_for",
                                           "voice.elevenlabs_add_tried")


class ElevenAPI:
    """The few ElevenLabs API calls the voice check needs. Ray's key goes in the xi-api-key header only and is never
    logged; every call answers (status, json|None), (0, None) when ElevenLabs can't be reached (3 s timeout)."""

    def __init__(self, key: str, transport=None, timeout: float = 3.0):
        import httpx
        kw = {"headers": {"xi-api-key": key, "accept": "application/json"}, "timeout": timeout}
        if transport is not None:
            kw["transport"] = transport
        self.client = httpx.Client(**kw)

    def _call(self, method: str, path: str, **kw):
        import httpx
        try:
            r = self.client.request(method, ELEVEN_API + path, **kw)
        except (httpx.HTTPError, OSError):
            return 0, None
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, None

    def get(self, path: str, params: dict | None = None):
        return self._call("GET", path, params=params) if params else self._call("GET", path)

    def post(self, path: str, body: dict):
        return self._call("POST", path, json=body)


def eleven_error(body) -> str:
    """ElevenLabs' error code ({'detail': {'status': 'voice_limit_reached', ...}}), never the message text."""
    d = body.get("detail") if isinstance(body, dict) else None
    if isinstance(d, dict):
        return str(d.get("status") or d.get("code") or "error")[:60]
    return "validation" if isinstance(d, list) else ""


def _already(body) -> bool:
    d = body.get("detail") if isinstance(body, dict) else None
    words = " ".join(str(d.get(k) or "") for k in ("status", "code", "message")) if isinstance(d, dict) else str(d or "")
    return "already" in words.lower()


def _db(ctx):
    return getattr(ctx, "db", None)


def _kv_get(ctx, key: str):
    try:
        return _db(ctx).kv_get(key) if _db(ctx) is not None else None
    except Exception:                                    # noqa: BLE001 - a note, never a reason to fail the call
        return None


def _kv_set(ctx, key: str, value: str) -> None:
    try:
        if _db(ctx) is not None:
            _db(ctx).kv_set(key, value)
    except Exception:                                    # noqa: BLE001
        log.warning("could not save %s", key)


def _voice_event(ctx, name: str, ok: bool, status) -> None:
    """events type voice_added (diag reads it): the voice's name and ok / status only."""
    try:
        if _db(ctx) is not None:
            _db(ctx).log_event("voice_added", None, "voice", {"voice": name, "ok": bool(ok), "status": status})
    except Exception:                                    # noqa: BLE001
        log.warning("could not log voice_added")


def add_library_voice(api, vid: str, ctx=None, now=time.time) -> str | None:
    """Ray approved 17 Dec 10:03: add the configured Voice Library voice (e.g. Grace) to his ElevenLabs account with
    the bot's own key, so he needn't sign in. GET /v1/shared-voices finds its owner, POST /v1/voices/add/<owner>/<id>
    {'new_name': 'Grace - Sarah'} adds it; 'already added' counts as done. At most once per process and once a day
    (kv voice.elevenlabs_add_tried). Answers the id to speak with (the added copy's id may differ from the library
    id: kept in kv voice.elevenlabs_added_id), None on any failure (slot limit, 401, network): Lily then, as before."""
    from .naturalness import ELEVENLABS_VOICES
    name = next((n for n, i in ELEVENLABS_VOICES.items() if i == vid), None)
    if name is None or name == "lily":                   # only the named voices we chose; Lily is never 'added'
        return None
    t = now()
    if t - _ELEVEN_ADD_TRIED.get(vid, -1e18) < ADD_EVERY_S:
        return None
    last = str(_kv_get(ctx, KV_ADD_TRIED) or "")
    if last.startswith(vid + "|"):
        try:
            if t - float(last.split("|", 1)[1]) < ADD_EVERY_S:
                return None
        except ValueError:
            pass
    _ELEVEN_ADD_TRIED[vid] = t
    _kv_set(ctx, KV_ADD_TRIED, f"{vid}|{int(t)}")
    title = name.title()

    def failed(status, body=None, why=""):
        log.warning("ElevenLabs: adding %s failed (HTTP %s %s%s): using Lily", title, status, eleven_error(body), why)
        _voice_event(ctx, name, False, status)

    st, body = api.get("/v1/shared-voices", {"search": title, "page_size": 100})
    if st != 200:
        return failed(st, body)
    owner = next((v.get("public_owner_id") for v in (body or {}).get("voices") or []
                  if isinstance(v, dict) and v.get("voice_id") == vid and v.get("public_owner_id")), None)
    if not owner:
        return failed("not_shared", why=" - not in the Voice Library search")
    new_name = f"{title} - Sarah"
    st, body = api.post(f"/v1/voices/add/{owner}/{vid}", {"new_name": new_name})
    if st == 200 and isinstance(body, dict) and body.get("voice_id"):
        got = str(body["voice_id"])
    elif st and _already(body):                          # added before (by hand or an earlier run): find the copy
        got = _find_added(api, vid, new_name, title)
        if got is None:
            return failed(st, body, why=" - already added but not found in the account")
    else:
        return failed(st, body)
    _ELEVEN_ADDED[vid] = got
    _ELEVEN_OK[("voice", got)] = True
    if got != vid:
        _kv_set(ctx, KV_ADDED_FOR, vid)
        _kv_set(ctx, KV_ADDED_ID, got)
    _voice_event(ctx, name, True, st)
    log.info("ElevenLabs: %s is in the account (HTTP %s)", title, st)
    return got


def _find_added(api, vid: str, new_name: str, title: str) -> str | None:
    st, body = api.get("/v1/voices")
    for v in (body or {}).get("voices") or [] if st == 200 else []:
        if not isinstance(v, dict) or not v.get("voice_id"):
            continue
        if v["voice_id"] == vid or (v.get("sharing") or {}).get("original_voice_id") == vid \
                or v.get("name") in (new_name, title):
            return str(v["voice_id"])
    return None


def prewarm_voice(cfg: dict, ctx=None, start=None) -> None:
    """At the agent's start-up, in a thread: check the configured ElevenLabs voice once and add it from the Voice
    Library when the account lacks it, so the first call already speaks with it (never delays start-up)."""
    import os

    from .naturalness import tts_choice
    ch = tts_choice(cfg)
    if ch["provider"] != "elevenlabs":
        return
    key = os.environ.get(ch["key_env"] or "", "")

    def run():
        try:
            eleven_resolved(cfg, key, ch["voice"], ctx=ctx)
        except Exception:                                # noqa: BLE001 - the first call checks again
            log.warning("ElevenLabs voice check at start-up failed")
    (start or _in_background)(run)


def _pick_lock():
    import threading
    lock = globals().get("_PICK_LOCK_OBJ")
    if lock is None:
        lock = globals()["_PICK_LOCK_OBJ"] = threading.Lock()
    return lock


def eleven_resolved(cfg: dict, key: str, voice: str, ctx=None) -> tuple[str, str]:
    """(voice id, model) after every check has run (the voice added if missing, the model verified): start-up work
    only (it may take seconds). One at a time, so the start-up check and the acknowledgement clips (ack_clips)
    agree on the same voice and model."""
    with _pick_lock():
        return eleven_pick(cfg, key, voice, ctx=ctx, spawn=lambda fn: fn())


def _in_background(fn):
    """The voice is added in a thread: this call goes ahead with Lily at once (no dead air), the next uses Grace."""
    import threading
    threading.Thread(target=fn, name="eleven-add", daemon=True).start()


def _usable_voice(api, vid: str, ctx=None, spawn=None, now=time.time) -> str | None:
    """The id to speak with for the configured voice, None (-> Lily) when the account doesn't have it yet; then it
    is added from the Voice Library in the background (add_library_voice)."""
    cands = [_ELEVEN_ADDED.get(vid)]
    if _kv_get(ctx, KV_ADDED_FOR) == vid:
        cands.append(_kv_get(ctx, KV_ADDED_ID))
    for cand in dict.fromkeys([c for c in cands if c] + [vid]):
        ok = _ELEVEN_OK.get(("voice", cand))
        if ok is None:
            st, body = api.get("/v1/voices/" + cand)
            ok = st == 200
            if st in (200, 400, 404):                    # a real answer: remember it (not a timeout / 5xx / 401)
                _ELEVEN_OK[("voice", cand)] = ok
            elif not ok:
                log.warning("ElevenLabs voice check failed (HTTP %s %s): using Lily", st, eleven_error(body))
                return None                              # no answer / no permission: Lily, nothing added
        if ok:
            return cand
    log.warning("ElevenLabs voice %s is not in the account yet: Lily for now, adding it", vid)
    return (spawn or _in_background)(lambda: add_library_voice(api, vid, ctx, now))


def eleven_pick(cfg: dict, key: str, voice: str, api=None, ctx=None, spawn=None, now=time.time,
                probe=None) -> tuple[str, str]:
    """(voice id, model) the call uses. Lily on eleven_flash_v2_5 (the live, proven pair) is used as is; any other
    voice (limits voice.elevenlabs_voice: a name from naturalness.ELEVENLABS_VOICES or an id) or model is checked
    once against Ray's key (GET /v1/voices/<id>, GET /v1/models) and falls back to Lily / flash when the key can't
    use it, so a wrong pick never leaves Sarah silent. A chosen Voice Library voice missing from the account is added
    (add_library_voice, Ray approved 17 Dec) for the next call. A model other than Flash (eleven_v4_turbo) is used
    only once verify_model passed for this voice - checked at start-up (prewarm_voice); a call before that: Flash."""
    from .naturalness import ELEVENLABS_VOICES, elevenlabs_voice_id, settings
    lily = ELEVENLABS_VOICES["lily"]
    vid = elevenlabs_voice_id(voice)
    model = str(settings(cfg).get("elevenlabs_model") or ELEVEN_DEFAULT_MODEL).strip()
    if (vid != lily or model != ELEVEN_DEFAULT_MODEL) and api is None:
        api = ElevenAPI(key)
    if vid != lily:
        vid = _usable_voice(api, vid, ctx, spawn, now) or lily
    if model != ELEVEN_DEFAULT_MODEL:
        ok = _ELEVEN_OK.get(("model", model, vid))
        if ok is None and ("model", model, vid) not in _MODEL_PENDING:
            _MODEL_PENDING.add(("model", model, vid))
            from .naturalness import elevenlabs_voice_settings
            vs = elevenlabs_voice_settings(cfg)
            ok = (spawn or _in_background)(lambda: verify_model(api, key, vid, model, vs, probe=probe))
        if not ok:                                       # refused, or not checked yet (this call): Flash
            model = ELEVEN_DEFAULT_MODEL
    return vid, model


_MODEL_PENDING: set = set()


def verify_model(api, key: str, vid: str, model: str, vs: dict | None = None, probe=None) -> bool:
    """HUMAN-B 17 Dec: may this call's voice speak on `model` (e.g. eleven_v4_turbo) through the same WebSocket
    Pipecat uses? GET /v1/models (on the account, can do text to speech), then a 'Hi there.' probe in that voice
    with the call's voice settings that must come back as audio. Cached per model + voice; any refusal -> Flash,
    with the reason logged (HTTP status / ElevenLabs' close reason, never the key)."""
    def done(ok: bool, why: str) -> bool:
        _ELEVEN_OK[("model", model, vid)] = ok
        _MODEL_PENDING.discard(("model", model, vid))
        (log.info if ok else log.warning)("ElevenLabs model %s with voice %s: %s%s", model, vid,
                                          "ok" if ok else "refused - using " + ELEVEN_DEFAULT_MODEL + ": ", "" if ok
                                          else why)
        return ok
    st, body = api.get("/v1/models")
    if st != 200:
        _MODEL_PENDING.discard(("model", model, vid))    # no answer: not remembered, checked again later
        log.warning("ElevenLabs models list: HTTP %s %s - using %s", st, eleven_error(body), ELEVEN_DEFAULT_MODEL)
        return False
    m = next((m for m in body or [] if isinstance(m, dict) and m.get("model_id") == model), None)
    if m is None:
        return done(False, "not on this account")
    if m.get("can_do_text_to_speech") is False:
        return done(False, "not for text to speech (dialogue only)")
    ok, why = (probe or ws_probe)(key, vid, model, vs or {})
    return done(ok, why)


def ws_probe(key: str, vid: str, model: str, vs: dict, timeout: float = 6.0) -> tuple[bool, str]:
    """('Hi there.' came back as audio?, why not): ElevenLabs' multi-context WebSocket (the one Pipecat's
    ElevenLabsTTSService streams on), PCM 16 kHz, this voice, model and voice settings. ~10 characters."""
    import asyncio
    import json

    async def go():
        import websockets
        url = (f"wss://api.elevenlabs.io/v1/text-to-speech/{vid}/multi-stream-input?model_id={model}"
               "&output_format=pcm_16000")
        try:
            conn = websockets.connect(url, additional_headers={"xi-api-key": key}, open_timeout=timeout)
        except TypeError:                                # older websockets: extra_headers
            conn = websockets.connect(url, extra_headers={"xi-api-key": key}, open_timeout=timeout)
        async with conn as ws:
            for msg in ({"text": " ", "voice_settings": vs, "context_id": "probe"},
                        {"text": "Hi there. ", "context_id": "probe"}, {"context_id": "probe", "flush": True}):
                await ws.send(json.dumps(msg))
            while True:
                got = json.loads(await asyncio.wait_for(ws.recv(), timeout))
                if got.get("audio"):
                    try:
                        await ws.send(json.dumps({"close_socket": True}))
                    except Exception:                    # noqa: BLE001
                        pass
                    return True, "audio"
                err = got.get("error") or got.get("message") or (got.get("detail") if isinstance(got, dict) else None)
                if err:
                    return False, str(err)[:80]
    try:
        return asyncio.run(asyncio.wait_for(go(), timeout * 2))
    except Exception as e:                               # noqa: BLE001 - refused: why (never the key)
        rcvd = getattr(e, "rcvd", None)
        reason = getattr(rcvd, "reason", "") or getattr(e, "reason", "") or ""
        status = getattr(getattr(e, "response", None), "status_code", None) or getattr(e, "status_code", None)
        return False, f"{type(e).__name__}{' HTTP ' + str(status) if status else ''}{': ' + reason[:60] if reason else ''}"


class VoicePolicy:
    """What the built voice can do (on the TTS service as .leadbot_voice): its model, whether it follows emotion
    tags, which tags, and this call's counts (tags spoken / dropped) for voice_calls.metrics."""

    def __init__(self, model: str | None, cfg: dict | None = None):
        from .naturalness import emotion_tags, model_takes_tags
        self.model = model or None
        self.can_tag = model_takes_tags(model)
        self.allow = emotion_tags(cfg) if self.can_tag else ()
        self.stats = {"tags_spoken": 0, "tags_dropped": 0}

    def turn(self, text: str, budget: list) -> str:
        """A turn's piece for the voice: tags kept per naturalness.voice_tags (counted), all removed on Flash."""
        from .naturalness import voice_tags
        out, kept, dropped = voice_tags(text, self.can_tag, budget, self.allow)
        self.stats["tags_spoken"] += kept
        self.stats["tags_dropped"] += dropped
        return out

    def metrics(self) -> dict:
        return {"tts_model": self.model, **self.stats}


def speak_transforms(model: str | None = None, allow=None) -> list:
    """Pipecat's text_transforms: every piece of text goes through naturalness.speak_text on its way to the voice
    (never into the transcript, which keeps the approved wording). The last guard on tags: on a model without tags
    (Flash would read '[laughs]' out) every [tag] is removed; on v4 only allowlisted ones, one a sentence."""
    from .naturalness import EMOTION_TAGS, model_takes_tags, speak_text, voice_tags
    can_tag = model_takes_tags(model)
    allow = EMOTION_TAGS if allow is None else allow

    async def spoken(text, text_type=None):
        try:
            return speak_text(voice_tags(text, can_tag, None, allow)[0])
        except Exception:                                # noqa: BLE001 - the words as written beat silence
            from .naturalness import strip_tags
            return strip_tags(text)
    return [("*", spoken)]


def elevenlabs_tts(cfg: dict, key: str, voice: str, cls=None, api=None, ctx=None, spawn=None, probe=None):
    """ElevenLabs through Pipecat 1.18's Settings API (voice_id= / model= are deprecated): the natural phone-voice
    settings from limits (naturalness.elevenlabs_voice_settings), PCM at exactly the pipeline's 16 kHz (the rate
    Asterisk's slin16 carries: one resample, Asterisk's to the 8 kHz phone line, never two) and the spoken-form
    text transform. Older Pipecat without Settings / text_transforms: the same voice the old way."""
    from .naturalness import elevenlabs_voice_settings
    if cls is None:
        from pipecat.services.elevenlabs.tts import ElevenLabsTTSService as cls
    vid, model = eleven_pick(cfg, key, voice, api=api, ctx=ctx, spawn=spawn, probe=probe)
    vs = elevenlabs_voice_settings(cfg)
    S = getattr(cls, "Settings", None)
    if S is not None:
        kw = {"api_key": key, "sample_rate": AUDIO_RATE,
              "settings": S(**_only_known(S, {"voice": vid, "model": model, **vs}))}
    else:
        kw = {"api_key": key, "sample_rate": AUDIO_RATE, "voice_id": vid, "model": model}
    log.info("ElevenLabs voice %s, model %s", vid, model)
    return spoken_voice(cls, cfg, tts_model=model, **kw)


def voice_metrics(services: dict | None) -> dict:
    """{'tts_model': ...} of the call's built voice (VoicePolicy); {} when unknown."""
    v = getattr((services or {}).get("tts"), "leadbot_voice", None)
    return v.metrics() if isinstance(v, VoicePolicy) else {}


def spoken_voice(cls, cfg: dict, tts_model: str | None = None, **kw):
    """cls(**kw) with the spoken-form text transform (naturalness.speak_text) when limits voice.speak_normalise is
    on; a Pipecat without text_transforms builds the voice without it (the words as written beat no voice). The
    service carries .leadbot_voice (VoicePolicy): the model and whether emotion tags are spoken."""
    from .naturalness import settings
    policy = VoicePolicy(tts_model, cfg)
    svc = None
    if settings(cfg).get("speak_normalise", True):
        try:
            svc = cls(**kw, text_transforms=speak_transforms(tts_model, policy.allow))
        except TypeError:
            log.warning("%s takes no text_transforms: words go to the voice as written", getattr(cls, "__name__", "tts"))
    if svc is None:
        if policy.can_tag:                               # no transform to strip tags: the voice gets none at all
            policy.can_tag, policy.allow = False, ()
        svc = cls(**kw)
    try:
        svc.leadbot_voice = policy
    except (AttributeError, TypeError):
        pass
    return svc


def _fields(cls) -> set[str] | None:
    """The keyword arguments a params class accepts (pydantic / dataclass / plain __init__), None if unknown."""
    for attr in ("model_fields", "__fields__", "__dataclass_fields__"):
        f = getattr(cls, attr, None)
        if isinstance(f, dict) and f:
            return set(f)
    try:
        import inspect
        ps = inspect.signature(cls).parameters
        if any(p.kind == p.VAR_KEYWORD for p in ps.values()):
            return None
        return set(ps)
    except (TypeError, ValueError):
        return None


def _only_known(cls, kw: dict) -> dict:
    """kw without the names cls does not take (Pipecat 1.0 removed PipelineParams.allow_interruptions: barge-in moved
    to the turn strategies; an old name must not crash the call)."""
    known = _fields(cls)
    return dict(kw) if known is None else {k: v for k, v in kw.items() if k in known}


def _first_attr(paths: tuple[str, ...]):
    for path in paths:
        try:
            return _transport_class(path)
        except (ImportError, AttributeError, ValueError):
            continue
    raise ImportError("none of: " + ", ".join(paths))


def pipeline_runtime():
    """(worker class, runner class, params class): Pipecat 1.x PipelineWorker / WorkerRunner (PipelineTask is its
    deprecated alias), else the older PipelineTask / PipelineRunner."""
    worker = _first_attr(("pipecat.pipeline.worker:PipelineWorker", "pipecat.pipeline.task:PipelineTask"))
    runner = _first_attr(("pipecat.workers.runner:WorkerRunner", "pipecat.pipeline.runner:PipelineRunner"))
    params = _first_attr(("pipecat.pipeline.worker:PipelineParams", "pipecat.pipeline.task:PipelineParams"))
    return worker, runner, params


def task_params(cfg: dict, params_cls=None):
    """PipelineParams: 16 kHz in and out (slin16) and, where this Pipecat still takes it, barge-in on."""
    from .naturalness import pipeline_settings
    if params_cls is None:
        params_cls = pipeline_runtime()[2]
    return params_cls(**_only_known(params_cls, {
        "allow_interruptions": pipeline_settings(cfg)["allow_interruptions"],
        "audio_in_sample_rate": AUDIO_RATE, "audio_out_sample_rate": AUDIO_RATE}))


MEDIA_WAIT_S = 5


async def run_worker(runner, worker) -> None:
    """Pipecat >= 1.3: add_workers() then run(); older: run(worker)."""
    if callable(getattr(runner, "add_workers", None)):
        await runner.add_workers(worker)
        await runner.run()
    else:
        await runner.run(worker)


def make_runner(runner_cls):
    try:
        return runner_cls(handle_sigint=False)           # the agent's own loop handles signals
    except TypeError:
        return runner_cls()


def vad_stage(cfg: dict):
    """Pipecat 1.x: VAD is no longer a transport setting - a VADProcessor right after the transport's input gives the
    speech-to-text its 'caller started / stopped speaking' frames. None on an older Pipecat (VAD on the transport)."""
    try:
        from pipecat.processors.audio.vad_processor import VADProcessor
    except ImportError:
        return None
    return VADProcessor(vad_analyzer=vad_analyzer(cfg))


def vad_analyzer(cfg: dict):
    """Silero VAD for the transport: notices the caller within vad_start_s (barge-in) and ends their turn after
    vad_stop_s of silence (a quicker reply)."""
    from pipecat.audio.vad.silero import SileroVADAnalyzer
    from pipecat.audio.vad.vad_analyzer import VADParams

    from .naturalness import pipeline_settings
    ps = pipeline_settings(cfg)
    return SileroVADAnalyzer(params=VADParams(start_secs=ps["vad_start_s"], stop_secs=ps["vad_stop_s"]))


# The Asterisk WebSocket media transport: the community package's module / class name is not known until the package
# is installed (Dockerfile.agent floats the version), so the configured limits.voice.agent_transport is tried first,
# then these candidates. selftest (below) logs what is actually installed so the right one can be pinned.
# LIVE 17 Dec (voicefix2): the voice-agent crash-looped since Release 13 because the default name
# 'pipecat_asterisk:AsteriskWebSocketServerTransport' does not exist. The PyPI package pipecat-asterisk (0.1.x, Sep 2026)
# exports AsteriskWebsocketTransport: ONE transport per Asterisk connection, built from the server's WebSocket
# (FastAPI) - it has no server of its own (no .serve), so serve_asterisk() below is that server.
TRANSPORT_CANDIDATES = (
    "pipecat_asterisk:AsteriskWebsocketTransport",
    "pipecat_asterisk:AsteriskWebSocketServerTransport",
    "pipecat_asterisk:AsteriskWebsocketServerTransport",
    "pipecat_asterisk:AsteriskTransport",
    "pipecat_asterisk.transport:AsteriskWebSocketServerTransport",
    "pipecat_asterisk.transport:AsteriskTransport",
    "pipecat_asterisk.transport:AsteriskWebsocketServerTransport",
    "pipecat.transports.network.asterisk:AsteriskTransport",
)


# deploy/voice/asterisk/websocket_client.conf: uri=ws://127.0.0.1:18765/asterisk, protocols=media
ASTERISK_PATH = "/asterisk"
ASTERISK_SUBPROTOCOL = "media"


def call_params(query) -> dict:
    """Asterisk's Dial(... v(token=${CALL_TOKEN},amd=${AMDSTATUS})) query string -> {'token', 'amd'} (short, plain
    characters only; never a number)."""
    import re
    get = query.get if hasattr(query, "get") else dict(query or {}).get
    tok = re.sub(r"[^A-Za-z0-9_-]", "", str(get("token") or ""))[:64]
    amd = re.sub(r"[^A-Za-z_]", "", str(get("amd") or ""))[:20].upper()
    out = {"token": tok or None, "amd": amd or None}
    why = get("amdwhy")                                  # AMDCAUSE, e.g. 'INITIALSILENCE-2500-2500': the word only
    if why is not None:
        out["amd_why"] = re.sub(r"[^A-Za-z]", "", str(why).split("-")[0])[:20].upper() or None
    return out


def pick_subprotocol(offered: str | None) -> str | None:
    """Asterisk asks for the 'media' WebSocket subprotocol; the server must answer with it (or none if not asked)."""
    return ASTERISK_SUBPROTOCOL if ASTERISK_SUBPROTOCOL in [p.strip() for p in str(offered or "").split(",")] else None


def asterisk_app(transport_cls, on_call):
    """The WebSocket server Asterisk connects to (one connection = one call): FastAPI, path ASTERISK_PATH."""
    from fastapi import FastAPI
    from starlette.routing import WebSocketRoute

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    # VOICE-C 17 Dec: a plain WebSocket route (no FastAPI parameter injection). This module uses
    # 'from __future__ import annotations', so an endpoint annotated 'websocket: WebSocket' with WebSocket imported
    # here (not at module level) could not be resolved: FastAPI took 'websocket' for a required query parameter,
    # refused every connection before accepting it and Asterisk got 'HTTP/1.1 403 Forbidden' ('Invalid response
    # code'), so Ray's answered test calls were hung up.
    async def asterisk_ws(websocket):
        params = call_params(websocket.query_params)
        await websocket.accept(subprotocol=pick_subprotocol(websocket.headers.get("sec-websocket-protocol")))
        try:
            await on_call(transport_cls(websocket=websocket), params)
        except Exception as e:                           # noqa: BLE001 - one call failing never stops the agent
            log.warning("call connection failed: %s: %s", type(e).__name__, str(e)[:120])

    app.router.routes.append(WebSocketRoute(ASTERISK_PATH, asterisk_ws))   # FastAPI has no add_websocket_route
    return app


async def serve_asterisk(transport_cls, on_call, host: str, port: int, **kw):
    """A transport package with its own server (.serve) uses it; pipecat-asterisk's per-connection transport gets
    ours (uvicorn, loopback only)."""
    if callable(getattr(transport_cls, "serve", None)):
        return await transport_cls.serve(on_call, host=host, port=port, **kw)
    import uvicorn
    server = uvicorn.Server(uvicorn.Config(asterisk_app(transport_cls, on_call), host=host, port=port,
                                           log_level="warning", access_log=False))
    await server.serve()


def _transport_class(path: str):
    mod, _, cls = path.partition(":")
    return getattr(importlib.import_module(mod), cls)


def resolve_transport(configured: str | None):
    """The transport class, trying the configured 'module:Class' first, then TRANSPORT_CANDIDATES. Returns
    (path, class). Raises ImportError with a short report (never a secret) if none import."""
    tried, errors = [], []
    for path in [p for p in (configured, *TRANSPORT_CANDIDATES) if p]:
        if path in tried:
            continue
        tried.append(path)
        try:
            cls = _transport_class(path)
            log.info("voice transport: using %s", path)
            return path, cls
        except (ImportError, AttributeError, ValueError) as e:
            errors.append(f"{path}: {type(e).__name__}: {str(e)[:100]}")
    raise ImportError("no Asterisk transport class found. Tried - " + " | ".join(errors) +
                      ". Run `python -m leadbot.voice.agent --selftest` for the installed names.")


def _pkg_versions() -> list[str]:
    from importlib.metadata import PackageNotFoundError, version
    out = []
    for pkg in ("pipecat-ai", "pipecat-asterisk", "faster-whisper", "piper-tts", "silero-vad", "onnxruntime"):
        try:
            out.append(f"{pkg}=={version(pkg)}")
        except PackageNotFoundError:
            out.append(f"{pkg}=MISSING")
        except Exception as e:                           # noqa: BLE001
            out.append(f"{pkg}=?({type(e).__name__})")
    return out


def _transport_report() -> list[str]:
    """What Asterisk-transport module / classes are importable (names only, no secrets): for the startup log and
    --selftest, so the right limits.voice.agent_transport can be pinned."""
    import pkgutil
    out = []
    for mod in ("pipecat_asterisk", "pipecat.transports.network"):
        try:
            m = importlib.import_module(mod)
        except Exception as e:                           # noqa: BLE001
            out.append(f"{mod}: import-error {type(e).__name__}: {str(e)[:80]}")
            continue
        classes = [n for n in dir(m) if ("Transport" in n or "Asterisk" in n) and not n.startswith("_")]
        subs = [mi.name for mi in pkgutil.iter_modules(m.__path__)] if hasattr(m, "__path__") else []
        out.append(f"{mod}: classes={classes or '-'} submodules={subs or '-'}")
    return out


def _import_checks() -> list[str]:
    out = []
    for path in ("pipecat.services.whisper.stt:WhisperSTTService", "pipecat.services.piper.tts:PiperTTSService",
                 "pipecat.services.cartesia.tts:CartesiaTTSService",
                 "pipecat.services.elevenlabs.tts:ElevenLabsTTSService",
                 "pipecat.services.deepgram.tts:DeepgramTTSService", "pipecat.pipeline.pipeline:Pipeline",
                 "pipecat.audio.vad.silero:SileroVADAnalyzer", "pipecat_asterisk:AsteriskWebsocketTransport",
                 "pipecat.pipeline.worker:PipelineWorker", "pipecat.workers.runner:WorkerRunner",
                 "pipecat.pipeline.task:PipelineTask", "pipecat.pipeline.runner:PipelineRunner",
                 "pipecat.processors.audio.vad_processor:VADProcessor", "fastapi:FastAPI", "uvicorn:Server"):
        try:
            _transport_class(path)
            out.append(f"{path}: ok")
        except Exception as e:                           # noqa: BLE001
            out.append(f"{path}: {type(e).__name__}: {str(e)[:80]}")
    return out


# VOICE-B 17 Dec: speech-to-text and the voice run CPU-heavy inference on every turn; Pipecat should run it in a worker
# thread. The startup check reads the installed methods and says whether they do (a 'BLOCKS' line = choppy audio).
OFFLOAD_CHECKS = (("pipecat.services.whisper.stt:WhisperSTTService", ("run_stt", "_transcribe")),
                  ("pipecat.services.piper.tts:PiperTTSService", ("run_tts", "_synthesize")))


def offloads(src: str) -> bool:
    """Does this method's source hand its work to another thread / process (or an async network client)?"""
    return any(k in src for k in ("to_thread", "run_in_executor", "ThreadPoolExecutor", "asyncio.to_thread",
                                  "aiohttp", "websocket", "await self._client"))


def _offload_report() -> list[str]:
    import inspect
    out = []
    for path, methods in OFFLOAD_CHECKS:
        try:
            cls = _transport_class(path)
        except (ImportError, AttributeError, ValueError) as e:
            out.append(f"offload {path}: not importable ({type(e).__name__})")
            continue
        srcs = []
        for m in methods:
            fn = getattr(cls, m, None)
            if fn is None:
                continue
            try:
                srcs.append(inspect.getsource(fn))
            except (OSError, TypeError):
                pass
        if not srcs:
            out.append(f"offload {path}: no {'/'.join(methods)} to read")
        else:
            out.append(f"offload {path}: {'ok (worker thread)' if any(offloads(x) for x in srcs) else 'BLOCKS the loop'}")
    return out


def selftest() -> list[str]:
    """Read-only: no network, no call, no secrets - the installed voice package versions and the importable transport
    / service class names. Logged on every startup (so a crash loop shows it via the diag logs) and printed by
    `python -m leadbot.voice.agent --selftest`."""
    lines = ["versions: " + ", ".join(_pkg_versions())] + _transport_report() + _import_checks() + _offload_report()
    for ln in lines:
        log.info("selftest | %s", ln)
    return lines


def _configure_logging() -> None:
    """Our own logs at INFO (type names only, never a transcript or key). Pipecat uses loguru and faster-whisper /
    http clients are chatty: pin them to WARNING so caller transcripts, audio and API keys never reach the container
    log (which the read-only diag channel can show)."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("httpx", "httpcore", "urllib3", "websockets", "faster_whisper", "pipecat", "asyncio", "numba"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    try:                                                 # Pipecat logs frames (incl. transcripts) through loguru
        import sys

        from loguru import logger as _loguru
        _loguru.remove()
        _loguru.add(sys.stderr, level="WARNING")
    except Exception:                                    # noqa: BLE001 - loguru absent / already configured
        pass


def main(argv: list[str] | None = None) -> int:          # pragma: no cover - needs Pipecat + Asterisk
    import sys
    args = sys.argv[1:] if argv is None else argv
    _configure_logging()
    if "--selftest" in args:
        selftest()
        return 0
    try:
        return _run()
    except Exception:                                    # noqa: BLE001 - a startup crash: log it so the diag logs show
        log.exception("voice-agent failed to start")     # the real cause (import / class name), then exit 1 to restart
        return 1


def _run() -> int:
    import asyncio

    from ..context import build_context
    from .calls import cfg as voice_cfg, ensure
    selftest()                                           # every startup: the installed names go to the log
    ctx = build_context()
    ensure(ctx.db)
    c = voice_cfg(ctx)
    prewarm_voice(c, ctx)                                # HUMAN-B: Grace checked / added before the first call
    _tpath, Transport = resolve_transport(str(c.get("agent_transport") or "").strip() or None)

    Worker, Runner, Params = pipeline_runtime()

    async def on_call(transport, params: dict):
        from pipecat.frames.frames import EndFrame, TTSSpeakFrame
        loop = asyncio.get_running_loop()
        try:                                             # VOICE-B: database reads off the loop
            bridge = await asyncio.to_thread(TurnBridge, ctx, params.get("token"), params.get("amd"),
                                             amd_why=params.get("amd_why"))
        except LookupError:
            log.warning("audio arrived with no call being dialled: hung up")
            return

        def on_lane(fn, *a):                             # the call's own thread, in order
            return loop.run_in_executor(bridge.lane, fn, *a)
        bridge.defer = lambda fn: on_lane(fn)            # a barge-in's transcript note, queued (not awaited)
        on_lane(bridge.session.add_metrics, {"amd": params.get("amd"), "amd_why": params.get("amd_why"),   # VOICE-A
                                             "voicemail_left": bridge.machine or None})
        services = await build_services(c, ctx)          # model loading off the loop
        task = Worker(build_pipeline(transport, bridge, c, services), params=task_params(c, Params))
        from .naturalness import tts_choice
        on_lane(bridge.session.add_metrics, {"tts": tts_choice(c)["provider"],     # which voice (never the key)
                                             **voice_metrics(services)})         # HUMAN-B: model, tags
        ready = asyncio.Event()
        bridge.on_media = ready.set
        on_event = getattr(transport, "event_handler", None)
        if callable(on_event):                           # the caller hung up: end the pipeline (not idle 5 minutes)
            @on_event("on_client_disconnected")
            async def _gone(*_a):
                await task.cancel()
        runner = make_runner(Runner)
        run = asyncio.create_task(run_worker(runner, task))

        async def opening():
            try:                                         # Asterisk sends MEDIA_START first; speak once it arrived
                await asyncio.wait_for(ready.wait(), timeout=MEDIA_WAIT_S)
            except asyncio.TimeoutError:
                log.warning("no MEDIA_START from Asterisk within %ss: speaking anyway", MEDIA_WAIT_S)
            first, end = await on_lane(bridge.first_words)           # writes the transcript: off the loop
            await task.queue_frames([TTSSpeakFrame(first)] + ([EndFrame()] if end else []))
        open_task = asyncio.create_task(opening())

        async def ticker():                              # 5-minute cap; 'Goodbye.' after 15 s of silence post-close;
            n = 0                                        # 'Mm.' while the caller talks a while (every 0.5 s)
            while not bridge.session.done:
                await asyncio.sleep(0.5)
                bc = bridge.backchannel_due()
                if bc:
                    await task.queue_frames([TTSSpeakFrame(bc)])
                n += 1
                if n % 2:
                    continue
                got = await on_lane(bridge.tick)             # may write the goodbye / outcome: off the loop
                if got:
                    text, stop = got
                    await task.queue_frames(([TTSSpeakFrame(text)] if text else []) + ([EndFrame()] if stop else []))
        tick_task = asyncio.create_task(ticker())
        try:
            await run
        finally:
            tick_task.cancel()
            open_task.cancel()
            try:                                         # outcome + metrics: off the loop, after every queued write
                await on_lane(bridge.closed)
            except Exception as e:                       # noqa: BLE001 - never stops the agent
                log.warning("closing the call: %s", type(e).__name__)
            finally:
                bridge.close_lane()                      # queued work still finishes (no cancel)

    async def dialler():
        while True:
            try:
                # TC1c 17 Dec: the database and Asterisk calls block; run off the event loop, so Asterisk's
                # WebSocket handshake to this agent (and a live call's audio) never waits behind them. Ray's
                # 12:54 / 12:56 test calls were answered but the handshake timed out ('Resource temporarily
                # unavailable') and Asterisk hung up.
                await asyncio.to_thread(dialler_round, ctx)
            except Exception as e:                       # noqa: BLE001 - never stops the agent
                log.warning("dialler: %s", type(e).__name__)
            await asyncio.sleep(3)                       # TC1: often enough to see 'Ringing' (was 10 s)

    serve_kw = {}
    try:                                                 # an older server-style transport may take the VAD itself
        import inspect
        if callable(getattr(Transport, "serve", None)) and \
                "vad_analyzer" in inspect.signature(Transport.serve).parameters:
            serve_kw["vad_analyzer"] = vad_analyzer(c)
    except (TypeError, ValueError, ImportError):
        pass

    async def both():
        await asyncio.gather(dialler(), ari_events(), serve_asterisk(Transport, on_call, "127.0.0.1",
                                                                     int(c.get("agent_port") or 18765), **serve_kw))
    asyncio.run(both())
    return 0


if __name__ == "__main__":                               # pragma: no cover
    raise SystemExit(main())
