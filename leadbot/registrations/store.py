"""`registrations` table: one row per registration page found (firm + url). Created on first use (no schema edit
needed elsewhere); the read-only dashboard copes with it missing.

status: found | sent | unconfirmed | failed | waiting_ray | prepared (document / email draft ready for Ray) |
        done (Ray finished it) | skipped (gate said no, wrong page...) | dry_run
Nothing sensitive is ever stored here: `left` lists only the LABELS of boxes Ray fills himself, never values.
"""
from __future__ import annotations

import json

SCHEMA = """
CREATE TABLE IF NOT EXISTS registrations (
  id INTEGER PRIMARY KEY,
  firm_id INTEGER NOT NULL,
  url TEXT NOT NULL,
  kind TEXT NOT NULL,                 -- form | portal | document | email | info
  link_text TEXT,
  fields TEXT,                        -- JSON: what the form asks (labels, types, required)
  note TEXT,
  doc_url TEXT,
  status TEXT NOT NULL DEFAULT 'found',
  detail TEXT,                        -- plain-words outcome
  left_json TEXT,                     -- JSON: labels + why, for boxes Ray finishes himself (never values)
  prefill_json TEXT,                  -- JSON: non-sensitive answers for Ray's finish (agent 15's helper can use it)
  file_path TEXT,                     -- prepared document (filled PQQ copy / answers sheet)
  message_id INTEGER,
  attempts INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE(firm_id, url)
);
CREATE INDEX IF NOT EXISTS registrations_status ON registrations(status);
"""
STATUSES = ("found", "sent", "unconfirmed", "failed", "waiting_ray", "prepared", "done", "skipped", "dry_run")


def ensure_table(db) -> None:
    db.executescript(SCHEMA)


def upsert(db, rec: dict) -> int:
    ensure_table(db)
    row = db.one("SELECT id, status FROM registrations WHERE firm_id=? AND url=?", (rec["firm_id"], rec["url"]))
    fields = json.dumps(rec.get("fields") or [], separators=(",", ":"))
    if row:
        if row["status"] == "found":
            db.execute("UPDATE registrations SET kind=?, link_text=?, fields=?, note=?, doc_url=?, "
                       "updated_at=datetime('now') WHERE id=?",
                       (rec["kind"], rec.get("link_text"), fields, rec.get("note"), rec.get("doc_url"), row["id"]))
        return row["id"]
    return db.insert("INSERT INTO registrations(firm_id, url, kind, link_text, fields, note, doc_url) "
                     "VALUES (?,?,?,?,?,?,?)", (rec["firm_id"], rec["url"], rec["kind"], rec.get("link_text"),
                                                fields, rec.get("note"), rec.get("doc_url")))


def set_status(db, reg_id: int, status: str, detail: str | None = None, **cols) -> None:
    assert status in STATUSES, status
    sets, params = ["status=?", "detail=?", "updated_at=datetime('now')"], [status, (detail or "")[:400]]
    for k, v in cols.items():
        if k not in ("left_json", "prefill_json", "file_path", "message_id"):
            raise KeyError(k)
        sets.append(f"{k}=?")
        params.append(v)
    db.execute(f"UPDATE registrations SET {', '.join(sets)} WHERE id=?", (*params, reg_id))


def counts(db, since_days: int | None = None) -> dict[str, int]:
    ensure_table(db)
    where = "" if since_days is None else f" WHERE updated_at >= datetime('now','-{int(since_days)} days')"
    return {r["status"]: r["n"] for r in db.all(f"SELECT status, COUNT(*) n FROM registrations{where} GROUP BY status")}
