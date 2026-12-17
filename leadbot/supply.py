"""Supply autopilot (agent 10, 15 Dec; Ray: '500 forms a day, 100% within 24 hours, without me doing anything').

Every 15 minutes (job 'supply', find lane):

1. Measure: form-ready firms the lane can use now (new + 2-week rotation due, the lane's own pickers), today's forms
   against the cap, forms per hour over the last 3 h, the lane's top pace (workers / measured seconds per form,
   + any gap), new form-ready firms per hour coming out of the checker (last 3 h), firms waiting for the checker,
   how many firms tried give a real send today, and finder throughput by source (last 3 h).
2. Forecast today's forms by the end of today's forms window (midnight UK while forms run 24/7) and say what holds
   it back: 'on track', 'short of firms', 'lane too slow', 'checker behind'.
3. When short of firms, fix it, inside Ray's rules (PECR corporate only, do-not-contact lists, no CAPTCHA forms,
   London + 1 hour area, 14-day rotation - none of these is ever touched; the checker and the send gate still
   run every rule on every firm):
     - discovery boost: the checker-queue top-up target goes up (x2, x3 when well behind) for 40 minutes, so
       discovery keeps topping up (free sources only between its regular runs; every source keeps its own limits);
     - well behind: bulk-file groups the finder had given up on (website hit rate under 1%) come back at the
       lowest weight, so they are only reached once every better group is used up;
     - retryable rejects (Companies House errors, timeouts) back to the checker after 2 h instead of 6
       (still at most 3 tries per firm);
     - firms rejected before a checker rule was loosened (LOOSENED) checked again, at most 40 a run and 400 a day,
       once per firm;
     - rotation firms the nightly spread had pushed to a later day (all already 14+ days since their last touch)
       released now, at most 40 a run;
     - firms set aside 60+ days ago for a CAPTCHA or no contact form looked at again now (finder/rewatch.py, a small
       batch at most once an hour, inside its 300-a-day cap): a plain form now -> back to the checker;
     - new websites from Certificate Transparency (finder/ctlog.py): an extra batch of remembered domains handed to
       the finder (60 x the level), and when well behind the next keyword read early (still >= 2 min between
       requests and inside any crt.sh back-off).
   When the checker is the bottleneck nothing is added to its queue (it would only wait longer); rotation releases
   still help at once.
4. Telegram: one line in the hourly pulse (from the last run); an alert only when it can't fix itself (lane too
   slow, checker behind, or still well behind after its fixes), at most every 6 hours and only 06:00-20:00 UK.

Read-only report (diagnostics allowlist):  python -m leadbot.supply --report
Daily watch, last 7 days (diagnostics allowlist):  python -m leadbot.supply --watch   (leadbot/supply_watch.py)
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

EVERY = timedelta(minutes=15)
FILL_S = 25.0                 # seconds of work per form click before there is data (form_secs measures it)
MIN_CLICKS_FOR_SECS = 30      # clicks in the last 24 h before the measured seconds per form are trusted
JITTER = 0.2                  # average random extra wait (submit._jitter: up to 40%)
DEFAULT_SEND_YIELD = 0.6      # real sends per firm tried, before there is data today
DEFAULT_ACCEPT_RATE = 0.6     # share of real sends the site accepted, before there is data (agent 10, 16 Dec)
MIN_DONE_FOR_RATE = 20        # real sends today before today's accepted share is trusted
MIN_TRIED = 20                # firms tried today before today's send yield is trusted
DEFAULT_FORM_RATE = 0.2       # form-ready share of checked firms, before there is data
ON_TRACK = 0.98               # forecast >= 98% of the cap = on track
WELL_BEHIND = 0.8             # forecast under 80% of the cap = well behind (level 2)
BOOST_MINUTES = 40            # a boost lasts this long unless the next run renews it
RETRY_AFTER_H = 2             # behind: retryable rejects back after 2 h (normally 6 h, hourly recheck job)
RECHECK_PER_RUN = 40
RECHECK_PER_DAY = 400
RELEASE_PER_RUN = 40
REWATCH_PER_RUN = 20          # supply's extra re-watch batch (finder/rewatch.py keeps its own 300-a-day cap)
REWATCH_EVERY = timedelta(hours=1)
REWATCH_BUDGET_S = 60.0
CTLOG_ADD_PER_LEVEL = 60      # extra CT domains handed to the finder per level (finder/ctlog.py)
CTLOG_FETCH_EVERY = timedelta(hours=2)
WIDEN_FLOOR = 0.1             # weight for bulk groups the finder had given up on (others are 0.2 .. 3)
ALERT_EVERY = timedelta(hours=6)
ALERT_HOURS = "06:00-20:00"   # UK; tunable supply.alert_hours
LAST_KEY = "supply_last"
BOOST_KEY = "supply_boost"
WIDEN_KEY = "supply_widen"

# Checker rules that were loosened (fewer false rejects). Firms rejected with one of these reasons before `since`
# (UTC, SQLite format) are checked again once. since=None: from the first time this code saw the entry.
LOOSENED = (
    {"name": "false_rejects_15dec",           # agent 12: c032ff1 + dd2cf77 (fixflags), live by 15 Dec 18:44
     "since": "2026-12-15 18:44:00",
     "reasons": ("not confirmed corporate", "no target segment fit", "no verifiable fact", "area unknown")},
    {"name": "lettings_name_16dec",           # BUG1 caf7a57 (fixflags 'lettings_name'): a firm whose name says it
     "since": None,                           # lets / manages property is no longer dropped by the page words of
     "reasons": ("not a firm type that hires contractors (property sourcing",      # these two rules (live: V&M
                 "not a firm type that hires contractors (inventory clerk")},      # LETTINGS); the checker decides
    {"name": "housing_providers_16dec",       # IMP6 B11 (release-20261216-1010, live 06:13 UTC): housing associations,
     "since": "2026-12-16 06:13:00",          # co-ops, almshouses rejected 'not confirmed corporate' - the checker now
     "reasons": ("not confirmed corporate",),  # reads FCA society numbers / 'community benefit society', the
     "where": "HOUSING", "match": "housing_provider"},   # regulator number + the RSH list's form, co-op spellings
    {"name": "form_finder_16dec",             # SUPPLY1: the form-finder fixes of release-0625 / 0654 (live 02:55 UTC:
     "since": "2026-12-16 02:55:00",          # 'Let's connect' links, home page after a dead contact page, Google /
     "reasons": ("no usable form without CAPTCHA, no email",),   # Microsoft / Pipedrive embeds, one-line message
     "where": "NO_FORM_FOUND"},               # boxes, contact boxes without a <form>). Live 16 Dec: 74 firms with
                                              # no form found (or only a wrong-purpose one) before them.
    {"name": "pecr_all_16dec",                # BLOCKB F2 (research R1 round 3): 68 of the last 400 PECR rejects pass
     "since": None,                           # the corporate check now (CH 14/94, bulk 23/82, Brave 12/60 ...; 16 Dec
     "reasons": ("not confirmed corporate (PECR)",),   # proofs since: society numbers, legal pages, name+postcode),
     "where": "PECR_ALL"},                    # but 'false_rejects_15dec' covers only rejects before 15 Dec 18:44 and
)                                             # the 740 live ones are all later. Every one before this release, once.
# Extra SQL an entry can name ('where') and a Python test ('match'): which firms of those reasons the loosened
# rule is about. HOUSING: not the Companies House register firms ('X Housing Ltd' companies: their proof is the
# register, which the B11 fix doesn't touch). NO_FORM_FOUND: not the CAPTCHA forms (Ray: never) nor the sites that
# say 'no sales approaches' - the finder fixes don't change those.
WHERE = {"HOUSING": "COALESCE(f.source,'') NOT IN ('ch_bulk','companies_house')",
         "NO_FORM_FOUND": "f.reject_reason NOT LIKE '%form has a CAPTCHA%' AND f.reject_reason NOT LIKE '%no sales "
                          "approaches%'",
         # F2: not the two sources that had 0 of 90 pass (Ray's past form firms, SafeAgent), not the 'retry later' /
         # no-key ones (requeue_retryable has those), and once per firm whatever entry re-checked it before
         "PECR_ALL": "COALESCE(f.source,'') NOT IN ('forms_used','directory:safeagent') AND f.reject_reason NOT LIKE "
                     "'%retry later' AND f.reject_reason NOT LIKE '%no Companies House key%' AND NOT EXISTS (SELECT 1 "
                     "FROM kv k2 WHERE k2.key='supply_recheck:'||f.id)"}
HOUSING_NAME = re.compile(r"(?i)housing|alms-?houses?|\bco-?op(?:erative)?s?\b|cooperative|charit|"
                          r"\bhomes? trust\b|registered provider|social housing")


def housing_provider(ctx, row) -> bool:
    """A housing association / co-op / almshouse charity by its name or label, or a name on the regulator's list of
    registered providers (finder/rsh.py, once the job has loaded it): Stoll, Thames Reach, Central & Cecil ..."""
    if HOUSING_NAME.search(f"{row['name'] or ''} {row['firm_type'] or ''}") or (row["source"] or "") == "rsh":
        return True
    try:
        from .finder import rsh
        if not rsh._table(ctx.db):
            return False
        keys = {rsh.norm(re.sub(r"\([^)]*\)", " ", row["name"] or "")), rsh.soft_key(row["name"])} - {""}
        return any(ctx.db.one("SELECT 1 FROM rsh_providers WHERE name_norm=?", (k,)) for k in keys) or bool(
            rsh.soft_key(row["name"]) and len(rsh.soft_key(row["name"])) >= 5 and any(
                rsh.soft_key(r["name"]) == rsh.soft_key(row["name"])
                for r in ctx.db.all("SELECT name FROM rsh_providers WHERE name LIKE ?",
                                    ("%" + rsh.soft_key(row["name"]).split()[0] + "%",))))
    except Exception:                                    # noqa: BLE001 - the list is only a help here
        return False


MATCH = {"housing_provider": housing_provider}


# ------------------------------------------------------------------ small helpers
def _hm(s: str) -> int:
    h, m = str(s).split(":")[:2]
    return int(h) * 60 + int(m)


def _tun(ctx, key: str, default):
    try:
        v = ctx.tunables.get("supply", key, default=None)
    except Exception:
        v = None
    return default if v is None else v


def _workers(ctx) -> int:
    try:
        from .forms.submit import forms_workers
        return forms_workers(ctx)
    except Exception:
        return 1


def form_secs(ctx, hours: int = 24) -> float:
    """SPEED1: seconds of work per real click (Send pressed), measured from the forms runs of the last `hours`: run
    time minus our own pacing, over clicks - firms tried without a click (no form, CAPTCHA...) included, as the lane
    pays for them too. FILL_S until there are MIN_CLICKS_FOR_SECS clicks; kept within 8-120 s."""
    try:
        r = ctx.db.one(
            "SELECT SUM(json_extract(data,'$.secs')) wall, SUM(COALESCE(json_extract(data,'$.pacing_secs'),0)) paced, "
            "SUM(COALESCE(json_extract(data,'$.held_secs'),0)) held, "
            "SUM(COALESCE(json_extract(data,'$.sent'),0) + COALESCE(json_extract(data,'$.sent_unconfirmed'),0) + "
            "COALESCE(json_extract(data,'$.failed'),0)) clicks "
            "FROM events WHERE type='forms_run' AND ts >= datetime('now', ?)", (f"-{int(hours)} hours",))
        clicks = int((r["clicks"] if r else 0) or 0)
        if clicks < MIN_CLICKS_FOR_SECS:
            return FILL_S
        work = float(r["wall"] or 0) - float(r["paced"] or 0) - float(r["held"] or 0)
        return round(min(120.0, max(8.0, work / clicks)), 1)
    except Exception:
        return FILL_S


def lane_pace(ctx) -> float:
    """Forms per hour the lane can do with firms to hand: every worker (forms workers side by side, each on its own
    firm) needs form_secs() per form - measured, ~25 s before there is data - plus min_seconds_between (+ average
    jitter) of its own; the gap is 0 since SPEED1 (16 Dec)."""
    try:
        from .forms.submit import pace_gap
        gap = pace_gap(ctx)
    except Exception:
        gap = 0.0
    per_form = gap * (1 + JITTER) + form_secs(ctx)
    return round(_workers(ctx) * 3600 / per_form, 1) if per_form > 0 else 0.0


def hours_left(ctx) -> float:
    """Hours of today's forms window still to come (0 outside a forms day; before the start: the whole window)."""
    try:
        from .forms.submit import forms_window
        win = forms_window(ctx)
    except Exception:
        win = {}
    now = ctx.now()
    if now.weekday() not in tuple(win.get("days", (0, 1, 2, 3, 4))):
        return 0.0
    try:
        from .finder.tenders import bank_holidays
        if win.get("skip_bank_holidays", True) and now.date() in bank_holidays(ctx, refresh=False):
            return 0.0
    except Exception:
        pass
    start, end = _hm(win.get("start", "08:00")), _hm(win.get("end", "17:30"))
    cur = now.hour * 60 + now.minute + now.second / 60
    return round(max(0.0, end - max(cur, start)) / 60, 2)


def _accepted_today(ctx) -> int:
    """Forms the SITE ACCEPTED today (agent 10, Ray 16 Dec: 'more failed than confirmed'): INV3's tracking state where
    it's set (job 'tracking', every 15 min), else a sent form whose proof isn't 'unconfirmed'."""
    day = ctx.now().astimezone(timezone.utc).date()
    lo, hi = f"{day.isoformat()} 00:00:00", f"{(day + timedelta(days=1)).isoformat()} 00:00:00"
    have = {r["name"] for r in ctx.db.all("PRAGMA table_info(messages)")}
    proof = "AND COALESCE(proof_level,'') != 'unconfirmed'" if "proof_level" in have else ""
    if "track_state" in have:
        cond = f"(track_state='accepted' OR (track_state IS NULL AND status='sent' {proof}))"
    else:
        cond = f"(status='sent' {proof})"
    return ctx.db.scalar(f"SELECT COUNT(*) FROM messages WHERE channel='form' AND {cond} AND sent_at >= ? AND "
                         "sent_at < ? AND COALESCE(variant,'') != 'assist'", (lo, hi), 0)


def accept_rate(ctx, accepted: int, done: int) -> tuple[float, str]:
    """Share of real sends the site accepts: today's when there are MIN_DONE_FOR_RATE+ sends, else the form success
    predictor's learned overall rate (leadbot.forms.prefilter), else a default."""
    if done >= MIN_DONE_FOR_RATE:
        return round(accepted / done, 3), "today"
    try:
        from .forms.prefilter import rates
        o = rates(ctx.db).get("overall") or {}
        if int(o.get("n") or 0) >= MIN_DONE_FOR_RATE and o.get("rate") is not None:
            return round(float(o["rate"]), 3), "learned (30 days)"
    except Exception:
        pass
    return DEFAULT_ACCEPT_RATE, "default"


POOL_DAYS = 7                 # FORMS-FUNNEL: rotation due shown for today + the next 6 days


def _click_accept_rate(ctx, days: int = 7) -> tuple[float, str]:
    """Share of the bot's own Send clicks the sites accepted over the last `days` (forms/clicks.py + the cap's own
    accepted rule), else DEFAULT_ACCEPT_RATE before there are MIN_DONE_FOR_RATE clicks."""
    try:
        from .forms import clicks as K
        from .forms.submit import _ACCEPTED
        now = ctx.now().astimezone(timezone.utc)
        lo = (now - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
        hi = (now + timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M:%S")
        clicks = int(ctx.db.scalar(f"SELECT COUNT(*) FROM messages WHERE {K.WHERE}", (lo, hi, lo, hi), 0) or 0)
        acc = int(ctx.db.scalar(f"SELECT COUNT(*) FROM messages WHERE {_ACCEPTED} AND sent_at >= ? AND sent_at < ?",
                                (lo, hi), 0) or 0)
        if clicks >= MIN_DONE_FOR_RATE:
            return round(min(1.0, acc / clicks), 3), f"{days} d"
    except Exception:                                    # noqa: BLE001 - a report line only
        pass
    return DEFAULT_ACCEPT_RATE, "default"


def form_pool(ctx, cap: int | None = None, days: int = POOL_DAYS) -> dict:
    """FORMS-FUNNEL (17 Dec, Ray's 1,000 accepted a day): the forms lane's structural ceiling, read-only.

    pool        firms that can take a form at all: verified / contacted, channel 'form', a form address, no real
                reply on record (a reply is Ray's conversation, so cold forms stop). An estimate: the lane's own
                pickers (submit.pick_firms / rotation_due) and send_gate still decide each firm.
    never       those with no touch yet (new firms).
    due         the others by the day their next form falls due (last touch + forms.rotation_days; overdue = today),
                for today and the next days-1 days.
    rate        accepted share of the bot's Send clicks over the last 7 days.
    ceiling     accepted forms a day this pool can give at the current rotation: pool x rate / rotation_days.
    needed      firms the pool needs for `cap` accepted a day: cap x rotation_days / rate."""
    rot = max(1, int(ctx.limits.get("forms", "rotation_days", default=14) or 14))
    today = ctx.now().date()
    replies_dom = any(r["name"] == "from_domain" for r in ctx.db.all("PRAGMA table_info(replies)"))
    rr = "(rr.firm_id=f.id OR rr.from_domain=f.domain)" if replies_dom else "rr.firm_id=f.id"
    rows = ctx.db.all(
        "SELECT f.id, MAX("
        " COALESCE((SELECT MAX(substr(m.sent_at,1,10)) FROM messages m WHERE m.firm_id=f.id AND (m.status='sent' OR "
        "  (m.channel='form' AND m.status IN ('failed','sending') AND m.sent_at IS NOT NULL))),''),"
        " COALESCE((SELECT MAX(h.contacted_on) FROM contact_history h WHERE h.domain=f.domain "
        "           AND h.source!='forms_used:worked_not_sent'),'')) AS last_touch "
        "FROM firms f WHERE f.status IN ('verified','contacted') AND f.channel='form' AND f.form_url IS NOT NULL "
        "AND NOT EXISTS (SELECT 1 FROM contact_history hr WHERE hr.domain=f.domain AND hr.replied=1) "
        f"AND NOT EXISTS (SELECT 1 FROM replies rr WHERE {rr} "
        "    AND COALESCE(rr.category,'') NOT IN ('bounce','ooo','autoack','newsletter'))")
    due = [0] * days
    never = 0
    for r in rows:
        last = str(r["last_touch"] or "")[:10]
        if not last:
            never += 1
            continue
        try:
            when = datetime.fromisoformat(last).date() + timedelta(days=rot)
        except ValueError:
            continue
        k = max(0, (when - today).days)
        if k < days:
            due[k] += 1
    rate, rate_from = _click_accept_rate(ctx)
    pool = len(rows)
    out = {"pool": pool, "never": never, "due": due, "rotation_days": rot, "rate": rate, "rate_from": rate_from,
           "ceiling": int(round(pool * rate / rot))}
    if cap:
        out["cap"] = int(cap)
        out["needed"] = int(math.ceil(cap * rot / rate)) if rate > 0 else None
    return out


def pool_lines(ctx, p: dict) -> list[str]:
    """The two report lines for form_pool()."""
    today = ctx.now().date()
    days = " · ".join(f"{(today + timedelta(days=i)).strftime('%a')} {n}" for i, n in enumerate(p["due"]))
    lines = [f"Pool: {p['pool']} firms can take a form ({p['never']} never sent one) · rotation every "
             f"{p['rotation_days']} d, due: {days}"]
    tail = ""
    if p.get("needed"):
        times = p["needed"] / p["pool"] if p["pool"] else 0
        tail = (f" · {p['cap']} a day needs ~{p['needed']:,} firms in the pool"
                + (f" ({times:.0f}x today)" if p["pool"] and times >= 1.5 else ""))
    lines.append(f"Ceiling: ~{p['ceiling']} accepted a day from this pool ({p['rate']:.0%} of Send clicks accepted, "
                 f"{p['rate_from']})" + tail)
    return lines


def _today_counts(ctx) -> dict:
    from .forms.caps import forms_cap_today
    from .forms.submit import _attempt_key, done_today
    today = ctx.now().date().isoformat()
    tried = ctx.db.scalar("SELECT COUNT(*) FROM kv WHERE key LIKE ? AND value=?", (_attempt_key(ctx) + "%", today), 0)
    return {"cap": forms_cap_today(ctx), "done": done_today(ctx), "tried": tried}


def _inflow(ctx, hours: int = 3) -> float:
    """New form-ready firms per hour out of the checker (events 'verified' with channel form, last `hours`)."""
    n = ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='verified' AND ts >= datetime('now', ?) "
                      "AND json_extract(data, '$.channel')='form'", (f"-{int(hours)} hours",), 0)
    return round(n / hours, 1)


def _checked_per_hour(ctx, hours: int = 3) -> float:
    n = ctx.db.scalar("SELECT COUNT(*) FROM firms WHERE checked_at >= datetime('now', ?)", (f"-{int(hours)} hours",), 0)
    return round(n / hours, 1)


def _finder_by_source(ctx, hours: int = 3) -> dict[str, int]:
    """Firms found per source key in the last `hours` (finder throughput)."""
    try:
        from .finder.health import key_of
    except Exception:
        def key_of(s):
            return (s or "-").split(":", 1)[0]
    out: dict[str, int] = {}
    for r in ctx.db.all("SELECT source, COUNT(*) AS n FROM firms WHERE created_at >= datetime('now', ?) "
                        "GROUP BY source", (f"-{int(hours)} hours",)):
        k = key_of(r["source"] or "-")
        out[k] = out.get(k, 0) + (r["n"] or 0)
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def active(ctx, key: str) -> dict | None:
    """A boost / widen flag still in force, else None."""
    raw = ctx.db.kv_get(key)
    if not raw:
        return None
    try:
        d = json.loads(raw)
        return d if d.get("until", "") > ctx.now().isoformat() else None
    except (ValueError, AttributeError):
        return None


def boost_level(ctx) -> int:
    """0 = no boost; 1 / 2 = discovery boost in force (read by finder.pipeline.topup_need)."""
    d = active(ctx, BOOST_KEY)
    try:
        return max(0, min(2, int(d.get("level", 0)))) if d else 0
    except (TypeError, ValueError):
        return 0


def widen_on(ctx) -> bool:
    """Bulk groups the finder had given up on come back at the lowest weight (read by finder.ch_bulk.discover)."""
    return active(ctx, WIDEN_KEY) is not None


# ------------------------------------------------------------------ measure + forecast
def measure(ctx) -> dict:
    """Everything the forecast needs. Read-only (works on a read-only database too)."""
    from .finder import pipeline
    m: dict = {"at": ctx.now().isoformat(timespec="seconds")}
    m.update(_today_counts(ctx))
    m["new"] = pipeline.form_ready(ctx)
    m["rotation"] = pipeline.rotation_ready(ctx)
    m["pace"] = lane_pace(ctx)
    m["actual"] = round(ctx.db.scalar(
        "SELECT COUNT(*) FROM messages WHERE channel='form' AND status IN ('sent','failed') "
        "AND sent_at >= datetime('now','-3 hours') AND COALESCE(variant,'') != 'assist'", default=0) / 3, 1)
    m["inflow"] = _inflow(ctx)
    m["checked_per_h"] = _checked_per_hour(ctx)
    m["in_check"] = pipeline.in_check(ctx)
    try:
        m["backlog_limit"] = pipeline.backlog_limit(ctx)
    except Exception:
        m["backlog_limit"] = None
    m["finder_3h"] = _finder_by_source(ctx)
    m["hours_left"] = hours_left(ctx)
    m["send_yield"] = round(m["done"] / m["tried"], 2) if m["tried"] >= MIN_TRIED else DEFAULT_SEND_YIELD
    m["send_yield"] = min(1.0, max(0.1, m["send_yield"]))
    try:
        m["form_rate"] = round(pipeline.form_rate(ctx), 3)
    except Exception:
        m["form_rate"] = DEFAULT_FORM_RATE
    try:                                    # agent 10: what the sites actually accepted, and the share they accept
        m["accepted"] = _accepted_today(ctx)
    except Exception:
        m["accepted"] = m["done"]
    m["accept_rate"], m["accept_rate_from"] = accept_rate(ctx, m["accepted"], m["done"])
    m["deferred"] = ctx.db.scalar("SELECT COUNT(*) FROM kv WHERE key LIKE 'rot_defer:%' AND value > ?",
                                  (ctx.now().date().isoformat(),), 0)
    m["paused"] = bool(getattr(ctx, "paused", False) or getattr(ctx, "forms_paused", False))
    return m


def forecast(m: dict) -> dict:
    """Expected forms by the end of today's window and what holds them back."""
    cap, done, h = m["cap"], m["done"], m["hours_left"]
    left = max(0, cap - done)
    capacity = m["pace"] * h
    firms = m["new"] + m["rotation"] + m["inflow"] * h
    from_supply = firms * m["send_yield"]
    expected = min(cap, done + int(min(capacity, from_supply)))
    rate = float(m.get("accept_rate", DEFAULT_ACCEPT_RATE))
    expected_accepted = int(m.get("accepted", done)) + int(max(0, expected - done) * rate)
    f = {"left": left, "capacity": round(capacity), "firms": round(firms), "from_supply": round(from_supply),
         "expected": expected, "shortfall": max(0, cap - expected), "expected_accepted": expected_accepted,
         "supply_hours": round((m["new"] + m["rotation"]) * m["send_yield"] / m["pace"], 1) if m["pace"] else None}
    checker_behind = m.get("backlog_limit") is not None and m["in_check"] >= m["backlog_limit"]
    f["checker_behind"] = checker_behind
    if left <= 0:
        f["verdict"], f["level"] = "cap reached", 0
    elif m["paused"]:
        f["verdict"], f["level"] = "paused", 0
    elif h <= 0:
        f["verdict"], f["level"] = "no forms window left today", 0
    elif expected >= cap * ON_TRACK:
        f["verdict"], f["level"] = "on track", 0
    else:
        f["level"] = 2 if expected < cap * WELL_BEHIND else 1
        if capacity <= from_supply:
            f["verdict"] = "lane too slow"
        elif checker_behind:
            f["verdict"] = "checker behind"
        else:
            f["verdict"] = "short of firms"
    return f


# ------------------------------------------------------------------ fixes
def _ran_today(ctx, key: str, n: int = 0) -> int:
    """Per-day counter in kv (key:<date>): add n, return the new total."""
    k = f"{key}:{ctx.now().date().isoformat()}"
    cur = int(ctx.db.kv_get(k) or 0) + n
    if n:
        ctx.db.kv_set(k, str(cur))
    return cur


def loosened_since(ctx, entry: dict, apply: bool = True) -> str:
    """UTC time from which the loosened rule was in force (SQLite format)."""
    if entry.get("since"):
        return entry["since"]
    key = f"supply_loosened_seen:{entry['name']}"
    seen = ctx.db.kv_get(key)
    if not seen:
        seen = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        if apply:
            ctx.db.kv_set(key, seen)
    return seen


def recheck_loosened(ctx, limit: int = RECHECK_PER_RUN, apply: bool = True) -> int:
    """Firms rejected for a reason a later checker change loosened, before that change: back to the checker
    (status 'found'), best score first, once per firm per entry (kv supply_recheck:<id>), at most `limit` a run and
    RECHECK_PER_DAY a day. The checker then runs every current rule again (PECR, DNC, area, CAPTCHA...)."""
    room = min(limit, RECHECK_PER_DAY - _ran_today(ctx, "supply_rechecked"))
    if room <= 0:
        return 0
    n = 0
    for e in LOOSENED:
        if n >= room:
            break
        rows = loosened_candidates(ctx, e, room - n, apply)
        for r in rows:
            if not apply:
                n += 1
                continue
            ctx.db.kv_set(f"supply_recheck:{r['id']}", e["name"])
            cur = ctx.db.execute("UPDATE firms SET status='found', updated_at=datetime('now') "
                                 "WHERE id=? AND status='rejected'", (r["id"],))
            if cur.rowcount:            # logged with what it was, so --undo-loosened can put it back
                ctx.db.log_event("loosened_recheck", r["id"], "supply",
                                 {"entry": e["name"], "was_status": "rejected", "was_reason": r["reject_reason"],
                                  "was_checked_at": r["checked_at"]})
            n += cur.rowcount or 0
    if apply and n:
        _ran_today(ctx, "supply_rechecked", n)
    return n


def loosened_candidates(ctx, e: dict, limit: int, apply: bool = False) -> list:
    """The firms one LOOSENED entry would send back to the checker next, best score first (read-only)."""
    like = " OR ".join("f.reject_reason LIKE ?" for _ in e["reasons"])
    where = f" AND {WHERE[e['where']]}" if e.get("where") else ""
    test = MATCH.get(e.get("match") or "")
    rows = ctx.db.all(
        f"SELECT f.id, f.name, f.domain, f.source, f.score, f.reject_reason, f.checked_at, f.firm_type FROM firms f "
        f"WHERE f.status='rejected' AND ({like}) AND f.checked_at < ?{where} "
        "AND NOT EXISTS (SELECT 1 FROM kv k WHERE k.key='supply_recheck:'||f.id AND k.value=?) "
        "ORDER BY COALESCE(f.score, 0) DESC, f.checked_at DESC" + ("" if test else " LIMIT ?"),
        (*[r + "%" for r in e["reasons"]], loosened_since(ctx, e, apply), e["name"],
         *(() if test else (max(0, int(limit)),))))
    if test:
        rows = [r for r in rows if test(ctx, r)][:max(0, int(limit))]
    return rows


def undo_loosened(ctx, name: str, apply: bool = False) -> dict:
    """Reverse one entry's re-checks: each firm it sent back (event 'loosened_recheck') that nobody has contacted
    since goes back to 'rejected' with its old reason. Firms with a message sent / queued since, or a reply, stay."""
    out = {"found": 0, "restored": 0, "kept_engaged": 0}
    for ev in ctx.db.all("SELECT firm_id, ts, data FROM events WHERE type='loosened_recheck' ORDER BY id"):
        try:
            d = json.loads(ev["data"] or "{}")
        except ValueError:
            continue
        if d.get("entry") != name:
            continue
        out["found"] += 1
        engaged = ctx.db.one(
            "SELECT 1 FROM messages m WHERE m.firm_id=? AND m.created_at >= ? AND m.status NOT IN "
            "('blocked','failed','dry_run','skipped') UNION SELECT 1 FROM replies r WHERE r.firm_id=?",
            (ev["firm_id"], ev["ts"], ev["firm_id"]))
        if engaged:
            out["kept_engaged"] += 1
            continue
        if not apply:
            continue
        cur = ctx.db.execute("UPDATE firms SET status='rejected', reject_reason=?, updated_at=datetime('now') "
                             "WHERE id=? AND status NOT IN ('contacted', 'rejected')",   # rejected again: its new
                             (d.get("was_reason"), ev["firm_id"]))                       # reason stays
        if not cur.rowcount:
            out["already_rejected"] = out.get("already_rejected", 0) + 1
        if cur.rowcount:
            out["restored"] += 1
            ctx.db.log_event("loosened_recheck_undone", ev["firm_id"], "supply",
                             {"entry": name, "reason": d.get("was_reason")})
    return out


def release_rotation(ctx, limit: int = RELEASE_PER_RUN) -> int:
    """Rotation firms the nightly spread (hygiene.rotation_spread) pushed to a later day: due again now, oldest
    planned day first. Every one of them is already 14+ days past its last touch (the spread never plans earlier
    than the 14-day rule, and rotation_due / the send gate check it again)."""
    if limit <= 0:
        return 0
    today = ctx.now().date().isoformat()
    rows = ctx.db.all("SELECT key FROM kv WHERE key LIKE 'rot_defer:%' AND value > ? ORDER BY value, key LIMIT ?",
                      (today, int(limit)))
    for r in rows:
        ctx.db.kv_set(r["key"], None)
    return len(rows)


def fix(ctx, m: dict, f: dict) -> dict:
    """Act on the forecast (only when short of firms or the checker is behind). Returns what was done."""
    done: dict = {}
    if f["level"] <= 0 or f["verdict"] not in ("short of firms", "checker behind"):
        return done
    need_firms = math.ceil(f["shortfall"] / max(m["send_yield"], 0.1))
    rel = release_rotation(ctx, min(RELEASE_PER_RUN, need_firms))
    if rel:
        done["rotation_released"] = rel
    if f["verdict"] == "checker behind":
        return done                       # more firms in the checker queue would only wait longer
    until = (ctx.now() + timedelta(minutes=BOOST_MINUTES)).isoformat()
    ctx.db.kv_set(BOOST_KEY, json.dumps({"until": until, "level": f["level"], "shortfall": f["shortfall"]}))
    done["discovery_boost"] = f["level"]
    if f["level"] >= 2:
        ctx.db.kv_set(WIDEN_KEY, json.dumps({"until": until}))
        done["bulk_widened"] = True
    try:
        from .checker.check import requeue_retryable
        rq = requeue_retryable(ctx, after_hours=RETRY_AFTER_H)
        if rq.get("requeued"):
            done["retryable_requeued"] = rq["requeued"]
    except Exception as e:
        done["requeue_error"] = type(e).__name__
    rc = recheck_loosened(ctx, min(RECHECK_PER_RUN, math.ceil(need_firms / max(m["form_rate"], 0.05))))
    if rc:
        done["loosened_rechecked"] = rc
    done.update(extra_sources(ctx, f["level"]))
    return done


def extra_sources_preview(ctx, level: int) -> list[str]:
    """Read-only words for the report: what extra_sources would do now."""
    out = []
    try:
        from .finder import ctlog, rewatch
        if rewatch.on(ctx):
            out.append(f"look again at up to {REWATCH_PER_RUN} of {rewatch.due_count(ctx.db)} set-aside CAPTCHA / "
                       f"no-form firms (60+ days)")
        if ctlog.on(ctx):
            out.append(f"hand {min(ctlog.pending(ctx.db), CTLOG_ADD_PER_LEVEL * max(1, int(level)))} new websites "
                       f"(certificate logs) to the finder" + ("; read the next keyword early" if level >= 2 else ""))
    except Exception:                                            # noqa: BLE001 - read-only words only
        pass
    return out


def _due(ctx, key: str, every: timedelta) -> bool:
    last = ctx.db.kv_get(key)
    if last and last > (ctx.now() - every).isoformat():
        return False
    ctx.db.kv_set(key, ctx.now().isoformat())
    return True


def extra_sources(ctx, level: int) -> dict:
    """Agent 10's two sources, pulled early when short of firms (each keeps its own caps and politeness):
    the 60-day re-watch of CAPTCHA / no-form firms, and new websites from Certificate Transparency."""
    done: dict = {}
    try:
        from .finder import rewatch
        if rewatch.on(ctx) and _due(ctx, "supply_rewatch_at", REWATCH_EVERY):
            rw = rewatch.run(ctx, limit=REWATCH_PER_RUN, budget_s=REWATCH_BUDGET_S)
            if rw.get("looked"):
                done["rewatch_looked"] = rw["looked"]
            if rw.get("requeued"):
                done["rewatch_requeued"] = rw["requeued"]
    except Exception as e:                                       # noqa: BLE001 - a source never stops the autopilot
        done["rewatch_error"] = type(e).__name__
    try:
        from .finder import ctlog
        if ctlog.on(ctx):
            fetch_now = level >= 2 and ctlog.can_request(ctx)[0] and _due(ctx, "supply_ctlog_at", CTLOG_FETCH_EVERY)
            ct = ctlog.run(ctx, fetch_now=fetch_now, add=CTLOG_ADD_PER_LEVEL * max(1, int(level)))
            if ct.get("added"):
                done["ctlog_added"] = ct["added"]
            if ct.get("fetched"):
                done["ctlog_read"] = ct.get("keyword")
    except Exception as e:                                       # noqa: BLE001
        done["ctlog_error"] = type(e).__name__
    return done


# ------------------------------------------------------------------ text
FIX_WORDS = {"discovery_boost": "finder sped up", "bulk_widened": "more bulk-file groups",
             "retryable_requeued": "{} timed-out firms re-checked", "loosened_rechecked": "{} old rejects re-checked",
             "rotation_released": "{} rotation firms brought forward",
             "rewatch_looked": "{} set-aside CAPTCHA / no-form firms looked at again",
             "rewatch_requeued": "{} of them now have a plain form",
             "ctlog_added": "{} new websites (certificate logs) to the finder",
             "ctlog_read": "certificate logs read early ({})"}


def fixes_text(done: dict) -> str:
    parts = []
    for k, w in FIX_WORDS.items():
        if k in done:
            parts.append(w.format(done[k]) if "{}" in w else w)
    return ", ".join(parts)


def summary_line(m: dict, f: dict, done: dict | None = None) -> str:
    """'📦 Supply: 180 new + 40 rotation ready (~3.1 h) · +22 form-ready/h · forecast 470/500 by midnight · short of
    firms - fixing: finder sped up, 12 old rejects re-checked'"""
    end = "midnight" if m.get("hours_left", 0) and _window_end_is_midnight(m) else "close"
    sh = f.get("supply_hours")
    line = (f"📦 Supply: {m['new']} new + {m['rotation']} rotation ready"
            + (f" (~{sh} h)" if sh is not None else "")
            + f" · +{m['inflow']:g} form-ready/h · {m['in_check']} waiting for the checker")
    acc = (f" ({m['accepted']} accepted by the sites)" if "accepted" in m else "")
    if f["verdict"] in ("cap reached", "paused", "no forms window left today"):
        return line + f" · today {m['done']}/{m['cap']}{acc} ({f['verdict']})"
    line += f" · forecast {f['expected']}/{m['cap']} by {end}"
    if "expected_accepted" in f and "accept_rate" in m:          # agent 10: what the sites will actually accept
        line += f" (~{f['expected_accepted']} accepted at {m['accept_rate']:.0%})"
    if f["verdict"] == "on track":
        return line + " ✅"
    line += f" · {f['verdict']}"
    txt = fixes_text(done or {})
    return line + (f" - fixing: {txt}" if txt else "")


def _window_end_is_midnight(m: dict) -> bool:
    return m.get("window_end", "24:00") == "24:00"


def alert_text(m: dict, f: dict, done: dict) -> str | None:
    """Plain-English alert when the bot can't fix the shortfall itself, else None."""
    if f["level"] < 2:
        return None
    head = f"Forms: about {f['expected']} of {m['cap']} by the end of today, not {m['cap']}."
    if f["verdict"] == "lane too slow":
        return (f"{head} There are enough firms, but with {f['capacity']} forms possible in the {m['hours_left']:g} h "
                f"left the lane can't catch up today (locked gap between forms). Nothing for you to do; it will "
                f"start on time tomorrow.")
    if f["verdict"] == "checker behind":
        return (f"{head} {m['in_check']} firms are waiting for the checker (it checks ~{m['checked_per_h']:g}/h), "
                f"so new form leads are slow to come through. I've brought rotation firms forward where allowed.")
    if f["verdict"] == "short of firms" and not any(k in done for k in ("rotation_released", "retryable_requeued",
                                                                        "loosened_rechecked")):
        return (f"{head} Only {m['new'] + m['rotation']} firms are ready and ~{m['inflow']:g} new form leads an hour "
                f"are coming through. The finder is sped up and nothing else is left to re-check today.")
    return None


# ------------------------------------------------------------------ the job
def run(ctx) -> dict:
    """The 15-minute job: measure, forecast, fix, remember (kv supply_last), alert if it can't fix itself."""
    m = measure(ctx)
    try:
        from .forms.submit import forms_window
        m["window_end"] = str(forms_window(ctx).get("end", "17:30"))
    except Exception:
        pass
    f = forecast(m)
    done = fix(ctx, m, f)
    rec = {"m": m, "f": f, "done": done}
    ctx.db.kv_set(LAST_KEY, json.dumps(rec, default=str))
    if done or f["level"]:
        ctx.db.log_event("supply", source="supply", data={
            "verdict": f["verdict"], "level": f["level"], "expected": f["expected"], "cap": m["cap"],
            "new": m["new"], "rotation": m["rotation"], "inflow": m["inflow"], "in_check": m["in_check"],
            "done": done})
    _maybe_alert(ctx, m, f, done)
    return rec


def _maybe_alert(ctx, m: dict, f: dict, done: dict) -> None:
    prev = ctx.db.kv_get("supply_level_prev")
    ctx.db.kv_set("supply_level_prev", str(f["level"]))
    if f["level"] < 2 or prev != "2":                   # only when still well behind after the last run's fixes
        return
    text = alert_text(m, f, done)
    if not text:
        return
    hours = str(_tun(ctx, "alert_hours", ALERT_HOURS))
    lo, _, hi = hours.partition("-")
    if not (lo.strip() <= ctx.now().strftime("%H:%M") < hi.strip()):
        return
    last = ctx.db.kv_get("supply_alert_at")
    if last:
        try:
            if ctx.now() - datetime.fromisoformat(last) < ALERT_EVERY:
                return
        except ValueError:
            pass
    ctx.db.kv_set("supply_alert_at", ctx.now().isoformat())
    ctx.notifier.alert(text, kind="supply")


def pulse_line(ctx, max_age: timedelta = timedelta(minutes=40)) -> str | None:
    """The hourly pulse's supply line, from the last run (None if there is no recent run)."""
    raw = ctx.db.kv_get(LAST_KEY)
    if not raw:
        return None
    try:
        rec = json.loads(raw)
        at = datetime.fromisoformat(rec["m"]["at"])
        if ctx.now() - at > max_age:
            return None
        return summary_line(rec["m"], rec["f"], rec.get("done"))
    except Exception:
        return None


# ------------------------------------------------------------------ read-only report
def report(ctx) -> str:
    """Read-only: today's supply, forecast and what the autopilot would do (nothing is changed)."""
    m = measure(ctx)
    try:
        from .forms.submit import forms_window
        m["window_end"] = str(forms_window(ctx).get("end", "17:30"))
    except Exception:
        pass
    f = forecast(m)
    try:                                   # APP1: 'Wed 16 Dec 01:29 (UK)', not the raw '2026-12-16T01:29:00+00:00'
        at_txt = datetime.fromisoformat(m["at"]).strftime("%a %d %b %H:%M")
    except (TypeError, ValueError):
        at_txt = str(m["at"])
    lines = [f"Supply report {at_txt} (UK)",
             f"Today: {m['done']}/{m['cap']} forms · firms tried {m['tried']} · real sends per firm tried "
             f"{m['send_yield']:g}",
             f"Ready now: {m['new']} new + {m['rotation']} rotation due · {m['deferred']} rotation pushed to later days"]
    try:                                   # FORMS-FUNNEL 17 Dec: the pool behind the cap (read-only)
        lines += pool_lines(ctx, form_pool(ctx, cap=m["cap"]))
    except Exception as e:                 # noqa: BLE001 - a report line only
        lines.append(f"Pool: unknown ({type(e).__name__})")
    lines += [f"Lane: top pace {m['pace']:g}/h ({_workers(ctx)} workers) · actual {m['actual']:g}/h (last 3 h) · "
             f"{m['hours_left']:g} h of window left",
             f"Checker: {m['in_check']} waiting (limit {m['backlog_limit']}) · {m['checked_per_h']:g} checked/h · "
             f"+{m['inflow']:g} form-ready/h · form-ready rate {m['form_rate']:.1%}",
             "Finder last 3 h: " + (", ".join(f"{k} {v}" for k, v in m["finder_3h"].items()) or "nothing found"),
             f"Accepted by the sites today: {m.get('accepted', '?')} of {m['done']} real sends · accept rate "
             f"{m.get('accept_rate', DEFAULT_ACCEPT_RATE):.0%} ({m.get('accept_rate_from', 'default')})",
             f"Forecast: {f['expected']}/{m['cap']} (capacity {f['capacity']}, from supply {f['from_supply']}), "
             f"~{f.get('expected_accepted', '?')} accepted -> {f['verdict']} (level {f['level']})"]
    if f["level"] and f["verdict"] in ("short of firms", "checker behind"):
        need = math.ceil(f["shortfall"] / max(m["send_yield"], 0.1))
        would = [f"bring forward up to {min(RELEASE_PER_RUN, need, m['deferred'])} rotation firms"]
        if f["verdict"] == "short of firms":
            would += [f"discovery boost level {f['level']}"] + (["bulk groups widened"] if f["level"] >= 2 else [])
            cand = recheck_loosened(ctx, RECHECK_PER_RUN, apply=False)
            would += [f"re-check {cand} old rejects (loosened rules)", "retryable rejects back after 2 h"]
            would += extra_sources_preview(ctx, f["level"])
        lines.append("Would do: " + "; ".join(would))
    b = active(ctx, BOOST_KEY)
    lines.append(f"In force: discovery boost {'level ' + str(b.get('level')) + ' until ' + b['until'][11:16] if b else 'off'}"
                 f" · bulk widened {'yes' if widen_on(ctx) else 'no'}")
    raw = ctx.db.kv_get(LAST_KEY)
    if raw:
        try:
            rec = json.loads(raw)
            lines.append(f"Last run {rec['m']['at'][11:16]}: {rec['f']['verdict']}"
                         + (f" - did: {fixes_text(rec.get('done') or {})}" if rec.get("done") else ""))
        except Exception:
            pass
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.supply",
                                 description="Read-only: form supply, today's forecast and what the autopilot would do.")
    ap.add_argument("--report", action="store_true", help="print the report (the default; nothing is changed)")
    ap.add_argument("--watch", action="store_true",
                    help="read-only: per day for the last 7 days - new form-ready firms by source, forms tried / "
                         "accepted (first vs rotation, the 7-day rotation wave), stops + complaints per 100 touches")
    ap.add_argument("--loosened", action="store_true",
                    help="read-only: the firms each loosened-rule entry would send back to the checker next")
    ap.add_argument("--undo-loosened", metavar="ENTRY", help="put back the firms that entry re-checked (dry run "
                                                             "unless --apply; never contacted ones only)")
    ap.add_argument("--apply", action="store_true", help="with --undo-loosened: make the change")
    ap.add_argument("--db", help="database path (default: the bot's)")
    a = ap.parse_args(argv)
    if a.undo_loosened:
        from .context import build_context
        print(json.dumps(undo_loosened(build_context(), a.undo_loosened, apply=a.apply)))
        return 0
    from .audit import RODB
    from .config import load_settings
    from .limits import Limits
    from .tools.forms_rate import RoCtx
    st = load_settings()
    db = RODB(Path(a.db) if a.db else st.db_path)
    try:
        from .appsettings import attach_ro
        limits = attach_ro(Limits(st.limits_path), Path(a.db) if a.db else st.db_path)   # with Ray's app settings
    except Exception:
        limits = None
    tun = getattr(st, "tunable_path", None) or (Path(st.limits_path).parent / "tunable.yaml")
    rc = RoCtx(db, limits, st, tunables_path=tun)
    if a.watch:                            # B6: daily supply watch (leadbot/supply_watch.py), read-only
        from .supply_watch import watch
        print(watch(rc))
        return 0
    if a.loosened:
        for e in LOOSENED:
            rows = loosened_candidates(rc, e, RECHECK_PER_DAY, apply=False)
            print(f"{e['name']} (rejected before {loosened_since(rc, e, apply=False)}): {len(rows)} firm(s), best first")
            for r in rows:
                print(f"  #{r['id']} {r['name']} | {r['domain']} | {r['source']} | score {r['score']} | "
                      f"{(r['reject_reason'] or '')[:60]}")
        return 0
    print(report(rc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
