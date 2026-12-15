// Shared behaviour of the fake firm forms used by tests/test_captcha_e2e.py.
// A CAPTCHA only counts as solved by a REAL input event (isTrusted): a click on the tick box, typing the answer, or
// (invisible / v3 kind) Ray's own click on Send or Enter. Each real solve is reported to the fake server
// (/solved/<job>), so the server can tell "sent after Ray solved it" from "sent without a solve".
(function () {
  const B = document.body, JOB = B.dataset.job, MODE = B.dataset.mode || "cf7";
  const form = document.querySelector("form.target");
  // the solve travels with the form too (a hidden field set synchronously on the real event), so a send that races
  // ahead of the /solved call is still scored right; /solved gives the timing
  let flag = null;
  if (form) {
    flag = document.createElement("input");
    flag.type = "hidden"; flag.name = "cfx_test_solved"; flag.value = "";
    form.appendChild(flag);
  }
  const mark = how => {
    if (flag && !flag.value) flag.value = how;
    return fetch(`/solved/${JOB}?how=${how}`, {method: "POST", keepalive: true});
  };
  const box = document.getElementById("fakebox");
  if (box) box.addEventListener("click", e => {
    if (!e.isTrusted) return;                        // a script click never solves it
    document.querySelector("[name=g-recaptcha-response]").value = "tok_" + JOB + "_" + Date.now();
    box.classList.add("ok"); box.setAttribute("aria-checked", "true"); mark("tick");
  });
  const ans = document.querySelector("[data-captcha-input]");
  if (ans) ans.addEventListener("input", e => { if (e.isTrusted) mark("typed"); });
  if (form) {
    form.addEventListener("click", e => {
      if (e.isTrusted && e.target.closest("button[type=submit],input[type=submit]")) mark("send");
    }, true);
    form.addEventListener("keydown", e => { if (e.isTrusted && e.key === "Enter") mark("enter"); }, true);
    form.addEventListener("submit", async e => {
      const v3 = form.querySelector("input[name=g-recaptcha-response][data-v3]");
      if (v3) v3.value = "v3_" + JOB + "_" + Date.now();      // what grecaptcha.execute would do on submit
      if (MODE === "plain") return;                            // normal POST -> 303 -> thanks page
      e.preventDefault();
      const out = form.querySelector(".response-output");
      let j = {};
      try {
        const r = await fetch(form.action, {method: "POST", body: new URLSearchParams(new FormData(form))});
        j = await r.json();
      } catch (err) { j = {}; }
      if (MODE === "cf7") {
        const ok = j.status === "mail_sent";
        out.textContent = ok ? "Thank you for your message. It has been sent."
                             : "There was an error trying to send your message. Please try again later.";
        form.classList.add(ok ? "sent" : "failed");
        form.dispatchEvent(new CustomEvent(ok ? "wpcf7mailsent" : "wpcf7mailfailed", {bubbles: true}));
      } else if (MODE === "elementor") {
        const ok = !!j.success;
        out.textContent = ok ? "The form was sent successfully." : "Something went wrong. Please try again.";
        form.classList.add(ok ? "sent" : "failed");
      }
    });
  }
})();
