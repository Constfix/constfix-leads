"""Positive-weighted source value (B6, 16 Dec; research R3 round 3 card A). BUILT OFF: tunables
`finder.value: {enabled: true}` switches it on (absent = off); until then nothing reads a weight except the report.

What a source is worth = how many form-ready firms it gives per unit of a SHARED budget x what those firms are
likely to give back:

    value(group, budget) = form-ready per unit  x  sum over kinds  mix[kind] * p[kind]

- kinds: block / estate manager, housing provider, finder (FRA / H&S / surveyor ... the 'finders' segment), letting
  agent, property-management firm, other - the same classifier as the R3 research SQL (client_fit.BLOCK_TYPE for
  block, never the SIC default label; 3+ block companies care of it or big_blocks >= 3 = block);
- p[kind] = positives per 100 accepted sends: PRIOR_P100 (R3's priors) shrunk with the bot's own measurement -
  (positives - 0.5 x opt-outs + 40 x prior/100) / (accepted firms + 40) over 60 days, positives as
  source_score counts them (person replies, automated mails never; lead_outcomes job / approved / positive);
- mix = kind shares of the group's form-ready firms (30 days); a group with < 15 uses its parent ('source:..'),
  then all;
- form-ready per unit: per budget unit the group used (Store's per-consumer counters, 7 days, once >= 50 units are
  recorded), until then per firm found (7 days).

weight(group, budget) = value / median value of the groups sharing that budget, clamped 0.5 .. 2.0, and 1.0 until
the group has 30 form-ready firms. shares(budget) = weights normalised, every group at least 10% (each keeps being
measured). Only the SHARED budgets are split: the Companies House API allowance, directory pages, Brave's free
share by template (brave_weights), plus the order of due find-lane jobs. Never touched: CH bulk (x1.0, every run), robots, per-host
delays, cooldowns, quota.py's low rule, any gate.

Read-only report (allowlisted):  python -m leadbot.finder.value --report
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
from collections import Counter
from datetime import timedelta

KINDS = ("block", "finder", "prop_mgmt", "housing", "letting", "other")
PRIOR_P100 = {"block": 2.5, "finder": 1.2, "prop_mgmt": 0.8, "housing": 0.8, "letting": 0.3, "other": 0.2}
PRIOR_SENDS = 40
OPTOUT_WEIGHT = 0.5
MIN_MIX = 15                  # form-ready firms in a group before its own kind mix is used
MIN_READY = 30                # form-ready firms (30 days) before a group's weight leaves 1.0
MIN_UNITS = 50                # budget units recorded before form-ready per unit replaces form-ready per firm found
CLAMP = (0.5, 2.0)
FLOOR = 0.10
CACHE_MIN = 60
NEVER = ("source:ch_bulk",)   # CH bulk (offline file, ~75% of supply): always x1.0
BUDGETS = {"ch_requests": ("source:companies_house", "source:ico", "source:rsh", "source:rmc_self",
                           "source:agent_relink"),
           "directory_pages": None}          # None: every 'dir:<name>' group the data shows
FIND_JOBS = {"ico": "source:ico", "rsh": "source:rsh", "rmc_self": "source:rmc_self", "safeagent": "dir:safeagent",
             "member_search": "source:member_search", "charities": "source:charities", "coops": "source:coops",
             "cqc": "source:cqc", "licensing": "source:licensing", "new_blocks": "source:new_blocks",
             "portal_users": "source:portal", "ctlog": "source:ctlog", "awards": "source:awards"}
KIND_FACTOR = {"block": 1.4, "finder": 1.3, "housing": 1.0, "prop_mgmt": 1.0, "letting": 0.85, "other": 0.8}
_HOUSING = re.compile(r"(?i)housing|almshouse|co-?op")


def enabled(ctx) -> bool:
    try:
        v = ctx.tunables.get("finder", "value", default={}) or {}
        return bool(v.get("enabled", False)) if hasattr(v, "get") else False
    except Exception:                                    # noqa: BLE001
        return False


def priors(ctx) -> dict[str, float]:
    p = dict(PRIOR_P100)
    try:
        over = ((ctx.tunables.get("finder", "value", default={}) or {}).get("prior_p100") or {})
        p.update({k: float(v) for k, v in dict(over).items() if k in p})
    except Exception:                                    # noqa: BLE001
        pass
    return p


def kind_of(firm_type: str | None, segment: str | None, ch_blocks: int = 0, big_blocks: int = 0,
            name: str | None = None) -> str:
    from ..outreach_mail.client_fit import BLOCK_TYPE, SIC_LABEL
    from ..checker.pro_firms import pro_reason
    ft = (firm_type or "").strip()
    pro = pro_reason(name, ft)              # lead 16 Dec (R3 round 7): a law / accountancy firm is never a block kind
    if not pro and (int(ch_blocks or 0) >= 3 or int(big_blocks or 0) >= 3):
        return "block"
    if not pro and ft and BLOCK_TYPE.search(ft) and not SIC_LABEL.search(ft):
        return "block"
    if _HOUSING.search(ft):
        return "housing"
    if (segment or "") == "finders":
        return "finder"
    if "letting" in ft.lower():
        return "letting"
    if "property manag" in ft.lower():
        return "prop_mgmt"
    return "other"


def _firm_kinds(ctx, where: str, params: tuple) -> list[dict]:
    db = ctx.db
    cols = {r["name"] for r in db.all("PRAGMA table_info(firms)")}
    big = "f.big_blocks" if "big_blocks" in cols else "0"
    rows = db.all(f"SELECT f.id, f.name, f.source, f.keyword, f.firm_type, f.segment, {big} AS big_blocks FROM firms f "
                  f"WHERE {where}", params)
    blocks: dict[int, int] = {}
    if rows and db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ch_agents'"):
        ids = [r["id"] for r in rows]
        for i in range(0, len(ids), 500):
            part = ids[i:i + 500]
            for r in db.all(f"SELECT firm_id, MAX(blocks) b FROM ch_agents WHERE firm_id IN "
                            f"({','.join('?' * len(part))}) GROUP BY firm_id", part):
                blocks[r["firm_id"]] = int(r["b"] or 0)
    return [{"id": r["id"], "source": r["source"], "keyword": r["keyword"],
             "kind": kind_of(r["firm_type"], r["segment"], blocks.get(r["id"], 0), r["big_blocks"] or 0, r["name"])}
            for r in rows]


# ------------------------------------------------------------------ p per kind
def kind_rates(ctx, days: int = 60) -> dict[str, dict]:
    """{kind: {accepted, positive, optout, prior, p}} - p = positives per 100 accepted firms, shrunk to the prior."""
    from .source_score import HUMAN, OPTOUT, POSITIVE, automated
    db = ctx.db
    mcols = {r["name"] for r in db.all("PRAGMA table_info(messages)")}
    acc = ("m.track_state='accepted'" if "track_state" in mcols else "0") + \
        (" OR m.proof_level IN ('server','email','page')" if "proof_level" in mcols else "")
    firms = _firm_kinds(ctx, "f.id IN (SELECT m.firm_id FROM messages m WHERE m.channel IN ('form','email') AND "
                             f"m.status='sent' AND ({acc}) AND m.created_at >= datetime('now', ?))",
                        (f"-{int(days)} days",))
    kind = {f["id"]: f["kind"] for f in firms}
    flags: dict[int, set] = {}
    if kind:
        ids = list(kind)
        for i in range(0, len(ids), 500):
            part = ids[i:i + 500]
            for r in db.all(f"SELECT * FROM replies WHERE firm_id IN ({','.join('?' * len(part))})", part):
                cat = r["category"]
                if cat not in HUMAN or automated(r):
                    continue
                if cat in POSITIVE:
                    flags.setdefault(r["firm_id"], set()).add("positive")
                elif cat in OPTOUT:
                    flags.setdefault(r["firm_id"], set()).add("optout")
            try:
                for o in db.all(f"SELECT f.id fid, o.kind FROM lead_outcomes o JOIN firms f ON f.domain=o.domain "
                                f"WHERE f.id IN ({','.join('?' * len(part))})", part):
                    if o["kind"] in ("job", "approved", "positive"):
                        flags.setdefault(o["fid"], set()).add("positive")
                    elif o["kind"] in ("stop", "complaint"):
                        flags.setdefault(o["fid"], set()).add("optout")
            except Exception:                            # noqa: BLE001 - no lead_outcomes table yet
                pass
    pri = priors(ctx)
    out = {k: {"accepted": 0, "positive": 0, "optout": 0, "prior": pri[k]} for k in KINDS}
    for fid, k in kind.items():
        out[k]["accepted"] += 1
        for fl in flags.get(fid, ()):
            out[k][fl] += 1
    for k, c in out.items():
        net = c["positive"] - OPTOUT_WEIGHT * c["optout"] + PRIOR_SENDS * c["prior"] / 100
        c["p"] = round(100 * max(0.0, net) / (c["accepted"] + PRIOR_SENDS), 3)
    return out


# ------------------------------------------------------------------ mix, form-ready, units
def mix(ctx, days: int = 30) -> dict[str, Counter]:
    """{group: Counter(kind)} of the form-ready firms (channel form, verified / contacted / replied) checked in the
    last `days` days, for every group key of the firm (source_score.group_keys) and 'all'."""
    from .source_score import group_keys
    out: dict[str, Counter] = {}
    for f in _firm_kinds(ctx, "f.channel='form' AND f.status IN ('verified','contacted','replied') AND "
                              "COALESCE(f.checked_at, f.created_at) >= datetime('now', ?)", (f"-{int(days)} days",)):
        for g in group_keys(f["source"], f["keyword"]) + ["all"]:
            out.setdefault(g, Counter())[f["kind"]] += 1
    return out


def expected_p100(group: str, mixes: dict[str, Counter], rates: dict[str, dict]) -> float:
    """sum_k mix[k] * p[k] for the group (its parent, then all, below MIN_MIX firms)."""
    chain = [group] + (["source:" + group.split(":", 1)[0].replace("dir", "directories")]
                       if group.startswith("dir:") else []) + ["all"]
    if group.startswith("sic:"):
        chain = [group, "source:ch_bulk", "all"]
    m = next((mixes[g] for g in chain if sum((mixes.get(g) or Counter()).values()) >= MIN_MIX), None) or \
        mixes.get("all") or Counter()
    n = sum(m.values())
    if not n:
        return round(sum(rates[k]["p"] for k in KINDS) / len(KINDS), 3)
    return round(sum(m[k] / n * rates[k]["p"] for k in KINDS), 3)


def _per_group_counts(ctx, days: int) -> tuple[Counter, Counter]:
    """(found, form-ready) per group key over the last `days` days."""
    from .source_score import group_keys
    found, ready = Counter(), Counter()
    for r in ctx.db.all("SELECT source, keyword, COUNT(*) n, SUM(channel='form' AND status IN "
                        "('verified','contacted','replied')) fr FROM firms WHERE created_at >= datetime('now', ?) "
                        "GROUP BY source, keyword", (f"-{int(days)} days",)):
        for g in group_keys(r["source"], r["keyword"]):
            found[g] += int(r["n"] or 0)
            ready[g] += int(r["fr"] or 0)
    return found, ready


def units_used(ctx, budget: str, group: str, days: int = 7) -> int:
    """Budget units the group used (Store's per-consumer counters finder_used:<budget>:<group>:<date>)."""
    rows = ctx.db.all("SELECT key, value FROM kv WHERE key LIKE ?", (f"finder_used:{budget}:{group}:%",))
    lo = (ctx.now().date() - timedelta(days=days - 1)).isoformat()
    return sum(int(r["value"] or 0) for r in rows if r["key"].rsplit(":", 1)[-1] >= lo)


def table(ctx, budget: str) -> dict[str, dict]:
    """Everything the weights of one budget need, per group sharing it."""
    rates = kind_rates(ctx)
    mixes = mix(ctx)
    found7, ready7 = _per_group_counts(ctx, 7)
    _f30, ready30 = _per_group_counts(ctx, 30)
    groups = BUDGETS.get(budget)
    if groups is None:
        groups = tuple(sorted(g for g in set(found7) | set(ready30) | set(mixes) if g.startswith("dir:")))
    out: dict[str, dict] = {}
    for g in groups:
        units = units_used(ctx, budget, g)
        per_unit = (ready7[g] / units, "per unit") if units >= MIN_UNITS else \
            (ready7[g] / found7[g] if found7[g] else 0.0, "per firm found")
        e = expected_p100(g, mixes, rates)
        out[g] = {"ready_7d": ready7[g], "ready_30d": ready30[g], "found_7d": found7[g], "units_7d": units,
                  "per_unit": round(per_unit[0], 4), "unit_from": per_unit[1], "e_p100": e,
                  "value": round(per_unit[0] * e, 5), "mix": dict(mixes.get(g, Counter()))}
    vals = [r["value"] for r in out.values() if r["value"] > 0]
    med = statistics.median(vals) if vals else 0.0
    for g, r in out.items():
        if g in NEVER or r["ready_30d"] < MIN_READY or med <= 0:
            r["weight"] = 1.0
        else:
            r["weight"] = round(min(CLAMP[1], max(CLAMP[0], r["value"] / med)), 3)
    sh = shares_of({g: r["weight"] for g, r in out.items()})
    for g, r in out.items():
        r["share"] = sh.get(g, 0.0)
    return out


def shares_of(weights: dict[str, float], floor: float = FLOOR) -> dict[str, float]:
    """Weights -> shares of a budget summing to 1, none below `floor` (when the groups allow it)."""
    if not weights:
        return {}
    floor = min(floor, 1.0 / len(weights))
    fixed: dict[str, float] = {}
    free = dict(weights)
    while True:
        rest = 1.0 - sum(fixed.values())
        tot = sum(max(w, 0.0) for w in free.values()) or 1.0
        low = {g for g, w in free.items() if rest * max(w, 0.0) / tot < floor}
        if not low:
            out = {g: rest * max(w, 0.0) / tot for g, w in free.items()}
            out.update(fixed)
            return {g: round(v, 4) for g, v in out.items()}
        for g in low:
            fixed[g] = floor
            free.pop(g)
        if not free:
            return {g: round(v, 4) for g, v in fixed.items()}


def cached_shares(ctx, budget: str) -> dict[str, float]:
    """shares for a budget, recomputed at most every CACHE_MIN minutes (kv finder_value_shares:<budget>)."""
    key = f"finder_value_shares:{budget}"
    raw = ctx.db.kv_get(key)
    if raw:
        try:
            d = json.loads(raw)
            if d.get("at", "") > (ctx.now() - timedelta(minutes=CACHE_MIN)).isoformat():
                return d["s"]
        except (ValueError, KeyError):
            pass
    try:
        s = {g: r["share"] for g, r in table(ctx, budget).items()}
    except Exception:                                    # noqa: BLE001 - never stops a finder run
        s = {}
    try:
        ctx.db.kv_set(key, json.dumps({"at": ctx.now().isoformat(), "s": s}))
    except Exception:                                    # noqa: BLE001 - a read-only database
        pass
    return s


def cached_weights(ctx) -> dict[str, float]:
    """{group: weight} over the split budgets, recomputed at most every CACHE_MIN minutes (find-lane order)."""
    key = "finder_value_weights"
    raw = ctx.db.kv_get(key)
    if raw:
        try:
            d = json.loads(raw)
            if d.get("at", "") > (ctx.now() - timedelta(minutes=CACHE_MIN)).isoformat():
                return d["w"]
        except (ValueError, KeyError):
            pass
    try:
        w = {g: r["weight"] for b in BUDGETS for g, r in table(ctx, b).items()}
    except Exception:                                    # noqa: BLE001
        w = {}
    try:
        ctx.db.kv_set(key, json.dumps({"at": ctx.now().isoformat(), "w": w}))
    except Exception:                                    # noqa: BLE001
        pass
    return w


def prior_weights(ctx, groups) -> dict[str, float]:
    """Card C 2: source_score's weights before there are MIN_HUMAN positives - E_g / E_all from the priors and the
    groups' kind mix, clamped 0.8-1.25 (a gentle tilt until replies are measured)."""
    rates = kind_rates(ctx)
    mixes = mix(ctx)
    e_all = expected_p100("all", mixes, rates) or 1.0
    return {g: round(min(1.25, max(0.8, expected_p100(g, mixes, rates) / e_all)), 3)
            for g in groups if g != "all"}


def expected_by_group(ctx, groups) -> dict[str, float]:
    """{group: E_g / 100} (positives per accepted send) - source_score's shrink target from 10 positives on."""
    rates = kind_rates(ctx)
    mixes = mix(ctx)
    return {g: expected_p100(g, mixes, rates) / 100 for g in groups}


def share_cap(ctx, budget: str, group: str | None, daily: int) -> int | None:
    """The group's daily units of a shared budget, or None (no extra limit: switched off, not a shared budget, or a
    group the split doesn't cover)."""
    if not group or budget not in BUDGETS or group in NEVER or not enabled(ctx):
        return None
    s = cached_shares(ctx, budget)
    if group not in s:
        return None
    return max(1, int(daily * s[group]))


def order_jobs(ctx, jobs: list) -> list:
    """Find-lane jobs due at once, highest source weight first (stable; jobs without a source group keep 1.0 and
    their place; 'supply' always first). Only when switched on."""
    if not enabled(ctx) or len(jobs) < 2:
        return list(jobs)
    w = {}
    t = cached_weights(ctx)
    for j in jobs:
        w[j.name] = 9.0 if j.name == "supply" else t.get(FIND_JOBS.get(j.name, ""), 1.0)
    return sorted(jobs, key=lambda j: -w[j.name])


def brave_weights(ctx) -> dict[str, float]:
    """Card A item 2 (OFF with the same switch): Brave's free share by template. Each template's run weight (LEAD3's
    template yields stay as they are) is multiplied by E_t / median E_t, clamped 0.5-2.0: E_t = positives per 100
    expected from the kind mix of the form-ready firms its queries found (30 days; below MIN_MIX firms, the kind its
    own words name), so finder templates (leak detection, EICR, FRA) and block-manager look-ups keep priority over
    letting-agent ones. Dead templates (weight 0) stay out (keywords.pick never picks them). {} when off.
    -> {template (the query without its area, lower case): factor}, cached CACHE_MIN minutes."""
    if not enabled(ctx):
        return {}
    key = "finder_value_brave"
    raw = ctx.db.kv_get(key)
    if raw:
        try:
            d = json.loads(raw)
            if d.get("at", "") > (ctx.now() - timedelta(minutes=CACHE_MIN)).isoformat():
                return d["w"]
        except (ValueError, KeyError):
            pass
    try:
        w = brave_table(ctx)
    except Exception:                                    # noqa: BLE001
        w = {}
    try:
        ctx.db.kv_set(key, json.dumps({"at": ctx.now().isoformat(), "w": w}))
    except Exception:                                    # noqa: BLE001
        pass
    return w


def template_of(query: str, area: str | None) -> str:
    from .keywords import firm_type_of
    return firm_type_of(query or "", area).lower()


def brave_table(ctx) -> dict[str, float]:
    rates = kind_rates(ctx)
    rows = ctx.db.all("SELECT query, area, segment FROM keywords WHERE source='brave' AND retired=0 AND weight>0")
    tpl_of = {r["query"]: template_of(r["query"], r["area"]) for r in rows}
    own = {}
    for r in rows:
        t = tpl_of[r["query"]]
        own.setdefault(t, kind_of(t, r["segment"]))
    mixes: dict[str, Counter] = {}
    for f in _firm_kinds(ctx, "f.source='brave' AND f.channel='form' AND f.status IN ('verified','contacted',"
                              "'replied') AND COALESCE(f.checked_at, f.created_at) >= datetime('now', '-30 days')", ()):
        t = tpl_of.get(f["keyword"] or "")
        if t:
            mixes.setdefault(t, Counter())[f["kind"]] += 1
    e = {}
    for t, k in own.items():
        m = mixes.get(t) or Counter()
        n = sum(m.values())
        e[t] = sum(m[x] / n * rates[x]["p"] for x in KINDS) if n >= MIN_MIX else rates[k]["p"]
    vals = [v for v in e.values() if v > 0]
    med = statistics.median(vals) if vals else 0.0
    return {t: (round(min(CLAMP[1], max(CLAMP[0], v / med)), 3) if med > 0 else 1.0) for t, v in e.items()}


def kind_factor(kind: str) -> float:
    return KIND_FACTOR.get(kind, 1.0)


# ------------------------------------------------------------------ report
def report_lines(ctx) -> list[str]:
    rates = kind_rates(ctx)
    lines = [f"Source value (R3 card A) - {'ON' if enabled(ctx) else 'OFF (finder.value.enabled: false)'}; "
             "value = form-ready per unit x sum(kind mix x positives per 100 accepted)",
             "Positives per 100 accepted, by kind (prior -> with the bot's own 60 days): " +
             ", ".join(f"{k} {c['prior']:g} -> {c['p']:g} ({c['positive']}+/{c['optout']}- of {c['accepted']})"
                       for k, c in rates.items())]
    for budget in BUDGETS:
        t = table(ctx, budget)
        lines.append(f"Budget {budget}: weight 0.5-2.0 vs the median, 1.0 below {MIN_READY} form-ready in 30 days; "
                     f"shares with a {FLOOR:.0%} floor")
        for g, r in sorted(t.items(), key=lambda kv: -kv[1]["value"]):
            m = ", ".join(f"{k} {v}" for k, v in sorted(r["mix"].items(), key=lambda kv: -kv[1])[:4]) or "-"
            lines.append(f"  {g}: form-ready 7d {r['ready_7d']} / 30d {r['ready_30d']} | {r['per_unit']:g} "
                         f"{r['unit_from']} | mix {m} | E {r['e_p100']:g}/100 | value {r['value']:g} | "
                         f"weight x{r['weight']:g} | share {r['share']:.0%}")
    lines.append("Never split: CH bulk (x1.0, every run), robots, per-host delays, cooldowns, quota.py's low rule, "
                 "gates.")
    bw = brave_table(ctx)
    if bw:
        lines.append("Brave templates (x on LEAD3's run weight when on): " + ", ".join(
            f"{t} x{w:g}" for t, w in sorted(bw.items(), key=lambda kv: -kv[1])[:12]))
    return lines


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.value",
                                 description="Read-only: what each source is worth per shared budget unit")
    ap.add_argument("--report", action="store_true", help="print the report (the default; nothing is changed)")
    ap.add_argument("--db", help="database path (default: the bot's)")
    from pathlib import Path
    from ..audit import RODB
    from ..config import load_settings
    from ..limits import Limits
    from ..tools.forms_rate import RoCtx
    st = load_settings()
    a = ap.parse_args(argv)
    db = RODB(a.db or st.db_path)
    tun = getattr(st, "tunable_path", None) or (Path(st.limits_path).parent / "tunable.yaml")
    rc = RoCtx(db, Limits(st.limits_path), st, tunables_path=tun)
    print("\n".join(report_lines(rc)))
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
