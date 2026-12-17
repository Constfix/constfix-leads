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


CH_SOURCES = ("ch_bulk", "companies_house")
CH_IDLE_KEY = "ch_idle"
CH_IDLE_HOURS = 6


def ch_exhausted(ctx) -> bool:
    """Companies House has nothing to give right now: no bulk-file row waiting ('new') and every search slice in its
    cooldown (keywords.pick finds none)."""
    try:
        if ctx.db.one("SELECT 1 FROM ch_bulk WHERE state='new' LIMIT 1"):
            return False
    except Exception:                                    # noqa: BLE001 - no table yet: not exhausted
        return False
    return not keywords.pick(ctx, "companies_house", 1)


def ch_resting(ctx) -> bool:
    """R2 round 7 card C (live 16 Dec: 425 empty Companies House runs in 12 h, every 2-3 minutes): after a run found
    Companies House exhausted, its two finders are skipped until CH_IDLE_HOURS have passed, a new bulk snapshot has
    landed, or a row is waiting again (the daily load adds rows) - whichever comes first."""
    import json
    from datetime import datetime
    raw = ctx.db.kv_get(CH_IDLE_KEY)
    if not raw:
        return False
    try:
        d = json.loads(raw)
        at = datetime.fromisoformat(d["at"])
    except (ValueError, KeyError, TypeError):
        return False
    if (ctx.now() - at).total_seconds() >= CH_IDLE_HOURS * 3600:
        return False
    if (ctx.db.kv_get("ch_bulk_snapshot") or "") != (d.get("snapshot") or ""):
        return False                                     # a new snapshot landed
    try:
        if ctx.db.one("SELECT 1 FROM ch_bulk WHERE state='new' LIMIT 1"):
            return False
    except Exception:                                    # noqa: BLE001
        return False
    return True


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
    try:                                   # KEYWORDS 17 Dec: the bank's Brave rows (limits finder.keyword_bank.brave)
        from . import kwbank
        kwbank.seed_brave(ctx)
    except Exception as e:                 # noqa: BLE001 - never stops discovery
        ctx.db.log_event("source_error", source="keywords:bank", data={"error": type(e).__name__})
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
    resting = ch_resting(ctx)
    if resting:                             # card C: Companies House exhausted - try again in 6 h / on a new snapshot
        order = [s for s in order if s not in CH_SOURCES]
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
    if not resting and any(s in by_source for s in CH_SOURCES) and not any(by_source.get(s) for s in CH_SOURCES):
        try:
            if ch_exhausted(ctx):
                import json
                ctx.db.kv_set(CH_IDLE_KEY, json.dumps({"at": ctx.now().isoformat(),
                                                       "snapshot": ctx.db.kv_get("ch_bulk_snapshot") or ""}))
                ctx.db.log_event("ch_resting", source="companies_house",
                                 data={"hours": CH_IDLE_HOURS, "why": "no bulk rows waiting, every search slice in "
                                                                     "its cooldown"})
        except Exception as e:              # noqa: BLE001 - the rest is an optimisation only
            ctx.db.log_event("source_error", source="ch_idle", data={"error": type(e).__name__})
    keywords.refresh_stats(ctx)
    ctx.db.log_event("discovery_run", data={"new": len(ids), "by_source": by_source, "used": store.used,
                                            "ch_resting": resting,
                                            "plan": plan, "topup": topup, "free_only": free_only,
                                            "factors": {k: v for k, v in factors.items() if v != 1.0}})
    return ids
