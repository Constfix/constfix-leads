"""LEAD3 16 Dec - Claude web search as a lead finder (research R1 round 10; Ray asked "can we not use Claude itself for
leads" and approved the spend 16 Dec 15:52-15:58 UK: "go ahead", "use it all up").

One run = one (area x firm type) pair: the Messages API with the web_search server tool (max_uses 3, user_location =
the area, blocked_domains = directories / portals / data sites + our excluded domains), a cheap model, and a prompt
that asks ONLY for firm names and the firm's own homepage seen in the results - never people, emails or phones.
REVIEW1 B2: only the public directory / portal list goes as blocked_domains - never Ray's exclusion / client list
(Store.add and the checker apply every exclusion afterwards anyway).

Code guard (never trust): a firm is kept only when its website's domain is among the web_search_tool_result URLs of
the same response (the full host on shared platforms such as wixsite.com - REVIEW1 B7); only the homepage is
stored. REVIEW1 B3: the firm's name is its domain (a placeholder) - never the model's text - so the checker names it
from Companies House / its own site (or rejects it for a re-check) before anything can reach an email subject. Then the normal path: Store.add
(dedupe by domain / name / company number, suppression, exclusions, contact history) -> the checker (polite fetcher
with robots, Companies House, area, segment, still-alive, form finder). Source 'claude_ws' (source_score, keywords).

Money: its own spend line (provider 'anthropic_ws': searches at $0.01 + tokens), a hard monthly cap from limits
finder.claude_search.monthly_cap_usd, separate from the checker AI cap (llm.monthly_cap_usd) and from the paid-data
budget (budget.spent_usd leaves it out). Token cost is logged at llm.py's conservative Anthropic price.

Stage gate (limits finder.claude_search): `pilot_runs` runs first; 24 h after the last one the checker's result is
measured - form-capable firms (verified / contacted / replied with a usable no-CAPTCHA form, keywords.FORM_OK) per
pilot run. At >= pilot_min_form_capable_per_run it goes on to the monthly cap, else it stops and logs why (event
claude_search_gate). Runs are paced across the UK day (runs_per_day).
Retarget (lead, 16 Dec 18:22 UTC, after 12 pilot runs: 31 new firms, 2 form-capable): the types Brave measured as
winners + small housing associations / almshouses first, block managers / RMC agents last; the commuter-town ring
first; the prompt prefers limited companies with their own website (a hint - the checker decides); a pair whose last
run returned > 80% known firms never runs again, and a type whose last 2 runs did is skipped.

Diag: `leadbot finder.claude_search --report` (read-only); `--probe --n 3` makes n paid runs (~$0.05 each), prints
what came back and stores no firm - but (REVIEW1 B4) it records each run's cost in the spend table, so probes count
toward the monthly cap, and it refuses unless the switch is on and the cap leaves room. A run that may have been
billed but gave no readable answer (timeout after sending, unreadable body) is recorded at RUN_COST_EST."""
from __future__ import annotations

import json
import logging
import math
import re
from datetime import datetime, timedelta, timezone

import httpx

from ..db import norm_domain
from .store import Store, homepage, registrable, site_blocked

log = logging.getLogger(__name__)

API = "https://api.anthropic.com/v1/messages"
SOURCE = "claude_ws"
PROVIDER = "anthropic_ws"
MODEL = "claude-haiku-5-5"
TOOL_TYPE = "web_search_20250305"
MAX_USES = 3
MAX_FIRMS = 15
USD_PER_SEARCH = 0.01
PRICE_IN, PRICE_OUT = 1.0, 5.0          # USD per 1M tokens (llm.DEFAULT_PRICES: conservative for the cap)
RUN_COST_EST = 0.06                     # a run starts only with this much room left under the cap
RUNS_PER_DAY = 60
RUNS_PER_TICK = 4
GATE_WAIT_H = 24                        # the checker's result is measured this long after the last pilot run
GATE_MAX_WAIT_H = 72                    # ... or later while more than 10% of the pilot's firms wait for the checker
DEFAULTS = {"enabled": False, "monthly_cap_usd": 0.0, "pilot_runs": 150, "pilot_min_form_capable_per_run": 0.3,
            "runs_per_day": RUNS_PER_DAY, "model": MODEL, "tool_type": TOOL_TYPE}   # model / tool_type: optional in
ERRORS_PER_DAY = 5                      # limits, to follow an API change without a code release; after this many
                                        # failed runs in a UK day the finder pauses until tomorrow

# (key, what the prompt asks for, firm_type stored, segment, tier). LEAD3 retarget (lead, 16 Dec 18:22 UTC - R3: 12
# pilot runs gave 31 new firms but 2 form-capable; block-manager / RMC-agent searches mostly return firms we know; 12
# of 19 rejects failed PECR): tier 0 = the types Brave measured as winners + small housing associations /
# almshouses; tier 1 = lettings / estate managers / damp; tier 2 = block managers and RMC/RTM agents (known firms).
TYPES = [
    ("leak detection", "leak detection specialists", "leak detection specialists", "finders", 0),
    ("EICR testing", "EICR electrical testing companies", "EICR testing company", "finders", 0),
    ("fire door inspection", "fire door inspection companies", "fire door inspection company", "finders", 0),
    ("fire risk assessors", "fire risk assessment companies", "fire risk assessors", "finders", 0),
    ("asbestos surveys", "asbestos survey companies", "asbestos surveyors", "finders", 0),
    ("serviced accommodation", "serviced accommodation operators", "serviced accommodation operator", "operators",
     0),
    ("housing associations", "small housing associations, housing co-operatives and almshouse charities",
     "small housing association / almshouse", "core", 0),
    ("lettings & PM", "independent lettings and property management agents", "lettings and property management",
     "core", 1),
    ("estate managers", "independent residential estate and property management companies",
     "estate / property management company", "core", 1),
    ("damp surveyors", "damp and mould surveyors", "damp surveyors", "finders", 1),
    ("block managers", "independent block management companies (managing agents for blocks of flats)",
     "block management company", "core", 2),
    ("RMC/RTM agents", "managing agents that run residents' management companies (RMC) and RTM companies",
     "managing agent (RMC / RTM)", "core", 2),
]
KNOWN_SKIP = 0.8            # a run whose firms (seen in the results) were more than this share already known / excluded
TYPE_SKIP_RUNS = 2          # a type whose last this-many runs were all over KNOWN_SKIP is skipped ...
TYPE_SKIP_DAYS = 7          # KEYWORDS 17 Dec: ... for this many days after the newer of them (live: the skip never
                            # ended, so 6 of the 12 types were gone for good after ~94 runs and the finder would have
                            # run out of searches within a day at 350 runs a day)
SCORE_K = 5                 # KEYWORDS: a type's measured form-capable firms per run, shrunk to its prior over 5 runs
TIER_CUTS = (0.4, 0.2, 0.1)  # KEYWORDS bank order: score >= 0.4 first, then >= 0.2, >= 0.1, the rest last
BAND_RANK = {0: 0, 5: 1, 1: 2, 3: 3, 2: 4, 4: 5}   # commuter towns, extra towns, outer boroughs, outer neighbourhoods,
                                                     # inner boroughs, inner neighbourhoods
RERUN_DAYS = 30             # once every pair has run, a pair may run again after this many days - unless its last run
                            # was over KNOWN_SKIP
INNER = {"Camden", "City of London", "Hackney", "Hammersmith and Fulham", "Haringey", "Islington",
         "Kensington and Chelsea", "Lambeth", "Lewisham", "Newham", "Southwark", "Tower Hamlets", "Wandsworth",
         "Westminster"}
BLOCKED = ["rightmove.co.uk", "zoopla.co.uk", "onthemarket.com", "primelocation.com", "yell.com", "checkatrade.com",
           "trustatrader.com", "mybuilder.com", "ratedpeople.com", "bark.com", "freeindex.co.uk", "cylex-uk.co.uk",
           "thomsonlocal.com", "scoot.co.uk", "hotfrog.co.uk", "yelp.co.uk", "192.com", "trustpilot.com",
           "company-information.service.gov.uk", "companieshouse.gov.uk", "endole.co.uk", "opencorporates.com",
           "companycheck.co.uk", "find-and-update.company-information.service.gov.uk", "facebook.com",
           "linkedin.com", "instagram.com", "x.com", "twitter.com", "youtube.com", "tpos.co.uk", "theprs.co.uk",
           "propertymark.co.uk", "allagents.co.uk", "getagent.co.uk", "indeed.com", "glassdoor.co.uk",
           "wikipedia.org", "reddit.com", "gov.uk"]
SHARED_HOSTS = ("wixsite.com", "wordpress.com", "squarespace.com", "blogspot.com", "blogspot.co.uk",
                "business.site", "weebly.com", "godaddysites.com", "webnode.page", "jimdosite.com", "site123.me")
_DOMAIN = re.compile(r"^[a-z0-9-]+(?:\.[a-z0-9-]+)+$")
_PERSONAL = re.compile(r"@|(?:\+44|\b0)(?:[\s()-]{0,2}\d){9,10}\b")

SCHEMA = """
CREATE TABLE IF NOT EXISTS claude_ws_runs (
  id INTEGER PRIMARY KEY,
  ts TEXT NOT NULL,                -- UTC 'YYYY-MM-DD HH:MM:SS'
  keyword_id INTEGER,
  area TEXT,
  ftype TEXT,
  stage TEXT,                      -- pilot | go
  ok INTEGER NOT NULL DEFAULT 0,
  error TEXT,
  searches INTEGER, tokens_in INTEGER, tokens_out INTEGER, cost_usd REAL,
  returned INTEGER, in_results INTEGER, not_in_results INTEGER, added INTEGER,
  firm_ids TEXT                    -- json list of the firms this run added
);
"""


class WebSearchOff(RuntimeError):
    """The API refused web search for the organisation, or the credit / key can't be used: stop for today."""


class BilledUnknown(RuntimeError):
    """The request went out but no readable answer came back (timeout after sending, unreadable body): it may have
    been billed, so RUN_COST_EST is recorded (REVIEW1 B4)."""


# ---------------------------------------------------------------- settings / money / pacing
def settings(limits) -> dict:
    try:
        got = dict(limits.get("finder", "claude_search", default={}) or {})
    except Exception:                                            # noqa: BLE001
        got = {}
    out = dict(DEFAULTS)
    for k, v in got.items():
        out[k] = v
    out["enabled"] = bool(out.get("enabled"))
    for k in ("monthly_cap_usd", "pilot_min_form_capable_per_run"):
        out[k] = float(out.get(k) or 0)
    for k in ("pilot_runs", "runs_per_day"):
        out[k] = int(out.get(k) or 0)
    return out


def _utc(now: datetime) -> datetime:
    return now.astimezone(timezone.utc) if now.tzinfo else now


def _ts(now: datetime) -> str:
    return _utc(now).strftime("%Y-%m-%d %H:%M:%S")


def spent_month(db, now: datetime) -> float:
    start = _utc(now).strftime("%Y-%m-01 00:00:00")
    return float(db.scalar("SELECT SUM(cost_usd) FROM spend WHERE provider=? AND ts>=?", (PROVIDER, start), 0.0)
                 or 0.0)


def ensure(ctx) -> None:
    ctx.db.executescript(SCHEMA)


def runs_today(db, now: datetime) -> int:
    """Runs since UK midnight (now is UK local time)."""
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return int(db.scalar("SELECT COUNT(*) FROM claude_ws_runs WHERE ts>=?", (_ts(midnight),), 0) or 0)


def paced_allowance(now: datetime, per_day: int, done_today: int) -> int:
    """Runs allowed now: the day's runs spread evenly over the UK day (a share every ~24 min at 60 a day)."""
    if per_day <= 0:
        return 0
    minutes = now.hour * 60 + now.minute + 1
    return max(0, math.ceil(per_day * minutes / 1440) - done_today)


def runs_per_tick(s: dict) -> int:
    """KEYWORDS 17 Dec: the job runs every 20 min (72 ticks a day); 4 runs a tick capped the day at 288 - under Ray's
    350. Enough for the day's runs plus one to catch up (6 at 350 a day); never fewer than RUNS_PER_TICK."""
    return max(RUNS_PER_TICK, math.ceil(int(s.get("runs_per_day") or 0) / 72) + 1)


# ---------------------------------------------------------------- pairs (area x type), best first
def bank_on(limits) -> bool:
    """KEYWORDS 17 Dec: limits finder.keyword_bank.claude - the wider type x place bank (finder/kwbank.py)."""
    from . import kwbank
    return kwbank.settings(limits)["claude"] if limits is not None else False


def all_types(limits=None) -> list[tuple]:
    """TYPES, plus the bank's types (accepted segments; new segments only behind their own switch) when it is on."""
    if not bank_on(limits):
        return list(TYPES)
    from . import kwbank
    have = {t[0] for t in TYPES}
    return list(TYPES) + [t for t in kwbank.claude_types(limits) if t[0] not in have]


def areas(tunables, limits=None) -> list[tuple[str, int]]:
    """(area, band): the commuter-town ring first (least covered by our other finders), then the outer boroughs,
    inner London last. With the bank on (KEYWORDS): + London neighbourhoods (band 3 outer, 4 inner) and extra towns
    within an hour (band 5)."""
    boroughs = list(tunables.get("areas", "boroughs", default=[]) or [])
    towns = list(tunables.get("areas", "towns", default=[]) or [])
    out = [(t, 0) for t in towns] + [(b, 1) for b in boroughs if b not in INNER] + \
        [(b, 2) for b in boroughs if b in INNER]
    if bank_on(limits):
        from . import kwbank
        out += kwbank.places(tunables)
    return out


def query_of(type_key: str, area: str) -> str:
    return f"{type_key} in {area}"


def type_scores(db, limits=None) -> dict[str, float]:
    """KEYWORDS: form-capable firms per run for each type - the measured rate (claude_ws_runs -> the checker's result)
    shrunk to the type's prior (finder/kwbank.py, from the live measurements of 17 Dec) over SCORE_K runs."""
    from . import kwbank
    from .keywords import FORM_OK, GOOD_STATUSES
    runs: dict[str, int] = {}
    ids: dict[str, list[int]] = {}
    try:
        for r in db.all("SELECT ftype, firm_ids FROM claude_ws_runs WHERE ok=1"):
            runs[r["ftype"]] = runs.get(r["ftype"], 0) + 1
            ids.setdefault(r["ftype"], []).extend(json.loads(r["firm_ids"] or "[]"))
    except Exception:                                            # noqa: BLE001 - no table yet: priors only
        pass
    every = [i for v in ids.values() for i in v]
    good: set[int] = set()
    if every:
        g = ",".join("?" * len(GOOD_STATUSES))
        for i in range(0, len(every), 500):
            part = every[i:i + 500]
            good |= {r["id"] for r in db.all(
                f"SELECT f.id FROM firms f WHERE f.id IN ({','.join('?' * len(part))}) AND f.status IN ({g}) "
                f"AND {FORM_OK}", (*part, *GOOD_STATUSES))}
    out = {}
    for t in all_types(limits):
        n = runs.get(t[0], 0)
        fc = sum(1 for i in ids.get(t[0], []) if i in good)
        out[t[0]] = round((fc + kwbank.prior(t[0]) * SCORE_K) / (n + SCORE_K), 4)
    return out


def _tier(score: float) -> int:
    return next((i for i, c in enumerate(TIER_CUTS) if score >= c), len(TIER_CUTS))


def pairs(tunables, limits=None, scores: dict | None = None) -> list[tuple[str, tuple]]:
    """[(area, TYPES row)] in run order: type tier (the measured winners first), band (commuter towns, outer
    boroughs, inner London), area, type. With the bank on (KEYWORDS 17 Dec): tier by measured yield (type_scores),
    then band (BAND_RANK), place, best type first - every good type runs in one place before the next place, so
    one type is not searched over 450 neighbouring places in a row."""
    out = []
    order = {}
    types = all_types(limits)
    bank = bank_on(limits)
    scores = scores or {}
    for i, (a, band) in enumerate(areas(tunables, limits)):
        order[a] = i
        for t in types:
            if bank:
                sc = scores.get(t[0], 0.0)
                out.append(((_tier(sc), BAND_RANK.get(band, 9), i, -sc, types.index(t)), a, t))
            else:
                out.append(((t[4], band, i, types.index(t)), a, t))
    out.sort(key=lambda x: x[0])
    return [(a, t) for _k, a, t in out]


def known_share(in_results: int | None, added: int | None) -> float:
    """Share of a run's firms (website seen in the results) that were not new to us (known / excluded / blocked)."""
    n = int(in_results or 0)
    return 1.0 if n <= 0 else max(0.0, n - int(added or 0)) / n


def saturated_types(db, now: datetime | None = None, band_of: dict | None = None) -> set:
    """Types whose last TYPE_SKIP_RUNS runs each returned more than KNOWN_SKIP known firms. KEYWORDS 17 Dec: with now,
    only while the newer of those runs is under TYPE_SKIP_DAYS old (live, the skip never ended); with band_of
    (area -> band, the bank) per (type, band), so a type that is saturated in inner London still runs in the towns."""
    cut = (_utc(now) - timedelta(days=TYPE_SKIP_DAYS)).strftime("%Y-%m-%d %H:%M:%S") if now else None
    out: set = set()
    rows = db.all("SELECT ftype, area, ts, in_results, added FROM claude_ws_runs WHERE ok=1 ORDER BY id DESC")
    last: dict = {}
    for r in rows:
        k = (r["ftype"], band_of.get(r["area"], -1)) if band_of is not None else r["ftype"]
        got = last.setdefault(k, [])
        if len(got) < TYPE_SKIP_RUNS:
            got.append(r)
    for k, got in last.items():
        if len(got) >= TYPE_SKIP_RUNS and all(known_share(r["in_results"], r["added"]) > KNOWN_SKIP for r in got):
            if cut is None or got[0]["ts"] >= cut:
                out.add(k)
    return out


def next_pairs(ctx, n: int) -> list[tuple[str, tuple, int]]:
    """The next n pairs: never run first, in pairs() order; once every pair has run, pairs whose last run is over
    RERUN_DAYS old. A pair whose last run returned more than KNOWN_SKIP known firms never runs again, and a type
    whose last TYPE_SKIP_RUNS runs did is skipped for TYPE_SKIP_DAYS (events claude_search_skip, once per type a day).
    KEYWORDS 17 Dec: a never-run pair whose search already ran in other words (kwbank.norm_key: 'EICR testing in St
    Albans' == 'EICR testing company St Albans', on claude_ws or Brave) is never paid for again."""
    from . import keywords, kwbank
    ensure(ctx)
    limits = getattr(ctx, "limits", None)
    bank = bank_on(limits)
    band_of = {a: b for a, b in areas(ctx.tunables, limits)} if bank else None
    skip = saturated_types(ctx.db, ctx.now(), band_of)
    done_keys = kwbank.run_keys(ctx.db)
    rows = {r["query"]: r for r in ctx.db.all("SELECT id, query, runs FROM keywords WHERE source=?", (SOURCE,))}
    lastrun = {r["keyword_id"]: r for r in ctx.db.all(
        "SELECT keyword_id, ts, in_results, added FROM claude_ws_runs WHERE ok=1 AND id IN "
        "(SELECT MAX(id) FROM claude_ws_runs WHERE ok=1 GROUP BY keyword_id)")}
    out, again, dup = [], [], 0
    cut = (_utc(ctx.now()) - timedelta(days=RERUN_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
    scores = type_scores(ctx.db, limits) if bank else None
    for a, t in pairs(ctx.tunables, limits, scores):
        if len(out) >= n:
            break
        skipped = ((t[0], band_of.get(a, -1)) in skip) if bank else (t[0] in skip)
        if skipped:
            continue
        q = query_of(t[0], a)
        row = rows.get(q)
        if not row or not row["runs"]:
            if kwbank.norm_key(q) in done_keys:
                dup += 1
                continue
            kid = row["id"] if row else keywords.ensure(ctx, q, SOURCE, t[3], a)
            out.append((a, t, kid))
            continue
        last = lastrun.get(row["id"])
        if last and last["ts"] < cut and known_share(last["in_results"], last["added"]) <= KNOWN_SKIP:
            again.append((a, t, row["id"]))
    day = ctx.now().date().isoformat()
    for k in sorted(skip, key=str):
        t = k[0] if isinstance(k, tuple) else k
        key = f"claude_search_skip:{t}" + (f":{k[1]}" if isinstance(k, tuple) else "")
        if ctx.db.kv_get(key) != day:
            ctx.db.kv_set(key, day)
            ctx.db.log_event("claude_search_skip", source=SOURCE,
                             data={"type": t, "band": k[1] if isinstance(k, tuple) else None,
                                   "why": f"last {TYPE_SKIP_RUNS} runs over {KNOWN_SKIP:.0%} known firms; "
                                          f"again after {TYPE_SKIP_DAYS} days"})
    if dup and ctx.db.kv_get("claude_search_dup_day") != day:
        ctx.db.kv_set("claude_search_dup_day", day)
        ctx.db.log_event("claude_search_dedup", source=SOURCE, data={"skipped": dup})
    return (out + again)[:n]


# ---------------------------------------------------------------- one run
def blocked_domains(db=None) -> list[str]:
    """Public directories / portals / data sites only (REVIEW1 B2: never our exclusion or client list)."""
    return list(BLOCKED)


def prompt(type_text: str, area: str) -> tuple[str, str]:
    system = (f"Find small independent {type_text} with an office in or near {area}, England. "
              'Return JSON {"firms":[{"name":"...","website":"..."}]} with at most ' + str(MAX_FIRMS) + " firms. "
              "Prefer limited companies (Ltd or LLP) that have their own website; leave out sole traders. "
              "Website = the firm's own homepage, exactly as seen in your search results. Do not include people's "
              "names, emails or phone numbers. Exclude directories, portals, franchises, national chains and firms "
              "whose website you did not see in the results. Answer with the JSON object only.")
    user = f"{type_text} in or near {area}"
    return system, user


def request_body(type_text: str, area: str, blocked: list[str], model: str = MODEL, tool_type: str = TOOL_TYPE,
                 thinking_off: bool = True) -> dict:
    system, user = prompt(type_text, area)
    from .kwbank import city_of
    body = {"model": model, "max_tokens": 1500, "system": system, "messages": [{"role": "user", "content": user}],
            "tools": [{"type": tool_type, "name": "web_search", "max_uses": MAX_USES,
                       "user_location": {"type": "approximate", "city": city_of(area), "region": "England",
                                         "country": "GB",
                                         "timezone": "Europe/London"},
                       "blocked_domains": blocked}]}
    if thinking_off:
        body["thinking"] = {"type": "disabled"}
    return body


def call(client: httpx.Client, key: str, body: dict) -> dict:
    """One Messages API call. Raises WebSearchOff (stop for today) or RuntimeError (this run failed)."""
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"}

    def post(b):
        try:
            return client.post(API, headers=headers, json=b)
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:          # never reached Anthropic: not billed
            raise RuntimeError(f"no connection ({type(e).__name__})") from None
        except httpx.HTTPError as e:                                     # sent, no answer: may be billed
            raise BilledUnknown(f"no answer after sending ({type(e).__name__})") from None
    r = post(body)
    if r.status_code == 400 and "thinking" in body and "thinking" in (r.text or "").lower():
        body = {k: v for k, v in body.items() if k != "thinking"}
        r = post(body)
    if r.status_code == 200:
        try:
            d = r.json()
        except ValueError:
            raise BilledUnknown("unreadable answer (HTTP 200)") from None
        if not isinstance(d, dict):
            raise BilledUnknown("unreadable answer (HTTP 200)")
        return d
    why = " ".join((r.text or "").split())[:240]
    low = why.lower()
    if r.status_code == 400 and "web search" in low and ("not enabled" in low or "disabled" in low):
        raise WebSearchOff("web search is not enabled for this Anthropic organisation (an admin turns it on in the "
                           f"Claude Console): {why}")
    if r.status_code in (401, 403) or "credit balance" in low:
        raise WebSearchOff(f"Anthropic API refused the key or the credit is used up ({r.status_code}): {why}")
    raise RuntimeError(f"anthropic {r.status_code}: {why}")


def parse(resp: dict) -> dict:
    """{'urls': result URLs, 'firms': [(name, website)] from the answer, 'searches', 'tokens_in', 'tokens_out',
    'errors'}. Only name and website are read from the answer."""
    from ..llm import first_json_object
    urls, texts, errors = [], [], []
    for b in resp.get("content") or []:
        kind = b.get("type")
        if kind == "web_search_tool_result":
            c = b.get("content")
            if isinstance(c, list):
                urls += [x.get("url") for x in c if isinstance(x, dict) and x.get("url")]
            elif isinstance(c, dict):
                errors.append(str(c.get("error_code") or c.get("type") or "error"))
        elif kind == "text":
            texts.append(b.get("text") or "")
    firms = []
    obj = first_json_object("".join(texts))
    try:
        data = json.loads(obj) if obj else {}
    except ValueError:
        data = {}
    for f in (data.get("firms") if isinstance(data, dict) else None) or []:
        if isinstance(f, dict) and isinstance(f.get("website"), str):
            firms.append((str(f.get("name") or "")[:200], f["website"][:300]))
    usage = resp.get("usage") or {}
    searches = int(((usage.get("server_tool_use") or {}).get("web_search_requests")) or 0)
    return {"urls": urls, "firms": firms[:MAX_FIRMS], "searches": searches,
            "tokens_in": int(usage.get("input_tokens") or 0), "tokens_out": int(usage.get("output_tokens") or 0),
            "errors": errors}


def cost_of(p: dict) -> float:
    return round(p["searches"] * USD_PER_SEARCH + (p["tokens_in"] * PRICE_IN + p["tokens_out"] * PRICE_OUT) / 1e6, 5)


def _match_key(domain: str) -> str:
    """The registrable domain; the full host on shared platforms (acme.wixsite.com is not proved by any wixsite.com
    result - REVIEW1 B7)."""
    from .store import PLATFORM_HOSTS
    reg = registrable(domain)
    return domain if reg in SHARED_HOSTS or domain.endswith(PLATFORM_HOSTS) else reg


def guard(p: dict) -> tuple[list[tuple[str, str]], int]:
    """(firms whose website's domain is in this response's search-result URLs, count dropped)."""
    seen = {_match_key(d) for u in p["urls"] if (d := norm_domain(u))}
    kept, dropped = [], 0
    for name, web in p["firms"]:
        site = homepage(web if "://" in web else "https://" + web.strip("/"))
        dom = norm_domain(site or "")
        if not dom or _match_key(dom) not in seen:
            dropped += 1
            continue
        kept.append((name, site))
    return kept, dropped


# ---------------------------------------------------------------- stage gate
def pilot_result(db) -> dict:
    rows = db.all("SELECT firm_ids FROM claude_ws_runs WHERE ok=1 AND stage='pilot'")
    ids = [i for r in rows for i in json.loads(r["firm_ids"] or "[]")]
    from .keywords import FORM_OK, GOOD_STATUSES
    good = ",".join("?" * len(GOOD_STATUSES))
    marks = ",".join("?" * len(ids)) or "NULL"
    fc = int(db.scalar(f"SELECT COUNT(*) FROM firms f WHERE f.id IN ({marks}) AND f.status IN ({good}) AND {FORM_OK}",
                       (*ids, *GOOD_STATUSES), 0) or 0) if ids else 0
    waiting = int(db.scalar(f"SELECT COUNT(*) FROM firms WHERE id IN ({marks}) AND status IN ('found','checking')",
                            ids, 0) or 0) if ids else 0
    verified = int(db.scalar(f"SELECT COUNT(*) FROM firms WHERE id IN ({marks}) AND status IN ({good})",
                             (*ids, *GOOD_STATUSES), 0) or 0) if ids else 0
    last = db.scalar("SELECT MAX(ts) FROM claude_ws_runs WHERE ok=1 AND stage='pilot'", default=None)
    return {"runs": len(rows), "firms": len(ids), "verified": verified, "form_capable": fc, "waiting": waiting,
            "last_run": last, "per_run": round(fc / len(rows), 3) if rows else 0.0}


def stage(ctx, s: dict) -> str:
    """pilot | wait | go | stopped (evaluates the gate once the wait is over)."""
    gate = ctx.db.kv_get("claude_search_gate")
    if gate:
        try:
            return "go" if json.loads(gate).get("decision") == "go" else "stopped"
        except ValueError:
            return "stopped"
    ok = int(ctx.db.scalar("SELECT COUNT(*) FROM claude_ws_runs WHERE ok=1 AND stage='pilot'", default=0) or 0)
    if ok < s["pilot_runs"]:
        return "pilot"
    r = pilot_result(ctx.db)
    now = _utc(ctx.now()).replace(tzinfo=None)
    last = datetime.strptime(r["last_run"], "%Y-%m-%d %H:%M:%S") if r["last_run"] else now
    age_h = (now - last).total_seconds() / 3600
    go = r["per_run"] >= s["pilot_min_form_capable_per_run"]
    # KEYWORDS 17 Dec: the checker only ever adds form-capable firms, so a pilot already at the threshold can't fall
    # below it by waiting - go on at once (live: 0.255 per run at 94 runs vs 0.15; the 24-72 h wait would have
    # stopped Ray's $600 search for a day or more). Below the threshold it still waits for the checker as before.
    if not go and (age_h < GATE_WAIT_H or (r["firms"] and r["waiting"] > 0.1 * r["firms"]
                                           and age_h < GATE_MAX_WAIT_H)):
        return "wait"
    res = {**r, "threshold": s["pilot_min_form_capable_per_run"], "decision": "go" if go else "stop",
           "decided": _ts(ctx.now()),
           "why": (f"{r['form_capable']} form-capable firms from {r['runs']} pilot runs = {r['per_run']} per run "
                   f"{'>=' if go else '<'} {s['pilot_min_form_capable_per_run']}")}
    ctx.db.kv_set("claude_search_gate", json.dumps(res))
    ctx.db.log_event("claude_search_gate", source=SOURCE, data=res)
    (log.info if go else log.warning)("Claude web-search finder %s after the pilot: %s",
                                      "goes on to the monthly cap" if go else "STOPPED", res["why"])
    return "go" if go else "stopped"


# ---------------------------------------------------------------- the job
def tick(ctx, client: httpx.Client | None = None) -> dict | None:
    """One paced step (job every 20 min, find lane). None when nothing may run now."""
    s = settings(ctx.limits)
    key = getattr(ctx.settings, "llm_key", None)
    if not s["enabled"] or s["monthly_cap_usd"] <= 0 or not key or \
            (getattr(ctx.settings, "llm_provider", None) or "anthropic").lower() != "anthropic":
        return None
    ensure(ctx)
    now = ctx.now()
    if ctx.db.kv_get("claude_search_paused") == now.date().isoformat():
        return None
    st = stage(ctx, s)
    if st not in ("pilot", "go"):
        return None
    n = min(runs_per_tick(s), paced_allowance(now, s["runs_per_day"], runs_today(ctx.db, now)))
    if st == "pilot":
        done = int(ctx.db.scalar("SELECT COUNT(*) FROM claude_ws_runs WHERE ok=1 AND stage='pilot'", default=0) or 0)
        n = min(n, s["pilot_runs"] - done)
    if n <= 0:
        return None
    store = Store(ctx)
    blocked = blocked_domains(ctx.db)
    own = client is None
    client = client or httpx.Client(timeout=120.0)
    out = {"stage": st, "runs": 0, "added": 0, "cost": 0.0}
    try:
        for area, t, kid in next_pairs(ctx, n):
            spent = spent_month(ctx.db, now)
            if spent + RUN_COST_EST > s["monthly_cap_usd"]:
                if ctx.db.kv_get("claude_search_cap_day") != now.date().isoformat():
                    ctx.db.kv_set("claude_search_cap_day", now.date().isoformat())
                    ctx.db.log_event("claude_search_cap", source=SOURCE,
                                     data={"spent_usd": round(spent, 3), "cap_usd": s["monthly_cap_usd"]})
                break
            res = run_pair(ctx, store, client, key, area, t, kid, blocked, st, s)
            out["runs"] += 1
            out["added"] += res.get("added", 0)
            out["cost"] = round(out["cost"] + res.get("cost", 0.0), 4)
            if res.get("stop"):
                break
    finally:
        if own:
            client.close()
    return out


def run_pair(ctx, store: Store, client, key: str, area: str, t: tuple, kid: int, blocked: list[str],
             st: str, s: dict | None = None) -> dict:
    from . import keywords
    type_key, type_text, firm_type, segment, _tier = t
    rec = {"ts": _ts(ctx.now()), "keyword_id": kid, "area": area, "ftype": type_key, "stage": st, "ok": 0}
    try:
        s = s or DEFAULTS
        resp = call(client, key, request_body(type_text, area, blocked, model=str(s.get("model") or MODEL),
                                              tool_type=str(s.get("tool_type") or TOOL_TYPE)))
    except BilledUnknown as e:
        ctx.db.execute("INSERT INTO spend(provider, units, cost_usd, note) VALUES (?,?,?,?)",
                       (PROVIDER, 0, RUN_COST_EST, f"estimated ({e}): {query_of(type_key, area)}"[:200]))
        ctx.db.log_event("claude_search_error", source=SOURCE, data={"why": str(e)[:300], "billed": "estimated",
                                                                     "usd": RUN_COST_EST,
                                                                     "pair": query_of(type_key, area)})
        rec.update({"error": str(e)[:200], "cost_usd": RUN_COST_EST})
        cols = ",".join(rec)
        ctx.db.execute(f"INSERT INTO claude_ws_runs({cols}) VALUES ({','.join('?' * len(rec))})", list(rec.values()))
        return {"stop": True, "cost": RUN_COST_EST}
    except WebSearchOff as e:
        ctx.db.kv_set("claude_search_paused", ctx.now().date().isoformat())
        ctx.db.log_event("claude_search_error", source=SOURCE, data={"why": str(e)[:300], "paused": "today"})
        log.warning("Claude web-search finder paused for today: %s", e)
        return {"stop": True}
    except (RuntimeError, httpx.HTTPError, ValueError) as e:
        ctx.db.log_event("claude_search_error", source=SOURCE, data={"why": f"{type(e).__name__}: {e}"[:300],
                                                                     "pair": query_of(type_key, area)})
        midnight = ctx.now().replace(hour=0, minute=0, second=0, microsecond=0)
        if int(ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='claude_search_error' AND ts>=?",
                             (_ts(midnight),), 0) or 0) >= ERRORS_PER_DAY:
            ctx.db.kv_set("claude_search_paused", ctx.now().date().isoformat())
            log.warning("Claude web-search finder paused for today after %s errors: %s", ERRORS_PER_DAY, e)
        return {"stop": True}
    p = parse(resp)
    cost = cost_of(p)
    ctx.db.execute("INSERT INTO spend(provider, units, cost_usd, note) VALUES (?,?,?,?)",
                   (PROVIDER, p["searches"], cost, query_of(type_key, area)))
    kept, dropped = guard(p)
    ids = []
    for _model_name, site in kept:                   # REVIEW1 B3: never the model's name - the domain, a placeholder
        dom = norm_domain(site)                      # the checker replaces from Companies House / its own site
        if site_blocked(dom):
            continue
        fid = store.add(name=dom, website=site, source=SOURCE, keyword=query_of(type_key, area), segment=segment,
                        firm_type=firm_type, area=area, name_placeholder=True)
        if fid:
            ids.append(fid)
    keywords.mark_run(ctx, kid, len(ids))
    rec.update({"ok": 1, "error": ",".join(p["errors"])[:200] or None, "searches": p["searches"],
                "tokens_in": p["tokens_in"], "tokens_out": p["tokens_out"], "cost_usd": cost,
                "returned": len(p["firms"]), "in_results": len(kept), "not_in_results": dropped,
                "added": len(ids), "firm_ids": json.dumps(ids)})
    cols = ",".join(rec)
    ctx.db.execute(f"INSERT INTO claude_ws_runs({cols}) VALUES ({','.join('?' * len(rec))})", list(rec.values()))
    return {"added": len(ids), "cost": cost}


# ---------------------------------------------------------------- read-only report and probe
def report_lines(db, limits, now: datetime) -> list[str]:
    s = settings(limits)
    has = db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='claude_ws_runs'") is not None
    out = [f"Claude web-search finder (LEAD3): enabled={s['enabled']}, cap ${s['monthly_cap_usd']:.2f}/month, "
           f"pilot {s['pilot_runs']} runs, gate {s['pilot_min_form_capable_per_run']} form-capable/run, "
           f"{s['runs_per_day']} runs/day.",
           f"Spent this month (provider {PROVIDER}): ${spent_month(db, now):.2f}"]
    if not has:
        return out + ["No runs yet."]
    agg = db.one("SELECT COUNT(*) n, SUM(ok) ok, SUM(searches) s, SUM(cost_usd) c, SUM(returned) r, "
                 "SUM(in_results) i, SUM(not_in_results) d, SUM(added) a FROM claude_ws_runs")
    out.append(f"Runs {agg['n']} (ok {agg['ok'] or 0}), searches {agg['s'] or 0}, ${agg['c'] or 0:.2f}; firms "
               f"returned {agg['r'] or 0}, website in the results {agg['i'] or 0}, dropped (not in results) "
               f"{agg['d'] or 0}, new firms added {agg['a'] or 0}.")
    if bank_on(limits):                     # KEYWORDS: the order the bank runs in (measured, shrunk to priors)
        sc = sorted(type_scores(db, limits).items(), key=lambda x: -x[1])
        out.append(f"Keyword bank on: {len(sc)} types; form-capable per run (measured or prior), best first: "
                   + ", ".join(f"{k} {v:.2f}" for k, v in sc[:15]))
    r = pilot_result(db)
    out.append(f"Pilot so far: {r['runs']} runs, {r['firms']} firms, verified {r['verified']}, form-capable "
               f"{r['form_capable']} ({r['per_run']} per run), waiting for the checker {r['waiting']}.")
    gate = db.kv_get("claude_search_gate")
    out.append(f"Gate: {gate or 'not decided yet'}")
    paused = db.kv_get("claude_search_paused")
    if paused:
        out.append(f"Paused on {paused}: see events 'claude_search_error'.")
    for e in db.all("SELECT ts, data FROM events WHERE type='claude_search_error' ORDER BY id DESC LIMIT 3"):
        out.append(f"  error {e['ts']}: {(e['data'] or '')[:200]}")
    for x in db.all("SELECT ts, area, ftype, returned, in_results, added, cost_usd FROM claude_ws_runs "
                    "ORDER BY id DESC LIMIT 10"):
        out.append(f"  {x['ts']} {x['ftype']:22} {x['area']:22} returned {x['returned']} in-results "
                   f"{x['in_results']} added {x['added']} ${x['cost_usd'] or 0:.3f}")
    return out


def probe(db, limits, tunables, key: str | None, n: int, client=None, now: datetime | None = None,
          record=None) -> list[str]:
    """n paid runs of the next pairs; prints the firms, which were in the results and which are new to us. Stores no
    firm, but records every run's cost through record(units, usd, note) - REVIEW1 B4: probes count toward the monthly
    cap - and refuses without a way to record, when the switch is off, or when the cap leaves no room (checked again
    before every run)."""
    s = settings(limits)
    now = now or datetime.now(timezone.utc)
    if not s["enabled"] or s["monthly_cap_usd"] <= 0:
        return ["refused: finder.claude_search is off or its monthly cap is 0 (limits.yaml)"]
    if record is None:
        return ["refused: the probe's cost could not be recorded in the spend table"]
    spent = spent_month(db, now)
    if spent + n * RUN_COST_EST > s["monthly_cap_usd"]:
        return [f"refused: ${spent:.2f} spent of ${s['monthly_cap_usd']:.2f} this month - no room for {n} runs"]
    if not key:
        return ["refused: no Anthropic key (LLM_KEY)"]
    known = {r["domain"] for r in db.all("SELECT domain FROM firms WHERE domain IS NOT NULL")}
    blocked = blocked_domains()
    own = client is None
    client = client or httpx.Client(timeout=120.0)
    out = [f"Probe: {n} run(s); no firm is stored; each run's cost goes in the spend table ({PROVIDER}, note "
           "'probe') and counts toward the cap."]
    try:
        done = {r["query"] for r in db.all("SELECT query FROM keywords WHERE source=? AND runs>0", (SOURCE,))} \
            if db.one("SELECT 1 FROM sqlite_master WHERE name='keywords'") else set()
        from . import kwbank
        keys = kwbank.run_keys(db)
        todo = [(a, t) for a, t in pairs(tunables, limits, type_scores(db, limits) if bank_on(limits) else None)
                if query_of(t[0], a) not in done and kwbank.norm_key(query_of(t[0], a)) not in keys][:n]
        for area, t in todo:
            q = query_of(t[0], area)
            if spent_month(db, now) + RUN_COST_EST > s["monthly_cap_usd"]:
                out.append(f"{q}: stopped - the monthly cap is reached")
                break
            try:
                p = parse(call(client, key, request_body(t[1], area, blocked, model=str(s.get("model") or MODEL),
                                                         tool_type=str(s.get("tool_type") or TOOL_TYPE))))
            except BilledUnknown as e:
                record(0, RUN_COST_EST, f"probe, estimated ({e}): {q}"[:200])
                out.append(f"{q}: ERROR {e} (recorded ${RUN_COST_EST:.2f}, estimated)")
                break
            except (WebSearchOff, RuntimeError, httpx.HTTPError, ValueError) as e:
                out.append(f"{q}: ERROR {e}")
                break
            record(p["searches"], cost_of(p), f"probe: {q}"[:200])
            kept, dropped = guard(p)
            keep_doms = {norm_domain(s_) for _n, s_ in kept}
            out.append(f"{q}: {p['searches']} searches, ${cost_of(p):.3f} (recorded), {len(p['urls'])} result URLs, "
                       f"firms returned {len(p['firms'])}, website in results {len(kept)}, dropped {dropped}"
                       + (f", search errors {p['errors']}" if p["errors"] else ""))
            for name, web in p["firms"]:
                site = homepage(web if "://" in web else "https://" + web.strip("/")) or web
                d = norm_domain(site) or ""
                flags = ("in results" if d in keep_doms else "NOT in results") + \
                    ("" if d not in known else ", already known") + (", blocked site" if site_blocked(d) else "") + \
                    (", EMAIL/PHONE IN THE MODEL'S NAME" if _PERSONAL.search(name or "") else "")
                out.append(f"  - {site[:60]:60} {flags}  (model's name, never stored: {' '.join(name.split())[:50]})")
    finally:
        if own:
            client.close()
    return out


def _spend_writer(db_path):
    """A write connection for the probe's spend rows only (REVIEW1 B4); None when the database can't be written."""
    import sqlite3
    try:
        con = sqlite3.connect(str(db_path), timeout=30)
        con.execute("BEGIN IMMEDIATE")
        con.execute("ROLLBACK")
    except sqlite3.Error:
        return None

    def record(units: int, usd: float, note: str) -> None:
        with con:
            con.execute("INSERT INTO spend(provider, units, cost_usd, note) VALUES (?,?,?,?)",
                        (PROVIDER, int(units), float(usd), note))
    return record


def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys as _sys
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.claude_search",
                                 description="The Claude web-search finder's runs, spend and gate (read-only); "
                                             "--probe makes n paid runs, stores no firm, records their cost.")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--n", type=int, default=3)
    a = ap.parse_args(argv)
    if not (a.report or a.probe):
        ap.error("give --report or --probe (no firm is ever stored; --probe records its cost in spend)")
    from ..audit import RODB
    from ..config import load_settings
    from ..limits import Limits
    st = load_settings()
    db = RODB(st.db_path)
    limits = Limits(st.limits_path)
    now = datetime.now(timezone.utc)
    lines = report_lines(db, limits, now) if a.report else []
    if a.probe:
        lines += probe(db, limits, _FileTunables(st), st.llm_key, max(1, min(a.n, 5)),
                       record=_spend_writer(st.db_path))
    for line in lines:
        print(line)
    _sys.stdout.flush()
    return 0


class _FileTunables:
    """The tunables file's values (areas), read-only, for the probe."""

    def __init__(self, st):
        import yaml
        path = getattr(st, "tunable_path", None)
        try:
            self.data = yaml.safe_load(open(path)) if path else {}
        except Exception:                                        # noqa: BLE001
            self.data = {}

    def get(self, *keys, default=None):
        cur = self.data
        for k in keys:
            if not isinstance(cur, dict) or k not in cur:
                return default
            cur = cur[k]
        return cur


if __name__ == "__main__":
    import sys
    sys.exit(main())
