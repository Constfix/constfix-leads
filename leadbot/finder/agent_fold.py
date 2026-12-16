"""Old 'stale' managing-agent rows and name variants of one agent (ENH1, 16 Dec; coordinator-approved).

Live 16 Dec (diag 20261216-enh1-l): 263 ch_agents rows are 'stale' - the labels from before IMP1's clean_label
('CHANEYS LIMITED ROOM', 'AXE BLOCK MANAGEMENT LTD THOMAS HOUSE'). Every one of the 245 that name an agent cleans to
an agent that is current, and its blocks are ALREADY in that agent's count: agents.refresh recounts every block
company in the register under the cleaned name each day (CHANEYS stale 143 / current 143, NEIL DOUGLAS 121 / 131,
COMMON GROUND ESTATE & PROPERTY MANAGEMENT 110 / 110, AXE 78 / 83). Adding the stale counts would count those
blocks twice, so this module does NOT add them; it records where each stale row went:
  1. stale rows: merged_into = the current agent's key (history kept: the row, its old label, counts and state are
     never changed or deleted); a firm / website the old row had and the current one lacks is carried over.
The counts that really were split are name VARIANTS of one agent among the current rows: 'COMMON GROUND' (15) is
'COMMON GROUND ESTATE & PROPERTY MANAGEMENT' (110), 'EKOR' (10) is 'EKOR BLOCK MANAGEMENT' (15), 'BROADOAK' (5) is
'BROADOAK MANAGEMENT' (22). So:
  2. variants: a key that is another key's first words, the rest only business / legal / place words ('estate',
     'property', 'management', 'ltd', 'london' ...), folds into the bigger one - counts add up (blocks, new blocks,
     takeovers, areas), the variant row is marked state 'merged' with merged_into (never deleted), and a firm /
     website it had moves to the agent. Strict: the shared words must name the firm (a distinctive word; one word
     only if 4+ letters, not a common word, and no other agent starts with it); a variant that could belong to two
     agents is left alone.
Run inside agents.refresh after the counts (so it is idempotent: each refresh starts from the register again).
Agents that now have 5+ blocks and no firm or website are picked up by the gap filler's website look-up
(gap.agent_candidates) by themselves. Switch: tunables finder.agent_fold (enabled). Read-only report:
    python -m leadbot.finder.agent_fold --report      (allowlisted for live diagnostics)
"""
from __future__ import annotations

import argparse
import json
import sys

from .agents import NOT_AGENT, _BUSINESS, akey, clean_label

EXTRA = {"and", "ltd", "limited", "llp", "plc", "the", "uk", "london", "managing", "block", "blocks", "estate",
         "agents", "agent", "property", "properties", "management", "services", "service", "lettings", "group"}
TAIL_OK = set(_BUSINESS) | EXTRA
COMMON = {"martin", "trinity", "pinnacle", "premier", "capital", "crown", "royal", "city", "park", "prime", "first",
          "central", "national", "quality", "elite", "ideal", "smart", "alpha", "apex", "summit", "heritage",
          "horizon", "phoenix", "united", "global", "best", "star", "gold", "golden", "silver", "home", "homes",
          "london", "house", "court", "town", "country", "green", "white", "black", "north", "south", "east", "west"}


def enabled(ctx) -> bool:
    try:
        cfg = ctx.tunables.get("finder", "agent_fold", default=None) if getattr(ctx, "tunables", None) else None
    except Exception:                  # noqa: BLE001
        cfg = None
    if isinstance(cfg, dict):
        return bool(cfg.get("enabled", cfg.get(True, True)))
    return cfg is not False


def _distinct(toks: list[str]) -> list[str]:
    from .store import _GENERIC
    return [t for t in toks if t not in TAIL_OK and t not in _GENERIC and len(t) >= 3]


def variant_map(blocks: dict[str, int]) -> dict[str, str]:
    """{variant key: main key} among current agents (pure; see the module doc for the rules)."""
    keys = sorted(blocks)
    first_tok: dict[str, list[str]] = {}
    for k in keys:
        first_tok.setdefault(k.split()[0], []).append(k)
    cand: dict[str, set[str]] = {}
    for k in keys:
        toks = k.split()
        dist = _distinct(toks)
        if not dist:
            continue
        if len(toks) == 1 and (len(toks[0]) < 4 or toks[0] in COMMON):
            continue
        longer = [o for o in first_tok.get(toks[0], []) if o != k and o.split()[:len(toks)] == toks
                  and all(t in TAIL_OK for t in o.split()[len(toks):])]
        if not longer:
            continue
        group = {k, *longer}
        if len(toks) == 1 and set(first_tok[toks[0]]) - group:       # another firm starts with the same word
            continue
        main = max(group, key=lambda x: (blocks[x], -len(x), x))
        for g in group - {main}:
            cand.setdefault(g, set()).add(main)
    out = {g: next(iter(m)) for g, m in cand.items() if len(m) == 1}
    return {g: m for g, m in out.items() if m not in out}            # no chains: a main is never a variant itself


def stale_map(rows, current: set[str]) -> dict[str, str]:
    """{stale key: current key it cleans to} (pure)."""
    out = {}
    for r in rows:
        label = clean_label(r["label"])
        k = akey(label)
        if k and k in current and not NOT_AGENT.search(label) and k != r["key"]:
            out[r["key"]] = k
    return out


def plan(ctx) -> dict:
    """What a fold would do now, read-only."""
    cur = {r["key"]: r for r in ctx.db.all("SELECT * FROM ch_agents WHERE state NOT IN ('stale','merged')")}
    merged = {r["key"]: r for r in ctx.db.all("SELECT * FROM ch_agents WHERE state='merged'")}
    allc = {**cur, **merged}
    base = {k: int(r["blocks"] or 0) for k, r in allc.items()}
    vm = variant_map(base)
    stale = ctx.db.all("SELECT * FROM ch_agents WHERE state='stale'")
    sm = stale_map(stale, set(allc))
    sm = {s: vm.get(k, k) for s, k in sm.items()}
    gains: dict[str, int] = {}
    for v, m in vm.items():
        gains[m] = gains.get(m, 0) + base[v]
    return {"current": cur, "all": allc, "base": base, "variants": vm, "stale": stale, "stale_map": sm, "gains": gains}


def _how(r):
    """The moved link's ch_agents.link_how (BLOCKLINE: the Companies House line reads it), None if unknown."""
    try:
        return r["link_how"] if r is not None else None
    except (IndexError, KeyError):
        return None


def apply(ctx) -> dict | None:
    """Fold now (called by agents.refresh right after it recounted). Idempotent. None when switched off."""
    if not enabled(ctx):
        return None
    from .agents import ensure_table
    ensure_table(ctx)
    p = plan(ctx)
    db = ctx.db
    for m, extra in p["gains"].items():
        vs = [v for v, mm in p["variants"].items() if mm == m]
        rows = [p["all"][x] for x in [m, *vs]]
        areas: dict[str, int] = {}
        for r in rows:
            for a in json.loads(r["areas"] or "[]"):
                areas[a] = areas.get(a, 0) + 1
        main = p["all"][m]
        src = main if main["firm_id"] else next((r for r in rows if r["firm_id"]), None)
        firm = src["firm_id"] if src is not None else None
        site = main["site"] or next((r["site"] for r in rows if r["site"]), None)
        db.execute("UPDATE ch_agents SET blocks=?, new_blocks=?, gained=?, areas=?, firm_id=?, site=?, state=?, "
                   "link_how=? WHERE key=?", (sum(p["base"][x] for x in [m, *vs]),
                                              sum(int(r["new_blocks"] or 0) for r in rows),
                                              sum(int(r["gained"] or 0) for r in rows),
                                              json.dumps(sorted(areas, key=lambda a: -areas[a])[:3]), firm, site,
                                              "done" if firm else main["state"], _how(src), m))
        for v in vs:
            db.execute("UPDATE ch_agents SET state='merged', merged_into=? WHERE key=?", (m, v))
    for s, k in p["stale_map"].items():
        db.execute("UPDATE ch_agents SET merged_into=? WHERE key=? AND state='stale'", (k, s))
        old = next(r for r in p["stale"] if r["key"] == s)
        if old["firm_id"] or old["site"]:
            db.execute("UPDATE ch_agents SET link_how=CASE WHEN firm_id IS NULL THEN ? ELSE link_how END, "
                       "firm_id=COALESCE(firm_id, ?), site=COALESCE(NULLIF(site,''), ?) WHERE key=?",
                       (_how(old) if old["firm_id"] else None, old["firm_id"], old["site"], k))
    out = {"variants": len(p["variants"]), "agents_up": len(p["gains"]), "stale_linked": len(p["stale_map"])}
    if ctx.db.kv_get("agent_fold_last") != json.dumps(out):
        ctx.db.kv_set("agent_fold_last", json.dumps(out))
        ctx.db.log_event("agent_fold", source="ch_agents", data=out)
    return out


def report_lines(ctx, top: int = 20) -> list[str]:
    p = plan(ctx)                       # read-only: no table changes (the live database may not have merged_into yet)
    stale_blocks = sum(int(r["blocks"] or 0) for r in p["stale"] if r["key"] in p["stale_map"])
    cur_blocks = sum(p["base"].get(k, 0) for k in set(p["stale_map"].values()))
    out = [f"Managing agents: {len(p['current'])} current, {len(p['stale'])} stale (old labels), "
           f"{len(p['all']) - len(p['current'])} already merged." + ("" if enabled(ctx) else "  [switched OFF]"),
           f"Stale rows -> a current agent: {len(p['stale_map'])} (their {stale_blocks} blocks are already counted in "
           f"those agents' {cur_blocks}: not added again); not an agent / no name: "
           f"{len(p['stale']) - len(p['stale_map'])}.",
           f"Name variants folding into one agent: {len(p['variants'])}; agents whose block count goes up: "
           f"{len(p['gains'])}.", "", f"Top {top} by new block count:"]
    for m, extra in sorted(p["gains"].items(), key=lambda kv: -(p["base"][kv[0]] + kv[1]))[:top]:
        r = p["all"][m]
        vs = [v for v, mm in p["variants"].items() if mm == m]
        status = "firm" if r["firm_id"] else ("website known" if r["site"] else "no website yet -> gap look-up"
                                               if p["base"][m] + extra >= 5 else "no website yet")
        out.append(f"  {p['base'][m] + extra:4} (was {p['base'][m]:3})  {r['label'][:50]}  <- "
                   f"{', '.join(p['all'][v]['label'][:40] for v in vs)}  [{status}]")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.agent_fold",
                                 description="Read-only: what folding stale agent rows and name variants would do.")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--top", type=int, default=20)
    a = ap.parse_args(argv)
    if not a.report:
        ap.error("give --report (this command never changes anything)")
    from types import SimpleNamespace
    from ..audit import RODB
    from ..config import load_settings
    st = load_settings()
    ctx = SimpleNamespace(db=RODB(st.db_path), tunables=None)
    for line in report_lines(ctx, max(1, min(a.top, 50))):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
