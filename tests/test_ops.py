"""Agent 8: nightly housekeeping (leadbot/ops.py)."""
import os
import sqlite3
import time
from collections import namedtuple
from datetime import datetime
from pathlib import Path

import pytest

from leadbot import ops
from leadbot.context import UK


@pytest.fixture
def octx(ctx):
    ctx.now = lambda: datetime(2026, 12, 15, 3, 15, tzinfo=UK)
    return ctx


def _backup(ctx, name="leadbot-20261215.sqlite3", age_h=1.0):
    dest = Path(ctx.settings.data_dir) / "backups"
    dest.mkdir(exist_ok=True)
    target = dest / name
    src = sqlite3.connect(str(ctx.settings.db_path))
    out = sqlite3.connect(str(target))
    with out:
        src.backup(out)
    src.close()
    out.close()
    t = time.time() - age_h * 3600
    os.utime(target, (t, t))
    return target


def test_sqlite_maintenance_and_weekly_analyze(octx):
    octx.db.insert("INSERT INTO firms(name, domain, website, source, status) VALUES ('A','a.test','http://a.test/','t','found')")
    r = ops.sqlite_maintenance(octx)
    assert "error" not in r and r["wal_mb_after"] <= r["wal_mb_before"] + 0.1
    a = ops.analyze_weekly(octx)
    assert a["skipped"] is False and octx.db.kv_get("ops_analyze_on") == "2026-12-15"
    assert ops.analyze_weekly(octx)["skipped"] is True                     # not again within 7 days
    octx.now = lambda: datetime(2026, 12, 22, 3, 15, tzinfo=UK)
    assert ops.analyze_weekly(octx)["skipped"] is False
    assert octx.db.scalar("SELECT COUNT(*) FROM events WHERE type='ops_sqlite'") == 1


def test_backup_check_ok_stale_corrupt_missing(octx):
    r = ops.backup_check(octx)
    assert not r["ok"] and r["problem"] == "no backup found" and "Backup check" in octx.notifier.sent[-1][0]
    n = len(octx.notifier.sent)
    ops.backup_check(octx)
    assert len(octx.notifier.sent) == n                                     # one alert per problem per day
    p = _backup(octx)
    r = ops.backup_check(octx)
    assert r["ok"] and r["quick_check"] == "ok" and r["count"] == 1
    t = time.time() - 50 * 3600
    os.utime(p, (t, t))                                                     # the newest backup is 2 days old
    r = ops.backup_check(octx)
    assert not r["ok"] and "hours old" in r["problem"]
    p.write_bytes(b"not a database at all" * 100)                           # corrupt
    os.utime(p, None)
    r = ops.backup_check(octx)
    assert not r["ok"] and ("can't be opened" in r["problem"] or "integrity" in r["problem"])


def test_disk_check_alerts_at_80_pct(octx, monkeypatch):
    U = namedtuple("U", "total used free")
    monkeypatch.setattr(ops.shutil, "disk_usage", lambda p: U(100 * 2**30, 50 * 2**30, 50 * 2**30))
    n = len(octx.notifier.sent)
    r = ops.disk_check(octx)
    assert r["used_pct"] == 50.0 and len(octx.notifier.sent) == n
    monkeypatch.setattr(ops.shutil, "disk_usage", lambda p: U(100 * 2**30, 85 * 2**30, 15 * 2**30))
    r = ops.disk_check(octx)
    assert r["used_pct"] == 85.0 and "85.0% full" in octx.notifier.sent[-1][0] and "Nothing has been deleted" in \
        octx.notifier.sent[-1][0]


def test_screenshots_old_png_becomes_jpeg_and_db_follows(octx):
    PIL = pytest.importorskip("PIL.Image")
    d = Path(octx.settings.screenshots_dir) / "forms" / "2026-10-01"
    d.mkdir(parents=True)
    old, new = d / "old.png", d / "new.png"
    for p in (old, new):
        PIL.new("RGB", (400, 300), (200, 30, 30)).save(p)
    t = time.time() - 40 * 86400
    os.utime(old, (t, t))
    fid = octx.db.insert("INSERT INTO firms(name, domain, website, source, status) VALUES ('A','a.test','http://a.test/','t','contacted')")
    mid = octx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, screenshot_path) VALUES "
                         "(?,?,?,?,?,?)", (fid, "form", "first", "x", "sent", str(old)))
    r = ops.screenshots_report(octx)
    assert r["converted"] == 1 and r["files"] == 2
    jpg = old.with_suffix(".jpg")
    assert jpg.exists() and not old.exists() and new.exists()               # recent PNG untouched
    assert octx.db.scalar("SELECT screenshot_path FROM messages WHERE id=?", (mid,)) == str(jpg)
    assert abs(jpg.stat().st_mtime - t) < 2                                 # keeps the original date


def test_screenshots_without_pillow_only_reports(octx, monkeypatch):
    import builtins
    real = builtins.__import__

    def no_pil(name, *a, **kw):
        if name == "PIL" or name.startswith("PIL."):
            raise ImportError("no Pillow")
        return real(name, *a, **kw)

    monkeypatch.setattr(builtins, "__import__", no_pil)
    d = Path(octx.settings.screenshots_dir)
    d.mkdir(parents=True, exist_ok=True)
    (d / "x.png").write_bytes(b"\x89PNG fake")
    r = ops.screenshots_report(octx)
    assert r["pillow"] is False and r["converted"] == 0 and (d / "x.png").exists()


def test_cache_cap_removes_only_expired_pages(octx):
    root = Path(octx.fetcher.cache_dir)
    root.mkdir(parents=True, exist_ok=True)
    fresh, stale = root / "a.json", root / "b.json"
    (root / "osm").mkdir(exist_ok=True)
    keep = root / "osm" / "tile.json"
    for p in (fresh, stale, keep):
        p.write_text("{}")
    t = time.time() - (octx.fetcher.cache_seconds + 3600)
    os.utime(stale, (t, t))
    os.utime(keep, (t, t))
    r = ops.cache_cap(octx)
    assert r["expired_removed"] == 1 and fresh.exists() and not stale.exists() and keep.exists()
    n = len(octx.notifier.sent)
    r = ops.cache_cap(octx, cap_mb=0)                                       # over the cap with fresh pages: alert only
    assert fresh.exists() and len(octx.notifier.sent) == n + 1


def test_process_check_counts_and_alerts(octx, monkeypatch):
    procs = [{"pid": i, "state": "Z", "cmd": "", "comm": "chrome"} for i in range(12)] + \
            [{"pid": 100, "state": "S", "cmd": "python -m leadbot.main run", "comm": "python"}]
    monkeypatch.setattr(ops, "_procs", lambda: procs)
    monkeypatch.setattr(ops, "_memory", lambda: {"used_mb": 2900.0, "limit_mb": 3072.0, "pct": 94.4})
    r = ops.process_check(octx)
    assert r["zombies"] == 12 and r["chromium"] == 12 and len(r["problems"]) == 2
    assert "zombie" in octx.notifier.sent[-1][0] and "memory 94.4%" in octx.notifier.sent[-1][0]
    monkeypatch.undo()
    r = ops.process_check(octx)                                             # the real /proc works too
    assert r["processes"] > 0 and isinstance(r["memory"], dict)


def test_run_nightly_survives_a_broken_check(octx, monkeypatch):
    monkeypatch.setattr(ops, "disk_check", lambda c: 1 / 0)
    out = ops.run_nightly(octx)
    assert set(out) == {"sqlite", "analyze", "backup", "disk", "screenshots", "cache", "procs"}
    assert "ZeroDivisionError" in out["disk"]["error"] and "error" not in out["sqlite"]
