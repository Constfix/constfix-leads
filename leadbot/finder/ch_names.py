"""Read-only: which Companies House names the name rule (guess.relevance) throws away, and why (BUG1 16 Dec;
coordinator: '70-87% of companies skipped - check that no real block / letting / property managers are thrown away').

    python -m leadbot.finder.ch_names --code 68320 [--pages 3]     # first page of up to 3 slices of that code
    python -m leadbot.finder.ch_names --kw 4463 [--start 2000]     # one slice (keyword id), from a start index

At most --pages (<= 3) advanced-search requests with our key, 0.5 s apart (Companies House allows 600 per 5 minutes);
nothing stored, database opened read-only. Prints the skip reasons with counts, every skipped name with its reason,
and the first kept names - for a person to read.
"""
from __future__ import annotations

import argparse
import sys
import time
from collections import Counter
from pathlib import Path

from . import companies_house as chm
from . import guess

MAX_PAGES = 3


def _slices(db, code: str | None, kw: int | None, n: int) -> list[dict]:
    if kw is not None:
        rows = db.all("SELECT id, query FROM keywords WHERE id=? AND source='companies_house'", (kw,))
    else:
        rows = db.all("SELECT id, query FROM keywords WHERE source='companies_house' AND query LIKE ? ORDER BY id",
                      (f"sic:{code} %",))
        if len(rows) > n:                                  # spread over the code's places / years
            step = len(rows) / n
            rows = [rows[int(i * step)] for i in range(n)]
        if not rows and code in chm.SUBCONTRACT_SIC:       # LEAD3: contractor codes have no slices (lane OFF): one
            rows = [{"id": 0, "query": f"sic:{code} London"}]   # London page to measure the name + size filter
    return [dict(r) for r in rows][:n]


def _params(query: str, start: int, size: int) -> dict | None:
    p = chm.parse_query(query)
    if not p:
        return None
    code, loc, year = p
    params = {"sic_codes": code, "location": loc, "company_status": "active", "size": size, "start_index": start}
    ctype = chm.COMPANY_TYPES.get(code, "ltd,llp,plc")
    if ctype:
        params["company_type"] = ctype
    if year:
        if year.startswith("pre"):
            params["incorporated_to"] = f"{int(year[3:]) - 1}-12-31"
        else:
            params["incorporated_from"], params["incorporated_to"] = f"{year}-01-01", f"{year}-12-31"
    return params


def report(db, get, code: str | None = None, kw: int | None = None, start: int = 0,
           pages: int = MAX_PAGES) -> str:
    """get(params) -> CH JSON (injected: tests use a fake)."""
    pages = max(1, min(int(pages), MAX_PAGES))
    slices = _slices(db, code, kw, pages)
    if not slices:
        return "no such Companies House slice"
    reasons, skipped, kept, total = Counter(), [], [], 0
    lines = [f"Companies House names: {len(slices)} slice(s), one page each (read-only, nothing stored)"]
    for s in slices:
        params = _params(s["query"], start if kw is not None else 0, chm.PAGE)
        if params is None:
            continue
        try:
            data = get(params) or {}
        except Exception as e:                                       # noqa: BLE001 - say it and go on
            lines.append(f"  {s['query']}: {type(e).__name__}")
            continue
        items = data.get("items") or []
        lines.append(f"  {s['query']} (start {params['start_index']}): {len(items)} companies of "
                     f"{data.get('hits', '?')}")
        scode = chm.parse_query(s["query"])[0]
        for it in items:
            name = it.get("company_name") or ""
            total += 1
            if scode == chm.RMC:
                agent = chm.care_of(it.get("registered_office_address") or {})
                score, why = guess.relevance(agent, chm.RMC) if agent else (0, "no care-of agent")
                name = f"{name} (c/o {agent})" if agent else name
            else:
                score, why = guess.relevance(name, scode)
            if score:
                kept.append(name)
            else:
                reasons[why] += 1
                skipped.append((why, name))
        time.sleep(0.5)
    lines.append(f"{total} companies: kept {len(kept)}, skipped {len(skipped)}"
                 + (f" ({len(skipped) / total:.0%})" if total else ""))
    for why, n in reasons.most_common():
        lines.append(f"  {n:4}  {why}")
    lines.append("Skipped names (reason | name):")
    lines += [f"  {why[:44]:44} | {name[:90]}" for why, name in sorted(skipped)]
    lines.append("Kept names (first 15):")
    lines += [f"  {n[:90]}" for n in kept[:15]]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.ch_names",
                                 description="Read-only: names the Companies House name rule skips, and why.")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--code", help="SIC code: first page of up to --pages of its slices")
    g.add_argument("--kw", type=int, help="one slice: its keyword id")
    ap.add_argument("--start", type=int, default=0, help="with --kw: start index (default 0)")
    ap.add_argument("--pages", type=int, default=MAX_PAGES, help="pages / slices read (1-3)")
    ap.add_argument("--db", help="database path (default: the bot's)")
    a = ap.parse_args(argv)
    import httpx

    from ..audit import RODB
    from ..config import load_settings
    from ..http import USER_AGENT
    st = load_settings()
    if not st.companies_house_key:
        print("no Companies House key")
        return 1
    db = RODB(Path(a.db) if a.db else st.db_path)
    client = httpx.Client(timeout=30.0, headers={"User-Agent": USER_AGENT})

    def get(params):
        r = client.get(chm.API + "/advanced-search/companies", params=params, auth=(st.companies_house_key, ""))
        if r.status_code == 404:
            return {}
        r.raise_for_status()
        return r.json()

    print(report(db, get, code=a.code, kw=a.kw, start=max(0, min(a.start, chm.MAX_RESULTS - 100)),
                 pages=a.pages))
    return 0


if __name__ == "__main__":
    sys.exit(main())
