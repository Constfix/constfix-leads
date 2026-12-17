"""B4 16 Dec (lead): the AI-call services follow git, not the server's config.env - the server updater starts the
'voice' compose profile only while the DEPLOYED config/limits.yaml has voice.enabled true (builds its images once per
release, in a quiet window, an uncached build only at night; --no-deps: the bot itself is never touched) and stops it when false. Never
mid-call, never in a deploy's tick, never part of the deploy's health check or roll back. Fake runner: no docker."""
from __future__ import annotations

import importlib.util
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
UPD = ROOT / "deploy" / "updater"
sys.path.insert(0, str(UPD))


def _load(name):
    modname = "core" if name == "core" else f"cfl_updater_{name}"
    if modname in sys.modules and name == "core":
        return sys.modules[modname]
    spec = importlib.util.spec_from_file_location(modname, UPD / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[modname] = mod
    spec.loader.exec_module(mod)
    return mod


core = _load("core")
upd = _load("updater")
NOW = datetime(2026, 12, 16, 22, 0, tzinfo=timezone.utc)
ON = "llm:\n  monthly_cap_usd: 50\nvoice:                 # AI calls\n  enabled: true          # on\n  transport: sip\n" \
     "  window:\n    enabled: false\n    days: [0, 1]\n  test_only: true\nforms:\n  enabled: false\n"


# ---------------------------------------------------------------- what the deployed limits ask for
FIXTURE = ROOT / "tests" / "fixtures" / "updater" / "limits_voice_off.yaml"     # the real file's shape, voice OFF


def test_voice_profile_from_the_deployed_limits():
    off = FIXTURE.read_text()
    assert core.voice_profile(off) is None                                          # OFF (a later forms.enabled
    assert core.voice_profile(ON) == "voice"                                        # true never counts)
    assert core.voice_profile(ON.replace("transport: sip", "transport: twilio")) == "voice-twilio"
    assert core.voice_profile(ON.replace("  enabled: true          # on", "  enabled: false")) is None
    assert core.voice_profile(ON.replace("  enabled: true          # on\n", "")) is None   # window.enabled ignored
    assert core.voice_profile("forms:\n  enabled: true\n") is None
    assert core.voice_profile("voice:\n  enabled: \"true\"\n") == "voice"
    assert core.voice_profile("") is None and core.voice_profile(None) is None
    on = off.replace("  enabled: false                   # OFF (fixture",
                     "  enabled: true                    # (fixture")
    assert on != off and core.voice_profile(on) == "voice"                         # the real shape, switched on
    assert core.voice_profile(on.replace("  transport: sip", "  transport: twilio")) == "voice-twilio"


@pytest.mark.live_voice
def test_live_limits_parse_to_on():
    """The deployed file itself (lead 17 Dec: voice ON for test calls only): the updater's plain-Python parser reads
    enabled=True there, so the next tick after the release builds and starts the 'voice' profile."""
    text = (ROOT / "config" / "limits.yaml").read_text()
    assert core.voice_profile(text) == "voice"


def _db(path: Path, calls=()):
    path.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path / "leadbot.sqlite3")
    con.executescript("CREATE TABLE messages(id INTEGER PRIMARY KEY, status TEXT);"
                      "CREATE TABLE events(id INTEGER PRIMARY KEY, ts TEXT, type TEXT, data TEXT);")
    if calls:
        con.execute("CREATE TABLE voice_calls(id INTEGER PRIMARY KEY, state TEXT, started_at TEXT)")
        for state, ago in calls:
            con.execute("INSERT INTO voice_calls(state, started_at) VALUES (?,?)",
                        (state, (NOW - timedelta(minutes=ago)).strftime("%Y-%m-%d %H:%M:%S")))
    con.commit()
    con.close()
    return str(path / "leadbot.sqlite3")


def test_call_in_progress(tmp_path):
    assert core.call_in_progress(_db(tmp_path / "a"), NOW) is False                  # no table yet
    assert core.call_in_progress(_db(tmp_path / "b", [("in_call", 3)]), NOW) is True
    assert core.call_in_progress(_db(tmp_path / "c", [("done", 3), ("in_call", 40)]), NOW) is False   # stale
    assert core.call_in_progress(str(tmp_path / "none.sqlite3"), NOW) is True       # unreadable = busy


# ---------------------------------------------------------------- the reconcile step
class Runner:
    def __init__(self):
        self.calls, self.running, self.fail_build, self.fail_up = [], set(), False, False
        self.on_build = None                             # a hook: raise (a timeout) or change the world mid-build
        self.timeouts = {}
        self.states = {}                                 # svc -> docker inspect line; default healthy (running)

    def run(self, argv, **kw):
        self.calls.append(argv)
        out, rc = b"", 0
        if argv[:2] == ["docker", "inspect"]:
            cid = argv[-1]
            svc = cid[:-4] if cid.endswith("-cid") else cid
            out = (self.states.get(svc, "running|false|0|0")).encode()
        elif "ps" in argv and "-q" in argv:
            svcs = argv[argv.index("-q") + 1:]
            out = "".join(f"{s}-cid\n" for s in svcs if s in self.running).encode()
        elif "build" in argv:
            self.timeouts["build"] = kw.get("timeout")
            if self.on_build:
                self.on_build(argv, kw)
            rc = 1 if self.fail_build else 0
            out = b"pip error token=abc123" if self.fail_build else b""
        elif "up" in argv and self.fail_up:
            rc, out = 1, b"Error response from daemon: port is already allocated"
        elif "up" in argv:
            self.running |= set(argv[argv.index("--no-build") + 1:])
        elif "stop" in argv:
            self.running -= set(argv[argv.index("stop") + 1:])

        class P:
            returncode = rc
            stdout = out
        return P()

    def out(self, argv, **kw):
        return self.run(argv, **kw).stdout.decode()


@pytest.fixture
def env(tmp_path, monkeypatch):
    import collections
    monkeypatch.setattr(upd.shutil, "disk_usage", lambda p: collections.namedtuple("D", "total used free")(
        100 * 1024 ** 3, 50 * 1024 ** 3, 50 * 1024 ** 3))                          # CI disks vary: 50 GB free
    app = tmp_path / "app"
    (app / "config").mkdir(parents=True)
    (app / "config" / "limits.yaml").write_text(ON.replace("  enabled: true          # on", "  enabled: false"))
    _db(app / "data-run")
    cfg = dict(upd.DEFAULTS, UPDATER_APP_DIR=str(app), UPDATER_STATE_DIR=str(tmp_path / "state"),
               UPDATER_SRC_DIR=str(tmp_path / "src"), UPDATER_DIAG_DIR=str(tmp_path / "diag"))
    r = Runner()
    u = upd.Updater(cfg, runner=r, sleep=lambda s: None, clock=lambda: NOW)
    u.st["deployed"] = "release-20261216-2200"
    published = []
    u.publish_status = lambda ev: published.append(ev)
    return u, app, r, published


def _switch(app, on=True, transport="sip"):
    txt = ON if on else ON.replace("  enabled: true          # on", "  enabled: false")
    (app / "config" / "limits.yaml").write_text(txt.replace("transport: sip", f"transport: {transport}"))


def _verbs(r):
    """The docker actions run (not the 'ps' checks or the git look-ups for a waiting release)."""
    out = [next((v for v in ("build", "up", "stop", "rm", "prune", "restart") if v in c), None) for c in r.calls
           if not ("ps" in c and "-q" in c)]
    return [v for v in out if v]


def test_off_in_git_nothing_built_or_started(env):
    u, app, r, published = env
    assert u.reconcile_voice() == "voice: off"
    assert _verbs(r) == [] and published == []


def test_on_builds_once_per_release_then_starts_without_touching_the_bot(env):
    u, app, r, published = env
    _switch(app)
    assert u.reconcile_voice() == "voice: voice up (release-20261216-2200)"
    build = next(c for c in r.calls if "build" in c)
    assert build[:2] == ["docker", "compose"] and build[-3:] == ["build", "asterisk", "voice-agent"]
    assert "--profile" in build and build[build.index("--profile") + 1] == "voice"
    up = next(c for c in r.calls if "up" in c)
    assert up[-6:] == ["-d", "--no-deps", "--force-recreate", "--no-build", "asterisk", "voice-agent"]   # never the bot
    assert ["docker", "image", "prune", "-f", "--filter", "label=com.constfix.voice=1"] in r.calls
    assert u.st["voice"]["built_for"] == "release-20261216-2200" and u.st["voice"]["up"] == "voice"
    assert {"result": "voice voice up", "tag": "release-20261216-2200"} in published
    r.calls.clear()
    assert u.reconcile_voice() == "voice: voice up" and _verbs(r) == []                     # nothing to do
    u.st["deployed"] = "release-20261217-0900"                                              # a new release
    assert u.reconcile_voice().startswith("voice: voice up (release-20261217-0900)")
    assert "build" in _verbs(r)                                                              # its code rebuilt


def test_a_crash_looping_voice_agent_is_reported_unhealthy_not_up(env):
    # LIVE 17 Dec: voice-agent was "Restarting (1)" but deploy.json said 'up' because the check only saw the
    # container existed. Now the restart count / status is inspected: deploy.json shows the crash, not 'up'.
    u, app, r, published = env
    _switch(app)
    r.states["voice-agent"] = "restarting|true|7|1"                   # exit 1, 7 restarts: crash-looping
    out = u.reconcile_voice()
    assert out.startswith("voice: voice started but unhealthy -") and "voice-agent crash-looping" in out
    assert "exit 1" in out and "7 restarts" in out
    assert any(ev["result"] == "voice unhealthy" for ev in published)   # surfaced in deploy.json
    assert not any(ev["result"] == "voice voice up" for ev in published)
    assert u.st["voice"]["error"] and "crash-looping" in u.st["voice"]["error"]
    # it recovers on a later tick once the container stays up (no restarts)
    r.states["voice-agent"] = "running|false|0|0"
    assert u.reconcile_voice() in ("voice: voice up", "voice: voice up (release-20261216-2200)")
    assert u.st["voice"]["error"] is None


def test_a_voice_agent_that_starts_crash_looping_later_flips_deploy_json_off_up(env):
    u, app, r, published = env
    _switch(app)
    assert u.reconcile_voice().startswith("voice: voice up")           # healthy first
    published.clear()
    r.states["asterisk"] = "exited|false|0|1"                          # now asterisk died
    out = u.reconcile_voice()
    assert out.startswith("voice: voice unhealthy -") and "asterisk" in out
    assert published and published[-1]["result"] == "voice unhealthy"


def test_voice_health_pure():
    ok, why = core.voice_health([core.parse_container_state("asterisk", "running|false|0|0"),
                                 core.parse_container_state("voice-agent", "running|false|0|0")])
    assert ok and why == ""
    ok, why = core.voice_health([core.parse_container_state("voice-agent", "restarting|true|3|1")])
    assert not ok and "voice-agent crash-looping" in why and "3 restarts" in why
    ok, why = core.voice_health([core.parse_container_state("voice-agent", "")])     # no container
    assert not ok and "not created" in why
    ok, why = core.voice_health([core.parse_container_state("voice-agent", "running|false|2|0")])  # restarted before
    assert not ok and "crash-looping" in why


def test_off_again_stops_them_but_never_mid_call(env):
    u, app, r, published = env
    _switch(app)
    u.reconcile_voice()
    _switch(app, on=False)
    con = sqlite3.connect(app / "data-run" / "leadbot.sqlite3")
    con.execute("CREATE TABLE voice_calls(id INTEGER PRIMARY KEY, state TEXT, started_at TEXT)")
    con.execute("INSERT INTO voice_calls(state, started_at) VALUES ('in_call', ?)",
                ((NOW - timedelta(minutes=2)).strftime("%Y-%m-%d %H:%M:%S"),))
    con.commit()
    con.close()
    r.calls.clear()
    assert u.reconcile_voice() == "voice: an AI call is in progress (stop after it)" and _verbs(r) == []
    con = sqlite3.connect(app / "data-run" / "leadbot.sqlite3")
    con.execute("UPDATE voice_calls SET state='done'")
    con.commit()
    con.close()
    assert u.reconcile_voice() == "voice: off (stopped voice)"
    assert _verbs(r) == ["stop", "rm"] and r.running == set() and u.st["voice"]["up"] is None


def test_waits_for_a_quiet_window_to_build(env):
    u, app, r, published = env
    _switch(app)
    con = sqlite3.connect(app / "data-run" / "leadbot.sqlite3")
    con.execute("INSERT INTO messages(status) VALUES ('sending')")
    con.commit()
    con.close()
    assert u.reconcile_voice() == "voice: build waiting (1 form(s) mid-send)" and _verbs(r) == []


def test_a_failed_build_is_not_retried_every_tick_and_never_fails_a_release(env):
    u, app, r, published = env
    _switch(app)
    r.fail_build = True
    assert u.reconcile_voice() == "voice: build failed for release-20261216-2200"
    assert "abc123" not in u.st["voice"]["error"]                                     # redacted
    assert any(ev["result"] == "voice build failed" for ev in published)
    assert u.st["deployed"] == "release-20261216-2200" and not u.st["failed"]          # the release stands
    r.calls.clear()
    assert u.reconcile_voice().startswith("voice: build failed for release-20261216-2200 (next try")
    assert "build" not in _verbs(r)
    u.clock = lambda: NOW + timedelta(hours=7)
    r.fail_build = False
    assert u.reconcile_voice().startswith("voice: voice up")


def test_twilio_transport_starts_the_relay_without_a_build(env):
    u, app, r, published = env
    _switch(app, transport="twilio")
    assert u.reconcile_voice().startswith("voice: voice-twilio up")
    assert "build" not in _verbs(r) and r.running == {"voice-relay"}


def test_the_deploy_never_includes_voice_and_reconcile_skips_a_deploy_tick(env):
    u, app, r, published = env
    assert "voice" not in u.compose and "voice-twilio" not in u.compose               # main up / health / roll back
    _switch(app)
    u.fetch = lambda: True
    u.process_requests = lambda: 0
    seen = []
    u.reconcile_voice = lambda: seen.append(1) or "voice: x"
    u.maybe_deploy = lambda: "deployed release-20261217-0900"
    u.tick()
    assert seen == []                                                                 # not in a deploy's tick
    u.maybe_deploy = lambda: "nothing to deploy"
    u.tick()
    assert seen == [1]


def test_an_error_in_voice_never_breaks_the_tick(env):
    u, app, r, published = env
    _switch(app)
    u.r.run = lambda *a, **k: (_ for _ in ()).throw(OSError("docker gone"))
    assert u.reconcile_voice().startswith("voice: error OSError")


def test_firewall_and_listening_diag_builtins():
    cmds = core.parse_request("firewall\nlistening\n")
    assert [c.argv([]) for c in cmds] == [["ufw", "status", "verbose"], ["ss", "-lntup"]]      # TCP 5062 too
    with pytest.raises(core.RequestRejected):
        core.parse_request("firewall --off\n")


def test_compose_and_images_say_so():
    comp = (ROOT / "docker-compose.yml").read_text()
    assert "the updater never starts them" not in comp and "reconcile_voice" in comp
    assert "HF_HOME: /data/voice-cache/hf" in comp                                    # models kept across rebuilds
    for f in ("Dockerfile.agent", "Dockerfile.asterisk"):
        assert "LABEL com.constfix.voice=1" in (ROOT / "deploy" / "voice" / f).read_text()
    assert "rtp_keepalive=1" in (ROOT / "deploy" / "voice" / "asterisk" / "pjsip.conf.tmpl").read_text()


def test_new_keys_on_the_settings_page_restart_the_voice_services(env):
    import os
    u, app, r, published = env
    keys = app / "data-run" / "secrets.env"
    keys.write_text("SIP_SERVER=sip.telnyx.com\n")
    _switch(app)
    assert u.reconcile_voice().startswith("voice: voice up (")
    r.calls.clear()
    assert u.reconcile_voice() == "voice: voice up" and _verbs(r) == []
    os.utime(keys, (keys.stat().st_atime, keys.stat().st_mtime + 60))                # Ray saved the Telnyx keys
    assert u.reconcile_voice() == "voice: voice restarted for new keys"
    restart = next(c for c in r.calls if "restart" in c)
    assert restart[-3:] == ["restart", "asterisk", "voice-agent"]
    r.calls.clear()
    assert u.reconcile_voice() == "voice: voice up" and r.calls and "restart" not in sum(r.calls, [])
    assert "SIP_SERVER" not in str(u.st.d)                                           # the file is never read


def test_not_enough_disk_no_build(env, monkeypatch):
    import collections
    u, app, r, published = env
    _switch(app)
    monkeypatch.setattr(upd.shutil, "disk_usage", lambda p: collections.namedtuple("D", "total used free")(
        100 * 1024 ** 3, 98 * 1024 ** 3, 2 * 1024 ** 3))
    assert "GB free disk" in u.reconcile_voice() and "build" not in _verbs(r)



# ---------------------------------------------------------------- REVIEW1 (V1-V4, N1-N4)
def _in_call(app, state="in_call"):
    con = sqlite3.connect(app / "data-run" / "leadbot.sqlite3")
    con.execute("CREATE TABLE IF NOT EXISTS voice_calls(id INTEGER PRIMARY KEY, state TEXT, started_at TEXT)")
    con.execute("DELETE FROM voice_calls")
    if state:
        con.execute("INSERT INTO voice_calls(state, started_at) VALUES (?,?)",
                    (state, (NOW - timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M:%S")))
    con.commit()
    con.close()


def test_v1_a_build_timeout_is_a_failed_build_with_the_6h_wait(env):
    import subprocess
    u, app, r, published = env
    _switch(app)

    def hang(argv, kw):
        raise subprocess.TimeoutExpired(argv, kw["timeout"])
    r.on_build = hang
    assert u.reconcile_voice() == "voice: build failed for release-20261216-2200"
    assert u.st["voice"]["failed_for"] == "release-20261216-2200" and "TimeoutExpired" in u.st["voice"]["error"]
    assert r.timeouts["build"] == u.VOICE_BUILD_TIMEOUT <= 1500                       # build + prune + up < 45 min
    assert u.VOICE_BUILD_TIMEOUT + 300 + 600 < 45 * 60
    r.calls.clear()
    assert u.reconcile_voice().startswith("voice: build failed for release-20261216-2200 (next try")
    assert "build" not in _verbs(r)                                                    # no build on every tick


def test_v1_no_build_starts_while_a_release_waits_to_deploy(env):
    u, app, r, published = env
    _switch(app)
    u.tags = lambda: ["release-20261216-2200", "release-20261216-2300"]               # a newer one waits
    assert u.reconcile_voice() == "voice: release release-20261216-2300 is waiting to deploy - build after it"
    assert "build" not in _verbs(r)
    u.tags = lambda: ["release-20261216-2200"]
    u.st["pending"] = "release-20261216-2300"                                         # or is already pending
    assert u.reconcile_voice() == "voice: release release-20261216-2300 is waiting to deploy - build after it"


def test_v2_uncached_builds_only_at_night_cached_ones_in_the_day(env):
    u, app, r, published = env
    (app / "requirements.txt").write_text("httpx\n")
    _switch(app)
    u.clock = lambda: datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)              # midday London
    assert u.reconcile_voice() == "voice: first / uncached build waits for the night (21:00-07:00 London)"
    assert "build" not in _verbs(r)
    u.clock = lambda: datetime(2026, 12, 17, 23, 30, tzinfo=timezone.utc)             # night: the first build
    assert u.reconcile_voice().startswith("voice: voice up (release-20261216-2200)")
    u.st["deployed"] = "release-20261218-1000"                                        # next release, by day:
    u.clock = lambda: datetime(2026, 12, 18, 11, 0, tzinfo=timezone.utc)              # only code changed -> cached
    assert u.reconcile_voice().startswith("voice: voice up (release-20261218-1000)")
    u.st["deployed"] = "release-20261219-1000"
    (app / "requirements.txt").write_text("httpx\nnumpy\n")                          # heavy layers changed
    r.calls.clear()
    assert u.reconcile_voice() == "voice: first / uncached build waits for the night (21:00-07:00 London)"
    assert "build" not in _verbs(r) and u.st["voice"]["started_for"] == "release-20261218-1000"   # old ones run on
    assert u._night() is False
    u.clock = lambda: datetime(2026, 7, 1, 20, 30, tzinfo=timezone.utc)               # 21:30 BST: night
    assert u._night() is True


def test_v3_a_call_that_starts_during_the_build_defers_the_up(env):
    u, app, r, published = env
    _switch(app)
    r.on_build = lambda argv, kw: _in_call(app)                                       # Ray's test call starts
    assert u.reconcile_voice() == ("voice: built for release-20261216-2200, start later "
                                   "(an AI call is in progress)")
    assert "up" not in _verbs(r) and u.st["voice"]["built_for"] == "release-20261216-2200"
    assert u.st["voice"].get("started_for") is None
    _in_call(app, state=None)                                                         # the call ended
    r.calls.clear()
    assert u.reconcile_voice() == "voice: voice up (release-20261216-2200)"
    assert "build" not in _verbs(r) and "up" in _verbs(r)                             # started, not rebuilt


def test_v4_a_failed_up_is_retried_until_the_built_release_runs(env):
    u, app, r, published = env
    _switch(app)
    assert u.reconcile_voice().startswith("voice: voice up (release-20261216-2200)")
    u.st["deployed"] = "release-20261217-0900"
    r.fail_up = True
    assert u.reconcile_voice() == "voice: voice start failed (retried next tick)"
    assert u.st["voice"]["built_for"] == "release-20261217-0900"
    assert u.st["voice"]["started_for"] == "release-20261216-2200"                    # still the old containers
    r.fail_up, r.calls = False, []
    assert u.reconcile_voice() == "voice: voice up (release-20261217-0900)"           # not 'up' while stale
    assert "build" not in _verbs(r) and "up" in _verbs(r)
    r.calls.clear()
    assert u.reconcile_voice() == "voice: voice up" and _verbs(r) == []


def test_n1_odd_state_or_file_never_escapes(env):
    u, app, r, published = env
    u.st["voice"] = ["not", "a", "dict"]                                              # hand-edited state.json
    (app / "config" / "limits.yaml").write_bytes(b"voice:\n  enabled: true\xff\xfe\n")
    assert u.reconcile_voice().startswith("voice:")                                   # no exception
    assert isinstance(u.st["voice"], dict)


def test_n3_dockerignore_keeps_the_bots_data_out_of_any_build():
    ign = (ROOT / ".dockerignore").read_text().split()
    assert "data-run/" in ign and ".git/" in ign and "*.env" in ign
    for f in ("Dockerfile", "deploy/voice/Dockerfile.agent"):                         # nothing they COPY is ignored
        for line in (ROOT / f).read_text().splitlines():
            if line.startswith("COPY "):
                src = line.split()[1]
                assert not any(src.startswith(x.rstrip("/")) for x in ("data-run", ".git")), (f, src)


class _Run:
    def __init__(self, rc=0, out=b""):
        self.rc, self.out, self.calls = rc, out, []

    def run(self, argv, **kw):
        self.calls.append(argv)
        rc, out = self.rc, self.out

        class P:
            returncode = rc
            stdout = out
        return P()


def _pair(d, core_src="X = 1\n", upd_src="Y = 2\n"):
    d.mkdir(parents=True, exist_ok=True)
    (d / "core.py").write_text(core_src)
    (d / "updater.py").write_text(upd_src)


def test_n4_self_update_checks_the_new_pair_imports_then_swaps(tmp_path):
    here, stage = tmp_path / "opt", tmp_path / "stage"
    _pair(here, "OLD_CORE = 1\n", "OLD_UPD = 1\n")
    _pair(stage / "deploy" / "updater", "NEW_CORE = 1\n", "NEW_UPD = 1\n")
    cfg = dict(upd.DEFAULTS, UPDATER_STATE_DIR=str(tmp_path / "state"), UPDATER_APP_DIR=str(tmp_path / "app"))
    bad = upd.Updater(cfg, runner=_Run(rc=1, out=b"SyntaxError: invalid syntax"), clock=lambda: NOW)
    assert bad.self_update(stage, here) == "updater: kept the old one (new one does not import)"
    assert (here / "core.py").read_text() == "OLD_CORE = 1\n" and (here / "updater.py").read_text() == "OLD_UPD = 1\n"
    assert bad.st["self_update"]["ok"] is False and "SyntaxError" in bad.st["self_update"]["why"]
    ok = upd.Updater(cfg, runner=_Run(rc=0), clock=lambda: NOW)
    assert ok.self_update(stage, here) == "updater: updated"
    assert (here / "core.py").read_text() == "NEW_CORE = 1\n" and (here / "updater.py").read_text() == "NEW_UPD = 1\n"
    check = ok.r.calls[0]
    assert check[0] == sys.executable and check[1] == "-I" and "import core, updater" in check[3]
    assert not list(here.glob(".*.new"))                                              # no temp files left
    assert ok.self_update(stage, here) == "updater: unchanged"


def test_n4_the_real_pair_passes_the_import_check():
    import subprocess
    p = subprocess.run([sys.executable, "-I", "-c",
                        "import sys; sys.path.insert(0, sys.argv[1]); import core, updater; "
                        "assert hasattr(updater, 'Updater') and hasattr(updater, 'main') and "
                        "hasattr(core, 'select_release')", str(UPD)], capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr


def test_r3_a_pending_release_that_failed_never_holds_voice(env):
    u, app, r, published = env
    _switch(app)
    u.tags = lambda: ["release-20261216-2200", "release-20261216-2300"]
    u.st["pending"], u.st["failed"] = "release-20261216-2300", ["release-20261216-2300"]   # it failed re-staging
    assert u.reconcile_voice().startswith("voice: voice up (release-20261216-2200)")     # not 'waiting'


def test_r3_failed_staging_clears_pending(env):
    u, app, r, published = env
    u.st["pending"] = "release-20261216-2300"
    u.tags = lambda: ["release-20261216-2200", "release-20261216-2300"]
    u.tag_ok = lambda tag: (True, "ok")

    def broken(tag):
        raise RuntimeError("docker build exit 1")
    u.build = broken
    assert u.maybe_deploy() == "build failed release-20261216-2300"                     # staging dir was gone
    assert u.st["pending"] is None and "release-20261216-2300" in u.st["failed"]


def test_r3_an_unreadable_release_list_still_holds_voice_and_says_so(env):
    u, app, r, published = env
    _switch(app)

    def gone():
        raise OSError("git ls-remote failed")
    u.tags = gone
    assert u.reconcile_voice() == "voice: the release list could not be read - build later"
