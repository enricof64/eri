// First-run page. The only local page with IPC (two commands: get_config,
// save_config). No framework, no build step.
const TEXT = {
  en: { title: 'Connect to your ERI server', lead: 'Type the address you use in the browser. It is kept on this computer only.',
        url: 'Server address', shortcut: 'Quick chat shortcut', save: 'Connect', saving: 'Connecting…',
        hint: 'Sign-in happens in this window, with the same account you use on the web.' },
  it: { title: 'Collegati al tuo server ERI', lead: 'Scrivi l’indirizzo che usi nel browser. Resta solo su questo computer.',
        url: 'Indirizzo del server', shortcut: 'Scorciatoia chat rapida', save: 'Collega', saving: 'Collego…',
        hint: 'L’accesso avviene in questa finestra, con lo stesso account che usi sul web.' },
};
const L = TEXT[(navigator.language || 'en').slice(0, 2)] || TEXT.en;
for (const [id, key] of [['t-title', 'title'], ['t-lead', 'lead'], ['t-url', 'url'], ['t-shortcut', 'shortcut'],
                         ['t-save', 'save'], ['t-hint', 'hint']]) document.getElementById(id).textContent = L[key];

const { invoke } = window.__TAURI__.core;
const $ = id => document.getElementById(id);

invoke('get_config').then(c => {
  $('url').value = c.server_url || '';
  $('shortcut').value = c.shortcut || '';
  // which app this is: its name, and the shortcut field only where there is a quick chat
  if (c.product) { document.title = c.product; $('product').textContent = c.product; }
  if (c.quick === false) { $('t-shortcut').hidden = true; $('shortcut').hidden = true; }
}).catch(() => {});

$('form').addEventListener('submit', async e => {
  e.preventDefault();
  const btn = $('t-save'), err = $('error');
  err.hidden = true; btn.disabled = true; btn.textContent = L.saving;
  try {
    await invoke('save_config', { serverUrl: $('url').value, shortcut: $('shortcut').value });
  } catch (x) {
    err.textContent = String(x); err.hidden = false;
  } finally {
    btn.disabled = false; btn.textContent = L.save;
  }
});
