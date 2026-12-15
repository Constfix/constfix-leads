"""Dashboard server: serves the page, /app.js and /api/dashboard (owner-only, read-only). Runs in its own container,
reached only through Caddy (HTTPS) or the Cloudflare quick tunnel; it publishes no port of its own.

Also keeps @ConstFixLeadsBot's menu button pointing at the dashboard (setChatMenuButton for the owner's chat)."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml

from . import assist_view, auth, cards, data, live
from .page import HTML, JS

log = logging.getLogger("webapp")
DATA = Path(os.environ.get("LEADBOT_DATA_DIR", "/data"))
LIMITS = Path(os.environ.get("LEADBOT_LIMITS", "/app/config/limits.yaml"))
CSP = ("default-src 'none'; script-src 'self' https://telegram.org; style-src 'unsafe-inline'; img-src 'self' data: blob:; "
       "connect-src 'self'; base-uri 'none'; form-action 'none'; "
       "frame-ancestors 'self' https://web.telegram.org https://*.telegram.org")


class Config:
    """Reads only what the dashboard needs: the bot token (to check Telegram's signature and set the menu button)
    and DRY_RUN. Never passes anything else on; never sends either value to the page."""

    def __init__(self, data_dir: Path = DATA, limits_path: Path = LIMITS):
        self.data_dir, self.limits_path = data_dir, limits_path
        self._stamp: tuple | None = None
        self._vals: dict[str, str] = {}
        self._limits: dict | None = None

    def _secrets(self) -> dict[str, str]:
        p = self.data_dir / "secrets.env"
        try:
            st = p.stat()
            stamp = (st.st_mtime, st.st_size)
        except OSError:
            return {}
        if stamp != self._stamp:
            vals = {}
            for line in p.read_text().splitlines():
                if "=" in line and not line.lstrip().startswith("#"):
                    k, v = line.split("=", 1)
                    if k.strip() in ("TELEGRAM_TOKEN", "DRY_RUN") and v != "":
                        vals[k.strip()] = v.strip()
            self._vals, self._stamp = vals, stamp
        return self._vals

    @property
    def token(self) -> str | None:
        return self._secrets().get("TELEGRAM_TOKEN") or os.environ.get("TELEGRAM_TOKEN") or None

    @property
    def dry_run(self) -> bool:
        v = self._secrets().get("DRY_RUN") or os.environ.get("DRY_RUN") or "1"
        return v != "0"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "leadbot.sqlite3"

    @property
    def limits(self) -> dict:
        if self._limits is None:
            try:
                self._limits = yaml.safe_load(self.limits_path.read_text()) or {}
            except (OSError, yaml.YAMLError):
                self._limits = {}
        return self._limits

    def owner_id(self) -> str | None:
        try:
            c = data.connect_ro(self.db_path)
        except sqlite3.Error:
            return None
        try:
            return data._kv(c, "telegram_owner_id") or os.environ.get("TELEGRAM_OWNER_ID") or None
        finally:
            c.close()


class FailLimiter:
    """At most `per_minute` failed sign-in checks a minute per client (stops anyone hammering the API). Counted per
    client address, so someone else's failures can never lock Ray out; Ray's own valid requests are never counted.
    Memory is bounded (oldest clients dropped)."""

    def __init__(self, per_minute: int = 30, max_clients: int = 2000):
        self.per_minute, self.max_clients, self.lock = per_minute, max_clients, threading.Lock()
        self.hits: dict[str, list[float]] = {}

    def _recent(self, key: str, now: float) -> list[float]:
        h = [t for t in self.hits.get(key, []) if now - t < 60]
        if h:
            self.hits[key] = h
        else:
            self.hits.pop(key, None)
        return h

    def blocked(self, key: str = "*") -> bool:
        with self.lock:
            return len(self._recent(key, time.monotonic())) >= self.per_minute

    def fail(self, key: str = "*") -> None:
        with self.lock:
            now = time.monotonic()
            if key not in self.hits and len(self.hits) >= self.max_clients:
                for k in list(self.hits)[: len(self.hits) // 2]:      # drop the oldest half
                    self.hits.pop(k, None)
            self.hits.setdefault(key, []).append(now)
            self._recent(key, now)


def make_handler(cfg: Config, now=lambda: datetime.now(data.UK), limiter: FailLimiter | None = None):
    limiter = limiter or FailLimiter()

    class Handler(BaseHTTPRequestHandler):
        server_version = "ConstFixDashboard"
        sys_version = ""
        timeout = 20                                # a slow or stalled client can't hold a thread open for ever

        def _client(self) -> str:
            """Caddy / cloudflared put the visitor's address last in X-Forwarded-For (this server is only reachable
            through them); fall back to the socket address."""
            xff = (self.headers.get("X-Forwarded-For") or "").split(",")[-1].strip()
            return xff[:64] or self.client_address[0]

        def log_message(self, fmt, *args):          # path only: never headers or initData
            log.info("%s %s", self.command, self.path.split("?")[0][:60])

        def _send(self, code: int, body: bytes, ctype: str, cache: str = "no-store") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            self.send_header("Content-Security-Policy", CSP)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, code: int, obj) -> None:
            self._send(code, json.dumps(obj, separators=(",", ":")).encode(), "application/json; charset=utf-8")

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            if assist_view.handle(self, cfg):
                return None
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                return self._send(200, HTML.encode(), "text/html; charset=utf-8", "no-cache")
            if path == "/app.js":
                return self._send(200, JS.encode(), "application/javascript; charset=utf-8", "no-cache")
            if path == "/healthz":
                return self._send(200, b"ok", "text/plain")
            if path == "/api/dashboard":
                return self._api()
            if path == "/api/firm":
                return self._find()
            if path == "/api/live":
                return self._live()
            m = re.fullmatch(r"/api/shot/(\d{1,12})", path)
            if m:
                return self._shot(int(m.group(1)), full="full=1" in self.path.split("?", 1)[-1])
            return self._send(404, b"not found", "text/plain")

        def do_POST(self):
            if assist_view.handle(self, cfg):
                return None
            return self._send(405, b"not allowed", "text/plain")

        do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_POST

        def _authed(self) -> bool:
            init = self.headers.get("X-Telegram-Init-Data") or ""
            who = self._client()
            try:
                auth.validate(init, cfg.token, cfg.owner_id())      # cheap HMAC check: always done first
            except auth.AuthError as e:
                if limiter.blocked(who):
                    self._json(429, {"error": "Too many tries. Wait a minute and reopen."})
                    return False
                limiter.fail(who)
                self._json(403, {"error": f"Not allowed: {e}."})
                return False
            return True

        def _shot(self, message_id: int, full: bool = False):
            """Proof picture of one form message: owner only, and only a picture inside <data>/screenshots.
            Default: the phone-sized crop on the thank-you; ?full=1: the whole page."""
            if not self._authed():
                return None
            try:
                conn = data.connect_ro(cfg.db_path)
            except sqlite3.Error:
                return self._send(404, b"not found", "text/plain")
            try:
                pc = data.proof_cols(conn, "messages")
                r = conn.execute(f"SELECT screenshot_path, {pc} FROM messages WHERE id=? AND channel='form'",
                                 (message_id,)).fetchone()
            except sqlite3.Error:
                r = None
            finally:
                conn.close()
            path = (r["full_shot_path"] or r["screenshot_path"]) if (r and full) else (r["screenshot_path"] if r else None)
            f = data.safe_shot(path, cfg.data_dir) if path else None
            if f is None:
                return self._send(404, b"not found", "text/plain")
            ctype = "image/png" if f.suffix.lower() == ".png" else "image/jpeg"
            return self._send(200, f.read_bytes(), ctype, "private, no-store")

        def _find(self):
            """Read-only firm search for the owner: ?q=part of a name or web address (max 20 results)."""
            if not self._authed():
                return None
            from urllib.parse import parse_qs, urlsplit
            q = (parse_qs(urlsplit(self.path).query).get("q") or [""])[0][:60]
            if not cfg.db_path.exists():
                return self._json(503, {"error": "The bot is starting. Try again in a minute."})
            try:
                conn = data.connect_ro(cfg.db_path)
            except sqlite3.Error:
                return self._json(503, {"error": "The bot's data isn't readable right now."})
            try:
                res = data.find_firms(conn, cfg.limits, now(), cfg.dry_run, q, cfg.data_dir)
            except sqlite3.Error:
                return self._json(503, {"error": "Search isn't available right now."})
            finally:
                conn.close()
            return self._json(200, {"q": q, "results": res})

        def _live(self):
            """Live feed + today's counters: light, never cached (Ray watches it while forms go out)."""
            if not self._authed():
                return None
            if not cfg.db_path.exists():
                return self._json(503, {"error": "The bot is starting. Try again in a minute."})
            try:
                conn = data.connect_ro(cfg.db_path)
            except sqlite3.Error:
                return self._json(503, {"error": "The bot's data isn't readable right now."})
            try:
                return self._json(200, live.live(conn, cfg.limits, now(), cfg.dry_run, cfg.data_dir))
            except sqlite3.Error:
                return self._json(503, {"error": "Live feed isn't available right now."})
            finally:
                conn.close()

        def _api(self):
            if not self._authed():
                return None
            if not cfg.db_path.exists():
                return self._json(503, {"error": "The bot is starting. Try again in a minute."})
            try:
                conn = data.connect_ro(cfg.db_path)
            except sqlite3.Error:
                return self._json(503, {"error": "The bot's data isn't readable right now. Try again shortly."})
            try:
                t = now()
                out = data.dashboard(conn, cfg.limits, t, cfg.dry_run, cfg.data_dir)
                out.update(cards.all_cards(conn, cfg.limits, t, cfg.dry_run))
                return self._json(200, out)
            finally:
                conn.close()

    return Handler


# ------------------------------------------------------------------ menu button
def tunnel_url(metrics: str) -> str | None:
    """Cloudflare quick tunnel: cloudflared's metrics server answers /quicktunnel with {"hostname": "..."}."""
    import httpx
    try:
        r = httpx.get(f"http://{metrics}/quicktunnel", timeout=5)
        host = (r.json() or {}).get("hostname") if r.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None
    return f"https://{host}/" if host else None


def dashboard_url() -> str | None:
    url = (os.environ.get("WEBAPP_URL") or "").strip()
    if url:
        return url if url.startswith("https://") else None
    metrics = (os.environ.get("WEBAPP_TUNNEL_METRICS") or "").strip()
    return tunnel_url(metrics) if metrics else None


def set_menu_button(token: str, chat_id: str, url: str, client=None) -> bool:
    import httpx
    body = {"chat_id": int(chat_id), "menu_button": {"type": "web_app", "text": "Dashboard", "web_app": {"url": url}}}
    try:
        c = client or httpx
        r = c.post(f"https://api.telegram.org/bot{token}/setChatMenuButton", json=body, timeout=15)
        ok = r.status_code == 200 and bool((r.json() or {}).get("ok"))
    except Exception as e:  # never log the URL (it holds the token)
        log.warning("menu button: %s", type(e).__name__)
        return False
    log.info("menu button %s", "set" if ok else f"refused ({r.status_code})")
    return ok


def menu_button_loop(cfg: Config, every_s: int = 300) -> None:
    done = None
    while True:
        try:
            token, owner, url = cfg.token, cfg.owner_id(), dashboard_url()
            if token and owner and url:
                key = (hashlib.sha256(token.encode()).hexdigest(), owner, url)
                if key != done and set_menu_button(token, owner, url):
                    done = key
        except Exception as e:
            log.warning("menu button loop: %s", type(e).__name__)
        time.sleep(every_s)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)     # request URLs would carry the bot token
    cfg = Config()
    threading.Thread(target=menu_button_loop, args=(cfg,), daemon=True, name="menu-button").start()
    host, _, port = (os.environ.get("WEBAPP_BIND") or "0.0.0.0:8080").rpartition(":")
    srv = ThreadingHTTPServer((host or "0.0.0.0", int(port)), make_handler(cfg))
    log.info("dashboard listening on %s:%s (dry_run=%s)", host, port, cfg.dry_run)
    srv.serve_forever()
