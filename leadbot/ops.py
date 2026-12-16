"""Nightly housekeeping (agent 8). Each check returns a dict and logs an 'ops_<name>' event; a Telegram alert goes
out only when something is wrong (once a day per problem). Nothing here deletes data: the only files removed are
fetcher cache entries that have already expired, and a screenshot PNG once its JPEG copy is written, checked and
the database points at it.

Main entry: run_nightly(ctx) (events rollup + all checks; ANALYZE once a week).
After a deploy: `python -m leadbot.ops smoke` prints PASS / WARN / FAIL lines (exit code 1 on any FAIL):
every module imports, the database has every table / column / index the code expects, each lane ran recently,
the settings are there (names only, never values), and the dashboard answers /healthz.
`python -m leadbot.ops nightly` runs run_nightly now and prints the result."""
from __future__ import annotations

import os
import re
import shutil
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

DISK_ALERT_PCT = 80
MEM_ALERT_PCT = 90
BACKUP_MAX_AGE_H = 36
CACHE_CAP_MB = 1024
SHOT_COMPRESS_DAYS = 30
ZOMBIE_ALERT = 10
CHROME_ALERT = 120                # Chromium processes at 03:15: a leak if this many are left (SPEED1: up to 8 forms
                                  # browsers + the checker's may be working then, ~9 processes each)


def _mb(n: int | float) -> float:
    return round(n / 1_048_576, 1)


def _size(path: Path) -> tuple[int, int]:
    """(bytes, files) under path."""
    total = files = 0
    if not path.exists():
        return 0, 0
    for root, _dirs, names in os.walk(path):
        for n in names:
            try:
                total += (Path(root) / n).stat().st_size
                files += 1
            except OSError:
                pass
    return total, files


def _log(ctx, name: str, out: dict) -> dict:
    try:
        ctx.db.log_event(f"ops_{name}", source="ops", data=out)
    except Exception:
        pass
    return out


def _alert(ctx, key: str, text: str) -> None:
    """One alert per problem per day."""
    day = ctx.now().date().isoformat()
    k = f"ops_alert:{key}"
    if ctx.db.kv_get(k) == day:
        return
    ctx.db.kv_set(k, day)
    ctx.notifier.alert(text, kind="problem")


# ------------------------------------------------------------------ database
def _fill_name_keys(ctx) -> None:
    """B6 (16 Dec): fill contact_history's pending name keys BEFORE the planner statistics are taken (PRAGMA optimize /
    ANALYZE). Statistics taken while the keys are empty say 'every row has the same name_key', and SQLite 3.45 (the
    production image's) then scans the whole table for the send gate's name lookup (DB.history_for) until the next
    statistics; SQLite 3.53 searched the index anyway. Same rows either way."""
    try:
        fill = getattr(ctx.db, "backfill_name_keys", None)
        if fill:
            fill()
    except Exception:                      # noqa: BLE001 - maintenance never fails on this
        pass


def sqlite_maintenance(ctx) -> dict:
    """PRAGMA optimize + WAL checkpoint (TRUNCATE): keeps the -wal file small without blocking writers for long."""
    db_path = Path(ctx.settings.db_path)
    wal = Path(str(db_path) + "-wal")
    before = wal.stat().st_size if wal.exists() else 0
    out: dict = {"db_mb": _mb(db_path.stat().st_size) if db_path.exists() else 0, "wal_mb_before": _mb(before)}
    _fill_name_keys(ctx)                   # B6: statistics are never taken with contact_history's keys still empty
    try:
        ctx.db.execute("PRAGMA optimize")
        busy, log_frames, done = ctx.db.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        out.update(checkpoint_busy=bool(busy), wal_frames=log_frames, checkpointed=done)
    except sqlite3.Error as e:
        out["error"] = f"{type(e).__name__}: {str(e)[:120]}"
    out["wal_mb_after"] = _mb(wal.stat().st_size) if wal.exists() else 0
    return _log(ctx, "sqlite", out)


def analyze_weekly(ctx, force: bool = False) -> dict:
    """ANALYZE at most once every 7 days (fresh query-planner statistics)."""
    last = ctx.db.kv_get("ops_analyze_on")
    today = ctx.now().date()
    if not force and last and today - datetime.fromisoformat(last).date() < timedelta(days=7):
        return {"skipped": True, "last": last}
    t = time.monotonic()
    out: dict = {"skipped": False}
    _fill_name_keys(ctx)                   # B6: see _fill_name_keys
    try:
        ctx.db.execute("ANALYZE")
        ctx.db.kv_set("ops_analyze_on", today.isoformat())
    except sqlite3.Error as e:
        out["error"] = f"{type(e).__name__}: {str(e)[:120]}"
    out["secs"] = round(time.monotonic() - t, 2)
    return _log(ctx, "analyze", out)


def backup_check(ctx) -> dict:
    """The newest backup in <data>/backups: present, recent, and passes SQLite's quick_check (opened read-only)."""
    dest = Path(ctx.settings.data_dir) / "backups"
    files = sorted(dest.glob("leadbot-*.sqlite3"), key=lambda p: p.stat().st_mtime) if dest.exists() else []
    total = sum(p.stat().st_size for p in files)
    out: dict = {"count": len(files), "total_mb": _mb(total), "ok": False}
    if not files:
        out["problem"] = "no backup found"
    else:
        latest = files[-1]
        age_h = (time.time() - latest.stat().st_mtime) / 3600
        out.update(latest=latest.name, latest_mb=_mb(latest.stat().st_size), age_hours=round(age_h, 1))
        try:
            con = sqlite3.connect(f"file:{latest}?mode=ro", uri=True)
            try:
                res = con.execute("PRAGMA quick_check").fetchone()[0]
                firms = con.execute("SELECT COUNT(*) FROM firms").fetchone()[0]
            finally:
                con.close()
            out.update(quick_check=res, firms=firms)
            if res != "ok":
                out["problem"] = f"backup failed its integrity check ({res[:80]})"
            elif age_h > BACKUP_MAX_AGE_H:
                out["problem"] = f"newest backup is {round(age_h)} hours old"
            else:
                out["ok"] = True
        except sqlite3.Error as e:
            out["problem"] = f"backup can't be opened ({type(e).__name__})"
    if not out["ok"]:
        _alert(ctx, "backup", f"⚠️ Backup check: {out['problem']}. The bot keeps running; I'll check again tonight.")
    return _log(ctx, "backup", out)


# ------------------------------------------------------------------ disk and files
def disk_check(ctx) -> dict:
    data = Path(ctx.settings.data_dir)
    u = shutil.disk_usage(data)
    pct = round(100 * u.used / u.total, 1) if u.total else 0.0
    parts = {}
    for name in ("backups", "screenshots", "cache", "osm", "ch_bulk"):
        b, n = _size(data / name)
        parts[name] = {"mb": _mb(b), "files": n}
    db_b = sum((data / f).stat().st_size for f in ("leadbot.sqlite3", "leadbot.sqlite3-wal")
               if (data / f).exists())
    out = {"used_pct": pct, "free_gb": round(u.free / 1_073_741_824, 1), "db_mb": _mb(db_b), "folders": parts}
    if pct >= DISK_ALERT_PCT:
        big = max(parts.items(), key=lambda kv: kv[1]["mb"])
        _alert(ctx, "disk", f"⚠️ Server disk is {pct}% full ({out['free_gb']} GB free). Biggest bot folder: "
                            f"{big[0]} ({big[1]['mb']} MB). Nothing has been deleted.")
    return _log(ctx, "disk", out)


def screenshots_report(ctx, compress: bool = True) -> dict:
    """Screenshot folder size. PNGs older than 30 days are re-saved as JPEG (quality 70) when Pillow is available,
    and the messages table is pointed at the JPEG; the PNG goes only after the JPEG is written and re-opened."""
    root = Path(ctx.settings.screenshots_dir)
    before, files = _size(root)
    out: dict = {"mb": _mb(before), "files": files, "converted": 0, "saved_mb": 0.0, "pillow": False}
    try:
        from PIL import Image
        out["pillow"] = True
    except ImportError:
        Image = None
    if compress and Image is not None and root.exists():
        cutoff = time.time() - SHOT_COMPRESS_DAYS * 86400
        saved = 0
        for png in root.rglob("*.png"):
            try:
                st = png.stat()
                if st.st_mtime > cutoff:
                    continue
                jpg = png.with_suffix(".jpg")
                with Image.open(png) as im:
                    im.convert("RGB").save(jpg, "JPEG", quality=70, optimize=False)
                with Image.open(jpg) as chk:
                    chk.verify()
                os.utime(jpg, (st.st_atime, st.st_mtime))          # keep the original date
                ctx.db.execute("UPDATE messages SET screenshot_path=? WHERE screenshot_path=?", (str(jpg), str(png)))
                saved += st.st_size - jpg.stat().st_size
                png.unlink()
                out["converted"] += 1
            except Exception as e:     # one bad file never stops the rest; the PNG stays
                out.setdefault("errors", []).append(f"{png.name}: {type(e).__name__}")
        out["saved_mb"] = _mb(saved)
        out["mb_after"] = _mb(_size(root)[0])
    return _log(ctx, "screenshots", out)


def cache_cap(ctx, cap_mb: int = CACHE_CAP_MB) -> dict:
    """The fetcher's page cache: remove only entries that have already expired (older than its cache_days); report
    the size and alert if it's still over the cap with fresh entries only."""
    root = Path(getattr(ctx.fetcher, "cache_dir", None) or ctx.settings.cache_dir)
    max_age = float(getattr(ctx.fetcher, "cache_seconds", 14 * 86400))
    now = time.time()
    removed = freed = 0
    if root.exists():
        for f in root.glob("*.json"):            # cached pages only (sub-folders such as osm/ are not touched)
            try:
                st = f.stat()
                if now - st.st_mtime > max_age:
                    f.unlink()
                    removed += 1
                    freed += st.st_size
            except OSError:
                pass
    size, files = _size(root)
    out = {"mb": _mb(size), "files": files, "expired_removed": removed, "freed_mb": _mb(freed), "cap_mb": cap_mb}
    if size > cap_mb * 1_048_576:
        _alert(ctx, "cache", f"⚠️ The page cache is {_mb(size)} MB with only fresh pages (cap {cap_mb} MB). "
                             "It will shrink as pages expire.")
    return _log(ctx, "cache", out)


# ------------------------------------------------------------------ processes and memory
def _procs() -> list[dict]:
    out = []
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        try:
            stat = (d / "stat").read_text()
            state = stat[stat.rindex(")") + 2]
            cmd = (d / "cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "ignore")
            out.append({"pid": int(d.name), "state": state, "cmd": cmd, "comm": stat[stat.index("(") + 1:stat.rindex(")")]})
        except (OSError, ValueError):
            continue
    return out


def _memory() -> dict:
    """cgroup v2 / v1 memory use of this container, else the host's /proc/meminfo."""
    for cur, mx in (("/sys/fs/cgroup/memory.current", "/sys/fs/cgroup/memory.max"),
                    ("/sys/fs/cgroup/memory/memory.usage_in_bytes", "/sys/fs/cgroup/memory/memory.limit_in_bytes")):
        try:
            used = int(Path(cur).read_text().strip())
            raw = Path(mx).read_text().strip()
            limit = None if raw == "max" or int(raw) > 1 << 60 else int(raw)
            if limit:
                return {"used_mb": _mb(used), "limit_mb": _mb(limit), "pct": round(100 * used / limit, 1)}
        except (OSError, ValueError):
            continue
    try:
        info = {k: int(v.split()[0]) * 1024 for k, v in
                (line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines() if ":" in line)}
        total, avail = info["MemTotal"], info.get("MemAvailable", info.get("MemFree", 0))
        return {"used_mb": _mb(total - avail), "limit_mb": _mb(total), "pct": round(100 * (total - avail) / total, 1)}
    except (OSError, KeyError, ValueError, ZeroDivisionError):
        return {}


def process_check(ctx) -> dict:
    procs = _procs()
    chrome = [p for p in procs if "chrom" in p["comm"].lower() or "chrom" in p["cmd"][:200].lower()]
    zombies = [p for p in procs if p["state"] == "Z"]
    out = {"processes": len(procs), "chromium": len(chrome), "zombies": len(zombies),
           "zombie_names": sorted({p["comm"] for p in zombies})[:5], "memory": _memory()}
    problems = []
    if len(zombies) >= ZOMBIE_ALERT:
        problems.append(f"{len(zombies)} zombie processes ({', '.join(out['zombie_names'])})")
    if len(chrome) >= CHROME_ALERT:
        problems.append(f"{len(chrome)} Chromium processes left running")
    if (out["memory"] or {}).get("pct", 0) >= MEM_ALERT_PCT:
        m = out["memory"]
        problems.append(f"memory {m['pct']}% used ({m['used_mb']} of {m['limit_mb']} MB)")
    if problems:
        _alert(ctx, "procs", "⚠️ Server check: " + "; ".join(problems) + ". A restart of the bot clears this.")
    out["problems"] = problems
    return _log(ctx, "procs", out)


# ------------------------------------------------------------------ all of it
def events_rollup(ctx, keep_days: int = 90) -> dict:
    """Telemetry events older than keep_days -> daily counts (agent 11's DB.rollup_events); business records stay."""
    return _log(ctx, "events_rollup", ctx.db.rollup_events(keep_days=keep_days))


def run_nightly(ctx) -> dict:
    """Run every check; one failing check never stops the others. The rollup goes first, so the WAL checkpoint and
    the weekly ANALYZE see the smaller events table."""
    out: dict = {}
    for name, fn in (("events_rollup", events_rollup), ("sqlite", sqlite_maintenance), ("analyze", analyze_weekly),
                     ("backup", backup_check),
                     ("disk", disk_check), ("screenshots", screenshots_report), ("cache", cache_cap),
                     ("procs", process_check)):
        try:
            out[name] = fn(ctx)
        except Exception as e:
            out[name] = {"error": f"{type(e).__name__}: {str(e)[:120]}"}
            _log(ctx, name, out[name])
    return out


# ------------------------------------------------------------------ smoke test after a deploy
REQUIRED_SETTINGS = (("TELEGRAM_TOKEN", lambda s: s.telegram_token),
                     ("SALES_ADDRESS / SALES_PASSWORD", lambda s: s.sales_mailbox),
                     ("COMPANIES_HOUSE_KEY", lambda s: s.companies_house_key))
OPTIONAL_SETTINGS = (("SEED_1 (spam-check inbox)", lambda s: s.seed_inboxes),
                     ("BRAVE_KEY", lambda s: s.brave_key),
                     ("LLM_KEY", lambda s: s.llm_key))


def _schema(con) -> tuple[dict[str, set[str]], set[str]]:
    """({table: {columns}}, {index names}) of a SQLite connection (generated columns included)."""
    tables: dict[str, set[str]] = {}
    for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
        tables[name] = {r[1] for r in con.execute(f'PRAGMA table_xinfo("{name}")')}
    idx = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='index' AND sql IS NOT NULL")}
    return tables, idx


def _check_schema(ctx) -> tuple[str, str]:
    """The live database against a fresh one built by this code version (SCHEMA + migrations)."""
    import tempfile
    from .db import DB
    with tempfile.TemporaryDirectory() as d:
        ref = DB(Path(d) / "ref.sqlite3")
        want_t, want_i = _schema(ref.conn)
        ref.conn.close()
    have_t, have_i = _schema(ctx.db.conn)
    missing = [t for t in want_t if t not in have_t]
    missing += [f"{t}.{c}" for t in want_t if t in have_t for c in sorted(want_t[t] - have_t[t])]
    missing += [f"index {i}" for i in sorted(want_i - have_i)]
    cols = sum(len(c) for c in want_t.values())
    if missing:
        return "FAIL", f"database: missing {', '.join(missing[:12])}" + (" ..." if len(missing) > 12 else "")
    return "PASS", f"database: all {len(want_t)} tables, {cols} columns and {len(want_i)} indexes the code expects"


def _check_lanes(ctx) -> list[tuple[str, str]]:
    """Each lane (main / find / check / forms): has one of its regular jobs run recently? Jobs that can't run now
    (outside the send window, paused) don't count against it."""
    from .main import jobs
    now = datetime.now(timezone.utc)
    out = []
    by_lane: dict[str, list] = {}
    for j in jobs(ctx):
        if j.every:
            by_lane.setdefault(j.lane, []).append(j)
    for lane in sorted(by_lane, key=lambda x: ("main", "find", "check", "forms").index(x)
                       if x in ("main", "find", "check", "forms") else 9):
        fresh, could_run, ages = False, False, []
        for j in by_lane[lane]:
            can = not (j.pausable and ctx.paused) and (j.when is None or bool(j.when(ctx)))
            could_run |= can
            last = ctx.db.kv_get(f"job_last:{j.name}")
            if not last:
                continue
            try:
                age = (now - datetime.fromisoformat(last).astimezone(timezone.utc)).total_seconds() / 60
            except ValueError:
                continue
            ages.append(f"{j.name} {age:.0f} min ago")
            if age <= max(15.0, 3 * j.every.total_seconds() / 60):
                fresh = True
        what = f"lane {lane}: " + (", ".join(ages) if ages else "no job has run yet")
        if fresh:
            out.append(("PASS", what))
        elif not could_run:
            out.append(("WARN", what + " (none of its jobs can run right now)"))
        else:
            out.append(("FAIL", what))
    return out


def _check_settings(ctx) -> list[tuple[str, str]]:
    s = ctx.settings
    out = []
    miss = [n for n, f in REQUIRED_SETTINGS if not f(s)]
    have = [n for n, f in REQUIRED_SETTINGS if f(s)]
    out.append(("FAIL" if miss else "PASS", "settings: " + (f"missing {', '.join(miss)}" if miss else
                                                             f"{', '.join(have)} set")))
    opt_miss = [n for n, f in OPTIONAL_SETTINGS if not f(s)]
    if opt_miss:
        out.append(("WARN", f"optional settings not set: {', '.join(opt_miss)}"))
    out.append(("INFO", f"mode: {'DRY RUN (nothing really sent)' if ctx.dry_run else 'LIVE'}; "
                        f"limits {ctx.limits.sha256[:12]}"))
    return out


def _check_webapp(url: str, get=None) -> tuple[str, str]:
    import httpx
    get = get or (lambda u: httpx.get(u, timeout=5.0, trust_env=False))
    try:
        r = get(url)
    except httpx.ConnectError as e:
        if "Name or service not known" in str(e) or "nodename nor servname" in str(e) or "resolution" in str(e).lower():
            return "WARN", f"dashboard: {url} not found (is the webapp service running?)"
        return "FAIL", f"dashboard: {url} refused the connection"
    except httpx.HTTPError as e:
        return "FAIL", f"dashboard: {url} ({type(e).__name__})"
    return ("PASS", f"dashboard: {url} -> 200") if r.status_code == 200 else \
        ("FAIL", f"dashboard: {url} -> HTTP {r.status_code}")


# go-live checks whose failure means something unsafe actually happened (the others are operational: mode, settings,
# today's spam check, caps), and the audit check that must be 0 (a verified firm that is suppressed or a client)
GOLIVE_SAFETY = {5, 6, 7, 8, 9, 10}
AUDIT_MUST_BE_ZERO = {1}


def _num(name: str) -> int | None:
    m = re.match(r"\s*(\d+)", name or "")
    return int(m.group(1)) if m else None


def _check_deep(ctx, minutes: int = 60) -> list[tuple[str, str]]:
    """leadbot.audit + leadbot.golive_check + leadbot.livewatch (if present), folded into smoke lines.
    FAIL only for a real safety breach; operational gaps are WARN; a checker that can't run is WARN."""
    out: list[tuple[str, str]] = []
    # 1) data audit (read-only connection)
    try:
        from . import audit
        db_path = getattr(ctx.db, "path", None) or ctx.settings.db_path
        rodb = audit.RODB(db_path)
        cache = getattr(ctx.settings, "cache_dir", None)
        cache = cache if cache and Path(cache).exists() else None
        res = audit.run(rodb, cache)
        warn = [r for r in res if r.is_warn]
        if not warn:
            out.append(("PASS", f"audit: {len(res)} checks clean"))
        for r in warn:
            ex = f" (e.g. {r.examples[0][:80]})" if r.examples else ""
            out.append(("FAIL" if r.n in AUDIT_MUST_BE_ZERO else "WARN", f"audit {r.n}. {r.title}: {r.count}{ex}"))
    except Exception as e:
        out.append(("WARN", f"audit couldn't run: {type(e).__name__}: {str(e)[:100]}"))
    # 2) go-live checklist
    try:
        from . import golive_check
        rows = golive_check.run(ctx)
        bad = [(n, v, d) for n, v, d in rows if v != "PASS"]
        if not bad:
            out.append(("PASS", f"go-live checks: {len(rows)}/{len(rows)}"))
        for name, verdict, detail in bad:
            k = _num(name)
            if k == 1 and ctx.dry_run:
                out.append(("INFO", f"go-live {name}: dry run"))
                continue
            st = "FAIL" if (verdict == "FAIL" and k in GOLIVE_SAFETY) else "WARN"
            out.append((st, f"go-live {name}: {str(detail)[:120]}"))
    except Exception as e:
        out.append(("WARN", f"go-live checks couldn't run: {type(e).__name__}: {str(e)[:100]}"))
    # 3) live watch (agent 1), when it exists
    try:
        from . import livewatch
    except ImportError:
        livewatch = None
    if livewatch is not None:
        try:
            r = livewatch.watch(ctx, minutes)
            rates = r.get("rates", {})
            if r.get("ok", True):
                out.append(("PASS", f"live watch ({minutes} min): {len(r.get('sends', []))} sends, must-be-0 checks clean, "
                                    f"{rates.get('forms_per_hour', 0)} forms/h"))
            else:
                out.append(("FAIL", f"live watch ({minutes} min): blocked firm sends {len(r.get('blocked_sends', []))}, "
                                    f"same firm twice {len(r.get('duplicates', []))}, info@/8144 {len(r.get('identity', []))}"))
        except Exception as e:
            out.append(("WARN", f"live watch couldn't run: {type(e).__name__}: {str(e)[:100]}"))
    return out


def smoke(ctx=None, *, healthz_url: str | None = None, http_get=None, deep: bool = True) -> tuple[list[str], bool]:
    """Post-deploy checks. -> (lines 'PASS ...' / 'WARN ...' / 'FAIL ...' / 'INFO ...', ok = no FAIL).
    deep=True also folds in leadbot.audit, leadbot.golive_check and leadbot.livewatch (FAIL only on safety breaches)."""
    import importlib
    import pkgutil

    import leadbot
    results: list[tuple[str, str]] = []
    bad, n = [], 0
    for m in pkgutil.walk_packages(leadbot.__path__, "leadbot."):
        if m.name.endswith("__main__"):
            continue
        try:
            importlib.import_module(m.name)
            n += 1
        except Exception as e:
            bad.append(f"{m.name} ({type(e).__name__}: {str(e)[:80]})")
    results.append(("FAIL" if bad else "PASS", f"imports: {n} modules" + (f"; broken: {'; '.join(bad)}" if bad else "")))
    if ctx is None:
        try:
            from .context import build_context
            ctx = build_context()
        except Exception as e:
            results.append(("FAIL", f"context: can't start ({type(e).__name__}: {str(e)[:120]})"))
            return [f"{a:4} {b}" for a, b in results], False
    steps = [lambda: [_check_schema(ctx)], lambda: _check_lanes(ctx), lambda: _check_settings(ctx),
             lambda: [_check_webapp(healthz_url or os.environ.get("WEBAPP_HEALTHZ", "http://webapp:8080/healthz"),
                                    http_get)]]
    if deep:
        steps.append(lambda: _check_deep(ctx))
    for step in steps:
        try:
            results += step()
        except Exception as e:
            results.append(("FAIL", f"check crashed: {type(e).__name__}: {str(e)[:120]}"))
    ok = not any(st == "FAIL" for st, _ in results)
    lines = [f"{st:4} {what}" for st, what in results]
    lines.append(f"SMOKE: {'PASS' if ok else 'FAIL'}")
    return lines, ok


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "smoke"
    if cmd == "smoke":
        lines, ok = smoke(deep="--quick" not in argv)
        print("\n".join(lines))
        return 0 if ok else 1
    if cmd == "nightly":
        import json
        from .context import build_context
        print(json.dumps(run_nightly(build_context()), indent=1, default=str)[:8000])
        return 0
    print("usage: python -m leadbot.ops [smoke [--quick]|nightly]")
    return 2


if __name__ == "__main__":
    import sys
    raise SystemExit(main(sys.argv))
