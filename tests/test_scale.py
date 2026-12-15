"""Scale & performance (agent 11): indexes/migrations are safe, the indexed lookups return exactly what the old
full scans did, SQLite copes with the bot's threads + the read-only dashboard, and old telemetry rolls up.
Full-size timings: `python -m leadbot.tools.scale` (100k firms, 1M events) or LEADBOT_SCALE_BENCH=1 pytest."""
import json
import os
import random
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

from leadbot.checker import gate, rules
from leadbot.db import DB, INDEXES, TELEMETRY_EVENTS
from leadbot.tools import scale


@pytest.fixture
def big(ctx):
    """The test ctx filled with a small synthetic dataset (2k firms, 10k events...)."""
    scale.generate(ctx.db.path, 0.02, seed=11)
    ctx.db.execute("ANALYZE")
    return ctx


def _index_names(db):
    return {r["name"] for r in db.all("SELECT name FROM sqlite_master WHERE type='index'")}


# ------------------------------------------------------------------ migrations
def test_migration_adds_indexes_and_columns_to_an_old_database(tmp_path):
    path = tmp_path / "old.sqlite3"
    c = sqlite3.connect(path)               # an old-shaped database: no new columns, a row in each table we touch
    c.executescript("""
        CREATE TABLE firms (id INTEGER PRIMARY KEY, name TEXT NOT NULL, domain TEXT UNIQUE, website TEXT,
          segment TEXT, firm_type TEXT, area TEXT, postcode TEXT, source TEXT NOT NULL, keyword TEXT, place_id TEXT,
          company_no TEXT, company_type TEXT, company_status TEXT, is_corporate INTEGER,
          status TEXT NOT NULL DEFAULT 'found', reject_reason TEXT, score REAL, channel TEXT, fact_text TEXT,
          fact_quote TEXT, fact_url TEXT, form_url TEXT, form_notes TEXT, angle TEXT,
          created_at TEXT NOT NULL DEFAULT (datetime('now')), updated_at TEXT NOT NULL DEFAULT (datetime('now')),
          checked_at TEXT);
        CREATE TABLE contact_history (id INTEGER PRIMARY KEY, domain TEXT, firm_name TEXT, channel TEXT,
          contacted_on TEXT, source TEXT NOT NULL, replied INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE replies (id INTEGER PRIMARY KEY, firm_id INTEGER, message_id INTEGER, mailbox TEXT NOT NULL,
          imap_uid TEXT, rfc_message_id TEXT UNIQUE, from_addr TEXT, subject TEXT, snippet TEXT, category TEXT,
          return_date TEXT, handled INTEGER NOT NULL DEFAULT 0, draft_ref TEXT, alerted_at TEXT, received_at TEXT);
        INSERT INTO firms(name, domain, source) VALUES ('Acme Lettings Ltd', 'acme.co.uk', 'seed');
        INSERT INTO contact_history(domain, firm_name, channel, contacted_on, source)
            VALUES ('acme.co.uk', 'Acme Lettings Ltd (Acme Homes London)', 'form', '2026-12-08', 'forms_used:sent');
        INSERT INTO replies(mailbox, from_addr, category) VALUES ('sales@x', 'Jo@Acme.co.uk', 'certs');
    """)
    c.commit()
    c.close()
    db = DB(path)
    names = _index_names(db)
    for sql in INDEXES:
        assert sql.split(" IF NOT EXISTS ")[1].split(" ON ")[0] in names
    assert db.scalar("SELECT COUNT(*) FROM firms") == 1 and db.scalar("SELECT COUNT(*) FROM contact_history") == 1
    assert db.one("SELECT from_domain FROM replies")[0] == "acme.co.uk"
    assert db.backfill_name_keys() == 1
    r = db.one("SELECT name_key, name_key2 FROM contact_history")
    assert (r["name_key"], r["name_key2"]) == tuple(rules.name_variants("Acme Lettings Ltd (Acme Homes London)"))
    DB(path)                                  # opening again is a no-op (IF NOT EXISTS / columns already there)
    assert db.backfill_name_keys() == 0


def test_name_keys_rebuild_when_the_name_rules_change(ctx):
    db = ctx.db
    db.execute("INSERT INTO contact_history(domain, firm_name, channel, contacted_on, source) "
               "VALUES (NULL, 'Hexagon Letting Co Ltd', 'whatsapp', '2026-12-01', 'whatsapp_log:sent')")
    db.backfill_name_keys()
    assert db.scalar("SELECT COUNT(*) FROM contact_history WHERE firm_name IS NOT NULL AND name_key IS NULL") == 0
    db.kv_set("ch_name_key_rules", "older rules")            # as if checker.rules changed since the keys were made
    fresh = DB(db.path)
    fresh.backfill_name_keys()
    assert fresh.kv_get("ch_name_key_rules") != "older rules"
    assert fresh.scalar("SELECT COUNT(*) FROM contact_history WHERE firm_name IS NOT NULL AND name_key IS NULL") == 0


# ------------------------------------------------------------------ indexed lookups == the old full scans
def test_history_for_matches_a_full_scan_with_same_firm_name(big):
    db = big.db
    rng = random.Random(3)
    firms = db.all("SELECT * FROM firms ORDER BY id")
    hist = db.all("SELECT * FROM contact_history ORDER BY id")
    # add awkward names: brackets, legal words, '&', apostrophes, case
    for name in ("J & K Estates Limited", "O'Neill's Lettings LLP", "Neon Property Services Ltd (Neon Properties London)",
                 "THE PROPERTY TEAM PLC", "Mayfords (block management)"):
        db.execute("INSERT INTO contact_history(domain, firm_name, channel, contacted_on, source) VALUES (?,?,?,?,?)",
                   (None, name, "form", "2026-12-08", "forms_used:sent"))
    hist = db.all("SELECT * FROM contact_history ORDER BY id")
    probes = [(f["domain"], f["website"], f["name"]) for f in rng.sample(list(firms), 60)]
    probes += [(None, None, "J and K Estates"), (None, None, "ONeills Lettings"), (None, None, "Neon Properties London"),
               (None, None, "Property Team"), (None, None, "Mayfords")]
    for dom, web, name in probes:
        doms = {d for d in (dom, rules.norm_domain(web) if web else None) if d}
        want = [h["id"] for h in hist if (h["domain"] and h["domain"] in doms) or rules.same_firm_name(h["firm_name"], name)]
        got = [h["id"] for h in db.history_for(doms, name)]
        assert got == want, (dom, name)


def test_indexed_touches_equals_gate_touches(big):
    db = big.db
    sample = db.all("SELECT f.* FROM firms f WHERE f.status IN ('verified','contacted','replied') ORDER BY id LIMIT 60")
    sample += db.all("SELECT f.* FROM firms f JOIN contact_history h ON h.domain=f.domain LIMIT 30")
    # replies arriving from the firm's domain without a firm_id (the LIKE '%@domain' path)
    for f in sample[:10]:
        db.execute("INSERT INTO replies(mailbox, from_addr, category) VALUES ('sales@constfix.co.uk', ?, 'certs')",
                   (f"Someone@{f['domain'].upper()}",))
    for f in sample:
        assert scale.touches_indexed(big, f) == gate.touches(big, f), f["domain"]


def test_success_onepass_equals_dashboard_success(big):
    from leadbot.webapp import data as wd
    c = wd.connect_ro(big.db.path)
    now = datetime.now(timezone.utc).astimezone(wd.UK)
    for dry in (False, True):
        assert json.dumps(scale.success_onepass(c, {}, now, dry), sort_keys=True) == \
            json.dumps(wd.success(c, {}, now, dry), sort_keys=True)


def test_bulk_next_batch_equals_the_sorted_query(big):
    db = DB(big.db.path)                     # re-open: adds the ch_bulk index now that the table exists
    assert "ch_bulk_pick" in _index_names(db)
    orig = ("SELECT b.* FROM ch_bulk b LEFT JOIN keywords k ON k.source='ch_bulk' AND k.query='bulk:'||b.sic||' '||b.area "
            "WHERE b.state='new' AND COALESCE(k.retired,0)=0 AND COALESCE(k.weight,1)>0 AND b.segment NOT IN ({}) "
            "ORDER BY b.score*COALESCE(k.weight,1) DESC, b.company_no LIMIT ?")
    for off in (["sellers"], ["sellers", "operators"], []):
        o = off or ["-"]
        for limit in (1, 40, 500):
            want = [r["company_no"] for r in db.all(orig.format(",".join("?" * len(o))), (*o, limit))]
            assert [r["company_no"] for r in scale.bulk_next_batch(db, off, limit)] == want, (off, limit)


def test_hot_paths_use_indexes(big):
    db = DB(big.db.path)
    plans = {
        "touches messages": ("SELECT channel FROM messages WHERE firm_id=? AND (status='sent' OR (channel='form' AND "
                             "status IN ('failed','sending') AND sent_at IS NOT NULL))", (1,)),
        "contacts by firm": ("SELECT * FROM contacts WHERE firm_id=?", (1,)),
        "reply by address": ("SELECT 1 FROM contacts c WHERE lower(c.email)=?", ("a@b.c",)),
        "reply by msg id": ("SELECT * FROM messages WHERE message_id_header IN (?)", ("<x>",)),
        "replies by domain": ("SELECT category FROM replies WHERE firm_id=? OR from_domain IN (?)", (1, "x.co.uk")),
        "last verified event": ("SELECT data FROM events WHERE firm_id=? AND type='verified' ORDER BY id DESC LIMIT 1", (1,)),
        "history by name": ("SELECT * FROM contact_history WHERE domain IN (?) UNION SELECT * FROM contact_history "
                            "WHERE name_key IN (?) UNION SELECT * FROM contact_history WHERE name_key2 IN (?) ORDER BY id",
                            ("x.co.uk", "acme", "acme")),
    }
    for label, (sql, params) in plans.items():
        plan = " ".join(r["detail"] for r in db.all("EXPLAIN QUERY PLAN " + sql, params))
        assert "USING" in plan and "SCAN" not in plan.replace("SCAN CONSTANT ROW", ""), (label, plan)


def test_every_hot_path_runs(big):
    for name, fn in scale.hot_paths(big).items():
        fn()                                   # no errors on realistic data (timings: leadbot.tools.scale)


# ------------------------------------------------------------------ concurrency
def test_threads_and_dashboard_reader_never_hit_database_is_locked(big):
    """4 check workers + forms lane + main lane writing, the dashboard reading on its own read-only connection."""
    from leadbot.webapp import data as wd
    db = big.db
    stop = time.monotonic() + 4.0
    errors: list[str] = []
    counts = {"writes": 0, "reads": 0}
    lock = threading.Lock()
    firm_ids = [r["id"] for r in db.all("SELECT id FROM firms LIMIT 500")]

    def guard(fn):
        def run():
            rng = random.Random(threading.get_ident())
            while time.monotonic() < stop:
                try:
                    fn(rng)
                except sqlite3.OperationalError as e:
                    errors.append(f"{threading.current_thread().name}: {e}")
                    return
        return run

    def checker(rng):                          # what check_firm writes for one firm
        fid = rng.choice(firm_ids)
        db.execute("UPDATE firms SET status='checking', updated_at=datetime('now') WHERE id=?", (fid,))
        db.execute("INSERT OR IGNORE INTO contacts(firm_id, email, source_url, source_kind) VALUES (?,?,?,?)",
                   (fid, f"t{rng.random()}@x{fid}.co.uk", "https://x/contact", "own_site"))
        db.log_event("verified", fid, "checker", {"phones": []})
        db.execute("UPDATE firms SET status='verified', checked_at=datetime('now') WHERE id=?", (fid,))
        gate.touches(big, db.one("SELECT * FROM firms WHERE id=?", (fid,)))
        with lock:
            counts["writes"] += 1

    def forms(rng):                            # forms lane: message + kv marker + event
        fid = rng.choice(firm_ids)
        mid = db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES "
                        "(?, 'form', 'first', 'x', 'sending', datetime('now'))", (fid,))
        db.kv_set(f"form_try:{fid}", "2026-12-15")
        db.execute("UPDATE messages SET status='sent' WHERE id=?", (mid,))
        db.log_event("form_sent", fid, "forms")

    def main_lane(rng):                        # reports + kv + name-key backfill
        db.kv_set("job_last:send", datetime.now(timezone.utc).isoformat())
        db.execute("INSERT INTO contact_history(domain, firm_name, channel, contacted_on, source) VALUES (?,?,?,?,?)",
                   (f"r{rng.random()}.co.uk", "New Firm Ltd", "email_ray", "2026-12-15", "ray_sent"))
        db.backfill_name_keys()
        db.scalar("SELECT COUNT(*) FROM messages WHERE status='sent' AND sent_at>=datetime('now','-1 day')")

    def reader(rng):                           # the dashboard's read-only connection
        c = wd.connect_ro(db.path)
        try:
            wd.today(c, {}, datetime.now(timezone.utc).astimezone(wd.UK), False)
            wd.forms_by_day(c, {}, datetime.now(timezone.utc).astimezone(wd.UK), False)
        finally:
            c.close()
        with lock:
            counts["reads"] += 1

    threads = [threading.Thread(target=guard(checker), name=f"check{i}") for i in range(4)]
    threads += [threading.Thread(target=guard(forms), name="forms"), threading.Thread(target=guard(main_lane), name="main"),
                threading.Thread(target=guard(reader), name="dashboard")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert not errors, errors
    assert counts["writes"] > 20 and counts["reads"] > 5, counts
    assert db.scalar("PRAGMA journal_mode") == "wal"
    assert db.scalar("PRAGMA busy_timeout") == 30000 and db.scalar("PRAGMA synchronous") == 1      # NORMAL


# ------------------------------------------------------------------ event retention
def test_rollup_moves_only_old_telemetry_and_keeps_counts(ctx):
    db = ctx.db
    old = (datetime.now(timezone.utc) - timedelta(days=120)).strftime("%Y-%m-%d 10:00:00")
    recent = (datetime.now(timezone.utc) - timedelta(days=10)).strftime("%Y-%m-%d 10:00:00")
    rows = [(old, "send_gate", "checker", None)] * 5 + [(old, "forms_run", "forms", None)] * 2
    rows += [(old, "verified", "checker", 7), (old, "approved", "reply", 7), (old, "form_complaint", "forms", 7),
             (old, "found", "osm", 7), (old, "dup", "hygiene", 7)]          # business events: kept forever
    rows += [(recent, "send_gate", "checker", None)] * 3
    db.conn.executemany("INSERT INTO events(ts, type, source, firm_id) VALUES (?,?,?,?)", rows)
    db.insert("INSERT INTO firms(name, domain, source) VALUES ('Keep Ltd', 'keep.co.uk', 'seed')")
    before = {t: db.scalar("SELECT COUNT(*) FROM events WHERE type=?", (t,)) for t in ("verified", "approved", "dup")}
    out = db.rollup_events(keep_days=90, batch=3)               # small batches: several transactions
    assert out["rolled_up"] == 7
    daily = {(r["type"], r["source"]): r["n"] for r in db.all("SELECT * FROM events_daily")}
    assert daily == {("send_gate", "checker"): 5, ("forms_run", "forms"): 2}
    assert db.scalar("SELECT COUNT(*) FROM events WHERE type='send_gate'") == 3                   # recent kept
    assert {t: db.scalar("SELECT COUNT(*) FROM events WHERE type=?", (t,)) for t in before} == before
    assert db.scalar("SELECT COUNT(*) FROM firms") == 1
    assert db.rollup_events(keep_days=90)["rolled_up"] == 0                                        # idempotent
    assert "verified" not in TELEMETRY_EVENTS and "found" not in TELEMETRY_EVENTS                 # read back by code


# ------------------------------------------------------------------ optional full-size benchmark
@pytest.mark.skipif(os.environ.get("LEADBOT_SCALE_BENCH") != "1", reason="full-size benchmark: LEADBOT_SCALE_BENCH=1")
def test_full_size_benchmark(tmp_path):
    res = scale.run(1.0, keep=str(tmp_path / "run"), reps=1, proposed=True)
    slow = {k: v for k, v in res.items() if not k.startswith("_") and isinstance(v, float) and v > 1000}
    print(json.dumps(res, indent=1, default=str))
    assert not slow, slow
