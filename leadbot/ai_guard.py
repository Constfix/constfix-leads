"""AI spend guard (IMP3, 16 Dec; INV3 found the AI on course to hit the $50 monthly cap around 18 Dec, after which every
AI call - segment, fact, reply sorting - fails for the rest of the month without anyone noticing).

Spend comes from the `spend` table (provider 'llm', one row per paid AI answer, note = what it was for). From it:

  spent     this calendar month (UTC), the same sum llm.py checks against llm.monthly_cap_usd
  pace      dollars a day: the last 24 hours when there are 24 hours of data this month (so a change such as quotes
            switched off shows within a day), else this month's average
  runs out  the date the cap is reached at that pace, or None when it lasts the month
  by use    the last 24 hours split by purpose (checker:segment, checker:fact, reply_classify ...)

The hourly job (main.job_ai_guard) tells Ray on Telegram, once a month each:
  * at 70% and at 90% of the cap,
  * when the pace means the cap runs out 3 or more days before the month ends (and half of it is gone),
  * when the cap is reached (AI checks have stopped until the 1st).
The command line is read-only:  python -m leadbot.ai_guard --report
"""
from __future__ import annotations

import argparse
import calendar
from datetime import datetime, timedelta, timezone
from pathlib import Path

WARN_AT = (0.7, 0.9)
EARLY_DAYS = 3                 # warn when the cap would run out at least this many days before the month ends


def _month_start(now: datetime) -> datetime:
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _month_end(now: datetime) -> datetime:
    last = calendar.monthrange(now.year, now.month)[1]
    return now.replace(day=last, hour=23, minute=59, second=59, microsecond=0)


def _s(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def status(db, cap: float | None, now: datetime | None = None) -> dict:
    """Read-only numbers for the warnings, the daily report and the command line."""
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    start = _month_start(now)
    spent = float(db.scalar("SELECT SUM(cost_usd) FROM spend WHERE provider='llm' AND ts>=?", (_s(start),), 0.0) or 0)
    day_ago = now - timedelta(hours=24)
    last24 = float(db.scalar("SELECT SUM(cost_usd) FROM spend WHERE provider='llm' AND ts>=?",
                             (_s(max(day_ago, start)),), 0.0) or 0)
    first = db.scalar("SELECT MIN(ts) FROM spend WHERE provider='llm' AND ts>=?", (_s(start),), None)
    hours_of_data = 0.0
    if first:
        try:
            hours_of_data = (now - datetime.strptime(first[:19], "%Y-%m-%d %H:%M:%S")).total_seconds() / 3600
        except ValueError:
            hours_of_data = 0.0
    if day_ago >= start and hours_of_data >= 24:
        pace = last24
    elif hours_of_data > 0:
        pace = spent / max(hours_of_data / 24, 1 / 24)
    else:
        pace = 0.0
    runs_out = None
    if cap and pace > 0 and spent < cap:
        when = now + timedelta(days=(cap - spent) / pace)
        if when <= _month_end(now):
            runs_out = when
    elif cap and spent >= cap:
        runs_out = now
    by_use = [(r["purpose"], int(r["calls"]), float(r["usd"])) for r in db.all(
        "SELECT COALESCE(note, '?') purpose, COUNT(*) calls, SUM(cost_usd) usd FROM spend WHERE provider='llm' "
        "AND ts>=? GROUP BY purpose ORDER BY usd DESC", (_s(day_ago),))]
    return {"spent": round(spent, 2), "cap": float(cap or 0), "pct": (spent / cap) if cap else 0.0,
            "pace": round(pace, 2), "last24": round(last24, 2), "runs_out": runs_out,
            "month_end": _month_end(now), "by_use": by_use, "now": now}


PURPOSE_WORDS = {"checker:segment": "deciding what kind of firm", "checker:fact": "finding a quote on their site",
                 "smooth_fact": "tidying quotes", "reply_classify": "sorting replies", "writer": "writing messages"}


def _uses(st: dict, top: int = 3) -> str:
    parts = []
    for purpose, calls, usd in st["by_use"][:top]:
        name = PURPOSE_WORDS.get(purpose, purpose)
        parts.append(f"{name} ${usd:.2f} ({calls} calls)")
    return ", ".join(parts)


def report_line(st: dict) -> str:
    """The daily report's AI line."""
    base = f"🤖 AI ${st['spent']:.2f} of ${st['cap']:.0f} this month"
    if not st["cap"]:
        return base
    if st["spent"] >= st["cap"]:
        return base + " · ⚠️ CAP REACHED: AI checks stopped until the 1st"
    if st["runs_out"]:
        return base + f" · ⚠️ at ${st['pace']:.2f}/day it runs out {st['runs_out']:%a %d %b}"
    return base + (f" · ${st['pace']:.2f}/day, lasts the month" if st["pace"] else "")


def render(st: dict) -> str:
    lines = [report_line(st)]
    lines.append(f"Last 24 h: ${st['last24']:.2f}" + (f" — {_uses(st, 6)}" if st["by_use"] else ""))
    return "\n".join(lines)


def check(ctx, now: datetime | None = None) -> list[str]:
    """Hourly job: the warnings due now (each at most once a month), sent to Ray. Returns what was sent."""
    cap = float(ctx.limits.get("llm", "monthly_cap_usd", default=5) or 0)
    if not cap:
        return []
    st = status(ctx.db, cap, now)
    month = st["now"].strftime("%Y-%m")
    due: list[tuple[str, str]] = []
    if st["spent"] >= cap:
        due.append(("cap", f"🛑 AI cap reached: ${st['spent']:.2f} of ${cap:.0f} this month. Every AI check (what kind "
                           f"of firm, sorting replies) has stopped until the 1st. To keep going, raise the AI "
                           f"budget (llm.monthly_cap_usd). Last 24 h went on: {_uses(st) or 'nothing'}."))
    else:
        reached = [lv for lv in WARN_AT if st["pct"] >= lv]
        if reached:                  # only the highest level reached speaks; lower ones are marked done with it
            level = max(reached)
            due.append((f"pct{int(level * 100)}",
                        f"⚠️ AI spend at {round(100 * st['pct'])}% of the monthly budget: ${st['spent']:.2f} of "
                        f"${cap:.0f}." + (f" At ${st['pace']:.2f}/day it runs out {st['runs_out']:%a %d %b}."
                                          if st["runs_out"] else " At this pace it lasts the month.")
                        + (f" Last 24 h: {_uses(st)}." if st["by_use"] else "")))
            for lower in reached:
                if lower != level:
                    due.append((f"pct{int(lower * 100)}", ""))
        if st["runs_out"] and st["pct"] >= 0.5 and \
                (st["month_end"] - st["runs_out"]).total_seconds() >= EARLY_DAYS * 86400:
            due.append(("early", f"⚠️ AI budget will run out early: at ${st['pace']:.2f}/day the ${cap:.0f} is gone "
                                 f"{st['runs_out']:%a %d %b}, {(st['month_end'] - st['runs_out']).days} days before "
                                 f"the month ends. After that the bot can't check new firms or sort replies."))
    texts = []
    for key, text in due:
        flag = f"aiguard:{key}:{month}"
        if ctx.db.kv_get(flag):
            continue
        ctx.db.kv_set(flag, st["now"].strftime("%Y-%m-%d %H:%M"))
        if text:
            texts.append(text)
            ctx.db.log_event("ai_guard", source="llm", data={"warning": key, "spent": st["spent"], "cap": cap,
                                                              "pace": st["pace"]})
    if texts:                        # one Telegram message per check, however many warnings are due
        notifier = getattr(ctx, "notifier", None)
        if notifier:
            notifier.send("\n".join(texts), kind="ai")
    return texts


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.ai_guard",
                                 description="Read-only: AI spend this month, pace, the date the cap runs out.")
    ap.add_argument("--report", action="store_true", help="print the numbers (the only mode)")
    ap.add_argument("--db", help="database path (default: the bot's)")
    a = ap.parse_args(argv)
    from .audit import RODB
    from .config import load_settings
    from .limits import Limits
    st_ = load_settings()
    db = RODB(Path(a.db) if a.db else st_.db_path)
    try:
        from .appsettings import attach_ro                 # the cap Ray set in the app, if he changed it
        lim = attach_ro(Limits(st_.limits_path), Path(a.db) if a.db else st_.db_path)
        cap = float(lim.get("llm", "monthly_cap_usd", default=5) or 0)
    except Exception:
        cap = 0.0
    print(render(status(db, cap)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
