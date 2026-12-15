"""Pipeline target controller: keep about 1.5 days of form-ready firms waiting, no more.

form-ready = verified firms with a usable no-CAPTCHA form (keywords.FORM_OK) that haven't had a form yet.
Target = forms cap x 1.5. Below it, discovery is asked for (shortfall / recent form rate) new firms, capped by the
caller; at or above it, discovery rests, so we don't crawl thousands of sites for nothing. The 'found' backlog
only holds discovery back when it is more than the checker can get through in ~6 hours (its own measured pace,
firms checked in the last hour). Below target, the sources with the most form firms per firm found get a bigger
share of the run.
"""
from __future__ import annotations

import math

from .keywords import FORM_OK, GOOD_STATUSES

DAYS_AHEAD = 1.5
DEFAULT_RATE = 0.2          # before there is data: about 1 in 5 checked firms is form-ready
BACKLOG_HOURS = 6           # 'found' firms waiting: more than ~6 h of checker work holds discovery back
DEFAULT_CHECKS_PER_MIN = 18  # checker pace measured live on 15 Dec


def forms_cap(ctx) -> int:
    try:
        from ..forms.caps import forms_cap_today
        return int(forms_cap_today(ctx)) or 250
    except Exception:
        return 250


def form_ready(ctx) -> int:
    return ctx.db.scalar(
        f"SELECT COUNT(*) FROM firms f WHERE f.status='verified' AND {FORM_OK} "
        "AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.firm_id=f.id AND m.channel='form' AND m.status='sent')",
        default=0)


def in_check(ctx) -> int:
    return ctx.db.scalar("SELECT COUNT(*) FROM firms WHERE status IN ('found','checking')", default=0)


def form_rate(ctx, days: int = 7) -> float:
    good = ",".join("?" * len(GOOD_STATUSES))
    r = ctx.db.one(
        f"SELECT COUNT(*) AS checked, SUM(f.status IN ({good}) AND {FORM_OK}) AS forms FROM firms f "
        "WHERE f.checked_at >= datetime('now', ?) AND f.status NOT IN ('found','checking')",
        (*GOOD_STATUSES, f"-{days} days"))
    if not r or (r["checked"] or 0) < 30:
        return DEFAULT_RATE
    return min(0.8, max(0.05, (r["forms"] or 0) / r["checked"]))


def backlog_limit(ctx) -> int:
    """'found' firms the checker can do in BACKLOG_HOURS at its pace over the last hour."""
    last_hour = ctx.db.scalar("SELECT COUNT(*) FROM firms WHERE checked_at >= datetime('now','-60 minutes')",
                              default=0)
    per_min = max(DEFAULT_CHECKS_PER_MIN, last_hour / 60)
    return int(per_min * 60 * BACKLOG_HOURS)


def plan(ctx, max_new: int) -> tuple[int, dict]:
    """How many new firms this run should look for (<= max_new), and why."""
    target = math.ceil(forms_cap(ctx) * DAYS_AHEAD)
    ready, waiting, rate, limit = form_ready(ctx), in_check(ctx), form_rate(ctx), backlog_limit(ctx)
    info = {"target": target, "form_ready": ready, "in_check": waiting, "backlog_limit": limit,
            "form_rate": round(rate, 3)}
    if ready >= target:
        info["why"] = "enough form-ready firms"
        return 0, info
    if waiting >= limit:
        info["why"] = "checker backlog over ~6 h"
        return 0, info
    deficit = target - ready
    need = math.ceil(deficit / rate)
    info.update(deficit=deficit, why="below target")
    return max(0, min(max_new, need)), info


def source_factors(ctx, keys: list[str], days: int = 14) -> dict[str, float]:
    """Per source key: x0.5 .. x2 by form firms per firm found (recent); 1.0 without enough data."""
    from .health import key_of
    good = ",".join("?" * len(GOOD_STATUSES))
    rows = ctx.db.all(
        f"SELECT f.source AS source, COUNT(*) AS found, SUM(f.status IN ({good}) AND {FORM_OK}) AS forms "
        "FROM firms f WHERE f.created_at >= datetime('now', ?) AND f.status NOT IN ('found','checking') "
        "GROUP BY f.source", (*GOOD_STATUSES, f"-{days} days"))
    tot: dict[str, list[int]] = {}
    for r in rows:
        t = tot.setdefault(key_of(r["source"]), [0, 0])
        t[0] += r["found"] or 0
        t[1] += r["forms"] or 0
    out = {}
    for k in keys:
        found, forms = tot.get(k, [0, 0])
        out[k] = 1.0 if found < 20 else min(2.0, max(0.5, 0.5 + 6 * forms / found))
    return out
