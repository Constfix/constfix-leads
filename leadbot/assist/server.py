"""CAPTCHA assist API inside the leadbot container (the dashboard container has a read-only database and no browser).

Only the dashboard's assist view talks to it, over the compose network (no published port). Every request needs
BOTH an internal token (HMAC of the bot token, so it never leaves the server) AND Telegram's signed initData from the
bot's owner, checked again here. Bodies are tiny JSON; pictures are PNGs of the CAPTCHA area only.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from . import core
from .session import AssistError, manager

log = logging.getLogger("leadbot.assist")
DEFAULT_PORT = 8091
MAX_BODY = 2048
MAX_BIG_BODY = 2_200_000          # a frame / after-picture: PNG <= 1.5 MB as base64, plus a little JSON
WORKER_OPS = {"/assist/worker/poll": 120, "/assist/worker/frame": 120, "/assist/worker/result": 30,   # per minute
              "/assist/ext/next": 30, "/assist/ext/result": 60, "/assist/ext/skip": 60, "/assist/ext/summary": 60,
              "/assist/ext/sending": 60, "/assist/ext/release": 30}
EXT_BODY = 1_200_000              # an Edge extension result: JPEG <= 800 KB as base64, plus a little JSON
SID = re.compile(r"[A-Za-z0-9_-]{16,40}")


def internal_token(bot_token: str) -> str:
    return hmac.new(bot_token.encode(), b"constfix-assist-internal", hashlib.sha256).hexdigest()


def default_bind() -> str:
    """Inside Docker: all interfaces of the container (reachable only on the compose network: no published port).
    Anywhere else: localhost only."""
    if os.environ.get("ASSIST_BIND"):
        return os.environ["ASSIST_BIND"]
    return f"{'0.0.0.0' if os.path.exists('/.dockerenv') else '127.0.0.1'}:{DEFAULT_PORT}"


def make_handler(ctx, mgr=None, limiter=None):
    from leadbot.webapp import auth
    from leadbot.webapp.server import FailLimiter
    import time
    from collections import defaultdict, deque
    from . import ext, remote
    limiter = limiter or FailLimiter(per_minute=20)
    mgr = mgr or manager(ctx)
    hits: dict = defaultdict(deque)
    hits_lock = threading.Lock()

    def device_rate_ok(device: str, path: str) -> bool:
        with hits_lock:
            q, now = hits[(device, path)], time.monotonic()
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= WORKER_OPS[path]:
                return False
            q.append(now)
            return True

    class Handler(BaseHTTPRequestHandler):
        server_version = "ConstFixAssist"
        sys_version = ""
        timeout = 90

        def log_message(self, fmt, *args):           # path only: never headers, initData or bodies
            log.info("%s %s", self.command, self.path.split("?")[0][:40])

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, code: int, obj) -> None:
            self._send(code, json.dumps(obj, separators=(",", ":")).encode(), "application/json; charset=utf-8")

        def _who(self) -> str:
            return (self.headers.get("X-Forwarded-For") or "").split(",")[-1].strip()[:64] or self.client_address[0]

        def _authed(self) -> bool:
            who, tok = self._who(), ctx.settings.telegram_token
            try:                                      # checked first: Ray's valid requests are never rate-limited
                if not tok:
                    raise auth.AuthError("bot not set up")
                if not hmac.compare_digest(self.headers.get("X-Assist-Token") or "", internal_token(tok)):
                    raise auth.AuthError("not from the dashboard")
                self._user = auth.validate(self.headers.get("X-Telegram-Init-Data") or "", tok,
                                           ctx.db.kv_get("telegram_owner_id"))
            except auth.AuthError as e:
                if limiter.blocked(who):
                    self._json(429, {"error": "Too many tries. Wait a minute."})
                    return False
                limiter.fail(who)
                self._json(403, {"error": f"Not allowed: {e}."})
                return False
            return True

        def _internal_only(self) -> bool:
            """The dashboard container itself (internal token, no Telegram user): only /app/hello uses this."""
            who, tok = self._who(), ctx.settings.telegram_token
            if tok and hmac.compare_digest(self.headers.get("X-Assist-Token") or "", internal_token(tok)):
                return True
            if limiter.blocked(who):
                self._json(429, {"error": "Too many tries. Wait a minute."})
                return False
            limiter.fail(who)
            self._json(403, {"error": "Not allowed."})
            return False

        def _device(self) -> str | None:
            """Ray's home worker: the dashboard's internal token AND a device key Ray created (only its hash is kept)."""
            who, tok = self._who(), ctx.settings.telegram_token
            try:
                if not tok:
                    raise auth.AuthError("bot not set up")
                if not hmac.compare_digest(self.headers.get("X-Assist-Token") or "", internal_token(tok)):
                    raise auth.AuthError("not from the dashboard")
                dev = core.check_device_key(ctx, self.headers.get("X-Assist-Key"))
                if dev is None:
                    raise auth.AuthError("unknown device key")
            except auth.AuthError as e:
                if limiter.blocked(who):
                    self._json(429, {"error": "Too many tries. Wait a minute."})
                    return None
                limiter.fail(who)
                self._json(403, {"error": f"Not allowed: {e}."})
                return None
            return dev

        def _body(self, limit: int = MAX_BODY) -> dict | None:
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if n < 0 or n > limit:
                self._json(413, {"error": "Too big."})
                return None
            try:
                obj = json.loads(self.rfile.read(n) or b"{}") if n else {}
            except ValueError:
                obj = None
            if not isinstance(obj, dict):
                self._json(400, {"error": "Bad request."})
                return None
            return obj

        def _sid(self, q: dict) -> str | None:
            sid = str(q.get("sid") or "")
            return sid if SID.fullmatch(sid) else None

        def do_GET(self):
            u = urlsplit(self.path)
            if u.path == "/healthz":
                return self._send(200, b"ok", "text/plain")
            if u.path.startswith("/app/"):                # IMP5: the Mini App's own pages (leadbot/app_api.py)
                from leadbot import app_api
                return app_api.handle(self, ctx, "GET", u.path, u.query)
            if not u.path.startswith("/assist/"):
                return self._send(404, b"not found", "text/plain")
            if u.path == "/assist/ext/summary":           # the Edge extension: device key, not Telegram
                return self._worker(u.path)
            if not self._authed():
                return None
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                if u.path == "/assist/byhand":            # 📮 Ray's 'send by hand' list (forms/by_hand.py)
                    from leadbot.forms import by_hand
                    return self._json(200, by_hand.todays(ctx.db.conn, ctx.limits, ctx.now()))
                if u.path == "/assist/list":
                    remote.sweep(mgr)
                    live = mgr.running()
                    return self._json(200, {
                        "on": core.is_on(ctx), "hooked": core.gate_hooked(), "max": core.daily_max(ctx),
                        "done": core.done_today(ctx), "sent": core.sent_today(ctx),
                        "where": core.get_where(ctx), "runs_on": mgr.resolve_where(None),
                        "worker": remote.worker_status(mgr), "devices": len(core.devices(ctx)),
                        "stats": core.stats(ctx),
                        "items": core.candidates(ctx, 30, exclude={s.firm_id for s in live}, running=len(live)),
                        "open": [s.public() for s in live]})
                sid = self._sid(q)
                if sid is None:
                    return self._json(400, {"error": "Bad request."})
                if u.path == "/assist/state":
                    return self._json(200, mgr.action(sid, "state"))
                if u.path == "/assist/shot":
                    s = mgr.get(sid)
                    if not s.png or s.state in ("done", "failed", "closed"):
                        return self._send(404, b"no picture", "text/plain")
                    return self._send(200, s.png, "image/png")
            except AssistError as e:
                return self._json(409, {"error": str(e)})
            except Exception as e:
                log.warning("assist api: %s", type(e).__name__)
                return self._json(500, {"error": "Something went wrong. Close and reopen."})
            return self._send(404, b"not found", "text/plain")

        def _worker(self, path: str):
            dev = self._device()
            if dev is None:
                return None
            if not device_rate_ok(dev, path):
                return self._json(429, {"error": "Too many requests from this device."})
            if path == "/assist/ext/summary":
                body = {}
            else:
                body = self._body({"/assist/worker/frame": MAX_BIG_BODY, "/assist/worker/result": MAX_BIG_BODY,
                                   "/assist/ext/result": EXT_BODY}.get(path, MAX_BODY))
            if body is None:
                return None
            try:
                if path == "/assist/ext/summary":
                    return self._json(200, ext.summary(ctx, dev))
                if path == "/assist/ext/next":
                    return self._json(200, ext.next_jobs(ctx, dev, body.get("n", 1), body.get("open")))
                if path == "/assist/ext/sending":
                    return self._json(200, ext.sending(ctx, dev, body))
                if path == "/assist/ext/release":
                    return self._json(200, ext.release_jobs(ctx, dev, body))
                if path == "/assist/ext/result":
                    return self._json(200, ext.result(ctx, dev, body))
                if path == "/assist/ext/skip":
                    return self._json(200, ext.skip(ctx, dev, body))
                if path == "/assist/worker/poll":
                    info = body.get("worker") if isinstance(body.get("worker"), dict) else {}
                    return self._json(200, mgr.worker_poll(dev, info, body.get("wait", 0)))
                if path == "/assist/worker/frame":
                    return self._json(200, mgr.worker_frame(dev, body))
                return self._json(200, mgr.worker_result(dev, body))
            except (remote.BadRequest, ext.BadRequest) as e:
                return self._json(400, {"error": str(e)})
            except AssistError as e:
                return self._json(409, {"error": str(e)})
            except Exception as e:
                log.warning("assist worker api: %s", type(e).__name__)
                return self._json(500, {"error": "server error"})

        def do_POST(self):
            path = urlsplit(self.path).path
            if path.startswith("/app/"):                  # IMP5: the Mini App's own pages (leadbot/app_api.py)
                from leadbot import app_api
                return app_api.handle(self, ctx, "POST", path, "")
            if path in WORKER_OPS:
                return self._worker(path)
            ops = {"/assist/open", "/assist/tap", "/assist/type", "/assist/key", "/assist/refresh", "/assist/submit",
                   "/assist/close", "/assist/where", "/assist/devkey", "/assist/devkeys_off", "/assist/byhand_done"}
            if path == "/assist/ext/summary":
                return self._send(405, b"use GET", "text/plain")
            if path not in ops:
                return self._send(404, b"not found", "text/plain")
            if not self._authed():
                return None
            body = self._body()
            if body is None:
                return None
            try:
                if path == "/assist/open":
                    try:
                        fid = int(body.get("firm_id"))
                    except (TypeError, ValueError):
                        return self._json(400, {"error": "Bad request."})
                    where = body.get("where") if body.get("where") in ("auto", "server", "pc") else None
                    return self._json(200, mgr.open(fid, via="webapp", where=where).public())
                if path == "/assist/where":
                    if body.get("where") not in core.WHERES:
                        return self._json(400, {"error": "Bad request."})
                    core.set_where(ctx, body["where"])
                    return self._json(200, {"where": body["where"], "runs_on": mgr.resolve_where(None)})
                if path == "/assist/devkey":           # shown once on Ray's screen; only a hash is kept
                    return self._json(200, {"key": core.new_device_key(ctx, str(body.get("label") or "Ray's PC")),
                                            "devices": len(core.devices(ctx))})
                if path == "/assist/devkeys_off":
                    return self._json(200, {"removed": core.revoke_device_keys(ctx)})
                if path == "/assist/byhand_done":         # Ray tapped 'Sent' / 'Skip': nothing is ever sent by us
                    from leadbot.forms import by_hand
                    try:
                        qid = int(body.get("id"))
                    except (TypeError, ValueError):
                        return self._json(400, {"error": "Bad request."})
                    return self._json(200, by_hand.mark(ctx, qid, bool(body.get("sent"))))
                sid = self._sid(body)
                if sid is None:
                    return self._json(400, {"error": "Bad request."})
                op = path.rsplit("/", 1)[1]
                arg = {k: body.get(k) for k in ("x", "y", "seq", "text", "key") if k in body}
                return self._json(200, mgr.action(sid, op, arg))
            except AssistError as e:
                return self._json(409, {"error": str(e)})
            except Exception as e:
                log.warning("assist api: %s", type(e).__name__)
                return self._json(500, {"error": "Something went wrong. Close and reopen."})

        do_PUT = do_DELETE = do_PATCH = do_OPTIONS = lambda self: self._send(405, b"not allowed", "text/plain")

    return Handler


def start_server(ctx, bind: str | None = None) -> ThreadingHTTPServer | None:
    """Started by main.run() next to the Telegram bot. None when there's no bot token (nothing could sign in)."""
    if not ctx.settings.telegram_token:
        return None
    host, _, port = (bind or default_bind()).rpartition(":")
    srv = ThreadingHTTPServer((host or "127.0.0.1", int(port)), make_handler(ctx))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, name="assist-api", daemon=True).start()
    log.info("CAPTCHA assist API on %s:%s", host, port)
    return srv
