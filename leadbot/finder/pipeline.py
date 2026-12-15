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
    """New form-ready firms the forms lane can use now, counted with the lane's own picker (so firms tried today,
    tick-box forms, CAPTCHA forms and contact-history blocks don't count: live 15 Dec the plain count said 103
    while the lane had 0). Falls back to the plain count if the lane's code can't be used."""
    try:
        from ..forms.submit import pick_firms, rotation_due
        big = 100_000
        rot = {r["id"] for r in rotation_due(ctx, big)}
        return sum(1 for r in pick_firms(ctx, big) if r["id"] not in rot)
    except Exception:
        return form_ready_plain(ctx)


def form_ready_plain(ctx) -> int:
    return ctx.db.scalar(
        f"SELECT COUNT(*) FROM firms f WHERE f.status='verified' AND {FORM_OK} "
        "AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.firm_id=f.id AND m.channel='form' AND m.status='sent')",
        default=0)


def rotation_ready(ctx) -> int:
    """Firms due for the 2-week form rotation now (the lane's own picker)."""
    try:
        from ..forms.submit import rotation_due
        return len(rotation_due(ctx, 100_000))
    except Exception:
        return 0


def forms_per_hour(ctx) -> tuple[float, float]:
    """(lane pace, today's actual pace) in forms per hour. Lane pace: what the lane does when it has firms, the
    lower of min_seconds_between (+20% average jitter) x forms workers and today's cap spread over the forms
    window (forms.window, 24/7 since 15 Dec; else the send window). Actual: real forms in the last 3 hours."""
    gap = float(ctx.limits.get("forms", "min_seconds_between", default=150) or 150)
    try:
        from ..forms.submit import forms_window, forms_workers
        win, workers = forms_window(ctx), forms_workers(ctx)
    except Exception:
        win, workers = ctx.limits.get("send_window", default={}) or {}, 1
    pace = workers * 3600 / (gap * 1.2)
    try:
        start = win.get("start") or "08:00"
        end = win.get("end") or "17:30"
        hours = (int(end[:2]) * 60 + int(end[3:5]) - int(start[:2]) * 60 - int(start[3:5])) / 60
        if hours > 0:
            pace = min(pace, forms_cap(ctx) / hours)
    except Exception:
        pass
    actual = ctx.db.scalar("SELECT COUNT(*) FROM messages WHERE channel='form' AND status IN ('sent','failed') "
                           "AND sent_at >= datetime('now','-3 hours')", default=0) / 3
    return round(pace, 1), round(actual, 1)


def supply_hours(ctx) -> dict:
    """Hours of form supply left: form-ready unsent firms the lane can use now (new + rotation due) / lane pace."""
    new, rot = form_ready(ctx), rotation_ready(ctx)
    pace, actual = forms_per_hour(ctx)
    return {"new": new, "rotation": rot, "pace": pace, "actual": actual,
            "hours": round((new + rot) / pace, 1) if pace else None}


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


TOPUP_QUEUE = 300          # firms waiting for the checker: under this in the day, discovery tops up at once
TOPUP_HOURS = "00:00-24:00"  # forms run 24/7 since 15 Dec 17:40 (Ray): the checker should never run dry


def topup_need(ctx) -> int:
    """Firms the checker queue is short of right now (0 = no top-up): in TOPUP_HOURS (all day), when fewer than
    finder.topup_queue (300) firms wait for the checker. Discovery then runs again straight away (free sources
    only between its regular 20-minute runs) instead of waiting 20 minutes. Still subject to plan(): with 1.5
    days of form-ready firms waiting, or a checker backlog, discovery rests anyway."""
    cfg = ctx.tunables.get("finder", default={}) or {}
    queue = int(cfg.get("topup_queue", TOPUP_QUEUE) or 0)
    if queue <= 0:
        return 0
    hours = str(cfg.get("topup_hours", TOPUP_HOURS) or TOPUP_HOURS)
    lo, _, hi = hours.partition("-")
    if not (lo.strip() <= ctx.now().strftime("%H:%M") < hi.strip()):
        return 0
    try:                                   # supply autopilot (leadbot.supply): behind on today's forms -> x2 / x3
        from ..supply import boost_level
        queue *= 1 + boost_level(ctx)
    except Exception:
        pass
    waiting = ctx.db.scalar("SELECT COUNT(*) FROM firms WHERE status='found'", default=0)
    return max(0, queue - waiting)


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
    """Per source key: x0.5 .. x2 by no-CAPTCHA form firms per firm checked (recent), against the average of all
    sources, smoothed over 30 firms; 1.0 without enough data. Sources that give form leads go first and get a
    bigger share of the run (Ray only wants form leads)."""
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
    all_found = sum(t[0] for t in tot.values())
    all_forms = sum(t[1] for t in tot.values())
    avg = all_forms / all_found if all_found >= 50 and all_forms else None
    for k in keys:
        found, forms = tot.get(k, [0, 0])
        if found < 20:
            out[k] = 1.0
        elif avg is None:
            out[k] = min(2.0, max(0.5, 0.5 + 6 * forms / found))
        else:
            out[k] = round(min(2.0, max(0.5, ((forms + 30 * avg) / (found + 30)) / avg)), 3)
    return out


def yields(ctx, days: int = 14) -> dict[str, list[int]]:
    """No-CAPTCHA form-ready yield of checked firms: {key: [checked, form]} for 'source:<key>' (tunables source),
    'dir:<name>' (each member directory), 'sic:<code>' (bulk-file SIC) and 'all'."""
    from .health import key_of
    good = ",".join("?" * len(GOOD_STATUSES))
    out: dict[str, list[int]] = {}

    def add(k, n, f):
        c = out.setdefault(k, [0, 0])
        c[0] += n or 0
        c[1] += f or 0
    for r in ctx.db.all(
            f"SELECT f.source AS source, f.keyword AS keyword, COUNT(*) AS n, "
            f"SUM(f.status IN ({good}) AND {FORM_OK}) AS forms FROM firms f "
            "WHERE f.created_at >= datetime('now', ?) AND f.status NOT IN ('found','checking') "
            "GROUP BY f.source, CASE WHEN f.source='ch_bulk' THEN f.keyword END",
            (*GOOD_STATUSES, f"-{days} days")):
        src = r["source"] or "-"
        add("all", r["n"], r["forms"])
        add("source:" + key_of(src), r["n"], r["forms"])
        if src.startswith("directory:"):
            add("dir:" + src.split(":", 1)[1], r["n"], r["forms"])
        kw = r["keyword"] or ""
        if src == "ch_bulk" and kw.startswith("bulk:"):
            add("sic:" + kw[5:].split(" ")[0], r["n"], r["forms"])
    return out
