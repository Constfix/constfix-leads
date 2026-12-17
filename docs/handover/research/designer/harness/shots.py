"""Render the Mini App headlessly with sample data. Usage: shots.py <repo_root> <out_prefix> <scheme> <steps...>
A step is 'name=?p=screen' (load that deep link) or 'name=click:<css selector>' (tap then shoot)."""
import json, sys, importlib
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import sample as S
root, prefix, scheme, steps = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4:]
sys.path.insert(0, root)
page_mod = importlib.import_module("leadbot.webapp.page")
HTML, JS = page_mod.HTML, page_mod.JS
logo = Path(root, "leadbot/webapp/static/logo-white.png")
STUB = """window.__haptics=[];window.Telegram={WebApp:{initData:"x=1",initDataUnsafe:{},version:"8.0",platform:"ios",ready(){},expand(){},
colorScheme:%s,themeParams:{},openLink(){},setHeaderColor(){},setBackgroundColor(){},setBottomBarColor(){},onEvent(){},disableVerticalSwipes(){},
showAlert(m,cb){if(cb)cb();},showConfirm(m,cb){cb(true);},
BackButton:{isVisible:false,show(){this.isVisible=true;},hide(){this.isVisible=false;},onClick(f){this.f=f;},offClick(){}},
HapticFeedback:{impactOccurred(s){window.__haptics.push(s)},selectionChanged(){window.__haptics.push('sel')},notificationOccurred(s){window.__haptics.push(s)}}}};"""
API = {"/api/dashboard": S.D, "/api/live": S.LV, "/api/app/settings": S.SETTINGS, "/api/app/voice": S.VOICE, "/api/app/inbox": S.INBOX,
       "/api/app/decisions": S.DECISIONS, "/api/app/quotes": {"items": [], "summary": "No quotes yet."}, "/api/app/kit": {"docs": [], "answers": [], "recent": []},
       "/api/app/report/failures": {"text": "", "hours": 24, "tries": 0, "failed": 0, "sides": {}, "groups": []}}
from playwright.sync_api import sync_playwright
import os
FS = os.environ.get("FSFRAME") == "1"
FS_STUB = """window.__fs={req:0,exit:0};(function(){const W=window.Telegram.WebApp,h={};W.version='8.0';W.platform='ios';
W.isVersionAtLeast=v=>parseFloat(v)<=8.0;W.isFullscreen=%s;W.safeAreaInset={top:0,bottom:0,left:0,right:0};
W.contentSafeAreaInset={top:0,bottom:0,left:0,right:0};W.onEvent=(n,f)=>{(h[n]=h[n]||[]).push(f)};
const fire=n=>(h[n]||[]).forEach(f=>f.call(W));
function insets(){W.safeAreaInset={top:59,bottom:34,left:0,right:0};W.contentSafeAreaInset={top:46,bottom:0,left:0,right:0};
 const r=document.documentElement.style;r.setProperty('--tg-safe-area-inset-top','59px');r.setProperty('--tg-safe-area-inset-bottom','34px');
 r.setProperty('--tg-content-safe-area-inset-top','46px');}
if(W.isFullscreen)insets();
W.requestFullscreen=()=>{window.__fs.req++;W.isFullscreen=true;insets();fire('fullscreenChanged');fire('safeAreaChanged');fire('contentSafeAreaChanged')};
W.exitFullscreen=()=>{window.__fs.exit++;W.isFullscreen=false;fire('fullscreenChanged')};})();"""
FRAME_JS = """addEventListener('DOMContentLoaded',()=>{const d=document.createElement('div');d.innerHTML='<div style="position:fixed;top:0;left:0;right:0;height:59px;z-index:99;color:#fff;font:600 17px -apple-system,sans-serif;display:flex;justify-content:space-between;align-items:center;padding:14px 32px 0;pointer-events:none"><span>9:41</span><span>&#9679;&#9679;&#9679; &#9646;</span></div><div style="position:fixed;top:63px;left:12px;height:34px;padding:0 14px;border-radius:17px;background:rgba(60,60,64,.82);color:#fff;font:600 15px -apple-system,sans-serif;display:flex;align-items:center;z-index:99;pointer-events:none">&#10005; Close</div><div style="position:fixed;top:63px;right:12px;height:34px;width:52px;border-radius:17px;background:rgba(60,60,64,.82);color:#fff;font:700 18px -apple-system,sans-serif;display:flex;align-items:center;justify-content:center;z-index:99;pointer-events:none">&#8943;</div>';document.body.appendChild(d)});"""
def route(r):
    u = r.request.url.split("://", 1)[1].split("/", 1)[1]
    path = "/" + u.split("?")[0]
    if path.endswith("telegram-web-app.js"):
        return r.fulfill(status=200, content_type="text/javascript", body=STUB % json.dumps(scheme) + (FS_STUB % os.environ.get("FS_START", "false") if FS else ""))
    if path in ("/", "/index.html"):
        return r.fulfill(status=200, content_type="text/html", body=HTML)
    if path == "/app.js":
        return r.fulfill(status=200, content_type="application/javascript", body=JS)
    if path == "/logo.png" and logo.exists():
        return r.fulfill(status=200, content_type="image/png", body=logo.read_bytes())
    if path in API:
        return r.fulfill(status=200, content_type="application/json", body=json.dumps(API[path]))
    return r.fulfill(status=404, body="nf")
with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, color_scheme=scheme)
    pg = ctx.new_page()
    import os
    if FS:
        pg.add_init_script(FRAME_JS)
    if os.environ.get("LOOK"):
        pg.add_init_script("try{localStorage.setItem('cf_look', %s)}catch(e){}" % json.dumps(os.environ["LOOK"]))
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.route("http://app.test/**", route)
    pg.route("https://telegram.org/**", route)
    for st in steps:
        name, how = st.split("=", 1)
        if how.startswith("click:"):
            pg.click(how[6:]); pg.wait_for_timeout(500)
        elif how.startswith("scroll:"):
            pg.evaluate("s => { const e = document.querySelector(s); const y = e.getBoundingClientRect().top + scrollY - 70; scrollTo(0, y); }", how[7:]); pg.wait_for_timeout(300)
        else:
            pg.goto("http://app.test/" + how, wait_until="networkidle"); pg.wait_for_timeout(700)
        out = f"{prefix}-{name}.png"
        pg.screenshot(path=out, full_page=False)
        sw = pg.evaluate("document.documentElement.scrollWidth")
        print(out, "scrollWidth", sw)
    print("page errors:", errs)
    b.close()
