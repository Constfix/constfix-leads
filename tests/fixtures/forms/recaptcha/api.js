/* CONV1 test stand-in for Google's reCAPTCHA script (nothing is solved or bypassed: it only says what the real one
   would leave on the page). With ?render=<site key> (reCAPTCHA v3) it makes a client and its badge, as the real
   script does; with no render setting
   (or render=explicit) it makes nothing until there is a box to draw or a page script asks it to. */
(function () {
  const src = (document.currentScript && document.currentScript.src) || '';
  window.___grecaptcha_cfg = window.___grecaptcha_cfg || {clients: {}};
  window.grecaptcha = {ready: f => f(), execute: () => Promise.resolve('token'), render: () => 0};
  if (/render=(?!explicit)[\w-]{10,}/.test(src)) {
    window.___grecaptcha_cfg.clients[0] = {};
    const b = document.createElement('div'); b.className = 'grecaptcha-badge'; b.textContent = 'protected by reCAPTCHA';
    document.body.appendChild(b);
  }
})();
