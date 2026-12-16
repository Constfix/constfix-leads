"""Companies House public API (free): active firms by SIC code and registered-office location.

Auth: HTTP basic, API key as username, empty password. Companies House gives no websites, so each firm goes
to the free website finder (guess.py); Brave is only a small daily fallback for the best-looking names.
Cheap name checks (guess.relevance) run BEFORE any DNS/web work, so landlord SPVs, residents' companies and
other trades cost nothing.
SIC 98000 residents' management companies: the registered office is often "c/o <managing agent>"; we extract
the agent's name, look it up on Companies House (company number, status) and then find its website.

Each slice is a row in the keyword bank (source 'companies_house'):
  'sic:68320 Croydon'          code + registered-office location
  'sic:68320 London ~2019'     London is huge, so it is split by year of incorporation ('~pre1990' = before 1990)
A slice keeps a paging cursor (kv ch_cursor:<id>) and is worked through over as many runs as it takes; only
when it is finished does it go into the 14-day cooldown. Companies already looked at are remembered
(kv ch_seen:<company number>) so a slice that comes round again never repeats the work.
"""
from __future__ import annotations

import re
import time
from datetime import date, timedelta, timezone

import httpx

from . import brave, guess, keywords
from .store import Store, name_tokens

API = "https://api.company-information.service.gov.uk"
RMC = "98000"
PAGE = 500                  # BUG1 16 Dec: was 100 x 5 pages - the same 500 companies per slice per run in ONE request
CHUNK = 16                  # (FIND1: discover batches by lookups now, _process_from; new_companies / new_blocks read 500 a page live)
PAGES_PER_SLICE_RUN = 1     # then give other slices a turn
SEEN_DAYS = 120             # a company with no website found is not looked at again for this long
# BUG1 16 Dec (live: no Companies House firms all day): the advanced search pages through at most 10,000 results
# of one query - start_index 9,900 + size 100 works, start_index 10,000 answers HTTP 500. 'sic:74909 London' sat
# at cursor 10,000 and, picked first every run, stopped the whole Companies House run every 2 minutes from ~01:00 UTC.
MAX_RESULTS = 10_000
PICK = 12                   # slices tried per run (resting ones don't count)
FAIL_REST_HOURS = (2, 6, 24)    # a query Companies House keeps erroring on rests this long after failure 1 / 2 / 3...
FAIL_GIVE_UP = 3            # ...and after this many it counts as finished (14-day cooldown): it never blocks the rest
STOP_AFTER_FAILS = 2        # this many different queries erroring in one run = Companies House itself is down: stop

# segment -> {SIC: firm_type}. docs/LEAD_STRATEGY.md section 4 (agent 6). Codes with a name rule
# (guess.REQUIRE_NAME) only pass when the company name says what we look for.
SIC = {
    "core": {"68320": "property / block management (SIC 68320)",
             "68310": "letting agent with management (SIC 68310)",          # name must have a letting/management word
             "68201": "housing association (SIC 68201)"},
    # finders: SIC 71200 / 74902 / 74909 gave electricians, digital agencies etc. in the 15 Dec live test without
    # name rules; with guess.FINDER_WORDS / FINDER_EXCLUDE only fire / safety / survey / asbestos / damp / leak /
    # drain-survey consultancies pass (docs/DIRECTORY_CONFIGS.md B2).
    "finders": {"74909": "fire / H&S / surveying consultancy (SIC 74909)", "70229": "H&S consultancy (SIC 70229)",
                "71122": "fire / building engineering consultancy (SIC 71122)",
                "71129": "surveying / engineering consultancy (SIC 71129)", "71200": "testing / inspection (SIC 71200)",
                "74901": "environmental / asbestos consultancy (SIC 74901)",
                "74902": "building / quantity surveyor (SIC 74902)"},
    # 81100 (facilities support) dropped 15 Dec: live sample was cleaners, plumbers, security = competitors.
    "operators": {"55900": "accommodation operator (SIC 55900)", "68209": "letting operator (SIC 68209)"},
    "event_driven": {"66210": "loss adjuster / assessor (SIC 66210)", "66290": "claims management (SIC 66290)",
                     "66220": "insurance broker (SIC 66220)"},
}
# LEAD3 16 Dec (research R1 card A2): repairs / FM contractors that SUBCONTRACT - the lane is OFF (Ray's wording not
# approved; checker/subcontract.py). These codes are NOT in SIC above: the bulk file loads them only while limits
# contact_rules.subcontract_lane is on (ch_bulk.wanted_codes(subcontract=True)), never as API slices, with their own
# name rule (guess.SUB_CODES) and a size filter on the bulk file's accounts category (ch_bulk.SUB_ACCOUNTS_KEPT).
SUBCONTRACT_SIC = {"81100": "facilities management contractor (SIC 81100)",
                   "43999": "specialist building contractor (SIC 43999)",
                   "43390": "building completion contractor (SIC 43390)",
                   "43290": "building installation contractor (SIC 43290)"}
COMPANY_TYPES = {"68201": None, RMC: None}          # default 'ltd,llp,plc'; housing / RMCs: any type
SLICED_BY_YEAR = ("68320", "68310", RMC)           # London slices for the big codes
FIRST_YEAR = 1990

# Registered-office localities: outer-London post towns and commuter towns within about an hour.
OUTER_LONDON = ["London", "Croydon", "Bromley", "Harrow", "Enfield", "Barnet", "Ilford", "Romford", "Sutton",
                "Kingston upon Thames", "Richmond", "Twickenham", "Hounslow", "Uxbridge", "Wembley", "Bexleyheath"]
POST_TOWNS = ["Orpington", "Beckenham", "West Wickham", "Chislehurst", "Sidcup", "Welling", "Erith", "Hornchurch",
              "Upminster", "Dagenham", "Barking", "Woodford Green", "Chingford", "Edgware", "Stanmore", "Pinner",
              "Ruislip", "Northwood", "Hayes", "Southall", "Greenford", "Northolt", "Isleworth", "Feltham",
              "Teddington", "Surbiton", "New Malden", "Morden", "Mitcham", "Wallington", "Carshalton", "Purley",
              "Coulsdon", "South Croydon", "Thornton Heath", "Mill Hill", "Potters Bar", "Borehamwood",
              "Waltham Cross", "Cheshunt", "Loughton", "Epping", "Chigwell", "Grays", "Gravesend", "Rochester",
              "Chatham", "Gillingham", "Tonbridge", "Reigate", "Redhill", "Epsom", "Leatherhead", "Dorking",
              "Staines", "Egham", "Weybridge", "Walton-on-Thames", "Esher", "Windsor", "Maidenhead",
              "Beaconsfield", "Amersham", "Rickmansworth", "Welwyn Garden City", "Hatfield", "Harpenden",
              "Hitchin", "Bishop's Stortford", "Billericay", "Rayleigh", "Hoddesdon", "Ware", "Dartford",
              "Swanley", "Caterham", "Banstead", "Camberley"]
CARE_OF = re.compile(r"(?i)(?:^|\b)(?:c/o|c\\o|care of)[\s:.\-]*(.+)")
NOT_AGENT = re.compile(r"(?i)accountan|solicitor|secretar|audit|\btax\b|formation|registered office|chartered")
QUERY = re.compile(r"^sic:(\d+) (.+?)(?: ~(\d{4}|pre\d{4}))?$")


def locations(ctx) -> list[str]:
    towns = ctx.tunables.get("areas", "towns", default=[]) or []
    return list(dict.fromkeys(OUTER_LONDON + POST_TOWNS + towns))


def slice_age_factor(q: str, today: date) -> float:
    """BLOCKB: a London year slice of a company code ('sic:68320 London ~2025') is picked by the age of the companies
    it lists (ch_bulk.age_factor: 1.2 / 1.0 / 0.85); '~pre1990' is old; a town slice (all ages) and a residents'
    company slice (98000: the lead is its agent, not the block) stay 1.0. Order only: every slice still runs."""
    p = parse_query(q)
    if not p or not p[2] or p[0] == RMC:
        return 1.0
    from .ch_bulk import age_factor_year
    year = p[2]
    return age_factor_year(int(year[3:]) - 1 if year.startswith("pre") else int(year), today)


def parse_query(q: str) -> tuple[str, str, str | None] | None:
    m = QUERY.match(q or "")
    return (m.group(1), m.group(2), m.group(3)) if m else None


def _years(today: date) -> list[str]:
    return [f"pre{FIRST_YEAR}"] + [str(y) for y in range(FIRST_YEAR, today.year + 1)]


def _seed(ctx) -> None:
    years = _years(ctx.now().date())
    sig = repr((SIC, locations(ctx), SLICED_BY_YEAR, years[-1]))
    if ctx.db.kv_get("ch_keywords_sig") == sig:
        return
    segs = ctx.tunables.get("segments", default={}) or {}
    for seg, codes in [*SIC.items(), ("core", {RMC: ""})]:
        w = float((segs.get(seg) or {}).get("weight", 0.5))
        for code in codes:
            for loc in locations(ctx):
                if loc == "London" and code in SLICED_BY_YEAR:
                    for y in years:
                        keywords.ensure(ctx, f"sic:{code} London ~{y}", "companies_house", seg, "London", w)
                    # the unsliced London row only ever saw the first pages: the year slices replace it
                    ctx.db.execute("UPDATE keywords SET weight=0 WHERE source='companies_house' AND query=?",
                                   (f"sic:{code} London",))
                else:
                    keywords.ensure(ctx, f"sic:{code} {loc}", "companies_house", seg, loc, w)
    ctx.db.kv_set("ch_keywords_sig", sig)


def _answer(r) -> str:
    """The start of Companies House's answer, for the error log (their error text; never our key - it is only in
    the Authorization header, which is not logged)."""
    try:
        return " ".join((r.text or "").split())[:300]
    except Exception:                 # noqa: BLE001
        return ""


def _get(ctx, store: Store, path: str, params: dict) -> dict | None:
    """GET an API path. {} = no results (404); {'_bad': status} = this query is wrong or past the end;
    {'_err': status} = Companies House failed on this query (5xx): try the next one;
    None = stop using Companies House this run (limits, auth, network)."""
    if store.halt or not store.take("ch_requests"):
        return None
    try:
        r = ctx.fetcher.client.get(API + path, params=params, auth=(ctx.settings.companies_house_key, ""),
                                   timeout=httpx.Timeout(20.0))
    except httpx.HTTPError as e:
        ctx.db.log_event("source_error", source="companies_house", data={"error": type(e).__name__, "path": path,
                                                                         "params": params})
        return None
    if r.status_code == 404:
        return {}
    where = {"status": r.status_code, "path": path, "params": params, "answer": _answer(r)}
    if r.status_code in (400, 416, 422):
        ctx.db.log_event("source_error", source="companies_house", data=where)
        return {"_bad": r.status_code}
    if r.status_code >= 500:
        ctx.db.log_event("source_error", source="companies_house", data=where)
        return {"_err": r.status_code}
    if r.status_code != 200:           # 401 / 403 / 429: the key or the rate limit - nothing else will work either
        store.dead.add("ch_requests")
        ctx.db.log_event("source_error", source="companies_house", data=where)
        return None
    return r.json()


def _resting(ctx, kw_id: int) -> bool:
    """A query Companies House failed on recently waits out its rest (FAIL_REST_HOURS)."""
    import json
    try:
        d = json.loads(ctx.db.kv_get(f"ch_fail:{kw_id}", "") or "{}")
    except ValueError:
        return False
    return bool(d.get("until")) and d["until"] > ctx.now().astimezone(timezone.utc).isoformat()


def _failed(ctx, kw_id: int, status: int) -> int:
    """Note one more failure of this query; -> how many in a row now."""
    import json
    try:
        n = int(json.loads(ctx.db.kv_get(f"ch_fail:{kw_id}", "") or "{}").get("n", 0)) + 1
    except (ValueError, TypeError):
        n = 1
    hours = FAIL_REST_HOURS[min(n, len(FAIL_REST_HOURS)) - 1]
    until = (ctx.now().astimezone(timezone.utc) + timedelta(hours=hours)).isoformat()
    ctx.db.kv_set(f"ch_fail:{kw_id}", json.dumps({"n": n, "until": until, "status": status}))
    return n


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


def _brave_fallback_ok(ctx, store: Store, score: int) -> bool:
    """Brave's free share is small (~30/day) and the keyword searches need it too: only the best-looking names,
    at most finder.brave_fallback_per_day a day."""
    if score < 3 or not _brave_ready(ctx, store):
        return False
    cap = int(ctx.tunables.get("finder", "brave_fallback_per_day", default=8) or 0)
    key = f"ch_brave_fallback:{ctx.now().date()}"
    used = int(ctx.db.kv_get(key, "0") or 0)
    if used >= cap:
        return False
    ctx.db.kv_set(key, str(used + 1))
    return True


def _website(ctx, store: Store, name: str, town: str | None, no: str | None, postcode: str | None) -> str | None:
    """One name: free guess first, then (rarely) Brave."""
    site = guess.guess_website(ctx, name, no, postcode)
    if site or not _brave_fallback_ok(ctx, store, guess.relevance(name)[0]):
        return site
    return brave.find_website(ctx, store, name, town)


def _seen(ctx, company_no: str | None) -> bool:
    if not company_no:
        return False
    d = ctx.db.kv_get(f"ch_seen:{company_no}")
    return bool(d) and d >= (ctx.now().date() - timedelta(days=SEEN_DAYS)).isoformat()


def _mark_seen(ctx, company_no: str | None) -> None:
    if company_no:
        ctx.db.kv_set(f"ch_seen:{company_no}", ctx.now().date().isoformat())


def _bump(stats: dict, key: str, n: int = 1) -> None:
    stats[key] = stats.get(key, 0) + n


# ---------------------------------------------------------------- discovery
def discover(ctx, store: Store, max_new: int) -> list[int]:
    if not ctx.settings.companies_house_key:
        return []
    _seed(ctx)
    ids: list[int] = []
    stats: dict = {}
    t0 = time.monotonic()
    run = _Rolling(ctx, store, stats, ids, max_new)
    try:
        _discover_slices(ctx, store, max_new, ids, stats, run)
    finally:
        run.finish()
    stats["seconds"] = round(time.monotonic() - t0, 1)
    stats["new"] = len(ids)
    _day_stats(ctx, stats)
    ctx.db.log_event("ch_run", source="companies_house", data=stats)
    return ids


def _discover_slices(ctx, store: Store, max_new: int, ids: list, stats: dict, run: _Rolling) -> None:
    tried = fails = 0
    for kw in keywords.pick(ctx, "companies_house", PICK * 2):
        if len(ids) >= max_new or store.halt or tried >= PICK:
            break
        p = parse_query(kw["query"])
        if not p:
            continue
        if _resting(ctx, kw["id"]):
            _bump(stats, "resting")
            continue
        tried += 1
        code, loc, year = p
        cursor_key = f"ch_cursor:{kw['id']}"
        start = int(ctx.db.kv_get(cursor_key, "0") or 0)
        new, done, stop, err, answered = 0, False, False, 0, False
        for _ in range(PAGES_PER_SLICE_RUN):
            if len(ids) >= max_new or store.halt:
                break
            if start >= MAX_RESULTS:    # as far as Companies House pages one query: this slice is finished
                _bump(stats, "capped")
                ctx.db.log_event("ch_slice_capped", source="companies_house", data={"query": kw["query"],
                                                                                    "start_index": start})
                done = True
                break
            params = {"sic_codes": code, "location": loc, "company_status": "active",
                      "size": min(PAGE, MAX_RESULTS - start), "start_index": start}
            ctype = COMPANY_TYPES.get(code, "ltd,llp,plc")
            if ctype:
                params["company_type"] = ctype
            if year:
                if year.startswith("pre"):
                    params["incorporated_to"] = f"{int(year[3:]) - 1}-12-31"
                else:
                    params["incorporated_from"], params["incorporated_to"] = f"{year}-01-01", f"{year}-12-31"
            data = _get(ctx, store, "/advanced-search/companies", params)
            if data is None:
                stop = True
                break
            if data.get("_err"):        # Companies House failed on THIS query: rest it, go on with the next one
                err = data["_err"]
                break
            answered = True
            if data.get("_bad"):
                if start == 0:      # the query itself is wrong: retire it, keep the others going
                    ctx.db.execute("UPDATE keywords SET retired=1 WHERE id=?", (kw["id"],))
                done = True         # past the end of what the API will page through
                break
            items = data.get("items") or []
            pos = 0
            while pos < len(items) and len(ids) < max_new and not store.halt:
                got, pos = _process_from(ctx, store, items, pos, max_new - len(ids), kw, code, stats, run=run)
                ids += got
                new += len(got)
            start += pos
            if pos >= len(items) and len(items) < PAGE:
                done = True
                break
            if pos < len(items):
                break               # max_new reached part-way through the page
        if err:
            fails += 1
            _bump(stats, "failed_queries")
            if _failed(ctx, kw["id"], err) >= FAIL_GIVE_UP:
                done = True         # it keeps failing: finished for now (cooldown), the cursor starts again later
                ctx.db.kv_set(f"ch_fail:{kw['id']}", "")
            if fails >= STOP_AFTER_FAILS:
                stop = True
        elif answered and ctx.db.kv_get(f"ch_fail:{kw['id']}"):
            ctx.db.kv_set(f"ch_fail:{kw['id']}", "")      # answered again: its failures are forgotten
        ctx.db.kv_set(cursor_key, "0" if done else str(start))

        def finish(more: int, kw_id=kw["id"], new=new, done=done) -> None:
            n = new + more                              # + the slice's firms from lookups still in flight above
            if done:
                keywords.mark_run(ctx, kw_id, n)        # finished: 14-day cooldown
            elif n:
                ctx.db.execute("UPDATE keywords SET found=found+? WHERE id=?", (n, kw_id))
        run.close_slice(kw["id"], finish)
        if stop:
            break


def _day_stats(ctx, stats: dict, prefix: str = "finder_ch_stats") -> None:
    import json
    key = f"{prefix}:{ctx.now().date()}"
    day = json.loads(ctx.db.kv_get(key, "{}") or "{}")
    for k, v in stats.items():
        if isinstance(v, (int, float)):
            day[k] = round(day.get(k, 0) + v, 1)
    ctx.db.kv_set(key, json.dumps(day))


def _prepare(ctx, store: Store, it: dict, kw, code: str, stats: dict) -> dict | None:
    _bump(stats, "companies")
    return _prepare_rmc(ctx, store, it, kw, stats) if code == RMC else _prepare_company(ctx, store, it, kw, code, stats)


def _workers(ctx) -> int:
    return max(1, int(ctx.tunables.get("finder", "guess_workers", default=8) or 8))


def _process_from(ctx, store: Store, items: list[dict], pos: int, room: int, kw, code: str,
                  stats: dict, run: "_Rolling | None" = None) -> tuple[list[int], int]:
    """FIND1 16 Dec: companies from items[pos:] until the batch holds as many website lookups as run side by side
    (finder.guess_workers) - never more than `room`, the firms still wanted. Live, ~92% of a page is filtered out
    before any lookup (name rules, seen, residents' companies), so the old 16-company chunks held ~1 lookup each:
    159 lookups took 307 s with 8 workers mostly idle (ch_run 16 Dec 09:22). The filters are free (no network);
    every site is still its own host, looked up the same polite way. -> (new firm ids, the next position)."""
    if run is not None:                 # LEAD3: rolling pool - a lookup starts as soon as a worker is free
        end = pos
        while end < len(items) and not store.halt and run.room():
            prep = _prepare(ctx, store, items[end], kw, code, stats)
            end += 1
            if prep:
                run.start(prep, kw)
        return [], end                  # the new firms arrive through run.handle
    batch = max(1, min(_workers(ctx), int(room)))
    todo: list[dict] = []
    end = pos
    while end < len(items) and len(todo) < batch and not store.halt:
        prep = _prepare(ctx, store, items[end], kw, code, stats)
        end += 1
        if prep:
            todo.append(prep)
    return _lookup_add(ctx, store, todo, kw, stats), end


def _process(ctx, store: Store, chunk: list[dict], kw, code: str, stats: dict) -> list[int]:
    """Cheap filters first, then the website lookups side by side, then (rarely) Brave; insert serially."""
    todo = [p for p in (_prepare(ctx, store, it, kw, code, stats) for it in chunk) if p]
    return _lookup_add(ctx, store, todo, kw, stats)


def _lookup_add(ctx, store: Store, todo: list[dict], kw, stats: dict) -> list[int]:
    if not todo:
        return []
    results = guess.guess_many(ctx, [(t["name"], t["no"], t["postcode"]) for t in todo], workers=_workers(ctx))
    ids: list[int] = []
    for t, g in zip(todo, results):
        fid = _add_one(ctx, store, t, kw, g, stats)
        if fid:
            ids.append(fid)
    return ids


def _add_one(ctx, store: Store, t: dict, kw, g, stats: dict) -> int | None:
    """One finished website lookup -> the new firm id (or None). Runs in the caller's thread."""
    _bump(stats, "looked_up")
    _bump(stats, "lookup_seconds", round(g.seconds, 1))
    site = g.site
    if site and (g.hints or {}).get("captcha"):
        _bump(stats, "skip_captcha_site")      # Ray: only no-CAPTCHA form leads count
        _mark_seen(ctx, t["no"])
        return None
    if site and guess.trades_elsewhere(g.hints):
        _bump(stats, "skip_trades_elsewhere")  # registered office here, the firm works elsewhere
        _mark_seen(ctx, t["no"])
        return None
    if site and t.get("young"):
        g.hints = {**(g.hints or {}), "young": True}
    if site:
        _bump(stats, "guessed")
    elif _brave_fallback_ok(ctx, store, t["score"]):
        site = brave.find_website(ctx, store, t["name"], t["town"])
        _bump(stats, "brave_fallback")
    _mark_seen(ctx, t["no"])
    if not site:
        return None
    return store.add(name=t["name"], website=site, source="companies_house", keyword=kw["query"],
                     segment=t["segment"], firm_type=t["firm_type"], area=t["town"], postcode=t["postcode"],
                     company_no=t["no"], hints=g.hints,
                     evidence={"proof": g.proof, "how": g.reason} if site == g.site and g.proof else None) or None


class _Rolling:
    """LEAD3 16 Dec: discover's website lookups in one rolling pool (guess.LookupPool) across pages and slices: up
    to finder.guess_workers in flight, never more than the firms still wanted (max_new), each result added as it
    arrives. A slice's bookkeeping (found / 14-day cooldown) waits until its own lookups are back."""

    def __init__(self, ctx, store: Store, stats: dict, ids: list, max_new: int):
        self.ctx, self.store, self.stats, self.ids, self.max_new = ctx, store, stats, ids, max_new
        self.pool = guess.LookupPool(ctx, _workers(ctx))
        self.pending: dict = {}             # slice id -> lookups in flight
        self.found: dict = {}               # slice id -> new firms from them
        self.closing: dict = {}             # slice id -> its bookkeeping, run once its lookups are back

    def handle(self, meta, g) -> None:
        t, kw = meta
        fid = _add_one(self.ctx, self.store, t, kw, g, self.stats)
        k = kw["id"]
        self.pending[k] -= 1
        if fid:
            self.ids.append(fid)
            self.found[k] = self.found.get(k, 0) + 1
        if not self.pending[k] and k in self.closing:
            self.closing.pop(k)(self.found.pop(k, 0))

    def room(self) -> bool:
        return self.pool.room(lambda: self.max_new - len(self.ids), self.handle)

    def start(self, prep: dict, kw) -> None:
        self.pending[kw["id"]] = self.pending.get(kw["id"], 0) + 1
        self.pool.start((prep["name"], prep["no"], prep["postcode"]), (prep, kw))

    def close_slice(self, kw_id, finish) -> None:
        if self.pending.get(kw_id):
            self.closing[kw_id] = finish
        else:
            finish(self.found.pop(kw_id, 0))

    def finish(self) -> None:
        try:
            self.pool.drain(self.handle)
        finally:
            self.pool.close()
            for k, fn in list(self.closing.items()):   # only if a lookup raised past the pool: never lose the slice
                self.closing.pop(k)(self.found.pop(k, 0))
        self.stats["lookups_peak"] = self.pool.peak


def _prepare_company(ctx, store: Store, it: dict, kw, code: str, stats: dict) -> dict | None:
    name, no = it.get("company_name") or "", it.get("company_number")
    if it.get("company_status", "active") != "active" or store.name_blocked(name):
        _bump(stats, "skip_blocked")
        return None
    score, why = guess.relevance(name, code)
    if not score:
        _bump(stats, "skip_name")
        _bump(stats, f"skip_name_{code}")          # LEAD3: per SIC code, to size name-rule changes from live data
        return None
    if _seen(ctx, no) or (no and ctx.db.one("SELECT 1 FROM firms WHERE company_no=?", (no,))):
        _bump(stats, "skip_seen")
        return None
    _bump(stats, f"name_ok_{code}")
    addr = it.get("registered_office_address") or {}
    from .ch_bulk import young
    is_young = young(it.get("date_of_creation"), ctx.now().date())
    return {"name": name, "no": no, "postcode": addr.get("postal_code"), "town": addr.get("locality") or kw["area"],
            "segment": kw["segment"], "firm_type": SIC.get(kw["segment"], {}).get(code),
            "score": score + (1 if is_young else 0), "young": is_young}


def _prepare_rmc(ctx, store: Store, it: dict, kw, stats: dict) -> dict | None:
    """A residents' management company only matters for its 'c/o' managing agent (each agent looked up once)."""
    addr = it.get("registered_office_address") or {}
    agent = care_of(addr)
    norm = " ".join(name_tokens(agent or ""))
    if not norm or ctx.db.kv_get(f"ch_agent:{norm}") or store.name_blocked(agent):
        _bump(stats, "skip_rmc")
        return None
    ctx.db.kv_set(f"ch_agent:{norm}", "1")
    score, _ = guess.relevance(agent, RMC)
    if not score:
        _bump(stats, "skip_name")
        return None
    co = _lookup(ctx, store, agent) or {}
    if co and co.get("company_status") != "active":
        return None
    name, no = co.get("title") or agent, co.get("company_number")
    if store.name_blocked(name) or (no and ctx.db.one("SELECT 1 FROM firms WHERE company_no=?", (no,))):
        return None
    caddr = co.get("address") or {}
    return {"name": name, "no": no, "postcode": caddr.get("postal_code"),
            "town": caddr.get("locality") or addr.get("locality") or kw["area"], "segment": "core",
            "firm_type": "managing agent (c/o on an RMC's registered office)", "score": max(score, 3)}
