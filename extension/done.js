"use strict";
chrome.storage.local.get("stats").then(({ stats: s }) => {
  if (!s) return;
  document.getElementById("s").textContent = `Today: ${s.sent} sent · ${s.unconfirmed} probably sent · ${s.failed} failed · ` +
    `${s.skipped} skipped` + (s.timed ? ` · about ${Math.round(s.secs / s.timed)} s each` : "");
});
