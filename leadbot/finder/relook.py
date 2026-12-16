"""LEAD3 16 Dec - RE-LOOK-UP pass (built OFF): register / ICO / agent rows the website finder looked up before and
got no site from are looked up once more with TODAY's finder - the wide domain list (guess.candidates_wide, 5
fetches, 12 s) and the existing proofs only (company number, registered postcode + name, full name, officer
postcode; the F1 'full-name domain' proof only while F1's own switch is on) - and WITHOUT the remembered
dead-domain / DNS answers that turned them away (guess.LookupPool fresh=True; the per-host gap still holds).

Why (diag lead3-r-10 / r-11, 300 random 'looked up, no site' rows of 68320 / 68310 / 68209, release 5): today's
finder found a site for 13 of them (4%) with the standard shapes and 20 (7%) with the wide ones.

Order: finder/slug_rerun.py's tiers (R1 round 8: big agents, ICO, 68310, young 68209, 68320 with a sector word,
finders' codes, ...), then every other looked-up row without a site (never 98000), young first. Each row once (table
slug_tries, kinds 'relook:<kind>'). Finds go through Store.add with the row's own source (dedupe, exclusions,
do-not-contact) and then the normal checker; their 'found' event carries the proof and 'relook_tier'.

Switch + caps: limits finder.relook {enabled (default false), rows_per_day, rows_per_run}.
Read-only: `leadbot finder.relook --report` (pool / tried / added per tier) and `--measure --n 20` (n random rows
per tier looked up the same way, nothing stored) - run --measure before switching it on."""
from __future__ import annotations

import time
from collections import Counter
from datetime import date

from .store import Store

PREFIX = "relook:"
DEFAULTS = {"enabled": False, "rows_per_day": 1500, "rows_per_run": 150}


def _cands():
    from .guess import candidates_wide
    return candidates_wide


MODE = {"prefix": PREFIX, "rest": True, "ico_late": True, "word": "looked up again", "tier_key": "relook_tier",
        "event": "ch_relook_run",
        "needs_slug_form": False, "fresh": True, "candidates_for": _cands}


def settings(limits) -> dict:
    try:
        got = dict(limits.get("finder", "relook", default={}) or {})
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


def tried_today(db) -> int:
    if not db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='slug_tries'"):
        return 0
    return int(db.scalar("SELECT COUNT(*) FROM slug_tries WHERE kind LIKE ? AND tried_at >= date('now')",
                         (PREFIX + "%",), 0) or 0)


def run(ctx, store: Store, max_new: int, workers: int = 16) -> list[int]:
    """One bounded pass while limits finder.relook.enabled: at most rows_per_run rows, rows_per_day a (UTC) day."""
    from . import slug_rerun
    s = settings(ctx.limits)
    if not s["enabled"] or max_new <= 0:
        return []
    slug_rerun.ensure(ctx)
    n = min(s["rows_per_run"], s["rows_per_day"] - tried_today(ctx.db))
    if n <= 0:
        return []
    return slug_rerun.run_pass(ctx, store, max_new, workers, MODE, n)


# ---------------------------------------------------------------- read-only
def report_lines(db, limits, today: date) -> list[str]:
    from .slug_rerun import REST_TIER, _BULK_BASE, _has, bulk_tiers, rest_tier
    s = settings(limits)
    have = _has(db, "slug_tries")
    out = [f"Re-look-up pass (LEAD3): enabled={s['enabled']}, {s['rows_per_run']} rows a run, {s['rows_per_day']} a "
           f"day; tried today {tried_today(db)}."]

    def tried(kind, ref_sql, extra=""):
        return (f"EXISTS (SELECT 1 FROM slug_tries t WHERE t.kind='{PREFIX}{kind}' AND t.ref={ref_sql}{extra})"
                if have else "0")
    from .slug_rerun import ICO_RESULTS, MIN_BLOCKS, _AGENTS, _ICO
    rows = []
    if _has(db, "ch_agents", "relink") and _has(db, "ch_agents", "merged_into"):
        rows.append(("T1 agents 3+ blocks", "agent", "a.key", _AGENTS, (MIN_BLOCKS,)))
    if _has(db, "ico_orgs"):
        rows.append(("T2 ICO", "ico", "o.ref", _ICO, ICO_RESULTS))
    if _has(db, "ch_bulk"):
        for tier, where, _o in bulk_tiers(today):
            rows.append((tier, "bulk", "b.company_no", _BULK_BASE + where, ()))
        _t, rest_where, _o = rest_tier(today)
        rows.append((REST_TIER, "bulk", "b.company_no", _BULK_BASE + rest_where, ()))
    done: dict = {}
    if have:                                # tried / added from the pass's own record (a found agent / ICO row
        for r in db.all("SELECT tier, COUNT(*) n, SUM(firm_id IS NOT NULL) f FROM slug_tries WHERE kind LIKE ? "
                        "GROUP BY tier", (PREFIX + "%",)):               # leaves its pool once it has a firm)
            done[r["tier"]] = (int(r["n"] or 0), int(r["f"] or 0))
    for tier, kind, ref, frm, params in rows:
        r = db.one(f"SELECT COUNT(*), SUM(NOT {tried(kind, ref)}) " + frm, params)
        n, left = (int(r[0] or 0), int(r[1] or 0)) if r else (0, 0)
        t, f = done.get(tier, (0, 0))
        out.append(f"  {tier:52} left {left:6,}  tried {t:6,}  added/linked {f:4,}" +
                   (f"  ({f / t:.1%} of tried)" if t else ""))
    if have:
        for r in db.all("SELECT result, COUNT(*) n FROM slug_tries WHERE kind LIKE ? GROUP BY 1 ORDER BY 2 DESC "
                        "LIMIT 8", (PREFIX + "%",)):
            out.append(f"    {r['n']:6}  {r['result']}")
    return out


def sample(db, today: date, per_tier: int) -> list[tuple[str, str, str, object]]:
    """per_tier random untried rows of every tier (the measure's rows)."""
    from .slug_rerun import ICO_RESULTS, MIN_BLOCKS, _AGENTS, _BULK_BASE, _ICO, _has, bulk_tiers
    out: list = []
    if _has(db, "ch_agents", "relink") and _has(db, "ch_agents", "merged_into"):
        out += [("T1 agents 3+ blocks", "agent", r["key"], r)
                for r in db.all("SELECT a.* " + _AGENTS + " ORDER BY random() LIMIT ?", (MIN_BLOCKS, per_tier))]
    if _has(db, "ico_orgs"):
        out += [("T2 ICO", "ico", r["ref"], r)
                for r in db.all("SELECT o.* " + _ICO + " ORDER BY random() LIMIT ?", (*ICO_RESULTS, per_tier))]
    if _has(db, "ch_bulk"):
        from .slug_rerun import rest_tier
        for tier, where, _o in bulk_tiers(today) + [rest_tier(today)]:
            out += [(tier, "bulk", r["company_no"], r)
                    for r in db.all("SELECT b.* " + _BULK_BASE + where + " ORDER BY random() LIMIT ?", (per_tier,))]
    return out


def measure(db, client, ua: str, today: date, per_tier: int, look=None, workers: int = 8) -> list[str]:
    """Read-only: per_tier random rows of every tier looked up the way the pass would (wide shapes, existing proofs,
    no remembered dead domains; no officer look-ups, no F1 proof) - the hit rate per tier and the sites. Nothing is
    stored, no cache written."""
    from concurrent.futures import ThreadPoolExecutor

    from . import guess as G
    from .slug_rerun import alts_of, item_of
    rows = sample(db, today, per_tier)
    if not rows:
        return ["nothing in the re-look-up pool"]
    offices = None
    if any(k == "agent" for _t, k, _r, _x in rows):
        from .agent_relink import office_postcodes
        offices = office_postcodes(db)
    cache = G.LookupCache()
    redirects: list = []                     # release 7's redirect rule: name proofs refused (watch item 3)
    # every database read here, in this thread (a read-only sqlite connection can't be used from the workers)
    items = [(tier, *item_of(db, kind, row, offices), tuple(alts_of(kind, row))) for tier, kind, _ref, row in rows]

    def one(x):
        tier, name, no, pc, _town, alts = x
        t0 = time.monotonic()
        tr: list = []
        try:
            g = (look or G.guess)(client, ua, name, no, pc, alt_names=alts, cache=cache, trace=tr,
                                  candidates_for=G.candidates_wide, max_fetches=G.WIDE_FETCHES,
                                  deadline_s=G.WIDE_DEADLINE_S)
        except Exception as e:                                   # noqa: BLE001
            g = G.Guess(None, 0, time.monotonic() - t0, f"error ({type(e).__name__})")
        redirects.extend((t.get("dom") or "", str(t.get("result"))) for t in tr
                         if "redirects to" in str(t.get("result")) and "not enough" in str(t.get("result")))
        return tier, name, g

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        res = list(pool.map(one, items))
    by: dict = {}
    for tier, _name, g in res:
        n, hit = by.get(tier, (0, 0))
        by[tier] = (n + 1, hit + (1 if g.site else 0))
    total, hits = len(res), sum(1 for _t, _n, g in res if g.site)
    out = [f"Re-look-up measure (read-only, nothing stored): {total} rows, {per_tier} random a tier; today's finder "
           f"(wide shapes, existing proofs, no remembered dead domains) found a site for {hits} ({hits / total:.1%})."]
    for tier, (n, h) in by.items():
        out.append(f"  {tier:42} {h:3} of {n:3} ({h / n:.0%})")
    out.append("  why the others ended: " + ", ".join(f"{k} {v}" for k, v in Counter(
        g.reason for _t, _n, g in res if not g.site).most_common(6)))
    from .store import main_label
    same = [(d, r) for d, r in redirects
            if main_label(d) == main_label(r.split("redirects to ", 1)[1].split(":", 1)[0].strip())]
    out.append(f"  name proofs refused because the site redirects to another domain: {len(redirects)} "
               f"(same name, other ending - e.g. .co.uk -> .com: {len(same)})")
    out += [f"    {d} -> {r.split('redirects to ', 1)[1].split(':', 1)[0]}" for d, r in same[:10]]
    out.append("Sites found (proof) - the checker still proves each one before anything is sent:")
    out += [f"  {tier.split()[0]:3} {name[:46]:46} {g.site} ({g.proof})" for tier, name, g in res if g.site]
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys as _sys
    from datetime import datetime
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.relook",
                                 description="Read-only: the re-look-up pass's pool / progress, or a measure.")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--measure", action="store_true")
    ap.add_argument("--n", type=int, default=20, help="random rows per tier for --measure")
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
        lines += measure(db, client, USER_AGENT, today, max(1, min(a.n, 30)))
    for line in lines:
        print(line)
    _sys.stdout.flush()
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
