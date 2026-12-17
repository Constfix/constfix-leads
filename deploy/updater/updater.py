#!/usr/bin/env python3
"""ConstFix Leads server updater: run by a systemd timer every 2 minutes as root (stdlib only).

Each tick:
  1. git fetch the private repo with the READ-ONLY deploy key (bare mirror in UPDATER_SRC_DIR)
  2. diagnostics: new diag/requests/<id>.sh on the request branch -> allowlisted read-only commands only ->
     redacted output pushed to branch 'diag-results' with the SECOND deploy key (used for nothing else)
  3. deploy: newest annotated tag release-YYYYMMDD-HHMM newer than the deployed one ->
       build image constfix-leads:<tag>, pre-check it against a COPY of the database (imports, config, migrations)
       -> wait for a quiet window (no form mid-send, no CAPTCHA/assist activity for 15 min)
       -> snapshot code + DB copy -> copy the code in (never data-run/, .env, secrets) -> compose up -d
       -> health check for 2 minutes -> ok: What's new entry | fail: automatic roll back + reason recorded
  4. AI calls (reconcile_voice, every tick but never in a deploy's tick): the DEPLOYED config/limits.yaml decides -
     voice.enabled true -> compose profile 'voice' (or 'voice-twilio'): images built once per release (never while a
     release waits, an uncached build only at night, a failure or timeout retried after 6 h), then started with
     --no-deps whenever the running containers are not from the built release (never mid-call); false -> stopped.
     Not part of the health check / roll back.
  5. self_update: the release's own updater replaces this one only after the new pair imports cleanly in a separate
     process (atomic swap); otherwise the old one stays and deploy.json says why.
Never touches data-run/ except the existing write-changelog.sh entry; never reads .env or secrets.env.

  python3 updater.py tick        normal run (what the timer calls)
  python3 updater.py status      print the state
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402

CONFIG = os.environ.get("UPDATER_CONFIG", "/etc/constfix-updater/config.env")
DEFAULTS = {
    "UPDATER_REPO": "Constfix/constfix-leads",
    "UPDATER_REQUEST_BRANCH": "main",
    "UPDATER_APP_DIR": "/docker/constfix-leads",
    "UPDATER_STATE_DIR": "/var/lib/constfix-updater",
    "UPDATER_SRC_DIR": "/opt/constfix-leads-src",
    "UPDATER_DIAG_DIR": "/opt/constfix-leads-diag",
    "UPDATER_KEY_DIR": "/etc/constfix-updater/keys",
    "UPDATER_IMAGE": "constfix-leads",
    "UPDATER_PROFILES": "webapp webapp-caddy",
    "UPDATER_QUIET_MINUTES": "15",
    "UPDATER_BUSY_EVENTS": "assist,regfinish,registration_session",
    "UPDATER_REQUIRE_SIGNED": "0",
    "UPDATER_BENIGN_TRACE": "AssistError",
    "UPDATER_WAIT_ALERT_HOURS": "2",
    "UPDATER_MAX_REQUESTS": "3",
}
EXCLUDES = ("data-run", ".env", "secrets.env", ".git", "docker-compose.override.yml")
PRECHECK = r"""
import os, sys
bad = []
for root, _, files in os.walk('/app/leadbot'):
    for f in files:
        if f.endswith('.py'):
            p = os.path.join(root, f)
            try:
                compile(open(p, encoding='utf-8').read(), p, 'exec')
            except SyntaxError as e:
                bad.append(f'{p}:{e.lineno} {e.msg}')
if bad:
    print('SYNTAX', *bad[:5], sep='\n'); sys.exit(2)
import leadbot.main as m
m._preimport()
from leadbot.context import build_context
c = build_context()
print('precheck ok: limits', c.limits.sha256[:12], '| firms', c.db.scalar('SELECT COUNT(*) FROM firms'))
"""


def now() -> datetime:
    return datetime.now(timezone.utc)


def stamp() -> str:
    return now().strftime("%Y-%m-%dT%H:%M:%SZ")


def log(msg: str) -> None:
    print(f"{stamp()} {core.redact(msg)}", flush=True)


def load_config(path: str = CONFIG) -> dict:
    cfg = dict(DEFAULTS)
    try:
        for ln in Path(path).read_text().splitlines():
            ln = ln.strip()
            if ln and not ln.startswith("#") and "=" in ln:
                k, v = ln.split("=", 1)
                cfg[k.strip()] = v.strip().strip('"').strip("'")
    except FileNotFoundError:
        pass
    return cfg


class Runner:
    """Every external command goes through here (argv lists only, never a shell)."""

    def run(self, argv: list[str], *, cwd: str | None = None, env: dict | None = None, timeout: int = 600,
            input_bytes: bytes | None = None, check: bool = False) -> subprocess.CompletedProcess:
        e = dict(os.environ)
        e.update(env or {})
        p = subprocess.run(argv, cwd=cwd, env=e, timeout=timeout, input=input_bytes,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if check and p.returncode != 0:
            raise RuntimeError(f"{' '.join(argv[:4])}... exit {p.returncode}: "
                               f"{p.stdout.decode(errors='replace')[-400:]}")
        return p

    def out(self, argv: list[str], **kw) -> str:
        return self.run(argv, **kw).stdout.decode(errors="replace")


class State:
    def __init__(self, path: Path):
        self.path = path
        try:
            self.d = json.loads(path.read_text())
        except (FileNotFoundError, ValueError):
            self.d = {}
        self.d.setdefault("failed", [])
        self.d.setdefault("history", [])

    def __getitem__(self, k):
        return self.d.get(k)

    def __setitem__(self, k, v):
        self.d[k] = v

    def add_history(self, entry: dict) -> None:
        self.d["history"] = (self.d["history"] + [{"at": stamp(), **entry}])[-50:]

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.d, indent=1))
        os.replace(tmp, self.path)


class Updater:
    def __init__(self, cfg: dict, runner: Runner | None = None, sleep=time.sleep, clock=now):
        self.cfg, self.r, self.sleep, self.clock = cfg, runner or Runner(), sleep, clock
        self.app = Path(cfg["UPDATER_APP_DIR"])
        self.state_dir = Path(cfg["UPDATER_STATE_DIR"])
        self.src = cfg["UPDATER_SRC_DIR"]
        self.diag = Path(cfg["UPDATER_DIAG_DIR"])
        self.st = State(self.state_dir / "state.json")
        self.url = f"git@github.com:{cfg['UPDATER_REPO']}.git"
        self.image = cfg["UPDATER_IMAGE"]
        self.db = str(self.app / "data-run" / "leadbot.sqlite3")
        profiles = [p for p in cfg["UPDATER_PROFILES"].split() if p]
        self.compose = ["docker", "compose", "--project-directory", str(self.app)] + \
            [x for p in profiles for x in ("--profile", p)]

    # ------------------------------------------------------------ git
    def _ssh(self, which: str) -> dict:
        key = Path(self.cfg["UPDATER_KEY_DIR"]) / which
        kh = Path(self.cfg["UPDATER_KEY_DIR"]).parent / "known_hosts"
        return {"GIT_SSH_COMMAND": f"ssh -i {key} -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=20 "
                                   f"-o UserKnownHostsFile={kh} -o StrictHostKeyChecking=accept-new",
                "GIT_TERMINAL_PROMPT": "0"}

    def git(self, *args, cwd: str | None = None, key: str = "read", timeout: int = 180, check: bool = True) -> str:
        return self.r.out(["git", *args], cwd=cwd, env=self._ssh(key), timeout=timeout, check=check)

    def fetch(self) -> bool:
        try:
            if not Path(self.src, "HEAD").exists():
                self.git("clone", "--mirror", self.url, self.src, timeout=300)
            else:
                self.git("remote", "update", "--prune", cwd=self.src)
            return True
        except Exception as e:
            log(f"fetch failed: {e}")
            self.st["last_fetch_error"] = str(e)[:300]
            return False

    # ------------------------------------------------------------ diag results branch
    def _diag_repo(self) -> Path:
        d = self.diag
        if not (d / ".git").exists():
            d.mkdir(parents=True, exist_ok=True)
            self.git("init", "-q", cwd=str(d), key="diag")
            self.git("remote", "add", "origin", self.url, cwd=str(d), key="diag", check=False)
            self.git("config", "user.name", "constfix-updater", cwd=str(d), key="diag")
            self.git("config", "user.email", "updater@localhost", cwd=str(d), key="diag")
        has = self.git("ls-remote", "--heads", "origin", "diag-results", cwd=str(d), key="diag", check=False)
        if "diag-results" in has:
            self.git("fetch", "-q", "origin", "diag-results", cwd=str(d), key="diag")
            self.git("checkout", "-q", "-B", "diag-results", "FETCH_HEAD", cwd=str(d), key="diag")
        else:
            self.git("checkout", "-q", "--orphan", "diag-results", cwd=str(d), key="diag", check=False)
            (d / "README.md").write_text("Results of read-only diagnostics and deploy status, pushed by the "
                                         "server updater. Never edit by hand.\n")
        return d

    def _push_diag(self, msg: str) -> None:
        d = str(self.diag)
        self.git("add", "-A", cwd=d, key="diag")
        if self.git("status", "--porcelain", cwd=d, key="diag").strip():
            self.git("commit", "-q", "-m", msg, cwd=d, key="diag")
            self.git("push", "-q", "origin", "HEAD:refs/heads/diag-results", cwd=d, key="diag", timeout=120)

    def publish_status(self, event: dict) -> None:
        try:
            d = self._diag_repo()
            (d / "status").mkdir(exist_ok=True)
            (d / "status" / "deploy.json").write_text(json.dumps({**self.st.d, "updated": stamp()}, indent=1))
            with open(d / "status" / "history.log", "a") as f:
                f.write(core.redact(f"{stamp()} {json.dumps(event)}") + "\n")
            self._push_diag(f"status: {event.get('result', '')} {event.get('tag', '')}".strip())
        except Exception as e:
            log(f"status push failed: {e}")

    # ------------------------------------------------------------ diagnostics
    def process_requests(self) -> int:
        branch = self.cfg["UPDATER_REQUEST_BRANCH"]
        p = self.r.run(["git", "ls-tree", "--name-only", f"{branch}:diag/requests"], cwd=self.src, timeout=60)
        if p.returncode != 0:
            return 0                                   # no diag/requests folder on the branch yet
        names = p.stdout.decode(errors="replace").split()
        ids = [(n, core.request_id(n)) for n in names]
        ids = [(n, i) for n, i in ids if i]
        if not ids:
            return 0
        d = self._diag_repo()
        res = d / "diag" / "results"
        res.mkdir(parents=True, exist_ok=True)
        todo = [(n, i) for n, i in sorted(ids, key=lambda x: x[1]) if not (res / f"{i}.log").exists()]
        done = 0
        for name, rid in todo[: int(self.cfg["UPDATER_MAX_REQUESTS"])]:
            text = self.git("show", f"{branch}:diag/requests/{name}", cwd=self.src, check=False)
            out = self.run_request(rid, text, res)
            (res / f"{rid}.log").write_text(core.redact(out)[:2_000_000])
            done += 1
        if done:
            self._push_diag(f"diag results: {done} request(s)")
        return done

    def run_request(self, rid: str, text: str, res: Path) -> str:
        head = f"== diag {rid} at {stamp()} (server time UTC) ==\n"
        try:
            cmds = core.parse_request(text)
        except core.RequestRejected as e:
            return head + f"REJECTED (nothing ran): {e}\n"
        parts = [head]
        for c in cmds:
            parts.append(f"\n$ {c.line}\n")
            try:
                parts.append(self.run_cmd(c, rid, res))
            except subprocess.TimeoutExpired:
                parts.append("(timed out)\n")
            except Exception as e:
                parts.append(f"(error: {type(e).__name__}: {str(e)[:200]})\n")
        return "".join(parts)

    def run_cmd(self, c: core.Cmd, rid: str, res: Path) -> str:
        if c.kind == "sql":
            con = core.open_ro(self.db)
            try:
                cur = con.execute(c.text)
                cols = [x[0] for x in cur.description or []]
                rows = cur.fetchmany(500)
            finally:
                con.close()
            lines = ["\t".join(cols)] + ["\t".join(str(v)[:300] for v in r) for r in rows]
            return "\n".join(lines) + f"\n({len(rows)} row(s){', capped at 500' if len(rows) == 500 else ''})\n"
        if c.kind == "shot":
            con = core.open_ro(self.db)
            try:
                row = con.execute("SELECT screenshot_path FROM messages WHERE id=?", (int(c.args[0]),)).fetchone()
            finally:
                con.close()
            if not row or not row[0]:
                return "no proof picture for that message\n"
            p = Path(str(row[0]).replace("/data/", str(self.app / "data-run") + "/", 1))
            real = p.resolve()
            if not str(real).startswith(str((self.app / "data-run" / "screenshots").resolve())) or not real.is_file():
                return "proof picture not found\n"
            if real.stat().st_size > 3_000_000:
                return "proof picture too big (> 3 MB)\n"
            dest = res / f"{rid}-shot-{c.args[0]}{real.suffix.lower()}"
            shutil.copyfile(real, dest)
            return f"saved as diag/results/{dest.name}\n"
        if c.kind == "builtin" and c.args[0] == "status":
            return json.dumps(self.st.d, indent=1) + "\n"
        if c.kind == "builtin" and c.args[0] == "version":
            try:
                return (self.app / "VERSION").read_text()
            except FileNotFoundError:
                return "no VERSION file\n"
        argv = c.argv(self.compose)
        if argv is None:
            return "(nothing to run)\n"
        out = self.r.out(argv, cwd=str(self.app), timeout=600)
        if c.kind == "logs" and c.text:
            import re
            rx = re.compile(c.text, re.I)
            out = "\n".join(ln for ln in out.splitlines() if rx.search(ln)) + "\n"
        return out[-400_000:]

    # ------------------------------------------------------------ deploy
    def tags(self) -> list[str]:
        """Release tags release-YYYYMMDD-HHMM[-N], plus release BRANCHES release/YYYYMMDD-HHMM[-N] (the coordinator's
        git proxy can push branches but not tags; a branch release is named like its tag twin)."""
        out = self.git("tag", "-l", "release-*", cwd=self.src, check=False).split()
        for ref in self.git("for-each-ref", "--format=%(refname)", "refs/heads/release/", cwd=self.src,
                            check=False).split():
            name = "release-" + ref.rsplit("/", 1)[-1]
            if name not in out:
                out.append(name)
        return out

    def ref_of(self, tag: str) -> str:
        """The git ref behind a release name: the tag if it exists, else the release/ branch."""
        if self.git("tag", "-l", tag, cwd=self.src, check=False).strip():
            return f"refs/tags/{tag}"
        return "refs/heads/release/" + tag[len("release-"):]

    def tag_ok(self, tag: str) -> tuple[bool, str]:
        ref = self.ref_of(tag)
        if ref.startswith("refs/heads/"):
            return (True, "ok (release branch)") if self.git("rev-parse", "-q", "--verify", ref, cwd=self.src,
                                                               check=False).strip() else (False, "no such branch")
        kind = self.git("cat-file", "-t", tag, cwd=self.src, check=False).strip()
        if kind != "tag":
            return False, "not an annotated tag (use git tag -a / -s with a message)"
        if self.cfg["UPDATER_REQUIRE_SIGNED"] == "1":
            signers = Path(self.cfg["UPDATER_KEY_DIR"]).parent / "allowed_signers"
            p = self.r.run(["git", "-c", f"gpg.ssh.allowedSignersFile={signers}", "verify-tag", tag],
                           cwd=self.src, timeout=60)
            if p.returncode != 0:
                return False, "signature not verified"
        return True, "ok"

    def tag_message(self, tag: str) -> dict:
        ref = self.ref_of(tag)
        if ref.startswith("refs/heads/"):        # branch release: the head commit's message is the release note
            return core.parse_tag_message(self.git("log", "-1", "--format=%B", ref, cwd=self.src, check=False))
        return core.parse_tag_message(self.git("tag", "-l", "--format=%(contents)", tag, cwd=self.src, check=False))

    def build(self, tag: str) -> Path:
        stage = self.state_dir / "staging" / tag
        if stage.exists():
            shutil.rmtree(stage)
        stage.mkdir(parents=True)
        ref = self.ref_of(tag)
        arch = self.r.run(["git", "archive", "--format=tar", ref], cwd=self.src, timeout=300, check=True).stdout
        self.r.run(["tar", "-x", "-C", str(stage)], input_bytes=arch, timeout=300, check=True)
        sha = self.git("rev-list", "-n", "1", ref, cwd=self.src).strip()[:12]
        (stage / "VERSION").write_text(f"{tag} {sha}\n")
        self.r.run(["docker", "build", "-q", "-t", f"{self.image}:{tag}", str(stage)], timeout=1800, check=True)
        return stage

    def precheck(self, tag: str) -> tuple[bool, str]:
        """New image vs a COPY of the live database: syntax, imports, config, DB migrations. No network."""
        tmp = Path(tempfile.mkdtemp(prefix="cfl-precheck-", dir=str(self.state_dir)))
        try:
            if Path(self.db).exists():
                src = core.open_ro(self.db)
                dst = sqlite3.connect(str(tmp / "leadbot.sqlite3"))
                try:
                    src.backup(dst)
                finally:
                    src.close()
                    dst.close()
            os.chmod(tmp, 0o777)
            for f in tmp.iterdir():
                os.chmod(f, 0o666)
            p = self.r.run(["docker", "run", "--rm", "--network", "none", "-v", f"{tmp}:/data",
                            "-e", "LEADBOT_DATA_DIR=/data", "-e", "DRY_RUN=1", f"{self.image}:{tag}",
                            "python", "-c", PRECHECK], timeout=600)
            out = p.stdout.decode(errors="replace")[-1500:]
            return p.returncode == 0 and "precheck ok" in out, out.strip()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def snapshot(self, label: str) -> Path:
        snaps = self.state_dir / "snapshots"
        snaps.mkdir(parents=True, exist_ok=True)
        path = snaps / f"{label}.tgz"
        with tarfile.open(path, "w:gz") as t:
            for item in self.app.iterdir():
                if item.name in EXCLUDES or item.name.endswith(".env"):
                    continue
                t.add(str(item), arcname=item.name)
        for old in sorted(snaps.glob("*.tgz"), key=lambda p: p.stat().st_mtime)[:-5]:
            old.unlink()
        if Path(self.db).exists():                       # a DB copy outside data-run, in case a migration goes wrong
            bdir = self.state_dir / "db-backups"
            bdir.mkdir(exist_ok=True)
            src = core.open_ro(self.db)
            dst = sqlite3.connect(str(bdir / f"{label}.sqlite3"))
            try:
                src.backup(dst)
            finally:
                src.close()
                dst.close()
            for old in sorted(bdir.glob("*.sqlite3"), key=lambda p: p.stat().st_mtime)[:-3]:
                old.unlink()
        return path

    def copy_in(self, stage: Path) -> None:
        for item in stage.iterdir():
            if item.name in EXCLUDES or item.name.endswith(".env") and item.name != ".env.example":
                continue
            dest = self.app / item.name
            if item.is_dir():
                shutil.copytree(item, dest, dirs_exist_ok=True)
            else:
                shutil.copy2(item, dest)

    def restore(self, snap: Path) -> None:
        with tarfile.open(snap) as t:
            for m in t.getmembers():
                top = m.name.split("/", 1)[0]
                if top in EXCLUDES or top.endswith(".env") or m.name.startswith("/") or ".." in m.name.split("/"):
                    continue
                t.extract(m, str(self.app))

    def observe(self, t0: datetime) -> core.Observation:
        cid = self.r.out(self.compose + ["ps", "-q", "leadbot"], cwd=str(self.app), timeout=60).strip()
        running, restarts = False, 0
        if cid:
            info = self.r.out(["docker", "inspect", "-f", "{{.State.Running}} {{.RestartCount}}", cid], timeout=30)
            parts = info.split()
            running = bool(parts) and parts[0] == "true"
            restarts = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        logs = self.r.out(self.compose + ["logs", "--no-color", "--since", t0.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                          "leadbot"], cwd=str(self.app), timeout=60)
        healthz = None
        if "webapp" in self.cfg["UPDATER_PROFILES"].split():
            p = self.r.run(self.compose + ["exec", "-T", "webapp", "python", "-c",
                                           "import urllib.request,sys;sys.exit(0 if urllib.request.urlopen("
                                           "'http://127.0.0.1:8080/healthz',timeout=5).status==200 else 1)"],
                           cwd=str(self.app), timeout=60)
            healthz = p.returncode == 0
        return core.Observation(elapsed_s=(self.clock() - t0).total_seconds(), running=running, restarts=restarts,
                                started_event=core.started_since(self.db, t0),
                                tracebacks=core.traceback_errors(logs, self.cfg["UPDATER_BENIGN_TRACE"] or None),
                                healthz=healthz)

    def up(self) -> None:
        """Start the release. The bot container is ALWAYS re-created first (17 Dec: release 20261217-0151 changed no
        file in the bot's image, so compose kept the running container - its restart count, 3 from Ray saving keys in
        the app (the bot exits on purpose to load them), failed the health check; and 20261217-0210, re-tried after a
        reboot mid-switch, found its image already running, so no new 'started' event came). A fresh container starts
        at restart count 0 and always logs 'started' after t0. Then the rest of the stack (unchanged ones untouched)."""
        self.r.run(self.compose + ["up", "-d", "--no-build", "--no-deps", "--force-recreate", "leadbot"],
                   cwd=str(self.app), timeout=600, check=True)
        self.r.run(self.compose + ["up", "-d", "--no-build"], cwd=str(self.app), timeout=600, check=True)

    def rollback_source(self) -> str:
        """The image to roll back to: the DEPLOYED release's own image when it still exists, else :latest. (17 Dec:
        after a reboot mid-switch :latest already pointed at the new release, so 'rolling back' kept the new image.)"""
        dep = self.st["deployed"]
        if dep and dep != "base":
            p = self.r.run(["docker", "image", "inspect", "-f", "{{.Id}}", f"{self.image}:{dep}"], timeout=60)
            if p.returncode == 0:
                return f"{self.image}:{dep}"
        return f"{self.image}:latest"

    def health(self, t0: datetime) -> tuple[bool, str]:
        while True:
            self.sleep(10)
            verdict, why = core.health_decision(self.observe(t0))
            if verdict != "wait":
                return verdict == "ok", why

    def changelog(self, msg: dict) -> None:
        script = self.app / "deploy" / "write-changelog.sh"
        if script.exists():
            self.r.run(["bash", str(script), msg["title"], msg["text"] or msg["title"], msg["area"]],
                       env={"APP": str(self.app)}, timeout=60)

    def self_update(self, stage: Path, here: Path | None = None) -> str:
        """The release's own updater (core.py + updater.py) replaces this one - only after the PAIR imports cleanly in a
        separate process with this server's python (REVIEW1 N4: a broken release must never brick the updater), and
        each file is swapped atomically (os.replace). On failure the old updater stays and deploy.json says why."""
        import sys as _sys
        here = here or Path(__file__).resolve().parent
        new = stage / "deploy" / "updater"
        changed = [f for f in ("core.py", "updater.py") if (new / f).exists() and
                   (new / f).read_bytes() != (here / f).read_bytes()]
        if not changed:
            return "updater: unchanged"
        check = ("import sys; sys.path.insert(0, sys.argv[1]); import core, updater; "
                 "assert hasattr(updater, 'Updater') and hasattr(updater, 'main') and hasattr(core, 'select_release')")
        try:
            p = self.r.run([_sys.executable, "-I", "-c", check, str(new)], cwd=str(new), timeout=120)
            ok, why = p.returncode == 0, p.stdout.decode(errors="replace")[-300:]
        except Exception as e:                           # noqa: BLE001
            ok, why = False, f"{type(e).__name__}: {e}"
        if not ok:
            self.st["self_update"] = {"ok": False, "at": stamp(), "why": core.redact(why)}
            log(f"updater: NOT updated - the new updater does not import: {why}")
            return "updater: kept the old one (new one does not import)"
        tmp = []
        try:
            for f in changed:
                t = here / f".{f}.new"
                shutil.copy2(new / f, t)
                tmp.append((t, here / f))
            for t, dest in tmp:
                os.replace(t, dest)
        finally:
            for t, _ in tmp:
                if t.exists():
                    t.unlink()
        self.st["self_update"] = {"ok": True, "at": stamp(), "files": changed}
        log(f"updater: installed new {', '.join(changed)} (used from the next tick)")
        return "updater: updated"

    def cleanup_images(self, keep: set[str]) -> None:
        """Remove old release images (keeps the deployed, the previous, :latest and :rollback)."""
        tags = self.r.out(["docker", "image", "ls", self.image, "--format", "{{.Tag}}"], timeout=60).split()
        for t in tags:
            if core.tag_key(t) and t not in keep:
                self.r.run(["docker", "image", "rm", f"{self.image}:{t}"], timeout=120)

    def _clear_pending(self, tag: str) -> None:
        """REVIEW1 R3: a release that failed while (re-)staging is no longer pending (the voice step and the status
        would otherwise keep waiting for it)."""
        if self.st["pending"] == tag:
            self.st["pending"], self.st["waiting_for"], self.st["waiting_since"] = None, None, None

    def maybe_deploy(self) -> str:
        st = self.st
        tag = core.select_release(self.tags(), st["deployed"], st["failed"])
        if not tag:
            return "nothing to deploy"
        if st["pending"] != tag or not (self.state_dir / "staging" / tag).exists():
            ok, why = self.tag_ok(tag)
            if not ok:
                st["failed"] = st["failed"] + [tag]
                self._clear_pending(tag)
                st.add_history({"tag": tag, "result": "refused", "why": why})
                self.publish_status({"tag": tag, "result": "refused", "why": why})
                return f"refused {tag}: {why}"
            log(f"building {tag}")
            try:
                self.build(tag)
            except Exception as e:
                st["failed"] = st["failed"] + [tag]
                self._clear_pending(tag)
                st.add_history({"tag": tag, "result": "build failed", "why": str(e)[-300:]})
                self.publish_status({"tag": tag, "result": "build failed", "why": str(e)[-300:]})
                return f"build failed {tag}"
            ok, out = self.precheck(tag)
            if not ok:
                st["failed"] = st["failed"] + [tag]
                self._clear_pending(tag)
                st.add_history({"tag": tag, "result": "precheck failed", "why": out[-600:]})
                self.publish_status({"tag": tag, "result": "precheck failed", "why": out[-600:]})
                return f"precheck failed {tag}"
            st["pending"], st["waiting_since"] = tag, stamp()
            st["alerted_wait"] = False
        quiet, why = core.quiet_status(self.db, self.clock(), int(self.cfg["UPDATER_QUIET_MINUTES"]),
                                       tuple(p for p in self.cfg["UPDATER_BUSY_EVENTS"].split(",") if p))
        if not quiet:
            st["waiting_for"] = why
            waited_h = (self.clock() - datetime.strptime(st["waiting_since"], "%Y-%m-%dT%H:%M:%SZ")
                        .replace(tzinfo=timezone.utc)).total_seconds() / 3600
            if waited_h >= float(self.cfg["UPDATER_WAIT_ALERT_HOURS"]) and not st["alerted_wait"]:
                st["alerted_wait"] = True
                self.publish_status({"tag": tag, "result": "still waiting", "why": why})
            return f"waiting: {why}"
        return self.switch(tag)

    def switch(self, tag: str) -> str:
        st = self.st
        stage = self.state_dir / "staging" / tag
        prev = st["deployed"] or "base"
        snap = self.snapshot(f"before-{tag}")
        self.r.run(["docker", "image", "tag", self.rollback_source(), f"{self.image}:rollback"], timeout=60)
        self.copy_in(stage)
        self.r.run(["docker", "image", "tag", f"{self.image}:{tag}", f"{self.image}:latest"], timeout=60, check=True)
        t0 = self.clock()
        log(f"switching to {tag} (from {prev})")
        try:
            self.up()
            ok, why = self.health(t0)
        except Exception as e:
            ok, why = False, f"compose up failed: {str(e)[-300:]}"
        msg = self.tag_message(tag)
        if ok:
            st["previous"], st["deployed"], st["pending"], st["waiting_for"] = prev, tag, None, None
            st.add_history({"tag": tag, "result": "deployed", "why": why})
            self.changelog(msg)
            self.self_update(stage)
            shutil.rmtree(stage, ignore_errors=True)
            self.cleanup_images(keep={tag, prev})
            self.publish_status({"tag": tag, "result": "deployed", "title": msg["title"]})
            return f"deployed {tag}"
        log(f"rolling back {tag}: {why}")
        self.restore(snap)
        self.r.run(["docker", "image", "tag", f"{self.image}:rollback", f"{self.image}:latest"], timeout=60)
        try:
            self.up()
            back_ok, back_why = self.health(self.clock())
        except Exception as e:
            back_ok, back_why = False, str(e)[-200:]
        st["failed"] = st["failed"] + [tag]
        st["pending"], st["waiting_for"] = None, None
        st.add_history({"tag": tag, "result": "rolled back", "why": why,
                        "rollback": "ok" if back_ok else f"PROBLEM: {back_why}"})
        self.publish_status({"tag": tag, "result": "rolled back", "why": why,
                             "rollback": "ok" if back_ok else f"PROBLEM: {back_why}"})
        return f"rolled back {tag}: {why}"

    # ------------------------------------------------------------ AI calls: git-controlled voice profile
    VOICE_RETRY_H = 6
    VOICE_MIN_FREE_GB = 6                                # the first voice build needs ~2-3 GB (images + build cache)
    # REVIEW1 V1: build (1200) + prune (300) + up (600) = 35 min < the unit's TimeoutStartSec 45 min
    VOICE_BUILD_TIMEOUT = 1200
    # REVIEW1 V2: an UNCACHED build (first, or a Dockerfile / requirements change: GBs of downloads and unpacking in
    # dockerd at normal priority, on the bot's disk) only at night, London time; a cached rebuild (only the code
    # layers, seconds) may run in the day
    VOICE_NIGHT = (21, 7)
    VOICE_HEAVY_FILES = ("deploy/voice/Dockerfile.agent", "deploy/voice/Dockerfile.asterisk", "requirements.txt")

    def voice_compose(self, profile: str) -> list[str]:
        return ["docker", "compose", "--project-directory", str(self.app), "--profile", profile]

    def _voice_running(self, profile: str) -> bool:
        p = self.r.run(self.voice_compose(profile) + ["ps", "-q", *core.VOICE_SERVICES[profile]], cwd=str(self.app),
                       timeout=60)
        return p.returncode == 0 and bool(p.stdout.decode(errors="replace").strip())

    def _voice_container_states(self, profile: str) -> list[dict]:
        """Each voice service's real container state (running / restarting / exited + restart count), so a
        crash-looping voice-agent is not mistaken for 'up'."""
        fmt = "{{.State.Status}}|{{.State.Restarting}}|{{.RestartCount}}|{{.State.ExitCode}}"
        states = []
        for svc in core.VOICE_SERVICES[profile]:
            cid = self.r.out(self.voice_compose(profile) + ["ps", "-q", svc], cwd=str(self.app), timeout=60).strip()
            cid = cid.splitlines()[0].strip() if cid else ""
            info = self.r.out(["docker", "inspect", "-f", fmt, cid], timeout=60).strip() if cid else ""
            states.append(core.parse_container_state(svc, info))
        return states

    def _voice_health(self, profile: str) -> tuple[bool, str]:
        try:
            return core.voice_health(self._voice_container_states(profile))
        except Exception as e:                           # noqa: BLE001 - never break reconcile over a health probe
            return True, f"(health probe failed: {type(e).__name__})"

    def _voice_heavy_key(self) -> str:
        """What the slow image layers depend on: when it is unchanged since the last build, a rebuild is cached."""
        import hashlib
        h = hashlib.sha256()
        for rel in self.VOICE_HEAVY_FILES:
            try:
                h.update((self.app / rel).read_bytes())
            except OSError:
                h.update(b"-")
        return h.hexdigest()[:16]

    def _night(self) -> bool:
        try:
            from zoneinfo import ZoneInfo
            hour = self.clock().astimezone(ZoneInfo("Europe/London")).hour
        except Exception:                                # no tz data: UTC (= London in winter)
            hour = self.clock().astimezone(timezone.utc).hour
        start, end = self.VOICE_NIGHT
        return hour >= start or hour < end

    def _release_waiting(self) -> str | None:
        """The release a voice build must not hold up, None, or '?' (the list could not be read: don't build). A
        'pending' that already failed does not count (REVIEW1 R3)."""
        try:
            nxt = core.select_release(self.tags(), self.st["deployed"], self.st["failed"])
        except Exception:                                # can't tell: don't start a build
            return "?"
        pend = self.st["pending"]
        if pend and pend not in (self.st["failed"] or []):
            return pend
        return nxt

    def _quiet_for_voice(self) -> tuple[bool, str]:
        if core.call_in_progress(self.db, self.clock()):
            return False, "an AI call is in progress"
        return core.quiet_status(self.db, self.clock(), int(self.cfg["UPDATER_QUIET_MINUTES"]),
                                 tuple(p for p in self.cfg["UPDATER_BUSY_EVENTS"].split(",") if p))

    def reconcile_voice(self) -> str:
        """Every tick (never during a deploy): the voice services follow the DEPLOYED config/limits.yaml - voice.enabled
        true -> profile 'voice' (sip) or 'voice-twilio'; false -> stopped (never mid-call). Two steps, each retried on
        later ticks until done:
          1. build the voice images for the deployed release (sip only): never while a release waits to deploy, never
             mid-call or while Ray is busy, an uncached build only at night (London), >= VOICE_MIN_FREE_GB free disk,
             VOICE_BUILD_TIMEOUT; ANY failure (a timeout included) = a failed build, retried after VOICE_RETRY_H h or
             with the next release;
          2. start them (up -d --no-deps --no-build: the bot itself is never touched) whenever the running containers
             are not from the built release (started_for != built_for) - re-checked right before 'up': never mid-call.
        Separate from the deploy: its health check / roll back never include voice; a voice failure never fails or rolls
        back a release, and never escapes this method."""
        vs: dict = {}
        try:
            saved = self.st["voice"]
            vs = dict(saved) if isinstance(saved, dict) else {}
            try:
                text = (self.app / "config" / "limits.yaml").read_text(encoding="utf-8", errors="replace")
            except OSError:
                return "voice: no deployed limits.yaml"
            want = core.voice_profile(text)
            tag = self.st["deployed"] or "base"
            done = []
            for prof, svcs in core.VOICE_SERVICES.items():
                if prof == want or not (vs.get("up") == prof or self._voice_running(prof)):
                    continue
                if core.call_in_progress(self.db, self.clock()):
                    return "voice: an AI call is in progress (stop after it)"
                self.r.run(self.voice_compose(prof) + ["stop", *svcs], cwd=str(self.app), timeout=300)
                self.r.run(self.voice_compose(prof) + ["rm", "-f", *svcs], cwd=str(self.app), timeout=120)
                vs.update({"up": None, "started_for": None})
                done.append(f"stopped {prof}")
                self.publish_status({"result": f"voice {prof} stopped", "tag": tag})
            if want is None:
                return "voice: off" + (f" ({', '.join(done)})" if done else "")
            svcs = core.VOICE_SERVICES[want]
            images = bool(core.VOICE_IMAGES[want])
            note = ""
            # ---- 1. build
            if images and vs.get("built_for") != tag:
                note = self._voice_build(want, tag, vs)
                if note.startswith("voice: build failed"):
                    return note
            target = vs.get("built_for") if images else tag
            if target is None:
                return note or "voice: no voice images built yet"
            # ---- 2. start (or restart for new keys)
            try:                                         # Ray saved new keys (only the file's time is read)
                keys_at = int((self.app / "data-run" / "secrets.env").stat().st_mtime)
            except OSError:
                keys_at = None
            running = self._voice_running(want)
            if running and vs.get("up") == want and vs.get("started_for") == target:
                healthy, why_sick = self._voice_health(want)     # a crash-looping voice-agent is not 'up'
                if not healthy:
                    vs["error"] = why_sick[-400:]
                    self.publish_status({"result": "voice unhealthy", "tag": target, "why": why_sick[-300:]})
                    return f"voice: {want} unhealthy - {why_sick}"
                if keys_at is None or vs.get("keys_at") in (None, keys_at):
                    vs["keys_at"], vs["error"] = keys_at, None
                    return note or f"voice: {want} up"
                quiet, why = self._quiet_for_voice()
                if not quiet:
                    return f"voice: new keys saved - restart later ({why})"
                self.r.run(self.voice_compose(want) + ["restart", *svcs], cwd=str(self.app), timeout=300)
                vs["keys_at"] = keys_at
                self.publish_status({"result": f"voice {want} restarted (new keys on the Settings page)", "tag": tag})
                return f"voice: {want} restarted for new keys"
            quiet, why = self._quiet_for_voice()         # V3: re-checked right before 'up' (a build may have taken
            if not quiet:                                # minutes and a test call may have started meanwhile)
                return f"voice: built for {target}, start later ({why})"
            try:
                # VF3 17 Dec: re-created, not just 'up': Asterisk's image never changes (only its entrypoint is
                # baked in), so a plain 'up' kept the old container and the release's dialplan / websocket config
                # (mounted, copied in at start) were never read
                p = self.r.run(self.voice_compose(want) + ["up", "-d", "--no-deps", "--force-recreate", "--no-build",
                                                           *svcs], cwd=str(self.app), timeout=600)
                rc, out = p.returncode, p.stdout
            except Exception as e:                       # noqa: BLE001 - a timeout included: retried next tick
                rc, out = -1, f"{type(e).__name__}: {e}".encode()
            if rc != 0:                                  # V4: started_for unchanged -> the next tick tries again
                vs["error"] = core.redact(out.decode(errors="replace"))[-400:]
                self.publish_status({"result": "voice start failed", "tag": tag, "why": vs["error"][-300:]})
                return f"voice: {want} start failed (retried next tick)"
            vs.update({"up": want, "started_for": target, "since": stamp(), "keys_at": keys_at})
            healthy, why_sick = self._voice_health(want)         # started, but did it stay up or crash-loop at once?
            if not healthy:
                vs["error"] = why_sick[-400:]
                self.publish_status({"result": "voice unhealthy", "tag": target, "why": why_sick[-300:]})
                return f"voice: {want} started but unhealthy - {why_sick}"
            vs["error"] = None
            self.publish_status({"result": f"voice {want} up", "tag": target})
            return f"voice: {want} up ({target})"
        except Exception as e:                           # never breaks a tick or a deploy
            vs["error"] = f"{type(e).__name__}: {str(e)[:200]}"
            return f"voice: error {vs['error']}"
        finally:
            self.st["voice"] = vs

    def _voice_build(self, want: str, tag: str, vs: dict) -> str:
        """Step 1 (images for `tag`). -> '' when built, else why not yet ('voice: build failed ...' = backed off)."""
        failed_at = vs.get("failed_at")
        if vs.get("failed_for") == tag and failed_at and (self.clock() - datetime.strptime(
                failed_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)).total_seconds() < \
                self.VOICE_RETRY_H * 3600:
            return f"voice: build failed for {tag} (next try {self.VOICE_RETRY_H} h later or next release)"
        waiting = self._release_waiting()
        if waiting == "?":
            return "voice: the release list could not be read - build later"
        if waiting:
            return f"voice: release {waiting} is waiting to deploy - build after it"
        heavy = self._voice_heavy_key()
        if heavy != vs.get("heavy_key") and not self._night():
            return "voice: first / uncached build waits for the night (21:00-07:00 London)"
        quiet, why = self._quiet_for_voice()
        if not quiet:
            return f"voice: build waiting ({why})"
        if shutil.disk_usage(str(self.app)).free < self.VOICE_MIN_FREE_GB * 1024 ** 3:
            vs["error"] = f"less than {self.VOICE_MIN_FREE_GB} GB free disk: voice images not built"
            return f"voice: {vs['error']}"
        log(f"voice: building {want} images for {tag} ({'cached' if heavy == vs.get('heavy_key') else 'uncached'})")
        try:
            p = self.r.run(self.voice_compose(want) + ["build", *core.VOICE_SERVICES[want]], cwd=str(self.app),
                           timeout=self.VOICE_BUILD_TIMEOUT)
            rc, out = p.returncode, p.stdout
        except Exception as e:                           # noqa: BLE001 - V1: a timeout is a failed build too
            rc, out = -1, f"{type(e).__name__}: {e}".encode()
        if rc != 0:
            vs.update({"failed_for": tag, "failed_at": self.clock().strftime("%Y-%m-%dT%H:%M:%SZ"),
                       "error": core.redact(out.decode(errors="replace"))[-400:]})
            self.publish_status({"result": "voice build failed", "tag": tag, "why": vs["error"][-300:]})
            return f"voice: build failed for {tag}"
        vs.update({"built_for": tag, "heavy_key": heavy, "failed_for": None, "error": None})
        try:
            self.r.run(["docker", "image", "prune", "-f", "--filter", "label=com.constfix.voice=1"], timeout=300)
        except Exception:                                # noqa: BLE001 - a prune is housekeeping only
            pass
        return ""

    # ------------------------------------------------------------ tick
    def tick(self) -> str:
        if not self.fetch():
            self.st.save()
            return "fetch failed"
        try:
            n = self.process_requests()
            if n:
                log(f"diagnostics: {n} request(s) answered")
        except Exception as e:
            log(f"diagnostics failed: {e}")
        try:
            result = self.maybe_deploy()
            if not result.startswith(("deployed", "rolled back")):   # never in the same tick as a deploy
                log(self.reconcile_voice())
        finally:
            self.st["last_tick"] = stamp()
            self.st.save()
        log(result)
        return result


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "tick"
    u = Updater(load_config())
    if cmd == "status":
        print(json.dumps(u.st.d, indent=1))
        return 0
    if cmd == "tick":
        lock = Path(u.state_dir, "tick.lock")
        lock.parent.mkdir(parents=True, exist_ok=True)
        import fcntl
        with open(lock, "w") as fh:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                log("another tick is running")
                return 0
            u.tick()
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
