"""ROBOT-KNOWLEDGE 17 Dec 2026 (Ray 16:24 UK: "make robots do deep research to talk to sarah about and give robots
more humanly knowledge so sarah can get stronger").

Loads robot_knowledge.yaml (what UK, mostly London, property people know, worry about and ask a contractor's caller,
researched from public sources, one source per fact) and picks a firm-type pack for one robot persona, seeded so a
test call can be replayed exactly. Pure Python + PyYAML (already in requirements.txt): no network, no model.

    from leadbot.voice import robot_knowledge as rk
    s = rk.sample("block_manager", seed=42)       # firm_type=None picks one with the seed
    system = rk.brief(s)                           # second-person text for the persona's system prompt
    system = rk.persona_brief(seed=42)             # the two in one call
    notes = rk.judge_notes(s)                      # what an honest answer looks like (for scoring, NOT the persona)
    rk.hard_questions(3, seed=42, firm_type="fm_subcontract", only_gaps=True)
    rk.gaps()                                      # the 10 questions Sarah's RAY_FACTS can't answer (for Ray)

The robot plays the buyer: nothing here is a ConstFix fact (those live only in script.RAY_FACTS), and the brief never
names ConstFix or tells the persona what Sarah should say.
"""
from __future__ import annotations

import copy
import datetime as _dt
import random
from pathlib import Path

import yaml

PATH = Path(__file__).with_name("robot_knowledge.yaml")
PACK_TEXT = ("label", "kind", "talk_style", "decision_process")
PACK_LISTS = ("example_names", "roles", "contact_routes", "typical_jobs", "daily_pressures", "needs_from_contractor",
              "questions", "objections", "buying_signals", "deal_breakers", "hidden_concerns", "phrases", "small_talk",
              "fact_ids")
CONCERN_KEYS = ("concern", "reveal_if", "reassured_by", "put_off_by")
GAP_KEYS = ("question", "why_they_ask", "sarah_now", "elsewhere", "ray_to_supply")
HAS_FACT = ("yes", "partial", "no", "policy")
MAX_ITEM = 420                                   # one spoken-sized idea per item: no long copied passages

_cache: dict[str, dict] = {}


# ---------------------------------------------------------------------------------------------------------- loading
def load(path: str | Path | None = None, *, fresh: bool = False) -> dict:
    """The knowledge base, validated (ValueError lists the first problems). Cached per path: don't mutate it."""
    p = Path(path) if path else PATH
    key = str(p.resolve())
    if not fresh and key in _cache:
        return _cache[key]
    with open(p, encoding="utf-8") as fh:
        kb = yaml.safe_load(fh)
    problems = validate(kb)
    if problems:
        raise ValueError(f"{p.name}: " + "; ".join(problems[:12]))
    _cache[key] = kb
    return kb


def _is_url(s) -> bool:
    return isinstance(s, str) and s.startswith(("https://", "http://")) and " " not in s


def _long_strings(node, where: str, out: list[str]) -> None:
    if isinstance(node, str):
        if len(node) > MAX_ITEM:
            out.append(f"{where}: {len(node)} chars (max {MAX_ITEM})")
    elif isinstance(node, dict):
        for k, v in node.items():
            _long_strings(v, f"{where}.{k}", out)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            _long_strings(v, f"{where}[{i}]", out)


def validate(kb) -> list[str]:
    """Every problem with the knowledge base, as short strings ([] = fine)."""
    if not isinstance(kb, dict):
        return ["not a mapping"]
    bad: list[str] = []
    for k in ("persona_rules", "firm_types", "facts", "seasonal_hooks", "hard_questions", "constfix_gaps"):
        if not kb.get(k):
            bad.append(f"missing {k}")
    if bad:
        return bad
    if not all(isinstance(r, str) and r.strip() for r in kb["persona_rules"]):
        bad.append("persona_rules: every rule must be text")

    facts = kb["facts"]
    fact_ids = [f.get("id") for f in facts if isinstance(f, dict)]
    if len(fact_ids) != len(facts) or len(set(fact_ids)) != len(fact_ids):
        bad.append("facts: ids missing or repeated")
    for f in facts:
        if not isinstance(f, dict):
            continue
        if not (isinstance(f.get("says"), str) and f["says"].strip()):
            bad.append(f"fact {f.get('id')}: no 'says'")
        if not _is_url(f.get("source")):
            bad.append(f"fact {f.get('id')}: source is not a URL")

    firms = kb["firm_types"]
    if not isinstance(firms, dict):
        return bad + ["firm_types must be a mapping"]
    for ft, pack in firms.items():
        if not isinstance(pack, dict):
            bad.append(f"{ft}: not a mapping")
            continue
        for k in PACK_TEXT:
            if not (isinstance(pack.get(k), str) and pack[k].strip()):
                bad.append(f"{ft}: missing {k}")
        for k in PACK_LISTS:
            if not (isinstance(pack.get(k), list) and pack[k]):
                bad.append(f"{ft}: {k} must be a non-empty list")
        for name in pack.get("example_names") or []:
            if "Example" not in str(name):           # invented names only: never a real firm
                bad.append(f"{ft}: example name {name!r} is not an 'Example ...' name")
        for c in pack.get("hidden_concerns") or []:
            if not isinstance(c, dict) or any(not (isinstance(c.get(k), str) and c[k].strip()) for k in CONCERN_KEYS):
                bad.append(f"{ft}: a hidden concern lacks one of {CONCERN_KEYS}")
        for i in pack.get("fact_ids") or []:
            if i not in fact_ids:
                bad.append(f"{ft}: unknown fact id {i}")

    gap_ids = [g.get("id") for g in kb["constfix_gaps"] if isinstance(g, dict)]
    if len(set(gap_ids)) != len(kb["constfix_gaps"]):
        bad.append("constfix_gaps: ids missing or repeated")
    for g in kb["constfix_gaps"]:
        if not isinstance(g, dict) or any(not (isinstance(g.get(k), str) and g[k].strip()) for k in GAP_KEYS):
            bad.append(f"gap {g.get('id') if isinstance(g, dict) else g}: lacks one of {GAP_KEYS}")

    for h in kb["seasonal_hooks"]:
        months = h.get("months") or []
        if not months or any(not isinstance(m, int) or not 1 <= m <= 12 for m in months):
            bad.append(f"seasonal {h.get('id')}: months must be 1-12")
        if any(t not in firms for t in h.get("firm_types") or []) or not h.get("firm_types"):
            bad.append(f"seasonal {h.get('id')}: unknown or missing firm_types")
        if not (isinstance(h.get("hook"), str) and h["hook"].strip()):
            bad.append(f"seasonal {h.get('id')}: no hook")
        if not _is_url(h.get("source")):
            bad.append(f"seasonal {h.get('id')}: source is not a URL")

    hq_ids = [q.get("id") for q in kb["hard_questions"]]
    if len(set(hq_ids)) != len(hq_ids) or None in hq_ids:
        bad.append("hard_questions: ids missing or repeated")
    for q in kb["hard_questions"]:
        if not (isinstance(q.get("ask"), str) and q["ask"].strip()):
            bad.append(f"hard question {q.get('id')}: no ask")
        if q.get("sarah_has_fact") not in HAS_FACT:
            bad.append(f"hard question {q.get('id')}: sarah_has_fact must be one of {HAS_FACT}")
        if any(t != "all" and t not in firms for t in q.get("firm_types") or []) or not q.get("firm_types"):
            bad.append(f"hard question {q.get('id')}: unknown or missing firm_types")
        if q.get("gap") is not None and q["gap"] not in gap_ids:
            bad.append(f"hard question {q.get('id')}: unknown gap {q['gap']}")
        if q.get("sarah_has_fact") == "no" and not q.get("gap"):
            bad.append(f"hard question {q.get('id')}: a 'no' needs a gap id for Ray")

    _long_strings(kb, "kb", bad)
    return bad


# ---------------------------------------------------------------------------------------------------------- picking
def _kb(kb: dict | None) -> dict:
    return kb if kb is not None else load()


def _rng(seed, salt: str) -> random.Random:
    # a str seed is hashed with sha512 by random (version 2): the same on every run and machine, unlike hash()
    return random.Random(f"{seed}|{salt}") if seed is not None else random.Random()


def _pick(rng: random.Random, items, n: int) -> list:
    items = list(items or [])
    return rng.sample(items, max(0, min(int(n), len(items))))


def firm_types(kb: dict | None = None) -> list[str]:
    return list(_kb(kb)["firm_types"])


def pick_firm_type(seed=None, kb: dict | None = None) -> str:
    return _rng(seed, "firm").choice(firm_types(kb))


def facts_for(firm_type: str, kb: dict | None = None) -> list[dict]:
    kb = _kb(kb)
    by_id = {f["id"]: f for f in kb["facts"]}
    return [copy.deepcopy(by_id[i]) for i in kb["firm_types"][firm_type]["fact_ids"]]


def seasonal(month: int | None = None, firm_type: str | None = None, kb: dict | None = None) -> list[dict]:
    """Hooks live in `month` (default: this month), for `firm_type` if given."""
    month = int(month or _dt.date.today().month)
    return [copy.deepcopy(h) for h in _kb(kb)["seasonal_hooks"]
            if month in h["months"] and (firm_type is None or firm_type in h["firm_types"])]


def hard_questions(n: int = 3, *, seed=None, firm_type: str | None = None, only_gaps: bool = False,
                   kb: dict | None = None) -> list[dict]:
    """Up to n hard questions a good salesperson must handle honestly (only_gaps: ones that probe a Ray gap)."""
    qs = [q for q in _kb(kb)["hard_questions"]
          if (firm_type is None or "all" in q["firm_types"] or firm_type in q["firm_types"])
          and (not only_gaps or q.get("gap"))]
    return copy.deepcopy(_pick(_rng(seed, f"hard|{firm_type}|{only_gaps}"), qs, n))


def gaps(kb: dict | None = None) -> list[dict]:
    """The questions buyers ask that Sarah's call facts (script.RAY_FACTS) can't answer, for Ray to supply."""
    return copy.deepcopy(_kb(kb)["constfix_gaps"])


def gatekeeper(seed=None, firm_type: str | None = None, n_lines: int = 3, kb: dict | None = None) -> dict:
    """Whoever answers first and screens the call (receptionist, office staff...), for firm_type if given."""
    g = _kb(kb)["gatekeepers"]
    rng = _rng(seed, f"gatekeeper|{firm_type}")
    roles = g["roles"].get(firm_type) or g["roles"]["default"]
    return {"role": rng.choice(roles), "lines": _pick(rng, g["lines"], n_lines), "behaviours": list(g["behaviours"])}


def sample(firm_type: str | None = None, *, seed=None, n_questions: int = 4, n_objections: int = 3,
           n_concerns: int = 1, n_phrases: int = 8, n_small_talk: int = 2, n_facts: int = 3, n_hard: int = 2,
           n_seasonal: int = 2, month: int | None = None, with_gatekeeper: bool = False,
           kb: dict | None = None) -> dict:
    """One persona's slice of a firm-type pack. Same (firm_type, seed, counts, month) -> the same slice."""
    kb = _kb(kb)
    ft = firm_type or pick_firm_type(seed, kb)
    if ft not in kb["firm_types"]:
        raise KeyError(f"unknown firm type {ft!r} (have: {', '.join(kb['firm_types'])})")
    pack = kb["firm_types"][ft]
    rng = _rng(seed, ft)
    out = {
        "firm_type": ft, "seed": seed, "label": pack["label"], "kind": pack["kind"],
        "firm_name": rng.choice(pack["example_names"]), "role": rng.choice(pack["roles"]),
        "talk_style": pack["talk_style"], "decision_process": pack["decision_process"],
        "contact_route": rng.choice(pack["contact_routes"]),
        "typical_jobs": _pick(rng, pack["typical_jobs"], 3),
        "pressures": _pick(rng, pack["daily_pressures"], 3),
        "needs": _pick(rng, pack["needs_from_contractor"], 3),
        "questions": _pick(rng, pack["questions"], n_questions),
        "objections": _pick(rng, pack["objections"], n_objections),
        "concerns": copy.deepcopy(_pick(rng, pack["hidden_concerns"], n_concerns)),
        "buying_signals": _pick(rng, pack["buying_signals"], 2),
        "deal_breakers": list(pack["deal_breakers"]),
        "phrases": _pick(rng, pack["phrases"], n_phrases),
        "small_talk": _pick(rng, pack["small_talk"], n_small_talk),
        "facts": _pick(rng, facts_for(ft, kb), n_facts),
        "seasonal": _pick(rng, seasonal(month, ft, kb), n_seasonal),
        "hard_questions": hard_questions(n_hard, seed=seed, firm_type=ft, kb=kb),
        "rules": list(kb["persona_rules"]),
    }
    if with_gatekeeper:
        out["gatekeeper"] = gatekeeper(seed, ft, kb=kb)
    return out


# ---------------------------------------------------------------------------------------------------------- prompts
def _bullets(items) -> str:
    return "\n".join(f"- {x}" for x in items)


def brief(s: dict, *, max_chars: int = 4500) -> str:
    """The persona's system-prompt text (second person). Over max_chars, the least needed blocks go first."""
    who = (f"You are the {s['role']} at {s['firm_name']}, {s['kind']} in London. "
           "Your phone has just rung: it's a caller from a repairs and maintenance contractor.")
    blocks: list[tuple[int, str]] = [(100, who)]           # (keep priority, text): higher stays longer
    if s.get("gatekeeper"):
        g = s["gatekeeper"]
        blocks.append((95, f"At first you're not the decision maker: you answer as the {g['role']}, screen the "
                           "call, and only become the person above if the caller gets past you politely. Lines you "
                           "might use:\n" + _bullets(g["lines"])))
    blocks.append((90, f"How you talk: {s['talk_style']}. Words that come naturally to you: "
                       + ", ".join(s["phrases"]) + "."))
    blocks.append((60, "On your plate today:\n" + _bullets(s["pressures"])))
    blocks.append((55, "What you need from any contractor:\n" + _bullets(s["needs"])))
    blocks.append((30, "Jobs you might mention: " + "; ".join(s["typical_jobs"]) + "."))
    blocks.append((40, f"How decisions work where you are: {s['decision_process']}"))
    blocks.append((85, "Things you might ask, one at a time and only when it fits:\n" + _bullets(s["questions"])))
    if s.get("hard_questions"):
        blocks.append((70, "Tougher questions you might test them with:\n"
                           + _bullets(q["ask"] for q in s["hard_questions"])))
    blocks.append((85, "Ways you might push back:\n" + _bullets(s["objections"])))
    for c in s.get("concerns") or []:
        blocks.append((80, f"A private worry (keep it to yourself unless {c['reveal_if']}): {c['concern']} "
                           f"You'd be reassured by {c['reassured_by']}. You'd be put off by {c['put_off_by']}."))
    blocks.append((65, "Signs you're interested (only if the caller earns them):\n" + _bullets(s["buying_signals"])))
    blocks.append((75, "You go cold or end the call if:\n" + _bullets(s["deal_breakers"])))
    if s.get("facts"):
        blocks.append((20, "Background you know (it shapes what you ask; never lecture):\n"
                           + _bullets(f["says"] for f in s["facts"])))
    if s.get("seasonal"):
        blocks.append((58, "This time of year:\n" + _bullets(h["hook"] for h in s["seasonal"])))
    if s.get("small_talk"):
        blocks.append((35, "Small talk you might drop in once:\n" + _bullets(s["small_talk"])))
    blocks.append((50, f"If you agree to take details, the route you'd offer: {s['contact_route']}."))
    blocks.append((99, "Rules:\n" + _bullets(s["rules"])))

    def text(bs):
        order = {id(b): i for i, b in enumerate(blocks)}
        return "\n\n".join(t for _, t in sorted(bs, key=lambda b: order[id(b)]))

    keep = list(blocks)
    while len(text(keep)) > max_chars and len(keep) > 2:
        keep.remove(min((b for b in keep if b[0] < 99), key=lambda b: b[0]))
    return text(keep)


def persona_brief(firm_type: str | None = None, *, seed=None, month: int | None = None, max_chars: int = 4500,
                  kb: dict | None = None, **counts) -> str:
    """sample() + brief() in one call; counts are sample()'s n_* and with_gatekeeper."""
    return brief(sample(firm_type, seed=seed, month=month, kb=kb, **counts), max_chars=max_chars)


def judge_notes(s: dict) -> str:
    """For a scorer, never the persona: what an honest answer looks like for this slice's hard questions and worries,
    and what the season means for Sarah."""
    lines = [f"Firm type: {s['label']}."]
    for q in s.get("hard_questions") or []:
        lines.append(f"- Asked '{q['ask']}': {q['honest_shape']} (Sarah's facts: {q['sarah_has_fact']}"
                     + (f"; Ray gap: {q['gap']}" if q.get("gap") else "") + ")")
    for c in s.get("concerns") or []:
        lines.append(f"- Hidden worry: {c['concern']} Earned if {c['reveal_if']}; good answer: {c['reassured_by']}; "
                     f"bad answer: {c['put_off_by']}.")
    for h in s.get("seasonal") or []:
        if h.get("note_for_sarah"):
            lines.append(f"- Season ({h['id']}): {h['note_for_sarah']}")
    return "\n".join(lines)


def stats(kb: dict | None = None) -> dict:
    kb = _kb(kb)
    packs = kb["firm_types"].values()
    return {"packs": len(kb["firm_types"]), "questions": sum(len(p["questions"]) for p in packs),
            "objections": sum(len(p["objections"]) for p in packs),
            "hidden_concerns": sum(len(p["hidden_concerns"]) for p in packs), "facts": len(kb["facts"]),
            "seasonal_hooks": len(kb["seasonal_hooks"]), "hard_questions": len(kb["hard_questions"]),
            "gaps": len(kb["constfix_gaps"])}


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Print a robot persona brief from the property-people knowledge base.")
    ap.add_argument("firm_type", nargs="?", help="one of: " + ", ".join(firm_types()))
    ap.add_argument("--seed", default=None)
    ap.add_argument("--month", type=int, default=None)
    ap.add_argument("--gatekeeper", action="store_true")
    ap.add_argument("--judge", action="store_true", help="also print the scorer's notes")
    ap.add_argument("--gaps", action="store_true", help="print the questions Sarah can't answer yet (for Ray)")
    ap.add_argument("--stats", action="store_true")
    a = ap.parse_args(argv)
    if a.stats:
        print(stats())
        return 0
    if a.gaps:
        for i, g in enumerate(gaps(), 1):
            print(f"{i}. {g['question']}\n   now: {g['sarah_now']}\n   in repo: {g['elsewhere']}\n"
                  f"   Ray: {g['ray_to_supply']}")
        return 0
    s = sample(a.firm_type, seed=a.seed, month=a.month, with_gatekeeper=a.gatekeeper)
    print(brief(s))
    if a.judge:
        print("\n---- judge notes ----\n" + judge_notes(s))
    return 0


if __name__ == "__main__":                       # python -m leadbot.voice.robot_knowledge block_manager --seed 7
    raise SystemExit(main())
