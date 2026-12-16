"""The dashboard page (one HTML file + one JS file, served by server.py). No data is in the page: it asks
/api/dashboard with Telegram's signed initData, and the server answers only for the bot's owner."""

HTML = """<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="robots" content="noindex,nofollow">
<title>ConstFix Leads</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
:root{--fb-bg:#fff;--fb-fg:#1b1b1b;--fb-hint:#7a7a7a;--fb-card:#f2f2f4;--fb-link:#2481cc;--fb-btn:#2481cc}
@media (prefers-color-scheme: dark){:root{--fb-bg:#17212b;--fb-fg:#f5f5f5;--fb-hint:#8b9aab;--fb-card:#232e3c;
--fb-link:#6ab3f3;--fb-btn:#5288c1}}
:root{--bg:var(--tg-theme-bg-color,var(--fb-bg));--fg:var(--tg-theme-text-color,var(--fb-fg));--hint:var(--tg-theme-hint-color,var(--fb-hint));
--card:var(--tg-theme-secondary-bg-color,var(--fb-card));--link:var(--tg-theme-link-color,var(--fb-link));--btn:var(--tg-theme-button-color,var(--fb-btn));
--btnt:var(--tg-theme-button-text-color,#fff);--good:#2e9e5b;--bad:#d64545;--warn:#d68a1e;--rot:#8c6bd6}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.35 -apple-system,system-ui,Segoe UI,Roboto,Arial,sans-serif;
padding:0 0 calc(24px + env(safe-area-inset-bottom))}
header{position:sticky;top:0;background:var(--bg);z-index:2;padding:10px 12px 0}
h1{font-size:17px;margin:0 0 6px;display:flex;justify-content:space-between;align-items:center}
h1 small{font-weight:400;color:var(--hint);font-size:12px}
.tabs{display:flex;gap:6px;overflow-x:auto;padding:2px 0 8px;scrollbar-width:none;scroll-snap-type:x proximity;
-webkit-overflow-scrolling:touch;overscroll-behavior-x:contain;
-webkit-mask-image:linear-gradient(90deg,#000 92%,transparent);mask-image:linear-gradient(90deg,#000 92%,transparent)}
.tabs::-webkit-scrollbar{display:none}
.tabs button{border:0;border-radius:18px;padding:0 14px;min-height:38px;background:var(--card);color:var(--fg);font-size:14px;
white-space:nowrap;scroll-snap-align:start;flex:0 0 auto}
.tabs button.on{background:var(--btn);color:var(--btnt)}
main{padding:0 12px}.card{background:var(--card);border-radius:12px;padding:12px;margin:10px 0}
.card h2{font-size:13px;text-transform:uppercase;letter-spacing:.04em;color:var(--hint);margin:0 0 8px;font-weight:600}
.big{font-size:34px;font-weight:750;line-height:1.1;font-variant-numeric:tabular-nums;letter-spacing:-.5px}
.num{font-variant-numeric:tabular-nums}button,.pbtn,summary{min-height:40px;touch-action:manipulation}
a{display:inline-block;padding:2px 0}.row span:last-child{font-variant-numeric:tabular-nums}.sub{color:var(--hint);font-size:13px}
.row{display:flex;justify-content:space-between;gap:8px;padding:5px 0;border-bottom:1px solid rgba(127,127,127,.15)}
.row:last-child{border-bottom:0}.row span:last-child{font-weight:600;text-align:right}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:8px}.grid .card{margin:0}
.bar{height:10px;border-radius:5px;background:rgba(127,127,127,.2);overflow:hidden;display:flex}
.bar i{display:block;height:100%}.new{background:var(--btn)}.rot{background:var(--rot)}
.pill{display:inline-block;border-radius:10px;padding:1px 8px;font-size:12px;font-weight:600;color:#fff}
.inbox{background:var(--good)}.spam{background:var(--bad)}.missing,.error{background:var(--warn)}.pending{background:#999}
.banner{border-radius:10px;padding:9px 12px;margin:8px 0;font-weight:600;font-size:14px}
.dry{background:rgba(255,193,7,.22);color:var(--fg);border:1px solid rgba(255,193,7,.6)}
.stopb{background:rgba(214,69,69,.18);color:var(--fg);border:1px solid rgba(214,69,69,.55)}
.stage{display:inline-flex;flex-direction:column;align-items:center;min-width:64px;padding:6px 4px;border-radius:10px;
background:rgba(127,127,127,.12)}.stage b{font-size:22px;font-variant-numeric:tabular-nums}.stage span{font-size:11px;color:var(--hint)}
.stages{display:flex;gap:6px;overflow-x:auto;padding-bottom:4px}.urgent{color:var(--bad);font-weight:600}
.lead{padding:8px 0;border-bottom:1px solid rgba(127,127,127,.15)}.lead:last-child{border:0}
.lead b{display:block}.lead p{margin:3px 0 0;font-size:13px;color:var(--fg);opacity:.85}
a{color:var(--link);text-decoration:none}.err{color:var(--bad)}
table{width:100%;border-collapse:collapse;font-size:13px}td,th{padding:5px 4px;text-align:right}td:first-child,th:first-child{text-align:left}
th{color:var(--hint);font-weight:600}td{vertical-align:top}tr+tr td{border-top:1px solid rgba(127,127,127,.15)}
.seg{display:flex;gap:6px;margin:0 0 8px}.seg button{flex:1;border:0;border-radius:8px;padding:6px;background:rgba(127,127,127,.15);color:var(--fg)}
.seg button.on{background:var(--btn);color:var(--btnt)}
svg text{fill:var(--hint);font-size:9px}
#msg{padding:30px 16px;text-align:center;color:var(--hint)}
.strip{display:flex;flex-wrap:wrap;gap:4px 10px;font-size:12px;color:var(--hint);margin:6px 0 2px}
.strip b{color:var(--fg);font-weight:600}.dot{display:inline-block;width:8px;height:8px;border-radius:4px;margin-right:4px}
.fl{display:flex;justify-content:space-between;align-items:center;gap:8px;padding:7px 0;border-bottom:1px solid rgba(127,127,127,.15)}
.fl:last-child{border:0}.fl .t{color:var(--hint);font-size:12px;min-width:74px}.fl .n{flex:1;min-width:0}
.fl .n b{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pbtn{border:0;border-radius:10px;padding:8px 14px;font-weight:600;background:var(--btn);color:var(--btnt);font-size:12px}
.sent{background:var(--good)}.unconfirmed{background:var(--warn)}.failed{background:var(--bad)}.dryp{background:#999}
.tw{overflow-x:auto;margin:0 -4px}.tw table{font-size:12px;min-width:340px}.tw td,.tw th{padding:4px 3px}
.search{width:100%;padding:10px 12px;font-size:16px;border-radius:10px;border:1px solid rgba(127,127,127,.35);
background:var(--bg);color:var(--fg);margin:10px 0 2px}
details{margin:4px 0}summary{cursor:pointer;font-size:13px}pre{white-space:pre-wrap;font-size:13px;line-height:1.4;font-family:inherit;margin:6px 0;
background:var(--bg);padding:8px;border-radius:8px}.grey{opacity:.45}
.feed{list-style:none;margin:0;padding:0}.feed li{display:flex;gap:8px;align-items:flex-start;padding:8px 0;
border-bottom:1px solid rgba(127,127,127,.15);min-height:44px}.feed li:last-child{border:0}
.feed .tm{font-size:12px;color:var(--hint);min-width:44px;padding-top:2px;font-variant-numeric:tabular-nums}
.feed .ic{font-size:18px;width:24px;text-align:center}.feed .tx{flex:1;min-width:0}.feed .tx b{display:block;font-weight:600}
.feed .tx a{font-weight:600}.counter{display:flex;align-items:baseline;gap:6px}.counter .big{font-size:44px}
.live-dot{display:inline-block;width:9px;height:9px;border-radius:5px;background:var(--good);margin-right:6px;
animation:pulse 1.6s infinite}@keyframes pulse{50%{opacity:.25}}
#ov{position:fixed;inset:0;background:rgba(0,0,0,.85);z-index:9;display:none;overflow:auto;padding:12px}
#ov img{width:100%;border-radius:8px;background:#fff}#ov button{position:sticky;top:0;float:right;margin-bottom:8px}
</style></head>
<body>
<header><h1>ConstFix Leads <small id="upd"></small></h1>
<nav class="tabs" id="tabs"></nav></header>
<main id="main"><div id="msg">Loading…</div></main>
<div id="ov"><button class="pbtn" id="ovx">Close</button><div id="ovb"></div></div>
<script src="/app.js"></script>
</body></html>
"""

JS = r"""
const tg = window.Telegram && window.Telegram.WebApp;
const TABS_REST = [["forms","Forms"],["inbox","Messages"],["reports","Reports"],["today","Today"],["quality","Lead quality"],["leads","Leads"],["find","Find a firm"],["spam","Deliverability"],["results","Success"],["pipeline","Pipeline"],
              ["rotation","Rotation"],["quotes","Quotes"],["kit","Reply kit"],["costs","Costs"],["settings","Settings"],["changes","What's new"]];
let LV = null, liveBusy = false, picked = false;
function tabsList() {
  const live = ["live", "Live"], open = LV && LV.counters && LV.counters.window_open;
  return open ? [live, ...TABS_REST] : [TABS_REST[0], live, ...TABS_REST.slice(1)];
}
let D = null, tab = "forms", win = "7d", fq = "", fres = null, ftimer = null;
const $ = s => document.querySelector(s);
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const row = (k, v) => `<div class="row"><span>${esc(k)}</span><span>${esc(v)}</span></div>`;
const card = (title, inner) => `<div class="card"><h2>${esc(title)}</h2>${inner}</div>`;
const pct = v => `${(+v || 0).toFixed(1)}%`;

function link(url, text) {
  if (!/^https?:\/\//.test(url || "")) return esc(text);
  return `<a href="#" data-url="${esc(url)}">${esc(text)}</a>`;
}
document.addEventListener("click", e => {
  const a = e.target.closest("a[data-url]"); if (!a) return; e.preventDefault();
  const u = a.getAttribute("data-url"); if (tg && tg.openLink) tg.openLink(u); else window.open(u, "_blank", "noopener");
});

function tabsBar() {
  $("#tabs").innerHTML = tabsList().map(([k, l]) => `<button data-t="${k}" class="${k === tab ? "on" : ""}">${l}</button>`).join("");
  document.querySelectorAll("#tabs button").forEach(b => b.onclick = () => { picked = true; tab = b.dataset.t; render(); window.scrollTo(0, 0);
    if (tab === "live") loadLive(); else if (APP_TABS.has(tab)) loadTab(tab); });
  const on = $("#tabs button.on"); if (on && on.scrollIntoView) on.scrollIntoView({block: "nearest", inline: "center"});
}

function banners() {
  const m = D.meta || {}; let h = "";
  if (m.dry_run) h += `<div class="banner dry">DRY RUN: nothing is really sent yet. Numbers show what would have gone out.</div>`;
  if (m.paused) h += `<div class="banner stopb">Bot is PAUSED (Settings → Sending).</div>`;
  if (m.forms_paused) h += `<div class="banner stopb">Contact forms are paused (Settings → Sending).</div>`;
  if (m.emails_paused) h += `<div class="banner stopb">Cold emails are paused (Settings → Sending).</div>`;
  return h;
}

function formsChart(days) {
  if (!days || !days.length) return "";
  const W = 320, H = 110, pad = 16, n = days.length, bw = (W - pad) / n - 4;
  const max = Math.max(10, ...days.map(d => d.new + d.rotation));
  let s = `<svg viewBox="0 0 ${W} ${H + 14}" width="100%" role="img" aria-label="Forms per day">`;
  days.forEach((d, i) => {
    const x = pad + i * ((W - pad) / n), hn = H * d.new / max, hr = H * d.rotation / max;
    s += `<rect x="${x}" y="${H - hn}" width="${bw}" height="${hn}" rx="2" class="new" style="fill:var(--btn)"><title>${esc(d.day)}: ${d.new} new</title></rect>`;
    s += `<rect x="${x}" y="${H - hn - hr}" width="${bw}" height="${hr}" rx="2" style="fill:var(--rot)"><title>${esc(d.day)}: ${d.rotation} rotation</title></rect>`;
    if (i % 2 === 0 || n <= 8) s += `<text x="${x + bw / 2}" y="${H + 11}" text-anchor="middle">${esc(d.dow)}</text>`;
  });
  const t = (D.today && D.today.forms && D.today.forms.target) || 0;
  if (t && t <= max) { const y = H - H * t / max; s += `<line x1="${pad}" x2="${W}" y1="${y}" y2="${y}" stroke="var(--good)" stroke-dasharray="3 3"/><text x="0" y="${y + 3}">${t}</text>`; }
  return s + "</svg>";
}

function timelineCard() {
  const L = D.timeline; if (!L || L.error || !(L.hours || []).length) return "";
  const W = 320, H = 90, pad = 18, n = L.hours.length, bw = (W - pad) / n - 3;
  const max = Math.max(L.need_per_hour * 1.3, ...L.hours.map(h => h.forms), ...L.hours.map(h => h.emails), 5);
  let s = `<svg viewBox="0 0 ${W} ${H + 14}" width="100%" role="img" aria-label="Forms per hour today">`;
  L.hours.forEach((h, i) => {
    const x = pad + i * ((W - pad) / n), hf = H * h.forms / max, he = H * h.emails / max;
    s += `<rect x="${x}" y="${H - hf}" width="${bw * 0.65}" height="${hf}" rx="2" style="fill:var(--btn)${h.now ? ";opacity:.75" : ""}"><title>${esc(h.h)}:00 ${h.forms} forms</title></rect>`;
    s += `<rect x="${x + bw * 0.68}" y="${H - he}" width="${bw * 0.3}" height="${he}" rx="1" style="fill:var(--good)"><title>${esc(h.h)}:00 ${h.emails} emails</title></rect>`;
    s += `<text x="${x + bw / 2}" y="${H + 11}" text-anchor="middle">${esc(h.h)}</text>`;
  });
  const y = H - H * L.need_per_hour / max;
  s += `<line x1="${pad}" x2="${W}" y1="${y}" y2="${y}" stroke="var(--warn)" stroke-dasharray="4 3"/><text x="0" y="${y + 3}">${Math.round(L.need_per_hour)}</text></svg>`;
  const pace = L.ahead >= 0 ? `<span style="color:var(--good)">${L.ahead} ahead of pace</span>` : `<span style="color:var(--bad)">${-L.ahead} behind pace</span>`;
  return card("Today hour by hour", s + `<div class="sub"><span style="color:var(--btn)">■</span> forms · <span style="color:var(--good)">■</span> emails · dashed line = ${L.need_per_hour}/hour needed for ${L.target} by ${L.end || '17:30'}</div>
    <div style="margin-top:6px">${L.done} accepted${L.sent != null && L.sent !== L.done ? ` (${L.sent} sent)` : ""}, ${L.expected_now} needed by now: ${pace}</div>`);
}

function vFind() {
  return `<input class="search" id="fq" type="search" placeholder="Firm name or web address (2+ letters)" value="${esc(fq)}" autocomplete="off">
    <div id="fres">${findResults()}</div>`;
}

function findResults() {
  if (fq.trim().length < 2) return `<div class="sub" style="margin:8px 2px">Type part of a firm's name or web address to see everything the bot did with it.</div>`;
  if (fres === null) return `<div class="sub" style="margin:8px 2px">Searching…</div>`;
  if (fres.error) return `<div class="err" style="margin:8px 2px">${esc(fres.error)}</div>`;
  if (!fres.results.length) return `<div class="sub" style="margin:8px 2px">No firm matches “${esc(fq)}”.</div>`;
  return fres.results.map(f => {
    let h = `<div class="sub">${esc(f.status)} · ${esc(f.channel || "no channel")} · ${esc(f.segment || "?")} · from ${esc(f.source)}</div>`;
    if (f.licence) h += `<div class="sub" style="margin:2px 0 4px">${esc(f.licence)}</div>`;
    if (f.reject_reason) h += row("Turned away", f.reject_reason);
    if (f.suppressed.length) h += row("Do not contact", f.suppressed.join("; "));
    h += row("Contact form", f.form_url ? "" : "none") + (f.form_url ? `<div style="margin:-4px 0 4px">${link(f.form_url, f.form_url)}</div>` : "");
    h += row("CAPTCHA", f.captcha) + (f.form_flags.length ? row("Form notes", f.form_flags.join(", ")) : "");
    h += row("Next rotation", f.next_rotation);
    if (f.fact) h += `<div class="sub" style="margin:4px 0">Fact: ${esc(f.fact)}</div>`;
    if (f.potential != null) h += `<div class="sub" style="margin:4px 0">Job potential: <b>${(+f.potential).toFixed(2)}</b>${f.potential_why ? " · " + esc(f.potential_why) : ""}</div>`;
    h += (f.history || []).map(x => row(`Before the bot: ${x.when}`, `${x.channel} ${x.what}`)).join("");
    h += (f.messages || []).map(m => `<details><summary>${esc(m.when)} · ${esc(m.channel)} ${esc(m.kind)} · <b>${esc(m.channel === "form" ? (STATE_WORD[m.state] || m.state) : m.state)}</b>${m.wording ? " · " + esc(m.wording) : ""}</summary>
        ${m.caption ? `<div class="sub">${esc(m.icon || "")} ${esc(m.caption)}</div>` : ""}${m.why && !m.caption ? `<div class="sub">${esc(m.why)}</div>` : ""}${m.subject && m.channel === "email" ? `<div class="sub">Subject: ${esc(m.subject)}</div>` : ""}
        <pre>${esc(m.text)}</pre>${m.proof ? proofBtn(m.id, m.tone, m.caption, m.full) : ""}</details>`).join("");
    h += (f.replies || []).map(r => `<div class="lead ${r.auto ? "grey" : ""}"><b>${esc(r.type)}${r.auto ? " (automatic)" : ""}</b><span class="sub">${esc(r.when)}</span><p>${esc(r.text)}</p></div>`).join("");
    h += (f.queue || []).map(x => row("Waiting for you", x.title)).join("");
    return card(f.name, `<div style="margin:-4px 0 6px">${link(f.site, f.domain || f.site)}</div>` + h);
  }).join("");
}

async function runFind() {
  const q = fq.trim(); if (q.length < 2) { fres = null; $("#fres").innerHTML = findResults(); return; }
  fres = null; $("#fres").innerHTML = findResults();
  try {
    const r = await fetch("/api/firm?q=" + encodeURIComponent(q), {headers: {"X-Telegram-Init-Data": tg.initData}, cache: "no-store"});
    const j = await r.json(); if (q !== fq.trim()) return;
    fres = r.ok ? j : {error: j.error || "Search failed"};
  } catch (e) { fres = {error: "Can't reach the bot right now."}; }
  if (tab === "find") $("#fres").innerHTML = findResults();
}
document.addEventListener("input", e => {
  if (e.target.id !== "fq") return; fq = e.target.value; clearTimeout(ftimer); ftimer = setTimeout(runFind, 350);
});

function vToday() {
  const t = D.today; if (!t || t.error) return timelineCard() + card("Today", `<span class="err">${esc(t && t.error)}</span>`);
  const f = t.forms, pn = Math.min(100, 100 * f.new / Math.max(1, f.target)), pr = Math.min(100 - pn, 100 * f.rotation / Math.max(1, f.target));
  let h = timelineCard() + card(D.meta && D.meta.dry_run ? "Contact forms today (dry run)" : "Contact forms today",
    `<div class="big">${f.accepted ?? f.total} <span class="sub">of ${f.cap ?? f.target} accepted${f.accepted != null && f.total !== f.accepted ? ` · ${f.total} sent in all` : ""}</span></div>
     <div class="bar" style="margin:8px 0"><i class="new" style="width:${pn}%"></i><i class="rot" style="width:${pr}%"></i></div>
     <div class="sub"><span style="color:var(--btn)">■</span> ${f.new} new firms &nbsp; <span style="color:var(--rot)">■</span> ${f.rotation} 2-week rotation &nbsp; ✗ ${f.failed} failed${f.halved ? " &nbsp; ⚠ cap halved today (complaint)" : ""}</div>`);
  h += `<div class="grid">` + card("Emails (sales@)", `<div class="big">${t.emails.sent}</div><div class="sub">cap today ${t.emails.cap}</div>`)
     + card("Replies today", `<div class="big">${t.replies.total}</div><div class="sub">✅ ${t.approvals} approved us</div>`) + `</div>`;
  h += card("Last 14 days: forms", formsChart(D.forms_by_day));
  let r = (t.replies.by_type || []).map(x => row(x.type, x.n)).join("") || `<div class="sub">No replies yet today.</div>`;
  r += row("Asked us to stop", t.stops) + row("Complaints", t.complaints);
  return h + card("Replies by type", r);
}

function warmCard() {
  const W = D.warm; if (!W) return "";
  if (W.error) return card("Warm leads", `<span class="err">${esc(W.error)}</span>`);
  if (!W.total && !(W.actions || []).length) return card("Warm leads", `<div class="sub">No real replies yet. Firms that answer appear here until they approve us.</div>`);
  const st = `<div class="stages">${(W.stages || []).filter(x => x.n || ["waiting_on_us", "onboarding", "approved"].includes(x.stage))
    .map(x => `<div class="stage"><b>${+x.n}</b><span>${esc(x.label)}</span></div>`).join("")}</div>`;
  const old = W.oldest_on_us ? `<div style="margin:8px 0" class="urgent">Oldest waiting on you: ${esc(W.oldest_on_us.firm)} (${esc(W.oldest_on_us.wait)})</div>` : "";
  const extra = (W.won_this_week != null || W.urgent != null) ? `<div class="sub" style="margin:4px 0">${W.won_this_week != null ? `✅ ${+W.won_this_week} approved us this week` : ""}${W.urgent ? ` · ⏰ ${+W.urgent} waiting over a day on you` : ""}</div>` : "";
  const acts = (W.actions || []).map(a => `<div class="lead"><b class="${a.urgent ? "urgent" : ""}">${esc(a.firm)}</b>
      <span class="sub">${esc(a.stage)}${a.wait ? " · " + esc(a.wait) : ""}</span><p>Next: ${esc(a.next)}</p></div>`).join("");
  return card("Warm leads", st + extra + old + acts);
}

function tendersCard() {
  const T = D.tenders; if (!T) return "";
  if (T.error) return card("Tenders & portals", `<span class="err">${esc(T.error)}</span>`);
  let h = `<div class="grid">` + card("Open tenders", `<div class="big">${+T.tenders_open}</div><div class="sub">${(T.closing_this_week || []).length} close this week</div>`)
        + card("Portals to join", `<div class="big">${+T.portals_open}</div><div class="sub">done in 30 days: ${+T.done_30d.portals}</div>`) + `</div>`;
  const cl = (T.closing_this_week || []).map(t => `<div class="lead"><b>${link(t.url, t.title)}</b>
      <span class="${t.days_left <= 3 ? "urgent" : "sub"}">closes ${esc(t.deadline)} (${t.days_left} day${t.days_left === 1 ? "" : "s"})</span></div>`).join("");
  if (cl) h += card("Tender deadlines this week", cl);
  const other = (T.tenders || []).filter(t => !(t.days_left != null && t.days_left <= 7)).slice(0, 5)
      .map(t => `<div class="lead"><b>${link(t.url, t.title)}</b><span class="sub">${t.deadline ? "closes " + esc(t.deadline) : "deadline not stated"}</span></div>`).join("");
  if (other) h += card("Other open tenders", other);
  const po = (T.portals || []).map(x => `<div class="lead"><b>${link(x.url, x.title)}${x.paid ? " · PAID" : ""}</b><p>${esc(x.note)}</p>${x.sheet
      ? `<details><summary>📋 Copy-ready answers for this portal</summary><pre>${esc(x.sheet)}</pre><button class="pbtn" data-copy="1">Copy</button></details>` : ""}</div>`).join("");
  if (po) h += card("Supplier portals to register on", po);
  return h;
}

function registrationsCard() {
  const R = D.registrations; if (!R) return "";
  if (R.error) return card("Supplier registrations", `<span class="err">${esc(R.error)}</span>`);
  const c = R.counts || {}, sent = (c.sent || 0) + (c.unconfirmed || 0), wait = (c.waiting_ray || 0) + (c.prepared || 0);
  let h = `<div class="grid">` + card("Sent by the bot", `<div class="big">${+sent}</div><div class="sub">supplier forms</div>`)
        + card("Waiting for you", `<div class="big">${+wait}</div><div class="sub">${+(c.found || 0)} found, not started</div>`) + `</div>`;
  const pl = R.profile_left || [];
  h += card("Company profile", pl.length ? `<div class="sub">${pl.length} of ${+R.profile_total} questions left. Send /profile to the bot to answer them (once).</div>`
      + pl.slice(0, 4).map(q => `<div class="sub">• ${esc(q)}</div>`).join("")
      : `<div class="sub">All answered. Forms use it automatically. Bank details, UTR and passwords are never stored: you type those yourself.</div>`);
  const w = (R.waiting || []).map(x => `<div class="lead"><b>${link(x.url, x.firm)}</b><span class="sub">#${+x.id} ${esc(x.why)}</span>${(x.left || []).length
      ? `<p>You fill: ${(x.left || []).map(esc).join(", ")}</p>` : ""}</div>`).join("");
  if (w) h += card("Supplier forms waiting for you", w + `<div class="sub">Done one? Send /reg_done &lt;#&gt; to the bot.</div>`);
  const s = (R.sent || []).map(x => `<div class="lead"><b>${esc(x.firm)}</b><span class="sub">${x.confirmed ? "✅" : "🟡 no thank-you"} ${esc(x.when)}</span></div>`).join("");
  if (s) h += card("Supplier forms sent", s);
  return h;
}

function byHandCard() {
  const H = D.byhand; if (!H || H.error || !(H.items || []).length) return "";
  const items = H.items.map(x => `<div class="lead" id="bh${+x.id}"><b>${link(x.url, x.firm)}</b>
      <div class="sub">Why the bot couldn't: ${esc(x.why)}${(x.emails || []).length ? ` · their address: ${esc(x.emails.join(", "))}` : ""}</div>
      <textarea readonly rows="5" style="width:100%;margin:6px 0" id="bhm${+x.id}">${esc(x.message)}</textarea>
      <button data-bh="copy" data-id="${+x.id}">📋 Copy message</button> <button data-bh="sent" data-id="${+x.id}">✅ Sent</button>
      <button data-bh="skip" data-id="${+x.id}">✖ Skip</button></div>`).join("");
  return card(`📮 Send by hand (${H.items.length} today · ${H.waiting} waiting)`, items +
    `<div class="sub">The bot can't send these (their firewall or their own email). Open the link, paste the message, send it, then tap Sent. Best firms first, at most ${+H.cap} a day.</div>`);
}

function bhCopy(id) {
  const t = $("#bhm" + id); if (!t) return;
  (navigator.clipboard ? navigator.clipboard.writeText(t.value) : Promise.reject()).catch(() => { t.select(); document.execCommand("copy"); });
}

document.addEventListener("click", e => {       // inline handlers are blocked by the page's CSP
  const b = e.target.closest("button[data-bh]"); if (!b) return;
  const id = +b.getAttribute("data-id"), what = b.getAttribute("data-bh");
  if (what === "copy") bhCopy(id); else bhDone(id, what === "sent");
});

function bhSay(m) {        // APP1: Telegram refuses a 2nd popup while one is open (or on old apps): never lose the message
  try { if (tg && tg.showAlert) return tg.showAlert(String(m)); } catch (e) {}
  try { alert(m); } catch (e) {}
}

async function bhDone(id, sent) {
  try {
    const r = await fetch("/api/assist/byhand_done", {method: "POST", cache: "no-store",
      headers: {"X-Telegram-Init-Data": tg.initData, "Content-Type": "application/json"}, body: JSON.stringify({id, sent})});
    const j = await r.json();
    if (r.ok && j.ok) { const e = $("#bh" + id); if (e) e.remove(); } else bhSay(j.error || "Didn't work. Try again.");
  } catch (e) { bhSay("Didn't work. Try again."); }
}

function blockersCard() {
  const B = D.blockers; if (!B) return "";
  if (B.error) return card("What's stopping forms", `<span class="err">${esc(B.error)}</span>`);
  const F = B.filtered_line ? `<div class="sub" style="margin-top:6px">🧹 ${esc(B.filtered_line)}</div>` : "";
  const fx = (B.fixed || []).length ? `<div class="sub" style="margin-top:8px"><b>No longer blocking</b> (answered now):</div>` +
    B.fixed.map(x => `<div class="sub">✓ ${esc(x.label)} – ${esc(x.hint)} (${+x.week} this week before the fix)</div>`).join("") : "";
  const sk = (B.skipped || []).length ? `<div class="sub" style="margin-top:8px"><b>Skipped on purpose</b> (not tried, not a failure):</div>` +
    B.skipped.map(x => `<div class="sub">– skipped: ${esc(x.label)} – ${esc(x.hint)} (${+x.day} today, ${+x.week} this week)</div>`).join("") : "";
  const fw = B.firewall_line ? `<div class="sub" style="margin-top:6px">🧱 ${esc(B.firewall_line)}</div>` : "";
  if (!(B.rows || []).length) return card("What's stopping forms", `<div class="sub">Nothing blocked forms in the last 7 days.</div>` + fx + sk + fw + F);
  const r = `<table><tr><th>Still blocking</th><th>Today</th><th>Week</th></tr>` + B.rows.map(x =>
    `<tr><td><b>${esc(x.label)}</b><div class="sub">${esc(x.hint)}</div></td><td class="num">${+x.day}</td><td class="num">${+x.week}</td></tr>`).join("") + `</table>`;
  return card("What's stopping forms", r + fw + fx + sk + `<div class="sub" style="margin-top:6px">Forms tried: ${+B.attempted_day} today, ${+B.attempted_week} this week.</div>` + F);
}

function vLeads() {
  const L = D.leads; if (!L || L.error) return warmCard() + tendersCard() + card("Leads", `<span class="err">${esc(L && L.error)}</span>`);
  const rep = (L.replies || []).map(x => `<div class="lead"><b>${esc(x.type)}: ${esc(x.firm)}</b>
      <span class="sub">${esc(x.when)}${x.handled ? " · handled" : ""}</span><p>${esc(x.text)}</p></div>`).join("")
      || `<div class="sub">No replies yet.</div>`;
  const kinds = {captcha_form: "CAPTCHA form (fill by hand)", tickbox_form: "Tick-box form", complaint: "Complaint",
                 form_by_hand: "📮 Send by hand (Forms tab)",
                 portal: "Supplier portal", idea: "Idea",
                 prospect: "Prospects to OK", tender: "Tender", draft: "Draft reply"};
  const q = (L.queue || []).map(x => `<div class="lead"><b>${esc(kinds[x.kind] || x.kind)}</b>
      <span class="sub">${esc(x.when)}</span><p>${link(x.url, x.title)}</p></div>`).join("") || `<div class="sub">Nothing waiting for you.</div>`;
  const cnt = Object.entries(L.queue_counts || {}).map(([k, v]) => `${esc(kinds[k] || k)}: ${v}`).join(" · ");
  return warmCard() + tendersCard() + registrationsCard() + card("Latest replies", rep) + card(`Waiting for you${cnt ? " (" + cnt + ")" : ""}`, q);
}

function placementChart(days) {
  if (!days || !days.length) return "";
  const W = 320, H = 70, pad = 4, n = days.length, bw = (W - pad) / n - 4;
  const max = Math.max(2, ...days.map(d => d.inbox + d.spam + d.other));
  let s = `<svg viewBox="0 0 ${W} ${H + 14}" width="100%" role="img" aria-label="Spam checks per day">`;
  days.forEach((d, i) => {
    const x = pad + i * ((W - pad) / n); let y = H;
    for (const [k, col] of [["inbox", "var(--good)"], ["spam", "var(--bad)"], ["other", "#999"]]) {
      const h = H * d[k] / max; y -= h;
      if (h > 0) s += `<rect x="${x}" y="${y}" width="${bw}" height="${h}" rx="2" style="fill:${col}"><title>${esc(d.day)}: ${d[k]} ${k}</title></rect>`;
    }
    if (i % 2 === 0) s += `<text x="${x + bw / 2}" y="${H + 11}" text-anchor="middle">${esc(d.dow)}</text>`;
  });
  return s + "</svg>";
}

function vDeliv() {
  const V = D.deliverability; if (!V || V.error) return card("Deliverability", `<span class="err">${esc(V && V.error)}</span>`);
  const mark = {ok: "✅", warn: "⚠️", bad: "❌", unknown: "❔"};
  let inner = "";
  if (!V.checked) inner = `<div class="sub">The daily DNS check runs at 07:15. No result yet.</div>`;
  else {
    inner = `<div class="sub" style="margin-bottom:6px">${esc(V.domain)} · checked ${esc(V.checked)}</div>`;
    inner += (V.checks || []).map(c => `<div class="row"><span>${mark[c.status] || "❔"} ${esc(c.name)}</span><span style="font-weight:400">${esc(c.note)}</span></div>`).join("");
    const groups = {};
    (V.blocklists || []).forEach(b => { (groups[b.target] = groups[b.target] || []).push(b); });
    inner += Object.entries(groups).map(([t, bs]) => `<div class="row"><span>Blocklists: ${esc(t)}</span><span>${bs.map(b =>
      `<span class="pill ${b.result === "clean" ? "inbox" : b.result === "listed" ? "spam" : "pending"}" title="${esc(b.name)}">${esc(b.name)}: ${esc(b.result)}</span>`).join(" ")}</span></div>`).join("");
    const fixes = (V.problems || []).filter(p => p.fix).map(p => `<div class="lead"><b>${esc(p.text)}</b><p>Fix: ${esc(p.fix)}</p></div>`).join("");
    if (fixes) inner += `<div style="margin-top:8px">${fixes}</div>`;
  }
  inner += `<div style="margin-top:10px" class="sub">Spam checks, last 14 days: ${V.inbox_14d} inbox · ${V.spam_14d} spam</div>` + placementChart(V.days);
  return card("Deliverability", inner);
}

function vSpam() {
  const S = D.spam; if (!S || S.error) return vDeliv() + card("Spam check", `<span class="err">${esc(S && S.error)}</span>`);
  let h = vDeliv() + (S.mailboxes || []).map(m => card(m.mailbox,
      `<div style="margin-bottom:6px">Last test: <span class="pill ${esc(m.last_result)}">${esc(m.last_result)}</span> <span class="sub">${esc(m.last_at)}</span></div>
       ${row("Landed in inbox (14 days)", m.inbox)}${row("Landed in spam", m.spam)}${row("Missing", m.missing)}
       ${row("Sending", m.state === "active" ? "on" : m.state + (m.state_reason ? " – " + m.state_reason : ""))}`)).join("");
  if (!(S.mailboxes || []).length) h += card("Spam check", `<div class="sub">No spam-check tests yet. Send /spamcheck in the chat.</div>`);
  const t = (S.tests || []).map(x => `<tr><td>${esc(x.sent)}</td><td>${esc(x.seed)}</td><td><span class="pill ${esc(x.result)}">${esc(x.result)}</span></td></tr>`).join("");
  return h + (t ? card("Latest tests", `<table><tr><th>Sent</th><th>Test inbox</th><th>Result</th></tr>${t}</table>`) : "");
}

function funnelRows(o) {
  return row("Firms contacted", o.contacted) + row("Replied", `${o.replied} (${pct(o.reply_rate)})`)
       + row("Interested / jobs", `${o.positive} (${pct(o.positive_rate)})`) + row("Approved us", `${o.approved} (${pct(o.approved_rate)})`);
}

function vResults() {
  const S = D.success; if (!S || S.error) return card("Success", `<span class="err">${esc(S && S.error)}</span>`);
  const w = S[win] || {channels: {}, segments: []};
  let h = `<div class="seg">${["7d", "30d"].map(k => `<button data-w="${k}" class="${k === win ? "on" : ""}">Last ${k === "7d" ? "7" : "30"} days</button>`).join("")}</div>`;
  h += card("Contact forms", funnelRows(w.channels.form || {})) + card("Emails", funnelRows(w.channels.email || {}));
  const seg = (w.segments || []).map(s => `<tr><td>${esc(s.segment)}</td><td>${s.contacted}</td><td>${pct(s.reply_rate)}</td><td>${pct(s.positive_rate)}</td><td>${s.approved}</td></tr>`).join("");
  if (seg) h += card("By type of firm", `<table><tr><th>Type</th><th>Sent</th><th>Reply</th><th>Interested</th><th>Approved</th></tr>${seg}</table>`);
  const ab = (S.subjects || []).map(s => `<tr><td>${esc(s.variant)}</td><td>${s.sent}</td><td>${pct(s.reply_rate)}</td><td>${pct(s.positive_rate)}</td></tr>`).join("");
  if (ab) h += card("Email subject test (30 days)", `<table><tr><th>Subject</th><th>Sent</th><th>Reply</th><th>Interested</th></tr>${ab}</table>`);
  return h;
}

function vPipeline() {
  const P = D.pipeline; if (!P || P.error) return card("Pipeline", `<span class="err">${esc(P && P.error)}</span>`);
  const s = P.by_status || {};
  let h = `<div class="grid">` + card("Ready for forms", `<div class="big">${P.ready_forms}</div>`)
        + card("Ready for email", `<div class="big">${P.ready_email}</div>`) + `</div>`;
  h += card("All firms", row("Found today", P.found_today) + row("Waiting to be checked", (s.found || 0) + (s.checking || 0))
        + row("Checked OK", s.verified || 0) + row("Contacted", s.contacted || 0) + row("Replied", s.replied || 0)
        + row("Approved us", s.approved || 0) + row("Turned away", s.rejected || 0) + row("Do not contact", s.dnc || 0));
  const rr = (P.reject_reasons || []).map(x => row(x.reason, x.n)).join("");
  if (rr) h += card("Why firms were turned away (7 days)", rr);
  const so = (P.sources_7d || []).map(x => row(x.source, x.n)).join("");
  if (so) h += card("Where new firms came from (7 days)", so);
  return h;
}

function vRotation() {
  const R = D.rotation; if (!R || R.error) return card("Rotation", `<span class="err">${esc(R && R.error)}</span>`);
  return card(`2-week form rotation (every ${R.days} days)`, row("Due now", R.due_today) + row("Due tomorrow", R.due_tomorrow)
      + row("Sent today", R.sent_today) + row("Waiting (sent recently)", R.waiting))
    + card("Crossed off", row("Approved us", R.crossed_off.approved) + row("Asked to stop / complained", R.crossed_off.dnc)
      + row("Replied (your conversation now)", R.crossed_off.replied))
    + card("Your 8–10 Dec forms", row("Loaded into the rotation", R.past_forms.imported) + row("Checked so far", R.past_forms.checked));
}

function vCosts() {
  const C = D.costs; if (!C || C.error) return card("Costs", `<span class="err">${esc(C && C.error)}</span>`);
  const b = Math.min(100, 100 * C.brave_used / Math.max(1, C.brave_free)), a = Math.min(100, 100 * C.ai_usd / Math.max(0.01, C.ai_cap_usd));
  return card("Free web searches (Brave) this month", `<div class="big">${C.brave_left} <span class="sub">left of ${C.brave_free}</span></div>
      <div class="bar" style="margin:8px 0"><i class="new" style="width:${b}%"></i></div><div class="sub">${C.brave_today} used today</div>`)
    + card("AI this month", `<div class="big">$${(+C.ai_usd).toFixed(2)} <span class="sub">of $${(+C.ai_cap_usd).toFixed(2)} cap</span></div>
      <div class="bar" style="margin:8px 0"><i class="${a > 90 ? "spam" : "new"}" style="width:${a}%"></i></div>`)
    + card("Paid data", row("Spent this month", "$" + (+C.paid_usd).toFixed(2)) + row("Budget", "$" + (+C.paid_cap_usd).toFixed(2) + (C.paid_cap_usd ? "" : " (free mode)")));
}

function ago(m) { return m == null ? "?" : m < 1 ? "now" : m < 60 ? `${m}m` : m < 1440 ? `${Math.floor(m / 60)}h` : `${Math.floor(m / 1440)}d`; }

function healthStrip() {
  const H = D.health; if (!H || H.error) return "";
  const jobs = Object.fromEntries((H.jobs || []).map(j => [j.job, j.mins_ago]));
  const lane = (label, names) => { const m = Math.min(...names.map(n => jobs[n] ?? 1e9)); const ok = m < 30;
    return `<span><i class="dot" style="background:${ok ? "var(--good)" : "var(--warn)"}"></i>${label} <b>${m >= 1e9 ? "never" : ago(m)}</b></span>`; };
  return `<div class="strip">${lane("Bot", ["send", "replies", "placement"])}${lane("Finding", ["discovery", "check"])}${lane("Forms", ["forms"])}
    <span>Errors 24h <b style="color:${H.failed_24h ? "var(--bad)" : "inherit"}">${H.failed_24h}</b></span>
    ${H.disk_used_pct != null ? `<span>Disk <b>${H.disk_used_pct}%</b></span>` : ""}${H.db_mb != null ? `<span>DB <b>${H.db_mb} MB</b></span>` : ""}
    ${H.version && (H.version.deployed || H.version.version !== "unknown") ? `<span>${H.version.version === "unknown" ? "Updated" : `Version <b>${esc(H.version.version)}</b> ·`}${H.version.deployed ? " " + esc(H.version.deployed) : ""}</span>` : ""}</div>`;
}

function healthCard() {
  const H = D.health; if (!H || H.error) return "";
  const j = (H.jobs || []).map(x => row(x.job, ago(x.mins_ago) + " ago")).join("");
  const f = (H.failures || []).map(x => row(`${x.when} ${x.job}`, x.error)).join("") || `<div class="sub">No job errors in 24 hours.</div>`;
  return card("Health", j + (H.disk_free_gb != null ? row("Disk free", H.disk_free_gb + " GB") : "")) + card("Job errors (24 h)", f);
}

function trackingLine(t) {      // INV3: how each "accepted" was shown, and automatic replies kept apart from it
  if (!t || !t.sent) return "";
  const ab = t.accept_by || {}, a = t.ack || {};
  const how = [[ab.server, "form server"], [ab.email, "email"], [ab.redirect, "thank-you page"], [ab.page_text, "thank-you wording only"]]
    .filter(x => x[0]).map(x => `${x[0]} ${x[1]}`).join(" · ");
  return `<div class="sub">Shown by: ${esc(how || "–")}</div>
    <div class="sub">✉️ Auto-reply expected for ${+a.expected || 0} of ${+t.accepted || 0} accepted forms (received ${+a.received_when_expected || 0})${(a.received || 0) > (a.received_when_expected || 0) ? ` · ${(a.received || 0) - (a.received_when_expected || 0)} more from sites we didn't expect` : ""}${a.waiting ? ` · ${+a.waiting} still within 3 days` : ""}${a.delivery_failed ? ` · ${+a.delivery_failed} sites' own email broken` : ""}</div>
    <div class="sub">Judge the reply rate against the expected ones only: most contact forms just email the site owner, so silence from the rest is normal.</div>`;
}

function vForms() {
  const F = D.forms; if (!F || F.error) return card("Forms", `<span class="err">${esc(F && F.error)}</span>`);
  const T = Math.max(1, F.target), dry = D.meta && D.meta.dry_run;
  const w = v => Math.min(100, 100 * v / T);
  let h = healthStrip();
  h += card(dry ? "No-CAPTCHA forms today (dry run: filled, not sent)" : "No-CAPTCHA forms today",
    (F.counts === "attempts" || dry || F.tried == null
      ? `<div class="big">${F.done} <span class="sub">${F.counts === "attempts" ? `of ${F.target}` : `of ${F.target} accepted`}</span></div>`
      : `<div class="big">${F.tried} <span class="sub">submitted</span> · ${F.done} <span class="sub">of ${F.target} accepted by the site</span></div>`) + `
     <div class="bar" style="margin:8px 0;height:14px"><i class="sent" style="width:${w(dry ? F.dry_run : F.sent)}%"></i><i class="unconfirmed" style="width:${w(F.unconfirmed)}%"></i><i class="failed" style="width:${w(F.failed)}%"></i></div>
     <div class="sub">${dry ? `■ ${F.dry_run} filled` : `✅ ${F.sent} accepted by the site${F.by_email ? ` (✉️ ${F.by_email} also emailed us)` : ""}`} · 🟡 ${F.unconfirmed} no clear answer · ❌ ${F.failed} failed (bot's side)${F.failed_theirs ? ` · ↪ ${F.failed_theirs} their side (broken form / firewall / human check)` : ""}</div>
     ${F.halved ? `<div class="sub urgent">⚠ Today's target is halved to ${+F.target} after a complaint (normally ${+F.normal_target}).</div>` : ""}
     ${dry ? "" : `<div class="sub">Accepted = their form server, a thank-you page or an email from them said it went in. No clear answer = Send was pressed, the site said nothing.</div>`}
     ${dry ? "" : trackingLine(F.tracking)}`);
  h += `<div class="grid">` + card("Per hour", `<div class="big">${F.per_hour}</div><div class="sub">${F.last_hour} in the last hour</div>`)
     + card(`By ${esc(F.end_label || "17:30")}`, `<div class="big">${F.projected == null ? "–" : F.projected}</div><div class="sub">window ${esc(F.window)}</div>`) + `</div>`;
  h += card("CAPTCHA filter today", row("Forms found", F.forms_found) + row("Skipped (had a CAPTCHA)", F.captcha_skipped)
       + row("No-CAPTCHA share", F.no_captcha_rate == null ? "–" : F.no_captcha_rate + "%"));
  h += byHandCard() + blockersCard();
  const list = (F.recent || []).map(x => `<div class="fl"><span class="t">${esc(x.when)}</span>
      <span class="n"><b>${link(x.site, x.firm)}</b><span class="sub">${x.kind === "rotation" ? "2-week rotation" : "new firm"} · <span class="pill ${x.state === "dry run" ? "dryp" : esc(x.state)}">${esc(STATE_WORD[x.state] || x.state)}</span>${x.caption ? `<br>${esc(x.icon || "")} ${esc(x.caption)}` : ""}</span></span>
      ${x.proof ? proofBtn(x.id, x.tone, x.caption, x.full) : ""}</div>`).join("") || `<div class="sub">No forms yet today.</div>`;
  h += card("Last 20 forms", list);
  return h + messagesCard() + healthCard();
}

const SRC = {companies_house: "Companies House", osm: "OpenStreetMap", brave: "Web search", directories: "Directories",
  forms_used: "Your Dec forms", seed_prospects: "Your prospects", tenders: "Tenders", places: "Google Places", rates: "Council business rates", unknown: "Other"};
function messagesCard() {
  const M = D.messages; if (!M || M.error || !(M.groups || []).length) return "";
  const table = g => `<div class="tw"><table><tr><th>Wording</th><th>Sent</th><th>Auto-replies</th><th>Person replies</th><th>Interested / approved</th></tr>` +
    g.variants.map(v => `<tr><td>${v.favoured ? "★ " : ""}${esc(v.name)}</td><td>${v.sent}</td><td class="sub">${v.acks || 0}</td>` +
      (v.too_early ? `<td colspan="2" class="sub">too early (${v.sent}/${M.min_sends})</td>`
                   : `<td>${v.replied} (${pct(v.reply_rate)})</td><td>${v.positive} (${pct(v.positive_rate)})</td>`) + `</tr>`).join("")
    + `</table></div>`;
  const body = M.groups.map(g => g.folded
    ? `<details style="margin:8px 0 2px"><summary class="sub" style="font-weight:600">${esc(g.group)} · ${g.variants.length} versions</summary>${table(g)}</details>`
    : `<div class="sub" style="margin:8px 0 2px;font-weight:600">${esc(g.group)}${g.live === false ? " · switched off" : ""}</div>${table(g)}`).join("");
  return card("Messages: which wording gets replies", body + `<div class="sub" style="margin-top:6px">Auto-replies only prove the form arrived; person replies don't count them (or newsletters). ★ = sent more often because it does best.</div>`);
}

function qTable(rows) {
  if (!rows || !rows.length) return `<div class="sub">No firms found in this period.</div>`;
  return `<div class="tw"><table><tr><th></th><th>Found</th><th>OK</th><th>Form</th><th>Sent</th><th>Reply</th><th>Appr.</th></tr>` + rows.map(r =>
    `<tr><td>${esc(SRC[r.name] || r.name)}</td><td>${r.found}</td><td>${r.verified}<br><span class="sub">${pct(r.verified_pct)}</span></td>
     <td>${r.form}<br><span class="sub">${pct(r.form_pct)}</span></td><td>${r.sent}<br><span class="sub">${pct(r.sent_pct)}</span></td>
     <td>${r.replied}<br><span class="sub">${pct(r.replied_pct)}</span></td><td>${r.approved}</td></tr>`).join("") + `</table></div>`;
}

function vQuality() {
  const Q = D.quality; if (!Q || Q.error) return card("Lead quality", `<span class="err">${esc(Q && Q.error)}</span>`);
  const w = Q[win] || {};
  let h = `<div class="seg">${["7d", "30d"].map(k => `<button data-w="${k}" class="${k === win ? "on" : ""}">Last ${k === "7d" ? "7" : "30"} days</button>`).join("")}</div>`;
  h += `<div class="sub" style="margin:0 2px 4px">Found → checked OK → has a no-CAPTCHA form → form sent → replied → approved us. % = share of the step before.</div>`;
  const notes = (w.sources || []).map(r => (Q.source_notes || {})[r.name]).filter(Boolean);
  h += card("By source", qTable(w.sources) + notes.map(n => `<div class="sub" style="margin:4px 2px">${esc(n)}</div>`).join("")) + card("By type of firm", qTable(w.segments));
  const rr = (w.reject_reasons || []).map(x => row(x.reason, x.n)).join("");
  if (rr) h += card("Top reasons firms were turned away", rr);
  const best = Q.best || [];
  if (best.length) h += card("Best leads waiting (job potential)", best.map(x => `<div class="row"><span><b>${esc(x.name)}</b> <span class="sub">${esc(x.type)}</span><br><span class="sub">${esc(x.why || "no strong signals yet")}</span></span><span>${(+x.potential).toFixed(2)}</span></div>`).join("")
    + `<div class="sub">Judged on the lead itself: how much property it manages (its site, block companies registered care of it), whether it uses outside contractors (Fixflo, approved-contractor lists), activity, size and distance.</div>`);
  const ia = Q.inactive_today || {};
  if (ia.n) h += card(`Dropped as inactive or not a fit today: ${+ia.n}`, (ia.top || []).map(x => row(x.reason, x.n)).join("")
    + `<div class="sub">Dead or forgotten companies (Companies House overdue / strike-off / dormant, placeholder or old websites with no other sign of life), sites not in English, and firms that are really installers, trainers, home-care agencies or financial advisers.</div>`);
  return h;
}

const STATE_WORD = {sent: "confirmed", unconfirmed: "no thank-you", failed: "failed"};
const TONE = {good: "var(--good)", warn: "var(--warn)", bad: "var(--bad)"};
function proofBtn(id, tone, cap, full) {
  return `<button class="pbtn" data-shot="${+id}" data-tone="${esc(tone || "")}" data-cap="${esc(cap || "")}" data-full="${full ? 1 : 0}">Proof</button>`;
}
async function showShot(id, tone, cap, full, whole) {
  const ov = $("#ov"), b = $("#ovb"); b.innerHTML = `<div id="msg">Loading proof…</div>`; ov.style.display = "block";
  const head = cap ? `<div class="card" style="border-left:6px solid ${TONE[tone] || "#999"};margin:0 0 8px"><b>${esc(cap)}</b></div>` : "";
  try {
    const r = await fetch(`/api/shot/${id}${whole ? "?full=1" : ""}`, {headers: {"X-Telegram-Init-Data": tg.initData}, cache: "no-store"});
    if (!r.ok) { b.innerHTML = head + `<div id="msg">No screenshot for this one.</div>`; return; }
    const url = URL.createObjectURL(await r.blob());
    const btn = full ? `<button class="pbtn" data-shot="${+id}" data-tone="${esc(tone || "")}" data-cap="${esc(cap || "")}" data-full="1" data-whole="${whole ? 0 : 1}" style="margin:0 0 8px">${whole ? "Back to the close-up" : "Full page"}</button>` : "";
    b.innerHTML = head + btn + `<img alt="${whole ? "The whole page after sending" : "The form after sending, thank-you outlined in red"}" src="${url}">`;
  } catch (e) { b.innerHTML = head + `<div id="msg">Couldn't load it. Try again.</div>`; }
}
document.addEventListener("click", e => { const s = e.target.closest("[data-shot]"); if (s) showShot(s.getAttribute("data-shot"),
  s.getAttribute("data-tone"), s.getAttribute("data-cap"), s.getAttribute("data-full") === "1", s.getAttribute("data-whole") === "1"); });
document.addEventListener("click", async e => {
  const b = e.target.closest("[data-copy]"); if (!b) return;
  const pre = b.parentElement && b.parentElement.querySelector("pre"); if (!pre) return;
  try { await navigator.clipboard.writeText(pre.textContent); b.textContent = "Copied"; }
  catch (err) { const r = document.createRange(); r.selectNodeContents(pre); const sel = getSelection(); sel.removeAllRanges(); sel.addRange(r); b.textContent = "Selected: copy it"; }
});
document.addEventListener("click", e => { if (e.target.id === "ovx") { $("#ov").style.display = "none"; $("#ovb").innerHTML = ""; } });

const AREA = {forms: "📝", leads: "🔎", email: "✉️", dashboard: "📱", safety: "🛡️", spam: "📬", replies: "💬",
              reports: "📊", server: "🖥️", other: "•"};
function vChanges() {
  const C = D.changelog; if (!C || C.error) return card("What's new", `<span class="err">${esc(C && C.error)}</span>`);
  const H = D.health || {}, v = H.version || {};
  const known = v.version && v.version !== "unknown";
  const head = (known || v.deployed) ? `<div class="sub" style="margin-bottom:6px">Running ${v.deployed ? `the update of ${esc(v.deployed)}` : "version"}${known ? ` · version ${esc(v.version)}` : ""}</div>` : "";
  const item = e => `<div class="lead"><b>${AREA[e.area] || "•"} ${esc(e.title)}</b>
      <span class="sub">${esc(e.when)}</span>${e.text ? `<p>${esc(e.text)}</p>` : ""}</div>`;
  const all = C.entries || [];
  if (!all.length) return card("What's new in your bot", head + `<div class="sub">No changes recorded yet. Each update to the bot will appear here.</div>`);
  const grp = g => all.filter(e => (e.group || "earlier") === g);
  const t = grp("today"), y = grp("yesterday"), o = grp("earlier");
  const n = t.length + y.length;          // APP1: what changed since yesterday first, older ones folded
  let h = card("What's new in your bot", head + `<div class="sub">${n ? `${n} update${n === 1 ? "" : "s"} today and yesterday, newest first. Times are UK.` : "No updates today or yesterday. Times are UK."}</div>`);
  if (t.length) h += card(`Today (${t.length})`, t.map(item).join(""));
  if (y.length) h += card(`Yesterday (${y.length})`, y.map(item).join(""));
  if (o.length) h += card("Earlier", `<details${n ? "" : " open"}><summary>${o.length} older update${o.length === 1 ? "" : "s"}</summary>${o.map(item).join("")}</details>`);
  return h;
}

function bar(v, max, cls) { const w = Math.min(100, 100 * v / Math.max(1, max)); return `<div class="bar" style="margin:6px 0;height:12px"><i class="${cls}" style="width:${w}%"></i></div>`; }

function vLive() {
  if (!LV) return card("Live", `<div class="sub">Loading the live feed…</div>`);
  if (LV.error) return card("Live", `<span class="err">${esc(LV.error)}</span>`);
  const c = LV.counters;
  let h = `<div class="grid">` +
    card(c.dry_run ? "Forms today (dry run)" : "Forms today", `<div class="counter"><span class="big">${c.dry_run ? +c.forms : +c.forms_confirmed}</span><span class="sub">/ ${+c.forms_target}${c.dry_run ? "" : ` accepted · ${+c.forms_tried} tried`}</span></div>${c.forms_halved ? `<div class="sub urgent">⚠ halved today (complaint)</div>` : ""}${bar(c.dry_run ? c.forms : c.forms_confirmed, c.forms_target, "sent")}${c.dry_run ? "" : `<div class="sub">✅ ${+c.forms_confirmed} · 🟡 ${+c.forms_unconfirmed} · ❌ ${+c.forms_failed}</div>`}`) +
    card("Emails today", `<div class="counter"><span class="big">${+c.emails}</span><span class="sub">/ ${+c.emails_cap}</span></div>${bar(c.emails, c.emails_cap, "new")}${c.email_window ? `<div class="sub">Emails go out ${esc(c.email_window)} ${esc(c.email_days || "on weekdays")}${c.email_window_open ? " (sending now)" : ""}</div>` : ""}${(c.big_managers_email || c.portal_users_email) ? `<div class="sub">Email lane: ${+c.big_managers_email} big block managers, ${+c.portal_users_email} Fixflo / Dwellant users</div>` : ""}`) + `</div>`;
  const fo = c.forms_window ? c.forms_open : c.window_open, fw = c.forms_window || c.window;   // APP1: forms' own hours
  h += `<div class="sub" style="margin:0 2px">${fo ? `<span class="live-dot"></span>Forms sending now (${esc(fw)})` : `Forms window ${esc(fw)}: closed now`} · updated ${esc(LV.generated)} · refreshes every 15 s</div>`;
  const items = (LV.items || []).map(i => `<li class="${i.grey ? "grey" : ""}"><span class="tm">${esc(i.time)}</span><span class="ic">${esc(i.icon)}</span>
      <span class="tx">${i.site ? link(i.site, i.text) : `<b>${esc(i.text)}</b>`}${i.sub ? `<div class="sub">${esc(i.sub)}</div>` : ""}</span>
      ${i.proof_id ? proofBtn(i.proof_id, i.proof_tone, i.proof_caption, i.proof_full) : ""}</li>`).join("");
  h += card("What's happening (last 24 hours)", items ? `<ul class="feed">${items}</ul>` : `<div class="sub">Nothing yet in the last 24 hours.</div>`);
  return h;
}

async function loadLive() {
  if (!tg || !tg.initData || liveBusy) return;
  liveBusy = true;
  try {
    const r = await fetch("/api/live", {headers: {"X-Telegram-Init-Data": tg.initData}, cache: "no-store"});
    const j = await r.json();
    LV = r.ok ? j : {error: j.error || "Live feed not available"};
  } catch (e) { if (!LV) LV = {error: "Can't reach the bot right now."}; }
  liveBusy = false;
  if (!picked && LV && LV.counters && LV.counters.window_open && tab !== "live") { tab = "live"; }
  if (tab === "live" && $("#ov").style.display !== "block") { tabsBar(); $("#main").innerHTML = (D ? banners() : "") + vLive(); }
  else tabsBar();
}

const VIEWS = {live: vLive, changes: vChanges, find: vFind, forms: vForms, quality: vQuality, today: vToday, leads: vLeads, spam: vSpam, results: vResults, pipeline: vPipeline, rotation: vRotation, costs: vCosts,
               inbox: vInbox, reports: vReports, quotes: vQuotes, kit: vKit, settings: vSettings};

function render() {
  tabsBar();
  if (tab === "live") { $("#main").innerHTML = (D ? banners() : "") + vLive(); $("#upd").textContent = D && D.meta ? "updated " + (D.meta.generated || "") : ""; return; }
  if (APP_TABS.has(tab)) {            // IMP5 pages: their own data (/api/app/*), no need to wait for the dashboard's
    const keep = document.activeElement && document.activeElement.id ? document.activeElement.id : "";
    $("#main").innerHTML = (D ? banners() : "") + VIEWS[tab]();
    if (keep && document.getElementById(keep) && document.getElementById(keep).tagName === "INPUT") document.getElementById(keep).focus();
    afterRender(); return;
  }
  if (!D) return;
  $("#main").innerHTML = banners() + VIEWS[tab]();
  document.querySelectorAll(".seg button").forEach(b => b.onclick = () => { win = b.dataset.w; render(); });
  $("#upd").textContent = "updated " + ((D.meta && D.meta.generated) || "");
}

async function load() {
  if (!tg || !tg.initData) { $("#main").innerHTML = `<div id="msg">Open this from the ConstFix Leads bot in Telegram (menu button “ConstFix Leads”).</div>`; return; }
  try {
    const r = await fetch("/api/dashboard", {headers: {"X-Telegram-Init-Data": tg.initData}, cache: "no-store"});
    const j = await r.json();
    if (!r.ok) { $("#main").innerHTML = `<div id="msg">${esc(j.error || "Not allowed")}</div>`; return; }
    D = j; if (!APP_TABS.has(tab) && (tab !== "find" || !$("#fq"))) render();
  } catch (e) { if (!D) $("#main").innerHTML = `<div id="msg">Can't reach the bot right now. Pull down or reopen.</div>`; }
}

"""

JS_INIT = r"""
if (tg) { tg.ready(); tg.expand(); try { document.documentElement.dataset.theme = tg.colorScheme || ""; } catch (e) {} }
deepLink(); tabsBar(); loadLive(); load();
setInterval(() => { if (!document.hidden && ($("#ov").style.display !== "block")) load(); }, 30000);
setInterval(() => { if (!document.hidden && tab === "live") loadLive(); }, 15000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) { load(); if (tab === "live") loadLive(); } });
"""


from .app_page import CSS as _APP_CSS, JS as _APP_JS    # noqa: E402  IMP5: Messages, Reports, Quotes, Reply kit, Settings

HTML = HTML.replace("</style>", _APP_CSS + "</style>", 1)
JS = JS + _APP_JS + JS_INIT
