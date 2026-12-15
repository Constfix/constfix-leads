"""Agent 8: nightly housekeeping (leadbot/ops.py)."""
import os
import sqlite3
import time
from collections import namedtuple
from datetime import datetime, timedelta, timezone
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
    assert set(out) == {"events_rollup", "sqlite", "analyze", "backup", "disk", "screenshots", "cache", "procs"}
    assert "ZeroDivisionError" in out["disk"]["error"] and "error" not in out["sqlite"]


def test_nightly_rolls_up_old_telemetry_only(octx):
    db = octx.db
    for t in ("send_gate", "send_gate", "forms_run", "verified", "opt_out"):
        db.execute("INSERT INTO events(type, source, data, ts) VALUES (?,?,?,datetime('now','-120 days'))", (t, "x", "{}"))
    db.execute("INSERT INTO events(type, source, data) VALUES ('send_gate','x','{}')")          # recent: stays
    out = ops.run_nightly(octx)
    assert out["events_rollup"]["rolled_up"] == 3, out["events_rollup"]
    left = {r["type"]: r["n"] for r in db.all("SELECT type, COUNT(*) n FROM events WHERE ts < datetime('now','-90 days') "
                                               "GROUP BY type")}
    assert left == {"verified": 1, "opt_out": 1}                    # business events are never rolled up
    daily = {r["type"]: r["n"] for r in db.all("SELECT type, SUM(n) n FROM events_daily GROUP BY type")}
    assert daily == {"send_gate": 2, "forms_run": 1}
    assert db.scalar("SELECT COUNT(*) FROM events WHERE type='send_gate' AND ts >= datetime('now','-1 day')") == 1


# ---------------------------------------------------------------- smoke
class _R:
    def __init__(self, code):
        self.status_code = code


def _fresh_lanes(ctx, minutes=2):
    from leadbot.main import jobs
    t = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()
    for j in jobs(ctx):                                  # incl. the extra forms workers' jobs (forms.workers)
        ctx.db.kv_set(f"job_last:{j.name}", t)


def test_smoke_passes_on_a_healthy_bot(octx):
    from leadbot.config import Mailbox
    octx.settings.telegram_token = "x"
    octx.settings.companies_house_key = "x"
    octx.settings.sales_mailbox = Mailbox("a@b.test", "s", 587, "i", 993, "a@b.test", "pw", "sales")
    _fresh_lanes(octx)
    lines, ok = ops.smoke(octx, http_get=lambda u: _R(200), deep=False)
    text = "\n".join(lines)
    assert ok and lines[-1] == "SMOKE: PASS", text
    assert text.startswith("PASS imports: ") and "PASS database: all " in text and "PASS dashboard:" in text
    for lane in ("main", "find", "check", "forms"):
        assert f"lane {lane}:" in text, text
    assert "pw" not in text and "a@b.test" not in text                 # names only, never values
    assert "WARN optional settings not set: SEED_1" in text


def test_smoke_fails_on_missing_column_stale_lane_settings_and_dashboard(octx, monkeypatch):
    from leadbot import main as M
    octx.settings.telegram_token = None
    _fresh_lanes(octx, minutes=300)                                        # nothing ran for 5 hours
    monkeypatch.setattr(M, "_in_window", lambda c: True)                   # the forms lane could run now
    monkeypatch.setattr(M, "_in_forms_window", lambda c: True)
    octx.db.execute("DROP INDEX IF EXISTS messages_firm")                  # a migration that didn't run
    lines, ok = ops.smoke(octx, http_get=lambda u: _R(502), deep=False)
    text = "\n".join(lines)
    assert not ok and lines[-1] == "SMOKE: FAIL"
    assert "FAIL database: missing index messages_firm" in text, text
    assert "FAIL lane check:" in text and "FAIL lane forms:" in text, text
    assert "FAIL settings: missing TELEGRAM_TOKEN" in text
    assert "FAIL dashboard: http://webapp:8080/healthz -> HTTP 502" in text


def test_smoke_quiet_lanes_outside_hours_are_only_a_warning(octx, monkeypatch):
    from leadbot import main as M
    _fresh_lanes(octx, minutes=600)
    monkeypatch.setattr(M, "_in_window", lambda c: False)
    monkeypatch.setattr(M, "_in_forms_window", lambda c: False)
    lines, _ok = ops.smoke(octx, http_get=lambda u: _R(200), deep=False)
    assert any(x.startswith("WARN lane forms:") and "can run right now" in x for x in lines), lines


def test_smoke_cli_exit_code(octx, monkeypatch, capsys):
    monkeypatch.setattr(ops, "smoke", lambda *a, **k: (["PASS x", "SMOKE: PASS"], True))
    assert ops.main(["ops", "smoke"]) == 0 and "SMOKE: PASS" in capsys.readouterr().out
    monkeypatch.setattr(ops, "smoke", lambda *a, **k: (["FAIL x", "SMOKE: FAIL"], False))
    assert ops.main(["ops", "smoke"]) == 1


# ---------------------------------------------------------------- smoke: audit + go-live checks + live watch
def _healthy(octx):
    from leadbot.config import Mailbox
    octx.settings.telegram_token = "x"
    octx.settings.companies_house_key = "x"
    octx.settings.sales_mailbox = Mailbox("a@b.test", "s", 587, "i", 993, "a@b.test", "pw", "sales")
    _fresh_lanes(octx)


def test_smoke_deep_folds_in_audit_golive_and_livewatch(octx, monkeypatch):
    from leadbot import golive_check, livewatch
    _healthy(octx)
    octx.settings.dry_run = True
    rows = [("1 live mode", "FAIL", "dry_run=True"), ("3 spam check today", "FAIL", "no result yet")] + \
           [(f"{k} x", "PASS", "") for k in (2, 4, 5, 6, 7, 8, 9, 10)]
    monkeypatch.setattr(golive_check, "run", lambda ctx=None: rows)
    monkeypatch.setattr(livewatch, "watch", lambda ctx, minutes=60: {"ok": True, "sends": [1, 2], "rates": {"forms_per_hour": 2.0}})
    lines, ok = ops.smoke(octx, http_get=lambda u: _R(200))
    text = "\n".join(lines)
    assert ok, text                                                   # dry run + no spam test yet: not a failure
    assert any(x.startswith(("PASS audit", "WARN audit")) for x in lines), text      # e.g. Ray sync never ran: WARN
    assert not any(x.startswith("FAIL audit") for x in lines), text
    assert "INFO go-live 1 live mode: dry run" in text and "WARN go-live 3 spam check today" in text, text
    assert "PASS live watch (60 min): 2 sends" in text, text


def test_smoke_deep_fails_on_safety_breaches(octx, monkeypatch):
    from leadbot import golive_check, livewatch
    _healthy(octx)
    rows = [("6 no info@ / 020 8144 8113", "FAIL", "bad: [12]")] + [(f"{k} x", "PASS", "") for k in (1, 2, 3, 4, 5, 7, 8, 9, 10)]
    monkeypatch.setattr(golive_check, "run", lambda ctx=None: rows)
    monkeypatch.setattr(livewatch, "watch", lambda ctx, minutes=60: {"ok": False, "sends": [], "blocked_sends": [1],
                                                                    "duplicates": [], "identity": [], "rates": {}})
    # a verified firm on the suppression list: audit check 1 must be 0
    octx.db.suppress("domain", "client-co.test", "client", "seed")
    octx.db.execute("INSERT INTO firms(name, domain, website, source, status, channel, is_corporate) "
                    "VALUES ('Client Co Ltd','client-co.test','https://client-co.test/','test','verified','form',1)")
    lines, ok = ops.smoke(octx, http_get=lambda u: _R(200))
    text = "\n".join(lines)
    assert not ok and lines[-1] == "SMOKE: FAIL", text
    assert "FAIL go-live 6 no info@ / 020 8144 8113" in text, text
    assert "FAIL live watch (60 min): blocked firm sends 1" in text, text
    assert any(x.startswith("FAIL audit 1.") for x in lines), text


def test_smoke_deep_checker_crash_is_only_a_warning(octx, monkeypatch):
    from leadbot import golive_check
    _healthy(octx)
    def boom(ctx=None):
        raise RuntimeError("nope")
    monkeypatch.setattr(golive_check, "run", boom)
    lines, _ok = ops.smoke(octx, http_get=lambda u: _R(200))
    assert any(x.startswith("WARN go-live checks couldn't run: RuntimeError") for x in lines), lines


def test_smoke_cli_quick_skips_deep(octx, monkeypatch, capsys):
    seen = {}
    monkeypatch.setattr(ops, "smoke", lambda *a, **k: (seen.update(k), (["SMOKE: PASS"], True))[1])
    ops.main(["ops", "smoke", "--quick"])
    assert seen == {"deep": False}
    ops.main(["ops", "smoke"])
    assert seen == {"deep": True}
