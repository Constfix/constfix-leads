"""Brave Search API: main web search (never scrape Google/Bing result pages).

$5 monthly credit (~1,000 queries) then $5 / 1,000: every request checks ctx.budget.can_spend('brave') first and
records one unit after a successful response.
"""
from __future__ import annotations

import re

import httpx

from ..db import norm_domain
from . import keywords
from .store import Store, homepage, main_label, name_tokens, site_blocked

API = "https://api.search.brave.com/res/v1/web/search"
GENERIC = {"property", "properties", "management", "managing", "estates", "estate", "lettings", "letting",
           "services", "residential", "london", "block", "agents", "agent", "homes", "solutions", "uk"}


PORTAL_NOTE = "portal_users"
AGENT_NOTE = "agent_lookup"     # gap.agent_websites: big block agents the free finder missed (LEAD3)


def agent_reserve(ctx, note: str) -> int:
    """LEAD3 16 Dec (R2 round 2): Brave units kept back today for the big block agents' website look-ups
    (gap.agent_websites, finder.gap_fill.agent_brave_per_day). Live: the whole daily free share (~58) goes by
    00:27 UTC (keyword search 50, Companies House fallback 8) and the gap step went live after that, so it never had
    one (0 look-ups ever, ~73 agents with 5+ blocks waiting). Only while the gap is on, agents wait and today's
    look-ups are not used up."""
    if note in (AGENT_NOTE, PORTAL_NOTE):
        return 0
    try:
        from . import gap
        if not gap.active(ctx):
            return 0
        left = int(gap.settings(ctx)["agent_brave_per_day"]) - \
            int(ctx.db.kv_get(f"gap_agent_brave:{ctx.now().date()}", "0") or 0)
        return max(0, left) if left > 0 and gap.agent_candidates(ctx, 1) else 0
    except Exception:                                            # noqa: BLE001 - never stops a search
        return 0


def held_back(ctx, note: str) -> int:
    """Brave units kept back today for the Fixflo portal search (ENH2 16 Dec). Live: the other finders use the whole
    daily free share within ~30 minutes of midnight (16 Dec: 58 units 00:00-00:27), so the portal search (2 queries a
    day, every 4 h) never got one. Same daily share and caps; its 2 queries just come first. Nothing is kept back once
    it has run today, or when it is switched off (tunables finder.portal_search_first)."""
    if note == PORTAL_NOTE:
        return 0
    return _portal_reserve(ctx) + agent_reserve(ctx, note)


def _portal_reserve(ctx) -> int:
    try:
        if not ctx.tunables.get("finder", "portal_search_first", default=True):
            return 0
        from .portal_users import SEARCH_PER_DAY
        day = ctx.now().date().isoformat()
        if ctx.db.kv_get("portal_search_day") == day:
            return 0
        done = int(ctx.db.scalar("SELECT COUNT(*) FROM spend WHERE provider='brave' AND note=? AND ts >= ?",
                                 (PORTAL_NOTE, day), 0) or 0)
        return max(0, SEARCH_PER_DAY - done)
    except Exception:                                            # noqa: BLE001 - never stops a search
        return 0


def ready(ctx, store: Store, note: str = "search") -> bool:
    """Brave can be asked now for this kind of search (the same holds as search())."""
    keep = held_back(ctx, note)
    return bool(ctx.settings.brave_key) and not store.halt and ctx.budget.can_spend("brave", 1 + keep) \
        and store.can("brave", keep=keep)


def search(ctx, store: Store, q: str, note: str = "search") -> list[dict] | None:
    """Web results for q, or None when Brave can't be used now (no key, budget, run cap, error)."""
    key = ctx.settings.brave_key
    if not key or store.halt or not ctx.budget.can_spend("brave", 1 + held_back(ctx, note)) \
            or not store.take("brave", keep=held_back(ctx, note)):
        return None
    try:
        r = ctx.fetcher.client.get(API, params={"q": q, "country": "GB", "count": 20},
                                   headers={"X-Subscription-Token": key, "Accept": "application/json"})
    except httpx.HTTPError as e:
        ctx.db.log_event("source_error", source="brave", data={"error": type(e).__name__})
        return []
    if r.status_code != 200:
        if r.status_code in (401, 402, 403, 429):
            store.dead.add("brave")
        ctx.db.log_event("source_error", source="brave", data={"status": r.status_code})
        return None if "brave" in store.dead else []
    ctx.budget.record("brave", 1, note=note)
    return (r.json().get("web") or {}).get("results") or []


def title_name(title: str, query: str, domain: str) -> str:
    """Placeholder firm name from a result title: the part with fewest query words."""
    parts = [p.strip() for p in re.split(r"\s+[|\-–—:]\s+", title or "") if p.strip()]
    qt = set(name_tokens(query))
    if not parts:
        return main_label(domain)
    return min(parts, key=lambda p: (len(set(name_tokens(p)) & qt), len(p)))[:120]


def portal_hits(ctx, results: list[dict], query: str) -> int:
    """'portals' keywords: list supplier/contractor registration pages for Ray (never sign up)."""
    n = 0
    for res in results[:8]:
        title, url = res.get("title") or "", res.get("url") or ""
        if not re.search(r"(?i)supplier|contractor|procurement|tender", title + " " + (res.get("description") or "")):
            continue
        if ctx.db.one("SELECT 1 FROM ray_queue WHERE kind='portal' AND (url=? OR title=?)", (url, title)):
            continue
        ctx.db.queue_for_ray("portal", title[:200], f"Found by web search '{query}'. Supplier/approved-contractor "
                             "page for Ray to review; the bot never signs up or accepts terms.", url)
        n += 1
    return n


def discover(ctx, store: Store, max_new: int) -> list[int]:
    ids: list[int] = []
    for kw in keywords.pick(ctx, "brave", store.caps["brave"]):
        if len(ids) >= max_new:
            break
        results = search(ctx, store, kw["query"])
        if results is None:
            break
        if kw["segment"] == "portals":
            portal_hits(ctx, results, kw["query"])
            keywords.mark_run(ctx, kw["id"], 0)
            continue
        new = 0
        for res in results:
            url = res.get("url") or ""
            domain = norm_domain(url)
            if len(ids) >= max_new or site_blocked(domain):
                continue
            fid = store.add(name=title_name(res.get("title", ""), kw["query"], domain), website=homepage(url) or "",
                            source="brave", keyword=kw["query"], segment=kw["segment"],
                            firm_type=keywords.firm_type_of(kw["query"], kw["area"]), area=kw["area"],
                            name_placeholder=True)
            if fid:
                ids.append(fid)
                new += 1
        keywords.mark_run(ctx, kw["id"], new)
    return ids


def find_website(ctx, store: Store, name: str, town: str | None, note: str = "website_lookup") -> str | None:
    """Website of a named firm (e.g. from Companies House): search '<name> <town>' and accept a result only if
    its domain or title clearly carries the firm's distinctive name words."""
    clean = re.sub(r"(?i)\b(limited|ltd|llp|plc)\b\.?", "", name).strip(" ,.")
    distinct = [t for t in name_tokens(clean) if t not in GENERIC and len(t) >= 3]
    if not distinct:
        return None
    results = search(ctx, store, f"{clean.title()} {town or ''}".strip(), note=note)
    for res in results or []:
        url = res.get("url") or ""
        domain = norm_domain(url)
        if site_blocked(domain):
            continue
        label = main_label(domain).replace("-", "")
        # The firm's own site must carry its distinctive name in the domain itself. (A title match alone lets in
        # company-data sites like tracxn/northdata/dnb that show the name in their page title.)
        if distinct[0] in label or (len(distinct) > 1 and all(t[:5] in label for t in distinct[:2])):
            return homepage(url)
    return None
