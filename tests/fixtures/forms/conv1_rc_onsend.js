/* CONV1 (review A3) test page's theme script: on submit, an invisible reCAPTCHA is made and asked for a token. */
const flags = location.search;
document.getElementById('f').addEventListener('submit', async e => {
  e.preventDefault();
  // review S4: a same-document navigation first (no new page): ?v=hash a #fragment, ?v=push history.pushState
  if (/[?&]v=hash\b/.test(flags)) location.hash = 'contact-form';
  if (/[?&]v=push\b/.test(flags)) history.pushState({}, '', location.pathname + '?step=sending');
  const holder = document.createElement('div'); document.body.appendChild(holder);
  const id = window.grecaptcha.render(holder, {sitekey: 'standin', size: 'invisible'});
  const token = await window.grecaptcha.execute(id);
  if (/[?&]v=silent\b/.test(flags)) return;      // ?v=silent: their check said no, quietly - nothing goes
  const data = new URLSearchParams(new FormData(e.target)); data.set('token', token);
  await fetch('/api/enquiry', {method: 'POST', body: data});
  document.getElementById('f').style.display = 'none'; document.getElementById('ok').style.display = '';
});
