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
import re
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
# HUMAN-A 17 Dec (Ofcom): if AMD() is ever run again, only a clear machine counts - one unbroken sound over
# AMD's maximum word length (a tone / fax / music). A long greeting or many words is how receptionists answer
# business lines: NOTSURE, LONGGREETING, MAXWORDS, TOOLONG and silence are a person, and Sarah speaks.
MACHINE_CAUSES = ("MAXWORDLENGTH",)


def is_machine(amd: str | None, why: str | None = None, test: bool = False) -> bool:
    """Leave a voicemail and hang up? Only AMD's clear machine (MACHINE_CAUSES) on a real call; anything uncertain
    (no cause, NOTSURE, a long greeting, many words, silence) is a person and hears Sarah (HUMAN-A 17 Dec, Ofcom)."""
    if test or str(amd or "").upper() != "MACHINE":
        return False
    return str(why or "").upper().split("-")[0] in MACHINE_CAUSES


# HUMAN-A 17 Dec (Ray's benchmark, a demo agent that answers ~0.9-1 s after the caller stops and covers longer
# thinking with 'Got it. Um,' - SARAH-ACKS 7/: never 'Got it' now): if Sarah's real reply is not ready ACK_AT_S after the caller's last sound, a short
# pre-recorded acknowledgement in her own voice plays at once; if still nothing by HOLD_AT_S, one holding line. Never
# over the opening, the AI disclosure, an opt-out, a greeting, or while the caller talks (barge-in wins).
ACK_PHRASES = ("Mm, okay.", "Right.", "Okay.", "Sure.")
# SARAH-ACKS 7/ (Ray's test call #23 T28: "Why did you say 'Got it'?"; real calls: under 0.3% of reactions): 'Got it.'
# is no clip any more; 'Okay.' (the commonest real reaction) takes its place. A clip is made once in Grace's voice and
# kept on disk; a NEW one costs ElevenLabs characters ('[warmly] Okay.': 14), so it is made only once limits
# voice.ack_okay_clip is true (the lead: set it after UK midnight) - until then it is used only if already on disk,
# and the agent plays the other three. Nothing else is remade.
NEW_CLIPS = {"Okay.": "ack_okay_clip"}
HOLD_PHRASE = "Bear with me one sec."
ACK_AT_S = 1.2                                           # caller's last sound -> acknowledgement (if nothing ready);
                                                         # STT-LATENCY: limits voice.ack_at_s (was 0.85: too often)
HOLD_AT_S = 3.0                                          # ... -> the holding line, once per turn
ACK_SLOW_AT_S = 0.8                                      # SARAH-TIMING: ... sooner while a slow model thinks
SLOW_TTFT_MS = 1200                                      # ... 'slow': its first words this long after the request
# OPENING-FIX 17 Dec (Ray 14:44): the caller silent this long after Sarah finished -> 'Hello? You still there?'
STILL_THERE_S = 6.0                                      # limits voice.still_there_s
STILL_THERE_MAX = 2                                      # a call; silence after the last one -> close + goodbye
MEDIA_GRACE_S = 3.0                                      # never in the first seconds after MEDIA_START
# OPENING-FIX 17 Dec (call #7: Sarah spoke 0.19 s after pick-up, over Ray's 'Hello'): after the answer she waits for
# the callee's first words to finish (VAD stop), or OPEN_WAIT_S if they say nothing (limits voice.open_wait_s; Ofcom:
# a live voice within ~2 s), never longer than OPEN_MAX_S (a long greeting / a noisy line)
OPEN_WAIT_S = 1.7                                        # TIMING 17 Dec (call 9: she opened 1.6 s in, nobody had
OPEN_WAIT_MAX_S = 1.75                                   # spoken): as long a chance for their 'Hello?' as Ofcom allows
OPEN_MAX_S = 6.0                                         # - the voice reaches the ear ~0.2 s after it is queued
# SARAH-INTERRUPT 18 Dec (Ray's test calls #20 at 20:42 and #23 at 01:22 UTC; robot #295 'silent': first audio 2.07 s
# after pick-up): a callee who says nothing at pick-up is usually waiting for the caller and says 'Hello?' after ~2 s
# of silence - Ray at ~1.8-2.0 s, exactly when she opened (open_wait_s 1.7 + the voice), so her opening was cut and
# said again. Real calls (lead / SARAH-TEACH): the person who answers speaks first in 79% of calls, early; one who
# hasn't by ~1 s is waiting. With limits voice.open_early on, the silence wait is OPEN_EARLY_S (voice.open_early_s):
# she is heard ~1.4 s after pick-up, before their 'Hello?'. A voice starting on the line still holds her (ONSET_HOLD_S,
# up to OPEN_ONSET_MAX_S) and an opening they talk over before hearing it is still withdrawn and said after them.
OPEN_EARLY_S = 1.1
# TIMING: a voice starting on the line (Ear's level) holds the opening a moment, so she never opens over a 'Hello?'
# the VAD has not confirmed yet (it needs ~0.2 s of speech); a line that is merely noisy opens by OPEN_ONSET_MAX_S
ONSET_DBFS = -45.0                                       # a voice is at least this loud, and 12 dB over the line's floor
ONSET_HOLD_S = 0.3
OPEN_ONSET_MAX_S = 1.9
PRE_OPEN_GRACE_S = 2.5                                   # their pre-opening words arrive within this of it
# PLAYOUT 17 Dec (Ray's call 9: 'she keeps talking and dont even listen'): Pipecat's Bot(Started|Stopped)Speaking mark
# audio HANDED to the transport, not heard. Asterisk's chan_websocket queues up to ~1000 frames (~20 s) and plays them
# at real time; pipecat-asterisk sends as soon as that queue has room and v4 makes audio faster than real time - on
# call 9 Pipecat counted 1.4 s of Sarah talking for ~50 s of speech. The Playout stage (just before
# transport.output()) keeps the real clock: each audio frame's length is added from when Asterisk's queue runs dry.
LINE_DELAY_S = 0.15                                      # Asterisk -> the callee's ear (limits voice.line_delay_s)
ECHO_TAIL_S = 0.35                                       # her echo can come back this long after she's heard to stop
                                                         # (limits voice.echo_tail_s; PHANTOM's echo gate reads it)
END_WAIT_MAX_S = 25.0                                    # hang-up waits for her last words to play (never longer)
# TIMING: Playout keeps at most this much of her audio queued ahead at Asterisk (limits voice.play_lead_s; 20 = off):
# a barge-in then stops her within ~1 s even where FLUSH_MEDIA cannot be sent, and Pipecat's own 'bot stopped' comes
# about when she really stops. Big enough that a busy moment on the agent never leaves a gap in her voice.
PLAY_LEAD_S = 1.0
_ACKS: dict = {}                                         # phrase -> 16 kHz PCM (ack_clips, at agent start)


def _num(v, default: float, lo: float, hi: float) -> float:
    """A number from limits, kept within [lo, hi] (default when missing / not a number)."""
    try:
        return min(hi, max(lo, float(default if v in (None, "") else v)))
    except (TypeError, ValueError):
        return default
_REACTION = re.compile(r"(?i)^\s*(?:(?:got it|okay|ok|right|sure|mm+|mm-?hm|alright|all right)\b(?:,\s*okay\b)?[.,!]\s*)+")


_BACKCHANNEL_ONLY = re.compile(r"(?i)^\W*(?:(?:yeah|yep|yes|yeh|mm+|mm-?hm+|uh-?huh|right|okay|ok|sure|aha|ah|oh|"
                               r"i see|got it|cool|great|lovely|fine)\W*){1,3}$")


def strip_reaction(text: str) -> str:
    """After an acknowledgement played, the reply's own leading 'Got it.' / 'Okay.' / 'Right.' is dropped (no 'Got it.
    Got it.'). Only that opening reaction: the rest is said as written."""
    rest = _REACTION.sub("", text or "", count=1)
    return rest[:1].upper() + rest[1:] if rest else ""


# HUMAN-A 17 Dec (Ofcom: silent / abandoned calls; answering-machine detection must never hang up on a person): the
# dialplan no longer runs AMD() (it held the line silent up to ~2.5-5 s and called receptionists' long greetings
# machines). A machine is recognised from what it says - its greeting's words - and only then gets the voicemail.
VOICEMAIL_WORDS = re.compile(
    r"(?i)\b(?:leave (?:a|your|me a|us a) (?:brief |short )?message|after the (?:tone|beep)|at the (?:tone|beep)|"
    r"voice ?mail|mailbox|record your message|(?:can'?t|cannot|unable to) (?:take|answer|get to) (?:your|the|my) "
    r"(?:call|phone)|(?:the )?(?:person|number) you (?:are|have) (?:calling|called|dialled|dialed)|"
    r"please (?:leave|record))\b")
NOT_AVAILABLE = re.compile(r"(?i)\b(?:is|am|are|'?s|'?re|'?m) (?:currently |not |un)?(?:not )?available\b")
HUMAN_OFFER = re.compile(r"(?i)\b(?:can|could|shall) i (?:take|pass on|help)|who'?s calling|how can i help\b")

# HUMAN-A 17 Dec (hold / put through, SALES-RESEARCH 2.18): 'can you hold?' -> 'Yes, of course.' and silence; hold music
# and recorded queue messages are never answered; a new person who picks up hears Sarah's opening again (who she is,
# incl. the assistant line); after ~3 min on hold the call ends ('held_too_long').
HOLD_ASK = re.compile(
    r"(?i)\b(?:(?:can|could|would|will) you (?:just )?hold|hold (?:on|the line|please)|bear with me|"
    r"(?:one|just a|give me a) (?:moment|minute|min|sec|second)|"
    r"(?:i'?ll|let me|i will|i'?m going to|i'?m just going to) (?:just )?(?:put you through|transfer you|"
    r"connect you|pass you (?:over|through|on)|see if (?:he|she|they|someone)'?s? (?:is |are )?(?:free|in|around|"
    r"available))|putting you through|transferring you)\b")
HOLD_NOISE = re.compile(
    r"(?i)^\W*$|^\W*[\[(]?(?:music|instrumental|ringing|beep(?:ing)?|silence|hold music)[\])]?\W*$|\u266a|"
    r"your call is important|please (?:continue to )?hold|calls? (?:may|will|are) (?:be )?recorded|"
    r"you are (?:now )?(?:number|caller)|in the queue|(?:all )?(?:of )?our (?:agents|advisers|advisors|operators|"
    r"lines|team) are (?:currently )?(?:busy|helping)|thank you for (?:holding|waiting|your patience)")
NEW_PERSON = re.compile(r"(?i)\b(?:speaking|how (?:can|may) i help|this is \w+|hello|hiya|hi|good (?:morning|afternoon))\b")
HOLD_OK = "Yes, of course."
HOLD_MAX_S = 180


# HUMAN-A 17 Dec: how long the caller must keep talking over Sarah (after the VAD's own start delay) before she stops:
# ~0.55 s of speech in all, so a 'mm' / 'yeah' / cough no longer cuts her off, a real 'sorry, can I stop you' does.
BARGE_IN_S = 0.35
# BRAIN 17 Dec: her words that went out before a barge-in = audio seconds x this (Grace speaks ~2.6-3 words a second;
# the slow end, so the model never thinks they heard more than they did)
HEARD_WORDS_PER_S = 2.4
# BRAIN3 17 Dec (CALL-TEST): a backchannel ('Mm.') played this recently is the gap's filler - no 'Mm, okay.' clip too
BC_GAP_S = 6.0


def _farewell(text) -> bool:
    """ACK-GUARD: naturalness.farewell (a goodbye at the end of their words, or an opt-out)."""
    try:
        from .naturalness import farewell
        return farewell(text)
    except Exception:                                    # noqa: BLE001
        return False
# TIMING3 17 Dec (CALL-TEST bench 'waits': 'Yes, I look after the contractors here. Go on.' was split by the VAD into
# two segments 0.17 s apart; speech-to-text heard the whole sentence in the first and 'on.' in the second, and 'on.'
# got a reply of its own): a segment that starts within JOIN_S of the last one's end is the same sentence going on -
# its words, if all already heard at the end of the caller's last turn, are no new turn. And a reply never starts
# while the caller is talking again (held up to HOLD_FOR_CALLER_S; no wait at all when they're quiet).
JOIN_S = 0.8
HOLD_FOR_CALLER_S = 2.5
# TIMING4 17 Dec (live robot call #3, release 1818: Sarah talked 2.5 s over the caller after '... to be honest.' -
# they carried on 'Send your details ...'; LATENCY's mid-sentence-pause clips: Smart Turn says 'finished' after
# 290-650 ms, 5 runs in 10): the caller carrying on is one sentence. Starting again within CARRY_PENDING_S of their
# turn's end while her answer isn't out yet, or within CARRY_ON_S of her answer starting to play, she yields at once
# (even a quiet voice: CARRY_BARGE_S of speech, a lower bar than a barge-in), the answer is dropped, and the
# caller's words so far + the rest are answered as one turn.
CARRY_PENDING_S = 4.0
CARRY_ON_S = 1.0
CARRY_BARGE_S = 0.2
CARRY_RELEASE_S = 2.0
CARRY_NOWORDS_S = 0.9              # SARAH-TIMING: a carried-on sound with no words this long after it: her answer goes
# SARAH-INTERRUPT 18 Dec (robot calls #186-#316, the 'talked over' fail: 17 calls where she began while the caller
# was talking - 8 of them her close, 3 a reply begun mid-sentence - and she never gave way: #260 3.5 s, #264 1.6 s and
# the whole 8 s close after it): when her reply starts while the caller is already talking, the EchoGuard gives them
# the floor (made for her short 'Mm.'), so no barge-in can stop her, and TIMING4's carry-on is off once the close is
# decided. Now her reply or close, audible this long over a caller whose voice began before it and is still on, stops
# (limits voice.yield_over_caller: 'robot' | true | false); their words are answered as one turn with the first part.
OVER_YIELD_S = 0.3
# TIMING5 17 Dec (Ray's calls 13 / 14: 'Hello?' over the opening stopped her; their words never became a turn, so she
# waited for 'Hello? You still there?' 6.4 s later): an opening cut by the callee's voice is said again, short, as
# soon as their voice ends - from their words when they come (VOICE-A), else REOPEN_AFTER_S after their voice (no
# turn came of it), or REOPEN_STT_WAIT_S after a segment whose words never came. No 'still there?' in between.
REOPEN_AFTER_S = 0.8
REOPEN_STT_WAIT_S = 1.5            # her held answer goes on if the rest never comes back as words
# LEAD 18 Dec (Ray's test call #26): a barge-in that never became words - she picks her cut line up this long after
STALL_RESUME_S = 0.9               # the sound that stopped her (no segment formed: a click, a cough, a breath) ...
STALL_STT_WAIT_S = 1.2             # ... or after its segment ended when its words never came (Scribe: ~0.2-0.6 s)


DEAF_SEGMENTS = 3                # SARAH-HEARING: caller speech segments with no words at all -> the hearing is deaf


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
        vcfg = cfg if cfg is not None else voice_cfg(ctx)
        # Ray 17 Dec ~10:40: voicemail OFF (limits voice.leave_voicemail, default false). Off, a machine gets no
        # message and the call ends at once - so AMD's verdict alone never ends a call: Sarah speaks, and only the
        # machine's own words (voicemail_greeting) end it
        self.leave_voicemail = bool((vcfg or {}).get("leave_voicemail", False))
        self.voicemail_left = False
        self.machine = is_machine(amd, amd_why, test=bool(call["test"])) and self.leave_voicemail
        self.clock = clock
        self.heard_at: float | None = None
        self.gaps: list[float] = []
        self.nat = settings(vcfg)
        self.fillers = FillerPolicy(float(self.nat["fillers"]), rng)
        self.backchannel = Backchannel(clock, rng=rng, on=bool(self.nat["backchannels"]))
        self.latency = Latency(clock)
        self.speaking = False                            # Sarah's audio is playing
        self.vad_segments = 0                            # HUMAN-A: the caller's speech segments the VAD heard
        self.turn_detector = "vad"                       # SMART-TURN: 'smart' when Smart Turn ends the turns
        self.turn_end_hint = None                        # SMART-TURN: when the caller last made a sound (this turn)
        self.eot_ms: list = []                           # SMART-TURN: caller's last sound -> turn over, per turn
        self.turn_gate = None
        self.transcripts = 0                             # ... and how many came back as words (log + metrics)
        self.barge_at: float | None = None               # HUMAN-A: the caller began talking over Sarah at
        self.caller_talking = False                      # HUMAN-A: the VAD hears the caller right now
        self.test = bool(call["test"])
        self.amd = str(amd or "").upper() or None        # what AMD said, if the dialplan ran it (it no longer does)
        self.levels: list[float] = []                    # HUMAN-A: the caller's audio level per frame (dBFS)
        self.machine_by = "amd" if self.machine else None    # HUMAN-A: 'amd' | 'transcript' (its greeting's words)
        self.human_after_machine = 0                     # words like a person's after a machine decision (false?)
        self.spoke = False                               # any of Sarah's audio went out on this call
        self.on_hold: float | None = None                # HUMAN-A: put on hold at (clock)
        self.held_s = 0.0
        self.backchannels_heard = 0                      # 'mm-hm's over Sarah, not answered
        self._over_sarah = False                         # this speech began while Sarah talked (not a barge-in)
        self.turn: dict | None = None                    # this turn's timings (caller's last sound -> audio)
        self.turn_log: list[dict] = []
        self.last_ack: str | None = None
        self.ack_at = float(self.nat.get("ack_at_s") or ACK_AT_S)            # STT-LATENCY: rarer acknowledgements -
        self.ack_every = max(1, int(self.nat.get("ack_every") or 3))         # at most one turn in ack_every, never
        self.turns_since_ack = 99                                            # two turns running
        self.clips = _ACKS                               # the acknowledgement clips (empty: no acknowledgements)
        self.ack_rng = rng
        self.media_at: float | None = None               # HUMAN-A: MEDIA_START -> Sarah's first audio (target < 1 s)
        self.first_word_ms: int | None = None
        self.cut = False                                 # barge-in during the current reply
        self.reply_audio_from: float | None = None       # BRAIN: first audio of what she is saying now
        self.reply_heard_from: float | None = None       # TIMING2: ... as heard at the phone (the playout clock)
        # OPENING-FIX 17 Dec (Ray 14:44 'Silence for a few seconds? "Hello? You still there?"'): Sarah finished
        # speaking at (clock) and the caller has said nothing since; STILL_THERE at most STILL_THERE_MAX a call
        self.quiet_from: float | None = None
        self.still_there_count = 0
        self.opened_at: float | None = None              # OPENING-FIX: the opening was queued at (clock)
        self._open_t0: float | None = None
        self.pre_open = 0                                # the callee's utterances that ended before the opening
        self.pre_open_heard = 0                          # ... whose words arrived (not answered: the opening is)
        # TIMING 17 Dec: never above OPEN_WAIT_MAX_S - the opening is heard within Ofcom's 2 s of pick-up
        self.open_wait_s = _num((vcfg or {}).get("open_wait_s"), OPEN_WAIT_S, 0.5, OPEN_WAIT_MAX_S)
        # SARAH-INTERRUPT 18 Dec (Ray's calls #20 / #23): with limits voice.open_early on ('robot' = robot calls only),
        # a silent line gets the opening after open_early_s - before a waiting callee's own 'Hello?'
        try:
            early = bool(self.session._switch("open_early", "robot"))
        except Exception:                                # noqa: BLE001 - as before
            early = False
        if early:
            self.open_wait_s = min(self.open_wait_s, _num((vcfg or {}).get("open_early_s"), OPEN_EARLY_S, 0.8,
                                                          OPEN_WAIT_MAX_S))
        self.open_early = early
        try:
            self.still_there_s = max(3.0, float((vcfg or {}).get("still_there_s", STILL_THERE_S)))
        except (TypeError, ValueError):
            self.still_there_s = STILL_THERE_S
        # PLAYOUT: when the audio already sent to Asterisk finishes playing (clock; None before any), her real talk
        # time, and barge-ins that emptied Asterisk's queue (FLUSH_MEDIA) or could not
        self._bot_speaking = False                       # Pipecat's own flag (Bot(Started|Stopped)SpeakingFrame)
        self.play_end: float | None = None
        self.play_s = 0.0
        self.play_runs = 0                               # times audio started playing on a quiet line
        self.flushes = 0
        self.flush_unsent = 0
        self.end_wait_ms: int | None = None
        self.line_delay_s = _num((vcfg or {}).get("line_delay_s"), LINE_DELAY_S, 0.0, 0.6)
        self.echo_tail_s = _num((vcfg or {}).get("echo_tail_s"), ECHO_TAIL_S, 0.0, 1.5)
        self.play_lead_s = _num((vcfg or {}).get("play_lead_s"), PLAY_LEAD_S, 0.3, 20.0)
        # TIMING 17 Dec: the callee's line from real audio (Ear: every inbound frame's level), the opening's why /
        # when, and the call's timeline (numbers only) for voice_calls.metrics
        self.in_at: float | None = None                  # first inbound audio frame after MEDIA_START
        self.loud_at: float | None = None                # last inbound frame loud enough to be a voice starting
        self.first_loud_at: float | None = None
        self._in_levels: list = []                       # the first few seconds' levels: the line's own floor
        self.open_reason: str | None = None              # 'callee_spoke' | 'silence' | 'cap'
        self.callee_done_at: float | None = None         # their first words before the opening ended (VAD stop)
        self.opening_start: float | None = None          # the opening's first audio, as heard (clock)
        self.opening_end: float | None = None            # ... and its end
        self.talked_over_opening = 0                     # the callee began talking while the opening played
        self.turns_since_filler = 99                     # acknowledgement / holding line: never two turns running
        self._floor = -90.0
        self._opening_live = False
        self._bot_stop_seen = False                      # TIMING2: Pipecat's 'stopped' came; the phone's is pending
        self.seg_times: list = []                        # TIMING3: the caller's last VAD segments (start, end)
        self._seg_from: float | None = None
        self.last_heard_text: str | None = None
        self.split_dropped = 0                           # second pieces of a split sentence, already heard
        self.carry: dict | None = None                   # TIMING4: their sentence carrying on after a pause
        self.reopen: dict | None = None                  # TIMING5: the opening was cut by their voice
        self.reopens = 0
        self.stall: dict | None = None                   # LEAD #26: cut by a sound no words have come of (yet)
        self.stall_resumes = 0
        self.carry_ons = 0                               # ... times (her answer dropped, one turn answered)
        self.carry_yields = 0                            # ... of them while her answer was already playing
        self.held_for_caller_ms: list = []               # replies held because the caller was talking again
        self.over_yields = 0                             # SARAH-INTERRUPT: she began over them talking and gave way
        self._yield_on: bool | None = None               # ... limits voice.yield_over_caller (read once a call)
        self.tl = {"still_there_after_silence_ms": [], "still_there_after_play_end_ms": [],
                   "fillers_after_play_end_ms": [], "fillers_after_caller_ms": [], "bot_stop_early_ms": [],
                   "timer_start_vs_play_end_ms": [], "stopped_vs_play_end_ms": []}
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
        self.tts_marks: list = []                        # SARAH-VOICE: per TTS run, which reply it belongs to
        self.tts_labels: dict = {}                       # SARAH-VOICE: per TTS run, its delivery tag ('calm' ...)
        self.tts_words: dict = {}                        # SARAH-VOICE: per TTS run, the words the voice spoke
        self._tts_bytes = 0
        # PHANTOM 17 Dec (Ray's call 9): what was heard while Sarah's audio was playing at the phone (hearing.py)
        from collections import deque

        from . import hearing
        self.echo = hearing.echo_settings(vcfg)
        self.guard = None                                # hearing.EchoGuard (build_pipeline)
        self._seg = None                                 # the segment the VAD is hearing: over her? a barge-in?
        self._seg_numbers = None                         # its SegmentMeter numbers, until the VAD's 'stopped'
        self._barged_at: float | None = None             # a barge-in stopped her at (clock)
        self._said = deque(maxlen=16)                    # (clock, text): reply pieces, clips, backchannels
        self.hear_log: list = []                         # per segment: numbers + verdict (never words)
        self.echo_dropped = 0
        self.phantom_dropped = 0
        # HEARING-VOCAB 17 Dec (Ray's call 13: 'containers', 'You rang' x4, 'ReactiQ'): the words and firm names this
        # call is likely to hear - the speech-to-text is told them (keyterms / prompt), and fix_words maps the known
        # mishearings back (hearing.py; limits voice.stt_vocab)
        self.vocab_on = hearing.vocab_on(vcfg)
        try:
            row = self.session.row
            self.vocab = hearing.vocab_terms(vcfg, ctx, row["company"] if row is not None else None)
        except Exception as e:                           # noqa: BLE001 - the original four keyterms
            log.warning("hearing: vocabulary not built (%s)", type(e).__name__)
            self.vocab = list(hearing.KEYTERMS)
        self.vocab_fixed: list = []                      # terms a misheard word was mapped back to (metrics)
        # LATENCY 17 Dec: the speech-to-text's partial words this turn (Scribe sends them while the caller talks); at
        # the end of the turn the model starts on them at once (session.ahead) - its answer is used if the final
        # words ask the same (limits voice.model_ahead, default on)
        self.partial: str | None = None
        # BRAIN3 17 Dec (CALL-TEST): the partial words heard while they talk this turn (kept after the model starts), so
        # an 'Mm.' / 'Mm, okay.' never goes in front of 'not interested' / 'bye'; when her last backchannel played
        self.partial_seen: str | None = None
        self.last_bc_at: float | None = None
        self.last_clip_at: float | None = None           # ACK-GUARD: the last acknowledgement / holding clip
        self.ahead_on = str((vcfg or {}).get("model_ahead", True)).strip().lower() not in ("false", "off", "0", "no")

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

    # ---- PLAYOUT 17 Dec: when Sarah can really be heard (Asterisk plays its queue at real time)
    @property
    def speaking(self) -> bool:
        """Sarah can be heard now: Pipecat is still sending her audio, or audio already sent is still playing at the
        phone. Every turn-taking rule (barge-in, acknowledgements, 'still there?', backchannels) reads this."""
        return bool(getattr(self, "_bot_speaking", False)) or self.audible(tail=0.0)

    @speaking.setter
    def speaking(self, on: bool) -> None:
        self._bot_speaking = bool(on)

    def _now(self) -> float:
        return getattr(self, "clock", time.monotonic)()

    def heard_end(self) -> float | None:
        """When the callee hears the last of what was sent (clock), None before any audio."""
        pe = getattr(self, "play_end", None)
        return None if pe is None else pe + getattr(self, "line_delay_s", LINE_DELAY_S)

    def audible(self, now: float | None = None, tail: float | None = None) -> bool:
        """True while Sarah's audio is playing at the phone, plus `tail` (default voice.echo_tail_s: her echo can
        still come back down the line). For PHANTOM's echo gate; tail=0.0 = what the callee hears."""
        end = self.heard_end()
        if end is None:
            return False
        now = self._now() if now is None else now
        return now < end + (getattr(self, "echo_tail_s", ECHO_TAIL_S) if tail is None else tail)

    def until_played(self, now: float | None = None) -> float:
        """TIMING2: seconds until Asterisk has played everything sent so far (0: nothing playing)."""
        pe = getattr(self, "play_end", None)
        return 0.0 if pe is None else max(0.0, pe - (self._now() if now is None else now))

    def until_heard(self, now: float | None = None) -> float:
        """Seconds until the callee has heard everything sent so far (0: nothing playing)."""
        end = self.heard_end()
        if end is None:
            return 0.0
        return max(0.0, end - (self._now() if now is None else now))

    def pace_wait(self, now: float | None = None) -> float:
        """TIMING: seconds Playout holds the next audio frame so Asterisk never has more than play_lead_s of her
        queued (0: send now)."""
        pe = getattr(self, "play_end", None)
        if pe is None:
            return 0.0
        now = self._now() if now is None else now
        return max(0.0, pe - now - getattr(self, "play_lead_s", PLAY_LEAD_S))

    def audio_out(self, nbytes: int, rate: int, channels: int = 1, clip: bool = False,
                  pcm: bytes | None = None) -> None:
        """The Playout stage: an audio frame on its way to Asterisk (just before transport.output()). It plays once
        everything before it has played: play_end moves on by its length, from now if Asterisk's queue had run dry.
        Nothing before MEDIA_START counts (pipecat-asterisk drops that audio)."""
        if nbytes <= 0 or not getattr(self, "media_on", True):
            return
        secs = nbytes / float(2 * max(1, int(rate or AUDIO_RATE)) * max(1, int(channels or 1)))
        now = self._now()
        pe = getattr(self, "play_end", None)
        if pe is None or pe <= now:                      # a quiet line: this audio starts playing now
            pe = now
            self.play_runs = getattr(self, "play_runs", 0) + 1
        self.play_end = pe + secs
        model = getattr(self, "echo_model", None)
        if model is not None and pcm:                    # TIMING3: her own audio, as it will play (expected echo)
            try:
                model.add_ref(pe, pcm, int(rate or AUDIO_RATE))
            except Exception as e:                       # noqa: BLE001 - the level rules alone, as before
                log.debug("echo model: %s", type(e).__name__)
        self.play_s = getattr(self, "play_s", 0.0) + secs
        heard_from = pe + getattr(self, "line_delay_s", LINE_DELAY_S)     # TIMING: the callee hears it from here
        if not clip and getattr(self, "reply_heard_from", "x") is None:
            self.reply_heard_from = heard_from           # TIMING2: what she says now, first heard (not a clip)
        if getattr(self, "_opening_live", False):        # the opening, as heard (its start and end)
            if self.opening_start is None:
                self.opening_start = heard_from
            self.opening_end = self.heard_end()
        t = getattr(self, "turn", None)
        if t is not None and t.get("heard") and "first_at" not in t:
            t["first_at"] = heard_from                   # caller's last sound -> first audio heard (clip or reply)
        if not clip and getattr(self, "_gap_from", None) is not None:
            self.q["reply_gaps"].append(round(heard_from - self._gap_from, 2))   # caller stopped -> reply heard
            self._gap_from = None
            self.latency.first_audio()

    def flushed(self, sent: bool) -> None:
        """A barge-in. sent: Asterisk was told FLUSH_MEDIA (its queue is dropped, she stops at the phone now); not
        sent: Pipecat dropped only what it still held - what Asterisk has queued plays on (play_end is kept)."""
        if sent:
            self.flushes = getattr(self, "flushes", 0) + 1
            now = self._now()
            if getattr(self, "play_end", None) is not None and self.play_end > now:
                self.play_end = now
            model = getattr(self, "echo_model", None)
            if model is not None:                        # TIMING3: what was queued after now never played
                model.flushed(now)
        else:
            self.flush_unsent = getattr(self, "flush_unsent", 0) + 1

    def timeline_metrics(self) -> dict:
        """TIMING 17 Dec: proof on the next test call that every timer runs from the phone's real silence - the
        opening (opening_metrics), each 'still there?' (ms of true silence before it; ms after her audio ended),
        each acknowledgement / holding line (ms after her audio ended, after the caller's last sound), each silence
        timer's start against her playback end (0 = started exactly when the callee heard her stop), and how far
        ahead of the phone Pipecat's 'bot stopped' came (what the old timers used)."""
        out = dict(self.opening_metrics()) if hasattr(self, "opening_metrics") else {}
        for k, v in (getattr(self, "tl", None) or {}).items():
            if v:
                out[k] = v[:40]
        early = sorted((getattr(self, "tl", None) or {}).get("bot_stop_early_ms") or [])
        if early:
            out["bot_stop_early_ms_median"], out["bot_stop_early_ms_max"] = early[len(early) // 2], early[-1]
            out.pop("bot_stop_early_ms", None)
        return out

    def playout_metrics(self) -> dict:
        """Numbers only: her real talk time (audio sent, as played at the phone), how often audio started on a quiet
        line, barge-ins that emptied Asterisk's queue (or could not), and how long the hang-up waited for her words."""
        return {k: v for k, v in {"sarah_play_s": round(getattr(self, "play_s", 0.0), 1),
                                   "play_runs": getattr(self, "play_runs", 0) or None,
                                   "flushes": getattr(self, "flushes", 0) or None,
                                   "flush_unsent": getattr(self, "flush_unsent", 0) or None,
                                   "end_wait_ms": getattr(self, "end_wait_ms", None)}.items() if v is not None}

    def media_started(self) -> None:
        """VF3 17 Dec: Asterisk's MEDIA_START reached the pipeline. pipecat-asterisk's output starts its flow control
        on it, and audio written before is dropped, so the opening waits for this."""
        if not self.media_on:
            self.media_on = True
            now = getattr(self, "clock", time.monotonic)()
            self.media_at = now
            q = getattr(self, "q", None)                 # a bare bridge (tests) has no quality numbers
            if q is not None:
                q["media_at"] = now
            if self.on_media:
                self.on_media()

    def open_due(self) -> bool:
        """OPENING-FIX: time to say the opening? Once the callee's first words have finished (the VAD stopped), or
        after open_wait_s with nothing from them, or OPEN_MAX_S at the latest. TIMING 17 Dec: 'nothing from them'
        is read from the line itself too - a voice just starting (Ear's level, before the VAD can confirm it) holds
        the opening up to OPEN_ONSET_MAX_S, so she never opens over their 'Hello?'."""
        now = self.clock()
        if self._open_t0 is None:
            self._open_t0 = self.media_at if self.media_at is not None else now
        waited = now - self._open_t0
        if waited >= OPEN_MAX_S:
            why = "cap"
        elif self.caller_talking:
            return False
        elif self.vad_segments:
            why = "callee_spoke"
        elif waited >= self.open_wait_s and not (self.voice_starting(now) and waited < OPEN_ONSET_MAX_S):
            why = "silence"
        else:
            return False
        self.open_reason = getattr(self, "open_reason", None) or why
        return True

    def audio_in(self, level: float) -> None:
        """TIMING (Ear): an inbound audio frame's level (dBFS). A frame well over the line's own floor (and at least
        ONSET_DBFS) is a voice starting; the VAD says later whether it was speech."""
        if not self.media_on:
            return
        now = self.clock()
        if self.in_at is None:
            self.in_at = now
        lv = self._in_levels
        if len(lv) < 150:                                # the line's floor from its first ~3 s (20 ms frames)
            lv.append(float(level))
            self._floor = sorted(lv)[len(lv) // 2]
        if level >= max(ONSET_DBFS, getattr(self, "_floor", -90.0) + 12.0):
            self.loud_at = now
            if self.first_loud_at is None:
                self.first_loud_at = now

    def caller_floor(self) -> float | None:
        """SARAH-INTERRUPT (SARAH-TIMING's background fix): the quietest a voice can be and still be the caller's - their
        own level on this call (median p90 of their turns, hearing.caller_level; while her opening plays, their one
        greeting) less background_db. None until known, with background_db 0, or with limits
        voice.barge_ignores_background off ('robot' = robot calls only)."""
        from . import hearing
        on = getattr(self, "_bg_barge_on", None)
        if on is None:
            try:
                on = bool(self.session._switch("barge_ignores_background", "robot"))
            except Exception:                            # noqa: BLE001 - as before
                on = False
            self._bg_barge_on = on
        bg = float((getattr(self, "echo", None) or {}).get("background_db") or 0.0)
        levels = getattr(self, "caller_levels", None) or []
        lvl = hearing.caller_level(levels)
        if lvl is None and len(levels) == 1 and getattr(self, "_opening_live", False):
            lvl = float(levels[0])                       # lesson 5: during her opening, their greeting's level
        return None if not on or bg <= 0 or lvl is None else lvl - bg

    def caller_onset(self, now: float | None = None) -> bool:
        """SARAH-TIMING 18 Dec (robot calls #194 / #206: 'Got it.' / 'Mm, okay.' played over the caller starting again
        - the clip goes out on a timer, and the VAD needs ~0.2 s of their voice before it says 'started'): the line
        went loud within ONSET_HOLD_S while none of her audio (or its echo) was playing - a voice starting."""
        now = self.clock() if now is None else now
        if not self.voice_starting(now):
            return False
        try:
            return not self.sarah_audible(now)
        except Exception:                                # noqa: BLE001
            return True

    def voice_starting(self, now: float | None = None) -> bool:
        """A voice may be starting on the callee's line right now (loud within ONSET_HOLD_S)."""
        la = getattr(self, "loud_at", None)
        return la is not None and (self.clock() if now is None else now) - la < ONSET_HOLD_S

    def opening_metrics(self) -> dict:
        """TIMING: the opening's timeline in ms from MEDIA_START - why she opened, when it was queued / heard, how long
        after the callee's own first words she began (open_after_callee_ms), whether they talked over it."""
        m0 = self.media_at

        def ms(t, base=m0):
            return round((t - base) * 1000) if t is not None and base is not None else None
        out = {"open_reason": self.open_reason, "open_wait_ms": ms(self.opened_at), "open_heard_ms": ms(self.opening_start),
               "open_early": True if getattr(self, "open_early", False) else None,   # SARAH-INTERRUPT
               "open_end_heard_ms": ms(self.opening_end), "callee_first_sound_ms": ms(self.first_loud_at),
               "callee_line_live_ms": ms(self.in_at),
               "open_after_callee_ms": ms(self.opening_start, self.callee_done_at),
               "callee_over_opening": self.talked_over_opening or None}
        return {k: v for k, v in out.items() if v is not None}

    def pre_open_words(self, text: str) -> bool:
        """OPENING-FIX: the callee's words from before the opening ('Hello?', 'Oak Block Management, Jane speaking')
        - answered by the opening itself, never as a turn of their own. True = drop them."""
        if self.pre_open <= 0:
            return False
        if self.opened_at is not None and self.clock() - self.opened_at > PRE_OPEN_GRACE_S:
            self.pre_open = 0                            # a segment speech-to-text dropped: never eat a later turn
            return False
        self.pre_open -= 1
        self.pre_open_heard += 1
        return True

    def mark_opened(self) -> None:
        """OPENING-FIX: the opening is being said now (their words from before it are answered by it)."""
        self.opened_at = self.clock()
        self._opening_live = True                        # TIMING: audio from here to their first turn is the opening

    def first_words(self) -> tuple[str, bool]:
        """What to say when the line connects: the voicemail (then hang up) or the opening."""
        if self.machine:
            return self.machine_hangup(), True
        return self.session.opening(), False

    # ---- events from the speech pipeline
    def vad_started(self, wait: bool = True) -> bool:
        """HUMAN-A 17 Dec: the VAD hears the caller. While Sarah speaks it is only a possible barge-in: a 'mm' or
        'yeah' must not stop her dead mid-sentence (people don't), so she stops once the caller has kept talking
        BARGE_IN_S (vad_speaking). wait=False (no 'still speaking' frames in this Pipecat): stop at once.
        True = interrupt her audio now.
        PHANTOM 17 Dec: 'Sarah speaks' = her audio is audible at the phone (the playout clock), not 'the voice is
        still making audio' - that ended seconds before the phone stopped playing it (call 9)."""
        self.vad_segments += 1
        withdraw = self.opening_unheard()                # SARAH-TIMING: still greeting - the opening waits for them
        how = self.carry_window() if self.carry is None and not withdraw else None
        if how == "pending":                             # TIMING4: they carry on before her answer is out
            self.start_carry(how)
        if withdraw:
            self.withdraw_opening()
        self.caller_talking = True
        self.quiet_from = None                           # OPENING-FIX: the caller is talking - not silent
        speaking = self.sarah_audible()
        if getattr(self, "_opening_live", False) and speaking:
            self.talked_over_opening += 1                # TIMING: they began while the opening was being heard
        self._over_sarah = speaking
        self._seg = self._segment_start(speaking)
        self._seg_from = self._seg.get("t", self.clock()) if isinstance(self._seg, dict) else self.clock()
        self.backchannel.caller_started()
        if speaking and wait:
            self.barge_at = self.clock()
            return False
        self.caller_started()
        return speaking or withdraw

    def opening_unheard(self, now: float | None = None) -> bool:
        """SARAH-TIMING 17 Dec (robot calls #188 / #212: 'Hello, Oakfield.' - the opening went out after 'Hello,', the
        callee carried on, TIMING4 took it for a carried-on turn and dropped the queued opening without a word in the
        history; her first words were the model's 'Sorry, what was that?'): the opening is queued but none of it has
        reached the callee yet, and they talk again - they are still greeting, not answering it."""
        if not getattr(self, "_opening_live", False) or self.opened_at is None or self.machine or \
                getattr(self, "opening_withdrawn", False) or self.reopen is not None or \
                not getattr(self, "media_on", False):
            return False
        now = self.clock() if now is None else now
        if now - self.opened_at > PRE_OPEN_GRACE_S:      # their greeting goes on right away; later, the old rules
            return False
        if self.sarah_audible(now, 0.0):
            return False                                 # some of it is playing: the barge-in rules (TIMING5)
        start = getattr(self, "opening_start", None)
        return start is None or start > now

    def withdraw_opening(self) -> None:
        """SARAH-TIMING: the queued opening is dropped before anyone heard it (the stage interrupts it) and said again
        once they have finished: from their words (session: who she is again, short; a firm not briefed hears its
        whole assistant opening) or, when no words come, by TIMING5's re-open. Never a silent drop: the history marks
        it as unheard."""
        now = self.clock()
        self.opening_withdrawn = True
        self.opening_withdrawals = getattr(self, "opening_withdrawals", 0) + 1
        # TIMING5's re-open, counting this segment as one whose words may still come (REOPEN_STT_WAIT_S after it)
        self.reopen = {"at": now, "segs": self.vad_segments - 1}
        (self.defer or (lambda fn: fn()))(lambda: self.session.interrupted(heard_words=0))
        log.info("opening: the callee was still greeting - the queued opening waits for them (said again after)")

    def vad_speaking(self) -> bool:
        """The caller is still talking (Pipecat's UserSpeakingFrame, ~every 0.2 s). True = a real barge-in: stop."""
        if self.barge_at is None:
            return False
        if not self.sarah_audible():                     # she finished on her own: an ordinary turn
            self.barge_at = None
            self._over_sarah = False                     # PHANTOM: still talking after her echo ended: a person
            if self._seg is not None:
                self._seg["over"] = False
            return False
        if self.clock() - self.barge_at < BARGE_IN_S:
            return False
        self.barge_at = None
        self._over_sarah = False                         # a real barge-in: their words are a turn of their own
        if self._seg is not None:
            self._seg["barge"] = True
        self.caller_started()
        return True

    # ---- PHANTOM 17 Dec: hearing only the caller (hearing.py: EchoGuard, SegmentMeter, screen)
    def sarah_audible(self, at: float | None = None, tail: float | None = None) -> bool:
        """Is Sarah's audio playing at the phone (with its echo tail) - the playout clock (bridge.audible), or
        Pipecat's 'bot speaking' where there is none. False just after a barge-in stopped her (the caller has the
        floor; her cut-off audio's echo is guarded by the EchoGuard)."""
        now = self.clock() if at is None else at
        if self._barged_at is not None and 0 <= now - self._barged_at < 1.5:
            return False
        if bool(getattr(self, "_bot_speaking", False)):  # Pipecat is still sending her audio
            return True
        fn = getattr(self, "audible", None)
        if callable(fn):
            try:
                return bool(fn(now, tail))               # PLAYOUT: playing at the phone + voice.echo_tail_s
            except Exception:                            # noqa: BLE001 - never breaks hearing
                pass
        return bool(getattr(self, "speaking", False))

    def _segment_start(self, over: bool) -> dict:
        """The segment the VAD just noticed: did it begin over Sarah, how long after she was last audible."""
        from .naturalness import pipeline_settings
        now = self.clock()
        start = now - float(pipeline_settings(self.nat)["vad_start_s"])
        since = None
        g = self.guard
        last = getattr(g, "audible_until", None) if g is not None else None
        if last is None:
            last = getattr(self, "play_end", None)       # the playout clock's end of her audio, if no guard ran
        if over:
            since = 0.0
        elif last is not None:
            since = round(max(0.0, start - float(last)), 2)
        barge = self._barged_at is not None and 0 <= now - self._barged_at < 1.5
        return {"over": bool(over), "since": since, "barge": barge, "t": now}

    def barge_in(self) -> None:
        """The EchoGuard heard the caller talk over Sarah - clearly louder than her echo, kept up: a real barge-in.
        She stops (the stage broadcasts the interruption); the rest of her reply is dropped; their words are a turn."""
        self.barge_at = None
        self._barged_at = self.clock()
        if getattr(self, "_opening_live", False) and self.reopen is None and not self.machine:
            self.reopen = {"at": self._barged_at, "segs": self.vad_segments}   # TIMING5: the opening, cut
        elif not self.machine and self.reopen is None:  # LEAD #26: watched by stall_resume_due (the ticker)
            self.stall = {"at": self._barged_at, "segs": self.vad_segments, "tx": self.transcripts}
        self._over_sarah = False
        if self._seg is not None:
            self._seg["barge"] = True
        q = getattr(self, "q", None)
        if q is not None:
            q["barge_ins"] += 1
            if self._sarah_from is not None:
                q["sarah_talk"] += max(0.0, self.clock() - self._sarah_from)
                self._sarah_from = None
        self.cut = True                                  # the reply being written stops at its next chunk
        self.speaking = False
        # lead 17 Dec (CALL-TEST bench: history kept all 40 words, the caller heard 8): the same estimate as
        # caller_started - her audio time since this reply's first audio, at a slow rate - so the model's history
        # holds only what went out before the cut
        start = self._reply_start()
        heard = int(max(0.0, self._barged_at - start) * HEARD_WORDS_PER_S) if start is not None else None
        (self.defer or (lambda fn: fn()))(lambda: self.session.interrupted(heard_words=heard))

    def _reply_start(self) -> float | None:
        """When the caller began hearing what she is saying now: her reply's first (non-clip) audio at the phone (the
        playout clock - TIMING2, CALL-TEST bench: counted from Pipecat's 'started' the history kept 11 words, the
        caller had heard 8), else Pipecat's 'started'."""
        heard = getattr(self, "reply_heard_from", None)
        return heard if heard is not None else getattr(self, "reply_audio_from", None)

    def segment_measured(self, numbers: dict | None) -> None:
        """The SegmentMeter's numbers for the segment the VAD just ended (before the Bridge hears 'stopped')."""
        self._seg_numbers = numbers

    def note_said(self, text: str | None) -> None:
        """Words of Sarah's on their way to the phone (reply pieces, clips, backchannels): her echo can come back."""
        t = " ".join(str(text or "").split())
        if t:
            self._said.append((self.clock(), t))

    def sarah_said(self, window_s: float = 45.0) -> list[str]:
        """What Sarah said lately: her last lines in the transcript and the pieces on their way to the phone."""
        out = [str(t.get("text") or "") for t in list(getattr(self.session, "transcript", []) or [])[-4:]
               if t.get("who") == "ai"]
        now = self.clock()
        out += [t for at, t in list(self._said) if now - at <= window_s]
        return [t for t in out if t]

    def carry_window(self, now: float | None = None) -> str | None:
        """TIMING4: is the caller starting again now their last sentence carrying on? 'playing': her answer to it has
        been audible for at most CARRY_ON_S; 'pending': it hasn't been heard yet and their turn ended at most
        CARRY_PENDING_S ago; None: an ordinary new turn (or not after a turn of theirs: the opening, on hold ...)."""
        now = self.clock() if now is None else now
        t = self.turn or {}
        end = t.get("vad_at")
        if (end is None or t.get("dropped") or self.opened_at is None or self.on_hold is not None or self.machine
                or getattr(self.session, "done", False) or getattr(self.session, "_closing", lambda: False)()):
            return None
        heard = getattr(self, "reply_heard_from", None)
        if heard is not None and heard >= end - 0.05:
            return "playing" if now - heard <= CARRY_ON_S else None
        if self.sarah_audible(now, 0.0):                 # something else of hers is playing (an older line)
            return None
        return "pending" if now - end <= CARRY_PENDING_S else None

    def start_carry(self, how: str) -> None:
        """TIMING4: the caller carries on. 'playing': her answer has just begun - she yields (the stage interrupts
        her) and it is dropped; 'pending': it isn't out yet - its first words wait (hold_for_carry) until the rest
        of their words is heard: already in what she is answering (a split sentence) -> it goes on unchanged; new
        words -> it is dropped and the whole sentence answered as one turn."""
        t = self.turn or {}
        if self.carry is not None:
            return
        self.carry = {"how": how, "skip": not t.get("heard"), "at": self.clock(), "stopped_at": None}
        self.carry_ons += 1
        if how == "playing":
            self.carry_yields += 1
            self.cut = True                              # the answer being written stops too
        log.info("turn: the caller carried on %s", "as her answer began - she yields" if how == "playing" else
                 "before her answer was out - it waits for the rest of their words")

    def yield_over_caller(self, now: float | None = None) -> bool:
        """SARAH-INTERRUPT (the Bridge asks on each of the VAD's 'still talking' frames): she began her reply or close
        while the caller was already talking, it has been audible OVER_YIELD_S and their voice is still on - she gives
        way, as people do when both start at once: her audio stops (True: the stage interrupts it), the rest of the
        reply is dropped, and their words so far plus the rest are answered as one turn (TIMING4's rejoin: a cut close
        is said again, whole, once they finish). Not for her clips / backchannels (never her 'reply'), the opening
        (TIMING5 / SARAH-TIMING), a caller who started after her (the barge-in rules) or one who has just stopped."""
        if self._yield_on is None:
            try:
                self._yield_on = bool(self.session._switch("yield_over_caller", "robot"))
            except Exception:                            # noqa: BLE001 - as before
                self._yield_on = False
        if not self._yield_on or not getattr(self, "caller_talking", False) or not self.voice_on():
            return False
        heard, began = getattr(self, "reply_heard_from", None), getattr(self, "_seg_from", None)
        if heard is None or began is None or began > heard:
            return False
        now = self.clock() if now is None else now
        if now - heard < OVER_YIELD_S or not self.sarah_audible(now, 0.0):
            return False
        if getattr(self, "_opening_live", False) or self.machine or self.on_hold is not None or \
                getattr(self.session, "done", False):
            return False
        self.over_yields += 1
        self.start_carry("playing")                      # (no-op if they were already carrying on: cut below)
        self.barge_in()
        log.info("turn: she began over the caller and they kept talking - she gives way (%.2f s in)", now - heard)
        return True

    def _resume_enabled(self) -> bool:
        if getattr(self, "_resume_on", None) is None:
            try:
                self._resume_on = bool(self.session._switch("resume_after_false_stop", "robot"))
            except Exception:                            # noqa: BLE001 - as before
                self._resume_on = False
        return bool(self._resume_on)

    def stall_resume_due(self) -> str | None:
        """LEAD 18 Dec (Ray's test call #26, 23:45 UTC: 'You cut out.' / 'Why are you stopping?'): twice a barge-in
        stopped her and no words ever came of it - a sound too short to become a segment, or a segment the
        speech-to-text gave nothing for - so she stayed silent 5-6 s until he spoke ('still there?' would have come at
        6 s). resume_after_false_stop only runs when words come back. Now (the same switch, limits
        voice.resume_after_false_stop): no words STALL_RESUME_S after the sound that stopped her (STALL_STT_WAIT_S
        after its segment's end, if one formed) -> she picks up her cut line from the start of the sentence it was cut
        in (session.resume_cut: once a line, never the opening - TIMING5 re-opens that). Their words, if they come
        first, are a turn as before. The ticker calls this every 0.5 s. The words to say, or None."""
        r = self.stall
        if r is None:
            return None
        s = self.session
        if (s.done or self.machine or self.on_hold is not None or self.reopen is not None or self.speaking
                or self.transcripts > r["tx"]):
            self.stall = None                            # words came (a turn, or the word-based resume), or she spoke
            return None
        now = self.clock()
        if self.caller_talking or self.voice_starting(now):
            return None
        if self.vad_segments > r["segs"]:                # a segment of theirs: its words may still come
            end = (self.turn or {}).get("vad_at")
            if end is not None and now - end < STALL_STT_WAIT_S:
                return None
        elif now - max(r["at"], getattr(self, "loud_at", None) or 0.0) < STALL_RESUME_S:
            return None
        self.stall = None
        if not self._resume_enabled():
            return None
        try:
            rest = s.resume_cut(None)
        except Exception as e:                           # noqa: BLE001 - as before: silence, then 'still there?'
            log.warning("stall resume: %s", type(e).__name__)
            return None
        if rest:
            self.carry = None                            # nothing of theirs is carrying on: no words came
            self.stall_resumes += 1
            self.resumes = getattr(self, "resumes", 0) + 1
            self.note_said(rest)                         # PHANTOM: her echo of it is not the caller
            log.info("turn: no words came of what stopped her - she picks up her line (%d words)", len(rest.split()))
        return rest or None

    def resume_after_false_stop(self, text: str | None, dropped: bool) -> str | None:
        """SARAH-INTERRUPT (lesson 4): a barge-in stopped her, and what stopped her was no turn - its words were dropped
        (dropped: line noise, a background voice, her echo; offline bench: a real-length 'okay' / 'yeah' (0.5-0.9 s,
        real calls' median backchannel 0.68 s) stops her 0.4 s in) or are a lone 'yeah' / 'mm' / 'okay'. Before, she
        then said nothing until 'still there?' (dropped) or the model wrote a new reply to 'Okay.'. Now she picks up
        her cut line from the start of the sentence it was cut in (session.resume_cut). The words to say, or None.
        limits voice.resume_after_false_stop: 'robot' | true | false."""
        if getattr(self, "_resume_on", None) is None:
            try:
                self._resume_on = bool(self.session._switch("resume_after_false_stop", "robot"))
            except Exception:                            # noqa: BLE001 - as before
                self._resume_on = False
        if not self._resume_on or self.carry is not None or self.machine or self.on_hold is not None:
            return None
        t = self.turn or {}
        if not (t.get("seg") or {}).get("barge") or getattr(self, "caller_talking", False):
            return None
        said = " ".join(str(text or "").split())
        if not dropped and not _BACKCHANNEL_ONLY.match(said):
            return None
        try:
            rest = self.session.resume_cut(None if dropped else said)
        except Exception as e:                           # noqa: BLE001 - as before: silence / an ordinary turn
            log.warning("resume: %s", type(e).__name__)
            return None
        if rest:
            self.resumes = getattr(self, "resumes", 0) + 1
            self.note_said(rest)                         # PHANTOM: her echo of it is not the caller
            log.info("turn: what stopped her was not a turn (%s) - she picks up her line (%d words)",
                     "dropped" if dropped else "a backchannel", len(rest.split()))
        return rest or None

    def _carry_live(self) -> dict | None:
        c = self.carry
        if c is not None and c["stopped_at"] is not None and \
                self.clock() - c["stopped_at"] > CARRY_RELEASE_S + 1.0:
            self.carry = c = None                        # the rest never came back as words: forgotten
        return c

    def carry_text(self, text: str) -> tuple[str, str]:
        """TIMING4: a segment's words (not echo / noise / an already-heard split) -> ('turn', text): an ordinary turn
        (also the first part, when its words come after the caller carried on); ('rejoin', rest): the rest of a
        carried-on sentence - her answer to the first part is dropped and the whole sentence answered once."""
        said = " ".join(str(text or "").split())
        c = self._carry_live()
        if c is None:
            return "turn", said
        if c["skip"]:
            c["skip"] = False
            return "turn", said
        self.carry = None
        self.cut = True                                  # her answer to the first part (written / held) is dropped
        return "rejoin", said

    def carry_settled(self) -> str | None:
        """TIMING4: the rest of a carried-on sentence was dropped (already heard / echo / noise): her held answer
        goes on ('go'); if she had yielded, the first part is answered again ('again'); None: no carry-on."""
        c = self._carry_live()
        if c is None or c["skip"]:
            return None
        self.carry = None
        return "again" if c["how"] == "playing" else "go"

    def carry_nowords_s(self) -> float:
        """SARAH-TIMING 18 Dec (Teacher #11: slow replies the top fail; INTERRUPT: the carry-on rule fires ~40 times in
        20 minutes and holds replies up to 2 s; call bench: a wordless 'mm' 1.2 s after the caller's answer put her
        reply at 3.5 s instead of 1.6 s): how long after a carried-on sound ends its words may still come - the hosted
        speech-to-text answers in ~0.2-0.5 s (CARRY_NOWORDS_S), the whisper backup takes longer (+0.5 s). limits
        voice.carry_nowords_s."""
        h = getattr(self, "hearing", None)
        base = _num((getattr(self, "nat", None) or {}).get("carry_nowords_s"), CARRY_NOWORDS_S, 0.4, CARRY_RELEASE_S)
        return base if h is not None and not getattr(h, "dead", False) else min(CARRY_RELEASE_S, base + 0.5)

    async def hold_for_carry(self, sleep=None) -> float:
        """TIMING4: her answer's first words wait while the caller's carried-on words are still to come (at most
        CARRY_RELEASE_S after they stopped). No wait at all when nobody carried on. Seconds waited."""
        if self.carry is None:
            return 0.0
        import asyncio
        sleep = sleep or asyncio.sleep
        t0 = self.clock()
        nowords = self.carry_nowords_s()
        while True:
            c = self._carry_live()
            if c is None or c["skip"] or self.cut:
                break
            if c["stopped_at"] is not None and self.clock() - c["stopped_at"] >= nowords:
                # SARAH-TIMING 18 Dec: their sound ended and no words came of it (a breath, a cough, an 'mm' the
                # speech-to-text gave nothing for): her answer goes now; words that come later are a turn of their own
                self.carry = None
                self.carry_released = getattr(self, "carry_released", 0) + 1
                break
            if c["stopped_at"] is not None and self.clock() - c["stopped_at"] >= CARRY_RELEASE_S:
                break
            if self.clock() - t0 >= CARRY_PENDING_S + CARRY_RELEASE_S:
                break
            await sleep(0.05)
        return self.clock() - t0

    def reopen_due(self) -> str | None:
        """TIMING5 (the ticker, on the call's lane): the opening was cut by the callee's voice and nothing has answered
        it yet - say it again, short, now: REOPEN_AFTER_S after their voice ended when no turn came of it, or
        REOPEN_STT_WAIT_S after their segment ended if its words never came. Their words, when they come first, are
        answered as usual (VOICE-A: the opening again). The words to say, or None."""
        r = self.reopen
        if r is None:
            return None
        if self.reopens >= 1:                            # BRAIN6 (call 15: the opening three times): once a call
            self.reopen = None
            return None
        s = self.session
        now = self.clock()
        t = self.turn or {}
        pe = getattr(self, "play_end", None)
        if (s.done or self.on_hold is not None or self.machine or (pe is not None and pe > r["at"] + 0.05)
                or (t.get("heard") and t.get("heard_at", 0) >= r["at"])):
            self.reopen = None                           # answered, or she has spoken since: nothing to do
            return None
        if self.caller_talking or self.voice_starting(now):
            return None
        if self.vad_segments > r["segs"]:                # a segment of theirs: its words are coming (or not)
            end = t.get("vad_at") if t.get("vad_at") is not None else now
            if now - end < REOPEN_STT_WAIT_S:
                return None
        else:                                            # no turn came of their voice at all (calls 13 / 14)
            last = max(r["at"], getattr(self, "loud_at", None) or 0.0)
            if now - last < REOPEN_AFTER_S:
                return None
        self.reopen = None
        self.reopens += 1
        return s.reopen_opening()

    def split_repeat(self, text: str) -> bool:
        """TIMING3: the words of a segment that began within JOIN_S of the caller's previous segment's end (one
        sentence the VAD split at a pause) and that were all heard already - the end of the caller's last turn
        ('... here. Go on.' then 'on.'). True = not a turn (dropped, counted)."""
        from .hearing import norm_text
        segs = getattr(self, "seg_times", None) or []
        last = getattr(self, "last_heard_text", None)
        if len(segs) < 2 or not last:
            return False
        (_, e1), (s2, _) = segs[-2], segs[-1]
        if s2 - e1 > JOIN_S:
            return False
        new, old = norm_text(text).split(), norm_text(last).split()
        if not new or len(new) > len(old) or old[-len(new):] != new:
            return False
        self.split_dropped += 1
        t = self.turn or {}
        t["dropped"] = "split"
        log.info("hearing: the second piece of a split sentence (%d words, %.2f s after the first) was heard "
                 "already: no new turn", len(new), max(0.0, s2 - e1))
        if self.quiet_from is None and not self.caller_talking and not self.sarah_audible():
            self.quiet_from = self.clock()               # nothing new was said: the silence goes on
        return True

    async def hold_for_caller(self, sleep=None) -> float:
        """TIMING3: before a reply's first words - if the caller has started talking again, wait (up to
        HOLD_FOR_CALLER_S) until they stop; no wait at all when they are quiet. Seconds waited."""
        if not getattr(self, "caller_talking", False):
            return 0.0
        import asyncio
        sleep = sleep or asyncio.sleep
        t0 = self.clock()
        while getattr(self, "caller_talking", False) and self.clock() - t0 < HOLD_FOR_CALLER_S:
            await sleep(0.05)
        waited = self.clock() - t0
        if len(self.held_for_caller_ms) < 20:
            self.held_for_caller_ms.append(round(waited * 1000))
        return waited

    def screen_words(self, text: str) -> str | None:
        """PHANTOM: the caller's words for the segment just heard -> None (a turn), 'echo' (Sarah's own voice coming
        back, or said over her with no barge-in) or 'phantom' (line noise / the speech-to-text's inventions). Every
        segment's numbers (never words) -> hear_log (metrics)."""
        from . import hearing, script
        t = self.turn or {}
        seg = t.get("seg") or {}
        numbers = t.get("numbers")
        levels = self.__dict__.setdefault("caller_levels", [])   # SARAH-TIMING: the caller's own voice level
        res = hearing.screen(text, numbers, self.echo, over_sarah=bool(seg.get("over")) and not seg.get("barge"),
                             barge=bool(seg.get("barge")), since_sarah_s=seg.get("since"), said=self.sarah_said(),
                             urgent=lambda x: script.wants_out(x) or script.asks_if_human(x) or
                             script.says_goodbye(x),          # BRAIN2: a 'Bye.' over her is never dropped as echo
                             caller_dbfs=hearing.caller_level(levels),
                             keep=lambda x: script.wants_out(x) or script.asks_if_human(x))
        v = res["verdict"]
        if v is None and numbers and numbers.get("p90_dbfs") is not None and not seg.get("over"):
            levels.append(float(numbers["p90_dbfs"]))   # a turn of theirs: their level (the last few count)
            del levels[:-hearing.BACKGROUND_KEEP]
        elif str(res.get("why") or "").endswith("(someone in the background)"):
            self.background_dropped = getattr(self, "background_dropped", 0) + 1
        media = getattr(self, "media_at", None)
        row = {"t_s": round(float(seg.get("t", self.clock())) - media, 1) if media is not None else None,
               **({k: numbers[k] for k in ("dur_s", "voiced_s", "p90_dbfs")} if numbers else {}),
               "over_sarah": bool(seg.get("over")), "barge": bool(seg.get("barge")),
               "since_sarah_s": seg.get("since"), "similarity": res["similarity"], "verdict": v or "turn",
               "why": res["why"]}
        if len(self.hear_log) < hearing.SEGMENTS_KEPT:
            self.hear_log.append({k: x for k, x in row.items() if x is not None})
        if v is None:
            return None
        if v == "echo":
            self.echo_dropped += 1
        else:
            self.phantom_dropped += 1
        t["dropped"] = v
        log.info("hearing: a caller segment dropped as %s (%s; %s s long, %s s voiced, %s dBFS, over Sarah %s, "
                 "barge-in %s, similarity %s)", v, res["why"], row.get("dur_s"), row.get("voiced_s"),
                 row.get("p90_dbfs"), row["over_sarah"], row["barge"], res["similarity"])
        if self.pre_open > 0:                            # OPENING-FIX's count of their words before the opening
            self.pre_open -= 1
        if self.quiet_from is None and not self.caller_talking and not self.sarah_audible():
            self.quiet_from = self.clock()               # nothing was said: the silence goes on (still there?)
        return v

    def fix_words(self, text: str) -> str:
        """HEARING-VOCAB: the caller's words with the known mishearings of our vocabulary mapped back, each only in its
        context ('you rang' -> 'Urang' only where a firm's name fits: hearing.fix_words). Logs the terms, never words."""
        if not getattr(self, "vocab_on", False) or not text:
            return text
        from . import hearing
        last = next((str(t.get("text") or "") for t in reversed(list(getattr(self.session, "transcript", []) or []))
                     if t.get("who") == "ai"), "")
        try:
            new, fixed = hearing.fix_words(text, expect_firm=hearing.asks_for_firm(last))
        except Exception as e:                           # noqa: BLE001 - their words as heard beat no words
            log.warning("hearing: vocabulary fix skipped (%s)", type(e).__name__)
            return text
        if fixed:
            self.vocab_fixed += fixed
            log.info("hearing: %d misheard word(s) mapped back to our vocabulary (%s)", len(fixed),
                     ", ".join(sorted(set(fixed))))
        return new

    def hearing_counts(self) -> dict:
        """PHANTOM: per call - segments dropped as echo / phantom, what the EchoGuard did, per-segment numbers."""
        out = {"echo_dropped": self.echo_dropped, "phantom_dropped": self.phantom_dropped,
               **({"background_dropped": self.background_dropped} if getattr(self, "background_dropped", 0) else {}),
               "echo_gate": "on" if self.echo.get("echo_gate", True) else "off"}
        if self.guard is not None:
            out.update(self.guard.metrics())
        if self.hear_log:
            out["hearing_segments"] = self.hear_log
        vocab = getattr(self, "vocab", None)             # HEARING-VOCAB: the call's words, the mishearings mapped back
        if vocab:
            out["stt_vocab_terms"] = len(vocab)
        fixed = getattr(self, "vocab_fixed", None)
        if fixed:
            out["stt_fixes"] = len(fixed)
            out["stt_fixed"] = sorted(set(fixed))
        return out

    def vad_stopped(self) -> None:
        c = getattr(self, "carry", None)
        if c is not None and c.get("stopped_at") is None:
            c["stopped_at"] = self.clock()               # TIMING4: the carried-on part has ended
        self.barge_at = None                             # a short 'mm' over her: she carries on
        self.caller_talking = False
        if not self.speaking:
            self.reply_audio_from = None                 # BRAIN: her next audio is a new reply
            self.reply_heard_from = None
        if self.opened_at is None:                       # OPENING-FIX: their greeting, before the opening
            self.pre_open += 1
            self.callee_done_at = self.clock()           # TIMING: the opening is timed from here
        self._new_turn()
        self.caller_stopped()
        self.deaf_check()

    def deaf_check(self) -> bool:
        """SARAH-HEARING (Ray's #24: the VAD heard him three times, no words ever came back, she said 'still there?'
        and closed): DEAF_SEGMENTS speech segments and not one transcript -> the hosted hearing is switched off for
        this call (whisper hears the rest), logged at once (event voice_stt_deaf, metric stt_deaf) - never words."""
        if getattr(self, "stt_deaf", False) or self.vad_segments < DEAF_SEGMENTS or self.transcripts > 0:
            return False
        self.stt_deaf = True
        col = getattr(self, "hearing", None)
        switched = bool(col is not None and not getattr(col, "dead", True))
        seen = col.diagnose() if hasattr(col, "diagnose") else {}    # before the switch: where the words were lost
        if switched:
            col.die(f"{self.vad_segments} caller speech segments, no words at all")
        log.warning("speech-to-text: %d caller speech segments and no words at all (provider %s)%s", self.vad_segments,
                    getattr(col, "provider", "whisper"), " - whisper for the rest of the call" if switched else "")
        try:
            self.session.ctx.db.log_event("voice_stt_deaf", None, "voice", {
                "call": self.session.call_id, "segments": self.vad_segments, "switched_to_whisper": switched,
                "provider": getattr(col, "provider", "whisper"), "why": getattr(col, "dead_why", None),
                "hearing": seen})
        except Exception:                                # noqa: BLE001 - a log line never breaks the call
            pass
        return True

    def reaction_joined(self, ms: int, joined: bool) -> None:
        """LATENCY3: a reply's first reaction ('Brilliant, thanks.') waited `ms` for the sentence after it - said with
        it (joined) or alone after voice.reaction_join_s. Per turn, numbers only."""
        jl = self.__dict__.setdefault("join_log", [])
        if len(jl) < 40:
            jl.append((int(ms), bool(joined), len(getattr(self, "turn_log", []) or [])))

    def asked_question(self) -> bool:
        """LATENCY: her last words to the caller asked them something (ended on a question)."""
        tr = getattr(self.session, "transcript", None) or []
        last = next((t for t in reversed(tr) if t.get("who") == "ai"), None)
        return bool(last and str(last.get("text") or "").rstrip().endswith("?"))

    def partial_words(self, text: str | None) -> None:
        """LATENCY: the speech-to-text's words so far for this turn (an interim transcript)."""
        t = " ".join(str(text or "").split())
        if t:
            self.partial = t
            self.partial_seen = t                        # BRAIN3: kept for the ack / backchannel check

    def voice_on(self) -> bool:
        """ACK-GUARD 17 Dec (CALL-TEST bench 'goodbye': 'Yeah.' / 'Mm-hm.' / 'Right.' ~1.5 s after 'No thanks, we're
        not interested. Bye.'): the caller's voice is on right now - the VAD hears them (TurnGate.speaking), not the
        silence after their last word that Smart Turn holds as a possible mid-sentence pause (the bridge still counts
        that as 'talking' until the turn ends). Without Smart Turn there is no hold: the VAD's own state (its 'stopped'
        ends the backchannel timer too)."""
        g = getattr(self, "turn_gate", None)
        if g is not None:
            return bool(getattr(g, "speaking", False)) and not bool(getattr(g, "holding", False))
        bc = getattr(self, "backchannel", None)
        return bool(getattr(self, "caller_talking", False)) or getattr(bc, "started", None) is not None

    def ending_heard(self) -> bool:
        """BRAIN3 (HUMAN-A: no acknowledgement before an opt-out): the caller's words this turn - Scribe's partial ones
        while they talk, or the final ones - are an opt-out, a goodbye or 'not today'. Then no 'Mm.' and no 'Mm, okay.'
        in front of the close."""
        from . import script
        t = self.turn or {}
        g = getattr(self, "turn_gate", None)             # ACK-GUARD: on whisper, the held turn's early words too
        for said in (getattr(self, "partial_seen", None), t.get("said"), getattr(g, "early_words", None)):
            if said and (script.wants_out(said) or script.ends_call(said) or _farewell(said)):
                return True
        return False

    def start_ahead(self) -> bool:
        """LATENCY 17 Dec: the caller's turn is over (the VAD's stop, after Smart Turn): start the model now on the
        partial words, on the call's lane (session.ahead) - the speech-to-text's final words take another ~0.1-0.4 s.
        Not over Sarah (a barge-in or her echo is screened first), not before the opening, on hold, to a machine,
        or once the call is ending. True = started."""
        text, self.partial = self.partial, None
        if not text or not getattr(self, "ahead_on", False):
            return False
        t = self.turn or {}
        if (t.get("over_sarah") or self.machine or self.opened_at is None or self.on_hold is not None
                or getattr(self.session, "done", False) or self.sarah_audible()):
            return False
        t["ahead_at"] = self.clock()
        (self.defer or (lambda fn: fn()))(lambda: self.session.ahead(text))
        return True

    def backchannel_only(self, text: str) -> bool:
        """A 'yeah' / 'mm' / 'right' said over Sarah that did not stop her, and she is still talking: not a turn to
        answer (people don't reply to 'mm-hm'). If she has finished by now it may have answered her question: it
        counts."""
        t = self.turn
        if t is None or not t.get("over_sarah") or not self.sarah_audible():
            return False
        return bool(_BACKCHANNEL_ONLY.match(" ".join(str(text or "").split())))

    # ---- HUMAN-A: the gap after the caller stops (acknowledgement, holding line, timings)
    def _new_turn(self) -> None:
        from .naturalness import pipeline_settings
        if self.turn is not None and self.turn.get("heard"):
            self.turn_log.append(self.turn)
        pause = pipeline_settings(self.nat)["vad_stop_s"]            # the VAD reports the end of a turn this late
        now = self.clock()
        end = now - pause
        hint, self.turn_end_hint = self.turn_end_hint, None
        if hint is not None and hint <= now:             # SMART-TURN: the caller's real last sound (the gate knows)
            end = hint
        self.eot_ms.append(round((now - end) * 1000))
        self.turn = {"end": end, "vad_at": now, "over_sarah": self._over_sarah, "no_ack": self._over_sarah}
        segs = getattr(self, "seg_times", None)          # TIMING3: (start, end) of the caller's last segments
        if segs is not None:
            from .naturalness import pipeline_settings as _ps
            start = getattr(self, "_seg_from", None)
            start = (start - float(_ps(self.nat)["vad_start_s"])) if start is not None else end
            segs.append((min(start, end), end))
            del segs[:-6]
        self._over_sarah = False
        self.turn["seg"], self._seg = getattr(self, "_seg", None), None              # PHANTOM: began over her?
        self.turn["numbers"], self._seg_numbers = getattr(self, "_seg_numbers", None), None   # length, level

    def turn_heard(self, text: str) -> None:
        """The caller's words for this turn arrived. In-code answers (the AI disclosure, an opt-out, a greeting said
        again) never get an acknowledgement in front of them."""
        from . import script
        t = self.turn
        if t is None:
            return
        if not t.get("heard"):
            self.turns_since_ack += 1
            self.turns_since_filler = getattr(self, "turns_since_filler", 99) + 1
        t["heard"] = True
        self.last_heard_text = " ".join(str(text or "").split())     # TIMING3: for a split sentence's 2nd piece
        self._opening_live = False                       # TIMING: a turn of theirs - the opening is over
        t.setdefault("heard_at", self.clock())          # STT-LATENCY: end of turn -> words back = speech-to-text
        said = " ".join(str(text or "").split())
        t["said"] = said                                 # BRAIN3: for ending_heard
        expects = getattr(self.session, "expects_check", None)
        if (not said or script.asks_if_human(said) or script.wants_out(said) or script.just_greeting(said)
                or script.ends_call(said) or getattr(self.session, "done", False)
                or (expects is not None and expects(said))  # BRAIN5 (call 14): never 'Mm, okay.' before a check
                or script.asks_question(said)):          # BRAIN6 (Ray, call 15): never before an answer to a question
            t["no_ack"] = True                           # TIMING: nothing said -> nothing to acknowledge

    def due_in(self, at_s: float) -> float:
        """Seconds until `at_s` after the caller's last sound (<= 0: now). TIMING 17 Dec: and after the last of
        Sarah's own audio has played at the phone - the gap is silence on the line, not on Pipecat's side."""
        if not self.turn:
            return 0.0
        base, heard = self.turn["end"], self.heard_end()
        if heard is not None:
            base = max(base, heard)
        return base + at_s - self.clock()

    def model_slow(self) -> bool:
        """SARAH-TIMING 18 Dec (robot calls #355-#363 on Opus 5.5 at low effort: first words 1.4-2.0 s after the
        request, Haiku 0.6-0.8 s): this call's model is slow to start - one that always thinks first (and has not handed
        the call to its backup), or a median over SLOW_TTFT_MS of its last 3 answers' first words."""
        vm = getattr(getattr(self, "session", None), "llm", None)
        if vm is None:
            return False
        if getattr(getattr(vm, "llm", None), "always_thinks", False) is True and not getattr(vm, "switched", None):
            return True
        tt = [x.get("ttft_ms") for x in (getattr(vm, "stats", None) or []) if isinstance(x, dict)
              and isinstance(x.get("ttft_ms"), (int, float))][-3:]
        return len(tt) >= 2 and sorted(tt)[len(tt) // 2] > SLOW_TTFT_MS

    def ack_due_s(self) -> float:
        """SARAH-TIMING: when the gap's acknowledgement is due after the caller's last sound - ack_at_s (1.2 s), or
        ack_slow_at_s (0.8 s, nearer people's 0.62 s before a reaction word) while a slow model thinks, so her first
        sound is not ~1 s later than with a fast one. Never later than ack_at_s."""
        base = float(getattr(self, "ack_at", ACK_AT_S))
        if not self.model_slow():
            return base
        return min(base, _num((getattr(self, "nat", None) or {}).get("ack_slow_at_s"), ACK_SLOW_AT_S, 0.5, 1.5))

    def reaction_wait_s(self, join_s: float) -> float:
        """SARAH-TIMING 17 Dec (robot report since release 2204: reply gaps median 1.42 s - inside the human 0.9-1.9 s
        - but p90 2.58 s and 19 'slow replies' > 2.5 s; LATENCY3's reaction wait added 0.3 s to slow turns, e.g.
        'reaction_waits' [301, 0] on #180 #188 #193 #199 #212): how long the reply's first reaction ('Brilliant,
        thanks.') may wait for its sentence. join_s while her first sound still comes within ack_at_s of the caller's
        last sound (said in one breath, as before); past that, nothing - it goes at once. A clip that already filled
        the gap ('Mm, okay.') makes the wait inaudible: join_s."""
        t = self.turn or {}
        if t.get("filled") or t.get("first_at") is not None:
            return join_s
        return max(0.0, min(join_s, self.due_in(getattr(self, "ack_at", ACK_AT_S))))

    def gap_filler(self, kind: str) -> str | None:
        """The acknowledgement ('ack') or holding line ('hold') to play now, or None: never once the reply is on its
        way, while either side talks, without a clip, or twice in a turn."""
        t = self.turn
        if t is None or not t.get("heard") or t.get("no_ack") or t.get("ready") or t.get(kind) or t.get("filled"):
            return None                                  # TIMING: one filler a turn (never 'Mm, okay.' + 'Bear with me')
        if self.speaking or self.caller_talking or getattr(self.session, "done", False) or self.on_hold is not None:
            return None
        if self.caller_onset():                          # SARAH-TIMING: their voice is starting again (not yet a
            return None                                  # VAD 'started'): no clip over it
        if getattr(self, "turns_since_filler", 99) < 2:  # TIMING (call 9): never two turns running, whatever
            return None                                  # voice.ack_every says
        if self.ending_heard():                          # BRAIN3: never 'Mm, okay.' before the close / opt-out
            t["no_ack"] = True
            return None
        bc = getattr(self, "last_bc_at", None)           # BRAIN3: an 'Mm.' while they talked is this gap's filler -
        if kind == "ack" and bc is not None and self.clock() - bc < BC_GAP_S:   # never 'Mm.' then 'Mm, okay.'
            return None
        if kind == "hold":
            phrase = HOLD_PHRASE                         # STT-LATENCY: a 3 s wait gets it even without an ack
        else:
            if self.turns_since_ack < self.ack_every:    # STT-LATENCY: at most one turn in ack_every
                return None
            options = [p for p in ACK_PHRASES if p != self.last_ack and p in self.clips]
            options = self._fitting_clips(options, t)    # SARAH-ACKS 3/: which words only, never when
            if not options:
                return None
            import random
            phrase = (self.ack_rng or random).choice(options)
            self.last_ack = phrase
            self.turns_since_ack = 0
        if phrase is None or phrase not in self.clips:
            return None
        t[kind] = True
        t["filled"] = True
        self.turns_since_filler = 0
        self.last_clip_at = self.clock()                 # ACK-GUARD: no backchannel in this gap after it
        now, heard = self.clock(), self.heard_end()      # TIMING: when, against her audio's end and their last sound
        self._tl("fillers_after_caller_ms", round((now - t["end"]) * 1000))
        if heard is not None:
            self._tl("fillers_after_play_end_ms", round((now - heard) * 1000))
        return phrase

    def _fitting_clips(self, options: list, t: dict) -> list:
        """SARAH-ACKS 3/ (limits voice.react_filler, default robot calls only): of the clips the agent may play, the
        ones that fit what they said (acks.clip_for). Whether and when one plays is unchanged."""
        try:
            from . import acks
            s = self.session
            if not options or not acks.on(s, "react_filler"):
                return options
            last = next((x["text"] for x in reversed(s.transcript) if x["who"] == "ai"), None)
            return acks.clip_for(options, t.get("said"), last)
        except Exception:                                # noqa: BLE001 - the agent's own options
            return options

    def _tl(self, key: str, value) -> None:
        """TIMING: one number on the call's timeline (at most 40 a kind)."""
        tl = getattr(self, "tl", None)
        if tl is not None and len(tl.setdefault(key, [])) < 40:
            tl[key].append(value)

    def answer_chunk(self, chunk: str) -> str:
        """The reply's next piece on its way to the voice: marks the turn answered (no acknowledgement after this)
        and, after one played, drops the reply's own opening 'Got it.' / 'Okay.'."""
        t = self.turn
        if t is None or not chunk:
            return chunk
        first = not t.get("ready")
        t["ready"] = True
        if first:
            t["chunk_at"] = self.clock()                 # STT-LATENCY: words back -> first sentence = the model
        return self.reply_strip(chunk) if first and t.get("ack") else chunk

    def reply_strip(self, text: str) -> str:
        """After an acknowledgement clip: the reply's own opening reaction goes. SARAH-WORDS 8/ (limits
        voice.words_tidy, Ray's #22: 'Sure. Brilliant, thanks, ...', 'Right. Of course. Um, ...'): the clip is the
        turn's one opener - every reaction the reply opens with goes, an 'um' glued to it, and a filler line ('Sorry,
        I know that's a lot.'); the clip itself (TIMING / ACKS) is never changed."""
        try:
            on = self.session._switch("words_tidy", "robot")
        except Exception:                                # noqa: BLE001 - a bare test bridge: the old strip
            on = False
        if on:
            from . import words as wording
            return wording.after_clip(text)
        return strip_reaction(text)

    def answer_audio(self) -> None:
        """The voice's first audio of the reply (a TTS audio frame), for the timings."""
        t = self.turn
        if t is not None and t.get("ready") and "answer_at" not in t:
            t["answer_at"] = self.clock()
            st = turn_stages(t)                          # STT-LATENCY: one cheap line per turn, never words
            if st:
                log.info("turn: speech-to-text %s ms, model first sentence %s ms, voice first audio %s ms; caller "
                         "stopped -> answer %s ms", st.get("stt_ms"), st.get("llm_first_ms"), st.get("tts_first_ms"),
                         st.get("answer_ms"))

    def turn_summary(self) -> dict:
        """Per call: caller's last sound -> first audio (with / without an acknowledgement) and -> the real answer's
        audio, in ms (medians, worst, over the 0.7 s / 1.5 s targets). Never words."""
        turns = self.turn_log + ([self.turn] if self.turn and self.turn.get("heard") else [])

        def ms(t, k):
            return round((t[k] - t["end"]) * 1000) if k in t else None

        def med(v):
            v = sorted(x for x in v if x is not None)
            return v[len(v) // 2] if v else None
        first_ack = [ms(t, "first_at") for t in turns if t.get("ack")]
        first_plain = [ms(t, "first_at") for t in turns if not t.get("ack")]
        answer = [x for x in (ms(t, "answer_at") for t in turns) if x is not None]
        firsts = [x for x in first_ack + first_plain if x is not None]
        out = {"gap_turns": len(turns), "acks": sum(1 for t in turns if t.get("ack")),
               "holds": sum(1 for t in turns if t.get("hold")),
               "gap_first_audio_ack_ms_median": med(first_ack), "gap_first_audio_noack_ms_median": med(first_plain),
               "gap_first_audio_ms_median": med(firsts), "gap_first_audio_ms_max": max(firsts) if firsts else None,
               "gap_first_audio_over_700": sum(1 for x in firsts if x > 700),
               "gap_silence_over_3000": sum(1 for x in firsts if x > 3000),
               "gap_answer_audio_ms_median": med(answer), "gap_answer_audio_ms_max": max(answer) if answer else None,
               "gap_answer_audio_over_1500": sum(1 for x in answer if x > 1500)}
        stages = [turn_stages(t) for t in turns]         # STT-LATENCY: where the gap goes
        for k in ("stt_ms", "llm_first_ms", "tts_first_ms", "ahead_lead_ms", "answer_ms"):
            out[f"{k}_median"] = med([x.get(k) for x in stages])
        answers = sorted(x["answer_ms"] for x in stages if x.get("answer_ms") is not None)
        if answers:                                      # LATENCY: the target is a median <= 1.2 s, p90 <= 1.6 s
            out["answer_ms_p90"] = answers[min(len(answers) - 1, (len(answers) * 9) // 10)]
        jl = getattr(self, "join_log", None) or []
        if jl:                                           # LATENCY3: [ms the reaction waited, 1 = said with the next
            out["reaction_waits"] = [[ms, int(ok)] for ms, ok, _ in jl[:20]]     # sentence / 0 = alone]
            out["reaction_wait_ms_total"] = sum(ms for ms, ok, _ in jl if not ok)  # time lost waiting in vain
        nat = getattr(self, "nat", None)
        whisper = resolve_stt(nat.get("stt_model") if isinstance(nat, dict) else None)
        out["stt_model"] = stt_model_used(getattr(self, "hearing", None), whisper)
        out["stt_whisper_model"] = whisper               # the backup (it hears a turn the hosted service missed)
        return {k: v for k, v in out.items() if v is not None}

    def caller_started(self) -> None:
        """The VAD hears the caller. While Sarah speaks this is a barge-in: Pipecat cuts her audio (interruptions on,
        VAD start <= 0.2 s -> within ~300 ms) and the rest of the reply is dropped here."""
        self.backchannel.caller_started()
        self.q["segments"] += 1
        self._caller_from = self.clock()
        if self.sarah_audible(tail=0.0):                 # PHANTOM: her audio at the phone (not after a barge-in)
            if getattr(self, "_opening_live", False) and getattr(self, "reopen", None) is None and not self.machine:
                self.reopen = {"at": self._caller_from, "segs": self.vad_segments}   # TIMING5: the opening, cut
            self.q["barge_ins"] += 1
            # BRAIN 17 Dec: about how much of what she was saying went out before the cut (her audio time since this
            # reply's first audio, at a slow speaking rate: never more than they heard) - the model's history holds
            # only that part, not the whole reply as if heard
            start = self._reply_start()
            heard = (int(max(0.0, self._caller_from - start) * HEARD_WORDS_PER_S) if start is not None else None)
            if self._sarah_from is not None:             # her audio is cut here
                self.q["sarah_talk"] += max(0.0, self._caller_from - self._sarah_from)
                self._sarah_from = None
            self.cut = True                              # at once: the reply being written stops at its next chunk
            self.speaking = False
            (self.defer or (lambda fn: fn()))(lambda: self.session.interrupted(heard_words=heard))   # off the loop

    def caller_stopped(self) -> None:
        """The voice-activity detector says the caller finished speaking (the gap is measured from here)."""
        self.heard_at = self.clock()
        if self._caller_from is not None:
            self.q["caller_talk"] += max(0.0, self.heard_at - self._caller_from)
            self._caller_from = None
        self.backchannel.caller_stopped()
        self.latency.stopped()

    def audio_started(self) -> None:
        self._bot_stop_seen = False                      # TIMING2: a new run of her audio (any pending 'stopped' is off)
        now = self.clock()
        if self.q["first_audio_at"] is None:
            self.q["first_audio_at"] = now
        if self._gap_from is not None and getattr(self, "play_end", None) is None:   # TIMING: else Playout times it
            self.q["reply_gaps"].append(round(now - self._gap_from, 2))   # caller stopped -> her reply's 1st audio
            self._gap_from = None
        self._sarah_from = now
        if getattr(self, "reply_audio_from", None) is None:
            self.reply_audio_from = now                  # BRAIN: the first audio of what she says now
        self.speaking = True
        self.spoke = True
        self.quiet_from = None
        if self.first_word_ms is None and self.media_at is not None:
            self.first_word_ms = round((self.clock() - self.media_at) * 1000)
        t = self.turn
        if t is not None and t.get("heard") and "first_at" not in t and getattr(self, "play_end", None) is None:
            t["first_at"] = self.clock()
        self.latency.first_audio()

    def tts_sentence(self) -> None:
        """A new TTS run (one sentence) starts: its audio is kept apart (pitch per sentence, after the call)."""
        segs = getattr(self, "tts_segments", None)
        if segs is not None and (not segs or segs[-1][1]):
            segs.append([0, bytearray()])
        self._tts_mark()

    def tts_text_in(self, text: str) -> None:
        """SARAH-VOICE: a word the voice spoke (Pipecat's TTSTextFrame, from the voice's own word timings; v4 gives its
        tags back as words): the run's first tag is its delivery label, the rest are counted as words."""
        segs = getattr(self, "tts_segments", None)
        if not segs or not isinstance(getattr(self, "tts_labels", None), dict):
            return
        i, t = len(segs) - 1, str(text or "").strip()
        m = re.fullmatch(r"\[([a-z ]{2,30})\]", t, re.IGNORECASE)
        if m:
            self.tts_labels.setdefault(i, " ".join(m.group(1).lower().split()))
        elif t:
            self.tts_words[i] = self.tts_words.get(i, 0) + len(re.findall(r"[A-Za-z0-9']+", t))

    def _tts_mark(self) -> None:
        """SARAH-VOICE: the TTS run's reply = how many caller segments came before it (runs with the same mark are
        sentences of one reply: the silence between them is her pause between sentences)."""
        segs, marks = getattr(self, "tts_segments", None), getattr(self, "tts_marks", None)
        if not segs or marks is None:
            return
        q = getattr(self, "q", None) or {}
        del marks[len(segs):]
        marks.extend([None] * (len(segs) - len(marks)))
        marks[len(segs) - 1] = q.get("segments", 0)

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
            self._tts_mark()
        segs[-1][0] = rate
        segs[-1][1] += audio
        self._tts_bytes += len(audio)

    def bot_stopped(self) -> None:
        """Pipecat's BotStoppedSpeakingFrame: all her audio is handed over - not yet played (Asterisk plays it at real
        time). Pipecat's own talk time and how far ahead of the phone this came are kept; the turn-taking waits for
        audio_stopped (the Bridge calls it at the playout clock's end)."""
        if self._sarah_from is not None:
            self.q["sarah_talk"] += max(0.0, self.clock() - self._sarah_from)
            self._sarah_from = None
        self.speaking = False
        now, heard = self.clock(), self.heard_end()
        if heard is not None:                            # TIMING: how far ahead of the phone Pipecat's 'stopped' was
            self._tl("bot_stop_early_ms", round(max(0.0, heard - now) * 1000))
        self._bot_stop_seen = True

    def audio_stopped(self) -> None:
        """Her audio has finished playing at the phone (TIMING2: the Bridge calls this at the playout clock's end after
        Pipecat's 'bot stopped'; without one - tests, a transport with no clock - it is Pipecat's 'stopped' itself)."""
        if not getattr(self, "_bot_stop_seen", False):
            self.bot_stopped()
        self._bot_stop_seen = False
        now, heard = self.clock(), self.heard_end()
        pe = getattr(self, "play_end", None)
        if pe is not None:                               # TIMING2: 'she stopped' against Asterisk's real end (~0)
            self._tl("stopped_vs_play_end_ms", round((now - pe) * 1000))
        if not self.caller_talking:                      # OPENING-FIX: she finished; waiting for an answer from now
            # TIMING 17 Dec (call 9): from when the callee has HEARD her finish - not when Pipecat handed it over
            self.quiet_from = max(now, heard) if heard is not None else now
            if heard is not None:
                self._tl("timer_start_vs_play_end_ms", round((self.quiet_from - heard) * 1000))

    def backchannel_due(self) -> str | None:
        """'Mm.' / 'Yeah.' while the caller has been talking a while (not while Sarah speaks, never on hold). BRAIN3:
        never in a gap that already had its acknowledgement / holding line, never while their words say 'not
        interested' / 'bye' / 'no thanks'."""
        if self.speaking or self.session.done or self.on_hold is not None:
            return None
        t = self.turn or {}
        if (t.get("filled") and not t.get("ready")) or self.ending_heard():
            return None
        if not self.voice_on():                          # ACK-GUARD: only while their voice really goes on - never
            return None                                  # in the silence Smart Turn holds after their last word
        clip = getattr(self, "last_clip_at", None)       # ACK-GUARD: never 'Mm, okay.' then 'Mm.' in one gap
        if clip is not None and self.clock() - clip < BC_GAP_S:
            return None
        bc = self.backchannel.due()
        if bc:
            self.last_bc_at = self.clock()
        return bc

    def tick(self) -> tuple[str, bool] | None:
        """Once a second: the 5-minute cap and 'Goodbye.' after 15 s of silence following the close (session.tick).
        On hold: silence (never a line over hold music), and the call ends after HOLD_MAX_S."""
        if self.on_hold is not None:
            if self.clock() - self.on_hold < HOLD_MAX_S or self.session.done:
                return None
            self.held_s += self.clock() - self.on_hold
            self.on_hold = None
            self.session.add_metrics({"held_s": round(self.held_s)})
            self.session._end("held_too_long")
            return "", True
        return self.still_there() or self.session.tick()

    def still_there(self) -> tuple[str, bool] | None:
        """OPENING-FIX 17 Dec (Ray's prompt, 14:44): the caller has said nothing for still_there_s since Sarah
        finished speaking -> 'Hello? You still there?' (script.STILL_THERE), at most STILL_THERE_MAX times a call;
        silence again after the last one -> the close and goodbye, and the call ends. Never on hold, never in the
        first MEDIA_GRACE_S after MEDIA_START, never while either side talks, never while a reply is on its way
        (an acknowledgement is part of a turn), never after the close or the goodbye.
        TIMING 17 Dec (call 9: it came ~3 s after the opening had finished playing, because the silence was timed
        from when Pipecat handed the audio over): the silence runs from when the callee HEARD her finish (Playout);
        before the caller has said anything at all it is asked once only - silence after it is the close."""
        from . import script
        s = self.session
        if (self.quiet_from is None or self.on_hold is not None or self.speaking or self.caller_talking
                or s.done or s._closing() or self.media_at is None or getattr(self, "reopen", None) is not None):
            return None                                  # (TIMING5: the cut opening is said again first)
        now, heard = self.clock(), self.heard_end()
        silent_from = max(self.quiet_from, heard) if heard is not None else self.quiet_from
        if now - self.media_at < MEDIA_GRACE_S or now - silent_from < self.still_there_s:
            return None
        t = self.turn
        if t is not None and t.get("heard") and not t.get("ready"):
            return None                                  # their words are being answered (or acknowledged)
        self.quiet_from = None                           # set again once this line has been said
        self._opening_live = False
        self.reply_audio_from = None                     # BRAIN: a new line from her (for a barge-in's estimate)
        self.reply_heard_from = None
        self._tl("still_there_after_silence_ms", round((now - silent_from) * 1000))
        if heard is not None:
            self._tl("still_there_after_play_end_ms", round((now - heard) * 1000))
        # TIMING2 17 Dec (CALL-TEST bench: 'Hello?' then silence got 'still there?' twice): a bare greeting ('Hello?',
        # 'Yes?') is not engaging - only words beyond it allow the second one
        engaged = s.engaged() if hasattr(s, "engaged") else s.turns > 0
        # BRAIN2 17 Dec (robot calls #12, #15: 'Okay, that's fine. Thanks.' - 'Bye.' lost - then 'still there?' twice
        # and no close at all): silence after their wrap-up and her check means they've gone - the close now
        wrapped = bool(getattr(s, "wrapped_up", None) and s.wrapped_up())
        # SARAH-FLOW (robot #179 T5, #218 T5: 'Hello? You still there?' twice word for word on a dead line, judged a
        # repeated line / loop): silence straight after her 'still there?' is the close - never the same line again
        last = s.transcript[-1] if getattr(s, "transcript", None) else None
        dead = bool(last and last.get("who") == "ai" and str(last.get("note") or "").startswith("silence: still there"))
        if not wrapped and not dead and self.still_there_count < (STILL_THERE_MAX if engaged else 1):
            self.still_there_count += 1
            s._say("ai", script.STILL_THERE, note="silence: still there?")
            return script.STILL_THERE, False
        text = script.close_and_bye(s.ctx.limits)        # BRAIN2: Ray's close ends 'Thanks, bye.' - never twice
        if getattr(s, "close_heard", None) and s.close_heard():   # SARAH-FLOW (#20): heard once - 'Goodbye.' only
            text = script.GOODBYE
        busy = wrapped and bool(getattr(s, "busy_wrapped", None) and s.busy_wrapped())
        if busy:                                         # SARAH-FLOW: they can't talk - she lets them go
            text = f"{script.LET_GO} {text}"
        s._say("ai", text, note="close: no answer after 'still there?'" if not wrapped else
               "close: silence after they said they can't talk" if busy else "close: silence after they wrapped up")
        s._end("talked" if s.turns else "no_conversation")
        return text, True

    # ---- HUMAN-A: machines by their words; hold / put through
    def voicemail_greeting(self, text: str) -> bool:
        """The caller's words are an answering machine's greeting ('leave a message', 'after the tone'; 'not
        available' only as the very first thing heard, and never with a person's offer 'can I take a message?')."""
        if self.machine or self.session.done:
            return False
        said = " ".join(str(text or "").split())
        if HUMAN_OFFER.search(said):
            return False
        if VOICEMAIL_WORDS.search(said):
            return True
        return self.transcripts <= 1 and bool(NOT_AVAILABLE.search(said)) and len(said.split()) >= 6

    def machine_heard(self) -> str:
        """A machine answered (its greeting's words): hang up - with the voicemail first only when
        voice.leave_voicemail is on."""
        self.machine, self.machine_by = True, "transcript"
        self.on_hold = None
        return self.machine_hangup()

    def machine_hangup(self) -> str:
        """The words before hanging up on an answering machine: Ray's approved voicemail (name, reason, how to reach
        us) when voice.leave_voicemail is on; '' (hang up at once, outcome 'voicemail', no message left) when off."""
        if self.leave_voicemail:
            self.voicemail_left = True
            return self.session.voicemail()
        self.session._say("ai", "", note="answering machine: hung up, no message left (voice.leave_voicemail off)")
        self.session._end("voicemail")
        return ""

    def after_machine(self, text: str) -> None:
        """Words after a machine decision that sound like a person ('Hello?', a short question): counted, so a
        wrong machine decision shows in the report."""
        from . import script
        said = " ".join(str(text or "").split())
        if self.machine and said and not VOICEMAIL_WORDS.search(said) and (
                script.just_greeting(said) or len(said.split()) <= 6 or said.endswith("?")):
            self.human_after_machine += 1

    def hold_turn(self, text: str) -> tuple[str, bool] | None:
        """Hold / put through (runs on the call's lane: it writes the transcript). (words, end) to say - '' says
        nothing - or None: an ordinary turn.
        SARAH-GATEKEEPER 18 Dec (limits voice.gatekeeper, default on): the real calls' hold phrases too ('let me check
        if she's in', 'hang on', 'I'll put you on hold' - 4,943 of 14,412 were 'let me check'; real holds last ~10 s
        median, so the 6 s still-there went out over them); never a hold when the same line asks who she is; the same
        person back ('Hi, sorry, she's in a meeting, can I take a message?', 'Hello? You still there?') is answered,
        never given the opening again; a bare 'Hello?' is a new person only after a transfer; back with another
        'hold on / I'll put you through' is on hold again."""
        from . import gatekeeper, script
        said = " ".join(str(text or "").split())[:600]
        sw = getattr(self.session, "_switch", None)
        gk = bool(sw("gatekeeper", True)) if callable(sw) else True

        def asks_hold(t: str) -> bool:
            return gatekeeper.hold_ask(t, HOLD_ASK) if gk else bool(HOLD_ASK.search(t))

        def go_on_hold(note: str) -> tuple[str, bool]:
            self.session._say("them", said)
            self.session._say("ai", HOLD_OK, note=note)
            self.on_hold = self.clock()
            self.hold_transfer = gatekeeper.transfer(said)
            self.holds = getattr(self, "holds", 0) + 1
            return HOLD_OK, False

        if self.on_hold is None:
            if not said or not asks_hold(said) or self.session.done or script.wants_out(said):
                return None
            return go_on_hold("asked to hold: silent until someone speaks")
        if HOLD_NOISE.search(said):                      # music, a recorded queue message: silence
            return "", False
        if gk and self.clock() - self.on_hold <= gatekeeper.HOLD_TAIL_S and \
                gatekeeper.hold_tail(said, bool(getattr(self, "hold_transfer", False)), NEW_PERSON):
            self.session._say("them", said, note="on hold: the rest of their hold line")   # GATEKEEPER 6 (robot
            self.hold_transfer = bool(getattr(self, "hold_transfer", False)) or gatekeeper.transfer(said)   # #366,
            return "", False                             # #367): never an answer into the hold
        self.held_s += self.clock() - self.on_hold
        self.on_hold = None
        words = said.split()
        fresh = (gatekeeper.new_person(said, bool(getattr(self, "hold_transfer", False)), NEW_PERSON) if gk else
                 bool(NEW_PERSON.search(said)) and len(words) <= 12)
        if fresh and not script.asks_if_human(said):
            self.session._say("them", said)              # someone new picked up: who she is, again (disclosure)
            text2 = script.opening(self.session.briefed())
            self.session._say("ai", text2, note="opening said again after being put through")
            return text2, False
        if gk and asks_hold(said) and not self.session.done and not script.wants_out(said):
            return go_on_hold("asked to hold again: silent until someone speaks")   # 'She's free, I'll put you
        return None                                      # the same person back: an ordinary turn      # through.'

    def heard_stream(self, text: str):
        """The caller's words -> yields (sentence to speak now, end); stops at a barge-in."""
        self.cut = False
        if not str(text or "").strip():
            self.q["stt_empty"] += 1                     # speech-to-text gave nothing back for what it heard
            return
        self.q["transcripts"] += 1
        self.latency.heard()
        heard = None                                     # SARAH-HEARING: how sure the hearing is of these words
        try:
            src = getattr(self, "hearing", None)
            src = src if src is not None else getattr(self, "whisper_heard", None)   # SARAH-HEARING 4/: whisper's
            heard = src.doubt_for(text) if src is not None else None
        except Exception:                                # noqa: BLE001 - the text rules decide
            heard = None
        gen = self.session.hear_stream(text, filler=self.fillers.pick(self.session.turns + 1),
                                       **({"heard": heard} if heard else {}))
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
                 "still_there_count": self.still_there_count or None,
                 "pre_open_heard": self.pre_open_heard or None,
                 "turn_detector": self.turn_detector,
                 **self.turn_metrics(),
                 **self.latency.summary(int(self.nat["first_audio_target_ms"]))}
        if self.gaps:
            extra.update({"turn_gap_s": round(sum(self.gaps) / len(self.gaps), 2),
                          "turn_gap_max_s": round(max(self.gaps), 2)})
        extra.update(self.quality())
        extra.update(self.playout_metrics())             # PLAYOUT: her real talk time, flushes, the hang-up's wait
        extra.update(self.timeline_metrics())            # TIMING: the opening and every silence timer, as heard
        extra.update({k: v for k, v in (("reopens", getattr(self, "reopens", 0) or None),              # TIMING5
                                        ("carry_ons", getattr(self, "carry_ons", 0) or None),          # TIMING4
                                        ("carry_released", getattr(self, "carry_released", 0) or None),   # no words
                                        ("carry_yields", getattr(self, "carry_yields", 0) or None),
                                        ("over_yields", getattr(self, "over_yields", 0) or None),  # SARAH-INTERRUPT
                                        ("resumes", getattr(self, "resumes", 0) or None),          # SARAH-INTERRUPT
                                        ("stall_resumes", getattr(self, "stall_resumes", 0) or None),   # LEAD #26
                                        ("split_dropped", getattr(self, "split_dropped", 0) or None),   # TIMING3
                                        ("held_for_caller_ms", getattr(self, "held_for_caller_ms", None) or None))
                      if v is not None})
        extra.update(self.hearing_metrics())
        self.session.add_metrics(extra)
        self.judge_test_call()                           # SARAH-CALIBRATE 7: after everything above is stored

    def judge_test_call(self) -> None:
        """SARAH-CALIBRATE 7: a call to Ray's test phone scores itself on the robots' naturalness judge, in the
        background (robot_natural.after_call: switch voice.score_test_calls, its own $1 a day; robots are scored
        already). Never on the call's path, never raises."""
        try:
            s = self.session
            if s.ray_test_phone():
                from .robot_natural import after_call_async
                after_call_async(s.ctx, s.call_id)
        except Exception as e:                           # noqa: BLE001 - a score never breaks the end of a call
            log.warning("test-call judge: %s", type(e).__name__)

    def turn_metrics(self) -> dict:
        """SMART-TURN: how quickly turns ended (the caller's last sound -> the turn over), and how often Smart Turn
        held a mid-sentence pause / a turn ended on the silence cap."""
        out = {}
        if self.eot_ms:
            xs = sorted(self.eot_ms)
            out["eot_ms_median"] = xs[len(xs) // 2]
            out["eot_ms_max"] = xs[-1]
        g = self.turn_gate
        if g is not None:
            out["smart_holds"] = g.holds or None
            if getattr(g, "open_waits", 0):              # SARAH-INTERRUPT lesson 8: open words waited out
                out["open_waits"] = g.open_waits
            out["smart_timeouts"] = g.timeouts or None
            for k, v in (("smart_soft_holds", getattr(g, "soft_holds", 0)),      # TIMING4: unsure 'finished' waits
                         ("smart_soft_saves", getattr(g, "soft_saves", 0)),      # ... after which they carried on
                         ("smart_probs", list(getattr(g, "probs", []) or []))):
                if v:
                    out[k] = v
            if getattr(g, "quick_ends", 0):              # LATENCY: turns a whole short answer ended early
                out["short_answer_ends"] = g.quick_ends
            if getattr(g, "greet_ends", 0):              # SARAH-TIMING: greetings ended on greet_pause_s
                out["greet_ends"] = g.greet_ends
        return out

    def hearing_metrics(self) -> dict:
        """DEEPGRAM-STT: which speech-to-text heard this call (scribe / deepgram / whisper, and why not a hosted one);
        the hosted service's audio seconds -> spend (provider 'scribe' / 'deepgram')."""
        h = getattr(self, "hearing", None)
        if h is None:
            ch = getattr(self, "stt_choice", None) or {}
            return {"stt_provider": "whisper", **({"stt_why": ch["why"]} if ch.get("why") else {})}
        out = h.metrics()
        try:
            from . import hearing
            cost = hearing.record_spend(self.session.ctx, h.sent_s, call_id=self.session.call_id, provider=h.provider,
                                        premium=getattr(h, "premium", 1.0))      # HEARING-VOCAB: keyterms +20%
            if getattr(h, "second_s", 0):                # HEARING-10: the second listens (Scribe batch)
                cost += hearing.record_spend(self.session.ctx, h.second_s, call_id=self.session.call_id,
                                             provider=h.provider, usd_h=hearing.BATCH_USD_H)
            if cost:
                out["stt_usd"] = cost
        except Exception as e:                           # noqa: BLE001 - spend never breaks the call's close
            log.warning("speech-to-text: %s spend not recorded (%s)", h.provider, type(e).__name__)
        return out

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
        played = getattr(self, "play_s", 0.0)            # PLAYOUT: Pipecat's Bot*Speaking count only how long audio
        if played > 0:                                   # took to hand over (call 9: 1.4 s); the audio's own length
            out["bot_frames_talk_s"], out["sarah_talk_s"] = out["sarah_talk_s"], round(played, 1)   # is her talk
            q["sarah_talk"] = played
        try:
            from .naturalness import tts_choice
            ch = tts_choice(self.nat)
            out["tts_provider"] = ch["provider"]
            used = getattr(self, "voice_used", None) or {}           # VOICE-KEY: what really spoke, not the config
            out["tts_model"] = used.get("tts_model") or str(self.nat.get(f"{ch['provider']}_model") or ch["provider"])
            for k in ("tts_voice", "tts_fallback"):
                if used.get(k):
                    out[k] = used[k]
        except Exception:                                # noqa: BLE001 - a measurement never breaks a call
            pass
        try:                                             # HUMAN-D3: next to Erica's numbers (after the call, here)
            from .liveliness import benchmarks
            ai = [str(t.get("text") or "") for t in self.session.transcript if t.get("who") == "ai"]
            out.update(benchmarks(q["reply_gaps"], ai, q["sarah_talk"], getattr(self, "tts_segments", None),
                                  getattr(self, "tts_marks", None)))
            from .liveliness import pitch_resets         # SARAH-VOICE lesson 7: does her tune start afresh
            out.update(pitch_resets(getattr(self, "tts_segments", None), getattr(self, "tts_marks", None)))
            from .liveliness import by_delivery          # SARAH-VOICE: pitch movement and pace per delivery
            per = by_delivery(getattr(self, "tts_segments", None), getattr(self, "tts_labels", None),
                              getattr(self, "tts_words", None))
            if per:
                out["delivery"] = per
        except Exception:                                # noqa: BLE001 - a measurement never breaks a call
            pass
        self.tts_segments, self.tts_marks = [], []       # the audio copy is dropped: never stored
        self.tts_labels, self.tts_words = {}, {}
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
    try:                                                 # SARAH-VOICE: her pace / pauses off real people's
        from .liveliness import pace_gaps
        p.extend(pace_gaps(m))
    except Exception:                                    # noqa: BLE001 - a measurement never breaks a call
        pass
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
    from .voicelock import gate_why
    n = 0
    down = gate_why(ctx)                                 # VOICE-LOCK: Sarah's voice can't speak -> no call starts
    for c in ctx.db.all("SELECT v.id, v.token, v.consent_id, k.number FROM voice_calls v JOIN call_consent k ON "
                        "k.id=v.consent_id WHERE v.transport='sip' AND v.state='dialing' AND v.provider_ref='queued' "
                        "ORDER BY v.id"):
        if down:                                         # queued just before the voice went: skipped, not an attempt
            ctx.db.execute("UPDATE voice_calls SET state='failed', outcome='failed', ended_at=datetime('now') "
                           "WHERE id=?", (c["id"],))
            ctx.db.execute("UPDATE call_consent SET attempts=MAX(attempts-1, 0) WHERE id=?", (c["consent_id"],))
            ctx.db.log_event("voice_call_skipped", None, "voice", {"call": c["id"], "why": down[:160]})
            continue
        from . import brain                              # BRAIN 18 Dec: Opus writes the firm's brief first (in the
        if brain.hold(ctx, c):                           # background; the dial waits at most voice.brain.hold_s)
            continue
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


def prepare_opening(ctx, call_id: int, llm=None, spawn=None) -> str | None:
    """Best effort: the model's opening for this call, ready before it is answered (never stops the dialler).
    LATENCY 17 Dec: with the classic opening (no model call while it rings), the call's system prompt is pre-warmed into the API's cache and the model's connection opened while it rings (limits
    voice.llm_prewarm, default on) - in the background, so the dialler never waits."""
    try:
        s = CallSession(ctx, call_id, llm=llm)
        text = s.prepare_opening()
        natural = s.opening_style() == "natural"         # its model call wrote the cache already
    except Exception as e:                               # noqa: BLE001
        log.warning("opening not prepared: %s", type(e).__name__)
        return None
    try:
        on = str(ctx.limits.get("voice", "llm_prewarm", default=True)).strip().lower() not in ("false", "off", "0")
    except Exception:                                    # noqa: BLE001
        on = True
    if not natural and on:
        def warm():
            try:
                got = s.prewarm()
                log.info("model pre-warmed while ringing: %s", {k: v for k, v in (got or {}).items()} or "failed")
            except Exception as e:                       # noqa: BLE001 - a warm-up never stops a call
                log.warning("model pre-warm: %s", type(e).__name__)
        if spawn is None:
            import threading
            threading.Thread(target=warm, name="model-prewarm", daemon=True).start()
        else:
            spawn(warm)
    return text


def dialler_round(ctx) -> None:
    """One round of the dialler (a worker thread: each thread has its own database connection)."""
    heartbeat(ctx)
    try:                                                 # LOOPBACK-SCALE: a real call always comes first - robot
        from . import loopback                           # calls on the line are hung up when one is queued
        loopback.preempt(ctx)
    except Exception as e:                               # noqa: BLE001 - never stops the real dialler
        log.warning("robot test calls (yield): %s", type(e).__name__)
    dial_queued(ctx)
    follow_lines(ctx)                                    # TC1: why a call never rang, and free the lock at once
    try:                                                 # LOOPBACK: robot test calls, only when no real call is on
        from . import loopback
        loopback.dial_round(ctx)
    except Exception as e:                               # noqa: BLE001 - never stops the real dialler
        log.warning("robot test calls: %s", type(e).__name__)
    try:                                                 # HEARING-10: the hearing bench, when asked (background)
        from . import hearbench
        hearbench.poll(ctx)
    except Exception as e:                               # noqa: BLE001 - never stops the real dialler
        log.warning("hearing bench: %s", type(e).__name__)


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
def replay_frames(audio: bytes, size: int) -> list[bytes]:
    """TIMING5: a barge-in's replayed start, cut into frames of the line's own size (the last one may be shorter)."""
    size = max(2, int(size) // 2 * 2)
    return [audio[i:i + size] for i in range(0, len(audio), size)] or [audio]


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
    AggregatedTextFrame = getattr(F, "AggregatedTextFrame", None)            # SARAH-VOICE lesson 7: one utterance
    LLMFullResponseStartFrame = getattr(F, "LLMFullResponseStartFrame", None)   # a reply (older Pipecat: none -
    LLMFullResponseEndFrame = getattr(F, "LLMFullResponseEndFrame", None)       # a TTSSpeakFrame a sentence)
    try:
        from pipecat.utils.text.base_text_aggregator import TextType
    except ImportError:                                  # pragma: no cover - older Pipecat
        TextType = None
    can_flow = None not in (AggregatedTextFrame, LLMFullResponseStartFrame, LLMFullResponseEndFrame, TextType)
    from pipecat.pipeline.pipeline import Pipeline
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

    from . import script
    from .naturalness import pipeline_settings
    ps = pipeline_settings(cfg)
    # 'the caller started / stopped speaking': the older names, and Pipecat 1.x's VADProcessor frames
    started = tuple(c for c in (getattr(F, "UserStartedSpeakingFrame", None),
                                getattr(F, "VADUserStartedSpeakingFrame", None)) if c)
    stopped = tuple(c for c in (getattr(F, "UserStoppedSpeakingFrame", None),
                                getattr(F, "VADUserStoppedSpeakingFrame", None)) if c)
    speaking = getattr(F, "UserSpeakingFrame", None)     # VADProcessor: 'still talking', ~every 0.2 s
    interim = getattr(F, "InterimTranscriptionFrame", None)   # LATENCY: Scribe's partial words while they talk
    # an acknowledgement clip goes out as voice audio + 'voice stopped' (so the output marks Sarah speaking, then
    # stopped once Asterisk has played it); Watch tells it apart from the answer's own audio
    tts_audio = getattr(F, "TTSAudioRawFrame", None)
    tts_stopped = getattr(F, "TTSStoppedFrame", None)
    clip_cls = type("AckAudio", (tts_audio,), {}) if tts_audio is not None else getattr(F, "OutputAudioRawFrame")

    tts_started = getattr(F, "TTSStartedFrame", None)     # HUMAN-D3 (tts_audio is above)
    tts_text = getattr(F, "TTSTextFrame", None)           # SARAH-VOICE: the words (and v4 tags) the voice spoke

    class Tap(FrameProcessor):
        """HUMAN-D3: keeps a copy of Sarah's own TTS audio (bytes appended, nothing measured here: after the call)."""
        async def process_frame(self, frame, direction: FrameDirection):
            await super().process_frame(frame, direction)
            if tts_started and isinstance(frame, tts_started):
                bridge.tts_sentence()
            elif tts_audio and isinstance(frame, tts_audio):
                bridge.tts_audio_in(getattr(frame, "audio", b""), getattr(frame, "sample_rate", 0))
            elif tts_text and isinstance(frame, tts_text):
                bridge.tts_text_in(getattr(frame, "text", ""))
            await self.push_frame(frame, direction)

    class Bridge(FrameProcessor):
        async def process_frame(self, frame, direction: FrameDirection):
            await super().process_frame(frame, direction)
            if started and isinstance(frame, started):
                bridge.partial = None                    # LATENCY: a new turn (Smart Turn passes only a fresh start)
                bridge.partial_seen = None               # BRAIN3: this turn's words start afresh
                (bridge.defer or (lambda fn: fn()))(lambda: bridge.session.cancel_ahead("new_turn"))
                had = bridge.carry
                if bridge.vad_started(wait=speaking is not None):
                    await interrupt(self, bridge)                # HUMAN-A: a barge-in really stops her audio now
                elif had is None and bridge.carry is not None:
                    await interrupt(self, bridge)        # TIMING4: they carry on - nothing of hers queued plays
            elif speaking is not None and isinstance(frame, speaking):
                if bridge.vad_speaking():                # the caller kept talking over her: stop
                    await interrupt(self, bridge)
                elif bridge.yield_over_caller():         # SARAH-INTERRUPT: she began over them; they go on: yield
                    await interrupt(self, bridge)
            elif stopped and isinstance(frame, stopped):
                bridge.vad_stopped()
                bridge.start_ahead()                     # LATENCY: the model starts on the partial words now
            elif interim is not None and isinstance(frame, interim):
                bridge.partial_words(getattr(frame, "text", ""))
            elif isinstance(frame, BotStartedSpeakingFrame):
                _cancel_played()
                bridge.audio_started()
            elif isinstance(frame, BotStoppedSpeakingFrame):
                bridge.bot_stopped()                     # TIMING2: handed over - 'stopped' once the phone played it
                _cancel_played()
                played["task"] = asyncio.create_task(stop_when_played())
            elif is_media_start(frame):                  # passed on below: the output transport needs it too
                bridge.media_started()
            if isinstance(frame, TranscriptionFrame):
                bridge.transcripts += 1
                frame.text = bridge.fix_words(frame.text)    # HEARING-VOCAB: 'containers' -> 'contractors' (in context)
                loop = asyncio.get_running_loop()
                if bridge.screen_words(frame.text) or bridge.split_repeat(frame.text):
                    # PHANTOM: her own voice coming back / line noise; TIMING3: a split sentence's end, already heard
                    if bridge.carry_settled() == "again":    # TIMING4: she yielded for nothing: answer it again
                        answer_soon(self, "", rejoin=True)
                    else:                                # SARAH-INTERRUPT: stopped by a sound that was no turn -
                        rest = await loop.run_in_executor(bridge.lane, bridge.resume_after_false_stop, frame.text,
                                                          True)
                        if rest:                         # she picks up her line
                            await self.push_frame(TTSSpeakFrame(rest))
                    return
                if script.says_goodbye(frame.text) and (bridge.speaking or bridge.sarah_audible()):
                    bridge.barge_in()                    # BRAIN2 (robot calls: 'Okay, that's fine, thanks.' / 'Bye.'
                    await interrupt(self, bridge)        # split - she pitched on over the goodbye): stop, then the
                                                         # close (session._fixed)
                if (bridge.turn or {}).get("over_sarah") and bridge.sarah_audible():
                    bridge.barge_in()                    # PHANTOM: an opt-out / 'are you a robot?' said over her
                    await interrupt(self, bridge)
                if bridge.machine:                       # HUMAN-A: the voicemail is being left; words that sound
                    bridge.after_machine(frame.text)     # like a person are counted (report: false machine rate)
                    return
                if bridge.voicemail_greeting(frame.text):    # a machine, by its greeting's words
                    if bridge.speaking:
                        await interrupt(self, bridge)
                    words = await loop.run_in_executor(bridge.lane, bridge.machine_heard)
                    if words:                            # the voicemail only when voice.leave_voicemail is on
                        await self.push_frame(TTSSpeakFrame(words))
                    await self.push_frame(EndFrame())
                    return
                if bridge.pre_open_words(frame.text):    # OPENING-FIX: their 'Hello?' before the opening - the
                    return                               # opening answers it
                if bridge.backchannel_only(frame.text):  # HUMAN-A: 'mm-hm' over her while she talks on: no reply
                    bridge.backchannels_heard += 1
                    return
                rest = await loop.run_in_executor(bridge.lane, bridge.resume_after_false_stop, frame.text, False)
                if rest:                                 # SARAH-INTERRUPT: a lone 'okay' stopped her: she picks up
                    await self.push_frame(TTSSpeakFrame(rest))
                    return
                held = await loop.run_in_executor(bridge.lane, bridge.hold_turn, frame.text)
                if held is not None:                     # hold / put through: 'Yes, of course.', silence, or the
                    if held[0]:                          # opening again for a new person
                        await self.push_frame(TTSSpeakFrame(held[0]))
                    return
                how, text = bridge.carry_text(frame.text)   # TIMING4: their sentence carrying on after a pause
                if how == "turn":
                    bridge.turn_heard(text)
                # the answer runs on its own (one at a time): the rest of a carried-on sentence is heard meanwhile
                answer_soon(self, text, rejoin=how == "rejoin")
                return
            await self.push_frame(frame, direction)

    turn_lock = asyncio.Lock()                          # TIMING4: one answer at a time (a kept first part's too)
    def answer_soon(proc, text, rejoin: bool = False) -> None:
        async def run():
            try:
                t = text
                if rejoin:                               # TIMING4: her answer to the first part dropped: one turn
                    t = await asyncio.get_running_loop().run_in_executor(bridge.lane, bridge.session.rejoin, t)
                    bridge.turn_heard(t)
                await answer(proc, t)
            except asyncio.CancelledError:
                raise
            except Exception as e:                       # noqa: BLE001 - never breaks the call
                log.warning("answer: %s", type(e).__name__)
        answers.add(asyncio.ensure_future(run()))
        for done in [x for x in answers if x.done()]:
            answers.discard(done)

    answers: set = set()

    async def answer(proc, text) -> None:
        """The caller's words (one turn) -> Sarah's answer, streamed to the voice."""
        loop = asyncio.get_running_loop()
        async with turn_lock:
            if not text:
                return
            fill = asyncio.create_task(fill_gap(proc, bridge.turn)) if bridge.clips else None
            q = asyncio.Queue()

            def produce():                           # the model streams in a thread; sentences come back here
                try:
                    for item in bridge.heard_stream(text):
                        loop.call_soon_threadsafe(q.put_nowait, item)
                finally:
                    loop.call_soon_threadsafe(q.put_nowait, None)
            fut = loop.run_in_executor(bridge.lane, produce)     # the call's lane: in order with its writes
            # HUMAN-B: whole sentences to the voice; a reaction ('Right.') goes with the first sentence;
            # HUMAN-A: answer_chunk drops a leading reaction after an acknowledgement clip (an emotion tag in
            # front stays in front)
            voice = getattr(tts, "leadbot_voice", None)
            utt = Utterance(proc.push_frame, voice, TTSSpeakFrame, (AggregatedTextFrame, LLMFullResponseStartFrame,
                                                                     LLMFullResponseEndFrame, TextType)
                            if can_flow else None)  # SARAH-VOICE lesson 7: one v4 utterance a reply
            speak, end_flow = utt.say, utt.end

            async def say(text):
                lead = re.match(r"\s*(?:\[(?!END\])[^\[\]]{1,40}\]\s*)?", text).group(0)
                chunk = text[len(lead):]
                if not (bridge.turn or {}).get("ready"):
                    await bridge.hold_for_caller()   # TIMING3: never start over them talking again
                    await bridge.hold_for_carry()    # TIMING4: ... nor before the rest of a carried-on sentence
                    if bridge.cut:                   # TIMING4: they carried on - this answer is dropped
                        return
                if bridge.cut:                       # TIMING5: cut off (a barge-in): none of the rest is said
                    return
                chunk = bridge.answer_chunk(chunk)   # no acknowledgement after this; no 'Got it. Got it.'
                if chunk:
                    bridge.note_said(chunk)          # PHANTOM: her echo of it is not the caller
                    await speak((lead.strip() + " " + chunk).strip())
            try:
                async def finish():
                    await end_flow()                     # SARAH-VOICE: the reply's utterance ends before the hang-up
                    if not bridge.cut:                   # TIMING5: a cut-off close is said again, never hung up on
                        await proc.push_frame(EndFrame())
                js = reaction_join_s(getattr(bridge, "nat", None))
                try:
                    await speak_turn(q, say, finish, cut=lambda: bridge.cut, join_s=js,
                                     voice=voice, on_join=bridge.reaction_joined,
                                     wait_fn=lambda: bridge.reaction_wait_s(js))   # SARAH-TIMING: none when late
                finally:
                    await end_flow()                     # SARAH-VOICE: the utterance ends with the reply
                if voice is not None:                # model + emotion tags spoken so far -> the call's metrics
                    m = voice.metrics()
                    (bridge.defer or (lambda fn: fn()))(lambda: bridge.session.add_metrics(m))
                await fut
            finally:
                if fill is not None:
                    fill.cancel()

    played = {"task": None}                             # TIMING2: the pending 'she stopped' (at the playout end)

    def _cancel_played() -> None:
        t = played["task"]
        if t is not None and not t.done():
            t.cancel()
        played["task"] = None

    async def stop_when_played() -> None:
        """TIMING2 17 Dec (CALL-TEST bench: the bridge's 'Sarah stopped speaking' came 0.6-1.2 s before her audio
        finished playing): Pipecat says 'bot stopped' once her audio is handed over; the bridge hears it when the
        phone has played it (the playout clock), so the silence timers and every 'she stopped' view are the caller's.
        A new 'bot started' first cancels it."""
        while True:
            w = bridge.until_played()
            if w <= 0:
                break
            await asyncio.sleep(min(w, 0.1))             # re-read: a barge-in's FLUSH_MEDIA ends it sooner
        bridge.audio_stopped()

    async def fill_gap(proc, turn) -> None:
        """HUMAN-A: nothing to say yet ACK_AT_S after the caller stopped -> a short acknowledgement clip; still
        nothing by HOLD_AT_S -> the holding line, once. Clips skip the TTS: they play at once."""
        ack_at = bridge.ack_due_s() if hasattr(bridge, "ack_due_s") else getattr(bridge, "ack_at", ACK_AT_S)
        for kind, at in (("ack", ack_at), ("hold", HOLD_AT_S)):   # SARAH-TIMING: sooner while a slow model thinks
            while bridge.turn is turn and bridge.due_in(at) > 0:   # TIMING: due_in moves while her audio plays
                await asyncio.sleep(min(0.25, bridge.due_in(at)))
            if bridge.turn is not turn or getattr(bridge, "voice_lost", None):   # CREDITS: no hold once the
                return                                   # voice is gone (the call is ending)
            phrase = bridge.gap_filler(kind)
            if phrase is None:                           # STT-LATENCY: no ack this turn -> still the 3 s hold line
                continue
            bridge.note_said(phrase)                     # PHANTOM: her echo of it is not the caller
            await proc.push_frame(clip_cls(audio=bridge.clips[phrase], sample_rate=AUDIO_RATE, num_channels=1))
            if tts_stopped is not None:
                await proc.push_frame(tts_stopped())
            # BRAIN 17 Dec: the caller heard it - so does the model (in front of this turn's reply, whose own leading
            # reaction answer_chunk drops after an acknowledgement); queued on the call's lane, after the reply
            (bridge.defer or (lambda fn: fn()))(
                lambda p=phrase, k=kind: bridge.session.clip_said(p, strip=bridge.reply_strip if k == "ack" else None))

    audio_in = getattr(F, "InputAudioRawFrame", None)

    class Ear(FrameProcessor):                           # HUMAN-A: the caller's line level (for the VAD's floor)
        async def process_frame(self, frame, direction: FrameDirection):
            await super().process_frame(frame, direction)
            if audio_in is not None and isinstance(frame, audio_in):
                level = dbfs(frame.audio)
                if len(bridge.levels) < 20000:
                    bridge.levels.append(level)
                bridge.audio_in(level)                   # TIMING: a voice starting holds the opening
            await self.push_frame(frame, direction)

    # PHANTOM 17 Dec (Ray's call 9): while Sarah's audio is audible at the phone the caller's line carries her own voice
    # back (echo); the VAD, Smart Turn and speech-to-text get silence instead - unless the caller clearly talks over her
    # (louder than her echo, kept up): then she stops and their words go on (hearing.EchoGuard / SegmentMeter)
    from . import hearing as _hearing
    # TIMING3: her own outgoing audio (Playout) -> the echo the line should carry now (EchoModel)
    bridge.echo_model = _hearing.EchoModel(clock=getattr(bridge, "clock", time.monotonic))
    guard = _hearing.EchoGuard(getattr(bridge, "echo", None), audible=lambda now: bridge.sarah_audible(now),
                               caller_talking=lambda: bool(getattr(bridge, "caller_talking", False)),
                               clock=getattr(bridge, "clock", time.monotonic),
                               confidence=_hearing.speech_scorer(AUDIO_RATE),   # TIMING2: speech, not a bang
                               model=bridge.echo_model,
                               relaxed=lambda now: bridge.carry is None and bridge.carry_window(now) == "playing",
                               caller_floor=bridge.caller_floor)   # SARAH-INTERRUPT: not a background voice
    try:                                                 # SARAH-INTERRUPT: their short words never learned as her echo
        guard.clean_echo = bool(bridge.session._switch("echo_ignores_caller_words", "robot"))
        guard.quick_yield = bool(bridge.session._switch("quick_yield_clear_line", "robot"))   # lesson 7
    except Exception:                                    # noqa: BLE001 - as before
        guard.clean_echo = guard.quick_yield = False
    bridge.guard = guard
    meter = _hearing.SegmentMeter(getattr(bridge, "echo", None), clock=getattr(bridge, "clock", time.monotonic))

    class EchoGuard(FrameProcessor):
        async def process_frame(self, frame, direction: FrameDirection):
            await super().process_frame(frame, direction)
            if audio_in is not None and isinstance(frame, audio_in) and direction == FrameDirection.DOWNSTREAM:
                pcm = getattr(frame, "audio", b"") or b""
                try:
                    out, barge = guard.frame(pcm, getattr(frame, "sample_rate", AUDIO_RATE))
                except Exception as e:                   # noqa: BLE001 - hearing as before beats no hearing
                    log.debug("echo guard: %s", type(e).__name__)
                    out, barge = pcm, False
                if barge:                                # a real barge-in: she stops now (Asterisk's queue too)
                    if guard.last_rule == "carry_on":    # TIMING4: they carried on as her answer began
                        bridge.start_carry("playing")
                    bridge.barge_in()
                    await interrupt(self, bridge)
                if out is not pcm:
                    if len(out) == len(pcm):
                        frame.audio = out                # her echo -> silence (same length: timing unchanged)
                    else:                                # the barge-in's start, replayed with this frame -
                        # TIMING5 (Ray's calls 13 / 14: his 'Hello?' over the opening stopped her but was never a
                        # turn): as frames of the line's own size, so the VAD judges it frame by frame (one long
                        # frame with a dip between syllables can leave its 'starting' count short - no turn)
                        pieces = replay_frames(out, len(pcm))
                        for piece in pieces[:-1]:
                            await self.push_frame(audio_in(audio=piece, sample_rate=frame.sample_rate,
                                                           num_channels=frame.num_channels), direction)
                        frame = audio_in(audio=pieces[-1], sample_rate=frame.sample_rate,
                                         num_channels=frame.num_channels)
            await self.push_frame(frame, direction)

    class Meter(FrameProcessor):                         # PHANTOM: each caller segment's length and level
        async def process_frame(self, frame, direction: FrameDirection):
            await super().process_frame(frame, direction)
            if direction == FrameDirection.DOWNSTREAM:
                try:
                    if started and isinstance(frame, started):
                        meter.started(getattr(frame, "start_secs", 0.0) or ps["vad_start_s"])
                    elif stopped and isinstance(frame, stopped):
                        bridge.segment_measured(meter.stopped())
                    elif audio_in is not None and isinstance(frame, audio_in):
                        meter.audio(getattr(frame, "audio", b"") or b"", getattr(frame, "sample_rate", AUDIO_RATE))
                except Exception as e:                   # noqa: BLE001 - a measurement never breaks hearing
                    log.debug("segment meter: %s", type(e).__name__)
            await self.push_frame(frame, direction)

    level = (services or {}).get("level")                # PHONE-AUDIO: Sarah's level (phoneaudio.LevelMatch)

    class Watch(FrameProcessor):                         # after the voice: when the real answer's audio starts
        async def process_frame(self, frame, direction: FrameDirection):
            await super().process_frame(frame, direction)
            if tts_audio is not None and isinstance(frame, tts_audio) and not isinstance(frame, clip_cls):
                bridge.answer_audio()
                if level is not None:                    # PHONE-AUDIO: the steady level (clips are already at it)
                    try:
                        frame.audio = level.process(frame.audio)
                    except Exception as e:               # noqa: BLE001 - the words as made beat no words
                        log.debug("level: %s", type(e).__name__)
            elif level is not None and tts_stopped is not None and isinstance(frame, tts_stopped):
                level.sentence_done()
            await self.push_frame(frame, direction)

    out_audio = getattr(F, "OutputAudioRawFrame", None)

    class Playout(FrameProcessor):
        """PLAYOUT 17 Dec: the last stage before the phone. Every audio frame's length moves bridge.play_end (when
        Asterisk will have played it); the call's EndFrame waits here until her last words have played, so the
        hang-up never cuts the close (PECR: who we are, how to reach us) still queued at Asterisk. TIMING: frames
        are let through at the pace she is heard (at most play_lead_s ahead)."""
        async def process_frame(self, frame, direction: FrameDirection):
            await super().process_frame(frame, direction)
            if direction == FrameDirection.DOWNSTREAM:
                if out_audio is not None and isinstance(frame, out_audio):
                    wait = bridge.pace_wait()            # TIMING: never more than play_lead_s queued at Asterisk -
                    if wait > 0:                         # an interruption cancels this wait and drops the frame
                        await asyncio.sleep(wait)
                    bridge.audio_out(len(getattr(frame, "audio", b"") or b""), getattr(frame, "sample_rate", 0),
                                     getattr(frame, "num_channels", 1), clip=isinstance(frame, clip_cls),
                                     pcm=getattr(frame, "audio", None))
                elif isinstance(frame, EndFrame):
                    await wait_played(bridge)
            await self.push_frame(frame, direction)

    stt = (services or {}).get("stt") or make_stt(ps)
    tts = (services or {}).get("tts") or tts_service(cfg)
    # SMART-TURN: Smart Turn ends the caller's turn (a short VAD pause + the model) when this call has an analyzer;
    # else the plain VAD pause, as before
    from .naturalness import turn_settings
    ts = turn_settings(cfg)
    analyzer = (services or {}).get("turn")
    gate_proc = []
    if analyzer is not None and ts["detector"] == "smart":
        vad = vad_stage(cfg, stop_s=ts["vad_stop_s"])
        if vad is not None:
            def on_end(speech_end, held):
                bridge.turn_end_hint = speech_end
            gate = TurnGate(analyzer, ts["vad_stop_s"], ts["cap_s"], clock=bridge.clock, on_end=on_end,
                            quick=lambda: getattr(bridge, "partial", None), quick_s=ts.get("short_answer_s", 0.0))
            gate.asked = bridge.asked_question           # LATENCY: no words (whisper) - a short reply to her question
            gate.nowords_s, gate.short_voice_s = ts.get("short_nowords_s", 0.0), ts.get("short_voice_s", 0.0)
            gate.greeting = lambda: getattr(bridge, "opened_at", None) is None   # SARAH-TIMING: their 'Hello?'
            gate.greet_s = ts.get("greet_pause_s", 0.0)
            gate.greet_voice_s = ts.get("greet_voice_s", GREET_VOICE_S)
            try:                                         # SARAH-INTERRUPT lesson 8: wait out 'um' / half sentences
                gate.open_cap_s = OPEN_CAP_S if bridge.session._switch("wait_out_open_words", "robot") else 0.0
            except Exception:                            # noqa: BLE001 - as before
                gate.open_cap_s = 0.0
            gate.bye_on = bye_turn_on(cfg)               # BYE-TURN: a goodbye / opt-out ends the turn at once
            if gate.bye_on and hasattr(stt, "leadbot_reuse"):  # whisper hears this call: its words early, used once
                prompt = getattr(getattr(stt, "_model", None), "_prompt", None)
                gate.early = lambda pcm, p=prompt: whisper_text(pcm, p)
                stt.leadbot_reuse = gate.reuse_words

                def seen(words):                         # BRAIN3's no-ack-before-an-opt-out check sees them too
                    if not getattr(bridge, "partial_seen", None):
                        bridge.partial_seen = words
                gate.on_words = seen
            bridge.turn_gate, bridge.turn_detector = gate, "smart"
            vad_start = getattr(F, "VADUserStartedSpeakingFrame", None)
            vad_stop = getattr(F, "VADUserStoppedSpeakingFrame", None)
            in_audio = getattr(F, "InputAudioRawFrame", None)

            class Gate(FrameProcessor):
                """SMART-TURN: holds the VAD's 'stopped' while Smart Turn hears an unfinished sentence."""
                def __init__(self):
                    super().__init__()
                    self.held = None

                async def process_frame(self, frame, direction: FrameDirection):
                    await super().process_frame(frame, direction)
                    if direction == FrameDirection.DOWNSTREAM:
                        if vad_start and isinstance(frame, vad_start):
                            if not gate.on_started(getattr(frame, "start_secs", 0.0)):
                                self.held = None         # the same turn carries on: nothing to pass on
                                return
                        elif vad_stop and isinstance(frame, vad_stop):
                            if not await gate.on_stopped():
                                self.held = frame        # maybe a mid-sentence pause: held back
                                return
                        elif in_audio and isinstance(frame, in_audio):
                            await self.push_frame(frame, direction)
                            if gate.on_audio(getattr(frame, "audio", b"")) and self.held is not None:
                                held, self.held = self.held, None
                                await self.push_frame(held, direction)      # the silence cap: the turn is over
                            return
                    await self.push_frame(frame, direction)
            gate_proc = [Gate()]
    else:
        vad = vad_stage(cfg)
    vad_and_gate = ([vad] if vad is not None else []) + gate_proc + [Meter()]     # PHANTOM: Meter after the turn gate
    bp = Bridge()
    if hasattr(tts, "leadbot_resay"):                    # V4-TTD: sentences the v4 voice owed, said again on Flash
        async def resay(text: str) -> None:
            await bp.push_frame(TTSSpeakFrame(text))
        tts.leadbot_resay = resay
    if hasattr(tts, "leadbot_on_lost"):                  # CREDITS: the voice refused on every model -> the call ends
        def lost(why):                                   # (the ticker hangs up; no holding line meanwhile)
            bridge.voice_lost = why
        tts.leadbot_on_lost = lost
    return Pipeline([transport.input(), Ear(), EchoGuard(), *vad_and_gate, stt, bp, tts, Watch(), Tap(),
                     Playout(), transport.output()])


def reaction_join_s(nat: dict | None) -> float:
    """LATENCY: limits voice.reaction_join_s (0-0.5 s, default naturalness.REACTION_JOIN_S)."""
    from .naturalness import REACTION_JOIN_S
    return _num((nat or {}).get("reaction_join_s"), REACTION_JOIN_S, 0.0, 0.5)


async def speak_turn(q, say, finish, join_s: float | None = None, cut=lambda: False, voice=None,
                     on_join=None, wait_fn=None) -> None:
    """One reply from the queue ((sentence, end) items, None when done) to the voice: each whole sentence as one
    TTSSpeakFrame (the voice gets the full sentence, so its pitch falls at the end and a question rises). A short
    reaction first ('Right.', 'Got it. Um,' - naturalness.is_reaction) waits up to REACTION_JOIN_S for the first
    sentence and is said with it in one breath; if the sentence is slower, the reaction goes alone, at once.
    wait_fn (SARAH-TIMING): the wait the reaction may have now (bridge.reaction_wait_s) - none when the reply is
    already late, so a slow turn never gets 0.3 s slower.
    voice (VoicePolicy): emotion tags at most two this turn (one a sentence), none on a voice without tags."""
    import asyncio

    from .naturalness import REACTION_JOIN_S, TAGS_PER_TURN, is_reaction, strip_tags
    wait = REACTION_JOIN_S if join_s is None else join_s
    budget = [TAGS_PER_TURN]
    _say = say
    held_at = None
    clock = asyncio.get_running_loop().time

    def joined(ok: bool) -> None:                        # LATENCY3: how long a reaction waited, said with / alone
        if on_join is not None and held_at is not None:
            try:
                on_join(round((clock() - held_at) * 1000), ok)
            except Exception:                            # noqa: BLE001 - a measurement never stops her speaking
                pass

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
                joined(False)
                if not cut():
                    await say(held)
                held = None
                continue
        if item is None:
            break
        chunk, end = item
        if held is not None:
            joined(bool(chunk))
            chunk, held = (held + " " + chunk).strip() if chunk else held, None
        elif chunk and first and not end and is_reaction(strip_tags(chunk)):
            late = False
            if wait_fn is not None:                      # SARAH-TIMING: late already -> the reaction goes now
                try:
                    wait = max(0.0, min(float(wait_fn()), REACTION_JOIN_S if join_s is None else join_s))
                    late = wait <= 0.02
                except Exception:                        # noqa: BLE001 - the usual wait
                    pass
            if not late:
                held, first, held_at = chunk, False, clock()
                continue
            held_at = clock()
            joined(False)                                # [0, 0]: said alone at once (the turn was late)
            held_at = None
        if chunk:
            first = False
            await say(chunk)
        if end:
            await finish()
    if held is not None and not cut():
        joined(False)
        await say(held)


async def interrupt(proc, bridge=None) -> None:
    """HUMAN-A 17 Dec: Pipecat 1.x no longer cuts the bot's audio by itself when the caller talks (that moved to the
    LLM user aggregator's turn strategies, which this pipeline does not use) - Sarah talked over people. A barge-in
    broadcasts an interruption: TTS and the transport drop the rest of her sentence at once.
    PLAYOUT 17 Dec: that only drops what Pipecat still holds - Asterisk has up to ~20 s of her queued and plays it on.
    With the bridge, Asterisk is told FLUSH_MEDIA too (pipecat-asterisk's command frame) and the bridge's playback
    clock follows (bridge.flushed)."""
    fn = getattr(proc, "broadcast_interruption", None) or getattr(proc, "push_interruption_task_frame_and_wait", None)
    if fn is not None:
        try:
            await fn()
        except Exception as e:                           # noqa: BLE001 - never breaks the call
            log.warning("barge-in: %s", type(e).__name__)
    if bridge is None:
        return
    sent = False
    try:
        cmd = flush_command()
        if cmd is not None:
            await proc.push_frame(cmd)
            sent = True
    except Exception as e:                               # noqa: BLE001 - never breaks the call
        log.warning("barge-in: FLUSH_MEDIA not sent (%s)", type(e).__name__)
    bridge.flushed(sent)


# PLAYOUT 17 Dec: pipecat-asterisk's README - 'AsteriskCommandFrame sends arbitrary commands to the Asterisk websocket
# channel'; Asterisk's FLUSH_MEDIA drops the media it has queued (docs.asterisk.org, Channel Drivers / WebSocket)
FLUSH_CANDIDATES = ("pipecat_asterisk:AsteriskCommandFrame", "pipecat_asterisk.frames:AsteriskCommandFrame",
                    "pipecat_asterisk.transport:AsteriskCommandFrame", "pipecat_asterisk.serializer:AsteriskCommandFrame")
_FLUSH: dict = {}


def flush_command(cls=None):
    """Asterisk's FLUSH_MEDIA as pipecat-asterisk's command frame, or None when this version has none (then what
    Asterisk has queued plays on, and the bridge's clock says so)."""
    if cls is None:
        if "cls" not in _FLUSH:
            try:
                _FLUSH["cls"] = _first_attr(FLUSH_CANDIDATES)
            except ImportError:
                _FLUSH["cls"] = None
            log.info("barge-in: Asterisk FLUSH_MEDIA %s", f"via {_FLUSH['cls'].__name__}" if _FLUSH["cls"] else
                     "not available (no AsteriskCommandFrame): her queued audio plays on after a barge-in")
        cls = _FLUSH["cls"]
    if cls is None:
        return None
    known = _fields(cls) or set()
    try:
        for kw in ("command", "cmd", "message", "text", "data"):
            if kw in known:
                return cls(**{kw: "FLUSH_MEDIA"})
        return cls("FLUSH_MEDIA")
    except Exception:                                    # noqa: BLE001 - an unknown signature: no flush, never a crash
        return None


async def wait_played(bridge, cap: float = END_WAIT_MAX_S) -> float:
    """PLAYOUT 17 Dec: before the hang-up, wait until the callee has heard the last words sent (at most cap s): the
    EndFrame closes the line, and Asterisk drops whatever it still had queued."""
    import asyncio
    w = min(float(cap), bridge.until_heard())
    bridge.end_wait_ms = round(w * 1000)
    if w > 0:
        await asyncio.sleep(w)
    return w


# HUMAN-A 17 Dec (Ray's test call 5): every call built its own WhisperSTTService, which loads faster-whisper and asks
# Hugging Face over the network - ~8 s of silence after the answer. One model is loaded (and warmed) when the agent
# starts and every call shares it; transcription runs beam 1, no timestamps, no carry-over between utterances.
NO_SPEECH_MAX = 0.8        # pipecat drops a segment whose no_speech_prob is >= this (its default 0.4 dropped phone speech)
_WHISPER: dict = {}
_WHISPER_STATS = {"segments": 0, "kept": 0, "dropped_no_speech": 0}


# Whisper's stock inventions on noise (it was trained on subtitled video). Dropped only when whisper itself was unsure
# the segment held speech (no_speech_prob >= NO_SPEECH_SURE), so a caller's real 'Thank you.' still counts.
NO_SPEECH_SURE = 0.4
PHANTOMS = frozenset({"you", "thank you", "thanks for watching", "thank you for watching", "thank you very much for "
                      "watching", "please subscribe", "subtitles by the amara.org community", "",
                      "and up", "bye", "bye bye"})       # PHANTOM 17 Dec: call 9's 'and up.' (hearing.screen too)


def phantom(text: str, no_speech_prob: float) -> bool:
    import re
    t = re.sub(r"[^a-z. ]", "", str(text or "").lower()).strip(" .")
    if no_speech_prob < NO_SPEECH_SURE:
        return False
    if t in PHANTOMS or "words and names" in t:          # HEARING-VOCAB: its prompt's word list read back
        return True
    # STT-LATENCY: whisper can echo its own initial_prompt on a noisy, unsure segment - dropped like the others
    p = re.sub(r"[^a-z. ]", "", STT_PROMPT.lower())
    return len(t.split()) >= 2 and t in p


# STT-LATENCY 17 Dec (Ray 11:17 'still robotic'; release 1500 measured: caller's last sound -> Sarah's first audio
# ~2.0 s median = 0.7 s end-of-turn pause + speech-to-text + model's first sentence + voice). limits voice.stt_model:
# a model name, or 'auto' - base.en at once, then a start-up benchmark on Sarah's own clips picks the most accurate
# model that transcribes ~3 s of speech within STT_BUDGET_MS on this CPU (downloads into the HF_HOME volume in the
# background, never during a call). voice.stt_threads: CPU threads for whisper (default: all, at most 8).
STT_MODELS = ("tiny.en", "base.en", "distil-small.en", "small.en")
STT_CANDIDATES = ("small.en", "distil-small.en", "base.en")          # most accurate first
STT_BUDGET_MS = 350
STT_PROMPT = ("A phone call between ConstFix, a London repairs and maintenance company, and a property managing "
              "agent's office about contractors, block management and maintenance. Email addresses are said like "
              "sales at constfix dot co dot uk.")
_STT_ACTIVE: dict = {}                                   # 'name': what 'auto' resolves to; 'bench': {model: ms}


def turn_stages(t: dict) -> dict:
    """STT-LATENCY: one turn's gap in stages, ms - the VAD's end of turn -> words back (speech-to-text), words back ->
    the model's first sentence, first sentence -> the voice's first audio; and the caller's last sound -> answer."""
    def ms(a, b):
        return round((t[b] - t[a]) * 1000) if a in t and b in t else None
    out = {"stt_ms": ms("vad_at", "heard_at"), "llm_first_ms": ms("heard_at", "chunk_at"),
           "tts_first_ms": ms("chunk_at", "answer_at"), "answer_ms": ms("end", "answer_at"),
           "ahead_lead_ms": ms("ahead_at", "heard_at")}     # LATENCY: the model started this much before the words
    return {k: v for k, v in out.items() if v is not None}


def stt_model_used(hearing, whisper: str) -> str:
    """SARAH-TIMING 17 Dec (Ray's test call #18 read as 'whisper' from stt_model 'base.en'): the model that heard the
    call - the hosted one (Scribe v2 Realtime / Deepgram) while it lives, else the whisper backup. stt_provider says
    the same; stt_turns_whisper counts turns the backup heard."""
    if hearing is None or getattr(hearing, "dead", False):
        return whisper
    return str(getattr(hearing, "model", None) or getattr(hearing, "provider", None) or whisper)


def resolve_stt(name: str | None) -> str:
    """The faster-whisper model a call uses: limits voice.stt_model, or for 'auto' the benchmark's pick (base.en
    until it has run). Anything unknown -> base.en."""
    n = str(name or "base.en").strip()
    if n.lower() == "auto":
        return _STT_ACTIVE.get("name") or "base.en"
    if n in STT_MODELS or "/" in n or n.startswith("."):
        return n
    log.warning("speech-to-text: unknown model %r - using base.en", n)
    return "base.en"


def stt_threads(cfg: dict | None = None) -> int:
    """CPU threads for whisper (faster-whisper's own default is 4): limits voice.stt_threads, else all cores, <= 8."""
    import os
    try:
        v = int(((cfg or {}).get("stt_threads")) or 0)
    except (TypeError, ValueError):
        v = 0
    return max(1, min(v or (os.cpu_count() or 4), 8))


class _Seg:
    def __init__(self, seg, drop: bool):
        self._s, self.text = seg, getattr(seg, "text", "")
        self.no_speech_prob = 1.0 if drop else (getattr(seg, "no_speech_prob", 0.0) or 0.0)

    def __getattr__(self, name):
        return getattr(self._s, name)


STT_TRIM = {"on": True}                                 # limits voice.stt_trim (set by make_stt)
TRIM_KEEP_BEFORE_S = 0.2
TRIM_KEEP_AFTER_S = 0.3


def trim_turn_audio(audio, rate: int = 16000):
    """LATENCY 17 Dec (CALL-TEST bare_yes: a 0.5 s 'Yes.' went to whisper as a 3.3 s segment - the VAD's pre-roll, then
    the turn's held silence): one turn's audio (float32 -1..1, or 16-bit PCM bytes) cut to its voice, keeping
    TRIM_KEEP_BEFORE_S before and TRIM_KEEP_AFTER_S after it. 'Voice' = 20 ms frames within 30 dB of the segment's
    loudest frame and above -55 dBFS; nothing voiced -> unchanged (whisper decides, as before). Samples are never
    altered, only dropped from the ends."""
    import math

    import numpy as np
    raw = isinstance(audio, (bytes, bytearray))
    a = np.frombuffer(bytes(audio)[: len(audio) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768.0 \
        if raw else np.asarray(audio, dtype=np.float32)
    f = rate // 50
    n = len(a) // f
    if n < 3:
        return audio
    rms = np.sqrt(np.mean(np.square(a[: n * f].reshape(n, f)), axis=1) + 1e-12)
    db = 20 * np.log10(rms)
    top = float(db.max())
    voiced = np.nonzero(db >= max(-55.0, top - 30.0))[0]
    if top < -55.0 or not len(voiced):
        return audio
    lo = max(0, int(voiced[0]) * f - int(TRIM_KEEP_BEFORE_S * rate))
    hi = min(len(a), (int(voiced[-1]) + 1) * f + int(math.ceil(TRIM_KEEP_AFTER_S * rate)))
    if lo == 0 and hi >= len(a):
        return audio
    if raw:
        return bytes(audio)[lo * 2: hi * 2]
    return a[lo:hi]


class _FastWhisper:
    """faster-whisper's model with one-utterance phone settings; counts what pipecat will keep or drop."""

    def __init__(self, model, beam: int = 1, prompt: str | None = STT_PROMPT):
        self._m, self._beam, self._prompt = model, beam, prompt
        self._heard = None                               # SARAH-HEARING 4/: the call's hearing.WhisperHeard.heard

    def transcribe(self, audio, **kw):
        if STT_TRIM.get("on", True):                     # LATENCY: no long silence after the words (whisper's time)
            audio = trim_turn_audio(audio)
        kw.setdefault("beam_size", self._beam)
        kw.setdefault("without_timestamps", True)
        kw.setdefault("condition_on_previous_text", False)
        if self._prompt:                                 # STT-LATENCY: phone-call words (ConstFix, 'dot co dot uk')
            kw.setdefault("initial_prompt", self._prompt)
        segs, info = self._m.transcribe(audio, **kw)

        heard = self._heard

        def counted():
            _WHISPER_STATS["segments"] += 1
            kept = []
            for seg in segs:
                p = getattr(seg, "no_speech_prob", 0.0) or 0.0
                out = _Seg(seg, phantom(getattr(seg, "text", ""), p))
                _WHISPER_STATS["kept" if out.no_speech_prob < NO_SPEECH_MAX else "dropped_no_speech"] += 1
                if out.no_speech_prob < NO_SPEECH_MAX:
                    kept.append((getattr(seg, "text", ""), getattr(seg, "avg_logprob", None)))
                yield out
            if callable(heard):                          # SARAH-HEARING 4/: whisper's own confidence for the turn
                try:
                    heard(kept)
                except Exception:                        # noqa: BLE001 - never breaks hearing
                    pass
        return counted(), info

    def __getattr__(self, name):
        return getattr(self._m, name)


def whisper_cached(name: str) -> bool:
    """Is faster-whisper's model for this name already on disk (HF_HOME, a volume kept across rebuilds)?"""
    if name.startswith((".", "/")):
        return False                                     # a local path: faster-whisper reads it directly
    try:
        from huggingface_hub import try_to_load_from_cache
        return isinstance(try_to_load_from_cache(_whisper_repo(name), "model.bin"), str)
    except Exception:                                    # noqa: BLE001
        return False


def _whisper_repo(name: str) -> str:
    """faster-whisper's Hugging Face repo for a model name ('distil-small.en' lives in Systran/faster-distil-...)."""
    if "/" in name:
        return name
    try:
        from faster_whisper.utils import _MODELS
        if name in _MODELS:
            return _MODELS[name]
    except Exception:                                    # noqa: BLE001
        pass
    if name.startswith("distil-"):
        return f"Systran/faster-distil-whisper-{name[len('distil-'):]}"
    return f"Systran/faster-whisper-{name}"


def shared_whisper(name: str, device: str = "cpu", compute_type: str = "int8", beam: int = 1,
                   threads: int | None = None):
    """The one faster-whisper model for every call (loaded on first use, normally at agent start). threads: CPU
    threads (STT-LATENCY: all cores, <= 8 - faster-whisper's default of 4 left half the VPS idle)."""
    import threading
    lock = _WHISPER.setdefault("_lock", threading.Lock())
    threads = int(threads or _STT_ACTIVE.get("threads") or 0)
    key = (str(name), device, compute_type)
    with lock:
        m = _WHISPER.get(key)
        if m is None:
            from faster_whisper import WhisperModel
            t, local = time.monotonic(), whisper_cached(str(name))
            kw = {"cpu_threads": threads} if threads else {}
            try:                                         # cached in the HF_HOME volume: no Hugging Face round trip
                m = WhisperModel(str(name), device=device, compute_type=compute_type, local_files_only=local, **kw)
            except Exception:                            # noqa: BLE001 - a partial cache: download it once
                if not local:
                    raise
                m = WhisperModel(str(name), device=device, compute_type=compute_type, **kw)
            _WHISPER[key] = m
            log.info("speech-to-text: whisper %s loaded in %.1f s (%s, %s CPU threads, shared by every call)", name,
                     time.monotonic() - t, "from the local cache" if local else "downloaded", threads or "default")
    return _FastWhisper(m, beam)


def whisper_text(pcm: bytes, prompt: str | None = None) -> str:
    """DEEPGRAM-STT: one turn's 16 kHz 16-bit audio through the shared faster-whisper (the fallback when the hosted
    speech-to-text gave no words or failed mid-call). Phantoms and unsure segments are dropped as on a whisper call.
    prompt: HEARING-VOCAB - the call's prompt with its vocabulary (default STT_PROMPT)."""
    if not pcm:
        return ""
    import numpy as np
    m = shared_whisper(resolve_stt(_STT_ACTIVE.get("name") or "base.en"))
    audio = np.frombuffer(pcm[: len(pcm) - len(pcm) % 2], dtype=np.int16).astype(np.float32) / 32768.0
    segs, _ = m.transcribe(audio, language="en", initial_prompt=prompt or STT_PROMPT)
    return " ".join(s.text.strip() for s in segs if s.no_speech_prob < NO_SPEECH_MAX and s.text.strip()).strip()


def make_stt(ps: dict, cfg: dict | None = None, ctx=None):
    """The call's speech-to-text. DEEPGRAM-STT 17 Dec: when the config is given, hearing.choice picks ElevenLabs
    Scribe v2 Realtime (the ElevenLabs key Sarah's voice uses), then Deepgram (only with its key), each only once its
    start-up check passed and under the monthly cap; otherwise - and on any problem building it - the shared
    faster-whisper."""
    STT_TRIM["on"] = str((cfg or {}).get("stt_trim", True)).strip().lower() not in ("false", "off", "0", "no")
    from . import hearing
    # HEARING-VOCAB 17 Dec: our vocabulary -> Scribe keyterms / Deepgram keyterm / whisper's prompt (_run adds the firm
    # being called with hearing.use_terms before the service connects)
    terms = hearing.vocab_terms(cfg, ctx)
    vocab = {"prompt": hearing.whisper_prompt(STT_PROMPT, terms) if hearing.vocab_on(cfg) else STT_PROMPT}
    if cfg is not None:
        ch = hearing.choice(cfg, ctx)
        _STT_ACTIVE["choice"] = ch
        prov = ch["provider"]
        if prov in hearing.ORDER:
            try:
                svc = hearing.make_stt(hearing.settings(cfg), hearing.key(provider=prov),
                                       lambda pcm: whisper_text(pcm, vocab["prompt"]), provider=prov, terms=terms,
                                       second=hearing.second_settings(cfg))      # HEARING-10: two-pass, context
                svc.leadbot_vocab = vocab
                svc.leadbot_stt = ch
                return svc
            except Exception as e:                       # noqa: BLE001 - never a call without hearing
                _STT_ACTIVE["choice"] = {"provider": "whisper", "why": f"{prov} not built: {type(e).__name__}"}
                log.warning("speech-to-text: %s not built (%s) - whisper", prov, type(e).__name__)
    from pipecat.services.whisper.stt import WhisperSTTService
    ps = {**ps, "stt_model": resolve_stt(ps.get("stt_model"))}          # STT-LATENCY: 'auto' -> the benchmark's pick

    class SharedWhisperSTT(WhisperSTTService):
        leadbot_reuse = None                             # BYE-TURN: TurnGate.reuse_words (the turn's early words)

        async def run_stt(self, audio: bytes):
            take = self.leadbot_reuse
            words = await take() if callable(take) else None
            if words:                                    # transcribed while the turn was held: not twice
                from pipecat.frames.frames import TranscriptionFrame
                from pipecat.utils.time import time_now_iso8601
                yield TranscriptionFrame(words, getattr(self, "_user_id", "") or "", time_now_iso8601())
                return
            async for frame in super().run_stt(audio):
                yield frame

        def _load(self):                                 # the agent's one model, not a fresh load per call
            st = getattr(self, "_settings", None)
            name = getattr(st, "model", None) or ps["stt_model"]
            name = getattr(name, "value", name)
            self._model = shared_whisper(str(name), getattr(self, "_device", "cpu"),
                                         getattr(self, "_compute_type", "int8"), int(ps["stt_beam_size"]))
            self._model._prompt = vocab["prompt"]        # HEARING-VOCAB: this call's words (its own wrapper)
            self._model._heard = None                    # SARAH-HEARING 4/: set per call after this (robot calls)
            check = getattr(self, "_unsupported_language", None)
            why = check() if callable(check) else None
            if why:
                raise ValueError(why)

    kw = {"device": "cpu", "compute_type": "int8"}
    settings_cls = getattr(WhisperSTTService, "Settings", None)
    if settings_cls is not None:
        try:
            return SharedWhisperSTT(settings=settings_cls(model=ps["stt_model"], no_speech_prob=NO_SPEECH_MAX), **kw)
        except TypeError:
            pass
    return SharedWhisperSTT(model=ps["stt_model"], no_speech_prob=NO_SPEECH_MAX, **kw)


def warm_models(cfg: dict) -> None:
    """At agent start (not per call): load whisper and run it once on silence, and load the Silero VAD model, so the
    first call's first word is not seconds late. Never stops the agent."""
    from .naturalness import pipeline_settings
    ps = pipeline_settings(cfg)
    t = time.monotonic()
    _STT_ACTIVE["threads"] = stt_threads(cfg)
    try:
        m = shared_whisper(resolve_stt(ps["stt_model"]), "cpu", "int8", int(ps["stt_beam_size"]))
        try:                                             # half a second of silence: the first real turn is warm
            import numpy as np
            silence = np.zeros(8000, dtype="float32")
        except ImportError:                              # (tests: no numpy)
            silence = [0.0] * 8000
        segs, _ = m.transcribe(silence)
        list(segs)
        _WHISPER_STATS.update({"segments": 0, "kept": 0, "dropped_no_speech": 0})
    except Exception as e:                               # noqa: BLE001
        log.warning("warm-up: whisper %s", type(e).__name__)
    try:
        vad_analyzer(cfg)
    except Exception as e:                               # noqa: BLE001
        log.warning("warm-up: VAD %s", type(e).__name__)
    try:                                                 # SMART-TURN: the end-of-turn model, once per process
        from .naturalness import turn_settings
        ts = turn_settings(cfg)
        if ts["detector"] == "smart":
            smart_turn_session(cfg)
        log.info("turn detection: %s", ("smart-turn v3 after a %.2f s pause, %.1f s of silence at most"
                                        % (ts["vad_stop_s"], ts["cap_s"])) if SMART_TURN.get("ok")
                 and ts["detector"] == "smart" else "plain VAD pause (%.2f s)%s" % (
                     ps["vad_stop_s"], f" - smart-turn: {SMART_TURN['why']}" if SMART_TURN.get("why") else ""))
    except Exception as e:                               # noqa: BLE001
        log.warning("warm-up: turn detection %s", type(e).__name__)
    try:                                                 # HUMAN-A: Sarah's acknowledgement clips, once per voice
        _ACKS.clear()
        _ACKS.update(ack_clips(cfg))
    except Exception as e:                               # noqa: BLE001
        log.warning("warm-up: acknowledgements %s", type(e).__name__)
    log.info("warm-up: speech models ready in %.1f s", time.monotonic() - t)
    if str(ps["stt_model"]).strip().lower() == "auto":   # STT-LATENCY: pick the model by measured speed, after
        import threading                                 # the warm-up, in the background (base.en until then)
        threading.Thread(target=stt_autoselect, args=(cfg,), name="stt-bench", daemon=True).start()


def _bench_audio(clips: dict | None = None, seconds: float = 3.0):
    """~3 s of real speech for the benchmark: Sarah's own acknowledgement clips (16 kHz PCM) joined with short gaps,
    as float32 - or None when there are none (another voice provider / no key)."""
    import array
    clips = _ACKS if clips is None else clips
    if not clips:
        return None
    out, gap = array.array("h"), array.array("h", [0] * 3200)            # 0.2 s between clips
    while len(out) < seconds * 16000:
        for pcm in clips.values():
            a = array.array("h")
            a.frombytes(pcm[: len(pcm) // 2 * 2])
            out.extend(a)
            out.extend(gap)
            if len(out) >= seconds * 16000:
                break
    out = out[: int(seconds * 16000)]
    try:
        import numpy as np
        return np.frombuffer(out.tobytes(), dtype="<i2").astype("float32") / 32768.0
    except ImportError:                                  # (tests: no numpy)
        return [x / 32768.0 for x in out]


def stt_autoselect(cfg: dict, audio=None, candidates=STT_CANDIDATES, budget_ms: float | None = None,
                   load=None, clock=time.monotonic) -> str:
    """STT-LATENCY: time each candidate (most accurate first) on ~3 s of speech, median of 3 runs, and switch 'auto'
    to the first within the budget (limits voice.stt_budget_ms, default STT_BUDGET_MS). Models not cached yet are
    downloaded here (background thread, HF_HOME volume). Never raises; base.en stays on any failure."""
    from .naturalness import pipeline_settings
    budget = float(budget_ms or (cfg or {}).get("stt_budget_ms") or STT_BUDGET_MS)
    audio = _bench_audio() if audio is None else audio
    if audio is None:                                    # VOICE-V4 12:06: no ack clips -> no sample; one phrase made
        pcm = bench_clip(cfg)                            # for the benchmark (kept on disk), else base.en stays
        audio = _bench_audio({"bench": pcm}) if pcm else None
    if audio is None:
        log.info("speech-to-text benchmark: skipped (no speech sample) - keeping %s", resolve_stt("auto"))
        return resolve_stt("auto")
    load = load or (lambda n: shared_whisper(n, "cpu", "int8", int(pipeline_settings(cfg)["stt_beam_size"])))
    bench, pick = {}, None
    for name in candidates:
        try:
            m = load(name)
            segs, _ = m.transcribe(audio)                # the first run also warms it
            list(segs)
            runs = []
            for _ in range(3):
                t0 = clock()
                segs, _ = m.transcribe(audio)
                list(segs)
                runs.append((clock() - t0) * 1000)
            bench[name] = round(sorted(runs)[1])
        except Exception as e:                           # noqa: BLE001 - that model is skipped
            log.warning("speech-to-text benchmark: %s failed (%s)", name, type(e).__name__)
            continue
        if pick is None and bench[name] <= budget:
            pick = name
            break                                        # the most accurate one that is fast enough
    pick = pick or (min(bench, key=bench.get) if bench else "base.en")
    _STT_ACTIVE.update({"name": pick, "bench": bench})
    for key in [k for k in _WHISPER if isinstance(k, tuple) and k[0] not in (pick, "base.en")]:
        _WHISPER.pop(key, None)                          # free the ones not used
    _WHISPER_STATS.update({"segments": 0, "kept": 0, "dropped_no_speech": 0})
    log.info("speech-to-text benchmark (~3 s of speech, %d CPU threads, budget %d ms): %s -> calls use %s",
             _STT_ACTIVE.get("threads") or 0, budget, ", ".join(f"{k} {v} ms" for k, v in bench.items()) or "none",
             pick)
    return pick


def trim_silence(pcm: bytes, rate: int = 16000, floor: int = 300) -> bytes:
    """A clip's leading silence costs time before the first sound: cut it (keep 20 ms before, 80 ms after the
    voice). 16-bit mono PCM."""
    from array import array
    a = array("h")
    a.frombytes(pcm[: len(pcm) // 2 * 2])
    loud = [i for i in range(len(a)) if abs(a[i]) > floor]
    if not loud:
        return pcm
    start = max(0, loud[0] - rate // 50)
    end = min(len(a), loud[-1] + rate * 8 // 100)
    return a[start:end].tobytes()


class ElevenRefused(Exception):
    """VOICE-V4: ElevenLabs refused a speech request - its HTTP status and error code (never the key or the text)."""

    def __init__(self, status: int, code: str):
        super().__init__(f"HTTP {status} {code}".strip())
        self.status, self.code = status, code


def _eleven_fetch(voice: str, model: str, voice_settings: dict | None, key: str, fallback: bool = True):
    def refused(r):
        try:
            code = eleven_error(r.json())
        except ValueError:
            code = ""
        return ElevenRefused(r.status_code, code)

    def tts(text: str, m: str) -> bytes:
        import httpx
        from .pronounce import locators                  # PRONUNCIATION: the Sarah UK dictionary, when it exists
        tvs = {k: v for k, v in (voice_settings or {}).items() if k != "similarity"}   # (a TTD-only setting)
        body = {"text": text, "model_id": m, **({"voice_settings": tvs} if tvs else {}),
                **({"pronunciation_dictionary_locators": locators()} if locators() else {})}
        r = httpx.post(f"https://api.elevenlabs.io/v1/text-to-speech/{voice}", params={"output_format": "pcm_16000"},
                       headers={"xi-api-key": key}, json=body, timeout=20)
        if r.status_code != 200:                         # 12:06: 'clip failed (HTTPStatusError)' said nothing useful
            raise refused(r)
        return r.content

    def ttd(text: str) -> bytes:                         # V4-TTD: v3 / v4 only on Text to Dialogue (POST, PCM 16 kHz)
        import httpx
        body = {"inputs": [{"text": text, "voice_id": voice}], "model_id": model}
        if ttd_voice_settings(voice_settings):
            body["settings"] = ttd_voice_settings(voice_settings)
        r = httpx.post(f"{ELEVEN_API}/v1/text-to-dialogue", params={"output_format": "pcm_16000"},
                       headers={"xi-api-key": key}, json=body, timeout=20)
        if r.status_code != 200:
            raise refused(r)
        return r.content

    def fetch(text: str) -> bytes:
        if not is_dialogue_model(model):
            return tts(text, model)
        try:
            return ttd(text)
        except ElevenRefused as e:                       # the clip in the same voice on Flash (tags never read out)
            if not fallback:                             # PHONE-AUDIO: a v4 measurement must be v4, or nothing
                raise
            log.warning("acknowledgements: %s clip refused (%s): Flash, same voice", model, e)
            from .naturalness import strip_tags
            return tts(strip_tags(text), ELEVEN_DEFAULT_MODEL)
    return fetch


def _clip_why(e: Exception) -> str:
    return str(e) if isinstance(e, ElevenRefused) else type(e).__name__


BENCH_PHRASE = ("Hi, it's Sarah from ConstFix. We look after repairs and maintenance for blocks of flats across "
                "London, if that's any help.")              # ~3 s of plain British speech for the STT benchmark


def bench_clip(cfg: dict, fetch=None, cache_dir: str | None = None, env=None) -> bytes | None:
    """VOICE-V4: about 3 s of Sarah saying BENCH_PHRASE (16 kHz PCM) for stt_autoselect when there are no ack clips -
    made once in the resolved voice and kept on disk. None for another provider, no key or any failure (logged)."""
    import hashlib
    import os
    from pathlib import Path

    from . import naturalness as nat
    env = os.environ if env is None else env
    ch = nat.tts_choice(cfg, env)
    if ch["provider"] != "elevenlabs" and fetch is None:
        return None
    voice = getattr(nat, "elevenlabs_voice_id", lambda v: v)(ch["voice"])
    model = ELEVEN_DEFAULT_MODEL
    key = str(env.get(ch["key_env"] or "", ""))
    if fetch is None:
        try:                                             # VOICE-LOCK: Sarah's one voice, as the calls speak
            voice, model = sarah_voice(cfg, _AGENT_CTX)[0], ELEVEN_DEFAULT_MODEL
            voice, model = eleven_resolved(cfg, key, ch["voice"], **_agent_ctx_kw())
        except Exception as e:                           # noqa: BLE001
            log.warning("speech-to-text benchmark: voice check %s", type(e).__name__)
        fetch = _eleven_fetch(voice, model, None, key)
    base = Path(cache_dir or env.get("XDG_CACHE_HOME") or os.path.join(env.get("LEADBOT_DATA_DIR", "/data"),
                                                                        "voice-cache")) / "bench"
    f = base / (hashlib.sha1(f"{voice}|{model}|{BENCH_PHRASE}".encode()).hexdigest()[:16] + ".pcm")
    try:
        if f.is_file() and f.stat().st_size > 0:
            return f.read_bytes()
        pcm = fetch(BENCH_PHRASE)
        if not pcm:
            return None
        base.mkdir(parents=True, exist_ok=True)
        f.write_bytes(pcm)
        return pcm
    except Exception as e:                               # noqa: BLE001 - the benchmark is skipped, never a call
        log.warning("speech-to-text benchmark: sample phrase failed (%s)", _clip_why(e))
        return None


def ack_clips(cfg: dict, fetch=None, cache_dir: str | None = None, env=None) -> dict:
    """HUMAN-A 17 Dec: the acknowledgement and holding-line clips in Sarah's current ElevenLabs voice (same voice,
    model and voice settings as the calls), made once and kept on disk by voice + settings + text (a changed voice
    makes new ones). {} - no acknowledgements - for another voice provider, no key, or any failure. Never logs the key."""
    import hashlib
    import json
    import os
    from pathlib import Path

    from . import naturalness as nat
    env = os.environ if env is None else env
    ch = nat.tts_choice(cfg, env)
    if ch["provider"] != "elevenlabs":
        log.info("acknowledgements: off (voice provider %s)", ch["provider"])
        return {}
    voice = getattr(nat, "elevenlabs_voice_id", lambda v: v)(ch["voice"])
    model = str(nat.settings(cfg).get("elevenlabs_model") or "eleven_flash_v2_5")
    vs_fn = getattr(nat, "elevenlabs_voice_settings", None)
    vs = vs_fn(cfg) if callable(vs_fn) else None
    key = str(env.get(ch["key_env"] or "", ""))
    resolved = globals().get("eleven_resolved")          # EMOTION (wip/emotion): the voice + model calls really use
    if fetch is None and callable(resolved):             # (Grace's added copy; v4 Turbo only once verified, else Flash)
        try:                                             # VOICE-LOCK: Sarah's one locked voice, never another
            voice, model = resolved(cfg, key, ch["voice"], **_agent_ctx_kw())
        except Exception as e:                           # noqa: BLE001 - the configured pair, as before
            log.warning("acknowledgements: voice check %s", type(e).__name__)
    if is_dialogue_model(model) and ttd_extra(cfg):      # PHONE-AUDIO: the clips with the live v4 settings
        vs = {**(vs or {}), **ttd_extra(cfg)}
    if fetch is None:
        fetch = _eleven_fetch(voice, model, vs, key)
    tagged = getattr(nat, "ack_tts_text", None)          # EMOTION: 'Mm, okay.' / 'Got it.' [warmly] on v4
    base = Path(cache_dir or env.get("XDG_CACHE_HOME") or os.path.join(env.get("LEADBOT_DATA_DIR", "/data"),
                                                                        "voice-cache")) / "acks" / voice
    clips, made = {}, 0
    for text in (*ACK_PHRASES, HOLD_PHRASE):
        said = tagged(text, model, cfg) if callable(tagged) else text
        h = hashlib.sha1(json.dumps([voice, model, vs, said], sort_keys=True).encode()).hexdigest()[:16]
        f = base / f"{h}.pcm"
        n = ACK_PHRASES.index(text) + 1 if text in ACK_PHRASES else 0
        try:
            if f.is_file() and f.stat().st_size > 0:
                clips[text] = f.read_bytes()
                continue
            if text in NEW_CLIPS and str((cfg or {}).get(NEW_CLIPS[text])).strip().lower() not in ("true", "1", "yes",
                                                                                                    "on"):
                log.info("acknowledgements: clip %d is new - made once limits voice.%s is true (TTS characters)", n,
                         NEW_CLIPS[text])
                continue
            try:
                pcm = trim_silence(fetch(said))
            except Exception as e:                       # noqa: BLE001 - VOICE-V4: a tagged clip refused -> untagged
                if said == text:
                    raise
                log.warning("acknowledgements: clip %d with its tag refused (%s): trying it plain", n, _clip_why(e))
                pcm = trim_silence(fetch(text))
            if not pcm:
                continue
            base.mkdir(parents=True, exist_ok=True)
            tmp = f.with_suffix(".tmp")
            tmp.write_bytes(pcm)
            tmp.replace(f)
            clips[text] = pcm
            made += 1
        except Exception as e:                           # noqa: BLE001 - that clip is skipped, never the call
            log.warning("acknowledgements: clip %d failed (%s; voice %s, model %s)", n, _clip_why(e), voice, model)
    log.info("acknowledgements: %d clips ready (%d made now, %d from disk)", len(clips), made, len(clips) - made)
    try:                                                 # PHONE-AUDIO: every clip at the voice's level (limits
        from .phoneaudio import normalise_clip           # voice.out_level_dbfs) - the disk keeps them as made
        clips = {t: normalise_clip(p, cfg) for t, p in clips.items()}
    except Exception as e:                               # noqa: BLE001
        log.warning("acknowledgements: level not matched (%s)", type(e).__name__)
    return clips


def call_hearing(bridge) -> dict:
    """What the call heard (log + metrics): the caller's speech segments, words back, segments dropped as no speech."""
    out = {"speech_segments": int(getattr(bridge, "vad_segments", 0)),
           "transcripts": int(getattr(bridge, "transcripts", 0)),
           "stt_dropped_no_speech": int(_WHISPER_STATS.get("dropped_no_speech", 0))}
    if getattr(bridge, "stt_deaf", False):               # SARAH-HEARING: speech heard, no words (Ray's #24)
        out["stt_deaf"] = 1
    if getattr(bridge, "first_word_ms", None) is not None:
        out["first_word_ms"] = int(bridge.first_word_ms)
    if getattr(bridge, "backchannels_heard", 0):
        out["caller_backchannels"] = int(bridge.backchannels_heard)
    out["sarah_spoke"] = bool(getattr(bridge, "spoke", False))              # HUMAN-A / Ofcom: never a silent call
    out["amd_result"] = getattr(bridge, "amd", None) or "off"
    lv = sorted(getattr(bridge, "levels", None) or [])
    if lv:                                               # the caller's line level, to tune the VAD's loudness floor
        out["caller_dbfs_p50"] = round(lv[len(lv) // 2], 1)
        out["caller_dbfs_p95"] = round(lv[min(len(lv) - 1, len(lv) * 95 // 100)], 1)
    out["machine_by"] = getattr(bridge, "machine_by", None)                 # 'amd' | 'transcript' | None (a person)
    if getattr(bridge, "machine", False):
        out["voicemail_left"] = bool(getattr(bridge, "voicemail_left", False))
    if getattr(bridge, "human_after_machine", 0):
        out["human_after_machine"] = int(bridge.human_after_machine)
    if getattr(bridge, "held_s", 0):
        out["held_s"] = round(bridge.held_s)
    if getattr(bridge, "holds", 0):                      # SARAH-GATEKEEPER: how often she was put on hold
        out["holds"] = int(bridge.holds)
    summary = getattr(bridge, "turn_summary", None)
    if callable(summary):
        out.update(summary())
    try:                                                 # LATENCY: the model's time to first words, cache, ahead
        mm = getattr(getattr(bridge, "session", None), "model_metrics", None)
        if callable(mm):
            out.update(mm())
    except Exception as e:                               # noqa: BLE001 - a measurement never breaks the call's close
        log.warning("model metrics: %s", type(e).__name__)
    counts = getattr(bridge, "hearing_counts", None)     # PHANTOM: echo / phantom segments, the EchoGuard
    if callable(counts):
        try:
            h = counts()
            out.update(h)
            q = getattr(bridge, "q", None) or {}
            log.info("call ended: hearing - %d segments dropped as Sarah's echo, %d as line noise; %s barge-ins; caller "
                     "audio silenced %s s while she was audible (%s loud bursts of her echo kept from the VAD); the "
                     "line under her p50 %s / p90 %s dBFS (echo gate %s)",
                     h.get("echo_dropped", 0), h.get("phantom_dropped", 0), q.get("barge_ins", "n/a"),
                     h.get("echo_guarded_s", 0), h.get("echo_bursts", 0), h.get("echo_dbfs_p50", "n/a"),
                     h.get("echo_dbfs_p90", "n/a"), h.get("echo_gate"))
        except Exception as e:                           # noqa: BLE001 - a measurement never breaks the call's close
            log.warning("hearing counts: %s", type(e).__name__)
    return out


async def build_services(cfg: dict, ctx=None, tts_factory=None) -> dict:
    """VOICE-B 17 Dec: speech-to-text (faster-whisper) and the Piper voice load their models when built - seconds of
    CPU per call. Built in a worker thread so the event loop (Asterisk's handshake, the audio) never waits; a
    service that insists on being built on the loop thread is built there instead."""
    import asyncio

    from .naturalness import pipeline_settings
    ps = pipeline_settings(cfg)
    out = {}
    # HUMAN-B: the voice check notes an added ElevenLabs voice in the database (ctx), when the call has one
    for name, make in (("stt", lambda: make_stt(ps, cfg, ctx)),
                       ("tts", tts_factory or (lambda: tts_service(cfg, ctx) if ctx is not None else
                                               tts_service(cfg))),   # LOOPBACK-SCALE: a robot call's own voice
                       ("turn", lambda: make_turn_analyzer(cfg))):        # SMART-TURN (None: the plain VAD)
        try:
            out[name] = await asyncio.to_thread(make)
        except RuntimeError as e:                        # e.g. 'no current event loop in thread'
            log.warning("built %s on the loop (%s)", name, type(e).__name__)
            out[name] = make()
    if out.get("turn") is None:                          # SMART-TURN: no analyzer -> the plain VAD (no key at all)
        out.pop("turn", None)
    pol = getattr(out.get("tts"), "leadbot_voice", None)
    if isinstance(pol, VoicePolicy):                     # PHONE-AUDIO: Sarah's level, primed from this voice's calls
        try:
            from .phoneaudio import LevelMatch, prior
            vk = (str(pol.voice or "voice"), str(pol.model or "model"))
            pr = await asyncio.to_thread(prior, ctx, *vk) if ctx is not None else None
            out["level"], out["level_key"] = LevelMatch(cfg, pr), vk
        except Exception as e:                           # noqa: BLE001 - no level matching beats no call
            log.warning("level matching off for this call (%s)", type(e).__name__)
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
    if ch["provider"] == "elevenlabs":                   # CREDITS: Flash / Lily / Piper behind it, never silent
        return credit_safe_voice(cfg, key, ch["voice"], ctx=ctx)
    if ch["provider"] == "deepgram":
        from pipecat.services.deepgram.tts import DeepgramTTSService
        return spoken_voice(DeepgramTTSService, cfg, api_key=key, voice=ch["voice"])
    from .voicelock import UNAVAILABLE_WHY, get_lock
    if get_lock(_lctx(ctx)):                             # VOICE-LOCK: Sarah has one voice - never Piper instead
        raise RuntimeError(f"{UNAVAILABLE_WHY}: no ElevenLabs key (Piper is never used instead of her voice)")
    from pipecat.services.piper.tts import PiperTTSService
    return spoken_voice(PiperTTSService, cfg, voice_id=ch["voice"])   # the fallback voice says '£120' right too


# ---------------------------------------------------------------- CREDITS 17 Dec: credits, and the voice never switched
# Ray is on ElevenLabs Creator (a monthly allowance). Ray 12:52 UK (standing): "voice should never be switched - we aim
# at the best voice and keep improving it". So a call's voice is ONE voice (kv voice.locked when set, else the resolved
# one): v4 on Text to Dialogue first (when that's the pick), Flash in the SAME voice behind it - never another voice,
# never Piper. At 98% of the month's credits (credits.cheap_reason: the reading in kv, or a quota error since it was
# taken) the call starts on Flash, same voice. An ElevenLabs refusal (HTTP 401 / 402, 'quota_exceeded', a 1008 close
# for credits) marks that model unusable at once (no reconnect attempts, no dead air); the sentence it owed is said
# again on Flash. Refused on every model: the call ends as gracefully as it can (no holding line; hang up after a
# short wait), no new call starts ('ElevenLabs credits / voice unavailable' - calls.gate), Ray is told once, and calls
# resume by themselves once a re-check (every 10 min) hears the same voice speak again. The Flash standby opens its
# websocket only when it is needed (no idle sockets).
_REFUSAL = re.compile(r"quota|payment[_ ]?required|insufficient|credit|character[_ ]limit|exceeds your|"
                      r"unauthori[sz]ed|invalid[_ ]api[_ ]key|\b40[12]\b", re.IGNORECASE)


def refusal_reason(message=None, error=None) -> str | None:
    """A short reason (never the key) when an error means ElevenLabs refuses to speak for this account (quota,
    payment, key) - not a network blip worth reconnecting for."""
    from .credits import clean
    parts = [str(message or "")]
    if error is not None:
        rcvd = getattr(error, "rcvd", None)
        parts += [str(getattr(rcvd, "reason", "") or ""), str(error)]
        resp = getattr(error, "response", None)
        st = getattr(resp, "status_code", None) or getattr(error, "status_code", None)
        if st in (401, 402):
            parts.append(f"HTTP {st}")
    text = " ".join(p for p in parts if p)
    m = _REFUSAL.search(text)
    if not m:
        return None
    i = max(0, m.start() - 20)
    return clean(text[i:i + 70]).strip()


def quota_watchdog(base):
    """A subclass of an ElevenLabs Pipecat service that gives up on itself as soon as ElevenLabs refuses for quota /
    payment / key (marked unusable: the failover switcher moves to Flash in the same voice), keeping the sentences
    that got no audio yet (leadbot_pending, said again on Flash). Barge-in drops a waiting sentence. leadbot_lazy:
    the websocket opens only when the first sentence arrives (a standby holds no idle socket)."""

    class LeadbotElevenGuard(base):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.leadbot_failed = None
            self.leadbot_pending: list = []
            self.leadbot_on_fail = None
            self.leadbot_lazy = False
            self._lb_wait: dict = {}
            self._lb_defer = False

        async def setup(self, setup):                    # Pipecat connects here: a lazy standby waits for run_tts
            self._lb_defer = bool(self.leadbot_lazy)
            try:
                await super().setup(setup)
            finally:
                self._lb_defer = False

        async def _connect(self):
            if self._lb_defer:
                log.debug("Flash standby: websocket opens only if it is needed")
                return
            await super()._connect()

        async def run_tts(self, text, context_id):
            if self.leadbot_failed is None:
                self._lb_wait.setdefault(context_id, (time.monotonic(), text))
            async for frame in super().run_tts(text, context_id):
                yield frame

        async def append_to_audio_context(self, context_id, frame):
            if type(frame).__name__ == "TTSAudioRawFrame":
                self._lb_wait.pop(context_id, None)
            await super().append_to_audio_context(context_id, frame)

        async def on_audio_context_interrupted(self, context_id):
            self._lb_wait.pop(context_id, None)
            await super().on_audio_context_interrupted(context_id)

        def _lb_give_up(self, why: str) -> None:
            if self.leadbot_failed is not None:
                return
            self.leadbot_failed = why[:120]
            self.leadbot_pending = [t for _, t in sorted(self._lb_wait.values(), key=lambda x: x[0])]
            self._lb_wait.clear()
            if callable(self.leadbot_on_fail):
                try:
                    self.leadbot_on_fail(self.leadbot_failed)
                except Exception as e:                   # noqa: BLE001
                    log.warning("voice failover note failed (%s)", type(e).__name__)

        async def _maybe_try_reconnect(self, error_message, report_error, error=None):
            ws = getattr(self, "_websocket", None)
            why = refusal_reason(f"{error_message} {getattr(ws, 'close_reason', '') or ''}", error)
            if why:                                      # reconnecting can't fix a refusal: fail over now
                from pipecat.frames.frames import ErrorFrame
                self._lb_give_up(f"ElevenLabs refused: {why}")
                await report_error(ErrorFrame(f"ElevenLabs refused: {why}", exception=error),
                                   force_treat_as_permanent=True)
                return False
            return await super()._maybe_try_reconnect(error_message, report_error, error)

        async def push_error_frame(self, error, force_treat_as_permanent=False):
            why = refusal_reason(getattr(error, "error", ""), getattr(error, "exception", None))
            if why or force_treat_as_permanent:
                self._lb_give_up(f"ElevenLabs refused: {why}" if why else str(getattr(error, "error", ""))[:120])
                force_treat_as_permanent = True
            await super().push_error_frame(error, force_treat_as_permanent)
            if self.leadbot_failed is None and getattr(self, "is_usable", True) is False:
                self._lb_give_up(str(getattr(error, "error", "error"))[:120])
    LeadbotElevenGuard.__name__ = getattr(base, "__name__", "ElevenLabs")
    return LeadbotElevenGuard


def _eleven_one(cfg: dict, key: str, vid: str, model: str, cls):
    """One ElevenLabs voice (vid on model) on the TTS websocket, as elevenlabs_tts builds it."""
    from .naturalness import elevenlabs_voice_settings
    vs = elevenlabs_voice_settings(cfg)
    S = getattr(cls, "Settings", None)
    kw = ({"api_key": key, "sample_rate": AUDIO_RATE,
           "settings": S(**_only_known(S, {"voice": vid, "model": model, **vs}))} if S is not None
          else {"api_key": key, "sample_rate": AUDIO_RATE, "voice_id": vid, "model": model})
    svc = spoken_voice(cls, cfg, tts_model=model, **kw)
    pol = getattr(svc, "leadbot_voice", None)
    if isinstance(pol, VoicePolicy):
        pol.voice = _name((vid, model)).split(" on ")[0]
    return svc


KV_LOCKED = "voice.locked"                               # VOICE-LOCK (another agent): Sarah's one voice, when set


def locked_voice_id(ctx) -> str | None:
    """kv voice.locked: a voice id, a name from naturalness.ELEVENLABS_VOICES, or json {voice_id | voice | id}."""
    import json
    raw = _kv_get(ctx, KV_LOCKED)
    if not raw or not str(raw).strip():
        return None
    v = str(raw).strip()
    try:
        d = json.loads(v)
    except ValueError:
        d = v
    if isinstance(d, dict):
        d = d.get("voice_id") or d.get("voice") or d.get("id")
    if not d or not isinstance(d, str):
        return None
    from .naturalness import elevenlabs_voice_id
    return elevenlabs_voice_id(d.strip())


def call_voice(cfg: dict, key: str, voice: str, ctx=None, **pick) -> tuple[str, str, str | None]:
    """(voice id, model, why not the wanted pair) for a call: the locked voice when kv voice.locked is set (on the
    resolved model only if that model spoke for this voice, else Flash), else the resolved pick."""
    from .naturalness import elevenlabs_voice_id, settings
    want = (elevenlabs_voice_id(voice), str(settings(cfg).get("elevenlabs_model") or ELEVEN_DEFAULT_MODEL).strip())
    vid, model = eleven_pick(cfg, key, voice, ctx=ctx, spawn=pick.get("spawn_pick"), probe=pick.get("probe"),
                             api=pick.get("api"))
    lock = locked_voice_id(ctx)
    if lock and lock != vid:
        model = model if _ELEVEN_OK.get(("model", model, lock)) else ELEVEN_DEFAULT_MODEL
        return lock, model, f"locked voice (the check had picked {_name((vid, model))})"[:200]
    return vid, model, pick_reason(want[0], want[1], (vid, model))


def credit_safe_voice(cfg: dict, key: str, voice: str, ctx=None, cls=None, dcls=None, switcher=None, spawn=None,
                      now=time.time, **pick):
    """The call's voice (see above): [v4 on Text to Dialogue ->] Flash, all in ONE voice. Refused on every model:
    leadbot_lost is set, kv voice.eleven_refused_all blocks new calls, and build_pipeline's leadbot_on_lost ends
    the call."""
    from . import credits as K
    from .naturalness import elevenlabs_voice_settings
    if cls is None:
        from pipecat.services.elevenlabs.tts import ElevenLabsTTSService as cls
    guard = quota_watchdog(cls)
    if K.stale(K.cached(ctx), now, ctx):                 # older than 30 min: read again, never delaying the call
        K.refresh_in_background(ctx, key, spawn=spawn, now=now)
    cheap = K.cheap_reason(ctx, cfg, now)
    vid, model, why = call_voice(cfg, key, voice, ctx=ctx, **pick)
    flash_m = ELEVEN_DEFAULT_MODEL
    if cheap and model != flash_m:
        log.info("ElevenLabs credits: this call on Flash, same voice (%s)", cheap)
        model, why = flash_m, cheap
    log.info("ElevenLabs voice %s, model %s%s", vid, model, f" ({why})" if why else "")
    if is_dialogue_model(model):                         # V4-TTD: one switcher - v4 dialogue, then Flash same voice
        tts = dialogue_tts(cfg, key, vid, model, elevenlabs_voice_settings(cfg), guard, why, dcls=dcls,
                           switcher=switcher)
        chain = list(getattr(tts, "services", None) or [tts])
        backup = getattr(tts, "leadbot_flash", None)
        if backup is not None and backup is not tts:
            backup.leadbot_lazy = True                   # no idle socket: opens when the switch happens
    else:
        tts = _eleven_one(cfg, key, vid, model, guard)
        pol = getattr(tts, "leadbot_voice", None)
        if isinstance(pol, VoicePolicy):
            pol.fallback = why
        chain = [tts]
    tts.leadbot_lost, tts.leadbot_on_lost = None, None

    def healthy(svc) -> bool:
        return getattr(svc, "leadbot_failed", None) is None and getattr(svc, "is_usable", True) is not False

    def lost_if_none_left(why: str) -> None:
        if any(healthy(s) for s in chain) or tts.leadbot_lost is not None:
            return
        tts.leadbot_lost = why[:120]
        log.warning("ElevenLabs refused Sarah's voice on every model (%s): never another voice - this call ends, "
                    "new calls wait until a re-check hears her", K.clean(why)[:80])
        K.note_refused_all(ctx, why)
        if callable(tts.leadbot_on_lost):
            try:
                tts.leadbot_on_lost(tts.leadbot_lost)
            except Exception as e:                       # noqa: BLE001
                log.warning("ending the call after the voice failed: %s", type(e).__name__)

    for svc in chain:
        prev = getattr(svc, "leadbot_on_fail", None)

        def on_fail(why, prev=prev):
            if callable(prev):
                prev(why)                                # V4-TTD: the call's policy goes to Flash
            if refusal_reason(why):
                K.note_quota(ctx, why)                   # the next calls start on Flash, the plan re-read
            lost_if_none_left(why)
        if hasattr(svc, "leadbot_on_fail"):
            svc.leadbot_on_fail = on_fail
    return tts


VOICE_LOST_HANGUP_S = 2.0                                # the voice refused mid-call: this long, then hang up
_UNBLOCK: dict = {}
UNBLOCK_EVERY_S = 600


def unblock_if_speaks(cfg: dict, ctx, key: str, voice: str, probe=None, now=time.time) -> bool:
    """Calls paused because the voice was refused: every 10 min, the SAME voice says 'Hi there.' on Flash (a few
    credits); it speaks -> calls resume (kv cleared, the plan re-read, Ray told by the bot). True when resumed."""
    from . import credits as K
    from .naturalness import elevenlabs_voice_settings
    if not K.voice_block(ctx) or now() - _UNBLOCK.get("at", 0) < UNBLOCK_EVERY_S:
        return False
    _UNBLOCK["at"] = now()
    vid, _model, _why = call_voice(cfg, key, voice, ctx=ctx, spawn_pick=lambda fn: None)
    ok, why = (probe or ws_probe)(key, vid, ELEVEN_DEFAULT_MODEL, elevenlabs_voice_settings(cfg))
    if not ok:
        log.info("ElevenLabs voice still refused (%s): calls stay paused", K.clean(why)[:60])
        return False
    K.note_resumed(ctx, now)
    K.refresh(ctx, key, now=now)
    log.info("ElevenLabs: %s speaks again - calls resume", _name((vid, ELEVEN_DEFAULT_MODEL)))
    return True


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

    def get(self, path: str, params: dict | None = None, timeout: float | None = None):
        kw = {"timeout": timeout} if timeout else {}
        return self._call("GET", path, params=params, **kw) if params else self._call("GET", path, **kw)

    def post(self, path: str, body: dict, timeout: float | None = None):
        return self._call("POST", path, json=body, **({"timeout": timeout} if timeout else {}))


def eleven_error(body) -> str:
    """ElevenLabs' error code ({'detail': {'status': 'voice_limit_reached', ...}}), never the message text."""
    d = body.get("detail") if isinstance(body, dict) else None
    if isinstance(d, dict):
        return str(d.get("status") or d.get("code") or "error")[:60]
    return "validation" if isinstance(d, list) else ""


def eleven_missing(body) -> str:
    """The permission ElevenLabs says the key lacks ('voices_read'), from its 401 message; '' if it names none."""
    d = body.get("detail") if isinstance(body, dict) else None
    msg = str(d.get("message") or "") if isinstance(d, dict) else str(d or "")
    m = re.search(r"permission[s]?\s+'?([a-z_]+)'?", msg)
    return m.group(1)[:40] if m else ""


def _already(body) -> bool:
    d = body.get("detail") if isinstance(body, dict) else None
    words = " ".join(str(d.get(k) or "") for k in ("status", "code", "message")) if isinstance(d, dict) else str(d or "")
    return "already" in words.lower()


def _db(ctx):
    return getattr(ctx, "db", None)


_AGENT_CTX = None                                        # VOICE-LOCK: the running agent's context (set by _run), so the
                                                         # clips and the benchmark read Sarah's locked voice too


def _agent_ctx_kw() -> dict:
    return {"ctx": _AGENT_CTX} if _AGENT_CTX is not None else {}


def _lctx(ctx):
    """ctx when it has a database, else the agent's own (None in tests and tools)."""
    return ctx if _db(ctx) is not None else _AGENT_CTX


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
    id: kept in kv voice.elevenlabs_added_id), None on any failure (slot limit, 401, network): the spoken check of the same voice decides."""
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
        log.warning("ElevenLabs: adding %s failed (HTTP %s %s%s): same voice, checked by speaking", title, status, eleven_error(body), why)
        _voice_event(ctx, name, False, status)
        if not status:                                   # VOICE-V4: no answer (timeout / network) - try again in
            _ELEVEN_ADD_TRIED[vid] = t - ADD_EVERY_S + ADD_RETRY_NET_S        # 10 min, not tomorrow
            _kv_set(ctx, KV_ADD_TRIED, f"{vid}|{int(t - ADD_EVERY_S + ADD_RETRY_NET_S)}")

    st, body = _add_get(api, "/v1/shared-voices", {"search": title, "page_size": 100})
    if st != 200:
        return failed(st, body)
    owner = next((v.get("public_owner_id") for v in (body or {}).get("voices") or []
                  if isinstance(v, dict) and v.get("voice_id") == vid and v.get("public_owner_id")), None)
    if not owner:
        return failed("not_shared", why=" - not in the Voice Library search")
    new_name = f"{title} - Sarah"
    st, body = _add_post(api, f"/v1/voices/add/{owner}/{vid}", {"new_name": new_name})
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


# VOICE-V4 17 Dec: 11:24 'adding Grace failed (HTTP 0)' - the Voice Library search / add took longer than the 3 s
# check timeout. These two get 15 s; a no-answer failure is retried after ADD_RETRY_NET_S.
ADD_TIMEOUT_S = 15.0
ADD_RETRY_NET_S = 600


def _add_get(api, path: str, params: dict):
    try:
        return api.get(path, params, timeout=ADD_TIMEOUT_S)
    except TypeError:                                    # a stand-in api without timeout=
        return api.get(path, params)


def _add_post(api, path: str, body: dict):
    try:
        return api.post(path, body, timeout=ADD_TIMEOUT_S)
    except TypeError:
        return api.post(path, body)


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
        from .voicelock import alert_ray, get_lock, mark_unavailable
        lock = get_lock(ctx)
        if lock:                                         # VOICE-LOCK: never Piper / another provider instead of her
            why = "no ElevenLabs key in Settings (AI calls)"
            mark_unavailable(ctx, lock.get("name") or "Sarah's voice", why)
            alert_ray(ctx, lock.get("name") or "Sarah's voice", why)
        return
    key = os.environ.get(ch["key_env"] or "", "")

    def run():
        try:                                             # PRONUNCIATION: the Sarah UK dictionary first (seconds at most)
            from .pronounce import ensure
            ensure(ctx, key)
        except Exception:                                # noqa: BLE001 - words go as speak_text spells them
            log.warning("pronunciation dictionary check at start-up failed")
        try:
            eleven_resolved(cfg, key, ch["voice"], ctx=ctx)
        except Exception:                                # noqa: BLE001 - the first call checks again
            log.warning("ElevenLabs voice check at start-up failed")
        if start is None:                                # V4-TTD: re-checked without a restart (not in tests)
            voice_refresh_loop(cfg, ctx, key, ch["voice"])
    (start or _in_background)(run)


# ---------------------------------------------------------------- V4-TTD: the voice re-checked without a restart
# Ray upgrades his ElevenLabs plan / key while the agent runs: the spoken chain runs again - when kv voice.reresolve is
# set (python -m leadbot.voice.reresolve --report, allowed on the diag channel) or, while the call voice is NOT the
# wanted one, every voice.reresolve_s (default 10 min), doubling up to 2 h while nothing changes (each round speaks
# 'Hi there.' a few times - ElevenLabs credits). A new pick also remakes the acknowledgement clips in that voice.
KV_RERESOLVE = "voice.reresolve"
RERESOLVE_S, RERESOLVE_MAX_S = 600, 7200


def reresolve_once(cfg: dict, key: str, voice: str, ctx=None, now=time.time, chain=None, remake=None):
    """Run the spoken chain again now (inline). (old pick, new pick); a change remakes the clips. VOICE-LOCK: always
    Sarah's one voice (sarah_voice) - the voice argument no longer chooses."""
    ctx = _lctx(ctx)
    want, model = sarah_voice(cfg, ctx)
    with _pick_lock():
        old = _RESOLVED.get((want, model)) or _kv_resolved(ctx, want, model)
        _CHAIN_PENDING.add((want, model))
        try:
            new = (chain or resolve_chain)(cfg, key, want, model, ctx)
        finally:
            _CHAIN_PENDING.discard((want, model))
    if new != old:
        log.info("ElevenLabs voice re-check: %s -> %s", _name(old) if old else "none", _name(new))
        try:
            (remake or _remake_acks)(cfg)
        except Exception as e:                           # noqa: BLE001
            log.warning("ElevenLabs voice re-check: clips not remade (%s)", type(e).__name__)
    return old, new


def _remake_acks(cfg: dict) -> None:
    clips = ack_clips(cfg)
    _ACKS.clear()
    _ACKS.update(clips)


def voice_refresh_loop(cfg: dict, ctx, key: str, voice: str, sleep=time.sleep, now=time.time, rounds=None,
                       once=None, unblock=None) -> None:
    """The background re-check (see above). rounds: stop after that many polls (tests). VOICE-LOCK: while Sarah's
    voice can't speak at all (kv voice.unavailable) it is checked every 10 min (never doubled), so calls resume soon
    after it speaks again. CREDITS: each poll also asks whether a voice refused on every model speaks again."""
    from .voicelock import unavailable
    base = float((cfg or {}).get("reresolve_s") or RERESOLVE_S)
    interval, next_at, n = base, now() + base, 0
    while rounds is None or n < rounds:
        n += 1
        sleep(60)
        try:                                             # CREDITS: calls paused for a refused voice - heard again?
            (unblock or unblock_if_speaks)(cfg, ctx, key, voice)
        except Exception as e:                           # noqa: BLE001
            log.warning("ElevenLabs voice un-pause check failed (%s)", type(e).__name__)
        try:
            flag = _kv_get(ctx, KV_RERESOLVE)
            want = sarah_voice(cfg, ctx)                 # the lock may have changed (Ray's /voice ... confirm)
            down = unavailable(_lctx(ctx)) is not None
            got = _RESOLVED.get(want) or _kv_resolved(_lctx(ctx), *want)
            on_wanted = got is not None and _same_voice(ctx, got[0], want[0]) and got[1] == want[1]
            if not flag and ((on_wanted and not down) or now() < next_at):
                continue
            if flag:
                _kv_set(ctx, KV_RERESOLVE, "")
            old, new = (once or reresolve_once)(cfg, key, voice, ctx)
            down = unavailable(_lctx(ctx)) is not None
            interval = base if (flag or new != old or down) else min(interval * 2, RERESOLVE_MAX_S)
            next_at = now() + interval
        except Exception as e:                           # noqa: BLE001 - never stops the agent
            log.warning("ElevenLabs voice re-check failed (%s)", type(e).__name__)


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
    """The voice is added in a thread: this call goes ahead at once in the same voice (no dead air, never another)."""
    import threading
    threading.Thread(target=fn, name="eleven-add", daemon=True).start()


def _usable_voice(api, vid: str, ctx=None, spawn=None, now=time.time) -> str | None:
    """The id to speak with for Sarah's voice; None when the account can't confirm it (VOICE-LOCK: never another
    voice - the spoken check decides). A library voice missing from the account is added (add_library_voice; its copy
    is the same voice and the chain tries it first)."""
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
            elif st in (401, 403):                       # VOICE-KEY: a speech-only key can't read voices -
                _mark_scoped(now)                        # the voice is checked by speaking (scoped_pick)
                miss = eleven_missing(body)
                _WHY[vid] = f"key can't read voices (HTTP {st}{' - missing ' + miss if miss else ''})"
                log.info("ElevenLabs: the key can't read voices (HTTP %s %s%s): checking voices by speaking", st,
                         eleven_error(body), f", missing permission {miss}" if miss else "")
                return SCOPED
            elif not ok:
                _WHY[vid] = f"voice check failed (HTTP {st} {eleven_error(body)})".strip()
                log.warning("ElevenLabs voice check failed (HTTP %s %s): the spoken check decides (same voice)", st,
                            eleven_error(body))
                return None                              # no answer: nothing added, the spoken check decides
        if ok:
            return cand
    _WHY[vid] = "voice not in the account yet (being added)"
    log.warning("ElevenLabs voice %s is not in the account yet: adding it (same voice, never another)", vid)
    return (spawn or _in_background)(lambda: add_library_voice(api, vid, ctx, now))


def sarah_voice(cfg: dict, ctx=None) -> tuple[str, str]:
    """VOICE-LOCK: (voice id, model) Sarah must speak in - the locked voice (kv voice.locked; Grace until her first
    spoken check seeds the lock) on the configured model; Flash when the credits guard asks (same voice)."""
    from .naturalness import ELEVENLABS_VOICES, settings
    from .voicelock import credits_saver, get_lock
    c = _lctx(ctx)
    lock = get_lock(c)
    model = str(settings(cfg).get("elevenlabs_model") or ELEVEN_DEFAULT_MODEL).strip()
    if credits_saver(c):
        model = ELEVEN_DEFAULT_MODEL
    return (lock["voice_id"] if lock else ELEVENLABS_VOICES["grace"]), model


def _voice_ids(ctx, vid: str) -> list[str]:
    """The ids of ONE voice: a library voice and its added copy in Ray's account (the copy first)."""
    c = _lctx(ctx)
    lib, copy = _kv_get(c, KV_ADDED_FOR), _kv_get(c, KV_ADDED_ID)
    ids = [_ELEVEN_ADDED.get(vid)]
    if lib and copy and vid == lib:
        ids.append(copy)
    ids.append(vid)
    if lib and copy and vid == copy:
        ids.append(lib)
    return [i for i in dict.fromkeys(ids) if i]


def _same_voice(ctx, a: str, b: str) -> bool:
    return a == b or a in _voice_ids(ctx, b)


def eleven_pick(cfg: dict, key: str, voice: str, api=None, ctx=None, spawn=None, now=time.time,
                probe=None) -> tuple[str, str]:
    """(voice id, model) the call uses. VOICE-LOCK (Ray 17 Dec 12:52: the voice is never switched): always Sarah's one
    voice (sarah_voice) - v4 Turbo once it spoke on Text to Dialogue, else Flash in the SAME voice; never Alice, Lily
    or Piper instead. The voice argument (limits / an old /voice pick) no longer chooses. A library voice missing from
    the account is added (add_library_voice, Ray approved 17 Dec). Before the spoken check has answered (a call right
    after start): the same voice on Flash."""
    ctx = _lctx(ctx)
    want, model = sarah_voice(cfg, ctx)
    if api is None:
        api = ElevenAPI(key)
    if _scoped_now(now):                                 # VOICE-KEY: known speech-only key - the spoken chain;
        if spawn is None:                                # a call: the key's rights re-checked in the background
            _recheck_scoped(api, want, now)              # (Ray may have widened them), never delaying the call
        return scoped_pick(cfg, key, want, model, ctx=ctx, spawn=spawn, probe=probe, now=now)
    _usable_voice(api, want, ctx, spawn, now)            # only adds a missing library voice; the spoken check decides
    return scoped_pick(cfg, key, want, model, ctx=ctx, spawn=spawn, probe=probe, now=now)


_MODEL_PENDING: set = set()


# ---------------------------------------------------------------- VOICE-KEY 17 Dec (Ray's 11:13 test: robotic)
# Ray's ElevenLabs key can make speech but not read voices or models (HTTP 401 missing_permissions on GET /v1/voices/<id>
# and /v1/models): the old check fell back to Lily on Flash, no tags, and Grace was never added. With such a key each
# (voice, model) is checked by SPEAKING 'Hi there.' on the WebSocket Pipecat streams on (ws_probe), the plain HTTP
# stream as a second opinion. Best first: the configured voice (Grace) on the configured model (v4 Turbo), then on
# Flash. VOICE-LOCK (Ray 12:52): no other voice after that - Alice and Lily are never used instead of Sarah's voice.
# ElevenLabs docs (Voice Library): library voices can be used "directly without saving them to My Voices" in the app,
# and "Voice Library voices are not available via the API to free tier users" - so whether Grace speaks through the API
# without being added depends on the plan: the spoken check finds out.
SCOPED = object()                                        # _usable_voice: the key can't read voices
_SCOPED: dict = {}                                       # {'key': True, 'at': t} once a 401 / 403 showed it
SCOPED_RECHECK_S = 600                                   # a 401 is never final: the key's rights re-read after this
_WHY: dict = {}                                          # why the call isn't on the wanted voice / model (metrics)
_RECHECK: dict = {}                                      # {'at': t, 'busy': bool} - the background rights re-check


def _mark_scoped(now=time.time) -> None:
    _SCOPED.update(key=True, at=now())


def _scoped_now(now=time.time) -> bool:
    """A speech-only key seen in the last SCOPED_RECHECK_S; older -> the normal checks run again (Ray may have
    widened the key: then Grace is added the usual way)."""
    if not _SCOPED.get("key"):
        return False
    if now() - float(_SCOPED.get("at") or 0) >= SCOPED_RECHECK_S:
        _SCOPED.clear()
        _RESOLVED.clear()
        return False
    return True


def _recheck_scoped(api, vid: str, now=time.time, spawn=None, every: float = 60.0) -> None:
    """At a call's start (at most once a minute, in the background): can the key read voices now? If so the
    speech-only mode ends and the next call takes the normal path (voice check, Grace added if missing)."""
    t = now()
    if _RECHECK.get("busy") or t - float(_RECHECK.get("at") or 0) < every:
        return
    _RECHECK.update(at=t, busy=True)

    def run():
        try:
            st, body = api.get("/v1/voices/" + vid)
            if st in (200, 400, 404):
                log.info("ElevenLabs: the key can read voices now (HTTP %s): normal voice checks again", st)
                _SCOPED.clear()
                _RESOLVED.clear()
                _ELEVEN_OK.pop(("voice", vid), None)
            elif st in (401, 403):
                miss = eleven_missing(body)
                if miss:
                    log.info("ElevenLabs: key still missing permission %s", miss)
        finally:
            _RECHECK["busy"] = False
    (spawn or _in_background)(run)
_RESOLVED: dict = {}                                     # (wanted voice, wanted model) -> (voice, model) this process
_RESOLVED_AT: dict = {}                                  # (wanted voice, wanted model) -> when the chain last ran


def _reresolve_due(ctx, want: str, model: str) -> bool:
    """kv voice.reresolve newer than this process's last chain run (and than kv's stored result) -> run it again."""
    import json
    try:
        rr = int(_kv_get(ctx, "voice.reresolve") or 0)
    except ValueError:
        return False
    if not rr:
        return False
    last = _RESOLVED_AT.get((want, model), 0)
    try:
        last = max(last, int((json.loads(_kv_get(ctx, KV_RESOLVED) or "{}") or {}).get("at") or 0))
    except (ValueError, AttributeError, TypeError):
        pass
    return rr > last
_CHAIN_PENDING: set = set()
KV_RESOLVED = "voice.elevenlabs_resolved"                # json: want, voice, model, how, at
KV_PERM_ASKED = "voice.elevenlabs_perm_asked"            # the day Ray was last asked to widen the key
PERMISSION_HELP = ("ElevenLabs key: Sarah can't use Grace because the API key in Settings can only make speech. In "
                   "ElevenLabs, Developers > API keys, edit that key: set Voices to 'Read + Write' (so the bot can add "
                   "Grace) and Models to 'Read', then save. Nothing else needs changing.")


def http_probe(key: str, vid: str, model: str, vs: dict, timeout: float = 6.0) -> tuple[bool, str]:
    """('Hi there.' came back as audio over POST /v1/text-to-speech/<voice>/stream?, why not) - the second check."""
    import httpx
    try:
        with httpx.Client(timeout=timeout, headers={"xi-api-key": key}) as c:
            with c.stream("POST", f"{ELEVEN_API}/v1/text-to-speech/{vid}/stream",
                          params={"output_format": "pcm_16000"},
                          json={"text": "Hi there.", "model_id": model, "voice_settings": vs}) as r:
                if r.status_code != 200:
                    try:
                        body = r.read()
                        import json as _j
                        why = eleven_error(_j.loads(body or b"{}"))
                    except Exception:                    # noqa: BLE001
                        why = ""
                    return False, f"HTTP {r.status_code} {why}".strip()
                for chunk in r.iter_bytes():
                    if chunk:
                        return True, "audio"
                return False, "no audio"
    except Exception as e:                               # noqa: BLE001 - never the key
        return False, type(e).__name__


KV_DESIGNED = "voice.designed_id"                        # VOICE-DESIGN: Ray's saved bespoke voice (tried first)
KV_RERESOLVE = "voice.reresolve"                        # epoch s: a newer value makes the next call re-run the check


def _chain(cfg: dict, want: str, model: str, ids: list | None = None) -> list[tuple[str, str]]:
    """VOICE-LOCK: ONE voice only - its ids (an added copy first) on the wanted model (v4 Turbo), then on Flash. Never
    another voice (Alice / Lily were the old fallbacks: removed, Ray 17 Dec 12:52)."""
    ids = [i for i in dict.fromkeys(ids or [want]) if i]
    out = []
    for m in (model, ELEVEN_DEFAULT_MODEL):
        for v in ids:
            if (v, m) not in out:
                out.append((v, m))
    return out


def _kv_resolved(ctx, want: str, model: str):
    import json
    raw = _kv_get(ctx, KV_RESOLVED)
    try:
        d = json.loads(raw) if raw else None
    except ValueError:
        return None
    if isinstance(d, dict) and d.get("want") == f"{want}|{model}" and d.get("voice") and d.get("model"):
        return str(d["voice"]), str(d["model"])
    return None


def resolve_chain(cfg: dict, key: str, want: str, model: str, ctx=None, probe=None, hprobe=None,
                  now=time.time, tprobe=None) -> tuple[str, str]:
    """VOICE-LOCK: the first (id, model) of _chain - Sarah's one voice, v4 Turbo then Flash - that speaks; remembered
    for the process and in kv voice.elevenlabs_resolved; every step logged (status / ElevenLabs' reason, never the key).
    No lock yet: this is Grace's check and her first success seeds the lock (no other voice is ever seeded). Nothing
    speaks: kv voice.unavailable (no calls start), Ray told (once an hour at most); the nominal pair returned is the
    same voice on Flash, never another voice."""
    import json

    from .naturalness import ELEVENLABS_VOICES, elevenlabs_voice_settings
    from .voicelock import alert_ray, clear_unavailable, get_lock, mark_unavailable, set_lock
    ctx = _lctx(ctx)
    vs = elevenlabs_voice_settings(cfg)
    names = {i: n.title() for n, i in ELEVENLABS_VOICES.items()}
    lock = get_lock(ctx)
    title = (lock or {}).get("name") or names.get(want) or "Sarah's voice"
    ids = _voice_ids(ctx, want)
    for i in ids:
        names.setdefault(i, title)
    tried = []
    pick = None
    _RESOLVED_AT[(want, model)] = int(now())
    for vid, m in _chain(cfg, want, model, ids=ids):
        if is_dialogue_model(m):                         # V4-TTD: v3 / v4 speak only on the Text to Dialogue socket
            if v4_transport(cfg) == "off":
                tried.append(f"{names.get(vid, vid)} on {m}: skipped (voice.v4_transport off)")
                continue
            ok, why = (tprobe or probe or ttd_probe)(key, vid, m, vs)
            if not ok:
                tried.append(f"{names.get(vid, vid)} on {m}: text-to-dialogue {why}")
                continue
            tried.append(f"{names.get(vid, vid)} on {m}: ok (text-to-dialogue)")
            pick, how, transport = (vid, m), "spoken check (text-to-dialogue websocket)", "dialogue"
            break
        ok, why = (probe or ws_probe)(key, vid, m, vs)
        how = "spoken check (websocket)"
        if not ok:
            hok, hwhy = (hprobe or http_probe)(key, vid, m, vs)
            tried.append(f"{names.get(vid, vid)} on {m}: websocket {why}; http {'ok' if hok else hwhy}")
            if not hok or "ImportError" not in why:      # the call streams on the websocket: it must work there
                continue
            how = "spoken check (http; websocket library missing)"
        tried.append(f"{names.get(vid, vid)} on {m}: ok")
        pick, transport = (vid, m), ("websocket" if "websocket" in how.split("(")[-1][:9] else "http")
        break
    if pick is None:                                     # VOICE-LOCK: her voice can't speak - no calls, never another
        nominal = (ids[0], ELEVEN_DEFAULT_MODEL)
        _RESOLVED[(want, model)] = nominal
        _RESOLVED_AT[(want, model)] = now()
        _CHAIN_PENDING.discard((want, model))
        why = ("spoken check: " + " | ".join(tried))[:300]
        _WHY[(want, model)] = why
        mark_unavailable(ctx, title, " | ".join(tried), now)
        log.warning("ElevenLabs voice chain (spoken check%s): %s -> %s can't speak on any model: NO calls until she "
                    "does (no other voice is ever used); checked again every 10 min", ", speech-only key"
                    if _SCOPED.get("key") else "", " | ".join(tried), title)
        alert_ray(ctx, title, " | ".join(tried), now)
        if _SCOPED.get("key"):                           # the key's rights may be the reason: Ray can fix it
            _ask_ray_for_permissions(ctx, now)
        return nominal
    _ELEVEN_OK[("voice", pick[0])] = True
    _ELEVEN_OK[("model", pick[1], pick[0])] = True
    if lock is None:                                     # Grace's first spoken check seeds Sarah's one voice
        set_lock(ctx, pick[0], title, "first spoken check (Grace, automatic)", now)
        _RESOLVED[(pick[0], model)] = pick
        _RESOLVED_AT[(pick[0], model)] = now()
        _kv_set(ctx, KV_RESOLVED, json.dumps({"want": f"{pick[0]}|{model}", "voice": pick[0], "model": pick[1],
                                              "how": how, "transport": transport, "at": int(now())}))
    else:
        _kv_set(ctx, KV_RESOLVED, json.dumps({"want": f"{want}|{model}", "voice": pick[0], "model": pick[1],
                                              "how": how, "transport": transport, "at": int(now())}))
    clear_unavailable(ctx)
    _RESOLVED[(want, model)] = pick
    _RESOLVED_AT[(want, model)] = now()
    _CHAIN_PENDING.discard((want, model))
    _WHY[(want, model)] = ("spoken check: " + " | ".join(tried))[:300] if pick[1] != model else None
    log.info("ElevenLabs voice chain (spoken check%s): %s -> using %s on %s",
             ", speech-only key" if _SCOPED.get("key") else "", " | ".join(tried), names.get(pick[0], pick[0]), pick[1])
    return pick


def _name(pair) -> str:
    from .naturalness import ELEVENLABS_VOICES
    names = {i: n for n, i in ELEVENLABS_VOICES.items()}
    return f"{names.get(pair[0], pair[0])} on {pair[1]}"


def pick_reason(want: str, model: str, got: tuple[str, str]) -> str | None:
    """Why this call isn't on the wanted voice / model (None when it is) - for voice_calls.metrics, never the key."""
    if got == (want, model):
        return None
    return (_WHY.get((want, model)) or _WHY.get(want) or _WHY.get(("model", model, got[0]))
            or "not checked yet (first call after start)")


def _ask_ray_for_permissions(ctx, now=time.time) -> None:
    import datetime
    log.warning(PERMISSION_HELP)
    day = datetime.datetime.fromtimestamp(now(), datetime.timezone.utc).date().isoformat()
    if _kv_get(ctx, KV_PERM_ASKED) == day:
        return
    _kv_set(ctx, KV_PERM_ASKED, day)
    try:
        if _db(ctx) is not None:
            _db(ctx).queue_for_ray("voice_key", "ElevenLabs key: allow Voices and Models", PERMISSION_HELP)
    except Exception:                                    # noqa: BLE001
        log.warning("could not queue the ElevenLabs key note for Ray")


def scoped_pick(cfg: dict, key: str, want: str, model: str, ctx=None, spawn=None, probe=None, hprobe=None,
                now=time.time) -> tuple[str, str]:
    """A speech-only key: the spoken chain's answer. Known (this process, or kv from an earlier start) -> at once; else
    the chain runs via spawn (start-up: inline; a call: in the background, never delaying it) and this call uses the
    same voice on Flash. VOICE-LOCK: a remembered pick in ANOTHER voice (kv from before the lock, e.g. Alice) is
    ignored - the chain runs again for Sarah's one voice."""
    ctx = _lctx(ctx)
    hit = _RESOLVED.get((want, model)) or _kv_resolved(ctx, want, model)
    if hit and not _same_voice(ctx, hit[0], want):
        log.info("ElevenLabs: remembered pick %s is not Sarah's voice: checking her voice again", _name(hit))
        _RESOLVED.pop((want, model), None)
        hit = None
    if hit and _reresolve_due(ctx, want, model) and (want, model) not in _CHAIN_PENDING:
        # Ray changed the voice (confirm) -> the spoken check runs again (start-up: inline; a call: in the background,
        # this call keeps the last good pair of the same voice - never another voice, never a wait)
        _CHAIN_PENDING.add((want, model))
        got = (spawn or _in_background)(lambda: resolve_chain(cfg, key, want, model, ctx, probe, hprobe, now))
        if isinstance(got, tuple):
            return got
    if hit:
        _RESOLVED[(want, model)] = hit
        if hit != (want, model):
            _WHY.setdefault((want, model), "checked by speaking, " + _name(hit))
        return hit
    fallback = (_voice_ids(ctx, want)[0], ELEVEN_DEFAULT_MODEL)   # VOICE-LOCK: the same voice on Flash, never Lily
    _WHY[(want, model)] = "spoken check still running (first call after start)"
    if (want, model) in _CHAIN_PENDING:
        return fallback
    _CHAIN_PENDING.add((want, model))
    got = (spawn or _in_background)(lambda: resolve_chain(cfg, key, want, model, ctx, probe, hprobe, now))
    return got if isinstance(got, tuple) else fallback


def verify_model(api, key: str, vid: str, model: str, vs: dict | None = None, probe=None) -> bool:
    """HUMAN-B 17 Dec: may this call's voice speak on `model` (e.g. eleven_v4_turbo) through the same WebSocket
    Pipecat uses? GET /v1/models (on the account, can do text to speech), then a 'Hi there.' probe in that voice
    with the call's voice settings that must come back as audio. Cached per model + voice; any refusal -> Flash,
    with the reason logged (HTTP status / ElevenLabs' close reason, never the key)."""
    def done(ok: bool, why: str) -> bool:
        _ELEVEN_OK[("model", model, vid)] = ok
        if not ok:
            _WHY[("model", model, vid)] = f"{model} refused: {why}"
        _MODEL_PENDING.discard(("model", model, vid))
        (log.info if ok else log.warning)("ElevenLabs model %s with voice %s: %s%s", model, vid,
                                          "ok" if ok else "refused - using " + ELEVEN_DEFAULT_MODEL + ": ", "" if ok
                                          else why)
        return ok
    st, body = api.get("/v1/models")
    if st in (401, 403):                                 # VOICE-KEY: a speech-only key can't list models
        _mark_scoped()
        _MODEL_PENDING.discard(("model", model, vid))
        log.info("ElevenLabs: the key can't list models (HTTP %s %s): checking %s by speaking", st,
                 eleven_error(body), model)
        ok, why = (probe or ws_probe)(key, vid, model, vs or {})
        return done(ok, why)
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



# ---------------------------------------------------------------- V4-TTD 17 Dec (Ray: 'our sarah should have emotions')
# ElevenLabs docs (TTS vs TTD websockets; TTD websocket reference): the text-to-speech stream-input / multi-stream-input
# websockets the calls used do NOT take eleven_v3 / eleven_v4 (the 12:06 HTTP 400); those models speak on the Text to
# Dialogue websocket only - first message registers 'voices', then 'inputs': [{text, voice_id, new_turn}], 'flush';
# 'is_final' ends a context; 20 s inactivity limit (keep_alive). Pipecat 1.18 ships ElevenLabsDialogueTTSService
# (pipecat.services.elevenlabs.dialogue.tts) on wss://api.elevenlabs.io/v1/text-to-dialogue/multi-stream-input with
# context_id per message, default model eleven_v4_turbo - the probe below speaks exactly that protocol, so a pair is
# used on a call only once it has spoken the way the call will speak it.
DIALOGUE_STALL_S = 1.5                                   # no audio this long after a sentence -> Flash for the call


def is_dialogue_model(model: str | None) -> bool:
    """eleven_v3* / eleven_v4* - the models only the Text to Dialogue endpoints serve."""
    return str(model or "").strip().lower().startswith(("eleven_v3", "eleven_v4"))


def v4_transport(cfg: dict | None) -> str:
    """limits voice.v4_transport: 'dialogue' (default - v4 through Text to Dialogue, only if its probe speaks) |
    'off' (v4 never tried: Flash voices only)."""
    v = str((cfg or {}).get("v4_transport") or "dialogue").strip().lower()
    return v if v in ("dialogue", "off") else "dialogue"


def ttd_url(model: str) -> str:
    return (f"wss://api.elevenlabs.io/v1/text-to-dialogue/multi-stream-input?model_id={model}"
            "&output_format=pcm_16000")


def ttd_voice_settings(vs: dict | None) -> dict:
    """Text to Dialogue reads 'stability', and 'similarity' on v4 (ElevenLabs TTD websocket / convert reference;
    clone_strength is for professional clones): the other text-to-speech settings would suggest an effect they don't
    have. 'similarity' only when set explicitly (limits voice.elevenlabs_v4_similarity, ttd_extra)."""
    out = {}
    st = (vs or {}).get("stability")
    if st is not None:
        out["stability"] = float(st)
    sim = (vs or {}).get("similarity")
    if sim is not None:
        out["similarity"] = max(0.0, min(1.0, float(sim)))
    return out


def ttd_extra(cfg: dict | None) -> dict:
    """PHONE-AUDIO: limits voice.elevenlabs_v4_similarity (0-1; unset = ElevenLabs' default 0.75, not sent)."""
    v = (cfg or {}).get("elevenlabs_v4_similarity")
    try:
        return {"similarity": max(0.0, min(1.0, float(v)))} if v not in (None, "") else {}
    except (TypeError, ValueError):
        return {}


def ttd_probe(key: str, vid: str, model: str, vs: dict, timeout: float = 6.0) -> tuple[bool, str]:
    """('Hi there.' came back as audio on the Text to Dialogue websocket?, why not) - Pipecat's
    ElevenLabsDialogueTTSService protocol: a context registers the voice, one input, a flush. ~10 characters."""
    import asyncio
    import json

    async def go():
        import websockets
        try:
            conn = websockets.connect(ttd_url(model), additional_headers={"xi-api-key": key}, open_timeout=timeout)
        except TypeError:                                # older websockets: extra_headers
            conn = websockets.connect(ttd_url(model), extra_headers={"xi-api-key": key}, open_timeout=timeout)
        async with conn as ws:
            init = {"context_id": "probe", "voices": [vid]}
            if ttd_voice_settings(vs):
                init["voice_settings"] = ttd_voice_settings(vs)
            for msg in (init, {"context_id": "probe", "inputs": [{"text": "Hi there. ", "voice_id": vid,
                                                                  "new_turn": True}]},
                        {"context_id": "probe", "flush": True}):
                await ws.send(json.dumps(msg))
            while True:
                got = json.loads(await asyncio.wait_for(ws.recv(), timeout))
                if got.get("audio"):
                    try:
                        await ws.send(json.dumps({"close_socket": True}))
                    except Exception as e:               # noqa: BLE001 - it spoke; closing is a courtesy
                        log.debug("text-to-dialogue probe close: %s", type(e).__name__)
                    return True, "audio"
                err = got.get("error") or (got.get("message") if got.get("code") or got.get("error") else None)
                if err:
                    return False, (str(got.get("error") or "") + " " + str(got.get("message") or "")).strip()[:80]
                if got.get("is_final"):
                    return False, "no audio before is_final"
    try:
        return asyncio.run(asyncio.wait_for(go(), timeout * 2))
    except Exception as e:                               # noqa: BLE001 - refused: why (never the key)
        rcvd = getattr(e, "rcvd", None)
        reason = getattr(rcvd, "reason", "") or getattr(e, "reason", "") or ""
        status = getattr(getattr(e, "response", None), "status_code", None) or getattr(e, "status_code", None)
        return False, f"{type(e).__name__}{' HTTP ' + str(status) if status else ''}{': ' + reason[:60] if reason else ''}"


def _flow_cfg(cfg) -> bool:
    from .naturalness import lesson_on
    return lesson_on(cfg, "voice_flow")


def flowing(voice) -> bool:
    """SARAH-VOICE lesson 7: this reply goes to the voice as ONE utterance (LLMFullResponseStartFrame, each sentence
    an AggregatedTextFrame in the same Text to Dialogue context, LLMFullResponseEndFrame) - the call's voice is v4
    and limits voice.voice_flow is on for it (true, or 'robot': robot calls + Ray's own test phone). After a failover
    to Flash (policy.model) every reply goes back to one TTSSpeakFrame a sentence."""
    return bool(voice is not None and getattr(voice, "flow", False) and is_dialogue_model(getattr(voice, "model", None)))


class Utterance:
    """SARAH-VOICE lesson 7: one reply's sentences to the voice. Before, each sentence was a TTSSpeakFrame - on v4 a
    Text to Dialogue context of its own with new_turn true, so her tune started afresh at every sentence (people's
    flows across a turn). Flowing (agent.flowing: v4 and limits voice.voice_flow on): LLMFullResponseStartFrame before
    the first sentence, each sentence an AggregatedTextFrame in the turn's ONE context (new_turn only on the first;
    LeadbotDialogueTTS flushes each at once, so the first is heard as soon as it's ready, as before), and
    LLMFullResponseEndFrame when the reply ends (end()) - after a barge-in too (Pipecat's interruption has already
    dropped the turn's context; the end frame then does nothing). v4 giving up mid-reply -> the rest a TTSSpeakFrame
    a sentence. frames: (AggregatedTextFrame, LLMFullResponseStartFrame, LLMFullResponseEndFrame, TextType), or None
    (this Pipecat lacks them: a TTSSpeakFrame a sentence)."""

    def __init__(self, push, voice, speak_cls, frames=None):
        self.push, self.voice, self.speak_cls, self.frames = push, voice, speak_cls, frames
        self.on = frames is not None and flowing(voice)
        self.open = False

    async def say(self, words: str) -> None:
        if self.on and not flowing(self.voice):          # v4 gave up mid-reply: the rest a sentence at a time
            self.on = False
            await self.end()
        if not self.on:
            await self.push(self.speak_cls(words))
            return
        agg, start, _end, tt = self.frames
        if not self.open:                                # the reply's one utterance opens with its first sentence
            self.open = True
            await self.push(start())
            if self.voice is not None:
                self.voice.stats["flow_replies"] = self.voice.stats.get("flow_replies", 0) + 1
        await self.push(agg(words, tt.SENTENCE))

    async def end(self) -> None:
        if self.open:
            self.open = False
            await self.push(self.frames[2]())


def dialogue_watchdog(base, stall_s: float | None = None, extra: dict | None = None, flush_each: bool = False):
    """A subclass of Pipecat's ElevenLabsDialogueTTSService (base) that gives up on v4 for the rest of the call - and
    says the stuck sentence again on Flash - when Text to Dialogue errors or sends no audio within stall_s of a
    sentence. It marks itself unusable (Pipecat's ServiceSwitcher failover moves to the Flash service) and keeps the
    sentences still waiting in leadbot_pending; the switcher's on_service_switched hands them to the Flash voice."""
    import asyncio
    stall = DIALOGUE_STALL_S if stall_s is None else float(stall_s)

    class LeadbotDialogueTTS(base):
        def _set_voice_settings(self):                   # PHONE-AUDIO: + 'similarity' (v4) when limits set it
            parent = getattr(super(), "_set_voice_settings", None)
            vs = (parent() if callable(parent) else None) or {}
            return {**vs, **(extra or {})} or None

        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.leadbot_failed = None                   # why, once given up on
            self.leadbot_pending: list = []              # sentences to say again on Flash
            self.leadbot_on_fail = None                  # callback(why) - the call's VoicePolicy goes to Flash
            self._lb_wait: dict = {}                     # context id -> (monotonic t, text) until its first audio
            self.leadbot_flush_each = bool(flush_each)   # SARAH-VOICE lesson 7: one context a reply - each sentence

        async def run_tts(self, text, context_id):        # is flushed at once (TTD otherwise waits for ~40 chars)
            if self.leadbot_failed is None:
                self._lb_wait.setdefault(context_id, (time.monotonic(), text))
                self._lb_watch_spawn(context_id)
            async for frame in super().run_tts(text, context_id):
                yield frame
            if self.leadbot_flush_each:
                try:
                    await self.flush_audio(context_id)
                except Exception as e:                   # noqa: BLE001 - the close at the reply's end still flushes
                    log.debug("flush: %s", type(e).__name__)

        def _lb_watch_spawn(self, context_id):
            mk = getattr(self, "create_task", None)
            coro = self._lb_watch(context_id)
            if callable(mk):
                mk(coro)
            else:                                        # (stand-ins)
                asyncio.ensure_future(coro)

        async def _lb_watch(self, context_id):
            await asyncio.sleep(stall)
            got = self._lb_wait.get(context_id)
            if got is not None and self.leadbot_failed is None:
                await self.push_error(f"text-to-dialogue: no audio {stall:.1f} s after a sentence")

        async def _handle_message(self, msg):
            if isinstance(msg, dict) and msg.get("audio") and msg.get("context_id"):
                self._lb_wait.pop(msg["context_id"], None)
            await super()._handle_message(msg)

        async def on_audio_context_interrupted(self, context_id):
            self._lb_wait.clear()                        # a barge-in: none of the cut reply is owed any more
            # (TIMING5: a sentence still waiting for its audio was said again on Flash after a barge-in)
            await super().on_audio_context_interrupted(context_id)

        async def push_error(self, error_msg, exception=None, **kw):
            if self.leadbot_failed is None:              # the first error: v4 is done for this call
                self.leadbot_failed = str(error_msg)[:120]
                self.leadbot_pending = [t for _, t in sorted(self._lb_wait.values(), key=lambda x: x[0])]
                self._lb_wait.clear()
                log.warning("ElevenLabs v4 (Text to Dialogue) %s: Flash for the rest of this call%s",
                            self.leadbot_failed, f", {len(self.leadbot_pending)} sentence(s) said again"
                            if self.leadbot_pending else "")
                if callable(self.leadbot_on_fail):
                    try:
                        self.leadbot_on_fail(self.leadbot_failed)
                    except Exception as e:               # noqa: BLE001
                        log.warning("ElevenLabs v4: policy not switched to Flash (%s)", type(e).__name__)
                kw["force_treat_as_permanent"] = True
            try:
                await super().push_error(error_msg, exception, **kw)
            except TypeError:                            # an older Pipecat without force_treat_as_permanent
                kw.pop("force_treat_as_permanent", None)
                await super().push_error(error_msg, exception, **kw)
                if hasattr(self, "set_usable"):
                    await self.set_usable(False)
    LeadbotDialogueTTS.__name__ = "LeadbotDialogueTTS"
    return LeadbotDialogueTTS


def failover_voice(dialogue, flash, switcher_cls=None, failover_cls=None):
    """Pipecat's ServiceSwitcher with the failover strategy: the v4 dialogue voice first, the Flash voice (same
    voice id) as the backup. The switcher carries the call's VoicePolicy (.leadbot_voice); on a switch the policy
    becomes Flash's (no tags), and the sentences the dialogue voice owed are said on Flash (leadbot_resay, bound by
    build_pipeline to the Bridge). No switcher in this Pipecat -> the Flash voice alone (never a silent call)."""
    if switcher_cls is None or failover_cls is None:
        try:
            from pipecat.pipeline.service_switcher import ServiceSwitcher, ServiceSwitcherStrategyFailover
            switcher_cls, failover_cls = switcher_cls or ServiceSwitcher, failover_cls or ServiceSwitcherStrategyFailover
        except ImportError:
            log.warning("ElevenLabs v4: this Pipecat has no ServiceSwitcher - Flash voice")
            return flash
    sw = switcher_cls(services=[dialogue, flash], strategy_type=failover_cls)
    pol = getattr(dialogue, "leadbot_voice", None)
    fpol = getattr(flash, "leadbot_voice", None)
    sw.leadbot_voice = pol
    sw.leadbot_resay = None
    sw.leadbot_dialogue, sw.leadbot_flash = dialogue, flash

    def on_fail(why: str) -> None:
        if isinstance(pol, VoicePolicy):
            pol.model = getattr(fpol, "model", None) or ELEVEN_DEFAULT_MODEL
            pol.can_tag, pol.allow = False, ()
            pol.tags_off = "v4 gave up mid-call: Flash reads tags out"
            pol.fallback = f"v4 (text-to-dialogue) gave up mid-call: {why}"[:200]
    dialogue.leadbot_on_fail = on_fail

    async def switched(_strategy, service):
        if service is not flash:
            return
        owed, dialogue.leadbot_pending = list(getattr(dialogue, "leadbot_pending", []) or []), []
        for text in owed:
            if callable(sw.leadbot_resay):
                await sw.leadbot_resay(text)
    strat = getattr(sw, "strategy", None) or getattr(sw, "_strategy", None)
    add = getattr(strat, "add_event_handler", None)
    if callable(add):
        add("on_service_switched", switched)
    return sw

FLASH_STALL_S = 5.0                                      # VOICE-LOCK: Flash silent this long after a sentence -> call ends


def flash_watchdog(base, stall_s: float | None = None):
    """VOICE-LOCK (Ray 12:52: the voice is never switched): Sarah's Flash voice - the last model of her ONE voice -
    noticing mid-call that it can't speak: a sentence with no audio within stall_s (an ElevenLabs error included; a
    barge-in cancels the wait) -> leadbot_fail(why) once, which calls leadbot_on_dead(why): the call's hook logs it,
    counts voice_failed_midcall and ends the call gracefully. Never another voice. base not a class: returned as is."""
    import asyncio
    import inspect
    if not isinstance(base, type):
        return base
    stall = FLASH_STALL_S if stall_s is None else float(stall_s)

    class LeadbotFlashTTS(base):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.leadbot_dead = None                     # why, once Flash failed too
            self.leadbot_on_dead = None                  # callback(why), sync or async - set per call (on_call)
            self._lb_audio_at = 0.0
            self._lb_cut_at = 0.0

        async def run_tts(self, text, *a, **kw):
            if self.leadbot_dead is None and str(text or "").strip():
                self._lb_watch_spawn(time.monotonic())
            async for frame in super().run_tts(text, *a, **kw):
                yield frame

        def _lb_watch_spawn(self, t0):
            mk = getattr(self, "create_task", None)
            coro = self._lb_watch(t0)
            if callable(mk):
                mk(coro)
            else:                                        # (stand-ins)
                asyncio.ensure_future(coro)

        async def _lb_watch(self, t0):
            await asyncio.sleep(stall)
            if self.leadbot_dead is None and self._lb_audio_at < t0 and self._lb_cut_at < t0:
                await self.leadbot_fail(f"Flash: no audio {stall:.1f} s after a sentence")

        async def push_frame(self, frame, *a, **kw):
            if "Audio" in type(frame).__name__:          # TTSAudioRawFrame: she is speaking
                self._lb_audio_at = time.monotonic()
            await super().push_frame(frame, *a, **kw)

        async def process_frame(self, frame, *a, **kw):
            if "Interruption" in type(frame).__name__:   # a barge-in: the sentence is not owed any more
                self._lb_cut_at = time.monotonic()
            await super().process_frame(frame, *a, **kw)

        async def leadbot_fail(self, why: str):
            if self.leadbot_dead is not None:
                return
            self.leadbot_dead = str(why)[:160]
            log.warning("ElevenLabs: Sarah's voice failed mid-call on Flash too (%s): ending the call - never "
                        "another voice", self.leadbot_dead)
            pol = getattr(self, "leadbot_voice", None)
            if isinstance(pol, VoicePolicy):
                pol.stats["voice_failed_midcall"] = 1
            cb = self.leadbot_on_dead
            if callable(cb):
                try:
                    r = cb(self.leadbot_dead)
                    if inspect.isawaitable(r):
                        await r
                except Exception as e:                   # noqa: BLE001
                    log.warning("ending the call after the voice failed: %s", type(e).__name__)
    LeadbotFlashTTS.__name__ = getattr(base, "__name__", "LeadbotFlashTTS")
    LeadbotFlashTTS.__qualname__ = LeadbotFlashTTS.__name__
    return LeadbotFlashTTS


def on_voice_dead(tts, fn) -> int:
    """Hook fn(why) onto the call's Flash voice(s) (the plain one, or the switcher's backup). -> hooks set."""
    n = 0
    for svc in (tts, getattr(tts, "leadbot_flash", None)):
        if svc is not None and hasattr(svc, "leadbot_dead"):
            svc.leadbot_on_dead = fn
            n += 1
    return n


class VoicePolicy:
    """What the built voice can do (on the TTS service as .leadbot_voice): its model, whether it follows emotion
    tags, which tags, and this call's counts (tags spoken / dropped) for voice_calls.metrics."""

    def __init__(self, model: str | None, cfg: dict | None = None):
        from .naturalness import emotion_tags, model_takes_tags
        self.model = model or None
        self.can_tag = model_takes_tags(model)
        self.allow = emotion_tags(cfg) if self.can_tag else ()
        if self.allow:                                   # SARAH-VOICE: '[calm]' only where voice.expressive is on
            from .delivery import DEFAULT, EXTRA_TAGS, SWITCH
            from .naturalness import lesson_on
            if lesson_on(cfg, SWITCH, DEFAULT):
                self.allow = tuple(self.allow) + tuple(t for t in EXTRA_TAGS if t not in self.allow)
        self.stats = {"tags_spoken": 0, "tags_dropped": 0}
        # STYLE 17 Dec (calls 6-8: tags_dropped 3/6/1, tags_spoken 0 on v4): why this call's voice speaks no tag at all
        self.tags_off = None if self.allow else ("limits voice.emotion off" if self.can_tag else
                                                 f"{model or 'this voice'} reads tags out (Flash)")
        self.voice, self.fallback = None, None           # VOICE-KEY: the voice actually used, why not the wanted one
        from .naturalness import lesson_on               # SARAH-VOICE lesson 7: a reply's sentences as ONE v4
        self.flow = is_dialogue_model(model) and lesson_on(cfg, "voice_flow")   # utterance (limits voice.voice_flow)
        self.cfg, self.sink = cfg, None                  # CREDITS: a backup voice counts into the call's policy

    def spoke(self, text: str) -> None:
        """CREDITS: characters sent to the voice and their estimated ElevenLabs credits (credits.multiplier of the
        model that spoke them) -> voice_calls.metrics tts_chars / tts_credits_est."""
        n = len(text or "")
        if not n:
            return
        from .credits import multiplier
        tgt = self.sink if isinstance(self.sink, VoicePolicy) else self
        try:                                             # SARAH-VOICE lesson 8: the pause cues the voice is given
            from .naturalness import pause_cues
            c, w = pause_cues(text)
            tgt.stats["voice_cues"] = tgt.stats.get("voice_cues", 0) + c
            tgt.stats["voice_words"] = tgt.stats.get("voice_words", 0) + w
        except Exception:                                # noqa: BLE001 - a count never costs a word
            pass
        tgt.stats["tts_chars"] = tgt.stats.get("tts_chars", 0) + n
        tgt.stats["tts_credits_est"] = round(tgt.stats.get("tts_credits_est", 0) + n * multiplier(self.model,
                                                                                                    self.cfg), 1)

    def turn(self, text: str, budget: list) -> str:
        """A turn's piece for the voice: tags kept per naturalness.voice_tags (counted), all removed on Flash."""
        from .naturalness import voice_tags
        out, kept, dropped = voice_tags(text, self.can_tag, budget, self.allow)
        self.stats["tags_spoken"] += kept
        self.stats["tags_dropped"] += dropped
        return out

    def metrics(self) -> dict:
        out = {"tts_model": self.model, **self.stats}
        if self.tags_off and (self.stats.get("tags_dropped") or not self.allow):
            out["tags_off"] = self.tags_off
        if self.voice:
            out["tts_voice"] = self.voice
        if self.fallback:
            out["tts_fallback"] = self.fallback
        if self.stats.get("voice_words"):                # SARAH-VOICE lesson 8: cues per 100 words, next to pauses
            out["voice_cues_per_100w"] = round(100 * self.stats.get("voice_cues", 0) / self.stats["voice_words"], 1)
        return out


def speak_transforms(model: str | None = None, allow=None, skip: tuple = (), count=None, brand=None,
                     light: bool = False) -> list:
    """Pipecat's text_transforms: every piece of text goes through naturalness.speak_text on its way to the voice
    (never into the transcript, which keeps the approved wording). The last guard on tags: on a model without tags
    (Flash would read '[laughs]' out) every [tag] is removed; on v4 only allowlisted ones, one a sentence."""
    from .naturalness import EMOTION_TAGS, model_takes_tags, speak_text, voice_tags
    can_tag = model_takes_tags(model)
    allow = EMOTION_TAGS if allow is None else allow

    async def spoken(text, text_type=None):
        try:
            out = speak_text(voice_tags(text, can_tag, None, allow)[0], skip, brand, light)
        except Exception:                                # noqa: BLE001 - the words as written beat silence
            from .naturalness import strip_tags
            out = strip_tags(text)
        if count is not None:                            # CREDITS: what the voice is sent (and billed for)
            try:
                count(out)
            except Exception:                            # noqa: BLE001 - a count never costs a word
                log.debug("credit count failed")
        return out
    return [("*", spoken)]


def elevenlabs_tts(cfg: dict, key: str, voice: str, cls=None, api=None, ctx=None, spawn=None, probe=None, dcls=None,
                   switcher=None):
    """ElevenLabs through Pipecat 1.18's Settings API (voice_id= / model= are deprecated): the natural phone-voice
    settings from limits (naturalness.elevenlabs_voice_settings), PCM at exactly the pipeline's 16 kHz (the rate
    Asterisk's slin16 carries: one resample, Asterisk's to the 8 kHz phone line, never two) and the spoken-form
    text transform. Older Pipecat without Settings / text_transforms: the same voice the old way."""
    from .naturalness import elevenlabs_voice_settings
    if cls is None:
        from pipecat.services.elevenlabs.tts import ElevenLabsTTSService as cls
    from .naturalness import elevenlabs_voice_id, settings as _settings
    want = (elevenlabs_voice_id(voice), str(_settings(cfg).get("elevenlabs_model") or ELEVEN_DEFAULT_MODEL).strip())
    vid, model = eleven_pick(cfg, key, voice, api=api, ctx=ctx, spawn=spawn, probe=probe)
    why = pick_reason(want[0], want[1], (vid, model))
    vs = elevenlabs_voice_settings(cfg)
    S = getattr(cls, "Settings", None)
    if S is not None:
        kw = {"api_key": key, "sample_rate": AUDIO_RATE,
              "settings": S(**_only_known(S, {"voice": vid, "model": model, **vs}))}
    else:
        kw = {"api_key": key, "sample_rate": AUDIO_RATE, "voice_id": vid, "model": model}
    log.info("ElevenLabs voice %s, model %s%s", vid, model, f" (wanted {_name(want)}: {why})" if why else "")
    if is_dialogue_model(model):                         # V4-TTD: v4 speaks on Text to Dialogue, Flash as backup
        return dialogue_tts(cfg, key, vid, model, vs, cls, why, dcls=dcls, switcher=switcher)
    from . import pronounce                              # PRONUNCIATION: Sarah UK dictionary in the socket's first message
    skip = ()
    locs = pronounce.pipecat_locators(cls)
    if locs:
        kw["pronunciation_dictionary_locators"], skip = locs, pronounce.COVERED
    svc = spoken_voice(flash_watchdog(cls), cfg, tts_model=model, skip_respell=skip, **kw)   # VOICE-LOCK: Flash
    pol = getattr(svc, "leadbot_voice", None)                                                 # failing ends the call
    if isinstance(pol, VoicePolicy):
        pol.voice, pol.fallback = _name((vid, model)).split(" on ")[0], why
    return svc


def dialogue_tts(cfg: dict, key: str, vid: str, model: str, vs: dict, flash_cls, why=None, dcls=None, switcher=None):
    """V4-TTD: the call's voice when the resolver picked a v3 / v4 model - Pipecat's ElevenLabsDialogueTTSService
    (with dialogue_watchdog) in front of the same voice on Flash, inside a failover ServiceSwitcher. Anything
    missing in this Pipecat -> the Flash voice alone, so a call is never silent."""
    def flash():
        S = getattr(flash_cls, "Settings", None)
        kw = ({"api_key": key, "sample_rate": AUDIO_RATE,
               "settings": S(**_only_known(S, {"voice": vid, "model": ELEVEN_DEFAULT_MODEL, **vs}))}
              if S is not None else {"api_key": key, "sample_rate": AUDIO_RATE, "voice_id": vid,
                                     "model": ELEVEN_DEFAULT_MODEL})
        svc = spoken_voice(flash_watchdog(flash_cls), cfg, tts_model=ELEVEN_DEFAULT_MODEL, **kw)   # VOICE-LOCK
        pol = getattr(svc, "leadbot_voice", None)
        if isinstance(pol, VoicePolicy):
            pol.voice = _name((vid, model)).split(" on ")[0]
        return svc
    backup = flash()
    try:
        if dcls is None:
            from pipecat.services.elevenlabs.dialogue.tts import ElevenLabsDialogueTTSService as dcls
        D = dialogue_watchdog(dcls, extra=ttd_extra(cfg))
        S = getattr(D, "Settings", None)
        dkw = {"api_key": key, "sample_rate": AUDIO_RATE}
        if S is not None:
            dkw["settings"] = S(**_only_known(S, {"voice": vid, "model": model, **ttd_voice_settings(vs)}))
        lead = spoken_voice(D, cfg, tts_model=model, **dkw)
        if hasattr(lead, "leadbot_flush_each"):          # SARAH-VOICE lesson 7: one context a reply, each sentence
            lead.leadbot_flush_each = _flow_cfg(cfg)     # flushed at once (limits voice.voice_flow)
    except Exception as e:                               # noqa: BLE001 - no dialogue service here: Flash, same voice
        log.warning("ElevenLabs v4: dialogue voice unavailable (%s) - Flash for this call", type(e).__name__)
        pol = getattr(backup, "leadbot_voice", None)
        if isinstance(pol, VoicePolicy):
            pol.fallback = f"v4 dialogue service unavailable ({type(e).__name__})"
        return backup
    pol = getattr(lead, "leadbot_voice", None)
    if isinstance(pol, VoicePolicy):
        pol.voice, pol.fallback = _name((vid, model)).split(" on ")[0], why
    sw = failover_voice(lead, backup, *(switcher or (None, None)))
    log.info("ElevenLabs voice %s on %s through Text to Dialogue (Flash, same voice, as the backup)", vid, model)
    return sw


def own_test_phone(bridge) -> bool:
    """TESTPHONE-SWITCHES: this call is to Ray's own test phone (session._robot_or_test on a non-robot call) - its
    voice gets the 'robot' lessons too (cfg robot_or_test). Unknown -> False (a firm's call: lessons off)."""
    try:
        return bool(bridge.session._robot_or_test())
    except Exception:                                    # noqa: BLE001
        return False


def voice_metrics(services: dict | None) -> dict:
    """{'tts_model': ...} of the call's built voice (VoicePolicy); {} when unknown."""
    v = getattr((services or {}).get("tts"), "leadbot_voice", None)
    return v.metrics() if isinstance(v, VoicePolicy) else {}


def spoken_voice(cls, cfg: dict, tts_model: str | None = None, skip_respell: tuple = (), **kw):
    """cls(**kw) with the spoken-form text transform (naturalness.speak_text) when limits voice.speak_normalise is
    on; a Pipecat without text_transforms builds the voice without it (the words as written beat no voice). The
    service carries .leadbot_voice (VoicePolicy): the model and whether emotion tags are spoken."""
    from .naturalness import brand_said, lesson_on, settings
    policy = VoicePolicy(tts_model, cfg)
    svc = None
    if settings(cfg).get("speak_normalise", True):
        try:
            svc = cls(**kw, text_transforms=speak_transforms(tts_model, policy.allow, skip_respell,
                                                             count=policy.spoke, brand=brand_said(cfg),
                                                             light=lesson_on(cfg, "light_pauses")))
        except TypeError:
            log.warning("%s takes no text_transforms: words go to the voice as written", getattr(cls, "__name__", "tts"))
    if svc is None:
        if policy.can_tag:                               # no transform to strip tags: the voice gets none at all
            policy.can_tag, policy.allow = False, ()
            policy.tags_off = f"{getattr(cls, '__name__', 'tts')} takes no text_transforms"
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


def vad_stage(cfg: dict, stop_s: float | None = None):
    """Pipecat 1.x: VAD is no longer a transport setting - a VADProcessor right after the transport's input gives the
    speech-to-text its 'caller started / stopped speaking' frames. None on an older Pipecat (VAD on the transport).
    stop_s (SMART-TURN): a shorter pause for the VAD's 'stopped' - Smart Turn then decides if the turn is over."""
    try:
        from pipecat.processors.audio.vad_processor import VADProcessor
    except ImportError:
        return None
    return VADProcessor(vad_analyzer=vad_analyzer(cfg, stop_s))


def vad_analyzer(cfg: dict, stop_s: float | None = None):
    """Silero VAD for the transport: notices the caller within vad_start_s (barge-in) and ends their turn after
    vad_stop_s of silence (a quicker reply), or after stop_s when Smart Turn judges the end of the turn."""
    from pipecat.audio.vad.silero import SileroVADAnalyzer
    from pipecat.audio.vad.vad_analyzer import VADParams

    from .naturalness import pipeline_settings
    ps = pipeline_settings(cfg)
    gate = vad_gate(cfg)
    stop = ps["vad_stop_s"] if stop_s is None else float(stop_s)
    return SileroVADAnalyzer(params=VADParams(start_secs=ps["vad_start_s"], stop_secs=stop,
                                              confidence=gate["confidence"], min_volume=gate["min_volume"]))


# ---------------------------------------------------------------- SMART-TURN 17 Dec: when has the caller finished?
# The plain VAD waits 0.7 s of silence before it says the caller stopped (0.35 s cut people off mid-sentence) - the
# biggest fixed part of Sarah's reply gap. Pipecat 1.18 bundles Smart Turn v3 (smart-turn-v3.2-cpu.onnx, ~8.7 MB, in
# the pipecat-ai wheel; onnxruntime / numpy / pipecat-resampler are core pipecat deps - nothing to download or
# rebuild): from the last 8 s of the caller's audio it says whether the turn sounds finished. With it the VAD reports a
# pause after smart_vad_stop_s (0.25 s); TurnGate (between the VAD and speech-to-text) asks Smart Turn: complete ->
# the 'stopped' goes on at once (speech-to-text transcribes, Sarah answers); incomplete -> it is held back and the
# turn carries on if they speak again (one transcript for the whole turn), or ends at turn_cap_s of silence at most.
# Not loaded / any error -> the plain VAD 0.7 s, as before.
SMART_TURN: dict = {"session": None, "ok": None, "why": None, "predict_ms": None}
SMART_TURN_THREADS = 2
SMART_TURN_TIMEOUT_S = 0.4                               # a prediction slower than this: the turn ends (never stuck)
# TIMING4 17 Dec (LATENCY's mid-sentence-pause clips: Smart Turn said 'finished' after 290-650 ms, 5 runs in 10): a
# 'finished' it is unsure of (probability under SURE_P) waits SOFT_WAIT_S more for the caller to carry on - unless
# the words so far are a whole short answer ('Yes.'), a question, or (no words: whisper) a short reply to her question
# (LATENCY's fast paths, unchanged); words that leave the thought open ('and', 'to be honest,', 'because') wait up to
# the turn cap like an unfinished sentence.
SURE_P = 0.8
SOFT_WAIT_S = 0.35
# SARAH-INTERRUPT lesson 8: a thinking pause after open words ('Well, I was...', 'Um...', 'as-') is waited out this
# long (from their last sound) before she answers; other turns keep turn_cap_s (1.5 s). Real calls: pauses between
# turns are p75 1.3-1.9 s, p90 1.7-2.3 s (11,285 home-service and 4,004 outbound calls) - at 2.5 s, a pause after an
# open word that long is longer than ~90% of ordinary gaps: they have stopped, not paused.
OPEN_CAP_S = 2.5
GREET_VOICE_S = 2.0                                      # SARAH-TIMING: a greeting this short ends on greet_pause_s
_DANGLING = re.compile(r"(?i)(?:[,\-\u2026]|\.\.\.)\s*$|\b(?:and|but|or|so|because|cos|if|the|a|an|my|our|your|their|"
                       r"um+|uh+|er+|erm|like|with|also|just|basically|honestly|to be honest|you know|i mean)\W*$")


def leaves_open(words: str | None) -> bool:
    """TIMING4: the caller's words so far stop where a thought carries on ('... and', '... to be honest,')."""
    return bool(words and _DANGLING.search(" ".join(str(words).split())))


def smart_turn_session(cfg: dict | None = None):
    """The shared ONNX session of Smart Turn v3 (loaded once per process, then reused by every call), or None (the
    plain VAD is used). Records why not in SMART_TURN['why']; times one prediction on 2 s of silence."""
    import threading
    lock = SMART_TURN.setdefault("_lock", threading.Lock())
    with lock:
        if SMART_TURN["ok"] is not None:
            return SMART_TURN["session"]
        try:
            from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
            t = time.monotonic()
            a = LocalSmartTurnAnalyzerV3(cpu_count=SMART_TURN_THREADS)
            load_ms = round((time.monotonic() - t) * 1000)
            a.set_sample_rate(AUDIO_RATE)
            try:
                import numpy as np
                t = time.monotonic()
                a._predict_endpoint(np.zeros(2 * AUDIO_RATE, dtype="float32"))
                SMART_TURN["predict_ms"] = round((time.monotonic() - t) * 1000)
            except Exception as e:                       # noqa: BLE001 - timing only
                log.info("turn detection: smart-turn test prediction skipped (%s)", type(e).__name__)
            SMART_TURN.update({"session": a._session, "ok": True, "why": None})
            log.info("turn detection: smart-turn v3 loaded in %d ms (one prediction %s ms, %d threads)", load_ms,
                     SMART_TURN["predict_ms"] if SMART_TURN["predict_ms"] is not None else "n/a", SMART_TURN_THREADS)
        except Exception as e:                           # noqa: BLE001 - the plain VAD is used
            SMART_TURN.update({"session": None, "ok": False, "why": f"{type(e).__name__}: {str(e)[:120]}"})
            log.warning("turn detection: smart-turn unavailable (%s) - the plain VAD pause is used", SMART_TURN["why"])
        return SMART_TURN["session"]


def make_turn_analyzer(cfg: dict | None):
    """A Smart Turn v3 analyzer for one call (its own audio buffer, the shared ONNX session), or None: limits
    voice.turn_detector is 'vad', or the model could not be loaded."""
    from .naturalness import turn_settings
    ts = turn_settings(cfg)
    if ts["detector"] != "smart":
        return None
    sess = smart_turn_session(cfg)
    if sess is None:
        return None
    try:
        from pipecat.audio.turn.smart_turn.base_smart_turn import BaseSmartTurn, SmartTurnParams
        from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
        # the analyzer's own silence timeout counts from the VAD's 'stopped' (the pause already heard): the turn
        # ends at turn_cap_s of silence at most, even if the model keeps saying 'not finished'
        params = SmartTurnParams(stop_secs=max(0.3, ts["cap_s"] - ts["vad_stop_s"]))
        try:                                             # the shared session - no model load per call
            a = LocalSmartTurnAnalyzerV3.__new__(LocalSmartTurnAnalyzerV3)
            BaseSmartTurn.__init__(a, sample_rate=AUDIO_RATE, params=params)
            a._log_data, a._resampler, a._session = False, None, sess
        except Exception:                                # noqa: BLE001 - a newer Pipecat: load it the normal way
            a = LocalSmartTurnAnalyzerV3(sample_rate=AUDIO_RATE, params=params, cpu_count=SMART_TURN_THREADS)
        a.set_sample_rate(AUDIO_RATE)
        return a
    except Exception as e:                               # noqa: BLE001
        log.warning("turn detection: smart-turn analyzer %s - the plain VAD pause is used", type(e).__name__)
        return None


def _complete(state) -> bool:
    return str(getattr(state, "name", state)).upper() == "COMPLETE"


def bye_turn_on(cfg: dict | None) -> bool:
    """BYE-TURN: limits voice.bye_turn (default on): a goodbye / opt-out ends the caller's turn at once."""
    v = (cfg or {}).get("bye_turn", True)
    return not (v is False or str(v).strip().lower() in ("false", "off", "0", "no"))


EARLY_MAX_S = 8.0                                        # BYE-TURN: a held turn's audio transcribed early, at most
REUSE_WAIT_S = 2.5                                       # ... the transcription waits this long for them at most


def farewell(text) -> bool:
    from .naturalness import farewell as _f
    return _f(text)


class TurnGate:
    """SMART-TURN: between the VAD and speech-to-text. Feeds Smart Turn the caller's audio; decides whether the VAD's
    'stopped' (after a short pause) is the end of the turn or a mid-sentence pause. on_started / on_stopped / on_audio
    return True when the frame should go on downstream (False: swallowed - the turn carries on)."""

    def __init__(self, analyzer, vad_stop_s: float, cap_s: float, clock=time.monotonic, on_end=None, quick=None,
                 quick_s: float = 0.0):
        self.analyzer = analyzer
        self.vad_stop_s = float(vad_stop_s)
        self.cap_s = float(cap_s)
        # LATENCY 17 Dec: quick() -> the speech-to-text's words so far this turn; a whole short answer ('Yes.', 'Not
        # really.') ends the turn after quick_s of silence even when Smart Turn says 'not finished' (0 = off)
        self.quick, self.quick_s = quick, float(quick_s or 0.0)
        self.quick_ends = 0
        # ... and without the words (whisper: no partials), a short voiced segment right after her question ('Yes.')
        # ends the turn after nowords_s of silence: asked() -> she ended on a question; short_voice_s of voice at most
        self.asked, self.nowords_s, self.short_voice_s = None, 0.0, 0.0
        self.voiced_s = 0.0
        # SARAH-TIMING 17 Dec (robot calls #185-#220 after release 2204: hello_first opened 1.6-3.8 s after 'Hello?' /
        # 'Hello there!', eot = the 1.5 s cap): before the opening, the callee's greeting is no sentence to judge -
        # greeting() -> the opening has not been said yet; a greeting of at most greet_voice_s of voice is over after
        # greet_s of silence, whatever Smart Turn says (words that leave it open - 'Hello, Oakfield and' - still wait)
        self.greeting, self.greet_s, self.greet_voice_s = None, 0.0, GREET_VOICE_S
        self.greet_ends = 0
        # SARAH-INTERRUPT 18 Dec, lesson 8 (Teacher's #13; Ray #22 T20 'Well, I was...', T24 'Okay Well, as-' - he
        # then had to say it again: 'I said, "What else do you do?"' - and T30 'Um...', which fired the close; #20
        # 'I said, um-', 'Okay. What has...'): words that leave the thought open wait out a thinking pause up to
        # open_cap_s instead of turn_cap_s (0 = off; the pipeline sets OPEN_CAP_S from limits voice.wait_out_open_words)
        self.open_cap_s = 0.0
        self.open_waits = 0                              # turns whose open words waited past turn_cap_s
        self.clock = clock
        self.on_end = on_end                             # (speech_end_at, held: bool) -> None, when a turn ends
        self.speaking = False                            # the VAD hears the caller now
        self.holding = False                             # a 'stopped' held back: the turn may carry on
        self.hold_at = None                              # when the held 'stopped' came
        self.speech_end = None                           # when the caller last made a sound (VAD stop - pause)
        self.holds = 0                                   # mid-turn pauses Smart Turn said were not the end
        self.timeouts = 0                                # turns ended by turn_cap_s or a slow / failed prediction
        self.soft = False                                # TIMING4: holding an unsure 'finished' (SOFT_WAIT_S)
        self.soft_holds = 0                              # ... how often (and how often they then carried on:)
        self.soft_saves = 0
        self.probs: list = []                            # Smart Turn's 'finished' probability per pause
        # BYE-TURN 17 Dec (CALL-TEST bench: ~3 s from 'not interested. Bye.' to her goodbye on whisper, Smart Turn's
        # hold first): words that end the call (naturalness.farewell) end the turn at once - Scribe's partial words, or
        # on whisper (no partials) early(pcm) -> words: the held turn's audio transcribed while it is held; the turn's
        # transcription then reuses those words (reuse_words) instead of running whisper again
        self.bye_on = True
        self.bye_ends = 0                                # turns their goodbye / opt-out ended at once
        self.early = None                                # callable(pcm: bytes) -> str (blocking: run in a thread)
        self.on_words = None                             # callable(words) when early words arrive (BRAIN3 checks)
        self.early_words: str | None = None
        self.early_runs = 0
        self._token = 0                                  # a new start invalidates early words still on their way
        self._buf = bytearray()                          # this turn's audio (with a short pre-roll), for early()
        self._pre = bytearray()
        self._early_task = None                          # the held turn's early transcription (this token's)

    def on_started(self, start_secs: float = 0.0) -> bool:
        try:
            self.analyzer.update_vad_start_secs(float(start_secs or 0.0))
        except Exception:                                # noqa: BLE001
            pass
        self.speaking = True
        self._token += 1                                 # BYE-TURN: early words of before this start are stale
        self.early_words, self._early_task = None, None
        if self.holding:                                 # they carried on after a pause: the same turn
            if self.soft:
                self.soft_saves += 1                     # TIMING4: an unsure 'finished' that wasn't
            self.holding, self.soft = False, False
            self.hold_at = None
            self.voiced_s += float(start_secs or 0.0)
            return False
        self.voiced_s = float(start_secs or 0.0)         # LATENCY: a fresh turn's voice so far
        self._buf = bytearray(self._pre)                 # BYE-TURN: the turn's audio from just before the VAD's start
        return True

    def on_audio(self, audio: bytes) -> bool:
        """True: release the held 'stopped' now (the silence reached turn_cap_s)."""
        if self.speaking:
            self.voiced_s += len(audio or b"") / 32000.0  # 16 kHz 16-bit mono
        if audio:                                        # BYE-TURN: the turn's audio for early(); 0.5 s pre-roll
            if self.speaking or self.holding:
                self._buf += audio
                if len(self._buf) > EARLY_MAX_S * 32000:  # the last EARLY_MAX_S (where a goodbye is)
                    del self._buf[: len(self._buf) - int(EARLY_MAX_S * 32000)]
            self._pre += audio
            if len(self._pre) > 16000:
                del self._pre[: len(self._pre) - 16000]
        try:
            state = self.analyzer.append_audio(audio, self.speaking)
        except Exception:                                # noqa: BLE001 - never stuck on a held turn
            state = None
        if not self.holding:
            return False
        if self.bye_on and farewell(self._words()):      # BYE-TURN: their goodbye / opt-out - the turn is over now
            self._clear_analyzer()
            self.bye_ends += 1
            return self._release(held=True)
        if self.soft and self.hold_at is not None and self.clock() - self.hold_at >= SOFT_WAIT_S and \
                not self._open_words():                  # TIMING4: an unsure 'finished', nobody carried on: over
            self._clear_analyzer()
            return self._release(held=True)
        if _complete(state):                             # the analyzer's own silence timeout (it has cleared)
            self.timeouts += 1
            return self._release(held=True)
        if self._greeting_over():                        # SARAH-TIMING: their 'Hello?' - the opening is due now
            self._clear_analyzer()
            self.greet_ends += 1
            return self._release(held=True)
        cap = self.cap_s
        if self.open_cap_s > cap and self._open_words():  # SARAH-INTERRUPT lesson 8: 'Well, I was...' / 'Um...'
            cap = self.open_cap_s
        if self.hold_at is not None and self.clock() - self.hold_at >= cap - self.vad_stop_s:
            try:
                self.analyzer.clear()
            except Exception:                            # noqa: BLE001
                pass
            self.timeouts += 1
            if cap > self.cap_s:
                self.open_waits += 1
            return self._release(held=True)
        if self.quick is not None and self.quick_s > 0 and self.hold_at is not None and \
                self.clock() - self.hold_at >= self.quick_s - self.vad_stop_s:
            from .naturalness import short_answer
            try:
                words = self.quick()
            except Exception:                            # noqa: BLE001
                words = None
            if short_answer(words):                      # LATENCY: 'Yes.' is a whole turn
                try:
                    self.analyzer.clear()
                except Exception:                        # noqa: BLE001
                    pass
                self.quick_ends += 1
                return self._release(held=True)
        if self.nowords_s > 0 and self.hold_at is not None and self.voiced_s <= self.short_voice_s and \
                self.clock() - self.hold_at >= self.nowords_s - self.vad_stop_s:
            try:
                words = self.quick() if self.quick is not None else None
                asked = bool(self.asked()) if self.asked is not None else False
            except Exception:                            # noqa: BLE001
                words, asked = "x", False
            if not words and asked:                      # no words to go by: a short answer to her question
                try:
                    self.analyzer.clear()
                except Exception:                        # noqa: BLE001
                    pass
                self.quick_ends += 1
                return self._release(held=True)
        return False

    async def on_stopped(self) -> bool:
        """The VAD heard a pause: True = the turn is over (pass the 'stopped' on), False = held back."""
        import asyncio
        self.speaking = False
        now = self.clock()
        self.speech_end = now - self.vad_stop_s
        if self.bye_on and farewell(self._words()):      # BYE-TURN: their goodbye / opt-out - no hold, no prediction
            self._clear_analyzer()
            self.bye_ends += 1
            return self._release(held=False)
        try:
            state, result = await asyncio.wait_for(self._analyze(), SMART_TURN_TIMEOUT_S)
        except Exception:                                # noqa: BLE001 - slow or failed: end the turn, never hang
            self._clear_analyzer()
            self.timeouts += 1
            return self._release(held=False)
        prob = getattr(result, "probability", None)
        if prob is not None and len(self.probs) < 40:
            self.probs.append(round(float(prob), 2))
        if _complete(state):
            if self._sure(prob):
                self._clear_analyzer()
                return self._release(held=False)
            self.soft = True                             # TIMING4: unsure - a moment more for them to carry on
            self.soft_holds += 1
        self.holding = True
        self.hold_at = now
        self.holds += 1
        self._spawn_early()
        return False

    def _spawn_early(self) -> None:
        """BYE-TURN (whisper: no partial words): transcribe the held turn's audio now, in a thread. If they said
        goodbye the turn ends as soon as the words are known (on_audio); either way the turn's transcription uses
        these words (reuse_words) - whisper runs once a turn, from the moment the pause began, not after the hold."""
        if not self.bye_on or self.early is None or self.quick_words() or len(self._buf) < 3200:
            return
        import asyncio
        token, pcm = self._token, bytes(self._buf)
        self.early_runs += 1

        async def run():
            try:
                words = await asyncio.get_running_loop().run_in_executor(None, self.early, pcm)
            except Exception as e:                       # noqa: BLE001 - the turn is transcribed as before
                log.debug("turn gate: early words %s", type(e).__name__)
                return None
            words = " ".join(str(words or "").split()) or None
            if token == self._token:                     # the same turn (nobody spoke since)
                self.early_words = words
                if words and callable(self.on_words):
                    try:
                        self.on_words(words)
                    except Exception:                    # noqa: BLE001
                        pass
            return words
        try:
            self._early_task = (token, asyncio.get_running_loop().create_task(run()))
        except RuntimeError:                             # no loop (tests): nothing early
            self._early_task = None

    def quick_words(self):
        try:
            return self.quick() if self.quick is not None else None
        except Exception:                                # noqa: BLE001
            return None

    async def reuse_words(self) -> str | None:
        """BYE-TURN: this turn's words from early() - waited for if still on their way (up to REUSE_WAIT_S) - once;
        None when there are none for this turn (it carried on, or no early run): transcribe as usual."""
        import asyncio
        t, self._early_task = self._early_task, None
        if t is None or t[0] != self._token:
            return None
        try:
            return await asyncio.wait_for(asyncio.shield(t[1]), REUSE_WAIT_S)
        except Exception:                                # noqa: BLE001 - too slow / failed: transcribe as usual
            return None

    async def _analyze(self):
        """Smart Turn's prediction on the turn so far, without clearing its audio when it says 'finished' (TIMING4:
        an unsure 'finished' may be followed by the rest of the sentence - it is then judged as a whole)."""
        import asyncio
        a = self.analyzer
        proc, buf = getattr(a, "_process_speech_segment", None), getattr(a, "_audio_buffer", None)
        ex = getattr(a, "_model_executor", None)
        if callable(proc) and buf is not None and ex is not None:
            return await asyncio.get_running_loop().run_in_executor(ex, proc, buf)
        return await a.analyze_end_of_turn()             # (another Pipecat: it clears its audio itself)

    def _clear_analyzer(self) -> None:
        try:
            self.analyzer.clear()
        except Exception:                                # noqa: BLE001
            pass

    def _words(self):
        return self.quick_words() or self.early_words   # BYE-TURN: whisper's early words when there are no partials

    def _open_words(self) -> bool:
        return leaves_open(self._words())

    def _greeting_over(self) -> bool:
        """SARAH-TIMING: a held greeting before the opening ('Hello?', 'Hello there!', 'Hello, Oakfield.') is over:
        at most greet_voice_s of voice, greet_s of silence since their last sound, no words that leave it open."""
        if self.greet_s <= 0 or self.greeting is None or self.hold_at is None or self.voiced_s > self.greet_voice_s:
            return False
        if self.clock() - self.hold_at < self.greet_s - self.vad_stop_s:
            return False
        try:
            if not self.greeting():
                return False
        except Exception:                                # noqa: BLE001 - the usual rules decide
            return False
        return not self._open_words()

    def _sure(self, prob) -> bool:
        """TIMING4: Smart Turn's 'finished' stands at once: it is sure, or the words are a whole short answer / a
        question, or (no words: whisper) a short reply to her question - LATENCY's fast paths."""
        from .naturalness import short_answer
        words = self._words()
        if words and " ".join(str(words).split()).endswith("?"):
            return True                                  # a question to her: answer it
        if prob is None or float(prob) >= SURE_P:
            return not leaves_open(words)
        if words:
            w = " ".join(str(words).split())
            return (short_answer(w) or w.endswith("?")) and not leaves_open(w)
        try:
            asked = bool(self.asked()) if self.asked is not None else False
        except Exception:                                # noqa: BLE001
            asked = False
        return asked and self.short_voice_s > 0 and self.voiced_s <= self.short_voice_s

    def _release(self, held: bool) -> bool:
        self.holding, self.soft = False, False
        self.hold_at = None
        if self.on_end is not None:
            try:
                self.on_end(self.speech_end, held)
            except Exception:                            # noqa: BLE001
                pass
        return True


def vad_gate(cfg: dict | None) -> dict:
    """HUMAN-A 17 Dec: Pipecat's VAD also gates on loudness (min_volume 0.6, about -50 LUFS on its 0-1 scale): a quiet
    phone line can stay under it, so the caller is never 'heard' (call 5: 0 turns). limits voice.vad_min_volume
    (default 0.5) / voice.vad_confidence (default 0.6); Silero's speech confidence does the real gating.
    PHANTOM 17 Dec: the scale is -110..-10 LUFS, so 0.3 was -80 LUFS - under BS.1770's own -70 LUFS gate, i.e. no floor
    at all: line hiss and Sarah's faint echo could start a 'turn'. 0.5 = -60 LUFS: well over the idle line (call 9: p50
    -72 dBFS) and ~24 dB under Ray's voice (p95 -35.7 dBFS)."""
    c = cfg or {}

    def num(key, default, lo, hi):
        try:
            v = float(c.get(key, default))
        except (TypeError, ValueError):
            v = default
        return min(max(v, lo), hi)
    return {"min_volume": num("vad_min_volume", 0.5, 0.0, 0.9), "confidence": num("vad_confidence", 0.6, 0.3, 0.95)}


def dbfs(pcm: bytes) -> float:
    """16-bit PCM -> RMS level in dBFS (-96 for silence)."""
    import math
    try:
        import numpy as np
        a = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16).astype(np.float64)
        ms = float((a * a).mean()) if a.size else 0.0
    except ImportError:
        from array import array
        a = array("h")
        a.frombytes(pcm[: len(pcm) // 2 * 2])
        ms = sum(x * x for x in a) / len(a) if len(a) else 0.0
    return max(-96.0, 20 * math.log10(math.sqrt(ms) / 32768.0)) if ms > 0 else -96.0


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
    try:                                                 # LOOPBACK: the robot test caller (constfix-robot)
        from . import loopback
        app.router.routes.append(loopback.robot_route(lambda: _AGENT_CTX))
    except Exception as e:                               # noqa: BLE001 - Sarah's own route never depends on it
        log.warning("robot test caller route not added: %s", type(e).__name__)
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
    lines = (["versions: " + ", ".join(_pkg_versions())] + _transport_report() + _import_checks() + _offload_report()
             + _hearing_report())
    for ln in lines:
        log.info("selftest | %s", ln)
    return lines


def _hearing_report(cfg: dict | None = None) -> list[str]:
    """HUMAN-A 17 Dec: how Sarah hears - the VAD model (Pipecat ships Silero's ONNX file itself, so the separate
    'silero-vad' pip package showing MISSING is expected), the endpointing pause, and whether the whisper model is
    already on disk (no Hugging Face download at start)."""
    from .naturalness import pipeline_settings
    try:
        ps = pipeline_settings(cfg or {})
    except Exception:                                    # noqa: BLE001
        ps = pipeline_settings(None)
    out = []
    try:
        import importlib.resources as ir
        ok = ir.files("pipecat.audio.vad.data").joinpath("silero_vad.onnx").is_file()
        out.append("hearing: VAD silero (pipecat built-in model) " + ("ok" if ok else "MISSING model file")
                   + "; the 'silero-vad' pip package is not needed")
    except Exception as e:                               # noqa: BLE001
        out.append(f"hearing: VAD model check failed ({type(e).__name__})")
    gate = vad_gate(cfg)
    out.append(f"hearing: VAD speech confidence >= {gate['confidence']}, loudness >= {gate['min_volume']} "
               f"(= {-110 + 100 * gate['min_volume']:.0f} LUFS; Pipecat's 0.6 could miss a quiet phone line)")
    try:                                                 # PHANTOM: the echo guard and the speech floor
        from . import hearing
        e = hearing.echo_settings(cfg)
        out.append(f"hearing: echo guard {'on' if e['echo_gate'] else 'off'} - while Sarah is audible the caller counts "
                   f"only {e['barge_margin_db']:g} dB over her echo (>= {e['barge_floor_dbfs']:g} dBFS) for "
                   f"{e['barge_in_s']:g} s; a segment under {e['min_speech_s']:g} s at {e['min_speech_dbfs']:g} dBFS "
                   "is not a turn")
    except Exception as ex:                              # noqa: BLE001
        out.append(f"hearing: echo guard settings unreadable ({type(ex).__name__})")
    out.append(f"hearing: caller noticed after {ps['vad_start_s']:.2f} s of speech, turn ends after "
               f"{ps['vad_stop_s']:.2f} s of silence; whisper {ps['stt_model']} beam 1, shared by every call, "
               f"segments kept below no-speech {NO_SPEECH_MAX}")
    name = str(ps["stt_model"])
    out.append(f"hearing: whisper {name} " + ("cached on disk (loaded offline at start)" if whisper_cached(name) else
                                              "NOT cached - downloaded once at start, not per call"))
    return out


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
    global _AGENT_CTX
    _AGENT_CTX = ctx                                     # VOICE-LOCK: clips + benchmark read Sarah's locked voice
    c = voice_cfg(ctx)
    prewarm_voice(c, ctx)                                # HUMAN-B: Grace checked / added before the first call
    try:                                                 # CREDITS: the plan's usage read at start (background)
        import os

        from . import credits as K
        from .naturalness import tts_choice as _tc
        _ch = _tc(c)
        if _ch["provider"] == "elevenlabs":
            K.refresh_in_background(ctx, os.environ.get(_ch["key_env"] or "", ""))
    except Exception as e:                               # noqa: BLE001
        log.warning("ElevenLabs usage at start: %s", type(e).__name__)
    _tpath, Transport = resolve_transport(str(c.get("agent_transport") or "").strip() or None)

    Worker, Runner, Params = pipeline_runtime()
    warm_models(c)                                       # HUMAN-A: once, before the first call (not per call)
    from . import hearing
    hearing.ensure_checked(c)                            # DEEPGRAM-STT: Scribe / Deepgram checks; never delays start-up

    async def on_call(transport, params: dict):
        from pipecat.frames.frames import EndFrame, TTSSpeakFrame
        loop = asyncio.get_running_loop()
        from . import loopback                           # LOOPBACK: a robot test call runs on the robot database
        robot = loopback.is_robot_token(params.get("token"))  # (same limits / voice / model; never a lead or attempt)
        cctx = await asyncio.to_thread(loopback.call_ctx, ctx, params.get("token")) if robot else ctx
        if robot and cctx is ctx:                        # a robot token never lands on a real call's row
            log.warning("robot test call without the robot database: hung up")
            return
        try:                                             # VOICE-B: database reads off the loop
            bridge = await asyncio.to_thread(TurnBridge, cctx, params.get("token"), params.get("amd"),
                                             amd_why=params.get("amd_why"),
                                             **({"llm": loopback.sarah_llm(ctx, loopback._rid(cctx.db, params.get(
                                                 "token")))} if robot else {}))
        except LookupError:
            log.warning("audio arrived with no call being dialled: hung up")
            return
        if robot and not await asyncio.to_thread(loopback.robot_on_line, cctx, params.get("token")):
            log.warning("robot test call: the robot never answered the other end - Sarah stays silent, hung up")
            await asyncio.to_thread(bridge.session._end, "no_conversation")
            bridge.close_lane()
            return

        def on_lane(fn, *a):                             # the call's own thread, in order
            return loop.run_in_executor(bridge.lane, fn, *a)
        bridge.defer = lambda fn: on_lane(fn)            # a barge-in's transcript note, queued (not awaited)
        on_lane(bridge.session.add_metrics, {"amd": params.get("amd"), "amd_why": params.get("amd_why"),   # VOICE-A
                                             "voicemail_left": bridge.voicemail_left or None})
        _WHISPER_STATS.update({"segments": 0, "kept": 0, "dropped_no_speech": 0})   # one call at a time
        from . import hearing
        hearing.ensure_checked(c)                        # DEEPGRAM-STT: a failed check is retried (10 min), never waited on
        if robot:                                        # LOOPBACK: a robot test call - local whisper hearing; her
            rc = loopback.call_cfg(c, cctx, params.get("token"))   # local Piper test voice (or Grace on Flash for a
            services = await build_services(rc, ctx, tts_factory=loopback.tts_factory(rc, cctx, params.get("token"),
                                                                                       ctx))   # sound check)
        elif own_test_phone(bridge):                     # TESTPHONE-SWITCHES: Ray's own test phone hears the
            services = await build_services({**c, "robot_or_test": True}, ctx)   # voice's 'robot' lessons (never a firm)
        else:
            services = await build_services(c, ctx)      # model loading off the loop
        bridge.hearing = getattr(services.get("stt"), "leadbot_hearing", None)
        if bridge.hearing is None and hearing.whisper_doubt_on(c, robot) and services.get("stt") is not None:
            bridge.whisper_heard = hearing.WhisperHeard()                     # SARAH-HEARING 4/: whisper's doubt
            m = getattr(services["stt"], "_model", None)
            if m is not None and hasattr(m, "_heard"):
                m._heard = bridge.whisper_heard.heard
        bridge.stt_choice = _STT_ACTIVE.get("choice")
        terms = getattr(bridge, "vocab", None)           # HEARING-VOCAB: + the firm being called (before it connects);
        hearing.use_terms(services.get("stt"), terms,    # HEARING-10: robot calls on Scribe too (loopback scribe_share)
                          hearing.whisper_prompt(STT_PROMPT, terms or ()) if hearing.vocab_on(c) else STT_PROMPT)
        hearing.use_kind(services.get("stt"), lambda: hearing.turn_kind(next(       # HEARING-10: what Sarah asked
            (str(t.get("text") or "") for t in reversed(list(bridge.session.transcript)) if t.get("who") == "ai"), "")))
        task = Worker(build_pipeline(transport, bridge, c, services), params=task_params(c, Params))
        from .naturalness import tts_choice

        async def voice_dead(why: str) -> None:          # VOICE-LOCK: v4 and Flash both failed in her one voice -
            log.warning("call ended: Sarah's voice failed mid-call (%s) - never another voice", why)   # end the call
            on_lane(bridge.session.add_metrics, {"voice_failed_midcall": 1, "voice_failed_why": str(why)[:160]})
            on_lane(lambda: ctx.db.log_event("voice_failed_midcall", None, "voice", {"why": str(why)[:160]}))
            await task.queue_frames([EndFrame()])
        on_voice_dead(services.get("tts"), voice_dead)
        bridge.voice_used = voice_metrics(services)     # VOICE-KEY: the voice + model that really speak, and why
        on_lane(bridge.session.add_metrics, {"tts": tts_choice(c)["provider"],     # which voice (never the key)
                                             **bridge.voice_used})               # HUMAN-B: model, tags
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
            while not bridge.open_due():                 # OPENING-FIX: let them say 'Hello?' first (<= 1.5 s)
                await asyncio.sleep(0.05)
            bridge.mark_opened()
            first, end = await on_lane(bridge.first_words)           # writes the transcript: off the loop
            await task.queue_frames(([TTSSpeakFrame(first)] if first else []) + ([EndFrame()] if end else []))
        open_task = asyncio.create_task(opening())

        async def ticker():                              # 5-minute cap; 'Goodbye.' after 15 s of silence post-close;
            n = 0                                        # 'Mm.' while the caller talks a while (every 0.5 s)
            while not bridge.session.done:
                await asyncio.sleep(0.5)
                if getattr(bridge, "voice_lost", None):  # CREDITS: never another voice - a short wait, hang up
                    await asyncio.sleep(VOICE_LOST_HANGUP_S)
                    on_lane(bridge.session.add_metrics, {"ended_voice_unavailable": str(bridge.voice_lost)[:120]})
                    await task.queue_frames([EndFrame()])
                    break
                if bridge.reopen is not None:            # TIMING5: the cut opening, again, once their voice ended
                    text = await on_lane(bridge.reopen_due)
                    if text:
                        await task.queue_frames([TTSSpeakFrame(text)])
                        continue
                if bridge.stall is not None:             # LEAD #26: cut by a sound no words came of - her line goes on
                    text = await on_lane(bridge.stall_resume_due)
                    if text:
                        await task.queue_frames([TTSSpeakFrame(text)])
                        continue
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
            heard = call_hearing(bridge)                 # HUMAN-A: was the caller heard at all?
            try:                                         # CREDITS: the whole call's characters / credits, the voice
                heard.update(voice_metrics(services))    # it ended on (opening and goodbye lines included)
            except Exception:                            # noqa: BLE001
                log.debug("voice metrics at the end: not read")
            lvl = services.get("level")                  # PHONE-AUDIO: Sarah's raw level + the gain used
            if lvl is not None:
                heard.update(lvl.metrics())
                from .phoneaudio import remember as _remember_level
                on_lane(_remember_level, ctx, *services.get("level_key", ("voice", "model")), lvl)
            log.info("call ended: caller line level p50 %s / p95 %s dBFS; VAD starts %d", heard.get("caller_dbfs_p50"),
                     heard.get("caller_dbfs_p95"), heard["speech_segments"])
            log.info("call ended: heard %d speech segments, %d transcribed, %d dropped as no speech; first word %s ms "
                     "after MEDIA_START; caller stopped -> first audio median %s ms (%d acknowledgements, %d holding "
                     "lines), -> answer audio median %s ms (speech-to-text %s ms, model %s ms, voice %s ms; %s)",
                     heard["speech_segments"], heard["transcripts"],
                     heard["stt_dropped_no_speech"], heard.get("first_word_ms", "n/a"),
                     heard.get("gap_first_audio_ms_median", "n/a"), heard.get("acks", 0), heard.get("holds", 0),
                     heard.get("gap_answer_audio_ms_median", "n/a"), heard.get("stt_ms_median", "n/a"),
                     heard.get("llm_first_ms_median", "n/a"), heard.get("tts_first_ms_median", "n/a"),
                     resolve_stt(c.get("stt_model") if isinstance(c, dict) else None))
            on_lane(bridge.session.add_metrics, heard)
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
