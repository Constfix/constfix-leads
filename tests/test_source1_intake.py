"""SOURCE1 16 Dec (Ray 11:41 UK 'find more good leads faster'): a source that is switched on (or has rows waiting)
must not sit idle for hours. Live (diag 20261216-src1-b, 12:02 UTC): SafeAgent went on with release-1521 at 11:29 UTC,
but its job had last run (switched off) at 09:39, so nothing would run before 15:39 - and its 88-point sweep at 30
searches a run every 6 h takes about a day. ICO: 5,149 register rows waiting, ~740 looked at per 6-hourly run."""
from datetime import timedelta

from leadbot.finder import ico, safeagent as sa


def _job(name):
    import leadbot.main as m
    return next(j for j in m.jobs() if j.name == name)


def _ran(ctx, name, ago):
    ctx.db.kv_set(f"job_last:{name}", (ctx.now() - ago).isoformat())


def test_safeagent_switched_on_runs_within_30_minutes_not_6_hours(ctx):
    sa.ensure_tables(ctx)
    j = _job("safeagent")
    _ran(ctx, "safeagent", timedelta(hours=2, minutes=23))          # its last run was while it was still off
    assert sa.enabled(ctx) and sa.pending(ctx) is True               # on, never swept
    assert j.due(ctx) is True                                        # old code: not before 6 h
    _ran(ctx, "safeagent", timedelta(minutes=10))
    assert j.due(ctx) is False                                       # still at most every 30 min


def test_safeagent_quiet_once_swept_and_looked_up(ctx):
    sa.ensure_tables(ctx)
    today = ctx.now().date()
    sweep = sa.start_sweep(ctx, today)
    assert sa.pending(ctx) is True                                   # points left
    ctx.db.execute("UPDATE safeagent_points SET done=1 WHERE sweep=?", (sweep,))
    assert sa.pending(ctx) is False
    ctx.db.execute("INSERT INTO safeagent_members(sid, name, postcode, area, state) VALUES ('1','Acme Lets',"
                   "'SE1 1AA','SE','new')")
    assert sa.pending(ctx) is True                                   # a member waits for its website lookup
    _ran(ctx, "safeagent", timedelta(hours=1))
    assert _job("safeagent").due(ctx) is True
    ctx.tunables.set(["finder", "safeagent"], False, "test")
    assert sa.pending(ctx) is False and _job("safeagent").due(ctx) is False   # off: back to the 6-hour no-op


def test_ico_runs_every_2_hours_while_rows_wait(ctx):
    ico.ensure_table(ctx)
    j = _job("ico")
    _ran(ctx, "ico", timedelta(hours=2, minutes=5))
    assert ico.pending(ctx) is False and j.due(ctx) is False         # nothing waiting: every 6 h as before
    day = ctx.now().date().isoformat()
    ctx.db.execute("INSERT INTO ico_orgs(ref, name, last_seen, state) VALUES ('ZA1','Acme Lettings Ltd',?,'new')",
                   (day,))
    assert ico.pending(ctx) is True and j.due(ctx) is True
    _ran(ctx, "ico", timedelta(minutes=50))
    assert j.due(ctx) is False


def test_member_directories_get_1800_pages_a_day_tunables_v15(ctx):
    """600 pages a day were used up by ~01:00 UTC; the TPO second pass (~5,500 profiles left) gave 69 firms from them
    on 16 Dec. Per run (30 pages) and per host (3 s) nothing changes."""
    from leadbot.finder.store import Store
    st = Store(ctx)
    assert st.daily["directory_pages"] == 1800 and st.caps["directory_pages"] == 30
    day = ctx.now().date()
    ctx.db.kv_set(f"finder_used:directory_pages:{day}", "600")
    assert st.can("directory_pages") is True                        # old: the day's allowance was over at 600
    ctx.db.kv_set(f"finder_used:directory_pages:{day}", "1800")
    assert st.can("directory_pages") is False
