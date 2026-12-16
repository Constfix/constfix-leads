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


class TurnBridge:
    """Text in (what speech-to-text heard), text out (what to speak) with the call's rules - and what makes the call
    sound natural (naturalness.py): replies streamed sentence by sentence, barge-in (the caller talks over Sarah:
    her speech is cut and the rest of that reply dropped), an occasional filler, backchannels ('Mm.') while the
    caller talks for a while, and per-turn latency (caller stopped -> first audio)."""

    def __init__(self, ctx, token: str | None, amd: str | None = None, llm=None, clock=time.monotonic, rng=None,
                 cfg: dict | None = None):
        from .calls import cfg as voice_cfg
        from .naturalness import Backchannel, FillerPolicy, Latency, settings
        call = find_call(ctx, token)
        if call is None:
            raise LookupError("no call is being dialled")
        self.session = CallSession(ctx, call["id"], llm=llm, clock=clock)
        self.machine = str(amd or "").upper() == "MACHINE"
        self.clock = clock
        self.heard_at: float | None = None
        self.gaps: list[float] = []
        self.nat = settings(cfg if cfg is not None else voice_cfg(ctx))
        self.fillers = FillerPolicy(float(self.nat["fillers"]), rng)
        self.backchannel = Backchannel(clock, rng=rng, on=bool(self.nat["backchannels"]))
        self.latency = Latency(clock)
        self.speaking = False                            # Sarah's audio is playing
        self.cut = False                                 # barge-in during the current reply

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
            self.cut = True
            self.speaking = False
            self.session.interrupted()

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
    return n


# ---------------------------------------------------------------- Pipecat wiring (voice-agent container only)
def build_pipeline(transport, bridge: TurnBridge, cfg: dict):
    """Pipecat: transport audio -> faster-whisper (limits voice.stt_model, beam 1) -> Bridge -> Piper (limits
    voice.tts_voice) -> audio out. The Bridge speaks each checked sentence as soon as it exists (TTSSpeakFrame per
    sentence: Piper starts on the first while Claude writes the next). Barge-in: the task runs with interruptions on
    and the transport's VAD starts within vad_start_s (pipeline_settings). Check class names against the installed
    Pipecat on the first test call."""
    import asyncio

    from pipecat.frames.frames import (BotStartedSpeakingFrame, BotStoppedSpeakingFrame, EndFrame,
                                       TranscriptionFrame, TTSSpeakFrame, UserStartedSpeakingFrame,
                                       UserStoppedSpeakingFrame)
    from pipecat.pipeline.pipeline import Pipeline
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
    from pipecat.services.whisper.stt import WhisperSTTService

    from .naturalness import pipeline_settings
    ps = pipeline_settings(cfg)

    class Bridge(FrameProcessor):
        async def process_frame(self, frame, direction: FrameDirection):
            await super().process_frame(frame, direction)
            if isinstance(frame, UserStartedSpeakingFrame):
                bridge.caller_started()
            elif isinstance(frame, UserStoppedSpeakingFrame):
                bridge.caller_stopped()
            elif isinstance(frame, BotStartedSpeakingFrame):
                bridge.audio_started()
            elif isinstance(frame, BotStoppedSpeakingFrame):
                bridge.audio_stopped()
            if isinstance(frame, TranscriptionFrame):
                loop, q = asyncio.get_running_loop(), asyncio.Queue()

                def produce():                           # the model streams in a thread; sentences come back here
                    try:
                        for item in bridge.heard_stream(frame.text):
                            loop.call_soon_threadsafe(q.put_nowait, item)
                    finally:
                        loop.call_soon_threadsafe(q.put_nowait, None)
                fut = loop.run_in_executor(None, produce)
                while (item := await q.get()) is not None:
                    chunk, end = item
                    if chunk:
                        await self.push_frame(TTSSpeakFrame(chunk))
                    if end:
                        await self.push_frame(EndFrame())
                await fut
                return
            await self.push_frame(frame, direction)

    stt = WhisperSTTService(model=ps["stt_model"], device="cpu", compute_type="int8", beam_size=ps["stt_beam_size"])
    return Pipeline([transport.input(), stt, Bridge(), tts_service(cfg), transport.output()])


def tts_service(cfg: dict):
    """The voice: a hosted natural British voice when Ray saved its key (naturalness.tts_choice), else Piper."""
    import os

    from .naturalness import settings, tts_choice
    ch = tts_choice(cfg)
    key = os.environ.get(ch["key_env"] or "", "")
    if ch["provider"] == "cartesia":
        from pipecat.services.cartesia.tts import CartesiaTTSService
        return CartesiaTTSService(api_key=key, voice_id=ch["voice"])
    if ch["provider"] == "elevenlabs":
        from pipecat.services.elevenlabs.tts import ElevenLabsTTSService
        return ElevenLabsTTSService(api_key=key, voice_id=ch["voice"], model=settings(cfg)["elevenlabs_model"])
    if ch["provider"] == "deepgram":
        from pipecat.services.deepgram.tts import DeepgramTTSService
        return DeepgramTTSService(api_key=key, voice=ch["voice"])
    from pipecat.services.piper.tts import PiperTTSService
    return PiperTTSService(voice_id=ch["voice"])


def task_params(cfg: dict):
    """PipelineParams with barge-in on (the caller can interrupt Sarah)."""
    from pipecat.pipeline.task import PipelineParams

    from .naturalness import pipeline_settings
    return PipelineParams(allow_interruptions=pipeline_settings(cfg)["allow_interruptions"])


def vad_analyzer(cfg: dict):
    """Silero VAD for the transport: notices the caller within vad_start_s (barge-in) and ends their turn after
    vad_stop_s of silence (a quicker reply)."""
    from pipecat.audio.vad.silero import SileroVADAnalyzer
    from pipecat.audio.vad.vad_analyzer import VADParams

    from .naturalness import pipeline_settings
    ps = pipeline_settings(cfg)
    return SileroVADAnalyzer(params=VADParams(start_secs=ps["vad_start_s"], stop_secs=ps["vad_stop_s"]))


def _transport_class(path: str):
    mod, _, cls = path.partition(":")
    return getattr(importlib.import_module(mod), cls)


def main() -> int:                                       # pragma: no cover - needs Pipecat + Asterisk
    import asyncio

    logging.basicConfig(level=logging.INFO)
    from ..context import build_context
    from .calls import cfg as voice_cfg, ensure
    ctx = build_context()
    ensure(ctx.db)
    c = voice_cfg(ctx)
    Transport = _transport_class(str(c.get("agent_transport") or "pipecat_asterisk:AsteriskWebSocketServerTransport"))

    async def on_call(transport, params: dict):
        from pipecat.frames.frames import EndFrame, TTSSpeakFrame
        from pipecat.pipeline.runner import PipelineRunner
        from pipecat.pipeline.task import PipelineTask
        try:
            bridge = TurnBridge(ctx, params.get("token"), params.get("amd"))
        except LookupError:
            log.warning("audio arrived with no call being dialled: hung up")
            return
        task = PipelineTask(build_pipeline(transport, bridge, c), params=task_params(c))
        from .naturalness import tts_choice
        bridge.session.add_metrics({"tts": tts_choice(c)["provider"]})     # which voice (never the key)
        first, end = bridge.first_words()
        await task.queue_frames([TTSSpeakFrame(first)] + ([EndFrame()] if end else []))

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
                got = bridge.tick()
                if got:
                    text, stop = got
                    await task.queue_frames(([TTSSpeakFrame(text)] if text else []) + ([EndFrame()] if stop else []))
        tick_task = asyncio.create_task(ticker())
        try:
            await PipelineRunner().run(task)
        finally:
            tick_task.cancel()
            bridge.closed()

    async def dialler():
        while True:
            try:
                heartbeat(ctx)
                dial_queued(ctx)
            except Exception as e:                       # noqa: BLE001 - never stops the agent
                log.warning("dialler: %s", type(e).__name__)
            await asyncio.sleep(10)

    serve_kw = {}
    try:                                                 # the VAD (barge-in timing), if the transport takes one
        import inspect
        if "vad_analyzer" in inspect.signature(Transport.serve).parameters:
            serve_kw["vad_analyzer"] = vad_analyzer(c)
    except (TypeError, ValueError, ImportError):
        pass

    async def both():
        await asyncio.gather(dialler(), Transport.serve(on_call, host="127.0.0.1", **serve_kw,
                                                        port=int(c.get("agent_port") or 18765)))
    asyncio.run(both())
    return 0


if __name__ == "__main__":                               # pragma: no cover
    raise SystemExit(main())
