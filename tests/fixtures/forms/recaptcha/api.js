/* CONV1 test stand-in for Google's reCAPTCHA script (nothing is solved or bypassed: it only says what the real one
   would leave on the page). With ?render=<site key> (reCAPTCHA v3) it makes a client and its badge, as the real
   script does; with no render setting
   (or render=explicit) it makes nothing until there is a box to draw or a page script asks it to (render / execute). */
(function () {
  const src = (document.currentScript && document.currentScript.src) || '';
  window.___grecaptcha_cfg = window.___grecaptcha_cfg || {clients: {}};
  // render() makes a client (a box, or an invisible one), as the real script does; execute() asks for a token the way
  // the real one does (a request to /recaptcha/api2/reload - here this test server, which answers 404)
  window.grecaptcha = {
    ready: f => f(),
    render: () => { const c = window.___grecaptcha_cfg.clients, id = Object.keys(c).length; c[id] = {}; return id; },
    execute: () => fetch('/recaptcha/api2/reload?k=standin').then(() => 'token', () => 'token'),
  };
  if (/render=(?!explicit)[\w-]{10,}/.test(src)) {
    window.___grecaptcha_cfg.clients[0] = {};
    const b = document.createElement('div'); b.className = 'grecaptcha-badge'; b.textContent = 'protected by reCAPTCHA';
    document.body.appendChild(b);
  }
})();
