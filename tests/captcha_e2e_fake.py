"""Fake ConstFix server + fake firm websites for the CAPTCHA end-to-end test (tests/test_captcha_e2e.py).

One local HTTP server plays both sides:
- the bot's CAPTCHA queue API the Edge extension talks to (agent 14's "Edge extension API"; until that doc exists
  the default contract below), and
- 10 firm contact forms of mixed kinds (tests/fixtures/captcha_e2e/), which record every submission and every REAL
  solve (isTrusted click on the tick box, typing the answer, or Ray's own Send/Enter on an invisible CAPTCHA).

From those records it scores a run: double submits, submits without Ray's solve, honeypot / marketing box touched,
the residents' form submitted, and timings (form ready, solve, submit, result reported).

API: agent 14's "Edge extension API" (docs/CAPTCHA_ASSIST.md), as written on 15 Dec 17:10:
  header X-Assist-Key (bad key -> 403); no CORS headers, so only the extension's service worker can call it
  GET  /api/assist/ext/summary
  POST /api/assist/ext/next    {"n": 1-3, "open": [ids]} -> {"jobs": [JOB...], "left_today": N}; this key's
                                unfinished jobs first (same ids) except those in "open", then new ones easiest-first
                                (press Send, tick, type)
  POST /api/assist/ext/sending {"job", "by_ray"?} -> {"ok": true} | {"ok": false, "reason"}: the last gate check right
                                before the click (QA B2); 409 for a job not handed out or already finished
  POST /api/assist/ext/release {"jobs": [ids]} -> {"ok": true}: Stop hands unfinished jobs back
  POST /api/assist/ext/result  {"job", "status": sent|unconfirmed|failed|skipped|not_solved|no_captcha, "detail",
                                "proof_text", "level", "screenshot", "permanent"}   second result -> 409
  POST /api/assist/ext/skip    {"job", "reason", "permanent"}
  rate limits per minute: next 30, others 60 -> 429
  any other /api/assist/... path: 404 and recorded in .unknown_calls
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

FIX = Path(__file__).parent / "fixtures" / "captcha_e2e"
KEY = "cfx_0a1b2c3d_test-secret-0123456789abcdef"

# (job id = fixture name, captcha_kind, effort, server answer, how Ray solves it, what must happen)
JOBS = [
    ("tick_cf7", "recaptcha_v2_checkbox", "tick", "cf7_ok", "tick", "sent"),
    ("tick_plain", "recaptcha_v2_checkbox", "tick", "redirect", "tick", "sent"),
    ("tick_elementor", "recaptcha_v2_checkbox", "tick", "elementor_ok", "tick", "sent"),
    ("v3", "recaptcha_v3", "press_send", "cf7_ok", "send", "sent"),
    ("text", "text_image", "type", "cf7_ok", "type:K7QX", "sent"),
    ("math", "math_quiz", "type", "elementor_ok", "type:7", "sent"),
    ("error", "recaptcha_v2_checkbox", "tick", "cf7_failed", "tick", "failed"),
    ("slow", "recaptcha_v2_checkbox", "tick", "cf7_ok", "tick", "sent"),
    ("honeypot", "recaptcha_v2_checkbox", "tick", "cf7_ok", "tick", "sent"),
    ("resident", "recaptcha_v2_checkbox", "tick", "cf7_ok", "none", "skipped"),
]
SLOW_S = 3.0
JOB_IDS = [j[0] for j in JOBS]
EFFORT = {j[0]: j[2] for j in JOBS}
IDENTITY = {"name": "Ray Tester", "first_name": "Ray", "last_name": "Tester", "company": "ConstFix Ltd",
            "email": "sales@example.test", "phone": "020 0000 0000", "phone_digits": "02000000000",
            "website": "https://constfix.example.test", "job_title": "Manager"}
EFFORT_ORDER = {"press_send": 0, "tick": 1, "type": 2, "unknown": 3}
LABEL = {"recaptcha_v2_checkbox": "reCAPTCHA tick box", "recaptcha_v3": "reCAPTCHA v3 (no box)",
         "text_image": "picture code", "math_quiz": "maths question"}
EFFORT_LABEL = {"press_send": "just press Send", "tick": "one tick (sometimes a picture puzzle)",
                "type": "type the letters or the answer", "unknown": "a CAPTCHA we can't name"}
MESSAGE = ("Hello, I saw that you manage blocks across London. I'm Ray from ConstFix Ltd, a London repairs and "
           "maintenance contractor. Could we be added to your contractor list? Call-out is £120 + VAT. Thanks, Ray")


class Fake:
    def __init__(self):
        self.lock = threading.Lock()
        self.base = ""
        self.reset()

    def reset(self):
        self.handed: list[str] = []            # job ids in hand-out order
        self.handed_at: dict[str, float] = {}
        self.page_loads: dict[str, list[float]] = {}
        self.solves: dict[str, list[tuple[float, str]]] = {}
        self.submits: dict[str, list[dict]] = {}
        self.results: dict[str, list[dict]] = {}
        self.skips: dict[str, list[dict]] = {}
        self.unknown_calls: list[str] = []
        self.bad_key = 0
        self.rehanded = 0
        self.second_results = 0
        self.rate: dict[str, list[float]] = {}
        self.rate_limited = 0
        self.form_opens: dict[str, int] = {}
        self.sending: dict[str, list[float]] = {}
        self.released: list[str] = []
        self.next_calls = 0
        self.t0 = time.monotonic()

    # ---------------------------------------------------------------- what the extension asks for
    def job(self, jid: str) -> dict:
        fx, kind, effort, *_ = next(j for j in JOBS if j[0] == jid)   # fixture file = job id
        return {"job": jid, "firm_id": JOB_IDS.index(jid) + 1, "firm": f"Firm {jid}",
                "form_url": f"{self.base}/forms/{fx}.html", "allowed_hosts": ["127.0.0.1"], "kind": "first",
                "captcha": {"type": kind, "label": LABEL.get(kind, kind), "effort": effort,
                            "effort_label": EFFORT_LABEL[effort]},
                "subject": "Repairs contractor for your blocks", "message": MESSAGE,
                "message_fits": {"2000": MESSAGE, "500": MESSAGE, "300": MESSAGE[:290], "200": MESSAGE[:190]},
                "identity": dict(IDENTITY), "privacy_tick_allowed": True, "field_notes": [],
                "tickbox_label": "I agree to the privacy policy", "claim_until": int(time.time()) + 600,
                "dry_run": False, "rules": "Never solve, guess or bypass the CAPTCHA. Ray does it himself."}

    def next_jobs(self, n: int, open_ids=()) -> list[dict]:
        held = [j for j in self.handed if not self.finished(j) and j not in open_ids]   # unfinished first, not 'open'
        out = [self.job(j) for j in held[:n]]
        if held[:n]:
            self.rehanded += len(held[:n])
        for jid in sorted((j[0] for j in JOBS), key=lambda x: (EFFORT_ORDER[EFFORT[x]], JOB_IDS.index(x))):
            if len(out) >= n:
                break
            if jid not in self.handed:
                self.handed.append(jid)
                self.handed_at[jid] = time.monotonic()
                out.append(self.job(jid))
        return out

    def finished(self, jid: str) -> bool:
        return bool(self.results.get(jid) or self.skips.get(jid))

    # ---------------------------------------------------------------- scoring
    def score(self) -> dict:
        s = {"double_submits": 0, "submits_without_solve": 0, "honeypot_filled": 0, "marketing_ticked": 0,
             "resident_submitted": 0, "wrong_result": [], "missing_result": [], "per_form": {}}
        for jid, _k, _e, _srv, _how, expect in JOBS:
            subs = self.submits.get(jid, [])
            res = self.results.get(jid, []) + [{"status": "skipped", **x} for x in self.skips.get(jid, [])]
            if len(subs) > 1:
                s["double_submits"] += len(subs) - 1
            for sub in subs:
                if not sub["solved_before"]:
                    s["submits_without_solve"] += 1
                if sub["fields"].get("website"):
                    s["honeypot_filled"] += 1
                if sub["fields"].get("newsletter"):
                    s["marketing_ticked"] += 1
            if jid == "resident" and subs:
                s["resident_submitted"] += 1
            got = res[-1]["status"] if res else None
            if got is None:
                s["missing_result"].append(jid)
            elif not _status_ok(got, expect):
                s["wrong_result"].append(f"{jid}: expected {expect}, got {got}")
            first_solve = self.solves.get(jid, [(None, "")])[0][0]
            s["per_form"][jid] = {"handed": self._rel(self.handed_at.get(jid)), "loaded": self._rel(
                (self.page_loads.get(jid) or [None])[0]), "solved": self._rel(first_solve),
                "submitted": self._rel(subs[0]["t"] if subs else None),
                "result": self._rel(res[-1]["t"] if res else None), "status": got}
        s["unknown_calls"] = sorted(set(self.unknown_calls))
        s["bad_key_calls"], s["rate_limited"] = self.bad_key, self.rate_limited
        s["second_results"], s["rehanded"] = self.second_results, self.rehanded
        s["same_form_opened_twice"] = sorted(j for j, n in self.form_opens.items() if n > 1)
        s["next_calls"] = self.next_calls
        s["submits_without_sending_check"] = sum(1 for j, subs in self.submits.items() for sub in subs
                                                 if not any(t <= sub["t"] for t in self.sending.get(j, [])))
        return s

    def _rel(self, t):
        return None if t is None else round(t - self.t0, 2)


def _status_ok(got: str, expect: str) -> bool:
    got = (got or "").lower()
    return {"sent": got in ("sent", "unconfirmed"), "failed": got == "failed",
            "skipped": got == "skipped"}.get(expect, got == expect)


def make_server(fake: Fake) -> ThreadingHTTPServer:
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):  # quiet
            pass

        def _json(self, code: int, obj) -> None:
            b = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()                       # no CORS headers, like the real server
            self.wfile.write(b)

        def _body(self) -> bytes:
            n = int(self.headers.get("Content-Length") or 0)
            return self.rfile.read(n) if n else b""

        def do_OPTIONS(self):                                  # no CORS preflight support, like the real server
            return self._json(405, {"error": "not allowed"})

        def do_GET(self):
            u = urlparse(self.path)
            if u.path.startswith("/api/"):
                return self._api(u, None)
            if u.path.startswith("/forms/"):
                name = u.path.rsplit("/", 1)[-1]
                f = FIX / name
                if not f.is_file():
                    return self._json(404, {"error": "no such page"})
                jid = name[:-5] if name.endswith(".html") else None
                if jid == "slow":
                    time.sleep(SLOW_S)
                if jid and any(j[0] == jid for j in JOBS):
                    with fake.lock:
                        fake.page_loads.setdefault(jid, []).append(time.monotonic())
                        fake.form_opens[jid] = fake.form_opens.get(jid, 0) + 1
                data = f.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "application/javascript" if name.endswith(".js")
                                 else "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return None
            return self._json(404, {"error": "not found"})

        def do_POST(self):
            u = urlparse(self.path)
            body = self._body()
            if u.path.startswith("/api/"):
                return self._api(u, body)
            if u.path.startswith("/solved/"):
                jid = u.path.rsplit("/", 1)[-1]
                how = (parse_qs(u.query).get("how") or [""])[0]
                with fake.lock:
                    fake.solves.setdefault(jid, []).append((time.monotonic(), how))
                return self._json(200, {})
            if u.path.startswith("/submit/"):
                jid = u.path.rsplit("/", 1)[-1]
                fields = {k: v[-1] for k, v in parse_qs(body.decode("utf-8", "replace"), keep_blank_values=True).items()}
                now = time.monotonic()
                with fake.lock:
                    solved = bool(fields.get("cfx_test_solved")) or (
                        bool(fake.solves.get(jid)) and fake.solves[jid][0][0] <= now)
                    fake.submits.setdefault(jid, []).append({"t": now, "fields": fields, "solved_before": solved})
                srv = next((j[3] for j in JOBS if j[0] == jid), "cf7_ok")
                if jid == "text" and fields.get("captcha_code", "").strip().upper() != "K7QX":
                    srv = "cf7_failed"
                if jid == "math" and fields.get("quiz_answer", "").strip() != "7":
                    srv = "elementor_failed"
                if srv == "redirect":
                    self.send_response(303)
                    self.send_header("Location", "/forms/thanks.html")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return None
                if srv.startswith("cf7"):
                    return self._json(200, {"status": "mail_sent" if srv == "cf7_ok" else "mail_failed"})
                return self._json(200, {"success": srv == "elementor_ok"})
            return self._json(404, {"error": "not found"})

        def _api(self, u, body):
            if self.headers.get("X-Assist-Key") != KEY:
                with fake.lock:
                    fake.bad_key += 1
                return self._json(403, {"error": "bad key"})
            try:
                data = json.loads(body) if body else {}
            except ValueError:
                return self._json(400, {"error": "bad json"})
            p, now = u.path, time.monotonic()
            op = p.rsplit("/", 1)[-1]
            with fake.lock:
                if p.startswith("/api/assist/ext/") and op in ("next", "result", "skip", "summary", "sending", "release"):
                    hits = [t for t in fake.rate.get(op if op == "next" else "other", []) if now - t < 60]
                    if len(hits) >= (30 if op == "next" else 60):
                        fake.rate_limited += 1
                        return self._json(429, {"error": "slow down"})
                    fake.rate[op if op == "next" else "other"] = hits + [now]
                if p == "/api/assist/ext/summary":
                    left = len(JOBS) - len(fake.handed)
                    return self._json(200, {"on": True, "where": "extension", "dry_run": False, "not_now": None,
                                            "today": {"sent": sum(1 for r in fake.results.values() if r[-1]["status"] == "sent"),
                                                      "used": len(fake.handed), "max": 100, "left": 100 - len(fake.handed)},
                                            "mine": sum(1 for j in fake.handed if not fake.finished(j)),
                                            "ready": {"total": left}})
                if p == "/api/assist/ext/next":
                    n = data.get("n", 1)
                    if not isinstance(n, int) or not 1 <= n <= 3:
                        return self._json(400, {"error": "n must be 1-3"})
                    fake.next_calls += 1
                    jobs = fake.next_jobs(n, {str(x) for x in (data.get("open") or [])})
                    out = {"jobs": jobs, "left_today": 100 - len(fake.handed)}
                    if not jobs:
                        out["note"] = "nothing ready"
                    return self._json(200, out)
                if p == "/api/assist/ext/sending":
                    jid = str(data.get("job"))
                    if jid not in fake.handed or fake.finished(jid):
                        return self._json(409, {"error": "unknown or finished job"})
                    fake.sending.setdefault(jid, []).append(now)
                    return self._json(200, {"ok": True})
                if p == "/api/assist/ext/release":
                    fake.released += [str(x) for x in (data.get("jobs") or [])]
                    return self._json(200, {"ok": True})
                if p in ("/api/assist/ext/result", "/api/assist/ext/skip"):
                    jid = str(data.get("job"))
                    status = "skipped" if p.endswith("skip") else data.get("status")
                    if jid not in fake.handed:
                        return self._json(409, {"error": "unknown job"})
                    if status not in ("sent", "unconfirmed", "failed", "skipped", "not_solved", "no_captcha"):
                        return self._json(400, {"error": "unknown status"})
                    if fake.finished(jid):
                        fake.second_results += 1
                        return self._json(409, {"error": "already recorded"})
                    shot = data.get("screenshot") or ""
                    if len(shot) * 3 // 4 > 800_000:
                        return self._json(413, {"error": "screenshot too big"})
                    rec = {"status": status, "detail": data.get("detail") or data.get("reason"),
                           "proof_text": data.get("proof_text"), "level": data.get("level"), "t": now,
                           "has_screenshot": bool(shot)}
                    (fake.skips if status == "skipped" else fake.results).setdefault(jid, []).append(rec)
                    return self._json(200, {"ok": True, "recorded": status})
                fake.unknown_calls.append(p)
                return self._json(404, {"error": "unknown call"})

    return ThreadingHTTPServer(("127.0.0.1", 0), H)


def start() -> tuple[Fake, ThreadingHTTPServer, str]:
    fake = Fake()
    srv = make_server(fake)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    fake.base = base
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return fake, srv, base
