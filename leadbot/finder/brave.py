"""Brave Search API: main web search (never scrape Google/Bing result pages).

$5 monthly credit (~1,000 queries) then $5 / 1,000: every request checks ctx.budget.can_spend('brave') first and
records one unit after a successful response.

LEAD3 16 Dec (lead decision on Brave's API terms s.3(b)(i): no storing / caching / database of Search Results): a
result is only a TRANSIENT POINTER. The bot visits the firm's own site and keeps only what that site and Companies
House show: the firm's own domain (homepage), its name from its own home page (og:site_name / its own title; else
the domain as a placeholder the checker replaces with the Companies House or og:site_name name). Never a result's
title, snippet or URL beyond the firm's own domain. The 'portals' templates (they stored result titles and URLs as
tasks in Ray's queue) no longer run.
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
    """A name from a page title: the part with fewest query words (LEAD3: only ever the firm's OWN page title)."""
    parts = [p.strip() for p in re.split(r"\s+[|\-–—:·•]\s+", title or "") if p.strip()]
    qt = set(name_tokens(query))
    if not parts:
        return main_label(domain)
    return min(parts, key=lambda p: (len(set(name_tokens(p)) & qt), len(p)))[:120]


def name_from_page(html: str | None, query: str, domain: str) -> str | None:
    """The firm's name as its own home page gives it: og:site_name, else the name part of its <title>; None if
    neither looks like a name (the checker's junk-name rules)."""
    from bs4 import BeautifulSoup

    from ..checker.names import junk_name
    if not html:
        return None
    soup = BeautifulSoup(html, "lxml")
    og = soup.find("meta", property="og:site_name") or soup.find("meta", attrs={"name": "application-name"})
    cands = [" ".join(str((og.get("content") if og else "") or "").split())]
    if soup.title:
        cands.append(title_name(" ".join(soup.title.get_text(" ").split()), query, domain))
    return next((c[:120] for c in cands if c and not junk_name(c)), None)


def own_name(ctx, site: str, query: str, domain: str) -> str:
    """The firm's name from its OWN home page (polite fetcher: robots, per-host delay, cache - the checker reads the
    same page), else its domain as a placeholder. Never the search result's title."""
    try:
        page = ctx.fetcher.get(site)
        html = page.text if page.ok else None
    except Exception:                                            # noqa: BLE001 - a placeholder is fine
        html = None
    return name_from_page(html, query, domain) or domain


def discover(ctx, store: Store, max_new: int) -> list[int]:
    ids: list[int] = []
    for kw in keywords.pick(ctx, "brave", store.caps["brave"], exclude=("portals",)):   # LEAD3: never 'portals'
        if len(ids) >= max_new:
            break
        results = search(ctx, store, kw["query"])
        if results is None:
            break
        new = 0
        for res in results:                       # a transient pointer: only the firm's own homepage is kept
            site = homepage(res.get("url") or "") or ""
            domain = norm_domain(site)
            if len(ids) >= max_new or site_blocked(domain) or not store.domain_new(domain):
                continue
            fid = store.add(name=own_name(ctx, site, kw["query"], domain), website=site,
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


# ---------------------------------------------------------------- existing firms named from result titles (LEAD3)
RENAME_KEY = "brave_names_v1"


def _cached_home(cache_dir, website: str | None) -> str | None:
    import hashlib
    import json
    from pathlib import Path
    if not cache_dir or not website:
        return None
    for u in dict.fromkeys([website, website.rstrip("/"), website.rstrip("/") + "/"]):
        cp = Path(cache_dir) / (hashlib.sha256(u.encode()).hexdigest() + ".json")
        try:
            if cp.exists():
                return json.loads(cp.read_text()).get("text") or None
        except Exception:                                        # noqa: BLE001
            continue
    return None


def _ch_name_checked(db, firm_id: int) -> str | None:
    """The Companies House name the checker confirmed (its last 'verified' event; live, firms.corporate_evidence is
    empty for web-search firms - the checker keeps its evidence in that event)."""
    import json
    raw = db.scalar("SELECT data FROM events WHERE type='verified' AND firm_id=? ORDER BY id DESC LIMIT 1",
                    (firm_id,), default=None)
    try:
        ce = (json.loads(raw) or {}).get("corporate_evidence") if raw else None
    except (TypeError, ValueError, AttributeError):
        return None
    n = ce.get("companies_house") if isinstance(ce, dict) else None
    return n.strip() if isinstance(n, str) and n.strip() else None


def name_now(db, firm, cache_dir) -> tuple[str, str]:
    """(name, where from) for a firm found by web search, from what Companies House and its own site show."""
    from ..checker.names import _ch_name_of, tidy_ch_name
    ch = _ch_name_of(firm["corporate_evidence"]) or _ch_name_checked(db, firm["id"])
    if ch:
        return tidy_ch_name(ch)[:120], "companies_house"
    dom = firm["domain"] or norm_domain(firm["website"]) or ""
    own = name_from_page(_cached_home(cache_dir, firm["website"]), firm["keyword"] or "", dom)
    if own:
        return own, "own site"
    return dom, "domain (placeholder)"


PLACEHOLDER_OK = ("found", "rejected")     # never sent from: the domain placeholder is safe (the checker renames it)


def action_of(firm, new: str, how: str) -> str:
    """What the one-off sweep does with a firm found by web search:
    'rename' (a Companies House / own-site name), 'placeholder' (domain; found / rejected firms), 'recheck' (domain
    and back to the checker: a verified firm is never sent under a domain or a result title), 'keep' (already
    contacted, or being checked: its name was checked and used; no registered or own-site name to swap in) or
    'same'."""
    if new == firm["name"]:
        return "same"
    if how != "domain (placeholder)":
        return "keep" if firm["status"] == "checking" else "rename"
    if firm["status"] in PLACEHOLDER_OK:
        return "placeholder"
    return "recheck" if firm["status"] == "verified" else "keep"


def rename_plan(db, cache_dir) -> list[tuple]:
    out = []
    for f in db.all("SELECT * FROM firms WHERE source='brave' ORDER BY id"):
        new, how = name_now(db, f, cache_dir)
        out.append((f, new, how, action_of(f, new, how)))
    return out


def rename_sweep(ctx, apply: bool = True) -> dict | None:
    """Once: every firm found by web search gets its name from Companies House or its own site (crawl cache, no web
    request), never a search result's title (Brave's terms; BACKLOG bug 'Property Agent in London · Greater London
    Properties'). Only the name (and, for verified firms left with their domain, the status) changes; events keep
    the new name only, never the old title."""
    if ctx.db.kv_get(RENAME_KEY):
        return None
    res = {"looked": 0, "rename": 0, "placeholder": 0, "recheck": 0, "keep": 0, "by": {}}
    for f, new, how, act in rename_plan(ctx.db, getattr(ctx.settings, "cache_dir", None)):
        res["looked"] += 1
        if act == "same":
            continue
        res[act] += 1
        if act == "keep" or not apply:
            continue
        res["by"][how] = res["by"].get(how, 0) + 1
        if act == "recheck":
            ctx.db.execute("UPDATE firms SET name=?, status='found', updated_at=datetime('now') "
                           "WHERE id=? AND status='verified'", (new, f["id"]))
        else:
            ctx.db.execute("UPDATE firms SET name=?, updated_at=datetime('now') WHERE id=?", (new, f["id"]))
        ctx.db.log_event("renamed", f["id"], "brave", {"to": new, "source": how, "recheck": act == "recheck",
                                                       "why": "a web-search result title is never kept (LEAD3)"})
    if apply:
        ctx.db.kv_set(RENAME_KEY, ctx.now().isoformat())
        ctx.db.log_event("brave_names_from_site", source="brave", data=res)
    return res


def report_lines(db, cache_dir) -> list[str]:
    """Read-only: what the finder keeps from Brave, and the firms the rename sweep changes (new names only)."""
    plan = rename_plan(db, cache_dir)
    ch = [x for x in plan if x[3] != "same"]
    by: dict = {}
    for _f, _n, how, act in ch:
        by[f"{act} ({how})"] = by.get(f"{act} ({how})", 0) + 1
    done = db.kv_get(RENAME_KEY)
    out = ["Brave results are transient pointers (LEAD3): kept per firm = its own homepage; its name from Companies "
           "House / its own home page / its domain; never a result's title, snippet or other URL.",
           f"Firms found by web search: {len(plan)}; one-off name sweep: {'ran ' + done[:16] if done else 'not run yet'}"
           f"; names not from Companies House / own site / domain now: {len(ch)} "
           f"({', '.join(f'{k} {v}' for k, v in sorted(by.items())) or 'none'})."]
    try:
        n = db.scalar("SELECT COUNT(*) FROM portal_subs WHERE found_by='search' AND title IS NOT NULL", default=0)
        out.append(f"Fixflo portals found by search with a result title stored before this rule: {n} (no longer "
                   f"used; kept - never deleted - for the lead to decide)")
        q = db.scalar("SELECT COUNT(*) FROM ray_queue WHERE kind='portal' AND detail LIKE 'Found by web search%'",
                      default=0)
        out.append(f"Ray-queue 'portal' items made from search results before this rule: {q} (no new ones)")
    except Exception:                                            # noqa: BLE001
        pass
    for f, new, how, act in ch[:30]:
        out.append(f"  #{f['id']} {f['status']:10} {f['domain'] or '':34} -> {new[:44]} ({act}: {how})")
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys as _sys
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.brave",
                                 description="Read-only: what is kept from Brave results; the name sweep.")
    ap.add_argument("--report", action="store_true")
    a = ap.parse_args(argv)
    if not a.report:
        ap.error("give --report (this command never changes anything)")
    from ..audit import RODB
    from ..config import load_settings
    st = load_settings()
    for line in report_lines(RODB(st.db_path), st.cache_dir):
        print(line)
    _sys.stdout.flush()
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
