"""DESIGNER 17 Dec (Ray 13:07: 'make it more organised ... very hard for things to get accessed to ... put our website
theme on it with our logo ... make it seem like an app'): the Mini App's new layout.

- a bottom tab bar of five (Home / Live / Leads / Calls / More); every page the app had is still there and still
  reachable by taps and by its old ?p=<key> link (the chat's Open buttons), with Telegram's own Back button;
- Home: today's accepted forms against the target, what's waiting for Ray, one-tap shortcuts;
- dark by default whatever Telegram's theme (Ray: 'the dark version is good'); Settings -> Look: Dark / Light / Auto,
  kept on the phone only;
- Decisions answerable in the app (recorded exactly like the chat's buttons: nothing else changes);
- the Calls tab's numbers never carry a phone number, a person's name or a transcript;
- ConstFix's logo served by the dashboard itself (no outside host).
"""
import json
import shutil
import subprocess
import tempfile
from datetime import timezone
from urllib.parse import urlsplit

import pytest

from leadbot import app_api, decisions
from leadbot.webapp import app_view
from leadbot.webapp.page import HTML, JS
from tests.test_webapp import OWNER, get, init_data, live  # noqa: F401  (fixture)

OLD_SCREENS = ["live", "forms", "inbox", "reports", "today", "quality", "leads", "find", "spam", "results", "pipeline",
               "rotation", "quotes", "kit", "costs", "settings", "changes"]          # the 17 pills the app had
TABS = ["Home", "Live", "Leads", "Calls", "More"]


# ------------------------------------------------------------------ the page itself
def test_every_old_page_is_still_a_screen_and_the_js_parses():
    for k in OLD_SCREENS + ["home", "calls", "decisions", "more"]:
        assert f'["{k}",' in JS, k                                  # in SCREENS: deep links ?p=<key> keep working
    views = JS[JS.index("const VIEWS = {"):JS.index("};", JS.index("const VIEWS = {"))]
    for k in OLD_SCREENS + ["home", "calls", "decisions", "more"]:
        assert f"{k}: v" in views, k                                # and a view of its own
    assert '["settings","Settings"]' in JS and '["inbox","Messages"]' in JS
    assert 'onclick="' not in JS and "onclick='" not in JS and 'onclick="' not in HTML   # the CSP blocks inline handlers
    assert "BackButton" in JS and "HapticFeedback" in JS and "disableVerticalSwipes" in JS and "themeChanged" in JS
    assert "/logo.png" in HTML and "https://fonts." not in HTML and "cdn" not in HTML.lower()   # nothing from outside
    assert "safe-area-inset-bottom" in HTML and "--tg-safe-area-inset-bottom" in HTML
    assert "localStorage.getItem(LOOK_KEY)" in JS and "localStorage.setItem(LOOK_KEY" in JS   # the Look, per phone
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
        fh.write(JS)
    r = subprocess.run([node, "--check", fh.name], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr


def test_logo_is_served_by_the_dashboard_and_is_a_png(live):
    base, _ = live
    code, h, _body = get(base + "/logo.png")
    assert code == 200 and h["Content-Type"] == "image/png" and "max-age" in h["Cache-Control"]
    code, _h, body = get(base + "/")
    assert code == 200 and 'src="/logo.png"' in body and 'id="tabs"' in body


# ------------------------------------------------------------------ decisions in the app
def test_decisions_listing_and_answer_are_recorded_like_the_chat(ctx):
    assert "decisions" in app_view.OPS_GET and "decisions/answer" in app_view.OPS_POST
    assert "decisions" in app_api.GET_OPS and "decisions/answer" in app_api.POST_OPS
    code, out = app_api.get(ctx, "decisions", "")
    ids = [d for d, _ in decisions.all_decisions()]
    assert code == 200 and [x["id"] for x in out["items"]] == ids and out["open"] == len(ids)
    first = ids[0]
    code, r = app_api.post(ctx, "decisions/answer", {"id": first, "answer": "yes"}, {"id": OWNER, "first_name": "Ray"})
    assert code == 200 and r["ok"] and decisions.NOTED in r["text"]
    assert json.loads(ctx.db.kv_get("decision:" + first))["answer"] == "yes"
    ev = ctx.db.one("SELECT source, data FROM events WHERE type='decision_answered' ORDER BY id DESC LIMIT 1")
    assert ev["source"] == "webapp" and json.loads(ev["data"])["id"] == first
    assert app_api.get(ctx, "decisions", "")[1]["open"] == len(ids) - 1
    # 'later' keeps it open; nonsense is refused and records nothing
    assert app_api.post(ctx, "decisions/answer", {"id": ids[1], "answer": "later"}, None)[0] == 200
    assert app_api.get(ctx, "decisions", "")[1]["open"] == len(ids) - 1
    n = ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='decision_answered'")
    assert app_api.post(ctx, "decisions/answer", {"id": first, "answer": "maybe"}, None)[0] == 400
    assert app_api.post(ctx, "decisions/answer", {"id": "no_such", "answer": "yes"}, None)[0] == 404
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='decision_answered'") == n
    # the chat's own path still records 'telegram'
    decisions.record(ctx, ids[2], "no")
    assert ctx.db.one("SELECT source FROM events WHERE type='decision_answered' ORDER BY id DESC LIMIT 1")[0] == "telegram"


# ------------------------------------------------------------------ the Calls tab's numbers
def test_calls_summary_has_no_numbers_names_or_transcripts(ctx):
    from leadbot.voice import calls, consent
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, who, consent_source, line, test, state, imported_at) "
                        "VALUES ('+442079460123', 'Acme Blocks Ltd', 'Jane Doe', 'ray_list', 'landline', 1, 'ok', "
                        "datetime('now'))")
    now = ctx.now().astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at, outcome, duration_s, "
                  "transcript) VALUES (?, 'tok1', 'sip', 1, 'done', ?, 'talked', 74, ?)",
                  (cid, now, json.dumps([{"who": "them", "text": "Jane here, call me on 07700 900123"}])))
    s = app_api.calls_summary(ctx)
    assert s["today"] == 1 and s["today_talked"] == 1
    r = s["recent"][0]
    assert set(r) == {"when", "test", "outcome", "words", "duration_s", "company",
                      "id", "tag", "tag_label", "auto_tag", "ray_tag",          # CALL-TAGS: + the outcome tag
                      "details"}                                                # FOLLOWUP: details email (no address)
    assert r["company"] == "Acme Blocks Ltd" and r["words"] == "Talked" and r["test"] is True and r["duration_s"] == 74
    blob = json.dumps(s)
    assert "7946" not in blob and "Jane" not in blob and "07700" not in blob
    assert app_api.voice_view(ctx)["calls"]["today"] == 1


# ------------------------------------------------------------------ the real page in a real browser
def _bot_api(ctx):
    """The bot's /app/* API answered in-process (the dashboard normally proxies it to the leadbot container)."""
    def handle(route):
        req = route.request
        u = urlsplit(req.url)
        op = u.path[len("/api/app/"):]
        if req.method == "POST":
            code, out = app_api.post(ctx, op, json.loads(req.post_data or "{}"), {"id": OWNER, "first_name": "Ray"})
        else:
            code, out = app_api.get(ctx, op, u.query)
        route.fulfill(status=code, content_type="application/json", body=json.dumps(out, default=str))
    return handle


STUB = ("window.__haptics=[];window.__bb={visible:false,f:null};window.Telegram={WebApp:{initData:%s,initDataUnsafe:{},"
        "version:'8.0',ready(){},expand(){},colorScheme:%s,themeParams:{},openLink(){},"
        "isVersionAtLeast(v){return true;},setHeaderColor(c){window.__header=c;},setBackgroundColor(){},"
        "setBottomBarColor(){},disableVerticalSwipes(){window.__noswipe=true;},onEvent(){},"
        "showAlert(m,cb){if(cb)cb();},showConfirm(m,cb){cb(true);},"
        "BackButton:{show(){window.__bb.visible=true;},hide(){window.__bb.visible=false;},onClick(f){window.__bb.f=f;}},"
        "HapticFeedback:{impactOccurred(s){window.__haptics.push(s);},selectionChanged(){window.__haptics.push('sel');},"
        "notificationOccurred(s){window.__haptics.push(s);}}}};")


def _open(pw, base, ctx, scheme="light", width=360):
    try:
        p = pw.sync_playwright().start()
        browser = p.chromium.launch()
    except Exception as e:                                       # no browser in this environment
        pytest.skip(f"no headless browser: {e}")
    page = browser.new_page(viewport={"width": width, "height": 760})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route("**/telegram-web-app.js", lambda r: r.fulfill(status=200, content_type="text/javascript",
                                                               body=STUB % (json.dumps(init_data()), json.dumps(scheme))))
    page.route("**/api/app/**", _bot_api(ctx))
    return p, browser, page, errors


def _screen(page):
    return page.evaluate("tab")


def test_tabs_and_every_old_page_reachable_by_taps_and_links(live, ctx):
    pw = pytest.importorskip("playwright.sync_api")
    base, _ = live
    ctx.db.queue_for_ray("portal", "Register: London Tenders Portal", "Free.", "https://www.londontenders.org/")
    p, browser, page, errors = _open(pw, base, ctx)
    try:
        page.goto(base + "/", wait_until="domcontentloaded")
        page.wait_for_selector(".hero .n b", timeout=15000)
        assert page.locator("#tabs button > span:not(.badge)").all_inner_texts() == TABS
        assert page.evaluate("window.__noswipe") is True
        assert page.locator("#logo").is_visible() and page.locator('[data-app="vtest"]').count() == 1
        reached = set()
        for tab_key in ("live", "leads", "calls", "more"):                    # the five tabs: one tap each
            page.click(f'#tabs button[data-go="{tab_key}"]')
            assert _screen(page) == tab_key and page.evaluate("window.__bb.visible") is False
            assert page.evaluate("document.documentElement.scrollWidth") <= 360, tab_key
            reached.add(tab_key)
        # everything else from More (one level down), with Telegram's Back button back to More
        for k in OLD_SCREENS:
            if k in reached:
                continue
            page.click('#tabs button[data-go="more"]')
            if page.locator(f'#main .li[data-go="{k}"]').count() == 0:
                continue
            page.click(f'#main .li[data-go="{k}"]')
            page.wait_for_timeout(150)
            assert _screen(page) == k and page.inner_text("#ttl") == page.evaluate(f"TITLE['{k}']"), k
            assert page.evaluate("window.__bb.visible") is True and not page.locator("#logo").is_visible(), k
            assert page.evaluate("document.documentElement.scrollWidth") <= 360, k
            page.evaluate("window.__bb.f()")                                  # Telegram's Back
            assert _screen(page) == "more" and page.evaluate("window.__bb.visible") is False
            reached.add(k)
        page.click('#tabs button[data-go="leads"]')                          # Find a firm: from Leads too
        page.click('#main [data-go="find"]')
        assert _screen(page) == "find" and page.locator("#fq").count() == 1
        assert set(OLD_SCREENS) <= reached | {"find"}, set(OLD_SCREENS) - reached       # every old pill, by taps
        assert "sel" in page.evaluate("window.__haptics")                    # a tick on every move
        # the gear: Settings from anywhere in one tap; AI calls moved to its own tab and Settings points there
        page.click('#tabs button[data-go="home"]')
        page.click("#gear")
        page.wait_for_selector("#in-forms_target", timeout=15000)
        assert _screen(page) == "settings"
        page.click('#main [data-go="calls"]')
        page.wait_for_selector('#main [data-app="vtest"]', timeout=15000)
        assert "AI calls: phone line and voice keys" in page.inner_text("#main")
        # every old ?p=<key> link (the chat's Open buttons) still lands on its page
        for k in OLD_SCREENS + ["decisions", "calls"]:
            page.goto(base + f"/?p={k}", wait_until="domcontentloaded")
            page.wait_for_timeout(100)
            assert _screen(page) == k, k
        page.goto(base + "/?p=reports&s=ai", wait_until="domcontentloaded")
        page.wait_for_timeout(100)
        assert _screen(page) == "reports" and page.evaluate("rsub") == "ai"
        assert not errors, errors
    finally:
        browser.close()
        p.stop()


def test_dark_by_default_and_the_look_switch_stays_on_this_phone(live, ctx):
    pw = pytest.importorskip("playwright.sync_api")
    base, _ = live
    p, browser, page, errors = _open(pw, base, ctx, scheme="light")       # Telegram itself in light mode
    try:
        page.goto(base + "/", wait_until="domcontentloaded")
        page.wait_for_selector(".hero", timeout=15000)
        assert page.get_attribute("html", "data-theme") == "dark" and page.evaluate("window.__header") == "#17181A"
        page.click("#gear")
        page.wait_for_selector('[data-look="light"]', timeout=15000)
        assert page.get_attribute('[data-look="dark"]', "aria-checked") == "true"
        page.click('[data-look="light"]')
        assert page.get_attribute("html", "data-theme") == "light" and page.evaluate("window.__header") == "#232427"
        page.reload(wait_until="domcontentloaded")
        page.wait_for_timeout(200)
        assert page.get_attribute("html", "data-theme") == "light"             # remembered on this phone
        page.goto(base + "/?p=settings", wait_until="domcontentloaded")
        page.wait_for_selector('[data-look="auto"]', timeout=15000)
        page.click('[data-look="auto"]')                                      # Auto follows Telegram (light here)
        assert page.get_attribute("html", "data-theme") == "light" and page.evaluate("localStorage.getItem('cf_look')") == "auto"
        page.click('[data-look="dark"]')
        assert page.get_attribute("html", "data-theme") == "dark"
        # storage refused (private mode / old webview): still dark, no error
        page.add_init_script("Object.defineProperty(window,'localStorage',{get(){throw new Error('no storage')}})")
        page.goto(base + "/", wait_until="domcontentloaded")
        page.wait_for_selector(".hero", timeout=15000)
        assert page.get_attribute("html", "data-theme") == "dark"
        assert not errors, errors
    finally:
        browser.close()
        p.stop()


def test_home_answers_a_decision_in_two_taps(live, ctx):
    pw = pytest.importorskip("playwright.sync_api")
    base, _ = live
    p, browser, page, errors = _open(pw, base, ctx, scheme="dark", width=390)
    try:
        page.goto(base + "/", wait_until="domcontentloaded")
        page.wait_for_selector('#main .li[data-go="decisions"]', timeout=15000)
        assert page.locator("#tabs .badge").inner_text() == str(len(decisions.all_decisions()))
        page.click('#main .li[data-go="decisions"]')
        first = decisions.all_decisions()[0][0]
        page.wait_for_selector(f'#dec-{first} [data-a="yes"]', timeout=15000)
        page.click(f'#dec-{first} [data-a="yes"]')
        page.wait_for_selector(f"#dec-{first}", state="detached", timeout=15000)   # (the page's CSP forbids eval)
        assert json.loads(ctx.db.kv_get("decision:" + first))["answer"] == "yes"
        assert ctx.db.one("SELECT source FROM events WHERE type='decision_answered'")[0] == "webapp"
        assert "light" in page.evaluate("window.__haptics") and "success" in page.evaluate("window.__haptics")
        assert page.evaluate("document.documentElement.scrollWidth") <= 390
        assert not errors, errors
    finally:
        browser.close()
        p.stop()


# ------------------------------------------------------------------ FULLSCREEN 17 Dec (Ray on iOS: "looks half opened")
FS_STUB = ("window.__fs={req:0,exit:0,expand:0,failed:0};window.__bb={visible:false,f:null};(function(){const h={};"
           "const W={initData:%s,initDataUnsafe:{},version:'8.0',platform:%s,colorScheme:'dark',themeParams:{},"
           "ready(){},expand(){window.__fs.expand++;},openLink(){},isVersionAtLeast(v){return parseFloat(v)<=8.0;},"
           "setHeaderColor(){},setBackgroundColor(){},setBottomBarColor(){},disableVerticalSwipes(){window.__noswipe=true;},"
           "showAlert(m,cb){if(cb)cb();},showConfirm(m,cb){cb(true);},isFullscreen:false,"
           "safeAreaInset:{top:0,bottom:0,left:0,right:0},contentSafeAreaInset:{top:0,bottom:0,left:0,right:0},"
           "onEvent(n,f){(h[n]=h[n]||[]).push(f);},"
           "BackButton:{show(){window.__bb.visible=true;},hide(){window.__bb.visible=false;},onClick(f){window.__bb.f=f;}},"
           "HapticFeedback:{impactOccurred(){},selectionChanged(){},notificationOccurred(){}}};"
           "const fire=(n,a)=>(h[n]||[]).forEach(f=>f.call(W,a));"
           "W.requestFullscreen=()=>{window.__fs.req++;if(%s){window.__fs.failed++;return fire('fullscreenFailed',{error:'UNSUPPORTED'});}"
           "W.isFullscreen=true;W.safeAreaInset={top:59,bottom:34,left:0,right:0};"
           "W.contentSafeAreaInset={top:46,bottom:0,left:0,right:0};fire('fullscreenChanged');fire('safeAreaChanged');"
           "fire('contentSafeAreaChanged');};"
           "W.exitFullscreen=()=>{window.__fs.exit++;W.isFullscreen=false;W.safeAreaInset={top:0,bottom:34,left:0,right:0};"
           "W.contentSafeAreaInset={top:0,bottom:0,left:0,right:0};fire('fullscreenChanged');};"
           "window.Telegram={WebApp:W};})();")


def _open_fs(pw, base, ctx, platform="ios", fail=False):
    try:
        p = pw.sync_playwright().start()
        browser = p.chromium.launch()
    except Exception as e:                                       # no browser in this environment
        pytest.skip(f"no headless browser: {e}")
    page = browser.new_page(viewport={"width": 390, "height": 844})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    body = FS_STUB % (json.dumps(init_data()), json.dumps(platform), "true" if fail else "false")
    page.route("**/telegram-web-app.js", lambda r: r.fulfill(status=200, content_type="text/javascript", body=body))
    page.route("**/api/app/**", _bot_api(ctx))
    return p, browser, page, errors


def _px(page, sel, prop):
    return float(page.evaluate(f"getComputedStyle(document.querySelector('{sel}')).{prop}").replace("px", ""))


def test_full_screen_on_phones_with_the_header_below_telegrams_buttons(live, ctx):
    pw = pytest.importorskip("playwright.sync_api")
    base, _ = live
    p, browser, page, errors = _open_fs(pw, base, ctx)
    try:
        page.goto(base + "/", wait_until="domcontentloaded")
        page.wait_for_selector(".hero", timeout=15000)
        assert page.evaluate("window.__fs.req") == 1 and page.evaluate("Telegram.WebApp.isFullscreen") is True
        assert "is-fs" in page.get_attribute("html", "class") and page.evaluate("window.__noswipe") is True
        # status bar 59 + Telegram's Close / menu buttons 46: the header starts below both (from the JS insets)
        assert _px(page, "#top", "paddingTop") == 6 + 59 + 46
        assert page.evaluate("document.querySelector('#logo').getBoundingClientRect().top") >= 105
        assert _px(page, "#tabs", "paddingBottom") >= 34                # the home indicator
        page.click('#tabs button[data-go="more"]')
        page.click('#main .li[data-go="quotes"]')
        assert page.evaluate("window.__bb.visible") is True             # Back still on sub-screens
        # Settings -> Look -> Open full screen: Off leaves full screen, and stays off on this phone
        page.click("#gear")
        page.wait_for_selector('[data-fs="off"]', timeout=15000)
        assert page.get_attribute('[data-fs="on"]', "aria-checked") == "true"
        page.click('[data-fs="off"]')
        assert page.evaluate("window.__fs.exit") == 1 and "is-fs" not in (page.get_attribute("html", "class") or "")
        assert _px(page, "#top", "paddingTop") == 6
        page.goto(base + "/", wait_until="domcontentloaded")
        page.wait_for_selector(".hero", timeout=15000)
        assert page.evaluate("window.__fs.req") == 0                    # Off: opens as Telegram's sheet
        page.goto(base + "/?p=settings", wait_until="domcontentloaded")
        page.wait_for_selector('[data-fs="on"]', timeout=15000)
        page.click('[data-fs="on"]')
        assert page.evaluate("window.__fs.req") == 1 and page.evaluate("Telegram.WebApp.isFullscreen") is True
        assert not errors, errors
    finally:
        browser.close()
        p.stop()


def test_full_screen_refused_stays_expanded_and_desktop_is_left_alone(live, ctx):
    pw = pytest.importorskip("playwright.sync_api")
    base, _ = live
    p, browser, page, errors = _open_fs(pw, base, ctx, fail=True)
    try:
        page.goto(base + "/", wait_until="domcontentloaded")
        page.wait_for_selector(".hero", timeout=15000)
        assert page.evaluate("window.__fs.failed") == 1 and page.evaluate("window.__fs.expand") >= 2   # expanded again
        assert _px(page, "#top", "paddingTop") == 6 and not errors, errors
    finally:
        browser.close()
        p.stop()
    p, browser, page, errors = _open_fs(pw, base, ctx, platform="tdesktop")
    try:
        page.goto(base + "/", wait_until="domcontentloaded")
        page.wait_for_selector(".hero", timeout=15000)
        assert page.evaluate("window.__fs.req") == 0 and not errors, errors   # a desktop window isn't made full screen
    finally:
        browser.close()
        p.stop()
