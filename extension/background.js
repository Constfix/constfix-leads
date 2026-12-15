// ConstFix form helper - background (MV3 service worker).
// Keeps 3 forms open: the one Ray is on + 2 filled in advance in background tabs. Ray does the CAPTCHA in the real
// page himself; the page script (content.js) sends the form once and reports the result here; this worker records
// it with the bot, closes the tab and switches to the next form at once. The bot's server decides who may be
// contacted (send gate) and is asked again right before every send. API: extension/API.md.
"use strict";

const DEFAULT_SERVER = "https://srv2272028.hstgr.cloud";
const AHEAD = 3;                     // forms open at once (current + 2 ready)
const LEDGER_MAX = 3000;
const KIND_LABEL = { press_send: "just press Send", tick: "one tick", type: "type letters", unknown: "other" };

// ------------------------------------------------------------------ settings + server
async function cfg() {
  const c = await chrome.storage.local.get(["server", "key"]);
  return { server: String(c.server || DEFAULT_SERVER).replace(/\/+$/, ""), key: c.key || "" };
}

// every call to the bot goes through here (one place to change if the API changes).
// Contract: agent 14's "Edge extension API" (docs/CAPTCHA_ASSIST.md) - summary (GET), next, result, skip;
// plus sending (REQUIRED before every click: no answer / error / 404 = not sent) and release (optional, on Stop).
// See extension/API.md.
async function api(op, body, method = "POST") {
  const { server, key } = await cfg();
  if (!key) { const e = new Error("no helper key yet - open the helper's settings and paste it"); e.status = 401; throw e; }
  let r;
  try {
    r = await fetch(`${server}/api/assist/ext/${op}`, {
      method, headers: { "Content-Type": "application/json", "X-Assist-Key": key },
      ...(method === "GET" ? {} : { body: JSON.stringify(body || {}) }), cache: "no-store", credentials: "omit" });
  } catch (e) {
    const err = new Error("can't reach the bot's server"); err.status = 0; throw err;
  }
  let j = {};
  try { j = await r.json(); } catch (e) { j = {}; }
  if (!r.ok) {
    const err = new Error(j.error || (r.status === 403 ? "the bot didn't accept the helper key - send /assist pc for a new one"
                                    : r.status === 429 ? "too fast - waiting a moment" : `server error ${r.status}`));
    err.status = r.status; throw err;
  }
  return j;
}
const sleep = ms => new Promise(r => setTimeout(r, ms));
// results must arrive: retry on network trouble / 429 / 503 (409 = already recorded or not ours: drop)
async function report(op, body) {
  for (let i = 0; i < 5; i++) {
    try { return await api(op, body); }
    catch (e) {
      if (![0, 429, 502, 503, 504].includes(e.status)) return null;
      await sleep(1000 * 2 ** i);
    }
  }
  return null;
}
const jobId = job => String(job.job != null ? job.job : job.id);
const SUMMARY = () => api("summary", null, "GET");

// ------------------------------------------------------------------ state (survives the worker being restarted)
let S = null;
function fresh() {
  return { running: false, jobs: {}, order: [], current: null, n: 0, total: 0, fetching: false, nextAt: 0, retryAt: 0,
           windowId: null, msg: "", done: {}, again: {} };
}
async function load() {
  if (!S) S = (await chrome.storage.session.get("S")).S || fresh();
  return S;
}
async function save() { await chrome.storage.session.set({ S }); }

let chain = Promise.resolve();
function locked(fn) {                // one change at a time (events arrive together)
  const p = chain.then(async () => { await load(); try { return await fn(); } finally { await save(); } });
  chain = p.catch(() => {});
  return p;
}

const today = () => new Date().toLocaleDateString("en-CA");
async function stats() {
  const { stats } = await chrome.storage.local.get("stats");
  return stats && stats.date === today() ? stats
    : { date: today(), sent: 0, unconfirmed: 0, failed: 0, skipped: 0, secs: 0, timed: 0 };
}
async function bump(status, secs) {
  const s = await stats();
  const k = { sent: "sent", unconfirmed: "unconfirmed", failed: "failed" }[status] || "skipped";
  s[k] += 1;
  if (secs > 0 && secs < 900 && ["sent", "unconfirmed", "failed"].includes(status)) { s.secs += secs; s.timed += 1; }
  await chrome.storage.local.set({ stats: s });
  return s;
}
const avg = s => (s.timed ? Math.round(s.secs / s.timed) : null);

async function ledger() {
  const { clicked } = await chrome.storage.local.get("clicked");
  return clicked || {};
}
async function ledgerHas(id) { return !!(await ledger())[String(id)]; }
async function ledgerAdd(id) {
  const c = await ledger();
  c[String(id)] = Date.now();
  const keys = Object.keys(c);
  if (keys.length > LEDGER_MAX) keys.sort((a, b) => c[a] - c[b]).slice(0, keys.length - LEDGER_MAX).forEach(k => delete c[k]);
  await chrome.storage.local.set({ clicked: c });          // written BEFORE the page is allowed to click
}

// ------------------------------------------------------------------ the session
const open = () => S.order.filter(id => S.jobs[id]);
const jobByTab = tabId => Object.values(S.jobs).find(j => j.tabId === tabId);
// forms filled in advance (not the one on screen, not one being sent)
const prefilled = () => open().map(id => S.jobs[id]).filter(j => j.id !== S.current && j.status !== "sending").length;
let pending = 0;                     // result reports on their way: the bot counts those jobs as ours until they land

async function start() {
  return locked(async () => {
    if (S.running) return { ok: true, already: true };
    const sum = await SUMMARY();
    if (sum.on === false) return { ok: false, reason: "CAPTCHA forms are switched off in the bot (/assist on)" };
    if (sum.not_now) return { ok: false, reason: "not now: " + sum.not_now };
    const w = await chrome.windows.getLastFocused().catch(() => null);
    const total = (sum.ready && sum.ready.total != null ? sum.ready.total : sum.ready) || 0;
    Object.assign(S, fresh(), { running: true, total: total + (sum.mine || 0), windowId: w ? w.id : null });
    await refill();
    return { ok: true, ready: S.total };
  });
}

// Ask the bot for more forms. Only when fewer than 2 are filled in advance, only once every result report has
// landed (else the bot hands back a job we just finished), and with the ids we have open. The session ends only
// when the bot has nothing at all for us AND nothing is open.
async function refill() {
  if (!S.running || S.fetching || pending > 0 || Date.now() < (S.nextAt || 0) || Date.now() < (S.retryAt || 0)) return;
  if (open().length && prefilled() >= 2) return;
  const need = AHEAD - open().length;
  if (need <= 0) return;
  S.fetching = true;
  try {
    // a bot that ignores 'open' hands our open jobs back first: then ask with room for them straight away
    let n = S.openIgnored ? Math.min(3, need + open().length) : need;
    for (let attempt = 0; attempt < 2; attempt++) {
      let r;
      try {
        r = await api("next", { n, open: open() });
      } catch (e) {
        S.msg = e.message;
        if (e.status === 401 || e.status === 403) S.running = false;
        else S.retryAt = Date.now() + (e.status === 429 ? 15000 : 5000);      // the 1-second tick tries again
        return;
      }
      const all = r.jobs || [];
      if (!all.length) {                                       // the bot has nothing (more) for us right now
        S.msg = r.note || "";
        if (!open().length) await finishAll();
        else S.nextAt = Date.now() + 10000;
        return;
      }
      S.msg = "";
      if (all.some(x => S.jobs[jobId(x)])) S.openIgnored = true;
      let acted = false;
      for (const job of all.filter(x => !S.jobs[jobId(x)])) {
        if (open().length >= AHEAD) break;
        const id = jobId(job);
        // a job we already finished (all reports have landed, so the bot lost ours) or clicked on this PC before:
        // tell the bot again, never reopen it - at most twice, then leave it
        const again = (S.again[id] || 0);
        if (await ledgerHas(id)) {
          if (again < 2) {
            S.again[id] = again + 1; acted = true;
            tellBot(id, "result", { job: id, status: "unconfirmed", detail: "send was already clicked on this PC earlier" });
          }
          continue;
        }
        if (S.done[id]) {
          if (again < 2) { S.again[id] = again + 1; acted = true; tellBot(id, S.done[id].op, S.done[id].body); }
          continue;
        }
        const first = !S.current && !open().length;
        const tab = await chrome.tabs.create({ url: job.form_url, active: first, ...(S.windowId ? { windowId: S.windowId } : {}) });
        S.jobs[id] = { id, job: { ...job, id }, tabId: tab.id, status: "loading", created: Date.now() };
        S.order.push(id);
        acted = true;
      }
      if (acted) return;
      // only jobs we already have open: a bot that doesn't leave out 'open' hands those back first - ask once
      // more with room for them
      n = Math.min(3, need + open().length);
      if (n <= all.length) break;
    }
    S.nextAt = Date.now() + 10000;                             // try again in 10 s, or after the next result
  } finally { S.fetching = false; }
}

// a report to the bot; when it has landed (or given up), look for more forms
function tellBot(id, op, body) {
  pending += 1;
  // a finished form is a reason to ask again at once (the 10 s "nothing new" pause is only for idle waiting)
  report(op, body).finally(() => { pending -= 1; locked(() => { S.nextAt = 0; return refill(); }); });
}

async function inject(j, mode) {
  try {
    await chrome.scripting.executeScript({ target: { tabId: j.tabId }, files: ["formrules.js", "content.js"] });
    await chrome.tabs.sendMessage(j.tabId, { type: mode, job: j.job, prevUrl: j.prevUrl || "" });
  } catch (e) {
    // the page is still changing (redirect, reload): the next 'complete' tries again; the timeout below catches the rest
    j.injectErrors = (j.injectErrors || 0) + 1;
    if (mode === "init" && j.injectErrors >= 4)
      await finish(j, "skipped", { detail: "the page couldn't be read (" + (e.message || "error").slice(0, 60) + ")" });
  }
}

async function activate(j) {
  S.current = j.id;
  S.n += 1;
  j.status = "current";
  j.activeAt = Date.now();
  const s = await stats();
  await chrome.tabs.update(j.tabId, { active: true }).catch(() => {});
  await chrome.tabs.sendMessage(j.tabId, {
    type: "activate", index: S.n, total: Math.max(S.total, S.n + open().length - 1), avg: avg(s), name: j.job.firm || j.job.name || "",
  }).catch(() => {});
}

// forms are shown in order; one that is still loading is waited for up to 4 s, then the next ready one goes first
const WAIT_FOR_SLOW_MS = 4000;
async function activateNext() {
  if (S.current && S.jobs[S.current]) return;
  S.current = null;
  for (const j of S.order.map(id => S.jobs[id]).filter(Boolean)) {
    if (j.status === "ready") return activate(j);
    if ((j.status === "loading" || j.status === "filling") && Date.now() - j.created < WAIT_FOR_SLOW_MS) return;
  }
}

// one job ends: proof picture (current tab only), close the tab, show the next form, then tell the bot
async function finish(j, status, data, opts = {}) {
  if (!S.jobs[j.id]) return;
  let shot = null;
  if (opts.capture) {
    try {
      const tab = await chrome.tabs.get(j.tabId);
      shot = await chrome.tabs.captureVisibleTab(tab.windowId, { format: "jpeg", quality: 60 });
      if (shot.length * 0.75 > 800000) shot = await chrome.tabs.captureVisibleTab(tab.windowId, { format: "jpeg", quality: 30 });
    } catch (e) { shot = null; }
  }
  const secs = j.activeAt ? Math.round((Date.now() - j.activeAt) / 100) / 10 : 0;
  delete S.jobs[j.id];
  S.order = S.order.filter(id => id !== j.id);
  const wasCurrent = S.current === j.id;
  if (wasCurrent) S.current = null;
  chrome.tabs.remove(j.tabId).catch(() => {});
  if (wasCurrent) await activateNext();
  await bump(status, secs);
  let op = "result", body;
  if (status === "skipped") {
    op = "skip";
    body = { job: j.id, reason: (data.detail || "skipped").slice(0, 200), permanent: !!data.permanent };
  } else {
    body = { job: j.id, status, detail: (data.detail || "").slice(0, 200), proof_text: (data.proof_text || "").slice(0, 500),
             level: data.level || "page", seconds: secs, url: (data.url || "").slice(0, 300) };
  }
  S.done[j.id] = { op, body: { ...body } };          // (kept without the picture, in case the bot lost it)
  const keep = Object.keys(S.done);
  if (keep.length > 300) keep.slice(0, keep.length - 300).forEach(k => delete S.done[k]);
  if (shot && shot.length * 0.75 < 800000) body.screenshot = shot.split(",")[1];
  tellBot(j.id, op, body);                          // retried; refill waits for it (see refill)
}

async function stop(why) {
  const left = open().map(id => S.jobs[id]).filter(j => j.status !== "sending");
  S.running = false;
  // optional: the bot hands our unfinished jobs back on the next start anyway, or frees them after 10 minutes
  if (left.length) api("release", { jobs: left.map(j => j.id) }).catch(() => {});
  for (const j of left) {
    delete S.jobs[j.id];
    S.order = S.order.filter(id => id !== j.id);
    chrome.tabs.remove(j.tabId).catch(() => {});
  }
  if (!open().length) S.current = null;
  S.msg = why || "";
}

async function finishAll() {
  S.running = false;
  S.current = null;
  await chrome.tabs.create({ url: chrome.runtime.getURL("done.html"), active: true }).catch(() => {});
}

// ------------------------------------------------------------------ events
const noHash = u => String(u || "").split("#")[0];
chrome.tabs.onUpdated.addListener((tabId, info, tab) => {
  if (info.url) {
    // the form on screen left its page without our checked send (a site script sent it after Ray's CAPTCHA):
    // count it as Ray's send - never sent again - and read the new page
    locked(async () => {
      const j = jobByTab(tabId);
      if (!j || j.status !== "current" || !j.pageUrl || noHash(info.url) === noHash(j.pageUrl)) return;
      await ledgerAdd(j.id);
      j.status = "sending"; j.prevUrl = j.pageUrl; j.sendingAt = Date.now();
      api("sending", { job: j.id, by_ray: true }).catch(() => {});
    });
  }
  if (info.status !== "complete" || !/^https?:/.test((tab && tab.url) || "")) return;   // not the blank start page
  locked(async () => {
    const j = jobByTab(tabId);
    if (!j) return;
    if (j.status === "loading" || j.status === "filling") { j.status = "filling"; await inject(j, "init"); }
    else if (j.status === "sending") await inject(j, "after");                 // the form moved to a new page
  });
});

// every second while running: hand back forms that never got ready, show the next one, look for more
const READY_TIMEOUT_MS = 45000;
setInterval(() => {
  if (!S || !S.running) return;
  locked(async () => {
    if (!S.running) return;
    for (const j of open().map(id => S.jobs[id])) {
      if ((j.status === "loading" || j.status === "filling") && Date.now() - j.created > READY_TIMEOUT_MS)
        await finish(j, "skipped", { detail: "the page didn't load in time" });
    }
    if (!S.current) await activateNext();
    await refill();
  });
}, 1000);

chrome.tabs.onRemoved.addListener(tabId => {
  locked(async () => {
    const j = jobByTab(tabId);
    if (!j) return;
    if (j.status === "sending") return finish(j, "unconfirmed", { detail: "the tab was closed after sending" });
    await finish(j, "skipped", { detail: "Ray closed the tab" });              // nothing was sent
  });
});

chrome.runtime.onMessage.addListener((m, sender, reply) => {
  handle(m, sender).then(r => reply(r || { ok: true }), e => reply({ ok: false, reason: e.message }));
  return true;
});

async function handle(m, sender) {
  const tabId = sender.tab && sender.tab.id;
  switch (m.type) {
    case "start": return start();
    case "stop": return locked(() => stop("stopped"));
    case "status": return status();
    case "summary": return SUMMARY();
  }
  return locked(async () => {
    const j = jobByTab(tabId);
    if (!j) return { ok: false, reason: "not a helper tab" };
    switch (m.type) {
      case "ready":
        j.status = "ready"; j.kind = m.kind; j.pageUrl = m.url || "";
        if (!S.current) await activateNext();
        return { ok: true };
      case "skip":
        return finish(j, "skipped", { detail: m.reason || "skipped" });
      case "no_captcha":
        return finish(j, "no_captcha", { detail: "no CAPTCHA on this form now - the bot's forms lane can send it" });
      case "skipBtn":
        if (j.status === "sending") return { ok: false };
        return finish(j, "skipped", { detail: m.reason || "skipped by Ray" });
      case "dryRun":                                     // dry run: filled, Ray did his part, never sent
        return finish(j, "skipped", { detail: "dry run" });
      case "stopBtn":
        await stop("stopped");
        return { ok: true };
      case "sending": {                                  // the page asks: may I click send now?
        if (m.byRay) {                                   // Ray pressed the site's own send button: it has gone
          if (j.status !== "sending") {
            await ledgerAdd(j.id);
            j.status = "sending"; j.prevUrl = m.prevUrl || ""; j.sendingAt = Date.now();
            api("sending", { job: j.id, by_ray: true }).catch(() => {});
          }
          return { ok: true };
        }
        if (j.status === "sending" || await ledgerHas(j.id)) return { ok: false, reason: "already sent" };
        if (j.job.dry_run) return { ok: false, dry: true, reason: "dry run - filled in, not sent" };
        // the bot's last check, right before the click. No answer, an error or a bot without this call: NOT sent
        // (fail closed); Ray can press Send to try again, or Skip.
        let r;
        try { r = await api("sending", { job: j.id }); }
        catch (e) {
          const why = e.status === 404 || e.status === 405 ? "the bot can't confirm this form yet" : e.message;
          return { ok: false, retry: true, reason: `Can't check with the bot (${why}) - not sent. Press Send to try again, or Skip.` };
        }
        if (!r || r.ok !== true) {                       // the bot says no (gate): close it, nothing sent
          const why = (r && r.reason) || "the bot said no";
          setTimeout(() => locked(() => finish(j, "skipped", { detail: "bot said no: " + why })), 1500);
          return { ok: false, reason: why };
        }
        await ledgerAdd(j.id);                           // before the click
        j.status = "sending"; j.prevUrl = m.prevUrl || ""; j.sendingAt = Date.now();
        return { ok: true };
      }
      case "result":
        return finish(j, m.verdict, m, { capture: S.current === j.id || j.status === "sending" });
    }
    return { ok: false };
  });
}

async function status() {
  await load();
  const s = await stats();
  const { key } = await cfg();
  return { running: S.running, current: S.n, total: S.total, open: open().length, prefilled: S.running ? prefilled() : 0,
           pending, msg: S.msg, hasKey: !!key, stats: s, avg: avg(s), labels: KIND_LABEL };
}

// test hook (agent 6's harness and tests/test_edge_extension.py use only this, never the internals)
globalThis.__constfixTest = {
  configure: async (server, key) => { await chrome.storage.local.set({ server, key }); },
  start: () => start(),
  stop: () => locked(() => stop("stopped")),
  status: () => status(),
  clicked: async () => Object.keys(await ledger()),
};
