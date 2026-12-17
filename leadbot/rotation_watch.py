"""Rotation watch alert (B4, 16 Dec; BOARD backlog #5; research R3 round 3 section 4, rules W1-W3).

Ray moved the form rotation from 14 to 7 days (16 Dec 15:14 UK). This job watches whether the repeat ('rotation')
forms annoy people more than first contacts, and tells the lead and Ray once there is enough evidence. It CHANGES NO
SETTING: forms.rotation_days is Ray's decision, and the existing brakes (complaint_halves_cap, complaints_to_stop)
keep acting on their own. It only writes an event ('rotation_watch'), its own kv marks (rotation_watch_*) and ONE
Telegram message to Ray (lead 17 Dec, BOARD backlog #2: the daily supply watch now runs inside the bot and alerts Ray;
notice kind 'rotation' - Settings -> Notifications, 'ping' by default, Ray can make it silent or app-only). The message
carries the supply watch's own 7-day lines (supply_watch.watch) for context. No alert = no message; at most one message
per UK day per cause (W1 / W2 / W3): a cause already reported today waits for the next day's run, nothing is lost.

Counting is the daily supply watch's own (leadbot/supply_watch.py: form_clicks, stops, after_what) - called, not
copied, so B6's fixes to it (what counts as a complaint) apply here too. All per FIRM:
  A_r  firms whose rotation form the site accepted since `since` (kv rotation_watch_since, default the rotation
       change 2026-12-16 15:20 UTC; reset to now whenever forms.rotation_days changes);
  S_r  of those, firms with a stop or a complaint within 7 days after that form, with nothing else from the bot in
       between (after_what says the last thing they got was a rotation form); C_r the complaints among them;
  A_f / S_f  the same for first-contact forms over the same window (the last 7 days if that has fewer than 300).
Rules (every run; each alert once - W2 / W3 once per 100-form bucket of A_r, W1 once per complaint):
  W1  any complaint after a rotation form                                     -> ALERT
  W2  A_r >= 300 and stops per 100 rotation forms >= 3.0                         -> ALERT
  W3  A_r >= 300, A_f >= 300, S_r >= 5 and the rotation stop rate >= 2 x the first-contact rate -> ALERT
  otherwise 'collecting A_r/300' or OK (no notice).
Job 'rotation_watch' daily at 03:35 UK (off-peak). Read-only report: python -m leadbot.rotation_watch --report
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone

SINCE_DEFAULT = "2026-12-16 15:20:00"      # Ray's 14 -> 7 day rotation change (UTC)
MIN_ACCEPTED = 300
BUCKET = 100
STOP_RATE = 3.0                            # stops per 100 rotation forms
RATIO = 2.0                                # x the first-contact stop rate
MIN_STOPS = 5
WINDOW = timedelta(days=7)
KV = "rotation_watch_"
NOTICE_KIND = "rotation"                   # appsettings.NOTIFY_KINDS: Ray picks ping / silent / app-only
CAUSES = ("W1", "W2", "W3")


def _ts(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(str(s)[:19]).replace(tzinfo=timezone.utc)


def _rotation_days(ctx) -> str:
    try:
        return str(ctx.limits.get("forms", "rotation_days", default=14))
    except Exception:                                    # noqa: BLE001
        return "?"


def since(ctx, write: bool = True) -> str:
    """The start of the window: the rotation change, or the last time forms.rotation_days changed."""
    days, cur = _rotation_days(ctx), ctx.db.kv_get(KV + "since") or SINCE_DEFAULT
    seen = ctx.db.kv_get(KV + "days")
    if seen is None:
        if write:
            ctx.db.kv_set(KV + "days", days)
            ctx.db.kv_set(KV + "since", cur)
        return cur
    if seen != days:
        new = _ts(ctx.now())
        if write:
            ctx.db.kv_set(KV + "since", new)
            ctx.db.kv_set(KV + "days", days)
            ctx.db.log_event("rotation_watch_reset", data={"rotation_days": [seen, days], "since": new})
        return new
    return cur


def _accepted(clicks: list[dict], want) -> dict[int, dict]:
    """firm id -> its first accepted form of this kind in the window (clicks come in time order)."""
    out: dict[int, dict] = {}
    for c in clicks:
        if c["acc"] and want(c["cls"]) and c["firm_id"] not in out:
            out[c["firm_id"]] = c
    return out


def measure(ctx, since_ts: str | None = None, write: bool = False) -> dict:
    from . import supply_watch as W
    now = ctx.now()
    since_ts = since_ts or since(ctx, write=write)
    hi = _ts(now + timedelta(minutes=1))
    clicks = W.form_clicks(ctx, since_ts, hi)
    rot = _accepted(clicks, lambda cls: cls.startswith("rot"))
    first = _accepted(clicks, lambda cls: cls == "first")
    first_lo, first_window = since_ts, "since"
    if len(first) < MIN_ACCEPTED:                        # too few first contacts in the window: the last 7 days
        first_lo, first_window = _ts(now - WINDOW), "7 days"
        first = _accepted(W.form_clicks(ctx, first_lo, hi), lambda cls: cls == "first")
    s_r, c_r, s_f = set(), {}, set()
    for s in W.stops(ctx, min(since_ts, first_lo), hi):
        fid, t = s.get("firm_id"), s.get("t")
        if not fid or not t:
            continue
        for sent, bucket in ((rot.get(fid), "rot"), (first.get(fid), "first")):
            if sent is None or not (_dt(sent["t"]) <= _dt(t) <= _dt(sent["t"]) + WINDOW):
                continue
            last = W.after_what(ctx, fid, t)
            if bucket == "rot" and last.startswith("rot"):
                s_r.add(fid)
                if s["kind"] == "complaint":
                    c_r.setdefault(fid, s)
            elif bucket == "first" and last == "first":
                s_f.add(fid)
    a_r, a_f = len(rot), len(first)
    stop_r = 100.0 * len(s_r) / a_r if a_r else 0.0
    stop_f = 100.0 * len(s_f) / a_f if a_f else 0.0
    by_variant: dict[str, list[int]] = {}
    ids = [c["id"] for c in rot.values()]
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        for r in ctx.db.all(f"SELECT id, firm_id, COALESCE(variant,'?') AS v FROM messages WHERE id IN "
                            f"({','.join('?' * len(part))})", part):
            v = by_variant.setdefault(r["v"], [0, 0])
            v[0] += 1
            v[1] += r["firm_id"] in s_r
    return {"since": since_ts, "rotation_days": _rotation_days(ctx), "a_r": a_r, "s_r": len(s_r), "c_r": len(c_r),
            "a_f": a_f, "s_f": len(s_f), "first_window": first_window, "stop_r": round(stop_r, 2),
            "stop_f": round(stop_f, 2), "ratio": round(stop_r / stop_f, 2) if stop_f else None,
            "by_variant": by_variant,
            "complaints": [{"firm_id": fid, "day": str(s.get("day") or str(s.get("t"))[:10])}
                           for fid, s in sorted(c_r.items())]}


def rules(m: dict) -> list[tuple[str, str]]:
    """(dedupe key, rule) of every rule that holds now."""
    out = [(f"W1:{c['firm_id']}:{c['day']}", "W1") for c in m["complaints"]]
    bucket = m["a_r"] // BUCKET
    if m["a_r"] >= MIN_ACCEPTED:
        if m["stop_r"] >= STOP_RATE:
            out.append((f"W2:{bucket}", "W2"))
        if m["a_f"] >= MIN_ACCEPTED and m["s_r"] >= MIN_STOPS and m["stop_r"] >= RATIO * m["stop_f"]:
            out.append((f"W3:{bucket}", "W3"))
    return out


# what each rule means, in Ray's words (the first lines of the Telegram message)
PLAIN = {"W1": "Someone complained after a repeat (rotation) form.",
         "W2": f"{STOP_RATE:g} or more in every 100 repeat forms got a 'stop' reply.",
         "W3": f"Repeat forms get 'stop' replies at {RATIO:g}x the first-contact rate or more."}
WHY = {"W1": "a complaint after a rotation (repeat) form",
       "W2": f"stops >= {STOP_RATE:g} per 100 accepted rotation forms",
       "W3": f"rotation stop rate >= {RATIO:g}x the first-contact rate (>= {MIN_STOPS} stops)"}


def line(m: dict) -> str:
    since_txt = _dt(m["since"]).strftime("%d %b %H:%M")
    ratio = f"x{m['ratio']:g}" if m["ratio"] is not None else "x-"
    status = f"collecting {m['a_r']}/{MIN_ACCEPTED}" if m["a_r"] < MIN_ACCEPTED else "measuring"
    return (f"Rotation watch (since {since_txt} UTC, {m['rotation_days']}-day rotation): accepted {m['a_r']} | "
            f"stops {m['s_r']} ({m['stop_r']:g}/100) | complaints {m['c_r']} | first contact {m['s_f']}/{m['a_f']} "
            f"({m['stop_f']:g}/100, {m['first_window']}) | ratio {ratio} | {status}")


def notice(m: dict, fired: list[str], context: str = "") -> str:
    variants = ", ".join(f"{v} {a}/{s}" for v, (a, s) in sorted(m["by_variant"].items()))
    return (" ".join(PLAIN[r] for r in fired) + "\n"
            + "Rotation watch ALERT: " + "; ".join(f"{r} {WHY[r]}" for r in fired) + "\n" + line(m)
            + (f"\n  by variant (accepted/stops): {variants}" if variants else "")
            + "\nNothing was changed: forms.rotation_days (7 or 14) is Ray's decision; the complaint brakes act on "
              "their own."
            + (f"\n\n{context}" if context else ""))


def short(m: dict, fired: list[str]) -> str:
    """The one chat line (the full text is in the app's Messages)."""
    return (f"Rotation watch: {PLAIN[fired[0]]}" + (f" (+{len(fired) - 1} more)" if len(fired) > 1 else "")
            + f" {m['s_r']} stops, {m['c_r']} complaints / {m['a_r']} repeat forms. Nothing changed.")[:200]


def supply_context(ctx) -> str:
    """The daily supply watch's own 7-day totals + wave lines (supply_watch.watch), for the alert. '' on any error."""
    try:
        from . import supply_watch
        lines = supply_watch.watch(ctx).splitlines()
        return "Supply watch, last 7 days:\n" + "\n".join(lines[-2:])
    except Exception:                                    # noqa: BLE001 - the alert goes out without it
        return ""


def uk_day(ctx) -> str:
    from .context import UK
    return ctx.now().astimezone(UK).date().isoformat()


def run(ctx) -> dict:
    """Job rotation_watch: measure, then each rule that holds and was not alerted for its bucket / complaint yet ->
    one event + ONE Telegram message to Ray (kind 'rotation'). At most one message per UK day per cause: a cause
    already reported today keeps its new keys for the next run. Never changes a setting."""
    m = measure(ctx, write=True)
    day = uk_day(ctx)
    ctx.db.kv_set(KV + "checked", json.dumps({"at": _ts(ctx.now()), "a_r": m["a_r"], "s_r": m["s_r"],
                                              "c_r": m["c_r"], "a_f": m["a_f"], "s_f": m["s_f"]}))
    today = {r for r in CAUSES if ctx.db.kv_get(f"{KV}day:{day}:{r}")}
    go = [(key, rule) for key, rule in rules(m)
          if rule not in today and not ctx.db.kv_get(f"{KV}alert:{m['since']}:{key}")]
    fired = list(dict.fromkeys(rule for _, rule in go))
    out = {**m, "fired": fired}
    if not fired:
        return out
    stamp = _ts(ctx.now())
    for key, _rule in go:
        ctx.db.kv_set(f"{KV}alert:{m['since']}:{key}", stamp)
    for rule in fired:
        ctx.db.kv_set(f"{KV}day:{day}:{rule}", stamp)
    ctx.db.log_event("rotation_watch", data={**{k: v for k, v in m.items() if k != "complaints"}, "rules": fired,
                                             "complaint_firms": [c["firm_id"] for c in m["complaints"]]})
    ctx.db.kv_set(KV + "last", json.dumps({"at": stamp, "rules": fired, "a_r": m["a_r"]}))
    text = notice(m, fired, supply_context(ctx))
    try:
        ctx.notifier.alert(text, kind=NOTICE_KIND, short=short(m, fired))      # Ray only (internal)
    except Exception:                                    # noqa: BLE001 - never lose it: the app's Messages
        from . import notify
        notify.store(ctx.db, NOTICE_KIND, text, [], "app")
    return out


def report(ctx) -> str:
    m = measure(ctx, write=False)
    held = [r for _, r in rules(m)]
    last = ctx.db.kv_get(KV + "last")
    checked = ctx.db.kv_get(KV + "checked")
    return line(m) + ("\n  would alert now: " + ", ".join(dict.fromkeys(held)) if held else "\n  no rule holds") + \
        (f"\n  last alert: {last}" if last else "") + (f"\n  last daily check: {checked}" if checked else "")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.rotation_watch",
                                 description="Read-only: the rotation watch numbers and whether a rule holds now.")
    ap.add_argument("--report", action="store_true")
    ap.parse_args(argv)
    from pathlib import Path

    from .audit import RODB
    from .config import load_settings
    from .limits import Limits
    from .tools.forms_rate import RoCtx
    st = load_settings()
    try:
        from .appsettings import attach_ro
        limits = attach_ro(Limits(st.limits_path), st.db_path)
    except Exception:                                    # noqa: BLE001
        limits = Limits(st.limits_path)
    tun = getattr(st, "tunable_path", None) or (Path(st.limits_path).parent / "tunable.yaml")
    print(report(RoCtx(RODB(st.db_path), limits, st, tunables_path=tun)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
