"""B6 (16 Dec): the send gate's contact-history lookup (DB.history_for) on SQLite 3.45 - the production image's
(Ubuntu noble) and CI's. Statistics taken while contact_history's name keys were still empty say 'every row has the
same name_key'; 3.45 then SCANS the table for the name branch (CI failure in test_scale), 3.53 searched the index.
Now: a backfill that fills many keys refreshes the table's statistics (only where statistics exist), and the nightly
PRAGMA optimize / weekly ANALYZE fill pending keys first. Same rows either way."""
from leadbot import ops


def _per_key(db) -> tuple[int, int]:
    r = db.one("SELECT stat FROM sqlite_stat1 WHERE tbl='contact_history' AND idx='ch_name_key'")
    n, per = (int(x) for x in r["stat"].split()[:2])
    return n, per


def _rows(ctx, n=300):
    ctx.db.conn.executemany("INSERT INTO contact_history(domain, firm_name, channel, contacted_on, source) "
                            "VALUES (?,?,?,?,?)",
                            [(f"b6firm{i}.co.uk", f"B6 Firm Number {i} Estates", "form", "2026-12-09",
                              "forms_used:probably_sent") for i in range(n)])
    ctx.db.backfill_name_keys()


def _empty_keys(ctx):                       # what a name-rules change does: every key rebuilt from empty
    ctx.db.execute("UPDATE contact_history SET name_key=NULL, name_key2=NULL WHERE firm_name IS NOT NULL")


def test_a_big_backfill_refreshes_statistics_taken_while_the_keys_were_empty(ctx):
    _rows(ctx)
    _empty_keys(ctx)
    ctx.db.execute("ANALYZE")                                    # taken while every key is empty
    n, per = _per_key(ctx.db)
    assert per == n                                              # 'every row has the same name_key'
    before = [r["id"] for r in ctx.db.history_for(["b6firm7.co.uk"], "B6 Firm Number 12 Estates")]
    n, per = _per_key(ctx.db)
    assert per <= 3, (n, per)                                    # refreshed: a key matches a row or two
    assert ctx.db.scalar("SELECT COUNT(*) FROM contact_history WHERE name_key IS NULL AND firm_name IS NOT NULL") == 0
    again = [r["id"] for r in ctx.db.history_for(["b6firm7.co.uk"], "B6 Firm Number 12 Estates")]
    assert again == before and len(before) >= 2                  # same rows: domain match + name match


def test_no_statistics_are_created_where_there_were_none(ctx):
    _rows(ctx)
    assert ctx.db.one("SELECT 1 FROM sqlite_master WHERE name='sqlite_stat1'") is None    # a new database: none
    _empty_keys(ctx)
    ctx.db.history_for([], "B6 Firm Number 3 Estates")
    assert ctx.db.one("SELECT 1 FROM sqlite_master WHERE name='sqlite_stat1'") is None


def test_a_small_backfill_leaves_statistics_alone(ctx, monkeypatch):
    _rows(ctx)
    ctx.db.execute("ANALYZE")
    calls = []
    monkeypatch.setattr(type(ctx.db), "_refresh_history_stats", lambda self: calls.append(1))
    ctx.db.conn.execute("INSERT INTO contact_history(domain, firm_name, channel, contacted_on, source) VALUES "
                        "('b6new.co.uk', 'B6 New Lettings', 'email', '2026-12-16', 'ray_sent')")
    assert ctx.db.backfill_name_keys() == 1 and calls == []       # one new row: no ANALYZE on the hot path


def test_weekly_analyze_fills_pending_keys_first(ctx):
    _rows(ctx)
    _empty_keys(ctx)
    ops.analyze_weekly(ctx, force=True)
    n, per = _per_key(ctx.db)
    assert per <= 3, (n, per)                                    # before: per == n (keys still empty)
    assert ctx.db.scalar("SELECT COUNT(*) FROM contact_history WHERE name_key IS NULL AND firm_name IS NOT NULL") == 0


def test_nightly_optimize_fills_pending_keys_first(ctx):
    _rows(ctx)
    _empty_keys(ctx)
    ops.sqlite_maintenance(ctx)
    assert ctx.db.scalar("SELECT COUNT(*) FROM contact_history WHERE name_key IS NULL AND firm_name IS NOT NULL") == 0


def test_stale_statistics_on_a_live_database_are_retaken_at_start_up(ctx):
    """Live 16 Dec (diag b6-sqlv-2): SQLite 3.45.1, ch_name_key '1395 1395' (taken while the keys were empty), the
    keys long filled (2,488 rows, 1,383 distinct). No backfill fills 200 keys any more, so start-up re-takes them."""
    from leadbot.db import DB
    _rows(ctx)
    _empty_keys(ctx)
    ctx.db.execute("ANALYZE")                                    # stale: taken with the keys empty
    ctx.db.conn.executemany("UPDATE contact_history SET name_key=?, name_key2=NULL WHERE id=?",
                            [(f"k{r['id']}", r["id"]) for r in ctx.db.all("SELECT id FROM contact_history")])
    n, per = _per_key(ctx.db)
    assert per == n                                              # still the stale statistics (keys filled since)
    DB(ctx.db.path)                                              # the bot starting
    n, per = _per_key(ctx.db)
    assert per <= 3, (n, per)
