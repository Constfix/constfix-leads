"""OpenStreetMap (free, open data, ODbL): estate / letting agents and property-management offices with a website.

One Overpass API query per map tile (London and the towns within about an hour), at most a couple per run and a
few dozen a day, with an honest user agent. The answer is kept on disk for CACHE_DAYS and worked through with a
cursor, so a tile is fetched once and its firms are added over as many runs as it takes. Big brands (tagged
brand:wikidata) are skipped: chains are never targets. Every firm still goes through the checker.
NEEDS LIVE CHECK: Overpass endpoint reachable from the server, answer sizes, share of agents with a website tag.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import httpx

from . import keywords
from .store import Store, homepage, site_blocked

# Public Overpass servers, tried in turn (the main one refuses busy clients with 429/504; mirrors share the load).
OVERPASS = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter",
            "https://overpass.private.coffee/api/interpreter"]
CACHE_DAYS = 30
# Tiles over London and the commuter belt (south, west, north, east), 0.2 deg lat x 0.3 deg lon.
SOUTH, NORTH, WEST, EAST = 51.15, 51.85, -0.95, 0.55
TAGS = [("shop", "estate_agent"), ("office", "estate_agent"), ("office", "property_management"),
        ("office", "housing_association"), ("office", "letting_agent")]


def tiles() -> list[tuple[str, tuple[float, float, float, float]]]:
    out = []
    lat = SOUTH
    while lat < NORTH - 1e-9:
        lon = WEST
        while lon < EAST - 1e-9:
            b = (round(lat, 2), round(lon, 2), round(min(lat + 0.2, NORTH), 2), round(min(lon + 0.3, EAST), 2))
            out.append((f"osm:{b[0]:.2f},{b[1]:.2f}", b))
            lon += 0.3
        lat += 0.2
    return out


def query(bbox: tuple[float, float, float, float]) -> str:
    s, w, n, e = bbox
    parts = "".join(f'nwr["{k}"="{v}"]({s},{w},{n},{e});' for k, v in TAGS)
    return f"[out:json][timeout:90];({parts});out tags center;"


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
    if store.halt or not store.take("osm_queries"):
        return None
    from ..http import USER_AGENT
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json",
               "Content-Type": "application/x-www-form-urlencoded"}
    r = None
    for url in OVERPASS:
        try:
            r = ctx.fetcher.client.post(url, data={"data": query(bbox)}, headers=headers,
                                        timeout=httpx.Timeout(120.0, connect=15.0))
        except httpx.HTTPError as e:
            ctx.db.log_event("source_error", source="osm", data={"endpoint": url, "error": type(e).__name__,
                                                                 "msg": str(e)[:200]})
            r = None
            continue
        if r.status_code == 200 and "json" in r.headers.get("content-type", "json"):
            break
        ctx.db.log_event("source_error", source="osm", data={"endpoint": url, "status": r.status_code,
                                                             "body": r.text[:200]})
        r = None
    if r is None:
        store.dead.add("osm_queries")              # every server refused or failed: try again next run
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


def discover(ctx, store: Store, max_new: int) -> list[int]:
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
