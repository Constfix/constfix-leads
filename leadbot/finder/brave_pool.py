"""R2 round 9 card D (lead 16 Dec): part of Brave's free daily searches on the best 'worth finding' Companies House rows.

The pool: Companies House bulk rows looked up before with no website found - the core of LEAD3's legal re-look pool
(legal_relook.TIERS L1 / L2: SIC 68310 / 68320, a strong agent name - block / property / estate management, lettings,
leasehold, managing / estate agent -, incorporated 2+ years ago, no holding / SPV / digits names), best first.
Each row once: one Brave search '"<registered name>" <registered town>'.

Brave's API terms (s.3(b)(i), LEAD3's reading, brave.py): a result is a TRANSIENT POINTER. Here the results only give
candidate DOMAINS for the normal website finder (guess.guess, legal_pages=True), which then needs the HARDENED proof on
the firm's OWN site: its company number, or its registered name + registered postcode (home page, /contact, its own
legal / about pages); never a name alone; no foreign country domain; a redirect to another domain or a page with only
non-UK contact details needs the company number; a registered-office postcode shared with another business is held
(R6). Nothing from a result is stored - no title, snippet or URL; only the proved homepage of the firm's own site,
under its Companies House name and number (Store.add, source ch_bulk), and the checker then judges it as usual
(CAPTCHA home pages follow finder.keep_captcha_sites; a bot wall is never kept).

Switch: limits finder.brave_pool_share (0 = OFF): Brave searches a day for this (a number, e.g. 30; a fraction under 1
= that share of finder.brave_per_day). While it is on and rows wait, brave.held_back keeps today's remaining share
back from keyword discovery. Read-only measure (allowlisted; spends up to --n Brave searches, records only that spend):
    python -m leadbot.finder.brave_pool --measure --n 30
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from datetime import date

from ..db import norm_domain
from . import brave, guess, legal_relook
from .store import Store, homepage, registrable, site_blocked

NOTE = "ch_pool"                 # Brave spend note (budget) and held_back's exemption
KV = "brave_pool:"               # brave_pool:<company number> = what the one look-up found
USED = "brave_pool_used:"        # brave_pool_used:<date> = searches made today
TIERS = legal_relook.TIERS[:2]   # L1 68310 strong / L2 68320 strong, 2+ years
PER_RUN = 10
MAX_DOMAINS = 6                  # candidate domains taken from one search's results
_LEGAL = re.compile(r"(?i)\b(?:limited|ltd|llp|plc)\b\.?")


def share(ctx) -> int:
    """Brave searches a day for the pool: limits finder.brave_pool_share (0 = OFF)."""
    try:
        v = float(ctx.limits.get("finder", "brave_pool_share", default=0) or 0)
    except (TypeError, ValueError, AttributeError):
        return 0
    if v <= 0:
        return 0
    if v < 1:
        try:
            daily = int((ctx.tunables.get("finder", default={}) or {}).get("brave_per_day",
                                                                            Store.DEFAULT_DAILY["brave"]))
        except (TypeError, ValueError, AttributeError):
            daily = Store.DEFAULT_DAILY["brave"]
        return int(round(daily * v))
    return int(v)


def used_today(db, day: date) -> int:
    try:
        return int(db.kv_get(f"{USED}{day}", "0") or 0)
    except (TypeError, ValueError):
        return 0


def next_rows(db, today: date, n: int) -> list:
    """Up to n pool rows not looked up here yet, best tier first (then the register's own score)."""
    out: list = []
    if n <= 0 or not db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ch_bulk'"):
        return out
    seen: set = set()
    for _tier, sic, rx in TIERS:
        for r in legal_relook._sql_rows(db, sic, None, 100_000):
            if len(out) >= n:
                return out
            if r["company_no"] in seen or not legal_relook.in_pool(r, rx, today) or db.kv_get(KV + r["company_no"]):
                continue
            seen.add(r["company_no"])
            out.append(r)
    return out


def reserve(ctx, note: str) -> int:
    """brave.held_back: today's remaining pool share is kept back from other Brave searches while rows wait (0 when
    the switch is off, for the pool's own searches, or when the share is used)."""
    if note == NOTE:
        return 0
    try:
        s = share(ctx)
        if not s:
            return 0
        today = ctx.now().date()
        left = s - used_today(ctx.db, today)
        return left if left > 0 and next_rows(ctx.db, today, 1) else 0
    except Exception:                                            # noqa: BLE001 - never stops a search
        return 0


def query_of(row) -> str:
    name = " ".join(_LEGAL.sub(" ", row["name"] or "").split()).strip(" ,.&")
    town = " ".join((row["post_town"] or "").split()).title()
    return f'"{name}" {town}'.strip()


def candidate_domains(results) -> list[str]:
    """The pointers: each result's site domain (homepage only), directories / social / data sites left out, one per
    registrable domain, at most MAX_DOMAINS. Nothing else of a result is used."""
    out: list[str] = []
    regs: set = set()
    for res in results or []:
        d = norm_domain(homepage((res or {}).get("url") or "") or "")
        if not d or site_blocked(d) or registrable(d) in regs:
            continue
        regs.add(registrable(d))
        out.append(d)
        if len(out) >= MAX_DOMAINS:
            break
    return out


def refused(trace: list) -> str:
    """Why the finder refused the candidates, from its trace: 'named' (the firm's name, no hard proof), 'foreign'
    (foreign country domain / redirect elsewhere / non-UK page), or ''."""
    steps = " ".join(str(s.get("result")) for s in trace or [])
    if "not a UK site" in steps or "redirects to" in steps or "non-UK" in steps:
        return "foreign"
    return "named" if "names the firm, no proof" in steps else ""


_REFUSED = {"foreign": "not taken: a foreign / redirected / non-UK site",
            "named": "not taken: a site names the firm, no hard proof"}


def look(ctx, store: Store, row, trace: list | None = None):
    """One pool row: one Brave search, then the hardened website proof on the candidate domains.
    -> (Guess | None when Brave can't be asked now, candidate domains, result count)."""
    results = brave.search(ctx, store, query_of(row), note=NOTE)
    if results is None:
        return None, [], 0
    doms = candidate_domains(results)
    if not doms:
        return guess.Guess(None, 0, 0.0, "no candidate site in the results"), [], len(results)
    from ..http import USER_AGENT
    g = guess.guess(ctx.fetcher.client, USER_AGENT, row["name"], row["company_no"], row["postcode"],
                    deadline_s=guess.LEGAL_DEADLINE_S, candidates_for=lambda _name: list(doms), trace=trace,
                    max_fetches=len(doms), legal_pages=True)
    if g.site and g.proof not in guess.HARD_PROOFS:              # belt and braces: never a name alone
        g = guess.Guess(None, g.tried, g.seconds, f"'{g.proof}' only - not taken")
    return g, doms, len(results)


def run(ctx, store: Store, max_new: int) -> list[int]:
    """One bounded pass while finder.brave_pool_share > 0 (ch_bulk.discover's chain). -> new firm ids."""
    from . import companies_house as chm
    from .slug_rerun import keep_captcha_sites
    s = share(ctx)
    if not s or max_new <= 0:
        return []
    today = ctx.now().date()
    used = used_today(ctx.db, today)
    ids: list[int] = []
    stats = Counter()
    for row in next_rows(ctx.db, today, min(PER_RUN, s - used)):
        if len(ids) >= max_new or store.halt or not brave.ready(ctx, store, NOTE):
            break
        tr: list = []
        g, doms, hits = look(ctx, store, row, trace=tr)
        if g is None:
            break                                                # no Brave now: this row waits
        used += 1
        ctx.db.kv_set(f"{USED}{today}", str(used))
        stats["searched"] += 1
        stats["with_results"] += 1 if hits else 0
        why = g.reason if g.site else _REFUSED.get(refused(tr), g.reason)
        if g.site and (g.hints or {}).get("captcha") and not (keep_captcha_sites(ctx) and guess.captcha_site_ok(g.hints)):
            stats["skip_captcha_site"] += 1
            why = "proved, but its home page loads a CAPTCHA (finder.keep_captcha_sites) / bot wall"
        elif g.site and guess.trades_elsewhere(g.hints):
            stats["skip_trades_elsewhere"] += 1
            why = "proved, but it works outside our areas"
        elif g.site:
            stats["proved"] += 1
            seg = row["segment"] or "core"
            fid = store.add(name=row["name"], website=g.site, source="ch_bulk",
                            keyword=f"bulk:{row['sic']} {row['area']}", segment=seg,
                            firm_type=chm.SIC.get(seg, {}).get(row["sic"]), area=row["post_town"],
                            postcode=row["postcode"], company_no=row["company_no"],
                            hints={**(g.hints or {}), "found_by": "Brave name look-up (pointer only)"},
                            evidence={"proof": g.proof, "how": g.reason, "via": "brave_pool"})
            ctx.db.execute("UPDATE ch_bulk SET site=? WHERE company_no=?", (g.site, row["company_no"]))
            if fid:
                ids.append(fid)
                stats["added"] += 1
            why = f"proved ({g.proof}): {'added' if fid else 'already known'}"
        ctx.db.kv_set(KV + row["company_no"], why[:100])
    if stats:
        ctx.db.log_event("brave_pool_run", source="brave", data={**stats, "share": s, "used_today": used})
    return ids


# ---------------------------------------------------------------- read-only measure
FORM_SIGNS = tuple(guess.FORM_HINTS)
MEASURE_BUDGET_S = 480           # the diag channel kills a command at 600 s and then returns none of its output


def measure(ctx, n: int, out=print, budget_s: float = MEASURE_BUDGET_S, clock=None) -> dict:
    """n pool rows looked up exactly as the pass would (best first, rows not looked up here yet). Nothing is stored
    except the Brave spend itself (the monthly credit and the day's allowance must stay counted). No look-up starts
    after budget_s seconds, so the report always comes back inside the diag channel's 600 s."""
    import time
    clock = clock or time.monotonic
    t0 = clock()
    today = ctx.now().date()
    store = Store(ctx)
    rows = next_rows(ctx.db, today, n)
    res = Counter()
    proved: list = []
    for row in rows:
        if clock() - t0 >= budget_s:
            out(f"Stopped at the {budget_s:.0f} s time limit after {res['searched']} of {len(rows)} searches "
                "(the rest were not searched: no Brave spend for them)")
            break
        tr: list = []
        g, doms, hits = look(ctx, store, row, trace=tr)
        if g is None:
            out(f"Brave can't be asked now (no key / budget / today's allowance used) after {res['searched']} searches")
            break
        res["searched"] += 1
        res["with_results"] += 1 if hits else 0
        res["candidate_domains"] += len(doms)
        known = [d for d in doms if ctx.db.one("SELECT 1 FROM firms WHERE domain=?", (d,))]
        res["a_candidate_already_a_firm"] += 1 if known else 0
        why = "" if g.site else refused(tr)
        res["names_the_firm_no_proof"] += 1 if why == "named" else 0
        res["foreign_or_redirect_refused"] += 1 if why == "foreign" else 0
        if g.site:
            res["proved"] += 1
            res["proved_on_legal_page"] += 1 if "(legal page)" in (g.reason or "") else 0
            h = g.hints or {}
            res["form_signs"] += 1 if any(h.get(k) for k in FORM_SIGNS) else 0
            if h.get("captcha"):
                res[f"captcha_{h.get('captcha_kind') or 'other'}"] += 1
            proved.append((row, g))
    s = share(ctx)
    out(f"Brave pool look-ups (R2 round 9 card D) - measure, nothing stored but the Brave spend. Switch "
        f"finder.brave_pool_share = {s} ({'OFF' if not s else 'on'}). Pool rows waiting: "
        f"{len(next_rows(ctx.db, today, 100_000)):,}")
    out(f"  searches {res['searched']}: with results {res['with_results']}, candidate domains {res['candidate_domains']}")
    pct = f" ({res['proved'] / res['searched']:.0%})" if res["searched"] else ""
    out(f"  proved (company number / registered name + postcode on its own site): {res['proved']}{pct}; "
        f"on a legal / about page {res['proved_on_legal_page']}")
    out(f"  form-capable signs (WordPress / form plugin on the home page): {res['form_signs']}; CAPTCHA home pages: "
        + (", ".join(f"{k[8:]} {v}" for k, v in res.items() if k.startswith("captcha_")) or "none"))
    out(f"  not taken: the firm named without proof {res['names_the_firm_no_proof']}, foreign / redirect / non-UK "
        f"{res['foreign_or_redirect_refused']}; a candidate already a firm of ours {res['a_candidate_already_a_firm']}")
    for row, g in proved:
        out(f"  {row['name'][:48]:48} {row['post_town'] or '-':14} {g.site} ({g.proof}; {g.reason})")
    return dict(res)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.brave_pool",
                                 description="Card D measure: Brave name look-ups for the 'worth finding' pool.")
    ap.add_argument("--measure", action="store_true")
    ap.add_argument("--n", type=int, default=30)
    a = ap.parse_args(argv)
    if not a.measure:
        ap.error("give --measure (stores nothing but the Brave spend)")
    from ..context import build_context
    measure(build_context(), max(1, min(a.n, 30)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
