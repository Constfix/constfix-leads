"""ConstFix form helper (extension/) - the real unpacked extension in Playwright's Chromium against a fake bot server
speaking agent 14's "Edge extension API" (docs/CAPTCHA_ASSIST.md) and local fixture forms with a fake checkbox CAPTCHA that only answers a real click.

Proves: nothing is sent before Ray's solve, exactly one send after it, the next form is already filled in a
background tab and shown < 2 s after the solve, honeypot / marketing boxes are never touched, the bot's last-second
"no" stops the click, Skip sends nothing, unusable / no-CAPTCHA forms are handed back, and a job clicked before is
never sent again.
"""
from __future__ import annotations

import base64
import json
import os
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
EXT = ROOT / "extension"
FIX = ROOT / "tests" / "fixtures" / "homeworker"
KEY = "cfx_0123abcd_" + "k" * 40
STATUSES = {"sent", "unconfirmed", "failed", "skipped", "not_solved", "no_captcha"}       # agent 14's result statuses


class Fake:
    def __init__(self):
        self.lock = threading.Lock()
        self.queue: list[dict] = []
        self.claimed: dict[str, dict] = {}      # handed out, no result yet: handed back first by 'next'
        self.recorded: set[str] = set()
        self.dupes: list = []
        self.supports_sending = True
        self.next_calls = 0
        self.given: list[str] = []
        self.refuse: set[str] = set()
        self.sending: list[dict] = []
        self.results: list[dict] = []
        self.released: list = []
        self.posts: list[tuple[str, dict]] = []
        self.bad: list = []
        self.auth_fail = 0

    def result(self, jid):
        r = [x for x in self.results if str(x["job"]) == str(jid)]
        return r[-1] if r else None


def _handler(fake: Fake):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, code, obj):
            b = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            if u.path == "/api/assist/ext/summary":
                if self.headers.get("X-Assist-Key") != KEY:
                    fake.auth_fail += 1
                    return self._json(403, {"error": "Not allowed: unknown device key."})
                with fake.lock:
                    return self._json(200, {"on": True, "where": "extension", "dry_run": False, "not_now": None,
                                            "today": {"sent": 0, "failed": 0, "used": 0, "max": 100, "left": 100},
                                            "mine": len(fake.claimed),
                                            "ready": {"total": len(fake.queue), "by_effort": [
                                                {"effort": "tick", "label": "one tick", "n": len(fake.queue)}]}})
            p = FIX / u.path.lstrip("/")
            if p.is_file():
                b = p.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self):
            u = urllib.parse.urlparse(self.path)
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if u.path.startswith("/api/assist/ext/"):
                if self.headers.get("X-Assist-Key") != KEY:
                    fake.auth_fail += 1
                    return self._json(403, {"error": "Not allowed: unknown device key."})
                body = json.loads(raw or b"{}")
                op = u.path.rsplit("/", 1)[1]
                with fake.lock:
                    if op == "next":
                        fake.next_calls += 1
                        n = int(body.get("n") or 0)
                        if not 1 <= n <= 3:
                            return self._json(400, {"error": "n must be 1-3"})
                        jobs = list(fake.claimed.values())[:n]           # unfinished first ('open' not honoured)
                        while len(jobs) < n and fake.queue:
                            j = fake.queue.pop(0)
                            fake.recorded.discard(j["job"])          # (a re-offered id = its result was lost)
                            fake.claimed[j["job"]] = j
                            fake.given.append(j["job"])
                            jobs.append(j)
                        return self._json(200, {"jobs": jobs, "left_today": 90,
                                                **({} if jobs else {"note": "nothing ready"})})
                    if op == "sending":
                        if not fake.supports_sending:
                            return self._json(404, {"error": "unknown"})
                        fake.sending.append(body)
                        if str(body.get("job")) in fake.refuse:          # the bot ends the job itself
                            fake.claimed.pop(str(body.get("job")), None)
                            fake.recorded.add(str(body.get("job")))
                            return self._json(200, {"ok": False, "reason": "they replied meanwhile"})
                        return self._json(200, {"ok": True})
                    if op in ("result", "skip"):
                        if op == "skip":
                            body = {**body, "status": "skipped", "detail": body.get("reason", "")}
                        if body.get("status") not in STATUSES:
                            fake.bad.append(body)
                            return self._json(400, {"error": "bad status"})
                        jid = str(body.get("job"))
                        if jid in fake.recorded or jid not in fake.claimed:
                            fake.dupes.append(body)
                            return self._json(409, {"error": "already recorded"})
                        if body.get("screenshot"):
                            if base64.b64decode(body["screenshot"], validate=True)[:2] != b"\xff\xd8":
                                fake.bad.append(body)
                                return self._json(400, {"error": "screenshot"})
                        fake.results.append(body)
                        fake.recorded.add(jid)
                        fake.claimed.pop(jid, None)
                        return self._json(200, {"ok": True, "recorded": body["status"]})
                return self._json(404, {"error": "?"})
            data = {k: v if len(v) > 1 else v[0]
                    for k, v in urllib.parse.parse_qs(raw.decode(), keep_blank_values=True).items()}
            if u.path == "/cf7-feedback":
                fake.posts.append(("cf7", data))
                return self._json(200, {"status": "mail_sent"})
            if u.path == "/submit":
                fake.posts.append(("plain", data))
                self.send_response(303)
                self.send_header("Location", "/thank-you.html")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(404)
            self.end_headers()
    return H


@pytest.fixture(scope="module")
def server():
    fake = Fake()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _handler(fake))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield fake, f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


@pytest.fixture(scope="module")
def browser(tmp_path_factory, server):
    from playwright.sync_api import sync_playwright
    os.environ["no_proxy"] = os.environ["NO_PROXY"] = "127.0.0.1,localhost"
    prof = tmp_path_factory.mktemp("edge-profile")
    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            str(prof), headless=True, channel="chromium", viewport={"width": 1280, "height": 900},
            args=[f"--disable-extensions-except={EXT}", f"--load-extension={EXT}", "--no-proxy-server"])
        sw = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event("serviceworker", timeout=15000)
        control = ctx.pages[0] if ctx.pages else ctx.new_page()
        yield ctx, sw, control
        ctx.close()


IDENT = {"name": "Ray", "first_name": "Ray", "last_name": "", "company": "ConstFix Ltd",
         "email": "sales@example-constfix.test", "phone": "020 3290 0000", "phone_digits": "02032900000",
         "website": "https://constfix.co.uk", "job_title": "Manager"}
MSG = ("Hello,\n\nWe're ConstFix Ltd, a London repairs and maintenance contractor. Could we be added to your list?"
       "\n\nIf you'd rather not hear from us, just reply 'no thanks' and we won't contact you again.\n\nKind regards,\nRay")


def job(jid, base, page):
    return {"job": jid, "firm_id": 1, "kind": "first",
            "captcha": {"type": "recaptcha_v2_checkbox", "label": "reCAPTCHA tick box", "effort": "tick"}, "firm": f"Firm {jid}", "form_url": f"{base}/{page}", "allowed_hosts": ["127.0.0.1"],
            "captcha_kind": "recaptcha", "subject": "Repairs and maintenance contractor", "message": MSG,
            "message_fits": {"2000": MSG}, "identity": IDENT, "privacy_tick_allowed": True, "dry_run": False}


DUMP = {}


def hook(sw, fn, *args):
    """The extension's own test hook (globalThis.__constfixTest): configure / start / stop / status / clicked."""
    return sw.evaluate("([fn, args]) => globalThis.__constfixTest[fn](...args)", [fn, list(args)])


def wait(control, cond, timeout=15.0, what=""):
    end = time.time() + timeout
    while time.time() < end:
        try:
            v = cond()
        except Exception:                      # a tab closing under us
            v = None
        if v:
            return v
        control.wait_for_timeout(40)
    extra = ""
    if DUMP.get("sw") is not None:
        try:
            st = DUMP["sw"].evaluate("() => chrome.storage.session.get('S').then(r => r.S)")   # debugging only
            st = {k: v for k, v in (st or {}).items() if k != "jobs"} | {"jobs": {k: {x: y for x, y in v.items() if x != "job"}
                                                                          for k, v in ((st or {}).get("jobs") or {}).items()}}
            extra = f" | state={st} | results={[(r['job'], r['status'], r.get('detail', '')[:40]) for r in DUMP['fake'].results]}"
            extra += f" | pages={[p.url for p in DUMP['ctx'].pages]}"
        except Exception as e:
            extra = f" | dump failed {e}"
    raise AssertionError(f"timed out waiting for {what}{extra}")


def tab(ctx, marker):
    for p in ctx.pages:
        if not p.is_closed() and marker in p.url:
            return p
    return None


def has_bar(p) -> bool:
    return bool(p and not p.is_closed() and p.evaluate("() => !!document.getElementById('cfh-bar-host')"))


def bar_text(p) -> str:
    return p.evaluate("() => document.getElementById('cfh-bar-host').shadowRoot.querySelector('.w').textContent")


def test_manifest_and_shared_rules():
    m = json.loads((EXT / "manifest.json").read_text())
    assert m["manifest_version"] == 3 and m["background"]["service_worker"] == "background.js"
    assert set(m["permissions"]) == {"storage", "tabs", "scripting"}
    for f in ("background.js", "content.js", "formrules.js", "popup.html", "options.html", "done.html", "README-RAY.md"):
        assert (EXT / f).is_file(), f
    # one copy of the bot's form rules for the extension and the PC worker
    assert (EXT / "formrules.js").read_bytes() == (ROOT / "homeworker" / "formrules.js").read_bytes()
    src = (EXT / "background.js").read_text() + (EXT / "content.js").read_text()
    assert "console.log" not in src                                       # nothing (never the key) is logged


def test_full_session(server, browser):
    fake, base = server
    ctx, sw, control = browser
    DUMP.update(sw=sw, fake=fake, ctx=ctx)
    with fake.lock:
        fake.queue = [job("j1", base, "cf7.html?f=1"), job("j2", base, "plain.html?f=2"), job("j3", base, "cf7.html?f=3"),
                      job("j4", base, "nosales.html?f=4"), job("j5", base, "nocaptcha.html?f=5"),
                      job("j6", base, "cf7.html?f=6"), job("j1", base, "cf7.html?f=1again")]
        fake.refuse = {"j3"}
    hook(sw, "configure", base, KEY)
    assert hook(sw, "start")["ok"] is True

    # j1 is shown with the bar; j2 and j3 are filled in background tabs while Ray is on j1
    p1 = wait(control, lambda: (lambda p: p if has_bar(p) else None)(tab(ctx, "f=1")), what="j1 bar")
    assert "tick the box" in bar_text(p1)
    p2, p3 = wait(control, lambda: tab(ctx, "f=2")), wait(control, lambda: tab(ctx, "f=3"))
    wait(control, lambda: p3.evaluate("() => document.querySelector('[name=your-name]').value") == "Ray", what="j3 filled")
    wait(control, lambda: p2.evaluate("() => document.querySelector('[name=name]').value") == "Ray", what="j2 filled")
    assert not has_bar(p2) and not has_bar(p3)
    assert p1.evaluate("() => document.querySelector('[name=\"website-hp\"]').value") == ""
    assert p1.evaluate("() => document.querySelector('[name=news]').checked") is False

    # Send before the CAPTCHA: the button is disabled and nothing goes
    p1.locator("#cfh-bar-host button[data-act=send]").click(force=True, timeout=3000)
    control.wait_for_timeout(500)
    assert fake.posts == [] and fake.sending == []

    # Ray ticks the real (fake) CAPTCHA -> sent once, proof captured, tab closed, j2 shown, all within 2 s
    t0 = time.time()
    p1.click("#fakebox")
    wait(control, lambda: has_bar(p2), what="j2 bar")
    dt = time.time() - t0
    print(f"\nsolve -> next form ready: {dt:.2f}s")
    assert dt < 2.0, f"solve -> next form ready took {dt:.2f}s"
    wait(control, lambda: fake.result("j1"), what="j1 result")
    assert p1.is_closed()
    r1 = fake.result("j1")
    assert r1["status"] == "sent" and r1["level"] == "server" and "Thank you for your message" in r1["proof_text"]
    assert r1.get("screenshot"), "no proof picture"
    assert len(fake.posts) == 1
    data = fake.posts[0][1]
    assert data["your-name"] == "Ray" and data["your-email"] == IDENT["email"] and data["your-message"] == MSG
    assert data["iam"] == "Something else" and data.get("website-hp", "") == "" and "news" not in data
    assert data["privacy"] == "1" and data["g-recaptcha-response"].startswith("tok_")
    assert [s["job"] for s in fake.sending] == ["j1"]

    # j2: a text CAPTCHA - Ray types the answer and presses Enter; the form goes to a thank-you page
    assert "type the answer" in bar_text(p2)
    p2.fill("#q", "7")
    p2.press("#q", "Enter")
    wait(control, lambda: fake.result("j2"), what="j2 result")
    r2 = fake.result("j2")
    assert r2["status"] == "sent" and "thank-you" in r2["detail"] and len(fake.posts) == 2
    assert fake.posts[1][1]["quiz"] == "7"

    # j3: Ray solves it, but the bot says no at the last second -> no click, nothing sent
    p3 = wait(control, lambda: (lambda p: p if has_bar(p) else None)(tab(ctx, "f=3")), what="j3 bar")
    p3.click("#fakebox")
    wait(control, lambda: "Not sent" in bar_text(p3), what="j3 refused")
    assert len(fake.posts) == 2 and fake.result("j3") is None              # the bot already knows why

    # j4 (no sales) and j5 (no CAPTCHA) were handed back while filling in the background; j6: Ray skips it
    p6 = wait(control, lambda: (lambda p: p if has_bar(p) else None)(tab(ctx, "f=6")), timeout=20, what="j6 bar")
    assert fake.result("j4")["status"] == "skipped" and "no sales" in fake.result("j4")["detail"]
    assert wait(control, lambda: fake.result("j5"), what="j5 result")["status"] == "no_captcha"   # after ~3 s of re-checks
    p6.locator("#cfh-bar-host button[data-act=skip]").click()
    wait(control, lambda: fake.result("j6"), what="j6 result")
    assert fake.result("j6")["status"] == "skipped" and "Ray" in fake.result("j6")["detail"] and len(fake.posts) == 2

    # j1 handed out again after its report landed (as if the bot lost it): clicked on this PC before -> reported
    # "already clicked", never reopened or sent; then the bot has nothing left and nothing is open -> done page
    wait(control, lambda: tab(ctx, "done.html"), what="done page")
    assert fake.result("j1")["status"] == "unconfirmed" and "already clicked" in fake.result("j1")["detail"]
    assert tab(ctx, "f=1again") is None and len(fake.posts) == 2
    st = hook(sw, "status")
    assert st["running"] is False and st["stats"]["sent"] == 2
    assert sorted(hook(sw, "clicked")) == ["j1", "j2"]
    assert fake.bad == [] and fake.auth_fail == 0
    # 7 jobs handed out by a bot that ignores 'open' (agent 6's e2e checks the honouring bot: <= forms + 2): about
    # one 'next' per form, plus the start, learning that 'open' is ignored, the re-offered j1 and the final "nothing"
    assert fake.next_calls <= 7 + 5, fake.next_calls


def test_stop_releases_open_forms(server, browser):
    fake, base = server
    ctx, sw, control = browser
    with fake.lock:
        fake.queue = [job("k1", base, "cf7.html?f=k1"), job("k2", base, "cf7.html?f=k2"), job("k3", base, "cf7.html?f=k3"),
                      job("k4", base, "cf7.html?f=k4")]
        fake.supports_sending = False                    # a bot without the last check: the hand-out gate is enough
    posts = len(fake.posts)
    assert hook(sw, "start")["ok"] is True
    p = wait(control, lambda: (lambda p: p if has_bar(p) else None)(tab(ctx, "f=k1")), what="k1 bar")
    wait(control, lambda: tab(ctx, "f=k3"), what="k3 opened")
    assert tab(ctx, "f=k4") is None                      # only 3 open at once
    p.locator("#cfh-bar-host button[data-act=stop]").click()
    wait(control, lambda: not any(tab(ctx, f"f={k}") for k in ("k1", "k2", "k3")), what="tabs closed")
    assert len(fake.posts) == posts and hook(sw, "status")["running"] is False
    assert sorted(fake.claimed) == ["k1", "k2", "k3"]    # still Ray's: they come back first next time

    # start again: the same unfinished k1..k3 come back first. This bot has no last-check call: Ray solves k1, but
    # the helper can't check with the bot -> NOT sent (fail closed); once the bot answers, Ray's Send sends it once
    assert hook(sw, "start")["ok"] is True
    p = wait(control, lambda: (lambda p: p if has_bar(p) else None)(tab(ctx, "f=k1")), what="k1 bar again")
    p.click("#fakebox")
    wait(control, lambda: "Can't check with the bot" in bar_text(p), what="k1 fail closed")
    control.wait_for_timeout(800)                         # the watcher must not keep retrying by itself
    assert len(fake.posts) == posts and fake.result("k1") is None
    with fake.lock:
        fake.supports_sending = True
    p.locator("#cfh-bar-host button[data-act=send]").click()
    wait(control, lambda: fake.result("k1"), what="k1 result")
    assert fake.result("k1")["status"] == "sent" and len(fake.posts) == posts + 1
    wait(control, lambda: tab(ctx, "f=k4"), what="k4 opened after k1")   # 3 open again: k2, k3 + new k4
    hook(sw, "stop")


def test_dry_run_fills_but_never_sends(server, browser):
    fake, base = server
    ctx, sw, control = browser
    with fake.lock:
        fake.claimed.clear()                             # (the stop test left k2..k4 with this key)
        fake.queue = [{**job("d1", base, "cf7.html?f=d1"), "dry_run": True}, job("j1", base, "cf7.html?f=j1later")]
        fake.supports_sending = True
    posts, sends = len(fake.posts), len(fake.sending)
    assert hook(sw, "start")["ok"] is True
    p = wait(control, lambda: (lambda p: p if has_bar(p) else None)(tab(ctx, "f=d1")), what="d1 bar")
    p.click("#fakebox")
    wait(control, lambda: fake.result("d1"), what="d1 result")
    assert fake.result("d1")["status"] == "skipped" and fake.result("d1")["detail"] == "dry run"
    assert len(fake.posts) == posts and len(fake.sending) == sends
    assert "d1" not in hook(sw, "clicked")
    # a new session is handed j1 again (its result was lost, as the bot sees it): clicked before on this PC ->
    # reported as "already clicked", never opened or sent again
    wait(control, lambda: fake.result("j1") and fake.result("j1")["status"] == "unconfirmed", what="j1 ledger")
    assert "already clicked" in fake.result("j1")["detail"] and tab(ctx, "f=j1later") is None
    wait(control, lambda: hook(sw, "status")["running"] is False, what="session end")
    assert len(fake.posts) == posts


def test_bad_key_does_not_start(server, browser):
    fake, base = server
    ctx, sw, control = browser
    hook(sw, "configure", base, "wrong")
    with pytest.raises(Exception) as e:
        hook(sw, "start")
    assert "key" in str(e.value).lower() and "wrong" not in str(e.value)
    hook(sw, "configure", base, KEY)
