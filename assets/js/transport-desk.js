// Transport Desk page: trial request form. Sends the request to the form service, which emails it to the owner.
// TRIAL_ENDPOINT is set once the owner has chosen how requests reach his email.
const TRIAL_ENDPOINT = '';
const form = document.getElementById('trial-form'), status = document.getElementById('trial-status');
const say = (text, kind) => { status.textContent = text; status.className = 'td-status ' + (kind || ''); };
form?.addEventListener('submit', async event => {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(form));
  if (data._honey) return;                                   // filled in only by spam robots
  if (!data.name?.trim() || !data.company?.trim() || !data.platform || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(data.email || '')) {
    say('Please fill in your name, work email, company and computer.', 'err'); return;
  }
  if (!TRIAL_ENDPOINT) { say('The request form is being connected. Please try again shortly.', 'err'); return; }
  const button = form.querySelector('button'); button.disabled = true; say('Sending…');
  try {
    const response = await fetch(TRIAL_ENDPOINT, {method: 'POST', headers: {'Content-Type': 'application/json', Accept: 'application/json'},
      body: JSON.stringify({...data, _subject: 'Transport Desk trial request: ' + data.company, _template: 'table', _captcha: 'false'})});
    if (!response.ok) throw new Error(String(response.status));
    form.reset(); say('Thank you. Your request was sent; you will receive your 90-day keys by email.', 'ok');
  } catch { say('Sending failed. Please try again in a few minutes.', 'err'); }
  finally { button.disabled = false; }
});
document.querySelectorAll('[data-year]').forEach(el => { el.textContent = String(new Date().getFullYear()); });
