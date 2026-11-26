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
