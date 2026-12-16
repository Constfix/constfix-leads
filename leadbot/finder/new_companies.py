"""Companies incorporated in the last few days (agent 8's idea #4, docs/IDEAS_LEADS.md): free, with our key.

Companies House advanced search, incorporated_from = today - DAYS, every SIC code we target (98000 included), all
of the UK in one query, then only registered offices in our postcode areas and names that pass the same rules as
the bulk file (ch_bulk.keep). Each kept company goes into the ch_bulk queue with FRESH extra score, so the website
finder reaches it first in its group; a new block company (98000) adds a new block to its care-of agent
(agents.py ranks that agent up). New firms have no contractor list yet. Runs every 6 hours (find lane).
"""
from __future__ import annotations

import json
from datetime import timedelta

import httpx

from . import ch_bulk
from . import companies_house as chm

DAYS = 3                 # look back this far (the index can lag a day; rows already queued are skipped)
PAGE = 500
MAX_PAGES = 6
FRESH = 3                # extra queue score: new companies go first in their group


def _row(it: dict) -> dict:
    """API item -> a bulk-file style row for ch_bulk.keep()."""
    addr = it.get("registered_office_address") or {}
    sics = (it.get("sic_codes") or [])[:4]
    row = {"CompanyName": it.get("company_name") or "", "CompanyNumber": it.get("company_number") or "",
           "CompanyStatus": "Active" if (it.get("company_status") or "active") == "active" else "Other",
           "RegAddress.PostCode": addr.get("postal_code") or "", "RegAddress.PostTown": addr.get("locality") or "",
           "RegAddress.CareOf": chm.care_of(addr) or "",
           "RegAddress.AddressLine1": addr.get("address_line_1") or "",
           "RegAddress.AddressLine2": addr.get("address_line_2") or "",
           "CompanyCategory": it.get("company_type") or "", "IncorporationDate": it.get("date_of_creation") or ""}
    for i, code in enumerate(sics, 1):
        row[f"SICCode.SicText_{i}"] = str(code)
    return row


def run(ctx, days: int = DAYS, only=None) -> dict:
    """only: query just these SIC codes (ENH1 gap.backfill: one query per code, so a 3-week look-back never runs past
    the paging); the rows are still filtered with every code we target. The regular run (every 6 h) stays as before."""
    out = {"seen": 0, "queued": 0, "blocks": 0, "pages": 0}
    if ctx.paused or not ctx.settings.companies_house_key:
        return out
    ch_bulk.ensure_table(ctx)
    codes = ch_bulk.wanted_codes()
    today = ctx.now().date()
    params = {"sic_codes": ",".join(sorted(only or codes)),
              "incorporated_from": (today - timedelta(days=days)).isoformat(),
              "incorporated_to": today.isoformat(), "company_status": "active", "size": PAGE}
    start = 0
    for _ in range(MAX_PAGES):
        try:
            r = ctx.fetcher.client.get(chm.API + "/advanced-search/companies", params={**params, "start_index": start},
                                       auth=(ctx.settings.companies_house_key, ""), timeout=httpx.Timeout(30.0))
        except httpx.HTTPError as e:
            ctx.db.log_event("source_error", source="new_companies", data={"error": type(e).__name__})
            break
        if r.status_code == 404:
            break
        if r.status_code != 200:
            ctx.db.log_event("source_error", source="new_companies", data={"status": r.status_code})
            break
        out["pages"] += 1
        items = r.json().get("items") or []
        for it in items:
            out["seen"] += 1
            rec = ch_bulk.keep(_row(it), codes, today)
            if not rec or not rec["company_no"]:
                continue
            cur = ctx.db.execute(
                "INSERT OR IGNORE INTO ch_bulk(company_no, name, name_norm, sic, segment, postcode, area, post_town, "
                "care_of, category, incorporated, score, snapshot) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,NULL)",
                (rec["company_no"], rec["name"], rec["name_norm"], rec["sic"], rec["segment"], rec["postcode"],
                 rec["area"], rec["post_town"], rec["care_of"], rec["category"], rec["incorporated"],
                 rec["score"] + FRESH))
            if cur.rowcount:
                out["queued"] += 1
                out["blocks"] += rec["sic"] == chm.RMC
        if len(items) < PAGE:
            break
        start += len(items)
    if only is None:
        ctx.db.kv_set("new_companies_last", json.dumps({"at": ctx.now().isoformat(), **out}))
        ctx.db.log_event("new_companies", source="new_companies", data=out)
    return out
