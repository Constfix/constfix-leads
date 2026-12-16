"""SafeAgent (ex-NALS) member agents as a firm source (IMP6, 16 Dec; board BACKLOG 'SafeAgent', evidence diag
20261216-bug1-dir3). SafeAgent members are letting / managing agents - Ray's core target.

safeagents.co.uk/find-an-agent/ is a WordPress store locator: the map page asks
  /wp-admin/admin-ajax.php?action=store_search&lat=..&lng=..&max_results=..&search_radius=..
and gets the member agents near that point as JSON (name, address, postcode, website ...). We ask the same public
endpoint, the same way the page does, for points across London + about an hour, through the polite fetcher (robots.txt,
honest user agent 'ConstFixLeadBot/1.0', per-host delay, cache). The site sits behind Cloudflare's bot check: a refusal
(HTTP 403 / 429 / challenge page) ends the source for 30 days and is logged - never another identity, header, browser,
proxy or challenge solving.
Only what a lead needs is kept: the agency's name, postcode and website. Emails / phone numbers / people in the JSON
are never stored. Members outside London + ~1 h (guess.OUR_AREAS) are dropped while reading.
Each member -> its own website (the listing's link, else the free website finder with the same proof rules) ->
Store.add(source='directory:safeagent') -> the normal checker (PECR, area, DNC, CAPTCHA ...). ENH1's yield report
counts it as dir:safeagent.

Terms: robots.txt is checked on every request (fetcher). The site's terms are read by the read-only probe and must be
read by a person before switching on: tunables finder.safeagent (default OFF).
    python -m leadbot.finder.safeagent --probe     (read-only: robots, terms lines about automated use, one search)
    python -m leadbot.finder.safeagent --report    (read-only: what the source has found)
Job 'safeagent' (find lane, every 6 h): up to `finder.safeagent_calls_per_run` (30) searches, then lookups. The full
sweep is repeated at most every 28 days; a point that returns the maximum is split into 4 nearer points (depth <= 2).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import date, timedelta
from urllib.parse import urlencode

from . import guess, keywords
from .store import Store, homepage

BASE = "https://safeagents.co.uk"
PAGE = BASE + "/find-an-agent/"
AJAX = BASE + "/wp-admin/admin-ajax.php"
SOURCE = "directory:safeagent"
FIRM_TYPE = "letting agent (SafeAgent member)"
RADIUS = 10                    # the page's own radius choice ('radius=10'); miles or km, the grid covers either
MAX_RESULTS = 100              # the page's own maximum ('results=100'); a full answer splits the point
LAT0, LAT1, LAT_STEP = 51.12, 51.96, 0.12      # London + ~1 h (Crawley / Tunbridge Wells .. Hitchin / Luton)
LNG0, LNG1, LNG_STEP = -1.02, 0.78, 0.18       # (Reading .. Southend)
MAX_DEPTH = 2
SWEEP_DAYS = 28
CALLS_PER_RUN = 30
BLOCK_DAYS = 30
BATCH = 24
PC_RE = re.compile(r"^\s*([A-Z]{1,2})\d[A-Z\d]?\s*\d[A-Z]{2}\s*$", re.I)
TERMS_WORDS = re.compile(r"(?i)scrap|automat|robot|crawl|spider|harvest|extract|data min|bulk|reproduc|copy|"
                         r"commercial use|re-?use|database")

SCHEMA = """
CREATE TABLE IF NOT EXISTS safeagent_members (
  sid TEXT PRIMARY KEY,            -- the locator's own id
  name TEXT NOT NULL,
  legal_name TEXT,                 -- the locator's 'fax' field holds a company name for some members
  postcode TEXT,
  area TEXT,
  url TEXT,
  first_seen TEXT,
  last_seen TEXT,
  state TEXT NOT NULL DEFAULT 'new',   -- new | done
  result TEXT,
  firm_id INTEGER,
  done_at TEXT
);
CREATE TABLE IF NOT EXISTS safeagent_points (
  key TEXT PRIMARY KEY,            -- 'lat,lng,depth'
  lat REAL, lng REAL, depth INTEGER,
  sweep TEXT,                      -- sweep start date it belongs to
  done INTEGER NOT NULL DEFAULT 0,
  found INTEGER, kept INTEGER, at TEXT
);
"""


def ensure_tables(ctx) -> None:
    ctx.db.executescript(SCHEMA)


def _tun(ctx, key: str, default):
    try:
        return ctx.tunables.get("finder", key, default=default)
    except Exception:                                    # noqa: BLE001
        return default


def enabled(ctx) -> bool:
    """Off until a person has read the probe (robots + the site's terms): tunables finder.safeagent: true."""
    v = _tun(ctx, "safeagent", False)
    return v is True or str(v).lower() in ("true", "on", "1", "yes")


# ---------------------------------------------------------------- the search points
def grid() -> list[tuple[float, float]]:
    out = []
    lat = LAT0
    while lat <= LAT1 + 1e-9:
        lng = LNG0
        while lng <= LNG1 + 1e-9:
            out.append((round(lat, 4), round(lng, 4)))
            lng += LNG_STEP
        lat += LAT_STEP
    return out


def children(lat: float, lng: float, depth: int) -> list[tuple[float, float]]:
    """Four nearer points for a search that came back full (the locator gives the nearest MAX_RESULTS only)."""
    dl, dg = LAT_STEP / 2 ** (depth + 2), LNG_STEP / 2 ** (depth + 2)
    return [(round(lat + a * dl, 4), round(lng + b * dg, 4)) for a in (-1, 1) for b in (-1, 1)]


def search_url(lat: float, lng: float) -> str:
    return AJAX + "?" + urlencode({"action": "store_search", "lat": lat, "lng": lng, "max_results": MAX_RESULTS,
                                   "search_radius": RADIUS, "search": "", "statistics": ""})


def _key(lat, lng, depth) -> str:
    return f"{lat:.4f},{lng:.4f},{depth}"


def start_sweep(ctx, today: date) -> str | None:
    """A new sweep (all grid points) when none is running and the last one started SWEEP_DAYS+ ago."""
    cur = ctx.db.kv_get("safeagent_sweep")
    if cur and ctx.db.scalar("SELECT COUNT(*) FROM safeagent_points WHERE sweep=? AND done=0", (cur,), default=0):
        return cur
    if cur:
        try:
            if (today - date.fromisoformat(cur)).days < SWEEP_DAYS:
                return None
        except ValueError:
            pass
    sweep = today.isoformat()
    with ctx.db.transaction():
        for lat, lng in grid():
            ctx.db.execute("INSERT OR REPLACE INTO safeagent_points(key, lat, lng, depth, sweep, done) "
                           "VALUES (?,?,?,?,?,0)", (_key(lat, lng, 0), lat, lng, 0, sweep))
    ctx.db.kv_set("safeagent_sweep", sweep)
    return sweep


# ---------------------------------------------------------------- reading one answer
def members_of(text: str) -> list[dict]:
    """The locator's JSON -> [{sid, name, legal_name, postcode, url}]. Contact details / people are not read."""
    try:
        data = json.loads(text or "")
    except ValueError:
        raise ValueError("not the store locator's JSON") from None
    if not isinstance(data, list):
        raise ValueError("not the store locator's JSON (no list)")
    out = []
    for it in data:
        if not isinstance(it, dict):
            continue
        name = " ".join(str(it.get("store") or "").split())
        name = re.sub(r"&#0?38;|&amp;", "&", name)
        pc = " ".join(str(it.get("zip") or "").upper().split())
        sid = str(it.get("id") or "").strip()
        if not name or not sid:
            continue
        legal = " ".join(str(it.get("fax") or "").split())
        legal = legal if re.search(r"(?i)\b(ltd|limited|llp|plc)\b", legal) else None
        url = str(it.get("url") or "").strip() or None
        out.append({"sid": sid[:20], "name": name[:200], "legal_name": legal, "postcode": pc or None,
                    "url": url if url and url.lower().startswith("http") else None})
    return out


def area_of(pc: str | None) -> str | None:
    m = PC_RE.match(pc or "")
    return m.group(1).upper() if m else None


def _blocked_until(ctx) -> str | None:
    until = ctx.db.kv_get("safeagent_blocked_until")
    return until if until and until > ctx.now().date().isoformat() else None


def crawl(ctx, calls: int) -> dict:
    """Up to `calls` searches of the running sweep. A refusal stops the source for BLOCK_DAYS (logged)."""
    ensure_tables(ctx)
    stats = {"calls": 0, "found": 0, "kept": 0, "new": 0}
    today = ctx.now().date()
    if _blocked_until(ctx):
        stats["stopped"] = "refused earlier - waiting"
        return stats
    sweep = start_sweep(ctx, today)
    if not sweep:
        return stats
    for _ in range(max(0, calls)):
        p = ctx.db.one("SELECT * FROM safeagent_points WHERE sweep=? AND done=0 ORDER BY depth, lat, lng LIMIT 1",
                       (sweep,))
        if p is None:
            break
        page = ctx.fetcher.get(search_url(p["lat"], p["lng"]))
        stats["calls"] += 1
        if page.blocked or page.status in (401, 403, 429) or page.error == "robots.txt disallows":
            why = page.error or page.block_why or f"HTTP {page.status}"
            ctx.db.kv_set("safeagent_blocked_until", (today + timedelta(days=BLOCK_DAYS)).isoformat())
            ctx.db.log_event("source_error", source="safeagent",
                             data={"error": f"refused ({why}) - stopped for {BLOCK_DAYS} days, no retry around it"})
            stats["stopped"] = why
            break
        if page.status != 200:
            ctx.db.log_event("source_error", source="safeagent", data={"error": f"HTTP {page.status}",
                                                                        "point": p["key"]})
            stats["stopped"] = f"HTTP {page.status}"
            break
        try:
            found = members_of(page.text)
        except ValueError as e:
            ctx.db.log_event("source_error", source="safeagent", data={"error": str(e), "point": p["key"]})
            stats["stopped"] = str(e)
            break
        kept = 0
        stamp = today.isoformat()
        with ctx.db.transaction():
            for m in found:
                a = area_of(m["postcode"])
                if a not in guess.OUR_AREAS:
                    continue
                kept += 1
                if not ctx.db.one("SELECT 1 FROM safeagent_members WHERE sid=?", (m["sid"],)):
                    stats["new"] += 1
                ctx.db.execute(
                    "INSERT INTO safeagent_members(sid, name, legal_name, postcode, area, url, first_seen, last_seen) "
                    "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(sid) DO UPDATE SET name=excluded.name, "
                    "legal_name=excluded.legal_name, postcode=excluded.postcode, area=excluded.area, url=excluded.url, "
                    "last_seen=excluded.last_seen", (m["sid"], m["name"], m["legal_name"], m["postcode"], a, m["url"],
                                                     stamp, stamp))
            ctx.db.execute("UPDATE safeagent_points SET done=1, found=?, kept=?, at=datetime('now') WHERE key=?",
                           (len(found), kept, p["key"]))
            if len(found) >= MAX_RESULTS and p["depth"] < MAX_DEPTH:
                for lat, lng in children(p["lat"], p["lng"], p["depth"]):
                    ctx.db.execute("INSERT OR IGNORE INTO safeagent_points(key, lat, lng, depth, sweep, done) "
                                   "VALUES (?,?,?,?,?,0)", (_key(lat, lng, p["depth"] + 1), lat, lng,
                                                             p["depth"] + 1, sweep))
        stats["found"] += len(found)
        stats["kept"] += kept
    ctx.db.log_event("safeagent_crawl", source="safeagent", data=stats)
    return stats


# ---------------------------------------------------------------- website + store
def _done(ctx, sid: str, result: str, firm_id: int | None = None) -> None:
    ctx.db.execute("UPDATE safeagent_members SET state='done', result=?, firm_id=COALESCE(?, firm_id), "
                   "done_at=datetime('now') WHERE sid=?", (result, firm_id, sid))


def discover(ctx, store: Store, max_new: int, budget_s: float = 300.0) -> tuple[list[int], dict]:
    ensure_tables(ctx)
    t0 = time.monotonic()
    workers = int(_tun(ctx, "guess_workers", 8) or 8)
    ids: list[int] = []
    stats = {"looked_at": 0, "listing_site": 0, "guessed": 0, "added": 0}
    def add(r, site, how, proof) -> None:
        area = r["area"]
        kw = f"safeagent:{area}"
        kw_id = keywords.ensure(ctx, kw, SOURCE, "core", area)
        fid = store.add(name=r["legal_name"] or r["name"], website=site, source=SOURCE, keyword=kw, segment="core",
                        firm_type=FIRM_TYPE, postcode=r["postcode"],
                        evidence={"listing": "SafeAgent find-an-agent", "how": how, "proof": proof})
        if fid:
            ids.append(fid)
            stats["added"] += 1
            ctx.db.execute("UPDATE keywords SET found=found+1 WHERE id=?", (kw_id,))
            _done(ctx, r["sid"], "added as a firm (checker next)", fid)
        else:
            _done(ctx, r["sid"], "website already known / in contact history / duplicate name")

    def result(r, g) -> None:           # one finished website lookup (caller's thread)
        flying.discard(r["sid"])
        if not g.site:
            _done(ctx, r["sid"], f"no website found ({g.reason})")
            return
        if (g.hints or {}).get("captcha"):
            _done(ctx, r["sid"], "website loads a CAPTCHA everywhere")
            return
        stats["guessed"] += 1
        add(r, g.site, g.reason, g.proof)

    # LEAD3 16 Dec: a rolling pool - each lookup starts as soon as a worker is free and its result is added as it
    # arrives (no batch waiting for its slowest site); never more in flight than firms still wanted (max_new)
    pool = guess.LookupPool(ctx, workers)
    flying: set = set()                 # members being looked up (still 'new' in the table until their result)
    try:
        stop = False
        while not stop and len(ids) < max_new and not store.halt and time.monotonic() - t0 < budget_s:
            rows = [r for r in ctx.db.all("SELECT * FROM safeagent_members WHERE state='new' ORDER BY first_seen, "
                                          "sid LIMIT ?", (BATCH + len(flying),)) if r["sid"] not in flying][:BATCH]
            if not rows:
                break
            for r in rows:
                stats["looked_at"] += 1
                names = [r["name"]] + ([r["legal_name"]] if r["legal_name"] else [])
                if any(store.name_blocked(n) for n in names):
                    _done(ctx, r["sid"], "name on the do-not-contact / client / chain list")
                    continue
                if store.known_name(r["name"]):
                    _done(ctx, r["sid"], "already a firm we know (same name)")
                    continue
                if r["url"] and homepage(r["url"]):
                    stats["listing_site"] += 1
                    add(r, homepage(r["url"]), "listing link", None)
                    continue
                if not pool.room(lambda: max_new - len(ids), result):
                    stop = True
                    break
                flying.add(r["sid"])
                pool.start((r["legal_name"] or r["name"], None, r["postcode"],
                            [r["name"]] if r["legal_name"] else []), r)
        pool.drain(result)
    finally:
        pool.close()
    stats["lookups_peak"] = pool.peak
    stats["seconds"] = round(time.monotonic() - t0, 1)
    stats["left"] = ctx.db.scalar("SELECT COUNT(*) FROM safeagent_members WHERE state='new'", default=0)
    ctx.db.log_event("safeagent_run", source="safeagent", data=stats)
    return ids, stats


def pending(ctx) -> bool:
    """SOURCE1 16 Dec: switched on and never swept, or the running sweep still has points (not refused), or members
    wait for a website lookup -> the job runs every 30 min instead of 6 h (main._safeagent_urgent). Live: switched on
    with release-1521 at 11:29 UTC, but its last (switched-off) run was 09:39, so nothing would have run before 15:39,
    and the 88-point sweep at 30 searches a run would take ~1 day."""
    if not enabled(ctx):
        return False
    if _blocked_until(ctx):
        return bool(ctx.db.scalar("SELECT COUNT(*) FROM safeagent_members WHERE state='new'", default=0)) \
            if ctx.db.one("SELECT 1 FROM sqlite_master WHERE name='safeagent_members'") else False
    sweep = ctx.db.kv_get("safeagent_sweep")
    if not sweep:
        return True
    try:
        return bool(ctx.db.scalar("SELECT COUNT(*) FROM safeagent_points WHERE sweep=? AND done=0", (sweep,),
                                  default=0)
                    or ctx.db.scalar("SELECT COUNT(*) FROM safeagent_members WHERE state='new'", default=0))
    except Exception:                                    # noqa: BLE001 - tables not created yet
        return True


def run(ctx, max_new: int = 80) -> dict:
    out: dict = {"enabled": enabled(ctx)}
    if ctx.paused or not out["enabled"]:
        return out
    try:
        out["crawl"] = crawl(ctx, int(_tun(ctx, "safeagent_calls_per_run", CALLS_PER_RUN) or CALLS_PER_RUN))
    except Exception as e:                               # a failed search never stops the lookups
        ctx.db.log_event("source_error", source="safeagent", data={"error": type(e).__name__, "msg": str(e)[:200]})
    _, out["lookups"] = discover(ctx, Store(ctx), max_new)
    return out


# ---------------------------------------------------------------- read-only probe + report
def probe(ctx, out=print) -> int:
    """robots.txt for the endpoint, the terms page's lines about automated use, one search for central London.
    Nothing is stored (the fetcher's page cache aside)."""
    f = ctx.fetcher
    out(f"robots.txt allows the search endpoint: {f.allowed(search_url(51.5074, -0.1278))}")
    home = f.get(BASE + "/")
    out(f"home page: status {home.status} blocked={home.blocked} why={home.block_why} error={home.error}")
    links = sorted(set(re.findall(r'href="([^"]*(?:terms|conditions|legal|privacy|cookie)[^"]*)"', home.text or "",
                                  re.I)))
    out("legal links on the home page: " + (", ".join(links[:8]) or "none"))
    for link in [x for x in links if re.search(r"(?i)terms|conditions|legal", x)][:2]:
        url = link if link.startswith("http") else BASE + "/" + link.lstrip("/")
        pg = f.get(url)
        out(f"{url}: status {pg.status} blocked={pg.blocked}")
        text = re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", pg.text or ""))
        for s in re.split(r"(?<=[.!?])\s+", " ".join(text.split())):
            if TERMS_WORDS.search(s):
                out("  terms: " + s[:300])
    pg = f.get(search_url(51.5074, -0.1278), use_cache=False)
    out(f"search (central London): status {pg.status} blocked={pg.blocked} why={pg.block_why} error={pg.error}")
    if pg.ok:
        try:
            ms = members_of(pg.text)
        except ValueError as e:
            out(f"  not the expected JSON: {e}")
            return 1
        inside = [m for m in ms if area_of(m["postcode"]) in guess.OUR_AREAS]
        out(f"  {len(ms)} members returned, {len(inside)} in our area, {sum(1 for m in ms if m['url'])} with a "
            f"website link; fields: {sorted(json.loads(pg.text)[0].keys()) if ms else '-'}")
        for m in inside[:15]:
            out(f"  {m['name']} | {m['postcode']} | {m['url'] or '-'}")
    return 0


def report(db) -> str:
    lines = ["SafeAgent member agents (London + ~1 h)"]
    try:
        lines.append(f"Sweep: {db.kv_get('safeagent_sweep') or 'none yet'}; refused until: "
                     f"{db.kv_get('safeagent_blocked_until') or '-'}")
        pts = db.one("SELECT COUNT(*) n, SUM(done) d, SUM(found) f, SUM(kept) k FROM safeagent_points WHERE sweep=?",
                     (db.kv_get("safeagent_sweep"),))
        if pts and pts["n"]:
            lines.append(f"Points: {pts['d'] or 0}/{pts['n']} searched, {pts['f'] or 0} answers, {pts['k'] or 0} in area")
        by = db.all("SELECT state, COUNT(*) n FROM safeagent_members GROUP BY state")
        lines.append("Members: " + (" · ".join(f"{r['state']} {r['n']}" for r in by) or "none"))
        for r in db.all("SELECT result, COUNT(*) n FROM safeagent_members WHERE result IS NOT NULL GROUP BY result "
                        "ORDER BY n DESC LIMIT 8"):
            lines.append(f"  {r['result']}: {r['n']}")
        st = db.all("SELECT status, COUNT(*) n FROM firms WHERE source=? GROUP BY status ORDER BY n DESC", (SOURCE,))
        lines.append("Firms added: " + (" · ".join(f"{r['status']} {r['n']}" for r in st) or "none"))
    except Exception:                                    # noqa: BLE001 - tables not created yet
        lines.append("Nothing yet")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.safeagent",
                                 description="Read-only: SafeAgent source probe / report.")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--probe", action="store_true", help="robots, terms lines, one search (nothing stored)")
    a = ap.parse_args(argv)
    if a.probe:
        from ..context import build_context
        return probe(build_context())
    from ..audit import RODB
    from ..config import load_settings
    print(report(RODB(load_settings().db_path)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
