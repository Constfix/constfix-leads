"""🧩 CAPTCHA assist page in the Telegram Mini App (agent 14).

The page holds no data. Its API calls (/api/assist/*) are checked here first (Telegram initData from the bot's owner,
the dashboard's rate limit on failures) and then passed to the assist API inside the leadbot container, which checks
initData again plus an internal token derived from the bot token. Ray only ever sees a picture of the CAPTCHA area;
his taps go back as fractions of that picture (the bot maps them inside it, and refuses anything outside).

Hook (leadbot/webapp/server.py, first lines of do_GET and of do_POST):
    if assist_view.handle(self, cfg):
        return None
"""
from __future__ import annotations

import http.client
import os
import re
from urllib.parse import urlsplit

MAX_BODY = 2048
MAX_BIG_BODY = 2_200_000                      # a home-worker frame / result: PNG <= 1.5 MB as base64
OPS_GET = {"list", "state", "shot", "byhand"}
OPS_POST = {"open", "tap", "type", "key", "refresh", "submit", "close", "where", "devkey", "devkeys_off", "byhand_done"}
# Ray's home worker (agent 15): no Telegram sign-in there; the bot checks its device key (X-Assist-Key)
OPS_WORKER = {"worker/poll": MAX_BODY, "worker/frame": MAX_BIG_BODY, "worker/result": MAX_BIG_BODY,
              # Ray's Edge extension (agent 15): same device key
              "ext/next": MAX_BODY, "ext/result": 1_200_000, "ext/skip": MAX_BODY, "ext/sending": MAX_BODY,
              "ext/release": MAX_BODY}
QUERY_OK = re.compile(r"(?:sid=[A-Za-z0-9_-]{16,40})?(?:&?seq=\d{1,9})?")


def _upstream() -> tuple[str, int]:
    u = urlsplit(os.environ.get("ASSIST_URL") or "http://leadbot:8091")
    return u.hostname or "leadbot", u.port or 8091


def _proxy(h, cfg, method: str, op: str, query: str = "", body: bytes | None = None):
    from leadbot.assist.server import internal_token
    host, port = _upstream()
    headers = {"X-Assist-Token": internal_token(cfg.token or ""),
               "X-Telegram-Init-Data": h.headers.get("X-Telegram-Init-Data") or "",
               "X-Assist-Key": (h.headers.get("X-Assist-Key") or "")[:120],
               "X-Forwarded-For": h._client(), "Content-Type": "application/json"}
    try:
        conn = http.client.HTTPConnection(host, port, timeout=110)
        conn.request(method, f"/assist/{op}" + (f"?{query}" if query else ""), body=body, headers=headers)
        r = conn.getresponse()
        data, ctype = r.read(3_000_000), (r.getheader("Content-Type") or "")
        conn.close()
    except (OSError, http.client.HTTPException):
        return h._json(503, {"error": "The bot isn't reachable right now. Try again in a minute."})
    if not ctype.startswith(("application/json", "image/png", "text/plain")):
        return h._json(502, {"error": "Unexpected answer from the bot."})
    return h._send(r.status, data, ctype, "private, no-store")


def handle(h, cfg) -> bool:
    """True when the request was an assist one (answered here)."""
    u = urlsplit(h.path)
    path = u.path
    if h.command in ("GET", "HEAD") and path == "/assist":
        h._send(200, HTML.encode(), "text/html; charset=utf-8", "no-cache")
        return True
    if h.command in ("GET", "HEAD") and path == "/assist.js":
        h._send(200, JS.encode(), "application/javascript; charset=utf-8", "no-cache")
        return True
    if not path.startswith("/api/assist/"):
        return False
    op = path[len("/api/assist/"):]
    if h.command == "POST" and op in OPS_WORKER:            # checked by the bot: internal token + device key
        try:
            n = int(h.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0 or n > OPS_WORKER[op]:
            h._json(413, {"error": "Too big."})
            return True
        _proxy(h, cfg, "POST", op, "", h.rfile.read(n) if n else b"{}")
        return True
    if h.command in ("GET", "HEAD") and op == "ext/summary":    # device key, checked by the bot
        if u.query:
            h._json(400, {"error": "Bad request."})
            return True
        _proxy(h, cfg, "GET", op)
        return True
    if h.command == "GET" and op in OPS_GET:
        if not h._authed():
            return True
        if not QUERY_OK.fullmatch(u.query or ""):
            h._json(400, {"error": "Bad request."})
            return True
        _proxy(h, cfg, "GET", op, u.query)
        return True
    if h.command == "POST" and op in OPS_POST:
        if not h._authed():
            return True
        try:
            n = int(h.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0 or n > MAX_BODY:
            h._json(413, {"error": "Too big."})
            return True
        _proxy(h, cfg, "POST", op, "", h.rfile.read(n) if n else b"{}")
        return True
    h._send(404, b"not found", "text/plain")
    return True


HTML = """<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="robots" content="noindex,nofollow">
<title>CAPTCHA help</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
:root{--fb-bg:#fff;--fb-fg:#1b1b1b;--fb-hint:#7a7a7a;--fb-card:#f2f2f4;--fb-btn:#2481cc}
@media (prefers-color-scheme: dark){:root{--fb-bg:#17212b;--fb-fg:#f5f5f5;--fb-hint:#8b9aab;--fb-card:#232e3c;--fb-btn:#5288c1}}
:root{--bg:var(--tg-theme-bg-color,var(--fb-bg));--fg:var(--tg-theme-text-color,var(--fb-fg));
--hint:var(--tg-theme-hint-color,var(--fb-hint));--card:var(--tg-theme-secondary-bg-color,var(--fb-card));
--btn:var(--tg-theme-button-color,var(--fb-btn));--btnt:var(--tg-theme-button-text-color,#fff);--good:#2e9e5b;--bad:#d64545}
*{box-sizing:border-box}[hidden]{display:none!important}body{margin:0;background:var(--bg);color:var(--fg);
font:15px/1.35 -apple-system,system-ui,Segoe UI,Roboto,Arial,sans-serif;padding:10px 12px calc(24px + env(safe-area-inset-bottom))}
h1{font-size:17px;margin:4px 0 8px}.sub{color:var(--hint);font-size:13px}
.card{background:var(--card);border-radius:12px;padding:12px;margin:10px 0}
.row{display:flex;justify-content:space-between;align-items:center;gap:8px;padding:8px 0;border-bottom:1px solid rgba(127,127,127,.15)}
.row:last-child{border-bottom:0}
button{border:0;border-radius:10px;min-height:44px;padding:0 14px;font-size:15px;background:var(--card);color:var(--fg);touch-action:manipulation}
button.go{background:var(--btn);color:var(--btnt);font-weight:600}button.ok{background:var(--good);color:#fff;font-weight:700}
button:disabled{opacity:.5}
#pic{width:100%;border-radius:8px;background:#fff;display:block;touch-action:manipulation;image-rendering:auto}
.bar{display:flex;gap:8px;margin-top:8px}.bar>*{flex:1}
input{width:100%;min-height:44px;border-radius:10px;border:1px solid rgba(127,127,127,.35);background:var(--bg);color:var(--fg);
font-size:18px;padding:0 10px}
#msg{min-height:20px;margin:8px 0}.err{color:var(--bad)}.good{color:var(--good)}
.pill{display:inline-block;border-radius:10px;padding:1px 8px;font-size:12px;background:rgba(127,127,127,.2)}
.seg{display:flex;gap:4px;background:rgba(127,127,127,.15);border-radius:12px;padding:3px}
.seg button{flex:1;min-height:38px;background:transparent}.seg button.on{background:var(--btn);color:var(--btnt)}
table{width:100%;border-collapse:collapse;font-size:14px}td,th{padding:4px 2px;text-align:left}
th{color:var(--hint);font-weight:600;font-size:12px}td.n{text-align:right;font-variant-numeric:tabular-nums}
#key{word-break:break-all;font:14px ui-monospace,Menlo,monospace;user-select:all;background:var(--bg);padding:8px;border-radius:8px}
</style></head>
<body>
<h1>🧩 CAPTCHA help</h1>
<div id="top" class="sub">Loading…</div>
<div id="where" class="card" hidden>
  <div class="row" style="padding-top:0"><b>Where to run</b><span id="wstat" class="sub"></span></div>
  <div class="seg"><button data-w="extension">Edge</button><button data-w="auto">Auto</button><button data-w="server">Server</button><button data-w="pc">My PC</button></div>
  <div id="whint" class="sub" style="margin-top:6px"></div>
</div>
<div id="list"></div>
<div id="rates" class="card" hidden><b>How well it works (14 days)</b><table id="rt"></table></div>
<div id="pc" class="card" hidden>
  <b>💻 My PC</b>
  <div class="sub" id="pcinfo"></div>
  <div id="keybox" hidden><div class="sub">Paste this into the home worker on your PC once. It's shown only now.</div>
    <div id="key"></div></div>
  <div class="bar"><button id="mk">Connect a PC (new key)</button><button id="rk">Disconnect all</button></div>
</div>
<div id="solve" hidden>
  <div class="card">
    <div class="row" style="padding-top:0"><b id="firm"></b><span id="idle" class="sub"></span></div>
    <div id="msg" class="sub"></div>
    <img id="pic" alt="CAPTCHA">
    <div class="sub">Tap the picture exactly where you would tap the CAPTCHA.</div>
    <div class="bar"><input id="txt" maxlength="64" autocomplete="off" autocapitalize="off" spellcheck="false"
      placeholder="Type the characters / answer"><button id="send" style="flex:0 0 auto">Type</button></div>
    <div class="bar"><button id="bs">⌫</button><button id="rf">🔄 New picture</button><button id="cl">✖ Close</button></div>
    <div class="bar"><button id="done" class="ok">✅ Done — submit</button></div>
    <div id="dhint" class="sub" hidden>Your PC says the CAPTCHA isn't solved yet.</div>
  </div>
</div>
<script src="/assist.js"></script>
</body></html>
"""

JS = r"""
"use strict";
const tg = window.Telegram && window.Telegram.WebApp;
const $ = s => document.querySelector(s);
let cur = null, seq = -1, fetching = -1, busy = false, poll = null, imgUrl = null;
function hdr(json) { const h = {"X-Telegram-Init-Data": tg.initData}; if (json) h["Content-Type"] = "application/json"; return h; }
async function api(op, body) {
  const r = await fetch("/api/assist/" + op, body === undefined ? {headers: hdr(), cache: "no-store"}
                        : {method: "POST", headers: hdr(true), body: JSON.stringify(body), cache: "no-store"});
  let j = null; try { j = await r.json(); } catch (e) {}
  if (!r.ok) throw new Error((j && j.error) || ("Error " + r.status));
  return j;
}
function say(t, cls) { const m = $("#msg"); m.textContent = t || ""; m.className = cls || "sub"; }
function el(tag, txt, cls) { const e = document.createElement(tag); if (txt !== undefined) e.textContent = txt; if (cls) e.className = cls; return e; }

let where = "auto";
const WN = {server: "Server", pc: "My PC", extension: "Edge"};
function lists(show) { for (const id of ["#where", "#list", "#rates", "#pc"]) $(id).hidden = !show; }
function drawWhere(j) {
  where = j.where; $("#wstat").textContent = j.worker.online ? `My PC online${j.worker.name ? " (" + j.worker.name + ")" : ""}` : "My PC offline";
  for (const b of document.querySelectorAll(".seg button")) b.className = b.dataset.w === where ? "on" : "";
  $("#whint").textContent = where === "extension"
    ? "Do them in Edge on your laptop: press Start in the ConstFix helper. Pick Auto, Server or My PC to solve pictures here instead."
    : `Picture backup: forms open on ${WN[j.runs_on]}` + (where === "auto" ? " (My PC when it's online)" : "");
  $("#pcinfo").textContent = `${j.devices} PC key${j.devices === 1 ? "" : "s"} set up. ` +
    "The home worker opens forms in your own browser at home (often an easy one-tick CAPTCHA).";
  const rt = $("#rt"); rt.replaceChildren(); const rows = j.stats || [];
  $("#rates").hidden = !rows.length;
  if (rows.length) {
    const h = el("tr"); for (const t of ["Where", "CAPTCHA", "Sent", "Rate"]) h.append(el("th", t)); rt.append(h);
    for (const r of rows) { const tr = el("tr"); tr.append(el("td", WN[r.where] || r.where), el("td", r.captcha),
      el("td", `${r.sent}/${r.tries}`, "n"), el("td", `${Math.round(100 * (r.rate || 0))}%`, "n")); rt.append(tr); }
  }
}
for (const b of document.querySelectorAll(".seg button")) b.onclick = async () => {
  try { await api("where", {where: b.dataset.w}); } catch (e) { $("#top").textContent = e.message; } loadList(); };
$("#mk").onclick = async () => { try { const j = await api("devkey", {label: "Ray's PC"});
  $("#key").textContent = j.key; $("#keybox").hidden = false;
  $("#pcinfo").textContent = `${j.devices} PC key${j.devices === 1 ? "" : "s"} set up. Copy the key below now.`; }
  catch (e) { $("#top").textContent = e.message; } };
$("#rk").onclick = () => { const go = async () => { try { await api("devkeys_off", {}); $("#keybox").hidden = true; loadList(); }
  catch (e) { $("#top").textContent = e.message; } };
  if (tg && tg.showConfirm) tg.showConfirm("Disconnect every PC? Their keys stop working.", ok => { if (ok) go(); }); else go(); };
async function loadList() {
  clearInterval(poll); cur = null; $("#solve").hidden = true; lists(true);
  try {
    const j = await api("list");
    const top = $("#top");
    drawWhere(j);
    if (!j.on) { top.textContent = "CAPTCHA help is off. Send /assist on to the bot to start."; $("#list").textContent = ""; return; }
    top.textContent = `Today: ${j.sent} sent · ${j.done}/${j.max} used. You solve the CAPTCHA, the bot presses send.`;
    const box = el("div", undefined, "card"); $("#list").replaceChildren(box);
    for (const s of j.open || []) {
      const r = el("div", undefined, "row"); r.append(el("span", `${s.firm} (open)`));
      const b = el("button", "Continue", "go"); b.onclick = () => show(s); r.append(b); box.append(r);
    }
    if (!(j.items || []).length) { box.append(el("div", j.hooked ? "Nothing to solve right now." :
      "Waiting for the send-gate hook to be installed.", "sub")); return; }
    for (const it of j.items) {
      const r = el("div", undefined, "row"); const left = el("span"); left.append(el("div", it.name));
      left.append(el("span", `${it.effort_label || it.captcha}${it.kind === "rotation" ? " · 2-week rotation" : ""}`, "pill"));
      r.append(left);
      if (where !== "extension") { const b = el("button", "Solve", "go"); b.onclick = () => openItem(it.firm_id, b); r.append(b); }
      box.append(r);
    }
  } catch (e) { $("#top").textContent = e.message; }
}
async function openItem(fid, b) {
  if (busy) return; busy = true; b.disabled = true;
  try { show(await api("open", {firm_id: fid, where})); } catch (e) { $("#top").textContent = e.message; b.disabled = false; }
  busy = false;
}
async function pic() {                       // one download per new picture (QA B5)
  const want = cur.seq; if (want === fetching || want === seq) return; fetching = want;
  try {
    const r = await fetch(`/api/assist/shot?sid=${cur.sid}&seq=${want}`, {headers: hdr(), cache: "no-store"});
    if (!r.ok) return;
    const u = URL.createObjectURL(await r.blob()); $("#pic").src = u; if (imgUrl) URL.revokeObjectURL(imgUrl); imgUrl = u; seq = want;
  } finally { if (fetching === want) fetching = -1; }
}
function show(s) {
  cur = s; seq = -1; fetching = -1; lists(false); $("#solve").hidden = false; $("#firm").textContent = s.firm || "";
  $("#txt").value = ""; render(s); clearInterval(poll);
  poll = setInterval(async () => { if (!cur || busy) return; try { render(await api("state?sid=" + cur.sid)); } catch (e) {} }, 3000);
}
function render(s) {
  cur = s; const fin = ["done", "failed", "closed"].includes(s.state);
  if (s.firm) $("#firm").textContent = s.firm + (s.where === "pc" ? " · on your PC" : "");
  say(s.msg, s.state === "done" ? "good" : (s.state === "failed" ? "err" : "sub"));
  $("#idle").textContent = s.state === "ready" ? `closes in ${Math.floor(s.idle_left / 60)}:${String(s.idle_left % 60).padStart(2, "0")}` : "";
  for (const id of ["#done", "#send", "#bs", "#rf", "#txt"]) $(id).disabled = s.state !== "ready" || busy;
  $("#txt").placeholder = s.text_field ? "Type the characters / answer" : "Answer (tap its box first)";
  $("#pic").hidden = fin || !s.seq;
  $("#dhint").hidden = !(s.state === "ready" && s.where === "pc" && s.solved === false);
  if (s.state === "ready" && s.seq !== seq) pic();
  if (fin) { clearInterval(poll); $("#cl").textContent = "Next form"; } else $("#cl").textContent = "✖ Close";
}
async function act(op, body) {
  if (!cur || busy) return; busy = true; render(cur);
  try { render(await api(op, Object.assign({sid: cur.sid}, body || {}))); }
  catch (e) { say(e.message, "err"); try { render(await api("state?sid=" + cur.sid)); } catch (x) {} }
  busy = false; if (cur) render(cur);
}
$("#pic").addEventListener("click", ev => {
  if (!cur || cur.state !== "ready") return;
  const r = $("#pic").getBoundingClientRect();
  const x = (ev.clientX - r.left) / r.width, y = (ev.clientY - r.top) / r.height;
  if (x < 0 || x > 1 || y < 0 || y > 1) return;
  act("tap", {x, y, seq: cur.seq});
});
$("#send").onclick = () => { const t = $("#txt").value.trim(); if (t) act("type", {text: t}).then(() => { $("#txt").value = ""; }); };
$("#txt").addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); $("#send").click(); } });
$("#bs").onclick = () => act("key", {key: "Backspace"});
$("#rf").onclick = () => act("refresh");
$("#done").onclick = () => {
  const go = () => act("submit");
  if (tg && tg.showConfirm) tg.showConfirm("Send this form now? The bot presses its send button once.", ok => { if (ok) go(); });
  else go();
};
$("#cl").onclick = async () => {
  if (cur && !["done", "failed", "closed"].includes(cur.state)) { await act("close"); }
  loadList();
};
if (!tg || !tg.initData) { $("#top").textContent = "Open this from the ConstFix Leads bot in Telegram."; }
else { tg.ready(); tg.expand(); loadList(); }
"""
