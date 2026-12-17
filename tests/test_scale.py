"""Scale & performance (agent 11): indexes/migrations are safe, the indexed lookups return exactly what the old
full scans did, SQLite copes with the bot's threads + the read-only dashboard, and old telemetry rolls up.
Full-size timings: `python -m leadbot.tools.scale` (100k firms, 1M events) or LEADBOT_SCALE_BENCH=1 pytest."""
import json
import os
import random
import sqlite3
import threading
import time
from collections import Counter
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


# ---- the pre-agent-11 implementations, kept here only as references for the rewritten ones
def _old_funnel(c, since, where="", params=()):
    from collections import defaultdict
    from leadbot.webapp.data import COLD_KINDS, NOT_REAL, POSITIVE, _pct, _scalar
    kinds = ",".join("?" * len(COLD_KINDS))
    firms = [r[0] for r in c.execute(
        f"SELECT DISTINCT m.firm_id FROM messages m JOIN firms f ON f.id=m.firm_id WHERE m.status='sent' "
        f"AND m.sent_at>=? AND m.kind IN ({kinds}) {where}", (since, *COLD_KINDS, *params))]
    if not firms:
        return {"contacted": 0, "replied": 0, "positive": 0, "approved": 0,
                "reply_rate": 0.0, "positive_rate": 0.0, "approved_rate": 0.0}
    ids = ",".join(str(int(i)) for i in firms)
    cats = defaultdict(set)
    for r in c.execute(f"SELECT firm_id, category FROM replies WHERE firm_id IN ({ids}) AND received_at>=?", (since,)):
        cats[r["firm_id"]].add(r["category"] or "other")
    replied = sum(1 for s in cats.values() if s - set(NOT_REAL))
    positive = sum(1 for s in cats.values() if s & set(POSITIVE))
    approved = _scalar(c, f"SELECT COUNT(*) FROM firms WHERE id IN ({ids}) AND status='approved'")
    n = len(firms)
    return {"contacted": n, "replied": replied, "positive": positive, "approved": approved,
            "reply_rate": _pct(replied, n), "positive_rate": _pct(positive, n), "approved_rate": _pct(approved, n)}


def _old_success(c, now):
    from leadbot.webapp.data import utc_str
    out = {}
    for label, days in (("7d", 7), ("30d", 30)):
        since = utc_str(now - timedelta(days=days))
        segs = [r[0] or "unknown" for r in c.execute(
            "SELECT DISTINCT COALESCE(f.segment,'unknown') FROM messages m JOIN firms f ON f.id=m.firm_id "
            "WHERE m.status='sent' AND m.sent_at>=?", (since,))]
        out[label] = {
            "channels": {ch: _old_funnel(c, since, "AND m.channel=?", (ch,)) for ch in ("form", "email")},
            "segments": sorted(({"segment": s, **_old_funnel(c, since, "AND COALESCE(f.segment,'unknown')=?", (s,))}
                                for s in segs), key=lambda x: -x["contacted"]),
        }
    since = utc_str(now - timedelta(days=30))
    ab = []
    for r in c.execute("SELECT variant, COUNT(DISTINCT firm_id) n FROM messages WHERE channel='email' AND "
                       "status='sent' AND sent_at>=? AND variant IS NOT NULL GROUP BY variant ORDER BY variant", (since,)):
        f = _old_funnel(c, since, "AND m.channel='email' AND m.variant=?", (r["variant"],))
        ab.append({"variant": r["variant"], "sent": r["n"], "reply_rate": f["reply_rate"],
                   "positive_rate": f["positive_rate"]})
    out["subjects"] = ab
    return out


def _old_variant_stats(query, dry_run=False, channel="form"):
    from leadbot.outreach_mail.writer import NOT_A_REPLY, POSITIVE_REPLY
    if channel == "email":
        col, ok = "m.body_variant", "m.status='sent'" + (" OR m.status='dry_run'" if dry_run else "")
    else:
        col = "m.variant"
        ok = "m.status='sent' OR (m.status='failed' AND (m.blocked_reason LIKE 'no success message%' " \
             "OR m.blocked_reason LIKE 'result unknown%'))" + (" OR m.status='dry_run'" if dry_run else "")
    ch = "email" if channel == "email" else "form"
    msgs = query(f"SELECT m.firm_id, {col} AS variant, COALESCE(m.sent_at, m.created_at) AS t FROM messages m "
                 f"WHERE m.channel='{ch}' AND {col} IS NOT NULL AND {col}!='ray' AND ({ok}) ORDER BY m.firm_id, t", ())
    stats, per_firm = {}, {}
    for m in msgs:
        stats.setdefault(m["variant"], {"sent": 0, "replied": 0, "positive": 0, "stops": 0})["sent"] += 1
        per_firm.setdefault(m["firm_id"], []).append((m["t"] or "", m["variant"]))
    if not per_firm:
        return stats
    ids = ",".join(str(int(i)) for i in per_firm)
    credited = set()
    for r in query(f"SELECT firm_id, category, received_at FROM replies WHERE firm_id IN ({ids}) "
                   f"AND COALESCE(category,'other') NOT IN ({','.join('?' * len(NOT_A_REPLY))})", NOT_A_REPLY):
        before = [x for x in per_firm[r["firm_id"]] if x[0] <= (r["received_at"] or "9999")]
        if not before:
            continue
        t, variant = before[-1]
        key, cat, st = (r["firm_id"], t), r["category"] or "other", stats[variant]
        if key not in credited:
            credited.add(key); st["replied"] += 1
        if cat in POSITIVE_REPLY and (key, "pos") not in credited:
            credited.add((key, "pos")); st["positive"] += 1
        if cat in ("stop", "complaint") and (key, "stop") not in credited:
            credited.add((key, "stop")); st["stops"] += 1
    return stats


def _labelled(big):
    """Give email messages a body_variant and a few form messages the 'ray' label / grey-zone states."""
    db, rng = big.db, random.Random(9)
    for r in db.all("SELECT id FROM messages WHERE channel='email'"):
        db.execute("UPDATE messages SET body_variant=? WHERE id=?", (f"email-approved-{rng.randrange(1, 4)}", r["id"]))
    db.execute("UPDATE messages SET variant='ray' WHERE id IN (SELECT id FROM messages WHERE channel='form' LIMIT 5)")
    db.execute("UPDATE messages SET status='failed', blocked_reason='no success message seen' WHERE id IN "
               "(SELECT id FROM messages WHERE channel='form' AND status='sent' LIMIT 20)")
    db.execute("UPDATE messages SET status='dry_run' WHERE id IN (SELECT id FROM messages WHERE status='blocked' LIMIT 20)")


def test_success_is_the_same_as_the_old_per_funnel_queries(big):
    from leadbot.webapp import data as wd
    _labelled(big)
    c = wd.connect_ro(big.db.path)
    for days_ago in (0, 20):
        now = (datetime.now(timezone.utc) - timedelta(days=days_ago)).astimezone(wd.UK)
        old = _old_success(c, now)
        for label in ("7d", "30d"):                # ties on 'contacted' had no fixed order before; now by name
            old[label]["segments"].sort(key=lambda x: (-x["contacted"], x["segment"]))
        for dry in (False, True):
            assert json.dumps(wd.success(c, {}, now, dry), sort_keys=True) == json.dumps(old, sort_keys=True)


def test_variant_stats_is_the_same_as_before(big):
    from leadbot.outreach_mail.writer import variant_stats
    _labelled(big)
    q = big.db.all
    for kw in ({}, {"dry_run": True}, {"channel": "email"}, {"channel": "email", "dry_run": True}):
        assert variant_stats(q, **kw) == _old_variant_stats(q, **kw), kw
    assert variant_stats(q)                                           # non-trivial: there are form variants


def test_lead_quality_7d_from_the_30d_rows_and_autoacks_are_not_replies(big):
    from leadbot.webapp import data as wd
    db = big.db
    c = wd.connect_ro(db.path)
    now = datetime.now(timezone.utc).astimezone(wd.UK)
    q = wd.lead_quality(c, {}, now, False)
    # 7 days is a subset of 30 days, per source
    s7 = {r["name"]: r for r in q["7d"]["sources"]}
    for r in q["30d"]["sources"]:
        assert s7.get(r["name"], {"found": 0})["found"] <= r["found"]
    found7 = db.scalar("SELECT COUNT(*) FROM firms WHERE created_at>=?", (wd.utc_str(now - timedelta(days=7)),))
    assert sum(r["found"] for r in q["7d"]["sources"]) == found7
    # a firm whose only 'reply' is an auto-acknowledgement doesn't count as replied
    fid = db.insert("INSERT INTO firms(name, domain, source, status, created_at) VALUES "
                    "('Auto Ack Ltd', 'autoack-test.co.uk', 'osm', 'contacted', datetime('now'))")
    db.insert("INSERT INTO replies(firm_id, mailbox, from_addr, category, received_at) VALUES "
              "(?, 'sales@constfix.co.uk', 'noreply@autoack-test.co.uk', 'autoack', datetime('now'))", (fid,))
    osm = {r["name"]: r for r in wd.lead_quality(c, {}, now, False)["7d"]["sources"]}
    before = {r["name"]: r for r in q["7d"]["sources"]}
    name = next(n for n in osm if osm[n]["found"] == before.get(n, {"found": 0})["found"] + 1)
    assert osm[name]["replied"] == before.get(name, {"replied": 0})["replied"]


def test_heavy_tabs_are_cached_for_five_minutes(big, monkeypatch):
    from leadbot.webapp import data as wd
    wd.clear_cache()
    calls = Counter()
    for name in wd.HEAVY_TABS:
        fn = wd.SECTIONS[name]
        monkeypatch.setitem(wd.SECTIONS, name, (lambda f, n: (lambda *a: (calls.update([n]), f(*a))[1]))(fn, name))
    now = datetime.now(timezone.utc)
    clock = [1000.0]
    monkeypatch.setattr(wd.time, "monotonic", lambda: clock[0])
    c = wd.connect_ro(big.db.path)
    first = wd.dashboard(c, {}, now, False)
    second = wd.dashboard(c, {}, now, False)
    assert all(calls[n] == 1 for n in wd.HEAVY_TABS), calls             # second call served from the cache
    assert first["success"] == second["success"] and "error" not in first["success"]
    wd.dashboard(c, {}, now, True)                                         # dry run is cached separately
    assert all(calls[n] == 2 for n in wd.HEAVY_TABS)
    clock[0] += wd.CACHE_TTL + 1                                           # 5 minutes later: computed again
    wd.dashboard(c, {}, now, False)
    assert all(calls[n] == 3 for n in wd.HEAVY_TABS)
    wd.clear_cache()
    wd.dashboard(c, {}, now, False)
    assert all(calls[n] == 4 for n in wd.HEAVY_TABS)
    assert calls["today"] == 0                                             # light tabs aren't wrapped or cached
    wd.clear_cache()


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
    # B6: as live, the send gate's own lookup runs first - it fills the name keys the synthetic rows were made without
    # (the fixture's ANALYZE saw them all empty) and, having filled many, refreshes contact_history's statistics; a
    # new connection plans with them. On SQLite 3.45 (production image / CI) stale 'all keys equal' statistics made
    # the name branch below a full SCAN; 3.53 searched the index either way.
    big.db.history_for(["x.co.uk"], "Acme Estates Ltd")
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


# ------------------------------------------------------------------ warm.py bulk loading (docs/patches/warm_bulk.patch)
def _warm_patched(tmp_path):
    """leadbot.warm with docs/patches/warm_bulk.patch applied: the real module once agent 9 has applied it,
    else a patched copy loaded as leadbot._warm_bulk_patched."""
    import importlib.util
    import shutil
    import subprocess
    from pathlib import Path
    import leadbot.warm as warm
    src = Path(warm.__file__)
    if "class _Bulk" in src.read_text():
        return warm
    work = tmp_path / "patched"
    (work / "leadbot").mkdir(parents=True)
    shutil.copy(src, work / "leadbot" / "warm.py")
    patch = Path(__file__).resolve().parent.parent / "docs" / "patches" / "warm_bulk.patch"
    subprocess.run(["git", "apply", str(patch)], cwd=work, check=True, capture_output=True)
    spec = importlib.util.spec_from_file_location("leadbot._warm_bulk_patched", work / "leadbot" / "warm.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _warm_scenarios(big):
    """Warm leads covering every branch of stage_of(): our replies, Ray's own mail, 'answered' taps, manual stages,
    onboarding, follow-up offers, outcomes, approved/dnc firms and suppression rows."""
    db, rng = big.db, random.Random(21)
    fids = [r["firm_id"] for r in db.all("SELECT DISTINCT firm_id FROM replies WHERE firm_id IS NOT NULL "
                                         "AND category NOT IN ('bounce','ooo','autoack','newsletter') LIMIT 80")]
    now = datetime.now(timezone.utc)
    for i, fid in enumerate(fids):
        f = db.one("SELECT * FROM firms WHERE id=?", (fid,))
        db.execute("UPDATE replies SET received_at=?, subject=?, snippet=? WHERE firm_id=?",
                   ((now - timedelta(days=rng.randrange(1, 40), hours=rng.randrange(24))).strftime("%Y-%m-%d %H:%M:%S"),
                    "Re: Repairs", rng.choice(["Thanks, please send your insurance certificate.",
                                               "Please register on https://acme.fixflo.com to be added",
                                               "Could you complete our PQQ?", "We'll keep you on file.",
                                               "Can you quote for a leak at flat 3?"]), fid))
        kind = i % 9
        if kind == 1:
            db.execute("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES "
                       "(?, 'email', 'reply', 'x', 'sent', ?)", (fid, (now - timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S")))
        elif kind == 2:
            db.execute("INSERT INTO contact_history(domain, channel, contacted_on, source) VALUES (?,?,?,?)",
                       (f["domain"], "email_ray", (now - timedelta(days=1)).date().isoformat(), "ray_sent"))
        elif kind == 3:
            r = db.one("SELECT id FROM replies WHERE firm_id=? ORDER BY id LIMIT 1", (fid,))
            db.kv_set(f"warm_answered:{r['id']}", (now - timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S"))
        elif kind == 4:
            db.kv_set(f"warm_set:{fid}", json.dumps({"stage": rng.choice(["onboarding", "lost", "approved"])}))
        elif kind == 5:
            db.kv_set(f"warm_onb:{fid}", json.dumps({"portals": [{"name": "Fixflo", "url": None, "note": ""}],
                                                     "signals": ["pqq"]}))
        elif kind == 6:
            db.execute("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES "
                       "(?, 'email', 'warm_followup', 'x', 'dry_run', ?)",
                       (fid, (now - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")))
            db.kv_set(f"warm_offer:{fid}", (now - timedelta(days=35)).strftime("%Y-%m-%d %H:%M:%S"))
        elif kind == 7:
            db.execute("INSERT INTO outcomes(firm_id, outcome) VALUES (?, ?)", (fid, rng.choice(["interested", "not_interested",
                                                                                         "added_to_list"])))
        elif kind == 8:
            db.suppress("domain", f["domain"], rng.choice(["approved ConstFix as contractor", "asked us to stop"]),
                        rng.choice(["approved", "reply"]))
            db.suppress("name", f["name"], "exclude list", "seed")
        if i % 13 == 0:
            db.execute("UPDATE firms SET status=? WHERE id=?", (rng.choice(["approved", "dnc", "excluded"]), fid))
    return fids


def test_warm_bulk_patch_gives_identical_leads(big, tmp_path):
    import leadbot.warm as warm
    patched = _warm_patched(tmp_path)
    fids = _warm_scenarios(big)
    fixed = datetime.now(timezone.utc)
    big.now = lambda: fixed
    # reference: the per-firm path (stage_of without a preloaded source = the original queries)
    order = {"new": 0, "waiting_on_us": 1, "onboarding": 2, "waiting_on_them": 3, "approved": 4, "lost": 5}
    ref = [s for fid in warm._warm_firm_ids(big) if (s := warm.stage_of(big, fid))]
    ref.sort(key=lambda r: (order[r["stage"]], -(r.get("waiting_hours") or 0), -(r.get("waiting_days") or 0)))
    assert len(ref) >= 20 and len({r["stage"] for r in ref}) >= 5, {r["stage"] for r in ref}
    calls = Counter()
    orig_all, orig_one = big.db.all, big.db.one
    big.db.all = lambda *a, **k: (calls.update(["q"]), orig_all(*a, **k))[1]
    big.db.one = lambda *a, **k: (calls.update(["q"]), orig_one(*a, **k))[1]
    try:
        got = patched.leads(big)
        assert json.dumps(got, sort_keys=True, default=str) == json.dumps(ref, sort_keys=True, default=str)
        assert calls["q"] <= 12, calls                          # was ~8 per warm firm
        assert patched.summary(big) == warm.summary(big)
        for stages in (("new",), ("waiting_on_us", "onboarding"), ("lost",)):
            assert patched.leads(big, stages) == [r for r in ref if r["stage"] in stages]
    finally:
        big.db.all, big.db.one = orig_all, orig_one
    # single-firm callers keep working the same way (no preloaded source)
    for fid in fids[:10]:
        assert patched.stage_of(big, fid) == warm.stage_of(big, fid)
    # the dashboard's read-only context (all/one/kv_get only) works with the bulk path too
    from leadbot.webapp import data as wd
    from leadbot.webapp.cards import _ReadOnlyCtx
    ro = _ReadOnlyCtx(wd.connect_ro(big.db.path), fixed)
    assert json.dumps(patched.leads(ro), sort_keys=True, default=str) == json.dumps(ref, sort_keys=True, default=str)


# ------------------------------------------------------------------ slow-query monitor
def _fresh_db(tmp_path, name="slow.sqlite3"):
    return DB(tmp_path / name)


def test_slow_queries_are_counted_by_shape_without_values(tmp_path, monkeypatch):
    import leadbot.db as dbm
    db = _fresh_db(tmp_path)
    monkeypatch.setattr(dbm, "SLOW_MS", 0.0)                     # every query counts as slow for this test
    for i in range(30):
        db.all("SELECT * FROM kv WHERE key=?", (f"secret{i}@client.co.uk",))
        db.one(f"SELECT {i} AS n, 'literal-{i}@x.co.uk' AS e")
    out = db.flush_slow_queries()
    text = json.dumps(out)
    assert "@" not in text and "secret" not in text and "literal" not in text          # never values
    shapes = {q["sql"]: q for q in out["queries"]}
    assert shapes["SELECT * FROM kv WHERE key=?"]["n"] == 30
    assert shapes["SELECT ? AS n, ? AS e"]["n"] == 30                                   # literals stripped
    q = shapes["SELECT * FROM kv WHERE key=?"]
    assert set(q) >= {"n", "total_ms", "p95_ms", "max_ms", "callers"} and q["p95_ms"] <= q["max_ms"]
    assert all(c.startswith("tests.test_scale:test_slow_queries") or c.startswith("test_scale:")
               for c in q["callers"]), q["callers"]
    monkeypatch.setattr(dbm, "SLOW_MS", 250.0)
    assert db.scalar("SELECT COUNT(*) FROM events WHERE type='slow_queries'") == 1
    assert db.flush_slow_queries() is None                                               # nothing new


def test_slow_query_event_flushed_every_ten_minutes_and_top_ten(tmp_path, monkeypatch):
    import leadbot.db as dbm
    db = _fresh_db(tmp_path)
    clock = [1000.0]
    monkeypatch.setattr(dbm.time, "monotonic", lambda: clock[0])
    db._slow.next_flush = clock[0] + dbm.SLOW_FLUSH_S
    monkeypatch.setattr(dbm, "SLOW_MS", 0.0)
    for i in range(15):                                  # 15 different shapes
        db.all(f"SELECT * FROM firms WHERE name=? AND id>? {' AND 1' * i}", ("x", 1))
    assert db.scalar("SELECT COUNT(*) FROM events WHERE type='slow_queries'") == 0      # not yet
    clock[0] += dbm.SLOW_FLUSH_S + 1
    db.one("SELECT 1")                                   # any query after 10 minutes flushes
    ev = json.loads(db.one("SELECT data FROM events WHERE type='slow_queries'")["data"])
    assert len(ev["queries"]) == dbm.SLOW_TOP and ev["shapes"] >= 15
    assert ev["queries"] == sorted(ev["queries"], key=lambda q: -q["total_ms"])


def test_only_queries_over_the_threshold_count_and_the_kill_switch(tmp_path, monkeypatch):
    import leadbot.db as dbm
    db = _fresh_db(tmp_path)
    db.all("SELECT * FROM kv")                           # fast: not counted at 250 ms
    assert not db._slow.pending
    monkeypatch.setattr(dbm, "SLOW_MS", 0.0)
    db.kv_set("slowlog_off", "1")
    db._slow.off_until = 0                               # re-read the switch now (normally once a minute)
    db.all("SELECT * FROM kv")
    assert not db._slow.pending and db.flush_slow_queries() is None
    db.kv_set("slowlog_off", "0")
    db._slow.off_until = 0
    db.all("SELECT * FROM kv")
    assert db._slow.pending


def test_monitor_overhead_is_small(tmp_path):
    """The monitor adds two perf_counter() calls, a multiply, a compare and a flag test per query. Timed in
    isolation (robust on a shared machine) and compared with a typical bot query on a small table."""
    import timeit
    import leadbot.db as dbm
    g = {"_perf": dbm._perf, "SLOW_MS": dbm.SLOW_MS, "_SLOW_PENDING": dbm._SLOW_PENDING, "_TICK": dbm._TICK}
    added = "t = _perf()\nx = (_perf() - t) * 1000.0 >= SLOW_MS or (_SLOW_PENDING[0] and not next(_TICK) & 255)"
    # FLAKY1 17 Dec: min over 15 repeats (a shared CI runner measured 2137 ns once); the ratio to a query on the same
    # machine below is the real check, the absolute bound only catches a pathological regression (I/O, logging)
    added_ns = min(timeit.repeat(added, globals=g, number=200_000, repeat=15)) / 200_000 * 1e9
    db = _fresh_db(tmp_path)
    db.execute("CREATE TABLE IF NOT EXISTS t (id INTEGER PRIMARY KEY, v TEXT)")
    db.conn.executemany("INSERT INTO t(v) VALUES (?)", [("x" * 50,) for _ in range(2000)])
    q = lambda: db.conn.execute("SELECT * FROM t WHERE id>=? LIMIT 50", (7,)).fetchall()   # noqa: E731
    query_ns = min(timeit.repeat(q, number=500, repeat=15)) / 500 * 1e9
    assert added_ns < 5000, added_ns                                       # measured ~0.2-0.3 us (CI up to ~2 us)
    assert added_ns / query_ns < 0.02, (added_ns, query_ns)                # < 2% of a typical 50-row read
    assert db.one("SELECT v FROM t WHERE id=?", (1,))["v"] == "x" * 50    # and the wrapped methods still work
