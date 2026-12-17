"""The Telegram chat as a launcher for the Mini App (IMP5; Ray 16 Dec 03:36: "it would be better to keep everything
over to the web app").

Every message the bot sends Ray on its own (pulse, reports, the 06:45 failure report, AI spend warnings, reply alerts,
reply kit, CAPTCHA / by-hand prompts) becomes ONE short line in the chat with an "Open" button that opens the right
page of the app. The full text is kept in the app's Messages (table app_inbox), with the same tap buttons it had.

How each kind arrives is Ray's choice in Settings -> Notifications (appsettings.NOTIFY_KINDS): 'ping' (sound),
'silent' (Telegram's disable_notification) or 'app' (no chat message, app only). Urgent kinds ping by default
(a person replied, a complaint, a spam / health stop, CAPTCHAs waiting); routine ones are silent.

Fallbacks keep nothing from being lost: with no https Mini App address known (WEBAPP_URL, or the address the dashboard
announces, kv 'webapp_url'), or if Telegram refuses the short message, the full text is sent as before. Replies to
Ray's own commands (typed in the chat) are answered in full, as before ('direct').
"""
from __future__ import annotations

import html
import json
import logging
import os
import re
import threading
from contextlib import contextmanager
from typing import Any
from urllib.parse import urlencode

from . import appsettings

log = logging.getLogger("leadbot.notify")

SCHEMA = """
CREATE TABLE IF NOT EXISTS app_inbox (
  id INTEGER PRIMARY KEY,
  ts TEXT NOT NULL DEFAULT (datetime('now')),
  kind TEXT NOT NULL,
  title TEXT NOT NULL,
  body TEXT NOT NULL,                  -- plain text (HTML messages are kept as text)
  buttons TEXT,                        -- JSON [[label, callback data], ...]: the taps the message had
  mode TEXT,                           -- ping | silent | app | full (sent in full: no app address)
  done_at TEXT,
  done_note TEXT
);
CREATE INDEX IF NOT EXISTS app_inbox_ts ON app_inbox(ts);
"""
OPEN_LABEL = "Open"
LAUNCH_LABEL = "Open ConstFix Leads"
LAUNCH_TEXT = "Everything is in the ConstFix Leads app now: reports, quotes, settings. Tap below to open it."
SHORT_MAX = 120

_local = threading.local()
_READY: set[str] = set()


@contextmanager
def direct():
    """Inside: messages go out in full (answers to Ray's own commands and taps in the chat)."""
    prev = getattr(_local, "on", False)
    _local.on = True
    try:
        yield
    finally:
        _local.on = prev


def is_direct() -> bool:
    return bool(getattr(_local, "on", False))


def ensure(db) -> None:
    key = str(getattr(db, "path", id(db)))
    if key not in _READY:
        db.executescript(SCHEMA)
        _READY.add(key)


def app_url(db) -> str | None:
    """The Mini App's https address (root, ending in /), or None."""
    url = (os.environ.get("WEBAPP_URL") or "").strip()
    if not url and db is not None:
        try:
            url = (db.kv_get("webapp_url") or "").strip()
        except Exception:
            url = ""
    if not url.startswith("https://") or any(c in url for c in "\"'<> \n"):
        return None
    return url if url.endswith("/") else url + "/"


def page_url(base: str, page: str, mid: int | None = None) -> str:
    """base + the page: 'assist' (CAPTCHA page), 'tab' or 'tab:sub', with the message id for Messages."""
    if page == "assist":
        return base + "assist"
    tab, _, sub = page.partition(":")
    q = {"p": tab}
    if sub:
        q["s"] = sub
    if mid:
        q["m"] = str(int(mid))
    return base + "?" + urlencode(q)


def plain(text: str, is_html: bool) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", text)) if is_html else text


def short_line(text: str, limit: int = SHORT_MAX) -> str:
    for line in (text or "").splitlines():
        line = re.sub(r"\s+", " ", line).strip()
        if line:
            return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"
    return "New update"


def _buttons(kw: dict) -> list[list[str]]:
    out = []
    for row in kw.get("buttons") or []:
        for b in row:
            try:
                label, data = b
            except (TypeError, ValueError):
                continue
            out.append([str(label)[:40], str(data)[:64]])
    return out[:8]


def store(db, kind: str, text: str, buttons: list, mode: str) -> int:
    ensure(db)
    return db.insert("INSERT INTO app_inbox(kind, title, body, buttons, mode) VALUES (?,?,?,?,?)",
                     (kind, short_line(text, 160), text[:20000], json.dumps(buttons) if buttons else None, mode))


_DIGITS = re.compile(r"\d+")


def same_key(text: str) -> str:
    """What makes two messages 'the same' for merging: the first line with every number blanked ('Live check: forms
    0 in 2h' == 'Live check: forms 0 in 3h'); different firms / words stay different."""
    return _DIGITS.sub("#", short_line(text, 160)).strip().lower()


def sent_lately(db, kind: str, text: str, buttons: list, window_s: int | None = None) -> bool:
    """TG-TIDY: True when the same kind of message, with the same first line (numbers aside) and the same buttons,
    reached the chat in the last hour (ping / silent / sent in full). Only then is a new one kept to the app."""
    ensure(db)
    window_s = appsettings.MERGE_WINDOW_S if window_s is None else window_s
    key, btn = same_key(text), json.dumps(buttons) if buttons else None
    for r in db.all("SELECT title, buttons FROM app_inbox WHERE kind=? AND mode IN ('ping','silent','full') "
                    "AND ts >= datetime('now', ?) ORDER BY id DESC LIMIT 50", (kind, f"-{int(window_s)} seconds")):
        if same_key(r["title"]) == key and (r["buttons"] or None) == btn:
            return True
    return False


def kind_of(kw: dict) -> str:
    k = str(kw.get("kind") or "info")
    return k if k in appsettings.NOTIFY_KINDS else "info"


def route(n, text: str, kw: dict) -> bool:
    """Send `text` the app way (short line + Open, or app only). False = send it in full as before."""
    db = getattr(n, "db", None)
    owner = getattr(n, "owner", None)
    if db is None or not owner or kw.get("photo") or kw.get("chat_id"):
        return False
    base = app_url(db)
    if not base:
        return False
    kind = kind_of(kw)
    body = plain(text, bool(kw.get("html")))
    buttons = _buttons(kw)
    try:
        mode = appsettings.notify_mode(db, kind)
        if mode in ("ping", "silent") and appsettings.calm(db) and sent_lately(db, kind, body, buttons):
            mode = "merged"                     # TG-TIDY: the same message reached the chat within the hour
        mid = store(db, kind, body, buttons, mode)
    except Exception as e:
        log.warning("app inbox: %s", type(e).__name__)
        return False
    if mode in ("app", "merged"):
        return True
    page = appsettings.NOTIFY_KINDS[kind][2]
    url = page_url(base, page, mid if page == "inbox" else None)
    keyboard = [[{"text": OPEN_LABEL, "web_app": {"url": url}}]]
    quick = _buttons({"buttons": [kw.get("quick") or []]})[:2]   # one-tap answers on the chat line too (the
    if quick:                                                     # interested-reply alert's "I've answered")
        keyboard.append([{"text": label, "callback_data": data} for label, data in quick])
    payload: dict[str, Any] = {"chat_id": owner, "text": kw.get("short") or short_line(body),
                               "disable_web_page_preview": True, "reply_markup": {"inline_keyboard": keyboard}}
    if mode == "silent":
        payload["disable_notification"] = True
    try:
        r = n.client.post(f"{n.base}/sendMessage", json=payload)
        ok = r.status_code == 200 and bool(r.json().get("ok", False))
    except Exception as e:                      # never log the URL (it holds the token)
        log.warning("short message failed: %s", type(e).__name__)
        ok = False
    if not ok:
        db.execute("UPDATE app_inbox SET mode='full' WHERE id=?", (mid,))
    return ok


def launcher(n, text: str = LAUNCH_TEXT, chat_id: Any = None) -> bool:
    """One short reply with the 'Open ConstFix Leads' button (anything typed in the chat). False without an address."""
    db = getattr(n, "db", None)
    chat = chat_id or getattr(n, "owner", None)
    base = app_url(db)
    if not base or not chat:
        return False
    payload = {"chat_id": chat, "text": text, "disable_web_page_preview": True,
               "reply_markup": {"inline_keyboard": [[{"text": LAUNCH_LABEL, "web_app": {"url": base}}]]}}
    try:
        r = n.client.post(f"{n.base}/sendMessage", json=payload)
        return r.status_code == 200 and bool(r.json().get("ok", False))
    except Exception as e:
        log.warning("launcher reply failed: %s", type(e).__name__)
        return False


def done_by_button(db, data: str, note: str) -> int:
    """A button tapped in the CHAT: the app's messages that carry the same button are done too (no second tap there).
    -> messages marked."""
    ensure(db)
    if not data:
        return 0
    n = 0
    for r in db.all("SELECT id, buttons FROM app_inbox WHERE done_at IS NULL AND buttons LIKE ?",
                    ("%" + json.dumps(str(data)[:64]) + "%",)):
        try:
            if any(b[1] == data for b in json.loads(r["buttons"] or "[]")):
                db.execute("UPDATE app_inbox SET done_at=datetime('now'), done_note=? WHERE id=? AND done_at IS NULL",
                           (note[:300], r["id"]))
                n += 1
        except (ValueError, TypeError, IndexError):
            continue
    return n


# ------------------------------------------------------------------ the app's Messages page
def inbox(db, limit: int = 60, mid: int | None = None) -> dict:
    ensure(db)
    rows = db.all("SELECT * FROM app_inbox ORDER BY id DESC LIMIT ?", (int(limit),))
    items = [_row(r, full=False) for r in rows]
    one = None
    if mid:
        r = db.one("SELECT * FROM app_inbox WHERE id=?", (int(mid),))
        one = _row(r, full=True) if r else None
    labels = {k: v[0] for k, v in appsettings.NOTIFY_KINDS.items()}
    return {"items": items, "item": one, "kinds": labels}


def item(db, mid: int) -> dict | None:
    ensure(db)
    r = db.one("SELECT * FROM app_inbox WHERE id=?", (int(mid),))
    return _row(r, full=True) if r else None


def _row(r, full: bool) -> dict:
    try:
        buttons = json.loads(r["buttons"]) if r["buttons"] and not r["done_at"] else []
    except ValueError:
        buttons = []
    return {"id": r["id"], "ts": r["ts"], "kind": r["kind"], "title": r["title"], "done": bool(r["done_at"]),
            "done_note": r["done_note"] or "", "body": r["body"] if full else r["body"][:4000], "buttons": buttons}
