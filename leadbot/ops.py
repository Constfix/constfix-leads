"""Nightly housekeeping (agent 8). Each check returns a dict and logs an 'ops_<name>' event; a Telegram alert goes
out only when something is wrong (once a day per problem). Nothing here deletes data: the only files removed are
fetcher cache entries that have already expired, and a screenshot PNG once its JPEG copy is written, checked and
the database points at it.

Main entry: run_nightly(ctx) (all checks; ANALYZE once a week)."""
from __future__ import annotations

import os
import shutil
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path

DISK_ALERT_PCT = 80
MEM_ALERT_PCT = 90
BACKUP_MAX_AGE_H = 36
CACHE_CAP_MB = 1024
SHOT_COMPRESS_DAYS = 30
ZOMBIE_ALERT = 10
CHROME_ALERT = 60                 # Chromium processes at night (forms lane closed): a leak if this many are left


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
    ctx.notifier.alert(text)


# ------------------------------------------------------------------ database
def sqlite_maintenance(ctx) -> dict:
    """PRAGMA optimize + WAL checkpoint (TRUNCATE): keeps the -wal file small without blocking writers for long."""
    db_path = Path(ctx.settings.db_path)
    wal = Path(str(db_path) + "-wal")
    before = wal.stat().st_size if wal.exists() else 0
    out: dict = {"db_mb": _mb(db_path.stat().st_size) if db_path.exists() else 0, "wal_mb_before": _mb(before)}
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
def run_nightly(ctx) -> dict:
    """Run every check; one failing check never stops the others."""
    out: dict = {}
    for name, fn in (("sqlite", sqlite_maintenance), ("analyze", analyze_weekly), ("backup", backup_check),
                     ("disk", disk_check), ("screenshots", screenshots_report), ("cache", cache_cap),
                     ("procs", process_check)):
        try:
            out[name] = fn(ctx)
        except Exception as e:
            out[name] = {"error": f"{type(e).__name__}: {str(e)[:120]}"}
            _log(ctx, name, out[name])
    return out
