"""Warm leads card for Ray's dashboard (read-only).

card_data(conn) works on the dashboard's read-only SQLite connection (mode=ro + query_only). It reuses the exact
stage logic of leadbot/warm.py through a tiny read-only adapter, so the dashboard and the Telegram nudges never
disagree. Nothing is written; nothing secret is selected (no bodies beyond the short reply excerpt the Leads tab
already shows, no tokens, no addresses of the sender).
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

UK = ZoneInfo("Europe/London")
MAX_ROWS = 15


class _ReadOnlyDB:
    """The few DB methods warm.stage_of uses, on a read-only connection. Any write attempt raises."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def one(self, sql, params=()):
        return self.conn.execute(sql, tuple(params)).fetchone()

    def all(self, sql, params=()):
        return self.conn.execute(sql, tuple(params)).fetchall()

    def scalar(self, sql, params=(), default=None):
        r = self.conn.execute(sql, tuple(params)).fetchone()
        return default if r is None or r[0] is None else r[0]

    def kv_get(self, key, default=None):
        r = self.conn.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return r[0] if r else default

    def _no_write(self, *a, **k):
        raise PermissionError("the dashboard is read-only")

    execute = insert = kv_set = log_event = suppress = queue_for_ray = _no_write


def _uk_time(utc: str | None) -> str:
    if not utc:
        return ""
    try:
        t = datetime.strptime(utc[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone(UK)
    except ValueError:
        return ""
    return t.strftime("%a %d %b %H:%M")


def _wait_text(row: dict) -> str:
    if row["stage"] in ("approved", "lost"):
        return ""
    if row.get("waiting_on") == "us":
        from leadbot.warm import WORK_DAY_HOURS
        h = row.get("waiting_hours") or 0
        return (f"waiting on us {int(h)} working h" if h < 2 * WORK_DAY_HOURS
                else f"waiting on us {h / WORK_DAY_HOURS:.0f} working days")
    d = row.get("waiting_days") or 0
    return f"waiting on them {d} working day{'s' if d != 1 else ''}"


def card_data(conn: sqlite3.Connection, now: datetime | None = None) -> dict:
    """{'counts', 'total', 'urgent', 'won_this_week', 'rows': [...]} for the Warm leads card."""
    from leadbot import warm                                           # lazy: keeps the webapp import light
    now = now or datetime.now(UK)
    db = _ReadOnlyDB(conn)
    ctx = SimpleNamespace(db=db, now=lambda: now, paused=False)
    rows = warm.leads(ctx)
    counts = {s: sum(r["stage"] == s for r in rows) for s in warm.STAGES}
    urgent = [r for r in rows if r.get("waiting_on") == "us" and (r.get("waiting_hours") or 0) > warm.NUDGE_US_HOURS]
    week = (now - timedelta(days=7)).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    when = warm.approved_at_many(ctx, [r["firm_id"] for r in rows if r["stage"] == "approved"])
    won = sum(1 for r in rows if r["stage"] == "approved" and (when.get(r["firm_id"]) or "") >= week)
    out_rows = []
    for r in rows[:MAX_ROWS]:
        out_rows.append({
            "firm": r["name"], "domain": r["domain"] or "",
            "stage": r["stage"], "stage_label": warm.STAGE_LABEL[r["stage"]],
            "waiting": _wait_text(r), "urgent": r in urgent,
            "last_type": r["last_category"], "last_when": _uk_time(r["last_in"]),
            "text": " ".join((r["snippet"] or "").split())[:160],
            "portals": [{"name": p["name"], "url": p["url"] if (p.get("url") or "").startswith("https://") else ""}
                        for p in r["portals"]][:3],
            "next": r["next_action"],
        })
    return {"counts": counts, "total": len(rows), "urgent": len(urgent), "won_this_week": won,
            "labels": dict(warm.STAGE_LABEL), "rows": out_rows}
