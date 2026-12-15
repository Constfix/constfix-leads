"""Google Places API (New) Text Search: discovery only.

Enterprise SKU (websiteUri in the field mask): 1,000 free requests/month, then $35 / 1,000, billed per request.
Google caching rules: we keep only the place_id; the domain comes from websiteUri and everything else is later
read from the firm's own website. displayName is stored only as a placeholder name (flagged in the event) until
the checker replaces it from the site / Companies House. formattedAddress and types are not stored.
"""
from __future__ import annotations

import httpx

from . import keywords
from .store import Store

API = "https://places.googleapis.com/v1/places:searchText"
FIELD_MASK = ("places.id,places.displayName,places.formattedAddress,places.websiteUri,places.types,"
              "places.businessStatus")


def search(ctx, store: Store, q: str) -> list[dict] | None:
    key = ctx.settings.places_key
    if not key or store.halt or not ctx.budget.can_spend("places") or not store.take("places"):
        return None
    try:
        r = ctx.fetcher.client.post(API, json={"textQuery": q, "regionCode": "GB", "pageSize": 20},
                                    headers={"X-Goog-Api-Key": key, "X-Goog-FieldMask": FIELD_MASK})
    except httpx.HTTPError as e:
        ctx.db.log_event("source_error", source="places", data={"error": type(e).__name__})
        return []
    if r.status_code != 200:
        if r.status_code in (400, 401, 403, 429):
            store.dead.add("places")
        ctx.db.log_event("source_error", source="places", data={"status": r.status_code})
        return None if "places" in store.dead else []
    ctx.budget.record("places", 1, note="searchText")
    return r.json().get("places") or []


def discover(ctx, store: Store, max_new: int) -> list[int]:
    ids: list[int] = []
    for kw in keywords.pick(ctx, "places", store.caps["places"]):
        if len(ids) >= max_new:
            break
        places = search(ctx, store, kw["query"])
        if places is None:
            break
        new = 0
        for p in places:
            if len(ids) >= max_new or not p.get("websiteUri"):
                continue
            if p.get("businessStatus") not in (None, "OPERATIONAL"):
                continue
            fid = store.add(name=(p.get("displayName") or {}).get("text") or "", website=p["websiteUri"],
                            source="places", keyword=kw["query"], segment=kw["segment"],
                            firm_type=keywords.firm_type_of(kw["query"], kw["area"]), area=kw["area"],
                            place_id=p.get("id"), name_placeholder=True)
            if fid:
                ids.append(fid)
                new += 1
        keywords.mark_run(ctx, kw["id"], new)
    return ids
