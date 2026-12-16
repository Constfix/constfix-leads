"""B4 16 Dec (lead): the AI-call services follow git, not the server's config.env - the server updater starts the
'voice' compose profile only while the DEPLOYED config/limits.yaml has voice.enabled true (builds its images once per
release, low priority, in a quiet window; --no-deps: the bot itself is never touched) and stops it when false. Never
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
        self.calls, self.running, self.fail_build = [], set(), False

    def run(self, argv, **kw):
        self.calls.append(argv)
        out, rc = b"", 0
        if "ps" in argv and "-q" in argv:
            svcs = argv[argv.index("-q") + 1:]
            out = b"cid1\n" if any(s in self.running for s in svcs) else b""
        elif "build" in argv:
            rc = 1 if self.fail_build else 0
            out = b"pip error token=abc123" if self.fail_build else b""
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
    return [next((v for v in ("build", "up", "stop", "rm", "prune") if v in c), None) for c in r.calls
            if not ("ps" in c and "-q" in c)]


def test_off_in_git_nothing_built_or_started(env):
    u, app, r, published = env
    assert u.reconcile_voice() == "voice: off"
    assert _verbs(r) == [] and published == []


def test_on_builds_once_per_release_low_priority_then_starts_without_touching_the_bot(env):
    u, app, r, published = env
    _switch(app)
    assert u.reconcile_voice() == "voice: voice up (release-20261216-2200)"
    build = next(c for c in r.calls if "build" in c)
    assert build[:3] == ["nice", "-n", "19"] and build[-3:] == ["build", "asterisk", "voice-agent"]
    assert "--profile" in build and build[build.index("--profile") + 1] == "voice"
    up = next(c for c in r.calls if "up" in c)
    assert up[-5:] == ["-d", "--no-deps", "--no-build", "asterisk", "voice-agent"]          # never the bot
    assert ["docker", "image", "prune", "-f", "--filter", "label=com.constfix.voice=1"] in r.calls
    assert u.st["voice"]["built_for"] == "release-20261216-2200" and u.st["voice"]["up"] == "voice"
    assert {"result": "voice voice up", "tag": "release-20261216-2200"} in published
    r.calls.clear()
    assert u.reconcile_voice() == "voice: voice up" and _verbs(r) == []                     # nothing to do
    u.st["deployed"] = "release-20261217-0900"                                              # a new release
    assert u.reconcile_voice().startswith("voice: voice up (release-20261217-0900)")
    assert "build" in _verbs(r)                                                              # its code rebuilt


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
    assert u.reconcile_voice().startswith("voice: waiting (1 form(s) mid-send)") and _verbs(r) == []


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
    assert [c.argv([]) for c in cmds] == [["ufw", "status", "verbose"], ["ss", "-lnup"]]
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
