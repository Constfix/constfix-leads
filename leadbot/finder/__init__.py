"""Agent 2: lead finder (discovery) and tenders. Contract: leadbot/interfaces.py.

run_discovery picks sources by tunables 'sources' weights, free first (ch_bulk, companies_house, osm, directories),
then paid
(brave, places) while the budget allows. Each source gets a share of what is still needed, so a source that
under-delivers leaves more for the next. A source with no key configured is skipped.
"""
from __future__ import annotations

import math

from . import brave, ch_bulk, companies_house, directories, keywords, osm, places
from .store import Store
from .tenders import run_tenders

__all__ = ["run_discovery", "run_tenders"]

FREE = ("ch_bulk", "companies_house", "osm", "directories")
PAID = ("brave", "places")
RUNNERS = {"ch_bulk": ch_bulk.discover, "companies_house": companies_house.discover, "osm": osm.discover, "directories": directories.discover,
           "brave": brave.discover, "places": places.discover}


def _available(ctx, source: str) -> bool:
    s = ctx.settings
    if source == "companies_house":     # websites come from the free finder (guess.py); Brave is optional
        return bool(s.companies_house_key)
    if source == "brave":
        return bool(s.brave_key)
    if source == "places":
        return bool(s.places_key)
    return True


def run_discovery(ctx, max_new: int) -> list[int]:
    if ctx.paused or max_new <= 0:
        return []
    keywords.seed(ctx)
    keywords.refresh_stats(ctx)
    keywords.retire(ctx)
    keywords.add_variants(ctx)
    store = Store(ctx)
    weights = ctx.tunables.get("sources", default={}) or {}
    order = [s for group in (FREE, PAID)
             for s in sorted(group, key=lambda x: -float(weights.get(x, 0)))
             if float(weights.get(s, 0)) > 0 and _available(ctx, s)]
    ids: list[int] = []
    by_source: dict[str, int] = {}
    for i, source in enumerate(order):
        need = max_new - len(ids)
        if need <= 0 or ctx.paused:
            break
        rest_w = sum(float(weights[s]) for s in order[i:])
        quota = need if i == len(order) - 1 else max(1, math.ceil(need * float(weights[source]) / rest_w))
        try:
            got = RUNNERS[source](ctx, store, quota)
        except Exception as e:      # one broken source must not stop the others
            ctx.db.log_event("source_error", source=source, data={"error": type(e).__name__, "msg": str(e)[:200]})
            got = []
        ids += got
        by_source[source] = len(got)
    keywords.refresh_stats(ctx)
    ctx.db.log_event("discovery_run", data={"new": len(ids), "by_source": by_source, "used": store.used})
    return ids
