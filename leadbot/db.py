"""SQLite database (WAL). One file, all state. Nothing is ever deleted: rows are marked instead."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

-- Every firm we have ever seen. domain is the dedupe key (lowercase, no www).
CREATE TABLE IF NOT EXISTS firms (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  domain TEXT UNIQUE,
  website TEXT,
  segment TEXT,              -- core | finders | sellers | operators | event_driven | portals
  firm_type TEXT,            -- free text, e.g. "block manager"
  area TEXT,                 -- borough / town
  postcode TEXT,
  source TEXT NOT NULL,      -- companies_house | places | brave | directory:<name> | case_study | stotles | seed
  keyword TEXT,              -- the query that found it
  place_id TEXT,             -- Google place id (the only Places field we may keep)
  company_no TEXT,
  company_type TEXT,         -- ltd | llp | plc | registered-society | charitable-incorporated-organisation | ...
  company_status TEXT,       -- active | dissolved | ...
  is_corporate INTEGER,      -- 1 corporate subscriber, 0 sole trader/partnership, NULL unknown
  status TEXT NOT NULL DEFAULT 'found',
      -- found -> checking -> verified | rejected ; verified -> contacted -> replied ; any -> dnc
  reject_reason TEXT,
  score REAL,
  channel TEXT,              -- email | form | none | ray (form handed to Ray: captcha/tick-box)
  fact_text TEXT,            -- the true personal fact (our words)
  fact_quote TEXT,           -- exact quote from their site that backs it
  fact_url TEXT,
  form_url TEXT,
  form_notes TEXT,           -- json: captcha, tickbox, no_solicitation, fields...
  angle TEXT,
  phones TEXT,               -- json list of published phone numbers (for the DNC phone check)
  corporate_evidence TEXT,   -- json: how we know it's a corporate body (CH record or quote)
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at TEXT NOT NULL DEFAULT (datetime('now')),
  checked_at TEXT
);
CREATE INDEX IF NOT EXISTS firms_status ON firms(status);
CREATE INDEX IF NOT EXISTS firms_keyword_source ON firms(keyword, source);

CREATE TABLE IF NOT EXISTS contacts (
  id INTEGER PRIMARY KEY,
  firm_id INTEGER NOT NULL REFERENCES firms(id),
  email TEXT NOT NULL UNIQUE,
  first_name TEXT,
  role TEXT,
  is_generic INTEGER NOT NULL DEFAULT 0,   -- info@, office@ ...
  source_url TEXT NOT NULL,                -- where we found it (required)
  source_kind TEXT NOT NULL,               -- own_site | listing | hunter | seed
  published_on_own_site INTEGER NOT NULL DEFAULT 0,
  mx_ok INTEGER,
  verify_status TEXT,                      -- good | catch_all | bad | invalid | disposable | unknown | error
  verified_at TEXT,
  dead INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Every outbound message (email or form) and every draft/apology.
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY,
  firm_id INTEGER NOT NULL REFERENCES firms(id),
  contact_id INTEGER REFERENCES contacts(id),
  channel TEXT NOT NULL,          -- email | form
  kind TEXT NOT NULL,             -- first | followup | apology | prospect | reply (draft Ray can send)
  mailbox TEXT,                   -- sending address (email) or form url (form)
  subject TEXT,
  body TEXT NOT NULL,
  variant TEXT,                   -- A/B label
  status TEXT NOT NULL,           -- drafted | queued | sent | failed | blocked | dry_run
  blocked_reason TEXT,
  screenshot_path TEXT,
  message_id_header TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  sent_at TEXT
);
CREATE INDEX IF NOT EXISTS messages_firm ON messages(firm_id);
CREATE INDEX IF NOT EXISTS messages_sent ON messages(sent_at);

CREATE TABLE IF NOT EXISTS replies (
  id INTEGER PRIMARY KEY,
  firm_id INTEGER REFERENCES firms(id),
  message_id INTEGER REFERENCES messages(id),
  mailbox TEXT NOT NULL,
  imap_uid TEXT,
  rfc_message_id TEXT UNIQUE,
  from_addr TEXT,
  subject TEXT,
  snippet TEXT,
  category TEXT,      -- bounce | ooo | stop | interested | job | price | certs | call | keep_on_file | question | complaint | other
  return_date TEXT,   -- for out-of-office
  handled INTEGER NOT NULL DEFAULT 0,
  draft_ref TEXT,     -- Gmail draft reference for Ray
  alerted_at TEXT,
  received_at TEXT
);

-- Permanent do-not-contact + exclusions. kind: domain | email | name | phone
CREATE TABLE IF NOT EXISTS suppression (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL,
  value TEXT NOT NULL,
  reason TEXT NOT NULL,
  source TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE(kind, value)
);

-- Contact history from outside this bot (forms-used CSV, WhatsApp log, Gmail) for the 30-day rule.
CREATE TABLE IF NOT EXISTS contact_history (
  id INTEGER PRIMARY KEY,
  domain TEXT,
  firm_name TEXT,
  channel TEXT,
  contacted_on TEXT,   -- ISO date
  source TEXT NOT NULL,
  replied INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ch_domain ON contact_history(domain);

CREATE TABLE IF NOT EXISTS mailboxes (
  address TEXT PRIMARY KEY,
  kind TEXT NOT NULL,             -- outreach | sales
  state TEXT NOT NULL DEFAULT 'active',   -- active | halved | stopped
  first_send_on TEXT,
  daily_cap INTEGER,
  healthy_streak INTEGER NOT NULL DEFAULT 0,
  stopped_until TEXT,
  reason TEXT
);

CREATE TABLE IF NOT EXISTS health_daily (
  day TEXT NOT NULL,
  mailbox TEXT NOT NULL,
  sent INTEGER NOT NULL DEFAULT 0,
  bounces INTEGER NOT NULL DEFAULT 0,
  spam_blocks INTEGER NOT NULL DEFAULT 0,
  complaints INTEGER NOT NULL DEFAULT 0,
  optouts INTEGER NOT NULL DEFAULT 0,
  replies INTEGER NOT NULL DEFAULT 0,
  blocklisted INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(day, mailbox)
);

-- Spam-placement tests: a test email from each sending mailbox to each of our own seed inboxes.
CREATE TABLE IF NOT EXISTS placement_tests (
  id INTEGER PRIMARY KEY,
  mailbox TEXT NOT NULL,          -- sending address
  seed TEXT NOT NULL,             -- seed inbox address
  token TEXT NOT NULL UNIQUE,     -- unique code in the subject/body to find it
  sent_at TEXT NOT NULL,
  checked_at TEXT,
  result TEXT                     -- inbox | spam | missing | error | dry_run
);

CREATE TABLE IF NOT EXISTS keywords (
  id INTEGER PRIMARY KEY,
  query TEXT NOT NULL,
  segment TEXT,
  area TEXT,
  source TEXT NOT NULL,           -- which engine runs it
  runs INTEGER NOT NULL DEFAULT 0,
  found INTEGER NOT NULL DEFAULT 0,
  verified INTEGER NOT NULL DEFAULT 0,
  positive INTEGER NOT NULL DEFAULT 0,
  weight REAL NOT NULL DEFAULT 1.0,
  retired INTEGER NOT NULL DEFAULT 0,
  last_run TEXT,
  UNIQUE(query, source)
);

-- Ray's queue: things only Ray can do.
CREATE TABLE IF NOT EXISTS ray_queue (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL,     -- captcha_form | tickbox_form | tender | portal | draft | prospect | idea | complaint
  firm_id INTEGER,
  title TEXT NOT NULL,
  detail TEXT,
  url TEXT,
  status TEXT NOT NULL DEFAULT 'open',   -- open | done | dismissed
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS spend (
  id INTEGER PRIMARY KEY,
  ts TEXT NOT NULL DEFAULT (datetime('now')),
  provider TEXT NOT NULL,   -- places | brave | millionverifier | hunter | llm
  units INTEGER NOT NULL,
  cost_usd REAL NOT NULL,
  note TEXT
);

CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY,
  ts TEXT NOT NULL DEFAULT (datetime('now')),
  type TEXT NOT NULL,
  firm_id INTEGER,
  source TEXT,
  data TEXT
);
CREATE INDEX IF NOT EXISTS events_type ON events(type, ts);

-- Ray's one-tap outcome tags
CREATE TABLE IF NOT EXISTS outcomes (
  id INTEGER PRIMARY KEY,
  firm_id INTEGER NOT NULL,
  outcome TEXT NOT NULL,    -- interested | added_to_list | job | not_interested
  ts TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS tunables (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  reason TEXT
);

CREATE TABLE IF NOT EXISTS kv (
  key TEXT PRIMARY KEY,
  value TEXT
);
"""


def norm_domain(value: str | None) -> str | None:
    """'https://www.Example.co.uk/contact' -> 'example.co.uk'."""
    if not value:
        return None
    v = value.strip().lower()
    for p in ("https://", "http://"):
        if v.startswith(p):
            v = v[len(p):]
    v = v.split("/")[0].split("?")[0].split("#")[0]
    if "@" in v:
        v = v.split("@", 1)[1]
    if v.startswith("www."):
        v = v[4:]
    return v.strip(".") or None


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class DB:
    def __init__(self, path: Path | str):
        self.path = str(path)
        self._local = threading.local()
        self.executescript(SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        """Add columns that newer versions need (never drops anything)."""
        have = {r["name"] for r in self.all("PRAGMA table_info(firms)")}
        for col in ("phones", "corporate_evidence"):
            if col not in have:
                self.execute(f"ALTER TABLE firms ADD COLUMN {col} TEXT")
        # email body wording label (email-<angle>-N); messages.variant keeps the email subject A/B label
        if "body_variant" not in {r["name"] for r in self.all("PRAGMA table_info(messages)")}:
            self.execute("ALTER TABLE messages ADD COLUMN body_variant TEXT")

    @property
    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, isolation_level=None)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA foreign_keys=ON")
            c.execute("PRAGMA busy_timeout=30000")
            self._local.conn = c
        return c

    def executescript(self, sql: str) -> None:
        self.conn.executescript(sql)

    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        return self.conn.execute(sql, tuple(params))

    def insert(self, sql: str, params: Iterable[Any] = ()) -> int:
        return self.conn.execute(sql, tuple(params)).lastrowid

    def one(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Row | None:
        return self.conn.execute(sql, tuple(params)).fetchone()

    def all(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        return self.conn.execute(sql, tuple(params)).fetchall()

    def scalar(self, sql: str, params: Iterable[Any] = (), default: Any = None) -> Any:
        r = self.conn.execute(sql, tuple(params)).fetchone()
        return default if r is None or r[0] is None else r[0]

    # ---- small helpers used everywhere ----
    def log_event(self, type_: str, firm_id: int | None = None, source: str | None = None, data: Any = None) -> None:
        self.execute(
            "INSERT INTO events(type, firm_id, source, data) VALUES (?,?,?,?)",
            (type_, firm_id, source, json.dumps(data) if data is not None else None),
        )

    def kv_get(self, key: str, default: str | None = None) -> str | None:
        r = self.one("SELECT value FROM kv WHERE key=?", (key,))
        return r["value"] if r else default

    def kv_set(self, key: str, value: str | None) -> None:
        self.execute(
            "INSERT INTO kv(key, value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )

    def suppress(self, kind: str, value: str, reason: str, source: str) -> None:
        value = value.strip().lower() if kind != "phone" else "".join(ch for ch in value if ch.isdigit())
        if kind == "domain":
            value = norm_domain(value) or value
        self.execute(
            "INSERT OR IGNORE INTO suppression(kind, value, reason, source) VALUES (?,?,?,?)",
            (kind, value, reason, source),
        )

    def is_suppressed(self, kind: str, value: str | None) -> bool:
        if not value:
            return False
        v = value.strip().lower()
        if kind == "domain":
            v = norm_domain(v) or v
        elif kind == "phone":
            v = "".join(ch for ch in v if ch.isdigit())
            if v.startswith("0"):          # UK national -> international form as stored (44...)
                alt = "44" + v[1:]
                if self.one("SELECT 1 FROM suppression WHERE kind='phone' AND value IN (?,?)", (v, alt)):
                    return True
        return self.one("SELECT 1 FROM suppression WHERE kind=? AND value=?", (kind, v)) is not None

    def queue_for_ray(self, kind: str, title: str, detail: str | None = None, url: str | None = None,
                      firm_id: int | None = None) -> int:
        existing = self.one(
            "SELECT id FROM ray_queue WHERE kind=? AND title=? AND status='open'", (kind, title)
        )
        if existing:
            return existing["id"]
        return self.insert(
            "INSERT INTO ray_queue(kind, firm_id, title, detail, url) VALUES (?,?,?,?,?)",
            (kind, firm_id, title, detail, url),
        )
