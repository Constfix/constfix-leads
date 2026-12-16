"""Every real Send click of the forms lane, success or failure (LEAD3 16 Dec).

The daily attempts ceiling (App Settings 'Attempts ceiling', forms.max_attempts_per_day, 2000 live) is there so that
failures can never spin the lane - but it counted clicks by messages.sent_at, and a clearly failed form gets NO sent_at
(it is not a contact: send_gate and the 14-day rotation read sent_at as 'we reached them'). So failed clicks were never
counted and, with 6 forms side by side, a day of failures could run past the ceiling.

messages.clicked_at is written in the same statement that reserves the click (status 'sending'), kept whatever the
result, and cleared only when Send was never pressed after all. The ceiling, the Live / Forms 'tried' numbers and the
hourly Telegram pulse all count with clicks_between(), so they show the same number. Rows from before the column
existed fall back to sent_at (what was counted before). Ray's CAPTCHA queue ('assist') and send-by-hand rows are not
the bot's clicks and are never counted. The accepted target (1000) is unchanged: it still counts accepted forms only.
"""
from __future__ import annotations

COL = "clicked_at"
OWN = "COALESCE(variant,'') NOT IN ('assist','by_hand')"
# the rows a click leaves: sent (incl. 'no clear answer'), failed after the click, or mid-send
CLICK = f"channel='form' AND status IN ('sent','failed','sending') AND {OWN}"
# in [lo, hi): by clicked_at, or (rows written before the column) by sent_at; parameters (lo, hi, lo, hi)
IN_DAY = f"(({COL} >= ? AND {COL} < ?) OR ({COL} IS NULL AND sent_at >= ? AND sent_at < ?))"
WHERE = f"{CLICK} AND {IN_DAY}"
INDEX = f"CREATE INDEX IF NOT EXISTS messages_clicked ON messages({COL}) WHERE {COL} IS NOT NULL"


def ensure_column(db) -> None:
    """Additive migration (never drops anything)."""
    if COL not in {r["name"] for r in db.all("PRAGMA table_info(messages)")}:
        db.execute(f"ALTER TABLE messages ADD COLUMN {COL} TEXT")
    db.execute(INDEX)


def has_column(conn) -> bool:
    try:
        return any(r[1] == COL for r in conn.execute("PRAGMA table_info(messages)").fetchall())
    except Exception:                                    # noqa: BLE001
        return False


def clicks_between(conn, lo: str, hi: str) -> int:
    """Real Send clicks of the bot in [lo, hi) on a sqlite3 connection (read-only is fine)."""
    if has_column(conn):
        sql, args = f"SELECT COUNT(*) FROM messages WHERE {WHERE}", (lo, hi, lo, hi)
    else:                                               # a database the bot has not migrated yet: the old count
        sql, args = f"SELECT COUNT(*) FROM messages WHERE {CLICK} AND sent_at >= ? AND sent_at < ?", (lo, hi)
    row = conn.execute(sql, args).fetchone()
    return int((row[0] if row else 0) or 0)
