#!/usr/bin/env python3
"""ConstFix form worker - runs CAPTCHA forms in a real browser window on Ray's own PC.

Ray works only in the Telegram Mini App. This program sits on his Windows PC, connects OUT to the bot's server
(HTTPS, no open ports), and:
  1. opens the firm's contact form the server hands it, in its own Edge window (own profile folder);
  2. fills it honestly with the bot's own field rules (formrules.js): never a honeypot, never a marketing box;
  3. sends the server a cropped picture of the CAPTCHA area for the Mini App;
  4. carries out ONLY Ray's own actions from the Mini App - a tap on that picture (only ever on the CAPTCHA, never a
     link, the send button, a dropdown or another tick box), text he typed into the CAPTCHA box, Backspace, refresh -
     and sends a new picture after each;
  5. when Ray taps Done and the site's CAPTCHA has its answer, clicks the form's own send button once, reads the
     result and uploads the proof.
It never interacts with a CAPTCHA by itself, never uses a solving service, never hides that it is automated, and
never sends a form without Ray's Done. Wire protocol: docs/HOME_WORKER.md (agent 14's leadbot/assist/remote.py).

Run: ConstFix-Form-Worker.bat (Windows). Settings via environment: CFW_SERVER, CFW_HOME, CFW_HEADLESS=1 (tests).
"""
from __future__ import annotations

import base64
import getpass
import json
import logging
import os
import platform
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

VERSION = "1.0"
SERVER = os.environ.get("CFW_SERVER", "https://srv2272028.hstgr.cloud").rstrip("/")
API = "/api/assist/worker"
HOME = Path(os.environ.get("CFW_HOME") or Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "ConstFixFormWorker")
RULES_JS = (Path(__file__).resolve().parent / "formrules.js").read_text("utf-8")
SUBMIT_SEL = "button[type=submit], input[type=submit], input[type=image], button:not([type])"
SLOTS = 3                  # the form Ray is on + up to 2 filled in advance (if the server offers them)
RESULT_WAIT_S = 20         # after the click, wait this long for a clear result
CHALLENGE_WAIT_S = 180     # a picture challenge that pops up after the click: Ray gets this long
NAV_TIMEOUT_MS = 30_000
LONG_POLL_S = 20
MAX_PNG = 1_500_000        # the server's limit for one picture
VIEWPORT = {"width": 1280, "height": 900}
TAP_REFUSED = {"link": "that spot is a link", "submit": "that spot is the send button - tap Done instead",
               "select": "that spot is a dropdown", "tickbox": "that spot is a tick box that isn't the CAPTCHA",
               "field": "that spot is one of the filled-in boxes", "frame": "that spot isn't the CAPTCHA",
               "none": "nothing there"}

log = logging.getLogger("cfw")


# ------------------------------------------------------------------ pure helpers (unit-tested)
def map_tap(rect: dict, fx: float, fy: float) -> tuple[float, float]:
    """A tap at fraction (fx, fy) of the CAPTCHA picture -> viewport CSS pixels. The picture is rect (viewport CSS
    pixels) shot at the device pixel ratio, so fractions map straight onto the rect. Taps are kept inside it."""
    fx = min(max(float(fx), 0.0), 1.0)
    fy = min(max(float(fy), 0.0), 1.0)
    x = rect["x"] + fx * rect["w"]
    y = rect["y"] + fy * rect["h"]
    return min(max(x, rect["x"] + 1), rect["x"] + rect["w"] - 1), min(max(y, rect["y"] + 1), rect["y"] + rect["h"] - 1)


def host_of(url: str) -> str:
    return (urllib.parse.urlparse(url or "").hostname or "").lower().removeprefix("www.")


def safe_url(u: str) -> bool:
    try:
        p = urllib.parse.urlparse(u or "")
    except ValueError:
        return False
    return p.scheme in ("http", "https") and bool(p.hostname)


def on_site(url: str, allowed: set[str]) -> bool:
    if not allowed or urllib.parse.urlparse(url or "").scheme in ("about", "data", "blob"):
        return True
    h = host_of(url)
    return any(h == a or h.endswith("." + a) for a in allowed)


def normalise_job(job: dict) -> dict:
    """The server's job -> what formrules.js expects (identity names, shorter honest message versions)."""
    ident = job.get("identity") or {}
    first = ident.get("first") or ident.get("first_name") or ident.get("name") or ""
    last = ident["last"] if ident.get("last") is not None else (ident.get("last_name") or "")
    full = ident.get("full") or ident.get("name") or " ".join(x for x in (first, last) if x)
    fits = job.get("message_fits") or {}
    variants = list(job.get("message_variants") or [])
    for k in sorted(fits, key=lambda k: -int(k)):
        if fits[k] and fits[k] not in variants:
            variants.append(fits[k])
    return {**job, "identity": {"first": first, "last": last, "full": full, "company": ident.get("company", ""),
                                "email": ident.get("email", ""), "phone": ident.get("phone", ""),
                                "website": ident.get("website") or "https://constfix.co.uk",
                                "job_title": ident.get("job_title") or "Manager"},
            "message_variants": variants}


class Ledger:
    """Jobs whose send button was clicked, written BEFORE the click: a crash or restart never clicks twice."""

    def __init__(self, path: Path):
        self.path = path
        try:
            self.ids = set(json.loads(path.read_text("utf-8")))
        except (OSError, ValueError):
            self.ids = set()

    def __contains__(self, job_id) -> bool:
        return str(job_id) in self.ids

    def add(self, job_id) -> None:
        self.ids.add(str(job_id))
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(sorted(self.ids)[-5000:]), "utf-8")
        os.replace(tmp, self.path)


# ------------------------------------------------------------------ server API (stdlib only)
class ApiError(Exception):
    def __init__(self, code: int, msg: str):
        super().__init__(f"{code}: {msg}")
        self.code = code


class Api:
    def __init__(self, base: str, key: str, name: str = ""):
        self.base, self.key = base.rstrip("/"), key
        self.name = (name or platform.node() or "PC")[:40]
        self.ctx = ssl.create_default_context()

    def _post(self, path: str, body: dict, timeout: float = 40) -> dict:
        req = urllib.request.Request(self.base + API + path, data=json.dumps(body).encode(), method="POST", headers={
            "X-Assist-Key": self.key, "Content-Type": "application/json", "User-Agent": "ConstFixFormWorker/" + VERSION})
        kw = {"context": self.ctx} if self.base.startswith("https") else {}
        try:
            with urllib.request.urlopen(req, timeout=timeout, **kw) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read() or b"{}").get("error", "")
            except ValueError:
                msg = ""
            raise ApiError(e.code, str(msg)[:200]) from None

    def poll(self, wait: int, jobs: list, free: int) -> dict:
        return self._post("/poll", {"worker": {"name": self.name, "version": VERSION}, "wait": wait,
                                    "jobs": jobs, "free": free}, timeout=wait + 20)

    def frame(self, payload: dict) -> dict:
        return self._post("/frame", payload)

    def result(self, payload: dict) -> dict:
        return self._post("/result", payload)


# ------------------------------------------------------------------ one form = one tab
class Job:
    def __init__(self, data: dict, page):
        self.id = str(data["id"])
        self.data = data
        self.name = str(data.get("firm") or data.get("name") or "")[:40]
        self.allowed = {h.lower().removeprefix("www.") for h in (data.get("allowed_hosts") or [])} | \
                       ({host_of(data.get("form_url", ""))} - {""})
        self.page = page
        self.stage = "opening"          # opening | ready | waiting | challenge | done
        self.rect: dict | None = None    # crop of the last picture sent (viewport CSS px + scroll)
        self.frame_id = 0                # the server's number for the last picture (taps name the picture)
        self.ack = 0                     # last action number carried out
        self.deadline = 0.0
        self.prev_url = ""
        self.navigated = False
        self.kind = "none"
        self.started = time.monotonic()


class Worker:
    def __init__(self, api: Api, context, home: Path, clock=time.monotonic):
        self.api, self.context, self.home, self.clock = api, context, home, clock
        self.jobs: dict[str, Job] = {}
        self.seen: dict[str, int] = {}        # job id -> highest action number handled
        self.ledger = Ledger(home / "submitted.json")
        self.accepts_not_solved = False       # does the server know the 'not_solved' status? (else 'closed')

    # ---------------------------------------------------------------- loop
    def run(self) -> None:
        backoff = 2
        while True:
            try:
                self.step()
                backoff = 2
            except ApiError as e:
                if e.code in (401, 403):
                    print("  The server refused the helper key. Make a new one in Telegram (CAPTCHA forms > My PC),")
                    print("  delete device.key in", self.home, "and start again.")
                log.warning("server said %s", e.code)
                time.sleep(backoff)
                backoff = min(backoff * 2, 60)
            except (urllib.error.URLError, OSError, TimeoutError) as e:
                log.warning("server not reachable (%s); retrying in %ss", type(e).__name__, backoff)
                print(f"  ... can't reach the server, trying again in {backoff}s")
                time.sleep(backoff)
                backoff = min(backoff * 2, 60)

    def busy(self) -> bool:
        return any(j.stage in ("waiting", "challenge", "opening") for j in self.jobs.values())

    def step(self, wait: int | None = None) -> None:
        if wait is None:
            wait = 0 if self.busy() else LONG_POLL_S
        r = self.api.poll(wait, list(self.jobs), SLOTS - len(self.jobs))
        jobs = r.get("jobs") or ([r["job"]] if r.get("job") else [])
        for data in jobs:
            self._safely(lambda d=data: self.open(d), str(data.get("id", "")))
        for a in sorted(r.get("actions") or [], key=lambda a: (str(a.get("job", "")), int(a.get("n", 0)))):
            jid, n = str(a.get("job", "")), int(a.get("n", 0))
            if n and n <= self.seen.get(jid, 0):
                continue                                  # already carried out
            if n:
                self.seen[jid] = n
                if jid in self.jobs:
                    self.jobs[jid].ack = max(self.jobs[jid].ack, n)
            self._safely(lambda a=a: self.handle(a), jid)
        self.tick()
        if self.busy() and wait == 0:
            time.sleep(0.4)

    def _safely(self, fn, jid: str) -> None:
        try:
            fn()
        except ApiError:
            raise
        except Exception as e:                            # one bad page must never stop the worker
            log.exception("job action failed")
            j = self.jobs.get(jid)
            if j is not None and j.stage not in ("waiting", "challenge"):
                self.finish(j, "unconfirmed" if jid in self.ledger else "closed",
                            detail=f"helper error: {type(e).__name__}")

    # ---------------------------------------------------------------- actions from the server (= Ray in the Mini App)
    def handle(self, a: dict) -> None:
        op = a.get("op")
        j = self.jobs.get(str(a.get("job", "")))
        if j is None:
            return
        if op in ("tap", "type", "key", "refresh", "focus"):
            try:
                j.page.bring_to_front()
            except Exception:
                pass
        if op in ("refresh", "focus"):
            self.send_frame(j)
        elif op == "tap":
            self.tap(j, a)
        elif op == "type":
            self.type_text(j, a)
        elif op == "key":
            self.key(j, a)
        elif op == "done":
            self.done(j)
        elif op in ("close", "skip"):
            if j.stage in ("ready", "opening"):
                # 'close': the server already ended the job; 'skip': tell it (nothing was sent either way)
                self.finish(j, "closed", detail=(a.get("reason") or "closed in the Mini App")[:120], report=op == "skip")

    def _inject(self, page) -> None:
        if not page.evaluate("() => !!window.CFH"):
            page.evaluate(RULES_JS)

    def open(self, raw: dict) -> None:
        data = normalise_job(raw)
        jid = str(data["id"])
        if jid in self.jobs:
            return
        if jid in self.ledger:
            self._report({"job": jid, "status": "unconfirmed", "detail": "send was already clicked on this PC earlier"})
            return
        if not safe_url(data.get("form_url", "")):
            self._report({"job": jid, "status": "skipped", "detail": "bad form address"})
            return
        page = self.context.new_page()
        j = Job(data, page)
        self.jobs[jid] = j
        page.on("framenavigated", lambda fr, j=j: setattr(j, "navigated", True) if fr == j.page.main_frame else None)
        print(f"  opening {j.name} ...")
        try:
            page.goto(data["form_url"], wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
        except Exception as e:
            self.finish(j, "skipped", detail=f"page didn't load ({type(e).__name__})")
            return
        try:
            page.wait_for_load_state("load", timeout=8000)
        except Exception:
            pass
        page.wait_for_timeout(800)
        if not on_site(page.url, j.allowed):
            self.finish(j, "skipped", detail=f"the form page moved to another site ({host_of(page.url)})")
            return
        self._inject(page)
        prep = page.evaluate("job => CFH.prepare(job)", data)
        if not prep.get("ok"):
            self.finish(j, "skipped", detail=prep.get("reason", "form not usable")[:160])
            return
        if prep["captcha"]["kind"] == "none" and not prep["captcha"]["fields"]:
            self.finish(j, "no_captcha", detail="no CAPTCHA on this form now - the normal forms lane can send it")
            return
        for st in prep["plan"]:                     # real input events, the way a person fills a form
            loc = page.locator(f'[data-cfh-i="{st["i"]}"]').first
            if st["act"] == "fill":
                loc.fill(st["value"])
            elif st["act"] == "select":
                loc.select_option(value=st["value"])
            elif st["act"] in ("radio", "tick"):
                try:
                    loc.check(timeout=4000)
                except Exception:
                    loc.check(force=True, timeout=4000)
        j.kind = prep["captcha"]["kind"]
        j.navigated = False
        j.stage = "ready"
        self.send_frame(j)                          # the first picture tells the server the form is ready

    def _guard_site(self, j: Job) -> bool:
        if on_site(j.page.url, j.allowed):
            return True
        try:
            j.page.go_back(wait_until="domcontentloaded", timeout=10_000)
        except Exception:
            pass
        self.send_frame(j, note="that tap opened another site - went back")
        return False

    def tap(self, j: Job, a: dict) -> None:
        if j.stage not in ("ready", "challenge") or not j.rect:
            return
        if int(a.get("frame", -1)) != j.frame_id:
            self.send_frame(j, note="that picture was old - here is the current one")
            return
        sx, sy = j.page.evaluate("() => [window.scrollX, window.scrollY]")
        if (sx, sy) != (j.rect["sx"], j.rect["sy"]):
            j.page.evaluate("([x, y]) => window.scrollTo(x, y)", [j.rect["sx"], j.rect["sy"]])
        x, y = map_tap(j.rect, a.get("x", 0.5), a.get("y", 0.5))
        self._inject(j.page)
        where = j.page.evaluate("([x, y]) => CFH.tapTarget(x, y)", [x, y])
        if where != "ok":
            self.send_frame(j, note=TAP_REFUSED.get(where, "that spot isn't the CAPTCHA") + " - nothing was clicked",
                            keep_rect=True)
            return
        j.page.mouse.click(x, y)
        j.page.wait_for_timeout(900)
        if not self._guard_site(j):
            return
        self.send_frame(j, keep_rect=True)

    def type_text(self, j: Job, a: dict) -> None:
        if j.stage not in ("ready", "challenge"):
            return
        text = "".join(ch for ch in str(a.get("text", "")) if ch.isprintable())[:64]
        self._inject(j.page)
        t = j.page.evaluate("() => CFH.textTarget()")
        if t["n"]:
            k = t["focused"] if t["focused"] >= 0 else int(a.get("field", 0) or 0)
            j.page.locator(f'[data-cfh-cap="{k}"]').first.fill(text)     # only ever the CAPTCHA's own box
        elif t["iframe"]:
            j.page.keyboard.type(text, delay=40)                         # a CAPTCHA frame Ray tapped into
        else:
            self.send_frame(j, note="tap the CAPTCHA's answer box first", keep_rect=True)
            return
        j.page.wait_for_timeout(300)
        self.send_frame(j, keep_rect=True)

    def key(self, j: Job, a: dict) -> None:
        if j.stage not in ("ready", "challenge") or a.get("key") != "Backspace":
            return
        self._inject(j.page)
        t = j.page.evaluate("() => CFH.textTarget()")
        if t["focused"] >= 0 or t["iframe"]:
            j.page.keyboard.press("Backspace")
        self.send_frame(j, keep_rect=True)

    def done(self, j: Job) -> None:
        if j.stage != "ready":
            return                                   # waiting / finished: a second Done never sends again
        if j.id in self.ledger:
            self.finish(j, "unconfirmed", detail="send was already clicked earlier")
            return
        self._inject(j.page)
        st = j.page.evaluate("() => CFH.state()")
        if not st["form_present"]:
            self.finish(j, "skipped", detail="the form has gone from the page")
            return
        no_puzzle = st["kind"] in ("none", "recaptcha_invisible") and not st["typed"]
        why = None
        if not (st["solved"] or no_puzzle):
            why = "Done was tapped before the CAPTCHA was solved"
        else:
            pre = j.page.evaluate("() => CFH.beforeSubmit()")
            if not pre.get("ok"):
                why = pre.get("reason", "the form isn't ready")
        if why:
            # the server is waiting for a result: say clearly that NOTHING was sent (the firm stays for later)
            self.send_frame(j, note="not sent - " + why)
            self._report({"job": j.id, "status": "not_solved", "detail": "not sent: " + why}, fallback="closed")
            if not self.accepts_not_solved:          # an older server ended the job on 'closed': close the tab
                self.finish(j, "closed", detail="not sent: " + why, report=False)
            return
        self.ledger.add(j.id)                         # written before the click: never twice
        j.prev_url = j.page.url
        j.navigated = False
        btn = j.page.locator('form[data-cfh="1"]').locator(SUBMIT_SEL).first
        clicked = False
        if btn.count():
            try:
                btn.click(timeout=8000)
                clicked = True
            except Exception:
                clicked = False
        if not clicked:                               # something covers the button: submit the form itself
            j.page.evaluate("() => { const f = document.querySelector('form[data-cfh=\"1\"]'); "
                            "const b = f.querySelector('" + SUBMIT_SEL.replace("'", "\\'") + "'); "
                            "f.requestSubmit(b || undefined); }")
        print(f"  sent {j.name} - checking the result ...")
        j.stage = "waiting"
        j.deadline = self.clock() + RESULT_WAIT_S

    # ---------------------------------------------------------------- after the click
    def tick(self) -> None:
        for j in list(self.jobs.values()):
            if j.stage not in ("waiting", "challenge"):
                continue
            try:
                self._tick_job(j)
            except ApiError:
                raise
            except Exception as e:
                if "context was destroyed" in str(e) or "navigat" in str(e).lower():
                    j.navigated = True
                    continue
                log.exception("result check failed")
                self.finish(j, "unconfirmed", detail=f"result unknown ({type(e).__name__})")

    def _tick_job(self, j: Job) -> None:
        page = j.page
        if j.navigated:
            try:
                page.wait_for_load_state("domcontentloaded", timeout=10_000)
            except Exception:
                pass
            if page.url != j.prev_url or not page.evaluate("() => !!(window.CFH && document.querySelector('form[data-cfh=\"1\"]'))"):
                self._inject(page)
                v = page.evaluate("u => CFH.afterNavigation(u)", j.prev_url)
                self.finish(j, v["verdict"], detail=v.get("detail", ""), proof_text=v.get("proof_text", ""),
                            level=v.get("level"))
                return
            j.navigated = False
        self._inject(page)
        v = page.evaluate("() => CFH.result()")
        if v.get("verdict"):
            self.finish(j, v["verdict"], detail=v.get("detail", ""), proof_text=v.get("proof_text", ""),
                        level=v.get("level"))
            return
        if page.evaluate("() => CFH.challengeVisible()"):
            if j.stage != "challenge":                 # an invisible CAPTCHA asked for a picture after the click
                j.stage = "challenge"
                j.deadline = self.clock() + CHALLENGE_WAIT_S
                self.send_frame(j, note="the site wants one more check - solve it and it sends by itself")
            return
        if self.clock() >= j.deadline:
            g = page.evaluate("() => CFH.greyZone()")
            self.finish(j, g["verdict"], detail=g.get("detail", ""))

    # ---------------------------------------------------------------- pictures
    def _shot(self, page, rect: dict, max_bytes: int = MAX_PNG) -> bytes:
        clip = {"x": rect["x"], "y": rect["y"], "width": rect["w"], "height": rect["h"]}
        png = page.screenshot(clip=clip, type="png", timeout=10_000)
        while len(png) > max_bytes and clip["width"] > 200:          # very rare: shrink around the middle
            clip = {"x": clip["x"] + clip["width"] * 0.15, "y": clip["y"] + clip["height"] * 0.15,
                    "width": clip["width"] * 0.7, "height": clip["height"] * 0.7}
            png = page.screenshot(clip=clip, type="png", timeout=10_000)
            rect.update(x=clip["x"], y=clip["y"], w=clip["width"], h=clip["height"])
        return png

    def send_frame(self, j: Job, note: str = "", keep_rect: bool = False) -> None:
        page = j.page
        self._inject(page)
        rect = dict(j.rect) if (keep_rect and j.rect) else page.evaluate("() => CFH.captchaRect(true)")
        if not rect:                                 # no visible puzzle: show the area around the send button
            rect = page.evaluate("""() => { const f = document.querySelector('form[data-cfh="1"]');
                if (!f) return null; const b = f.querySelector('button[type=submit], input[type=submit], button:not([type])') || f;
                b.scrollIntoView({block: 'center'}); const r = b.getBoundingClientRect();
                const vw = innerWidth, vh = innerHeight, w = Math.min(vw, 640), h = Math.min(vh, 360);
                const x = Math.max(0, Math.min(vw - w, r.left + r.width / 2 - w / 2)), y = Math.max(0, Math.min(vh - h, r.top + r.height / 2 - h / 2));
                return {x: Math.floor(x), y: Math.floor(y), w: Math.floor(w), h: Math.floor(h), sx: scrollX, sy: scrollY,
                        vw, vh, dpr: devicePixelRatio || 1}; }""")
        if not rect:
            return
        png = self._shot(page, rect)
        st = page.evaluate("() => CFH.state()")
        t = page.evaluate("() => CFH.textTarget()")
        r = self.api.frame({"job": j.id, "png": base64.b64encode(png).decode(), "ack": j.ack,
                            "text_field": bool(t["n"]), "note": note[:120],
                            "rect": rect, "state": {"kind": st["kind"], "solved": st["solved"], "challenge": st["challenge"],
                                                    "answer_boxes": t["n"], "stage": j.stage}})
        j.rect = rect
        j.frame_id = int(r.get("seq") or (j.frame_id + 1))

    def _report(self, payload: dict, fallback: str | None = None) -> None:
        try:
            self.api.result(payload)
            if payload.get("status") == "not_solved":
                self.accepts_not_solved = True
        except ApiError as e:
            if fallback and e.code in (400, 422):
                self.api.result({**payload, "status": fallback})
            elif e.code in (400, 404, 409, 422):       # e.g. the job was already closed on the server
                log.warning("server didn't take result %s (%s)", payload.get("status"), e.code)
            else:
                raise

    def finish(self, j: Job, status: str, detail: str = "", proof_text: str = "", level: str | None = None,
               report: bool = True) -> None:
        payload = {"job": j.id, "status": status, "detail": (detail or "")[:200], "proof_text": (proof_text or "")[:500],
                   "seconds": round(self.clock() - j.started, 1), "url": j.page.url[:300] if j.page else ""}
        if level:
            payload["level"] = level
        if status in ("sent", "unconfirmed", "failed") and j.id in self.ledger:
            try:
                self._inject(j.page)
                r = j.page.evaluate("() => CFH.proofRect()")
                payload["screenshot"] = base64.b64encode(self._shot(j.page, r)).decode()
            except Exception:
                pass
        j.stage = "done"
        self.jobs.pop(j.id, None)
        try:
            j.page.close()
        except Exception:
            pass
        print(f"  {j.name}: {status}" + (f" ({detail[:60]})" if detail else ""))
        if report:
            self._report(payload)


# ------------------------------------------------------------------ start-up
def device_key(home: Path) -> str:
    p = home / "device.key"
    if p.exists():
        k = p.read_text("utf-8").strip()
        if k:
            return k
    print("\nPaste the helper key from Telegram (CAPTCHA forms > My PC > new key), then press Enter.")
    print("(It won't show on screen. It is saved on this PC only.)")
    k = getpass.getpass("Key: ").strip()
    if not k:
        sys.exit("No key - nothing to do.")
    p.write_text(k, "utf-8")
    return k


def launch(pw, home: Path, headless: bool = False):
    profile = home / "profile"
    profile.mkdir(parents=True, exist_ok=True)
    errors = []
    for channel in ("msedge", None):
        try:
            kw = {"headless": headless, "viewport": VIEWPORT}
            if channel:
                kw["channel"] = channel
            ctx = pw.chromium.launch_persistent_context(str(profile), **kw)
            return ctx, channel or "chromium"
        except Exception as e:                       # Edge not installed -> Playwright's own Chromium
            errors.append(f"{channel or 'chromium'}: {type(e).__name__}")
    raise SystemExit("Couldn't start a browser (" + "; ".join(errors) + ").\n"
                     "Run:  .venv\\Scripts\\python -m playwright install chromium   and start again.")


def main() -> None:
    HOME.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=str(HOME / "worker.log"), level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    api = Api(SERVER, device_key(HOME))
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        ctx, which = launch(pw, HOME, headless=os.environ.get("CFW_HEADLESS") == "1")
        for p in ctx.pages[1:]:
            p.close()
        print(f"\nConstFix form helper {VERSION} is running ({which}). Leave this window open.")
        print("In Telegram open CAPTCHA forms and choose My PC. Close this window to stop.\n")
        log.info("started version=%s browser=%s", VERSION, which)
        Worker(api, ctx, HOME).run()


if __name__ == "__main__":
    main()
