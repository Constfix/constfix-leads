"""One AI phone conversation, independent of the phone line (B4, 16 Dec). Used by both transports: the SIP agent
(agent.py: Asterisk -> Pipecat speech-to-text -> HERE -> text-to-speech) and the Twilio relay (relay.py:
ConversationRelay text -> HERE -> text). So the rules are the same whatever carries the call:

  - every caller turn is checked for opt-out words FIRST ('we never agreed', 'don't call', 'remove us' ...): the
    assistant ends politely and the number + company go on the do-not-contact list at once (consent.withdraw);
  - the opening: Ray's line for a firm whose whole team was told the caller is an automated assistant (consent
    team_briefed, only from Ray), else 'Hi, it's Sarah, ConstFix's virtual assistant ...' (script.opening);
  - 'am I talking to a real person / a robot?' is answered in code, always the truth: script.AI_DISCLOSURE ('I'm
    ConstFix's automated calling assistant, not a person ...'); a model reply claiming or implying to be a person,
    giving her a human job title or role (manager, staff, 'one of the team', 'from our office', colleagues) or
    inventing a private life (age, home, family, an office / desk) is replaced by the same line;
  - an answerer who plainly doesn't know ConstFix or Sarah ('who?', 'what company?', 'is this a sales call?') hears
    script.UNBRIEFED_LINE next ('I'm ConstFix's automated calling assistant, not a person ...');
  - every assistant reply passes script.check_reply() before it is spoken (no other price, no times / dates, no
    booking, no gas, no fire-door certification ...); a reply that breaks a rule is replaced by 'Ray will email you
    about that.';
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

import json
import time
from datetime import datetime, timezone

from . import consent, script

MAX_TURNS = 14
# lead 16 Dec: a call lasts at most 5 minutes (Twilio TimeLimit too); the close starts by CLOSE_AT_S so it and the wait
# after it fit inside; after the close, CLOSE_SILENCE_S of silence -> 'Goodbye.' and hang up (tick(), every second)
MAX_CALL_S = 300
CLOSE_AT_S = 255
CLOSE_SILENCE_S = 15


def make_llm(ctx):
    """A separate client on the cheap model (limits voice.model, default Claude Haiku), same key / AI spend cap."""
    from ..llm import LLM
    base = getattr(ctx, "llm", None)
    model = str(ctx.limits.get("voice", "model", default="claude-haiku-5-5") or "claude-haiku-5-5")
    llm = LLM(getattr(base, "provider", None) or ctx.settings.llm_provider, getattr(base, "key", None)
              or ctx.settings.llm_key, model, db=ctx.db)
    if base is not None and getattr(base, "cap_fn", None):
        llm.cap_fn = base.cap_fn
    return lambda system, user: llm.complete(system, user, max_tokens=160, purpose="voice_call")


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
        self.closed_at: float | None = None

    # ---------------------------------------------------------------- transcript
    def _say(self, who: str, text: str, note: str | None = None) -> None:
        self.transcript.append({"who": who, "text": text[:600], **({"note": note} if note else {})})
        self.ctx.db.execute("UPDATE voice_calls SET transcript=?, state=CASE WHEN state='dialing' THEN 'in_call' "
                            "ELSE state END WHERE id=?", (json.dumps(self.transcript), self.call_id))

    def _end(self, outcome: str) -> None:
        self.done, self.outcome = True, outcome
        metrics = {"turns": self.turns, "reply_gap_s": round(sum(self.gaps) / len(self.gaps), 2) if self.gaps else None,
                   "max_gap_s": round(max(self.gaps), 2) if self.gaps else None}
        self.ctx.db.execute("UPDATE voice_calls SET outcome=COALESCE(outcome, ?), state='done', ended_at=?, "
                            "metrics=? WHERE id=?", (outcome, _now(), json.dumps(metrics), self.call_id))
        self.ctx.db.execute("UPDATE call_consent SET last_outcome=? WHERE id=?", (outcome, self.call["consent_id"]))

    # ---------------------------------------------------------------- the conversation
    def briefed(self) -> bool:
        """Ray's word that the firm's whole team knows the caller is an automated assistant (consent.team_briefed:
        his list's group-poll column or his tick; never inferred). Missing / false -> 'virtual assistant'."""
        r = self.row
        return bool(r is not None and "team_briefed" in r.keys() and r["team_briefed"])

    def _who(self) -> str | None:
        return self.row["who"] if self.row is not None else None

    def opening(self) -> str:
        b = self.briefed()
        text = script.opening(b)
        self._say("ai", text, note="team briefed (Ray): no assistant line" if b else "virtual assistant said")
        return text

    def voicemail(self) -> str:
        """An answering machine: name + reason + how to reach us (PECR reg 24), then hang up."""
        text = script.voicemail(self.briefed(), self.ctx.limits)
        self._say("ai", text)
        self._end("voicemail")
        return text

    def _prompt(self) -> str:
        lines = [f"{'Assistant' if t['who'] == 'ai' else 'Caller'}: {t['text']}" for t in self.transcript[-20:]]
        return ("The call so far:\n" + "\n".join(lines) +
                "\n\nWrite the assistant's next words only (one or two short sentences).")

    def _noted(self, prefix: str) -> bool:
        return any(t["who"] == "ai" and str(t.get("note") or "").startswith(prefix) for t in self.transcript)

    def _closing(self) -> bool:
        """The close (contact details + 'if you'd rather we didn't call again, just say') was the last thing said."""
        last = next((t for t in reversed(self.transcript) if t["who"] == "ai"), None)
        return bool(last and str(last.get("note") or "").startswith("close"))

    def _close(self, before: str = "") -> tuple[str, bool]:
        """PECR reg 24: before hanging up - also on 'not interested' - who we are, how to reach us, the opt-out offer;
        then one more turn to hear 'don't call' (-> do-not-call) or anything else (-> goodbye)."""
        text = " ".join(x for x in (before, script.close(self.ctx.limits)) if x)
        self._say("ai", text, note="close: contact details + opt-out offer")
        self.closed_at = self.clock()
        return text, False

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
            if now - self.closed_at >= CLOSE_SILENCE_S or now - self.t_start >= MAX_CALL_S + CLOSE_SILENCE_S:
                self._say("ai", script.GOODBYE, note="silence after the close: hung up")
                self._end("talked" if self.turns else "no_conversation")
                return script.GOODBYE, True
            return None
        if now - self.t_start >= MAX_CALL_S:             # never reached in practice (the close comes at CLOSE_AT_S)
            text = f"{script.close(self.ctx.limits)} {script.GOODBYE}"
            self._say("ai", text, note="call length cap: close + goodbye")
            self._end("talked" if self.turns else "no_conversation")
            return text, True
        if now - self.t_start >= CLOSE_AT_S:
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
        self._store_email(email, kind)
        return self._close(script.EMAIL_THANKS)

    def hear(self, text: str) -> tuple[str, bool]:
        """The caller said `text` -> (what the assistant says, whether the call ends after it)."""
        if self.done:
            return "", True
        t0 = self.clock()
        said = " ".join((text or "").split())[:600]
        if not said:
            return "", False
        self.turns += 1
        self._say("them", said)
        if script.wants_out(said):                       # any time, the close included: do-not-call at once, logged
            consent.withdraw(self.ctx, self.call["consent_id"], f"said on the call: {said[:80]}")
            bye = script.opt_out_close(self.ctx.limits)
            self._say("ai", bye)
            self._end("opted_out")
            return bye, True
        if self._closing():                              # after the close: goodbye
            self._say("ai", script.GOODBYE)
            self._end("talked")
            return script.GOODBYE, True
        if script.asks_if_human(said):                   # the truth, in code, never left to the model
            self._say("ai", script.AI_DISCLOSURE, note="asked if a person: AI disclosed")
            self.gaps.append(self.clock() - t0)
            return script.AI_DISCLOSURE, False
        if script.unbriefed_answerer(said):              # Ray 16 Dec: they weren't briefed - say what she is first
            line = script.unbriefed_line()
            self._say("ai", line, note="answerer didn't know ConstFix / Sarah: automated assistant said")
            self.gaps.append(self.clock() - t0)
            return line, False
        got = self._email(said)
        if got is not None:
            self.gaps.append(self.clock() - t0)
            return got
        if self.turns > self.max_turns or self.clock() - self.t_start >= CLOSE_AT_S:
            return self._close()                         # turns / call-length cap: the close now
        try:
            if self.llm is None:
                self.llm = make_llm(self.ctx)
            raw = self.llm(script.system_prompt(self.row["company"] if self.row else None, self._who(),
                                                self.briefed()), self._prompt())
        except Exception as e:                           # noqa: BLE001 - a model problem ends the call politely
            self.ctx.db.log_event("voice_error", None, "voice", {"call": self.call_id, "error": type(e).__name__})
            bye = script.error_close(self.ctx.limits)
            self._say("ai", bye)
            self._end("error")
            return bye, True
        end = script.ends(raw)
        spoken, why = script.check_reply(raw)
        if why:
            self.ctx.db.log_event("voice_reply_filtered", None, "voice", {"call": self.call_id, "why": why})
        self.gaps.append(self.clock() - t0)
        if end:                                          # done / not interested / bad time: the close first
            return self._close(spoken if not why else "")
        self._say("ai", spoken, note=f"replaced ({why})" if why else None)
        return spoken, False

    def hung_up(self) -> None:
        """The line closed (either side) before the conversation ended."""
        if not self.done:
            self._end("talked" if self.turns else "no_conversation")
