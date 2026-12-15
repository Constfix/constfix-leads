"""Finder doctor: one command that says why lead volume is low.

    docker compose exec -T leadbot python -m leadbot.finder.doctor

Prints the pipeline target vs form-ready now (and whether discovery is resting and why), then per source: weight
(and back-off), last run, the last 24 h (found / websites / verified / no-CAPTCHA form-ready), runs / errors with
the last error message, then the bulk-file load and queue, OpenStreetMap rest, Brave's free use, and the top 10
keywords / slices by form yield. Read-only.
"""
from __future__ import annotations

import json
import sys

from .health import key_of
from .keywords import FORM_OK, GOOD_STATUSES


def _ago(ctx, ts: str | None) -> str:
    if not ts:
        return "never"
    from datetime import datetime, timezone
    try:
        t = datetime.fromisoformat(ts.replace(" ", "T"))
    except ValueError:
        return ts
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    mins = int((datetime.now(timezone.utc) - t).total_seconds() // 60)
    return f"{mins} min ago" if mins < 120 else f"{mins // 60} h ago"


def last_24h(ctx) -> dict[str, dict]:
    good = ",".join("?" * len(GOOD_STATUSES))
    rows = ctx.db.all(
        f"""SELECT f.source AS source, COUNT(*) AS found, SUM(f.website IS NOT NULL AND f.website!='') AS websites,
                   SUM(f.status IN ({good})) AS verified, SUM(f.status IN ({good}) AND {FORM_OK}) AS forms,
                   MAX(f.created_at) AS last_found
            FROM firms f WHERE f.created_at >= datetime('now','-1 day') GROUP BY f.source""",
        (*GOOD_STATUSES, *GOOD_STATUSES))
    out: dict[str, dict] = {}
    for r in rows:
        s = out.setdefault(key_of(r["source"]), {"found": 0, "websites": 0, "verified": 0, "forms": 0,
                                                 "last_found": ""})
        for k in ("found", "websites", "verified", "forms"):
            s[k] += r[k] or 0
        s["last_found"] = max(s["last_found"], r["last_found"] or "")
    return out


def report(ctx) -> str:
    from . import pipeline
    db = ctx.db
    L: list[str] = ["FINDER DOCTOR"]

    # ---- pipeline
    try:
        n, info = pipeline.plan(ctx, 150)
        L.append(f"Pipeline: form-ready {info['form_ready']} / target {info['target']} (forms cap x1.5); "
                 f"waiting for checker {info['in_check']} (limit {info['backlog_limit']}); form rate "
                 f"{info['form_rate']:.0%} -> discovery asks for {n} ({info['why']})")
    except Exception as e:
        L.append(f"Pipeline: could not work out ({type(e).__name__}: {e})")
    try:
        sh = pipeline.supply_hours(ctx)
        hrs = "-" if sh["hours"] is None else f"{sh['hours']:.1f} h"
        L.append(f"Form supply left: {hrs} = {sh['new']} new + {sh['rotation']} rotation firms the forms lane can use "
                 f"now / {sh['pace']:.0f} forms per hour (lane pace; last 3 h: {sh['actual']:.0f}/h)")
    except Exception as e:
        L.append(f"Form supply left: could not work out ({type(e).__name__}: {e})")
    try:
        need = pipeline.topup_need(ctx)
        waiting = db.scalar("SELECT COUNT(*) FROM firms WHERE status='found'", default=0)
        L.append(f"Checker queue: {waiting} firms waiting; top-up "
                 + (f"ON (short by {need}: discovery runs again every 2 min, free sources between regular runs)"
                    if need else "off"))
    except Exception as e:
        L.append(f"Checker queue: could not work out ({type(e).__name__}: {e})")
    rest = db.one("SELECT ts, data FROM events WHERE type='discovery_rest' ORDER BY id DESC LIMIT 1")
    run = db.one("SELECT ts, data FROM events WHERE type='discovery_run' ORDER BY id DESC LIMIT 1")
    L.append(f"Last discovery run: {_ago(ctx, run['ts']) if run else 'never'}"
             + (f"; new {json.loads(run['data']).get('new')} by source {json.loads(run['data']).get('by_source')}"
                if run else "")
             + (f"; last rest {_ago(ctx, rest['ts'])}: {json.loads(rest['data']).get('why')}" if rest else ""))

    # ---- per source
    weights = ctx.tunables.get("sources", default={}) or {}
    day = json.loads(db.kv_get(f"source_runs:{ctx.now().date().isoformat()}", "{}") or "{}")
    h24 = last_24h(ctx)
    L.append("")
    L.append("Source          weight  last 24 h found/web/verified/FORM  runs/errors today  last error")
    for key in sorted(set(weights) | set(h24), key=lambda k: -float(weights.get(k, 0) or 0)):
        w = weights.get(key, "-")
        bo = json.loads(db.kv_get(f"source_backoff:{key}", "") or "{}")
        s = h24.get(key, {})
        r = day.get(key, {})
        err = db.one("SELECT ts, data FROM events WHERE type='source_error' AND (source=? OR source LIKE ?) "
                     "ORDER BY id DESC LIMIT 1", (key, ("directory" if key == "directories" else key) + ":%"))
        msg = ""
        if err:
            d = json.loads(err["data"] or "{}")
            msg = f"{_ago(ctx, err['ts'])}: " + str(d.get("error") or d.get("status") or d.get("msg") or d)[:90]
        flag = f" (backed off from {bo['from']}: {bo['why']})" if bo else (" (off)" if w == 0 else "")
        L.append(f"{key:15} {str(w):6}  {s.get('found', 0)}/{s.get('websites', 0)}/{s.get('verified', 0)}/"
                 f"{s.get('forms', 0):<6}  {r.get('runs', 0)}/{r.get('errors', 0)} "
                 f"({r.get('seconds', 0):.0f}s)  {msg}{flag}")

    # ---- form-ready yield (what Ray wants): ranks sources, directories, bulk SICs
    try:
        y = pipeline.yields(ctx)
        fx = pipeline.source_factors(ctx, list(weights))

        def part(items, factor=None):
            return " · ".join(f"{k} {f}/{n} = {f / n:.0%}" + (f" x{factor[k]:.2f}" if factor and k in factor else "")
                              for k, (n, f) in sorted(items, key=lambda kv: (-(kv[1][1] / kv[1][0]), -kv[1][0])) if n)
        n_all, f_all = y.get("all", [0, 0])
        L.append("")
        L.append(f"Form-ready yield (14 d, checked firms -> no-CAPTCHA form): all {f_all}/{n_all}"
                 + (f" = {f_all / n_all:.0%}" if n_all else ""))
        L.append("  by source: " + (part([(k[7:], v) for k, v in y.items() if k.startswith("source:")], fx) or "-"))
        L.append("  by directory: " + (part([(k[4:], v) for k, v in y.items() if k.startswith("dir:")]) or "-"))
        L.append("  by bulk SIC: " + (part([(k[4:], v) for k, v in y.items() if k.startswith("sic:")]) or "-"))
    except Exception as e:
        L.append(f"Form-ready yield: could not work out ({type(e).__name__}: {e})")

    # ---- bulk file
    L.append("")
    try:
        counts = {r["state"]: r["n"] for r in db.all("SELECT state, COUNT(*) n FROM ch_bulk GROUP BY state")}
    except Exception:
        counts = None
    load = json.loads(db.kv_get("ch_bulk_load", "") or "{}")
    snap = db.kv_get("ch_bulk_snapshot") or "none yet"
    line = f"Bulk file: snapshot {snap}; queue " + (f"{counts.get('new', 0)} waiting, {counts.get('done', 0)} done"
                                                   if counts is not None else "table not created yet")
    if load:
        line += (f"; LOADING {load.get('snapshot')} part {load.get('part', 0) + 1}/{len(load.get('urls', []))} "
                 f"row {load.get('row')} kept {load.get('kept')} ({load.get('seconds')}s so far)")
    L.append(line + f"; load job last ran {_ago(ctx, db.kv_get('ch_bulk_job_at'))}")
    br = db.one("SELECT ts, data FROM events WHERE type='ch_bulk_run' ORDER BY id DESC LIMIT 1")
    if br:
        d = json.loads(br["data"])
        L.append(f"  last bulk run {_ago(ctx, br['ts'])}: {d.get('companies', 0)} rows, {d.get('guessed', 0)} websites,"
                 f" {d.get('new', 0)} new firms, {d.get('rows_per_min', 0)} rows/min, skipped: name "
                 f"{d.get('skip_name', 0)}, CAPTCHA site {d.get('skip_captcha_site', 0)}, trades elsewhere "
                 f"{d.get('skip_trades_elsewhere', 0)}"
                 + (f"; found by a previous company name {d['guessed_prev_name']}" if d.get("guessed_prev_name") else ""))

    try:
        from .ch_bulk import hit_rates
        hr = hit_rates(ctx)
    except Exception:
        hr = None
    if hr and hr["overall"][0]:
        d, h = hr["overall"]
        L.append(f"  bulk website hit rate: {h}/{d} = {h / d:.0%} overall")
        for dim in ("area", "name", "SIC"):
            parts = sorted(hr["by"][dim].items(), key=lambda kv: -(kv[1][1] / kv[1][0] if kv[1][0] else 0))
            L.append(f"    by {dim}: " + "; ".join(f"{v} {c[1]}/{c[0]} = {c[1] / c[0]:.0%}" for v, c in parts if c[0]))
        groups = sorted(((g, c) for g, c in hr["groups"].items() if c[0] >= 20), key=lambda gc: -gc[1][1] / gc[1][0])
        if groups:
            L.append("    best groups: " + "; ".join(f"{g} {c[1] / c[0]:.0%} of {c[0]}" for g, c in groups[:5]))
            L.append("    worst groups: " + "; ".join(f"{g} {c[1] / c[0]:.0%} of {c[0]}" for g, c in groups[-5:]))
        try:
            from .ch_bulk import DEAD_RATE, DEAD_ROWS
            dead = sorted(g for g, c in hr["groups"].items() if c[0] >= DEAD_ROWS and c[1] / c[0] < DEAD_RATE)
            if dead:
                L.append(f"    skipped groups (under {DEAD_RATE:.0%} after {DEAD_ROWS} lookups): " + ", ".join(dead))
        except Exception:
            pass
    try:
        cs = json.loads(db.kv_get("guess_cache_stats", "") or "{}")
        looked, cached = cs.get("dns_looked", 0), cs.get("dns_cached", 0)
        if looked or cached:
            from .ch_bulk import BULK_WORKERS
            L.append(f"  website finder: {BULK_WORKERS}+ lookups side by side (24 while topping up); DNS answers from "
                     f"cache {cached}/{looked + cached} = {cached / (looked + cached):.0%}; dead domains skipped "
                     f"{cs.get('dead_skipped', 0)} (since deploy)")
    except Exception:
        pass

    # ---- managing agents, takeovers, new companies, contract winners (agent 8's ideas, built 15 Dec)
    try:
        from . import agents
        agents.ensure_table(ctx)
        a = db.one("SELECT COUNT(*) n, SUM(blocks >= 2) big, SUM(state='done') done, SUM(firm_id IS NOT NULL) firms, "
                   "SUM(gained > 0) took, SUM(new_blocks > 0) growing, SUM(state='new' AND (blocks >= 2 OR "
                   "new_blocks > 0 OR gained > 0)) todo FROM ch_agents")
        if a and a["n"]:
            L.append(f"Managing agents (block companies care of them): {a['n']} agents, {a['big'] or 0} with 2+ blocks, "
                     f"{a['growing'] or 0} with new blocks (120 d), {a['took'] or 0} took over blocks (60 d); "
                     f"looked up {a['done'] or 0}, in firms {a['firms'] or 0}, still to look up {a['todo'] or 0}")
            L.append("  top: " + "; ".join(
                f"{r['label'][:40]} {r['blocks']} blocks" + (f", +{r['new_blocks']} new" if r["new_blocks"] else "")
                + (f", took over {r['gained']}" if r["gained"] else "") + (" [in firms]" if r["firm_id"] else "")
                for r in agents.top(ctx, 5)))
            for r in db.all("SELECT label, gained_names FROM ch_agents WHERE gained > 0 ORDER BY gained_on DESC LIMIT 3"):
                for blk, frm, on in json.loads(r["gained_names"] or "[]")[:1]:
                    L.append(f"  takeover {on}: {r['label'][:40]} took over {blk[:40]}"
                             + (f" from {frm[:40]}" if frm else ""))
        else:
            L.append("Managing agents: none counted yet (bulk file not loaded, or no block companies)")
    except Exception as e:
        L.append(f"Managing agents: could not work out ({type(e).__name__}: {e})")
    nc = json.loads(db.kv_get("new_companies_last", "") or "{}")
    L.append("New companies (Companies House, last 3 days): "
             + (f"last run {_ago(ctx, nc.get('at'))}: {nc.get('seen', 0)} seen, {nc.get('queued', 0)} queued "
                f"({nc.get('blocks', 0)} block companies)" if nc else "not run yet (needs the Companies House key)"))
    aw = json.loads(db.kv_get("awards_last", "") or "{}")
    try:
        total = db.scalar("SELECT COUNT(*) FROM award_winners", default=0)
    except Exception:
        total = 0
    L.append("Contract winners (award notices): "
             + (f"last run {_ago(ctx, aw.get('at'))}: {aw.get('releases', 0)} notices, {aw.get('winners', 0)} "
                f"winners, {aw.get('new', 0)} new, {aw.get('firms', 0)} added to firms; {total} winners kept"
                if aw else "not run yet (daily 07:40)"))
    pc = db.one("SELECT data FROM events WHERE type='precheck_run' ORDER BY id DESC LIMIT 1")
    if pc:
        L.append(f"Contact-page pre-check (last run): {json.loads(pc['data'])}")

    # ---- other sources' state
    nxt = db.kv_get("osm_next_try")
    from .osm import resting
    L.append(f"OpenStreetMap: {'resting until ' + nxt if resting(ctx) else 'ready'}")
    L.append(f"Brave free searches: {ctx.budget.units_today('brave')} today, "
             f"{ctx.budget.units_used('brave')} this month; can search now: {ctx.budget.can_spend('brave')}")
    dup = db.scalar("SELECT COUNT(*) FROM events WHERE type='duplicate_skipped' AND ts >= datetime('now','-1 day')",
                    default=0)
    L.append(f"Duplicates skipped (24 h): {dup}")

    # ---- best keywords / slices
    L.append("")
    L.append("Top keywords / slices by no-CAPTCHA form firms (form / found, weight):")
    for r in db.all("SELECT source, query, verified, found, weight FROM keywords WHERE found>0 AND retired=0 "
                    "ORDER BY verified DESC, CAST(verified AS REAL)/found DESC LIMIT 10"):
        L.append(f"  {r['verified']:>3} / {r['found']:<4} {r['weight']:.2f}  {r['source']}: {r['query']}")
    retired = db.scalar("SELECT COUNT(*) FROM keywords WHERE retired=1", default=0)
    L.append(f"Retired keywords: {retired}")
    return "\n".join(L)


def main() -> int:
    from ..context import build_context
    print(report(build_context()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
