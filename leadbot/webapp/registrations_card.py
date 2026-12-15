"""Supplier registrations + company profile card for Ray's dashboard (read-only; agent 7).

Works on the dashboard's read-only connection. The `registrations` table may not exist yet (created on the bot's
first registration run): then the card says so. Never selects anything sensitive (there is nothing sensitive stored).
"""
from __future__ import annotations

import json
import sqlite3

MAX_ROWS = 12


def card(conn, limits, now, dry_run) -> dict:
    have = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='registrations'").fetchone()
    prof = conn.execute("SELECT value FROM kv WHERE key='company_profile'").fetchone()
    skipped = conn.execute("SELECT value FROM kv WHERE key='company_profile_skipped'").fetchone()
    try:
        answered = set(json.loads(prof[0] if prof else "{}")) | set(json.loads(skipped[0] if skipped else "[]"))
    except (ValueError, TypeError):
        answered = set()
    from leadbot.registrations.profile import QUESTIONS
    out = {"profile_left": [q.ask for q in QUESTIONS if q.key not in answered][:10],
           "profile_total": len(QUESTIONS), "counts": {}, "waiting": [], "sent": []}
    if not have:
        return out
    out["counts"] = {r[0]: r[1] for r in conn.execute("SELECT status, COUNT(*) FROM registrations GROUP BY status")}
    for r in conn.execute("SELECT r.id, r.status, r.kind, r.detail, r.url, r.left_json, f.name FROM registrations r "
                          "JOIN firms f ON f.id=r.firm_id WHERE r.status IN ('waiting_ray','prepared') "
                          "ORDER BY r.updated_at DESC LIMIT ?", (MAX_ROWS,)):
        try:
            left = [x.get("label") or "box" for x in json.loads(r[5] or "[]")][:5]
        except (ValueError, TypeError, AttributeError):
            left = []
        out["waiting"].append({"id": r[0], "firm": r[6], "why": (r[3] or "")[:120], "url": r[4], "left": left,
                               "kind": r[2]})
    for r in conn.execute("SELECT r.status, r.updated_at, f.name FROM registrations r JOIN firms f ON f.id=r.firm_id "
                          "WHERE r.status IN ('sent','unconfirmed') ORDER BY r.updated_at DESC LIMIT ?", (MAX_ROWS,)):
        out["sent"].append({"firm": r[2], "when": (r[1] or "")[:10], "confirmed": r[0] == "sent"})
    return out


def safe_card(conn, limits, now, dry_run) -> dict:
    try:
        return card(conn, limits, now, dry_run)
    except sqlite3.Error as e:
        return {"error": f"not available yet ({type(e).__name__})"}
