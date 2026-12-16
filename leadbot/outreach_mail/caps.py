"""daily_caps: cold emails each mailbox may send today (config/limits.yaml email.* and placement.*).

- Outreach mailboxes (Infraforge): warm-up from 15/day, +3 after each 3 healthy days, held at 30 until warm
  (21+ days old), then up to 50.
- sales@: weekday base (per_weekday) + ramp_step after each 3 healthy days, never above max_per_day. Stops cold
  sending for good once an outreach mailbox is warm (stop_when_outreach_warm). For sales@ rows,
  mailboxes.daily_cap holds the ramp bonus on top of the weekday base.
- Every mailbox: 2 bounces in a day -> next day halved; a complaint, spam-block bounce, blocklisting, bounce rate
  over 3% (7-day window) or a placement test in spam -> stopped at once. Restart at half volume after 7 days
  (time-based stops), only if on no blocklist and, when seed inboxes exist, after 2 clean placement rounds in a row.
- Same day, at once (not just next morning): 2 hard bounces today -> the rest of today at half volume; 3 hard
  bounces today, or a bounce rate of 3% or more once 20+ were sent today -> no more cold email from that mailbox
  today. Ray is alerted once per mailbox per day. Tomorrow the 2-bounce rule above halves the day.
- No cold email from a mailbox until today's first placement test landed in Inbox (live runs with seeds only).
- A healthy day: mail sent, no bounce, no complaint, no spam block, no spam/missing placement result.
- Sum of all caps <= email.total_daily_cap (250). Weekdays only; the UK send window is enforced by the sender.
"""
from __future__ import annotations

from datetime import date, timedelta

from . import placement
from .common import (all_mailboxes, bump, dns_state, health_row, kind_of, sales_address, send_day, today)

MIN_RATE_SAMPLE = 34   # below this many sends in 7 days one bounce never trips the 3% rule (1/34 < 3%)
DAY_RATE_SAMPLE = 20   # same-day rule: a bounce rate of 3%+ stops the rest of the day once 20+ were sent today
DAY_STOP_BOUNCES = 3   # same-day rule: 3 hard bounces stop the rest of the day, however many were sent


def _e(ctx, *keys, default=None):
    return ctx.limits.get("email", *keys, default=default)


def _o(ctx, key, default):
    return int(_e(ctx, "outreach_mailbox", key, default=default))


def mailbox_row(ctx, address: str, kind: str | None = None) -> dict:
    r = ctx.db.one("SELECT * FROM mailboxes WHERE address=?", (address,))
    if r is None:
        kind = kind or kind_of(ctx, address)
        start = _o(ctx, "warmup_start_per_day", 15) if kind == "outreach" else 0
        ctx.db.execute("INSERT OR IGNORE INTO mailboxes(address, kind, state, daily_cap) VALUES (?,?,'active',?)",
                       (address, kind, start))
        r = ctx.db.one("SELECT * FROM mailboxes WHERE address=?", (address,))
    return dict(r)


def _save(ctx, r: dict) -> None:
    ctx.db.execute("UPDATE mailboxes SET state=?, daily_cap=?, healthy_streak=?, stopped_until=?, reason=? "
                   "WHERE address=?", (r["state"], r["daily_cap"], r["healthy_streak"], r["stopped_until"],
                                       r["reason"], r["address"]))


def manual_restart(ctx) -> dict | None:
    """limits email.health.manual_restart {date, per_day, until} (Ray's decision after a bounce-rate stop) or None."""
    m = _e(ctx, "health", "manual_restart", default=None) or None
    from collections.abc import Mapping
    if not isinstance(m, Mapping) or not m.get("date"):
        return None
    try:
        return {"date": date.fromisoformat(str(m["date"])), "per_day": int(m.get("per_day", 20)),
                "until": date.fromisoformat(str(m["until"])) if m.get("until") else None}
    except (TypeError, ValueError):
        return None


def window_totals(ctx, address: str, end_day: date, days: int = 7) -> dict:
    start = end_day - timedelta(days=days - 1)
    since = ctx.db.kv_get(f"manual_restart:{address}")          # restarted on Ray's date: only bounces since count
    if since and start < date.fromisoformat(since) <= end_day:
        start = date.fromisoformat(since)
    r = ctx.db.one("SELECT COALESCE(SUM(sent),0) s, COALESCE(SUM(bounces),0) b, COALESCE(SUM(complaints),0) c "
                   "FROM health_daily WHERE mailbox=? AND day BETWEEN ? AND ?",
                   (address, start.isoformat(), end_day.isoformat()))
    return {"sent": int(r["s"]), "bounces": int(r["b"]), "complaints": int(r["c"])}


def is_warm(ctx, r: dict, day: date) -> bool:
    if r["kind"] != "outreach" or not r["first_send_on"] or r["state"] == "stopped":
        return False
    age = (day - date.fromisoformat(r["first_send_on"])).days
    return age >= _o(ctx, "warm_after_days", 21) and int(r["daily_cap"] or 0) >= _o(ctx, "warm_min_per_day", 30)


# ------------------------------------------------------------------ health events (applied at once)
def stop(ctx, address: str, reason: str, timed: bool = True) -> None:
    r = mailbox_row(ctx, address)
    if r["state"] == "stopped":
        return
    until = today(ctx) + timedelta(days=int(_e(ctx, "health", "restart_after_days", default=7))) if timed else None
    r.update(state="stopped", stopped_until=until.isoformat() if until else None, reason=reason, healthy_streak=0)
    _save(ctx, r)
    ctx.db.log_event("mailbox_stopped", source=address, data={"reason": reason, "until": r["stopped_until"]})
    when = f"after {until:%a %d %b}" if until else "after 2 clean spam checks in a row"
    ctx.notifier.alert(f"Email health: stopped cold email from {address} ({reason}). "
                       f"It restarts at half volume {when}, if on no blocklist.", kind="spam_stop")


def check_stop(ctx, address: str, day: date | None = None) -> None:
    d = day or today(ctx)
    h = health_row(ctx, address, d)
    w = window_totals(ctx, address, d)
    if h["complaints"] >= int(_e(ctx, "health", "complaint_stop", default=1)):
        stop(ctx, address, "complaint")
    elif h["spam_blocks"]:
        stop(ctx, address, "spam-block bounce")
    elif h["blocklisted"]:
        stop(ctx, address, "sending domain on a blocklist")
    elif w["sent"] >= MIN_RATE_SAMPLE and w["bounces"] / w["sent"] > float(_e(ctx, "health", "bounce_rate_stop", default=0.03)):
        stop(ctx, address, f"bounce rate {w['bounces']}/{w['sent']} over 7 days")


def day_state(ctx, address: str, day: date | None = None) -> str | None:
    """Today's hard bounces, applied at once: 'stopped' (no more cold email today), 'halved' or None."""
    h = health_row(ctx, address, day or today(ctx))
    b, s = int(h["bounces"] or 0), int(h["sent"] or 0)
    rate = float(_e(ctx, "health", "bounce_rate_stop", default=0.03))
    if b >= int(_e(ctx, "health", "day_stop_bounces", default=DAY_STOP_BOUNCES)) or (
            b and s >= int(_e(ctx, "health", "day_rate_min_sent", default=DAY_RATE_SAMPLE)) and b / s >= rate):
        return "stopped"
    if b >= int(_e(ctx, "health", "bounces_per_day_halve", default=2)):
        return "halved"
    return None


def _day_alert(ctx, address: str, day: date) -> None:
    from .common import alert_once
    st = day_state(ctx, address, day)
    if st is None or mailbox_row(ctx, address)["state"] == "stopped":
        return
    h = health_row(ctx, address, day)
    b, s = int(h["bounces"] or 0), int(h["sent"] or 0)
    if st == "stopped":
        if ctx.db.kv_get(f"day_stopped:{address}") != day.isoformat():
            ctx.db.kv_set(f"day_stopped:{address}", day.isoformat())
            ctx.db.log_event("mailbox_day_stopped", source=address, data={"bounces": b, "sent": s})
        alert_once(ctx, f"day_stop:{address}",
                   f"Email health: {b} hard bounce{'s' if b != 1 else ''} today from {address} ({b} of {s} sent). "
                   "No more cold email from it today; tomorrow it runs at half volume. "
                   "Bounced addresses are blocked from future emails. /bounces shows them.")
    else:
        alert_once(ctx, f"day_halve:{address}",
                   f"Email health: {b} hard bounces today from {address} ({b} of {s} sent). "
                   "The rest of today runs at half volume. A 3rd bounce stops it for the day.")


def record_bounce(ctx, address: str, contact_id: int | None = None, spam: bool = False) -> None:
    if spam:
        bump(ctx, address, "spam_blocks")
    else:
        bump(ctx, address, "bounces")
        if contact_id:
            ctx.db.execute("UPDATE contacts SET dead=1 WHERE id=?", (contact_id,))
    check_stop(ctx, address)
    if not spam:
        _day_alert(ctx, address, today(ctx))


def record_complaint(ctx, address: str) -> None:
    bump(ctx, address, "complaints")
    check_stop(ctx, address)


# ------------------------------------------------------------------ day roll (pure) and restart
def advance(ctx, r: dict, h: dict, day: date, placement_bad: int = 0) -> dict:
    """Mailbox state after a completed day with health h."""
    r = dict(r)
    if r["state"] == "stopped" or (not h["sent"] and not h["bounces"]):
        return r
    n = _o(ctx, "healthy_days_before_raise", 3)
    if r["kind"] != "outreach":     # IMP4 (Ray 16 Dec): sales@ ramps after its own streak (2 healthy days)
        n = int(_e(ctx, "sales_mailbox", "healthy_days_before_raise", default=n) or n)
    if h["bounces"] >= int(_e(ctx, "health", "bounces_per_day_halve", default=2)):
        r.update(state="halved", healthy_streak=0, reason=f"{h['bounces']} bounces on {day}")
    elif h["bounces"] or h["complaints"] or h["spam_blocks"] or h["blocklisted"] or placement_bad:
        r["healthy_streak"] = 0
    else:
        r["healthy_streak"] = int(r["healthy_streak"] or 0) + 1
        if r["state"] == "halved" and (not (r["reason"] or "").startswith("restart") or r["healthy_streak"] >= n):
            r.update(state="active", reason=None)
        if r["state"] == "active" and r["healthy_streak"] % n == 0:
            if r["kind"] == "outreach":
                limit = _o(ctx, "warm_max_per_day", 50) if is_warm(ctx, r, day) else _o(ctx, "warm_min_per_day", 30)
                cur = int(r["daily_cap"] or _o(ctx, "warmup_start_per_day", 15))
                r["daily_cap"] = max(cur, min(cur + _o(ctx, "warmup_step_per_day", 3), limit))
            else:
                pw = _e(ctx, "sales_mailbox", "per_weekday", default={}) or {}
                base = max([int(v) for v in pw.values()] or [0])
                room = max(0, int(_e(ctx, "sales_mailbox", "max_per_day", default=base)) - base)
                r["daily_cap"] = min(int(r["daily_cap"] or 0) + int(_e(ctx, "sales_mailbox", "ramp_step", default=0)), room)
    return r


def _restart(ctx, r: dict, day: date, persist: bool) -> dict:
    mr = manual_restart(ctx)
    if (mr and r["state"] == "stopped" and r["stopped_until"] and (r["reason"] or "").startswith("bounce rate")
            and mr["date"] <= day < date.fromisoformat(r["stopped_until"])):
        r = dict(r, stopped_until=mr["date"].isoformat(), manual=True)  # Ray's date; the gates below still apply
    if r["state"] != "stopped" or (r["stopped_until"] and date.fromisoformat(r["stopped_until"]) > day):
        return r
    if (dns_state(ctx, r["address"].split("@")[-1]) or {}).get("dbl") == "listed":
        return r
    if placement.configured(ctx):
        need = int(ctx.limits.get("placement", "clean_tests_to_restart", default=2))
        rounds = placement.last_rounds(ctx, r["address"], need)
        if len(rounds) < need or any(x != "inbox" for x in rounds):
            return r
    elif not r["stopped_until"]:
        return r   # stopped by a spam check but no seed inboxes left to prove it clean: stay stopped
    manual = bool(r.pop("manual", False))
    r = dict(r, state="halved", reason="restart after stop", stopped_until=None, healthy_streak=0)
    if persist:
        _save(ctx, r)
        if manual:
            ctx.db.kv_set(f"manual_restart:{r['address']}", day.isoformat())
        ctx.db.log_event("mailbox_restarted", source=r["address"], data={"manual": manual} if manual else None)
        ctx.notifier.send(f"Email health: {r['address']} restarts today at half volume.")
    return r


def refresh(ctx, day: date) -> None:
    """Apply completed days (halve/raise) and due restarts, once per day per mailbox."""
    for mb in all_mailboxes(ctx):
        r = mailbox_row(ctx, mb.address, mb.kind)
        key = f"mbx_rolled:{mb.address}"
        last = ctx.db.kv_get(key)
        d = max(date.fromisoformat(last) + timedelta(days=1) if last else day - timedelta(days=14),
                day - timedelta(days=14))
        if d < day:
            while d < day:
                r = advance(ctx, r, health_row(ctx, mb.address, d), d, placement.bad_on(ctx, mb.address, d))
                d += timedelta(days=1)
            _save(ctx, r)
            ctx.db.kv_set(key, (day - timedelta(days=1)).isoformat())
        _restart(ctx, r, day, persist=True)


def sales_cold_stopped(ctx, day: date, rows: list[dict] | None = None, persist: bool = True) -> bool:
    if not ctx.settings.sales_mailbox or not _e(ctx, "sales_mailbox", "stop_when_outreach_warm", default=True):
        return False
    if ctx.db.kv_get("sales_cold_stopped") == "1":
        return True
    rows = rows if rows is not None else [mailbox_row(ctx, m.address, "outreach") for m in ctx.settings.outreach_mailboxes]
    if not any(is_warm(ctx, r, day) for r in rows):
        return False
    if persist:
        ctx.db.kv_set("sales_cold_stopped", "1")
        ctx.db.log_event("sales_cold_stopped")
        ctx.notifier.send("Email: the outreach mailboxes are warm, so the bot no longer sends cold email from sales@.")
    return True


# ------------------------------------------------------------------ caps
def cap_for(ctx, r: dict, day: date, sales_stopped: bool, gate_placement: bool = True) -> int:
    if not send_day(ctx, day) or r["state"] == "stopped":
        return 0
    if (dns_state(ctx, r["address"].split("@")[-1]) or {}).get("auth_ok") is False:
        return 0
    if r["kind"] == "outreach":
        c = min(int(r["daily_cap"] or _o(ctx, "warmup_start_per_day", 15)), _o(ctx, "warm_max_per_day", 50))
    else:
        if sales_stopped:
            return 0
        pw = _e(ctx, "sales_mailbox", "per_weekday", default={}) or {}
        base = int(pw.get(day.weekday(), pw.get(str(day.weekday()), 0)) or 0)
        if base <= 0:
            return 0
        c = min(base + int(r["daily_cap"] or 0), int(_e(ctx, "sales_mailbox", "max_per_day", default=base)))
    if r["state"] == "halved":
        c //= 2
    mr = manual_restart(ctx)
    if mr and ctx.db.kv_get(f"manual_restart:{r['address']}") and (mr["until"] is None or day < mr["until"]):
        c = min(c, mr["per_day"])                   # restarted on Ray's date: his volume until 'until'
    ds = day_state(ctx, r["address"], day)               # today's hard bounces act at once
    if ds == "stopped":
        return 0
    if ds == "halved":
        c //= 2
    if (gate_placement and not ctx.dry_run and placement.configured(ctx)
            and ctx.limits.get("placement", "before_first_send", default=True)
            and not placement.landed_inbox_today(ctx, r["address"])):
        return 0
    return max(0, c)


def clip_total(ctx, caps: dict[str, int]) -> dict[str, int]:
    left, out, sales = int(_e(ctx, "total_daily_cap", default=250)), {}, sales_address(ctx)
    for addr in sorted(caps, key=lambda a: a == sales):        # outreach mailboxes first
        out[addr] = max(0, min(caps[addr], left))
        left -= out[addr]
    return out


def daily_caps(ctx) -> dict[str, int]:
    """Mailbox address -> cold emails (new + follow-ups) allowed today, after all health rules."""
    day = today(ctx)
    refresh(ctx, day)
    stopped = sales_cold_stopped(ctx, day)
    return clip_total(ctx, {mb.address: cap_for(ctx, mailbox_row(ctx, mb.address, mb.kind), day, stopped)
                            for mb in all_mailboxes(ctx)})


def preview_caps(ctx, day: date) -> dict[str, int]:
    """Caps for a later day (report: 'tomorrow's caps'), assuming today ends as it stands. Writes nothing."""
    t = today(ctx)
    rows = {}
    for mb in all_mailboxes(ctx):
        r = advance(ctx, mailbox_row(ctx, mb.address, mb.kind), health_row(ctx, mb.address, t), t,
                    placement.bad_on(ctx, mb.address, t))
        rows[mb.address] = _restart(ctx, r, day, persist=False)
    outreach = [rows[m.address] for m in ctx.settings.outreach_mailboxes]
    stopped = sales_cold_stopped(ctx, day, outreach, persist=False)
    return clip_total(ctx, {a: cap_for(ctx, r, day, stopped, gate_placement=False) for a, r in rows.items()})
