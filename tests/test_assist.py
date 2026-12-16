"""Agent 14: CAPTCHA assist. Local pages only (tests/fixtures/assist): a text CAPTCHA, a maths question and a fake
'checkbox' widget. No real CAPTCHA service is ever loaded, and the bot never fills a CAPTCHA itself: the tests play
Ray's part (tapping / typing what a person would)."""
import json
import os
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

import pytest

import leadbot.outreach_mail
from leadbot.assist import core
from leadbot.assist import server as asrv
from leadbot.assist import telegram as atg
from leadbot.assist.session import (AssistError, Manager, GUARD_JS, clean_text, same_site, tap_point)
from leadbot.context import UK
from leadbot.facts import OPT_OUT_LINE, SIGN_OFF
from leadbot.webapp import auth

FIX = Path(__file__).parent / "fixtures" / "assist"
TUESDAY_10AM = datetime(2026, 12, 15, 10, 0, tzinfo=UK)
TOKEN = "123456789:AAFakeTokenForTestsOnly_abcdefghijklmnop"
OWNER = 777000111
BODY = ("Hello,\n\nI saw on your website that you look after 40 blocks in Hackney. ConstFix Ltd is a London repairs and "
        "maintenance contractor for managing agents. Could we be added to your approved contractor list?\n\n"
        f"{OPT_OUT_LINE}\n\n{SIGN_OFF}\nRay")
ANSWERS = {"captcha_code": "K7PX2", "quiz": "7", "captcha_token": "human-ok"}


class Site(BaseHTTPRequestHandler):
    posts: list = []

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="text/html", headers=()):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self):
        p = self.path.split("?")[0].lstrip("/")
        f = FIX / p
        if p and f.is_file():
            return self._send(200, f.read_text(), "image/svg+xml" if p.endswith(".svg") else "text/html")
        self._send(404, "not found")

    def do_POST(self):
        data = {k: v[0] for k, v in parse_qs(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()).items()}
        Site.posts.append(data)
        if all(data.get(k) == v for k, v in ANSWERS.items() if k in data):
            return self._send(303, "", headers=[("Location", "/thanks.html")])
        self._send(200, "<html><body><h1>Contact us</h1><p class='error'>Error: the security check was wrong. "
                        "Please check it and try again.</p></body></html>")


class _FormsWindow:
    """ctx.limits with a different forms.window (the live config runs forms - and so CAPTCHA help - 24/7)."""

    def __init__(self, base, window):
        self._base, self._window = base, window

    def get(self, *keys, default=None):
        if keys == ("forms", "window"):
            return self._window
        return self._base.get(*keys, default=default)

    def __getattr__(self, name):
        return getattr(self._base, name)


WEEKDAY_DAYTIME = {"days": [0, 1, 2, 3, 4], "start": "08:00", "end": "17:30", "skip_bank_holidays": True}


def narrow_forms_window(actx):
    actx.limits = _FormsWindow(actx.limits, WEEKDAY_DAYTIME)


@pytest.fixture(scope="module")
def site():
    if not os.environ.get("CHROME_PATH") and Path("/usr/bin/google-chrome").exists():
        os.environ["CHROME_PATH"] = "/usr/bin/google-chrome"
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture
def actx(ctx, monkeypatch):
    """Assist on, in the send window, live (not dry run), with the gate hook stood in for (see test_assist_patch.py
    for the real patched gate)."""
    ctx.now = lambda: TUESDAY_10AM
    ctx.settings.dry_run = False
    Site.posts.clear()
    calls = []

    def gate(c, fid, kind):
        calls.append((fid, kind))
        return (c.db.kv_get(f"gate_block_{fid}") is None, "test gate")

    def write_message(c, firm_id, kind="first", channel="email"):
        assert channel == "form"
        return c.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status) VALUES (?,?,?,?,?)",
                           (firm_id, channel, kind, BODY, "drafted"))

    monkeypatch.setattr(core, "gate_hooked", lambda: True)
    monkeypatch.setattr(core, "gate", gate)
    monkeypatch.setattr(leadbot.outreach_mail, "write_message", write_message, raising=False)
    core.set_on(ctx, True)
    ctx.gate_calls = calls
    return ctx


def add_firm(ctx, site, page, *, notes=None, **cols):
    name = cols.pop("key", page.split(".")[0])
    n = {"has_form": True, "captcha": True, "usable": False, "captcha_signals": ["field:Type the characters"]}
    n.update(notes or {})
    row = {"name": f"{name.title()} Ltd", "domain": f"{name}.test", "website": f"{site}/{page}", "source": "test",
           "status": "verified", "channel": "form", "score": 1.0, "form_url": f"{site}/{page}", "is_corporate": 1,
           "form_notes": json.dumps(n)}
    row.update(cols)
    return ctx.db.insert(f"INSERT INTO firms({','.join(row)}) VALUES ({','.join('?' * len(row))})", list(row.values()))


def ready(mgr, s, timeout=90):
    st = mgr.wait(s.sid, timeout)
    assert st["state"] == "ready", st
    return st


def png_size(png: bytes) -> tuple[int, int]:
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    return int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")


# ---------------------------------------------------------------- settings, queue, fail closed
def test_off_by_default_and_fail_closed(ctx, monkeypatch):
    ctx.now = lambda: TUESDAY_10AM
    assert not core.is_on(ctx) and core.daily_max(ctx) == 100
    assert core.set_max(ctx, 500) == 250 and core.set_max(ctx, -3) == 0 and core.set_max(ctx, 250) == 250
    fid = add_firm(ctx, "http://x.test", "contact.html")
    core.set_on(ctx, True)
    # the gate in this branch has no assist hook yet: nothing is offered and nothing can be opened
    if not core.gate_hooked():
        assert core.gate(ctx, fid, "first")[0] is False
        assert core.candidates(ctx) == [] and core.candidate(ctx, fid) is None
        with pytest.raises(AssistError, match="send gate"):
            Manager(ctx).open(fid)
    core.set_on(ctx, False)
    monkeypatch.setattr(core, "gate_hooked", lambda: True)
    monkeypatch.setattr(core, "gate", lambda *a: (True, "ok"))
    assert core.candidates(ctx) == []                                  # off -> empty
    with pytest.raises(AssistError, match="off"):
        Manager(ctx).open(fid)


def test_candidates_follow_the_forms_rules(actx):
    db, site = actx.db, "http://x.test"
    good = add_firm(actx, site, "good.html", score=5)
    text = add_firm(actx, site, "texty.html", score=4)
    add_firm(actx, site, "nocap.html", notes={"captcha": False, "usable": True})            # forms lane does it
    add_firm(actx, site, "sole.html", is_corporate=0)                                        # PECR
    add_firm(actx, site, "rej.html", status="rejected")
    add_firm(actx, site, "mail.html", channel="email")                                       # the checker chose email
    add_firm(actx, site, "nosales.html", notes={"no_solicitation": True})
    add_firm(actx, site, "cv.html", notes={"careers": True})
    add_firm(actx, site, "addr.html", notes={"unfillable_required": ["Property address"]})
    add_firm(actx, site, "steps.html", notes={"multi_step": True})
    tick = add_firm(actx, site, "tick.html", notes={"tickbox": True})
    blocked = add_firm(actx, site, "gated.html", score=9)
    db.kv_set(f"gate_block_{blocked}", "1")                                                 # send_gate says no
    assert [c["firm_id"] for c in core.candidates(actx)] == [good, text]
    assert all(c["kind"] == "first" for c in core.candidates(actx))
    actx.settings.allow_privacy_tickbox = True
    assert tick in [c["firm_id"] for c in core.candidates(actx)]
    actx.settings.allow_privacy_tickbox = None
    # one gate run per firm per day for lists (the gate runs again on open and before the click)
    n = len(actx.gate_calls)
    core.candidates(actx)
    assert len(actx.gate_calls) == n
    core.mark_tried(actx, good)                                                              # done today
    assert [c["firm_id"] for c in core.candidates(actx)] == [text]
    core.set_max(actx, 0)
    assert core.candidates(actx) == []
    core.set_max(actx, 100)
    # its own cap: the forms lane's 250 a day don't use it up (Ray 15:35)
    actx.tunables.set(["forms", "per_day"], 0, "test")
    assert core.room_today(actx) == 100
    assert core.candidate(actx, text)["captcha"] == "text"
    assert core.captcha_kind({"captcha_signals": ["https://www.google.com/recaptcha/api.js"]}) == "reCAPTCHA"


def test_requeue_needs_checker_hook(actx, monkeypatch):
    fid = add_firm(actx, "http://x.test", "only.html", status="rejected",
                   reject_reason=core.REJECT_PREFIX + ": recaptcha)")
    other = add_firm(actx, "http://x.test", "dead.html", status="rejected", reject_reason="no website")
    if not core.checker_hooked():
        assert core.requeue_captcha_rejects(actx) == 0
    monkeypatch.setattr(core, "checker_hooked", lambda: True)
    assert core.requeue_captcha_rejects(actx) == 1
    assert actx.db.scalar("SELECT status FROM firms WHERE id=?", (fid,)) == "found"
    assert actx.db.scalar("SELECT status FROM firms WHERE id=?", (other,)) == "rejected"


def test_small_guards():
    assert tap_point((100, 50, 200, 100), 0.5, 0.5) == (200.0, 100.0)
    assert tap_point((100, 50, 200, 100), 1, 1) == (299.0, 149.0)                # never past the picture
    for bad in ((1.01, 0.5), (-0.1, 0.5), (0.5, 2), ("nan", 0.5), (None, 0.1), (float("inf"), 0)):
        with pytest.raises(AssistError):
            tap_point((100, 50, 200, 100), *bad)
    assert clean_text(" K7PX2 ") == "K7PX2"
    for bad in ("", "x" * 65, "a\nb", "a\x00", 42, None):
        with pytest.raises(AssistError):
            clean_text(bad)
    allowed = {"acme.test", "127.0.0.1"}
    assert same_site("https://www.acme.test/thanks", allowed) and same_site("http://127.0.0.1:8000/x", allowed)
    assert not same_site("https://evil.example/acme.test", allowed) and not same_site("http://localhost/", allowed)


def test_tap_guard_in_a_real_page(site):
    """Where a tap lands: the form's send button, links, other tick boxes and dropdowns are never tapped."""
    from playwright.sync_api import sync_playwright
    html = ("<form><input type=checkbox id=mk style='position:absolute;left:10px;top:10px;width:30px;height:30px'>"
            "<label style='position:absolute;left:10px;top:60px'><input type=checkbox name=captcha_ok> human</label>"
            "<a href='/x' style='position:absolute;left:100px;top:10px;width:60px;height:30px;display:block'>link</a>"
            "<button style='position:absolute;left:200px;top:10px;width:60px;height:30px'>Send</button>"
            "<select style='position:absolute;left:300px;top:10px;width:60px;height:30px'><option>a</select>"
            "<div class=captcha style='position:absolute;left:400px;top:10px;width:60px;height:30px'>tick</div></form>")
    kw = {"headless": True}
    if os.environ.get("CHROME_PATH"):
        kw["executable_path"] = os.environ["CHROME_PATH"]
    with sync_playwright() as p:
        b = p.chromium.launch(**kw)
        pg = b.new_page()
        pg.set_content(html)
        at = lambda x, y: pg.evaluate(GUARD_JS, [x, y])
        assert at(25, 25) == "tickbox" and at(130, 25) == "link" and at(230, 25) == "submit"
        assert at(330, 25) == "select" and at(430, 25) == "ok" and at(20, 68) == "ok"
        b.close()


# ---------------------------------------------------------------- end to end with a browser (Ray's part played here)
def test_maths_question_validation_then_wrong_answer_submits_only_once(actx, site):
    fid = add_firm(actx, site, "sum.html")
    mgr = Manager(actx)
    s = mgr.open(fid)
    st = ready(mgr, s)
    w, h = png_size(s.png)
    assert (w, h) == (st["w"], st["h"]) and w < 1280 and h < 400         # only the CAPTCHA area, not the page
    assert st["text_field"] and st["captcha"] == "text"
    mid = actx.db.scalar("SELECT id FROM messages WHERE firm_id=?", (fid,))
    m = actx.db.one("SELECT * FROM messages WHERE id=?", (mid,))
    assert m["status"] == "drafted" and m["variant"] == "assist" and m["kind"] == "first"
    assert Path(m["screenshot_path"]).exists()                            # the filled form page, kept on the server
    # Done before answering: the browser's own check stops it; nothing is clicked or posted
    st = mgr.action(s.sid, "submit")
    assert st["state"] == "ready" and "missing" in st["msg"] and Site.posts == []
    assert actx.db.scalar("SELECT status FROM messages WHERE id=?", (mid,)) == "drafted"
    st = mgr.action(s.sid, "type", {"text": "8"})                         # Ray gets the sum wrong
    st = mgr.action(s.sid, "submit")
    assert st["state"] == "failed" and st["result"]["status"] == "failed"
    assert len(Site.posts) == 1 and Site.posts[0]["quiz"] == "8"
    assert Site.posts[0]["your-name"] == "Ray" and Site.posts[0]["your-email"] == "sales@constfix.co.uk"
    m = actx.db.one("SELECT * FROM messages WHERE id=?", (mid,))
    assert m["status"] == "failed" and m["sent_at"] is None              # not a contact
    assert actx.db.scalar("SELECT status FROM firms WHERE id=?", (fid,)) == "verified"
    with pytest.raises(AssistError):                                      # once: no second click
        mgr.action(s.sid, "submit")
    assert len(Site.posts) == 1
    assert core.candidate(actx, fid) is None                              # not offered again today


def test_fake_checkbox_widget_taps_guards_and_navigation_block(actx, site):
    fid = add_firm(actx, site, "widget.html", notes={"captcha_signals": ["node:DIV fake-captcha captcha-box"]})
    mgr = Manager(actx)
    s = mgr.open(fid)
    st = ready(mgr, s)
    assert not st["text_field"] and st["w"] < 500 and st["h"] < 200
    seq = st["seq"]
    for x, y in ((1.5, 0.5), (0.5, -0.2), ("x", 0.5)):                   # outside the picture: refused
        with pytest.raises(AssistError, match="outside"):
            mgr.action(s.sid, "tap", {"x": x, "y": y, "seq": seq})
    with pytest.raises(AssistError, match="changed"):                     # an old picture's tap: refused
        mgr.action(s.sid, "tap", {"x": 0.3, "y": 0.5, "seq": seq - 1})
    seq = s.seq
    with pytest.raises(AssistError, match="link"):                        # the widget's own links: never
        mgr.action(s.sid, "tap", {"x": 0.75, "y": 0.5, "seq": seq})
    with pytest.raises(AssistError, match="answer box"):                  # nothing to type into
        mgr.action(s.sid, "type", {"text": "hello"})
    with pytest.raises(AssistError, match="Only"):
        mgr.action(s.sid, "key", {"key": "Enter"})                        # Enter could send the form: never
    st = mgr.action(s.sid, "tap", {"x": 0.3, "y": 0.5, "seq": seq})       # Ray ticks the box
    assert st["state"] == "ready" and st["seq"] > seq
    assert s.blocked_nav >= 1 and s.page.url.startswith(site)             # the widget tried to leave: blocked
    st = mgr.action(s.sid, "submit")
    assert st["state"] == "done" and st["result"]["status"] == "sent", st
    assert Site.posts[-1]["captcha_token"] == "human-ok"
    taps = [json.loads(r["data"]) for r in actx.db.all("SELECT data FROM events WHERE type='assist_input'")]
    assert [t["op"] for t in taps].count("tap") >= 2 and all("text" not in t for t in taps)
    closed = json.loads(actx.db.scalar("SELECT data FROM events WHERE type='assist_closed' ORDER BY id DESC LIMIT 1"))
    assert closed["blocked_navigations"] >= 1


def test_session_timeout_and_limits(actx, site):
    a = add_firm(actx, site, "sum.html", key="suma")
    b = add_firm(actx, site, "text.html", key="textb")
    mgr = Manager(actx, idle_s=2, max_sessions=1)
    s = mgr.open(a)
    with pytest.raises(AssistError, match="already open"):
        mgr.open(a)
    with pytest.raises(AssistError, match="open already"):                # max sessions at a time
        mgr.open(b)
    ready(mgr, s)
    t_end = time.monotonic() + 3.5                                          # idle_s=2: closed within 3.5 s (polled,
    while time.monotonic() < t_end and not (s.state == "closed" and s.page is None and s._bsess is None):  # not slept)
        time.sleep(0.05)
    assert s.state == "closed" and "5 minutes" in s.msg
    assert s.page is None and s._bsess is None                              # browser and context gone
    m = actx.db.one("SELECT * FROM messages WHERE firm_id=?", (a,))
    assert m["status"] == "blocked" and "timeout" in m["blocked_reason"] and Site.posts == []
    assert core.candidate(actx, a) is not None                              # the item stays for later
    with pytest.raises(AssistError):
        mgr.action(s.sid, "tap", {"x": 0.5, "y": 0.5, "seq": 1})
    # dry run: everything is filled, nothing is submitted
    actx.settings.dry_run = True
    s2 = mgr.open(b)
    ready(mgr, s2)
    st = mgr.action(s2.sid, "type", {"text": "K7PX2"})
    st = mgr.action(s2.sid, "submit")
    assert st["result"]["status"] == "dry_run" and Site.posts == []
    assert actx.db.scalar("SELECT status FROM messages WHERE firm_id=?", (b,)) == "dry_run"


def test_outside_the_send_window_or_paused(actx, site):
    from leadbot.forms.submit import _not_now
    fid = add_firm(actx, site, "sum.html")
    actx.now = lambda: datetime(2026, 12, 15, 19, 0, tzinfo=UK)
    if actx.limits.get("forms", "window", default=None):            # forms (and CAPTCHA help) follow forms.window
        win = actx.limits.get("forms", "window")
        assert (_not_now(actx) is None) == (1 in win["days"] and win["start"] <= "19:00" < win["end"])
    narrow_forms_window(actx)
    with pytest.raises(AssistError, match="outside send window"):
        Manager(actx).open(fid)
    actx.now = lambda: TUESDAY_10AM
    actx.db.kv_set("paused", "1")
    with pytest.raises(AssistError, match="paused"):
        Manager(actx).open(fid)


# ---------------------------------------------------------------- Telegram: typed CAPTCHA right in the chat
class FakeClient:
    def __init__(self):
        self.calls = []

    def post(self, url, data=None, files=None, json=None):
        self.calls.append((url.rsplit("/", 1)[1], data or json, bool(files)))
        return type("R", (), {"status_code": 200})()


class FakeNotifier:
    def __init__(self):
        self.client, self.base, self.owner, self.sent = FakeClient(), "https://api.telegram.org/botX", OWNER, []

    def send(self, text, **kw):
        self.sent.append(text)


def test_telegram_text_captcha_flow(actx, site, monkeypatch):
    import leadbot.assist.telegram as T
    fid = add_firm(actx, site, "text.html", key="texty")
    mgr = Manager(actx)
    monkeypatch.setattr(T, "manager", lambda c: mgr)
    n = FakeNotifier()
    assert not atg.handle_text(actx, n, "hello")                           # nothing waiting: not consumed
    assert not atg.handle_callback(actx, n, "qsent:1")                     # not ours
    T._chat_next(actx, n)                                                 # the '⌨️ Type ... here' button
    sid = actx.db.kv_get(T.WAIT_KEY)
    assert sid and n.client.calls[-1][0] == "sendPhoto" and n.client.calls[-1][2]
    assert atg.handle_text(actx, n, "K7PX2")                              # Ray's reply goes into the CAPTCHA box
    assert "assist_ok:" + sid in n.client.calls[-1][1]["reply_markup"]
    assert not atg.handle_text(actx, n, "/status")                          # commands still work
    T._submit(actx, n, sid)                                               # ✅ Done - submit
    post = Site.posts[-1]
    assert post["captcha_code"] == "K7PX2" and post["your-name"] == "Ray" and post.get("hp_website", "") == ""
    assert "news" not in post                                              # marketing box never ticked
    m = actx.db.one("SELECT * FROM messages WHERE firm_id=?", (fid,))
    assert m["status"] == "sent" and m["variant"] == "assist" and m["sent_at"] and Path(m["screenshot_path"]).exists()
    assert actx.db.scalar("SELECT status FROM firms WHERE id=?", (fid,)) == "contacted"
    ev = actx.db.one("SELECT * FROM events WHERE type='form_sent' AND firm_id=?", (fid,))
    assert ev["source"] == "assist" and json.loads(ev["data"])["variant"] == "assist"
    assert core.sent_today(actx) == 1 and core.done_today(actx) == 1 and "1" in core.report_line(actx)
    assert actx.db.kv_get(T.WAIT_KEY) is None and "Sent" in n.client.calls[-1][1]["text"]
    with pytest.raises(AssistError):
        mgr.action(sid, "submit")                                          # once only
    assert len(Site.posts) == 1


def test_telegram_command_and_prompt(actx, monkeypatch):
    n = FakeNotifier()
    assert "off" in atg.command(actx, "off") and not core.is_on(actx)
    assert "on" in atg.command(actx, "on") and core.is_on(actx)
    assert "25" in atg.command(actx, "max 25") and core.daily_max(actx) == 25
    assert "Usage" in atg.command(actx, "max lots")
    assert "ON" in atg.command(actx, "")
    add_firm(actx, "http://x.test", "one.html")
    add_firm(actx, "http://x.test", "two.html", notes={"captcha_signals": ["https://www.google.com/recaptcha/api.js"]})
    monkeypatch.setenv("WEBAPP_URL", "https://dash.example/")
    assert core.get_where(actx) == "extension"                          # default: Ray's Edge
    assert atg.maybe_prompt(actx, n)                                     # 10:00 slot
    assert "open Edge on your laptop and press Start in the ConstFix helper" in n.sent[-1]
    assert not n.client.calls                                            # no picture buttons
    actx.db.execute("DELETE FROM kv WHERE key LIKE 'assist_prompt:%'")
    assert "Phone pictures on" in atg.command(actx, "phone") and core.get_where(actx) == "auto"
    actx.now = lambda: datetime(2026, 12, 15, 9, 0, tzinfo=UK)
    assert not atg.maybe_prompt(actx, n)                                   # before the first slot
    actx.now = lambda: TUESDAY_10AM
    assert atg.maybe_prompt(actx, n)
    kind, data, _ = n.client.calls[-1]
    markup = json.loads(data["reply_markup"])
    assert kind == "sendMessage" and data["text"].startswith("🧩 2 CAPTCHA forms ready")
    assert markup["inline_keyboard"][0][0]["web_app"]["url"] == "https://dash.example/assist"
    assert markup["inline_keyboard"][1][0]["callback_data"] == "assist_chat"
    assert not atg.maybe_prompt(actx, n)                                   # once per slot
    actx.now = lambda: datetime(2026, 12, 15, 15, 0, tzinfo=UK)
    assert atg.maybe_prompt(actx, n) and not atg.maybe_prompt(actx, n)      # at most twice a day
    actx.now = lambda: datetime(2026, 12, 16, 18, 0, tzinfo=UK)
    narrow_forms_window(actx)
    assert not atg.maybe_prompt(actx, n)                                   # outside the forms window
    assert sum(1 for c in n.client.calls if c[0] == "sendMessage") == 2


# ---------------------------------------------------------------- the HTTP API (leadbot side) and the dashboard proxy
def init_data(user_id=OWNER):
    fields = {"auth_date": str(int(time.time()) - 60), "query_id": "AAH1",
              "user": json.dumps({"id": user_id, "first_name": "Ray"}, separators=(",", ":"))}
    return auth.sign(fields, TOKEN)


def call(url, headers=None, body=None, method=None):
    req = urllib.request.Request(url, data=body, headers=headers or {}, method=method or ("POST" if body else "GET"))
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


@pytest.fixture
def api(actx):
    actx.settings.telegram_token = TOKEN
    actx.db.kv_set("telegram_owner_id", str(OWNER))
    mgr = Manager(actx)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), asrv.make_handler(actx, mgr))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", mgr
    srv.shutdown()


def test_internal_api_owner_only(api, actx):
    base, mgr = api
    good = {"X-Assist-Token": asrv.internal_token(TOKEN), "X-Telegram-Init-Data": init_data()}
    add_firm(actx, "http://x.test", "one.html")
    code, _, body = call(base + "/assist/list", good)
    d = json.loads(body)
    assert code == 200 and d["on"] and [i["name"] for i in d["items"]] == ["One Ltd"]
    assert TOKEN not in body.decode() and TOKEN.split(":")[1] not in body.decode()
    assert call(base + "/assist/list", {**good, "X-Telegram-Init-Data": init_data(42)})[0] == 403   # not Ray
    assert call(base + "/assist/list", {**good, "X-Assist-Token": "x" * 64})[0] == 403              # not the dashboard
    assert call(base + "/assist/list", {"X-Telegram-Init-Data": init_data()})[0] == 403
    assert call(base + "/assist/state?sid=../../etc", good)[0] == 400
    assert call(base + "/assist/state?sid=" + "a" * 24, good)[0] == 409                           # no such session
    assert call(base + "/assist/tap", good, b'{"sid":"' + b"a" * 24 + b'","x":0.5,"y":0.5,"seq":1}')[0] == 409
    assert call(base + "/assist/open", good, b"{" + b" " * 3000 + b"}")[0] == 413
    assert call(base + "/assist/open", good, b"[1]")[0] == 400
    assert call(base + "/assist/other", good, b"{}")[0] == 404
    assert call(base + "/assist/open", good, b"{}", method="PUT")[0] == 405
    for _ in range(20):
        call(base + "/assist/list", {**good, "X-Telegram-Init-Data": init_data(42)})
    assert call(base + "/assist/list", {**good, "X-Telegram-Init-Data": init_data(42)})[0] == 429
    assert call(base + "/assist/list", good)[0] == 200                       # Ray is never locked out


@pytest.fixture
def web(api, actx, monkeypatch):
    """The dashboard server with the two assist hook lines in do_GET / do_POST, proxying to the assist API."""
    from leadbot.webapp import assist_view, server
    base, _ = api
    (actx.settings.data_dir / "secrets.env").write_text(f"TELEGRAM_TOKEN={TOKEN}\nDRY_RUN=0\n")
    monkeypatch.delenv("TELEGRAM_TOKEN", raising=False)
    monkeypatch.setenv("ASSIST_URL", base)
    cfg = server.Config(actx.settings.data_dir, actx.settings.limits_path)
    H = server.make_handler(cfg)

    class Hooked(H):                 # = the two hook lines in webapp/server.py
        def do_GET(self):
            if assist_view.handle(self, cfg):
                return None
            return H.do_GET(self)

        def do_POST(self):
            if assist_view.handle(self, cfg):
                return None
            return H.do_POST(self)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Hooked)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_dashboard_page_and_proxy(web, actx, monkeypatch):
    add_firm(actx, "http://x.test", "one.html")
    code, h, body = call(web + "/assist")
    assert code == 200 and b"/assist.js" in body and "frame-ancestors" in h["Content-Security-Policy"]
    assert call(web + "/assist.js")[0] == 200
    assert call(web + "/api/assist/list")[0] == 403
    assert call(web + "/api/assist/list", {"X-Telegram-Init-Data": init_data(42)})[0] == 403
    code, h, body = call(web + "/api/assist/list", {"X-Telegram-Init-Data": init_data()})
    assert code == 200 and json.loads(body)["items"][0]["name"] == "One Ltd" and h["Cache-Control"] == "private, no-store"
    assert call(web + "/api/assist/state?sid=x;rm", {"X-Telegram-Init-Data": init_data()})[0] == 400
    assert call(web + "/api/assist/open", {"X-Telegram-Init-Data": init_data()}, b"{" + b" " * 3000 + b"}")[0] == 413
    assert call(web + "/api/assist/nope", {"X-Telegram-Init-Data": init_data()}, b"{}")[0] == 404
    assert call(web + "/", {})[0] == 200                                 # the rest of the dashboard unchanged
    assert call(web + "/api/dashboard", {}, b"{}")[0] == 405
    monkeypatch.setenv("ASSIST_URL", "http://127.0.0.1:9")              # the bot is down
    assert call(web + "/api/assist/list", {"X-Telegram-Init-Data": init_data()})[0] == 503


STUB_TG = ("window.Telegram = {WebApp: {initData: %s, ready() {}, expand() {}, "
           "showConfirm(text, cb) { window.__asked = text; cb(true); }}};")


def test_mini_app_page_end_to_end(web, actx, site):
    """The real page in a browser (Telegram's script stubbed): Solve -> picture -> tap the CAPTCHA -> Done -> sent."""
    from playwright.sync_api import sync_playwright
    fid = add_firm(actx, site, "widget.html", notes={"captcha_signals": ["node:DIV fake-captcha captcha-box"]})
    core.set_where(actx, "server")                                     # the phone picture flow (backup)
    kw = {"headless": True}
    if os.environ.get("CHROME_PATH"):
        kw["executable_path"] = os.environ["CHROME_PATH"]
    with sync_playwright() as p:
        b = p.chromium.launch(**kw)
        pg = b.new_page(viewport={"width": 390, "height": 800})
        pg.route("https://telegram.org/**", lambda r: r.fulfill(
            status=200, content_type="application/javascript", body=STUB_TG % json.dumps(init_data())))
        pg.goto(web + "/assist")
        pg.get_by_role("button", name="Solve").click()
        ready_js = "() => { const i = document.querySelector('#pic'); return i && !i.hidden && i.naturalWidth > 0; }"
        pg.wait_for_function(ready_js, timeout=90_000)
        box = pg.locator("#pic").bounding_box()
        assert box["width"] <= 390
        pg.mouse.click(box["x"] + box["width"] * 0.3, box["y"] + box["height"] * 0.5)      # Ray ticks the box
        pg.wait_for_function("() => !document.querySelector('#done').disabled", timeout=30_000)
        pg.wait_for_timeout(500)
        pg.locator("#done").click()
        pg.wait_for_function("() => /Sent/.test(document.querySelector('#msg').textContent)", timeout=60_000)
        assert "once" in pg.evaluate("window.__asked")
        b.close()
    assert Site.posts and Site.posts[-1]["captcha_token"] == "human-ok"
    assert actx.db.scalar("SELECT status FROM messages WHERE firm_id=?", (fid,)) == "sent"



# ---------------------------------------------------------------- driver (b): Ray's home worker (agent 15's side faked)
def tiny_png(w=120, h=60, color=(200, 200, 200)) -> str:
    import base64
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


def test_device_keys_are_hashed_and_revocable(ctx):
    ctx.now = lambda: TUESDAY_10AM
    key = core.new_device_key(ctx, "Ray's PC <script>")
    assert key.startswith("cfx_") and key not in (ctx.db.kv_get(core.KEYS_KV) or "")        # only a hash is kept
    kid = core.check_device_key(ctx, key)
    assert kid and core.devices(ctx)[0]["label"] == "Ray's PC script"
    assert core.check_device_key(ctx, key[:-1] + ("A" if key[-1] != "A" else "B")) is None
    assert core.check_device_key(ctx, "nonsense") is None and core.check_device_key(ctx, None) is None
    assert core.revoke_device_keys(ctx) == 1 and core.check_device_key(ctx, key) is None
    msg = atg.command(ctx, "pc")
    k2 = next(w for w in msg.split() if w.startswith("cfx_"))
    assert core.check_device_key(ctx, k2) and "removed" in atg.command(ctx, "pc off")


def test_home_worker_job_end_to_end(actx):
    from leadbot.assist import remote
    fid = add_firm(actx, "https://homey.test", "contact", key="homey",
                   notes={"captcha_signals": ["https://www.google.com/recaptcha/api.js"],
                          "fields": [{"label": "Message", "type": "textarea", "role": "message", "required": True}]})
    mgr = Manager(actx)
    with pytest.raises(AssistError, match="PC isn't connected"):
        mgr.open(fid, where="pc")
    assert mgr.resolve_where("auto") == "server"
    assert mgr.worker_poll("dev1", {"name": "Ray-PC"}, 0) == {"job": None, "actions": [], "server_time": mgr.worker_poll("dev1", {}, 0)["server_time"]}
    assert mgr.resolve_where("auto") == "pc"                         # auto: My PC while it's online
    s = mgr.open(fid)                                                 # where = auto -> pc
    assert s.where == "pc" and s.state == "starting"
    got = mgr.worker_poll("dev1", {}, 5)
    job = got["job"]
    assert job["id"] == s.sid and job["form_url"] == "https://homey.test/contact" and job["kind"] == "first"
    assert job["identity"]["email"] == "sales@constfix.co.uk" and job["identity"]["phone"] == "020 3290 8568"
    assert job["message"] == BODY and job["captcha_kind"] == "reCAPTCHA" and job["privacy_tick_allowed"] is False
    assert all(len(v) <= int(k) for k, v in job["message_fits"].items()) and job["rules"]
    assert "homey.test" in job["allowed_hosts"] and job["field_notes"][0]["role"] == "message"
    assert "info@constfix" not in json.dumps(job) and "8144" not in json.dumps(job)
    assert mgr.worker_poll("dev2", {}, 0)["job"] is None              # one device per job
    assert s.state == "loading"
    with pytest.raises(AssistError, match="not your job"):
        mgr.worker_frame("dev2", {"job": s.sid, "png": tiny_png()})
    for bad in ("not-base64!", "aGVsbG8=", None):
        with pytest.raises(AssistError):
            mgr.worker_frame("dev1", {"job": s.sid, "png": bad})
    assert mgr.worker_frame("dev1", {"job": s.sid, "png": tiny_png(), "text_field": False})["seq"] == 1
    st = s.public()
    assert st["state"] == "ready" and (st["w"], st["h"]) == (120, 60) and s.opened
    with pytest.raises(AssistError, match="outside"):
        mgr.action(s.sid, "tap", {"x": 1.2, "y": 0.5, "seq": 1})
    with pytest.raises(AssistError, match="changed"):
        mgr.action(s.sid, "tap", {"x": 0.5, "y": 0.5, "seq": 0})

    def worker_answers_tap():                       # the PC: take the tap, send the new picture
        acts = mgr.worker_poll("dev1", {}, 10)["actions"]
        assert acts == [{"job": s.sid, "n": 1, "op": "tap", "x": 0.25, "y": 0.5, "frame": 1}]
        mgr.worker_frame("dev1", {"job": s.sid, "png": tiny_png(color=(0, 160, 0)), "ack": 1})
    t = threading.Thread(target=worker_answers_tap)
    t.start()
    st = mgr.action(s.sid, "tap", {"x": 0.25, "y": 0.5, "seq": 1})
    t.join(10)
    assert st["seq"] == 2 and s.acked == 1
    res = {}
    t = threading.Thread(target=lambda: res.update(mgr.action(s.sid, "submit")))          # Ray: Done
    t.start()
    acts = mgr.worker_poll("dev1", {}, 5)["actions"]                  # the PC takes it
    assert [a["op"] for a in acts] == ["done"]
    mid = s.mid
    assert actx.db.scalar("SELECT status FROM messages WHERE id=?", (mid,)) == "sending"   # written down first
    r = mgr.worker_result("dev1", {"job": s.sid, "status": "sent", "detail": "thank-you page",
                                   "proof_text": "Thank you, we'll be in touch", "screenshot": tiny_png(400, 300)})
    t.join(10)
    assert r["state"] == "done" and s.result["status"] == "sent" and res["state"] == "done"
    m = actx.db.one("SELECT * FROM messages WHERE id=?", (mid,))
    assert m["status"] == "sent" and m["variant"] == "assist" and m["kind"] == "first" and m["sent_at"]
    assert Path(m["screenshot_path"]).exists() and str(actx.settings.screenshots_dir) in m["screenshot_path"]
    assert actx.db.scalar("SELECT status FROM firms WHERE id=?", (fid,)) == "contacted"
    ev = json.loads(actx.db.scalar("SELECT data FROM events WHERE type='form_sent' AND firm_id=?", (fid,)))
    assert ev["where"] == "pc" and "Thank you" in ev["proof"]
    with pytest.raises(AssistError, match="already"):
        mgr.worker_result("dev1", {"job": s.sid, "status": "sent"})
    assert core.stats(actx) == [{"where": "pc", "captcha": "reCAPTCHA", "tries": 1, "sent": 1, "failed": 0,
                                 "gave_up": 0, "rate": 1.0}]
    assert "My PC · reCAPTCHA: 1/1 (100%)" in atg.command(actx, "")
    assert remote.worker_status(mgr)["online"]


def test_home_worker_safety_and_timeouts(actx, monkeypatch):
    from leadbot.assist import remote
    a = add_firm(actx, "https://a.test", "c", key="aaa")
    b = add_firm(actx, "https://b.test", "c", key="bbb")
    c = add_firm(actx, "https://c.test", "c", key="ccc")
    mgr = Manager(actx)
    mgr.worker_poll("dev1", {}, 0)
    # the PC sends a form without Ray's Done: recorded truthfully (never sent twice), and flagged
    s = mgr.open(a, where="pc")
    mgr.worker_poll("dev1", {}, 1)
    mgr.worker_frame("dev1", {"job": s.sid, "png": tiny_png()})
    mgr.worker_result("dev1", {"job": s.sid, "status": "sent"})
    assert actx.db.scalar("SELECT status FROM messages WHERE id=?", (s.mid,)) == "sent"
    assert actx.db.one("SELECT 1 FROM events WHERE type='assist_worker_error' AND firm_id=?", (a,))
    # Done never reaches the PC: nothing was clicked, nothing recorded as sent
    monkeypatch.setattr(remote, "DONE_DELIVER_S", 0.2)
    s = mgr.open(b, where="pc")
    mgr.worker_poll("dev1", {}, 1)
    mgr.worker_frame("dev1", {"job": s.sid, "png": tiny_png()})
    mgr.action(s.sid, "submit", timeout=6.2)
    time.sleep(0.3)
    remote.sweep(mgr)
    assert s.state == "failed" and "offline" in s.msg
    assert actx.db.scalar("SELECT status FROM messages WHERE id=?", (s.mid,)) == "blocked"
    # Done taken but no answer: probably sent (like the forms lane after a crash right after the click)
    monkeypatch.setattr(remote, "DONE_DELIVER_S", 45)
    monkeypatch.setattr(remote, "RESULT_S", 0.2)
    s = mgr.open(c, where="pc")
    mgr.worker_poll("dev1", {}, 1)
    mgr.worker_frame("dev1", {"job": s.sid, "png": tiny_png()})
    t = threading.Thread(target=lambda: mgr.action(s.sid, "submit", timeout=6.5))
    t.start()
    time.sleep(0.5)
    assert [x["op"] for x in mgr.worker_poll("dev1", {}, 2)["actions"]] == ["done"]
    time.sleep(0.4)
    remote.sweep(mgr)
    t.join(5)
    m = actx.db.one("SELECT * FROM messages WHERE id=?", (s.mid,))
    assert m["status"] == "sent" and m["blocked_reason"].startswith("sent_unconfirmed")
    # nobody picks the job up
    monkeypatch.setattr(remote, "PICKUP_S", 0.1)
    d = add_firm(actx, "https://d.test", "c", key="ddd")
    s = mgr.open(d, where="pc")
    time.sleep(0.2)
    remote.sweep(mgr)
    assert s.state == "failed" and "didn't pick it up" in s.msg and not s.opened


def test_home_worker_skip_no_captcha_close_and_dry_run(actx):
    a = add_firm(actx, "https://a.test", "c", key="aaa", channel="assist")
    b = add_firm(actx, "https://b.test", "c", key="bbb")
    c = add_firm(actx, "https://c.test", "c", key="ccc")
    mgr = Manager(actx)
    mgr.worker_poll("dev1", {}, 0)
    s = mgr.open(a, where="pc")
    mgr.worker_poll("dev1", {}, 1)
    mgr.worker_result("dev1", {"job": s.sid, "status": "no_captcha"})
    assert s.state == "closed" and actx.db.scalar("SELECT channel FROM firms WHERE id=?", (a,)) == "form"
    s = mgr.open(b, where="pc")
    mgr.worker_poll("dev1", {}, 1)
    mgr.worker_frame("dev1", {"job": s.sid, "png": tiny_png()})
    mgr.action(s.sid, "close")                                          # Ray closes it: the PC is told
    assert mgr.worker_poll("dev1", {}, 1)["actions"][-1]["op"] == "close"
    assert actx.db.scalar("SELECT status FROM messages WHERE id=?", (s.mid,)) == "blocked"
    assert core.candidate(actx, b) is not None                          # stays for later
    actx.settings.dry_run = True
    s = mgr.open(c, where="pc")
    mgr.worker_poll("dev1", {}, 1)
    mgr.worker_frame("dev1", {"job": s.sid, "png": tiny_png()})
    st = mgr.action(s.sid, "submit")
    assert st["result"]["status"] == "dry_run"
    assert [x["op"] for x in mgr.worker_poll("dev1", {}, 1)["actions"]] == ["close"]   # never 'done' in dry run


def test_worker_http_through_the_dashboard(web, api, actx):
    base, mgr = api
    key = core.new_device_key(actx)
    fid = add_firm(actx, "https://homey.test", "contact", key="homey")
    hdr = {"X-Assist-Key": key, "Content-Type": "application/json"}
    post = lambda path, body, h=hdr: call(web + "/api/assist/worker/" + path, h, json.dumps(body).encode())
    assert post("poll", {"wait": 0}, {"X-Assist-Key": "cfx_00000000_" + "x" * 40})[0] == 403
    assert post("poll", {"wait": 0}, {})[0] == 403
    import http.client
    hc = http.client.HTTPConnection(web.split("//")[1], timeout=10)          # declared too big: refused unread
    hc.putrequest("POST", "/api/assist/worker/frame")
    hc.putheader("X-Assist-Key", key)
    hc.putheader("Content-Length", "2300000")
    hc.endheaders()
    assert hc.getresponse().status == 413
    hc.close()
    code, _, body = post("poll", {"wait": 0, "worker": {"name": "Ray-PC", "version": "1.0"}})
    assert code == 200 and json.loads(body)["job"] is None
    owner = {"X-Telegram-Init-Data": init_data(), "Content-Type": "application/json"}
    code, _, body = call(web + "/api/assist/list", owner)
    d = json.loads(body)
    assert d["worker"]["online"] and d["worker"]["name"] == "Ray-PC" and d["runs_on"] == "pc" and d["devices"] == 1
    code, _, body = call(web + "/api/assist/open", owner, json.dumps({"firm_id": fid, "where": "pc"}).encode())
    sid = json.loads(body)["sid"]
    code, _, body = post("poll", {"wait": 5})
    assert code == 200 and json.loads(body)["job"]["id"] == sid
    code, _, body = post("frame", {"job": sid, "png": tiny_png()})
    assert code == 200 and json.loads(body)["seq"] == 1
    code, h, png = call(web + f"/api/assist/shot?sid={sid}&seq=1", owner)
    assert code == 200 and h["Content-Type"] == "image/png" and png[:4] == b"\x89PNG"
    assert post("result", {"job": sid, "status": "bogus"})[0] == 400          # the worker falls back on 400
    t0 = time.monotonic()
    assert post("poll", {"wait": 1.5})[0] == 200 and time.monotonic() - t0 >= 1.2          # long-poll waits
    code, _, body = call(web + "/api/assist/devkey", owner, b"{}")
    assert code == 200 and json.loads(body)["key"].startswith("cfx_")
    assert call(web + "/api/assist/devkey", {"X-Assist-Key": key}, b"{}")[0] == 403        # a device can't mint keys
    assert call(web + "/api/assist/where", owner, b'{"where":"server"}')[0] == 200 and core.get_where(actx) == "server"
    assert call(web + "/api/assist/devkeys_off", owner, b"{}")[0] == 200
    assert post("poll", {"wait": 0})[0] == 403                                             # revoked


def test_home_worker_not_solved_keeps_the_form_open(actx):
    """agent 15: the PC refuses Done until the CAPTCHA is solved and says 'not_solved' - nothing was clicked."""
    fid = add_firm(actx, "https://a.test", "c", key="aaa")
    mgr = Manager(actx)
    mgr.worker_poll("dev1", {}, 0)
    s = mgr.open(fid, where="pc")
    mgr.worker_poll("dev1", {"jobs": [], "free": 3}, 1)                   # extra poll fields are fine
    mgr.worker_frame("dev1", {"job": s.sid, "png": tiny_png(), "rect": {"x": 1}, "state": {"solved": False}})
    assert s.public()["solved"] is False

    def done_then(status, **extra):
        t = threading.Thread(target=lambda: mgr.action(s.sid, "submit", timeout=8))
        t.start()
        time.sleep(0.3)
        assert [a["op"] for a in mgr.worker_poll("dev1", {}, 2)["actions"]] == ["done"]
        assert actx.db.scalar("SELECT status FROM messages WHERE id=?", (s.mid,)) == "sending"
        r = mgr.worker_result("dev1", {"job": s.sid, "status": status, **extra})
        t.join(5)
        return r
    r = done_then("not_solved", detail="not sent: Done was tapped before the CAPTCHA was solved")
    assert r["state"] == "ready" and s.state == "ready" and "Finish the CAPTCHA" in s.msg
    m = actx.db.one("SELECT * FROM messages WHERE id=?", (s.mid,))
    assert m["status"] == "drafted" and m["sent_at"] is None                 # not a contact, nothing recorded
    mgr.worker_frame("dev1", {"job": s.sid, "png": tiny_png(), "state": {"solved": True}})
    r = done_then("sent", detail="thank-you text")
    assert r["state"] == "done" and actx.db.scalar("SELECT status FROM messages WHERE id=?", (s.mid,)) == "sent"


# ---------------------------------------------------------------- agent 15's real worker against this real server
def _home_worker_module():
    import importlib.util
    import sys
    path = Path(__file__).resolve().parent.parent / "homeworker" / "worker.py"
    if not path.exists():
        return None
    spec = importlib.util.spec_from_file_location("cfw_worker_a14", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["cfw_worker_a14"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_real_home_worker_typed_captcha_end_to_end(web, api, actx, site, tmp_path, monkeypatch):
    """homeworker/worker.py (agent 15) <-> dashboard proxy <-> assist API <-> RemoteSession, on a local text CAPTCHA:
    the PC fills the form, Ray types the answer in the Mini App flow, Done -> exactly one POST -> recorded as sent."""
    W = _home_worker_module()
    if W is None:
        pytest.skip("homeworker/worker.py not in this tree")
    from playwright.sync_api import sync_playwright
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    _, mgr = api
    fid = add_firm(actx, site, "text.html", key="texty")
    key = core.new_device_key(actx, "test PC")
    kw = {"headless": True, "viewport": W.VIEWPORT, "args": ["--no-proxy-server"]}
    if os.environ.get("CHROME_PATH"):
        kw["executable_path"] = os.environ["CHROME_PATH"]
    with sync_playwright() as pw:
        bctx = pw.chromium.launch_persistent_context(str(tmp_path / "profile"), **kw)
        w = W.Worker(W.Api(web, key, "test-pc"), bctx, tmp_path)

        def drive(cond, n=150):
            for _ in range(n):
                w.step(wait=0)
                if cond():
                    return True
                time.sleep(0.05)
            return False

        w.step(wait=0)                                                  # the PC says hello: online
        assert mgr.worker_online()
        s = mgr.open(fid)                                               # Auto -> My PC
        assert s.where == "pc"
        assert drive(lambda: s.state == "ready"), s.public()
        assert s.text_field and s.png[:4] == b"\x89PNG"
        res = {}
        t = threading.Thread(target=lambda: res.update(mgr.action(s.sid, "type", {"text": "K7PX2"})))
        seq = s.seq
        t.start()
        assert drive(lambda: s.seq > seq)
        t.join(15)
        assert Site.posts == []                                         # nothing sent before Done
        t = threading.Thread(target=lambda: res.update(mgr.action(s.sid, "submit", timeout=60)))
        t.start()
        assert drive(lambda: s.state in ("done", "failed", "closed"), n=300), s.public()
        t.join(30)
        bctx.close()
    assert s.state == "done" and s.result["status"] == "sent", s.public()
    assert len(Site.posts) == 1
    post = Site.posts[0]
    assert post["captcha_code"] == "K7PX2" and post["your-name"] == "Ray" and post["your-email"] == "sales@constfix.co.uk"
    assert post.get("hp_website", "") == "" and "news" not in post
    m = actx.db.one("SELECT * FROM messages WHERE firm_id=?", (fid,))
    assert m["status"] == "sent" and m["variant"] == "assist"
    assert json.loads(actx.db.scalar("SELECT data FROM events WHERE type='form_sent' AND firm_id=?", (fid,)))["where"] == "pc"


# ---------------------------------------------------------------- the Edge extension API (Ray's own browser)
def tiny_jpeg(w=200, h=120) -> str:
    import base64
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (230, 240, 250)).save(buf, "JPEG", quality=80)
    return base64.b64encode(buf.getvalue()).decode()


def test_edge_extension_api(actx):
    from leadbot.assist import ext
    site = "https://x.test"
    tick = add_firm(actx, site, "tick", key="ticky", score=9,
                    notes={"captcha_signals": ["https://www.google.com/recaptcha/api.js"]})
    send = add_firm(actx, site, "send", key="sendy", score=1, notes={"captcha_type": "recaptcha_v3"})
    typ = add_firm(actx, site, "sum", key="summy", score=5, notes={"captcha_signals": ["field:What is 3 + 4?"]})
    dev = core.check_device_key(actx, core.new_device_key(actx))
    sm = ext.summary(actx, dev)
    assert sm["ready"]["total"] == 3 and [e["effort"] for e in sm["ready"]["by_effort"]] == ["press_send", "tick", "type"]
    assert sm["ready"]["by_effort"][0]["label"] == "just press Send" and sm["today"]["max"] == 100
    n0 = len(actx.gate_calls)
    got = ext.next_jobs(actx, dev, 2)
    jobs = got["jobs"]
    assert [j["firm_id"] for j in jobs] == [send, tick]                  # easiest first, not best score first
    assert len(actx.gate_calls) - n0 == 2                                # a fresh gate per job handed out
    j = jobs[0]
    assert j["captcha"]["effort"] == "press_send" and j["kind"] == "first" and j["message"] == BODY
    assert j["identity"]["email"] == "sales@constfix.co.uk" and j["identity"]["last_name"] == "Tsatiashvili"
    assert j["claim_until"] > time.time() + 500 and j["dry_run"] is False and j["rules"]
    assert all(len(v) <= int(k) for k, v in j["message_fits"].items())
    # the claim lock: no other helper, phone session or device gets these firms
    assert core.candidate(actx, send) is None and core.candidate(actx, typ) is not None
    with pytest.raises(AssistError):
        Manager(actx).open(send, where="server")
    other = core.check_device_key(actx, core.new_device_key(actx))
    assert [x["firm_id"] for x in ext.next_jobs(actx, other, 3)["jobs"]] == [typ]
    again = ext.next_jobs(actx, dev, 3)["jobs"]                          # after a browser restart: the same jobs
    assert [x["job"] for x in again] == [jobs[0]["job"], jobs[1]["job"]]
    # results: like a forms-lane send
    with pytest.raises(AssistError, match="not your job"):
        ext.result(actx, other, {"job": j["job"], "status": "sent"})
    with pytest.raises(ext.BadRequest):
        ext.result(actx, dev, {"job": j["job"], "status": "maybe"})
    with pytest.raises(ext.BadRequest):
        ext.result(actx, dev, {"job": j["job"], "status": "sent", "screenshot": tiny_png()[:10] + "!!"})
    r = ext.result(actx, dev, {"job": j["job"], "status": "sent", "level": "server", "detail": "wpcf7mailsent",
                               "proof_text": "Thank you for your message. It has been sent.", "screenshot": tiny_jpeg()})
    assert r["recorded"] == "sent" and r["today"]["sent"] == 1
    m = actx.db.one("SELECT * FROM messages WHERE firm_id=?", (send,))
    assert m["status"] == "sent" and m["variant"] == "assist" and m["sent_at"] and m["kind"] == "first"
    assert m["proof_level"] == "server" and m["proof_text"].startswith("Thank you")
    assert m["screenshot_path"].endswith(".jpg") and Path(m["screenshot_path"]).exists()
    assert actx.db.scalar("SELECT status FROM firms WHERE id=?", (send,)) == "contacted"
    assert core.claim_of(actx, send) is None                              # lock released
    ev = json.loads(actx.db.scalar("SELECT data FROM events WHERE type='form_sent' AND firm_id=?", (send,)))
    assert ev["where"] == "extension" and ev["variant"] == "assist"
    with pytest.raises(AssistError, match="already"):
        ext.result(actx, dev, {"job": j["job"], "status": "sent"})
    # Ray couldn't get through the puzzle: nothing sent, back for another day
    r = ext.result(actx, dev, {"job": jobs[1]["job"], "status": "not_solved", "detail": "picture puzzle went on"})
    assert actx.db.scalar("SELECT status FROM messages WHERE firm_id=?", (tick,)) == "blocked"
    assert core.claim_of(actx, tick) is None and core.candidate(actx, tick) is None     # not again today
    # skip (permanent: not for 2 weeks)
    oj = ext.next_jobs(actx, other, 1)["jobs"][0]
    ext.skip(actx, other, {"job": oj["job"], "reason": "form is for residents", "permanent": True})
    assert actx.db.kv_get(f"{core.TRY_KEY}{typ}") == "2026-12-29"
    assert core.stats(actx)[0]["where"] == "extension"
    assert ext.summary(actx, dev)["today"]["sent"] == 1


def test_edge_extension_limits_window_and_dry_run(actx):
    from leadbot.assist import ext
    for k in ("a", "b", "c"):
        add_firm(actx, "https://x.test", k, key=k)
    dev = core.check_device_key(actx, core.new_device_key(actx))
    core.set_max(actx, 1)
    got = ext.next_jobs(actx, dev, 3)
    assert len(got["jobs"]) == 1 and got["left_today"] == 0
    assert ext.next_jobs(actx, core.check_device_key(actx, core.new_device_key(actx)), 3)["note"].startswith("Today")
    core.set_max(actx, 100)
    actx.now = lambda: datetime(2026, 12, 15, 19, 0, tzinfo=UK)
    base = actx.limits
    narrow_forms_window(actx)
    assert ext.next_jobs(actx, dev, 3) == {"jobs": [], "note": "Not now: outside send window."}
    actx.limits = base
    actx.now = lambda: TUESDAY_10AM
    actx.settings.dry_run = True
    assert all(j["dry_run"] for j in ext.next_jobs(actx, dev, 3)["jobs"])
    core.set_on(actx, False)
    assert ext.next_jobs(actx, dev, 3)["jobs"] == []
    with pytest.raises(ext.BadRequest):
        ext.next_jobs(actx, dev, "lots")


def test_edge_extension_over_https_path(web, api, actx):
    """The public path: Caddy -> dashboard (/api/assist/ext/*) -> the bot's assist API, device key only."""
    key = core.new_device_key(actx)
    fid = add_firm(actx, "https://homey.test", "contact", key="homey")
    hk = {"X-Assist-Key": key, "Content-Type": "application/json"}
    code, _, body = call(web + "/api/assist/ext/summary", {"X-Assist-Key": key})
    assert code == 200 and json.loads(body)["ready"]["total"] == 1
    assert call(web + "/api/assist/ext/summary", {"X-Assist-Key": "cfx_00000000_" + "y" * 40})[0] == 403
    assert call(web + "/api/assist/ext/summary", {"X-Telegram-Init-Data": init_data()})[0] == 403   # key needed
    assert call(web + "/api/assist/ext/summary?x=1", {"X-Assist-Key": key})[0] == 400
    code, _, body = call(web + "/api/assist/ext/next", hk, b'{"n": 3}')
    jobs = json.loads(body)["jobs"]
    assert code == 200 and [j["firm_id"] for j in jobs] == [fid]
    assert call(web + "/api/assist/ext/result", hk, json.dumps({"job": jobs[0]["job"], "status": "nope"}).encode())[0] == 400
    code, _, body = call(web + "/api/assist/ext/result", hk, json.dumps(
        {"job": jobs[0]["job"], "status": "unconfirmed", "detail": "form cleared", "screenshot": tiny_jpeg()}).encode())
    assert code == 200 and json.loads(body)["recorded"] == "unconfirmed"
    m = actx.db.one("SELECT * FROM messages WHERE firm_id=?", (fid,))
    assert m["status"] == "sent" and m["blocked_reason"].startswith("sent_unconfirmed") and m["proof_level"] == "unconfirmed"
    assert call(web + "/api/assist/ext/skip", hk, json.dumps({"job": jobs[0]["job"]}).encode())[0] == 409
    assert call(web + "/api/assist/ext/next", {"X-Telegram-Init-Data": init_data()}, b"{}")[0] == 403


def test_phone_flow_skips_fast_when_no_captcha_picture(actx, site, monkeypatch):
    """Live 15 Dec 16:57: 'I can't see the CAPTCHA on the page' -> now a quick, clear skip (not a generic error)."""
    from leadbot.assist import session as SS
    fid = add_firm(actx, site, "sum.html")

    def no_picture(self, scroll=False):
        raise AssistError("I can't see the CAPTCHA on the page.")
    monkeypatch.setattr(SS.ServerSession, "_snap", no_picture)
    mgr = Manager(actx)
    s = mgr.open(fid, where="server")
    st = mgr.wait(s.sid, 60)
    assert st["state"] == "failed" and "do this one in Edge" in st["msg"]
    assert actx.db.scalar("SELECT status FROM messages WHERE firm_id=?", (fid,)) == "blocked"
    assert core.claim_of(actx, fid) is None


def test_edge_extension_sending_release_and_open(actx):
    """QA (agent 6) B1/B2: the last-moment gate before Send, Stop hands jobs back, `open` leaves known jobs out."""
    from leadbot.assist import ext
    ids = [add_firm(actx, "https://x.test", k, key=k, score=s) for k, s in (("a", 9), ("b", 8), ("c", 7), ("d", 6))]
    dev = core.check_device_key(actx, core.new_device_key(actx))
    first = ext.next_jobs(actx, dev, 2)["jobs"]
    assert [j["firm_id"] for j in first] == ids[:2]
    # B1: the ids it has open are left out; the reply is only new jobs, filled up to n
    more = ext.next_jobs(actx, dev, 2, [j["job"] for j in first])["jobs"]
    assert [j["firm_id"] for j in more] == ids[2:4]
    with pytest.raises(ext.BadRequest):
        ext.next_jobs(actx, dev, 3, "not-a-list")
    # B2: sending runs the gate again and writes 'sending' before the click
    j = first[0]
    n0 = len(actx.gate_calls)
    assert ext.sending(actx, dev, {"job": j["job"]}) == {"ok": True}
    assert len(actx.gate_calls) == n0 + 1
    assert actx.db.scalar("SELECT status FROM messages WHERE firm_id=?", (ids[0],)) == "sending"
    r = ext.result(actx, dev, {"job": j["job"], "status": "sent", "level": "page", "proof_text": "Thanks!"})
    assert r["recorded"] == "sent" and actx.db.scalar("SELECT status FROM messages WHERE firm_id=?", (ids[0],)) == "sent"
    assert ext.sending(actx, dev, {"job": j["job"]})["ok"] is False                     # finished: never again
    # the gate says no at the last moment (e.g. they replied): no send, the job is ended here
    j2 = first[1]
    actx.db.kv_set(f"gate_block_{ids[1]}", "1")
    r = ext.sending(actx, dev, {"job": j2["job"]})
    assert r["ok"] is False and r["reason"] == "test gate"
    m = actx.db.one("SELECT * FROM messages WHERE firm_id=?", (ids[1],))
    assert m["status"] == "blocked" and m["sent_at"] is None and core.claim_of(actx, ids[1]) is None
    with pytest.raises(AssistError, match="already"):
        ext.result(actx, dev, {"job": j2["job"], "status": "sent"})
    with pytest.raises(AssistError, match="not your job"):
        ext.sending(actx, core.check_device_key(actx, core.new_device_key(actx)), {"job": more[0]["job"]})
    # Ray pressed the site's own button: it has gone, just written down
    assert ext.sending(actx, dev, {"job": more[0]["job"], "by_ray": True}) == {"ok": True}
    assert actx.db.scalar("SELECT status FROM messages WHERE firm_id=?", (ids[2],)) == "sending"
    # Stop: release hands back what hasn't been sent; a 'sending' one is never released
    r = ext.release_jobs(actx, dev, {"jobs": [more[0]["job"], more[1]["job"], "xNOTAJOB12345"]})
    assert r == {"ok": True, "released": 1}
    assert core.claim_of(actx, ids[3]) is None and core.candidate(actx, ids[3]) is not None   # back in the queue
    assert actx.db.scalar("SELECT status FROM messages WHERE firm_id=?", (ids[3],)) == "drafted"   # reused later
    nxt = ext.next_jobs(actx, dev, 3)["jobs"]
    assert [x["firm_id"] for x in nxt] == [ids[3]]                                      # same draft, new job
    with pytest.raises(ext.BadRequest):
        ext.release_jobs(actx, dev, {"jobs": "all"})
    # dry run: the server never lets it send
    actx.settings.dry_run = True
    assert ext.sending(actx, dev, {"job": nxt[0]["job"]})["ok"] is False


def test_edge_sending_over_https_path(web, api, actx):
    key = core.new_device_key(actx)
    add_firm(actx, "https://homey.test", "contact", key="homey")
    hk = {"X-Assist-Key": key, "Content-Type": "application/json"}
    jobs = json.loads(call(web + "/api/assist/ext/next", hk, b'{"n": 1, "open": []}')[2])["jobs"]
    code, _, body = call(web + "/api/assist/ext/sending", hk, json.dumps({"job": jobs[0]["job"]}).encode())
    assert code == 200 and json.loads(body) == {"ok": True}                          # no more 404 (B2)
    code, _, body = call(web + "/api/assist/ext/release", hk, json.dumps({"jobs": [jobs[0]["job"]]}).encode())
    assert code == 200 and json.loads(body)["released"] == 0                          # already 'sending': kept
    assert call(web + "/api/assist/ext/sending", {"X-Telegram-Init-Data": init_data()}, b"{}")[0] == 403


def test_phone_backup_qa_fixes(actx, site, monkeypatch):
    """QA B5: a form that can't show its CAPTCHA (or fails to load) isn't offered again today; Google's
    'automated queries' page ends the form at once with a clear reason; the screen polls every 3 s and fetches
    each picture once."""
    from leadbot.assist import session as SS
    from leadbot.webapp.assist_view import JS
    fid = add_firm(actx, site, "sum.html")
    real_snap = SS.ServerSession._snap
    monkeypatch.setattr(SS.ServerSession, "_snap", lambda self, scroll=False: (_ for _ in ()).throw(
        AssistError("I can't see the CAPTCHA on the page.")))
    mgr = Manager(actx)
    s = mgr.open(fid, where="server")
    assert mgr.wait(s.sid, 60)["state"] == "failed"
    assert core.candidate(actx, fid) is None                                           # not offered again today
    monkeypatch.setattr(SS.ServerSession, "_snap", real_snap)
    fid2 = add_firm(actx, site, "widget.html", key="wid", notes={"captcha_signals": ["node:DIV fake-captcha"]})
    monkeypatch.setattr(SS.ServerSession, "_google_refused", lambda self: self.seq >= 1)
    s = mgr.open(fid2, where="server")
    st = ready(mgr, s)
    st = mgr.action(s.sid, "refresh")
    assert st["state"] == "failed" and "do this one in Edge" in st["msg"] and core.candidate(actx, fid2) is None
    assert "}, 3000);" in JS and "want === fetching" in JS
