"""Read-only: why do most name-passing Companies House companies get no website, and would wider domain shapes help?
(BUG1 16 Dec, coordinator: only ~2% of looked-up companies get a site.)

    python -m leadbot.finder.guess_sample [--sic 68320] [--n 50] [--seed 1]

Takes up to --n register companies (ch_bulk) of that SIC code that were looked up and got no website, and looks each
up again twice, the way the finder does (DNS, robots.txt, at most a few polite GETs, honest user agent; the site is
taken only with proof: company number, registered postcode + a name word, or the full name):
  before - today's candidates() (13 shapes, 3 fetches, 8 s);
  after  - candidates_wide() (up to 30 shapes, 5 fetches, 12 s);
  officers - the same plus officer_proof (a current officer's postcode + every name word on the page; one Companies
           House call per company that has a page naming it without other proof).
Prints why each lookup ended (no candidate / nothing resolves / robots.txt / no answer / parked / another firm's
site / names the firm but no proof) and the before / after hit rate. Nothing is stored (database read-only, no
guess cache written).
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import guess as G



def sample(db, sic: str, n: int, seed: int) -> list[dict]:
    rows = db.all("SELECT company_no, name, postcode, prev_names FROM ch_bulk WHERE sic=? AND state='done' "
                  "AND site IS NULL AND skipped IS NULL ORDER BY random() LIMIT ?", (sic, max(1, min(int(n), 50))))
    return [dict(r) for r in rows]


def sample_slug(db, sic: str, n: int) -> list[dict]:
    """LEAD3 F1 measuring: rows the F1 re-run would try - looked up, no site, a sector word in the name and a
    full-name form (finder/slug_rerun.py's pool for this code)."""
    from .slug_rerun import _sector
    rows = db.all("SELECT b.company_no, b.name, b.postcode, b.prev_names FROM ch_bulk b WHERE b.sic=? AND "
                  "b.state='done' AND b.site IS NULL AND b.skipped IS NULL AND " + _sector() +
                  " ORDER BY random() LIMIT ?", (sic, max(1, min(int(n), 50)) * 4))
    return [dict(r) for r in rows if G.slug_forms(r["name"])][:max(1, min(int(n), 50))]


def run_slug_only(db, client, ua: str, sic: str, n: int, ch_search, workers: int = 8, look=None,
                  rows: list[dict] | None = None) -> str:
    """F1 spot-check material: only the F1 re-run's lookup (full-name domains, every proof + the strict 'slug' one)
    on rows of its pool, and each 'slug' match with what its pages show, for a person to judge RIGHT / WRONG /
    UNSURE (R1 round 8). Read-only, nothing stored."""
    import json
    rows = rows if rows is not None else sample_slug(db, sic, n)
    if not rows:
        return f"no {sic} rows in the F1 pool"

    def one(r):
        tr: list = []
        alts = tuple(json.loads(r["prev_names"]) if r.get("prev_names") else ())
        try:
            g = (look or G.guess)(client, ua, r["name"], r["company_no"], r["postcode"], alt_names=alts, trace=tr,
                                  candidates_for=G.slug_candidates, slug=G.SlugCheck(None, search=ch_search))
        except Exception as e:                       # noqa: BLE001
            g = G.Guess(None, 0, 0.0, f"error ({type(e).__name__})")
        return r, g, tr

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        res = list(pool.map(one, rows))
    slug = [(r, g, tr) for r, g, tr in res if g.site and g.proof == "slug"]
    other = [(r, g) for r, g, _tr in res if g.site and g.proof != "slug"]
    lines = [f"F1 spot-check sample: {len(rows)} SIC {sic} rows of the F1 pool (looked up before, no site, sector word "
             "in the name); full-name domains only. Read-only, nothing stored.",
             f"  'slug' (F1) matches: {len(slug)} ({len(slug) / len(rows):.0%}); found by an existing proof: "
             f"{len(other)}"]
    for r, g, tr in slug:
        ev = next((t.get("evidence") for t in tr if t.get("result") == "full-name domain (slug)"), {}) or {}
        lines.append(f"  MATCH {r['name'][:50]} ({r['company_no']}, registered {r.get('postcode') or '?'}) -> "
                     f"{g.site}")
        lines.append(f"        site postcodes {ev.get('postcodes') or '-'}; London landline "
                     f"{'yes' if ev.get('landline') else 'no'}; company numbers {ev.get('company_numbers') or '-'}; "
                     f"legal lines {ev.get('legal_lines') or '-'}")
    for r, g in other:
        lines.append(f"  existing proof ({g.proof}): {r['name'][:50]} -> {g.site}")
    c = Counter(str(t.get("result"))[6:] for _r, _g, tr in res for t in tr
                if str(t.get("result", "")).startswith("slug: "))
    if c:
        lines.append("  why other named sites failed the F1 proof:")
        lines += [f"    {v:3}  {k}" for k, v in c.most_common()]
    return "\n".join(lines)


def why(trace: list[dict], g) -> str:
    """One plain reason for a lookup that found nothing."""
    if g.site:
        return f"found ({g.proof})"
    steps = {t["step"] for t in trace}
    cand = next((t for t in trace if t["step"] == "candidates"), {})
    if not cand.get("n") and not cand.get("alt"):
        return "no candidate domains"
    dns = next((t for t in trace if t["step"] == "dns"), {})
    if not dns.get("fetching"):
        return "no candidate domain resolves"
    results = [t.get("result", "") for t in trace if t["step"] == "fetch"]
    for r in ("names the firm, no proof", "parked / for sale", "another firm's site"):
        if r in results:
            return r
    if "time box" in steps:
        return "time box"
    if any(r == "robots.txt refuses" for r in results):
        return "robots.txt refuses"
    return "no answer / HTTP error" if results else "nothing fetched"


def run(db, client, ua: str, sic: str = "68320", n: int = 50, seed: int = 1, workers: int = 8,
        look=None, officers=None, ch_search=None) -> str:
    """officers: company number -> current officers' postcodes (one Companies House call); with it a third pass
    ('officers') adds officer_proof to the wide shapes. ch_search: name -> Companies House search records; with it a
    'slug' pass (LEAD3 F1) adds the strict full-name-domain proof - measured here read-only, whatever
    guess.FIXFLAGS 'slug_proof' says - and lists every site it would take, for a person to spot-check."""
    rows = sample(db, sic, n, seed)
    if not rows:
        return f"no looked-up {sic} companies without a website"
    import json

    def one(r):
        alts = tuple(json.loads(r["prev_names"]) if r.get("prev_names") else ())
        out = {}
        wide = {"candidates_for": G.candidates_wide, "max_fetches": G.WIDE_FETCHES, "deadline_s": G.WIDE_DEADLINE_S}
        modes = [("before", {}), ("after", wide)]
        if officers is not None:
            modes.append(("officers", {**wide, "officer_postcodes": lambda no=r["company_no"]: officers(no)}))
        if ch_search is not None:
            modes.append(("slug", {**wide, "slug": G.SlugCheck(None, search=ch_search)}))
        for mode, kw in modes:
            tr: list = []
            try:
                g = (look or G.guess)(client, ua, r["name"], r["company_no"], r["postcode"], alt_names=alts,
                                      trace=tr, **kw)
            except Exception as e:                       # noqa: BLE001 - one odd site never stops the sample
                g = G.Guess(None, 0, 0.0, f"error ({type(e).__name__})")
            out[mode] = (g, tr)
        return r, out

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        res = list(pool.map(one, rows))
    lines = [f"Website lookups again for {len(rows)} SIC {sic} companies that got no site (read-only, nothing stored)"]
    totals = {}
    modes = ("before", "after") + (("officers",) if officers is not None else ()) + \
        (("slug",) if ch_search is not None else ())
    for mode in modes:
        c = Counter(why(o[mode][1], o[mode][0]) for _r, o in res)
        hits = sum(1 for _r, o in res if o[mode][0].site)
        totals[mode] = hits
        lines.append(f"{mode}: {hits} of {len(rows)} found a site ({hits / len(rows):.0%})")
        for k, v in c.most_common():
            lines.append(f"    {v:3}  {k}")
    lines.append("Per company (before -> after; resolving candidates):")
    for r, o in res:
        b, a = o["before"], o.get("officers") or o["after"]
        dns = next((t.get("resolving") for t in a[1] if t["step"] == "dns"), []) or []
        lines.append(f"  {r['name'][:46]:46} {why(b[1], b[0])[:28]:28} -> {why(a[1], a[0])[:28]:28}"
                     f" {a[0].site or ''} {' '.join(dns[:4])}")
    gain = totals["after"] - totals["before"]
    lines.append(f"Wider shapes: {gain:+d} site(s) on {len(rows)} ({gain / len(rows):+.0%} of lookups)")
    if "officers" in totals:
        g2 = totals["officers"] - totals["after"]
        lines.append(f"Officer postcode proof on top: {g2:+d} site(s) on {len(rows)} ({g2 / len(rows):+.0%} of lookups)")
        lines.append("Sites found (proof):")
        lines += [f"  {r['name'][:46]:46} {o['officers'][0].site} ({o['officers'][0].proof})"
                  for r, o in res if o["officers"][0].site]
    if "slug" in totals:
        base = totals.get("officers", totals["after"])
        g3 = totals["slug"] - base
        lines.append(f"Full-name domain proof (slug, F1) on top: {g3:+d} site(s) on {len(rows)} "
                     f"({g3 / len(rows):+.0%} of lookups). SPOT-CHECK each before switching guess.FIXFLAGS 'slug_proof' on:")
        lines += [f"  {r['name'][:46]:46} {r['company_no']} {o['slug'][0].site}"
                  for r, o in res if o["slug"][0].site and o["slug"][0].proof == "slug"]
        lines.append("Why the others stopped (slug pass, firms whose site names them):")
        c = Counter(str(t.get("result"))[6:] for _r, o in res for t in o["slug"][1]
                    if str(t.get("result", "")).startswith("slug: "))
        lines += [f"    {v:3}  {k}" for k, v in c.most_common()]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.guess_sample",
                                 description="Read-only: why name-passing companies get no website; before / after.")
    ap.add_argument("--sic", default="68320")
    ap.add_argument("--n", type=int, default=50)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--db", help="database path (default: the bot's)")
    ap.add_argument("--slug-only", action="store_true",
                    help="LEAD3 F1 spot-check: only the F1 re-run's lookup on its pool, each match with its evidence")
    a = ap.parse_args(argv)
    import httpx

    from ..audit import RODB
    from ..config import load_settings
    from ..http import USER_AGENT
    st = load_settings()
    db = RODB(Path(a.db) if a.db else st.db_path)
    client = httpx.Client(headers={"User-Agent": USER_AGENT, "Accept-Language": "en-GB,en;q=0.8"},
                          follow_redirects=True, timeout=20.0)
    def officers(no: str) -> set:
        r = client.get(f"https://api.company-information.service.gov.uk/company/{no}/officers",
                       params={"items_per_page": 50}, auth=(st.companies_house_key, ""))
        if r.status_code != 200:
            return set()
        return {((i.get("address") or {}).get("postal_code") or "").upper().strip()
                for i in r.json().get("items", []) or [] if not i.get("resigned_on")} - {""}

    def search(name: str) -> list[dict]:
        r = client.get("https://api.company-information.service.gov.uk/search/companies",
                       params={"q": name, "items_per_page": 20}, auth=(st.companies_house_key, ""))
        if r.status_code != 200:
            return []
        return [{"name": i.get("title"), "number": i.get("company_number"), "status": i.get("company_status")}
                for i in r.json().get("items", []) or []]

    if a.slug_only:
        if not st.companies_house_key:
            print("F1 needs the Companies House key (its 'exactly one company' check)")
            return 0
        print(run_slug_only(db, client, USER_AGENT, a.sic, a.n, search))
        return 0
    print(run(db, client, USER_AGENT, a.sic, a.n, a.seed,
              officers=officers if st.companies_house_key else None,
              ch_search=search if st.companies_house_key else None))
    return 0


if __name__ == "__main__":
    sys.exit(main())
