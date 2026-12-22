"""AI KEY LINK 22 Dec 2026 (Ray: 'send me a link on server to paste it and u automatically put in'): one page with one box,
https://<dashboard>/key/<code>, where Ray pastes the AI key. The code is long and random and only its hash is here; the
link works once, until EXPIRES. The key can only be written: never shown, logged, or sent anywhere but secrets.env (the
same check and the same writer as the app's Calls tab, app_api.voice_keys_save). To make a new link: a new hash + time."""
from __future__ import annotations

import hashlib
import hmac
import html
import http.client
import json
import re
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

LINK_SHA256 = "c0017f75f8a31bdf2a229888d521472b3037b5c6c111234aa2370d92be39cea9"
EXPIRES = datetime(2026, 12, 22, 20, 0, tzinfo=timezone.utc)
USED = "keylink.used"                                    # kv: the hash of the link that has saved a key
MAX_BODY = 2048
_PATH = re.compile(r"/key/([A-Za-z0-9_-]{20,100})")


def live(code: str | None, now: datetime | None = None) -> bool:
    """This is the current link's code and it hasn't run out (used or not is the bot's to say)."""
    got = hashlib.sha256(str(code or "").encode()).hexdigest()
    return bool(LINK_SHA256) and hmac.compare_digest(got, LINK_SHA256) and (now or datetime.now(timezone.utc)) < EXPIRES


# ---------------------------------------------------------------- the bot's side (POST /app/keylink, internal token)
def save(ctx, body: dict) -> tuple[int, dict]:
    from .app_api import voice_keys_save
    if not live(body.get("code")) or ctx.db.kv_get(USED) == LINK_SHA256:
        return 404, {"error": "This link has been used or has run out. Ask for a new one."}
    value = body.get("value")
    if not isinstance(value, str) or not value.strip():
        return 400, {"error": "The box was empty. Paste the key and press Save."}
    code, out = voice_keys_save(ctx, {"values": {"LLM_KEY": value}, "generate": []}, "one-time link")
    if code != 200:
        return code, {"error": out.get("error") or "Not saved. Try again."}
    ctx.db.kv_set(USED, LINK_SHA256)
    return 200, {"ok": True, "text": "Saved. The bot restarts by itself in about a minute." if out.get("changed") else
                 "That key was saved already. Nothing changed."}


# ---------------------------------------------------------------- the page (dashboard container)
CSP = "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
_STYLE = """body{font-family:system-ui,Segoe UI,Arial;max-width:520px;margin:32px auto;padding:0 16px;color:#262626;background:#F6F5F3}
.box{background:#fff;padding:18px 20px;border-radius:10px}h1{font-size:22px}label{font-weight:600;display:block;margin:6px 0}
input{width:100%;padding:12px;font-size:16px;border:1px solid #bbb;border-radius:6px;box-sizing:border-box}
button{margin-top:16px;width:100%;background:#D90000;color:#fff;border:0;padding:14px;font-size:17px;border-radius:8px}
.ok{color:#0a7d32;font-weight:600}.err{color:#b00000;font-weight:600}"""


def _page(h, status: int, inner: str) -> None:
    body = ("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
            "<meta name=robots content=noindex><title>ConstFix: AI key</title>"
            f"<style>{_STYLE}</style><h1>ConstFix: AI key</h1><div class=box>{inner}</div>").encode()
    h.send_response(status)
    for k, v in (("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(body))),
                 ("Cache-Control", "no-store"), ("Content-Security-Policy", CSP), ("X-Content-Type-Options", "nosniff"),
                 ("Referrer-Policy", "no-referrer")):
        h.send_header(k, v)
    h.end_headers()
    if h.command != "HEAD":
        h.wfile.write(body)


def _form(note: str = "") -> str:
    return (f"{note}<form method=post><label for=k>AI key</label><input id=k name=k type=password autocomplete=off "
            "autocapitalize=off spellcheck=false placeholder='Paste the key here' required autofocus>"
            "<button type=submit>Save</button></form><p>It goes straight to your own server and is never shown again.</p>")


def _to_bot(cfg, code: str, value: str) -> tuple[int, dict]:
    from .assist.server import internal_token
    from .webapp.assist_view import _upstream
    host, port = _upstream()
    try:
        conn = http.client.HTTPConnection(host, port, timeout=30)
        conn.request("POST", "/app/keylink", body=json.dumps({"code": code, "value": value}).encode(),
                     headers={"X-Assist-Token": internal_token(cfg.token or ""), "Content-Type": "application/json"})
        r = conn.getresponse()
        out = json.loads(r.read(20_000) or b"{}")
        conn.close()
        return r.status, out if isinstance(out, dict) else {}
    except (OSError, http.client.HTTPException, ValueError):
        return 503, {"error": "The bot isn't reachable right now. Try again in a minute."}


def handle(h, cfg) -> bool:
    """True when the request was for /key/... (answered here). A wrong or old code looks like any missing page."""
    path = urlsplit(h.path).path
    if not path.startswith("/key/"):
        return False
    m = _PATH.fullmatch(path)
    if not m or not live(m.group(1)):
        h._send(404, b"not found", "text/plain")
        return True
    if h.command in ("GET", "HEAD"):
        _page(h, 200, _form())
        return True
    try:
        n = int(h.headers.get("Content-Length") or 0)
    except ValueError:
        n = -1
    if h.command != "POST" or not 0 < n <= MAX_BODY:
        h._send(413 if h.command == "POST" else 405, b"not allowed", "text/plain")
        return True
    value = (parse_qs(h.rfile.read(n).decode("utf-8", "replace")).get("k") or [""])[0].strip()
    code, out = _to_bot(cfg, m.group(1), value)
    if code == 200:
        _page(h, 200, f"<p class=ok>{html.escape(str(out.get('text') or 'Saved.'))}</p><p>You can close this page.</p>")
    else:
        _page(h, code, _form(f"<p class=err>{html.escape(str(out.get('error') or 'Not saved. Try again.'))}</p>"))
    return True
