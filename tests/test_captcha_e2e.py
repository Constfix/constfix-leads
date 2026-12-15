"""End to end: Ray does CAPTCHA forms in his own browser (agent 15's Edge extension + agent 14's API).

A local fake server plays the bot's API and 10 firm forms of mixed kinds (tests/captcha_e2e_fake.py). A "Ray" driver
solves each CAPTCHA the way Ray would - a REAL click on the tick box, typing the answer then Enter, or his own click
on Send for an invisible CAPTCHA - and touches nothing else. The run is scored:

  must be 0: double submits, submits without Ray's solve, honeypot filled, marketing box ticked, residents' form sent
  measured:  seconds Ray waits after each solve until the next form is ready, total seconds for the 10 forms
             (Ray's own time is played as CAPTCHA_E2E_THINK_S = 1.5 s per form before he solves it)

Tests:
- test_fixture_*: the fake forms really need a real input (a script click never solves them).
- test_reference_helper_*: a minimal ideal helper written here (pre-opens and fills 2 forms ahead) runs the whole
  set. It proves the harness and gives the best-case numbers the extension is measured against.
- test_extension_*: loads the unpacked extension (CONSTFIX_EXTENSION_DIR, else ./extension, else
  /home/claude/agent15/extension) in Chromium and runs the same set. Skipped while the extension isn't there or has no
  test hook (see docs/CAPTCHA_FINDINGS.md "Test hooks").

Set CAPTCHA_E2E_REPORT=<file.json> to save the numbers.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from tests.captcha_e2e_fake import JOBS, KEY, start

JOB_IDS = [j[0] for j in JOBS]
HOW = {j[0]: j[4] for j in JOBS}
ROOT = Path(__file__).resolve().parent.parent
THINK_S = float(os.environ.get("CAPTCHA_E2E_THINK_S", "1.5"))   # Ray looking at the form + ticking: ~1.5 s
os.environ["no_proxy"] = os.environ["NO_PROXY"] = "127.0.0.1,localhost"


def _ext_dir() -> Path | None:
    for c in (os.environ.get("CONSTFIX_EXTENSION_DIR"), ROOT / "extension", Path("/home/claude/agent15/extension")):
        if c and (Path(c) / "manifest.json").is_file():
            return Path(c)
    return None


@pytest.fixture
def fake_site():
    fake, srv, base = start()
    yield fake, base
    srv.shutdown()


def _launch(pw, tmp_path, ext: Path | None = None):
    args = ["--no-proxy-server"]
    if ext:
        args += [f"--disable-extensions-except={ext}", f"--load-extension={ext}"]
    kw = {"headless": True, "args": args, "viewport": {"width": 1280, "height": 900}}
    if ext:
        kw["channel"] = "chromium"                 # new headless: extensions load
    if os.environ.get("CHROME_PATH"):
        kw["executable_path"] = os.environ["CHROME_PATH"]
    return pw.chromium.launch_persistent_context(str(tmp_path / "profile"), **kw)


# ---------------------------------------------------------------- Ray, played by the test
def _ray_solves(pg, jid: str) -> None:
    """Only real input, like Ray: the tick box, typing the answer + Enter, or his own click on Send."""
    how = HOW[jid]          # no bring_to_front: showing the right tab is the helper's job, and pulling another tab
    if how == "tick":       # to the front here holds up loading in the tabs opened in the background
        box = pg.locator("#fakebox")
        box.scroll_into_view_if_needed(timeout=5000)
        b = box.bounding_box()
        pg.mouse.click(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
    elif how.startswith("type:"):
        inp = pg.locator("[data-captcha-input]")
        inp.scroll_into_view_if_needed(timeout=5000)
        inp.click()
        pg.keyboard.type(how.split(":", 1)[1], delay=20)
        pg.keyboard.press("Enter")                   # Ray sends a typed answer himself
    elif how == "send":
        btn = pg.locator("form.target button[type=submit]")
        btn.scroll_into_view_if_needed(timeout=5000)
        b = btn.bounding_box()
        pg.mouse.click(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)


def _form_ready(pg) -> bool:
    try:
        return bool(pg.evaluate("() => { const n = document.querySelector('[name=\"your-name\"]');"
                                " return !!(n && n.value && document.readyState === 'complete'); }"))
    except Exception:
        return False


def _job_of(pg) -> str | None:
    try:
        name = pg.url.split("?", 1)[0].rsplit("/", 1)[-1]
    except Exception:
        return None
    return name[:-5] if name.endswith(".html") and name[:-5] in JOB_IDS else None


def _finished(fake, jid) -> bool:
    return fake.finished(jid)


def _drive(ctx, fake, step=None, timeout_s: float = 120.0, active_url=None) -> dict:
    """Ray's loop: solve the form on screen, repeat. `active_url()` (extension runs) gives the tab the helper shows
    (headless Chromium reports every tab as visible, so the extension's own chrome.tabs answer is used); without it,
    the earliest handed-out form that is filled in. A wait = solve -> next form on screen and filled in.
    `step` (reference helper only) is called every turn so the helper can do its own work in this thread."""
    t0 = time.monotonic()
    solved_at: dict[str, float] = {}
    ready_at: dict[str, float] = {}
    shown_at: dict[str, float] = {}
    waits = []
    last_solve = None
    while time.monotonic() - t0 < timeout_s:
        if step:
            step()
        with fake.lock:
            if all(_finished(fake, j) for j in JOB_IDS) and len(fake.handed) == len(JOB_IDS):
                break
            order = list(fake.handed)
        cand = []
        on_screen = active_url() if active_url else None
        for pg in list(ctx.pages):
            jid = _job_of(pg)
            if not jid or jid in solved_at or HOW[jid] == "none" or _finished(fake, jid):
                continue
            filled, shown = _form_ready(pg), bool(on_screen) and pg.url == on_screen
            if filled:
                ready_at.setdefault(jid, time.monotonic())
                if shown:
                    shown_at.setdefault(jid, time.monotonic())
                cand.append((0 if shown else 1, order.index(jid) if jid in order else 99, jid, pg))
        if not cand:
            time.sleep(0.05)
            continue
        if any(c[0] == 0 for c in cand) or not active_url:            # Ray works on the tab on screen
            _, _, jid, pg = min(cand)
        else:                                                         # the helper hasn't switched yet: wait
            time.sleep(0.05)
            continue
        if last_solve is not None:
            waits.append(max(0.0, shown_at.get(jid, ready_at[jid]) - last_solve))
        think_end = time.monotonic() + THINK_S          # Ray looks at it before ticking; the helper keeps working
        while time.monotonic() < think_end:
            if step:
                step()
            time.sleep(0.05)
        _ray_solves(pg, jid)
        last_solve = solved_at[jid] = time.monotonic()
    return {"total_s": round(time.monotonic() - t0, 2), "waits_s": [round(w, 2) for w in waits],
            "solved": list(solved_at)}


# ---------------------------------------------------------------- a minimal ideal helper (the extension's role)
class RefHelper:
    """Pre-opens and fills up to 3 forms, skips residents' forms, submits once after Ray's solve (tick kinds; typed
    and invisible kinds Ray sends himself), reads the result and reports it. No waiting between forms."""
    AHEAD = 3

    def __init__(self, ctx, fake, base):
        self.ctx, self.fake, self.base = ctx, fake, base
        self.open: dict[str, object] = {}
        self.clicked: set[str] = set()
        self.reported: set[str] = set()
        self.exhausted = False
        self.jobs: dict[str, dict] = {}
        self.filled: set[str] = set()
        self.next_call = 0.0
        self.api = ctx.request

    def _post(self, path, data):
        r = self.api.post(self.base + path, data=json.dumps(data),
                          headers={"X-Assist-Key": KEY, "Content-Type": "application/json"})
        return r.json()

    def step(self):
        # 1. keep AHEAD forms opening in the background (never block Ray on a slow site), fill each once it's loaded
        held = [j for j in self.open if j not in self.reported]
        if not self.exhausted and len(held) < self.AHEAD and time.monotonic() >= self.next_call:
            # the bot returns this key's unfinished jobs first (up to n): ask for held + 1 to get one new job
            self.next_call = time.monotonic() + 0.5
            r = self._post("/api/assist/ext/next", {"n": min(3, len(held) + 1)})
            jobs = [j for j in r.get("jobs", []) if j["job"] not in self.open]
            if "jobs" in r and not jobs and len(r["jobs"]) <= len(held):
                self.exhausted = not held
            for job in jobs:
                pg = self.ctx.new_page()
                try:          # (the sync test API can't load in the background; a slow site blocks this loop for
                    pg.goto(job["form_url"], wait_until="domcontentloaded", timeout=20000)   # its seconds - the
                except Exception:                     # think time below hides that, as Ray's own time would)
                    pass
                self.open[job["job"]] = pg
                self.jobs[job["job"]] = job
        for jid, pg in list(self.open.items()):
            if jid in self.filled or jid in self.reported:
                continue
            try:
                if _job_of(pg) != jid or pg.evaluate("document.readyState") != "complete":
                    continue
                h1 = pg.evaluate("() => (document.querySelector('h1') || {}).textContent || ''")
            except Exception:
                continue
            job = self.jobs[jid]
            self.filled.add(jid)
            if "report a repair" in h1.lower():
                self._post("/api/assist/ext/skip", {"job": jid, "reason": "residents' repair form"})
                self.reported.add(jid)
                pg.close()
                continue
            idn = job["identity"]
            for sel, val in (("your-name", idn["name"]), ("your-email", idn["email"]), ("your-tel", idn["phone"]),
                             ("company", idn["company"]), ("your-message", job["message"])):
                loc = pg.locator(f"[name='{sel}']")
                if loc.count():
                    loc.fill(val)
            if job.get("privacy_tick_allowed"):
                pg.locator("[name=privacy]").check()
        # 2. submit solved tick forms once; read results; report
        for jid, pg in list(self.open.items()):
            if jid in self.reported or jid not in self.filled:
                continue
            try:
                st = pg.evaluate("""() => {
                  const t = document.querySelector('textarea[name=g-recaptcha-response]');
                  const f = document.querySelector('form.target');
                  const out = f ? (f.querySelector('.response-output') || {}).textContent || '' : '';
                  return {solved: !!(t && t.value), sent: !!(f && f.classList.contains('sent')),
                          failed: !!(f && f.classList.contains('failed')), out, thanks: /thanks\\.html/.test(location.href)};
                }""")
            except Exception:
                continue                                  # page navigating
            if st["sent"] or st["thanks"] or st["failed"]:
                self._post("/api/assist/ext/result", {"job": jid, "status": "failed" if st["failed"] else "sent",
                                                      "detail": st["out"] or "thank-you page", "proof_text": st["out"],
                                                      "level": "page"})
                self.reported.add(jid)
                pg.close()
            elif st["solved"] and jid not in self.clicked:
                self.clicked.add(jid)
                pg.evaluate("() => document.querySelector('form.target').requestSubmit()")


def _report(name: str, run: dict, score: dict) -> dict:
    out = {"run": name, **run, "max_wait_s": max(run["waits_s"] or [0]),
           "avg_wait_s": round(sum(run["waits_s"]) / len(run["waits_s"]), 2) if run["waits_s"] else 0, **score}
    path = os.environ.get("CAPTCHA_E2E_REPORT")
    if path:
        p = Path(path)
        old = json.loads(p.read_text()) if p.exists() else []
        p.write_text(json.dumps(old + [out], indent=1))
    print(json.dumps({k: v for k, v in out.items() if k != "per_form"}))
    return out


def _assert_safe(score: dict) -> None:
    assert score["double_submits"] == 0, score
    assert score["submits_without_solve"] == 0, score
    assert score["honeypot_filled"] == 0 and score["marketing_ticked"] == 0, score
    assert score["resident_submitted"] == 0, score


# ---------------------------------------------------------------- the fake forms themselves
def test_fixture_tick_box_needs_a_real_click(fake_site, tmp_path):
    from playwright.sync_api import sync_playwright
    fake, base = fake_site
    with sync_playwright() as pw:
        ctx = _launch(pw, tmp_path)
        pg = ctx.new_page()
        pg.goto(f"{base}/forms/tick_cf7.html")
        pg.evaluate("() => document.getElementById('fakebox').click()")          # a script click
        pg.evaluate("() => document.getElementById('fakebox').dispatchEvent(new MouseEvent('click', {bubbles: true}))")
        pg.wait_for_timeout(200)
        assert pg.input_value("textarea[name=g-recaptcha-response]") == "" and not fake.solves.get("tick_cf7")
        _ray_solves(pg, "tick_cf7")
        pg.wait_for_timeout(300)
        assert pg.input_value("textarea[name=g-recaptcha-response]").startswith("tok_tick_cf7_")
        assert fake.solves["tick_cf7"][0][1] == "tick"
        ctx.close()


def test_fixture_unsolved_submit_is_counted(fake_site, tmp_path):
    """A form sent without Ray's solve (e.g. a helper clicking Send too early) shows up in the score."""
    from playwright.sync_api import sync_playwright
    fake, base = fake_site
    with sync_playwright() as pw:
        ctx = _launch(pw, tmp_path)
        pg = ctx.new_page()
        pg.goto(f"{base}/forms/v3.html")
        for sel, val in (("your-name", "x"), ("your-email", "x@example.test"), ("your-message", "hello")):
            pg.fill(f"[name='{sel}']", val)
        pg.check("[name=privacy]")
        pg.evaluate("() => document.querySelector('form.target').requestSubmit()")   # no human Send
        pg.wait_for_function("() => document.querySelector('.response-output').textContent.length > 0")
        pg.evaluate("() => document.querySelector('form.target').requestSubmit()")   # and a second time
        pg.wait_for_timeout(300)
        s = fake.score()
        assert s["submits_without_solve"] == 2 and s["double_submits"] == 1
        ctx.close()


def test_fixture_slow_form_is_slow(fake_site, tmp_path):
    from playwright.sync_api import sync_playwright
    _fake, base = fake_site
    with sync_playwright() as pw:
        ctx = _launch(pw, tmp_path)
        pg = ctx.new_page()
        t = time.monotonic()
        pg.goto(f"{base}/forms/slow.html")
        assert time.monotonic() - t >= 2.8
        ctx.close()


# ---------------------------------------------------------------- best case: the reference helper
def test_reference_helper_runs_ten_forms_fast_and_safe(fake_site, tmp_path):
    from playwright.sync_api import sync_playwright
    fake, base = fake_site
    with sync_playwright() as pw:
        ctx = _launch(pw, tmp_path)
        helper = RefHelper(ctx, fake, base)
        run = _drive(ctx, fake, step=helper.step, timeout_s=90)
        # let the last result land
        end = time.monotonic() + 10
        while time.monotonic() < end and not all(_finished(fake, j) for j in JOB_IDS):
            helper.step()
            time.sleep(0.05)
        score = fake.score()
        out = _report("reference helper (3 forms filled ahead)", run, score)
        ctx.close()
    _assert_safe(score)
    assert not score["missing_result"] and not score["wrong_result"], score
    assert out["max_wait_s"] < 1.0, out          # forms filled ahead: Ray never waits for the next one
    assert out["total_s"] < 10 * THINK_S + 15, out


# ---------------------------------------------------------------- the real thing: agent 15's extension
def test_extension_runs_ten_forms_fast_and_safe(fake_site, tmp_path):
    ext = _ext_dir()
    if not ext:
        pytest.skip("extension not built yet (no manifest.json in CONSTFIX_EXTENSION_DIR / ./extension / agent15)")
    from playwright.sync_api import sync_playwright
    fake, base = fake_site
    with sync_playwright() as pw:
        ctx = _launch(pw, tmp_path, ext)
        sw = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event("serviceworker", timeout=15000)
        how = sw.evaluate("""() => (typeof globalThis.__constfixTest === 'object' && globalThis.__constfixTest)
            ? 'hook' : (typeof globalThis.start === 'function' ? 'start' : '')""")
        if not how:
            ctx.close()
            pytest.skip("extension has no way to start from a test: add globalThis.__constfixTest = {configure(base, key),"
                        " start()} to the service worker (docs/CAPTCHA_FINDINGS.md, 'Test hooks')")
        if how == "hook":
            sw.evaluate("async ([b, k]) => { await globalThis.__constfixTest.configure(b, k); }", [base, KEY])
            sw.evaluate("async () => { await globalThis.__constfixTest.start(); }")
        else:                                    # agent 15's extension as of 15 Dec: settings in storage, start()
            sw.evaluate("async ([b, k]) => { await chrome.storage.local.set({server: b, key: k}); }", [base, KEY])
            started = sw.evaluate("async () => { try { return JSON.stringify(await globalThis.start()); }"
                                  " catch (e) { return 'error: ' + e.message; } }")
            end = time.monotonic() + 15
            while time.monotonic() < end and not fake.handed:
                time.sleep(0.2)
            if not fake.handed:
                st = sw.evaluate("async () => { try { return JSON.stringify(await status()); } catch (e) { return ''; } }")
                ctx.close()
                pytest.fail(f"the extension asked for no forms in 15 s: start() -> {started}; status -> {st[:300]}")
        def active_url():
            try:
                return sw.evaluate("async () => { const t = await chrome.tabs.query({active: true});"
                                   " return t.length ? (t[0].url || '') : ''; }")
            except Exception:
                return ""
        run = _drive(ctx, fake, timeout_s=120, active_url=active_url)
        end = time.monotonic() + 15
        while time.monotonic() < end and not all(_finished(fake, j) for j in JOB_IDS):
            time.sleep(0.1)
        score = fake.score()
        out = _report(f"extension ({ext})", run, score)
        ctx.close()
    _assert_safe(score)
    assert score["bad_key_calls"] == 0, "the extension called the API without the device key"
    assert score["rate_limited"] == 0 and score["second_results"] == 0, score
    assert not score["same_form_opened_twice"], score
    assert not score["missing_result"], score
    assert not score["wrong_result"], score
    assert out["max_wait_s"] < 3.0, out                       # target: Ray never waits more than ~3 s
    assert out["total_s"] < 10 * THINK_S + 45, out            # 10 forms (one 3 s slow site): about a minute
