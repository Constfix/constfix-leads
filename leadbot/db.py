"""SQLite database (WAL). One file, all state. Nothing is ever deleted: rows are marked instead."""
from __future__ import annotations

import itertools
import json
import re
import sqlite3
import sys
import threading
import time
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

-- Repair-reporting portals a firm uses (agent 5, 16 Dec: leadbot/portal_hosts.py, finder/portal_users.py).
-- portal: fixflo | dwellant; how: ct (Certificate Transparency + the portal's landing page) | site (its own site
-- links to / embeds the portal). Tagged firms go first in the forms queue; the portal itself is never contacted.
CREATE TABLE IF NOT EXISTS firm_portals (
  firm_id INTEGER NOT NULL,
  portal TEXT NOT NULL,
  url TEXT,
  how TEXT NOT NULL,
  seen_at TEXT NOT NULL DEFAULT (datetime('now')),
  PRIMARY KEY(firm_id, portal)
);

-- Daily counts of old telemetry events (agent 11): raw rows older than 90 days are rolled up here, then removed.
CREATE TABLE IF NOT EXISTS events_daily (
  day TEXT NOT NULL,
  type TEXT NOT NULL,
  source TEXT NOT NULL DEFAULT '',
  n INTEGER NOT NULL,
  PRIMARY KEY(day, type, source)
);
"""


# Indexes for the hot paths at scale (agent 11, 15 Dec: 100k firms, 1M events, 50k messages). IF NOT EXISTS, so
# they are added once to a live database on the next start (a few seconds on a big events table). Each one is used
# by a query that otherwise scans a whole table; see tests/test_scale.py for the timings.
INDEXES = (
    # contacts by firm (gate, checker, writer) and reply matching by address (lower(email))
    "CREATE INDEX IF NOT EXISTS contacts_firm ON contacts(firm_id)",
    "CREATE INDEX IF NOT EXISTS contacts_email_lower ON contacts(lower(email))",
    # messages: 'sent in a window' (reports, dashboard funnels, caps) as an index-only scan
    "CREATE INDEX IF NOT EXISTS messages_status_sent ON messages(status, sent_at, channel, kind, firm_id)",
    "CREATE INDEX IF NOT EXISTS messages_status_created ON messages(status, created_at)",
    "CREATE INDEX IF NOT EXISTS messages_firm_status ON messages(firm_id, status, sent_at)",
    "CREATE INDEX IF NOT EXISTS messages_channel_variant ON messages(channel, variant, firm_id)",
    "CREATE INDEX IF NOT EXISTS messages_msgid ON messages(message_id_header) WHERE message_id_header IS NOT NULL",
    # replies by firm / sender domain / time
    "CREATE INDEX IF NOT EXISTS replies_firm ON replies(firm_id, received_at)",
    "CREATE INDEX IF NOT EXISTS replies_from_domain ON replies(from_domain)",
    "CREATE INDEX IF NOT EXISTS replies_received ON replies(received_at)",
    # events per firm (gate reads the last 'verified' event of a firm; dashboard firm lookup)
    "CREATE INDEX IF NOT EXISTS events_firm ON events(firm_id, type) WHERE firm_id IS NOT NULL",
    # firms: forms lane picks, check order, reports by checked_at, hygiene groupings
    "CREATE INDEX IF NOT EXISTS firms_status_channel ON firms(status, channel, score)",
    "CREATE INDEX IF NOT EXISTS firms_status_checked ON firms(status, checked_at)",
    "CREATE INDEX IF NOT EXISTS firms_source ON firms(source, status)",
    "CREATE INDEX IF NOT EXISTS firms_company_no ON firms(company_no)",
    "CREATE INDEX IF NOT EXISTS firms_postcode ON firms(postcode)",
    # contact_history: name keys (see backfill_name_keys) and source/date
    "CREATE INDEX IF NOT EXISTS ch_name_key ON contact_history(name_key)",
    "CREATE INDEX IF NOT EXISTS ch_name_key2 ON contact_history(name_key2) WHERE name_key2 IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS ch_name_pending ON contact_history(id) WHERE name_key IS NULL AND firm_name IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS ch_source ON contact_history(source)",
    # small tables that are still read often
    "CREATE INDEX IF NOT EXISTS placement_mailbox ON placement_tests(mailbox, sent_at)",
    "CREATE INDEX IF NOT EXISTS spend_provider_ts ON spend(provider, ts)",
    "CREATE INDEX IF NOT EXISTS ray_queue_status ON ray_queue(status, kind)",
    "CREATE INDEX IF NOT EXISTS keywords_source ON keywords(source, retired)",
)
NAME_KEYS_REANALYZE = 200     # keys filled in one backfill after which contact_history's statistics are refreshed
CH_BULK_INDEXES = (     # ch_bulk is created by finder/ch_bulk.py; these are only added when the table exists
    "CREATE INDEX IF NOT EXISTS ch_bulk_pick ON ch_bulk(state, sic, area, score)",
)

# Event types that are pure telemetry (counts, timings, skips). ONLY these are ever rolled up and removed after
# keep_days. Everything else (verified, approved, dup, opt_out, form_complaint, forms_paused, unapproved, excluded,
# seed_imported, brain_weekly, ...) is kept forever: some code reads it back as business state.
TELEMETRY_EVENTS = (
    "send_gate", "form_skipped", "form_dry_run", "website_guessed", "duplicate_skipped", "check_requeued",
    "source_error", "forms_run", "message_blocked", "ch_bulk_progress", "ch_bulk_run", "job_failed",
    "placement_send_error", "imap_error", "fact_llm_skip", "fact_llm_error", "deliverability_check",
    "ops_sqlite_maintenance", "ops_analyze_weekly", "ops_backup_check", "ops_disk_check", "ops_screenshots_report",
    "ops_cache_cap", "ops_process_check", "hygiene_run", "finder_stats", "forms_given_up_retry", "slow_queries",
)

# SQLite settings for several threads + the read-only dashboard on one WAL file (agent 11).
CONN_PRAGMAS = (
    "PRAGMA foreign_keys=ON",
    "PRAGMA busy_timeout=30000",       # wait up to 30 s for a writer instead of 'database is locked'
    "PRAGMA synchronous=NORMAL",       # safe with WAL (a power cut can lose the last commit, never corrupt)
    "PRAGMA cache_size=-32000",        # 32 MB page cache per connection
    "PRAGMA mmap_size=268435456",      # 256 MB memory-mapped reads
    "PRAGMA temp_store=MEMORY",
)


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


# ------------------------------------------------------------------ slow-query monitor (agent 11)
SLOW_MS = 250.0              # a query at least this slow is counted
SLOW_FLUSH_S = 600           # one 'slow_queries' event every 10 minutes (only if something was slow)
SLOW_TOP = 10                # shapes per event (by total time)
_perf = time.perf_counter
_SLOW_PENDING = [False]      # any monitor in this process holds unflushed counts (cheap test on every query)
_TICK = itertools.count()    # while counts are pending, only 1 query in 256 looks at the flush clock
_SQL_STRING = re.compile(r"'(?:[^']|'')*'")
_SQL_NUMBER = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?![\w.])")
_SQL_LIST = re.compile(r"\((?:\s*\?\s*,)+\s*\?\s*\)")
_SQL_SPACE = re.compile(r"\s+")


def sql_shape(sql: str) -> str:
    """'SELECT * FROM firms WHERE id IN (3,4,5) AND name='Acme'' -> 'SELECT * FROM firms WHERE id IN (?…) AND
    name=?'. Strings and numbers are replaced, IN-lists collapsed: the shape never carries values."""
    s = _SQL_STRING.sub("?", sql or "")
    s = _SQL_NUMBER.sub("?", s)
    s = _SQL_LIST.sub("(?…)", s)
    return _SQL_SPACE.sub(" ", s).strip()[:300]


def _caller() -> str:
    """'module:function:line' of the first frame outside this file (only on slow queries, so the cost is fine)."""
    f = sys._getframe(3)
    while f is not None and f.f_globals.get("__name__") == __name__:
        f = f.f_back
    if f is None:
        return "?"
    return f"{f.f_globals.get('__name__', '?')}:{f.f_code.co_name}:{f.f_lineno}"


class _SlowLog:
    """Per-process counts of slow query shapes. Thread-safe; flushing never recurses into itself."""

    def __init__(self):
        self.lock = threading.Lock()
        self.stats: dict[str, dict] = {}
        self.pending = False
        self.next_flush = time.monotonic() + SLOW_FLUSH_S
        self.local = threading.local()
        self.off_until = 0.0          # kv 'slowlog_off' is re-read at most once a minute
        self.off = False

    def _disabled(self, db) -> bool:
        now = time.monotonic()
        if now >= self.off_until:
            self.off_until = now + 60
            try:
                self.local.busy = True
                r = db.conn.execute("SELECT value FROM kv WHERE key='slowlog_off'").fetchone()
                self.off = bool(r and str(r[0]).strip().lower() in ("1", "true", "yes", "on"))
            except sqlite3.Error:
                self.off = False
            finally:
                self.local.busy = False
        return self.off

    def record(self, db, sql: str, ms: float) -> None:
        if getattr(self.local, "busy", False) or self._disabled(db):
            return
        shape, caller = sql_shape(sql), _caller()
        with self.lock:
            st = self.stats.setdefault(shape, {"n": 0, "total": 0.0, "max": 0.0, "samples": [], "callers": {}})
            st["n"] += 1
            st["total"] += ms
            st["max"] = max(st["max"], ms)
            if len(st["samples"]) < 500:
                st["samples"].append(ms)
            st["callers"][caller] = st["callers"].get(caller, 0) + 1
            self.pending = True
            _SLOW_PENDING[0] = True

    def flush(self, db, force: bool = False) -> dict | None:
        if getattr(self.local, "busy", False):
            return None
        with self.lock:
            if not force and time.monotonic() < self.next_flush:
                return None
            self.next_flush = time.monotonic() + SLOW_FLUSH_S
            stats, self.stats, self.pending = self.stats, {}, False
        with _SLOW_BY_FILE_LOCK:
            _SLOW_PENDING[0] = any(m.pending for m in _SLOW_BY_FILE.values())
        if not stats:
            return None
        top = sorted(stats.items(), key=lambda kv: -kv[1]["total"])[:SLOW_TOP]
        out = {"threshold_ms": SLOW_MS, "window_s": SLOW_FLUSH_S, "shapes": len(stats),
               "queries": [{"sql": shape, "n": st["n"], "total_ms": round(st["total"]),
                            "p95_ms": round(sorted(st["samples"])[max(0, int(len(st["samples"]) * 0.95) - 1)]),
                            "max_ms": round(st["max"]),
                            "callers": dict(sorted(st["callers"].items(), key=lambda kv: -kv[1])[:3])}
                           for shape, st in top]}
        try:
            self.local.busy = True
            db.conn.execute("INSERT INTO events(type, source, data) VALUES ('slow_queries', 'db', ?)",
                            (json.dumps(out),))
        except sqlite3.Error:
            pass
        finally:
            self.local.busy = False
        return out


_SLOW_BY_FILE: dict[str, _SlowLog] = {}
_SLOW_BY_FILE_LOCK = threading.Lock()


def _slowlog_for(path: str) -> _SlowLog:
    """One monitor per database file in this process (the bot's lanes share one; tests don't mix databases)."""
    with _SLOW_BY_FILE_LOCK:
        return _SLOW_BY_FILE.setdefault(str(path), _SlowLog())


# Names used to notice a change in checker.rules name normalisation (keys are rebuilt if their variants change).
_NAME_PROBES = ("Neon Property Services Ltd (Neon Properties London)", "Mayfords (block management)",
                "J & K Estates Limited", "O'Neill's Lettings LLP", "The Property Team plc")


class DB:
    def __init__(self, path: Path | str):
        self.path = str(path)
        self._local = threading.local()
        self._slow = _slowlog_for(self.path)
        self.executescript(SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        """Add columns and indexes that newer versions need (never drops anything; safe on a live DB)."""
        have = {r["name"] for r in self.all("PRAGMA table_info(firms)")}
        for col in ("phones", "corporate_evidence"):
            if col not in have:
                self.execute(f"ALTER TABLE firms ADD COLUMN {col} TEXT")
        # fact fallback (agent 13, 15 Dec): firms verified with no quotable fact, and the messages they got
        if "fact_fallback" not in have:
            self.execute("ALTER TABLE firms ADD COLUMN fact_fallback INTEGER")
        if "fact_fallback" not in {r["name"] for r in self.all("PRAGMA table_info(messages)")}:
            self.execute("ALTER TABLE messages ADD COLUMN fact_fallback INTEGER")
        # email body wording label (email-<angle>-N); messages.variant keeps the email subject A/B label
        if "body_variant" not in {r["name"] for r in self.all("PRAGMA table_info(messages)")}:
            self.execute("ALTER TABLE messages ADD COLUMN body_variant TEXT")
        if "personal_line" not in {r["name"] for r in self.all("PRAGMA table_info(messages)")}:   # Ray 03:25: 1 = the
            self.execute("ALTER TABLE messages ADD COLUMN personal_line INTEGER NOT NULL DEFAULT 0")  # CH line was in
        self._migrate_form_proof()
        from .forms.tracking import ensure_columns as _tracking_columns   # INV3: honest form tracking (additive)
        _tracking_columns(self)
        from .forms.prefilter import ensure_columns as _prefilter_columns  # agent 10: form success predictor
        _prefilter_columns(self)
        from .checker.potential import ensure_columns as _potential_columns  # IMP2d: per-lead job potential
        _potential_columns(self)
        from .checker.big_managers import ensure_columns as _big_columns  # IMP4: big block managers -> email lane
        _big_columns(self)
        from .outreach_mail.address_rules import ensure_columns as _addr_columns  # ENH2: contacts.seen_at
        _addr_columns(self)
        from .forms.clicks import ensure_column as _clicks_column    # LEAD3: every real Send click (attempts ceiling)
        _clicks_column(self)
        # contact_history name keys (agent 11): touches() looks rows up by index instead of scanning the whole table
        # with a regex per row. Filled in Python by backfill_name_keys(), never by a trigger (no custom SQL function
        # needed, so the sqlite3 CLI or a restore can still insert rows).
        have = {r["name"] for r in self.all("PRAGMA table_info(contact_history)")}
        for col in ("name_key", "name_key2"):
            if col not in have:
                self.execute(f"ALTER TABLE contact_history ADD COLUMN {col} TEXT")
        # BLOCKB 16 Dec: suppression.cleared - a reversible mark (never a deletion) that a row was set by mistake (a
        # site's copy of our own form read as 'stop'); NULL = in force. A later real suppression clears the mark again.
        if "cleared" not in {r["name"] for r in self.all("PRAGMA table_info(suppression)")}:
            self.execute("ALTER TABLE suppression ADD COLUMN cleared TEXT")
        # replies.from_domain: a generated column, so 'mail from @their-domain' is an index lookup, not LIKE '%@x'
        have = {r["name"] for r in self.all("PRAGMA table_xinfo(replies)")}
        if "from_domain" not in have:
            self.execute("ALTER TABLE replies ADD COLUMN from_domain TEXT GENERATED ALWAYS AS "
                         "(lower(substr(from_addr, instr(from_addr, '@') + 1))) VIRTUAL")
        for sql in INDEXES:
            self.execute(sql)
        if self.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ch_bulk'"):
            for sql in CH_BULK_INDEXES:
                self.execute(sql)
        self._fix_stale_history_stats()

    def _fix_stale_history_stats(self) -> None:
        """B6 (16 Dec, live diag b6-sqlv-2: SQLite 3.45.1, sqlite_stat1 ch_name_key '1395 1395' = taken while every
        key was empty; now 2,488 rows, 1,383 distinct keys): at start-up - before the lanes open their connections,
        which on 3.45 keep the statistics they were opened with - statistics that say 'every row has the same
        name_key' while the keys are filled are taken again (ANALYZE contact_history, milliseconds). Same rows; the
        send gate's name lookup searches its index instead of scanning the table."""
        try:
            r = self.one("SELECT stat FROM sqlite_stat1 WHERE tbl='contact_history' AND idx='ch_name_key'")
        except sqlite3.Error:
            return                                         # no statistics at all: nothing stale
        try:
            n, per = (int(x) for x in str(r["stat"] if r else "").split()[:2])
        except ValueError:
            return
        if per < max(50, n // 2):
            return
        if (self.scalar("SELECT COUNT(DISTINCT name_key) FROM contact_history", default=0) or 0) < 10:
            return                                         # the keys really are (nearly) all the same / empty
        self._refresh_history_stats()

    def _migrate_form_proof(self) -> None:
        """Form delivery evidence (agent 2, 15 Dec): proof_level email|server|page|unconfirmed|failed, proof_text (the
        site's own words or the server's status, <=140), proof_net (short network summary, never request bodies),
        full_shot_path (full-page picture; screenshot_path is the phone-sized crop)."""
        have = {r["name"] for r in self.all("PRAGMA table_info(messages)")}
        for col in ("proof_level", "proof_text", "proof_net", "full_shot_path"):
            if col not in have:
                self.execute(f"ALTER TABLE messages ADD COLUMN {col} TEXT")

    @property
    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, isolation_level=None)
            c.row_factory = sqlite3.Row
            for pragma in CONN_PRAGMAS:
                c.execute(pragma)
            self._local.conn = c
        return c

    def executescript(self, sql: str) -> None:
        self.conn.executescript(sql)

    # Every query goes through these five. Fast path per query: two perf_counter() calls, one multiplication, one
    # comparison and a global flag test; while slow counts wait to be flushed, 1 query in 256 checks the clock.
    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        t = _perf()
        cur = self.conn.execute(sql, tuple(params))
        if (_perf() - t) * 1000.0 >= SLOW_MS or (_SLOW_PENDING[0] and not next(_TICK) & 255):
            self._slow_after(sql, t)
        return cur

    def insert(self, sql: str, params: Iterable[Any] = ()) -> int:
        t = _perf()
        rid = self.conn.execute(sql, tuple(params)).lastrowid
        if (_perf() - t) * 1000.0 >= SLOW_MS or (_SLOW_PENDING[0] and not next(_TICK) & 255):
            self._slow_after(sql, t)
        return rid

    def one(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Row | None:
        t = _perf()
        r = self.conn.execute(sql, tuple(params)).fetchone()
        if (_perf() - t) * 1000.0 >= SLOW_MS or (_SLOW_PENDING[0] and not next(_TICK) & 255):
            self._slow_after(sql, t)
        return r

    def all(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        t = _perf()
        rows = self.conn.execute(sql, tuple(params)).fetchall()
        if (_perf() - t) * 1000.0 >= SLOW_MS or (_SLOW_PENDING[0] and not next(_TICK) & 255):
            self._slow_after(sql, t)
        return rows

    def scalar(self, sql: str, params: Iterable[Any] = (), default: Any = None) -> Any:
        t = _perf()
        r = self.conn.execute(sql, tuple(params)).fetchone()
        if (_perf() - t) * 1000.0 >= SLOW_MS or (_SLOW_PENDING[0] and not next(_TICK) & 255):
            self._slow_after(sql, t)
        return default if r is None or r[0] is None else r[0]

    # ---- slow-query monitor (agent 11) ----
    def _slow_after(self, sql: str, t0: float) -> None:
        """Queries over SLOW_MS are recorded by SQL *shape* only (literals stripped; parameter values are never
        seen here: they can hold email addresses). Counts are flushed as one 'slow_queries' event every
        SLOW_FLUSH_S seconds, on the next query after the time is up."""
        ms = (_perf() - t0) * 1000.0
        slow = self._slow
        if ms >= SLOW_MS:
            slow.record(self, sql, ms)
        if slow.pending and time.monotonic() >= slow.next_flush:
            slow.flush(self)

    def flush_slow_queries(self) -> dict | None:
        """Write the 'slow_queries' event now (if anything slow was seen). Returns the event data."""
        return self._slow.flush(self, force=True)

    # ---- contact_history lookups (agent 11) ----
    def backfill_name_keys(self, limit: int = 20000) -> int:
        """Fill contact_history.name_key/name_key2 for rows that have a firm_name but no key yet (new rows from the
        importer, hygiene, Ray's sync...). Keys are checker.rules.name_variants(firm_name)[0] and [1]; '' when the
        name has no usable variant. If the name rules change, all keys are rebuilt once. Cheap when nothing is new
        (partial index ch_name_pending)."""
        from .checker.rules import name_variants          # lazy: rules imports this module
        if not getattr(self, "_name_keys_checked", False):
            probe = "|".join(";".join(name_variants(n)) for n in _NAME_PROBES)
            if self.kv_get("ch_name_key_rules") != probe:
                self.execute("UPDATE contact_history SET name_key=NULL, name_key2=NULL WHERE firm_name IS NOT NULL")
                self.kv_set("ch_name_key_rules", probe)
            self._name_keys_checked = True
        rows = self.all("SELECT id, firm_name FROM contact_history WHERE name_key IS NULL AND firm_name IS NOT NULL "
                        "LIMIT ?", (limit,))
        if not rows:
            return 0
        upd = []
        for r in rows:
            v = name_variants(r["firm_name"] or "")
            upd.append((v[0] if v else "", v[1] if len(v) > 1 else None, r["id"]))
        for i in range(0, len(upd), 2000):          # short write transactions: other threads wait < ~50 ms
            with self.transaction():
                self.conn.executemany("UPDATE contact_history SET name_key=?, name_key2=? WHERE id=?",
                                      upd[i:i + 2000])
        if len(upd) >= NAME_KEYS_REANALYZE:
            self._refresh_history_stats()
        return len(upd)

    def _refresh_history_stats(self) -> None:
        """B6 (16 Dec): after many keys were filled at once (a new database, or the name rules changed and every key
        was rebuilt), contact_history's planner statistics are read again - only when the database has statistics
        at all (ANALYZE ran before). Statistics taken while the keys were still empty say 'every row has the same
        name_key', and SQLite 3.45 (the production image's and CI's) then SCANS the table for history_for's name
        lookup until the next weekly ANALYZE; SQLite 3.53 searched the index anyway. Same rows either way; one
        ANALYZE of a few thousand rows takes milliseconds."""
        try:
            if self.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sqlite_stat1'"):
                self.execute("ANALYZE contact_history")
        except sqlite3.Error:
            pass

    def transaction(self):
        """`with db.transaction():` one IMMEDIATE write transaction on this thread's connection (commit or roll back)."""
        db = self

        class _Tx:
            def __enter__(self_):
                db.conn.execute("BEGIN IMMEDIATE")

            def __exit__(self_, et, ev, tb):
                db.conn.execute("ROLLBACK" if et else "COMMIT")
                return False
        return _Tx()

    def rollup_events(self, keep_days: int = 90, types: Iterable[str] = TELEMETRY_EVENTS, batch: int = 20000,
                      max_batches: int = 50) -> dict:
        """Roll telemetry events older than keep_days into events_daily (day, type, source, count) and remove those
        raw rows, in short batches. Only `types` (TELEMETRY_EVENTS) are touched; business records (firms, messages,
        replies, contact_history, suppression...) and business events are never removed. Safe to re-run."""
        types = tuple(types)
        cutoff = datetime.now(timezone.utc).strftime("%Y-%m-%d 00:00:00")
        cutoff = self.scalar("SELECT datetime(?, ?)", (cutoff, f"-{int(keep_days)} days"))
        q = ",".join("?" * len(types))
        moved = 0
        for _ in range(max_batches):
            with self.transaction():
                ids = [r[0] for r in self.all(f"SELECT id FROM events WHERE type IN ({q}) AND ts < ? ORDER BY id "
                                              f"LIMIT ?", (*types, cutoff, batch))]
                if not ids:
                    break
                lo, hi = ids[0], ids[-1]
                self.execute(f"INSERT INTO events_daily(day, type, source, n) "
                             f"SELECT substr(ts,1,10), type, COALESCE(source,''), COUNT(*) FROM events "
                             f"WHERE id BETWEEN ? AND ? AND type IN ({q}) AND ts < ? GROUP BY 1, 2, 3 "
                             f"ON CONFLICT(day, type, source) DO UPDATE SET n = n + excluded.n",
                             (lo, hi, *types, cutoff))
                moved += self.execute(f"DELETE FROM events WHERE id BETWEEN ? AND ? AND type IN ({q}) AND ts < ?",
                                      (lo, hi, *types, cutoff)).rowcount
        if moved:
            self.log_event("events_rolled_up", data={"rows": moved, "keep_days": keep_days})
        return {"rolled_up": moved, "cutoff": cutoff}

    def history_for(self, domains: Iterable[str | None], name: str | None) -> list[sqlite3.Row]:
        """contact_history rows for a firm: same domain, or a name that rules.same_firm_name() would match
        (a shared name variant). Same rows as scanning the table with same_firm_name, by index."""
        from .checker.rules import name_variants
        self.backfill_name_keys()
        doms = [d for d in dict.fromkeys(domains) if d]
        names = name_variants(name or "")
        parts, params = [], []          # a UNION of indexed lookups (never a scan, whatever the table statistics say)
        if doms:
            parts.append(f"SELECT * FROM contact_history WHERE domain IN ({','.join('?' * len(doms))})")
            params += doms
        if names:
            q = ",".join("?" * len(names))
            parts += [f"SELECT * FROM contact_history WHERE name_key IN ({q})",
                      f"SELECT * FROM contact_history WHERE name_key2 IN ({q})"]
            params += names + names
        if not parts:
            return []
        return self.all(" UNION ".join(parts) + " ORDER BY id", params)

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
        self.execute(                      # a row cleared by mistake earlier is in force again (new reason / source)
            "INSERT INTO suppression(kind, value, reason, source) VALUES (?,?,?,?) ON CONFLICT(kind, value) DO UPDATE "
            "SET cleared=NULL, reason=excluded.reason, source=excluded.source WHERE suppression.cleared IS NOT NULL",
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
                if self.one("SELECT 1 FROM suppression WHERE kind='phone' AND value IN (?,?) AND cleared IS NULL",
                            (v, alt)):
                    return True
        return self.one("SELECT 1 FROM suppression WHERE kind=? AND value=? AND cleared IS NULL", (kind, v)) is not None

    def queue_for_ray(self, kind: str, title: str, detail: str | None = None, url: str | None = None,
                      firm_id: int | None = None, created_at: str | None = None) -> int:
        """created_at: 'YYYY-MM-DD HH:MM:SS' UTC from the caller's clock (ctx.now), else the database's now."""
        existing = self.one(
            "SELECT id FROM ray_queue WHERE kind=? AND title=? AND status='open'", (kind, title)
        )
        if existing:
            return existing["id"]
        return self.insert(
            "INSERT INTO ray_queue(kind, firm_id, title, detail, url, created_at) "
            "VALUES (?,?,?,?,?,COALESCE(?, datetime('now')))",
            (kind, firm_id, title, detail, url, created_at),
        )
