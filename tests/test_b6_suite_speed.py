"""B6 (16 Dec): faster full suite without changing any test. `--shards N` runs N pytest processes side by side, each
taking whole test files (or SHARD_CHUNK pieces of a module that says its tests are independent) from a shared claim
folder: every test runs exactly once, a file's module fixtures start once, failures and the exit code come through.
Also: the shared default TLS context (tests only) and the 'slow' marker."""
import os
import ssl
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests import shards

REPO = Path(__file__).resolve().parent.parent

CONFTEST = f"""
import sys
sys.path.insert(0, {str(REPO)!r})
import pytest
from tests import shards as _s

def pytest_addoption(parser):
    _s.addoption(parser)

@pytest.hookimpl(tryfirst=True)
def pytest_cmdline_main(config):
    n = _s.wanted(config)
    return _s.run_parent(config, n) if n else None

@pytest.hookimpl(tryfirst=True)
def pytest_runtestloop(session):
    return _s.run_shard(session)

@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    _s.keep_group(config, items)
    _s.keep_timing(config, items)

def pytest_configure(config):
    config.addinivalue_line("markers", "timing: alone after the shards")
"""

MODULE = """
import os, pytest
LOG = os.environ["B6_LOG"]

def _note(what):
    with open(LOG, "a") as fh:
        fh.write(what + "\\n")

@pytest.fixture(scope="module")
def mod():
    _note("setup {name}")
    yield
    _note("teardown {name}")

@pytest.mark.parametrize("i", range({n}))
def test_x(mod, i):
    _note("run {name} %d" % i)
    {body}
"""


def _project(tmp_path, chunked=False):
    (tmp_path / "conftest.py").write_text(CONFTEST)
    for name, n, body in (("a", 4, "pass"), ("b", 3, "assert i != 1, 'b1 fails on purpose'"), ("c", 5, "pass"),
                          ("d", 2, "pass")):
        src = MODULE.format(name=name, n=n, body=body)
        if chunked and name == "c":
            src += "\nSHARD_CHUNK = 2\n"
        (tmp_path / f"test_{name}.py").write_text(src)
    return tmp_path


def _run(tmp_path, *args, n_log="log.txt"):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("LEADBOT_SHARD", "LEADBOT_TEST_SHARDS"))}
    env["B6_LOG"] = str(tmp_path / n_log)
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *args], cwd=tmp_path,
                       env=env, capture_output=True, text=True, timeout=240)
    return r, (tmp_path / n_log).read_text().splitlines() if (tmp_path / n_log).exists() else []


def test_without_shards_nothing_changes(monkeypatch):
    for k in (shards.ENV_DIR, shards.ENV_INDEX, shards.ENV_N):         # this test may itself run inside a shard
        monkeypatch.delenv(k, raising=False)
    cfg = SimpleNamespace(getoption=lambda name, default=None: None,
                          option=SimpleNamespace(collectonly=False, help=False))
    assert shards.wanted(cfg) == 0
    monkeypatch.setenv(shards.ENV_N, "3")
    assert shards.wanted(cfg) == 3                                       # LEADBOT_TEST_SHARDS=3 asks for it too
    monkeypatch.setenv(shards.ENV_DIR, "/tmp/x")
    assert shards.wanted(cfg) == 0                                       # a shard never starts shards of its own
    monkeypatch.delenv(shards.ENV_DIR)
    cfg.option.collectonly = True
    assert shards.wanted(cfg) == 0                                       # --collect-only: one process as before
    assert shards.child_args(["-q", "--shards", "3", "tests/x.py", "--shards=2", "-k", "y"]) == \
        ["-q", "tests/x.py", "-k", "y"]


def test_summary_and_progress_are_read_from_a_shards_output():
    text = "....F..s [ 50%]\n.x [100%]\nFAILED t.py::a - x\n1 failed, 8 passed, 1 skipped, 1 xfailed in 3.21s\n"
    assert shards.summary(text) == {"failed": 1, "passed": 8, "skipped": 1, "xfailed": 1}
    assert shards.progress(text) == 10
    assert shards.summary("=== 3 passed, 1 warning in 0.5s ===") == {"passed": 3, "warnings": 1}


def test_shards_run_every_test_once_with_module_fixtures_once_per_file(tmp_path):
    p = _project(tmp_path)
    r, log = _run(p, "--shards", "3")
    out = r.stdout
    assert r.returncode == 1, out                                       # the one failure comes through
    assert "1 failed, 13 passed" in out and "(3 shards)" in out
    assert "FAILED test_b.py::test_x[1] - AssertionError: b1 fails on purpose" in out
    runs = sorted(x for x in log if x.startswith("run "))
    assert runs == sorted([f"run a {i}" for i in range(4)] + [f"run b {i}" for i in range(3)] +
                          [f"run c {i}" for i in range(5)] + [f"run d {i}" for i in range(2)])     # each once
    for name in "abcd":
        assert log.count(f"setup {name}") == 1 and log.count(f"teardown {name}") == 1
    assert out.count("== shard ") == 3


def test_a_chunked_module_is_shared_out_in_pieces_and_still_runs_each_test_once(tmp_path):
    p = _project(tmp_path, chunked=True)
    r, log = _run(p, "--shards", "2", "-k", "not test_b")
    assert r.returncode == 0, r.stdout
    assert "11 passed" in r.stdout and "3 deselected" in r.stdout      # deselected counted once, not per shard
    runs = [x for x in log if x.startswith("run c ")]
    assert sorted(runs) == [f"run c {i}" for i in range(5)]
    assert 1 <= log.count("setup c") <= 3 and log.count("setup c") == log.count("teardown c")
    claims = Path(r.stdout.split("logs in ", 1)[1].split()[0]) / "claims"
    assert sorted(x.name for x in claims.iterdir() if "test_c" in x.name) == \
        ["test_c.py_0", "test_c.py_1", "test_c.py_2"]                   # 5 tests, 2 at a time


def test_one_process_run_is_unchanged(tmp_path):
    p = _project(tmp_path)
    r, log = _run(p)
    assert r.returncode == 1 and "1 failed, 13 passed" in r.stdout and "shard" not in r.stdout
    assert [x for x in log if x.startswith("setup")] == ["setup a", "setup b", "setup c", "setup d"]


def test_default_tls_context_is_shared_in_tests_only_and_still_verifies():
    from httpx._transports import default as hd
    assert getattr(hd.create_ssl_context, "_b6_shared", False)
    a, b = hd.create_ssl_context(), hd.create_ssl_context(verify=True, cert=None, trust_env=True)
    assert a is b and a.verify_mode == ssl.CERT_REQUIRED and a.check_hostname
    off = hd.create_ssl_context(verify=False)
    assert off is not a and off.verify_mode == ssl.CERT_NONE                 # other settings: built as before


def test_slow_marker_is_registered_and_used_by_the_long_end_to_end_tests():
    src = (REPO / "tests" / "conftest.py").read_text()
    assert '"slow:' in src
    golden = (REPO / "tests" / "test_speed1_same_results.py").read_text()
    assert "pytestmark = pytest.mark.slow" in golden and "SHARD_CHUNK = 10" in golden
    fort = (REPO / "tests" / "test_e2e_fortnight.py").read_text()
    assert "@pytest.mark.slow" in fort.split("def test_fortnight_end_to_end", 1)[0][-200:]


# ---------------------------------------------------------------- CI (B6): fixed groups for 4 machines
def test_shard_groups_split_the_files_once_each_and_combine_with_shards(tmp_path):
    p = _project(tmp_path, chunked=True)
    seen = []
    for g in ("1/2", "2/2"):
        r, log = _run(p, "--shard-group", g, n_log=f"log{g[0]}.txt")
        assert r.returncode in (0, 1), r.stdout
        seen.append(sorted(x for x in log if x.startswith("run ")))
    assert not set(seen[0]) & set(seen[1])                                       # no test in both groups
    assert sorted(seen[0] + seen[1]) == sorted([f"run a {i}" for i in range(4)] + [f"run b {i}" for i in range(3)] +
                                               [f"run c {i}" for i in range(5)] + [f"run d {i}" for i in range(2)])
    _r2, again = _run(p, "--shard-group", "1/2", n_log="again.txt")
    assert sorted(x for x in again if x.startswith("run ")) == seen[0]          # the same group every time
    r3, log3 = _run(p, "--shard-group", "1/2", "--shards", "2", "--junitxml=junit.xml", n_log="log3.txt")
    assert sorted(x for x in log3 if x.startswith("run ")) == seen[0]          # same group, now in 2 processes
    assert (p / "junit.shard1.xml").exists() and (p / "junit.shard2.xml").exists() and not (p / "junit.xml").exists()
    with pytest.raises(ValueError):
        shards.parse_group("5/4")


def test_the_split_is_fixed_and_balanced_by_expected_time():
    def item(name, browser):
        return SimpleNamespace(nodeid=f"tests/{name}.py::t", fixturenames=("browser",) if browser else (),
                               module=None)
    groups = {f"tests/b{i}.py": [item(f"b{i}", True)] * (10 - i) for i in range(6)}
    groups.update({f"tests/n{i}.py": [item(f"n{i}", False)] * 30 for i in range(20)})
    a, b = shards.split(groups, 4), shards.split(dict(reversed(list(groups.items()))), 4)
    assert a == b                                                                 # same tests in, same split out
    assert sorted(k for g in a for k in g) == sorted(groups)
    loads = [sum(shards._cost(groups[k]) for k in g) for g in a]
    assert max(loads) - min(loads) <= 3 * shards.BROWSER_WEIGHT + 1


def test_per_shard_junit_paths():
    assert shards.per_shard(["-q", "--junitxml=out/j.xml"], 0) == ["-q", "--junitxml=out/j.shard1.xml"]
    assert shards.per_shard(["--junit-xml", "j"], 2) == ["--junit-xml", "j.shard3"]


def test_dns_is_offline_in_tests_like_the_workspace_stub():
    import dns.resolver
    with pytest.raises(Exception) as e:
        dns.resolver.resolve("constfix.co.uk", "MX")
    assert type(e.value).__name__ == "NoNameservers"
    with pytest.raises(Exception):
        dns.resolver.Resolver().resolve("constfix.co.uk", "A")


def test_ci_workflow_runs_only_on_ci_branches_reads_only_and_has_no_secrets():
    import yaml
    text = (REPO / ".github" / "workflows" / "tests.yml").read_text()
    wf = yaml.safe_load(text)
    assert wf["on"] == {"push": {"branches": ["ci/**"]}, "workflow_dispatch": None}      # never release/* or main
    assert wf["permissions"] == {"contents": "read"} and "secrets." not in text
    job = wf["jobs"]["suite"]
    assert job["timeout-minutes"] <= 40 and job["strategy"]["matrix"]["group"] == [1, 2]
    run = "\n".join(s.get("run", "") for s in job["steps"])
    assert "--shard-group ${{ matrix.group }}/2 --shards 8" in run and "git push" not in run
    assert "~/.cache/ms-playwright" in text and "cache: pip" in text            # B6: downloads cached
    sh = (REPO / "docs" / "handover" / "ci.sh").read_text()
    assert 'br="ci/' in sh and "refs/heads/$br" in sh and "billed Actions minutes" in sh and "release/" not in sh.split("set -uo pipefail", 1)[1]


def test_timing_tests_run_once_alone_after_the_shards(tmp_path):
    p = _project(tmp_path)
    (p / "test_t.py").write_text("""
import os, pytest
@pytest.mark.timing
def test_clock():
    with open(os.environ["B6_LOG"], "a") as fh:
        fh.write("timing " + os.environ.get("LEADBOT_SHARD_TIMING", "-") + " " + str(len(os.listdir(os.path.dirname(os.environ["B6_LOG"])))) + "\\n")
""")
    r, log = _run(p, "--shards", "2")
    assert r.returncode == 1 and "1 failed, 14 passed" in r.stdout                # every test once, the timing one too
    assert [x.split()[:2] for x in log if x.startswith("timing")] == [["timing", "only"]]   # in the final run only
    assert "timing tests (alone, after the shards)" in r.stdout
    r1, log1 = _run(p, n_log="plain.txt")                                       # no --shards: as before
    assert [x.split()[:2] for x in log1 if x.startswith("timing")] == [["timing", "-"]]
