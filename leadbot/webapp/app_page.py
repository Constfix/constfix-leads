"""IMP5: the Mini App's own pages - Messages, Reports (failures / AI spend / supply), Quotes, Reply kit, Settings.
Joined into the dashboard's JS by page.py (one /app.js). Data comes from /api/app/* (webapp/app_view.py -> the bot's
/app/* API). No inline handlers (the page's CSP blocks them): one delegated click listener on [data-app]."""

CSS = """
.chips{display:flex;gap:6px;flex-wrap:wrap;margin:6px 0}.chips button{border:0;border-radius:16px;padding:0 12px;
min-height:36px;background:rgba(127,127,127,.15);color:var(--fg);font-size:13px}.chips button.on{background:var(--btn);color:var(--btnt)}
.set{padding:9px 0;border-bottom:1px solid rgba(127,127,127,.15)}.set:last-child{border:0}
.set .top{display:flex;justify-content:space-between;align-items:center;gap:8px}.set .top b{font-weight:600}
.set .val{font-weight:700;font-variant-numeric:tabular-nums;white-space:nowrap}
.set input{min-height:38px;border-radius:10px;border:1px solid rgba(127,127,127,.35);background:var(--bg);color:var(--fg);
font-size:16px;padding:0 10px;width:110px}.set .edit{display:flex;gap:6px;align-items:center;margin-top:6px;flex-wrap:wrap}
.lock{display:flex;gap:8px;padding:7px 0;border-bottom:1px solid rgba(127,127,127,.15)}.lock:last-child{border:0}
.qf input{width:100%;min-height:40px;margin:4px 0;border-radius:10px;border:1px solid rgba(127,127,127,.35);
background:var(--bg);color:var(--fg);font-size:16px;padding:0 10px}
.msg summary{padding:6px 0}.msg summary b{font-weight:600}
#toast{position:fixed;left:10px;right:10px;bottom:calc(12px + env(safe-area-inset-bottom));z-index:8;display:none;
background:var(--fg);color:var(--bg);border-radius:12px;padding:10px 12px;font-size:14px;align-items:center;gap:10px;
justify-content:space-between;box-shadow:0 4px 14px rgba(0,0,0,.25)}#toast button{border:0;border-radius:8px;
min-height:34px;padding:0 12px;background:var(--btn);color:var(--btnt);font-weight:700}
"""

JS = r"""
// ---------------------------------------------------------------- IMP5: the app's own pages
const APP_TABS = new Set(["inbox", "reports", "quotes", "kit", "settings"]);
const A = {};                                  // last answer per API op
let rsub = "failures", openMsg = 0, scrollMsg = false, toastT = null;
const DAYSEL = {};                              // days being edited, per setting id
const KIND_ICON = {reply: "💬", complaint: "🚫", spam_stop: "🛑", captcha: "🧩", alert: "⚠️", byhand: "📮", problem: "🛠",
  kit: "📎", warm: "🤝", pulse: "⏱", report: "📊", failures: "🧯", ai: "🤖", supply: "📦", info: "•"};
const DAYN = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

function when(ts) {
  if (!ts) return "";
  const d = new Date(String(ts).replace(" ", "T") + "Z");
  if (isNaN(d)) return String(ts);
  return d.toLocaleString([], {weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit"});
}

async function appCall(method, op, body) {
  const h = {"X-Telegram-Init-Data": tg ? tg.initData : ""};
  if (body) h["Content-Type"] = "application/json";
  const r = await fetch("/api/app/" + op, {method, cache: "no-store", headers: h, body: body ? JSON.stringify(body) : undefined});
  let j = {};
  try { j = await r.json(); } catch (e) { j = {}; }
  if (!r.ok) throw new Error(j.error || "Didn't work. Try again.");
  return j;
}

async function appLoad(op, q) {
  if (!tg || !tg.initData) return;
  try { A[op] = await appCall("GET", op + (q ? "?" + q : "")); } catch (e) { A[op] = {error: e.message}; }
  if (APP_TABS.has(tab)) render();
}

function loadTab(t) {
  if (t === "reports") return appLoad("report/" + rsub);
  if (t === "inbox") return appLoad("inbox", openMsg ? "m=" + openMsg : "");
  return appLoad(t);
}

function toast(text, undoId) {
  let t = document.getElementById("toast");
  if (!t) { t = document.createElement("div"); t.id = "toast"; document.body.appendChild(t); }
  t.innerHTML = `<span>${esc(text)}</span>` + (undoId ? `<button data-app="undo" data-l="${+undoId}">Undo</button>` : "");
  t.style.display = "flex";
  clearTimeout(toastT); toastT = setTimeout(() => { t.style.display = "none"; }, undoId ? 9000 : 4000);
}

// ---------------- Messages
function msgRow(x) {
  const btns = (x.buttons || []).map(b => `<button class="pbtn" data-app="act" data-id="${+x.id}" data-d="${esc(b[1])}">${esc(b[0])}</button>`).join(" ");
  return `<details class="msg" id="msg${+x.id}"${x.id === openMsg ? " open" : ""}><summary><b>${KIND_ICON[x.kind] || "•"} ${esc(x.title)}</b>
    <span class="sub">${esc(when(x.ts))}${x.done ? " · ✓ " + esc(x.done_note) : ""}</span></summary>
    <pre>${esc(x.body)}</pre>${btns ? `<div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:6px">${btns}</div>` : ""}</details>`;
}

function vInbox() {
  const I = A.inbox;
  if (!I) return card("Messages", `<div class="sub">Loading…</div>`);
  if (I.error) return card("Messages", `<span class="err">${esc(I.error)}</span>`);
  const items = I.items || [];
  const extra = I.item && !items.some(x => x.id === I.item.id) ? [I.item] : [];
  if (!items.length && !extra.length) return card("Messages", `<div class="sub">Nothing yet. Everything the bot tells you lands here in full; the chat only gets one line with an Open button.</div>`);
  return card("Messages", `<div class="sub" style="margin-bottom:4px">Everything the bot sent you, in full, newest first. Which ones ping your phone: Settings → Notifications.</div>` +
    [...extra, ...items].map(msgRow).join(""));
}

// ---------------- Reports
function vReports() {
  const seg = `<div class="chips">${[["failures", "🧯 Failures"], ["ai", "🤖 AI spend"], ["supply", "📦 Supply"]].map(([k, l]) =>
    `<button data-app="rsub" data-s="${k}" class="${rsub === k ? "on" : ""}">${l}</button>`).join("")}</div>`;
  const R = A["report/" + rsub];
  if (!R) return seg + card("Report", `<div class="sub">Loading…</div>`);
  if (R.error) return seg + card("Report", `<span class="err">${esc(R.error)}</span>`);
  if (rsub === "failures") {
    const s = R.sides || {};
    const head = `<div class="grid">` + card("Tries", `<div class="big">${+R.tries}</div>`) +
      card("Failed", `<div class="big">${+R.failed}</div><div class="sub">our side ${+s.our} · their side ${+s.their} · unclear ${+s.unclear}</div>`) + `</div>`;
    const rows = (R.groups || []).map(g => `<tr><td>${g.new ? "🆕 " : ""}${esc(g.label)}<div class="sub">${esc((g.examples || []).join(", "))}${(g.words || []).length ? ` · “${esc(g.words[0])}”` : ""}</div></td>
      <td>${esc({our: "ours", their: "theirs", unclear: "?"}[g.side] || g.side)}</td><td>${+g.n}</td></tr>`).join("");
    return seg + head + card(`Form failures, last ${+R.hours} h`, rows ? `<div class="tw"><table><tr><th>What went wrong</th><th>Side</th><th>n</th></tr>${rows}</table></div>` :
      `<div class="sub">No failures.</div>`) + card("As text", `<pre>${esc(R.text)}</pre>`);
  }
  if (rsub === "ai") {
    const pct = Math.round(100 * (+R.pct || 0));
    const uses = (R.by_use || []).map(u => `<tr><td>${esc(u.purpose)}</td><td>${+u.calls}</td><td>$${(+u.usd).toFixed(2)}</td></tr>`).join("");
    return seg + card("AI this month", `<div class="counter"><span class="big">$${(+R.spent).toFixed(2)}</span><span class="sub">of $${+R.cap} (${pct}%)</span></div>
      ${bar(R.spent, R.cap, pct >= 90 ? "spam" : "new")}<div class="sub">$${(+R.pace).toFixed(2)} a day · last 24 h $${(+R.last24).toFixed(2)} · ${R.runs_out ? "runs out " + esc(R.runs_out) : "lasts the month"}</div>
      <div class="sub">Change the cap: Settings → AI.</div>`) +
      card("Last 24 hours went on", uses ? `<table><tr><th>What</th><th>Calls</th><th>$</th></tr>${uses}</table>` : `<div class="sub">Nothing.</div>`);
  }
  return seg + card("Supply and forecast", `<pre>${esc(R.text)}</pre>`);
}

// ---------------- Quotes
function vQuotes() {
  const Q = A.quotes;
  const form = card("Log a quote", `<div class="qf"><input id="qfirm" placeholder="Firm or website" maxlength="80" autocomplete="off">
    <input id="qamt" placeholder="Amount, e.g. 1250" inputmode="decimal" maxlength="14"><input id="qjob" placeholder="Job type (optional), e.g. leak repair" maxlength="60">
    <button class="pbtn" data-app="qadd" style="margin-top:6px">Log quote</button></div><div class="sub">Only for your own win rate. Nothing is ever sent to the firm.</div>`);
  if (!Q) return form + card("Quotes", `<div class="sub">Loading…</div>`);
  if (Q.error) return form + card("Quotes", `<span class="err">${esc(Q.error)}</span>`);
  const open = (Q.items || []).filter(x => !x.outcome), closed = (Q.items || []).filter(x => x.outcome);
  const o = open.map(x => `<div class="lead"><b>${esc(x.amount_text)} · ${esc(x.firm)}</b><span class="sub">${esc(x.job || "")} ${x.linked ? "· " + esc(x.linked) : ""} · ${esc(when(x.quoted))}</span>
    <div class="edit" style="display:flex;gap:6px;margin-top:6px;flex-wrap:wrap"><button class="pbtn sent" data-app="qwon" data-id="${+x.id}">🏆 Won</button>
    <input id="qr${+x.id}" placeholder="Why lost (optional)" maxlength="120" style="flex:1;min-width:120px;min-height:36px;border-radius:10px;border:1px solid rgba(127,127,127,.35);background:var(--bg);color:var(--fg);padding:0 8px">
    <button class="pbtn failed" data-app="qlost" data-id="${+x.id}">❌ Lost</button></div></div>`).join("");
  const c = closed.slice(0, 20).map(x => `<div class="lead"><b>${x.outcome === "won" ? "🏆" : "❌"} ${esc(x.amount_text)} · ${esc(x.firm)}</b><span class="sub">${esc(x.job || "")}${x.reason ? " · " + esc(x.reason) : ""} · ${esc(when(x.closed))}</span></div>`).join("");
  return form + card(`Open quotes (${open.length})`, o || `<div class="sub">None open.</div>`) +
    (c ? card("Won and lost", c) : "") + card("Win rate (90 days)", `<pre>${esc(Q.summary || "")}</pre>`);
}

// ---------------- Reply kit
function vKit() {
  const K = A.kit;
  if (!K) return card("Reply kit", `<div class="sub">Loading…</div>`);
  if (K.error) return card("Reply kit", `<span class="err">${esc(K.error)}</span>`);
  const docs = (K.docs || []).map(d => `<div class="fl"><span class="n"><b>📄 ${esc(d.label)}</b></span><button class="pbtn" data-app="kit" data-k="${esc(d.key)}">Send to my chat</button></div>`).join("")
    || `<div class="sub">No company documents are on file in the bot yet.</div>`;
  const ans = (K.answers || []).map((a, i) => `<div class="lead"><b>${esc(a.label)}</b><pre id="ka${i}">${esc(a.text)}</pre><button class="pbtn" data-app="copy" data-t="ka${i}">📋 Copy</button></div>`).join("");
  const rec = (K.recent || []).map(r => `<div class="lead"><b>${esc(r.who || r.firm)}</b><span class="sub">${esc(when(r.ts))} · ${esc((r.docs || []).join(", "))}</span></div>`).join("");
  return card("Documents to forward", docs + `<div class="sub">'Send to my chat' puts the file in your Telegram chat, so you can forward it or save it. The bot never sends anything to the firm.</div>` +
      (K.safecontractor_note ? `<div class="sub urgent">⚠️ ${esc(K.safecontractor_note)}</div>` : "")) +
    card("Suggested answers (from your company facts)", ans) + (rec ? card("Recent kits", rec) : "");
}

// ---------------- Settings
function setRow(it) {
  const id = it.id, v = it.value;
  let ctl = "";
  if (it.kind === "flag") ctl = `<button class="pbtn ${v ? "sent" : "failed"}" data-app="set" data-id="${esc(id)}" data-v="${v ? "0" : "1"}">${v ? "Resume" : "Pause"}</button>`;
  else if (it.kind === "bool" || it.kind === "member") ctl = `<button class="pbtn" data-app="set" data-id="${esc(id)}" data-v="${v ? "0" : "1"}">Turn ${v ? "off" : "on"}</button>`;
  else if (it.kind === "choice") ctl = `<div class="chips">${(it.choices || []).map(([cv, cl]) => `<button data-app="set" data-id="${esc(id)}" data-v="${esc(cv)}" class="${cv === v ? "on" : ""}">${esc(cl)}</button>`).join("")}</div>`;
  else if (it.kind === "days") {
    const sel = DAYSEL[id] || new Set(v || []);
    ctl = `<div class="chips">${DAYN.map((n, i) => `<button data-app="day" data-id="${esc(id)}" data-d="${i}" class="${sel.has(i) ? "on" : ""}">${n}</button>`).join("")}</div>
      <button class="pbtn" data-app="save" data-id="${esc(id)}">Save days</button>`;
  } else {
    const typ = it.kind === "time" ? "time" : "number";
    const lim = it.kind === "time" ? "" : ` min="${+it.lo}" max="${+it.hi}" step="${it.kind === "money" ? "0.5" : "1"}" inputmode="decimal"`;
    ctl = `<div class="edit"><input type="${typ}" id="in-${esc(id)}" value="${esc(v)}"${lim}><span class="sub">${esc(it.unit || "")}</span>
      <button class="pbtn" data-app="save" data-id="${esc(id)}">Save</button></div>
      <div class="sub">${it.kind === "time" ? `${esc(it.lo)} to ${esc(it.hi)}` : `${esc(it.lo)} to ${esc(it.hi)}`}</div>`;
  }
  const flagOnly = it.kind === "flag" || it.kind === "choice" || it.kind === "days";
  return `<div class="set"><div class="top"><b>${esc(it.label)}</b>${flagOnly && it.kind !== "flag" ? "" : `<span class="val">${esc(it.text)}</span>`}</div>
    ${it.help ? `<div class="sub">${esc(it.help)}</div>` : ""}${ctl}
    ${it.overridden ? `<div class="sub">Changed from ${esc(it.default_text)} · <a href="#" data-app="reset" data-id="${esc(id)}">back to ${esc(it.default_text)}</a></div>` : ""}</div>`;
}

function vSettings() {
  const S = A.settings;
  if (!S) return card("Settings", `<div class="sub">Loading…</div>`);
  if (S.error) return card("Settings", `<span class="err">${esc(S.error)}</span>`);
  let h = "";
  for (const g of S.groups || []) {
    if (g.name === "Notifications") {
      h += card("Notifications", `<div class="sub" style="margin-bottom:4px">How each kind of message reaches your chat. Ping = with sound; Silent = no sound; App only = no chat message (it's in Messages).</div>` +
        g.items.map(it => `<div class="set"><div class="top"><b>${esc(it.label)}</b></div><div class="chips">${(it.choices || []).map(([cv, cl]) =>
          `<button data-app="set" data-id="${esc(it.id)}" data-v="${esc(cv)}" class="${cv === it.value ? "on" : ""}">${esc(cl)}</button>`).join("")}</div></div>`).join(""));
      continue;
    }
    h += card(g.name, g.items.map(setRow).join(""));
  }
  h += card("Rules (not settings: always on)", (S.locked || []).map(r => `<div class="lock"><span>🔒</span><span><b>${esc(r.title)}</b><div class="sub">${esc(r.text)}</div></span></div>`).join(""));
  const log = (S.log || []).map(l => `<div class="fl"><span class="n"><b>${esc(l.label)}: ${esc(l.old)} → ${esc(l.new)}</b>
      <span class="sub">${esc(when(l.ts))} · ${esc(l.by)}${l.note ? " · " + esc(l.note) : ""}${l.undone ? " · undone" : ""}</span></span>
      ${l.can_undo ? `<button class="pbtn" data-app="undo" data-l="${+l.id}">Undo</button>` : ""}</div>`).join("");
  h += card("Changes (who, when)", log || `<div class="sub">No changes yet.</div>`);
  h += `<div class="sub" style="margin:4px 2px 12px">${esc(S.secrets || "")}</div>`;
  return h;
}

function itemOf(id) {
  for (const g of (A.settings && A.settings.groups) || []) for (const it of g.items) if (it.id === id) return it;
  return null;
}

async function setValue(id, value) {
  try {
    const r = await appCall("POST", "settings/set", {id, value});
    if (r.changed) toast(`${r.label || id}: ${r.old_text} → ${r.text}`, r.log_id); else toast("No change.");
    delete DAYSEL[id];
  } catch (e) { bhSay(e.message); }
  await load(); await appLoad("settings");          // banners (paused...) first, then the page
}

document.addEventListener("click", async e => {
  const b = e.target.closest("[data-app]"); if (!b) return;
  const what = b.getAttribute("data-app"), id = b.getAttribute("data-id");
  if (b.tagName === "A") e.preventDefault();
  try {
    if (what === "rsub") { rsub = b.getAttribute("data-s"); render(); return appLoad("report/" + rsub); }
    if (what === "set") {
      const it = itemOf(id), raw = b.getAttribute("data-v");
      const v = it && ["flag", "bool", "member"].includes(it.kind) ? raw === "1" : raw;
      return setValue(id, v);
    }
    if (what === "day") {
      const it = itemOf(id); const s = DAYSEL[id] || new Set((it && it.value) || []); const d = +b.getAttribute("data-d");
      if (s.has(d)) s.delete(d); else s.add(d); DAYSEL[id] = s; return render();
    }
    if (what === "save") {
      const it = itemOf(id); if (!it) return;
      if (it.kind === "days") return setValue(id, [...(DAYSEL[id] || new Set(it.value || []))].sort());
      const inp = document.getElementById("in-" + id); if (!inp) return;
      return setValue(id, it.kind === "time" ? inp.value : Number(inp.value));
    }
    if (what === "reset") {
      const r = await appCall("POST", "settings/reset", {id});
      toast(r.changed ? `${r.label || id}: back to ${r.text}` : "No change.", r.changed ? r.log_id : 0);
      await load(); return appLoad("settings");
    }
    if (what === "undo") {
      const r = await appCall("POST", "settings/undo", {log_id: +b.getAttribute("data-l")});
      toast(`Undone: ${r.label || r.key} is ${r.text} again.`);
      await load(); return appLoad("settings");
    }
    if (what === "act") {
      b.disabled = true;
      const r = await appCall("POST", "inbox/act", {id: +id, data: b.getAttribute("data-d")});
      toast(r.text || "Done."); return appLoad("inbox", openMsg ? "m=" + openMsg : "");
    }
    if (what === "qadd") {
      const r = await appCall("POST", "quotes/add", {firm: $("#qfirm").value, amount: $("#qamt").value, job: $("#qjob").value});
      toast(r.text + (r.linked ? " · " + r.linked : "")); A.quotes = null; return appLoad("quotes");
    }
    if (what === "qwon" || what === "qlost") {
      const inp = document.getElementById("qr" + id);
      const r = await appCall("POST", "quotes/close", {id: +id, outcome: what === "qwon" ? "won" : "lost", reason: inp ? inp.value : ""});
      toast(r.summary || "Saved."); return appLoad("quotes");
    }
    if (what === "kit") { b.disabled = true; const r = await appCall("POST", "kit/send", {key: b.getAttribute("data-k")}); b.disabled = false; return toast(r.text); }
    if (what === "copy") {
      const t = document.getElementById(b.getAttribute("data-t")); if (!t) return;
      try { await navigator.clipboard.writeText(t.textContent); b.textContent = "Copied"; } catch (err) { b.textContent = "Select and copy"; }
      return;
    }
  } catch (err) { b.disabled = false; bhSay(err.message || "Didn't work. Try again."); }
});

function deepLink() {      // ?p=tab&s=sub&m=message (Open buttons), or Telegram's start_param 'tab', 'tab_sub', 'tab_123'
  const q = new URLSearchParams(location.search);
  let p = q.get("p"), s = q.get("s"), m = q.get("m");
  const sp = tg && tg.initDataUnsafe && tg.initDataUnsafe.start_param;
  if (!p && sp) { const parts = String(sp).split("_"); p = parts[0]; if (/^\d+$/.test(parts[1] || "")) m = parts[1]; else s = parts[1]; }
  const known = new Set(tabsList().map(t => t[0]));
  if (p && known.has(p)) { tab = p; picked = true; }
  if (s && ["failures", "ai", "supply"].includes(s)) rsub = s;
  if (m && /^\d{1,9}$/.test(m)) { openMsg = +m; scrollMsg = true; }
  if (APP_TABS.has(tab)) loadTab(tab);
}

function afterRender() {
  if (tab === "inbox" && scrollMsg && openMsg) {
    const el = document.getElementById("msg" + openMsg);
    if (el) { scrollMsg = false; el.scrollIntoView({block: "start"}); }
  }
}
"""
