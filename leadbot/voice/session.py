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
  - at most MAX_TURNS caller turns, then a polite close; a model error ends the call politely;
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
        text = script.opening(b, self._who())
        self._say("ai", text, note="team briefed (Ray): no assistant line" if b else "virtual assistant said")
        return text

    def voicemail(self) -> str:
        """An answering machine: name + reason + callback number only, then hang up."""
        text = script.voicemail(self.briefed())
        self._say("ai", text)
        self._end("voicemail")
        return text

    def _prompt(self) -> str:
        lines = [f"{'Assistant' if t['who'] == 'ai' else 'Caller'}: {t['text']}" for t in self.transcript[-20:]]
        return ("The call so far:\n" + "\n".join(lines) +
                "\n\nWrite the assistant's next words only (one or two short sentences).")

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
        if script.wants_out(said):
            consent.withdraw(self.ctx, self.call["consent_id"], f"said on the call: {said[:80]}")
            self._say("ai", script.OPT_OUT_CLOSE)
            self._end("opted_out")
            return script.OPT_OUT_CLOSE, True
        if script.asks_if_human(said):                   # the truth, in code, never left to the model
            self._say("ai", script.AI_DISCLOSURE, note="asked if a person: AI disclosed")
            self.gaps.append(self.clock() - t0)
            return script.AI_DISCLOSURE, False
        if script.unbriefed_answerer(said):              # Ray 16 Dec: they weren't briefed - say what she is first
            line = script.unbriefed_line(self._who())
            self._say("ai", line, note="answerer didn't know ConstFix / Sarah: automated assistant said")
            self.gaps.append(self.clock() - t0)
            return line, False
        if self.turns > self.max_turns:
            self._say("ai", script.CLOSE)
            self._end("talked")
            return script.CLOSE, True
        try:
            if self.llm is None:
                self.llm = make_llm(self.ctx)
            raw = self.llm(script.system_prompt(self.row["company"] if self.row else None, self._who(),
                                                self.briefed()), self._prompt())
        except Exception as e:                           # noqa: BLE001 - a model problem ends the call politely
            self.ctx.db.log_event("voice_error", None, "voice", {"call": self.call_id, "error": type(e).__name__})
            self._say("ai", script.ERROR_CLOSE)
            self._end("error")
            return script.ERROR_CLOSE, True
        end = script.ends(raw)
        spoken, why = script.check_reply(raw)
        if why:
            self.ctx.db.log_event("voice_reply_filtered", None, "voice", {"call": self.call_id, "why": why})
        self._say("ai", spoken, note=f"replaced ({why})" if why else None)
        self.gaps.append(self.clock() - t0)
        if end:
            self._end("talked")
        return spoken, end

    def hung_up(self) -> None:
        """The line closed (either side) before the conversation ended."""
        if not self.done:
            self._end("talked" if self.turns else "no_conversation")
