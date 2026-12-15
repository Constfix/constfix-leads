"""Home browser worker (homeworker/worker.py) against a fake assist server speaking agent 14's wire format
(leadbot/assist/remote.py: POST /api/assist/worker/{poll,frame,result}, X-Assist-Key, {job, actions[n, op]}).

Proves: nothing is sent before Ray's Done, exactly one send after it (a second Done or a re-offer never sends
again), taps on the CAPTCHA picture land on the right spot of the page (device pixel ratio 2, page scrolled), taps on
a link / old picture are refused, honeypots and marketing boxes are never touched, the right form and option are
picked, unusable forms are skipped and no-CAPTCHA forms handed back, all without sending.
"""
from __future__ import annotations

import base64
import importlib.util
import json
import logging
import os
import struct
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "homeworker"
KEY = "cfa_test-device-key-123"
RESULTS = ("sent", "unconfirmed", "failed", "skipped", "closed", "no_captcha")     # agent 14's remote.RESULTS


def _load_worker():
    spec = importlib.util.spec_from_file_location("cfw_worker", ROOT / "homeworker" / "worker.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["cfw_worker"] = mod
    spec.loader.exec_module(mod)
    return mod


W = _load_worker()


class Fake:
    """The server side, as agent 14 built it: one job handed out per poll, actions delivered once, frame numbers
    counted per job, only RESULTS accepted (plus 'not_solved' when accept_not_solved)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        self.offers: list[dict] = []
        self.actions: list[dict] = []
        self.n: dict[str, int] = {}
        self.delivered: dict[str, int] = {}
        self.frames: list[dict] = []
        self.seq: dict[str, int] = {}
        self.results: list[dict] = []
        self.rejected: list[dict] = []
        self.posts: list[tuple[str, dict]] = []
        self.auth_fail = 0
        self.accept_not_solved = True
        self.polls: list[dict] = []

    def offer(self, job: dict) -> None:
        with self.lock:
            self.offers.append(job)

    def act(self, jid, op: str, **kw) -> dict:
        jid = str(jid)
        with self.lock:
            self.n[jid] = self.n.get(jid, 0) + 1
            a = {"job": jid, "n": self.n[jid], "op": op, **kw}
            self.actions.append(a)
            return a

    def results_for(self, jid, status=None):
        return [r for r in self.results if str(r["job"]) == str(jid) and (status is None or r["status"] == status)]

    def frames_for(self, jid):
        return [f for f in self.frames if str(f["job"]) == str(jid)]

    def last_frame(self, jid):
        fr = self.frames_for(jid)
        return fr[-1] if fr else None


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
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n)
            if u.path.startswith("/api/assist/worker/"):
                if self.headers.get("X-Assist-Key") != KEY:
                    fake.auth_fail += 1
                    return self._json(403, {"error": "Not allowed: unknown device key."})
                body = json.loads(raw or b"{}")
                op = u.path.rsplit("/", 1)[1]
                with fake.lock:
                    if op == "poll":
                        fake.polls.append(body)
                        job = fake.offers.pop(0) if fake.offers else None
                        out = [a for a in fake.actions if a["n"] > fake.delivered.get(a["job"], 0)]
                        for a in out:
                            fake.delivered[a["job"]] = max(fake.delivered.get(a["job"], 0), a["n"])
                        return self._json(200, {"job": job, "actions": out, "server_time": int(time.time())})
                    if op == "frame":
                        png = base64.b64decode(body.get("png") or "", validate=True)
                        if png[:8] != b"\x89PNG\r\n\x1a\n" or png[12:16] != b"IHDR" or len(png) > 1_500_000:
                            return self._json(400, {"error": "bad picture"})
                        jid = str(body["job"])
                        fake.seq[jid] = fake.seq.get(jid, 0) + 1
                        fake.frames.append({**body, "seq": fake.seq[jid], "png_raw": png})
                        return self._json(200, {"ok": True, "seq": fake.seq[jid]})
                    if op == "result":
                        ok = body.get("status") in RESULTS or (body.get("status") == "not_solved" and fake.accept_not_solved)
                        if not ok:
                            fake.rejected.append(body)
                            return self._json(400, {"error": "status must be one of " + ", ".join(RESULTS)})
                        if body.get("screenshot"):
                            shot = base64.b64decode(body["screenshot"], validate=True)
                            if shot[:8] != b"\x89PNG\r\n\x1a\n":
                                return self._json(400, {"error": "screenshot: not a PNG"})
                        fake.results.append(body)
                        return self._json(200, {"ok": True})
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
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield fake, f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


@pytest.fixture(scope="module")
def browser_ctx(tmp_path_factory):
    from playwright.sync_api import sync_playwright
    os.environ["no_proxy"] = os.environ["NO_PROXY"] = "127.0.0.1,localhost"
    prof = tmp_path_factory.mktemp("profile")
    kw = {"headless": True, "viewport": W.VIEWPORT, "device_scale_factor": 2, "args": ["--no-proxy-server"]}
    if os.environ.get("CHROME_PATH"):
        kw["executable_path"] = os.environ["CHROME_PATH"]
    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(str(prof), **kw)
        yield ctx
        ctx.close()


@pytest.fixture
def env(server, browser_ctx, tmp_path):
    fake, base = server
    with fake.lock:
        fake.reset()
    w = W.Worker(W.Api(base, KEY, "test-pc"), browser_ctx, tmp_path)
    return fake, base, w


# the server's job, as remote.RemoteSession._prepare builds it
IDENT = {"name": "Ray", "first_name": "Ray", "last_name": "", "company": "ConstFix Ltd",
         "email": "sales@example-constfix.test", "phone": "020 3290 0000", "phone_digits": "02032900000",
         "website": "https://constfix.co.uk", "job_title": "Manager"}
MSG = ("Hello,\n\nWe're ConstFix Ltd, a London repairs and maintenance contractor. Could we be added to your list?"
       "\n\nIf you'd rather not hear from us, just reply 'no thanks' and we won't contact you again.\n\nKind regards,\nRay")


def job(jid, base, page, **kw):
    return {"id": str(jid), "firm_id": 1, "firm": f"Firm {jid}", "form_url": f"{base}/{page}",
            "allowed_hosts": ["127.0.0.1"], "kind": "first", "captcha_kind": "recaptcha",
            "subject": "Repairs and maintenance contractor", "message": MSG, "message_fits": {"2000": MSG},
            "identity": IDENT, "privacy_tick_allowed": True, "rules": [], "dry_run": False, **kw}


def drive(w, cond, n=80):
    for _ in range(n):
        w.step(wait=0)
        if cond():
            return True
        time.sleep(0.05)
    return False


def png_size(raw: bytes) -> tuple[int, int]:
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", raw[16:24])


def doc_center(ctx, base, sel) -> tuple[float, float]:
    """Where an element really is (document CSS px), measured on a separate page of the same size."""
    p = ctx.new_page()
    p.goto(base + "/cf7.html")
    r = p.evaluate("s => { const r = document.querySelector(s).getBoundingClientRect();"
                   " return [r.left + r.width / 2 + scrollX, r.top + r.height / 2 + scrollY]; }", sel)
    p.close()
    return r[0], r[1]


def frac(frame, pt) -> tuple[float, float]:
    rect = frame["rect"]
    return (pt[0] - rect["sx"] - rect["x"]) / rect["w"], (pt[1] - rect["sy"] - rect["y"]) / rect["h"]


def new_frame(fake, w, jid):
    n = len(fake.frames_for(jid))
    assert drive(w, lambda: len(fake.frames_for(jid)) > n)
    return fake.last_frame(jid)


# ------------------------------------------------------------------ unit
def test_map_tap_fractions_to_viewport():
    rect = {"x": 100, "y": 200, "w": 300, "h": 100, "sx": 0, "sy": 900}
    assert W.map_tap(rect, 0.5, 0.5) == (250, 250)
    assert W.map_tap(rect, 0, 0) == (101, 201)          # kept inside the picture
    assert W.map_tap(rect, 2, -1) == (399, 201)
    assert W.map_tap(rect, 0.1, 0.9) == pytest.approx((130, 290))


def test_helpers(tmp_path):
    assert W.safe_url("https://a.co.uk/contact") and W.safe_url("http://a.co.uk/")
    assert not W.safe_url("javascript:alert(1)") and not W.safe_url("file:///c:/x") and not W.safe_url("")
    assert W.on_site("https://www.a.co.uk/x", {"a.co.uk"}) and W.on_site("https://shop.a.co.uk/", {"a.co.uk"})
    assert not W.on_site("https://evil.com/a.co.uk", {"a.co.uk"}) and W.on_site("about:blank", {"a.co.uk"})
    led = W.Ledger(tmp_path / "s.json")
    led.add("7")
    assert "7" in W.Ledger(tmp_path / "s.json") and 7 in led and "8" not in led
    nj = W.normalise_job({"id": "s1", "identity": IDENT, "message_fits": {"500": "short", "2000": "long"}})
    assert nj["identity"]["first"] == "Ray" and nj["identity"]["last"] == ""
    assert nj["message_variants"] == ["long", "short"]


def test_launch_falls_back_to_chromium_when_edge_missing(tmp_path):
    calls = []

    class Chromium:
        def launch_persistent_context(self, profile, **kw):
            calls.append(kw.get("channel"))
            if kw.get("channel") == "msedge":
                raise RuntimeError("Chromium distribution 'msedge' is not found")
            return "ctx"

    class PW:
        chromium = Chromium()
    ctx, which = W.launch(PW(), tmp_path, headless=True)
    assert (ctx, which) == ("ctx", "chromium") and calls == ["msedge", None]
    assert (tmp_path / "profile").is_dir()


# ------------------------------------------------------------------ end to end with a real browser
def test_cf7_no_send_before_done_tap_mapping_one_send(env, browser_ctx):
    fake, base, w = env
    fake.offer(job("s101", base, "cf7.html"))
    assert drive(w, lambda: fake.frames_for("s101")), (fake.results, fake.rejected)
    assert fake.auth_fail == 0 and fake.polls[0]["worker"]["name"] == "test-pc"
    fr = fake.last_frame("s101")
    rect = fr["rect"]
    assert png_size(fr["png_raw"]) == (rect["w"] * 2, rect["h"] * 2)     # picture = the crop at dpr 2
    assert fr["state"]["solved"] is False and fr["state"]["kind"] == "recaptcha" and rect["sy"] > 0
    assert fr["text_field"] is False

    # Done before solving: nothing is sent, the job stays open (server knows 'not_solved')
    fake.act("s101", "done")
    assert drive(w, lambda: fake.results_for("s101", "not_solved"))
    assert fake.posts == [] and "s101" in w.jobs

    # a tap far from the tick box does nothing (the mapping is not trivially "anywhere works")
    fr = fake.last_frame("s101")
    fake.act("s101", "tap", x=0.03, y=0.97, frame=fr["seq"])
    fr = new_frame(fake, w, "s101")
    assert fr["state"]["solved"] is False and fr["ack"] == fake.n["s101"]

    # a tap on an old picture is refused and a fresh picture is sent
    fake.act("s101", "tap", x=0.5, y=0.5, frame=1)
    fr = new_frame(fake, w, "s101")
    assert "old" in fr["note"] and fr["state"]["solved"] is False

    # a tap on the 'Terms' link next to the CAPTCHA is refused (never a link, the send button, another tick box)
    fx, fy = frac(fr, doc_center(browser_ctx, base, "#terms"))
    assert 0 < fx < 1 and 0 < fy < 1
    fake.act("s101", "tap", x=fx, y=fy, frame=fr["seq"])
    fr = new_frame(fake, w, "s101")
    assert "link" in fr["note"] and w.jobs["s101"].page.url.endswith("/cf7.html")

    # Ray taps the tick box in the picture -> it lands on the box in the page (trusted click) -> solved
    fx, fy = frac(fr, doc_center(browser_ctx, base, "#fakebox"))
    assert 0 < fx < 1 and 0 < fy < 1
    fake.act("s101", "tap", x=fx, y=fy, frame=fr["seq"])
    fr = new_frame(fake, w, "s101")
    assert fr["state"]["solved"] is True
    assert fake.posts == []                                               # solving alone never sends

    # Done -> exactly one send, result read from the site
    fake.act("s101", "done")
    assert drive(w, lambda: fake.results_for("s101", "sent"))
    sent = fake.results_for("s101", "sent")[0]
    assert "Thank you for your message" in sent["proof_text"] and sent.get("level") == "server"
    assert base64.b64decode(sent["screenshot"])[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(fake.posts) == 1
    kind, data = fake.posts[0]
    assert kind == "cf7"
    assert data["your-name"] == "Ray" and data["your-email"] == IDENT["email"] and data["your-message"] == MSG
    assert data["your-tel"] == IDENT["phone"] and data["company"] == "ConstFix Ltd"
    assert data["iam"] == "Something else"                               # never 'resident' / 'managing agent'
    assert data.get("website-hp", "") == ""                              # honeypot untouched
    assert "news" not in data                                            # marketing box never ticked
    assert data["privacy"] == "1"                                        # privacy tick allowed and required
    assert data["g-recaptcha-response"].startswith("tok_")               # the answer came from Ray's own tap
    assert fake.rejected == []

    # more Done taps, re-delivered actions and a re-offer of the same job never send again
    fake.act("s101", "done")
    with fake.lock:
        fake.delivered["s101"] = 0                                       # the server re-sends everything
    fake.offer(job("s101", base, "cf7.html"))
    drive(w, lambda: False, n=10)
    assert len(fake.posts) == 1
    assert fake.results_for("s101", "unconfirmed")[-1]["detail"].startswith("send was already clicked")
    assert "s101" in W.Ledger(w.home / "submitted.json")


def test_done_unsolved_on_older_server_closes_without_sending(env):
    fake, base, w = env
    fake.accept_not_solved = False                                       # agent 14's RESULTS only
    fake.offer(job("s150", base, "cf7.html"))
    assert drive(w, lambda: fake.frames_for("s150"))
    fake.act("s150", "done")
    assert drive(w, lambda: fake.results_for("s150", "closed"))
    d = fake.results_for("s150", "closed")[0]["detail"]
    assert d.startswith("not sent") and "solved" in d
    assert fake.posts == [] and "s150" not in w.jobs and "s150" not in W.Ledger(w.home / "submitted.json")


def test_text_captcha_typed_by_ray_then_redirect(env):
    fake, base, w = env
    fake.offer(job("s202", base, "plain.html"))
    assert drive(w, lambda: fake.frames_for("s202"))
    fr = fake.last_frame("s202")
    assert fr["text_field"] is True and fr["state"]["answer_boxes"] == 1
    fake.act("s202", "done")                               # nothing typed yet -> not sent
    assert drive(w, lambda: fake.results_for("s202", "not_solved"))
    assert fake.posts == []
    fake.act("s202", "type", text="77", frame=fr["seq"])
    fr = new_frame(fake, w, "s202")
    fake.act("s202", "type", text="7", frame=fr["seq"])  # Ray corrects it: the box holds only his latest answer
    fr = new_frame(fake, w, "s202")
    assert fr["state"]["solved"] is True and fake.posts == []
    fake.act("s202", "done")
    assert drive(w, lambda: fake.results_for("s202", "sent"))
    res = fake.results_for("s202", "sent")[0]
    assert "redirected to /thank-you" in res["detail"] and "Thank you" in res["proof_text"]
    assert len(fake.posts) == 1 and fake.posts[0][1]["quiz"] == "7"
    assert fake.posts[0][1]["message"].replace("\r\n", "\n") == MSG      # browsers send CRLF


def test_prefill_several_tabs_skips_and_hand_backs(env, browser_ctx):
    fake, base, w = env
    before_pages = len(browser_ctx.pages)
    for jid, page in (("s301", "cf7.html"), ("s302", "resident.html"), ("s303", "nosales.html"),
                      ("s304", "nocaptcha.html")):
        fake.offer(job(jid, base, page))
    assert drive(w, lambda: fake.frames_for("s301") and fake.frames_for("s302")
                 and fake.results_for("s303", "skipped") and fake.results_for("s304", "no_captcha"))
    assert "no sales" in fake.results_for("s303", "skipped")[0]["detail"]
    assert len(w.jobs) == 2 and len(browser_ctx.pages) == before_pages + 2   # two forms filled in advance
    # resident page: the general form was picked, 'Something else' chosen, repair form untouched
    p = w.jobs["s302"].page
    assert p.evaluate("() => document.querySelector('form[data-cfh=\"1\"]').id") == "general"
    assert p.evaluate("() => document.querySelector('input[value=else]').checked") is True
    assert p.evaluate("() => document.querySelector('input[value=res]').checked") is False
    assert p.evaluate("() => document.querySelector('[name=rn]').value") == ""
    # Ray closes one in the Mini App (the server already ended it: no report) and skips the other: no sends
    fake.act("s301", "close")
    fake.act("s302", "skip", reason="not right")
    assert drive(w, lambda: w.jobs == {} and fake.results_for("s302", "closed"))
    assert fake.results_for("s301") == []
    assert fake.posts == [] and len(browser_ctx.pages) == before_pages and fake.rejected == []


def test_bad_key_is_refused_and_never_logged(server, browser_ctx, tmp_path, caplog):
    _fake, base = server
    w = W.Worker(W.Api(base, "wrong-key", "pc"), browser_ctx, tmp_path)
    caplog.set_level(logging.DEBUG)
    with pytest.raises(W.ApiError) as e:
        w.step(wait=0)
    assert e.value.code == 403
    assert "wrong-key" not in caplog.text and "wrong-key" not in str(e.value)
