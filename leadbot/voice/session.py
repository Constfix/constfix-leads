"""One AI phone conversation, independent of the phone line (B4, 16 Dec). Used by both transports: the SIP agent
(agent.py: Asterisk -> Pipecat speech-to-text -> HERE -> text-to-speech) and the Twilio relay (relay.py:
ConversationRelay text -> HERE -> text). So the rules are the same whatever carries the call:

  - every caller turn is checked for opt-out words FIRST ('we never agreed', 'don't call', 'remove us' ...): the
    assistant ends politely and the number + company go on the do-not-contact list at once (consent.withdraw);
  - the opening: Ray's line for a firm whose whole team was told the caller is an automated assistant (consent
    team_briefed, only from Ray), else 'Hi, it's Sarah, ConstFix's virtual assistant ...' (script.opening);
  - 'am I talking to a real person / a robot?' is answered in code, always the truth (Ray 17 Dec): 'are you an AI /
    a robot?' -> script.AI_DISCLOSURE ('Yes, I am. I'm ConstFix's AI assistant ...'); 'a person / human / real?' ->
    script.AI_TRUTH ('I'm ConstFix's automated calling assistant, not a person ...'); a model reply claiming or
    implying to be a person, giving her a human job title or role (manager, staff, 'I'm one of the team', 'from our
    office', colleagues) or inventing a private life (age, home, family, an office / desk) -> AI_TRUTH;
  - 'is this recorded?' / 'is it written down?' -> RECORDING_NO / NOTES_KEPT, in code (Ray 17 Dec ~10:40 UK);
  - never 'Ray' on a call (Ray 17 Dec 10:35): 'we' for the company, 'one of the team' for a person ringing back;
  - an answerer who plainly doesn't know ConstFix or Sarah ('who?', 'what company?', 'is this a sales call?') hears
    script.UNBRIEFED_LINE next ('I'm ConstFix's automated calling assistant, not a person ...');
  - every assistant reply passes script.check_reply() before it is spoken (no other price, no times / dates, no
    booking, no gas, no fire-door certification ...); a reply that breaks a rule is replaced by 'We'll email you
    about that.' (gas: Ray's gas line);
  - every ending says who we are and how to reach us (PECR reg 24: sales@ + the office address from config) and
    offers opt-out ('if you'd rather we didn't call again, just say'), also on 'not interested'; one more turn
    then hears 'don't call' (-> do-not-call) or anything else (-> goodbye);
  - the contractors' email: a company / role address only (free-mail refused; a named person's address -> one ask
    for a company address, then kept for the email lane's director check at hand-off);
  - at most MAX_TURNS caller turns and 5 minutes (the close by CLOSE_AT_S; tick() hangs up after 15 s of silence
    following the close), then the close; a model error ends the call politely;
  - the transcript is saved after every turn (voice_calls.transcript); nothing is emailed from here - the leadbot
    process hands finished calls to sales@ / Telegram (handoff.py).
The phone number is never put in a prompt, an event or a log line.
"""
from __future__ import annotations

import itertools
import json
import logging
import re
import time
from datetime import datetime, timezone

from . import acks, consent, delivery, gatekeeper, naturalness, script, social, style
from . import answer_bank                                # SARAH-OBJECTIONS 9: the answer bank
from . import mood as moodread
from . import words as wording

MAX_TURNS = 14
# TIMING 17 Dec: a turn over length without a question says only the question that follows (at most this many
# words, looked for in the next TRIM_Q_LOOKAHEAD sentences), so every long turn still ends by handing over
TRIM_Q_MAX_WORDS = 16
TRIM_Q_LOOKAHEAD = 3                                     # BRAIN2: 3 (was 2) - with 20 words a turn the 'one idea'
                                                         # rule starts looking one statement earlier
# STYLE 17 Dec (one idea a turn): once this many words are said, a further statement that would take the turn past
# limits voice.turn_max_words is not said - only the question after it (TIMING's rule above)
STYLE_IDEA_WORDS = 10
# SARAH-PITCH 18 Dec: on a pitch turn (the ask at its end) the statements stop this many words short of the turn's 30
PITCH_ASK_ROOM = 8
# lead 16 Dec: a call lasts at most 5 minutes (Twilio TimeLimit too); the close starts by CLOSE_AT_S so it and the wait
# after it fit inside; after the close, CLOSE_SILENCE_S of silence -> 'Goodbye.' and hang up (tick(), every second)
MAX_CALL_S = 300
CLOSE_AT_S = 255
# LEAD 18 Dec (Ray's #25): an interested caller at the turn cap gets their-email-first, not the goodbye (voice.engaged_wrap)
ENGAGED = re.compile(r"(?i)\b(?:interest(?:ed|ing)|tell me more|talk more|go on|everything|sounds? (?:good|great)|"
                     r"amazing|brilliant|great|love (?:that|it)|really\?|how (?:does|do|would) (?:that|it|we))\b")
ENGAGED_WRAP = ("Happy to, there's a fair bit. Easiest is for the team to send it all over. Which email address "
                "should we use for that?")
CLOSE_SILENCE_S = 15


_LLMS: dict = {}                                         # STT-LATENCY: one client per process (its connection stays warm)
# LATENCY 17 Dec: the system prompt is ~2,200 words, all the same for every call up to here; only what follows (the
# firm's name, the person to ask for) is the call's own. Sent as two cached blocks, a new call reads the shared part
# from the API's cache and writes only its tail (limits voice.llm_cache_split).
CACHE_SPLIT_AT = "Why you called:"
LLM_KEEPALIVE_S = 60.0                                   # the model's HTTPS connection is kept this long between turns


def _fit(sentence: str, room: int) -> str | None:
    """SARAH-STYLE: the sentence cut at a clause boundary so it fits `room` words (counted the scorer's way) - a
    question keeps its last clause, a statement its start (script.shorten, never a fragment) - or None."""
    if room < 3:
        return None
    whole = " ".join(str(sentence or "").split())
    for k in range(min(room, len(whole.split()) - 1), 2, -1):
        cut = script.shorten(whole, k)
        if cut == whole:
            return None                                  # no clause boundary that fits
        if script.spoken_count(cut) <= room and len(cut.split()) >= 3:
            return cut
    return None


log = logging.getLogger(__name__)


def _vlimit(ctx, key: str, default):
    try:
        v = ctx.limits.get("voice", key, default=default)
    except Exception:                                    # noqa: BLE001 - a bare test context
        return default
    return default if v is None or v == "" else v


def _on(v) -> bool:
    return v is True or str(v).strip().lower() in ("1", "true", "on", "yes")


def split_system(system: str, on: bool = True):
    """The system prompt as [shared part, the call's own tail] (one string when off or no split point)."""
    i = system.find(CACHE_SPLIT_AT) if on and isinstance(system, str) else -1
    return [system[:i], system[i:]] if i > 0 else system


MODEL_BACKUP = "claude-haiku-5-5"                         # SARAH-TIMING: limits voice.model_backup
MODEL_EFFORT = "low"                                     # ... voice.model_effort (a model that always thinks)
MODEL_MAX_TOKENS = 1024                                  # ... voice.model_max_tokens (its thinking + the reply)


class VoiceModel:
    """LATENCY 17 Dec: the call's model, a callable (system, user) -> text pieces as before, that also pre-warms the
    API's prompt cache (prewarm) and keeps each answer's timings (stats: time to first words, cache reads)."""

    first_turn_ok = True                                 # LATENCY3: replies may be written in advance

    def __init__(self, llm, split: bool = True, purpose: str = "voice_call", spend_provider: str = "llm",
                 backup=None, effort: str = MODEL_EFFORT, think_max_tokens: int = MODEL_MAX_TOKENS):
        self.llm, self.split, self.purpose = llm, split, purpose
        self.spend_provider = spend_provider              # LOOPBACK-SCALE: robot calls spend as 'llm_robot'
        self.stats: list[dict] = []
        # SARAH-TIMING 18 Dec (robot calls #310 #312 #314 on Opus 5.5: ttft ~2 s and 15 replies 'The team will confirm
        # that for you.' - the model thought before writing and its thinking ate the 160-token reply: 'Cheers, we'd
        # like', 'Right.' + nothing): backup (voice.model_backup, a model that answers at once) takes over for the
        # rest of the call once a reply is cut at max_tokens after thinking, and answers a turn the model left empty
        self.backup = backup
        self.switched: str | None = None
        # a model that always thinks first (llm.ALWAYS_THINKS, Opus 5.5): low effort and room for its thinking and the
        # reply together (voice.model_effort / voice.model_max_tokens); only its text is ever spoken
        self.effort, self.think_max_tokens = effort, int(think_max_tokens)

    def __call__(self, system, user, stats: dict | None = None):
        st = {} if stats is None else stats
        if len(self.stats) < 60:
            self.stats.append(st)
        use_backup = self.switched is not None and self.backup is not None
        if use_backup:
            st["backup"] = 1
        gen = self._stream(self.backup if use_backup else self.llm, system, user, st)
        return gen if use_backup or self.backup is None else self._watch(gen, system, user, st)

    def _stream(self, llm, system, user, st):
        kw = {"spend_provider": self.spend_provider} if self.spend_provider != "llm" else {}
        if getattr(llm, "always_thinks", False) is True:
            kw["effort"] = self.effort
        return llm.stream(split_system(system, self.split), user, max_tokens=self._max_tokens(llm),
                          purpose=self.purpose, cache_system=True, stats=st, **kw)

    def _max_tokens(self, llm) -> int:
        return self.think_max_tokens if getattr(llm, "always_thinks", False) is True else 160

    def _watch(self, gen, system, user, st):
        """The model's answer as it comes; afterwards: cut at max_tokens after thinking -> the backup from the next
        turn on (logged once); nothing written at all -> the backup answers this turn now."""
        got = False
        try:
            for piece in gen:
                got = got or bool(str(piece or "").strip())
                yield piece
        finally:
            if hasattr(gen, "close"):
                gen.close()
        if st.get("stop") == "max_tokens" and (st.get("thinking") or not got) and self.switched is None:
            self.switched = "the model's reply was cut at max_tokens (its thinking took the room)"
            log.warning("voice model %s: replies cut by its thinking - %s answers the rest of this call",
                        getattr(self.llm, "model", "?"), getattr(self.backup, "model", "?"))
        if not got:
            st["backup"] = 1
            out = self._stream(self.backup, system, user, {})
            try:
                yield from out
            finally:
                if hasattr(out, "close"):
                    out.close()

    def prewarm(self, system) -> dict | None:
        fn = getattr(self.llm, "prewarm", None)
        kw = {"spend_provider": self.spend_provider} if self.spend_provider != "llm" else {}
        if getattr(self.llm, "always_thinks", False) is True:
            kw["effort"] = self.effort                   # SARAH-TIMING: warmed as it will be asked
        return fn(split_system(system, self.split), purpose="voice_prewarm", **kw) if fn else None


PREWARMED: dict = {}                                     # call id -> the pre-warm's usage (LATENCY), for its metrics
AHEAD_MAX_AGE_S = 8.0                                    # a model answer started ahead is used within this long


_QWORDS = frozenset("what who whom whose where when why how which is are am was were do does did can could would will "
                    "shall should have has had may might isn't aren't don't doesn't didn't won't can't couldn't "
                    "wouldn't shouldn't haven't hasn't sorry pardon".split())


def guess_final(text: str) -> str:
    """LATENCY live (release 1849: 1 of 7 early answers used): partial words come without their final punctuation,
    and a '?' changes what the model is told (a question means they're happy to talk now). The likely ending is
    added: '?' after a question word first ('what sort of work do you do'), else '.'. Punctuated words are kept."""
    t = " ".join(str(text or "").split())
    if not t or t[-1] in ".?!\u2026":
        return t
    first = t.split()[0].lower().strip(",.")
    return t + ("?" if first in _QWORDS else ".")


def prompt_key(system, prompt: str) -> str:
    """What the model is asked, with case and punctuation ignored: an answer started on the speech-to-text's partial
    words is used only when the final words ask the model the very same thing ('okay' vs 'Okay.' is the same; a
    question mark that changes a note, or a word more, is not)."""
    text = ("".join(system) if isinstance(system, (list, tuple)) else str(system or "")) + "\n" + str(prompt or "")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.lower()).split())


class Ahead:
    """LATENCY 17 Dec: a model answer started before the caller's words were final (the speech-to-text's partial
    words at the end of their turn), written into a queue by its own thread. pieces() hands it over once; cancel()
    (or closing pieces early) stops the model at its next piece - the model's own generator is closed in the thread
    that reads it, so its spend is recorded as usual."""

    def __init__(self, key: str, start, clock=time.monotonic, max_age_s: float | None = None):
        import queue
        import threading
        self.key, self.at, self.clock = key, clock(), clock
        self.max_age_s = AHEAD_MAX_AGE_S if max_age_s is None else float(max_age_s)
        self.q = queue.Queue()
        self.stop = threading.Event()
        self.got = 0
        self.error: BaseException | None = None
        self.thread = threading.Thread(target=self._run, args=(start,), name="model-ahead", daemon=True)
        self.thread.start()

    def _run(self, start) -> None:
        out = None
        try:
            out = start()
            for piece in (iter([out]) if isinstance(out, str) else out):
                if self.stop.is_set():
                    break
                self.got += 1
                self.q.put(("piece", piece))
        except BaseException as e:                       # noqa: BLE001 - handed to whoever reads the answer
            self.error = e
            self.q.put(("error", e))
        finally:
            if hasattr(out, "close"):
                try:
                    out.close()
                except Exception:                        # noqa: BLE001
                    pass
            self.q.put(("end", None))

    def fresh(self) -> bool:
        return self.clock() - self.at <= self.max_age_s and not (self.error is not None and not self.got)

    def cancel(self) -> None:
        self.stop.set()

    def pieces(self, again=None):
        """The answer's pieces as the model writes them. A model error before its first piece: again() (a fresh
        request) instead, when given."""
        given = 0
        try:
            while True:
                kind, v = self.q.get()
                if kind == "piece":
                    given += 1
                    yield v
                elif kind == "error":
                    if given or again is None:
                        raise v
                    out = again()
                    try:
                        yield from (iter([out]) if isinstance(out, str) else out)
                    finally:
                        if hasattr(out, "close"):
                            out.close()
                    return
                else:
                    return
        finally:
            self.stop.set()


# LATENCY3 17 Dec (live, releases 1849-1929: her first model turn after the opening - 'Yeah, go on.' -> the pitch -
# took 1.7-2.1 s, covered by an acknowledgement clip): while the opening plays, her reply to the most likely answers is
# written in the background (one cheap request per kind, kept for this call). It is used only when the caller's words
# are plainly that kind of answer (first_turn_kind, strict) and nothing else was said in between; anything else and
# it is dropped. The reply then goes through every check a model reply goes through (hear_stream), as before.
FIRST_TURN_SAMPLES = {"yes": "Yes, go on.", "about": "Yeah, go on, what's it about?"}
FIRST_TURN_MAX_AGE_S = 60.0
_YES_WORDS = re.compile(r"(?i)^\W*(?:(?:yes|yeah|yep|yup|yes please|go on|go ahead|carry on|sure|of course|"
                        r"absolutely|definitely|fine|that's fine|ok|okay|alright|all right|right|i have|i do|"
                        r"two minutes is fine|i've got two minutes|i've got a minute|go for it|no problem)\W*){1,4}$")
_ABOUT = re.compile(r"(?i)^\W*(?:(?:yes|yeah|yep|sure|ok|okay|go on|right|hi|hello|hiya|alright)\W+){0,3}"
                    r"(?:what(?:'s| is| was) (?:it|this|that|the call) (?:about|regarding|concerning|in regards? to|for)|"
                    r"what (?:do you want|can i do for you|are you after|is it you want|are you calling about)|"
                    r"what(?:'s| is) this|what is it)\W*$")


def first_turn_kind(said: str | None) -> str | None:
    """'yes' (a plain yes / go on, nothing more: not a bare 'okay', no question), 'about' ('what's it about?' with at
    most a yes / hello in front) or None. Strict on purpose: only these get the reply written in advance."""
    t = " ".join(str(said or "").split())
    if not t or len(t.split()) > 8:
        return None
    if _ABOUT.match(t):
        return "about"
    if "?" not in t and _YES_WORDS.match(t) and script.clear_yes(t):
        return "yes"
    return None


def _snapshot(entries) -> tuple:
    return tuple((t.get("who"), t.get("text"), t.get("note")) for t in entries)


def make_llm(ctx, purpose: str = "voice_call", spend_provider: str = "llm", model: str | None = None):
    """A separate client on the cheap model (limits voice.model, default Claude Haiku), same key / AI spend cap. It
    STREAMS (yields text pieces): the first sentence is spoken while the rest is being written (latency target).
    STT-LATENCY 17 Dec: the client is kept for the process (no new TLS connection on a call's first turn) and the
    call's system prompt is cached by the API after the first turn (the opening, written while it rings).
    LATENCY 17 Dec: its connection is kept open voice.llm_keepalive_s between requests (httpx's default closes it
    after 5 s idle - nearly every turn of a call paid a new TLS handshake); the prompt is sent as a shared + a per-call
    cached block (voice.llm_cache_split)."""
    import httpx

    from ..llm import LLM
    base = getattr(ctx, "llm", None)
    model = str(model or ctx.limits.get("voice", "model", default="claude-haiku-5-5") or "claude-haiku-5-5")
    provider = getattr(base, "provider", None) or ctx.settings.llm_provider
    key = getattr(base, "key", None) or ctx.settings.llm_key
    try:
        keep = min(max(float(_vlimit(ctx, "llm_keepalive_s", LLM_KEEPALIVE_S)), 5.0), 300.0)
    except (TypeError, ValueError):
        keep = LLM_KEEPALIVE_S

    def client_for(m):
        k = (provider, m, id(ctx.db), hash(key or ""), keep)
        llm = _LLMS.get(k)
        if llm is None:
            client = httpx.Client(timeout=60.0, limits=httpx.Limits(max_keepalive_connections=4,
                                                                    keepalive_expiry=keep))
            llm = _LLMS[k] = LLM(provider, key, m, db=ctx.db, client=client)
        if base is not None and getattr(base, "cap_fn", None):
            llm.cap_fn = base.cap_fn
        return llm
    # SARAH-TIMING: the model that answers at once when the call's model can't (voice.model_backup, '' = none)
    backup = str(_vlimit(ctx, "model_backup", MODEL_BACKUP) or "").strip()
    backup = "" if backup.lower() in ("off", "none", "false", "0", "no") else backup
    from ..llm import EFFORTS
    effort = str(_vlimit(ctx, "model_effort", MODEL_EFFORT) or MODEL_EFFORT).strip().lower()
    try:
        think_max = min(max(int(_vlimit(ctx, "model_max_tokens", MODEL_MAX_TOKENS)), 160), 4096)
    except (TypeError, ValueError):
        think_max = MODEL_MAX_TOKENS
    return VoiceModel(client_for(model), split=_on(_vlimit(ctx, "llm_cache_split", True)), purpose=purpose,
                      spend_provider=spend_provider,
                      backup=client_for(backup) if backup and backup != model else None,
                      effort=effort if effort in EFFORTS else MODEL_EFFORT, think_max_tokens=think_max)


# TIMING: the words in front of a question that only made sense the first time ('So, um... who ...?')
_LEAD_FILLER = re.compile(r"(?i)^(?:\s*(?:so|and|um+|uh+|er+|erm|well|right|okay|ok|oh|anyway)\b[\s,.\u2026-]*)+")


def join_words(first: str, rest: str) -> str:
    """TIMING4: one sentence from two pieces of speech-to-text - the words both hold (the end of the first, the start
    of the rest: '... to be honest. Send your' + 'Send your details ...') said once."""
    a, b = str(first or "").split(), str(rest or "").split()
    norm = [re.sub(r"[^a-z0-9']", "", w.lower()) for w in a]
    normb = [re.sub(r"[^a-z0-9']", "", w.lower()) for w in b]
    for k in range(min(len(a), len(b), 8), 0, -1):
        if norm[-k:] == normb[:k]:
            return " ".join(a + b[k:]).strip()
    if normb and len(normb) <= len(norm) and norm[-len(normb):] == normb:
        return " ".join(a).strip()
    return " ".join(a + b).strip()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class CallSession:
    def __init__(self, ctx, call_id: int, llm=None, clock=time.monotonic, max_turns: int = MAX_TURNS):
        self.ctx, self.call_id, self.clock, self.max_turns = ctx, call_id, clock, max_turns
        self.call = ctx.db.one("SELECT * FROM voice_calls WHERE id=?", (call_id,))
        if self.call is None:
            raise KeyError("no such call")
        self.row = ctx.db.one("SELECT * FROM call_consent WHERE id=?", (self.call["consent_id"],))
        self.llm = llm
        self.transcript: list[dict] = json.loads(self.call["transcript"] or "[]")
        self.turns = sum(1 for t in self.transcript if t["who"] == "them")
        self.done = bool(self.call["outcome"])
        self.outcome = self.call["outcome"]
        self.gaps: list[float] = []
        self.t_start = clock()                           # the line is answered when a session starts
        self.unsent = False
        self.closed_at: float | None = None
        self.opening_text: str | None = None             # what she actually said first (natural or classic)
        # BRAIN4 17 Dec (Ray's call 13: 'that line's a bit rough', 'cutting in and out', 'a really poor line' - no sign of
        # one): she may mention a bad line only when the transport says the line is poor (hearing metrics); else never
        self.line_poor = False
        self._ahead: Ahead | None = None                 # LATENCY: a model answer started on partial words
        self.ahead_counts = {"started": 0, "used": 0, "missed": 0}
        self.ahead_miss: dict = {}                       # LATENCY: why an early answer was not used (counts)
        self._first: dict = {}                           # LATENCY3: kind -> (Ahead, the history it answers)
        self.first_turn: dict = {}                       # LATENCY3: numbers for the call's metrics

    # ---------------------------------------------------------------- transcript
    def _say(self, who: str, text: str, note: str | None = None, heard: str | None = None) -> None:
        self.transcript.append({"who": who, "text": text[:600], **({"note": note} if note else {}),
                                **({"heard": heard} if heard else {})})    # SARAH-HEARING: 'sure' (word confidence)
        self.ctx.db.execute("UPDATE voice_calls SET transcript=?, state=CASE WHEN state='dialing' THEN 'in_call' "
                            "ELSE state END WHERE id=?", (json.dumps(self.transcript), self.call_id))

    def _end(self, outcome: str) -> None:
        self.cancel_ahead()
        self.drop_first_turn()
        self.done, self.outcome = True, outcome
        metrics = {"turns": self.turns, "reply_gap_s": round(sum(self.gaps) / len(self.gaps), 2) if self.gaps else None,
                   "max_gap_s": round(max(self.gaps), 2) if self.gaps else None}
        # HUMAN-D 17 Dec: merged into what the call already recorded (voice, AMD, line state) - it used to replace it
        r = self.ctx.db.one("SELECT metrics FROM voice_calls WHERE id=?", (self.call_id,))
        try:
            merged = json.loads((r["metrics"] if r else None) or "{}") or {}
        except ValueError:
            merged = {}
        merged.update(metrics)
        self.ctx.db.execute("UPDATE voice_calls SET outcome=COALESCE(outcome, ?), state='done', ended_at=?, "
                            "metrics=? WHERE id=?", (outcome, _now(), json.dumps(merged), self.call_id))
        self.ctx.db.execute("UPDATE call_consent SET last_outcome=? WHERE id=?", (outcome, self.call["consent_id"]))
        try:                                             # CALL-TAGS: the call's outcome tag for the app, at once
            from . import tags
            tags.stamp(self.ctx.db, self.call_id)
        except Exception as e:                           # noqa: BLE001 - a tag never breaks the end of a call
            self.ctx.db.log_event("voice_error", None, "voice", {"call": self.call_id, "tag": type(e).__name__})
        from . import brain                              # BRAIN 18 Dec: Opus reviews the call afterwards (voice.brain
        brain.call_ended(self)                           # .coach; background, never raises, nothing waits for it)

    # ---------------------------------------------------------------- the conversation
    def briefed(self) -> bool:
        """Ray's word that the firm's whole team knows the caller is an automated assistant (consent.team_briefed:
        his list's group-poll column or his tick; never inferred). Missing / false -> 'virtual assistant'."""
        r = self.row
        if self.ray_test_phone():                        # HUMAN-D 17 Dec: limits voice.test_opening (default
            from .calls import cfg                       # 'briefed': Ray / Sulkhan hear what signed firms hear;
            return str(cfg(self.ctx).get("test_opening") or "briefed").lower() != "unbriefed"   # both know)
        return bool(r is not None and "team_briefed" in r.keys() and r["team_briefed"])

    def ray_test_phone(self) -> bool:
        """A test call to Ray's own test phone, never a firm's row: the 'test' line row, or (OPENING-FIX 17 Dec - Ray's
        11:13 test heard 'ConstFix's virtual assistant') the row holding the Settings test number, whatever its line
        (a row made before the number was set keeps line 'landline')."""
        r = self.row
        if not (self.call["test"] and r is not None):
            return False
        if "line" in r.keys() and r["line"] == "test":
            return True
        from .calls import _settings_phone
        num = _settings_phone()
        return bool(num and "number" in r.keys() and r["number"] == num)

    def _system(self) -> str:
        return script.system_prompt(self.row["company"] if self.row else None, self._who(), self.briefed(),
                                    facts=script.company_facts(self.ctx.limits),     # COMPANY-FACTS 17 Dec
                                    social_on=self._social_on(), persona=self.persona(),    # HUMAN2 17 Dec
                                    answer_tips=self._switch("answer_tips", True),           # SARAH-STYLE
                                    persuade_tips=self._switch("persuade_tips", True),
                                    pitch_examples=self._pitch_coach(),                     # SARAH-PITCH
                                    words_tips=self._switch("words_tidy", "robot"),         # SARAH-WORDS
                                    character=self._smalltalk_on(),                         # SARAH-SMALLTALK
                                    human_playbook=self._switch("human_playbook", "robot")) + (   # SARAH-TEACH
            "\n" + answer_bank.prompt_block() if self._switch("answer_bank", "robot") else "") + (   # SARAH-OBJECTIONS 9
            "\n" + answer_bank.sales_method_block() if self._switch("sales_method", "robot") else "") + (   # LEAD 0310
            "\n" + answer_bank.repair_skills_block() if self._switch("repair_skills", "robot") else "") + (   # LEAD 0325
            "\n" + answer_bank.adlibs_block() if self._switch("adlibs", "robot") else "")   # LEAD 0345

    _system_base = _system

    def _system(self) -> str:                            # BRAIN 18 Dec: + Opus's firm brief and coach notes, at the
        from . import brain                              # end (the call's own cached tail); '' when voice.brain is off
        return self._system_base() + brain.block(self)

    # ---------------------------------------------------------------- HUMAN2 17 Dec: social skills, kept honest
    def _voice_cfg(self) -> dict:
        try:
            return dict(self.ctx.limits.get("voice", default={}) or {})
        except Exception:                                # noqa: BLE001 - a bare test context
            return {}

    def _social_on(self) -> bool:
        return social.on(self._voice_cfg())

    def _smalltalk_on(self) -> bool:
        """SARAH-SMALLTALK: limits voice.smalltalk - true (every call), 'robot' (default: robot calls only, measured
        before a real caller hears it) or false. Needs voice.social on."""
        return self._social_on() and self._switch("smalltalk", "robot")

    def _asked_how(self) -> bool:
        """SARAH-SMALLTALK: she has asked how they are on this call ('And you?')."""
        return any(t["who"] == "ai" and social.asks_how(t.get("text")) for t in self.transcript)

    def _side_stage(self, said: str | None) -> int:
        """SARAH-SMALLTALK lesson 6: 0 = on topic; 1 = their first off-topic turn in a row (chat); 2 = the next one
        (back to ConstFix); 3+ = still going (straight back)."""
        if not social.side_topic(said):
            return 0
        them = [t for t in self.transcript if t["who"] == "them"]
        if them and str(them[-1].get("text") or "") == str(said or ""):
            them = them[:-1]                             # the turn being answered
        n = 1
        for t in reversed(them):
            if not social.side_topic(t.get("text")):
                break
            n += 1
        return n

    def _hello_back(self, said: str) -> bool:
        """SARAH-SMALLTALK lesson 4: a plain 'how are you?' (nothing else asked, how they are not said, no mood that
        needs the model, not asked back yet on this call) is answered in code, with no model request."""
        return bool(self._smalltalk_on() and social.greeting_q(said) and not social.real_question(said) and
                    not social.says_how(said) and not self._asked_how() and
                    social.mood(said) not in ("annoyed", "sad", "rushed", "stressed") and
                    not social.small_talk(said) and not social.sensitive(said) and len(said.split()) <= 12)

    def _answering_her_how(self, entry: dict | None) -> bool:
        """SARAH-SMALLTALK: the caller's `entry` answers her 'and you?' (her line just before it asked)."""
        return bool(entry and social.asks_how(self._her_last(entry)))

    # notes of her lines after which Ray's persona is off for the rest of the call: the AI intro on an unbriefed
    # call, the 'automated calling assistant' line to someone who didn't know us, the AI disclosure
    _AI_SAID_NOTES = ("virtual assistant said", "answerer didn't know", "asked if a person")

    def persona(self) -> social.Persona | None:
        """Ray's persona (limits voice.persona) for THIS call, or None: a briefed call only (consent.team_briefed -
        robot calls and Ray's test phone included), and never once the AI intro / the automated-assistant line / the
        AI disclosure has been said on the call (no 'I've got two kids' after 'I'm an AI')."""
        if not self._social_on() or not self.briefed():
            return None
        if any(t["who"] == "ai" and str(t.get("note") or "").startswith(self._AI_SAID_NOTES) for t in self.transcript):
            return None
        return social.persona_from(self._voice_cfg())

    def _social_state(self) -> dict:
        st = getattr(self, "_social", None)
        if st is None:
            st = self._social = {"laughed": False, "cheered": False, "small_talk": 0}
        return st

    def _social_drop(self, words: str, persona, persona_left: bool, her_before: str, small_said: bool) -> str | None:
        """HUMAN2: why a model sentence is not said (or None): a persona detail nobody asked for / beyond one a call,
        a score / forecast / news stated as true, a view on politics or religion, a joke at someone's expense, a
        stock phrase already said this call, a second small-talk line in one turn."""
        if persona is not None and persona.claims(words) and script.LIFE_CLAIM.search(words) and not persona_left:
            return "persona"
        if social.own_day(words):                        # SARAH-SMALLTALK: 'busy day here!' - she has no day
            return "a day of her own"
        if social.changing_fact(words):
            return "a fact that changes (score, forecast, news)"
        if social.opinion(words):
            return "an opinion on politics or religion"
        if social.put_down(words):
            return "at someone's expense"
        rep = social.repeats_phrase(words, her_before)
        if rep and len(words.split()) <= 8 and not words.rstrip().endswith("?"):
            return f"said '{rep}' already this call"
        if small_said and (social.is_small_talk(words) or social.is_chat(words)):
            return "a second small-talk line"
        return None

    def _persona_said(self, persona) -> int:
        """Her lines on this call that said something from the persona."""
        return sum(1 for t in self.transcript if t["who"] == "ai" and persona is not None and
                   persona.claims(t.get("text")))

    # ---------------------------------------------------------------- LATENCY 17 Dec: the model, sooner
    def prewarm(self) -> dict | None:
        """While the phone rings: this call's system prompt into the API's prompt cache and the model's connection
        open (VoiceModel.prewarm, max_tokens 0 - no answer written). Noted in voice_calls.metrics (llm_prewarm)."""
        if self.llm is None:
            self.llm = make_llm(self.ctx)
        fn = getattr(self.llm, "prewarm", None)
        if fn is None:
            return None
        out = fn(self._system())
        if len(PREWARMED) > 50:                          # kept in memory (the dialler's thread; the call reads it)
            PREWARMED.pop(next(iter(PREWARMED)))
        PREWARMED[self.call_id] = out or {"failed": 1}
        return out

    def ahead(self, text: str, unsure: bool = False) -> bool:
        """The caller's turn is over and the speech-to-text's partial words are `text`: start the model now, as
        hear_stream would ask it if these were the final words (nothing written: the transcript is untouched). The
        answer is used by hear_stream only if the final words ask the model the same thing (prompt_key); else it is
        dropped. One at a time: a new one cancels the last."""
        said = guess_final(" ".join((text or "").split())[:600])
        self.cancel_ahead("replaced")
        if self.done or not said:
            return False
        entry = {"who": "them", "text": said, **({"note": "unsure"} if unsure else {})}
        self.transcript.append(entry)
        try:
            system, prompt = self._system(), self._prompt()
        finally:
            if self.transcript and self.transcript[-1] is entry:
                self.transcript.pop()
        if self.llm is None:
            self.llm = make_llm(self.ctx)
        llm = self.llm
        self._ahead = Ahead(prompt_key(system, prompt), lambda: llm(system, prompt), clock=self.clock)
        self._ahead.words = prompt_key("", said)
        self.ahead_counts["started"] += 1
        return True

    def cancel_ahead(self, why: str = "dropped") -> None:
        a, self._ahead = self._ahead, None
        if a is not None:
            a.cancel()
            self._missed(why)

    def _missed(self, why: str) -> None:
        self.ahead_counts["missed"] += 1
        self.ahead_miss[why] = self.ahead_miss.get(why, 0) + 1

    def _model(self, system, prompt):
        """The model's answer: the one started ahead when it asked exactly this (LATENCY), else a new request. A miss
        is counted by why (numbers only): stale, words_lag (the partial words were the start of the final ones),
        words (other words), prompt (the same words, but something else in the request differed)."""
        first = self._take_first_turn(system, prompt)       # LATENCY3: written while the opening played
        if first is not None:
            self.cancel_ahead("first_turn")
            return first
        a, self._ahead = self._ahead, None
        if a is not None:
            if a.key == prompt_key(system, prompt) and a.fresh():
                self.ahead_counts["used"] += 1
                return a.pieces(again=lambda: self.llm(system, prompt))
            a.cancel()
            final = prompt_key("", str((self._last_said() or {}).get("text") or ""))
            early = getattr(a, "words", "")
            self._missed("stale" if not a.fresh() else "prompt" if early == final else
                         "words_lag" if early and final.startswith(early) else "words")
        return self.llm(system, prompt)

    def model_metrics(self) -> dict:
        """Numbers only: the model's time to first words (median / worst), turns that read the prompt from the
        API's cache, the connection's idle time before each request, and answers started ahead (used / missed)."""
        st = [x for x in (getattr(self.llm, "stats", None) or []) if isinstance(x, dict)]
        ttft = sorted(x["ttft_ms"] for x in st if x.get("ttft_ms") is not None)
        out = {"llm_requests": len(st) or None,
               "llm_ttft_ms_median": ttft[len(ttft) // 2] if ttft else None, "llm_ttft_ms_max": ttft[-1] if ttft else None,
               "llm_ttft_ms": ttft[:20] or None,
               "llm_cache_hits": sum(1 for x in st if (x.get("cache_read") or 0) > 0) if st else None,
               "llm_cache_writes": sum(1 for x in st if (x.get("cache_write") or 0) > 0) if st else None,
               "llm_idle_s": [x.get("idle_s") for x in st][:20] or None,
               # SARAH-TIMING: replies the model thought before (and cut at max_tokens), and the backup's turns
               "llm_thinking": sum(1 for x in st if x.get("thinking")) or None,
               "llm_cut_max_tokens": sum(1 for x in st if x.get("stop") == "max_tokens") or None,
               "llm_backup_turns": sum(1 for x in st if x.get("backup")) or None}
        if self.ahead_counts["started"]:
            out.update({f"ahead_{k}": v for k, v in self.ahead_counts.items()})
            if self.ahead_miss:
                out["ahead_miss"] = dict(self.ahead_miss)
        if self.first_turn:
            out["first_turn"] = dict(self.first_turn)
        warm = PREWARMED.pop(self.call_id, None)
        if warm:
            out["llm_prewarm"] = warm
        return {k: v for k, v in out.items() if v is not None}

    def _who(self) -> str | None:
        """The role to ask for (consent.who_role): never a person's name (Ray 17 Dec: names under NDA)."""
        return (consent.who_role(self.row["who"]) or None) if self.row is not None else None

    def opening_style(self) -> str:
        """'natural' (the model's own words, guarded) or 'classic' (Ray's fixed line): voice.opening_style_test for a
        test call, voice.opening_style for a real one (HUMAN-C 17 Dec)."""
        from .calls import cfg
        c = cfg(self.ctx)
        key = "opening_style_test" if self.call["test"] else "opening_style"
        style = str(c.get(key) or "classic").lower()
        return style if style in script.OPENING_STYLES else "classic"

    def _count_metric(self, key: str, n: int = 1) -> None:
        """A per-call count in voice_calls.metrics (numbers only), e.g. SARAH-WORDS' repeat_dropped."""
        m = self._metrics()
        m[key] = int(m.get(key) or 0) + n
        self.ctx.db.execute("UPDATE voice_calls SET metrics=? WHERE id=?", (json.dumps(m), self.call_id))

    def _no_repeat_retry(self, repeated: str, guard, company) -> list[str]:
        """SARAH-WORDS (no_repeat): every sentence she wrote this turn was said before - the model once more with
        'you already said: ...', its first new sentence through the same checks; else the first stand-by line
        (words.NO_REPEAT_FALLBACKS) not said yet; [] when those are all said too."""
        note = (f"You already said: '{' '.join(str(repeated).split())[:160]}'. Never say it again. Answer what they "
                "just asked in new words, one line.")
        try:
            out = self.llm(self._system(), self._prompt() + "\nNote: " + note)
            text = out if isinstance(out, str) else "".join(p for p in out if p)
        except Exception:                                # noqa: BLE001 - the stand-by line then
            text = ""
        sentences, rest = naturalness.split_sentences(naturalness.strip_tags(text) + " ")
        for snt in sentences + ([rest.strip()] if rest.strip() else []):
            if script.ends(snt):
                break
            words, why = script.check_reply(snt, company, facts=script.facts_on(self.ctx.limits), persona=self.persona())
            if why or not words:
                continue
            kept = guard.keep(words)
            if kept and len(kept.split()) > 3:          # an answer, not a bare 'Okay.'
                return [kept]
        fb = guard.fallback()
        if fb:
            self._count_metric("repeat_fallback", 1)
            return [fb]
        return []

    def _metrics(self) -> dict:
        r = self.ctx.db.one("SELECT metrics FROM voice_calls WHERE id=?", (self.call_id,))
        try:
            return json.loads((r["metrics"] if r else None) or "{}") or {}
        except ValueError:
            return {}

    def _note_opening(self, extra: dict) -> None:
        """Opening notes into voice_calls.metrics only (no event log: words never go to events)."""
        m = self._metrics()
        m.update(extra)
        self.ctx.db.execute("UPDATE voice_calls SET metrics=? WHERE id=?", (json.dumps(m), self.call_id))

    def natural_opening(self) -> str | None:
        """The model's opening for this call, checked by script.opening_ok (None: not usable -> the classic line)."""
        b = self.briefed()
        try:
            if self.llm is None:
                self.llm = make_llm(self.ctx)
            out = self.llm(self._system(), script.opening_task(b))     # HUMAN2: the call's own prompt (cached)
            text = out if isinstance(out, str) else "".join(p for p in out if p)
        except Exception as e:                           # noqa: BLE001 - the classic line instead
            self._note_opening({"opening_natural": f"failed: {type(e).__name__}"})
            return None
        ok, why = script.opening_ok(text, b)
        if not ok:
            self._note_opening({"opening_natural": f"rejected: {why}"})
            return None
        return script.spoken(text)

    def prepare_opening(self) -> str | None:
        """While the line rings (the dialler thread): write the natural opening now, so it is spoken the moment the
        call is answered (no model wait). Kept in voice_calls.metrics['opening_ready']."""
        if self.opening_style() != "natural" or self._metrics().get("opening_ready"):
            return None
        text = self.natural_opening()
        state = self.ctx.db.scalar("SELECT state FROM voice_calls WHERE id=?", (self.call_id,))
        if text and state == "dialing":                  # answered already -> the classic line was said; keep out
            self._note_opening({"opening_ready": text, "opening_natural": "ready"})
            return text
        return None

    def opening(self) -> str:
        b = self.briefed()
        text, how = None, "classic"
        if self.opening_style() == "natural":
            ready = self._metrics().get("opening_ready")
            if ready and script.opening_ok(ready, b)[0]:
                text, how = ready, "natural"
        if text and script.OPT_OUT_IN_OPENING:
            text = f"{text} {script.OPT_OUT_OFFER}"
        if not text:                                     # LOOPBACK6: limits voice.opening_variant (approved only)
            from .calls import cfg as _vcfg
            try:
                variant = _vcfg(self.ctx).get("opening_variant")
            except Exception:                            # noqa: BLE001
                variant = None
            text = script.opening(b, variant)
        self.opening_text = text
        note = "team briefed (Ray): no assistant line" if b else "virtual assistant said"
        self._say("ai", text, note=note + ("; natural opening" if how == "natural" else ""))
        self._first_turn_safe()                          # LATENCY3: her next reply, written while this plays
        return text

    def _first_turn_safe(self) -> None:
        try:
            self.prepare_first_turn()
        except Exception as e:                           # noqa: BLE001 - never in the way of the opening
            self._first = {}
            self.first_turn["failed"] = type(e).__name__

    def _first_kinds(self) -> list:
        from .calls import cfg
        try:
            v = cfg(self.ctx).get("first_turn_ahead", ["yes", "about"])
        except Exception:                                # noqa: BLE001 - a bare test context
            v = ["yes", "about"]
        if v in (None, False, "", "off", "false", 0):
            return []
        v = [v] if isinstance(v, str) else list(v)
        v = ["yes" if k is True else k for k in v]       # YAML reads a bare yes as true
        return [k for k in v if k in FIRST_TURN_SAMPLES]

    def prepare_first_turn(self) -> int:
        """LATENCY3: while the opening plays, write her reply to each likely answer (limits voice.first_turn_ahead,
        default yes + about) in the background - the same request hear_stream would make for those words. -> how
        many were started. Never on a finished call; never blocks."""
        self.drop_first_turn()
        kinds = self._first_kinds()
        if self.done or not kinds:
            return 0
        if self.llm is None:
            self.llm = make_llm(self.ctx)
        if not getattr(self.llm, "first_turn_ok", False):    # the live model (VoiceModel); a stand-in opts in
            return 0
        llm, system, hist = self.llm, self._system(), _snapshot(self.transcript)
        for kind in kinds:
            entry = {"who": "them", "text": FIRST_TURN_SAMPLES[kind]}
            self.transcript.append(entry)
            try:
                prompt, notes = self._prompt(), self._notes()
            finally:
                if self.transcript and self.transcript[-1] is entry:
                    self.transcript.pop()
            self._first[kind] = (Ahead(kind, lambda p=prompt: llm(system, p), clock=self.clock,
                                       max_age_s=FIRST_TURN_MAX_AGE_S), hist, notes)
        self.first_turn["prepared"] = self.first_turn.get("prepared", 0) + len(kinds)
        return len(kinds)

    def drop_first_turn(self) -> None:
        for a, *_ in self._first.values():
            a.cancel()
        self._first = {}

    def _take_first_turn(self, system, prompt):
        """The reply written in advance for this kind of answer, if the caller's words are plainly that kind and
        nothing else was said since it was written (else None; every one prepared is dropped either way)."""
        if not self._first:
            return None
        first, self._first = self._first, {}
        last = self._last_said()
        kind = first_turn_kind((last or {}).get("text"))
        got = first.get(kind) if kind else None
        use = None
        why = "words" if not kind else "kind"
        if got is not None:
            a, hist, notes = got
            why = ("history" if hist != _snapshot(self.transcript[:-1]) else
                   "notes" if notes != self._notes() else "stale" if not a.fresh() else None)
            if why is None:                              # the same history, the same instructions: its answer fits
                use = a.pieces(again=lambda: self.llm(system, prompt))
                self.first_turn["used"] = kind
        if use is None:
            self.first_turn["missed"] = why
        for k, (a, *_) in first.items():
            if use is None or k != kind:
                a.cancel()
        return use

    def voicemail(self) -> str:
        """An answering machine: name + reason + how to reach us (PECR reg 24), then hang up."""
        text = script.voicemail(self.briefed(), self.ctx.limits)
        self._say("ai", text)
        self._end("voicemail")
        return text

    @staticmethod
    def _line(t: dict) -> str | None:
        """One transcript entry as the model sees it: only what the caller really heard. A reply they talked over
        shows the part they heard (heard_upto: the transport's estimate) and is marked cut off."""
        text = str(t.get("text") or "").strip()
        if not text:
            return None                                  # nothing said (a machine hang-up note)
        if t["who"] != "ai":
            return f"Caller: {text}"
        if "interrupted" not in str(t.get("note") or ""):
            return f"Assistant: {text}"
        if "heard_upto" in t:
            heard = str(t["heard_upto"] or "").strip()
            return ("Assistant (cut off - they spoke over you; they heard only this much): " + heard + " ..." if heard
                    else "Assistant (cut off - they spoke over you before hearing any of it)")
        return f"Assistant (cut off - they spoke over you): {text}"

    def _time_ok(self) -> bool:
        """BRAIN 17 Dec: have they said now's okay since she last asked ('have you got two minutes?', 'still
        there?')? A clear yes or a real question counts; a bare 'okay' / 'hello' / misheard words do not."""
        asked = max((i for i, t in enumerate(self.transcript)
                     if t["who"] == "ai" and "?" in str(t.get("text") or "")
                     and script.ASKS_TIME.search(str(t.get("text") or ""))), default=None)
        if asked is None:
            return True
        hello = self._smalltalk_on()                     # SARAH-SMALLTALK: 'Hi Sarah, how are you?' is a hello,
        # SARAH-PITCH (Ray's #22: 'I have ten minutes' at T3, her T4 asked again, and T7 'I don't understand who you
        # are' then got 'check now's alright' a third time): a yes they gave to an earlier time question stands - her
        # asking again doesn't take it back (a 'still there?' after a silence still needs a fresh answer)
        if not re.search(r"(?i)\bstill there\b", str(self.transcript[asked].get("text") or "")):
            seen = False
            for t in self.transcript[:asked]:
                text = str(t.get("text") or "")
                if t["who"] == "ai" and self._time_ask(text):
                    seen = True
                elif t["who"] == "them" and seen and t.get("note") != "unsure" and script.clear_yes(text) and \
                        not script.cant_talk(text) and not script.wants_out(text):
                    return True
        for t in self.transcript[asked + 1:]:
            said = str(t.get("text") or "")
            if t["who"] != "them" or t.get("note") == "unsure":
                continue
            if script.clear_yes(said) or (said.rstrip().endswith("?") and not script.maybe_misheard(said) and
                                          not (hello and social.greeting_q(said) and not social.real_question(said))):
                return True
        return False

    def _last_said(self) -> dict | None:
        return next((t for t in reversed(self.transcript) if t["who"] == "them"), None)

    def _her_last(self, entry: dict | None) -> str | None:
        """What she said just before the caller's `entry`."""
        try:
            i = next(i for i in range(len(self.transcript) - 1, -1, -1) if self.transcript[i] is entry)
        except StopIteration:
            return None
        return next((str(t.get("text") or "") for t in reversed(self.transcript[:i]) if t["who"] == "ai"), None)

    def _unclear(self, entry: dict | None) -> bool:
        """The caller's line may be misheard: the hearing said so ('unsure'), or script.maybe_misheard (a soft flag:
        the model is asked to check the words fit). SARAH-FLOW: never a firm's name given as the answer (#19)."""
        return bool(entry and not self._firm_answer(entry) and not self._hesitates(entry.get("text")) and
                    (entry.get("note") == "unsure" or
                     script.maybe_misheard(entry.get("text"), self._her_last(entry), entry.get("heard"))))

    # SARAH-FLOW (Ray's test call #19: 'who are you using at the moment for repairs?' -> 'Urang.' -> 'Sorry, what was
    # that name again?' -> 'Urang.'): a name given to her question about who they use / which firm is their answer
    _ASKS_FIRM = re.compile(r"(?i)\bwho (?:are|do|does|is) (?:you|your|they)\b[^?]*\b(?:use|using|go to|call|have)\b|"
                            r"\b(?:which|what) (?:firm|company|contractors?|companies|firms)\b|\bwho(?:'s| is) your "
                            r"(?:usual|current|main)\b|\bwhat was (?:that|the) name\b|\bwho (?:was|is) (?:that|it)\b|"
                            r"\bwho do you (?:usually|normally|currently)?\s*(?:use|go to|call)\b")
    _COMMON = {"Yes", "Yeah", "No", "Nope", "Okay", "Ok", "Sorry", "Hello", "Hi", "Um", "Er", "Erm", "Well", "We", "I",
               "The", "It", "Its", "It's", "Oh", "Ah", "Right", "Sure", "Just", "Mostly", "Mainly", "Usually", "Our",
               "They", "Them", "That", "This", "A", "An", "And", "Bye", "Thanks", "Thank", "What", "Who", "Why", "Not"}

    def _firm_answer(self, entry: dict | None) -> bool:
        """Their 1-4 word answer names a firm ('Urang.', 'Mostly Rendall.', 'We use Kestrel.') right after she asked
        who they use / which firm / that name again."""
        if not entry or entry.get("who") != "them":
            return False
        text = str(entry.get("text") or "")
        her = self._her_last(entry) or ""
        if not self._ASKS_FIRM.search(her) or len(re.findall(r"[A-Za-z0-9']+", text)) > 4:
            return False
        return any(w not in self._COMMON for w in re.findall(r"\b[A-Z][A-Za-z'&-]+", text))

    _ASKED_REPEAT = re.compile(r"(?i)\b(?:catch|say (?:that |it )?again|what was that|come again|bad line|breaking "
                               r"up|spell (?:that|it))\b")

    def _asked_to_repeat(self) -> bool:
        """Her last line before the caller's last words asked them to say it again."""
        last = max((i for i, t in enumerate(self.transcript) if t["who"] == "them"), default=None)
        prev = next((t for t in reversed(self.transcript[:last]) if t["who"] == "ai"), None) if last else None
        return bool(prev and self._ASKED_REPEAT.search(str(prev.get("text") or "")))

    def _clarified_recently(self) -> bool:
        """BRAIN4: her line just before the caller's last words asked them to say it again / checked what they said
        ('Sorry, what was that?', 'Did you say ReactiQ?') - one ask a topic: this turn moves on."""
        last = max((i for i, t in enumerate(self.transcript) if t["who"] == "them"), default=None)
        prev = next((t for t in reversed(self.transcript[:last]) if t["who"] == "ai"), None) if last else None
        txt = str((prev or {}).get("text") or "")
        return bool(prev and not str(prev.get("note") or "").startswith(("silence", "close", "email"))
                    and (self._ASKED_REPEAT.search(txt) or script.asks_to_clarify(txt)))

    _NOT_MODEL = ("email", "close", "silence", "asked if a person", "asked about", "asked who", "gas", "answerer",
                  "opening", "team briefed", "virtual assistant", "after 'still there?'", "they asked her")

    # SARAH-FLOW (teacher's #1, 18 Dec: she asked for the time 21 times over 35 robot calls, 4 in #285; the who line
    # asked it again after a yes in 5 of 9 calls, 3 hung up next - #273 #279 #296): every way she asks for the time
    _TIME_ASK = re.compile(r"(?i)\b(?:is (?:now|this|it) (?:still )?(?:an? )?(?:ok(?:ay)?|alright|good|bad|right|"
                           r"convenient)(?: time| moment)?\b|(?:have you |you )?got (?:a|two|a few|one|a quick) (?:minute|"
                           r"minutes|min|sec|second|moment)\b|\b(?:a )?(?:good|bad|better|okay|ok) (?:time|moment)\b|"
                           r"\bquick (?:chat|word|one)\?)")

    _CALL_BACK_ASK = re.compile(r"(?i)\b(?:better|another|other|different) (?:time|moment|day)\b|\bring (?:you )?back\b|"
                                r"\bcall (?:you )?back\b|\btry you\b")

    def _time_ask(self, text: str | None) -> bool:
        """Any question about time ('have you got two minutes?', 'is now alright?', 'is there a better time?')."""
        t = str(text or "")
        return "?" in t and ("a good time" in script.question_intents(t) or bool(self._TIME_ASK.search(t)))

    def _now_check(self, text: str | None) -> bool:
        """A check that now is okay - not the busy caller's call-back question ('is there a better time to try you?')."""
        return self._time_ask(text) and not self._CALL_BACK_ASK.search(str(text or ""))

    def _time_asked(self) -> bool:
        """SARAH-FLOW (Ray's test call #23 T3: 'is now alright for a quick two minutes?' after the opening had asked):
        she has checked that now is okay once on this call already."""
        return any(t["who"] == "ai" and self._now_check(t.get("text")) for t in self._fresh())

    # Ray's test call #23: 'we're a London repairs and maintenance firm' at T5, T27, T33, T39, T41 - never twice
    _DESC = re.compile(r"(?i)(?:\b(?:we'?re|we are|constfix is|it'?s)\s+(?:a|an|the)\s+|\bthe\s+)?(?:london(?:-based)?\s+)"
                       r"repairs?(?:\s+and\s+maintenance)?\s+(?:firm|company|contractor)s?\b(?:\s+(?:in|across|for)\s+"
                       r"(?:london|blocks|property managers))?")
    _DESC_REST = re.compile(r"(?i)\b(?:call(?:ing)?|ring(?:ing)?|rang|list|panel|backup|back-up|we do|we cover|we fix|we look "
                            r"after|send|details)\b")

    def _desc_said(self) -> bool:
        """What we are ('a London repairs and maintenance firm / company') was said on this call already."""
        return any(t["who"] == "ai" and self._DESC.search(str(t.get("text") or "")) for t in self._fresh())

    def _strip_desc(self, words: str) -> str:
        """'We're a London repairs firm and I'm calling to get ConstFix on your list ...' -> 'I'm calling to get ...';
        a sentence that was only that ('So, um, we're a London repairs and maintenance firm.') -> ''."""
        m = self._DESC.search(words)
        if not m:
            return words
        rest = (words[:m.start()] + words[m.end():]).strip()
        rest = re.sub(r"^(?:\W*(?:so|um|er|yeah|right|okay|ok|quick version|basically|well|quickly|and|but)\b)+\W*", "",
                      re.sub(r"^.*?(?:so|quickly)\W*$", "", rest, flags=re.I) if not self._DESC_REST.search(rest) else
                      rest, flags=re.I)
        rest = re.sub(r"^(?:,|and|but|so)\s+", "", rest, flags=re.I).strip(" ,")
        if len(re.findall(r"[a-z']+", rest.lower())) < 5 or not self._DESC_REST.search(rest):
            return ""
        return rest[:1].upper() + rest[1:]

    _DANGLING = re.compile(r"(?i)\bhow (?:does|would|do) (?:that|it|this) (?:work|happen)\b|\bdoes that (?:make sense|sound "
                           r"(?:good|okay|ok|alright|interesting))\b|\bwould that (?:work|be of interest|help)\b")
    _LISTED = re.compile(r"(?i)\b(?:list|panel|on file|approved|contractors? (?:list|panel)|send (?:our|over|you) "
                         r"(?:details|info))\b")

    def _dangling(self, words: str, spoken: list[str]) -> bool:
        """SARAH-FLOW (#23 T5: 'How does that work on your side?' straight after 'we're a London repairs ... firm',
        and Ray's 'What do you mean?'): an ask about 'that' before she has said what 'that' is (our details on
        file / their approved list)."""
        if "?" not in words or not self._DANGLING.search(words):
            return False
        before = [str(t.get("text") or "") for t in self.transcript if t["who"] == "ai"] + list(spoken)
        return not any(self._LISTED.search(x) for x in before + [words.split("?")[0]])

    def _said_yes_to_time(self) -> bool:
        """BRAIN6 (call 15): after her 'have you got two minutes?' they said a clear yes ('Hello, Sarah. Uh, yeah,
        sure.') - she never asks for the time again. SARAH-FLOW: a yes after ANY of her time questions counts (a
        later who line asking again used to reset it), and so do 'go on' / 'make it quick' / 'what's it about?'."""
        asked = False
        for t in self._fresh():
            text = str(t.get("text") or "")
            if t["who"] == "ai" and self._time_ask(text):
                asked = True
            elif t["who"] == "them" and asked and not script.cant_talk(text) and not script.wants_out(text) and \
                    not script.who_confused(text) and (script.clear_yes(text) or script.still_listening(text)):
                return True
        return False

    def _who_line(self) -> str:
        """SARAH-FLOW (teacher's #1: people answer 'who's this?' in about 3 words and carry on): Ray's who line, never
        its 'Have you got two minutes?' after they said yes; with limits voice.who_short ('robot' = robot calls only,
        Ray decides for real calls) only its first words, 'It's Sarah from ConstFix.' - the approved words, cut."""
        full = script.briefed_who_line()
        who, _, ask = full.rpartition(". ")
        who = who + "."
        if self._switch("who_short", "robot"):
            who = who.split(",")[0] + "."
        return who if self._said_yes_to_time() else f"{who} {ask}"

    def _checks_used(self) -> int:
        """BRAIN5 (Ray's call 14: five checks in five phrasings): her turns so far that checked what they said."""
        return sum(1 for t in gatekeeper.since_put_through(self.transcript) if t["who"] == "ai" and   # GATEKEEPER:
                   script.is_check(t.get("text")) and not str(t.get("note") or "").startswith(self._NOT_MODEL))

    def _asked_questions(self) -> list[str]:
        """BRAIN5: every question she has asked on this call (her own words; 'still there?' aside)."""
        out = []
        for t in gatekeeper.since_put_through(self._fresh()):   # SARAH-GATEKEEPER: a new person after a transfer
            if t["who"] != "ai" or str(t.get("note") or "").startswith("silence"):   # hasn't been asked anything
                continue
            sentences, rest = naturalness.split_sentences(naturalness.strip_tags(str(t.get("text") or "")) + " ")
            out += [x.strip() for x in sentences + [rest] if x.strip().endswith("?")]
        return out

    def _odd(self, entry: dict | None) -> bool:
        """BRAIN5: a caller turn that makes no sense here - 'blah blah', words the hearing doubts, or words that may be
        misheard - but not their answer to her check (taken at face value)."""
        if not entry or entry.get("who") != "them":
            return False
        text = str(entry.get("text") or "")
        i = next((i for i in range(len(self.transcript) - 1, -1, -1) if self.transcript[i] is entry), None)
        before = next((t for t in reversed(self.transcript[:i or 0]) if t["who"] == "ai"), None)
        if (before is not None and script.is_check(before.get("text"))) or self._firm_answer(entry) or \
                self._hesitates(text):                   # SARAH-FLOW (teacher #1): 'Okay, waiting.' is not nonsense
            return False
        return bool(entry.get("note") == "unsure" or script.blah(text) or
                    script.maybe_misheard(text, (before or {}).get("text"), entry.get("heard")))

    def _odd_pair(self) -> bool:
        """BRAIN5 (call 14): their last two turns both made no sense - the call can't go on."""
        them = [t for t in self.transcript if t["who"] == "them"]
        return len(them) >= 2 and self._checks_used() >= 1 and self._odd(them[-1]) and self._odd(them[-2])

    def expects_check(self, said: str | None) -> bool:
        """BRAIN5 (call 14: 'Mm, okay.' then 'Sorry, I didn't quite catch that'): her answer will likely be a check -
        no acknowledgement clip in front of it (agent.turn_heard)."""
        t = " ".join(str(said or "").split())
        her = next((x.get("text") for x in reversed(self.transcript) if x["who"] == "ai"), None)
        return bool(t) and (script.blah(t) or script.says_say_again(t) or script.maybe_misheard(t, her) or
                            script.surely_misheard(t, False, her))

    # SARAH-FLOW lesson 5 (18 Dec; Ray's #19 'Urang' asked again, the firm type, whether they use contractors): what
    # a caller line has already settled, and the questions of hers that ask for it again
    _GAVE = (
        ("who handles contractors", re.compile(
            r"(?i)^\W*(?:(?:yes|yeah|yep|well|um|er|oh)\W+)*(?:me|myself|that'?s me|it'?s me|that'?d be me|it'?d be me|"
            r"i do|i am)\b|\bi (?:look after|handle|deal with|manage|sort|do) (?:the |all the |our )?(?:contractors|"
            r"repairs|maintenance|that|it)\b|\b(?:our|the|my) (?:maintenance|facilities|procurement|compliance|property|"
            r"operations|repairs|estates) (?:team|manager|department|lead|officer)\b|\bmy (?:manager|boss)\b|"
            r"\bhead office\b")),
        ("who they use", re.compile(
            r"(?i)\bwe (?:use|have|'ve got|work with|go to|call)\b[^.?!]{0,30}\b(?:contractors?|firms?|compan(?:y|ies)|"
            r"team|people|guys|lot|panel|own)\b|\bin-?house\b|\bour own (?:team|guys|people|maintenance|staff)\b|"
            r"\b(?:a|our) panel\b|\ba (?:few|couple of|handful of) (?:firms|contractors|companies)\b")),
        ("whether they use contractors", re.compile(
            r"(?i)\bwe (?:use|have|'ve got|work with)\b[^.?!]{0,30}\b(?:contractors?|firms?|compan(?:y|ies)|panel)\b|"
            r"\b(?:already )?(?:got|have) (?:our |enough )?contractors\b|\bin-?house\b|\bour own (?:team|guys|people)\b")),
        ("what kind of properties", re.compile(
            r"(?i)\bwe (?:manage|look after|run|do|cover|handle)\b[^.?!]{0,40}\b(?:blocks?|flats|lettings?|estates?|"
            r"properties|homes|houses|schools?|care homes?|offices|commercial|residential|housing)\b|"
            r"\bwe'?re (?:a|an) (?:letting|lettings|managing|block|housing|management|property|estate)\b")),
    )
    _ASKS_AGAIN = {
        "who handles contractors": re.compile(
            r"(?i)\bwho (?:usually |normally |currently )?(?:looks after|handles|deals with|manages|sorts(?: out)?|is in "
            r"charge of|takes care of|is responsible for)\b|\bis it you (?:who|that)\b|\b(?:right|best) person\b|"
            r"\bare you the (?:right|best|one)\b"),
        "who they use": re.compile(
            r"(?i)\bwho (?:do|does|are) (?:you|your \w+|they) (?:usually |normally |currently )?(?:use|using|go to|call)\b|"
            r"\b(?:which|what) (?:firm|company|contractors?|companies|firms)\b|\bwho(?:'s| is) your (?:usual|current|main)\b|"
            r"\bwhat was (?:that|the) name\b"),
        "whether they use contractors": re.compile(
            r"(?i)\bdo you (?:use|have|work with) (?:any |outside |external |other )?(?:contractors|firms|companies)\b|"
            r"\bhave you got (?:any )?(?:contractors|a panel)\b"),
        "what kind of properties": re.compile(
            r"(?i)\bwhat (?:kind|sort|type) of (?:properties|buildings|blocks|portfolio|places|sites)\b|"
            r"\bis it (?:mostly |mainly )?(?:blocks|lettings|residential|commercial)\b|\bdo you (?:manage|look after) "
            r"(?:mostly )?(?:blocks|lettings|flats)\b"),
    }

    def _answered(self) -> set[str]:
        """What the caller has already told her on this call (the topics of _GAVE; a firm's name to her who-do-you-use
        question counts as 'who they use')."""
        got = set()
        for t in self._fresh():
            if t["who"] != "them":
                continue
            text = str(t.get("text") or "")
            got |= {k for k, rx in self._GAVE if rx.search(text)}
            if self._firm_answer(t):
                got |= {"who they use", "whether they use contractors"}
        return got

    def _reasks(self, words: str, answered: set[str]) -> str | None:
        """The topic her question asks for that they already gave, or None."""
        if "?" not in str(words or ""):
            return None
        return next((k for k in sorted(answered) if self._ASKS_AGAIN[k].search(words)), None)

    def _drop_why(self, words: str, clarified: bool, unclear: bool, callers, company, given=(), check_ok=True,
                  asked=(), why_us=False, said: str = "") -> str | None:
        """BRAIN4 (Ray's call 13): why a model sentence is not said, or None. BRAIN5 (call 14): a check once the
        call's checks are used up, a question already asked, a question back to 'why should I add you?'."""
        if script.blames_line(words) and not self.line_poor:
            return "line excuse"
        if script.self_talk(words):                      # BRAIN6 (call 15): 'I think I'm going round in circles'
            return "talk about herself"
        if (self._time_ask(words) and self._said_yes_to_time()) or \
                (self._now_check(words) and self._time_asked()):   # SARAH-FLOW (#23): one time check a call
            return "asked for time again"                # BRAIN6 (call 15): they said 'yeah, sure' already
        if self._time_ask(words) and script.asks_reason(said) and self._switch("reason_answer", "robot"):
            return "asked for time again"                # teach-2: they asked what it's about - the reason is the answer
        detail = script.unasked_detail(words, said)      # COMPANY-FACTS: company no. / insurance amounts / review
        if detail:                                       # numbers only when they asked
            return detail
        if clarified and script.asks_to_clarify(words):
            return "asked again"
        if script.is_check(words) and (not check_ok or clarified):
            return "check budget used"
        if not script.is_check(words) and any(script.same_question(words, q) for q in asked) and not (
                script.asks_email_address(words) and (self._email_follow_through(said, asked) or
                                                      self._second_address_ok(said))):   # SARAH-OBJECTIONS 1/5
            return "asked before"                        # (checks have their own budget)
        topic = self._reasks(words, self._answered())   # SARAH-FLOW lesson 5: never asks what they already told her
        if topic:
            return f"already answered: {topic}"
        if why_us and script.question_intents(words) & {"who they use", "how the list works"}:
            return "a question back to 'why should I add you?'"
        if (clarified or unclear) and script.offers_call_back(words):
            return "call-back over a missed word"
        if script.hands_back(words):                     # SARAH-PITCH (Ray's #22: 'Why are you asking me what you'd
            return "handed the call back"                # like to know? You should be pitching to me.')
        if script.presses_for_firm(words):
            return "pressed for a firm"
        if script.names_other_firm(words, callers, company, given):
            return "said a firm's name back"
        return None

    def _move_on(self, clarified: bool, callers, company, unclear: bool, check_ok: bool = True, asked=(),
                 why_us: bool = False, sty=None, said: str = "", extra: str = "") -> list[str]:
        """BRAIN4: every sentence of her reply was dropped (asked again, blamed the line, pressed for a firm): the
        model once more, told to move on - its sentences through the same checks, up to its question. [] if none."""
        done = sorted({i for q in asked for i in script.question_intents(q)} - {"a good time"})
        note = ("You already asked once what they said: don't ask again. Say 'Okay, thanks.' and ask one question that "
                "moves on: would they be open to adding us to their contractor list, who handles that, or an email for "
                "our details." if clarified or not check_ok else
                "If you didn't catch something, say only 'Sorry, I didn't catch that.' and ask once. Never repeat or "
                "check a firm's name; if they use several firms, ask if they'd be open to adding us to their list.")
        if extra:                                        # SARAH-FLOW (#23): what this re-ask is for
            note = extra
        if self._pitch_coach():                          # SARAH-PITCH (Ray's #22): she leads, never hands it back
            hooks = sum(1 for q in asked if script.is_hook_question(q))
            note += (" Lead the call - never hand it back ('what would you like to know?'): ask about a problem their "
                     f"kind of firm often has, like '{script.pain_hook(self.firm_type(), hooks)[1]}', or the ask.")
        if done:
            note += (" Already asked on this call (never again): " + ", ".join(done) + ". If nothing is left to ask, "
                     "add [END].")
        try:
            out = self.llm(self._system(), self._prompt() + "\nNote: " + note + " Never mention the line or offer "
                           "to call back.")
            text = out if isinstance(out, str) else "".join(p for p in out if p)
        except Exception:                                # noqa: BLE001 - the usual fallback then
            return []
        said_now, n = [], 0
        sentences, rest = naturalness.split_sentences(naturalness.strip_tags(text))
        self._move_on_ended = False
        self._move_on_client = False
        for snt in sentences + ([rest.strip()] if rest.strip() else []):
            if script.ends(snt):
                self._move_on_ended = True                # BRAIN5: nothing left to ask - the close follows
                break
            words, why = script.check_reply(snt, company, facts=script.facts_on(self.ctx.limits), persona=self.persona(),
                                            clause_drop=self._switch("clause_drop", "robot"))   # SARAH-QA
            if why == "client named":                    # SARAH-FLOW: a client's name dropped here never ends the
                self._move_on_client = True              # call (hear_stream)
            if why or not words:
                continue
            words = script.drop_unclear_name(words, callers)
            if self._drop_why(words, clarified, unclear, callers, company, script.names_given(callers),
                              check_ok, asked, why_us, said):
                continue
            if script.LIFE_CLAIM.search(words):          # HUMAN2: moving on is business - no persona detail here
                continue
            if script.recap(words) and self._confirmed_her(said):   # SARAH-FLOW (#18): never says back a yes
                continue
            if self._intro_heard() and not script.who_confused(said):
                words = script.drop_intro(words)         # SARAH-FLOW (#18): never her intro again
                if not words:
                    continue
            if not said_now:                             # BRAIN5: the same first-sentence rules as her reply
                words = script.unasked_sure(script.calm_reaction(words, said, unclear), said)
                if not words:
                    continue
            if sty is not None:
                words = sty.sentence(words, None)[0]     # STYLE: contractions, plain words, fresh reactions
            said_now.append(words)
            n += len(words.split())
            if words.rstrip().endswith("?") or len(said_now) >= 2 or n >= script.turn_max_words(self.ctx.limits):
                break
        return said_now

    def _surely_misheard(self, entry: dict | None) -> bool:
        """For the hard guards: the hearing said 'unsure', or script.surely_misheard (SARAH-FLOW: never a firm's name
        given as their answer, #19)."""
        return bool(entry and not self._firm_answer(entry) and not self._hesitates(entry.get("text")) and
                    (entry.get("note") == "unsure" or
                               script.surely_misheard(entry.get("text"), self._asked_to_repeat(),
                                                      self._her_last(entry), entry.get("heard"))))

    # ---------------------------------------------------------------- SEASONAL HOOK (Ray 17 Dec 16:53 UK)
    def _month(self) -> int:
        """The month in London (the seasonal line's month)."""
        try:
            from zoneinfo import ZoneInfo
            return datetime.now(ZoneInfo("Europe/London")).month
        except Exception:                                # noqa: BLE001
            return datetime.now(timezone.utc).month

    def _seasonal_line(self) -> str:
        """This call's seasonal line: the housing providers' one for a housing association / council (its list row),
        else the month's; '' when there is none (limits voice.seasonal)."""
        r = self.row
        housing = script.is_housing(r["what_they_do"] if r is not None and "what_they_do" in r.keys() else "",
                                    r["company"] if r is not None else "")
        return script.seasonal_line(self.ctx.limits, self._month(), housing)

    def _seasonal_ok(self, said: str) -> bool:
        """The seasonal line may be said this turn: there is one, it hasn't been said on this call, they're not
        closing / busy / unclear, it's a good time, and their words open the door (what we do, a related job, why
        us). Never the opening (that is code / the opening task, never this)."""
        line = self._seasonal_line()
        if not line or any(t["who"] == "ai" and script.is_seasonal(t.get("text"), line) for t in self.transcript):
            return False
        last = self._last_said()
        if last is None or self._wrap_up(last) or self._unclear(last) or style.caller_busy(said):
            return False
        return self._time_ok() and script.seasonal_fits(said)

    def _notes(self) -> list[str]:
        """BRAIN 17 Dec (Ray: 'she decides everything herself'): what the code knows about the caller's last words,
        told to the model plainly - so she checks instead of guessing, and never takes a yes nobody gave."""
        last = self._last_said()
        if last is None:
            return []
        said = str(last.get("text") or "")
        notes = []
        hello = self._smalltalk_on()                     # SARAH-SMALLTALK: 'how are you?' answered like people do
        hay = hello and social.greeting_q(said)
        hay_wait = hay and not social.real_question(said) and not social.says_how(said) and not self._asked_how()
        if self._seasonal_ok(said):                      # SEASONAL (Ray 16:53 UK): once a call, where it fits
            notes.append("If it fits here, you may say this once on the call, in your own words with the same meaning "
                         f"(no times, no prices): \"{self._seasonal_line()}\"")
        coach_why = self._pitch_coach() and self._switch("persuade_tips", True) and self._time_ok() and \
            not self._wrap_up(last)                      # SARAH-PITCH (Ray's #20): the coach's why-us note instead
        if script.asks_why_us(said) and not coach_why:   # BRAIN5/6 (calls 14, 15: 'why should I / what's the benefit')
            notes.append("They asked why us / what's the benefit: answer with two concrete points in plain words (over "
                         "thirty thousand jobs; 24/7 including Christmas with no extra charge; we move fast once a job's "
                         "quoted and approved; a 12-month warranty; photos and a report on every job; one firm for most "
                         "repairs), then ONE light question about their situation, like 'What's hardest to get covered "
                         "for you at the moment?' Not the list ask again.")
        coach = self._pitch_coach()                      # SARAH-PITCH: sell like a top salesperson (voice.pitch_coach)
        if script.asks_reason(said) and self._switch("reason_answer", "robot") and self.briefed():   # teach-2: the
            hooks = sum(1 for q in self._asked_questions() if script.is_hook_question(q))   # reason first, never her
            notes.append(script.reason_note(said, script.pain_hook(self.firm_type(), hooks)[1] if coach else None))
        concerns = []
        if self._switch("answer_tips", True) and not script.asks_why_us(said):   # SARAH-STYLE: their worry ->
            concerns = script.concern_notes(said, script.facts_on(self.ctx.limits))  # the approved facts that answer it
            notes += concerns
        if self._switch("persuade_tips", True) and self._time_ok() and not self._wrap_up(last) and not hay_wait:
            step = script.next_step_note(said, self._email_taken())   # SARAH-STYLE: the small step, never a push
            if coach:                                    # SARAH-PITCH: pitch, proof, backup, the ask (step inside)
                straight = script.straight_note(said)    # 9/: 'where do you cover?' / 'what trades?' - the whole
                more = ([straight] if straight else []) + self._coach_notes(said, bool(concerns), step)   # answer
                if any(n.startswith("They've told you about their problem") for n in more):
                    notes = [n for n in notes if n not in concerns]   # ray22: the tie carries the proof for it
                elif straight:                           # 9/: the straight answer replaces the same topic's note
                    notes = [n for n in notes if not n.startswith(("They raised areas", "They raised the work we do"))]
                notes += more
            else:
                notes += self._pitch_notes(said)         # Ray's call #19: the pitch first, then one question
                if step:
                    notes.append(step)
        if coach and any(n.startswith(script.FOCUS_NOTES) for n in notes):   # SARAH-PITCH 9/: the pitch / hook /
            notes = [n for n in notes if not n.startswith("If it fits here, you may say this once")]   # why-us turn
        elif coach and any(n.startswith(script.ROOMY_NOTES) for n in notes) and \
                any(n.startswith("If it fits here, you may say this once") for n in notes):   # keeps one focus; the
            notes.append(script.SEASONAL_AS_PROOF)       # seasonal line is offered on the next turn it fits, as the
                                                         # proof (the lead: Ray's line still said once)
        if script.confused(said) and not (coach and any(n.startswith(script.ROOMY_NOTES) for n in notes)):   # BRAIN6
            notes.append("They're not sure what this is about: say simply what we do, like 'We fix things in blocks of "
                         "flats: leaks, damp, doors, electrics, that kind of thing, for managing agents.', then one "
                         "simple question. Never talk about yourself or how you're explaining.")
        if self._checks_used() >= script.CHECKS_PER_CALL:   # BRAIN5: at most two checks a call
            notes.append("You've checked what they meant twice already on this call: never again. Take their words at "
                         "face value, or ask for an email for our details, or add [END].")
        asked = sorted({i for q in self._asked_questions() for i in script.question_intents(q)} - {"a good time"})
        if self._email_follow_through(said):             # SARAH-STYLE (robot #178 T9): she offered an email, they
            asked = [i for i in asked if i != "an email"]    # said yes - the address is the next question, not a repeat
            notes.append("They've said yes to an email: ask, in a few words, for the best address to send it to.")
        elif self._switch("objection_tips", "robot"):    # SARAH-OBJECTIONS 1: 'send me something in writing' -> yes,
            send = script.send_notes(said, self._address_asks(), self._email_taken())   # then the address, never a
            if script.SEND_AGAIN_NOTE in send:           # promise with nowhere to send it; they ask again with no
                asked = [i for i in asked if i != "an email"]   # address given -> once more, with the reason
            notes += send
        if asked:
            notes.append("Already asked on this call (never ask again): " + ", ".join(asked) + ".")
        told = sorted(self._answered())                 # SARAH-FLOW lesson 5
        if told:
            notes.append("They've already told you " + ", ".join(told) + ": never ask about that again - build on "
                         "what they said.")
        if self._clarified_recently():                   # BRAIN4 (call 13: she asked four times running)
            notes.append("You already asked once what they said: don't ask again and don't mention the line. 'Okay, "
                         "thanks.' and move on to what you need (would they be open to adding us to their contractor "
                         "list, who handles that, or an email for our details). Never offer to call back over a word "
                         "you missed.")
        elif self._unclear(last):
            notes.append(f"Their last words (\"{said[:80]}\") may be misheard on the phone line or don't fit what you "
                         "said. If they don't clearly answer what you just said, don't guess and don't carry on: ask "
                         "what they said, briefly, once.")
        if self._wrap_up(last):
            notes.append(f"They may be wrapping up (\"{said[:60]}\"). Don't pitch and don't ask about contractors: "
                         "at most check in a few words whether to leave it there, or add [END] if they're done.")
        # SARAH-FLOW 17 Dec (robot calls #175, #203, #205, #212): a caller who can't talk is let go, kindly and fast
        if script.cant_talk(said):
            notes.append("They can't talk now. Don't pitch, don't say what we do, and never 'I'll be quick' or 'it's "
                         "just a quick one'. One short, kind sentence: ask if there's a better time to try them, or an "
                         "email for our details. Nothing else.")
        elif self._after_busy() and not script.still_listening(said):
            notes.append("They told you they can't talk now: answer this in a few words (no pitch, no new question) and "
                         "add [END]. The close follows.")
        if script.who_confused(said) and self._who_again():  # SARAH-FLOW (#189, #195)
            notes.append("They asked again who's calling or what this is, straight after you said who you are. Don't "
                         "say that line again: in one short, plain sentence say why you're calling (getting ConstFix on "
                         "their contractor list for repairs), then one simple question.")
        if script.cant_hear(said):
            notes.append("They can't hear you well: fewer, simpler words. Don't spell anything out.")
        if self._desc_said() and (script.confused(said) or re.search(
                r"(?i)\bwhat(?:'s| is) (?:this|the|this call|it) (?:call )?(?:is )?about\b|\bwhat (?:is )?(?:this|the) call\b|"
                r"\bwhat do you (?:want|mean)\b", said)):  # SARAH-FLOW (Ray's test call #23 T26, T32)
            notes.append("They still don't know what this is about. You've already said what we are, so never say "
                         "'a London repairs and maintenance firm' again: give a new, fuller answer in two short "
                         "sentences - what we'd do for them (a backup for leaks, damp, doors and the like when their usual "
                         "firm can't get out) and why you rang (to get ConstFix on their approved contractor list).")
        if self._time_asked() and not (script.cant_talk(said) or self._after_busy()):
            notes.append("You've already checked the time once on this call: never ask again if now's okay.")
        if self._hesitates(said) and not script.weak_answer(said) and not script.clear_yes(said):   # SARAH-FLOW
            # (teacher #1: 'Okay, waiting.' - never a plain 'Yes, go on.', the opening's answer)
            notes.append("They're waiting for you to go on: carry on, in one or two short sentences, with what you "
                         "were saying (or why you rang). Don't check what they said and don't wrap up.")
        if getattr(self, "_close_talk", False):        # SARAH-FLOW (Ray's test call #20)
            notes.append("You'd started your goodbye and they spoke over it: answer what they said in one or two "
                         "short sentences. Don't repeat our email, the goodbye or anything you've said already.")
        if getattr(self, "_end_after", False):
            notes.append("This is the last thing before you wrap up: answer it in one or two short sentences. The "
                         "close follows by itself - don't say goodbye or our email.")
        if self._switch("gatekeeper", True):             # SARAH-GATEKEEPER (robot #307): the front desk
            desk = gatekeeper.desk_note(said, self._email_taken(), "an email" in {   # GATEKEEPER 6: never twice
                i for q in self._asked_questions() for i in script.question_intents(q)})
            if desk:
                notes.append(desk)
            elif gatekeeper.back_from_hold(self.transcript):   # GATEKEEPER 6 (robot #367): back from the hold
                notes.append(gatekeeper.BACK_NOTE)
            moved = gatekeeper.transfer_note(self.transcript)   # put through to someone new: a fresh short intro
            if moved:
                notes.append(moved)
            why = None if script.who_confused(said) else gatekeeper.regarding_note(said)   # 'And what's it
            if why:                                                                       # regarding?'
                notes.append(why)
        if script.greeted_her(said) and self._intro_heard():   # SARAH-FLOW (Ray's test call #18)
            notes.append("They've just greeted you by name, so they know who you are: don't say your name or ConstFix "
                         "again, and no 'Got it'." + ("" if hay else " A quick 'Hi!', then why you're calling in one "
                                                                     "line."))
        if self._firm_answer(last):                      # SARAH-FLOW (Ray's test call #19)
            notes.append("They told you the firm they use: that's their answer. Don't ask them to repeat it, don't say "
                         "the name back and say nothing about that firm. Move on: do they ever need a backup, or how do "
                         "new firms get added?")
        if self._confirmed_her(said):
            notes.append("They've confirmed it: don't say it back to them or check it again. Move straight on to your "
                         "next question.")
        her = self.transcript[-1] if self.transcript and self.transcript[-1]["who"] == "ai" else None
        if her is not None and str(her.get("note") or "").startswith("gas / boilers: Ray's line, then"):
            notes.append("You've just said Ray's gas line (above). Don't mention gas, boilers or heating again: answer "
                         "only the rest of what they said, in one short sentence.")
        elif script.gas_aside(said) or (script.gas_recap(said) and self._gas_said()):   # SARAH-FLOW (#206-#218)
            notes.append("They mentioned a boiler or gas of their own in passing, not asking us to do it: be kind in a "
                         "few words if it fits, and don't mention gas, boilers or heating yourself." if
                         script.gas_aside(said) else
                         "You've already said we don't do gas or boiler work: don't say that line again. If they ask "
                         "again, confirm in a few words that we don't do gas or boilers, then answer the rest.")
        if self._social_on():                            # HUMAN2: their mood, small talk, a personal question
            st = self._social_state()
            side = self._side_stage(said) if hello else 0      # SARAH-SMALLTALK lesson 6: chat, then back
            notes += social.notes(said, st["small_talk"], st["laughed"], st["cheered"], smalltalk=hello,
                                  side_stage=side)
            if hello and side != 1 and (social.small_talk(said) or social.mood(said) in ("joking", "stressed",
                                                                                          "happy", "sad")
                                        or (social.personal(said) and not hay)):
                notes.append(social.ONE_ASK_NOTE)        # SARAH-SMALLTALK (Teacher's #14, robot #288)
            if hay:                                      # SARAH-SMALLTALK: a short answer, asked back once, then stop
                notes.append(social.greeting_note(said, self._asked_how(), self._time_ok()))
            elif hello and self._answering_her_how(last) and social.after_greeting_note(said):
                notes.append(social.after_greeting_note(said))
        if self._switch("mood", "robot"):                # SARAH-MOOD: their mood from their words and turn lengths
            md = self._mood()                            # (a pitch turn's own note wins over 'curt' / 'chatty')
            if md.note and not (md.mood in ("curt", "chatty") and
                                any(str(n).startswith(script.ROOMY_NOTES) for n in notes)):
                notes.append(md.note)
        if not self._time_ok() and not hay:
            notes.append("They haven't clearly said now's a good time" +
                         (f" ('{said[:40]}' is not a yes)" if script.weak_answer(said) else "") +
                         ". No 'Brilliant' and no pitch yet: answer what they said; at most say in a few words what "
                         "it's about, and check now's alright.")
        if self._switch("objection_tips", "robot"):      # SARAH-OBJECTIONS 3 (robot #277 'are you on Fixflo or
            earlier = [str(t.get("text") or "") for t in self.transcript[:-1] if t["who"] == "them"]   # Arthur?' x4,
            notes = script.question_notes(said, script.facts_on(self.ctx.limits), earlier,   # #272 'CIS registered?'):
                                          answered=any(str(n).startswith("They raised ") for n in notes)) + notes
        send = [n for n in notes if n in (script.SEND_NOTE, script.SEND_AGAIN_NOTE, script.ELSEWHERE_NOTE)]
        if send:                                         # SARAH-OBJECTIONS 1: 'send it' / 'not giving a direct email'
            notes = [n for n in notes if n in send or not script.push_note(n)]   # is not a moment to pitch
        if self._switch("objection_tips", "robot") and script.asks_why_email(said):   # SARAH-OBJECTIONS 8 (Ray's
            notes = [n for n in notes if not script.push_note(n)] + [script.EMAIL_WHY_NOTE]   # #20-#22): why first
        if self._switch("objection_tips", "robot") and self._second_no(said):   # SARAH-OBJECTIONS 2: one try after a
            notes = [script.LET_GO_NOTE] + [n for n in notes if not script.push_note(n)]   # pushback, then a second
        elif self._switch("objection_tips", "robot") and script.soft_no(said) and self._time_ok() and \
                not self._email_taken():                 # no is let go. 4: the first polite no -> agree, one true
            notes = [n for n in notes if not script.push_note(n)] + \
                [script.first_no_note(script.facts_on(self.ctx.limits))]   # reason, one easy ask (never the pitch)
        elif self._switch("objection_tips", "robot") and self._time_ok() and script.doubts_or_lost(said) and \
                not send:                                # 5 (Ray's #22 / #23): doubt or 'what's this about?' -> the
            kind = script.doubts_or_lost(said)           # plain, confident why-us and one clear ask, no apology.
            notes = [n for n in notes if not n.startswith("They're not sure what this is about")]
            if any(script.push_note(n) or n.startswith("They still don't know what this is about") for n in notes):
                notes.append(script.steady_note(kind))   # SARAH-PITCH's pitch / SARAH-FLOW's fuller answer leads:
            else:                                        # the manner and the one clear ask only
                notes.append(script.confident_note(kind, script.facts_on(self.ctx.limits),
                                                   ask=self._clear_ask_ok(said) or self._address_unanswered(),
                                                   described=self._desc_said()))
        if self._switch("objection_tips", "robot"):      # SARAH-OBJECTIONS 7 (teacher's #6, Ray's #20-#23): answer
            what = script.asked_kind(said)               # what was asked; no fact nobody asked for
            note = script.answer_what_was_asked_note(what)
            if note and what == "meta":                  # about the call itself: no pitch / proof note either
                notes = [n for n in notes if not script.push_note(n)] + [note]
            elif note:
                notes.append(note)
        return notes

    def _wrap_up(self, entry: dict | None) -> bool:
        """BRAIN2 (robot calls #12, #15, #16: 'Okay, that's fine. Thanks.' got more pitch): their line is only 'okay,
        thanks' after she has talked (not straight after her opening / 'have you got two minutes?')."""
        if not entry or entry.get("who") != "them" or not script.wrapping_up(entry.get("text")):
            return False
        if self._smalltalk_on() and self._answering_her_how(entry) and social.says_how(entry.get("text")):
            return False                                 # SARAH-SMALLTALK: 'Fine, thanks.' answers her 'and you?'
        i = next((i for i in range(len(self.transcript) - 1, -1, -1) if self.transcript[i] is entry), None)
        before = next((t for t in reversed(self.transcript[:i or 0]) if t["who"] == "ai"), None)
        if before is None:
            return False
        return not str(before.get("note") or "").startswith(("team briefed", "virtual assistant", "opening"))

    def wrapped_up(self) -> bool:
        """The caller's last words were a wrap-up and she has answered them (her check): silence now means they've
        gone - the close, not 'still there?' (agent.still_there). SARAH-FLOW: the same after 'I can't talk now' and
        her one question (robot calls #175, #205: 'still there?' twice, then the caller gone with no close)."""
        last = self._last_said()
        if last is None or self.transcript[-1] is last or self.transcript[-1].get("who") != "ai":
            return False
        return self._wrap_up(last) or self.busy_wrapped()

    def busy_wrapped(self) -> bool:
        """SARAH-FLOW: their last words were 'I can't talk now' and she has answered (agent: the silence close starts
        with 'I'll let you go.')."""
        last = self._last_said()
        if last is None or self.transcript[-1] is last or self.transcript[-1].get("who") != "ai":
            return False
        return script.cant_talk(last.get("text"))

    def _busy_again(self, said: str) -> bool:
        """SARAH-FLOW (#203): they can't talk, and they had said so before, with her answer in between."""
        if not script.cant_talk(said):
            return False
        them = [i for i, t in enumerate(self.transcript) if t["who"] == "them"]
        return any(script.cant_talk(self.transcript[i].get("text")) and
                   any(t["who"] == "ai" for t in self.transcript[i + 1:them[-1]]) for i in them[:-1])

    def _after_busy(self) -> bool:
        """SARAH-FLOW: the caller line before their last one was 'I can't talk now' (she has asked her one question)."""
        them = [t for t in self.transcript if t["who"] == "them"]
        return len(them) >= 2 and script.cant_talk(them[-2].get("text"))

    def _unheard_streak(self) -> int:
        """SARAH-FLOW (#189, #198): their last turns running that didn't get her words ('Sorry, what?', 'who's this?',
        'the line's rubbish')."""
        n = 0
        for t in reversed(self.transcript):
            if t["who"] != "them":
                continue
            if not script.didnt_get_her(t.get("text")):
                break
            n += 1
        return n

    def _who_again(self) -> bool:
        """SARAH-FLOW (#189, #195): her last line was the who line ('It's Sarah from ConstFix, ...') - asked again, she
        never says it a second time running."""
        last = next((t for t in reversed(self.transcript) if t["who"] == "ai"), None)
        return bool(last and str(last.get("note") or "").startswith("asked who is calling"))

    def _intro_heard(self) -> bool:
        """SARAH-FLOW (Ray's test call #18): who she is has reached them - a line of hers with Sarah + ConstFix that
        wasn't cut before her name, or they said 'Sarah' themselves ('Hi. Hi, Sarah.')."""
        for t in self.transcript:
            text = str(t.get("text") or "")
            if t["who"] == "them" and re.search(r"(?i)\bsarah\b", text):
                return True
            if t["who"] == "ai" and re.search(r"(?i)\bsarah\b", text) and re.search(r"(?i)\bconst\s?fix\b", text):
                if "interrupted" not in str(t.get("note") or "") or \
                        re.search(r"(?i)\bsarah\b", str(t.get("heard_upto") or "")):
                    return True
        return False

    def _confirmed_her(self, said: str) -> bool:
        """SARAH-FLOW (#18: 'Yeah, I did.' / 'Yes, I do.'): a yes to her check or her saying-back."""
        last = next((t for t in reversed(self.transcript) if t["who"] == "ai"), None)
        txt = str((last or {}).get("text") or "")
        return script.confirms(said) and (script.is_check(txt) or any(
            script.recap(x) for x in re.split(r"(?<=[.?!])\s+", txt)))

    def _fallback_last(self) -> bool:
        """SARAH-FLOW: her last line ended with the stock 'The team will confirm that for you.'"""
        last = next((t for t in reversed(self.transcript) if t["who"] == "ai"), None)
        return bool(last) and str(last.get("text") or "").rstrip().endswith(script.FALLBACK)

    def _talks_on(self, said: str) -> bool:
        """SARAH-FLOW (#20): after her close they ask something or say more - not a goodbye, not 'what was the
        email?' / the address, not an opt-out."""
        t = " ".join(str(said or "").split())
        if not t or script.says_goodbye(t) or script.asks_repeat(t) or script.asks_address(t) or script.wants_out(t):
            return False
        if self._restart_ask(t):                         # SARAH-FLOW (#21): 'start again' after the close
            return True
        if "?" not in t and gatekeeper.offers_message(t) and self._switch("gatekeeper", True):
            return False                                 # GATEKEEPER 7: 'Okay, I'll pass that on.' after her close
        return "?" in t or script.asks_question(t) or len(re.findall(r"[a-z']+", t.lower())) >= 5

    _TRAILING = re.compile(r"(?i)(?:\.\.\.|\u2026|-|\b(?:has|have|had|is|are|was|were|the|a|an|to|of|and|or|but|what|which|"
                           r"so|with|for|about|if|that|your|my|our|do|does|can|could|would|will),?)\s*$")

    def _unfinished(self, said: str) -> bool:
        """'Okay. What has...' / 'I said, um-' - cut off mid-sentence (they are still talking)."""
        return bool(self._TRAILING.search(str(said or "").strip()))

    _HESITATION = re.compile(
        r"(?i)^\W*(?:(?:okay|ok|right|yeah|yes|so|well|and|um+|uh+|er+m?|hmm+|mm+|oh)\W+)*(?:(?:i'?m |we'?re )?(?:waiting|"
        r"listening|still here|here)|go on|carry on|keep going|here you (?:have|go|are)|and then|so then|then|and|so|"
        r"um+|uh+|er+m?|hmm+|mm+|well)\W*$")

    def _hesitates(self, said: str | None) -> bool:
        """SARAH-FLOW (teacher's sweep #1; Ray's #23 T30 'Here you have.', #21 T27 'Okay, waiting.'): a hesitation or
        'go on' - they are waiting for her, never ending the call."""
        t = " ".join(str(said or "").split())
        return bool(t) and (bool(self._HESITATION.match(t)) or self._unfinished(t) or (script.weak_answer(t) and
                                                                                        not script.says_goodbye(t)))

    def _close_said(self) -> bool:
        """Her close was said on this call (whole or cut)."""
        return any(t["who"] == "ai" and str(t.get("note") or "").startswith(("close", "interrupted close"))
                   for t in self.transcript)

    def close_heard(self) -> bool:
        """SARAH-FLOW (#20): the close's opt-out offer has reached them - a whole close, or a cut one heard past the
        offer. Then a later ending is a plain 'Goodbye.', never the close again."""
        for t in self.transcript:
            note = str(t.get("note") or "")
            if t["who"] != "ai":
                continue
            if note == "interrupted close" and script.opt_out_offered(t.get("heard_upto")):
                return True
            if note.startswith("close") and note != "close: they asked for our address":
                return True
        return False

    _RESTART = re.compile(
        r"(?i)\b(?:let'?s|let us|can you|could you|please|just|you need to|i want you to|so|we'?ll|shall we|now)\s+"
        r"(?:\w+\s+)?(?:start|begin|try|do|run)\s+(?:(?:it|this|that|the call|the conversation|everything|all|the whole "
        r"(?:thing|call))\s+)?(?:all\s+)?(?:over|again|from (?:the )?(?:start|beginning|top|scratch))\b|"
        r"\bgo back (?:all the way|to (?:the )?(?:start|beginning|top)|to how we started)\b|\b(?:at|from) the "
        r"(?:start|beginning) again\b|\bintroduce yourself (?:first|again|properly)\b|\bwaiting for you to start\b|"
        r"\brestart (?:the call|it|everything|again|properly|from)\b|\bstart the (?:call|conversation) (?:again|over)\b|"
        r"\bfrom the top\b")

    def _restart_ask(self, said: str) -> bool:
        """'Let's start everything over', 'Go back all the way, introduce yourself first', 'I'm waiting for you to
        start' - they want the call from the beginning (never 'we'd have to start again with a new firm')."""
        return bool(self._RESTART.search(" ".join(str(said or "").split())))

    def _restart(self, said: str) -> tuple[str, bool]:
        """SARAH-FLOW (Ray's test calls #21 T17-T29, #23): a real restart - the same opening as the first one (briefed:
        exactly as the briefed gate gave it, no assistant line; not briefed: its opening with the AI disclosure,
        unchanged), then the normal flow with the turn count and the flow's state (time check, questions, what was
        said) counted from here. Persona, AI-disclosure, opt-out and close state are never reset. An AI question in
        the same breath is answered truthfully first."""
        text = self.opening_text or script.opening(self.briefed())
        if script.asks_if_human(said):
            text = f"{script.disclosure_for(said)} {text}"
        note = ("team briefed (Ray): no assistant line" if self.briefed() else "virtual assistant said") + \
            "; restart (they asked to start again)"
        self._restart_at = len(self.transcript)
        self.turns = 0
        self._say("ai", text, note=note)
        self._first_turn_safe()                          # LATENCY3: as for the first opening
        return text, False

    def _fresh(self) -> list[dict]:
        """The transcript since the last restart (all of it if none) - what the flow's own state counts."""
        return self.transcript[getattr(self, "_restart_at", 0) or 0:]

    def _gas_said(self) -> bool:
        """SARAH-FLOW (#206, #208: three times in a call): Ray's gas line was said on this call already."""
        return any(t["who"] == "ai" and script.GAS_LINE in str(t.get("text") or "") for t in self.transcript)

    def _caller_lines(self) -> list[str]:
        return [str(t.get("text") or "") for t in self.transcript if t["who"] == "them"]

    def _mood(self) -> moodread.Reading:
        """SARAH-MOOD: the caller's mood (their words and how long their turns are) - her length, pace and warmth
        follow it (mood.py; limits voice.mood, robot calls only by default)."""
        return moodread.read(self._caller_lines(), [str(t.get("text") or "") for t in self.transcript
                                                    if t["who"] == "ai"])

    def _prompt(self) -> str:
        lines = [x for x in (self._line(t) for t in self._fresh()[-20:]) if x]   # SARAH-FLOW: since a restart
        notes = self._notes()
        return ("The call so far:\n" + "\n".join(lines) + "\n\n" +
                ("".join(f"Note: {n}\n" for n in notes)) +
                "Write the assistant's next words only: answer what they actually said, in one short sentence and at "
                "most one question.")

    def _noted(self, prefix: str) -> bool:
        return any(t["who"] == "ai" and str(t.get("note") or "").startswith(prefix) for t in self.transcript)

    def _closing(self) -> bool:
        """The close (contact details + 'if you'd rather we didn't call again, just say') was the last thing said."""
        last = next((t for t in reversed(self.transcript) if t["who"] == "ai"), None)
        return bool(last and str(last.get("note") or "").startswith("close"))

    def _close(self, before: str = "") -> tuple[str, bool]:
        """PECR reg 24: before hanging up - also on 'not interested' - who we are, how to reach us, the opt-out offer;
        then one more turn to hear 'don't call' (-> do-not-call) or anything else (-> goodbye)."""
        close = script.close(self.ctx.limits, thanked=script.thanks_in(before))   # BRAIN2: never thanks twice
        text = " ".join(x for x in (before, close) if x)
        self._say("ai", text, note="close: contact details + opt-out offer")
        self.closed_at = self.clock()
        return text, False

    def _close_said_bye(self) -> bool:
        last = next((t for t in reversed(self.transcript) if t["who"] == "ai"
                     and str(t.get("note") or "").startswith(("close", "interrupted close"))
                     and t.get("note") != "close: they asked for our address"), None)
        return bool(last and script.says_bye_already(last.get("text")))

    def tick(self) -> tuple[str, bool] | None:
        """Called about once a second by the transport while the line is open: the call-length cap (the close by
        CLOSE_AT_S, hang up by MAX_CALL_S) and CLOSE_SILENCE_S of silence after the close -> 'Goodbye.' + hang up.
        None = nothing to say now."""
        if self.done:
            return None
        now = self.clock()
        if self._closing():
            if self.closed_at is None:
                self.closed_at = now
            bye_said = self._close_said_bye()            # BRAIN2: 'Thanks, bye.' said - the line goes down silently
            if now - self.closed_at >= CLOSE_SILENCE_S or now - self.t_start >= MAX_CALL_S + CLOSE_SILENCE_S:
                if bye_said:
                    self._end("talked" if self.turns else "no_conversation")
                    return "", True
                self._say("ai", script.GOODBYE, note="silence after the close: hung up")
                self._end("talked" if self.turns else "no_conversation")
                return script.GOODBYE, True
            return None
        if now - self.t_start >= MAX_CALL_S:             # never reached in practice (the close comes at CLOSE_AT_S)
            text = script.GOODBYE if self.close_heard() else script.close_and_bye(self.ctx.limits)   # SARAH-FLOW
            self._say("ai", text, note="call length cap: close + goodbye")
            self._end("talked" if self.turns else "no_conversation")
            return text, True
        if now - self.t_start >= CLOSE_AT_S and not self._close_said():   # SARAH-FLOW (#20): once a call
            return self._close()
        return None

    def _store_email(self, email: str, kind: str) -> None:
        """The contractors' address for the hand-off (live database only; never an event or a log line)."""
        self.ctx.db.execute("UPDATE voice_calls SET email_given=?, email_kind=? WHERE id=?",
                            (email[:120], kind, self.call_id))

    def _email(self, said: str) -> tuple[str, bool] | None:
        """Ray 23:19: a company / role address only; free-mail never; a named person's address -> one ask for a role
        address, then kept for the email lane's director check (hand-off) before anyone emails it."""
        email = script.email_in(said)
        if not email:
            return None
        return self._take_email(email)

    def _take_email(self, email: str) -> tuple[str, bool]:
        """An address heard (or put together from a spelled domain): the free-mail / named-address rules, then read
        back."""
        kind = script.email_kind(email)
        if kind == "freemail":
            self._say("ai", script.EMAIL_FREEMAIL, note="email: free-mail refused")
            return script.EMAIL_FREEMAIL, False
        if kind == "bad":
            self._say("ai", script.EMAIL_UNCLEAR, note="email: not a usable address")
            return script.EMAIL_UNCLEAR, False
        if kind == "person" and not self._noted("email: named address"):
            self._store_email(email, "person")
            self._say("ai", script.EMAIL_ROLE_ASK, note="email: named address - asked for a company address")
            return script.EMAIL_ROLE_ASK, False
        self._store_email(email, kind)                  # Ray 10:27: a personal WORK address after one ask: taken
        return self._read_back(email)

    def _read_back(self, email: str) -> tuple[str, bool]:
        """SALES 2.23: the address said back once before the close (only the address is kept - never a name)."""
        text = script.read_back(email)
        self._say("ai", text, note="email: read back")
        return text, False

    def _robot_or_test(self) -> bool:
        """TESTPHONE-SWITCHES 18 Dec (Ray's call #23: the night's 'robot' lessons never reached his own test calls, so
        he heard 'Got it', the sorry-run and the re-opening that were already fixed on robot calls): a 'robot' switch
        means 'not on a firm's call yet' - robot calls AND Ray's own test phone (consent.own_test_phone: his number
        from Settings, line 'test', never a firm). No firm on a call list hears it until the switch is true."""
        from .loopback import is_robot_token
        try:
            if is_robot_token(self.call["token"]):
                return True
        except (KeyError, IndexError, TypeError):
            pass
        return consent.own_test_phone(getattr(self, "row", None))

    def _switch(self, key: str, default) -> bool:
        """limits voice.<key>: true (every call), 'robot' (robot calls + Ray's own test phone: never a firm yet)
        or false."""
        v = _vlimit(self.ctx, key, default)
        if str(v).strip().lower() == "robot":
            return self._robot_or_test()
        return _on(v)

    def _pitch_notes(self, said: str) -> list[str]:
        """Ray's call #19 (17 Dec 19:59 UTC): after his 'Yeah, sure' she asked who looks after contractors, then who he
        uses, then the firm's name again, and never said why she was calling. Now: the short pitch first (once, when
        no line of hers has said why she's calling yet); 'myself' -> the ask; one question about them before the ask."""
        mine = [str(t.get("text") or "") for t in self._fresh() if t["who"] == "ai"]   # SARAH-FLOW: since a restart
        if not any(script.pitches(x) and re.search(r"(?i)\blist\b|\bpanel\b|\bon file\b", x) for x in mine):
            return [script.PITCH_NOTE]
        if any(script.made_the_ask(x) for x in mine):
            return []
        if script.does_it_myself(said):
            return [script.ASK_NOTE]
        found = [q for q in self._asked_questions() if script.question_intents(q) & {"who they use"}]
        return [script.ASK_NOW_NOTE] if found else []

    # ---------------------------------------------------------------- SARAH-PITCH 18 Dec (Ray's test call #19)
    def _pitch_coach(self) -> bool:
        """limits voice.pitch_coach: true (every call) / 'test' (default: robot calls and Ray's own test phone - no
        lead hears it until it is flipped; Ray asked for it after his test call #19) / 'robot' (robot calls only) /
        false. Needs the company facts (its proofs are COMPANY_FACTS lines)."""
        if not script.facts_on(self.ctx.limits):
            return False
        if str(_vlimit(self.ctx, "pitch_coach", "test")).strip().lower() == "test":
            from .loopback import is_robot_token
            try:
                robot = is_robot_token(self.call["token"])
            except (KeyError, IndexError, TypeError):
                robot = False
            return robot or self.ray_test_phone()
        return self._switch("pitch_coach", "test")

    def firm_type(self) -> str | None:
        """ROBOT-KNOWLEDGE's firm type of the firm we're calling: the call list's 'what they do', else its name."""
        r = self.row
        if r is None:
            return None
        keys = r.keys()
        return script.firm_type(r["what_they_do"] if "what_they_do" in keys else "",
                                r["company"] if "company" in keys else "")

    def _coach_notes(self, said: str, concerns: bool, step: str | None) -> list[str]:
        """Ray's call #19 ('why is she not advertising ConstFix to convince them to use us?'), the lead's coaching:
        after 'yes / go on' who we are + why it matters to THEM (their firm type's angle) + the ask; 'I decide' ->
        straight to the ask; when they engage (no worry, no pushback), ONE new proof a turn tied to what they said,
        then the small step. Pushback ('we've got contractors', 'just email us', a worry, unsure) is SARAH-OBJECTIONS'
        lane (persuade_tips / answer_tips notes): nothing from here then. A clear no, 'I can't talk' or an address
        already given: nothing (their own notes / the close)."""
        t = " ".join(str(said or "").split())
        if not t or self._email_taken() or script.wants_out(t) or script.cant_talk(t) or self._after_busy() or \
                re.search(r"(?i)\bnot interested\b|\bno,? thanks?\b|\bno thank you\b|\bnot for us\b", t):
            return []
        mine = [x for x in self.transcript if x["who"] == "ai"]
        own = [str(x.get("text") or "") for x in mine if not str(x.get("note") or "").startswith(
            ("team briefed", "virtual assistant", "opening", "silence", "close", "email:"))]
        facts, ftype = script.facts_on(self.ctx.limits), self.firm_type()
        reason = any(script.pitches(x) and re.search(r"(?i)\blist\b|\bpanel\b|\bon file\b", x)
                     for x in [str(m.get("text") or "") for m in mine])
        used = script.proofs_said(own)
        ask_made = any(script.made_the_ask(x) for x in own)
        asked = self._asked_questions()
        email_asked = any(script.asks_email_address(q) or "an email" in script.question_intents(q) for q in asked)
        hooks = [q for q in asked if script.is_hook_question(q)]      # Ray's #22: she leads with a hook question
        yes_at = next((i for i, x in enumerate(self.transcript) if x["who"] == "them" and script.clear_yes(x.get("text"))),
                      len(self.transcript))
        tries = sum(1 for x in self.transcript[yes_at + 1:] if x["who"] == "ai" and str(x.get("text") or "") in own
                    and "a good time" not in script.question_intents(x.get("text"))     # Ray's #22: a time check or a
                    and not script.asks_to_clarify(x.get("text")))                      # 'sorry?' is not a pitch try
        if script.asks_reason(t) and self._switch("reason_answer", "robot") and self.briefed():
            return []                                    # teach-2: the reason note (with its hook) carries this turn
        if (script.confused(t) or script.who_confused(t)) and not hooks and tries < 2:   # Ray's #22 T7: 'I don't
            return [script.pitch_coach_note(ftype, facts, reason_said=reason)]   # understand who you are ... why you're
                                                                                 # calling' - the pitch, which leads
        if script.wants_the_pitch(t):                    # Ray's #20: 'you haven't sold me the pitch', 'why choose you?'
            ask = None if email_asked and any("adding us" in script.question_intents(q) for q in asked) else \
                script.LIST_ASK if email_asked else script.EMAIL_ASK
            return [script.why_us_note(ftype, facts, script.next_proofs(ftype, used, facts, most=2), ask)]
        pushback = script.has_contractors(t) or (script.email_go_ahead(t) and not script.email_in(t))
        if script.decides_myself(t) and not ask_made and not pushback:
            if used:
                return [script.DECIDER_NOTE]
            kind, angle = script.pitch_angle(ftype, facts)   # Ray's #20: never the email ask before the pitch
            who = script.WHO_WE_ARE[0 if facts else 1]
            return [script.DECIDER_NOTE + f" First, in two short sentences, who we are ({who}) and why it matters to "
                    f"them (they're {kind}: {angle} - the one point that fits)."]
        last_ai = next((x for x in reversed(self.transcript) if x["who"] == "ai"), None)
        if last_ai is not None and script.is_hook_question(last_ai.get("text")) and not pushback:
            ask = None if email_asked and any("adding us" in script.question_intents(q) for q in asked) else \
                script.LIST_ASK if email_asked else script.EMAIL_ASK   # they answered her hook: tie us to it
            return [script.tie_note(script.pain_proofs(t, ftype, used, facts), ask)]
        if pushback or concerns or script.asks_why_us(t):   # SARAH-OBJECTIONS' lane / their own notes carry the facts
            return [step] if step else []
        if not (reason and used) and tries < 2 and not hooks:    # the pitch, which leads with a hook question
            return [script.pitch_coach_note(ftype, facts, reason_said=reason)]   # (twice at most after their yes)
        engaged = len(re.findall(r"[A-Za-z']+", t)) >= 3 or "?" in t or script.wants_more(t)
        lead = engaged and len(hooks) < 2 and (not hooks or ask_made)
        if lead and script.wants_more(t):                # Ray's #22 ('What else?', 'Mm. Interesting.', 'tell me more'):
            return [script.hook_note(ftype, len(hooks))]     # she leads with a hook, not one more flat fact
        if step and not email_asked:                     # open -> the small step; unsure -> make it easy, no push
            return [step]
        out = []
        if lead:
            return [script.hook_note(ftype, len(hooks))]
        if engaged:                                      # they engaged: advertise, one proof a turn
            note = script.proof_note(script.next_proofs(ftype, used, facts), ask_made,
                                     email_asked=any(script.asks_email_address(q) for q in asked))
            if note:
                out.append(note)
        if not ask_made and not out and any(script.question_intents(q) & {"who they use"} for q in asked):
            out.append(script.COACH_ASK_NOW_NOTE)       # 5/: the address straight out, with what it's for
        return out

    def _pitching_turn(self) -> bool:
        """SARAH-PITCH: this turn's notes ask for a pitch / proof / backup line that ends on the ask."""
        if not self._pitch_coach():
            return False
        try:
            return any(str(n).startswith(script.ROOMY_NOTES) for n in self._notes())
        except Exception:                                # noqa: BLE001 - never stop a turn over a note
            return False

    def _email_taken(self) -> bool:
        """An address was given on this call (read back / kept) - no more asks for one."""
        return any(t["who"] == "ai" and str(t.get("note") or "").startswith(("email: read back", "email: confirmed",
                                                                              "email: kept"))
                   for t in self.transcript) or bool(self.call["email_given"] if "email_given" in self.call.keys()
                                                     else None)

    def _second_address_ok(self, said: str | None) -> bool:
        """SARAH-OBJECTIONS 1 / 5: the address may be asked a second time (never a third) - they still want it sent
        with no address given, or they're lost / doubtful and the address answer never came. Robot calls only until Ray
        says (voice.objection_tips)."""
        if not self._switch("objection_tips", "robot") or self._email_taken() or self._address_asks() != 1:
            return False
        return script.SEND_AGAIN_NOTE in script.send_notes(said, 1) or bool(script.doubts_or_lost(said))

    def _clear_ask_ok(self, said: str | None, asked=None) -> bool:
        """SARAH-OBJECTIONS 5: her weak / exit ask may become the clear address ask - no address yet, and the address
        never asked (in any words), or a second ask is allowed (_second_address_ok)."""
        if self._email_taken():
            return False
        asked = self._asked_questions() if asked is None else asked
        if not self._address_asks() and not any("an email" in script.question_intents(q) for q in asked):
            return True
        return self._second_address_ok(said)

    def _address_unanswered(self) -> bool:
        """SARAH-OBJECTIONS 5 (Ray's #23 T11: 'What's the best email ...?' -> 'Yeah, this Saturday, we'll see'): she
        asked for the address once, and what came back was neither an address nor a no - one more ask may be made."""
        if self._email_taken() or self._address_asks() != 1:
            return False
        i = max(i for i, t in enumerate(self.transcript) if t["who"] == "ai" and script.asks_email_address(t.get("text")))
        reply = next((t.get("text") for t in self.transcript[i + 1:] if t["who"] == "them"), None)
        return bool(reply) and not (script.email_in(reply) or script.soft_no(reply) or script.wants_out(reply) or
                                    script.points_elsewhere(reply) or script.refuses_address(reply))

    @staticmethod
    def _clear_ask_fits(spoken: list[str], held, ceiling: int, before: list[str] | None = None) -> str | None:
        """SARAH-OBJECTIONS 5: the clear ask that fits what is left of the turn's words (the whole one, else the short
        one), never cut into a fragment; None when neither fits."""
        if not ceiling:
            return next((a for a in (script.CLEAR_ASK, script.CLEAR_ASK_SHORT)
                         if not script.same_email_line(a, before or [])), None)
        room = ceiling - sum(script.spoken_count(x) for x in spoken) - \
            (script.spoken_count(held[1]) if held is not None else 0)
        return next((a for a in (script.CLEAR_ASK, script.CLEAR_ASK_SHORT) if script.spoken_count(a) <= room
                     and not script.same_email_line(a, before or [])), None)   # SARAH-OBJECTIONS 8: never word for
                                                                                # word again

    def _second_no(self, said: str | None) -> bool:
        """SARAH-OBJECTIONS lesson 2: their line is a polite no (no question in it), and earlier on this call she has
        already had her one try after a pushback (they pushed back, her next line asked again). Then she lets it go."""
        if not script.soft_no(said) and not script.pushback(said):
            return False
        ts = self.transcript[:-1] if self.transcript and self.transcript[-1]["who"] == "them" else self.transcript
        for i, t in enumerate(ts[:-1]):
            if t["who"] == "them" and script.pushback(t.get("text")):
                nxt = next((x for x in ts[i + 1:] if x["who"] == "ai"), None)
                if nxt is not None and script.her_one_try(nxt.get("text")):
                    return True
        return False

    def _address_asks(self) -> int:
        """SARAH-OBJECTIONS: how many times she has asked where to send it (an email address) on this call."""
        return sum(1 for t in self.transcript if t["who"] == "ai" and script.asks_email_address(t.get("text")))

    def _send_ask_due(self, spoken: list[str], said: str) -> bool:
        """SARAH-OBJECTIONS lesson 1 (robot #223 #250 #258: 'Sure, I'll get that sent over.' with no address): her turn
        says we'll send it, but there is nowhere to send it yet - no address on the call, none in their words, no
        place they named (their website), they didn't point elsewhere (a portal: the note asks where), she has never
        asked for one, and her turn has no question. Then the address question ends her turn."""
        if not any(script.promises_to_send(x) for x in spoken) or any("?" in x for x in spoken):
            return False
        if self._email_taken() or self._address_asks() or script.email_in(said) or script.points_elsewhere(said):
            return False
        return not any(t["who"] == "them" and script.place_given(t.get("text")) for t in self.transcript)

    def _email_follow_through(self, said: str | None, asked=None) -> bool:
        """SARAH-STYLE (robot call #178 T9): she offered an email ('would an email with our details be easier?'), they
        said yes ('just send me an email') and she has not asked for the address yet - asking for it now is the next
        step, not the same question again."""
        if not said or not script.email_go_ahead(said) or script.email_in(said):
            return False
        asked = self._asked_questions() if asked is None else asked
        return any("an email" in script.question_intents(q) for q in asked) and \
            not any(script.asks_email_address(q) for q in asked)

    def _sorry_on(self) -> bool:
        """SARAH-HEARING: limits voice.sorry_on_unsure - 'robot' (default: robot calls only), true, false."""
        v = _vlimit(self.ctx, "sorry_on_unsure", "robot")
        if str(v).strip().lower() == "robot":
            return self._robot_or_test()
        return _on(v)

    def _sorry_check(self) -> tuple[str, bool] | None:
        """SARAH-HEARING (teacher's lesson 4; robot #266 T5, #282 T13, #285 T5/T19, #300 T5 got 'Got it, thanks.' to
        nonsense): their words may be misheard - the hearing doubts them ('unsure'), or they surely make no sense here
        - so she asks 'Sorry?' the way people do, in code. Never twice in a row (her last line a check: the model
        moves on as before), at most twice a call, never to a firm's name given as their answer."""
        entry = self.transcript[-1] if self.transcript else None
        if not entry or entry.get("who") != "them" or not self._sorry_on():
            return None
        if not (entry.get("note") == "unsure" or self._surely_misheard(entry)) or self._firm_answer(entry) or \
                script.asks_again(entry.get("text")):
            return None
        her = next((t for t in reversed(self.transcript[:-1]) if t["who"] == "ai"), None)
        if her is None or script.is_check(her.get("text")) or self._checks_used() >= 2:
            return None
        self._say("ai", script.SORRY_CHECK, note="check: their words may be misheard ('Sorry?')")
        return script.SORRY_CHECK, False

    def _spell_on(self) -> bool:
        """DOMAINSPELL: limits voice.email_spell_after_deny - true (every call), 'robot' (robot calls only: measured
        before a real caller hears it) or false. Off -> a denied read-back gets EMAIL_UNCLEAR as before."""
        v = _vlimit(self.ctx, "email_spell_after_deny", False)
        if str(v).strip().lower() == "robot":
            return self._robot_or_test()
        return _on(v)

    def _after_read_back(self, said: str) -> tuple[str, bool] | None:
        last = next((t for t in reversed(self.transcript) if t["who"] == "ai"), None)
        note = str((last or {}).get("note") or "")
        if note.startswith("email: read back") and not script.email_in(said):
            if script.denies(said):
                if self._spell_on() and not self._noted("email: spell asked"):
                    self._say("ai", script.EMAIL_SPELL, note="email: spell asked (read-back wrong)")
                    return script.EMAIL_SPELL, False
                self._say("ai", script.EMAIL_UNCLEAR, note="email: not caught (read-back wrong)")
                return script.EMAIL_UNCLEAR, False
            if script.confirms(said):
                return self._close(script.EMAIL_THANKS)
        if note.startswith("email: spell asked") and not script.email_in(said):
            r = self.ctx.db.one("SELECT email_given FROM voice_calls WHERE id=?", (self.call_id,))
            email = script.domain_in(said, r["email_given"] if r else None)
            if email:                                     # only the domain spelled: the part before the 'at' is kept
                return self._take_email(email)
        if note.startswith("email: named address") and not script.email_in(said) and script.keeps_personal(said):
            r = self.ctx.db.one("SELECT email_given FROM voice_calls WHERE id=?", (self.call_id,))
            if r and r["email_given"]:
                return self._read_back(r["email_given"])  # they won't give a team one: theirs, read back
        return None

    def hear(self, text: str, unsure: bool = False) -> tuple[str, bool]:
        """The caller said `text` -> (what the assistant says, whether the call ends after it): hear_stream joined."""
        parts, end = [], False
        for chunk, stop in self.hear_stream(text, unsure=unsure):
            if chunk:
                parts.append(chunk)
            end = end or stop
        return " ".join(parts), end

    def add_metrics(self, extra: dict) -> None:
        """Merge per-call numbers (latency summary, backchannels ...) into voice_calls.metrics; a test call also gets
        an event 'voice_test_latency' (numbers only: never audio, never words)."""
        r = self.ctx.db.one("SELECT metrics, test FROM voice_calls WHERE id=?", (self.call_id,))
        m = json.loads((r["metrics"] if r else None) or "{}")
        m.update({k: v for k, v in extra.items() if v is not None})
        self.ctx.db.execute("UPDATE voice_calls SET metrics=? WHERE id=?", (json.dumps(m), self.call_id))
        if r is not None and r["test"]:
            self.ctx.db.log_event("voice_test_latency", None, "voice", {"call": self.call_id, **extra})

    def interrupted(self, heard_upto: str | None = None, heard_words: int | None = None) -> None:
        """Barge-in: the caller spoke over Sarah and her speech was cut. Noted on the turn; an interrupted close is
        said again on the next turn (PECR reg 24: who we are and how to reach us, before hanging up).
        heard_words (BRAIN 17 Dec): about how many of her words went out before the cut (the transport's estimate
        from her audio time) - the model then sees only those, not the whole reply as if it had been heard."""
        last = next((t for t in reversed(self.transcript) if t["who"] == "ai"), None)
        if last is None or self.done:
            return
        note = str(last.get("note") or "")
        if note.startswith("close"):
            last["note"] = "interrupted close"
        elif "interrupted" not in note:
            last["note"] = (note + "; " if note else "") + "interrupted"
        if heard_upto is None and heard_words is not None:
            words = str(last.get("text") or "").split()
            if 0 <= heard_words < len(words):
                heard_upto = " ".join(words[:heard_words])
        if heard_upto is not None and (heard_upto or heard_words is not None):
            last["heard_upto"] = str(heard_upto)[:300]
        self.ctx.db.execute("UPDATE voice_calls SET transcript=? WHERE id=?", (json.dumps(self.transcript),
                                                                              self.call_id))

    def resume_cut(self, said: str | None = None) -> str | None:
        """SARAH-INTERRUPT 18 Dec: her last line was cut by a sound that turned out not to be a turn for her - line
        noise, someone in the background, her own echo (said=None), or a lone 'yeah' / 'okay' (said: their words) -
        so she picks up where she left off, as people do: the rest of the line from the start of the sentence the cut
        fell in (her own words, already checked; whole sentences, so a fixed line stays word for word). Recorded (their
        'okay' too). None: nothing left worth saying, their words came in between, the opening (TIMING5 says it again
        short), a line already picked up once, or - for a 'yeah' - the cut fell in her last sentence (it may answer it:
        an ordinary turn)."""
        if self.done or not self.transcript:
            return None
        last = self.transcript[-1]
        note = str(last.get("note") or "")
        if last["who"] != "ai" or "interrupted" not in note or "said again" in note or \
                note.startswith(("team briefed", "virtual assistant", "opening")) or last.get("heard_upto") is None:
            return None
        sentences = [x for x in re.split(r"(?<=[.?!])\s+", str(last.get("text") or "").strip()) if x]
        heard, n, at = len(str(last["heard_upto"]).split()), 0, None
        for i, x in enumerate(sentences):
            if n + len(x.split()) > heard:
                at = i
                break
            n += len(x.split())
        if at is None:
            return None                                  # all of it went out before the cut
        if said is not None and at == len(sentences) - 1:
            return None                                  # their 'yeah' may answer her last sentence: a turn
        rest = " ".join(sentences[at:])
        if said is not None:
            self._say("them", " ".join(str(said).split()), note="a backchannel - not a turn")
        close = note.startswith("interrupted close")
        self._say("ai", rest, note=("close: " if close else "") + "said again: what cut her off was not a turn")
        return rest

    def clip_said(self, phrase: str, strip=None) -> None:
        """BRAIN 17 Dec: an acknowledgement / holding clip ('Mm, okay.', 'Bear with me one sec.') played before this
        turn's reply (agent.fill_gap). The caller heard it, so the transcript - and the model's history - has it, in
        front of the reply; strip: what the transport did to the reply's first words after an acknowledgement (its
        own leading 'Got it.' was not said)."""
        phrase = " ".join(str(phrase or "").split())
        if not phrase or self.done:
            return
        them = max((i for i, t in enumerate(self.transcript) if t["who"] == "them"), default=None)
        if them is None or them == len(self.transcript) - 1 or self.transcript[them + 1]["who"] != "ai":
            return                                       # no reply written for this turn: nothing to put it in front of
        entry = self.transcript[them + 1]
        text = str(entry.get("text") or "")
        if strip is not None:
            try:
                text = strip(text)
            except Exception:                            # noqa: BLE001 - the reply as written
                pass
        entry["text"] = f"{phrase} {text}".strip()[:600]
        self.ctx.db.execute("UPDATE voice_calls SET transcript=? WHERE id=?", (json.dumps(self.transcript),
                                                                              self.call_id))

    def _fixed(self, said: str) -> tuple[str, bool] | None:
        """The in-code answers, checked before the model on every turn (the always-rules)."""
        if script.wants_out(said):                       # any time, the close included: do-not-call at once, logged
            if consent.own_test_phone(self.row):         # TESTPHONE: Ray's own Settings phone - the ending plays (so
                self.ctx.db.log_event("voice_test_optout_kept", None, "voice",   # he can test it), no block
                                      {"call": self.call_id})
            else:
                consent.withdraw(self.ctx, self.call["consent_id"], f"said on the call: {said[:80]}")
            bye = script.opt_out_close(self.ctx.limits)
            self._say("ai", bye)
            self._end("opted_out")
            return bye, True
        last = next((t for t in reversed(self.transcript) if t["who"] == "ai"), None)
        heard_close = False
        cut = last is not None and last.get("note") == "interrupted close"
        # SARAH-FLOW (Ray's test call #20: 'Why you telling me your email?' got the whole close 3 more times): after
        # her close - cut or whole - a question or more to say (not a goodbye, not 'what was the email?', not an
        # opt-out: that was answered above) is answered by the model; the close is never said back to them
        self._close_talk = (cut or self._closing()) and self._talks_on(said)
        if cut and not self._close_talk:
            if not script.opt_out_offered(last.get("heard_upto")):
                if self._switch("objection_tips", "robot") and script.email_line(last.get("heard_upto")) == "ours":
                    self._say("ai", script.CLOSE_REST, note="close: the rest (the email was heard)")   # SARAH-
                    self.closed_at = self.clock()        # OBJECTIONS 8: never the email line twice; Ray's own words
                    return script.CLOSE_REST, False
                return self._close()                     # they talked over the close: say it again
            heard_close = True                           # SARAH-FLOW (robot #165: 'That's right.' over its last words
            # got the whole close again): the opt-out offer had gone out (the transport's cautious estimate) - it is
            # never said twice; their words are answered as after the close
        if (self._closing() or heard_close) and not self._close_talk:   # after the close: goodbye
            if script.asks_address(said) and not script.says_goodbye(said):   # BRAIN2: the address when asked
                text = script.contact_line(self.ctx.limits)
                self._say("ai", text, note="close: they asked for our address")
                self.closed_at = self.clock()
                return text, False
            if script.asks_repeat(said) and not script.says_goodbye(said):
                return self._close()                     # 'Sorry, what was the email?': the close again
            said_bye = script.says_bye_already(last.get("heard_upto")) if heard_close else self._close_said_bye()
            bye = "" if said_bye else script.GOODBYE     # BRAIN2: 'Thanks, bye.' was said: no second
            if self._smalltalk_on() and social.wishes(said):
                bye = social.BYE_BACK                    # SARAH-SMALLTALK: 'Have a good Christmas!' -> 'You too, bye!'
            if bye:
                self._say("ai", bye)
            self._end("talked")
            return bye, True
        if script.ends_call(said):                       # BRAIN2 (robot calls #1-#16): 'Okay, thanks. Bye.' / 'Not
            text = script.close_and_bye(self.ctx.limits)             # today.' -> the close now (PECR: contact + opt-
            heard = self.close_heard()
            if heard:                                                # SARAH-FLOW (#20): heard once - 'Goodbye.'
                text = script.GOODBYE
            if script.asks_if_human(said):                           # out), never more pitch; the call ends
                text = f"{script.disclosure_for(said)} {text}"
            elif self._smalltalk_on() and heard:         # SARAH-SMALLTALK: never the close again (FLOW #20) - a
                text = social.BYE_BACK if social.wishes(said) else text   # wish still gets 'You too, bye!'
            elif self._smalltalk_on():                   # SARAH-SMALLTALK: their thanks / wish mirrored first, in a
                lead = social.bye_lead(said)             # few words; Ray's close follows whole (its own thanks moves
                text = f"{lead} {script.close_and_bye(self.ctx.limits, thanked=script.thanks_in(lead))}"   # up front)
            self._say("ai", text, note="close: the caller said goodbye")
            self._end("talked")
            return text, True
        # SARAH-FLOW (robot calls #203: 'I can't really talk now.' after her one question got 'It's just a quick one
        # about getting ConstFix on your contractor list'; #189 / #198: 'Sorry, what?' / 'the line's rubbish' three
        # times running got the same line each time): she lets them go - the close, in Ray's approved words
        why_go = ("close: still can't talk after her one question" if self._busy_again(said) else
                  "close: they couldn't hear her three times running" if self._unheard_streak() >= 3 else None)
        if why_go:
            text = f"{script.LET_GO} {script.close_and_bye(self.ctx.limits)}"
            if script.asks_if_human(said):               # an AI question is always answered first
                text = f"{script.disclosure_for(said)} {text}"
            self._say("ai", text, note=why_go)
            self._end("talked")
            return text, True
        if self._restart_ask(said):                      # SARAH-FLOW (Ray's test calls #21 / #23: 'let's start everything
            return self._restart(said)                   # over' got 'Sure, let's go back to the start.' and no restart)
        if self._odd_pair():                             # BRAIN5 (call 14): two turns running that make no sense
            text = f"{script.LET_GO} {script.close_and_bye(self.ctx.limits)}"
            self._say("ai", text, note="close: two unclear turns running")
            self._end("talked")
            return text, True
        if last is not None and str(last.get("note") or "").startswith(("team briefed", "virtual assistant")) and \
                (script.didnt_hear_opening(said) or self._opening_unheard(last)) and \
                not self._noted("opening said again"):  # BRAIN6: once a call; SARAH-TIMING: or none of it was heard
            # (lead 17 Dec: a bare 'Yes.' / 'Yeah.' answers 'have you got two minutes?' - never the opening again)
            # TALK-FIX + OPENING-FIX 17 Dec (Ray's test #7): a bare 'Hello?' right after the opening means they didn't
            # hear it - interrupted or not; said again once in code (the repeat's note stops a third time)
            text = self._reopen_text()                   # BRAIN6: short - never the full line twice
            self._say("ai", text, note="opening said again (the caller greeted over it)")
            self._first_turn_safe()                      # LATENCY3: for the answer to the repeated opening
            return text, False
        if last is not None and str(last.get("note") or "").startswith("silence: still there") and \
                script.just_greeting(said):
            back = self._back_after_still_there()        # TIMING 17 Dec (call 9): never the model's 'Hi again ...'
            if back is not None:
                return back
        if script.says_say_again(said) and not script.just_greeting(said) and last is not None and \
                not str(last.get("note") or "").startswith(self._NOT_MODEL):
            q = self._last_question()                    # BRAIN5 (call 14: 'Say that again.' got a new check): her
            if q:                                        # own last question again, word for word
                self._say("ai", q, note="they asked her to say it again: her last question")
                return q, False
        if script.asks_recorded(said) or script.asks_noted(said):   # Ray 17 Dec ~10:40 UK: the truth, in code
            text = " ".join(x for x in ((script.RECORDING_NO if script.asks_recorded(said) else ""),
                                        (script.NOTES_KEPT if script.asks_noted(said) else "")) if x)
            self._say("ai", text, note="asked about recording / notes")
            return text, False
        if script.asks_if_human(said):                   # the truth, in code, never left to the model
            text = script.disclosure_for(said)           # 'a person?' -> 'not a person' first; 'an AI?' -> 'Yes, I am'
            self._say("ai", text, note="asked if a person: AI disclosed")
            return text, False
        if script.asks_number_source(said):              # Ray 17 Dec 23:42 Tbilisi: his approved answer, in code
            line = script.NUMBER_SOURCE                  # (an opt-out and an AI question are answered above)
            if not self.briefed() and script.unbriefed_answerer(said):
                line = f"{script.unbriefed_line()} {line}"   # an unbriefed answerer still hears what she is first
            self._say("ai", line, note="asked where we got their number: Ray's line")
            return line, False
        if script.unbriefed_answerer(said):              # Ray 16 Dec: they weren't briefed - say what she is first
            if not self.briefed():
                line = script.unbriefed_line()
                self._say("ai", line, note="answerer didn't know ConstFix / Sarah: automated assistant said")
                return line, False
            reason_q = script.asks_reason(said) and not script.asks_who(said) and \
                self._switch("reason_answer", "robot")   # SARAH-PITCH teach-2 ('who ... and what's it about?' keeps
                                                         # the who path: GATEKEEPER's screen line says who + why)
            if script.who_confused(said) and not self._who_again() and not reason_q:   # SIM 17 Dec: briefed - who + what,
                if gatekeeper.screens(said) and self._switch("gatekeeper_who", "robot"):   # SARAH-GATEKEEPER: the
                    line = gatekeeper.SCREEN_WHO         # front desk screening - who, ConstFix and why (robot only)
                    self._say("ai", line, note="asked who is calling (briefed, screening): name + ConstFix + why")
                    return line, False
                line = self._who_line()         # short (not the full assistant line); 'a robot?' is answered
                react = social.react_first(said) if self._smalltalk_on() else None   # SARAH-SMALLTALK (#292):
                line = f"{react} {line}" if react else line                         # their joke / rough day heard
                self._say("ai", line, note="asked who is calling (briefed): name + ConstFix")   # above
                return line, False
            # SARAH-FLOW (#189, #195): asked again straight after her who line - the model says it another way (what
            # the call is about, plainly), never the same line twice running
            # a briefed firm asking 'is this a sales call?' / 'what arrangement?': the model answers, honestly
        if script.asks_address(said):                    # BRAIN2 (Ray 15:10 UK: the address only when asked)
            text = script.contact_line(self.ctx.limits)
            self._say("ai", text, note="asked for our address")
            return text, False
        if script.asks_about_gas(said) and not (script.gas_recap(said) and self._gas_said()):   # Ray 17 Dec ~14:25:
            if script.more_than_gas(said):               # his gas line, word for word (SARAH-FLOW: not for a boiler
                self._gas_lead = True                    # of their own in passing, nor when they only say it back -
            else:                                        # 'Right, so no gas.'; with another question in their line,
                self._say("ai", script.GAS_LINE, note="gas / boilers: Ray's line")   # the model answers that after
                return script.GAS_LINE, False                                         # it - hear_stream)
        got = self._after_read_back(said) or self._email(said)
        if got is not None:
            return got
        if self._hello_back(said):                       # SARAH-SMALLTALK: 'Hi Sarah, how are you?' -> 'Good,
            text = social.hello_back(self.call_id)       # thanks, and you?' at once, no model wait (real people:
            self._say("ai", text, note="smalltalk: 'how are you?' answered")   # 2 words, 0.54 s after the question)
            return text, False
        if self.turns > self.max_turns or self.clock() - self.t_start >= CLOSE_AT_S:
            # SARAH-FLOW (Ray's test call #20: 'Okay. What has...' - his 15th turn, mid-question - got the close): a
            # question is answered first and the close follows in the same turn; an unfinished line is let finish;
            # once a close was said the cap never says it again (MAX_CALL_S in tick still ends the call)
            if self._close_said():
                return None
            if self._hesitates(said) and not re.match(r"(?i)^\W*(?:okay|ok|right|yeah|yes|fine|sure|alright|all right|"
                                                      r"thanks|thank you)\W*$", said):   # SARAH-FLOW (teacher #1,
                return None                              # #23 T30): she goes on; the close comes on their next turn
            if script.asks_question(said) or "?" in said or self._unfinished(said):
                self._end_after = not self._unfinished(said)
                return None
            if self._switch("engaged_wrap", "robot") and not getattr(self, "_wrap_asked", False) and \
                    ENGAGED.search(said) and not self._email_taken():
                # LEAD 18 Dec (Ray's test call #25: 'Wow, amazing, talk more about it' ... 'Everything.' got the close
                # at the 14-turn cap - she hung up on her most interested caller): an interested caller at the cap
                # gets one wrap-up ask for THEIR email instead of the goodbye; the close follows on the next turn
                self._wrap_asked = True
                self._say("ai", ENGAGED_WRAP, note="cap reached while interested: their email first")
                return ENGAGED_WRAP, False
            return self._close()                         # turns / call-length cap: the close now
        return None

    def rejoin(self, rest: str) -> str:
        """TIMING4: the caller carried on after a pause (robot call #3: '... to be honest.' then 'Send your details
        ...'): their last turn and her answer to it (dropped - cut off or never said) come out of the history; their
        whole sentence is answered as one turn. The joined words (rest alone if there is nothing to join)."""
        rest = " ".join(str(rest or "").split())
        i = max((k for k, t in enumerate(self.transcript) if t["who"] == "them"), default=None)
        if i is None or self.done:
            return rest
        first = str(self.transcript[i].get("text") or "")
        del self.transcript[i:]
        self.turns = max(0, self.turns - 1)
        self.ctx.db.execute("UPDATE voice_calls SET transcript=? WHERE id=?", (json.dumps(self.transcript),
                                                                              self.call_id))
        return join_words(first, rest)

    @staticmethod
    def _opening_unheard(last: dict) -> bool:
        """SARAH-TIMING 17 Dec (robot calls #188 / #212): the opening was cut before a word of it reached them (they
        were still greeting; agent.withdraw_opening, or a barge-in in its first moment) - whatever they say next, who
        she is comes first (never the model's 'Sorry, what was that?' as her first words)."""
        h = last.get("heard_upto")
        return h is not None and not str(h).strip()

    def _reopen_text(self) -> str:
        """BRAIN6 (Ray's call 15: the full opening three times): the one re-open, short - 'Hi, sorry, it's Sarah from
        ConstFix.' then she waits; a firm not briefed hears its assistant opening (it must say what she is).
        SARAH-INTERRUPT 18 Dec, lesson 10 (robot calls #275-#306, 8 read in full: 'Hello, [pause] Oakfield.' - her
        opening was queued in the pause after 'Hello,' and withdrawn before a word of it reached them, so the first
        thing they heard was 'Hi, sorry, it's Sarah from ConstFix.' - sorry for nothing, and no question; the busy robot
        then said it was busy in 6 of 8): with limits voice.fresh_opening_if_unheard on ('robot' = robot calls + Ray's
        test phone), an opening nobody heard any of is simply said, as it would have been - her own opening, not the
        apology. One they heard part of ('Hi, it's' - Ray's #20 / #23) still gets the short re-open."""
        if not self.briefed():
            return self.opening_text or script.opening(False)
        first = next((t for t in self.transcript if t["who"] == "ai"), None)
        if first is not None and str(first.get("note") or "").startswith("team briefed") and \
                self._opening_unheard(first) and self._switch("fresh_opening_if_unheard", "robot"):
            return self.opening_text or script.opening(True)
        return script.REOPEN_SHORT

    def reopen_opening(self) -> str:
        """TIMING5: the opening was cut by the callee's voice (calls 13 / 14) and no turn came of it: who she is again,
        short. BRAIN6: once a call ('' after that - she waits for them)."""
        if self._noted("opening said again"):
            return ""
        text = self._reopen_text()
        self._say("ai", text, note="opening said again (the caller greeted over it)")
        fn = getattr(self, "_first_turn_safe", None)
        if callable(fn):
            fn()                                         # LATENCY3: as for the repeat VOICE-A says
        return text

    def engaged(self, lines=None) -> bool:
        """TIMING2 17 Dec: the caller has said something beyond a bare greeting ('Hello?', 'Yes?', 'Speaking.') on
        this call - only then is it a conversation for the 'still there?' rule (once before that, then the close)."""
        return any(t["who"] == "them" and not script.just_greeting(t.get("text")) for t in
                   (self.transcript if lines is None else lines))

    def _back_after_still_there(self) -> tuple[str, bool] | None:
        """TIMING 17 Dec (call 9): 'Hello? You still there?' -> 'Hello' got the model's 'Hi again, it's Sarah from
        ConstFix, calling on behalf of the management team. Have you got two minutes?' - the whole opening again,
        with a claim nobody wrote. In code instead: if they had not said a word before, who she is in Ray's own short
        line (OPENING_BRIEFED; a firm not briefed hears its opening again - it must say she's an assistant); if they
        had, her own last question again, word for word. None (no question to repeat): the model answers."""
        if not self.engaged(self.transcript[:-1]):       # TIMING2: only greetings so far - who she is again
            text = script.OPENING_BRIEFED if self.briefed() else (self.opening_text or script.opening(False))
            self._say("ai", text, note="after 'still there?' they said hello: who she is, short (Ray's line)")
            return text, False
        q = self._last_question()
        if not q:
            return None
        self._say("ai", q, note="after 'still there?' they're back: her last question again")
        return q, False

    def _style(self, said: str, unclear: bool) -> style.TurnStyle:
        """STYLE 17 Dec: this model turn's style (limits voice.style*), from the call's transcript so far."""
        try:
            cfg = dict(self.ctx.limits.get("voice", default={}) or {})
        except Exception:                                # noqa: BLE001 - a context without limits: the defaults
            cfg = {}
        return style.TurnStyle(cfg, self.transcript[:-1], said, unclear, naturalness.emotion_tags(cfg))

    def _last_question(self) -> str | None:
        """The question Sarah last asked (her own words), from her last turn before 'still there?'."""
        for t in reversed(self.transcript):
            note = str(t.get("note") or "")
            if t["who"] != "ai" or note.startswith("silence: still there"):
                continue
            from . import naturalness
            sentences = [x.strip() for x in naturalness.split_sentences(naturalness.strip_tags(t["text"]) + " \n")[0]
                         if x.strip()]
            asked = [x for x in sentences if x.endswith("?")]
            if not asked:
                return None
            q = _LEAD_FILLER.sub("", asked[-1]).strip()  # 'So, um... who looks after ...?' -> 'Who looks after ...?'
            return (q[:1].upper() + q[1:]) if len(q.split()) >= 2 else None
        return None

    def hear_stream(self, text: str, filler: str | None = None, unsure: bool = False, heard: str | None = None):
        """The caller said `text` -> yields (words to speak now, whether the call ends after them). In-code answers
        come as one piece; a model reply comes sentence by sentence as it is written, each sentence checked by
        script.check_reply before it is yielded (a sentence that breaks a rule is replaced and the rest dropped).
        filler: an occasional 'Right.' said at once on a model turn (naturalness.FillerPolicy, the transport's).
        unsure: the hearing doubts these words (BRAIN: noted on the turn; the model is told to check, not guess).
        heard: SARAH-HEARING hearing.doubt() of these words - 'unsure' is the same as unsure; 'sure' (a short line heard
        with confidence) is never a mishearing just for being short or off the topic."""
        if self.done:
            yield "", True
            return
        t0 = self.clock()
        said = " ".join((text or "").split())[:600]
        if not said:
            yield "", False
            return
        self.turns += 1
        # SARAH-HEARING: the hearing's doubt never touches an AI question or an opt-out (always answered / honoured)
        # ... nor a request to hear her again (#23 T16 'What did he say?': she says it again, never 'Sorry?')
        unsure = unsure or (heard == "unsure" and not (script.asks_if_human(said) or script.wants_out(said) or
                                                       script.asks_again(said)))
        self._say("them", said, note="unsure" if unsure else None, heard="sure" if heard == "sure" and not unsure else None)
        self._gas_lead = False
        self._close_talk = self._end_after = False      # SARAH-FLOW (#20): set by _fixed for this turn
        fixed = self._fixed(said)
        if fixed is None:
            fixed = self._sorry_check()                  # SARAH-HEARING: 'Sorry?' to words that may be misheard
        end_after, close_talk = bool(self._end_after) and fixed is None, bool(self._close_talk) and fixed is None
        gas_lead, self._gas_lead = bool(self._gas_lead) and fixed is None, False
        if fixed is not None:
            self.cancel_ahead("fixed")                   # LATENCY: an in-code answer - no model this turn
            if self._first and not script.didnt_hear_opening(said):
                self.drop_first_turn()                   # LATENCY3: the first turn was answered in code
                self.first_turn["missed"] = "fixed"
            self.gaps.append(self.clock() - t0)
            yield fixed
            return
        if gas_lead:                                     # SARAH-FLOW: Ray's gas line first, in code, as its own line
            filler = None                                # (the model sees it); then the model answers the rest
            self._say("ai", script.GAS_LINE, note="gas / boilers: Ray's line, then the rest of what they said")
            self.cancel_ahead("fixed")
            self.gaps.append(self.clock() - t0)
            yield script.GAS_LINE, False
        spoken: list[str] = []                           # what the transport took (a barge-in stops at a yield)
        pending = None                                   # handed over, not yet confirmed by the next request
        self.unsent = False                              # the transport sets it: the last piece never went out
        vary_on = acks.on(self, "react_vary")            # SARAH-ACKS 2/: never the same opener twice in a row
        prev_ai = next((t["text"] for t in reversed(self.transcript) if t["who"] == "ai"), None)
        if filler and vary_on:
            filler = acks.fresh_filler(filler, prev_ai)
        okay_on = acks.on(self, "react_okay")            # SARAH-ACKS 5/: 'Okay.' is the plain reaction
        if filler and (okay_on or acks.on(self, "react_filler")):
            kind_f = acks.heard_kind(said, self._surely_misheard(self.transcript[-1]))
            if acks.on(self, "react_filler"):            # SARAH-ACKS 3/: the quick reaction fits what they said
                filler = acks.filler_for(filler, kind_f, prev_ai if vary_on else None, acks.used_in(self.transcript))
            if okay_on:
                filler = acks.okay_filler(filler, kind_f, prev_ai)
        if filler:
            self.gaps.append(self.clock() - t0)
            yield filler, False
            spoken.append(filler)
        end, why, total, pieces = False, None, 0, None
        n_words = n_said = 0                             # HUMAN-C: a turn stops at its question / ~2 sentences
        trimmed = False
        want_q, skipped = False, 0                       # TIMING: long enough but no question yet -> its question only
        last_ai = next((t["text"] for t in reversed(self.transcript) if t["who"] == "ai"), None)
        last_reaction = script.reaction_of(filler) or script.reaction_of(last_ai)   # never the same twice running
        first = True
        # BRAIN 17 Dec: words that may be misheard get one sentence back (a check, not a pitch), never a 'thank you'
        # for a compliment nobody paid; a bare 'okay' never gets 'Brilliant'
        unclear = self._surely_misheard(self.transcript[-1])
        # BRAIN2 17 Dec (robot calls): 'Okay, thanks.' after she has talked -> a check in one sentence, never more pitch
        wrap = self._wrap_up(self.transcript[-1])
        # SARAH-FLOW 17 Dec: 'I can't talk now' -> no pitch, no 'I'll be quick' (#175, #203, #212); asked who again
        # straight after her who line -> never that line again (#189, #195); Ray's gas line once a call (#206, #208)
        busy = script.cant_talk(said)
        # SARAH-OBJECTIONS 2: a second no after her one try - no more asks or pitch; thanks, then the close
        let_go = self._switch("objection_tips", "robot") and self._second_no(said)
        objection = self._switch("objection_tips", "robot")   # SARAH-OBJECTIONS 5: no apology for herself, no
        clear_ok = objection and self._clear_ask_ok(said)        # exit offer; a weak ask -> the clear address ask
        gave_up = False                                  # SARAH-OBJECTIONS 5: an apology / exit offer was dropped
        fact_dropped = False                             # SARAH-OBJECTIONS 7: a fact nobody asked for was dropped
        why_email = objection and script.asks_why_email(said)   # SARAH-OBJECTIONS 8: 'why my email?' -> why first
        email_kind = script.why_email_kind(said, last_ai) if why_email else None
        email_before = [str(t.get("text") or "") for t in self.transcript if t["who"] == "ai"]
        email_dropped = False                            # SARAH-OBJECTIONS 8: an email line said again went
        who_again = script.who_confused(said) and self._who_again()
        # SARAH-GATEKEEPER (robot #307: 'I'm on reception, so I can take a message, but the premises side is out ...'
        # got 'The team will confirm that for you.' twice and 'Who looks after contractors there?'): never pushed past
        desk = not busy and gatekeeper.front_desk(said) and self._switch("gatekeeper", True)
        held_back = not busy and not desk and self._switch("gatekeeper", True) and \
            gatekeeper.back_from_hold(self.transcript)   # GATEKEEPER 6: the same person back from the hold
        # GATEKEEPER 7 (SARAH-TEACH #15): reception offers to take a message - her one-sentence message (who, what),
        # then Ray's close in code (our email, the opt-out, 'Thanks, bye.'); never an ask for their email
        desk_msg = desk and gatekeeper.offers_message(said)
        gas_seen = self._gas_said()
        gas_aside = script.gas_aside(said)
        gas_dropped = False
        client_dropped = False
        # SARAH-FLOW (Ray's test call #18): never her intro again once it was heard (unless they ask who / her name);
        # never a saying-back of what they just confirmed
        intro_known = self._intro_heard() and not ((script.who_confused(said) and not (       # teach-2: 'what's
            script.asks_reason(said) and not script.asks_who(said) and self._switch("reason_answer", "robot")))   # this
                                                   or re.search(r"(?i)\bname\b", said)
                                                   or (desk and gatekeeper.offers_message(said)))   # GATEKEEPER 5: a
        # message to pass on says who it's from ('It's Sarah from ConstFix, ...'), even though the desk heard her name
        confirmed = self._confirmed_her(said)
        desc_said, dangling = self._desc_said(), False  # SARAH-FLOW (#23)
        max_sent = 1 if unclear or wrap else None
        mw = script.turn_max_words(self.ctx.limits)      # BRAIN2: limits voice.turn_max_words, style on or off
        # BRAIN6 (call 15: 'Fair question, and to be honest. Is that the kind ...?'): their direct question gets a whole
        # answer - up to voice.answer_max_words - and if anything goes, it's her question, never the answer
        answering = script.asks_question(said) and not unclear and not self._unclear(self.transcript[-1])
        if answering:
            mw = max(mw, script.answer_max_words(self.ctx.limits))
        # SARAH-PITCH: a pitch / proof / backup turn ends on the ask - it gets the whole turn (the scorer's 30 words),
        # and its statements stop PITCH_ASK_ROOM short of that so the ask is always said, never cut
        pitching = not unclear and not wrap and self._pitching_turn()
        trades_q = self._pitch_coach() and script.asks_trades(said)   # SARAH-PITCH 9/
        if pitching:
            mw = max(mw, script.turn_ceiling(self.ctx.limits, answering))
        # SARAH-MOOD: a curt caller gets a short turn back (real calls: <= 14 words after a one- or two-word answer,
        # 3 times in 4) - a statement before her question is cut at a comma to leave room for the question. The pitch
        # turn stays SARAH-PITCH's for a curt or chatty caller; an annoyed, confused, unsure or rushed one gets the
        # short turn even there (their comfort first)
        md_on = self._switch("mood", "robot")
        md = self._mood() if md_on else moodread.Reading()
        if pitching and md.mood in ("curt", "chatty"):
            md = moodread.Reading()
        room = md.budget - moodread.QUESTION_ROOM if md.budget and not answering else 0
        if room:
            mw, pitching = min(mw, md.budget), False
        if md.again and not answering:                   # SARAH-MOOD: annoyed again - like a wrap-up: one sentence,
            wrap, max_sent, pitching = True, 1, False    # no pitch, the close if nothing else is left
        sorry_said = md_on and any(moodread.apology(x) or moodread.self_blame(x) for t in self.transcript
                                   if t["who"] == "ai" for x in re.split(r"(?<=[.?!])\s+", str(t.get("text") or "")))
        short_said = False                               # SARAH-MOOD: busy / hold on - her one tiny reaction said
        if md.mood in ("holding", "trailing"):           # SARAH-MOOD: 'hold on' / stopped mid-sentence - a word
            max_sent, mw = 1, min(mw, moodread.BUSY_REACTION_MAX)
        callers = self._caller_lines()
        given = script.names_given(callers)
        held = None                                      # BRAIN2: her 'Thanks so much.' - said only if no close follows
        clarified = self._clarified_recently()           # BRAIN4: one 'didn't catch that' a topic
        soft_unclear = self._unclear(self.transcript[-1])
        company = self.row["company"] if self.row else None
        moved_on = False                                 # BRAIN4: a sentence was dropped for asking again / the line
        check_ok = self._checks_used() < script.CHECKS_PER_CALL      # BRAIN5: at most two checks a call
        asked = self._asked_questions()                  # BRAIN5: never the same question twice in a call
        why_us = script.asks_why_us(said)                # BRAIN5: facts + the ask, never a question back
        season_line = self._seasonal_line()              # SEASONAL: once a call, only where the note allowed it
        season_ok = self._seasonal_ok(said)
        facts = script.facts_on(self.ctx.limits)         # COMPANY-FACTS 17 Dec
        # STYLE 17 Dec: fresh reactions, an 'um' after the reaction on about half her turns (never two running),
        # contractions, plain words, a light tag on a reaction now and then - per sentence, as it streams
        sty = self._style(said, self._unclear(self.transcript[-1]))
        # SARAH-ACKS 18 Dec: her first words react to what they said, like real people ('Okay.' to information,
        # 'Lovely.' to a yes, 'Oh no.' to a problem of theirs, nothing in front of an answer); limits voice.react_fit
        fit_on = acks.on(self)
        sorry_on = acks.on(self, "react_sorry")
        stock_on = acks.on(self, "react_stock")         # SARAH-ACKS 8/ (Teacher #10): fewer stock openers
        heard = acks.heard_kind(said, unclear) if (fit_on or vary_on or okay_on) else None
        heard_any = heard if (fit_on or vary_on or okay_on) else acks.heard_kind(said, unclear)
        # HUMAN2 17 Dec: their mood (tags, no 'um' when annoyed / rushed / sad), one small-talk line a turn, Ray's
        # persona only on a briefed call and only when asked / in small talk, no life of her own otherwise
        soc = self._social_on()
        persona = self.persona()
        mood = social.mood(said) if soc else None
        if soc and mood is None and md.mood in ("annoyed", "frustrated"):   # SARAH-MOOD: annoyance social.py misses
            mood = "annoyed"
        sst = self._social_state()
        personal_q = social.personal(said) if soc else None
        persona_left = persona is not None and (personal_q is not None or (
            bool(social.small_talk(said)) and self._persona_said(persona) < 1))
        her_before = " ".join(str(t.get("text") or "") for t in self.transcript if t["who"] == "ai")
        life_dropped = small_said = False
        chat_turn = soc and bool(social.small_talk(said) or personal_q)   # HUMAN2: one chat line, then business
        # SARAH-SMALLTALK (limits voice.smalltalk): their 'how are you?' is answered before anything else, and she asks
        # it back at most once a call, only when they asked her and haven't said how they are or asked something else
        hello = soc and self._smalltalk_on()
        hay_open = hello and social.greeting_q(said)
        no_ask_back = hello and (not social.greeting_q(said) or social.real_question(said) or social.says_how(said)
                                 or self._asked_how())
        one_ask = hello and (chat_turn or mood in ("joking", "stressed", "happy", "sad"))   # Teacher's #14 (#288)
        side = self._side_stage(said) if hello else 0    # lesson 6: 1 = a chat turn (two chat lines), 2+ = back
        chat_n = 0
        confident = hello and mood != "annoyed" and md.mood != "annoyed"   # lesson 7: no sorry for calling
        if mood in ("annoyed", "rushed", "sad"):
            sty.um_wanted = False
        # SARAH-VOICE 18 Dec (Ray: 'give her emotions'): the delivery fits the turn - calm to annoyance, warmth to a
        # problem of theirs, a bright pitch, an even tune when they're rushed or unsure (limits voice.expressive)
        exp_on = delivery.on(self)
        feel = delivery.feeling(social.mood(said), md.mood, acks.heard_kind(said, unclear), pitching) if exp_on \
            else None
        um_free = sty.um_allowed                         # one 'um' a turn at most, and never two turns running
        if md.mood in ("annoyed", "frustrated", "busy"):   # SARAH-MOOD (Ray #23: 'why are you mumbling, bumbling';
            sty.um_wanted, um_free = False, False        # lesson 8: a busy caller) - no 'um' at all
        her_lines = [str(t.get("text") or "") for t in self.transcript if t["who"] == "ai"]
        held_q = None                                    # SARAH-MOOD: her question, said after the substance
        blame_dropped = False                            # SARAH-MOOD: a sentence of apology / self-blame went
        # SARAH-STYLE 17 Dec (robot report): one reaction a turn (the filler counts), lists cut to three items, and one
        # word ceiling for the whole turn counted the scorer's way (limits voice.reply_shape, default on)
        shape = self._switch("reply_shape", True)
        reacted = bool(filler)                           # a reaction has been said this turn
        spare = None                                     # a stacked reaction set aside - said only if nothing follows
        ceiling = script.turn_ceiling(self.ctx.limits, answering) if shape else 0
        # SARAH-WORDS 18 Dec (robot calls vs 11,407 real calls): her own sentences without the AI tells the earlier
        # filters let through (limits voice.words_tidy, default 'robot': robot calls only until Ray says)
        wtidy = wording.Tidy(self.transcript[:-1], busy=busy, opened=bool(filler)) \
            if self._switch("words_tidy", "robot") else None
        # SARAH-QA 18 Dec (Teacher #3: 'The team will confirm that for you.' 52 times in 58 robot calls): a limit drops
        # only the clause that breaks it; a sentence with nothing left is not said and she goes on - FALLBACK only when
        # they asked something only the team can answer (limits voice.clause_drop, default 'robot')
        clause_drop = self._switch("clause_drop", "robot")
        team_q = clause_drop and script.asks_for_team(said)
        cut_dropped = False
        # SARAH-WORDS / the lead 18 Dec (Ray's calls #16, #20-#23: a line said again word for word): a model sentence
        # of 5+ words she already said on this call is not said again (limits voice.no_repeat, 'robot': robot calls +
        # Ray's test phone); nothing left -> the model once more with a note, then a short stand-by line
        rguard = wording.RepeatGuard([str(t.get("text") or "") for t in self.transcript[:-1] if t["who"] == "ai"]) \
            if self._switch("no_repeat", "robot") else None
        repeat_skipped: list[str] = []
        try:
            if self.llm is None:
                self.llm = make_llm(self.ctx)
            out = self._model(self._system(), self._prompt())       # LATENCY: maybe started ahead
            if soc and social.small_talk(said):
                sst["small_talk"] += 1                   # HUMAN2: their small-talk turns (the note shortens after 2)
            pieces = iter([out]) if isinstance(out, str) else out
            buf = ""
            for piece in itertools.chain(pieces, [None]):
                if piece is not None:
                    buf += piece
                    sentences, buf = naturalness.split_sentences(buf)
                else:
                    sentences, buf = ([buf.strip()] if buf.strip() else []), ""
                for tag, snt in naturalness.tagged(sentences):   # HUMAN-B: an emotion tag is for the voice only
                    if script.ends(snt):
                        end = True
                    words, why = script.check_reply(snt, self.row["company"] if self.row else None,
                                                    facts=facts, persona=persona,   # HUMAN2: a life only if Ray's
                                                    clause_drop=clause_drop)        # persona, on this call, says it
                    if clause_drop and why is None and getattr(words, "why", ""):
                        self.ctx.db.log_event("voice_reply_filtered", None, "voice",     # SARAH-QA: a clause went,
                                              {"call": self.call_id, "why": f"clause cut ({words.why})"})   # the rest
                    elif clause_drop and why in script.CUT_WHYS and not words:           # is said
                        if not team_q:                   # nothing left and nothing asked of the team: not said
                            self.ctx.db.log_event("voice_reply_filtered", None, "voice",
                                                  {"call": self.call_id, "why": f"sentence dropped ({why})"})
                            why, cut_dropped, moved_on = None, True, True
                            continue
                        words = script.FALLBACK          # Ray: what she can't answer -> the team will confirm
                    soc_drop = None
                    if why == "human life":
                        life_dropped = True
                    elif soc and not why and words:
                        soc_drop = self._social_drop(words, persona, persona_left, her_before,
                                                     small_said and chat_turn and not (side == 1 and chat_n < 2))
                        if soc_drop == "persona":
                            life_dropped = True
                        elif soc_drop is None:
                            if social.is_small_talk(words) or (chat_turn and social.is_chat(words)):
                                small_said = True
                                chat_n += 1
                            if persona is not None and persona.claims(words) and script.LIFE_CLAIM.search(words):
                                persona_left = False     # one persona detail a turn (more only when they ask again)
                    if soc_drop:
                        self.ctx.db.log_event("voice_reply_filtered", None, "voice", {"call": self.call_id,
                                                                                     "why": f"social: {soc_drop}"})
                        continue
                    if no_ask_back and not why and words and social.asks_how(words):   # SARAH-SMALLTALK: never
                        cut = social.strip_ask_back(words)       # 'how are you?' twice, unasked, or over their news
                        self.ctx.db.log_event("voice_reply_filtered", None, "voice",
                                              {"call": self.call_id, "why": "smalltalk: asked how they are"})
                        if not cut:
                            continue
                        words = cut
                    if one_ask and not why and words and words.rstrip().endswith("?"):   # SARAH-SMALLTALK (#288):
                        cut = social.one_ask(words)          # after small talk, one ask a turn - never 'X, or Y?'
                        if cut != words:
                            self.ctx.db.log_event("voice_reply_filtered", None, "voice",
                                                  {"call": self.call_id, "why": "smalltalk: second ask in one question"})
                            words = cut
                    if not why and words and intro_known:    # SARAH-FLOW (#18): 'Hi there, yeah, it's Sarah,
                        cut = script.drop_intro(words)       # calling from ConstFix.' -> 'Hi there!'
                        if cut != words:
                            self.ctx.db.log_event("voice_reply_filtered", None, "voice",
                                                  {"call": self.call_id, "why": "intro again"})
                            words = cut
                            if not words:
                                continue
                    if not why and words and desc_said and self._DESC.search(words):   # SARAH-FLOW (#23): what
                        cut = self._strip_desc(words)                   # we are, once a call
                        self.ctx.db.log_event("voice_reply_filtered", None, "voice",
                                              {"call": self.call_id, "why": "what we are, again"})
                        if not cut:
                            moved_on = True
                            continue
                        words = cut
                    if not why and words and self._dangling(words, spoken):   # SARAH-FLOW (#23 T5)
                        self.ctx.db.log_event("voice_reply_filtered", None, "voice",
                                              {"call": self.call_id, "why": "ask before the reason"})
                        dangling = True
                        continue
                    if not why and words and confirmed and script.recap(words):   # SARAH-FLOW (#18)
                        self.ctx.db.log_event("voice_reply_filtered", None, "voice",
                                              {"call": self.call_id, "why": "said back what they confirmed"})
                        moved_on = True
                        continue
                    if md_on and busy and not why and words and script.turn_done(words, 0, 0):   # SARAH-MOOD: a busy
                        one = moodread.one_option(words)         # caller's either/or keeps one option - a better time,
                        if one != words and self._time_ask(one) and self._said_yes_to_time():   # or the email when
                            one = moodread.one_option(words, second=True)   # BRAIN6 would drop a time ask (they
                        if moodread.words(one) > moodread.BUSY_Q_MAX:        # already said yes to the time); lesson 8
                            one = moodread.BUSY_Q_EMAIL if self._time_ask(moodread.BUSY_Q) and \
                                self._said_yes_to_time() else moodread.BUSY_Q   # (Teacher's #9): about 4 words
                            self.ctx.db.log_event("voice_reply_filtered", None, "voice",
                                                  {"call": self.call_id, "why": "busy: the short question"})
                        words = one
                    if not why and words:                # BRAIN2: never a name they didn't clearly give ('Thanks, Roy.')
                        words = script.drop_unclear_name(words, callers, given)
                        words = script.drop_self_talk_lead(words) or words     # BRAIN6: 'Let me be clearer: ...'
                        drop = self._drop_why(words, clarified, soft_unclear, callers, company, given, check_ok,
                                              asked, why_us, said)
                        if not drop and season_line and script.is_seasonal(words, season_line):
                            if season_ok:
                                season_ok = False        # SEASONAL: said now - never again on this call
                            else:
                                drop = "seasonal line not here"
                                self.ctx.db.log_event("voice_reply_filtered", None, "voice",
                                                      {"call": self.call_id, "why": drop})
                                moved_on = True
                                continue
                        if not drop and script.winds_down(words):
                            end = True                   # BRAIN5 (call 14): 'this isn't a great moment ...' -> the close
                        if drop:                         # BRAIN4: asked again / a made-up bad line / a firm's name
                            self.ctx.db.log_event("voice_reply_filtered", None, "voice",
                                                  {"call": self.call_id, "why": drop})
                            moved_on = True
                            continue
                    if why == "gas" and gas_aside and not gas_seen:   # SARAH-FLOW (robot #271: 'Awful morning, the
                        self.ctx.db.log_event("voice_reply_filtered", None, "voice",   # boiler's gone at home.' got
                                              {"call": self.call_id, "why": "boiler in passing"})   # the gas line):
                        why, moved_on = None, True       # their own boiler, not a question - the sentence goes, the
                        continue                         # rest is said (or she moves on), never the gas line
                    if why == "gas" and gas_seen:        # SARAH-FLOW: the gas line was said already - this sentence
                        self.ctx.db.log_event("voice_reply_filtered", None, "voice",   # just goes (never twice)
                                              {"call": self.call_id, "why": "gas line again"})
                        why, gas_dropped = None, True
                        continue
                    if let_go and not why and words and script.pushes_again(words):
                        self.ctx.db.log_event("voice_reply_filtered", None, "voice",   # SARAH-OBJECTIONS 2: never a
                                              {"call": self.call_id, "why": "pushed after a second no"})   # 2nd try
                        end = True
                        continue
                    if objection and not why and words and script.email_line(words) and (
                            script.same_email_line(words, email_before) or (why_email and not n_said)):
                        self.ctx.db.log_event("voice_reply_filtered", None, "voice", {   # SARAH-OBJECTIONS 8 (Ray's
                            "call": self.call_id, "why": "email line again" if script.same_email_line(   # #20-#22):
                                words, email_before) else "email line before the why"})   # once a call; why first
                        email_dropped = True
                        continue
                    if objection and not why and words and script.gives_up(words):
                        self.ctx.db.log_event("voice_reply_filtered", None, "voice",   # SARAH-OBJECTIONS 5 (Ray's #23:
                                              {"call": self.call_id, "why": "apologised for herself"})   # 'that's on me')
                        gave_up = True
                        continue
                    if objection and not why and words and (script.unasked_fact(words, said, last_ai) or (
                            fact_dropped == "just" and script.follows_on(words))):
                        self.ctx.db.log_event("voice_reply_filtered", None, "voice",   # SARAH-OBJECTIONS 7 (Ray's #20
                                              {"call": self.call_id, "why": "a fact nobody asked for"})   # T18: 'I
                        fact_dropped = "just"                                            # never even asked you
                        continue                                                         # about that'); its 'So
                    if fact_dropped == "just":                                           # you're covered ...' too
                        fact_dropped = True
                    if objection and not why and words and (script.exit_ask(words) or script.weak_ask(words)):
                        ask = self._clear_ask_fits(spoken, held, ceiling, email_before) if clear_ok else None
                        if ask:
                            self.ctx.db.log_event("voice_reply_filtered", None, "voice",   # SARAH-OBJECTIONS 5: one
                                                  {"call": self.call_id, "why": "weak ask -> the clear ask"})   # clear
                            words, clear_ok = ask, False                                                       # ask
                        elif script.exit_ask(words):
                            self.ctx.db.log_event("voice_reply_filtered", None, "voice",   # an exit offer is never
                                                  {"call": self.call_id, "why": "exit offer"})   # said (#23 T25)
                            gave_up = True
                            continue
                    if not why and words and ((busy and script.keeps_going(words)) or
                                              (who_again and script.same_line(words, script.BRIEFED_WHO)) or
                                              (desk and (gatekeeper.pushes(words) or gatekeeper.takes_role(words))) or
                                              ((desk or held_back) and gatekeeper.selling(words)) or
                                              (desk_msg and gatekeeper.asks_email(words))):
                        self.ctx.db.log_event("voice_reply_filtered", None, "voice", {   # GATEKEEPER 5: never the
                            "call": self.call_id, "why": "kept going after 'can't talk'" if busy else   # desk's role
                            "pushed past the front desk" if desk and gatekeeper.pushes(words) else
                            "took the front desk's role" if desk and gatekeeper.takes_role(words) else
                            "asked the desk for an email (ours follows)" if desk_msg and gatekeeper.asks_email(words)
                            else "sold to the front desk" if desk or held_back else "who line again"})
                        continue
                    # SARAH-MOOD (#280 #298 #299 #306): busy / hold on - a few words, not 25: one tiny reaction, then
                    # (busy only) her one plain question (kept above); any other statement goes
                    if md_on and not why and words and (busy or md.mood in ("holding", "trailing")) and \
                            not (busy and script.turn_done(words, 0, 0)):
                        if n_said or short_said or moodread.words(words) > moodread.BUSY_REACTION_MAX or \
                                ("?" in words and (md.mood != "trailing" or moodread.words(words) > 2)):   # 'Mm?'
                            self.ctx.db.log_event("voice_reply_filtered", None, "voice",
                                                  {"call": self.call_id, "why": "busy / hold on: kept it short"})
                            continue
                        if busy:
                            words = moodread.core_reaction(words)   # lesson 8: 'Oh, no problem at all.' -> 'No problem.'
                        short_said = True
                    if why in ("invented", "human life", "client named") or \
                            (not why and unclear and script.takes_compliment(words)) or \
                            (not why and sty.on and style.fake(words)) or (not why and wrap and script.pitches(words)):
                        self.ctx.db.log_event("voice_reply_filtered", None, "voice", {
                            "call": self.call_id, "why": why or ("fake familiarity / urgency" if style.fake(words)
                                                                 else "pitch after a wrap-up" if wrap and
                                                                 script.pitches(words) else
                                                                 "compliment on unclear words")})
                        client_dropped = client_dropped or why == "client named"   # SARAH-FLOW: never the end
                        moved_on = moved_on or why == "client named"   # Ray's #19: never 'The team will confirm
                        why = None                       # BRAIN: that sentence is not said; her next one may be
                        continue                         # that for you.' for a name - she moves on (_move_on)
                    if stock_on and not why and words and not n_said and (reacted or not first) and \
                            acks.stock_opener(words) and not wording.protected(words):   # LEAD 0244: an AI line
                        #                            is never touched (SARAH-MOOD's test; words.protected)    # SARAH-ACKS 8/: 'Mm, okay. Fair question. Um, ...' - the
                        words = acks.no_stock(words, after_reaction=True)      # stock line after her reaction goes
                        if not words:
                            continue
                    if shape and not why and words and not n_said:
                        if reacted and style.opens_with_reaction(words):     # SARAH-STYLE: 'Got it. Brilliant,
                            rest = style.strip_stacked(words)                # thanks. So, um, ...' -> 'Got it. So, ...'
                            if not rest:
                                spare = spare or (tag, words)
                                continue
                            words = rest
                    if shape and not why and words:
                        words = script.split_long(script.short_list(       # SARAH-STYLE: never a list read
                            words, script.TRADES_MAX_ITEMS if trades_q else script.LIST_MAX_ITEMS))   # out (9/:
                                                                             # asked what trades - the whole answer)
                    if wtidy is not None and not why and words:  # SARAH-WORDS: no AI tells (limits
                        words = wtidy.sentence(words)            # voice.words_tidy; never a fixed / AI / opt-out line)
                        if not words:
                            moved_on = moved_on or wtidy.blame_dropped   # SARAH-WORDS 6/: a self-blame run went -
                            continue                                     # nothing else said: she moves on (_move_on)
                    if confident and not why and words and moodread.apology(words):   # SARAH-SMALLTALK lesson 7:
                        cut = moodread.drop_apology(words)   # confident, not apologetic - no 'sorry' for ringing or
                        if cut != words:                     # for their time (repairs and sympathy never count)
                            self.ctx.db.log_event("voice_reply_filtered", None, "voice",
                                                  {"call": self.call_id, "why": "smalltalk: no apology for calling"})
                            words = cut
                            if not words:
                                continue
                    if md_on and not why and words and md.mood == "frustrated":   # SARAH-MOOD (Ray #23): annoyed
                        if not n_said and script.turn_done(words, 0, 0) and not end:   # a question before anything
                            held_q = held_q or (tag, words)   # of substance waits: what they asked for comes first
                            continue
                        if not n_words:                  # with her - no 'Got it.', no talk about herself, no line
                            words = moodread.cheap_ack(words)   # said before: one calm acknowledgement, then what they
                            if not words:                       # asked for, given properly
                                continue
                        if moodread.defensive(words) or (not md.asked and moodread.repeats(words, her_lines)):
                            self.ctx.db.log_event("voice_reply_filtered", None, "voice",   # (a line said before stays
                                                  {"call": self.call_id, "why": "said before / arguing (annoyed "   # when
                                                   "caller)"})                             # they've just asked what
                            continue                                                       # the call is about)
                    if md_on and not why and words and moodread.self_blame(words):   # SARAH-MOOD: talk about her own
                        if sorry_said or md.mood == "frustrated":    # muddling is an apology too - once a call, never
                            self.ctx.db.log_event("voice_reply_filtered", None, "voice",   # to a caller annoyed with
                                                  {"call": self.call_id, "why": "sorry again"})   # her (Ray #23: five)
                            blame_dropped = True
                            continue
                        sorry_said = True
                    if md_on and not why and words and moodread.apology(words):   # SARAH-MOOD: sorry once a call
                        if sorry_said or md.mood == "frustrated":    # (none at all to a caller annoyed with her)
                            cut = moodread.drop_apology(words)
                            if cut != words:
                                self.ctx.db.log_event("voice_reply_filtered", None, "voice",
                                                      {"call": self.call_id, "why": "sorry again"})
                                words = cut
                                if not words:
                                    blame_dropped = True
                                    continue
                        sorry_said = sorry_said or moodread.apology(words)
                    if not why and words and script.pleasantry(words):   # BRAIN2: 'Thanks for your time, bye for
                        if end:                          # now.' + the close = thanks twice (robot #4/#5/#14): with
                            continue                     # [END] it is dropped; else held until we know
                        if held is None and not want_q:
                            held = (tag, words)
                            continue
                        if held is not None:             # SARAH-PITCH (ray22-2): a second pleasantry straight after
                            continue                     # the held one ('Lovely, thanks. Have a good day.') is not said
                    if not why and words:
                        if first:
                            words = script.vary_reaction(words, last_reaction)
                            words = script.calm_reaction(words, said, unclear or wrap)   # BRAIN: no 'Brilliant'
                            words = script.unasked_sure(words, said)     # BRAIN4: no 'Sure.' when nothing was asked
                            words = script.no_ack_on_greeting(words, said)   # SARAH-FLOW (#18): no 'Got it.' to 'Hi'
                            if not words:
                                continue
                            words = script.no_ack_before_answer(words, said) if words else words   # BRAIN6
                            if not words:
                                continue
                            if heard and fit_on:         # SARAH-ACKS: a reaction that fits what they said
                                words = acks.fit(words, heard, sty.used, acks.opener(last_ai) if vary_on else None)
                                if not words:
                                    continue
                            words = acks.no_got_it(words, heard_any, last_ai)    # SARAH-ACKS 7/: every call
                            if not words:
                                continue
                            if stock_on and not filler and not wording.protected(words):   # SARAH-ACKS 8/: no
                                words = acks.no_stock(words, heard_any, last_ai, sty.used)   # 'Fair point,' (LEAD
                                #                                    0244: never on an AI / opt-out / fixed line)
                                if not words:
                                    continue
                            if okay_on and not filler:   # SARAH-ACKS 5/: plain information -> 'Okay.'
                                words = acks.okay_first(words, heard, last_ai)
                            if vary_on and not filler:   # SARAH-ACKS 2/: not the word her last line opened with
                                words = acks.not_again(words, last_ai, heard, sty.used)
                                if not words:
                                    continue
                            if sorry_on:                 # SARAH-ACKS 4/: 'Sorry,' only to ask again / to apologise
                                words = acks.sorry_less(words)
                                if not words:
                                    continue
                            words = script.vary_opener(words, last_ai)   # PROMPT-35: not the same opener twice
                        was_first, first = first, False
                        words, kept = script.tidy_um(words, um_free)
                        words, tag = sty.sentence(words, tag)        # STYLE (fixed lines never come here)
                        if soc:                                      # HUMAN2: the tag that fits their mood
                            tag = tag if social.tag_ok(tag, mood, sst["laughed"], sst["cheered"]) else None
                            want = social.tag_for(mood, sty.allow, sst["laughed"], sst["cheered"]) if was_first \
                                else None
                            if want and tag in (None, "[warmly]"):
                                tag = want
                            if tag in ("[laughs softly]", "[chuckles]"):
                                sst["laughed"] = True
                            elif tag == "[cheerfully]":
                                sst["cheered"] = True
                        if exp_on:                                   # SARAH-VOICE: the delivery fits the turn
                            tag = delivery.apply(tag, words, feel, was_first, sst,
                                                 pitching and script.pitches(words))[0]
                        um_free = um_free and not kept and not style.has_um(words)
                    if why == "empty":
                        why = None
                        continue
                    if room and not want_q and not why and words and not script.turn_done(words, 0, 0) and \
                            n_words + len(words.split()) > room:    # SARAH-MOOD: short back to a curt caller
                        words = moodread.cut(words, max(room - n_words, moodread.STATEMENT_MIN))
                    if not want_q and not why and words:     # BRAIN2: one sentence that alone runs past the turn's
                        n = len(words.split())               # words is cut at a comma (a question keeps its last
                        if n > mw and not script.turn_done(words, 0, 0):            # clause)
                            words = (moodread.cut if room else script.shorten)(words, max(mw - n_words, 12))
                        elif script.turn_done(words, 0, 0) and n_words + n > mw + 8:
                            words = script.shorten(words, max(mw - n_words, TRIM_Q_MAX_WORDS))
                    if md.asked >= 2 and md.mood == "rushed" and not why and words and n_said and \
                            script.turn_done(words, 0, 0):   # SARAH-MOOD (#272): in a hurry, two questions - she
                        self.ctx.db.log_event("voice_reply_filtered", None, "voice",   # answers them and stops;
                                              {"call": self.call_id, "why": "rushed: no question back"})   # no
                        trimmed = True                   # question of her own this turn
                        break
                    if answering and not why and words and script.turn_done(words, 0, 0) and n_words and \
                            n_words + len(words.split()) > mw:
                        trimmed = True                   # BRAIN6: the answer is said - her question goes, not it
                        break
                    if (not answering or pitching) and mw and not want_q and not why and words and not end and \
                            n_words >= STYLE_IDEA_WORDS \
                            and n_words + len(words.split()) > (mw - PITCH_ASK_ROOM if pitching else mw) and \
                            not script.turn_done(words, 0, 0):
                        want_q = True                    # STYLE: one idea a turn - a 2nd statement that would run past
                    if want_q:                           # TIMING 17 Dec (call 9: her turn stopped after two long
                        is_q = not why and words and script.turn_done(words, 0, 0) and \
                            len(words.split()) <= TRIM_Q_MAX_WORDS   # statements, its question cut - the caller
                        if not is_q:                     # had no idea it was their turn): statements are skipped,
                            if why:                      # the question that follows is said, and she stops there
                                self.ctx.db.log_event("voice_reply_filtered", None, "voice",
                                                      {"call": self.call_id, "why": why})
                            why, skipped = None, skipped + 1
                            if skipped >= TRIM_Q_LOOKAHEAD:
                                trimmed = True
                                break
                            continue
                    if md_on and moodread.simpler(md.mood) and not why and words:   # SARAH-MOOD: confused /
                        words = moodread.plainer(words)          # unsure: short sentences, a list of two
                    if ceiling and not why and words:   # SARAH-STYLE: the whole turn within the ceiling
                        room = ceiling - sum(script.spoken_count(x) for x in spoken) - \
                            (script.spoken_count(held[1]) if held is not None else 0)
                        if script.spoken_count(words) > room:
                            fit = _fit(words, room)
                            if fit:
                                words = fit
                            elif n_said:                 # said something real already: this one is not started
                                trimmed = True
                                break
                    if (busy and why and why not in ("empty", "gas")) or \
                            ((desk or held_back) and why in gatekeeper.DROP_ON_DESK):
                        # SARAH-FLOW (robot #256: a call-back time
                        self.ctx.db.log_event("voice_reply_filtered", None, "voice",   # for a caller who can't talk
                                              {"call": self.call_id, "why": why})       # -> 'The team will confirm that
                        why = None                                                      # for you.'): it just goes - the
                        continue                                                        # close follows (below)
                    if why or total + len(words) > 400:
                        if why:
                            self.ctx.db.log_event("voice_reply_filtered", None, "voice",
                                                  {"call": self.call_id, "why": why})
                        else:
                            words = ""
                    if hay_open and words:                   # SARAH-SMALLTALK: 'how are you?' never ignored
                        if not why and not social.answers_how(words) and not social.only_hello(words):
                            words = f"{social.GOOD_THANKS} {words}"
                            self.ctx.db.log_event("voice_reply_filtered", None, "voice",
                                                  {"call": self.call_id, "why": "smalltalk: answered 'how are you'"})
                        hay_open = social.only_hello(words)
                    if words and not why and script.said_in(words, spoken + ([held[1]] if held else [])):
                        self.ctx.db.log_event("voice_reply_filtered", None, "voice",   # SARAH-FLOW: never the same
                                              {"call": self.call_id, "why": "said twice in one turn"})   # sentence
                        continue                                                          # twice in a turn
                    if rguard is not None and words and not why:    # SARAH-WORDS: never a line she said already
                        kept = rguard.keep(words)
                        if kept != words:
                            self.ctx.db.log_event("voice_reply_filtered", None, "voice",
                                                  {"call": self.call_id, "why": "said already on this call"})
                            self._count_metric("repeat_dropped", 1)
                            if not kept:
                                repeat_skipped.append(words)
                                continue
                            words = kept
                    if words and held is not None:       # BRAIN2: more follows - the held thanks is said first
                        h_tag, h_words = held
                        held = None
                        if not spoken or (filler and len(spoken) == 1):
                            self.gaps.append(self.clock() - t0)
                        total += len(h_words)
                        pending = h_words
                        yield naturalness.with_tag(h_tag, h_words), False
                        spoken.append(h_words)
                        pending = None
                        n_words += len(h_words.split())
                    if words:
                        if len(spoken) == (1 if filler else 0) and not total:
                            self.gaps.append(self.clock() - t0)
                        total += len(words)
                        pending = words
                        yield (words if why else naturalness.with_tag(          # never on a fixed line
                            tag, delivery.voice_words(words, feel) if exp_on else words)), False
                        spoken.append(words)
                        pending = None
                        n_words += len(words.split())
                        reacted = reacted or (not n_said and style.opens_with_reaction(words))   # SARAH-STYLE
                        n_said += len(words.split()) > 3          # 'Oh, lovely.' / 'Sure.' don't count
                        trimmed = script.turn_done(words, n_words, n_said, max_sent, mw)
                        if want_q:
                            trimmed = True               # the question: her turn ends here
                        elif trimmed and not end and not answering and not script.turn_done(words, 0, 0):
                            want_q, trimmed = True, False    # over length, no question: only its question now
                    if why or not words or trimmed:
                        break
                else:
                    continue
                break                                    # the rest is not spoken (finally: the model stops)
        except GeneratorExit:                            # barge-in: the transport stopped reading mid-reply
            if pending and not self.unsent:
                spoken.append(pending)                   # it went out (and was cut while being spoken)
            if spoken and not self.done:
                self._say("ai", " ".join(spoken), note="interrupted")
            raise
        except Exception as e:                           # noqa: BLE001 - a model problem ends the call politely
            self.ctx.db.log_event("voice_error", None, "voice", {"call": self.call_id, "error": type(e).__name__})
            bye = script.error_close(self.ctx.limits)
            self._say("ai", " ".join(spoken + [bye]))
            self._end("error")
            yield bye, True
            return
        finally:
            if trimmed and not end and pieces is not None:
                try:                                     # said enough: the rest is not spoken, but a goodbye
                    rest = " ".join(sentences) + " " + buf + "".join(p for p in pieces if p)   # ([END]) still ends
                    end = script.ends(rest)
                except Exception:                        # noqa: BLE001 - what was said stands
                    pass
            if hasattr(pieces, "close"):
                pieces.close()                           # an early stop: the model stops writing (spend recorded)
        if let_go:
            end = True                                   # SARAH-OBJECTIONS 2: a second no -> the close follows
        tail = []
        if why_email and not end and not busy and not any(len(x.split()) > 3 for x in spoken if x != filler):
            reason = script.CONTACT_REASON if email_kind == "ours" else script.EMAIL_REASON   # SARAH-OBJECTIONS 8:
            if not any(script.said_in(reason, [t]) for t in email_before):                    # the why, said plainly
                spoken.append(reason)                    # (never the same email line again)
                tail.append(reason)
        elif email_dropped and not end and not any(x != filler for x in spoken):
            moved_on = True                              # the repeat was all she had: move on (never FALLBACK)
        sold_nothing = bool(fact_dropped) and script.asked_kind(said) == "sell"   # 7: 'sell me' and only compliance
        if fact_dropped and not sold_nothing and not end and not any(x != filler for x in spoken):
            moved_on = True                              # SARAH-OBJECTIONS 7: the fact was all she had - move on
        if repeat_skipped and not end and not moved_on and rguard is not None and \
                all(x == filler or len(x.split()) <= 3 for x in spoken):
            # SARAH-WORDS (no_repeat): all she wrote was said before - once more with a note, then a stand-by line
            for words in self._no_repeat_retry(repeat_skipped[0], rguard, company):
                spoken.append(words)
                tail.append(words)
                rguard.add(words)
        if (gave_up or sold_nothing) and not end and not busy and \
                all(x == filler or len(x.split()) <= 3 for x in spoken):
            # SARAH-OBJECTIONS 5 (Ray's #23 T21 / T25 / T35): her apology or exit offer was all she had - never the
            # close or FALLBACK for it: the plain why-us (once a call) and the clear ask when it may be made
            restate = script.RESTATE_BACKUP if self._desc_said() else script.RESTATE   # SARAH-FLOW: what we are
            fill = [] if any(x in str(t.get("text") or "") for t in self.transcript if t["who"] == "ai"   # once
                             for x in (script.RESTATE, script.RESTATE_BACKUP)) else [restate]
            ask = self._clear_ask_fits(spoken + fill, held, ceiling, email_before) \
                if clear_ok or self._address_unanswered() else None
            fill += [ask] if ask else []
            if rguard is not None:                       # SARAH-WORDS (no_repeat): never the same ask word for word
                kept_fill = [k for k in (rguard.keep(x) for x in fill) if k]
                if kept_fill != fill:
                    self._count_metric("repeat_dropped", 1)
                fill = kept_fill
            for words in fill:
                spoken.append(words)
                tail.append(words)
            moved_on = moved_on or not fill              # nothing to add: BRAIN4's move-on, as before
        if moved_on and not end and not busy and held is None and \
                all(x == filler or len(x.split()) <= 3 for x in spoken):
            # BRAIN4/5: nothing of substance left ('I see. Right, thanks.' after a dropped check): move on, don't loop
            more = self._move_on(clarified, callers, company, soft_unclear, check_ok, asked, why_us, sty, said)
            if more:                                     # SARAH-ACKS 6/-7/ (Ray's #23 T28: 'Why did you say Got
                prev = spoken[-1] if spoken else last_ai     # it?'): the move-on's 'Got it, thanks.' -> 'Okay, thanks.',
                more = [x for x in [acks.no_got_it(more[0], heard_any, prev)] + more[1:] if x]   # every call
            if spoken and not any(len(x.split()) > 3 for x in more):
                more = []                                # a reaction of its own after hers: never 'Right, thanks.
            # SARAH-FLOW (robot #235: 'Got it, thanks. Got it, thanks. Is it you who ...'): the move-on reply's own
            # opening reaction / any sentence she has just said in this turn is not said again
            more = [x for i, x in enumerate(more) if not script.said_in(x, spoken) and
                    not (i == 0 and len(more) > 1 and script.reaction_of(x) and len(x.split()) <= 3 and
                         any(script.reaction_of(y) for y in spoken))]
            if rguard is not None and more:              # SARAH-WORDS (no_repeat): the move-on never says a line again
                kept_more = [k for k in (rguard.keep(x) for x in more) if k]
                if len(kept_more) < len(more):
                    self._count_metric("repeat_dropped", len(more) - len(kept_more))
                if not any(len(x.split()) > 3 for x in kept_more):
                    kept_more += self._no_repeat_retry(next(x for x in more if x not in kept_more) if
                                                       len(kept_more) < len(more) else more[-1], rguard, company) \
                        if len(kept_more) < len(more) else []
                more = kept_more
            for words in more:                           # Got it, thanks.
                spoken.append(words)
                tail.append(words)
                trimmed = True
            client_dropped = client_dropped or getattr(self, "_move_on_client", False)
            if getattr(self, "_move_on_ended", False) or (not any(len(x.split()) > 3 for x in more) and
                                                          not client_dropped and not cut_dropped):
                end = True                               # BRAIN5: nothing left to ask - the close, never FALLBACK
        if gas_dropped and not gas_lead and not end and not any(len(x.split()) > 3 for x in spoken if x != filler):
            spoken.append(script.GAS_LINE)               # SARAH-FLOW: nothing else to say but a gas offer (dropped):
            tail.append(script.GAS_LINE)                 # Ray's line after all - safer than any other words
            why = "gas"
        if dangling and not end and not any(self._LISTED.search(x) for x in spoken) and \
                not any("?" in x for x in spoken):       # SARAH-FLOW (#23 T5): the reason, then the ask
            more = self._move_on(clarified, callers, company, soft_unclear, check_ok, asked, why_us, sty, said,
                                 extra="Say why you're calling in one short sentence: to get ConstFix on their approved "
                                       "contractor list. Then one simple question.")
            more = [x for x in more if not script.said_in(x, spoken) and not self._dangling(x, spoken)]
            if rguard is not None:                       # SARAH-WORDS (no_repeat)
                kept_more = [k for k in (rguard.keep(x) for x in more) if k]
                if kept_more != more:
                    self._count_metric("repeat_dropped", 1)
                more = kept_more
            for words in more:
                spoken.append(words)
                tail.append(words)
        if held is not None and not end:                 # BRAIN2: no close follows - her thanks is said after all
            spoken.append(held[1])
            tail.append(naturalness.with_tag(held[0], held[1]))
        if not end and not busy and spoken and self._switch("objection_tips", "robot") and \
                not script.same_email_line(script.SEND_ADDRESS_ASK, [str(t.get("text") or "") for t in self.transcript
                                                                     if t["who"] == "ai"]) and \
                self._send_ask_due(spoken, said) and (not ceiling or sum(script.spoken_count(x) for x in spoken) +
                                                      script.spoken_count(script.SEND_ADDRESS_ASK) <= ceiling):
            spoken.append(script.SEND_ADDRESS_ASK)       # SARAH-OBJECTIONS 1: 'we'll send it over' -> where to
            tail.append(script.SEND_ADDRESS_ASK)         # (robot calls only until Ray says - OPEN DECISIONS)
        if busy and not end and not any("?" in x for x in spoken):
            # SARAH-FLOW (#175, #203, #205): they can't talk and she had no question for them (her pitch / 'I'll be
            # quick' dropped): she lets them go - the close (contact + opt-out + 'Thanks, bye.'), never more
            before = " ".join(spoken + [script.LET_GO])
            self._close(before)
            for t in tail + [script.LET_GO, script.close(self.ctx.limits, thanked=script.thanks_in(before))]:
                yield t, False
            return
        if desk_msg and not end and any(len(x.split()) > 3 for x in spoken if x != filler):
            end = True                                   # GATEKEEPER 7: the message is said - the close follows
        if desk and not end and not any(len(x.split()) > 3 for x in spoken if x != filler) and self.close_heard():
            end = True                                   # GATEKEEPER 7: the close was heard ('Okay, I'll pass that
            # on.' after it) - SARAH-FLOW's plain goodbye below, never the close twice and never FALLBACK
        if desk and not end and not any(len(x.split()) > 3 for x in spoken if x != filler):
            # SARAH-GATEKEEPER (robot #307 T4/T6): nothing left for the front desk (a time / a push dropped): Ray's
            # close - our email and the opt-out - is the message, never 'The team will confirm that for you.'
            before = " ".join(spoken)
            self._close(before)
            for t in tail + [script.close(self.ctx.limits, thanked=script.thanks_in(before))]:
                yield t, False
            return
        if wrap and not end and all(x == filler or script.pleasantry(x) for x in spoken):
            # BRAIN2: after 'okay, thanks' she had only pitch (dropped) or a thanks -> the close (it offers the opt-out
            # and says goodbye), never FALLBACK and never more pitch
            before = " ".join(spoken)
            self._close(before)
            for t in tail + [script.close(self.ctx.limits, thanked=script.thanks_in(before))]:
                yield t, False
            return
        if spare is not None and (not spoken or (filler and len(spoken) == 1)):
            spoken.append(spare[1])                      # SARAH-STYLE: the set-aside reaction was all she had
            tail.append(naturalness.with_tag(spare[0], spare[1]))
        if (not spoken or (filler and len(spoken) == 1)) and not end and life_dropped:
            # HUMAN2: all she wrote claimed a life of her own - a personal question gets the honest 'I'm an AI, so no
            # weekend for me'; a life nobody asked about gets the truth line, as before
            honest = social.honest_line(said) if personal_q else script.AI_TRUTH
            spoken.append(honest)
            tail.append(honest)
            why = None if personal_q else "claimed a life of her own"
        if (client_dropped or cut_dropped) and not end and (not spoken or (filler and len(spoken) == 1)):
            ack = acks.plain_ack(filler or last_ai)      # SARAH-ACKS 7/: 'Okay.' (never 'Got it.' - Ray's #23 T28),
            spoken.append(ack)                           # SARAH-FLOW (#19): never 'The team will confirm that for
            tail.append(ack)                             # you.' for a name she may not say - 'Got it.' and go on
        if gas_lead and not spoken and not end:         # SARAH-FLOW: Ray's gas line was the turn - nothing to add
            return
        if hay_open and (not spoken or (filler and len(spoken) == 1)) and not end:
            hi = social.honest_line(said)                # SARAH-SMALLTALK: nothing usable after 'how are you?' -
            hi = social.strip_ask_back(hi) if no_ask_back else hi        # the honest how-are-you line, not FALLBACK
            spoken.append(hi)
            tail.append(hi)
        if (not spoken or (filler and len(spoken) == 1)) and not end and self._fallback_last():
            # SARAH-FLOW (robot calls #310, #312, #316 after the model switch: 'The team will confirm that for you.'
            # to every turn, 6-8 times running, naturalness 2-4/100): nothing usable twice running - she lets them go
            # with Ray's close, never the same stock line again
            text = f"{script.LET_GO} {script.close_and_bye(self.ctx.limits)}"
            self._say("ai", " ".join(x for x in spoken + [text] if x), note="close: no usable reply twice running")
            self._end("talked")
            for t in tail:
                yield t, False
            yield text, True
            return
        if not end and (md.mood == "frustrated" or blame_dropped) and \
                not any(len(x.split()) > 3 for x in spoken if x != filler):   # (a question or OBJECTIONS' clear ask
            # said already stands on its own - nothing is added after it)
            # SARAH-MOOD (Ray #23): annoyed with her, or only apologies / talk about herself were dropped, and nothing of
            # substance left (all talk about herself / lines said before): one calm acknowledgement and why we're calling (once a call; after that the acknowledgement
            # alone) - never 'The team will confirm that for you.' and never her old line again
            acked = any(script.reaction_of(x) or re.match(r"(?i)\W*(?:you'?re right|fair (?:enough|point))", x)
                        for x in spoken)
            fresh = not moodread.repeats(moodread.CLEARER, her_lines)     # never the clearer line twice a call
            more = ([] if acked else [moodread.CLEARER_ACK if fresh else moodread.ACK_ONLY]) + \
                ([moodread.CLEARER] if fresh else [])
            spoken += more
            tail += more
            self.ctx.db.log_event("voice_reply_filtered", None, "voice",
                                  {"call": self.call_id, "why": "annoyed caller: nothing left - clearer line"})
        if held_q is not None and not end and not script.said_in(held_q[1], spoken):
            spoken.append(held_q[1])                     # SARAH-MOOD: her held question, after what they asked for
            tail.append(naturalness.with_tag(held_q[0], held_q[1]))
        if md.mood in ("holding", "trailing") and not spoken and not end:   # SARAH-MOOD: 'hold on' / a half-sentence
            short = moodread.HOLD_REPLY if md.mood == "holding" else moodread.TRAIL_REPLY   # - a word, then she waits
            spoken.append(short)
            tail.append(short)
        if (not spoken or (filler and len(spoken) == 1)) and not end:     # the model said nothing usable
            spoken.append(script.FALLBACK)
            tail.append(script.FALLBACK)
            why = why or "empty"
        if end_after and not end and any(len(x.split()) > 3 for x in spoken if x != filler):
            end = True                                   # SARAH-FLOW (#20): the cap - answered, now the close
        if end and self.close_heard():                   # SARAH-FLOW (#20): the close was heard already - never again
            self._say("ai", " ".join(spoken + [script.GOODBYE]), note="goodbye: the close was heard already")
            self._end("talked")
            for t in tail:
                yield t, False
            yield script.GOODBYE, True
            return
        if side >= 2 and not end and spoken and not any(social.on_business(x) for x in spoken) and \
                not any(t["who"] == "ai" and social.BRIDGE in str(t.get("text") or "") for t in self.transcript):
            spoken.append(social.BRIDGE)                 # SARAH-SMALLTALK lesson 6: a turn of chat is enough -
            tail.append(social.BRIDGE)                   # always back to ConstFix (Ray 01:40)
        if end:                                          # done / not interested / bad time: the close first
            said_before = " ".join(spoken)
            thanked = script.thanks_in(said_before)      # BRAIN2: her own thanks already said -> not again
            self._close(said_before if why in (None, "empty") else "")
            if why not in (None, "empty"):               # the replaced reply was already said: keep it in the log
                self.transcript[-1]["text"] = " ".join(spoken + [script.close(self.ctx.limits, thanked)])[:600]
            tail.append(script.close(self.ctx.limits, thanked))
        else:
            self._say("ai", " ".join(spoken), note=f"replaced ({why})" if why and why != "empty" else
                      "trimmed (stopped at the question / turn length)" if trimmed or skipped else None)
        for t in tail:                                   # the transcript is written first: a barge-in loses nothing
            yield t, False

    def hung_up(self) -> None:
        """The line closed (either side) before the conversation ended."""
        self.cancel_ahead()
        if not self.done:
            self._end("talked" if self.turns else "no_conversation")
