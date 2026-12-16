"""APP1 (Ray 16 Dec 05:18: "settings in web3bot dont work ... i changed from 500 to 1000 and on the acceptance page where
it meant to change to 1000 still says 500").

Live diag 20261216-settings-a / -app1-b: app_settings_log has no forms_target row and the dashboard logged NO save for
it - Ray's 1000 never reached the bot. The page dropped a typed-but-unsaved box when another row was saved (he saved
the attempts ceiling, 900 -> 2000, at 01:16), the keyboard's Done did nothing, and with the ceiling at 900 a 1000
target would have been refused by a popup that didn't say what to change. A saved target also took up to ~40 s to
reach the Forms page. These tests pin each fix."""
import json
import shutil
import subprocess
import tempfile
from datetime import date, datetime
from pathlib import Path

import pytest

from leadbot import appsettings as AS
from leadbot.context import UK
from leadbot.webapp import data, live
from leadbot.webapp.page import JS

from test_imp5_app import api, call, good, init_data, web  # noqa: F401  (api, web: fixtures)

NOW = datetime(2026, 12, 15, 15, 0, tzinfo=UK)          # Tuesday


# ------------------------------------------------------------------ the refusal says what to change + one tap
def test_target_above_ceiling_is_refused_with_the_ceiling_named_and_a_fix_offered(api, ctx):
    code, out = call(api + "/app/settings/set", good(), {"id": "forms_target", "value": 1000})
    assert code == 400
    assert "attempts ceiling" in out["error"] and "900" in out["error"] and "1500" in out["error"]
    assert out["fix"] == {"id": "forms_attempts", "value": 1500, "label": "Attempts ceiling", "text": "1500",
                          "from_text": "900"}                       # 1.5 x the target: room for failed tries
    assert ctx.db.scalar("SELECT COUNT(*) FROM app_settings_log") == 0
    # the one tap: raise the ceiling and set the target in one request, both logged, both undoable
    code, out = call(api + "/app/settings/set", good(), {"id": "forms_target", "value": 1000,
                                                         "fix": {"id": "forms_attempts", "value": 1500}})
    assert code == 200 and out["value"] == 1000 and out["also"]["value"] == 1500 and out["also"]["changed"]
    assert "Forms, Live and Today" in out["where"]
    assert ctx.limits.get("forms", "start_per_day") == 1000 and ctx.limits.get("forms", "max_attempts_per_day") == 1500
    from leadbot.forms.caps import forms_cap_today
    assert forms_cap_today(ctx) == 1000
    keys = [r["key"] for r in ctx.db.all("SELECT key FROM app_settings_log ORDER BY id")]
    assert keys == ["forms_attempts", "forms_target"]


def test_the_fix_is_only_the_pair_partner_and_never_below_what_the_rule_needs(api, ctx):
    for fix in ({"id": "ai_cap", "value": 300}, {"id": "forms_attempts", "value": 950}, {"id": "nope", "value": 1},
                "x", {"id": "forms_attempts", "value": 5000}):
        code, out = call(api + "/app/settings/set", good(), {"id": "forms_target", "value": 1000, "fix": fix})
        assert code == 400 and out["error"], fix
    assert ctx.db.scalar("SELECT COUNT(*) FROM app_settings_log") == 0
    assert ctx.limits.get("forms", "max_attempts_per_day") == ctx.limits.base("forms", "max_attempts_per_day")
    # lowering the ceiling under the target: offer to lower the target with it
    code, out = call(api + "/app/settings/set", good(), {"id": "forms_attempts", "value": 300})
    assert code == 400 and "daily target" in out["error"] and out["fix"]["id"] == "forms_target" and \
        out["fix"]["value"] == 300
    # emails: start above 'most a day'
    code, out = call(api + "/app/settings/set", good(), {"id": "email_start", "value": 240})
    assert code == 400 and out["fix"]["id"] == "email_max" and out["fix"]["value"] == 240
    # the window has no one-tap: just what to change
    code, out = call(api + "/app/settings/set", good(), {"id": "email_window_start", "value": "13:00"})
    assert code == 400 and "start before it ends" in out["error"] and "fix" not in out


def test_undo_and_reset_keep_the_target_under_the_ceiling(api, ctx):
    lid = call(api + "/app/settings/set", good(), {"id": "forms_attempts", "value": 2000})[1]["log_id"]
    assert call(api + "/app/settings/set", good(), {"id": "forms_target", "value": 1000})[0] == 200
    code, out = call(api + "/app/settings/undo", good(), {"log_id": lid})
    assert code == 400 and "daily target" in out["error"] and "first" in out["error"]
    code, out = call(api + "/app/settings/reset", good(), {"id": "forms_attempts"})
    assert code == 400 and "daily target" in out["error"]
    assert ctx.limits.get("forms", "max_attempts_per_day") == 2000          # nothing changed
    # in the right order it works
    assert call(api + "/app/settings/reset", good(), {"id": "forms_target"})[0] == 200
    assert call(api + "/app/settings/undo", good(), {"log_id": lid})[0] == 200
    assert ctx.limits.get("forms", "max_attempts_per_day") == ctx.limits.base("forms", "max_attempts_per_day")


def test_the_page_gets_the_other_limit_next_to_the_box(ctx):
    snap = AS.snapshot(ctx)
    items = {it["id"]: it for g in snap["groups"] for it in g["items"]}
    assert items["forms_target"]["pair"] == "Up to 'Attempts ceiling': 900"
    assert items["forms_attempts"]["pair"] == "At least 'Daily form target': 500"
    assert items["email_window_end"]["pair"].startswith("Must be after the start")
    assert items["forms_target"]["where"] and items["pause_forms"]["where"] == "Applies now."


# ------------------------------------------------------------------ the read path: at once, everywhere
def test_a_saved_target_shows_on_forms_today_and_live_at_once(api, web, ctx):
    _, cfg = web
    lim0 = cfg.limits                                                      # the dashboard has read the overlay
    assert lim0["forms"]["start_per_day"] == 500
    assert call(api + "/app/settings/set", good(), {"id": "forms_target", "value": 420})[0] == 200
    lim = cfg.limits                                                       # no 10 s wait any more
    assert lim["forms"]["start_per_day"] == 420
    conn = data.connect_ro(ctx.settings.db_path)
    d = data.dashboard(conn, lim, NOW, False, ctx.settings.data_dir)
    assert d["forms"]["target"] == 420 and d["today"]["forms"]["target"] == 420 and d["timeline"]["target"] == 420
    assert live.counters(conn, lim, NOW, False)["forms_target"] == 420
    assert ctx.limits.get("forms", "hard_cap_per_day") == 420                      # the bot's own cap


def test_today_counts_accepted_forms_against_the_target(ctx):
    db = ctx.db
    fid = db.insert("INSERT INTO firms(name, domain, status, source) VALUES ('Acme Ltd','acme.co.uk','contacted','t')")
    for level, reason in (("server", None), ("page", None), ("unconfirmed", None), (None, "sent_unconfirmed: no thank-you")):
        db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, blocked_reason, sent_at, created_at, "
                  "proof_level) VALUES (?, 'form', 'first', 'x', 'sent', ?, '2026-12-15 10:00:00', "
                  "'2026-12-15 10:00:00', ?)", (fid, reason, level))
    conn = data.connect_ro(ctx.settings.db_path)
    lim = {"forms": {"start_per_day": 500, "window": {"days": list(range(7)), "start": "00:00", "end": "24:00"}}}
    t = data.today(conn, lim, NOW, False)["forms"]
    assert (t["total"], t["accepted"]) == (4, 2)
    tl = data.timeline(conn, lim, NOW, False)
    assert (tl["done"], tl["sent"]) == (2, 4)
    assert data.forms_tab(conn, lim, NOW, False)["done"] == 2                     # the same number as the Forms tab
    assert "f.accepted ?? f.total" in JS and "accepted${L.sent" in JS


# ------------------------------------------------------------------ email days
@pytest.mark.email_live          # the 16 Dec email settings (conftest keeps older tests on the 15 Dec ones)
def test_a_day_added_to_email_days_gets_the_daily_quota(api, ctx):
    from leadbot.outreach_mail import caps as C
    sat = date(2026, 12, 19)
    row = {"address": "sales@constfix.co.uk", "kind": "sales", "state": "active", "daily_cap": 0}
    assert call(api + "/app/settings/set", good(), {"id": "email_days", "value": [0, 1, 2, 3, 4, 5]})[0] == 200
    pw = ctx.limits.get("email", "sales_mailbox", "per_weekday")
    assert pw[5] == pw[0] > 0 and pw[6] == 0                       # Saturday on: the same quota as a weekday
    assert C.cap_for(ctx, row, sat, False) == pw[0]                # before: 0, so Saturday never sent anything
    assert call(api + "/app/settings/set", good(), {"id": "email_start", "value": 60})[0] == 200
    pw = ctx.limits.get("email", "sales_mailbox", "per_weekday")
    assert [pw[d] for d in range(7)] == [60, 60, 60, 60, 60, 60, 0]
    raw = {"email": {"sales_mailbox": {"per_weekday": {0: 80, 5: 0}}, "cold_window": {"days": [0]}}}
    AS.apply(raw, [])                                              # no overrides: the file is left as it is
    assert raw["email"]["sales_mailbox"]["per_weekday"][5] == 0


def test_live_says_the_real_email_days_and_the_forms_hours(ctx):
    conn = data.connect_ro(ctx.settings.db_path)
    lim = {"send_window": {"days": [0, 1, 2, 3, 4], "start": "08:00", "end": "17:30"},
           "forms": {"start_per_day": 500, "window": {"days": list(range(7)), "start": "00:00", "end": "24:00"}},
           "email": {"cold_window": {"days": [0, 1, 2, 3, 4, 5], "start": "08:00", "end": "12:00"}}}
    c = live.counters(conn, lim, datetime(2026, 12, 15, 20, 0, tzinfo=UK), False)
    assert c["forms_open"] is True and c["forms_window"] == "round the clock"    # 20:00: forms still going out
    assert c["window_open"] is False                                            # office hours unchanged
    assert c["email_days"] == "on Mon, Tue, Wed, Thu, Fri, Sat"
    lim["email"]["cold_window"]["days"] = [0, 1, 2, 3, 4]
    assert live.counters(conn, lim, NOW, False)["email_days"] == "on weekdays"
    assert "Forms sending now" in JS and 'c.email_days || "on weekdays"' in JS


# ------------------------------------------------------------------ the page itself
def test_page_js_keeps_unsaved_boxes_saves_on_enter_and_never_sends_an_empty_box_as_zero():
    for needle in ("DRAFT", "unsaved(", "saveall", 'e.key === "Enter"', 'data-app="fix"', "Not saved yet",
                   "You also changed", "Not saved.", 'role="alert"', "askYes("):
        assert needle in JS, needle
    assert "Number(inp.value)" not in JS                              # Number("") === 0 saved an empty box as 0
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
        fh.write(JS)
    r = subprocess.run([node, "--check", fh.name], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr


def _browser(pw):
    for kw in ({}, {"executable_path": "/usr/bin/google-chrome", "args": ["--no-sandbox"]}):
        if kw and not Path(kw["executable_path"]).exists():
            continue
        try:
            return pw.chromium.launch(**kw)
        except Exception:
            continue
    return None


def test_rays_case_in_a_real_browser(api, web, ctx):
    """Typed 1000 in the target and 2000 in the ceiling, tapped only the ceiling's Save (what the live logs show):
    the page asks to save the target too. Then a refused target shows red next to its box, keeps the typed value,
    and offers the one-tap fix."""
    sp = pytest.importorskip("playwright.sync_api")
    base, _ = web
    stub = ("window.__alerts=[];window.__confirms=[];window.__yes=true;window.Telegram={WebApp:{initData:%s,"
            "initDataUnsafe:{},ready(){},expand(){},colorScheme:'light',openLink(){},"
            "showAlert(m,cb){window.__alerts.push(m);if(cb)cb();},"
            "showConfirm(m,cb){window.__confirms.push(m);cb(window.__yes);}}};" % json.dumps(init_data()))
    p = sp.sync_playwright().start()
    b = _browser(p)
    if b is None:
        p.stop()
        pytest.skip("no headless browser")
    errors = []
    try:
        page = b.new_page(viewport={"width": 380, "height": 800})
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/telegram-web-app.js", lambda r: r.fulfill(status=200, content_type="text/javascript", body=stub))
        page.goto(base + "/?p=settings", wait_until="domcontentloaded")
        page.wait_for_selector("#in-forms_target", timeout=15000)
        page.fill("#in-forms_target", "1000")
        page.fill("#in-forms_attempts", "2000")
        page.click('button[data-app="save"][data-id="forms_attempts"]')
        page.wait_for_selector("#set-forms_target .ok", timeout=15000)
        assert "Save that too?" in page.evaluate("window.__confirms[0]")
        assert ctx.limits.get("forms", "start_per_day") == 1000 and ctx.limits.get("forms", "max_attempts_per_day") == 2000
        assert "Saved: 1000" in page.inner_text("#set-forms_target")
        # a refused value: red next to the box, value kept, one-tap fix (Ray says No to the popup first)
        page.evaluate("window.__yes=false")
        page.fill("#in-forms_target", "1000")
        page.fill("#in-forms_attempts", "1200")
        page.press("#in-forms_attempts", "Enter")                     # the keyboard's Done saves the box
        page.wait_for_timeout(1500)
        assert ctx.limits.get("forms", "max_attempts_per_day") == 1200
        page.evaluate("window.__yes=false")
        page.fill("#in-forms_target", "1")
        page.fill("#in-forms_attempts", "50")
        page.click('button[data-app="save"][data-id="forms_attempts"]')
        page.wait_for_selector("#set-forms_attempts .bad", timeout=15000)
        row = page.inner_text("#set-forms_attempts")
        assert "Not saved" in row and "daily target" in row and page.input_value("#in-forms_attempts") == "50"
        assert page.query_selector('#set-forms_attempts [data-app="fix"]') is not None
        assert "Not saved yet" in page.inner_text("#main")             # the target box typed but not saved
        page.click('#set-forms_attempts [data-app="fix"]')
        page.wait_for_selector("#set-forms_attempts .ok", timeout=15000)
        assert ctx.limits.get("forms", "max_attempts_per_day") == 50 and ctx.limits.get("forms", "start_per_day") == 50
        # an empty box is refused on the page, nothing is sent
        page.fill("#in-ai_cap", "")
        page.click('button[data-app="save"][data-id="ai_cap"]')
        page.wait_for_selector("#set-ai_cap .bad", timeout=15000)
        assert ctx.limits.get("llm", "monthly_cap_usd") == ctx.limits.base("llm", "monthly_cap_usd")
        assert page.evaluate("document.documentElement.scrollWidth") <= 380
        assert not errors, errors
    finally:
        b.close()
        p.stop()
