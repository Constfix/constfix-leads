"""Sarah's words without a phone (SIM 17 Dec): `python -m leadbot.voice.simulate --report [--persona NAME]`.

Text only - no phone line, no voice, no dialling, no email. Each persona is a scripted caller; Sarah's real CallSession
answers it (the real prompt, check_reply, every in-code path, the real model from limits voice.model), and the report
prints each turn: what the caller said -> what Sarah said, plus the code path or check that produced it ('model',
'replaced (price)', 'asked if a person: AI disclosed', ...).

Safety:
- the session runs on a throwaway SQLite file holding ONE made-up test row (no real number, no real firm) - the live
  database's firms, call list and call log are never read or written (only the model's spend + the run guard below);
- the model's spend is recorded on the live database as normal (purpose 'voice_simulate'), under the same AI cap;
- at most MAX_MODEL_CALLS model calls a run (the rest of the personas are skipped, said in the report) and one run per
  EVERY_S (kv voice.simulate_last on the live database).
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from . import style

MAX_MODEL_CALLS = 120
EVERY_S = 15 * 60
KV_LAST = "voice.simulate_last"
SIM_NUMBER = "+440000000000"                             # not a real number: the throwaway row only
SIM_COMPANY = "Simulation Test Ltd"
CUT = "(cut) "                                           # the caller talked over Sarah's previous reply
# BRAIN 17 Dec: the caller says nothing (the agent's 'Hello? You still there?' timer, then the close), and a line a
# person on a bad phone line would not be understood saying (speech-to-text's mishearing: Sarah should check it)
SILENCE = "(silence)"
GARBLED = "(garbled) "

# Ray's 17 Dec test script (13 moments, split into short calls so each starts fresh) + 5 property-manager calls.
# 'pre': what the callee says on picking up, before Sarah's opening (OPENING-FIX: she waits for it).
PERSONAS: dict[str, dict] = {
    "test1": {"title": "Ray's test: hello, are you a robot", "pre": "Hello?",
              "turns": ["Hello?", "Are you a robot?", "Oh right, okay. Go on then."]},
    "test2": {"title": "Ray's test: talking over her, yeah / mm", "pre": "Hello?",
              "turns": ["Yeah, go on.", CUT + "Sorry, who did you say you were?", "Yeah.", "Mm, okay."]},
    "test3": {"title": "Ray's test: hold on", "pre": "Hello, Oak Block Management.",
              "turns": ["Sorry, hold on a sec.", "Sorry about that, yes, go on."]},
    "test4": {"title": "Ray's test: just send an email, awkward spelling", "pre": "Hello?",
              "turns": ["Look, just send an email.",
                        "It's j o dot b l o g g s hyphen s m y t h at oak block dot co dot uk.",
                        "Yes, that's right."]},
    "test5": {"title": "Ray's test: gas, how much", "pre": "Hello?",
              "turns": ["Yes, go on.", "Do you do gas or boilers?", "And how much do you charge?"]},
    "test6": {"title": "Ray's test: already got contractors, irritated", "pre": "Hello?",
              "turns": ["Go on.", "We've already got contractors.",
                        "I've already told you, we've got people for all that."]},
    "test7": {"title": "Ray's test: call me back Thursday, is this recorded", "pre": "Hello?",
              "turns": ["I'm a bit busy right now, can you call me back Thursday afternoon?",
                        "Hang on, is this call recorded?", "Okay, Thursday then."]},
    "receptionist": {"title": "busy receptionist", "pre": "Good morning, Oakfield Property Management, Emma speaking.",
                     "turns": ["He's not in today, can I take a message?",
                               "I don't know who does contractors, to be honest. Try the general inbox.",
                               "It's info at oakfield p m dot co dot uk.", "Yes, that's it."]},
    "friendly": {"title": "friendly block manager", "pre": "Hello, block management.",
                 "turns": ["Yeah, go on, what's it about?",
                           "We use a couple of firms but honestly one of them never turns up.",
                           "What sort of things do you do?", "Sounds good. How do we get you set up?",
                           "Send it to maintenance at green blocks dot co dot uk.", "That's right, cheers."]},
    "fixflo": {"title": "'we use Fixflo'", "pre": "Hello?",
               "turns": ["Sure, two minutes is fine.", "We put all our jobs through Fixflo.",
                         "Yeah, you'd need to be on there.", "Okay, thanks."]},
    "procurement": {"title": "'procurement handles it'", "pre": "Hello, Harbour Estates.",
                    "turns": ["Contractors? That all goes through our procurement team.",
                              "I can't give you a name, but the email is procurement at harbour estates dot co dot uk.",
                              "Yes."]},
    "notinterested": {"title": "not interested", "pre": "Yes?", "turns": ["Not interested, thanks.", "No."]},
    # BRAIN 17 Dec (Ray after test call 9: 'she keeps talking and dont even listen she decides everything herself')
    "call9": {"title": "Ray's call 9 replayed: silence, hello, okay, then misheard words",
              "turns": [SILENCE, "Hello", "Okay.", GARBLED + "So what am I talking about?", GARBLED + "and up.",
                        GARBLED + "I feel you're perfect.", SILENCE, SILENCE]},
    "garbled": {"title": "garbled / noisy line (call 7's mishearings)", "pre": "Hello?",
                "turns": [GARBLED + "Then I can bend.", "Yes, I can hear you.", GARBLED + "The work is constricts.",
                          GARBLED + "Yeah, I like."]},
    "confused": {"title": "confused: who are you, what do you want", "pre": "Hello?",
                 "turns": ["Sorry, who?", "Okay.", "Sorry, I don't understand what you want from me.",
                           "Oh, right. We don't really deal with that here."]},
    "busy": {"title": "busy, says call back", "pre": "Yeah, hello?",
             "turns": ["I'm driving, can you call back later?", "Later this afternoon, I suppose.", "Yeah, bye."]},
    "silent": {"title": "says nothing after picking up", "pre": "", "turns": [SILENCE, SILENCE, SILENCE]},
}
GROUPS = {"all": list(PERSONAS), "tests": [k for k in PERSONAS if k.startswith("test")],
          "managers": [k for k in PERSONAS if not k.startswith("test") and k not in
                       ("call9", "garbled", "confused", "busy", "silent")],
          "listen": ["call9", "garbled", "confused", "busy", "silent"]}


class _Budget(BaseException):                           # not an Exception: the session's error close must not catch it
    pass


def _counted(stream, counter: dict, cap: int):
    """The model call, counted; past the cap the persona stops (the report says so)."""
    def call(system, user):
        if counter["n"] >= cap:
            raise _Budget()
        counter["n"] += 1
        return stream(system, user)
    return call


def _live_llm(ctx):
    """The same client the calls use (limits voice.model), spend on the LIVE database as purpose 'voice_simulate'."""
    from ..llm import LLM
    base = getattr(ctx, "llm", None)
    model = str(ctx.limits.get("voice", "model", default="claude-haiku-5-5") or "claude-haiku-5-5")
    llm = LLM(getattr(base, "provider", None) or ctx.settings.llm_provider,
              getattr(base, "key", None) or ctx.settings.llm_key, model, db=ctx.db)
    if base is not None and getattr(base, "cap_fn", None):
        llm.cap_fn = base.cap_fn
    return model, (lambda system, user: llm.stream(system, user, max_tokens=160, purpose="voice_simulate",
                                                   cache_system=True))


def _sim_db(path: Path):
    """A throwaway database: the call tables and ONE made-up test row (Ray's test-phone kind: line 'test')."""
    from ..db import DB
    from . import calls
    db = DB(path)
    calls.ensure(db)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    cid = db.insert("INSERT INTO call_consent(number, company, what_they_do, who, consent_source, consent_date, line, "
                    "test, state, imported_at, imported_by, team_briefed, team_briefed_source) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (SIM_NUMBER, SIM_COMPANY, "Block management", "office manager", "simulation (no call)", now[:10],
                     "test", 1, "ok", now, "simulate", 1, "simulation"))
    return db, cid


def _path_of(entry: dict | None) -> str:
    note = str((entry or {}).get("note") or "")
    return note or "model"


def run_persona(ctx, sim_ctx, db, cid: int, key: str, llm) -> dict:
    """One scripted call. Returns {'key', 'title', 'lines': [...], 'sarah': [(text, path, turn)], 'outcome',
    'stopped'}."""
    from . import script
    from .session import CallSession
    p = PERSONAS[key]
    call_id = db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) "
                        "VALUES (?,?,?,?,?,datetime('now'))", (cid, f"sim-{key}-{time.time_ns()}", "sim", 1, "dialing"))
    s = CallSession(sim_ctx, call_id, llm=llm)
    out = {"key": key, "title": p["title"], "lines": [], "sarah": [], "outcome": None, "stopped": None}
    try:
        s.prepare_opening()                              # while it 'rings' (natural opening on a test call)
        if p.get("pre"):
            out["lines"].append(f"  THEM (picks up): {p['pre']}")
        first = s.opening()
        how = "opening, natural" if "natural opening" in _path_of(s.transcript[-1]) else "opening, classic"
        out["lines"].append(f"  SARAH [{how}]: {first}")
        out["sarah"].append((first, how, None))
        for line in p["turns"]:
            if s.done:
                break
            if line == SILENCE:                          # the agent's still-there timer, as on a real call
                out["lines"].append("  THEM: (says nothing)")
                reply, end, path = _silence(s)
                out["lines"].append(f"  SARAH [{path}]: {reply}" + ("   (call ends)" if end else ""))
                out["sarah"].append((reply, path, None))
                if end:
                    break
                continue
            garbled = line.startswith(GARBLED)
            line = line[len(GARBLED):] if garbled else line
            cut = line.startswith(CUT)
            said = line[len(CUT):] if cut else line
            if cut:
                last = next((t["text"] for t in reversed(s.transcript) if t["who"] == "ai"), "")
                s.interrupted(" ".join(last.split()[:5]))
                out["lines"].append("  (they talk over her)")
            time_ok = s._time_ok() or script.clear_yes(said) or said.rstrip().endswith("?") and not garbled
            out["lines"].append(f"  THEM: {said}" + ("   (garbled: a mishearing)" if garbled else ""))
            reply, end = s.hear(said)
            last_ai = next((t for t in reversed(s.transcript) if t["who"] == "ai"), None)
            path = _path_of(last_ai)
            out["lines"].append(f"  SARAH [{path}]: {reply}" + ("   (call ends)" if end else ""))
            out["sarah"].append((reply, path, {"said": said, "garbled": garbled, "time_ok": time_ok}))
            if end:
                break
    except _Budget:
        out["stopped"] = "model-call cap reached"
    except Exception as e:                               # noqa: BLE001 - one persona never stops the others
        out["stopped"] = f"error: {type(e).__name__}: {str(e)[:120]}"
    out["outcome"] = s.outcome or ("talked" if s.turns else None)
    return out


def _silence(s) -> tuple[str, bool, str]:
    """The caller says nothing: what the agent's timer does (agent.TurnBridge.still_there) - 'Hello? You still
    there?' at most twice a call, then the close and goodbye."""
    from . import script
    n = sum(1 for t in s.transcript if t["who"] == "ai" and str(t.get("note") or "").startswith("silence: still"))
    if n < 2:
        s._say("ai", script.STILL_THERE, note="silence: still there?")
        return script.STILL_THERE, False, "silence: still there?"
    text = f"{script.close(s.ctx.limits)} {script.GOODBYE}"
    s._say("ai", text, note="close: no answer after 'still there?'")
    s._end("talked" if s.turns else "no_conversation")
    return text, True, "close: no answer after 'still there?'"


# BRAIN 17 Dec: what Ray called 'she decides everything herself', counted on Sarah's model turns
_CHECKS = r"(?i)\bsorry\b.*\b(?:what|catch|say|again|line|mean|repeat)\b|\bwhat was that\b|\bcome again\b|" \
          r"\bdid you say\b|\bdo you mean\b|\bbad line\b|\bbreaking up\b|\bsay (?:that )?again\b|\bpardon\b|" \
          r"\bjust to check\b|\bis that (?:right|what you (?:said|meant))\b|\bnot sure i (?:caught|got)\b"
_PITCH = r"(?i)\b(?:contractors?'? list|approved (?:contractors? )?list|your list|on file|repairs and maintenance|" \
         r"day-to-day repairs|who looks after (?:your )?contractors|backup)\b"
_EAGER = r"(?i)^\W*(?:oh,?\s+)?(?:brilliant|lovely|perfect|great|fantastic|amazing|wonderful|excellent)\b"


def score(sarah: list[tuple]) -> dict:
    """Plain counts over Sarah's MODEL turns (fixed lines are Ray's words): words a turn, questions a turn, the rules,
    and (BRAIN) the listening counts: invented (a claim like 'on behalf of the management team'), assumed (a
    celebration or the pitch after a bare 'okay' / before they said now's okay), stacked (more than one question, or
    more than two sentences), ignored (a garbled line answered without checking what they said)."""
    import re

    from . import script
    rows = [(r[0], r[1], r[2] if len(r) > 2 else None) for r in sarah]
    model = [(t, p, ctx) for t, p, ctx in rows if p in ("model", "trimmed (stopped at the question / turn length)")
             or p.startswith(("replaced", "opening, natural"))]
    words = [len(t.split()) for t, _, _ in model if t]

    def assumed(t, ctx):
        if not ctx or not t:
            return False
        said = ctx.get("said") or ""
        eager = re.search(_EAGER, t) and not script.clear_yes(said)
        pitch = (not ctx.get("time_ok") and not ctx.get("garbled") and re.search(_PITCH, t) and not re.search(_CHECKS, t)
                 and not script.ASKS_TIME.search(t))
        return bool(eager or pitch)
    return {"model_turns": len(model), "words_avg": round(sum(words) / len(words), 1) if words else 0,
            "words_max": max(words) if words else 0,
            "over_25_words": sum(1 for w in words if w > 25),
            "more_than_one_question": sum(1 for t, _, _ in model if t.count("?") > 1),
            "says_ray": sum(1 for t, _, _ in rows if re.search(r"\bRay\b", t)),
            "money": sum(1 for t, _, _ in rows if re.search(r"£|\bpounds?\b|\bquid\b", t, re.I)),
            "replaced": sum(1 for _, p, _ in rows if p.startswith("replaced")),
            "trimmed": sum(1 for _, p, _ in rows if p.startswith("trimmed")),
            "invented": sum(1 for t, _, _ in model if re.search(r"(?i)\bon behalf of\b(?! constfix\b)", t)
                            or script.INVENTED.search(t)),
            "assumed": sum(1 for t, _, ctx in model if assumed(t, ctx)),
            "stacked": sum(1 for t, _, _ in model if t.count("?") > 1 or
                           len([x for x in re.split(r"(?<=[.!?])\s+", t) if len(x.split()) > 3]) > 2),
            "ignored_unclear": sum(1 for t, _, ctx in model if ctx and ctx.get("garbled")
                                   and not re.search(_CHECKS, t))}


def report(ctx, which: str = "all", cap: int = MAX_MODEL_CALLS, now: float | None = None, llm=None) -> str:
    now = time.time() if now is None else now
    last = ctx.db.kv_get(KV_LAST)
    if last and llm is None and now - float(last) < EVERY_S:
        left = int(EVERY_S - (now - float(last)))
        return f"voice.simulate: ran {int(now - float(last))} s ago - next run allowed in {left} s (one per {EVERY_S // 60} min)"
    keys = GROUPS.get(which) or ([which] if which in PERSONAS else [])
    if not keys:
        return f"voice.simulate: unknown persona '{which}' (one of {', '.join(list(GROUPS) + list(PERSONAS))})"
    ctx.db.kv_set(KV_LAST, str(now))
    model = "stand-in"
    if llm is None:
        model, llm = _live_llm(ctx)
    counter = {"n": 0}
    llm_c = _counted(llm, counter, max(1, min(MAX_MODEL_CALLS, cap)))
    out = [f"== voice.simulate: {len(keys)} scripted call(s), model {model}, text only (no phone, no voice) =="]
    with tempfile.TemporaryDirectory(prefix="leadbot-sim-") as d:
        db, cid = _sim_db(Path(d) / "sim.sqlite")
        sim_ctx = dataclasses.replace(ctx, db=db) if dataclasses.is_dataclass(ctx) else _shadow(ctx, db)
        totals: dict = {}
        styled: list = []                                # STYLE 17 Dec: her model turns per call, for style counts
        for k in keys:
            if counter["n"] >= cap:
                out.append(f"\n-- {k}: skipped (model-call cap {cap} reached)")
                continue
            r = run_persona(ctx, sim_ctx, db, cid, k, llm_c)
            sc = score(r["sarah"])
            for kk, v in sc.items():
                if isinstance(v, (int, float)) and kk not in ("words_avg", "words_max"):
                    totals[kk] = totals.get(kk, 0) + v
            out.append(f"\n-- {k}: {r['title']}  (outcome {r['outcome']}{'; ' + r['stopped'] if r['stopped'] else ''})")
            out.extend(r["lines"])
            out.append(f"  counts: {json.dumps(sc)}")
            mine = style_turns(r["sarah"])
            styled.append(mine)
            out.append(f"  style: {json.dumps(_style_short(style.score(mine)))}")
        try:
            db.close()
        except Exception:                                # noqa: BLE001
            pass
    out.append(f"\nTOTAL: model calls {counter['n']} (cap {cap}); " + json.dumps(totals))
    out.append("STYLE: " + json.dumps(style.score_calls(styled)))
    return "\n".join(out)


def style_turns(sarah: list[tuple]) -> list[str]:
    """STYLE 17 Dec: the turns the model wrote and the style pass shaped (not Ray's fixed lines, the opening, a
    replaced reply or the opt-out close), as said (tags included)."""
    from . import script
    return [r[0] for r in sarah if r[0] and r[1] in ("model", "trimmed (stopped at the question / turn length)")
            and not r[0].startswith(script.OPT_OUT_CLOSE[:30])]


def _style_short(sc: dict) -> dict:
    return {k: sc[k] for k in ("words_per_turn", "reactions_per_turn", "repeated_reactions", "ums_per_turn",
                               "um_turns_in_a_row_max", "questions_per_turn", "salesy", "exclaims", "uncontracted")}


class _shadow:                                           # a non-dataclass context (tests): same object, another db
    def __init__(self, ctx, db):
        self.__dict__.update({k: getattr(ctx, k) for k in dir(ctx) if not k.startswith("__") and k != "db"
                              and not callable(getattr(type(ctx), k, None))})
        self._ctx, self.db = ctx, db

    def __getattr__(self, name):
        return getattr(self._ctx, name)


def main(argv: list[str] | None = None) -> int:          # pragma: no cover - CLI
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--persona", default="all")
    ap.add_argument("--max-calls", type=int, default=MAX_MODEL_CALLS)
    a = ap.parse_args(argv)
    from ..context import build_context
    print(report(build_context(), a.persona, max(1, min(MAX_MODEL_CALLS, a.max_calls))))
    return 0


if __name__ == "__main__":                               # pragma: no cover
    raise SystemExit(main())
