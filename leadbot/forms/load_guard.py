"""SPEED1 (16 Dec): forms workers 3 and up wait while the bot's container is short of CPU or memory.

More browsers side by side must never slow every page down (a slow page can turn a site's late 'thank you' into 'not
sure', or hit the time limit) or run the container out of memory. Before each new firm, a worker above the first two
(the 15-16 Dec lane, which never waits) checks the container's own cgroup v2 files:

- CPU: the CPU time the container used over the last >= 5 s, against its allowance (cpu.max; no limit = every CPU).
  At forms.load_guard.cpu_pct (default 90%) or more it is busy.
- memory: memory.current minus reclaimable file cache (inactive_file), against memory.max. At
  forms.load_guard.memory_pct (default 85%) or more it is short.

Busy -> the worker waits (5 s steps, /pause still works) up to MAX_HOLD_S, then ends its run and tries again next
minute. Where the files don't exist (tests, another kind of host) nothing ever waits. This is about our own server's
resources only - it never changes how or when any site is asked anything.
"""
from __future__ import annotations

import os
import threading
import time
from collections import deque
from pathlib import Path

ALWAYS_ON = 2                    # workers 1-2 never wait (the lane as it ran 15-16 Dec)
CHECK_EVERY_S = 5.0
MAX_HOLD_S = 120.0
WINDOW_S = 5.0                   # CPU use is judged over at least this much time ...
STALE_S = 60.0                   # ... and at most this much (older looks are dropped)
CG = Path("/sys/fs/cgroup")

_samples: deque = deque(maxlen=64)       # (monotonic s, usage_usec) of this container, shared by the workers
_lock = threading.Lock()


def _read(path: Path) -> str | None:
    try:
        return path.read_text()
    except OSError:
        return None


def _cpu_usage_usec(root: Path) -> int | None:
    txt = _read(root / "cpu.stat")
    for line in (txt or "").splitlines():
        k, _, v = line.partition(" ")
        if k == "usage_usec" and v.strip().isdigit():
            return int(v)
    return None


def cpu_allowance(root: Path = CG) -> float:
    """CPUs the container may use: cpu.max quota / period, else every CPU of the machine."""
    txt = (_read(root / "cpu.max") or "").split()
    if len(txt) == 2 and txt[0].isdigit() and txt[1].isdigit() and int(txt[1]) > 0:
        return int(txt[0]) / int(txt[1])
    return float(os.cpu_count() or 1)


def cpu_pct(root: Path = CG, now: float | None = None) -> float | None:
    """Share (%) of the CPU allowance the container used over the last >= WINDOW_S seconds; None when unknown or not
    enough time has passed since the first look."""
    usage = _cpu_usage_usec(root)
    if usage is None:
        return None
    t = time.monotonic() if now is None else now
    with _lock:
        _samples.append((t, usage))
        while _samples and t - _samples[0][0] > STALE_S:                # an old look says nothing about now
            _samples.popleft()
        old = next(((ts, u) for ts, u in reversed(_samples) if t - ts >= WINDOW_S), None)
        while len(_samples) > 2 and t - _samples[1][0] >= WINDOW_S:     # keep one sample older than the window
            _samples.popleft()
    if old is None:
        return None
    secs = t - old[0]
    return round(100.0 * (usage - old[1]) / 1e6 / (secs * cpu_allowance(root)), 1)


def memory_pct(root: Path = CG) -> float | None:
    """Memory in use (without reclaimable file cache) as % of the container's limit; None without a limit."""
    cur, mx = _read(root / "memory.current"), (_read(root / "memory.max") or "").strip()
    if cur is None or not cur.strip().isdigit() or not mx.isdigit() or int(mx) <= 0:
        return None
    used = int(cur.strip())
    for line in (_read(root / "memory.stat") or "").splitlines():
        k, _, v = line.partition(" ")
        if k == "inactive_file" and v.strip().isdigit():
            used = max(0, used - int(v))
            break
    return round(100.0 * used / int(mx), 1)


def _cfg(ctx) -> dict:
    try:
        return dict(ctx.limits.get("forms", "load_guard", default={}) or {})
    except Exception:
        return {}


def hold_reason(ctx, worker: int, root: Path = CG) -> str | None:
    """Why this worker should wait before its next firm, or None (go)."""
    if worker < ALWAYS_ON:
        return None
    cfg = _cfg(ctx)
    if cfg.get("enabled", True) is False:
        return None
    mem = memory_pct(root)
    if mem is not None and mem >= float(cfg.get("memory_pct", 85)):
        return f"server memory {mem:.0f}% used"
    cpu = cpu_pct(root)
    if cpu is not None and cpu >= float(cfg.get("cpu_pct", 90)):
        return f"server CPU {cpu:.0f}% busy"
    return None


def wait_for_room(ctx, worker: int, sleep, stop=None, max_s: float = MAX_HOLD_S,
                  root: Path = CG) -> tuple[bool, float, str | None]:
    """Before a new firm: wait while hold_reason() says so. -> (go on?, seconds waited, the last reason).
    stop(): a reason to stop at once (paused, window closed), checked between steps."""
    why = hold_reason(ctx, worker, root)
    waited = 0.0
    while why:
        if waited >= max_s or (stop is not None and stop()):
            return False, waited, why
        sleep(CHECK_EVERY_S)
        waited += CHECK_EVERY_S
        why = hold_reason(ctx, worker, root)
    return True, waited, None
