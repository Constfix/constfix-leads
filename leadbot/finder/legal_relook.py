"""LEAD3 16 Dec - R2 round 9 card A: the Companies House agents we never found a website for, looked up once more
WITH their legal pages (built OFF; the lead switches it on after the --measure).

Pool (R2 round 9, live: ~1,647 core rows): register rows looked up before without a site whose name is a strong
agent name (block / property / estate management, lettings, leasehold, managing agent, estate agent), incorporated
2+ years ago, no holding / SPV-looking name (holding, investment, nominee, developments, capital, freehold, RTM,
residents, digits). Order: 68310, 68320, then the 68209 extension; then the broad agent-word rows of 68310 / 68320.

Lookup: today's finder (wide shapes, no remembered dead domains) with guess(legal_pages=True, 15 s): when a home page
names the firm without proof, up to 3 of its OWN footer links (privacy / terms / about / legal / contact; same
registrable domain; robots honoured) are read. ONLY the company number or the registered name + registered postcode
is accepted in this pass, wherever it is found (strict UK postcode in visible text, no foreign country domains, no
holding-company name matches, redirects need that proof on the final site - release 7's rules). Each row once
(slug_tries kinds 'legal:<kind>'); finds go through Store.add (source ch_bulk) and the checker.

Switch + caps: limits finder.legal_relook {enabled: false, rows_per_day, rows_per_run}.
Read-only: `leadbot finder.legal_relook --measure --n 50` (n rows of the pool, best tiers first, looked up the same
way; nothing stored) and `--report`."""
from __future__ import annotations

import re
import time
from collections import Counter
from datetime import date

from .store import Store

PREFIX = "legal:"
DEFAULTS = {"enabled": False, "rows_per_day": 300, "rows_per_run": 100}
MIN_AGE_YEARS = 2
STRONG = re.compile(r"(?i)\b(?:block|property|estates?)\s+management\b|\blettings?\b|\bleasehold\b|"
                    r"\bmanaging\s+agents?\b|\bestate\s+agents?\b")
BROAD = re.compile(r"(?i)\bmanagement\b|\blettings?\b|\bestates?\b|\bresidential\b|\bblock\b|\bleasehold\b|"
                   r"\bproperty\s+(?:services|management)\b|\bhomes\b|\bsurveyors?\b")
SPV = re.compile(r"(?i)\bholding|\binvestment|\bnominee|\bdevelopments?\b|\bcapital\b|\bfreehold\b|\brtm\b|"
                 r"\bresidents?\b|\d")
TIERS = (("L1 68310 strong, 2+ years", "68310", STRONG), ("L2 68320 strong, 2+ years", "68320", STRONG),
         ("L3 68209 strong, 2+ years", "68209", STRONG), ("L4 68310 broad, 2+ years", "68310", BROAD),
         ("L5 68320 broad, 2+ years", "68320", BROAD))
_LIKE = ("MANAGEMENT", "LETTING", "ESTATE", "RESIDENTIAL", "BLOCK", "LEASEHOLD", "HOMES", "SURVEYOR", "AGENT")


def _cands():
    from .guess import candidates_wide
    return candidates_wide


def _extra() -> dict:
    from .guess import LEGAL_DEADLINE_S, WIDE_FETCHES
    return {"legal_pages": True, "deadline_s": LEGAL_DEADLINE_S, "max_fetches": WIDE_FETCHES}


def settings(limits) -> dict:
    try:
        got = dict(limits.get("finder", "legal_relook", default={}) or {})
    except Exception:                                            # noqa: BLE001
        got = {}
    out = {**DEFAULTS, **got}
    out["enabled"] = bool(out.get("enabled"))
    for k in ("rows_per_day", "rows_per_run"):
        try:
            out[k] = max(0, int(out.get(k) or 0))
        except (TypeError, ValueError):
            out[k] = DEFAULTS[k]
    return out


def aged(incorporated: str | None, today: date) -> bool:
    from .ch_bulk import inc_year
    y = inc_year(incorporated)
    return y is not None and y <= today.year - MIN_AGE_YEARS


def in_pool(row, rx, today: date) -> bool:
    name = row["name"] or ""
    return bool(rx.search(name)) and not SPV.search(name) and aged(row["incorporated"], today)


def _sql_rows(db, sic: str, prefix: str | None, limit: int, random_order: bool = False):
    like = " OR ".join(f"upper(b.name) LIKE '%{w}%'" for w in _LIKE)
    untried = (f"AND NOT EXISTS (SELECT 1 FROM slug_tries t WHERE t.kind='{prefix}bulk' AND t.ref=b.company_no) "
               if prefix is not None and db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND "
                                                "name='slug_tries'") else "")
    order = "random()" if random_order else "b.score DESC, b.company_no"
    return db.all("SELECT b.* FROM ch_bulk b WHERE b.state='done' AND b.site IS NULL AND b.skipped IS NULL AND "
                  f"b.sic=? AND ({like}) {untried}ORDER BY {order} LIMIT ?", (sic, limit))


def next_rows(db, today: date, n: int) -> list[tuple[str, str, str, object]]:
    """Up to n untried pool rows, best tier first: (tier, 'bulk', company number, row)."""
    out: list = []
    seen: set = set()
    if n <= 0 or not db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ch_bulk'"):
        return out
    for tier, sic, rx in TIERS:
        if len(out) >= n:
            break
        for r in _sql_rows(db, sic, PREFIX, 100_000):
            if len(out) >= n:
                break
            if r["company_no"] in seen or not in_pool(r, rx, today):
                continue
            seen.add(r["company_no"])
            out.append((tier, "bulk", r["company_no"], r))
    return out


MODE = {"prefix": PREFIX, "rest": False, "word": "legal-page proof", "tier_key": "legal_tier",
        "event": "legal_relook_run", "needs_slug_form": False, "fresh": True, "candidates_for": _cands,
        "hard_only": True, "rows_fn": next_rows}


def tried_today(db) -> int:
    if not db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='slug_tries'"):
        return 0
    return int(db.scalar("SELECT COUNT(*) FROM slug_tries WHERE kind LIKE ? AND tried_at >= date('now')",
                         (PREFIX + "%",), 0) or 0)


def run(ctx, store: Store, max_new: int, workers: int = 16) -> list[int]:
    """One bounded pass while limits finder.legal_relook.enabled."""
    from . import slug_rerun
    s = settings(ctx.limits)
    if not s["enabled"] or max_new <= 0:
        return []
    slug_rerun.ensure(ctx)
    n = min(s["rows_per_run"], s["rows_per_day"] - tried_today(ctx.db))
    if n <= 0:
        return []
    mode = {**MODE, "extra": _extra()}
    return slug_rerun.run_pass(ctx, store, max_new, workers, mode, n)


# ---------------------------------------------------------------- read-only
def pool_counts(db, today: date) -> list[tuple[str, int, int, int]]:
    """(tier, pool, tried, added) per tier (a row counts in its first tier only)."""
    have = db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='slug_tries'") is not None
    tries = {}
    if have:
        tries = {r["ref"]: r["firm_id"] for r in db.all("SELECT ref, firm_id FROM slug_tries WHERE kind=?",
                                                        (PREFIX + "bulk",))}
    seen: set = set()
    out = []
    for tier, sic, rx in TIERS:
        rows = [r for r in _sql_rows(db, sic, None, 1_000_000) if r["company_no"] not in seen and in_pool(r, rx, today)]
        seen |= {r["company_no"] for r in rows}
        out.append((tier, len(rows), sum(1 for r in rows if r["company_no"] in tries),
                    sum(1 for r in rows if tries.get(r["company_no"]))))
    return out


def report_lines(db, limits, today: date) -> list[str]:
    s = settings(limits)
    out = [f"Legal-page re-look (LEAD3, R2 round 9 card A): enabled={s['enabled']}, {s['rows_per_run']} rows a run, "
           f"{s['rows_per_day']} a day; tried today {tried_today(db)}. Accepts only the company number or the "
           "registered name + registered postcode."]
    for tier, n, t, a in pool_counts(db, today):
        out.append(f"  {tier:30} pool {n:6,}  tried {t:6,}  added/linked {a:4,}" + (f"  ({a / t:.1%})" if t else ""))
    return out


def measure(db, client, ua: str, today: date, n: int, look=None, workers: int = 8, tier: str | None = None
            ) -> list[str]:
    """Read-only: n pool rows (random within the tiers, best tiers first) looked up the way the pass would; sites
    by proof and where it was found, and the CAPTCHA kind of every site whose home page loads one (card B).
    Nothing stored, no cache written."""
    from concurrent.futures import ThreadPoolExecutor

    from . import guess as G
    from .slug_rerun import alts_of
    rows: list = []
    seen: set = set()
    tiers = [t for t in TIERS if not tier or t[0].split()[0] == tier.upper()] or TIERS
    for tname, sic, rx in tiers:
        if len(rows) >= n:
            break
        for r in _sql_rows(db, sic, None, max(200, n * 8), random_order=True):
            if len(rows) >= n:
                break
            if r["company_no"] not in seen and in_pool(r, rx, today):
                seen.add(r["company_no"])
                rows.append((tname, r))
    if not rows:
        return ["nothing in the legal-page re-look pool"]
    items = [(tier, r["name"], r["company_no"], r["postcode"], tuple(alts_of("bulk", r))) for tier, r in rows]
    cache = G.LookupCache()
    ex = _extra()

    def one(x):
        tier, name, no, pc, alts = x
        tr: list = []
        t0 = time.monotonic()
        try:
            g = (look or G.guess)(client, ua, name, no, pc, alt_names=alts, cache=cache, trace=tr,
                                  candidates_for=G.candidates_wide, **ex)
        except Exception as e:                                   # noqa: BLE001
            g = G.Guess(None, 0, time.monotonic() - t0, f"error ({type(e).__name__})")
        return tier, name, g, tr

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        res = list(pool.map(one, items))
    hard = [(t, nm, g) for t, nm, g, _tr in res if g.site and g.proof in G.HARD_PROOFS]
    legal = [x for x in hard if "(legal page)" in (x[2].reason or "")]
    soft = [(t, nm, g) for t, nm, g, _tr in res if g.site and g.proof not in G.HARD_PROOFS]
    caps = Counter((g.hints or {}).get("captcha_kind") or "other" for _t, _n, g in hard if (g.hints or {}).get("captcha"))
    named_no_proof = sum(1 for _t, _n, g, tr in res if not g.site and any(
        "names the firm, no proof" in str(s.get("result")) for s in tr))
    steps = Counter(re.sub(r"^\d+ own", "N own", str(s.get("result"))) for _t, _n, g, tr in res if not g.site
                    for s in tr if s.get("step") == "legal")
    out = [f"Legal-page re-look measure (read-only, nothing stored): {len(res)} pool rows "
           f"({', '.join(f'{k.split()[0]} {v}' for k, v in Counter(t for t, *_ in res).items())}).",
           f"  proven sites (company number / registered name + postcode): {len(hard)} ({len(hard) / len(res):.0%}); "
           f"of which found on a legal / about page: {len(legal)}",
           f"  sites with only a name proof (NOT taken by this pass): {len(soft)}",
           f"  still 'names the firm, no proof': {named_no_proof}",
           "  legal-page step on sites that named the firm without proof: "
           + (", ".join(f"{k} {v}" for k, v in steps.most_common(8)) or "never reached"),
           f"  proven sites whose home page loads a CAPTCHA (card B): {sum(caps.values())} - "
           + (", ".join(f"{k} {v}" for k, v in caps.items()) or "none")
           + " (kept only when finder.keep_captcha_sites is on and never a bot wall)",
           "Proven sites - the checker still checks each one before anything is sent:"]
    out += [f"  {t.split()[0]} {nm[:46]:46} {g.site} ({g.proof}; {g.reason})" for t, nm, g in hard]
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys as _sys
    from datetime import datetime
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.legal_relook",
                                 description="Read-only: the legal-page re-look's pool / progress, or a measure.")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--measure", action="store_true")
    ap.add_argument("--n", type=int, default=50, help="pool rows for --measure")
    ap.add_argument("--tier", choices=["L1", "L2", "L3", "L4", "L5"], help="--measure only this tier")
    a = ap.parse_args(argv)
    if not (a.report or a.measure):
        ap.error("give --report or --measure (this command never changes anything)")
    from ..audit import RODB
    from ..config import load_settings
    from ..context import UK
    from ..limits import Limits
    st = load_settings()
    db = RODB(st.db_path)
    today = datetime.now(UK).date()
    lines = report_lines(db, Limits(st.limits_path), today) if a.report else []
    if a.measure:
        import httpx

        from ..http import USER_AGENT
        client = httpx.Client(headers={"User-Agent": USER_AGENT, "Accept-Language": "en-GB,en;q=0.8"},
                              follow_redirects=True, timeout=20.0)
        lines += measure(db, client, USER_AGENT, today, max(1, min(a.n, 50)), tier=a.tier)
    for line in lines:
        print(line)
    _sys.stdout.flush()
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
