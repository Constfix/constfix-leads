"""IMP5: the Mini App's own pages - Messages, Reports (failures / AI spend / supply), Quotes, Reply kit, Settings.
Joined into the dashboard's JS by page.py (one /app.js). Data comes from /api/app/* (webapp/app_view.py -> the bot's
/app/* API). No inline handlers (the page's CSP blocks them): one delegated click listener on [data-app]."""

CSS = """
.chips{display:flex;gap:6px;flex-wrap:wrap;margin:6px 0}.chips button{border:1px solid var(--line);border-radius:18px;padding:0 13px;
min-height:38px;background:var(--surface2);color:var(--fg);font-size:14px;font-weight:600}.chips button.on{background:var(--btn);border-color:var(--btn);color:var(--btnt)}
.set{padding:9px 0;border-bottom:1px solid rgba(127,127,127,.15)}.set:last-child{border:0}
.set .top{display:flex;justify-content:space-between;align-items:center;gap:8px}.set .top b{font-weight:600}
.set .val{font-weight:700;font-variant-numeric:tabular-nums;white-space:nowrap}
.set input{min-height:42px;border-radius:10px;border:1px solid var(--line);background:var(--surface2);color:var(--fg);
font-size:16px;padding:0 10px;width:120px}.set .edit{display:flex;gap:6px;align-items:center;margin-top:6px;flex-wrap:wrap}
.set .bad{color:var(--bad);font-weight:600;font-size:14px;margin-top:6px;border-left:4px solid var(--bad);padding:4px 8px;
background:rgba(214,69,69,.10);border-radius:6px}.set .ok{color:var(--good);font-weight:600;font-size:13px;margin-top:6px}
.set .draft{color:var(--warn);font-weight:600;font-size:13px}
.set .top .pbtn.failed{background:transparent;color:var(--red-ink);border:1.5px solid var(--red);min-width:96px}
.set .pbtn.failed{background:transparent;color:var(--red-ink);border:1.5px solid var(--red);min-width:96px}.set input.err{border:2px solid var(--bad)}
.lock{display:flex;gap:8px;padding:7px 0;border-bottom:1px solid rgba(127,127,127,.15)}.lock:last-child{border:0}
.qf input{width:100%;min-height:40px;margin:4px 0;border-radius:10px;border:1px solid rgba(127,127,127,.35);
background:var(--bg);color:var(--fg);font-size:16px;padding:0 10px}
.msg summary{padding:6px 0}.msg summary b{font-weight:600}
.set input.kin{width:100%;flex:1 1 220px}
.tg{display:inline-flex;align-items:center;gap:6px;border-radius:14px;padding:0 11px;font-size:13px;font-weight:700;
border:1px solid transparent;min-height:32px;white-space:nowrap}.tg::before{content:"";width:7px;height:7px;border-radius:4px;background:currentColor}
.tg-interested{color:var(--ok);background:var(--ok-soft)}.tg-call_back{color:var(--warn);background:var(--warn-soft)}
.tg-not_interested{color:var(--muted);background:var(--surface2);border-color:var(--line)}
.tg-wrong_person{color:#8FB0FF;background:rgba(127,163,255,.14)}:root[data-theme=light] .tg-wrong_person{color:#2F55B5;background:#EAF0FC}
.tg-no_answer{color:var(--muted);background:transparent;border-color:var(--line)}.tg-cut_off{color:var(--red-ink);background:var(--red-soft)}
.tg.mine{box-shadow:inset 0 0 0 1.5px currentColor}
.call{padding:10px 0;border-bottom:1px solid var(--line)}.call:last-child{border:0}
.call .ct{display:flex;align-items:center;gap:10px}.call .ct .n{flex:1;min-width:0}.call .ct .n b{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.call .pick{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}.call .pick .tg{min-height:40px}
.tagf{display:flex;gap:6px;flex-wrap:wrap;margin:0 0 8px}.tagf button{border:1px solid var(--line);background:var(--surface2);color:var(--fg);
border-radius:16px;min-height:36px;padding:0 11px;font-size:13px;font-weight:600}.tagf button.on{background:var(--btn);border-color:var(--btn);color:var(--btnt)}
.daytags{display:flex;gap:6px;flex-wrap:wrap;margin:10px 0 0}.daytags .tg{min-height:34px}
#toast{position:fixed;left:10px;right:10px;bottom:calc(var(--tab-h, 0px) + var(--safe-b, 0px) + 14px);z-index:8;display:none;
background:var(--fg);color:var(--bg);border-radius:12px;padding:10px 12px;font-size:14px;align-items:center;gap:10px;
justify-content:space-between;box-shadow:0 4px 14px rgba(0,0,0,.25)}#toast button{border:0;border-radius:8px;
min-height:34px;padding:0 12px;background:var(--btn);color:var(--btnt);font-weight:700}
"""

JS = r"""
// ---------------------------------------------------------------- IMP5: the app's own pages
const APP_TABS = new Set(["inbox", "reports", "quotes", "kit", "settings", "calls", "decisions"]);
const A = {};                                  // last answer per API op
let rsub = "failures", openMsg = 0, scrollMsg = false, toastT = null;
let ctag = "all", tagOpen = 0;                  // CALL-TAGS: the Calls tab's filter, and the call whose tag is being changed
const DAYSEL = {};                              // days being edited, per setting id
const DRAFT = {}, SERR = {}, SAVED = {}, SFIX = {};         // APP1: typed-but-unsaved values, refusals, last save, per setting id
const KDRAFT = {}, KGEN = new Set();          // B4 17 Dec: AI-calls keys typed but not saved yet (this page's memory only)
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
  if (!r.ok) { const e = new Error(j.error || "Didn't work. Try again."); e.fix = j.fix || null; throw e; }
  return j;
}

async function appLoad(op, q) {
  if (!tg || !tg.initData) return;
  try { A[op] = await appCall("GET", op + (q ? "?" + q : "")); } catch (e) { A[op] = {error: e.message}; }
  if (APP_TABS.has(tab) || tab === "home") render(); else tabsBar();
}

function loadTab(t) {
  if (t === "reports") return appLoad("report/" + rsub);
  if (t === "inbox") return appLoad("inbox", openMsg ? "m=" + openMsg : "");
  if (t === "calls") return appLoad("voice");             // DESIGNER: AI calls have their own tab now
  return appLoad(t);
}

function toast(text, undoId) {
  let t = document.getElementById("toast");
  if (!t) { t = document.createElement("div"); t.id = "toast"; document.body.appendChild(t); }
  t.innerHTML = `<span>${esc(text)}</span>` + (undoId ? `<button data-app="undo" data-l="${+undoId}">Undo</button>` : "");
  t.style.display = "flex"; hap("success");
  clearTimeout(toastT); toastT = setTimeout(() => { t.style.display = "none"; }, undoId ? 9000 : 4000);
}

// ---------------- Messages
function msgRow(x) {
  const btns = (x.buttons || []).map(b => `<button class="pbtn" data-app="act" data-id="${+x.id}" data-d="${esc(b[1])}">${esc(b[0])}</button>`).join(" ");
  const ic = /^[\p{L}\p{N}]/u.test(String(x.title || "")) ? (KIND_ICON[x.kind] || "•") + " " : "";   // APP1: no '📊 📊'
  return `<details class="msg" id="msg${+x.id}"${x.id === openMsg ? " open" : ""}><summary><b>${ic}${esc(x.title)}</b>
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

// ---------------- AI calls (DESIGNER 17 Dec: its own tab - the test call first, then today, the line, the list)
const OUTCOME = {talked: "Talked", opted_out: "Asked not to be called", voicemail: "Voicemail", no_answer: "No answer",
  no_conversation: "No conversation", error: "Error", failed: "Failed", dialing: "Ringing", in_call: "On the call"};
function vCalls() {
  const V = A.voice, head = `<h1 class="pt">AI calls</h1>`;
  if (!V) return head + card("AI calls", `<div class="sub">Loading…</div>`);
  if (V.error) return head + card("AI calls", `<span class="err">${esc(V.error)}</span>`);
  const C = V.calls || {}, n = V.counts || {};
  let h = head + `<div class="card callhero"><h2>Test call</h2><div class="sub">${esc(V.why_off ? "Calls: " + V.why_off + "." : "Calls can run.")}</div>
    <button class="pbtn" data-app="vtest">${svg("calls")}<span>Call my test number</span></button>
    <div class="sub">Rings the number you marked 'Test number' (any time; needs calls switched on and the line).</div></div>`;
  h += `<div class="stats"><button data-go="calls"><b>${C.today == null ? "–" : +C.today}</b><span>calls today</span></button>
    <button data-go="calls"><b>${C.today_talked == null ? "–" : +C.today_talked}</b><span>talked</span></button>
    <button data-go="calls"><b>${+(n.ok || 0)}</b><span>on your list${n.held ? `, ${+n.held} held` : ""}</span></button></div>`;
  h += card("Latest calls", callList(C) || `<div class="sub">No calls yet. Tap 'Call my test number' to hear Sarah.</div>`);
  return h + vKeys() + vVoice();
}

// ---------------- CALL-TAGS 17 Dec: every call's outcome as a coloured chip; filter by it; Ray can change it in one tap
const dur = s => s ? `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}` : "";
function tagChip(t, label, extra) { return t ? `<span class="tg tg-${esc(t)}${extra || ""}">${esc(label || t)}</span>` : ""; }
function callList(C) {
  const all = C.recent || [], TG = C.tags || [];
  if (!all.length) return "";
  const n = t => all.filter(r => r.tag === t).length;
  const filt = `<div class="tagf" role="tablist" aria-label="Filter calls by outcome"><button data-app="ctagf" data-t="all" class="${ctag === "all" ? "on" : ""}">All ${all.length}</button>${TG.filter(([t]) => n(t)).map(([t, l]) =>
    `<button data-app="ctagf" data-t="${esc(t)}" class="${ctag === t ? "on" : ""}">${esc(l)} ${n(t)}</button>`).join("")}</div>`;
  const rows = all.filter(r => ctag === "all" || r.tag === ctag).map(r => {
    const mine = r.ray_tag && r.ray_tag !== r.auto_tag;
    const chip = r.tag ? `<button class="tg tg-${esc(r.tag)}${r.ray_tag ? " mine" : ""}" data-app="ctagpick" data-id="${+r.id}" aria-label="Outcome ${esc(r.tag_label)}: change">${esc(r.tag_label)}</button>` : "";
    const pick = tagOpen === r.id ? `<div class="pick" role="radiogroup" aria-label="Change the outcome">${TG.map(([t, l]) =>
      `<button class="tg tg-${esc(t)}${t === r.tag ? " mine" : ""}" role="radio" aria-checked="${t === r.tag}" data-app="ctagset" data-id="${+r.id}" data-t="${esc(t)}">${esc(l)}</button>`).join("")}</div>
      <div class="sub" style="margin-top:6px">Your tag is kept beside the automatic one${r.auto_tag ? ` (${esc((TG.find(x => x[0] === r.auto_tag) || [, r.auto_tag])[1])})` : ""}; nothing is booked or sent.</div>` : "";
    return `<div class="call" id="call-${+r.id}"><div class="ct"><span class="n"><b>${esc(r.company || "?")}</b>
      <span class="sub">${esc(r.when)}${r.duration_s ? " · " + dur(r.duration_s) : ""}${r.test ? " · test call" : ""}${mine ? " · your tag" : ""}${r.details ? " · " + esc(r.details) : ""}</span></span>${chip}</div>${pick}</div>`;
  }).join("") || `<div class="sub">No calls with this outcome.</div>`;
  return filt + rows;
}
function dayTags(C) {             // Home: today's calls by outcome (only the ones with any)
  const T = C && C.today_tags, TG = (C && C.tags) || [];
  if (!T) return "";
  const chips = TG.filter(([t]) => T[t]).map(([t, l]) => `<button class="tg tg-${esc(t)}" data-app="ctaghome" data-t="${esc(t)}">${esc(l)} ${+T[t]}</button>`).join("");
  return chips ? `<div class="daytags" aria-label="Today's calls by outcome">${chips}</div>` : "";
}

// ---------------- Decisions (DESIGNER 17 Dec: answer them here too; a tap only records the answer)
function decisionsOpen() { const X = A.decisions; return X && !X.error ? +(X.open || 0) : 0; }
function vDecisions() {
  const X = A.decisions;
  if (!X) return card("Decisions", `<div class="sub">Loading…</div>`);
  if (X.error) return card("Decisions", `<span class="err">${esc(X.error)}</span>`);
  const items = X.items || [], open = items.filter(x => !x.answer || x.answer === "later"), done = items.filter(x => x.answer && x.answer !== "later");
  const WORD = {yes: "✅ Yes", no: "❌ No", later: "⏸ Later"};
  const one = x => `<div class="dec" id="dec-${esc(x.id)}"><p>${esc(x.text)}</p>${x.answer === "later" ? `<div class="sub" style="margin:-4px 0 8px">You said Later${x.at ? " (" + esc(when(x.at.replace("T", " ").replace("Z", ""))) + ")" : ""}.</div>` : ""}
    <div class="ans">${["yes", "no", "later"].map(a => `<button data-app="dec" data-id="${esc(x.id)}" data-a="${a}" class="${x.answer === a ? "on" : ""}">${WORD[a]}</button>`).join("")}</div></div>`;
  let h = card(open.length ? `Waiting for you (${open.length})` : "Nothing waiting for you",
    `<div class="sub" style="margin-bottom:4px">A tap only records your answer; nothing changes until Claude's next update.</div>` + open.map(one).join(""));
  if (done.length) h += card(`Answered (${done.length})`, `<details><summary>Show</summary>${done.map(x => `<div class="lead"><b>${WORD[x.answer]}</b><p>${esc(x.text)}</p></div>`).join("")}</details>`);
  return h;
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
    const shown = id in DRAFT ? DRAFT[id] : v, unsaved = id in DRAFT && String(DRAFT[id]) !== String(v);
    ctl = `<div class="edit"><input type="${typ}" id="in-${esc(id)}" data-set="${esc(id)}" value="${esc(shown)}"${lim}${SERR[id] ? ' class="err"' : ""} enterkeyhint="done"><span class="sub">${esc(it.unit || "")}</span>
      <button class="pbtn" data-app="save" data-id="${esc(id)}">Save</button></div>
      ${unsaved && !SERR[id] ? `<div class="draft">Not saved yet: tap Save (now ${esc(it.text)}).</div>` : ""}
      <div class="sub">${esc(it.lo)} to ${esc(it.hi)}${it.pair ? ` · ${esc(it.pair)}` : ""}</div>`;
  }
  const flagOnly = it.kind === "flag" || it.kind === "choice" || it.kind === "days";
  const fx = SFIX[id];
  const msg = SERR[id] ? `<div class="bad" role="alert">⚠️ Not saved. ${esc(SERR[id])}${fx ? `<div style="margin-top:6px"><button class="pbtn" data-app="fix" data-id="${esc(id)}">Set ${esc(fx.label)} to ${esc(fx.text)} and save ${esc(fx.want)}</button></div>` : ""}</div>`
    : SAVED[id] ? `<div class="ok">✓ ${esc(SAVED[id])}</div>` : "";
  return `<div class="set" id="set-${esc(id)}"><div class="top"><b>${esc(it.label)}</b>${flagOnly && it.kind !== "flag" ? "" : `<span class="val">${esc(it.text)}</span>`}</div>
    ${it.help ? `<div class="sub">${esc(it.help)}</div>` : ""}${ctl}${msg}
    ${it.overridden ? `<div class="sub">Changed from ${esc(it.default_text)} · <a href="#" data-app="reset" data-id="${esc(id)}">back to ${esc(it.default_text)}</a></div>` : ""}</div>`;
}

function vSettings() {
  const S = A.settings;
  if (!S) return card("Settings", `<div class="sub">Loading…</div>`);
  if (S.error) return card("Settings", `<span class="err">${esc(S.error)}</span>`);
  let h = "";
  const look = lookPref();                // DESIGNER: the app's look, on this phone only (not a bot setting)
  h += card("Look", `<div class="seg" role="radiogroup" aria-label="Look">${[["dark", "Dark"], ["light", "Light"], ["auto", "Auto"]].map(([k, l]) =>
    `<button data-look="${k}" role="radio" aria-checked="${k === look}" class="${k === look ? "on" : ""}">${l}</button>`).join("")}</div>
    <div class="sub">Auto follows Telegram's light or dark mode. Kept on this phone only.</div>
    <div class="set"><div class="top"><b>Open full screen</b></div><div class="seg" role="radiogroup" aria-label="Open full screen">${[["on", "On"], ["off", "Off"]].map(([k, l]) =>
    `<button data-fs="${k}" role="radio" aria-checked="${(k === "on") === fsPref()}" class="${(k === "on") === fsPref() ? "on" : ""}">${l}</button>`).join("")}</div>
    <div class="sub">On: the app fills the phone, like an app. Off: it opens as Telegram's half sheet you pull up. Phones with Telegram 8.0 or newer; kept on this phone only.</div></div>`);
  const pend = unsaved();
  if (pend.length) h += `<div class="banner stopb" role="alert">⚠️ Not saved yet: ${pend.map(([it, v]) => `${esc(it.label)} ${esc(v)}`).join(", ")}.
    <div style="margin-top:6px"><button class="pbtn" data-app="saveall">Save ${pend.length > 1 ? "them" : "it"} now</button></div></div>`;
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
  h += card("AI calls", `<div class="sub">The phone line, voice keys, consent list and 'Call my test number' are on the Calls tab.</div>
    <div class="edit"><button class="pbtn" data-go="calls">Open AI calls</button></div>`);
  h += `<div class="sub" style="margin:4px 2px 12px">${esc(S.secrets || "")}</div>`;
  return h;
}

function vKeys() {                // B4 17 Dec (Ray 01:06): the AI-calls line and voice keys from the phone. A saved value
  const V = A.voice;               // never comes back: only 'set ✓' / 'not set' (and the last 3 digits of his own numbers)
  if (!V || !V.keys || !V.keys.length) return "";
  const pending = Object.keys(KDRAFT).filter(k => String(KDRAFT[k]).trim() !== "").length + KGEN.size;
  const rows = V.keys.map(k => {
    const st = k.set ? `<span class="val" style="color:var(--good)">set ✓${k.ends ? " · ends " + esc(k.ends) : ""}</span>` : `<span class="sub">not set</span>`;
    let ctl;
    if (k.input === "choice") {
      const cur = KDRAFT[k.key] || k.value;
      ctl = `<div class="chips">${(k.choices || []).map(c => `<button data-app="vkchoice" data-id="${esc(k.key)}" data-v="${esc(c)}" class="${cur === c ? "on" : ""}">${esc(c)}</button>`).join("")}</div>`;
    } else {
      ctl = `<div class="edit"><input class="kin" type="${k.input === "password" ? "password" : "text"}" id="vk-${esc(k.key)}" data-vkey="${esc(k.key)}" value="${esc(KDRAFT[k.key] || "")}" autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false"${k.key === "SIP_CALLER_ID" || k.key === "VOICE_TEST_NUMBER" ? ' inputmode="tel"' : ""} placeholder="${k.set ? "saved: type only to replace it" : ""}">` +
        (k.generate ? `<button class="pbtn" data-app="vkgen" data-id="${esc(k.key)}">${KGEN.has(k.key) ? "✓ Will make one" : "Make one for me"}</button>` : "") + `</div>`;
    }
    return `<div class="set"><div class="top"><b>${esc(k.label)}</b>${st}</div>${k.help ? `<div class="sub">${esc(k.help)}</div>` : ""}${ctl}</div>`;
  }).join("");
  return card("AI calls: phone line and voice keys", `<div class="sub">Type a key and tap Save keys. Saved keys are never shown again (only 'set ✓'); an empty box keeps what's saved. The bot restarts by itself about a minute after a save; the call line picks the keys up within a few minutes, never during a call.</div>${rows}
    ${pending ? `<div class="draft">Not saved yet: tap Save keys.</div>` : ""}<div class="edit"><button class="pbtn" data-app="vkeys">Save keys</button></div>`);
}

function vVoice() {               // B4: AI calls - Ray's consent list (numbers masked), OFF until he switches it on
  const V = A.voice;
  if (!V) return "";
  if (V.error) return card("AI calls", `<span class="err">${esc(V.error)}</span>`);
  const c = V.counts || {};
  const rows = (V.rows || []).map(r => `<div class="set"><div class="top"><b>${esc(r.company || "?")}</b>
    <span class="sub">${esc(r.number)} · ${esc(r.line)} · ${esc(r.state)}${r.attempts ? " · tried " + (+r.attempts) : ""}</span></div>
    <div class="sub">${esc(r.who)}${r.what ? " · " + esc(r.what) : ""}${r.last_outcome ? " · " + esc(r.last_outcome) : ""}${r.team_briefed ? " · team briefed (" + esc(r.team_briefed_source) + ")" : ""}</div>
    <div class="chips">${r.line === "mobile" && r.state !== "withdrawn" ? `<button data-app="vmark" data-id="${+r.id}" data-w="company_line" data-v="${r.company_line ? 0 : 1}" class="${r.company_line ? "on" : ""}">Company line</button>` : ""}
    ${r.state !== "withdrawn" ? `<button data-app="vmark" data-id="${+r.id}" data-w="test" data-v="${r.test ? 0 : 1}" class="${r.test ? "on" : ""}">Test number</button>` : ""}
    ${r.state !== "withdrawn" ? `<button data-app="vmark" data-id="${+r.id}" data-w="team_briefed" data-v="${r.team_briefed ? 0 : 1}" class="${r.team_briefed ? "on" : ""}" title="Everyone there who may answer knows Sarah is an automated assistant">Team briefed${r.team_briefed && r.team_briefed_date ? " " + esc(r.team_briefed_date) : ""}</button>` : ""}</div></div>`).join("");
  return card("AI calls (consent list)", `<div class="sub">Upload your list (xlsx or csv: Number, What they do, Company, Who to call, consent, Internal agreement: do not mention AI during calls). Only rows with consent (or 'Agreed internally') are kept. 'Agreed internally' marks the firm team briefed (group poll): Sarah's opening doesn't say she's an assistant; every other firm hears 'ConstFix's virtual assistant'. Whoever answers, she never claims to be a person or a member of staff and always tells the truth if asked. Mobiles wait until you tap 'Company line' (or the list says so). Tap 'Team briefed' only when everyone there who may answer knows Sarah is an automated assistant. ${esc(V.why_off ? "Calls: " + V.why_off + "." : "Calls can run.")}</div>
    <div class="edit"><input type="file" id="vfile" accept=".xlsx,.csv"><button class="pbtn" data-app="vupload">Upload</button></div>
    <div class="sub">${Object.entries(c).map(([k, n]) => esc(k) + " " + (+n)).join(" · ") || "No list yet."}</div>${rows}`);
}

function unsaved(except) {      // APP1: boxes typed in but not saved (Ray 16 Dec: his 1000 never reached the bot)
  const out = [];
  for (const [id, v] of Object.entries(DRAFT)) {
    const it = itemOf(id);
    if (id !== except && it && String(v).trim() !== "" && String(v) !== String(it.value) && !SERR[id]) out.push([it, v]);
  }
  return out;
}

async function saveDrafts(list) {      // one at a time, so a refusal shows on its own row; a pair saved together
  let left = list;                     // (target + ceiling) goes in whichever order the rule allows
  for (let round = 0; round < 2 && left.length; round++) {
    const failed = [];
    for (const [it, v] of left) if (!(await setValue(it.id, String(v).trim(), null, round === 0 && left.length > 1))) failed.push([it, v]);
    if (failed.length === left.length && round === 0 && left.length > 1) { for (const [it] of failed) delete SERR[it.id]; }
    left = failed;
  }
}

function itemOf(id) {
  for (const g of (A.settings && A.settings.groups) || []) for (const it of g.items) if (it.id === id) return it;
  return null;
}

function askYes(text) {           // Telegram's own Yes/No popup (falls back to the browser's)
  return new Promise(res => {
    try { if (tg && tg.showConfirm) return tg.showConfirm(text, ok => res(!!ok)); } catch (e) {}
    try { res(window.confirm(text)); } catch (e) { res(false); }
  });
}

function savedLine(r) {
  const also = r.also && r.also.changed ? ` ${r.also.label} is now ${r.also.text} too.` : "";
  return `Saved: ${r.text}.${also} ${r.where || ""}`.trim();
}

async function setValue(id, value, fix, quiet) {   // APP1: a refusal is shown next to the box, red, with what to change
  delete SAVED[id]; delete SFIX[id];
  let ok = false;
  try {
    let r;
    try { r = await appCall("POST", "settings/set", fix ? {id, value, fix} : {id, value}); }
    catch (e) {
      if (!e.fix || fix || quiet) { if (e.fix && !fix) SFIX[id] = {id: e.fix.id, value: e.fix.value, label: e.fix.label, text: e.fix.text, want: value}; if (quiet) e.asked = true; throw e; }
      const it = itemOf(id), lbl = it ? it.label : id;
      const yes = await askYes(`${e.message}\n\nChange ${e.fix.label} ${e.fix.from_text} → ${e.fix.text} and ${lbl} → ${value}?`);
      if (!yes) { e.asked = true; SFIX[id] = {id: e.fix.id, value: e.fix.value, label: e.fix.label, text: e.fix.text, want: value}; throw e; }
      r = await appCall("POST", "settings/set", {id, value, fix: {id: e.fix.id, value: e.fix.value}});
    }
    ok = true; delete SERR[id]; delete DRAFT[id]; delete DAYSEL[id];
    if (r.also) { delete SERR[r.also.key]; delete DRAFT[r.also.key]; if (r.also.changed) SAVED[r.also.key] = savedLine(r.also); }
    if (r.changed) {
      SAVED[id] = savedLine(r);
      toast(`${r.label || id}: ${r.old_text} → ${r.text}` + (r.also && r.also.changed ? ` · ${r.also.label}: ${r.also.old_text} → ${r.also.text}` : ""), r.log_id);
    } else if (r.also && r.also.changed) {
      toast(`${r.also.label}: ${r.also.old_text} → ${r.also.text}`, r.also.log_id);
    } else toast(`No change: ${r.label || id} is already ${r.text}.`);
  } catch (e) {
    SERR[id] = e.message;
    if (value !== undefined && typeof value !== "object" && typeof value !== "boolean") DRAFT[id] = value;
    if (!e.asked) bhSay(`Not saved. ${e.message}`);
  }
  await load(); await appLoad("settings");          // banners (paused...) first, then the page
  const el = document.getElementById("set-" + id);
  if (el && SERR[id] && !quiet && el.scrollIntoView) el.scrollIntoView({block: "center"});
  return ok;
}

document.addEventListener("input", e => {        // remember typing, so another row's Save doesn't wipe it
  const id = e.target && e.target.getAttribute && e.target.getAttribute("data-set");
  if (id) { DRAFT[id] = e.target.value; delete SAVED[id]; }
  const k = e.target && e.target.getAttribute && e.target.getAttribute("data-vkey");
  if (k) KDRAFT[k] = e.target.value;              // AI-calls keys: kept only until saved (a re-render keeps them)
});
document.addEventListener("keydown", e => {      // the phone keyboard's Done / Enter saves the box
  const id = e.key === "Enter" && e.target && e.target.getAttribute && e.target.getAttribute("data-set");
  if (!id) return;
  e.preventDefault();
  const b = document.querySelector(`[data-app="save"][data-id="${CSS.escape(id)}"]`);
  if (b) b.click();
});

document.addEventListener("click", async e => {
  const b = e.target.closest("[data-app]"); if (!b) return;
  const what = b.getAttribute("data-app"), id = b.getAttribute("data-id");
  if (b.tagName === "A") e.preventDefault();
  hap(what === "rsub" || what === "day" || what === "vkchoice" ? "sel" : "light");
  try {
    if (what === "ctagf") { ctag = b.getAttribute("data-t"); tagOpen = 0; return render(); }
    if (what === "ctaghome") { ctag = b.getAttribute("data-t"); tagOpen = 0; return go("calls"); }
    if (what === "ctagpick") { tagOpen = tagOpen === +id ? 0 : +id; return render(); }
    if (what === "ctagset") {
      b.disabled = true;
      const r = await appCall("POST", "voice/tag", {id: +id, tag: b.getAttribute("data-t")});
      tagOpen = 0; toast(r.text || "Tagged."); return appLoad("voice");
    }
    if (what === "dec") {                 // DESIGNER: Yes / No / Later, recorded like the chat's buttons
      b.disabled = true;
      const r = await appCall("POST", "decisions/answer", {id, answer: b.getAttribute("data-a")});
      toast(r.text || "Noted."); return appLoad("decisions");
    }
    if (what === "rsub") { rsub = b.getAttribute("data-s"); render(); return appLoad("report/" + rsub); }
    if (what === "set") {
      const it = itemOf(id), raw = b.getAttribute("data-v");
      const v = it && ["flag", "bool", "member"].includes(it.kind) ? raw === "1" : raw;
      return setValue(id, v);
    }
    if (what === "fix") {                 // APP1: the one-tap 'raise the ceiling too' under a refusal
      const f = SFIX[id]; if (!f) return;
      return setValue(id, f.want, {id: f.id, value: f.value});
    }
    if (what === "day") {
      const it = itemOf(id); const s = DAYSEL[id] || new Set((it && it.value) || []); const d = +b.getAttribute("data-d");
      if (s.has(d)) s.delete(d); else s.add(d); DAYSEL[id] = s; return render();
    }
    if (what === "save") {
      const it = itemOf(id); if (!it) return;
      if (it.kind === "days") return setValue(id, [...(DAYSEL[id] || new Set(it.value || []))].sort());
      const inp = document.getElementById("in-" + id); if (!inp) return;
      const raw = String(inp.value || "").trim();      // APP1: an empty box used to save as 0 (Number(""))
      if (!raw) { SERR[id] = it.kind === "time" ? "Enter a time like 08:00." : "Enter a number."; DRAFT[id] = "";
        bhSay("Not saved. " + SERR[id]); return render(); }
      const more = unsaved(id);             // other boxes typed in: one Save tap is expected to keep them too
      const also = more.length && await askYes(`You also changed ${more.map(([i, v]) => `${i.label} to ${v}`).join(", ")}. Save ${more.length > 1 ? "those" : "that"} too?`);
      if (also) return saveDrafts([[it, raw], ...more]);
      return setValue(id, raw);
    }
    if (what === "saveall") return saveDrafts(unsaved());
    if (what === "vupload") {
      const f = document.getElementById("vfile"); const file = f && f.files && f.files[0];
      if (!file) return bhSay("Choose the xlsx or csv file first.");
      const data = await new Promise((res, rej) => { const r = new FileReader(); r.onload = () => res(String(r.result).split(",")[1] || "");
        r.onerror = () => rej(new Error("The file couldn't be read.")); r.readAsDataURL(file); });
      b.disabled = true; const r = await appCall("POST", "voice/upload", {name: file.name, data}); b.disabled = false;
      toast(r.text || "Imported."); return appLoad("voice");
    }
    if (what === "vkchoice") { KDRAFT[id] = b.getAttribute("data-v"); return render(); }
    if (what === "vkgen") { if (KGEN.has(id)) KGEN.delete(id); else KGEN.add(id); return render(); }
    if (what === "vkeys") {
      document.querySelectorAll("[data-vkey]").forEach(i => { KDRAFT[i.getAttribute("data-vkey")] = i.value; });
      const values = {};
      for (const [k, v] of Object.entries(KDRAFT)) if (String(v).trim() !== "") values[k] = String(v).trim();
      if (!Object.keys(values).length && !KGEN.size) return bhSay("Type a key first (an empty box keeps what's saved).");
      b.disabled = true;
      const r = await appCall("POST", "voice/keys", {values, generate: [...KGEN]});
      b.disabled = false;
      for (const k of Object.keys(KDRAFT)) delete KDRAFT[k];
      KGEN.clear();
      if (A.voice && r.keys) A.voice.keys = r.keys;
      toast(r.text || "Saved."); return render();
    }
    if (what === "vtest") {
      if (b.getAttribute("data-ask") && !(await askYes("Ring your test number now?"))) return;
      b.disabled = true; const r = await appCall("POST", "voice/test_call", {}); b.disabled = false;
      toast(r.text || r.error || "Done."); return appLoad("voice");
    }
    if (what === "vmark") {
      await appCall("POST", "voice/mark", {id: +id, what: b.getAttribute("data-w"), value: b.getAttribute("data-v") === "1"});
      return appLoad("voice");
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
  if (s && ["warm", "replies", "regs", "tenders"].includes(s)) lsub = s;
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
