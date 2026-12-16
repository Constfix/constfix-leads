"""Which found firms the checker should look at first (Ray, 15 Dec: only no-CAPTCHA form leads count).

A priority in [0, 1) is stored in firms.score when a firm is found (Store.add). The checker overwrites
firms.score with its own score when it verifies the firm, so this value only matters while status='found'.
Higher first:
- Ray's own past form firms (source 'forms_used'): they rejoin the 2-week rotation, so check them early;
- homepage hints of a plain enquiry form (WordPress + Contact Form 7 / WPForms / Gravity / Elementor form);
- sources rich in small independent firms with their own websites (OpenStreetMap high-street agents,
  member directories, Companies House agents); once a source (each member directory, each bulk-file SIC) has
  30+ checked firms, its measured no-CAPTCHA form-ready share replaces the fixed guess (pipeline.yields);
- the segment's current weight (core first);
- recently incorporated firms (small bonus).
A homepage that already loads a CAPTCHA goes to the back; estate-agency platform sites lower down.
"""
from __future__ import annotations

import json
import math
import re
from datetime import timedelta

SOURCE_BASE = {"forms_used": 0.9, "osm": 0.45, "directory": 0.4, "ch_bulk": 0.35, "companies_house": 0.35, "brave": 0.3,
               "places": 0.3, "tender": 0.2, "seed_prospects": 0.5,
               "portal": 0.85,     # agents found through their Fixflo portal (portal_users.py): checked first
               "ctlog": 0.45,      # new letting / block-management websites from Certificate Transparency (ctlog.py)
               "ico": 0.35,        # ICO register of fee payers (finder/ico.py): companies with a property name
               "rsh": 0.4,         # registered providers of social housing (finder/rsh.py): landlords that order repairs
               "rmc_self": 0.45,   # self-managed residents' block companies with their own website (finder/rmc_self.py)
                                   # (B6 / R3 card C: 0.35 -> 0.45, block kind ~2.5 positives per 100)
               "agent_relink": 0.55,   # LEAD3: lost managing agents of 3+ residents' block companies (agent_relink.py)
                                       # (B6 / R3 card C: 0.45 -> 0.55)
               "rmc_agent": 0.6,   # R3 round 3 card B (above agent_relink 0.55): agents of 2+ agent-run block companies (rmc_self.agent_firms)
               "claude_ws": 0.35}      # LEAD3: Claude web search (claude_search.py): pre-filtered independents
FORM_PLUGINS = ("cf7", "wpforms", "gravity", "elementor_form")

# One-line ORDER BY for the checker queue (same order as next_to_check).
CHECK_ORDER_SQL = ("ORDER BY CASE WHEN source='forms_used' THEN 0.9 ELSE COALESCE(score, 0) END DESC, id")


MIN_CHECKED = 30             # checked firms before a source's own form-ready share is used
YIELD_REFRESH_MIN = 60


def _yields(ctx) -> dict:
    """pipeline.yields, cached in kv for an hour (Store.add calls this for every firm found)."""
    raw = ctx.db.kv_get("found_priority_yields")
    if raw:
        d = json.loads(raw)
        if d.get("at", "") > (ctx.now() - timedelta(minutes=YIELD_REFRESH_MIN)).isoformat():
            return d["y"]
    from .pipeline import yields
    try:
        y = yields(ctx)
    except Exception:
        y = {}
    ctx.db.kv_set("found_priority_yields", json.dumps({"at": ctx.now().isoformat(), "y": y}))
    return y


def measured_base(ctx, source: str | None, keyword: str | None = None) -> float | None:
    """0.2 .. 0.7 from the measured form-ready share of the most specific group with enough data (bulk SIC or
    member directory, then the source); None before there is data."""
    from .health import key_of
    src = source or ""
    keys = []
    if src == "ch_bulk" and (keyword or "").startswith("bulk:"):
        keys.append("sic:" + keyword[5:].split(" ")[0])
    if src.startswith("directory:"):
        keys.append("dir:" + src.split(":", 1)[1])
    keys.append("source:" + key_of(src))
    y = _yields(ctx)
    for k in keys:
        n, f = y.get(k, [0, 0])
        if n >= MIN_CHECKED:
            return round(min(0.7, max(0.2, 0.25 + 1.5 * f / n)), 3)
    return None


def found_priority(ctx, source: str | None, segment: str | None, hints: dict | None = None,
                   keyword: str | None = None) -> float:
    base = SOURCE_BASE.get((source or "").split(":")[0], 0.3)
    if (source or "").split(":")[0] not in ("forms_used", "seed_prospects", "portal"):
        m = measured_base(ctx, source, keyword)
        if m is not None:
            base = m
    h = hints or {}
    if any(h.get(k) for k in FORM_PLUGINS):
        base += 0.25
    elif h.get("wordpress"):
        base += 0.1
    if h.get("captcha"):
        base -= 0.3
    if h.get("agent_platform"):
        base -= 0.15                  # estate-agency platform sites: forms often CAPTCHA'd or portal-only
    if h.get("young"):
        base += 0.05                  # incorporated in the last 3 years: more open to a new contractor
    if h.get("blocks"):               # managing agent: block companies registered care of it (agents.py)
        base += min(0.15, 0.05 * math.log2(1 + int(h["blocks"])))
    if int(h.get("blocks") or 0) >= 2 or h.get("takeover"):
        base += 0.1                   # B6 / R3 card C: the block-manager kind (2+ block companies, or one taken over)
    if h.get("new_blocks"):
        base += 0.05                  # taking on new blocks now
    if h.get("new_block"):
        base += 0.1                   # a block company set up care of it in the last 14 days (new_blocks.py)
    if h.get("takeover"):
        base += 0.2                   # just took over a block from another agent: needs contractors now
    if h.get("new_company"):
        base += 0.05                  # incorporated in the last few days (new_companies.py)
    if h.get("award"):
        base += 0.1                   # just won a repairs contract (awards.py)
    if h.get("ico_fresh"):
        base += 0.1                   # registered with the ICO in the last 30 days: a new business (ico.py)
    if re.search(r"[23]", str(h.get("ico_tier") or "")):
        base += 0.05                  # ICO fee tier 2/3: a bigger organisation
    try:                              # IMP1 (16 Dec): sources whose firms actually reply are checked first
        from .source_score import tilt
        base += tilt(ctx, source, keyword)
    except Exception:
        pass
    if segment == "finders":
        base += 0.05                  # B6 / R3 card C: finders (FRA / H&S / surveyors) answer as partners (~1.2/100)
    seg_w = 0.5
    if segment:
        seg_w = float((ctx.tunables.get("segments", segment, default={}) or {}).get("weight", 0.5))
    base += 0.2 * min(max(seg_w, 0.0), 1.0)
    return round(min(max(base, 0.0), 0.99), 3)


def next_to_check(ctx, n: int) -> list[int]:
    """Ids of found firms in check order."""
    return [r["id"] for r in ctx.db.all(f"SELECT id FROM firms WHERE status='found' {CHECK_ORDER_SQL} LIMIT ?", (n,))]
