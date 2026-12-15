"use strict";
const $ = id => document.getElementById(id);
const msg = m => chrome.runtime.sendMessage(m);
const LABEL = { press_send: "just press Send", tick: "one tick", type: "type letters", unknown: "other" };

async function show() {
  const st = await msg({ type: "status" });
  if (!st.hasKey) { $("setup").hidden = false; $("main").hidden = true; return; }
  $("setup").hidden = true; $("main").hidden = false;
  const s = st.stats;
  $("today").textContent = `Today: ${s.sent} sent · ${s.unconfirmed} probably sent · ${s.failed} failed · ${s.skipped} skipped` +
    (st.avg ? ` · avg ${st.avg} s each` : "");
  $("go").hidden = st.running; $("stop").hidden = !st.running;
  if (st.running) { $("ready").textContent = `Running: form ${st.current} of ${st.total}`; $("kinds").textContent = ""; }
  $("err").textContent = st.msg && st.msg !== "stopped" ? st.msg : "";
  if (!st.running) {
    try {
      const sum = await msg({ type: "summary" });
      if (sum && sum.ok === false) throw new Error(sum.reason);
      const ready = sum.ready || {}, total = (ready.total || 0) + (sum.mine || 0);
      $("ready").textContent = `${total} ready`;
      $("kinds").textContent = (ready.by_effort || []).filter(x => x.n).map(x => `${x.n} ${x.label || LABEL[x.effort] || x.effort}`).join(" · ");
      const t = sum.today || {};
      if (t.max) $("today").textContent += ` · bot limit ${t.used || 0}/${t.max}`;
      $("err").textContent = sum.on === false ? "CAPTCHA forms are off in the bot (/assist on)" : sum.not_now ? "Not now: " + sum.not_now : "";
      $("go").disabled = !total || sum.on === false || !!sum.not_now;
    } catch (e) { $("ready").textContent = "—"; $("err").textContent = e.message || "can't reach the bot"; }
  }
}
$("opt").addEventListener("click", e => { e.preventDefault(); chrome.runtime.openOptionsPage(); });
$("go").addEventListener("click", async () => {
  $("go").disabled = true;
  const r = await msg({ type: "start" });
  if (r && r.ok === false) $("err").textContent = r.reason; else window.close();
});
$("stop").addEventListener("click", async () => { await msg({ type: "stop" }); show(); });
show();
