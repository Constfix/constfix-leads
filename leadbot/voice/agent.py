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
        # HUMAN-D 17 Dec: how human the call sounded, measured (numbers only, never audio or words) -> metrics
        self.q = {"t0": self.session.t_start, "media_at": None, "first_audio_at": None, "segments": 0, "barge_ins": 0,
                  "stt_empty": 0, "transcripts": 0, "caller_talk": 0.0, "sarah_talk": 0.0, "reply_gaps": []}
        self._caller_from: float | None = None
        self._sarah_from: float | None = None
        self._gap_from: float | None = None              # when the caller stopped, for the reply now being spoken
        # HUMAN-D3 17 Dec: a copy of Sarah's own TTS audio ([rate, bytes] per TTS run), measured after the call
        self.tts_segments: list = []
        self._tts_bytes = 0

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
            q = getattr(self, "q", None)                 # a bare bridge (tests) has no quality numbers
            if q is not None:
                q["media_at"] = self.clock()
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
        self.q["segments"] += 1
        self._caller_from = self.clock()
        if self.speaking:
            self.q["barge_ins"] += 1
            if self._sarah_from is not None:             # her audio is cut here
                self.q["sarah_talk"] += max(0.0, self._caller_from - self._sarah_from)
                self._sarah_from = None
            self.cut = True                              # at once: the reply being written stops at its next chunk
            self.speaking = False
            (self.defer or (lambda fn: fn()))(self.session.interrupted)    # the transcript note: off the loop

    def caller_stopped(self) -> None:
        """The voice-activity detector says the caller finished speaking (the gap is measured from here)."""
        self.heard_at = self.clock()
        if self._caller_from is not None:
            self.q["caller_talk"] += max(0.0, self.heard_at - self._caller_from)
            self._caller_from = None
        self.backchannel.caller_stopped()
        self.latency.stopped()

    def audio_started(self) -> None:
        now = self.clock()
        if self.q["first_audio_at"] is None:
            self.q["first_audio_at"] = now
        if self._gap_from is not None:                   # caller stopped -> Sarah's first audio of the reply
            self.q["reply_gaps"].append(round(now - self._gap_from, 2))
            self._gap_from = None
        self._sarah_from = now
        self.speaking = True
        self.latency.first_audio()

    def tts_sentence(self) -> None:
        """A new TTS run (one sentence) starts: its audio is kept apart (pitch per sentence, after the call)."""
        segs = getattr(self, "tts_segments", None)
        if segs is not None and (not segs or segs[-1][1]):
            segs.append([0, bytearray()])

    def tts_audio_in(self, audio: bytes, rate: int) -> None:
        """Sarah's TTS audio as it goes out: copied only (no work on the live loop), up to MAX_AUDIO_S."""
        segs = getattr(self, "tts_segments", None)
        if segs is None or not audio:
            return
        from .liveliness import MAX_AUDIO_S
        rate = int(rate or 16000)
        if self._tts_bytes + len(audio) > MAX_AUDIO_S * rate * 2:
            return
        if not segs or (segs[-1][0] and segs[-1][0] != rate):
            segs.append([rate, bytearray()])
        segs[-1][0] = rate
        segs[-1][1] += audio
        self._tts_bytes += len(audio)

    def audio_stopped(self) -> None:
        if self._sarah_from is not None:
            self.q["sarah_talk"] += max(0.0, self.clock() - self._sarah_from)
            self._sarah_from = None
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
        if not str(text or "").strip():
            self.q["stt_empty"] += 1                     # speech-to-text gave nothing back for what it heard
            return
        self.q["transcripts"] += 1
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
                    self._gap_from = self.heard_at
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
        extra.update(self.quality())
        self.session.add_metrics(extra)

    def quality(self) -> dict:
        """HUMAN-D 17 Dec: how the call sounded, in numbers (voice.quality --report): connection -> MEDIA_START,
        MEDIA_START -> Sarah's first audio, the caller's speech segments, each reply gap (caller stopped -> Sarah's
        first audio), barge-ins, empty speech-to-text results, talk time each side, the voice used, and what went
        wrong ('problems'). Never audio, never words."""
        now, q = self.clock(), self.q
        if self._sarah_from is not None:                 # still speaking at hang-up
            q["sarah_talk"] += max(0.0, now - self._sarah_from)
            self._sarah_from = None
        if self._caller_from is not None:
            q["caller_talk"] += max(0.0, now - self._caller_from)
            self._caller_from = None
        ms = lambda a, b: round((b - a) * 1000) if a is not None and b is not None else None   # noqa: E731
        out = {"connect_to_media_ms": ms(q["t0"], q["media_at"]),
               "media_to_first_audio_ms": ms(q["media_at"], q["first_audio_at"]),
               "caller_segments": q["segments"], "barge_ins": q["barge_ins"], "stt_empty": q["stt_empty"],
               "caller_talk_s": round(q["caller_talk"], 1), "sarah_talk_s": round(q["sarah_talk"], 1),
               "reply_gaps_s": q["reply_gaps"][:30] or None}
        try:
            from .naturalness import tts_choice
            ch = tts_choice(self.nat)
            out["tts_provider"] = ch["provider"]
            out["tts_model"] = str(self.nat.get(f"{ch['provider']}_model") or ch["provider"])
        except Exception:                                # noqa: BLE001 - a measurement never breaks a call
            pass
        try:                                             # HUMAN-D3: next to Erica's numbers (after the call, here)
            from .liveliness import benchmarks
            ai = [str(t.get("text") or "") for t in self.session.transcript if t.get("who") == "ai"]
            out.update(benchmarks(q["reply_gaps"], ai, q["sarah_talk"], getattr(self, "tts_segments", None)))
        except Exception:                                # noqa: BLE001 - a measurement never breaks a call
            pass
        self.tts_segments = []                           # the audio copy is dropped: never stored
        out["problems"] = quality_problems(out, machine=self.machine) or None
        return out



def quality_problems(m: dict, machine: bool = False) -> list[str]:
    """What made a call sound less than human, from its quality numbers (HUMAN-D)."""
    p = []
    c2m, m2a = m.get("connect_to_media_ms"), m.get("media_to_first_audio_ms")
    if c2m is None:
        p.append("no MEDIA_START from Asterisk (audio never started)")
    elif c2m > 3000:
        p.append(f"audio took {c2m / 1000:.1f} s to start after the line connected")
    if c2m is not None and m2a is None and not machine:
        p.append("Sarah never spoke (no audio out after the line opened)")
    elif m2a is not None and m2a > 1500:
        p.append(f"{m2a / 1000:.1f} s of silence before Sarah's first word")
    gaps = [g for g in (m.get("reply_gaps_s") or []) if isinstance(g, (int, float))]
    slow = [g for g in gaps if g > 3.0]                  # HUMAN-D3: Erica never leaves more than ~3 s
    if slow:
        p.append(f"{len(slow)} repl{'y' if len(slow) == 1 else 'ies'} after more than 3 s of silence (worst "
                 f"{max(slow):.1f} s; Erica stays under ~3 s)")
    med = m.get("reply_gap_median_s")
    if isinstance(med, (int, float)) and med > 2.5:
        p.append(f"replies are slow: median {med:.1f} s (Erica ~2 s)")
    pst = m.get("pitch_st_median")
    if isinstance(pst, (int, float)) and pst < 4.0:
        p.append(f"flat voice: pitch moves {pst:.1f} semitones within a sentence (Erica 5-8; under 4 sounds flat)")
    if (m.get("caller_segments") or 0) and not gaps and not machine:
        p.append("the caller spoke but Sarah never answered")
    if (m.get("stt_empty") or 0) >= 2:
        p.append(f"speech-to-text came back empty {m['stt_empty']} times")
    if (m.get("barge_ins") or 0) >= 3:
        p.append(f"the caller talked over Sarah {m['barge_ins']} times")
    if m.get("tts_provider") == "piper":
        p.append("local Piper voice (robotic): no hosted voice key saved")
    return p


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

    tts_started = getattr(F, "TTSStartedFrame", None)
    tts_audio = getattr(F, "TTSAudioRawFrame", None)

    class Tap(FrameProcessor):
        """HUMAN-D3: keeps a copy of Sarah's own TTS audio (bytes appended, nothing measured here: after the call)."""
        async def process_frame(self, frame, direction: FrameDirection):
            await super().process_frame(frame, direction)
            if tts_started and isinstance(frame, tts_started):
                bridge.tts_sentence()
            elif tts_audio and isinstance(frame, tts_audio):
                bridge.tts_audio_in(getattr(frame, "audio", b""), getattr(frame, "sample_rate", 0))
            await self.push_frame(frame, direction)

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
                while (item := await q.get()) is not None:
                    chunk, end = item
                    if chunk:
                        await self.push_frame(TTSSpeakFrame(chunk))
                    if end:
                        await self.push_frame(EndFrame())
                await fut
                return
            await self.push_frame(frame, direction)

    stt = (services or {}).get("stt") or make_stt(ps)
    tts = (services or {}).get("tts") or tts_service(cfg)
    vad = vad_stage(cfg)
    return Pipeline([transport.input(), *([vad] if vad is not None else []), stt, Bridge(), tts, Tap(),
                     transport.output()])


def make_stt(ps: dict):
    from pipecat.services.whisper.stt import WhisperSTTService
    return WhisperSTTService(model=ps["stt_model"], device="cpu", compute_type="int8", beam_size=ps["stt_beam_size"])


async def build_services(cfg: dict) -> dict:
    """VOICE-B 17 Dec: speech-to-text (faster-whisper) and the Piper voice load their models when built - seconds of
    CPU per call. Built in a worker thread so the event loop (Asterisk's handshake, the audio) never waits; a
    service that insists on being built on the loop thread is built there instead."""
    import asyncio

    from .naturalness import pipeline_settings
    ps = pipeline_settings(cfg)
    out = {}
    for name, make in (("stt", lambda: make_stt(ps)), ("tts", lambda: tts_service(cfg))):
        try:
            out[name] = await asyncio.to_thread(make)
        except RuntimeError as e:                        # e.g. 'no current event loop in thread'
            log.warning("built %s on the loop (%s)", name, type(e).__name__)
            out[name] = make()
    return out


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


# Asterisk's Dial(WebSocket/constfix-agent/c(slin16)...) sends 16 kHz signed-linear audio (extensions.conf): the
# pipeline runs at that rate in and out, so nothing is resampled twice
AUDIO_RATE = 16000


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
        services = await build_services(c)               # model loading off the loop
        task = Worker(build_pipeline(transport, bridge, c, services), params=task_params(c, Params))
        from .naturalness import tts_choice
        on_lane(bridge.session.add_metrics, {"tts": tts_choice(c)["provider"]})   # which voice (never the key)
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
