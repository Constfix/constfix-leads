"""The Mini App's own pages (IMP5): /api/app/* on the dashboard, passed on to the leadbot container's /app/* API
(leadbot/app_api.py). Same pattern as assist_view: Ray's Telegram sign-in is checked here first (owner only, the
dashboard's rate limit on failures), then the bot checks it again plus the internal token. Only the listed operations
and simple query strings get through.

Hook (leadbot/webapp/server.py, do_GET / do_POST):
    if app_view.handle(self, cfg):
        return None
"""
from __future__ import annotations

import http.client
import json
import logging
import re
from urllib.parse import urlsplit

log = logging.getLogger("webapp")
MAX_BODY = 2048
BIG_BODY = {"voice/upload": 2_100_000,         # B4: Ray's AI-calls consent list (xlsx / csv as base64)
            "voice/keys": 8192}                # B4 17 Dec: the AI-calls keys form
OPS_GET = {"settings", "inbox", "report/failures", "report/ai", "report/supply", "quotes", "kit", "voice",
           "decisions"}
OPS_POST = {"settings/set", "settings/undo", "settings/reset", "quotes/add", "quotes/close", "kit/send", "inbox/act",
            "inbox/done", "voice/upload", "voice/mark", "voice/test_call", "voice/keys", "decisions/answer",
            "voice/tag"}
QUERY_OK = re.compile(r"(?:(?:m|hours)=\d{1,9})?(?:&(?:m|hours)=\d{1,9})?")


def _proxy(h, cfg, method: str, op: str, query: str = "", body: bytes | None = None):
    from leadbot.assist.server import internal_token
    from .assist_view import _upstream
    host, port = _upstream()
    headers = {"X-Assist-Token": internal_token(cfg.token or ""),
               "X-Telegram-Init-Data": h.headers.get("X-Telegram-Init-Data") or "",
               "X-Forwarded-For": h._client(), "Content-Type": "application/json"}
    try:
        conn = http.client.HTTPConnection(host, port, timeout=60)
        conn.request(method, f"/app/{op}" + (f"?{query}" if query else ""), body=body, headers=headers)
        r = conn.getresponse()
        data, ctype = r.read(3_000_000), (r.getheader("Content-Type") or "")
        conn.close()
    except (OSError, http.client.HTTPException):
        return h._json(503, {"error": "The bot isn't reachable right now. Try again in a minute."})
    if not ctype.startswith("application/json"):
        return h._json(502, {"error": "Unexpected answer from the bot."})
    return h._send(r.status, data, ctype, "private, no-store")


def handle(h, cfg) -> bool:
    """True when the request was one of the app pages' API calls (answered here)."""
    u = urlsplit(h.path)
    if not u.path.startswith("/api/app/"):
        return False
    op = u.path[len("/api/app/"):]
    if h.command in ("GET", "HEAD") and op in OPS_GET:
        if not h._authed():
            return True
        if not QUERY_OK.fullmatch(u.query or ""):
            h._json(400, {"error": "Bad request."})
            return True
        _proxy(h, cfg, "GET", op, u.query)
        return True
    if h.command == "POST" and op in OPS_POST:
        if not h._authed():
            return True
        try:
            n = int(h.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0 or n > BIG_BODY.get(op, MAX_BODY):
            h._json(413, {"error": "Too big."})
            return True
        _proxy(h, cfg, "POST", op, "", h.rfile.read(n) if n else b"{}")
        return True
    h._send(404, b"not found", "text/plain")
    return True


def announce(cfg, url: str) -> bool:
    """Tell the bot the dashboard's https address (for the Open buttons on its chat messages)."""
    from leadbot.assist.server import internal_token
    from .assist_view import _upstream
    if not (cfg.token and url and url.startswith("https://")):
        return False
    host, port = _upstream()
    try:
        conn = http.client.HTTPConnection(host, port, timeout=10)
        conn.request("POST", "/app/hello", body=json.dumps({"url": url}).encode(),
                     headers={"X-Assist-Token": internal_token(cfg.token), "Content-Type": "application/json"})
        r = conn.getresponse()
        r.read(2000)
        conn.close()
        return r.status == 200
    except (OSError, http.client.HTTPException) as e:
        log.info("announce address: %s", type(e).__name__)
        return False
