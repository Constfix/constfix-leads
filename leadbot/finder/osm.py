"""OpenStreetMap (free, open data, ODbL): estate / letting agents and property-management offices with a website.

One Overpass API query per map tile (London and the towns within about an hour), one query per run and at most
a few dozen a day, with an honest user agent. Most tiles are fetched in the night window (02:00-06:00 UK, when
Overpass is quiet) by prefetch_job(); in the day at most DAY_QUERIES live queries. Before each query the server's /api/status is checked for a free
slot; 429/502/503/504 and Overpass's own XHTML error pages (sent with HTTP 200) are logged with their message,
Retry-After is respected, and after a refusal everywhere the source rests for an hour (kv osm_next_try). The answer is kept on disk for CACHE_DAYS and worked through with a
cursor, so a tile is fetched once and its firms are added over as many runs as it takes. Big brands (tagged
brand:wikidata) are skipped: chains are never targets. Every firm still goes through the checker.
NEEDS LIVE CHECK: Overpass endpoint reachable from the server, answer sizes, share of agents with a website tag.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from . import keywords
from .store import Store, homepage, site_blocked

# Public Overpass servers, tried in turn (the main one refuses busy clients with 429/504; kumi shares the load).
# private.coffee dropped 15 Dec: 'runtime error: open64: 2 No such file or directory /opt/osm/db//osm3s_osm_base'.
OVERPASS = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter"]
# Overpass is quiet at night: most tiles are fetched 02:00-06:00 UK by prefetch_job(); in the day only a few.
NIGHT = (2, 6)
DAY_QUERIES = 4
CACHE_DAYS = 30
PAUSE_S = 5.0            # between two requests to Overpass servers
BACKOFF_MIN = 60         # after every server refused: rest this long
QUERY_TIMEOUT_S = 60
# Tiles over London and the commuter belt (south, west, north, east), 0.1 deg lat x 0.15 deg lon (small answers).
SOUTH, NORTH, WEST, EAST = 51.15, 51.85, -0.95, 0.55
TILE_LAT, TILE_LON = 0.1, 0.15
TAGS = [("shop", "estate_agent"), ("office", "estate_agent"), ("office", "property_management"),
        ("office", "housing_association"), ("office", "letting_agent")]


def tiles() -> list[tuple[str, tuple[float, float, float, float]]]:
    out = []
    lat = SOUTH
    while lat < NORTH - 1e-9:
        lon = WEST
        while lon < EAST - 1e-9:
            b = (round(lat, 2), round(lon, 2), round(min(lat + TILE_LAT, NORTH), 2),
                 round(min(lon + TILE_LON, EAST), 2))
            out.append((f"osm:{b[0]:.2f},{b[1]:.2f}", b))
            lon += TILE_LON
        lat += TILE_LAT
    return out


def query(bbox: tuple[float, float, float, float]) -> str:
    s, w, n, e = bbox
    parts = "".join(f'nwr["{k}"="{v}"]({s},{w},{n},{e});' for k, v in TAGS)
    return f"[out:json][timeout:{QUERY_TIMEOUT_S}];({parts});out tags center;"


def overpass_error(text: str) -> str | None:
    """Overpass reports errors as an XHTML page (often with HTTP 200): '<p><strong>Error</strong>: runtime
    error: ...</p>'. Returns the message, or None if this isn't such a page."""
    head = (text or "")[:600].lower()
    if "<?xml" not in head and "<html" not in head and "<!doctype html" not in head:
        return None
    found = re.findall(r"(?is)<strong[^>]*>\s*error\s*</strong>\s*:?\s*(.*?)</p>", text)
    msg = " | ".join(" ".join(re.sub(r"<[^>]+>", " ", x).split()) for x in found)
    return (msg or "XHTML page without an error message")[:300]


def slot_wait(client: httpx.Client, url: str) -> int:
    """Seconds until this server has a free slot for us (0 = now, or status unknown)."""
    status = url.rsplit("/api/", 1)[0] + "/api/status"
    try:
        r = client.get(status, timeout=httpx.Timeout(10.0))
    except httpx.HTTPError:
        return 0
    if r.status_code != 200:
        return 0
    m = re.search(r"(\d+) slots? available now", r.text)
    if m and int(m.group(1)) > 0:
        return 0
    waits = [int(x) for x in re.findall(r"in (\d+) seconds", r.text)]
    return min(waits) if waits else 0


def _now():
    return datetime.now(timezone.utc)


def night(ctx) -> bool:
    return NIGHT[0] <= ctx.now().hour < NIGHT[1]


def _day_quota_left(ctx) -> bool:
    """Outside the night window only DAY_QUERIES live queries a day."""
    if night(ctx):
        return True
    return int(ctx.db.kv_get(f"osm_day_used:{ctx.now().date()}", "0") or 0) < DAY_QUERIES


def _count_day_query(ctx) -> None:
    if not night(ctx):
        k = f"osm_day_used:{ctx.now().date()}"
        ctx.db.kv_set(k, str(int(ctx.db.kv_get(k, "0") or 0) + 1))


def resting(ctx) -> bool:
    nxt = ctx.db.kv_get("osm_next_try")
    return bool(nxt) and nxt > _now().isoformat()


def _cache(ctx, tile: str) -> Path:
    name = tile.replace(":", "_").replace(",", "_") + ".json"
    for d in (Path(ctx.settings.data_dir) / "osm", Path(ctx.fetcher.cache_dir) / "osm"):
        try:
            d.mkdir(parents=True, exist_ok=True)
            probe = d / ".w"
            probe.write_text("1")
            return d / name
        except OSError:
            continue
    raise OSError("no writable folder for the OpenStreetMap cache")


def _fetch(ctx, store: Store, tile: str, bbox) -> list[dict] | None:
    cp = _cache(ctx, tile)
    if cp.exists() and time.time() - cp.stat().st_mtime < CACHE_DAYS * 86400:
        return json.loads(cp.read_text())
    if store.halt or resting(ctx) or not _day_quota_left(ctx) or not store.take("osm_queries"):
        return None
    _count_day_query(ctx)
    from ..http import USER_AGENT
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    client = ctx.fetcher.client
    r, rest_s = None, BACKOFF_MIN * 60
    for i, url in enumerate(OVERPASS):
        if i:
            time.sleep(PAUSE_S)                 # one request at a time, with a pause
        wait = slot_wait(client, url)
        if wait > 30:
            ctx.db.log_event("source_error", source="osm", data={"endpoint": url, "error": "no free slot",
                                                                 "wait_s": wait})
            continue
        if wait:
            time.sleep(wait)
        try:
            resp = client.post(url, data={"data": query(bbox)}, headers=headers,
                               timeout=httpx.Timeout(QUERY_TIMEOUT_S + 30.0, connect=15.0))
        except httpx.HTTPError as e:
            ctx.db.log_event("source_error", source="osm", data={"endpoint": url, "error": type(e).__name__,
                                                                 "msg": str(e)[:200]})
            continue
        err = overpass_error(resp.text) if resp.status_code == 200 else None
        if resp.status_code == 200 and not err:
            r = resp
            break
        retry = resp.headers.get("Retry-After", "")
        if retry.isdigit():
            rest_s = max(rest_s, int(retry))
        ctx.db.log_event("source_error", source="osm", data={
            "endpoint": url, "status": resp.status_code,
            "error": err or overpass_error(resp.text) or resp.text[:200], "retry_after": retry or None})
    if r is None:
        # every server refused or failed: rest, then try again later today
        ctx.db.kv_set("osm_next_try", (_now() + timedelta(seconds=rest_s)).isoformat())
        store.dead.add("osm_queries")
        return None
    try:
        data = r.json()
    except ValueError:
        ctx.db.log_event("source_error", source="osm", data={"error": "not JSON", "body": r.text[:200]})
        return None
    els = [e for e in (data.get("elements") or []) if (e.get("tags") or {}).get("name")]
    els.sort(key=lambda e: (e.get("type", ""), e.get("id", 0)))
    cp.write_text(json.dumps(els))
    return els


def prefetch_job(ctx) -> dict | None:
    """Scheduler entry (find lane, every 15 min): in the night window, fetch the next tile that has no fresh copy
    on disk (one per call), whatever the pipeline target says. Discovery then works from the saved tiles."""
    if not _enabled(ctx):
        return None                             # OFF: see OFF_REASON (robots.txt disallows /api/)
    if not night(ctx) or resting(ctx):
        return None
    store = Store(ctx)
    for tile, bbox in tiles():
        cp = _cache(ctx, tile)
        if cp.exists() and time.time() - cp.stat().st_mtime < CACHE_DAYS * 86400:
            continue
        els = _fetch(ctx, store, tile, bbox)
        out = {"tile": tile, "elements": None if els is None else len(els)}
        ctx.db.log_event("osm_prefetch", source="osm", data=out)
        return out
    return {"tile": None, "elements": 0}           # every tile is fresh


def website_of(tags: dict) -> str | None:
    for k in ("website", "contact:website", "url", "operator:website"):
        v = (tags.get(k) or "").strip().split(";")[0].strip()
        if v:
            return homepage(v if "://" in v else "https://" + v)
    return None


def firm_type(tags: dict) -> str:
    if tags.get("office") == "property_management":
        return "property management (OpenStreetMap)"
    if tags.get("office") == "housing_association":
        return "housing association (OpenStreetMap)"
    return "estate / letting agent (OpenStreetMap)"


# Lead 16 Dec (research R1 round 9): overpass-api.de/robots.txt has 'User-agent: *' / 'Disallow: /api/', and this
# source posted to /api/interpreter without a robots check. Ray's rule: obey robots.txt. Live it gave 22 firms, 0
# form-capable. OFF unless limits finder.osm_enabled is true (it is not, and must not be while robots disallows).
OFF_REASON = "OpenStreetMap Overpass robots.txt disallows /api/ (Ray's robots rule) - source off"


def _enabled(ctx) -> bool:
    try:
        return bool(ctx.limits.get("finder", "osm_enabled", default=False))
    except Exception:                          # noqa: BLE001 - no limits: off
        return False


def discover(ctx, store: Store, max_new: int) -> list[int]:
    if not _enabled(ctx):
        return []                               # OFF: see OFF_REASON
    ids: list[int] = []
    for tile, bbox in tiles():
        if len(ids) >= max_new or store.halt:
            break
        kw_id = keywords.ensure(ctx, tile, "osm", "core", f"{bbox[0]},{bbox[1]}")
        if ctx.db.one("SELECT 1 FROM keywords WHERE id=? AND (retired=1 OR weight<=0 OR last_run >= datetime('now', ?))",
                      (kw_id, f"-{keywords.COOLDOWN_DAYS} days")):
            continue                # done in the last 14 days
        els = _fetch(ctx, store, tile, bbox)
        if els is None:
            if "osm_queries" in store.dead or not store.can("osm_queries"):
                break
            continue
        cur_key = f"osm_cursor:{tile}"
        pos = int(ctx.db.kv_get(cur_key, "0") or 0)
        new = 0
        while pos < len(els) and len(ids) < max_new and not store.halt:
            tags = els[pos].get("tags") or {}
            pos += 1
            site = website_of(tags)
            if not site or tags.get("brand:wikidata") or tags.get("disused:shop") or site_blocked(
                    site.split("/")[2].removeprefix("www.")):
                continue
            fid = store.add(name=tags["name"], website=site, source="osm", keyword=tile, segment="core",
                            firm_type=firm_type(tags), area=tags.get("addr:city") or tags.get("addr:suburb"),
                            postcode=tags.get("addr:postcode"))
            if fid:
                ids.append(fid)
                new += 1
        if pos >= len(els):
            ctx.db.kv_set(cur_key, "0")
            keywords.mark_run(ctx, kw_id, new)          # tile done: 14-day cooldown
        else:
            ctx.db.kv_set(cur_key, str(pos))
            if new:
                ctx.db.execute("UPDATE keywords SET found=found+? WHERE id=?", (new, kw_id))
    return ids
