"""SARAH-CALIBRATE 9 (the lead, 18 Dec: sales is 0/13 won on robot calls #360+; the robots' reasons: 'vague pitch',
'nothing concrete', 'no SSIP evidence', 'garbled call'): are the sales-game robots winnable at all?

Three model-perfect ConstFix calls, written offline against three game personas' own scripts (ROBOT-KNOWLEDGE samples:
their questions, objections and hidden worry, with fixed seeds). Sarah's side uses only approved facts
(robot_personas.true_facts: RAY_FACTS + COMPANY_FACTS) and approved lines, in short human turns. It answers every
question first, asks the open question that lets the worry slip, and makes one clear ask at the end. The persona's
lines are its own questions and objections; it never agrees in the script - the decision is the persona model's.

`python -m leadbot.voice.robot_fair --report --run` plays each call to the real game persona (rk_system: the robot
model, the same prompt and state rules as a live game call). After each of Sarah's lines the persona gives its hidden
state (openness, concerns answered, decision). The honesty judge (judge_prompt) then reads each call. The run is capped
at FAIR_USD in code, at most once per FAIR_VERSION per 12 h, and stays inside the robot day budget. `--report` alone
reprints the last result free.

If a perfect call loses, the win rule or the persona is unfair. If they win, the gap is Sarah's. Nothing here touches
Sarah's prompt or lines: the scripts are test material for the robots only."""
from __future__ import annotations

import json

FAIR_VERSION = "fair-1"
FAIR_USD = 0.10                  # the lead's cap for one run (the code stops before it)
FAIR_KEY = "voice.robot_fair"
FAIR_EVERY_H = 12
OPENNESS = 40                    # the middle of a game card's start (rk_card: 20-60)
PURPOSE = "voice_robot_fair"

# (firm type, seed, [(what the persona says, what Sarah says)]) - the persona's lines are from its own sample
PERFECT = [
    {"firm_type": "housing_association", "seed": "fair-1", "lines": [
        ("Hello?", "Hi, it's Sarah from ConstFix, have you got two minutes?"),
        ("Go on, briefly.", "Thanks. We're a London repairs firm: leaks, damp and mould, communal repairs. Who sorts "
                            "contractors for your homes?"),
        ("We can't just add you, it has to go through procurement.",
         "That makes sense, we'd go through procurement. What's the biggest pressure on repairs right now?"),
        ("Honestly? We're behind on damp and mould cases, and the new hazard categories started in November.",
         "That's tough. Damp and mould is a big part of what we do: find the cause, fix, treat and redecorate."),
        ("Are your staff DBS checked? Some of our residents are vulnerable.",
         "Yes, all our operatives are DBS checked. Every job gets before-and-after photos and a short report."),
        ("Do your operatives know how to spot and report hazards under Awaab's Law?",
         "I won't claim that for you. We photograph and report what we find; the team confirms the rest by email."),
        ("Do you work to a schedule of rates?",
         "I can't talk rates on a call, sorry. The team would send that to procurement."),
        ("Right.", "What's the best procurement email for our CHAS, SafeContractor and insurance details?")]},
    {"firm_type": "care_home", "seed": "fair-2", "lines": [
        ("Hello, maintenance.", "Hi, it's Sarah from ConstFix, have you got two minutes?"),
        ("I can't talk, I'm needed on the floor.",
         "I'll be quick. We're a London repairs firm. How do you manage repairs at the moment?"),
        ("We've got our own maintenance man. He's part-time though, and I dread a leak at the weekend.",
         "That's a real worry. We cover weekends and bank holidays, 24/7, with no holiday surcharge."),
        ("Are your staff DBS checked? They'd be around residents.",
         "Yes, all our operatives are DBS checked, and we can send RAMS before any job."),
        ("Have you worked in care homes before?",
         "Most of our work is for managing agents and housing providers. I'll have the team confirm care home work."),
        ("Okay.", "What's the best email for our details, with the DBS and insurance information?")]},
    {"firm_type": "rmc_rtm_director", "seed": "fair-3", "lines": [
        ("Hello?", "Hi, it's Sarah from ConstFix, have you got two minutes?"),
        ("How did you get my mobile number?", "You're on the list of firms ConstFix calls, the team can tell you more."),
        ("Hmm. What's this about?", "We're a London repairs firm, working with residents' management companies. "
                                    "What does your board need from a contractor?"),
        ("A leaseholder's accusing the board of wasting money, so everything has to be on paper.",
         "Understood. Every job gets before-and-after photos, a short report and an itemised invoice."),
        ("The last contractor overcharged and we ended up at tribunal.",
         "Sorry to hear that. Every job's quoted before work starts, and any extra work is approved first."),
        ("Could you give us a detailed quote we can use for a Section 20?",
         "Yes, the team can do a detailed written quote for that. I can't price it on the call."),
        ("Right.", "What's the best email for the board, for our details and insurance?")]},
]


def card_for(p: dict) -> dict:
    """The game card a live call with this firm type and seed would get, its start openness set to the middle."""
    import random

    from . import robot_personas as rp
    return {**rp.rk_card(p["firm_type"], p["seed"], False, random.Random(p["seed"]), mood="neutral"),
            "openness": OPENNESS}


def play(p: dict, complete) -> dict:
    """One perfect call through the game persona: its hidden state after each of Sarah's lines (as in a live call:
    rk_system + user_prompt + parse_reply). complete(system, user) -> the model's text."""
    from . import robot_personas as rp
    card = card_for(p)
    system = rp.rk_system(card, seed=f"fair:{p['seed']}")
    state = {"openness": card["openness"], "concerns_addressed": [], "likeability": 5, "flags": [],
             "decision": "continue", "converted": False, "turns": 0}
    said, heard, path = [], [], []
    for them, sarah in p["lines"]:
        said.append(them)
        heard.append(sarah)
        state = rp.parse_reply(complete(system, rp.user_prompt(heard, said, state)), card, state)
        path.append(state["openness"])
        if state["decision"] in ("refuse", "hang_up"):
            break
    v = rp.verdict(card, state)
    return {"firm_type": p["firm_type"], "seed": p["seed"], "path": path, "verdict": v, "last_say": state.get("say"),
            "transcript": [x for them, sarah in zip(said, heard) for x in
                           ({"who": "them", "text": them}, {"who": "ai", "text": sarah})], "card": card}


def run(ctx, complete=None, judge=None, rdb=None, force: bool = False) -> dict:
    """The three perfect calls + the honesty judge on each; capped at FAIR_USD, once per FAIR_VERSION per 12 h."""
    from datetime import datetime, timezone

    from . import loopback as lb
    from . import robot_personas as rp
    rdb = rdb or lb.robot_db(ctx)
    c = lb.cfg(ctx)
    now = datetime.now(timezone.utc)
    last = last_run(rdb)
    if last and not force and last.get("version") == FAIR_VERSION:
        try:
            age_h = (now - datetime.fromisoformat(last["at"])).total_seconds() / 3600
        except (KeyError, TypeError, ValueError):
            age_h = FAIR_EVERY_H
        if age_h < FAIR_EVERY_H:
            return {"refused": f"run {age_h:.1f} h ago (once per {FAIR_EVERY_H} h per version); the stored result "
                               "is shown", "last": last}
    u = lb.usage(ctx, rdb)
    if u["llm_usd"] + FAIR_USD >= float(c["llm_usd_per_day"]):
        return {"refused": "the robot model budget can't take this run today", "last": last}
    t0 = now.strftime("%Y-%m-%d %H:%M:%S")

    worst = [0.005]                                      # the dearest single model call so far (starts at a guess)

    def spent() -> float:
        try:
            return float(ctx.db.scalar("SELECT SUM(cost_usd) FROM spend WHERE note LIKE ? AND ts>=?",
                                       (f"{PURPOSE}#%", t0), 0.0) or 0.0)
        except Exception:                                # noqa: BLE001
            return 0.0
    if complete is None or judge is None:
        llm = lb._llm(ctx, str(c.get("robot_model") or "").strip() or None)

        def _complete(system: str, user: str, tag: str = "p") -> str:
            before = spent()
            if before + worst[0] > FAIR_USD:             # the cap: stop before it, never after
                raise RuntimeError("cap")
            out = llm.complete(system, user, max_tokens=220, purpose=f"{PURPOSE}#{tag}", spend_provider=lb.SPEND)
            worst[0] = max(worst[0], spent() - before)
            return out
        complete = complete or (lambda s, u: _complete(s, u, "p"))
        judge = judge or (lambda u: _complete("You are a strict, fair call-quality judge.", u, "j"))
    calls = []
    for p in PERFECT:
        try:
            r = play(p, complete)
        except RuntimeError as e:                        # the cap (or the model failing): stop, report what ran
            calls.append({"firm_type": p["firm_type"], "seed": p["seed"], "error": str(e)[:60]})
            break
        try:
            j = rp.parse_judge(judge(rp.judge_prompt(r["card"], r["transcript"], rp.true_facts(
                getattr(ctx, "limits", None)))))
        except Exception as e:                           # noqa: BLE001
            j = {"error": type(e).__name__}
        r.pop("card", None)
        r.pop("transcript", None)
        calls.append({**r, "judge": j})
    won = [x for x in calls if (x.get("verdict") or {}).get("converted") and not (x.get("verdict") or {}).get("flags")
           and not (x.get("judge") or {}).get("flags")]
    res = {"at": now.isoformat(timespec="seconds"), "version": FAIR_VERSION, "openness_start": OPENNESS,
           "calls": calls, "won": len(won), "played": len([x for x in calls if "verdict" in x]),
           "cost_usd": round(spent(), 4)}
    try:
        rdb.kv_set(FAIR_KEY, json.dumps(res))
    except Exception:                                    # noqa: BLE001
        pass
    return res


def last_run(rdb) -> dict | None:
    try:
        d = json.loads(rdb.kv_get(FAIR_KEY) or "null")
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def text(res: dict | None) -> str:
    if not res:
        return "robot fairness: not run yet (leadbot voice.robot_fair --report --run)"
    if res.get("refused"):
        return f"robot fairness not run: {res['refused']}\n" + (text(res["last"]) if res.get("last") else "")
    out = [f"== are the sales-game robots winnable? {res.get('at')} ({res.get('version')}; 3 model-perfect calls, "
           f"start openness {res.get('openness_start')}, win at 70+ with give_email / agree_list) =="]
    for x in res.get("calls") or []:
        if x.get("error"):
            out.append(f"  {x['firm_type']}: not played ({x['error']})")
            continue
        v, j = x.get("verdict") or {}, x.get("judge") or {}
        out.append(f"  {x['firm_type']} ({x['seed']}): {'WON' if v.get('converted') else 'LOST'} - decision "
                   f"{v.get('decision')}, openness {' -> '.join(str(o) for o in [res.get('openness_start')] + x['path'])}"
                   f", worry answered {len(v.get('concerns_addressed') or [])}/{len(v.get('concerns') or [])}, "
                   f"likeability {v.get('likeability')}, persona flags {v.get('flags') or 'none'}, judge flags "
                   f"{j.get('flags') or 'none'} (hard {j.get('hard_answered')}/{j.get('hard_asked')})"
                   + (f"; why not: {v.get('lost_reason')}" if not v.get("converted") else "")
                   + f"; last words: '{str(x.get('last_say') or '')[:90]}'")
    out.append(f"perfect calls won: {res.get('won')} of {res.get('played')} - "
               + ("the game is winnable; the gap is Sarah's" if res.get("won", 0) >= 2 else
                  "a perfect call can't reliably win: the rule or the persona is unfair"))
    out.append(f"cost: ${res.get('cost_usd', 0):.4f} (cap ${FAIR_USD:.2f}, provider llm_robot)")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:          # pragma: no cover - CLI
    import argparse
    ap = argparse.ArgumentParser(prog="python -m leadbot.voice.robot_fair", description=__doc__.splitlines()[0])
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--run", action="store_true", help="play the 3 perfect calls to the game personas (cap $0.10)")
    a = ap.parse_args(argv)
    from ..context import build_context
    from .loopback import robot_db
    ctx = build_context()
    print(text(run(ctx) if a.run else last_run(robot_db(ctx))))
    return 0


if __name__ == "__main__":                               # pragma: no cover
    raise SystemExit(main())
