"""SIP PRIMARY transport, the speech side (B4, 16 Dec; research R1 round 12): runs in the 'voice-agent' container
(docker-compose profile 'voice', OFF by default; image deploy/voice/Dockerfile.agent, CPU-capped).

  Ray's provider <-SIP-> Asterisk (registers like a desk phone; context 'constfix-ai': answering-machine detection,
  then the audio over Asterisk's WebSocket channel to this agent, with CALL_TOKEN and AMD status)
  -> Pipecat: Silero VAD -> faster-whisper (small.en, int8, CPU) speech-to-text -> TurnBridge (HERE: session.py's
  rules - opt-out first, Claude Haiku, the script filter) -> Piper text-to-speech (en_GB voice) -> audio back.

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
    """Text in (what speech-to-text heard), text out (what to speak), with the call's rules and the turn gap."""

    def __init__(self, ctx, token: str | None, amd: str | None = None, llm=None, clock=time.monotonic):
        call = find_call(ctx, token)
        if call is None:
            raise LookupError("no call is being dialled")
        self.session = CallSession(ctx, call["id"], llm=llm, clock=clock)
        self.machine = str(amd or "").upper() == "MACHINE"
        self.clock = clock
        self.heard_at: float | None = None
        self.gaps: list[float] = []

    def first_words(self) -> tuple[str, bool]:
        """What to say when the line connects: the voicemail (then hang up) or the opening."""
        if self.machine:
            return self.session.voicemail(), True
        return self.session.opening(), False

    def caller_stopped(self) -> None:
        """The voice-activity detector says the caller finished speaking (the gap is measured from here)."""
        self.heard_at = self.clock()

    def tick(self) -> tuple[str, bool] | None:
        """Once a second: the 5-minute cap and 'Goodbye.' after 15 s of silence following the close (session.tick)."""
        return self.session.tick()

    def heard(self, text: str) -> tuple[str, bool]:
        reply, end = self.session.hear(text)
        if self.heard_at is not None:
            self.gaps.append(self.clock() - self.heard_at)
            self.heard_at = None
        return reply, end

    def closed(self) -> None:
        """The line closed: the call's outcome, and the turn gaps the caller heard (caller stopped -> our reply
        ready for speech; speech-to-text + model + filter) added to voice_calls.metrics."""
        import json
        self.session.hung_up()
        db = self.session.ctx.db
        r = db.one("SELECT metrics FROM voice_calls WHERE id=?", (self.session.call_id,))
        m = json.loads((r["metrics"] if r else None) or "{}")
        if self.gaps:
            m.update({"turn_gap_s": round(sum(self.gaps) / len(self.gaps), 2),
                      "turn_gap_max_s": round(max(self.gaps), 2)})
        db.execute("UPDATE voice_calls SET metrics=? WHERE id=?", (json.dumps(m), self.session.call_id))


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
    from pipecat.audio.vad.silero import SileroVADAnalyzer          # noqa: F401 - VAD lives on the transport
    from pipecat.frames.frames import (EndFrame, TranscriptionFrame, TTSSpeakFrame,
                                       UserStoppedSpeakingFrame)
    from pipecat.pipeline.pipeline import Pipeline
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
    from pipecat.services.piper.tts import PiperTTSService
    from pipecat.services.whisper.stt import WhisperSTTService

    class Bridge(FrameProcessor):
        async def process_frame(self, frame, direction: FrameDirection):
            await super().process_frame(frame, direction)
            if isinstance(frame, UserStoppedSpeakingFrame):
                bridge.caller_stopped()
            if isinstance(frame, TranscriptionFrame):
                reply, end = bridge.heard(frame.text)
                if reply:
                    await self.push_frame(TTSSpeakFrame(reply))
                if end:
                    await self.push_frame(EndFrame())
                return
            await self.push_frame(frame, direction)

    stt = WhisperSTTService(model=cfg.get("stt_model", "small.en"), device="cpu", compute_type="int8")
    tts = PiperTTSService(voice_id=cfg.get("tts_voice", "en_GB-southern_english_female-low"))
    return Pipeline([transport.input(), stt, Bridge(), tts, transport.output()])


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
        task = PipelineTask(build_pipeline(transport, bridge, c))
        first, end = bridge.first_words()
        await task.queue_frames([TTSSpeakFrame(first)] + ([EndFrame()] if end else []))

        async def ticker():                              # 5-minute cap; 'Goodbye.' after 15 s of silence post-close
            while not bridge.session.done:
                await asyncio.sleep(1.0)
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

    async def both():
        await asyncio.gather(dialler(), Transport.serve(on_call, host="127.0.0.1",
                                                        port=int(c.get("agent_port") or 18765)))
    asyncio.run(both())
    return 0


if __name__ == "__main__":                               # pragma: no cover
    raise SystemExit(main())
