"""Companies House public API (free): active firms by SIC code and registered-office location.

Auth: HTTP basic, API key as username, empty password. Companies House gives no websites, so each firm is handed
to brave.find_website ("<name> <town>") and only inserted when its website is found.
SIC 98000 residents' management companies: the registered office is often "c/o <managing agent>"; we extract
the agent's name, look it up on Companies House (company number, status) and then find its website.
Each (sic, location) pair is a row in the keyword bank (source 'companies_house') with a paging cursor in kv.
"""
from __future__ import annotations

import re

import httpx

from . import brave, keywords
from .store import Store, name_tokens

API = "https://api.company-information.service.gov.uk"
RMC = "98000"
# segment -> {SIC: firm_type}. Codes marked "uncertain" are broad classes; their yield must be checked live.
SIC = {
    "core": {"68320": "property management (SIC 68320)", "68310": "estate / letting agent (SIC 68310)",
             "81100": "facilities management (SIC 81100)"},
    # finders: SIC 71200 / 74902 / 74909 gave electricians, digital agencies etc. in the 15 Dec live test, so finders
    # now come from Brave keyword searches (fire risk assessor, EICR testing ...) instead of Companies House.
    "finders": {},
    "event_driven": {"66210": "loss adjuster (SIC 66210)"},           # risk and damage evaluation
}
OUTER_LONDON = ["London", "Croydon", "Bromley", "Harrow", "Enfield", "Barnet", "Ilford", "Romford", "Sutton",
                "Kingston upon Thames", "Richmond", "Twickenham", "Hounslow", "Uxbridge", "Wembley", "Bexleyheath"]
SKIP_NAME = re.compile(r"^\d|\b(holdings?|investments?|nominees?|freeholds?|rtm|residents?|right to manage|flats|"
                       r"mansions|developments?|properties|no\.? ?\d+)\b", re.I)
CARE_OF = re.compile(r"(?i)(?:^|\b)(?:c/o|c\\o|care of)[\s:.\-]*(.+)")
NOT_AGENT = re.compile(r"(?i)accountan|solicitor|secretar|audit|\btax\b|formation|registered office|chartered")


def _seed(ctx) -> None:
    sig = repr((SIC, OUTER_LONDON, ctx.tunables.get("areas", "towns", default=[])))
    if ctx.db.kv_get("ch_keywords_sig") == sig:
        return
    segs = ctx.tunables.get("segments", default={}) or {}
    locs = OUTER_LONDON + (ctx.tunables.get("areas", "towns", default=[]) or [])
    for seg, codes in [*SIC.items(), ("core", {RMC: ""})]:
        w = float((segs.get(seg) or {}).get("weight", 0.5))
        for code in codes:
            for loc in locs:
                keywords.ensure(ctx, f"sic:{code} {loc}", "companies_house", seg, loc, w)
    ctx.db.kv_set("ch_keywords_sig", sig)


def _get(ctx, store: Store, path: str, params: dict) -> dict | None:
    """GET an API path. {} = no results (404); None = stop using Companies House this run."""
    if store.halt or not store.take("ch_requests"):
        return None
    try:
        r = ctx.fetcher.client.get(API + path, params=params, auth=(ctx.settings.companies_house_key, ""))
    except httpx.HTTPError as e:
        ctx.db.log_event("source_error", source="companies_house", data={"error": type(e).__name__})
        return None
    if r.status_code == 404:
        return {}
    if r.status_code != 200:
        store.dead.add("ch_requests")
        ctx.db.log_event("source_error", source="companies_house", data={"status": r.status_code})
        return None
    return r.json()


def allowed_code(query: str) -> bool:
    """Keyword rows look like 'sic:68320 Croydon'. Only codes still in SIC (or the RMC code) are run."""
    m = re.match(r"sic:(\d+)", query or "")
    if not m:
        return True
    codes = {c for seg in SIC.values() for c in seg} | {RMC}
    return m.group(1) in codes


def care_of(addr: dict) -> str | None:
    """'C/O Acme Block Management Ltd, 12 High St' -> 'Acme Block Management Ltd'."""
    for field in ("care_of", "premises", "address_line_1", "address_line_2"):
        v = (addr.get(field) or "").strip()
        m = CARE_OF.search(v) if field != "care_of" else re.match(r"(.+)", v)
        if not m:
            continue
        name = re.split(r",|\s+\d", m.group(1).strip())[0].strip(" .-")
        if len(name) >= 3 and not NOT_AGENT.search(name):
            return name
    return None


def _lookup(ctx, store: Store, name: str) -> dict | None:
    """Find the named company on Companies House (exact-ish token match)."""
    data = _get(ctx, store, "/search/companies", {"q": name, "items_per_page": 5})
    want = set(name_tokens(name))
    for it in (data or {}).get("items") or []:
        if want and want <= set(name_tokens(it.get("title", ""))):
            return it
    return None


def _brave_ready(ctx, store: Store) -> bool:
    return bool(ctx.settings.brave_key) and store.can("brave") and ctx.budget.can_spend("brave")


def _website(ctx, store: Store, name: str, town: str | None, no: str | None, postcode: str | None) -> str | None:
    """Free domain guess first; Brave only while its free credit lasts."""
    from .guess import guess_website
    site = guess_website(ctx, name, no, postcode)
    if site or not _brave_ready(ctx, store):
        return site
    return brave.find_website(ctx, store, name, town)


def discover(ctx, store: Store, max_new: int) -> list[int]:
    if not ctx.settings.companies_house_key:
        return []
    _seed(ctx)
    ids: list[int] = []
    for kw in keywords.pick(ctx, "companies_house", 12):
        if len(ids) >= max_new or store.halt:
            break
        code, loc = kw["query"][4:].split(" ", 1)
        cursor_key = f"ch_cursor:{kw['id']}"
        start = int(ctx.db.kv_get(cursor_key, "0") or 0)
        params = {"sic_codes": code, "location": loc, "company_status": "active", "size": 100,
                  "start_index": start}
        if code != RMC:
            params["company_type"] = "ltd,llp,plc"
        data = _get(ctx, store, "/advanced-search/companies", params)
        if data is None:
            break
        items = data.get("items") or []
        used, new = 0, 0
        for it in items:
            if len(ids) >= max_new or store.halt:
                break
            used += 1
            fid = (_from_rmc if code == RMC else _from_company)(ctx, store, it, kw, code)
            if fid:
                ids.append(fid)
                new += 1
        done = used >= len(items) and len(items) < 100
        ctx.db.kv_set(cursor_key, "0" if done else str(start + used))
        keywords.mark_run(ctx, kw["id"], new)
    return ids


def _from_company(ctx, store: Store, it: dict, kw, code: str) -> int | None:
    name, no = it.get("company_name") or "", it.get("company_number")
    if it.get("company_status", "active") != "active" or SKIP_NAME.search(name) or store.name_blocked(name):
        return None
    if no and ctx.db.one("SELECT 1 FROM firms WHERE company_no=?", (no,)):
        return None
    addr = it.get("registered_office_address") or {}
    town = addr.get("locality") or kw["area"]
    site = _website(ctx, store, name, town, no, addr.get("postal_code"))
    if not site:
        return None
    return store.add(name=name, website=site, source="companies_house", keyword=kw["query"],
                     segment=kw["segment"], firm_type=SIC.get(kw["segment"], {}).get(code), area=town,
                     postcode=addr.get("postal_code"), company_no=no)


def _from_rmc(ctx, store: Store, it: dict, kw, code: str) -> int | None:
    addr = it.get("registered_office_address") or {}
    agent = care_of(addr)
    norm = " ".join(name_tokens(agent or ""))
    if not norm or ctx.db.kv_get(f"ch_agent:{norm}") or store.name_blocked(agent):
        return None
    ctx.db.kv_set(f"ch_agent:{norm}", "1")       # each agent looked up once, however many RMCs name it
    co = _lookup(ctx, store, agent) or {}
    if co and co.get("company_status") != "active":
        return None
    name, no = co.get("title") or agent, co.get("company_number")
    if store.name_blocked(name) or (no and ctx.db.one("SELECT 1 FROM firms WHERE company_no=?", (no,))):
        return None
    town = (co.get("address") or {}).get("locality") or addr.get("locality") or kw["area"]
    site = _website(ctx, store, name, town, no, (co.get("address") or {}).get("postal_code"))
    if not site:
        return None
    return store.add(name=name, website=site, source="companies_house", keyword=kw["query"], segment="core",
                     firm_type="managing agent (c/o on an RMC's registered office)", area=town,
                     postcode=(co.get("address") or {}).get("postal_code"), company_no=no)
