// ConstFix form helper - runs inside a form tab the helper opened (never on other pages).
// Fills the form with the bot's rules (formrules.js), shows a slim bar, and waits for Ray to do the REAL CAPTCHA.
// It sends (one click on the form's own send button) only when:
//   - the site's own CAPTCHA has its answer (g-recaptcha-response / h-captcha-response / cf-turnstile-response ...), or
//   - Ray pressed Enter in a text CAPTCHA box he typed into, or
//   - there is no puzzle to do (invisible / v3) and Ray pressed the bar's Send button.
// It never touches the CAPTCHA itself and never clicks send twice (the background writes the job down first).
(() => {
  "use strict";
  if (window.__cfhContent) return;
  window.__cfhContent = true;

  let job = null, prep = null, kind = "none", active = false, sending = false, done = false, bar = null;
  let manualOnly = false;              // after "can't check with the bot": only Ray's Send tries again
  let watch = null, leaving = false;
  addEventListener("beforeunload", () => { leaving = true; }, true);    // the site is already sending by itself
  const tell = m => chrome.runtime.sendMessage(m).catch(() => ({ ok: false, reason: "helper restarted" }));
  const WIDGET = ["recaptcha", "hcaptcha", "turnstile", "friendly", "other"];

  chrome.runtime.onMessage.addListener((m, _s, reply) => {
    reply({ ok: true });                       // answer at once; the work happens after
    setTimeout(() => {
      if (m.type === "init") { job = m.job; init(0); }
      else if (m.type === "activate") activate(m);
      else if (m.type === "after") { job = m.job; after(m.prevUrl); }
    }, 0);
  });

  // ---------------------------------------------------------------- fill (also in background tabs)
  function init(tries) {
    try {
      prep = CFH.prepare(job);
      if (!prep.ok) return tell({ type: "skip", reason: prep.reason });
      kind = prep.captcha.kind;
      if (kind === "none" && !prep.captcha.fields.length) {
        if (tries < 3) return setTimeout(() => init(tries + 1), 900);     // CAPTCHAs that render late
        return tell({ type: "no_captcha" });
      }
      CFH.fillPlan(prep.plan);
      tell({ type: "ready", kind, fields: prep.captcha.fields, url: location.href });
    } catch (e) {
      tell({ type: "skip", reason: "helper error: " + (e && e.name || "error") });
    }
  }

  const textCaptcha = () => document.querySelectorAll("[data-cfh-cap]").length > 0;
  const noPuzzle = () => (kind === "none" || kind === "recaptcha_invisible") && !textCaptcha();
  function what() {
    if (textCaptcha() && !WIDGET.includes(kind)) return "type the answer in the box, then press Enter";
    if (noPuzzle()) return "nothing to solve - press Send";
    if (kind === "friendly") return "wait for the check to finish";
    return "tick the box (it sends by itself)";
  }

  // ---------------------------------------------------------------- the bar
  function drawBar() {
    if (bar) return;
    const host = document.createElement("div");
    host.id = "cfh-bar-host";
    host.style.cssText = "all:initial;position:fixed;top:0;left:0;right:0;z-index:2147483647;";
    const root = host.attachShadow({ mode: "open" });
    root.innerHTML = `<style>
      .b{font:600 14px/1.2 system-ui,Segoe UI,Arial,sans-serif;background:#10408c;color:#fff;display:flex;align-items:center;
         gap:12px;padding:7px 12px;box-shadow:0 2px 8px rgba(0,0,0,.35)}
      .b.ok{background:#1d7a35}.b.warn{background:#a35a00}.b.bad{background:#a32020}
      .n{opacity:.85;font-weight:500}.w{flex:1}.a{opacity:.8;font-weight:500}
      button{font:700 14px system-ui,Segoe UI,Arial,sans-serif;border:0;border-radius:6px;padding:6px 14px;cursor:pointer}
      button.s{background:#fff;color:#10408c;min-width:90px}button.s:disabled{opacity:.45;cursor:default}
      button.k{background:transparent;color:#fff;border:1px solid rgba(255,255,255,.6)}</style>
      <div class="b" part="bar"><span class="n"></span><span class="w"></span><span class="a"></span>
      <button class="s" data-act="send">Send</button><button class="k" data-act="skip">Skip</button>
      <button class="k" data-act="stop" title="Stop for now">Stop</button></div>`;
    (document.body || document.documentElement).appendChild(host);
    bar = root;
    root.querySelector("[data-act=send]").addEventListener("click", e => { if (e.isTrusted) trySend("button"); });
    root.querySelector("[data-act=skip]").addEventListener("click", e => {
      if (!e.isTrusted || sending) return; setBar("Skipped", "warn"); tell({ type: "skipBtn" }); });
    root.querySelector("[data-act=stop]").addEventListener("click", e => {
      if (!e.isTrusted || sending) return; setBar("Stopped", "warn"); tell({ type: "stopBtn" }); });
  }
  function setBar(text, tone) {
    if (!bar) return;
    const b = bar.querySelector(".b");
    if (text !== null) {
      b.className = "b" + (tone ? " " + tone : "");
      bar.querySelector(".w").textContent = text;
    }
    const can = !sending && !done && (noPuzzle() || solved());
    bar.querySelector("[data-act=send]").disabled = !can;
  }
  function solved() {
    try { return CFH.state().solved; } catch (e) { return false; }
  }

  // ---------------------------------------------------------------- Ray's turn
  function activate(m) {
    active = true;
    drawBar();
    bar.querySelector(".n").textContent = `Firm ${m.index} of ${m.total}` + (m.name ? ` · ${m.name}` : "");
    bar.querySelector(".a").textContent = m.avg ? `avg ${m.avg} s` : "";
    setBar(what());
    try { CFH.captchaRect(true); } catch (e) { /* no CAPTCHA area to show */ }
    const box = document.querySelector("[data-cfh-cap]");
    if (box && !WIDGET.includes(kind)) { try { box.focus({ preventScroll: true }); } catch (e) { /* ignore */ } }
    if (watch) clearInterval(watch);
    watch = setInterval(() => {
      if (sending || done) return;
      if (manualOnly) { setBar(null); return; }                            // keep the message, refresh the button
      const st = CFH.state();
      if (WIDGET.includes(kind) && st.solved) trySend("solved");          // the site's CAPTCHA has its answer
      else setBar(what());
    }, 150);
  }

  // Enter in a text CAPTCHA box = send (never the site's own Enter-submit, which could skip our checks)
  document.addEventListener("keydown", e => {
    if (!active || e.key !== "Enter" || !e.isTrusted) return;
    const t = e.target;
    if (t && t.hasAttribute && t.hasAttribute("data-cfh-cap")) {
      e.preventDefault(); e.stopPropagation();
      trySend("enter");
    } else if (t && t.form && t.form.getAttribute("data-cfh") === "1" && t.tagName !== "TEXTAREA") {
      e.preventDefault(); e.stopPropagation();           // Enter elsewhere in the form: our checks still apply
      trySend("enter");
    }
  }, true);

  // Every submit of our form goes through the bot's last check first - also when Ray presses the site's own Send
  // button. Ray's submit is held back (the site's handlers don't see it), checked, then sent once by us. After our
  // checked send, the site's own re-submits (v3 / invisible CAPTCHA scripts) go through; Ray's extra clicks don't.
  let allowOnce = false;
  window.addEventListener("submit", e => {
    const f = e.target;
    if (!active || !f || !f.getAttribute || f.getAttribute("data-cfh") !== "1") return;
    if (allowOnce) { allowOnce = false; return; }                     // our own checked send
    if (sending && !(e.isTrusted && e.submitter && userClick)) return;  // the site's script finishing the send
    e.preventDefault(); e.stopImmediatePropagation();
    if (!sending && !done) trySend(e.submitter ? "button" : "enter", e.submitter || null);
  }, true);
  let userClick = false;                 // was the last click on our form's send button Ray's own?
  window.addEventListener("click", e => {
    const b = e.target && e.target.closest && e.target.closest(CFH.SUBMIT_SEL);
    userClick = !!(e.isTrusted && b && b.form && b.form.getAttribute("data-cfh") === "1");
  }, true);

  async function trySend(how, submitter) {
    if (sending || done || !active) return;
    const st = CFH.state();
    const ok = st.solved || (noPuzzle() && how !== "solved");        // answered, or nothing to answer + Ray's press
    if (!ok) { setBar(textCaptcha() ? "type the answer first" : "do the CAPTCHA first", "warn"); return; }
    const pre = CFH.beforeSubmit();
    if (!pre.ok) { setBar(pre.reason, "warn"); return; }
    sending = true;
    setBar("Checking with the bot…");
    const r = await tell({ type: "sending", prevUrl: location.href });
    if (r && r.dry) { done = true; setBar("Dry run: filled in, not sent", "warn"); setTimeout(() => tell({ type: "dryRun" }), 1200); return; }
    if (r && r.retry) {                        // couldn't check with the bot: NOT sent, Ray may try again
      sending = false; manualOnly = true; setBar(r.reason, "bad"); return;
    }
    if (!r || !r.ok) { done = true; setBar("Not sent: " + ((r && r.reason) || "no answer from the helper"), "bad"); return; }
    setBar("Sending…");
    const form = document.querySelector('form[data-cfh="1"]');
    if (leaving) { waitResult(); return; }                         // the site's CAPTCHA sent the form itself
    if (!form) { finishWith({ verdict: "unconfirmed", detail: "the form disappeared before sending" }); return; }
    const btn = submitter && submitter.isConnected ? submitter : form.querySelector(CFH.SUBMIT_SEL);
    userClick = false;
    allowOnce = true;                          // the submit event our click causes is let through once
    try {
      if (btn) btn.click(); else form.requestSubmit();
    } catch (e) {
      try { form.requestSubmit(); } catch (e2) { /* the result check reports what happened */ }
    }
    allowOnce = false;
    waitResult();
  }

  function waitResult() {
    let deadline = Date.now() + 15000, challenged = false;
    const t = setInterval(() => {
      if (done) return clearInterval(t);
      let v;
      try { v = CFH.result(); } catch (e) { v = { verdict: null }; }
      if (v.verdict) { clearInterval(t); return finishWith(v); }
      if (!challenged && CFH.challengeVisible()) {
        challenged = true; deadline = Date.now() + 120000;
        setBar("one more check - solve it and it sends by itself", "warn");
      }
      if (Date.now() > deadline) { clearInterval(t); finishWith(CFH.greyZone()); }
    }, 200);
  }

  function finishWith(v) {
    if (done) return;
    done = true;
    if (watch) clearInterval(watch);
    const tone = v.verdict === "sent" ? "ok" : v.verdict === "failed" ? "bad" : "warn";
    const label = v.verdict === "sent" ? "Sent ✓" : v.verdict === "failed" ? "Not sent ✗" : "Probably sent (no thank-you shown)";
    drawBar();
    setBar(label + (v.proof_text ? " - " + v.proof_text.slice(0, 90) : v.detail ? " - " + v.detail.slice(0, 90) : ""), tone);
    requestAnimationFrame(() => setTimeout(() => tell({ type: "result", verdict: v.verdict, detail: v.detail || "",
      proof_text: v.proof_text || "", level: v.level || null, url: location.href }), 30));
  }

  // after the form loaded a new page (thank-you page / reload): read it and report
  function after(prevUrl) {
    active = true; sending = true;
    let v;
    try { v = CFH.afterNavigation(prevUrl); } catch (e) { v = { verdict: "unconfirmed", detail: "result unknown" }; }
    finishWith(v);
  }
})();
