"""APP1 (16 Dec): the suite's speed-ups must not change what the tests see.

- the ctx fixture starts from a template database built once: it must equal a freshly built one (same tables,
  indexes, seed rows, tunables, kv);
- config/limits.yaml and tunable.yaml are parsed once per process: Limits views stay read-only and shared, Tunables get
  their own copy (a change in one never shows in another);
- the forms lane's live waits are unchanged (tests only shorten them where their local sites answer at once)."""
import sqlite3

import pytest

from leadbot.limits import Limits, Tunables


def _dump(path):
    c = sqlite3.connect(path)
    try:
        schema = sorted((r[0], r[1], r[2] or "") for r in c.execute("SELECT type, name, sql FROM sqlite_master"))
        # incl. SQLite's own entries (autoindexes, any sqlite_stat* planner statistics): a copy plans queries alike
        counts = {r[0]: c.execute(f'SELECT COUNT(*) FROM "{r[0]}"').fetchone()[0]
                  for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
        kv = dict(c.execute("SELECT key, value FROM kv"))
        sup = sorted(tuple(r) for r in c.execute("SELECT kind, value, reason, source FROM suppression"))
        tun = c.execute("SELECT value, reason FROM tunables WHERE key='all'").fetchone()
    finally:
        c.close()
    return schema, counts, kv, sup, tun


def test_ctx_from_the_template_equals_a_fresh_build(ctx, tmp_path, monkeypatch):
    from leadbot.context import build_context
    from leadbot.importer import import_seed
    monkeypatch.setenv("LEADBOT_DATA_DIR", str(tmp_path / "fresh"))
    fresh = build_context()
    import_seed(fresh.db, fresh.settings.seed_dir)
    a, b = _dump(ctx.settings.db_path), _dump(fresh.settings.db_path)
    assert a[0] == b[0]                                   # same tables and indexes
    assert a[1] == b[1] and a[1]["suppression"] > 300 and a[1]["contact_history"] > 1000
    assert a[2] == b[2] and a[2].get("seed_imported") == "1"
    assert a[3] == b[3] and a[4] == b[4]
    assert str(ctx.settings.db_path).startswith(str(ctx.settings.data_dir))     # each test still has its own file
    ctx.db.execute("INSERT INTO kv(key, value) VALUES ('app1_probe', '1')")
    assert fresh.db.kv_get("app1_probe") is None


def test_ctx_template_is_skipped_when_a_test_points_elsewhere(tmp_path, monkeypatch):
    import conftest
    monkeypatch.setenv("LEADBOT_TUNABLE", str(tmp_path / "x.yaml"))
    assert conftest._ctx_template(tmp_path) is None


def test_parsed_config_is_shared_read_only_and_tunables_get_their_own_copy(ctx):
    path = ctx.settings.limits_path
    a, b = Limits(path), Limits(path)
    assert a._base is b._base                             # parsed once
    with pytest.raises(TypeError):
        a._base["forms"]["start_per_day"] = 1             # and read-only
    ctx.db.execute("DELETE FROM tunables")
    t1 = Tunables(ctx.db, ctx.settings.tunable_path)      # from the file (parsed once, handed out as a copy)
    before = t1.get("forms", "per_day")
    t1._data["forms"]["per_day"] = 999                    # one context's own change...
    ctx.db.execute("DELETE FROM tunables")
    t2 = Tunables(ctx.db, ctx.settings.tunable_path)
    assert t2.get("forms", "per_day") == before != 999    # ...never reaches the next one

def test_live_form_waits_are_unchanged():
    import leadbot.forms.submit as S
    src = open(S.__file__).read()                         # the module's own values (tests may patch the attributes)
    assert "QUIET_GIVE_UP_S = 8.0" in src and "RESUBMIT_WAIT_S = 8.0" in src and "PENDING_WAIT_S = 20.0" in src
    assert "SUBMIT_BUDGET_S = 70" in src and "page.wait_for_timeout(700)" in src
