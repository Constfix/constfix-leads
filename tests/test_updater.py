"""Server updater (deploy/updater): tag selection, quiet window, health/rollback decision, diagnostics allowlist,
redaction, and the deploy flow with a fake runner (no docker, git or network)."""
from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

UPD = Path(__file__).resolve().parents[1] / "deploy" / "updater"
sys.path.insert(0, str(UPD))


def _load(name):
    modname = "core" if name == "core" else f"cfl_updater_{name}"     # updater.py does 'import core'
    if modname in sys.modules and name == "core":
        return sys.modules[modname]
    spec = importlib.util.spec_from_file_location(modname, UPD / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[modname] = mod
    spec.loader.exec_module(mod)
    return mod


core = _load("core")
upd = _load("updater")
NOW = datetime(2026, 12, 15, 18, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------- tags
def test_select_release_newest_not_failed_never_back():
    tags = ["release-20261215-1700", "release-20261215-1830", "release-20261215-1830-2", "v1", "release-2026-bad",
            "release-20261340-0000"]
    assert core.select_release(tags, None) == "release-20261215-1830-2"
    assert core.select_release(tags, None, {"release-20261215-1830-2"}) == "release-20261215-1830"
    assert core.select_release(tags, "release-20261215-1830-2") is None            # nothing newer
    assert core.select_release(tags, "release-20261215-1830", {"release-20261215-1830-2"}) is None   # never older
    assert core.select_release(["release-20261215-1700"], "release-20261216-0900") is None
    assert core.select_release([], None) is None


def test_parse_tag_message():
    m = core.parse_tag_message("Proof you can read\narea: forms\n\nEach form's Proof now opens on a close-up.\n"
                               "-----BEGIN SSH SIGNATURE-----\nabc\n-----END SSH SIGNATURE-----\n")
    assert m["title"] == "Proof you can read" and m["area"] == "forms"
    assert "close-up" in m["text"] and "SIGNATURE" not in m["text"]
    assert core.parse_tag_message("")["title"] == "Update"
    assert core.parse_tag_message("x\narea: nonsense")["area"] == "other"


# ---------------------------------------------------------------- quiet window
def _db(tmp_path, rows=(), sending=0):
    p = tmp_path / "leadbot.sqlite3"
    con = sqlite3.connect(p)
    con.executescript("CREATE TABLE messages(id INTEGER PRIMARY KEY, status TEXT);"
                      "CREATE TABLE events(id INTEGER PRIMARY KEY, ts TEXT, type TEXT, data TEXT);")
    for _ in range(sending):
        con.execute("INSERT INTO messages(status) VALUES ('sending')")
    con.execute("INSERT INTO messages(status) VALUES ('sent')")
    for ts, typ in rows:
        con.execute("INSERT INTO events(ts, type) VALUES (?,?)", (ts.strftime("%Y-%m-%d %H:%M:%S"), typ))
    con.commit()
    con.close()
    return str(p)


def test_quiet_status(tmp_path):
    assert core.quiet_status(_db(tmp_path), NOW) == (True, "quiet")


def test_not_quiet_when_form_mid_send(tmp_path):
    ok, why = core.quiet_status(_db(tmp_path, sending=1), NOW)
    assert not ok and "mid-send" in why


@pytest.mark.parametrize("minutes_ago,typ,quiet", [(5, "assist_open", False), (14, "assist_input", False),
                                                    (20, "assist_open", True), (3, "regfinish_open", False),
                                                    (3, "form_sent", True)])
def test_not_quiet_when_ray_active(tmp_path, minutes_ago, typ, quiet):
    db = _db(tmp_path, rows=[(NOW - timedelta(minutes=minutes_ago), typ)])
    ok, why = core.quiet_status(db, NOW, 15, ("assist", "regfinish"))
    assert ok is quiet, why


def test_unreadable_db_is_never_quiet(tmp_path):
    ok, why = core.quiet_status(str(tmp_path / "missing.sqlite3"), NOW)
    assert not ok


def test_quiet_check_is_read_only(tmp_path):
    db = _db(tmp_path)
    con = core.open_ro(db)
    with pytest.raises(sqlite3.OperationalError):
        con.execute("INSERT INTO messages(status) VALUES ('x')")
    con.close()


def test_started_since(tmp_path):
    db = _db(tmp_path, rows=[(NOW + timedelta(seconds=30), "started")])
    assert core.started_since(db, NOW) and not core.started_since(db, NOW + timedelta(minutes=5))


# ---------------------------------------------------------------- health / rollback decision
def O(**kw):
    base = dict(elapsed_s=130, running=True, restarts=0, started_event=True, tracebacks=[], healthz=True)
    base.update(kw)
    return core.Observation(**base)


@pytest.mark.parametrize("obs,verdict", [
    (O(), "ok"),
    (O(elapsed_s=40), "wait"),
    (O(running=False), "fail"),
    (O(restarts=1), "fail"),
    (O(tracebacks=["KeyError: 'x'"]), "fail"),
    (O(healthz=False, elapsed_s=30), "wait"),
    (O(healthz=False, elapsed_s=70), "fail"),
    (O(healthz=None), "ok"),
    (O(started_event=False, elapsed_s=100), "wait"),
    (O(started_event=False, elapsed_s=250), "fail"),
])
def test_health_decision(obs, verdict):
    assert core.health_decision(obs)[0] == verdict


def test_traceback_errors_compose_prefix_and_benign():
    logs = ("leadbot-1  | Traceback (most recent call last):\n"
            "leadbot-1  |   File \"/app/x.py\", line 3, in f\n"
            "leadbot-1  | KeyError: 'leadbot.finder'\n"
            "leadbot-1  | 2026 WARNING assist failed\n"
            "leadbot-1  | Traceback (most recent call last):\n"
            "leadbot-1  |   File \"/app/a.py\", line 1\n"
            "leadbot-1  | leadbot.assist.session.AssistError: I can't see the CAPTCHA\n")
    assert core.traceback_errors(logs, "AssistError") == ["KeyError: 'leadbot.finder'"]
    assert len(core.traceback_errors(logs)) == 2


# ---------------------------------------------------------------- diagnostics allowlist
def test_parse_request_allowed():
    cmds = core.parse_request("""
        # comment
        leadbot tools.forms_rate --hours 3
        docker compose exec -T leadbot python -m leadbot.forms.proof_audit --days 2
        leadbot ops smoke --quick
        leadbot audit all
        leadbot tools.reject_sample --reason pecr --n 25 --ch --ch-max=150
        logs leadbot --since 2h --tail 800 --grep assist|captcha
        docker compose logs --no-color webapp --since 30m
        sql: SELECT status, COUNT(*) FROM messages WHERE channel='form' GROUP BY status;
        shot 143
        ps
        status
    """)
    kinds = [c.kind for c in cmds]
    assert kinds == ["module", "module", "module", "module", "module", "logs", "logs", "sql", "shot", "builtin",
                     "builtin"]
    compose = ["docker", "compose"]
    assert cmds[1].argv(compose)[-3:] == ["leadbot.forms.proof_audit", "--days", "2"]
    assert cmds[4].args == ["tools.reject_sample", "--reason", "pecr", "--n", "25", "--ch", "--ch-max", "150"]
    assert cmds[5].argv(compose) == ["docker", "compose", "logs", "--no-color", "--since", "2h", "--tail", "800",
                                     "leadbot"] and cmds[5].text == "assist|captcha"
    assert cmds[7].text.startswith("SELECT status")


def test_requeue_fixed_dry_run_is_allowed():
    cmds = core.parse_request("leadbot forms.requeue_fixed\nleadbot forms.requeue_fixed --days 3")
    assert [c.args for c in cmds] == [["forms.requeue_fixed"], ["forms.requeue_fixed", "--days", "3"]]
    assert cmds[1].argv(["docker", "compose"])[-4:] == ["python", "-m", "leadbot.forms.requeue_fixed", "--days"] or \
        cmds[1].argv(["docker", "compose"])[-3:] == ["leadbot.forms.requeue_fixed", "--days", "3"]


@pytest.mark.parametrize("line", [
    "leadbot checker.recheck --apply",
    "leadbot checker.email_cleanup --apply",
    "leadbot forms.captcha_audit --apply",
    "leadbot forms.captcha_audit --fetch 10",
    "leadbot forms.requeue_fixed --apply",                    # dry run only from diagnostics
    "leadbot forms.requeue_fixed --days 30",
    "leadbot tools.reject_sample --db /data/leadbot.sqlite3",
    "leadbot main run",
    "leadbot bounces --rescan-days 2",
    "leadbot tools.forms_rate --hours 999",
    "leadbot tools.reject_sample --ch-max 5000",
    "leadbot ops smoke; rm -rf /",
    "leadbot ops smoke && cat .env",
    "logs leadbot --since 30m $(cat /etc/passwd)",
    "cat /docker/constfix-leads/data-run/secrets.env",
    "docker compose exec -T leadbot sh -c env",
    "docker compose exec -T leadbot cat /data/secrets.env",
    "logs postgres",
    "logs leadbot --since 999h",
    "logs leadbot --tail 99999",
    "sql: UPDATE messages SET status='x'",
    "sql: SELECT 1; DELETE FROM firms",
    "sql: PRAGMA table_info(messages)",
    "sql: SELECT * FROM firms WHERE 1 ATTACH",
    "sql: DELETE FROM firms",
    "shot ../../etc/passwd",
    "status now",
    "leadbot ops smoke --quick --quick=1",
])
def test_parse_request_rejects(line):
    with pytest.raises(core.RequestRejected):
        core.parse_request(line)


def test_one_bad_line_rejects_the_whole_request():
    with pytest.raises(core.RequestRejected):
        core.parse_request("ps\nleadbot tools.forms_rate --hours 3\nrm -rf /\n")


def test_empty_and_too_long_requests():
    with pytest.raises(core.RequestRejected):
        core.parse_request("# nothing\n\n")
    with pytest.raises(core.RequestRejected):
        core.parse_request("ps\n" * (core.MAX_LINES + 1))


def test_request_id():
    assert core.request_id("diag/requests/20261215-1800-forms.sh") == "20261215-1800-forms"
    assert core.request_id("../x.sh") is None and core.request_id("a b.sh") is None and core.request_id("x.py") is None


# ---------------------------------------------------------------- redaction
def test_redact():
    s = core.redact("bot token 1234567890:AAH3k-abcdefghijklmnopqrstuvwxyz0123 x\n"
                    "TELEGRAM_TOKEN=abc123secret\npassword: hunter2\nAuthorization: Bearer abcdef1234567890xyz\n"
                    "app password abcd efgh ijkl mnop\nghp_abcdefghijklmnopqrstuvwxyz0123\n"
                    "-----BEGIN OPENSSH PRIVATE KEY-----\nAAAA\n-----END OPENSSH PRIVATE KEY-----\n")
    for secret in ("AAH3k", "abc123secret", "hunter2", "abcdef1234567890xyz", "abcd efgh", "ghp_abc", "AAAA"):
        assert secret not in s, secret


def test_voice_services_are_loggable():
    # B6 16 Dec: the crash-looping voice-agent (and asterisk) must be readable via `logs`
    for svc in ("voice-agent", "asterisk"):
        assert svc in core.SERVICES
        c = core.parse_request(f"logs {svc} --tail 200")[0]
        assert c.argv(["docker", "compose"])[-3:] == ["--tail", "200", svc]
    for refused in ("logs voice-relay", "logs voice"):           # only the two SIP-profile containers
        with pytest.raises(core.RequestRejected):
            core.parse_request(refused)


def test_redact_phone_numbers_in_voice_logs():
    # a called number is never logged (voice/calls.py); httpx's INFO request log of the ARI originate URL and
    # Asterisk channel names would otherwise carry it to the diag result
    lines = "\n".join([
        'HTTP Request: POST http://127.0.0.1:18088/ari/channels?'
        'endpoint=PJSIP/%2B447700900123@switchboard&callerId=%2B442081234567 "HTTP/1.1 200 OK"',
        'Dial PJSIP/+447700900123@switchboard', 'callerId 07700900123', 'intl00 00447700900123'])
    out = core.redact(lines)
    for num in ("447700900123", "442081234567", "07700900123", "00447700900123", "2081234567"):
        assert num not in out, num
    assert "<phone>" in out
    # the crash traceback the lead needs is untouched: line numbers, ports, codes, dates, 8-digit company numbers
    keep = core.redact('File "/app/leadbot/voice/agent.py", line 318\n'
                       'ARI 127.0.0.1:18088 HTTP 503 company 08123456 at 2026-12-17 01:35:02\n')
    for t in ("line 318", "127.0.0.1:18088", "HTTP 503", "08123456", "2026-12-17 01:35:02"):
        assert t in keep, t


# ---------------------------------------------------------------- deploy flow (fake runner)
class FakeRunner:
    def __init__(self):
        self.calls = []

    def run(self, argv, **kw):
        self.calls.append(argv)

        class P:
            returncode = 0
            stdout = b""
        return P()

    def out(self, argv, **kw):
        self.calls.append(argv)
        if argv[:2] == ["git", "tag"] and "-l" in argv and "--format=%(contents)" in argv:
            return "New thing\narea: forms\nIt does X.\n"
        if argv[:3] == ["git", "tag", "-l"]:
            return "release-20261215-1800\nrelease-20261215-1700\n"
        if argv[:2] == ["git", "cat-file"]:
            return "tag\n"
        if argv[:2] == ["git", "rev-list"]:
            return "abcdef1234567890\n"
        return ""


@pytest.fixture
def env(tmp_path):
    app = tmp_path / "app"
    (app / "data-run").mkdir(parents=True)
    (app / "data-run" / "secrets.env").write_text("TOKEN=keep")
    (app / ".env").write_text("DRY_RUN=0")
    (app / "leadbot").mkdir()
    (app / "leadbot" / "main.py").write_text("old")
    _db(app / "data-run")
    cfg = dict(upd.DEFAULTS, UPDATER_APP_DIR=str(app), UPDATER_STATE_DIR=str(tmp_path / "state"),
               UPDATER_SRC_DIR=str(tmp_path / "src"), UPDATER_DIAG_DIR=str(tmp_path / "diag"),
               UPDATER_PROFILES="")
    u = upd.Updater(cfg, runner=FakeRunner(), sleep=lambda s: None, clock=lambda: NOW)
    published = []
    u.publish_status = lambda ev: published.append(ev)
    u.changelog = lambda msg: published.append({"changelog": msg["title"]})
    u.up = lambda: None

    def fake_build(tag):
        stage = u.state_dir / "staging" / tag
        (stage / "leadbot").mkdir(parents=True, exist_ok=True)
        (stage / "leadbot" / "main.py").write_text("new")
        (stage / "data-run").mkdir(exist_ok=True)
        (stage / "data-run" / "secrets.env").write_text("TOKEN=overwritten")
        (stage / ".env").write_text("DRY_RUN=1")
        return stage
    u.build = fake_build
    u.precheck = lambda tag: (True, "precheck ok")
    return u, app, published


def test_deploy_ok(env):
    u, app, published = env
    u.health = lambda t0: (True, "healthy")
    assert u.maybe_deploy() == "deployed release-20261215-1800"
    assert (app / "leadbot" / "main.py").read_text() == "new"
    assert (app / "data-run" / "secrets.env").read_text() == "TOKEN=keep"          # never touched
    assert (app / ".env").read_text() == "DRY_RUN=0"
    assert u.st["deployed"] == "release-20261215-1800" and not u.st["pending"]
    assert {"changelog": "New thing"} in published
    assert u.maybe_deploy() == "nothing to deploy"


def test_deploy_waits_for_quiet_then_goes(env, tmp_path):
    u, app, published = env
    con = sqlite3.connect(app / "data-run" / "leadbot.sqlite3")
    con.execute("INSERT INTO events(ts, type) VALUES (?, 'assist_open')",
                ((NOW - timedelta(minutes=3)).strftime("%Y-%m-%d %H:%M:%S"),))
    con.commit()
    con.close()
    u.health = lambda t0: (True, "healthy")
    r = u.maybe_deploy()
    assert r.startswith("waiting: Ray active") and u.st["pending"] == "release-20261215-1800"
    assert (app / "leadbot" / "main.py").read_text() == "old"                         # nothing switched
    u.clock = lambda: NOW + timedelta(minutes=20)
    assert u.maybe_deploy() == "deployed release-20261215-1800"


def test_failed_health_rolls_back_and_never_retries(env):
    u, app, published = env
    u.health = lambda t0: (False, "error after start: KeyError: 'x'") if not getattr(u, "_rolled", False) else (True, "ok")
    real_restore = u.restore

    def restore(snap):
        u._rolled = True
        real_restore(snap)
    u.restore = restore
    r = u.maybe_deploy()
    assert r.startswith("rolled back release-20261215-1800")
    assert (app / "leadbot" / "main.py").read_text() == "old"                         # code restored
    assert (app / "data-run" / "secrets.env").read_text() == "TOKEN=keep"
    assert "release-20261215-1800" in u.st["failed"]
    assert any(ev.get("result") == "rolled back" for ev in published)
    # the image tags were swapped back
    assert ["docker", "image", "tag", "constfix-leads:rollback", "constfix-leads:latest"] in u.r.calls
    # the failed tag is skipped; the older one isn't deployed either (never go back)... unless nothing was deployed
    assert core.select_release(u.tags(), u.st["deployed"], u.st["failed"]) == "release-20261215-1700"


def test_precheck_failure_marks_failed_without_switching(env):
    u, app, published = env
    u.precheck = lambda tag: (False, "SYNTAX leadbot/x.py:3 invalid syntax")
    assert u.maybe_deploy().startswith("precheck failed")
    assert (app / "leadbot" / "main.py").read_text() == "old"
    assert "release-20261215-1800" in u.st["failed"]


def test_unannotated_tag_refused(env):
    u, app, published = env
    orig = u.r.out
    u.r.out = lambda argv, **kw: "commit\n" if argv[:2] == ["git", "cat-file"] else orig(argv, **kw)
    assert u.maybe_deploy().startswith("refused")


def test_run_request_rejects_and_sql(env, tmp_path):
    u, app, published = env
    res = tmp_path / "res"
    res.mkdir()
    out = u.run_request("r1", "rm -rf /", res)
    assert "REJECTED" in out
    out = u.run_request("r2", "sql: SELECT status, COUNT(*) n FROM messages GROUP BY status", res)
    assert "sending" not in out and "sent\t1" in out
    out = u.run_request("r3", "status", res)
    assert json.loads(out.split("$ status\n", 1)[1])["failed"] == []
