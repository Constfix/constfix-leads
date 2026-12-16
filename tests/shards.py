"""B6 (16 Dec, suite speed): run the test suite in N pytest processes side by side - `--shards N` (or the environment
variable LEADBOT_TEST_SHARDS=N). Without it nothing here does anything and pytest runs exactly as before.

Why: ~1,000 of the ~3,300 tests drive the real forms lane in a real browser against local pages, and that lane waits
on purpose (700 ms result ticks, 'network idle', screenshots after the page settles ...). Measured with a wall-clock
sampler: those tests spend ~80% of their time waiting (CPU 18% of wall time), so the full suite takes ~32 min on 2
cores although the cores are mostly idle. Shortening those waits changes what the lane sees (APP1 tried a faster
result tick: 20 asserts flipped), so the waits stay exactly as they are and several files run at once instead.

How: every shard collects the same tests, then takes WHOLE test files one at a time from a shared claim folder
(an O_EXCL file per test file), the files with browser tests first, so the shards stay busy until the end and a file's
module fixtures, order and state are the same as in a normal run. A module of independent tests may set
SHARD_CHUNK = n: it is then taken n tests at a time (its module fixtures start once per piece; only for modules whose
tests share no state, like the 81 independent pages of test_speed1_same_results). Every test runs exactly once. The
parent prints each shard's own pytest output, then one combined summary, and exits with the worst shard's code."""
from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ENV_DIR = "LEADBOT_SHARD_DIR"            # set in the shard processes only: the claim folder
ENV_INDEX = "LEADBOT_SHARD_INDEX"
ENV_N = "LEADBOT_TEST_SHARDS"
BROWSER_WEIGHT = 3.0                     # seconds per browser test (measured 2.4-5.4 s), others ~0.05 s
OTHER_WEIGHT = 0.05


def addoption(parser) -> None:
    parser.addoption("--shards", type=int, default=None, metavar="N",
                     help="run the tests in N pytest processes side by side (whole files per process; "
                          "env LEADBOT_TEST_SHARDS). Default: one process, as before.")


def wanted(config) -> int:
    if os.environ.get(ENV_DIR):
        return 0                         # a shard never starts shards of its own
    n = config.getoption("shards", default=None)
    if n is None:
        try:
            n = int(os.environ.get(ENV_N) or 0)
        except ValueError:
            n = 0
    if n < 2 or config.option.collectonly or getattr(config.option, "help", False):
        return 0
    return n


def child_args(args) -> list[str]:
    """The original command line without --shards (both spellings)."""
    out, skip = [], False
    for a in args:
        if skip:
            skip = False
            continue
        if a == "--shards":
            skip = True
            continue
        if a.startswith("--shards="):
            continue
        out.append(str(a))
    return out


_COUNT = re.compile(r"(\d+) (passed|failed|errors?|skipped|xfailed|xpassed|deselected|warnings?|rerun)")
_PROGRESS = re.compile(r"^([.FEsxXR]+)\s*(\[\s*\d+%\])?\s*$")


def progress(text: str) -> int:
    return sum(len(m.group(1)) for m in map(_PROGRESS.match, text.splitlines()) if m)


def summary(text: str) -> dict:
    """{'passed': n, ...} from a shard's final '=== ... in 12.3s ===' line (or the -q one without '=')."""
    for line in reversed(text.strip().splitlines()):
        if re.search(r"\bin [\d.]+s\b", line) and _COUNT.search(line):
            out: dict = {}
            for n, k in _COUNT.findall(line):
                k = {"error": "errors", "warning": "warnings"}.get(k, k)
                out[k] = out.get(k, 0) + int(n)
            return out
        if re.search(r"no tests ran in", line):
            return {}
    return {}


def run_parent(config, n: int) -> int:
    run = Path(tempfile.mkdtemp(prefix="leadbot-shards-"))
    claims = run / "claims"
    claims.mkdir()
    args = child_args(config.invocation_params.args)
    has_basetemp = any(a == "--basetemp" or a.startswith("--basetemp=") for a in args)
    procs, logs = [], []
    t0 = time.monotonic()
    out = sys.stdout

    def stop(*_a):
        for p in procs:
            if p.poll() is None:
                p.terminate()
        raise KeyboardInterrupt

    old_term = signal.signal(signal.SIGTERM, stop)
    try:
        for i in range(n):
            env = dict(os.environ, **{ENV_DIR: str(claims), ENV_INDEX: str(i)})
            cmd = [sys.executable, "-m", "pytest", *args]
            if not has_basetemp:
                cmd.append(f"--basetemp={run / f'tmp{i}'}")
            log = run / f"shard{i}.log"
            logs.append(log)
            with open(log, "wb") as fh:
                procs.append(subprocess.Popen(cmd, stdout=fh, stderr=subprocess.STDOUT, env=env,
                                              cwd=str(config.invocation_params.dir)))
        out.write(f"leadbot shards: {n} pytest processes side by side (whole files each), logs in {run}\n")
        out.flush()
        last = time.monotonic()
        while any(p.poll() is None for p in procs):
            time.sleep(0.5)
            if time.monotonic() - last >= 60:
                last = time.monotonic()
                done = [progress(_read(lg)) for lg in logs]
                out.write(f"  {int(last - t0)} s: {sum(done)} tests done ({', '.join(map(str, done))}); "
                          f"{len(os.listdir(claims))} files started\n")
                out.flush()
    except KeyboardInterrupt:
        for p in procs:
            if p.poll() is None:
                p.terminate()
        for p in procs:
            try:
                p.wait(timeout=20)
            except subprocess.TimeoutExpired:
                p.kill()
        out.write("leadbot shards: interrupted\n")
        return 2
    finally:
        signal.signal(signal.SIGTERM, old_term)
    totals: dict = {}
    failed_lines: list[str] = []
    for i, (p, lg) in enumerate(zip(procs, logs)):
        text = _read(lg)
        out.write(f"\n{'=' * 30} shard {i + 1} of {n} (exit {p.returncode}) {'=' * 30}\n{text}")
        s = summary(text)
        for k, v in s.items():
            totals[k] = max(totals.get(k, 0), v) if k == "deselected" else totals.get(k, 0) + v
        failed_lines += [ln for ln in text.splitlines() if ln.startswith(("FAILED ", "ERROR "))]
    codes = [p.returncode for p in procs]
    ran = [c for c in codes if c != 5]              # 5 = this shard ran no tests (others took every file)
    code = 5 if not ran else (0 if all(c == 0 for c in ran) else
                              1 if all(c in (0, 1) for c in ran) else max(c for c in ran if c not in (0, 1)))
    order = ("failed", "passed", "skipped", "deselected", "xfailed", "xpassed", "errors", "warnings")
    line = ", ".join(f"{totals[k]} {k}" for k in order if totals.get(k))
    out.write("\n" + "=" * 26 + " all shards " + "=" * 26 + "\n")
    for ln in failed_lines:
        out.write(ln + "\n")
    out.write(f"{line or 'no tests ran'} in {time.monotonic() - t0:.2f}s ({n} shards)\n")
    out.flush()
    return code


def _read(p: Path) -> str:
    try:
        return p.read_text(errors="replace")
    except OSError:
        return ""


def _cost(items) -> float:
    browser = sum(1 for it in items if "browser" in getattr(it, "fixturenames", ()))
    return browser * BROWSER_WEIGHT + (len(items) - browser) * OTHER_WEIGHT


def _claim(claims: str, key: str) -> bool:
    name = re.sub(r"[^A-Za-z0-9_.-]+", "_", key)[-180:]
    try:
        fd = os.open(os.path.join(claims, name), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    os.write(fd, (os.environ.get(ENV_INDEX, "?") + "\n").encode())
    os.close(fd)
    return True


def run_shard(session) -> bool | None:
    """pytest_runtestloop for a shard: the same loop as pytest's own, over the files this shard claims."""
    claims = os.environ.get(ENV_DIR)
    if not claims:
        return None
    if session.testsfailed and not session.config.option.continue_on_collection_errors:
        raise session.Interrupted(
            f"{session.testsfailed} error{'s' if session.testsfailed != 1 else ''} during collection")
    if session.config.option.collectonly:
        return True
    groups: dict[str, list] = {}
    last: dict[str, str] = {}            # file -> its open piece (SHARD_CHUNK modules)
    for it in session.items:
        f = it.nodeid.split("::", 1)[0]
        chunk = int(getattr(getattr(it, "module", None), "SHARD_CHUNK", 0) or 0)
        key = f
        if chunk > 0:                    # a module of independent tests that says so: claimed `chunk` tests at a time
            key = last.get(f, "")
            if not key or len(groups[key]) >= chunk:
                key = last[f] = f"{f}#{sum(1 for k in groups if k.startswith(f + '#'))}"
        groups.setdefault(key, []).append(it)
    # biggest (browser) files first so the last files to finish are short ones; ties keep collection order
    order = sorted(groups, key=lambda f: -_cost(groups[f]))
    pending = iter(order)

    def next_file():
        for f in pending:
            if _claim(claims, f):
                return f
        return None

    cur = next_file()
    while cur is not None:
        items = groups[cur]
        nxt = None
        for i, item in enumerate(items):
            if i + 1 < len(items):
                nextitem = items[i + 1]
            else:                        # claim the next file now, so module fixtures tear down as usual
                nxt = next_file()
                nextitem = groups[nxt][0] if nxt else None
            item.config.hook.pytest_runtest_protocol(item=item, nextitem=nextitem)
            if session.shouldfail:
                raise session.Failed(session.shouldfail)
            if session.shouldstop:
                raise session.Interrupted(session.shouldstop)
        cur = nxt
    return True
