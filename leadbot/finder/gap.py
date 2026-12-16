"""Filling the gap while the Companies House register file is used up (ENH1, 16 Dec; coordinator-approved).

Live 16 Dec 02:04 UTC (diag 20261216-enh1-k): all 33,119 register rows have been looked at (the next monthly file
comes in January), so the best source gives nothing new. Meanwhile 944 managing agents of residents' block companies
have been looked up and only 111 became firms: 135 of them run 5+ block companies (CHANEYS 143, NEIL DOUGLAS 131,
COMMON GROUND 110, AXE 83, JFM 58, STERLING ESTATES MANAGEMENT 43, HAUS 41 ...) and the free website finder found
no site for most - Ray's core target, lost.

While the register queue is (nearly) empty, switchable (tunables finder.gap_fill), free sources only:
1. Big block agents' websites: Brave's free monthly share (budget.py) goes first to the agents running the most
   block companies the free finder missed, at most agent_brave_per_day (10) a day, each agent once; a result counts
   only when its domain carries the agent's distinctive name (brave.find_website, unchanged). Found -> the finder
   (source ch_bulk, keyword 'bulk:98000 <area>', core, 'managing agent (N block companies care of it)', the block
   counts as hints, so agents.boost_verified ranks it like the others).
2. New companies since the register file: Companies House advanced search (new_companies.run, one query per SIC
   code so no query runs past the API's paging) for the last backfill_days (21), once per register snapshot ->
   the register queue the bulk finder reads (and new block companies add blocks to their agents).
3. IMP6's new block companies (new_blocks.run, last 14 days -> their agents) daily instead of weekly.
Companies House calls stay as each module already paces them (new_blocks 0.6 s apart, <= 150 profiles a run).
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

DEFAULTS = {"enabled": True, "gap_rows": 50, "agent_brave_per_day": 10, "agent_min_blocks": 5, "backfill_days": 21,
            "new_blocks_every_days": 1}
NEW_BLOCKS_NORMAL_DAYS = 7


def settings(ctx) -> dict:
    out = dict(DEFAULTS)
    try:
        cfg = ctx.tunables.get("finder", "gap_fill", default=None) if getattr(ctx, "tunables", None) else None
    except Exception:                  # noqa: BLE001
        cfg = None
    if isinstance(cfg, dict):
        if True in cfg and "enabled" not in cfg:      # 'on:' in YAML reads as the boolean True
            cfg = {**cfg, "enabled": cfg[True]}
        out.update({k: v for k, v in cfg.items() if k in DEFAULTS})
    elif cfg is False:
        out["enabled"] = False
    return out


def active(ctx) -> bool:
    """The register queue is (nearly) empty and gap filling is on."""
    s = settings(ctx)
    if not s["enabled"]:
        return False
    try:
        left = ctx.db.scalar("SELECT COUNT(*) FROM ch_bulk WHERE state='new'", default=0)
    except Exception:                  # noqa: BLE001 - no ch_bulk table yet: nothing loaded, nothing to fill
        return False
    return int(left or 0) < int(s["gap_rows"])


# ---------------------------------------------------------------- 1. big block agents' websites (Brave free share)
def agent_candidates(ctx, n: int) -> list:
    from . import agents
    agents.ensure_table(ctx)
    s = settings(ctx)
    ruled_out = ""                   # LEAD3: agents the relink pass ruled out (excluded / not an agent / ambiguous)
    if "relink" in {r["name"] for r in ctx.db.all("PRAGMA table_info(ch_agents)")}:
        ruled_out = "AND COALESCE(relink, '') NOT LIKE 'skip:%' "
    rows = ctx.db.all("SELECT * FROM ch_agents WHERE state='done' AND firm_id IS NULL AND COALESCE(site,'')='' AND "
                      "blocks >= ? " + ruled_out + "ORDER BY blocks DESC, key LIMIT ?",
                      (int(s["agent_min_blocks"]), int(n) * 3 + 20))
    out = []
    for r in rows:
        if ctx.db.kv_get(f"gap_agent:{r['key']}") or agents.NOT_AGENT.search(r["label"] or ""):
            continue
        out.append(r)
        if len(out) >= n:
            break
    return out


def agent_websites(ctx, store, max_new: int) -> list[int]:
    """Up to today's allowance of Brave look-ups for the biggest block agents with no website yet."""
    from . import agents, brave
    from . import companies_house as chm
    s = settings(ctx)
    day_key = f"gap_agent_brave:{ctx.now().date()}"
    used = int(ctx.db.kv_get(day_key, "0") or 0)
    left = min(int(s["agent_brave_per_day"]) - used, max_new)
    ids: list[int] = []
    if left <= 0:
        return ids
    looked = found = 0
    for a in agent_candidates(ctx, left):
        if store.halt or not brave.ready(ctx, store, brave.AGENT_NOTE):
            break                                   # no Brave now (no key, budget, run cap): try again next run
        if store.name_blocked(a["label"]) or store.known_name(a["label"]):    # excluded, or already a firm
            ctx.db.kv_set(f"gap_agent:{a['key']}", "skipped")
            continue
        site = brave.find_website(ctx, store, a["label"], None, note=brave.AGENT_NOTE)
        looked += 1
        ctx.db.kv_set(day_key, str(used + looked))
        ctx.db.kv_set(f"gap_agent:{a['key']}", site or "none")
        if not site:
            continue
        found += 1
        area = (json.loads(a["areas"] or "[]") or ["-"])[0]
        co = agent_company(ctx, store, a["label"])       # its company number: the checker's 'ch_agent_number' proof
        fid = store.add(name=co.get("name") or a["label"], website=site, source="ch_bulk",
                        keyword=f"bulk:{chm.RMC} {area}", segment="core",
                        firm_type=f"managing agent ({a['blocks']} block companies care of it)",
                        postcode=co.get("postcode"), company_no=co.get("no"),
                        hints={**agents.hints_of(a), "found_by": "gap: Brave look-up for a big block agent"})
        ctx.db.execute("UPDATE ch_agents SET site=?, firm_id=COALESCE(?, firm_id) WHERE key=?", (site, fid, a["key"]))
        if fid:
            ids.append(fid)
    if looked:
        ctx.db.log_event("gap_agents", source="ch_agents", data={"looked": looked, "found": found, "new": len(ids)})
    return ids


def agent_company(ctx, store, label: str) -> dict:
    """The agent's own company: our register table first (free), else one Companies House name search; {} when
    unsure. The checker only uses the number when the site's own name or number matches that company exactly."""
    from . import companies_house as chm
    from .store import name_tokens
    norm = " ".join(name_tokens(label or ""))
    try:
        hit = ctx.db.one("SELECT name, company_no, postcode FROM ch_bulk WHERE name_norm=? AND sic!=?", (norm, chm.RMC))
    except Exception:                  # noqa: BLE001
        hit = None
    if hit:
        return {"name": hit["name"], "no": hit["company_no"], "postcode": hit["postcode"]}
    if not getattr(ctx.settings, "companies_house_key", None):
        return {}
    try:
        it = chm._lookup(ctx, store, label) or {}
    except Exception:                  # noqa: BLE001 - a failed look-up just means no number
        return {}
    if not it or (it.get("company_status") or "active") != "active":
        return {}
    return {"name": it.get("title"), "no": it.get("company_number"),
            "postcode": (it.get("address") or {}).get("postal_code")}


# ---------------------------------------------------------------- 2. new companies since the register file
def backfill(ctx) -> dict | None:
    """Once per register snapshot, while the gap is on: the last backfill_days of new companies, per SIC code."""
    if not active(ctx) or not getattr(ctx.settings, "companies_house_key", None):
        return None
    snap = ctx.db.kv_get("ch_bulk_snapshot") or "none"
    key = f"gap_backfill:{snap}"
    if ctx.db.kv_get(key):
        return None
    from . import ch_bulk, new_companies
    days = int(settings(ctx)["backfill_days"])
    tot = {"codes": 0, "seen": 0, "queued": 0, "blocks": 0, "pages": 0}
    for code in sorted(ch_bulk.wanted_codes()):
        r = new_companies.run(ctx, days=days, only=[code])
        tot["codes"] += 1
        for k in ("seen", "queued", "blocks", "pages"):
            tot[k] += int(r.get(k) or 0)
    ctx.db.kv_set(key, json.dumps({"at": ctx.now().isoformat(), **tot}))
    ctx.db.log_event("gap_backfill", source="new_companies", data={"snapshot": snap, "days": days, **tot})
    return tot


# ---------------------------------------------------------------- 3. IMP6's new block companies, more often
def new_blocks_due(ctx) -> bool:
    """IMP6's weekly run, daily while the gap is on. Records the run when due."""
    every = settings(ctx)["new_blocks_every_days"] if active(ctx) else NEW_BLOCKS_NORMAL_DAYS
    last = ctx.db.kv_get("gap_new_blocks_at")
    now = ctx.now().replace(tzinfo=None)
    if last and datetime.fromisoformat(last) > now - timedelta(days=float(every)) + timedelta(minutes=30):
        return False
    ctx.db.kv_set("gap_new_blocks_at", now.isoformat(timespec="seconds"))
    return True
