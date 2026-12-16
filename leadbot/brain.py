"""Weekly learning + the paid-vs-free source trial. Changes only tunables (never limits).

What it may change: keyword weights, source weights, segment weights, subject variant, send-hour weights.
What it can't: anything in config/limits.yaml, suppression lists, rules, the budget cap.
A weight of 0 means switched off on purpose (by Ray or a person): the brain never raises it.

What counts as a good result (Ray, 15 Dec: "we only care about form leads with no captcha"): sources and
keywords are judged by FORM YIELD = firms that passed the checker with a usable contact form and no CAPTCHA
(finder.keywords.FORM_OK), per firm found.
"""
from __future__ import annotations

from collections import defaultdict

from .finder import keywords as kwbank
from .finder.keywords import FORM_OK
from .report import weekly_window

MIN_SENDS_PER_VARIANT = 50
POSITIVE = ("interested", "job", "price", "certs", "call", "keep_on_file", "question")

# Pre-approved subject lines (all pass the phrase checker; no Re:/Fwd:, no hype)
SUBJECT_LIBRARY = [
    "Repairs contractor for {firm}",
    "{firm} - repairs and maintenance cover",
    "Approved contractor enquiry - {firm}",
    "Repairs and maintenance for {firm}'s buildings",
    "A repairs contractor for your blocks",
]


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def source_stats(ctx, since: str | None = None) -> dict[str, dict]:
    """Per source: found, verified, contacted, replies, positive, jobs, cost."""
    db = ctx.db
    where, params = ("WHERE f.created_at>=?", (since,)) if since else ("", ())
    rows = db.all(
        f"""SELECT f.source AS source,
                   COUNT(*) AS found,
                   SUM(f.status IN ('verified','contacted','replied')) AS verified,
                   SUM(f.status IN ('verified','contacted','replied') AND {FORM_OK}) AS forms,
                   SUM(f.status IN ('contacted','replied')) AS contacted,
                   SUM(EXISTS(SELECT 1 FROM replies r WHERE r.firm_id=f.id AND r.category NOT IN ('bounce','ooo','autoack','newsletter'))) AS replies,
                   SUM(EXISTS(SELECT 1 FROM replies r WHERE r.firm_id=f.id AND r.category IN {POSITIVE})) AS positive,
                   SUM(EXISTS(SELECT 1 FROM outcomes o WHERE o.firm_id=f.id AND o.outcome='job')) AS jobs,
                   SUM(EXISTS(SELECT 1 FROM replies r WHERE r.firm_id=f.id AND r.category='bounce')) AS bounces
            FROM firms f {where} GROUP BY f.source""",
        params,
    )
    out = {r["source"]: dict(r) for r in rows}
    # attribute paid spend to the source of the same name (places, brave, hunter); verification is shared
    spend_rows = db.all("SELECT provider, SUM(cost_usd) c FROM spend " + ("WHERE ts>=? " if since else "") +
                        "GROUP BY provider", (since,) if since else ())
    spend = {r["provider"]: r["c"] or 0 for r in spend_rows}
    for src, d in out.items():
        key = src.split(":")[0]
        d["cost_usd"] = round(spend.get(key, 0.0), 2)
        d["cost_per_verified"] = round(d["cost_usd"] / d["verified"], 2) if d["verified"] else None
        d["cost_per_form"] = round(d["cost_usd"] / d["forms"], 2) if d["forms"] else None
        d["positive_per_usd"] = round(d["positive"] / d["cost_usd"], 3) if d["cost_usd"] else None
    return out


def adjust_keywords(ctx) -> list[str]:
    """Keyword / slice weights by form yield per firm found (keywords.verified holds the form-yield count).
    Needs at least 10 firms found to judge; zero weights stay zero."""
    changes = []
    for k in ctx.db.all("SELECT * FROM keywords WHERE retired=0 AND weight>0 AND found>=10"):
        rate = (k["verified"] + 3 * k["positive"]) / k["found"]
        new = _clamp(k["weight"] * (1.25 if rate >= 0.3 else 0.8 if rate < 0.08 else 1.0), 0.2, 3.0)
        if abs(new - k["weight"]) > 1e-9:
            ctx.db.execute("UPDATE keywords SET weight=? WHERE id=?", (new, k["id"]))
            changes.append(f"keyword '{k['query']}' {k['weight']:.2f}->{new:.2f} (form leads {k['verified']}"
                           f"/{k['found']})")
    return changes


def _by_source_key(stats: dict) -> dict:
    """'directory:tpo' etc. are added up under the tunables key 'directories'."""
    out: dict[str, dict] = {}
    for src, d in stats.items():
        key = "directories" if src.startswith("directory") else src.split(":")[0]
        agg = out.setdefault(key, {"found": 0, "verified": 0, "forms": 0})
        agg["found"] += d.get("found") or 0
        agg["verified"] += d.get("verified") or 0
        agg["forms"] += d.get("forms") or 0
    return out


def adjust_sources(ctx, stats: dict) -> list[str]:
    stats = _by_source_key(stats)
    weights = ctx.tunables.get("sources") or {}
    changes = []
    for src, w in weights.items():
        d = stats.get(src)
        if not isinstance(w, (int, float)) or w <= 0 or not d or d["found"] < 30:
            continue                    # switched off on purpose, or too little data to judge
        form_rate = (d["forms"] or 0) / d["found"]
        new = _clamp(w * (1.2 if form_rate >= 0.25 else 0.85 if form_rate < 0.05 else 1.0), 0.1, 3.0)
        if abs(new - w) > 1e-9:
            weights[src] = round(new, 3)
            changes.append(f"source {src} {w}->{weights[src]} (no-CAPTCHA form leads {form_rate:.0%} of "
                           f"{d['found']} found)")
    if changes:
        ctx.tunables.set(["sources"], weights, "weekly brain: source yield")
    return changes


def adjust_segments(ctx) -> list[str]:
    db = ctx.db
    segs = ctx.tunables.get("segments") or {}
    changes = []
    for name, cfg in segs.items():
        sent = db.scalar("SELECT COUNT(*) FROM messages m JOIN firms f ON f.id=m.firm_id "
                         "WHERE f.segment=? AND m.status='sent'", (name,), 0)
        if sent < 40:
            continue
        pos = db.scalar(f"SELECT COUNT(*) FROM replies r JOIN firms f ON f.id=r.firm_id "
                        f"WHERE f.segment=? AND r.category IN {POSITIVE}", (name,), 0)
        rate = pos / sent
        w = cfg.get("weight", 1.0)
        if not w or w <= 0:
            continue                    # switched off on purpose: never raised
        new = _clamp(w * (1.15 if rate >= 0.03 else 0.9 if rate < 0.005 else 1.0), 0.1, 2.0)
        if abs(new - w) > 1e-9:
            segs[name]["weight"] = round(new, 3)
            changes.append(f"segment {name} {w}->{segs[name]['weight']} (positive {rate:.1%} of {sent})")
    if changes:
        ctx.tunables.set(["segments"], segs, "weekly brain: segment replies")
    return changes


def ab_subjects(ctx) -> list[str]:
    db = ctx.db
    rows = db.all("SELECT m.variant v, COUNT(*) n, "
                  "SUM(EXISTS(SELECT 1 FROM replies r WHERE r.message_id=m.id AND r.category NOT IN ('bounce','ooo','autoack','newsletter','stop','complaint'))) good "
                  "FROM messages m WHERE m.channel='email' AND m.status='sent' AND m.kind='first' "
                  "AND m.variant IS NOT NULL GROUP BY m.variant")
    stats = {r["v"]: (r["n"], r["good"] or 0) for r in rows}
    variants = ctx.tunables.get("email", "subject_variants") or {}
    if len(stats) < 2 or any(n < MIN_SENDS_PER_VARIANT for n, _ in stats.values()):
        return []
    best = max(stats, key=lambda v: stats[v][1] / stats[v][0])
    worst = min(stats, key=lambda v: stats[v][1] / stats[v][0])
    if best == worst or best not in variants or worst not in variants:
        return []
    used = set(variants.values())
    fresh = next((s for s in SUBJECT_LIBRARY if s not in used), None)
    if not fresh:
        return []
    old = variants[worst]
    variants[worst] = fresh
    ctx.tunables.set(["email", "subject_variants"], variants, f"A/B: '{variants[best]}' won")
    # new variant label so old stats don't mix with the new line
    ctx.db.execute("UPDATE messages SET variant=variant||'_old' WHERE variant=?", (worst,))
    return [f"subject '{old}' replaced by '{fresh}' (winner: '{variants[best]}')"]


def adjust_send_hours(ctx) -> list[str]:
    rows = ctx.db.all("SELECT CAST(strftime('%H', m.sent_at) AS INTEGER) h, COUNT(*) n, "
                      "SUM(EXISTS(SELECT 1 FROM replies r WHERE r.message_id=m.id AND r.category NOT IN ('bounce','ooo','autoack','newsletter'))) good "
                      "FROM messages m WHERE m.channel='email' AND m.status='sent' GROUP BY h")
    weights = ctx.tunables.get("email", "send_hours_weights") or {}
    total_n = sum(r["n"] for r in rows)
    if total_n < 300:
        return []
    avg = sum((r["good"] or 0) for r in rows) / total_n
    changes = []
    for r in rows:
        if r["n"] < 30 or avg == 0:
            continue
        # sent_at is UTC; UK hour differs by DST, close enough for weighting
        key = str(r["h"])
        cur = float(weights.get(key, weights.get(r["h"], 1)))
        rate = (r["good"] or 0) / r["n"]
        new = _clamp(cur * (1.1 if rate > avg * 1.2 else 0.9 if rate < avg * 0.8 else 1.0), 0.2, 3.0)
        if abs(new - cur) > 1e-9:
            weights[key] = round(new, 2)
            changes.append(f"hour {key}: {cur}->{weights[key]}")
    if changes:
        ctx.tunables.set(["email", "send_hours_weights"], weights, "weekly brain: reply rate by hour")
    return changes


def weekly(ctx) -> str:
    kwbank.refresh_stats(ctx)           # keyword form yield up to date before judging
    from .finder import health
    recovered = health.recover(ctx)     # sources backed off by the daily health check that yield again
    stats7 = source_stats(ctx, weekly_window(ctx, 7))
    changes = recovered + adjust_keywords(ctx) + adjust_sources(ctx, source_stats(ctx)) + adjust_segments(ctx) + \
        ab_subjects(ctx) + adjust_send_hours(ctx)
    try:                                # form wordings: favour the best one once each has 30+ sends
        from .outreach_mail.writer import apply_best_variants
        changes += apply_best_variants(ctx)
    except Exception as e:
        ctx.db.log_event("brain_variants_error", data={"error": type(e).__name__})
    ctx.db.log_event("brain_weekly", data={"changes": changes})
    lines = ["🧠 Weekly learning"]
    if stats7:
        lines.append("Last 7 days by source (found / no-CAPTCHA form leads / replies / positive):")
        for src, d in sorted(stats7.items(), key=lambda kv: (-(kv[1]["forms"] or 0), -(kv[1]["positive"] or 0))):
            lines.append(f"  {src}: {d['found']} / {d['forms'] or 0} / {d['replies'] or 0} / {d['positive'] or 0}")
    lines.append("Changes: " + ("; ".join(changes[:12]) if changes else "none needed yet (not enough data)"))
    llm_cost = ctx.budget.spent_usd("llm")
    lines.append(f"AI writing cost this month: ${llm_cost:.2f}")
    return "\n".join(lines)


def source_trial_report(ctx) -> str:
    """After 4 weeks (then monthly): is each paid source worth it?"""
    stats = source_stats(ctx, weekly_window(ctx, 28))
    free = [d for s, d in stats.items() if s.split(":")[0] in ("ch_bulk", "companies_house", "osm", "directory", "directories",
                                                                  "case_study", "seed")]
    free_pos = sum((d["positive"] or 0) for d in free)
    free_ver = sum((d["forms"] or 0) for d in free)
    lines = ["💷 Paid vs free sources (last 4 weeks)",
             f"Free sources: {free_ver} form leads (no CAPTCHA), {free_pos} positive replies, $0"]
    keep, cancel = [], []
    for s, d in stats.items():
        base = s.split(":")[0]
        if base not in ("places", "brave", "hunter", "mojeek"):
            continue
        lines.append(f"{base}: {d['forms'] or 0} form leads, {d['positive'] or 0} positive replies, "
                     f"${d['cost_usd']} (${d['cost_per_form'] or 0} per form lead)")
        if (d["positive"] or 0) > 0 and (d["cost_usd"] == 0 or (d["positive_per_usd"] or 0) > 0):
            keep.append(base)
        elif (d["forms"] or 0) >= max(10, free_ver // 4) and d["cost_usd"] < 20:
            keep.append(base)
        else:
            cancel.append(base)
    mv = ctx.budget.spent_usd("millionverifier")
    bounces = ctx.db.scalar("SELECT COUNT(*) FROM replies WHERE category='bounce' AND received_at>=?",
                            (weekly_window(ctx, 28),), 0)
    lines.append(f"MillionVerifier: ${mv:.2f}; bounces in 4 weeks: {bounces} (keep while it keeps bounces low)")
    if keep:
        lines.append("Keep: " + ", ".join(keep))
    if cancel:
        lines.append("Cancel: " + ", ".join(cancel) + " (the bot can't cancel subscriptions; please do it in each account)")
    for base in cancel:
        ctx.db.queue_for_ray("idea", f"Cancel {base} subscription", "Didn't beat the free sources in the 4-week test.")
    return "\n".join(lines)
