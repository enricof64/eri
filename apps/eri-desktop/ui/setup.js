// SPDX-License-Identifier: MPL-2.0
// First-run page. The only local page with IPC (two commands: get_config,
// save_config). No framework, no build step.
const TEXT = {
  en: { title: 'Connect to your ERI server', lead: 'Type the address you use in the browser. It is kept on this computer only.',
        url: 'Server address', shortcut: 'Quick chat shortcut', save: 'Connect', saving: 'Connecting…',
        hint: 'Sign-in opens in your browser, with the same account you use on the web.',
        adv: 'Advanced', recPress: 'Press the keys…', recNone: 'Click to record', recReset: 'Reset', recHint: 'Use at least one modifier key. Esc cancels.',
        recNeedMod: 'Add a modifier key (Command, Control, Option or Shift).',
        urlOk: o => 'Will connect to ' + o, urlHttp: 'Not encrypted: sign-in and the microphone need an https address.',
        urlBad: { empty: '', scheme: 'Only http and https addresses are allowed.', cred: 'Leave out the user name and password.', bad: 'This does not look like an address.' },
        pill: 'Quick chat', classic: 'Old look: the whole chat in a window (default: a single bar)', autostart: 'Open at login (off by default)',
        keep: 'Keep it open when I click elsewhere (close with Esc or the shortcut)', remember: 'Reopen where I left it',
        context: 'Offer the front app and the selected text to the quick chat (off by default)',
        contextHint: 'Only shown as chips you can add or remove; nothing is sent unless you add it. The selected text needs the Accessibility permission.',
        axOn: 'Accessibility: granted', axOff: 'Accessibility: not granted (needed for the selected text).', axGrant: 'Grant…',
        axHelp: 'In System Settings > Privacy & Security > Accessibility, switch ERI Chat on, then reopen this page.',
        menubar: 'Menu bar only, no Dock icon (applies at the next start)' },
  it: { title: 'Collegati al tuo server ERI', lead: 'Scrivi l’indirizzo che usi nel browser. Resta solo su questo computer.',
        url: 'Indirizzo del server', shortcut: 'Scorciatoia chat rapida', save: 'Collega', saving: 'Collego…',
        hint: 'L’accesso si apre nel browser, con lo stesso account che usi sul web.',
        adv: 'Avanzate', recPress: 'Premi i tasti…', recNone: 'Clicca per registrare', recReset: 'Ripristina', recHint: 'Serve almeno un tasto modificatore. Esc annulla.',
        recNeedMod: 'Aggiungi un tasto modificatore (Comando, Control, Opzione o Maiusc).',
        urlOk: o => 'Mi collego a ' + o, urlHttp: 'Non cifrato: accesso e microfono richiedono un indirizzo https.',
        urlBad: { empty: '', scheme: 'Sono ammessi solo indirizzi http e https.', cred: 'Togli nome utente e password.', bad: 'Non sembra un indirizzo.' },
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
                         ['ax-grant', 'axGrant'], ['t-adv', 'adv'], ['rec-reset', 'recReset'], ['rec-hint', 'recHint']]) document.getElementById(id).textContent = L[key];

const { invoke } = window.__TAURI__.core;
if (location.hash === '#advanced') document.getElementById('adv').open = true;
const $ = id => document.getElementById(id);
// SPEC §789.8: usable with no server at all
$('t-local').textContent = (navigator.language || 'en').startsWith('it') ? 'Nessun server? Usa un modello su questo computer' : 'No server? Use a model on this computer';
$('t-local').addEventListener('click', () => invoke('local_open'));


// ── address check: the same rules as config.rs (normalize_server_url), shown while typing. Rust stays the judge. ──
const BADGE = { ok: '<path d="M4 10.5l4 4 8-9"/>', warn: '<path d="M10 3l8 14H2z"/><path d="M10 8v4M10 14.5v.01"/>', bad: '<circle cx="10" cy="10" r="7.5"/><path d="M7 7l6 6M13 7l-6 6"/>' };
function isPrivateHost(h) {
  const p = h.split('.');
  if (h === 'localhost' || /\.(local|lan|internal)$/.test(h) || h.endsWith('.home.arpa') || !h.includes('.')) return true;
  if (p.length === 4 && p.every(x => /^\d+$/.test(x))) { const [a, b] = p.map(Number); return a === 10 || a === 127 || (a === 192 && b === 168) || (a === 172 && b >= 16 && b <= 31); }
  return false;
}
function parseAddress(raw) {
  const s = raw.trim();
  if (!s) return { state: '', msg: '' };
  let u;
  try {
    const m = s.match(/^([a-z][a-z0-9+.-]*):\/\//i);
    if (m && !/^https?$/i.test(m[1])) return { state: 'bad', msg: L.urlBad.scheme };
    let withScheme = s;
    if (!m) {
      let host = s.split(/[/?#]/)[0].replace(/:\d+$/, '');
      withScheme = (isPrivateHost(host) ? 'http' : 'https') + '://' + s;
    }
    u = new URL(withScheme);
  } catch (e) { return { state: 'bad', msg: L.urlBad.bad }; }
  if (u.username || u.password) return { state: 'bad', msg: L.urlBad.cred };
  if (!u.hostname) return { state: 'bad', msg: L.urlBad.bad };
  const proto = u.protocol.replace(':', '');
  if (proto === 'http' && !isPrivateHost(u.hostname)) return { state: 'warn', msg: L.urlHttp, origin: u.origin };
  return { state: 'ok', msg: L.urlOk(u.origin), origin: u.origin };
}
function checkUrl() {
  const r = parseAddress($('url').value);
  const f = $('url-field');
  if (r.state) f.dataset.state = r.state; else delete f.dataset.state;
  const badge = $('badge');
  while (badge.firstChild) badge.removeChild(badge.firstChild);
  if (r.state) { // a fixed icon table, never page data
    const tmp = new DOMParser().parseFromString('<svg xmlns="http://www.w3.org/2000/svg">' + BADGE[r.state] + '</svg>', 'image/svg+xml').documentElement;
    for (const n of [...tmp.childNodes]) badge.appendChild(document.importNode(n, true));
  }
  $('url-note').textContent = r.msg;
  $('url-note').className = 'note' + (r.state === 'bad' ? ' bad' : r.state === 'warn' ? ' warn' : '');
  $('error').hidden = true;
}
$('url').addEventListener('input', checkUrl);

// ── shortcut recorder: builds a string the global-shortcut parser accepts (same format as DEFAULT_SHORTCUT) ──
const DEFAULT_SHORTCUT = 'CommandOrControl+Shift+Space';
const IS_MAC = /Mac/i.test(navigator.platform || '');
const SYMBOL = IS_MAC ? { CommandOrControl: '⌘', Command: '⌘', Control: '⌃', Alt: '⌥', Shift: '⇧', Space: 'Space', Comma: ',', Period: '.', Slash: '/', Semicolon: ';', Quote: '’', Minus: '-', Equal: '=', Backquote: '`', BracketLeft: '[', BracketRight: ']', Backslash: '\\' } : { CommandOrControl: 'Ctrl', Command: 'Win', Control: 'Ctrl', Alt: 'Alt', Shift: 'Shift' };
function setShortcut(v) {
  $('shortcut').value = v;
  const box = $('rec-text'); box.textContent = '';
  if (!v) { const s = document.createElement('span'); s.className = 'ph'; s.textContent = L.recNone; box.appendChild(s); return; }
  for (const part of v.split('+')) { const k = document.createElement('kbd'); k.textContent = SYMBOL[part] || part; box.appendChild(k); }
}
function keyName(e) {
  const c = e.code;
  if (/^Key[A-Z]$/.test(c)) return c.slice(3);
  if (/^Digit\d$/.test(c)) return c.slice(5);
  if (/^F\d{1,2}$/.test(c) || /^Arrow/.test(c) || ['Space', 'Enter', 'Tab', 'Backspace', 'Home', 'End', 'PageUp', 'PageDown'].includes(c)) return c;
  // punctuation keys keep their code names (Comma, Period…): the shortcut parser reads those, not the characters
  return ['Comma', 'Period', 'Slash', 'Semicolon', 'Quote', 'Minus', 'Equal', 'Backquote', 'BracketLeft', 'BracketRight', 'Backslash'].includes(c) ? c : '';
}
let recording = false;
function stopRec() { recording = false; $('rec').removeAttribute('data-on'); setShortcut($('shortcut').value); }
$('rec').addEventListener('click', () => {
  if (recording) return stopRec();
  recording = true; $('rec').dataset.on = '1'; $('rec-text').textContent = L.recPress; $('shortcut-error').hidden = true;
});
$('rec').addEventListener('blur', () => { if (recording) stopRec(); });
$('rec').addEventListener('keydown', e => {
  if (!recording) return;
  e.preventDefault(); e.stopPropagation();
  if (e.key === 'Escape') return stopRec();
  if (['Meta', 'Control', 'Alt', 'Shift'].includes(e.key)) return;
  const key = keyName(e);
  const mods = [];
  if (e.metaKey) mods.push(IS_MAC ? 'CommandOrControl' : 'Command');
  if (e.ctrlKey) mods.push(IS_MAC ? 'Control' : 'CommandOrControl');
  if (e.altKey) mods.push('Alt');
  if (e.shiftKey) mods.push('Shift');
  if (!key || !mods.length) { const w = $('shortcut-error'); w.textContent = L.recNeedMod; w.hidden = false; return; }
  const v = [...mods, key].join('+');
  recording = false; $('rec').removeAttribute('data-on'); $('shortcut-error').hidden = true; setShortcut(v);
});
$('rec-reset').addEventListener('click', () => { stopRec(); setShortcut(DEFAULT_SHORTCUT); });

invoke('get_config').then(c => {
  $('url').value = c.server_url || '';
  
  // which app this is: its name, and the shortcut field only where there is a quick chat
  if (c.product) { document.title = c.product; $('product').textContent = c.product; }
  if (c.product_key) $('logo').src = 'brand/' + c.product_key + '.png';
  setShortcut(c.shortcut || DEFAULT_SHORTCUT);
  checkUrl();
  // SPEC §518: the quick chat's settings, only in the app that has one
  if (c.quick) {
    $('pill').hidden = false; $('adv').hidden = false;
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
  if (c.shortcut_error) { $('shortcut-error').textContent = c.shortcut_error; $('shortcut-error').hidden = false; $('adv').open = true; }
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
  $('computer').hidden = false; $('adv').hidden = false;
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
