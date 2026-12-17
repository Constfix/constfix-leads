"""Keyword bank (table `keywords`): seeded from tunables seed_keywords x areas, scored by results.

What counts (Ray, 15 Dec: "we only care about form leads with no captcha"): the `verified` column holds FORM
YIELD = firms from this keyword that passed the checker with a usable contact form and no CAPTCHA (channel
'form', or a form actually sent), not just any verified firm. Picking, variants and retiring all use it, so
keywords and slices that only produce email-only or CAPTCHA sites fade out and are retired.

weight = segment weight x keyword weight (tunables keyword_weights, default 1). The brain adjusts `weight`
directly in the table later. Selection is weighted random sampling without replacement (seeded by day), so
low-weight segments still get some runs. Keywords with runs >= 4 and nothing verified are retired.
"""
from __future__ import annotations

import hashlib
import json
import random
import re

SEARCH_SOURCES = ("brave", "places")
GOOD_STATUSES = ("verified", "contacted", "replied")
POSITIVE_REPLIES = ("interested", "job", "price", "certs", "call", "keep_on_file")
COOLDOWN_DAYS = 14

# Inner London postcode districts ("managing agent [postcode]"); outer London is covered by the boroughs.
LONDON_DISTRICTS = ([f"E{i}" for i in [*range(1, 19), 20]] + ["E1W"] + [f"EC{i}" for i in range(1, 5)]
                    + [f"N{i}" for i in range(1, 23)] + [f"NW{i}" for i in range(1, 12)]
                    + [f"SE{i}" for i in range(1, 29)] + [f"SW{i}" for i in range(1, 21)]
                    + [f"W{i}" for i in range(1, 15)] + ["WC1", "WC2"])

# Rule-based synonyms for variants of strong keywords: phrase -> alternatives.
SYNONYMS = {
    "block management company": ["block managers", "block management"],
    "rtm managing agent": ["right to manage managing agent"],
    "managing agent": ["managing agents", "property managing agent"],
    "leasehold management": ["leasehold property management", "service charge management"],
    "lettings and property management": ["letting agent property management", "lettings agent"],
    "residential property management": ["property management company", "residential block management"],
    "fire risk assessor": ["fire risk assessment company", "fire safety consultant"],
    "eicr testing company": ["electrical testing company", "landlord electrical certificate"],
    "epc assessor": ["energy assessor", "domestic energy assessor"],
    "leak detection company": ["leak detection specialist", "trace and access company"],
    "drainage cctv survey": ["drain survey company", "cctv drain survey"],
    "asbestos survey company": ["asbestos surveyor", "asbestos consultant"],
    "building surveyor": ["chartered building surveyor", "building surveying firm"],
    "loss adjuster": ["loss adjusters", "loss assessor"],
    "property restoration company": ["flood restoration company", "fire and flood restoration"],
    "hmo management": ["hmo letting agent", "hmo property management"],
    "serviced accommodation management": ["serviced apartment management", "short let management"],
    "house clearance company": ["probate house clearance"],
    "company": ["firm"],
}


def _areas(ctx, segment: str, template: str) -> list[str]:
    towns = ctx.tunables.get("areas", "towns", default=[]) or []
    boroughs = ctx.tunables.get("areas", "boroughs", default=[]) or []
    by_postcode = segment == "core" and "manag" in template.lower()     # managing agents work by postcode
    return boroughs + towns + (LONDON_DISTRICTS if by_postcode else [])


def firm_type_of(query: str, area: str | None) -> str:
    q = query.replace(area, "") if area else query
    return re.sub(r"\s+", " ", q.replace('"', " ").replace("contact us", " ")).strip()   # exact-phrase templates


# LEAD3 16 Dec (research R1 round 6): exact-phrase templates aimed at Ray's client profile (small independent block
# managers outside central London) run ON TRIAL (tunables seed_keywords_trial): on the outer boroughs and the
# commuter towns only, and a template is kept only at TRIAL_KEEP+ form-capable firms per query after TRIAL_RUNS runs
# (trial_review). Central London results are big / known agents and directories.
TRIAL_RUNS = 3
TRIAL_KEEP = 0.5
CENTRAL = {"City of London", "Westminster", "Camden", "Islington", "Kensington and Chelsea", "Hammersmith and Fulham",
           "Lambeth", "Southwark", "Tower Hamlets", "Hackney", "Wandsworth"}


def _trial_areas(ctx) -> list[str]:
    towns = ctx.tunables.get("areas", "towns", default=[]) or []
    boroughs = ctx.tunables.get("areas", "boroughs", default=[]) or []
    return [b for b in boroughs if b not in CENTRAL] + towns


def _split(template: str) -> tuple[str, str]:
    a, _, b = template.partition("{area}")
    return a, b


def seed(ctx) -> int:
    """Insert any missing seed keywords (cheap no-op when seeds, areas and weights are unchanged). LEAD3: a template
    whose keyword_weights entry changed also re-weights its existing rows (it used to reach new rows only, so a
    dead template set to 0 kept running): ratio new / old, so the brain's per-row learning is kept; 0 switches the
    template off. Trial templates (seed_keywords_trial) run on the outer boroughs and towns (trial_review)."""
    seeds = ctx.tunables.get("seed_keywords", default={}) or {}
    trial = ctx.tunables.get("seed_keywords_trial", default={}) or {}
    segs = ctx.tunables.get("segments", default={}) or {}
    kw_w = ctx.tunables.get("keyword_weights", default={}) or {}
    areas = ctx.tunables.get("areas", default={})
    sig = hashlib.sha256(json.dumps([seeds, trial, areas, kw_w, sorted(segs)], sort_keys=True).encode()).hexdigest()
    if ctx.db.kv_get("finder_keywords_sig") == sig:
        return 0
    rows = []
    for group, is_trial in ((seeds, False), (trial, True)):
        for segment, templates in group.items():
            seg_w = float((segs.get(segment) or {}).get("weight", 0.5))
            for t in templates:
                w = seg_w * float(kw_w.get(t, 1.0))
                sources = (("brave",) if is_trial else SEARCH_SOURCES) if "{area}" in t else ("brave",)
                where = (_trial_areas(ctx) if is_trial else _areas(ctx, segment, t)) if "{area}" in t else [None]
                for area in where:
                    q = t.replace("{area}", area) if area else t
                    rows += [(q, segment, area, src, w) for src in sources]
    before = ctx.db.scalar("SELECT COUNT(*) FROM keywords", default=0)
    conn = ctx.db.conn
    conn.execute("BEGIN")
    conn.executemany("INSERT OR IGNORE INTO keywords(query, segment, area, source, weight) VALUES (?,?,?,?,?)", rows)
    conn.execute("COMMIT")
    added = ctx.db.scalar("SELECT COUNT(*) FROM keywords", default=0) - before
    _reweight(ctx, {**{t: s for s, ts in seeds.items() for t in ts}, **{t: s for s, ts in trial.items() for t in ts}},
              kw_w, segs)
    ctx.db.kv_set("finder_keywords_sig", sig)
    ctx.db.log_event("keywords_seeded", data={"added": added})
    return added


def _rows_of(ctx, template: str, k: str = "") -> tuple[str, tuple]:
    """WHERE clause + params for a template's keyword rows (search sources only); k: the table alias ('k.')."""
    if "{area}" in template:
        a, b = _split(template)
        return (f"{k}source IN ('brave','places') AND {k}area IS NOT NULL AND {k}query = ? || {k}area || ?", (a, b))
    return f"{k}source IN ('brave','places') AND {k}query = ?", (template,)


def _made_with(ctx, template: str, segment: str, segs: dict) -> float | None:
    """The template weight its rows were made with (their most common weight / the segment weight), None: no rows."""
    seg_w = float((segs.get(segment) or {}).get("weight", 0.5))
    where, params = _rows_of(ctx, template)
    r = ctx.db.one(f"SELECT weight, COUNT(*) n FROM keywords WHERE {where} GROUP BY weight ORDER BY n DESC LIMIT 1",
                   params)
    if r is None:
        return None
    return round(float(r["weight"]) / seg_w, 6) if seg_w > 0 else float(r["weight"])


def _reweight(ctx, templates: dict, kw_w: dict, segs: dict) -> None:
    raw = ctx.db.kv_get("keyword_weights_applied")
    first = raw is None                   # first run with this code (live: rows made with the v16 weights)
    done = json.loads(raw or "{}")
    changed = []
    for t, segment in templates.items():
        new = float(kw_w.get(t, 1.0))
        old = float(done.get(t, 1.0)) if not first else _made_with(ctx, t, segment, segs)
        if old is None:                   # no rows yet: the new ones were just made with the new weight
            done[t] = new
            continue
        if abs(new - old) < 1e-9:
            continue
        where, params = _rows_of(ctx, t)
        if new <= 0:
            ctx.db.execute(f"UPDATE keywords SET weight=0 WHERE {where}", params)
        elif old <= 0:
            seg_w = float((segs.get(segment) or {}).get("weight", 0.5))
            ctx.db.execute(f"UPDATE keywords SET weight=? WHERE {where}", (seg_w * new, *params))
        else:
            ctx.db.execute(f"UPDATE keywords SET weight=weight*? WHERE {where} AND weight>0", (new / old, *params))
        changed.append([t, old, new])
        done[t] = new
    for t in templates:
        done.setdefault(t, float(kw_w.get(t, 1.0)))
    ctx.db.kv_set("keyword_weights_applied", json.dumps(done))
    if changed:
        ctx.db.log_event("keyword_weights_applied", data={"templates": changed})


def trial_review(ctx) -> list[str]:
    """A trial template (tunables seed_keywords_trial) is kept only at TRIAL_KEEP+ form-capable firms per query once
    its rows have TRIAL_RUNS runs and nothing they found waits for the checker; else it is switched off (weight 0,
    never deleted). Each template is judged once (kv keyword_trial:<template>). -> templates switched off."""
    trial = ctx.tunables.get("seed_keywords_trial", default={}) or {}
    off = []
    for t in (t for ts in trial.values() for t in ts):
        if ctx.db.kv_get(f"keyword_trial:{t}"):
            continue
        where, params = _rows_of(ctx, t)
        r = ctx.db.one(f"SELECT COALESCE(SUM(runs),0) runs, COALESCE(SUM(verified),0) forms FROM keywords WHERE {where}",
                       params)
        if int(r["runs"]) < TRIAL_RUNS:
            continue
        kwhere, _ = _rows_of(ctx, t, "k.")
        waiting = ctx.db.scalar(
            f"SELECT COUNT(*) FROM firms f JOIN keywords k ON f.keyword=k.query AND f.source=k.source WHERE {kwhere} "
            f"AND f.status IN ('found','checking')", params, default=0)
        if waiting:
            continue
        rate = int(r["forms"]) / int(r["runs"])
        keep = rate >= TRIAL_KEEP
        if not keep:
            ctx.db.execute(f"UPDATE keywords SET weight=0 WHERE {where}", params)
            off.append(t)
        ctx.db.kv_set(f"keyword_trial:{t}", "kept" if keep else "off")
        ctx.db.log_event("keyword_trial", data={"template": t, "runs": int(r["runs"]), "forms": int(r["forms"]),
                                                "per_query": round(rate, 2), "kept": keep})
    return off


def ensure(ctx, query: str, source: str, segment: str | None = None, area: str | None = None,
           weight: float = 1.0) -> int:
    """Get or create a keyword row (used for Companies House and directory 'queries')."""
    ctx.db.execute("INSERT OR IGNORE INTO keywords(query, segment, area, source, weight) VALUES (?,?,?,?,?)",
                   (query, segment, area, source, weight))
    return ctx.db.scalar("SELECT id FROM keywords WHERE query=? AND source=?", (query, source))


def pick(ctx, source: str, n: int, segments: tuple[str, ...] | None = None, exclude: tuple[str, ...] = ()) -> list:
    """Next n queries for a source: not retired, not run in the last COOLDOWN_DAYS, weighted by performance.
    exclude: segments never picked (LEAD3: Brave's 'portals')."""
    if n <= 0:
        return []
    rows = ctx.db.all(
        "SELECT * FROM keywords WHERE source=? AND retired=0 AND weight>0 "
        "AND (last_run IS NULL OR last_run < datetime('now', ?))", (source, f"-{COOLDOWN_DAYS} days"))
    if segments:
        rows = [r for r in rows if r["segment"] in segments]
    if exclude:
        rows = [r for r in rows if r["segment"] not in exclude]
    segs = ctx.tunables.get("segments", default={}) or {}
    seg_w = {k: float((v or {}).get("weight", 0.5)) for k, v in segs.items()}
    rows = [r for r in rows if r["segment"] not in seg_w or seg_w[r["segment"]] > 0]   # a segment at 0 is switched off
    if any(r["segment"] == "subcontract_partner" for r in rows):    # SOURCES-ON: the subcontract phrases only while
        from . import kwbank                                         # limits contact_rules.subcontract_lane is on
        if not kwbank.subcontract_on(getattr(ctx, "limits", None)):
            rows = [r for r in rows if r["segment"] != "subcontract_partner"]
    age = {}
    if source == "companies_house":
        from .companies_house import allowed_code, slice_age_factor
        rows = [r for r in rows if allowed_code(r["query"])]
        today = ctx.now().date()
        age = {r["id"]: slice_age_factor(r["query"], today) for r in rows}   # BLOCKB: young year slices first
    rng = random.Random(f"{ctx.now().date()}:{source}")
    bf: dict = {}
    if source == "brave":                  # KEYWORDS 17 Dec (limits finder.keyword_bank.brave): measured form firms per
        try:                               # search of each template, over all its places
            from . import kwbank
            if kwbank.settings(getattr(ctx, "limits", None))["brave"]:
                bf = kwbank.brave_factors(ctx.db)
        except Exception:                  # noqa: BLE001 - never stops a search
            bf = {}
    tw: dict = {}
    if source == "brave":                  # B6 (R3 card A, OFF with finder.value): template x kind-mix value
        try:
            from .value import brave_weights, template_of
            tw = brave_weights(ctx)
        except Exception:                  # noqa: BLE001
            tw = {}

    def key(r):
        cur = seg_w.get(r["segment"], 1.0)
        score = r["weight"] * cur * (1 + 2 * r["verified"] + 5 * r["positive"] + 0.2 * r["found"]) / (1 + r["runs"])
        score *= age.get(r["id"], 1.0)
        if tw:
            score *= tw.get(template_of(r["query"], r["area"]), 1.0)
        if bf:
            score *= bf.get(kwbank.template_of(r["query"], r["area"]), 1.0)
        return rng.random() ** (1.0 / max(score, 1e-6))

    return sorted(rows, key=key, reverse=True)[:n]


def mark_run(ctx, keyword_id: int, found: int) -> None:
    ctx.db.execute("UPDATE keywords SET runs=runs+1, found=found+?, last_run=datetime('now') WHERE id=?",
                   (found, keyword_id))


# A firm counts when it has a usable contact form without CAPTCHA: the checker chose the form channel, or a form
# really went to it; and nothing recorded a CAPTCHA on its form.
FORM_OK = ("(f.channel='form' OR EXISTS (SELECT 1 FROM messages m WHERE m.firm_id=f.id AND m.channel='form' "
           "AND m.status='sent')) AND COALESCE(f.form_notes,'') NOT LIKE '%\"captcha\": true%'")


def form_yield(ctx, source: str | None = None) -> dict[str, int]:
    """Usable no-CAPTCHA form firms per source (or for one source): what discovery is judged on."""
    good = ",".join("?" * len(GOOD_STATUSES))
    sql = (f"SELECT f.source, COUNT(*) n FROM firms f WHERE f.status IN ({good}) AND {FORM_OK}"
           + (" AND f.source=?" if source else "") + " GROUP BY f.source")
    return {r["source"]: r["n"] for r in ctx.db.all(sql, (*GOOD_STATUSES, *([source] if source else [])))}


def refresh_stats(ctx) -> None:
    """Recompute found / verified / positive from the firms table (checker and replies move them on)."""
    ctx.db.execute("CREATE INDEX IF NOT EXISTS firms_keyword_source ON firms(keyword, source)")
    good = ",".join("?" * len(GOOD_STATUSES))
    pos = ",".join("?" * len(POSITIVE_REPLIES))
    ctx.db.execute(f"""
        UPDATE keywords SET
          found = (SELECT COUNT(*) FROM firms f WHERE f.keyword=keywords.query AND f.source=keywords.source),
          verified = (SELECT COUNT(*) FROM firms f WHERE f.keyword=keywords.query AND f.source=keywords.source
                      AND f.status IN ({good}) AND {FORM_OK}),
          positive = (SELECT COUNT(*) FROM firms f WHERE f.keyword=keywords.query AND f.source=keywords.source
                      AND (EXISTS (SELECT 1 FROM outcomes o WHERE o.firm_id=f.id
                                   AND o.outcome IN ('interested','added_to_list','job'))
                           OR EXISTS (SELECT 1 FROM replies r WHERE r.firm_id=f.id AND r.category IN ({pos}))))
        WHERE EXISTS (SELECT 1 FROM firms f WHERE f.keyword=keywords.query AND f.source=keywords.source)
    """, (*GOOD_STATUSES, *POSITIVE_REPLIES))


def retire(ctx) -> int:
    """Retire keywords with runs >= 4 and no usable form firm (and nothing still waiting for the checker)."""
    cur = ctx.db.execute("""
        UPDATE keywords SET retired=1 WHERE retired=0 AND runs>=4 AND verified=0
        AND NOT EXISTS (SELECT 1 FROM firms f WHERE f.keyword=keywords.query AND f.source=keywords.source
                        AND f.status IN ('found','checking'))""")
    if cur.rowcount:
        ctx.db.log_event("keywords_retired", data={"n": cur.rowcount})
    try:                                  # LEAD3: trial templates kept or switched off on their measured yield
        trial_review(ctx)
    except Exception as e:                # noqa: BLE001 - a review never stops discovery
        ctx.db.log_event("source_error", source="keywords:trial", data={"error": type(e).__name__})
    return cur.rowcount


def variants(query: str) -> list[str]:
    out = []
    low = query.lower()
    for phrase, alts in SYNONYMS.items():
        if re.search(rf"\b{re.escape(phrase)}\b", low):
            for alt in alts:
                v = re.sub(rf"\b{re.escape(phrase)}\b", alt, query, count=1, flags=re.I)
                if v.lower() != low and v not in out:
                    out.append(v)
            if phrase != "company":
                break       # first (most specific) phrase only, plus nothing else
    return out


def add_variants(ctx, min_verified: int = 2, limit: int = 30) -> int:
    """Add synonym variants of strong search keywords (verified >= min_verified) at 0.8 x parent weight."""
    strong = ctx.db.all(
        "SELECT * FROM keywords WHERE retired=0 AND source IN (?,?) AND verified>=? ORDER BY verified DESC",
        (*SEARCH_SOURCES, min_verified))
    added = 0
    for r in strong:
        for v in variants(r["query"]):
            cur = ctx.db.execute(
                "INSERT OR IGNORE INTO keywords(query, segment, area, source, weight) VALUES (?,?,?,?,?)",
                (v, r["segment"], r["area"], r["source"], round(r["weight"] * 0.8, 4)))
            added += cur.rowcount
            if added >= limit:
                break
        if added >= limit:
            break
    if added:
        ctx.db.log_event("keyword_variants", data={"added": added})
    return added
