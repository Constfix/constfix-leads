"""LEAD3 16 Dec - F1 re-run: rows the website finder looked up before without a site, tried once more on their
FULL-NAME domains only (lindsaylettings.co.uk for LINDSAY LETTINGS LTD) with the strict 'full-name domain' proof
(guess.slug_proof + guess.SlugCheck). Runs only while F1's switch is on (guess.slug_on: OFF until R1 round 8's
20-match spot-check gate passes).

Order (research R1 round 8, section 2 - best first; measured live pool ~15,000 rows):
  T1  Companies House managing agents with 3+ block companies and no site, biggest first - only once the
      lost-agents pass (agent_relink) has looked them up and found nothing (relink 'looked: no site ...');
  T2  ICO register rows whose lookup ended 'no site names the firm' or in the time box;
  T3  68310 letting agencies, then 68209 letting operators incorporated in the last 3 calendar years;
  T4  68320 with a sector word and score >= 4: young first, outer London + near ring before inner London;
  T5  finders' codes (74909, 70229, 71xxx, 74902);
  T6  the rest of 68320 with a sector word, then young 68201.
  Never 98000 (block companies, not firms); rows whose name has no full-name form (no sector word) are passed
  over without a request.
Each row is tried once (table slug_tries). Every find goes through Store.add (dedupe, exclusions, do-not-contact)
and its 'found' event carries proof 'slug', so the spot-check can select F1 finds.
Read-only measure: `leadbot finder.slug_rerun --report` (pool per tier, tried, found)."""
from __future__ import annotations

import time
from datetime import date

from . import companies_house as chm
from .store import Store, name_tokens

TABLE = """
CREATE TABLE IF NOT EXISTS slug_tries (
  kind TEXT NOT NULL,              -- agent | ico | bulk
  ref TEXT NOT NULL,               -- ch_agents.key | ico_orgs.ref | ch_bulk.company_no
  tier TEXT,
  tried_at TEXT NOT NULL DEFAULT (datetime('now')),
  result TEXT,                     -- plain words
  firm_id INTEGER,
  PRIMARY KEY (kind, ref)
);
"""
ROWS_PER_RUN = 300                 # rows handed to lookups a run (each: up to 6 full-name domains, one CH search)
BUDGET_S = 240                     # no new lookup after this many seconds in a run
MIN_BLOCKS = 3
SECTOR_SQL = ("LETTING", "LETS", "BLOCK", "MANAGEMENT", "ESTATE", "PROPERT", "RESIDENTIAL", "LIVING", "HOMES",
              "REALTY", "RENTALS", "HOUSING", "APARTMENTS")
FINDER_CODES = ("74909", "70229", "74902")          # + every 71xxx code
ICO_RESULTS = ("%no site names the firm%", "%time box%")


def ensure(ctx) -> None:
    ctx.db.executescript(TABLE)


def _young(today: date) -> str:
    """SQL: incorporated in the last 3 calendar years (2024-26 in 2026); 'dd/mm/yyyy' or 'yyyy-mm-dd'. The years are
    integers made here, never user text."""
    ys = ",".join(f"'{y}'" for y in range(today.year - 2, today.year + 1))
    return (f"(substr(COALESCE(b.incorporated,''), -4) IN ({ys}) OR "
            f"substr(COALESCE(b.incorporated,''), 1, 4) IN ({ys}))")


def _sector() -> str:
    return "(" + " OR ".join(f"upper(b.name) LIKE '%{w}%'" for w in SECTOR_SQL) + ")"


def _inner() -> str:
    from .ch_bulk import INNER
    return "(b.area IN (" + ",".join(f"'{a}'" for a in sorted(INNER)) + "))"


def bulk_tiers(today: date) -> list[tuple[str, str, str]]:
    """(tier, WHERE, ORDER BY) for the register rows, best first (R1 round 8 T3-T6)."""
    young, sector, inner = _young(today), _sector(), _inner()
    finders = "(b.sic IN (" + ",".join(f"'{c}'" for c in FINDER_CODES) + ") OR b.sic LIKE '71%')"
    young_first = f"CASE WHEN {young} THEN 0 ELSE 1 END"
    outer_first = f"CASE WHEN {inner} THEN 1 ELSE 0 END"
    return [
        ("T3 68310", "b.sic='68310'", f"{young_first}, b.score DESC"),
        ("T3 68209 young", f"b.sic='68209' AND {young}", "b.score DESC"),
        ("T4 68320 sector word, score 4+", f"b.sic='68320' AND {sector} AND COALESCE(b.score,0) >= 4",
         f"{young_first}, {outer_first}, b.score DESC"),
        ("T5 finders' codes", finders, f"{young_first}, b.score DESC"),
        ("T6 68320 sector word, score 1-3", f"b.sic='68320' AND {sector} AND COALESCE(b.score,0) < 4",
         f"{young_first}, {outer_first}, b.score DESC"),
        ("T6 68201 young", f"b.sic='68201' AND {young}", "b.score DESC"),
    ]


_BULK_BASE = ("FROM ch_bulk b WHERE b.state='done' AND b.site IS NULL AND b.skipped IS NULL AND b.sic != '98000' "
              "AND ")
_NOT_TRIED = "NOT EXISTS (SELECT 1 FROM slug_tries t WHERE t.kind='bulk' AND t.ref=b.company_no)"

_AGENTS = ("FROM ch_agents a WHERE a.firm_id IS NULL AND COALESCE(a.site,'')='' AND a.blocks >= ? "
           "AND COALESCE(a.merged_into,'')='' AND a.relink LIKE 'looked: no site%'")
_ICO = ("FROM ico_orgs o WHERE o.state='done' AND o.firm_id IS NULL AND (o.result LIKE ? OR o.result LIKE ?)")


def _has(db, table: str, col: str | None = None) -> bool:
    if not db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)):
        return False
    return col is None or col in {r["name"] for r in db.all(f"PRAGMA table_info({table})")}


REST_TIER = "T7 the rest (re-look-up only)"


def rest_tier(today: date) -> tuple[str, str, str]:
    """(tier, WHERE, ORDER BY) of every looked-up row in none of the tiers (the re-look-up pass's last tier)."""
    others = " OR ".join(f"({w})" for _t, w, _o in bulk_tiers(today))
    return REST_TIER, f"NOT ({others})", f"CASE WHEN {_young(today)} THEN 0 ELSE 1 END, b.score DESC"


def next_rows(db, today: date, n: int, prefix: str = "", rest: bool = False,
              ico_late: bool = False) -> list[tuple[str, str, str, object]]:
    """Up to n untried rows, best tier first: (tier, kind, ref, row). prefix: the pass's own tries ('' = F1,
    'relook:' = the re-look-up pass), so each pass tries a row once. rest: after the tiers, every other looked-up
    register row without a site (98000 never), young first, then score. ico_late: the ICO tier after the register
    tiers T3-T6 (the re-look-up pass: live ICO rows gave 1.4% against ~10% measured for 68310 / 68320)."""
    out: list = []
    if n <= 0:
        return out
    have_tries = _has(db, "slug_tries")

    def untried(kind: str, ref_sql: str) -> str:
        return (f"NOT EXISTS (SELECT 1 FROM slug_tries t WHERE t.kind='{prefix}{kind}' AND t.ref={ref_sql})"
                if have_tries else "1=1")
    if _has(db, "ch_agents", "relink") and _has(db, "ch_agents", "merged_into"):
        for r in db.all("SELECT a.* " + _AGENTS + " AND " + untried("agent", "a.key") +
                        " ORDER BY a.blocks DESC, a.key LIMIT ?", (MIN_BLOCKS, n)):
            out.append(("T1 agents 3+ blocks", "agent", r["key"], r))
    def ico() -> None:
        if len(out) < n and _has(db, "ico_orgs"):
            for r in db.all("SELECT o.* " + _ICO + " AND " + untried("ico", "o.ref") + " ORDER BY o.ref LIMIT ?",
                            (*ICO_RESULTS, n - len(out))):
                out.append(("T2 ICO", "ico", r["ref"], r))
    if not ico_late:
        ico()
    if _has(db, "ch_bulk"):
        tiers = bulk_tiers(today) + ([rest_tier(today)] if rest else [])
        seen: set = set()
        for tier, where, order in tiers:
            if ico_late and tier == REST_TIER:
                ico()
            if len(out) >= n:
                break
            for r in db.all("SELECT b.* " + _BULK_BASE + where + " AND " + untried("bulk", "b.company_no") +
                            f" ORDER BY {order}, b.company_no LIMIT ?", (n - len(out) + len(seen),)):
                if r["company_no"] in seen or len(out) >= n:
                    continue
                seen.add(r["company_no"])
                out.append((tier, "bulk", r["company_no"], r))
        if ico_late and not rest:
            ico()
    elif ico_late:
        ico()
    return out


def _mark(db, kind: str, ref: str, tier: str, result: str, firm_id: int | None = None) -> None:
    db.execute("INSERT INTO slug_tries(kind, ref, tier, result, firm_id) VALUES (?,?,?,?,?) "
               "ON CONFLICT(kind, ref) DO UPDATE SET result=excluded.result, firm_id=COALESCE(excluded.firm_id, "
               "slug_tries.firm_id)", (kind, ref, tier, result[:160], firm_id))


def _agent_company(db, label: str):
    """The agent's own register row (not a block company) when the bulk table has it: number and postcode."""
    if not _has(db, "ch_bulk"):
        return None
    return db.one("SELECT * FROM ch_bulk WHERE name_norm=? AND sic != ?", (" ".join(name_tokens(label)), chm.RMC))


def item_of(db, kind: str, row, offices=None) -> tuple[str, str | None, str | None, str | None]:
    """(name, company number, postcode, town) to look up. An agent's postcode is the one agent_relink would ask its
    site to show: its registered postcode when that is its office, else its office (where its block companies are
    registered care of it) - without a number or postcode the finder never tries a proof."""
    if kind == "agent":
        from .agent_relink import _proof_postcode
        co = _agent_company(db, row["label"])
        got = (offices or {}).get(row["key"])
        office = [p for p, _n in got.most_common()] if got else []
        pc = _proof_postcode(co["postcode"] if co else None, office)
        return ((co["name"] if co else row["label"]), (co["company_no"] if co else None), pc,
                (co["post_town"] if co else None))
    if kind == "ico":
        return row["name"], row["company_no"], row["postcode"], None
    return row["name"], row["company_no"], row["postcode"], row["post_town"]


def run(ctx, store: Store, max_new: int, workers: int = 16) -> list[int]:
    """One bounded F1 pass (ROWS_PER_RUN rows / BUDGET_S seconds / max_new firms). Only while guess.slug_on(ctx)."""
    from . import guess
    if not guess.slug_on(ctx) or max_new <= 0:
        return []
    return run_pass(ctx, store, max_new, workers, F1, ROWS_PER_RUN)


def run_pass(ctx, store: Store, max_new: int, workers: int, mode: dict, n_rows: int) -> list[int]:
    """The shared engine of the F1 re-run and the re-look-up pass (finder/relook.py): rows in tier order, each tried
    once per pass, found sites through Store.add with the row's own source."""
    from . import agent_relink, guess, ico
    ensure(ctx)
    t0 = time.monotonic()
    rows = (mode["rows_fn"](ctx.db, ctx.now().date(), n_rows) if mode.get("rows_fn") else
            next_rows(ctx.db, ctx.now().date(), n_rows, mode["prefix"], mode["rest"], mode.get("ico_late", False)))
    if not rows:
        return []
    keep_captcha = keep_captcha_sites(ctx)
    word, pre = mode["word"], mode["prefix"]
    ids: list[int] = []
    stats: dict = {"rows": len(rows), "skipped_no_request": 0, "looked": 0, "found": 0, "added": 0, "linked": 0,
                   "tiers": {}}
    firms = agent_relink._Firms(ctx.db)
    offices = agent_relink.office_postcodes(ctx.db) if any(k == "agent" for _t, k, _r, _x in rows) else {}

    def handle(meta, g) -> None:                     # one finished lookup (caller's thread)
        tier, kind, ref, row, name, no, pc, town = meta
        stats["looked"] += 1
        if not g.site:                               # any proof the finder has (F1: + the 'slug' one when on)
            _mark(ctx.db, pre + kind, ref, tier, f"no site proved ({g.reason})")
            return
        if mode.get("hard_only") and g.proof not in guess.HARD_PROOFS:
            _mark(ctx.db, pre + kind, ref, tier, f"site named the firm, proof '{g.proof}' not taken in this pass")
            return
        if (g.hints or {}).get("captcha"):           # card B: kept only when switched on and never a bot wall
            stats[f"captcha_{(g.hints or {}).get('captcha_kind') or 'other'}"] = \
                stats.get(f"captcha_{(g.hints or {}).get('captcha_kind') or 'other'}", 0) + 1
            if not (keep_captcha and guess.captcha_site_ok(g.hints)):
                _mark(ctx.db, pre + kind, ref, tier, "site skipped (CAPTCHA on its home page"
                      + (", a bot wall)" if (g.hints or {}).get("bot_wall") else ")"))
                return
        if guess.trades_elsewhere(g.hints):
            _mark(ctx.db, pre + kind, ref, tier, "site skipped (trades as something else)")
            return
        stats["found"] += 1
        ev = {"proof": g.proof, "how": g.reason, mode["tier_key"]: tier}
        if kind == "agent":
            fid = store.add(name=name, website=g.site, source=agent_relink.SOURCE, keyword=agent_relink.SOURCE,
                            segment="core", firm_type=f"managing agent ({row['blocks']} block companies care of it)",
                            area=town, postcode=pc, company_no=no,
                            hints={**(g.hints or {}), **agent_relink.hints_of(row),
                                   "found_by": f"lost managing agent ({word})"},
                            evidence={**ev, "agent": row["label"], "blocks": row["blocks"]})
        elif kind == "ico":
            kw = f"ico:{row['area']}"
            fid = store.add(name=name, website=g.site, source="ico", keyword=kw, segment="core",
                            firm_type=ico.firm_type_of(name, []), area=town, postcode=pc, company_no=no,
                            hints={**(g.hints or {}), "ico_tier": row["tier"]}, evidence={**ev, "ico_ref": ref})
        else:
            fid = store.add(name=name, website=g.site, source="ch_bulk", keyword=f"bulk:{row['sic']} {row['area']}",
                            segment=row["segment"], firm_type=chm.SIC.get(row["segment"], {}).get(row["sic"]),
                            area=town, postcode=pc, company_no=no, hints=g.hints,
                            evidence={**ev, "snapshot": row["snapshot"]})
            ctx.db.execute("UPDATE ch_bulk SET site=? WHERE company_no=?", (g.site, ref))
        if fid:
            ids.append(fid)
            stats["added"] += 1
            stats["tiers"][tier] = stats["tiers"].get(tier, 0) + 1
            _mark(ctx.db, pre + kind, ref, tier, f"added ({word}, proof {g.proof})", fid)
            if kind == "agent":
                agent_relink._mark(ctx, row["key"], f"found ({word})", fid, g.site)
                ctx.db.log_event("agent_relinked", fid, "ch_agents", {"key": row["key"], "blocks": row["blocks"],
                                                                      "how": word, "site": g.site})
            elif kind == "ico":
                ico._done(ctx, ref, f"added as a firm ({word}; checker next)", no, fid)
            return
        f = firms.domain(g.site) if kind == "agent" else None
        if f and not agent_relink._blocked(store, f["name"]):     # the agent's site is already a firm: link it
            stats["linked"] += 1
            agent_relink._mark(ctx, row["key"], f"linked: website ({word})", f["id"], g.site)
            ctx.db.log_event("agent_relinked", f["id"], "ch_agents", {"key": row["key"], "blocks": row["blocks"],
                                                                      "how": f"website ({word})"})
            _mark(ctx.db, pre + kind, ref, tier, "linked to a firm we have", f["id"])
        else:
            _mark(ctx.db, pre + kind, ref, tier, "site found, not added (known / excluded / contacted before)")

    pool = guess.LookupPool(ctx, workers, candidates_for=mode["candidates_for"](), fresh=mode["fresh"],
                            extra=mode.get("extra"))
    try:
        for tier, kind, ref, row in rows:
            if store.halt or time.monotonic() - t0 > BUDGET_S:
                break
            name, no, pc, town = item_of(ctx.db, kind, row, offices)
            if (mode["needs_slug_form"] and not guess.slug_forms(name)) or store.name_blocked(name) or \
                    (kind == "agent" and (agent_relink._blocked(store, name) or
                                          agent_relink._close_to_excluded(store, ctx.db, name))):
                stats["skipped_no_request"] += 1
                _mark(ctx.db, pre + kind, ref, tier, "no full-name form / excluded name (no request)")
                continue
            if not pool.room(lambda: max_new - len(ids), handle):
                break
            _mark(ctx.db, pre + kind, ref, tier, "looking")    # once: a crash part-way never looks it up again
            pool.start((name, no, pc, alts_of(kind, row)), (tier, kind, ref, row, name, no, pc, town))
        pool.drain(handle)
    finally:
        pool.close()
    stats["seconds"] = round(time.monotonic() - t0, 1)
    ctx.db.log_event(mode["event"], source="finder", data={**stats, "new": len(ids)})
    return ids


def keep_captcha_sites(ctx) -> bool:
    """R2 round 9 card B switch: limits finder.keep_captcha_sites (default false)."""
    try:
        return bool(ctx.limits.get("finder", "keep_captcha_sites", default=False))
    except Exception:                                            # noqa: BLE001
        return False


def alts_of(kind: str, row) -> list[str]:
    """Previous company names of a register row (the finder tries them too)."""
    import json
    if kind != "bulk":
        return []
    try:
        return list(json.loads(row["prev_names"] or "[]"))[:2]
    except (TypeError, ValueError, KeyError, IndexError):
        return []


def _slug_cands():
    from .guess import slug_candidates
    return slug_candidates


F1 = {"prefix": "", "rest": False, "word": "full-name domain", "tier_key": "f1_tier", "event": "slug_rerun",
      "needs_slug_form": True, "fresh": False, "candidates_for": _slug_cands}


# ---------------------------------------------------------------- read-only measure
def report_lines(db, today: date) -> list[str]:
    """Per tier: rows in the pool, tried, firms added; F1 finds so far (found events with proof 'slug')."""
    have_tries = _has(db, "slug_tries")
    out = ["F1 full-name-domain re-run (LEAD3; order = R1 round 8 section 2). Switch: guess.slug_on "
           "(tunables finder.slug_proof; default OFF until the 20-match spot-check gate)."]

    def tried(kind: str, ref_sql: str, cond: str = "") -> str:
        return (f"EXISTS (SELECT 1 FROM slug_tries t WHERE t.kind='{kind}' AND t.ref={ref_sql}{cond})"
                if have_tries else "0")
    rows = []
    if _has(db, "ch_agents", "relink") and _has(db, "ch_agents", "merged_into"):
        rows.append(("T1 agents 3+ blocks", "SELECT COUNT(*), SUM(" + tried("agent", "a.key") + "), SUM(" +
                     tried("agent", "a.key", " AND t.firm_id IS NOT NULL") + ") " + _AGENTS, (MIN_BLOCKS,)))
        rows.append(("   (agents 3+ blocks not yet looked at by agent_relink)",
                     "SELECT COUNT(*), 0, 0 FROM ch_agents a WHERE a.firm_id IS NULL AND COALESCE(a.site,'')='' AND "
                     "a.blocks >= ? AND a.state='done' AND a.relink IS NULL", (MIN_BLOCKS,)))
    if _has(db, "ico_orgs"):
        rows.append(("T2 ICO", "SELECT COUNT(*), SUM(" + tried("ico", "o.ref") + "), SUM(" +
                     tried("ico", "o.ref", " AND t.firm_id IS NOT NULL") + ") " + _ICO, ICO_RESULTS))
    if _has(db, "ch_bulk"):
        for tier, where, _order in bulk_tiers(today):
            rows.append((tier, "SELECT COUNT(*), SUM(" + tried("bulk", "b.company_no") + "), SUM(" +
                         tried("bulk", "b.company_no", " AND t.firm_id IS NOT NULL") + ") " + _BULK_BASE + where, ()))
    tot = [0, 0, 0]
    for tier, sql, params in rows:
        r = db.one(sql, params)
        n, t, f = (int(r[0] or 0), int(r[1] or 0), int(r[2] or 0)) if r else (0, 0, 0)
        if not tier.startswith("   "):
            tot = [tot[0] + n, tot[1] + t, tot[2] + f]
        out.append(f"  {tier:42} pool {n:6,}  tried {t:6,}  added {f:4,}")
    out.append(f"  {'all tiers':42} pool {tot[0]:6,}  tried {tot[1]:6,}  added {tot[2]:4,}")
    finds = db.scalar("SELECT COUNT(*) FROM events WHERE type='found' AND data LIKE '%\"proof\": \"slug\"%'",
                      default=0)
    out.append(f"F1 finds so far (found events with proof 'slug', any path): {finds}. Spot-check select: "
               "events type 'found' with data LIKE '%\"proof\": \"slug\"%'.")
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys as _sys
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.slug_rerun",
                                 description="Read-only: F1 re-run pool per tier, rows tried and firms added.")
    ap.add_argument("--report", action="store_true")
    a = ap.parse_args(argv)
    if not a.report:
        ap.error("give --report (this command never changes anything)")
    from ..audit import RODB
    from ..config import load_settings
    from ..context import UK
    from datetime import datetime
    st = load_settings()
    for line in report_lines(RODB(st.db_path), datetime.now(UK).date()):
        print(line)
    _sys.stdout.flush()
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
