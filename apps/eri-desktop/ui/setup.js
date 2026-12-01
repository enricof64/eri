// SPDX-License-Identifier: AGPL-3.0-only
// First-run page. The only local page with IPC (two commands: get_config,
// save_config). No framework, no build step.
const TEXT = {
  en: { title: 'Connect to your ERI server', lead: 'Type the address you use in the browser. It is kept on this computer only.',
        url: 'Server address', shortcut: 'Quick chat shortcut', save: 'Connect', saving: 'Connecting…',
        hint: 'Sign-in happens in this window, with the same account you use on the web.',
        pill: 'Quick chat', classic: 'Old look: the whole chat in a window (default: a single bar)', autostart: 'Open at login (off by default)',
        keep: 'Keep it open when I click elsewhere (close with Esc or the shortcut)', remember: 'Reopen where I left it',
        context: 'Offer the front app and the selected text to the quick chat (off by default)',
        contextHint: 'Only shown as chips you can add or remove; nothing is sent unless you add it. The selected text needs the Accessibility permission.',
        axOn: 'Accessibility: granted', axOff: 'Accessibility: not granted (needed for the selected text).', axGrant: 'Grant…',
        axHelp: 'In System Settings > Privacy & Security > Accessibility, switch ERI Chat on, then reopen this page.',
        menubar: 'Menu bar only, no Dock icon (applies at the next start)' },
  it: { title: 'Collegati al tuo server ERI', lead: 'Scrivi l’indirizzo che usi nel browser. Resta solo su questo computer.',
        url: 'Indirizzo del server', shortcut: 'Scorciatoia chat rapida', save: 'Collega', saving: 'Collego…',
        hint: 'L’accesso avviene in questa finestra, con lo stesso account che usi sul web.',
        pill: 'Chat rapida', classic: 'Aspetto vecchio: tutta la chat in una finestra (predefinito: una sola barra)', autostart: 'Apri all’accesso (spento di default)',
        keep: 'Tienila aperta quando clicco altrove (si chiude con Esc o la scorciatoia)', remember: 'Riaprila dove l’ho lasciata',
        context: 'Offri alla chat rapida l’app in primo piano e il testo selezionato (spento di default)',
        contextHint: 'Compaiono solo come etichette che puoi aggiungere o togliere; non viene inviato nulla se non lo aggiungi. Il testo selezionato richiede il permesso Accessibilità.',
        axOn: 'Accessibilità: concessa', axOff: 'Accessibilità: non concessa (serve per il testo selezionato).', axGrant: 'Concedi…',
        axHelp: 'In Impostazioni di Sistema > Privacy e sicurezza > Accessibilità attiva ERI Chat, poi riapri questa pagina.',
        menubar: 'Solo barra dei menu, senza icona nel Dock (vale dal prossimo avvio)' },
};
const L = TEXT[(navigator.language || 'en').slice(0, 2)] || TEXT.en;
for (const [id, key] of [['t-title', 'title'], ['t-lead', 'lead'], ['t-url', 'url'], ['t-shortcut', 'shortcut'],
                         ['t-save', 'save'], ['t-hint', 'hint'], ['t-pill', 'pill'], ['t-classic', 'classic'], ['t-autostart', 'autostart'], ['t-keep', 'keep'],
                         ['t-remember', 'remember'], ['t-context', 'context'], ['t-context-hint', 'contextHint'], ['t-menubar', 'menubar'],
                         ['ax-grant', 'axGrant']]) document.getElementById(id).textContent = L[key];

const { invoke } = window.__TAURI__.core;
const $ = id => document.getElementById(id);
// SPEC §789.8: usable with no server at all
$('t-local').textContent = (navigator.language || 'en').startsWith('it') ? 'Nessun server? Usa un modello su questo computer' : 'No server? Use a model on this computer';
$('t-local').addEventListener('click', () => invoke('local_open'));

invoke('get_config').then(c => {
  $('url').value = c.server_url || '';
  $('shortcut').value = c.shortcut || '';
  // which app this is: its name, and the shortcut field only where there is a quick chat
  if (c.product) { document.title = c.product; $('product').textContent = c.product; }
  if (c.quick === false) { $('t-shortcut').hidden = true; $('shortcut').hidden = true; }
  // SPEC §518: the quick chat's settings, only in the app that has one
  if (c.quick) {
    $('pill').hidden = false;
    $('classic').checked = c.pill_style === 'classic';
    $('autostart').checked = !!c.autostart;
    $('keep-open').checked = !!c.pill_keep_open;
    $('remember').checked = c.pill_remember_position !== false;
    $('context').checked = !!c.pill_context;
    if (c.macos) {
      $('ax-row').hidden = false; $('menubar-row').hidden = false;
      $('menubar').checked = !!c.menu_bar_only;
      $('ax-state').textContent = c.accessibility ? L.axOn : L.axOff;
      $('ax-grant').hidden = !!c.accessibility;
    }
  }
  if (c.shortcut_error) { $('shortcut-error').textContent = c.shortcut_error; $('shortcut-error').hidden = false; }
}).catch(() => {});

$('ax-grant').addEventListener('click', async () => {
  try { await invoke('request_accessibility'); } catch (x) { /* shown below */ }
  $('ax-state').textContent = L.axHelp; // the grant is given by the person in System Settings; this page cannot see it until reopened
});

$('form').addEventListener('submit', async e => {
  e.preventDefault();
  const btn = $('t-save'), err = $('error');
  err.hidden = true; btn.disabled = true; btn.textContent = L.saving;
  try {
    const pill = $('pill').hidden ? {} : {
      pillStyle: $('classic').checked ? 'classic' : 'bar', autostart: $('autostart').checked, keepOpen: $('keep-open').checked, rememberPosition: $('remember').checked,
      context: $('context').checked, menuBarOnly: $('menubar-row').hidden ? undefined : $('menubar').checked,
    };
    await invoke('save_config', { serverUrl: $('url').value, shortcut: $('shortcut').value, ...pill });
  } catch (x) {
    err.textContent = String(x); err.hidden = false;
  } finally {
    btn.disabled = false; btn.textContent = L.save;
  }
});

// ── Computer use (SPEC §680). Off by default; the switch is HERE, a local page: no server message can turn it on. ──
const CT = {
  en: { legend: 'Computer use (experimental, off by default)', lead: 'Lets ERI ask this app to do things on this computer. Every action is checked here; at level 1 you approve each one in a window on this computer.',
        on: 'Let ERI use this computer', level: 'How much to ask', l1: '1 - ask every time (start here)', l2: '2 - ask the first time, remember for 24 hours', l3: '3 - allowed kinds run on their own, logged',
        stopHint: s => 'Stop at any time: ' + s.replace('Ctrl', 'Control').replace('Alt', 'Option').replace('Super', 'Command').replace('Period', '.') + ' or the «STOP ERI NOW» item in the menu bar.',
        stopped: 'ERI was stopped. Press Re-arm, then switch it on again if you want it.', rearm: 'Re-arm', nogrant: 'Not available yet: sign in again after the server has computer use switched on.',
        locked: 'The screen is locked: every action is refused.', recent: 'Recent actions (what, never contents)', none: 'Nothing yet.' },
  it: { legend: 'Controllo del computer (sperimentale, spento di default)', lead: 'Permette a ERI di chiedere a questa app di fare cose su questo computer. Ogni azione è controllata qui; al livello 1 approvi ognuna in una finestra su questo computer.',
        on: 'Lascia che ERI usi questo computer', level: 'Quanto chiedere', l1: '1 - chiedi sempre (parti da qui)', l2: '2 - chiedi la prima volta, ricorda 24 ore', l3: '3 - i tipi consentiti vanno da soli, con registro',
        stopHint: s => 'Ferma in qualsiasi momento: ' + s.replace('Ctrl', 'Control').replace('Alt', 'Option').replace('Super', 'Command').replace('Period', '.') + ' oppure «STOP ERI NOW» nella barra dei menu.',
        stopped: 'ERI è stato fermato. Premi Riattiva, poi riaccendi se vuoi.', rearm: 'Riattiva', nogrant: 'Non ancora disponibile: accedi di nuovo quando il server ha il controllo del computer attivo.',
        locked: 'Lo schermo è bloccato: ogni azione è rifiutata.', recent: 'Azioni recenti (cosa, mai i contenuti)', none: 'Ancora nulla.' },
};
const C = CT[(navigator.language || 'en').slice(0, 2)] || CT.en;
async function computerPanel() {
  let v;
  try { v = await invoke('get_computer'); } catch (e) { return; }
  $('computer').hidden = false;
  $('c-legend').textContent = C.legend; $('c-lead').textContent = C.lead; $('c-on-t').textContent = C.on; $('c-level-t').textContent = C.level;
  $('c-recent-t').textContent = C.recent; $('c-rearm').textContent = C.rearm;
  [...$('c-level').options].forEach((o, i) => { o.textContent = C['l' + (i + 1)]; });
  $('c-on').checked = v.enabled; $('c-level').value = String(v.level);
  $('c-on').disabled = $('c-level').disabled = v.stopped;
  $('c-rearm').hidden = !v.stopped;
  $('c-state').textContent = v.stopped ? C.stopped : (v.locked ? C.locked : (!v.has_grant ? C.nogrant : C.stopHint(v.stop_shortcut)));
  const ul = $('c-recent'); ul.textContent = '';
  for (const e of v.recent.slice().reverse()) {
    const li = document.createElement('li');
    li.textContent = new Date(e.ts * 1000).toLocaleString() + ' · ' + e.tool + ' · ' + e.decision + (e.status === 'ok' ? '' : ' (' + e.status + ')');
    ul.appendChild(li);
  }
  if (!v.recent.length) { const li = document.createElement('li'); li.textContent = C.none; ul.appendChild(li); }
}
async function computerApply() {
  $('c-error').hidden = true;
  try { await invoke('set_computer', { enabled: $('c-on').checked, level: Number($('c-level').value) }); }
  catch (x) { $('c-error').textContent = String(x); $('c-error').hidden = false; }
  computerPanel();
}
$('c-on').addEventListener('change', computerApply);
$('c-level').addEventListener('change', computerApply);
$('c-rearm').addEventListener('click', async () => { try { await invoke('rearm_computer'); } catch (x) { /* shown by the refresh */ } computerPanel(); });
computerPanel();
