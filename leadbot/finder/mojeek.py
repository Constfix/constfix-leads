"""Mojeek Search API: a second web search, modelled on brave.py (B4, 16 Dec; research R1 round 9 card 3). OFF.

Why Mojeek: of the search APIs checked (R1 round 9), its Business plan is the one whose terms let us KEEP results:
'storage rights which permit indefinite data retention' (API terms 1.6.6: 'You may retain Data indefinitely only if
you subscribe to a plan with storage rights'); commercial use allowed, no marketing / lead-gen ban, no deletion duty on
termination. The Startup plan only allows a 1-hour cache, so results from it must never be stored.

It is PAID (£3 / 1,000 queries on the Business plan, an account and card in Ray's name) and Ray has NOT signed up.
The bot never signs up, never asks Ray to, and refuses to send a single query unless ALL of these hold:
  - limits.yaml finder.mojeek.plan is 'business' (set by a person once the account is on the Business plan);
  - a key is present (MOJEEK_KEY);
  - the monthly paid budget allows it (budget provider 'mojeek', no free allowance: Ray's budget is $0 today);
  - tunables sources.mojeek > 0 (absent today) for the regular discovery runs.

What it runs: the same keyword templates as Brave after LEAD3's tuning (5f40209): Brave's rows (query, segment, area,
weight) are copied as 'mojeek' rows, templates Brave has switched off (weight 0) stay off, 'portals' never runs (no
lists for Ray). Its own rows learn from its own results (keywords.pick / refresh_stats / retire, source 'mojeek').
Each result's homepage is added like Brave's (source 'mojeek', the title only as a placeholder name the checker
replaces); spend logged under provider 'mojeek', caps as Brave's (finder.mojeek_per_run / _per_day).

API (check against Mojeek's own documentation when the account exists): GET https://api.mojeek.com/search with
api_key, q, fmt=json, t (results, at most 40 on the Business plan), rb=GB (region bias); answer
{"response": {"status": "OK", "results": [{"url", "title", "desc"}, ...]}}.
"""
from __future__ import annotations

import httpx

from ..db import norm_domain
from . import keywords
from .brave import title_name
from .store import Store, homepage, site_blocked

API = "https://api.mojeek.com/search"
PROVIDER = "mojeek"
PLAN_REQUIRED = "business"
MAX_RESULTS = 40


def plan(ctx) -> str:
    try:
        return str(ctx.limits.get("finder", "mojeek", "plan", default="") or "").strip().lower()
    except Exception:                                    # noqa: BLE001 - no limits: no plan
        return ""


def allowed(ctx) -> tuple[bool, str]:
    """(may Mojeek be asked at all, why not). Business plan (storage rights) AND a key - nothing else is enough."""
    if plan(ctx) != PLAN_REQUIRED:
        return False, (f"limits finder.mojeek.plan is '{plan(ctx) or 'not set'}': only the Business plan's terms "
                       "allow keeping results")
    if not getattr(ctx.settings, "mojeek_key", None):
        return False, "no MOJEEK_KEY"
    return True, ""


def results_per_query(ctx) -> int:
    try:
        n = int(ctx.limits.get("finder", "mojeek", "results", default=MAX_RESULTS) or MAX_RESULTS)
    except (TypeError, ValueError):
        n = MAX_RESULTS
    return max(1, min(MAX_RESULTS, n))


def ready(ctx, store: Store) -> bool:
    return allowed(ctx)[0] and not store.halt and ctx.budget.can_spend(PROVIDER, 1) and store.can(PROVIDER)


def search(ctx, store: Store, q: str, note: str = "search") -> list[dict] | None:
    """Web results for q, or None when Mojeek can't be used now (not the Business plan, no key, budget, cap, error).
    Nothing is sent unless allowed()."""
    ok, _ = allowed(ctx)
    if not ok or store.halt or not ctx.budget.can_spend(PROVIDER, 1) or not store.take(PROVIDER):
        return None
    try:
        r = ctx.fetcher.client.get(API, params={"api_key": ctx.settings.mojeek_key, "q": q, "fmt": "json",
                                                "t": results_per_query(ctx), "rb": "GB"},
                                   headers={"Accept": "application/json"}, timeout=30)
    except httpx.HTTPError as e:
        ctx.db.log_event("source_error", source=PROVIDER, data={"error": type(e).__name__})
        return []
    if r.status_code != 200:
        if r.status_code in (401, 402, 403, 429):
            store.dead.add(PROVIDER)
        ctx.db.log_event("source_error", source=PROVIDER, data={"status": r.status_code})
        return None if PROVIDER in store.dead else []
    ctx.budget.record(PROVIDER, 1, note=note)
    try:
        data = r.json()
    except ValueError:
        ctx.db.log_event("source_error", source=PROVIDER, data={"error": "not JSON"})
        return []
    resp = data.get("response") if isinstance(data.get("response"), dict) else data
    if str(resp.get("status") or "OK").upper() != "OK":
        ctx.db.log_event("source_error", source=PROVIDER, data={"status": str(resp.get("status"))[:40],
                                                                 "error": str(resp.get("error") or "")[:120]})
        return []
    return [x for x in resp.get("results") or [] if isinstance(x, dict)]


def sync_keywords(ctx) -> int:
    """Brave's keyword rows (its template set after LEAD3's tuning) -> 'mojeek' rows: new ones copied with Brave's
    weight; a template Brave has at weight 0 is switched off here too (never deleted); 'portals' never."""
    cur = ctx.db.execute(
        "INSERT OR IGNORE INTO keywords(query, segment, area, source, weight) "
        "SELECT query, segment, area, ?, weight FROM keywords WHERE source='brave' AND retired=0 AND weight>0 "
        "AND COALESCE(segment,'') != 'portals'", (PROVIDER,))
    ctx.db.execute("UPDATE keywords SET weight=0 WHERE source=? AND weight>0 AND query IN "
                   "(SELECT query FROM keywords WHERE source='brave' AND weight<=0)", (PROVIDER,))
    return cur.rowcount or 0


def discover(ctx, store: Store, max_new: int) -> list[int]:
    if not allowed(ctx)[0]:
        return []                                        # OFF: see allowed()
    sync_keywords(ctx)
    ids: list[int] = []
    for kw in keywords.pick(ctx, PROVIDER, store.caps[PROVIDER]):
        if len(ids) >= max_new:
            break
        if kw["segment"] == "portals":
            continue
        results = search(ctx, store, kw["query"])
        if results is None:
            break
        new = 0
        for res in results:
            url = res.get("url") or ""
            domain = norm_domain(url)
            if len(ids) >= max_new or not domain or site_blocked(domain):
                continue
            fid = store.add(name=title_name(res.get("title", ""), kw["query"], domain), website=homepage(url) or "",
                            source=PROVIDER, keyword=kw["query"], segment=kw["segment"],
                            firm_type=keywords.firm_type_of(kw["query"], kw["area"]), area=kw["area"],
                            name_placeholder=True)
            if fid:
                ids.append(fid)
                new += 1
        keywords.mark_run(ctx, kw["id"], new)
    return ids
