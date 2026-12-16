"""Agent 2: lead finder (discovery) and tenders. Contract: leadbot/interfaces.py.

run_discovery picks sources by tunables 'sources' weights, free first (ch_bulk, companies_house, osm, directories),
then paid
(brave, places) while the budget allows. Each source gets a share of what is still needed, so a source that
under-delivers leaves more for the next. A source with no key configured is skipped.
"""
from __future__ import annotations

import math
import time

from . import brave, ch_bulk, companies_house, directories, health, keywords, mojeek, osm, pipeline, places
from .store import Store
from .tenders import run_tenders

__all__ = ["run_discovery", "run_tenders"]

FREE = ("ch_bulk", "companies_house", "osm", "directories")
PAID = ("brave", "places", "mojeek")     # B4: mojeek OFF (Business plan + key + budget + tunables sources.mojeek)
RUNNERS = {"ch_bulk": ch_bulk.discover, "companies_house": companies_house.discover, "osm": osm.discover, "directories": directories.discover,
           "brave": brave.discover, "places": places.discover, "mojeek": mojeek.discover}


def _available(ctx, source: str) -> bool:
    s = ctx.settings
    if source == "companies_house":     # websites come from the free finder (guess.py); Brave is optional
        return bool(s.companies_house_key)
    if source == "brave":
        return bool(s.brave_key)
    if source == "places":
        return bool(s.places_key)
    if source == "mojeek":              # only on the Business plan (storage rights) with a key
        return mojeek.allowed(ctx)[0]
    return True


def run_discovery(ctx, max_new: int, topup: bool = False, free_only: bool = False) -> list[int]:
    """Find up to max_new new firms. The pipeline controller trims that to what is needed to keep ~1.5 days of
    no-CAPTCHA form-ready firms waiting (0 = rest this run); below target, sources with the best form yield get
    a bigger share and go first. Source health is reviewed once a day.
    topup: the checker queue is running short (pipeline.topup_need): the bulk finder uses more workers.
    free_only: a top-up run between the regular 20-minute runs: no paid source (Brave, Places), so their spend
    doesn't grow with the number of runs."""
    if ctx.paused or max_new <= 0:
        return []
    try:
        health.daily(ctx)
    except Exception as e:
        ctx.db.log_event("source_error", source="health", data={"error": type(e).__name__, "msg": str(e)[:200]})
    try:                                   # verified agent firms: size / new blocks / takeover multiply the score
        from .agents import boost_verified
        boost_verified(ctx)
    except Exception as e:
        ctx.db.log_event("source_error", source="ch_bulk:agents", data={"error": type(e).__name__, "msg": str(e)[:200]})
    max_new, plan = pipeline.plan(ctx, max_new)
    if max_new <= 0:
        last = ctx.db.kv_get("discovery_rest_logged")
        if last != plan.get("why"):
            ctx.db.log_event("discovery_rest", data=plan)
        ctx.db.kv_set("discovery_rest_logged", plan.get("why"))
        return []
    ctx.db.kv_set("discovery_rest_logged", "")
    keywords.seed(ctx)
    keywords.refresh_stats(ctx)
    keywords.retire(ctx)
    keywords.add_variants(ctx)
    store = Store(ctx)
    store.topup = topup
    weights = dict(ctx.tunables.get("sources", default={}) or {})
    factors = pipeline.source_factors(ctx, list(weights))
    weights = {k: (float(v) * factors.get(k, 1.0) if isinstance(v, (int, float)) and v > 0 else v)
               for k, v in weights.items()}
    from . import quota                     # ENH1: a proven poor source (<5% form leads over 50+ checked) runs less
    weights = {k: (float(v) * quota.factor(ctx, "source:" + k) if isinstance(v, (int, float)) and v > 0 else v)
               for k, v in weights.items()}
    order = [s for group in ((FREE,) if free_only else (FREE, PAID))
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
        t0 = time.monotonic()
        first_ev = ctx.db.scalar("SELECT MAX(id) FROM events", default=0)
        failed = False
        store.consumer = "source:" + source        # B6: whose shared-budget units these are (finder/value.py)
        try:
            got = RUNNERS[source](ctx, store, quota)
        except Exception as e:      # one broken source must not stop the others
            ctx.db.log_event("source_error", source=source, data={"error": type(e).__name__, "msg": str(e)[:200]})
            got, failed = [], True
        if not failed:
            failed = bool(ctx.db.scalar("SELECT COUNT(*) FROM events WHERE id>? AND type='source_error' AND "
                                        "(source=? OR source LIKE ?)", (first_ev, source, source + ":%"), default=0))
        store.consumer = None
        health.record_run(ctx, source, time.monotonic() - t0, failed, len(got))
        ids += got
        by_source[source] = len(got)
    keywords.refresh_stats(ctx)
    ctx.db.log_event("discovery_run", data={"new": len(ids), "by_source": by_source, "used": store.used,
                                            "plan": plan, "topup": topup, "free_only": free_only,
                                            "factors": {k: v for k, v in factors.items() if v != 1.0}})
    return ids
