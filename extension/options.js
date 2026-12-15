"use strict";
const $ = id => document.getElementById(id);
const DEFAULT_SERVER = "https://srv2272028.hstgr.cloud";
async function show() {
  const c = await chrome.storage.local.get(["server", "key"]);
  $("server").value = c.server || DEFAULT_SERVER;
  $("have").textContent = c.key ? "A key is saved. Paste a new one only to replace it." : "";   // the key itself is never shown
}
$("save").addEventListener("click", async () => {
  const key = $("key").value.trim(), server = ($("server").value.trim() || DEFAULT_SERVER).replace(/\/+$/, "");
  if (!/^https:\/\//.test(server) && !/^http:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/.test(server)) {
    $("out").className = "err"; $("out").textContent = "The bot address must start with https://"; return;
  }
  const set = { server };
  if (key) set.key = key;
  await chrome.storage.local.set(set);
  $("key").value = "";
  $("out").className = ""; $("out").textContent = "Checking…";
  const r = await chrome.runtime.sendMessage({ type: "summary" });
  if (r && r.ok === false) { $("out").className = "err"; $("out").textContent = "Saved, but: " + r.reason; }
  else { const n = (r.ready && r.ready.total != null ? r.ready.total : r.ready) || 0;
         $("out").className = "ok"; $("out").textContent = `Connected ✓ - ${n} forms ready`; }
  show();
});
show();
