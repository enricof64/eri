// SPDX-License-Identifier: MPL-2.0
// The update window. Bundled page of this app (never a server page). Two commands only: update_state, update_answer.
// Everything from the feed (version, notes, error text) is shown with textContent, never as HTML.
const { invoke } = window.__TAURI__.core;
const $ = id => document.getElementById(id);
const T = {
  en: {
    offer: (n, v) => n + ' ' + v + ' is available', cur: c => 'You have ' + c + '.', notes: 'What’s new',
    install: 'Update and restart', later: 'Later', skip: 'Skip this version', downloading: 'Downloading the update…',
    installing: 'Installing… the app restarts by itself.', of: (a, b) => a + ' of ' + b, retry: 'Try again', close: 'Close',
    failedT: 'The update did not finish', failedS: 'Nothing was changed: you can keep using the current version.',
    uptodate: 'You are up to date', uptodateS: (n, c) => n + ' ' + c + ' is the latest version.',
    checkfail: 'Could not check for updates', checkfailS: 'Check your connection and try again from the menu.',
  },
  it: {
    offer: (n, v) => 'È disponibile ' + n + ' ' + v, cur: c => 'Hai la versione ' + c + '.', notes: 'Novità',
    install: 'Aggiorna e riavvia', later: 'Più tardi', skip: 'Salta questa versione', downloading: 'Scarico l’aggiornamento…',
    installing: 'Installo… l’app si riavvia da sola.', of: (a, b) => a + ' di ' + b, retry: 'Riprova', close: 'Chiudi',
    failedT: 'L’aggiornamento non è finito', failedS: 'Non è stato cambiato nulla: puoi continuare con la versione attuale.',
    uptodate: 'Sei aggiornato', uptodateS: (n, c) => n + ' ' + c + ' è l’ultima versione.',
    checkfail: 'Impossibile cercare aggiornamenti', checkfailS: 'Controlla la connessione e riprova dal menu.',
  },
};
const L = T[(navigator.language || 'en').slice(0, 2)] || T.en;
const mb = n => (n / 1048576).toFixed(1) + ' MB';
let last = '';
if (location.hash === '#notes') $('notes-box').open = true;
function render(v) {
  const sig = JSON.stringify(v);
  if (sig === last) return;
  const phaseChanged = !last || JSON.parse(last).phase !== v.phase;
  last = sig;
  document.title = v.product;
  if (v.product_key) $('logo').src = 'brand/' + v.product_key + '.png';
  const busy = v.phase === 'downloading' || v.phase === 'installing';
  const done = v.phase === 'uptodate' || v.phase === 'checkfail';
  let title, sub;
  if (v.phase === 'uptodate') { title = L.uptodate; sub = L.uptodateS(v.product, v.current); }
  else if (v.phase === 'checkfail') { title = L.checkfail; sub = L.checkfailS; }
  else if (v.phase === 'error') { title = L.failedT; sub = L.failedS; }
  else { title = L.offer(v.product, v.version); sub = v.phase === 'installing' ? L.installing : (v.phase === 'downloading' ? L.downloading : L.cur(v.current)); }
  $('title').textContent = title; $('sub').textContent = sub;
  const hasNotes = (v.phase === 'offer') && !!v.notes;
  $('notes-box').hidden = !hasNotes; $('notes-t').textContent = L.notes; $('notes').textContent = v.notes || '';
  $('progress').hidden = !busy;
  if (busy) {
    const bar = $('bar'), pct = v.total ? Math.min(100, Math.round(100 * v.downloaded / v.total)) : 0;
    bar.classList.toggle('indet', !v.total || v.phase === 'installing');
    $('fill').style.width = (v.total && v.phase === 'downloading') ? pct + '%' : '';
    if (v.total && v.phase === 'downloading') bar.setAttribute('aria-valuenow', String(pct)); else bar.removeAttribute('aria-valuenow');
    $('prog-text').textContent = (v.total && v.phase === 'downloading') ? L.of(mb(v.downloaded), mb(v.total)) : '';
  }
  const showErr = v.phase === 'error' || v.phase === 'checkfail';
  $('error').hidden = !showErr; $('error').textContent = showErr ? v.error : '';
  const main = $('b-main'), later = $('b-later'), skip = $('b-skip');
  $('actions').hidden = busy;
  main.textContent = done ? L.close : (v.phase === 'error' ? L.retry : L.install);
  main.dataset.action = done ? 'close' : (v.phase === 'error' ? 'retry' : 'install');
  later.textContent = L.later; later.hidden = done;
  skip.textContent = L.skip; skip.hidden = v.phase !== 'offer';
  if (phaseChanged && !busy) main.focus();
}
async function refresh() { try { render(await invoke('update_state')); } catch (e) { /* the window is going away */ } }
async function answer(action) { try { await invoke('update_answer', { action }); } catch (e) { /* shown by the next refresh */ } refresh(); }
$('b-main').addEventListener('click', () => answer($('b-main').dataset.action));
$('b-later').addEventListener('click', () => answer('later'));
$('b-skip').addEventListener('click', () => answer('skip'));
document.addEventListener('keydown', e => { if (e.key === 'Escape') { e.preventDefault(); const p = JSON.parse(last || '{}').phase; if (p !== 'downloading' && p !== 'installing') answer('later'); } });
refresh();
setInterval(refresh, 250);
