import { api } from './api.js';
import { escHtml, toast, closeSheets, openSheet, agoText, icon, orb } from './ui.js';
import { t, n, has, applyStatic, mountLanguagePicker } from './i18n.js';
import * as SS from './space-state.js';
import { initSpaces, spaceName, toggleWorkMode, render as renderSpaces } from './spaces.js';
import * as SM from './shell-model.js';
import * as M from './work/model.js';
import { isWikiHash } from './tabs/wiki-model.js';
import { takeGithubReturn } from './github-return.js';
import { takeMcpOauthReturn } from './mcp-oauth-return.js';
import { takeGoogleReturn } from './google-return.js';
import { takeSettingsLink, takeStudioLink, takeBoardLink } from './settings-link.js';
// Registers <eri-orb> (DESIGN.md §3). A side-effect import: no exports.
import './orb.js';

export const state = {
  user: localStorage.getItem('sb-user') || '',
  users: [],
  // `scoped` = true quando /v1/users/ ha filtrato la lista sul chiamante:
  // vediamo solo noi stessi, i nostri gruppi e gli agenti concessi. false =
  // lista completa (amministratore o token di servizio).
  scoped: false,
  // utente "proprio" del chiamante secondo l'API (con lista filtrata è sé stesso)
  primary: '',
  // A Wiki deep link (`#wiki/<id>`) opens the Wiki, whatever was open last.
  tab: isWikiHash(location.hash) ? 'wiki' : (localStorage.getItem('sb-tab') || null),
  // The section a page should open on (Lavoro's Altro), set by a tile/link,
  // and the work space it is about (a project page's «Gestisci»): one visit.
  section: '',
  sectionSpace: '',
};

// The sections, the sidebar groups, the mobile bar and the «Altro» sheet live
// in js/shell-model.js (pure, tested). «Modalità Lavoro» (SPEC §131) puts the
// work navigation first and hides nothing; without it, and with spaces off,
// the menu is the usual one.
const tabDef = SM.tabDef;
// L'archivio di uno spazio di lavoro (SPEC §56.2) si sceglie DENTRO le sezioni
// che lo sanno leggere (Memorie, Documenti, Diario, Sessioni, Cerca: le chip
// dell'archivio offrono anche gli spazi). Non è uno spazio «attivo»: fuori da
// quelle sezioni l'archivio torna quello della persona, e nulla viene salvato.
// `workArchive`: l'id dello spazio scelto ('' = l'archivio della persona);
// `personalUser`: l'archivio della persona mentre se ne legge uno di lavoro.
let workArchive = '';
let personalUser = '';
/** The person's own archive, also while a section reads a work space's. */
export const personUser = () => personalUser || state.user;
const tabLabel = id => t(`nav.tab.${id}`);
const modules = {};

export async function loadUsers() {
  let d;
  try {
    d = await api('/v1/users/?active=true');
  } catch {
    // Fallback offline: assumiamo la posizione più prudente, cioè lista filtrata
    // con il solo utente corrente. Così non inventiamo utenti che non esistono e
    // il selettore resta nascosto (una sola posizione = nessun interruttore).
    const me = state.user || 'owner';
    d = { results: [{ user_id: me, display_name: me, kind: 'human', is_self: true }],
          primary: me, scoped: true };
  }
  state.users  = Array.isArray(d.results) ? d.results : [];
  state.scoped = d.scoped === true;
  // In lista filtrata `primary` è l'utente stesso; in lista completa è l'utente
  // principale del sistema. In entrambi i casi è il default sicuro su cui
  // ricadere. `is_self` esiste solo nelle liste filtrate: fallback all'ordine.
  state.primary = d.primary
                || state.users.find(u => u.is_self)?.user_id
                || state.users[0]?.user_id || 'owner';

  // `sb-user` viene da localStorage e può essere rimasto lì da una sessione
  // amministrativa: se punta a un utente che oggi non è più visibile, ogni tab
  // interrogherebbe l'API per quell'utente e riceverebbe 403. Lo correggiamo
  // subito, prima che showTab() faccia partire il primo caricamento.
  // Un profilo altrui o un agente non sono mai un archivio selezionabile (2026-11-18):
  // un `sb-user` rimasto da una vecchia chip torna alla persona. Resta valido
  // solo lo scope condiviso (Family), e solo dove si mostrano dati condivisi.
  // Mentre una sezione legge l'archivio di uno spazio di lavoro, quello è lo
  // scope dello spazio, che la lista delle persone non elenca mai (SPEC
  // §49.3): non è un archivio sparito.
  if (!personalUser) {
    const keep = SM.allowedScopeUser(state.user, state.users, selfId());
    if (state.user !== keep) {
      state.user = keep;
      try { localStorage.setItem('sb-user', keep); } catch { /* private mode */ }
    }
  }
  renderUserSwitch();
  renderIdentity();
}

/** The signed-in person: `is_self` in a filtered list, else the primary. */
const selfId = () => state.users.find(u => u.is_self)?.user_id || state.primary;

// Una persona non è mai una chip (2026-11-18): chi amministra entra nel profilo
// di un'altra persona da Impostazioni → Gestisci utenti («Configura come»). Qui
// resta solo lo scope condiviso (`shared`, es. family), offerto nelle sezioni
// che mostrano dati condivisi e reso come «Family (condivisa)»: è un archivio,
// non un profilo. Gli agenti non sono selezionabili (diagnostica: Impostazioni).
// L'etichetta viene da `user.kind_hint.<kind>` — chiave derivata, non scritta a
// mano: il linter la riconosce dal prefisso e un `kind` nuovo lato API si
// traduce aggiungendo una riga ai file di lingua, senza toccare questo file.
// `kind_hint` e non `kind`: qui serve una *descrizione* da tooltip ("memoria di
// un agente AI"), mentre `user.kind.*` è il nome breve del tipo ("assistente
// AI") che la scheda Impostazioni usa in un menu a tendina e in un'etichetta.
// Stessa parola dell'API, due ruoli diversi, due chiavi.
// `◈` al posto di `🤖` per l'agente: era l'ultima emoji rimasta nella shell, e
// il glifo è quello che la specifica assegna agli archivi non-persona.
const KIND_META = {
  human:  { icon: '',   hint: false },
  shared: { icon: '', hint: true  },
  agent:  { icon: '', hint: true  },
};

/** The work spaces whose archive the open section can read (SPEC §56.2). */
const archiveSpaces = () => (SM.ARCHIVE_TABS.includes(state.tab) ? SS.workSpaces().filter(s => s.scope_id) : []);

function renderUserSwitch() {
  const list = SM.scopeChoices(state.users, selfId(), state.tab);
  const works = archiveSpaces();
  // Un selettore con una sola posizione non è un selettore. Se resta un solo
  // utente selezionabile lo nascondiamo del tutto: è anche il segnale visivo
  // corretto in modalità isolata — non deve trapelare che ne esistano altri.
  // La Chat parla sempre come la persona autenticata: lì il selettore mentirebbe.
  const show = SM.userSwitchShown(list.length + works.length, state.tab);
  let html = '', prevKind = null;
  for (const u of list) {
    const meta = KIND_META[u.kind] || KIND_META.human;
    const human = u.kind === 'human' || !KIND_META[u.kind];
    if (prevKind === 'human' && !human)
      html += `<span class="user-switch-sep" aria-hidden="true">·</span>`;
    prevKind = human ? 'human' : 'other';
    const active = u.user_id === state.user;
    const label = u.display_name || u.user_id;
    const title = meta.hint ? `${label} — ${t(`user.kind_hint.${u.kind}`)}` : label;
    // «Family (shared)»: a shared scope is data, not a profile — it reads as such.
    const chipText = u.kind === 'shared' ? t('user.shared_label', { name: label }) : u.user_id;
    // Il bordo tratteggiato degli archivi era `style="border-style:dashed"`
    // inline. Ora è una classe: il bordo cambia colore col tema e con lo stato
    // attivo, e un valore che dipende dal tema non può stare inline
    // (UI refactor plan §2.3). Lo stesso vale per il separatore.
    html += `<button class="user-chip${active ? ' active' : ''}${human ? '' : ' user-chip--archive'}"
      data-user="${escHtml(u.user_id)}" data-kind="${escHtml(u.kind || 'human')}"
      title="${escHtml(title)}" aria-pressed="${active}"
      >${meta.icon}${escHtml(chipText)}</button>`;
  }
  // The work spaces' archives, in the sections that read them (SPEC §131): the
  // space's name only with two or more work spaces (SPEC §95.10).
  if (works.length) html += `<span class="user-switch-sep" aria-hidden="true">·</span>`;
  for (const sp of works) {
    const active = sp.scope_id === state.user;
    const label = works.length > 1 ? spaceName(sp) : t('app.space.work');
    html += `<button class="user-chip user-chip--archive${active ? ' active' : ''}" data-archive-space="${escHtml(sp.id)}"
      title="${escHtml(t('app.lens.archive', { name: label }))}" aria-pressed="${String(active)}">${escHtml(label)}</button>`;
  }
  for (const id of ['user-switch', 'user-switch-m']) {
    const el = document.getElementById(id);
    if (!el) continue;
    el.innerHTML = show ? html : '';
    el.hidden = !show;
    // `.user-switch` ha `display:flex` in desktop.css/mobile.css, che vince sul
    // display:none dell'attributo `hidden`: senza questo inline resterebbe un
    // contenitore vuoto con il suo margine. Il CSS non è modificabile da qui.
    el.style.display = show ? '' : 'none';
  }
}

export async function setUser(u) {
  // Difesa: le chip sono l'unico modo per arrivare qui, ma un utente fuori dalla
  // lista visibile porterebbe solo a una raffica di 403. Meglio ignorarlo.
  if (state.users.length && !state.users.some(x => x.user_id === u)) {
    toast(t('app.user_unavailable', { user: u }));
    return;
  }
  // A person's chip leaves a work space's archive (SPEC §131).
  workArchive = ''; personalUser = '';
  state.user = u; localStorage.setItem('sb-user', u);
  renderUserSwitch();
  modules[state.tab]?.refresh?.();
  updateBadges();
  // I conteggi di /v1/stats sono per utente («772 memorie» è di alice, non di
  // bob): cambiare archivio senza invalidare la cache lascerebbe in topbar i
  // numeri dell'utente precedente, che è il tipo di errore che nessuno nota.
  // Si azzera anche lo snapshot, non solo la promise: se la fetch nuova fallisce
  // il sottotitolo deve tornare nudo, non restare a raccontare l'utente di prima.
  statsCache = null;
  statsSnapshot = null;
  renderTopbar(state.tab);
  brainStats().then(() => renderTopbar(state.tab)).catch(() => { /* sottotitolo nudo */ });
}

/**
 * The archive the section reads: a work space's when the section can read it
 * and one is chosen there, else the person's. True when it changed.
 */
function applyArchive(tab) {
  const sp = SM.ARCHIVE_TABS.includes(tab) ? SS.spaceById(workArchive) : null;
  const before = state.user;
  if (sp && sp.scope_id) {
    if (!personalUser) personalUser = state.user;
    state.user = sp.scope_id;
  } else if (personalUser) {
    state.user = personalUser;
    personalUser = '';
  }
  if (state.user === before) return false;
  statsCache = null; statsSnapshot = null;
  return true;
}

/** An archive chip of a work space (SPEC §131): read that space here. */
function setArchiveSpace(id) {
  if (!SS.spaceById(id)) return;
  workArchive = id;
  if (!applyArchive(state.tab)) return;
  renderUserSwitch();
  modules[state.tab]?.refresh?.();
  renderTopbar(state.tab);
  brainStats().then(() => renderTopbar(state.tab)).catch(() => { /* sottotitolo nudo */ });
}

// ── /v1/stats e /v1/health/services: una fetch, più lettori ──────────────────
// Entrambe servono a due posti diversi: stats ai KPI di Oggi *e* ai sottotitoli
// della topbar, health alla card «Salute sistema» *e* alla pill qui sopra.
// Senza cache sarebbero quattro chiamate per un caricamento, e /v1/stats scandisce
// due tabelle grandi (UI refactor plan §7.8). La cache è una promise e
// non il suo risultato: due lettori che partono insieme condividono la stessa
// richiesta invece di farne due.
let statsCache = null;
let healthCache = null;

/** Statistiche del brain per l'utente attivo. `force` rifà la fetch. */
export function brainStats(force) {
  if (force || !statsCache)
    statsCache = api(`/v1/stats?user_id=${encodeURIComponent(state.user)}`)
      .then(s => { statsSnapshot = s; return s; })
      .catch(e => { statsCache = null; throw e; });   // un errore non si mette in cache
  return statsCache;
}

// /v1/today: the same call fed Oggi's cards and the nav badges, and both fired it
// (plus a third time from the boot chain): three requests, each making the server
// crawl the CRM. One promise per person, reused until 15 s after it settled; `force` (entering Oggi,
// or after a write) starts a new one. Keyed by user because the badges read the
// PERSON's day while a work space may be the archive on screen.
const TODAY_FRESH_MS = 15000;
const todayCache = new Map();

/** The «Oggi» aggregate of `user`. */
export function brainToday(user, force) {
  const hit = todayCache.get(user);
  // Freshness runs from when the answer ARRIVED: an in-flight request is always
  // reusable, however slow it is (a page that takes 30 s must not fire a second
  // call the moment the first is still open).
  if (!force && hit && (hit.at === 0 || Date.now() - hit.at < TODAY_FRESH_MS)) return hit.p;
  const entry = { at: 0, p: null };
  entry.p = api(`/v1/today?user_id=${encodeURIComponent(user)}`)
    .then(d => { entry.at = Date.now(); return d; },
          e => { if (todayCache.get(user) === entry) todayCache.delete(user); throw e; });
  todayCache.set(user, entry);
  return entry.p;
}

/** Stato dei servizi. Non dipende dall'utente: è lo stesso brain per tutti. */
export function brainHealth(force) {
  if (force || !healthCache)
    healthCache = api('/v1/health/services').catch(e => { healthCache = null; throw e; });
  return healthCache;
}

// An address `#wiki/<id>` pasted or followed while another section is open.
window.addEventListener('hashchange', () => {
  if (isWikiHash(location.hash) && state.tab !== 'wiki') showTab('wiki');
});

export async function showTab(id) {
  // An old id of a settings page opens Impostazioni on that sub-section.
  if (SM.SETTINGS_ALIASES[id]) { try { localStorage.setItem('sb-set-section', SM.SETTINGS_ALIASES[id]); } catch { /* private mode */ } }
  id = SM.ALIASES[id] || id;
  // A section that does not exist lands on its «Oggi» (Oggi Lavoro with
  // «Modalità Lavoro»): handoff §5, approved Lavoro shell.
  if (!SM.tabAllowed(id, SS.hasWorkSpaces())) id = SM.landing(SS.workMode());
  // «eri» is the mobile conversation: on a desktop screen the dock does it.
  if ((tabDef(id) || {}).mobileOnly && matchMedia('(min-width: 900px)').matches) {
    import('./dock.js').then(m => m.toggleDock(true));
    id = state.tab && state.tab !== id ? state.tab : 'oggi';
  }
  state.tab = id; localStorage.setItem('sb-tab', id);
  // The Wiki's address belongs to the Wiki: leaving it must not leave `#wiki/…`
  // behind, or a reload on another section would bounce back.
  if (id !== 'wiki' && isWikiHash(location.hash)) {
    try { history.replaceState(null, '', location.pathname + location.search); } catch { /* ok */ }
  }
  // A new page says again which space it shows (SPEC §131).
  SS.setPageSpace('');
  // A shared scope («Family») is offered only where shared data is shown: leaving
  // those sections goes back to the person's own archive.
  const sharedNow = state.users.find(u => u.user_id === state.user && u.kind === 'shared');
  if (sharedNow && !SM.SHARED_SCOPE_TABS.includes(id)) {
    state.user = selfId();
    try { localStorage.setItem('sb-user', state.user); } catch { /* private mode */ }
    statsCache = null; statsSnapshot = null;
  }
  // The archive follows the section: a work space's only where it was chosen.
  applyArchive(id);
  renderUserSwitch();
  // The dock hides on the Chat tab (the chat is the same conversation, wider).
  // NOT `data-tab`: the click handler finds tabs with closest("[data-tab]"),
  // and <html> would match every click on the page.
  document.documentElement.dataset.activeTab = id;
  closeSheets();
  document.getElementById('btn-more')?.setAttribute('aria-expanded', 'false');
  markActive(id);
  renderTopbar(id);
  import('./dock.js').then(m => m.setDockPage(id, t(`topbar.${id}.title`, null, tabLabel(id)))).catch(() => {});
  // Aprire Oggi è l'atto con cui si chiede «com'è la situazione adesso»: è il
  // solo momento in cui vale la pena rifare le due fetch condivise invece di
  // servire la cache. Il rinfresco è QUI e non in oggi.js perché deve avvenire
  // *prima* che il modulo venga importato: così la scheda trova già la promise
  // nuova e non fa una terza chiamata per conto suo.
  if (id === 'oggi') {
    brainStats(true).then(() => renderTopbar(state.tab)).catch(() => { /* sottotitolo nudo */ });
    brainHealth(true).then(renderStatusPill).catch(hideStatusPill);
    // Start the day's aggregate now too, not after the tab's module has loaded.
    brainToday(state.user, true).catch(() => { /* the card shows its own error */ });
  }
  const main = document.getElementById('main');
  // fresh container per init: listeners attached by tab modules die with it
  // (init runs on every tab switch — attaching to #main would accumulate)
  main.innerHTML = '';
  const container = document.createElement('div');
  // `sb-rise` a ogni ingresso di sezione: 250 ms di opacità e 6px di
  // scorrimento. Sta sul contenitore e non su #main perché #main non viene
  // ricreato, e un'animazione su un nodo che resta non riparte. Il blocco
  // prefers-reduced-motion in tokens.css la spegne del tutto.
  container.className = 'tab-enter';
  // Loading: the orb thinking (DESIGN.md §3, «placeholder / loading»).
  container.innerHTML = `<div class="empty tab-loading">${orb(56, { mode: 'thinking', nohalo: true })}</div>`;
  main.appendChild(container);
  try {
    modules[id] ??= await import(`./tabs/${id}.js`);
    await modules[id].init(container);
  } catch (e) {
    container.innerHTML = `<div class="empty">${escHtml(
      t('app.tab_load_failed', { tab: tabLabel(id), message: e.message }))}</div>`;
  }
  // The page has said which space it shows: the dock follows it (SPEC §131).
  import('./dock.js').then(m => m.followSpace()).catch(() => {});
  // tornare su Oggi è il momento naturale per rinfrescare i badge proattivi
  if (id === 'oggi') updateBadges();
}

/**
 * The work archive the sections start on: with «Modalità Lavoro», the first
 * (or only) work space's; without it, the person's own.
 */
function defaultArchive() {
  workArchive = SS.workMode() ? ((SS.workSpaces().find(s => s.scope_id) || {}).id || '') : '';
}

/** «Modalità Lavoro» was turned on or off (SPEC §131): the shell, not the data. */
async function onLensChange() {
  defaultArchive();
  renderNavs();
  // On: the work home. Off: stay, unless on a section that only the work
  // navigation lists (it stays reachable from Progetti).
  const workOnly = ['lavoro', 'ticket', 'altro'];
  await showTab(SS.workMode() ? 'lavoro' : (workOnly.includes(state.tab) ? 'oggi' : state.tab || 'oggi'));
}

// «Modalità Lavoro» on the desktop sidebar too (SPEC §131.1): the mobile sheet
// had the only toggle, so on a wide screen the lens could not be left.
function navLensToggle(lens) {
  return `
    <div class="nav-group nav-group--lens">
      <button type="button" data-action="work-mode" class="nav-item${lens ? ' active' : ''}" aria-pressed="${String(lens)}">
        ${icon(lens ? 'logout' : 'work', { cls: 'nav-icon' })}
        <span class="nav-label">${escHtml(lens ? t('app.lens.exit') : t('app.lens.label'))}</span>
      </button>
    </div>`;
}

function renderNavs() {
  // `x` and not `t` as the map's parameter: `t` would shadow i18n's t().
  const lens = SS.workMode();
  const hw = SS.hasWorkSpaces();
  const html = SM.navGroups(lens, hw, needsYouOn).map(g => `
    <div class="nav-group">
      <div class="nav-group-label">${escHtml(t(`nav.group.${g.group}`))}</div>
      ${g.items.map(x => `
        <button type="button" data-tab="${escHtml(x.id)}" class="nav-item">
          ${icon(x.icon, { cls: 'nav-icon' })}
          <span class="nav-label">${escHtml(tabLabel(x.id))}</span>
          ${x.beta ? `<span class="nav-beta">${escHtml(t('nav.beta'))}</span>` : ''}
          <span class="nav-badge" data-badge-tab="${escHtml(x.id)}" hidden></span>
        </button>`).join('')}
    </div>`).join('') + (hw ? navLensToggle(lens) : '');
  document.getElementById('nav-desktop').innerHTML = html;
  renderBottomNav(hw);
  renderSheet(hw);
  markActive(state.tab);
  mountOrbs();
}

// The orb slots of the shell (DESIGN.md §3). All of them are «live»: they
// follow ERI's state (js/orb-ui.js setEriMode).
const ORB_SLOTS = {
  brand:  () => orb(30, { nohalo: true, live: true }),
  topbar: () => orb(28, { nohalo: true, core: 0.6, live: true }),
  head:   () => orb(28, { nohalo: true, live: true }),
  nav:    () => orb(64, { core: 0.6, live: true }),
};
function mountOrbs() {
  document.querySelectorAll('[data-orb]').forEach(el => {
    if (!el.firstElementChild && ORB_SLOTS[el.dataset.orb]) el.innerHTML = ORB_SLOTS[el.dataset.orb]();
  });
}

// ── Mobile (PWA): the floating bottom bar and the «Altro» sheet ─────────────
// The bar: two sections, the raised ERI orb, two more («Altro» opens the
// sheet). Its items depend on the space (js/shell-model.js).
function renderBottomNav(hasWork = false) {
  const el = document.getElementById('bottom-nav');
  if (!el) return;
  el.innerHTML = SM.bottomItems(SS.workMode(), hasWork).map(x => {
    if (x.action === 'eri')
      return `<button type="button" class="bn-orb" data-action="eri-mobile" aria-label="${escHtml(t('nav.talk_to_assistant'))}">
        <span class="bn-orb-mark" data-orb="nav" aria-hidden="true"></span></button>`;
    if (x.action === 'more')
      return `<button type="button" class="bn-item" id="btn-more" aria-haspopup="dialog" aria-expanded="false">
        ${icon(x.icon, { cls: 'bn-icon' })}<span class="bn-label">${escHtml(t('nav.more'))}</span></button>`;
    return `<button type="button" class="bn-item" data-tab="${escHtml(x.id)}">
      ${icon(x.icon, { cls: 'bn-icon' })}<span class="bn-label">${escHtml(tabLabel(x.id))}</span>
      <span class="nav-badge" data-badge-tab="${escHtml(x.id)}" hidden></span></button>`;
  }).join('');
}

// The sheet: the lens it shows, the archive chips (they were in the old
// mobile header), a 4-column grid of the other sections, the language.
function renderSheet(hasWork = false) {
  const el = document.getElementById('sheet-more');
  if (!el) return;
  const lens = SS.workMode();
  const tilesHtml = SM.sheetItems(lens, hasWork, needsYouOn).map(sheetTile).join('');
  el.innerHTML = `
    <div class="sheet-handle" aria-hidden="true"></div>
    <div class="sheet-head">
      <h2 class="sheet-title">${escHtml(t('nav.more'))}</h2>
      <span class="sheet-space">${escHtml(lens ? t('app.lens.on') : t('app.space.sheet_personal'))}</span>
    </div>
    <div id="user-switch-m" class="user-switch user-switch--sheet" role="group" aria-label="${escHtml(t('app.active_user'))}"></div>
    <div class="sheet-grid">${tilesHtml}</div>
    <div class="sheet-foot" id="lang-switch-m"></div>`;
  mountLanguagePicker(document.getElementById('lang-switch-m'));
  renderUserSwitch();
}

// A tile of the sheet: a section, a section of Lavoro's Altro, or the
// «Modalità Lavoro» toggle.
function sheetTile(x) {
  if (x.action === 'work-mode') {
    const on = SS.workMode();
    return `<button type="button" class="sheet-tile${on ? ' active' : ''}" data-action="work-mode" aria-pressed="${String(on)}">
      ${icon(x.icon, { cls: 'sheet-tile-icon' })}<span class="sheet-tile-label">${escHtml(t('app.lens.label'))}</span></button>`;
  }
  if (x.section)
    return `<button type="button" class="sheet-tile" data-tab="altro" data-section="${escHtml(x.section)}">
      ${icon(x.icon, { cls: 'sheet-tile-icon' })}<span class="sheet-tile-label">${escHtml(t(`tab.altro.section.${x.section}`))}</span></button>`;
  return `<button type="button" class="sheet-tile" data-tab="${escHtml(x.id)}">
    ${icon(x.icon, { cls: 'sheet-tile-icon' })}<span class="sheet-tile-label">${escHtml(tabLabel(x.id))}</span>
    <span class="nav-badge" data-badge-tab="${escHtml(x.id)}" hidden></span></button>`;
}

function markActive(id) {
  document.querySelectorAll('[data-tab]').forEach(b => {
    const on = b.dataset.tab === id;
    b.classList.toggle('active', on);
    if (on) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
    const ic = b.querySelector('.nav-icon, .bn-icon');
    if (ic) ic.classList.toggle('ms--fill', on);
  });
}

function toggleMoreSheet(open) {
  const sheet = document.getElementById('sheet-more');
  const btn = document.getElementById('btn-more');
  const willOpen = open ?? !sheet.classList.contains('open');
  if (willOpen) openSheet('sheet-more'); else closeSheets();
  if (btn) btn.setAttribute('aria-expanded', String(willOpen));
  if (willOpen) sheet.querySelector('button')?.focus();
}

// The person in the sidebar foot: initial and display name. In a work space the
// person stays the same; only the archive being read changes.
function renderIdentity() {
  const me = state.users.find(u => u.is_self) || state.users.find(u => u.user_id === state.primary);
  const name = (me && (me.display_name || me.user_id)) || state.primary || '';
  const av = document.getElementById('side-avatar');
  const nm = document.getElementById('side-name');
  if (av) av.textContent = name ? name.trim().charAt(0).toUpperCase() : '';
  if (nm) nm.textContent = name;
}

// The mobile space pill is no longer shown (SPEC §95.7): projects are the
// entry point and the space pill provided context that is no longer needed.
function renderSpacePill() {
  const el = document.getElementById('mh-space');
  if (el) el.hidden = true;
}

// ── Topbar ───────────────────────────────────────────────────────────────────
// Titolo e sottotitolo per sezione. Chiavi separate da `nav.tab.<id>` perché
// non sono la stessa cosa: in nav ci sta "Cerca", in testa alla pagina la
// specifica vuole "Ricerca universale". Un'etichetta di navigazione è un
// promemoria, un titolo di pagina dice dove sei arrivato.
//
// I sottotitoli della specifica contengono conteggi («908 atomi», «14 aperti su
// 4 progetti», «214 persone»). Dal 30/07 quelli che /v1/stats sa contare per
// davvero ci sono, come variante `subtitle_count` della stessa chiave; gli altri
// restano nudi. Due varianti e non un {count} nella chiave unica, per una ragione
// precisa: finché la fetch non è tornata — e prima del primo caricamento non lo è
// mai — il conteggio NON esiste, e una chiave con un {count} obbligatorio
// mostrerebbe «{count} atomi» o uno zero. La variante nuda è lo stato di partenza
// corretto, e il numero appare quando è noto.
//
// Restano fuori i conteggi che nessuna rotta sa dare, e la specifica non li
// avrà finché non esistono: «214 persone» (nessun conteggio contatti in
// /v1/stats) e «su 4 progetti» per i task (l'API dà gli aperti, non i progetti).
const SUB_COUNT = {
  memorie: s => s.memories?.total,
  rag: s => s.documents?.total,
  // `tasks` può essere null: significa «non ho potuto contare», e in quel caso
  // il sottotitolo torna nudo («Le tue liste») invece di dichiarare zero task aperti.
  task: s => s.tasks?.open,
  timeline: s => s.history?.days,
};

/** Ultimo /v1/stats risolto. renderTopbar è sincrona e non può attendere. */
let statsSnapshot = null;

function renderTopbar(id) {
  const titleText = t(`topbar.${id}.title`, null, tabLabel(id));
  const count = statsSnapshot && SUB_COUNT[id] ? SUB_COUNT[id](statsSnapshot) : undefined;
  // `has()` sulla forma plurale: una sezione può avere un conteggio senza avere
  // (ancora) la variante tradotta, e in quel caso il nudo è meglio di una chiave.
  const subText = (typeof count === 'number' && has(`topbar.${id}.subtitle_count_other`))
    ? t(`topbar.${id}.subtitle_count`, { count, value: n(count) })
    : t(`topbar.${id}.subtitle`, null, '');
  // Desktop top bar and the mobile header say the same thing.
  for (const [tid, sid] of [['topbar-title', 'topbar-sub'], ['mh-title', 'mh-sub']]) {
    const title = document.getElementById(tid);
    const sub = document.getElementById(sid);
    if (title) title.textContent = titleText;
    if (sub) sub.textContent = subText;
  }
  renderSpacePill();
  document.title = `${t(`topbar.${id}.title`, null, tabLabel(id))} — ERI Brain`;
}

// ── Pill di stato dei servizi in topbar ──────────────────────────────────────
// «7/8 servizi · ingest 12 min», pallino colorato con l'alone della specifica.
// Aspettava GET /v1/health/services, che dal 29/07 esiste (fase 5).
//
// Se la fetch fallisce la pill resta NASCOSTA e non mostra «0/0»: uno zero su
// zero si legge come «tutto è giù», mentre il fatto è «non lo so» — e la
// dashboard che sta rispondendo è la prova che almeno nginx è in piedi. Il
// verdetto sui servizi sta nella card «Salute sistema» di Oggi, che a differenza
// di una pill ha lo spazio per dire cosa è rotto.
function hideStatusPill() {
  const el = document.getElementById('topbar-status');
  if (el) { el.hidden = true; el.textContent = ''; }
}

function renderStatusPill(h) {
  const el = document.getElementById('topbar-status');
  if (!el) return;
  const total = h?.total ?? (Array.isArray(h?.services) ? h.services.length : 0);
  if (!total) { hideStatusPill(); return; }
  const ok = h.ok_count ?? 0;
  // Tre toni e non due: «tutto ok» e «tutto giù» sono i casi facili, ma il caso
  // frequente è uno solo caduto — che non è un'emergenza e non deve sembrarlo.
  const tone = ok === total ? 'ok' : ok === 0 ? 'down' : 'partial';
  const parts = [t('topbar.status.services', { count: total, ok: n(ok), value: n(total) })];
  if (h.last_ingest_at) parts.push(t('topbar.status.ingest', { ago: agoText(h.last_ingest_at) }));
  el.innerHTML = `<span class="pill-dot" data-tone="${escHtml(tone)}" aria-hidden="true"></span>`
    + `<span>${escHtml(parts.join(' · '))}</span>`;
  el.title = t('topbar.status.label');
  el.hidden = false;
}

// ── Tema ─────────────────────────────────────────────────────────────────────
// Il valore iniziale lo imposta js/theme-boot.js prima del primo paint; qui c'è
// solo il ribaltamento. La riga sul <meta theme-color> è duplicata fra i due
// file di proposito: theme-boot non può importare nulla (è uno script classico
// che gira prima di tutto) e app.js non può girare prima del paint. Due righe
// uguali in due posti sono meno peggio di un modulo condiviso caricato due volte
// con due sistemi diversi.
function currentTheme() {
  return document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';
}
function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  try { localStorage.setItem('sb-theme', theme); } catch { /* vedi theme-boot.js */ }
  // An explicit choice wins over the two media-specific <meta theme-color>.
  document.querySelectorAll('meta[name="theme-color"]').forEach(meta =>
    meta.setAttribute('content', theme === 'light' ? '#F7F7F5' : '#0C0D0F'));
  renderThemeToggle();
}
function renderThemeToggle() {
  // Round icon buttons (sidebar foot, mobile header). The icon shows the
  // theme one would switch TO (sun in the dark theme), as in the design; the
  // label says the active theme and aria-pressed whether it is the light one.
  const th = currentTheme();
  for (const id of ['theme-toggle', 'theme-toggle-m']) {
    const btn = document.getElementById(id);
    if (!btn) continue;
    btn.innerHTML = icon(th === 'light' ? 'dark_mode' : 'light_mode', { size: 18 });
    const label = t(th === 'light' ? 'app.theme_light' : 'app.theme_dark');
    btn.setAttribute('aria-label', label);
    btn.title = label;
    btn.setAttribute('aria-pressed', String(th === 'light'));
  }
}

// ── Badge proattivi in nav ────────────────────────────────────────────────────
// Riusa /v1/today per calcolare contatori (task scaduti, compleanni entro 3gg)
// e li mostra come badge numerico sui bottoni nav (sidebar desktop + bottom-nav).
function setBadge(tabId, n) {
  const val = n > 0 ? (n > 99 ? '99+' : String(n)) : '';
  document.querySelectorAll(`.nav-badge[data-badge-tab="${tabId}"]`).forEach(el => {
    el.textContent = val; el.hidden = !val;
  });
}

// «Serve a te» (SPEC §421): offered in the menus only while the server answers the card (NEEDS_YOU_ENABLED); a 404
// or 403 leaves the shell exactly as it was. The same read feeds the badge.
let needsYouOn = false;
async function probeNeedsYou() {
  try {
    const [{ load }, { badgeCount }] = await Promise.all([import('./tabs/serve-a-te.js'), import('./tabs/serve-a-te-model.js')]);
    const d = await load();
    if (!needsYouOn) { needsYouOn = true; renderNavs(); }
    setBadge('serve-a-te', badgeCount(d));
  } catch (e) {
    if (needsYouOn && e && (e.status === 404 || e.status === 403)) { needsYouOn = false; renderNavs(); }
  }
}

export async function updateBadges() {
  await probeNeedsYou();     // first: a menu re-render clears every badge
  let d;
  // The person's own day, also while a section reads a work space's archive.
  try { d = await brainToday(personUser()); }
  catch { return; }
  const overdue = Array.isArray(d.tasks?.overdue) ? d.tasks.overdue.length : 0;
  setBadge('task', overdue);
  // /v1/today.birthdays sono i compleanni di oggi (Monica, tag notify); li
  // mostriamo come badge sul tab Contatti. reminders CRM entro 7gg si sommano
  // per dare un contatore "cose che richiedono attenzione sulle persone".
  const bdayN = Array.isArray(d.birthdays) ? d.birthdays.length : 0;
  const remN = Array.isArray(d.reminders) ? d.reminders.length : 0;
  setBadge('crm', bdayN + remN);
}

document.addEventListener('click', e => {
  if (e.target.closest('[data-action="voice-chat"]'))
    return import('./voice-chat.js').then(m => m.openVoiceChat());
  if (e.target.closest('[data-action="search-palette"]'))
    return import('./search-palette.js').then(m => m.openSearchPalette());
  if (e.target.closest('[data-action="theme-toggle"]'))
    return applyTheme(currentTheme() === 'light' ? 'dark' : 'light');
  if (e.target.closest('[data-action="eri-mobile"]'))
    return showTab('eri');
  if (e.target.closest('[data-action="dock-toggle"]'))
    return import('./dock.js').then(m => m.toggleDock());
  if (e.target.closest('[data-action="work-mode"]')) {
    toggleMoreSheet(false);
    return toggleWorkMode();
  }
  const archBtn = e.target.closest('[data-archive-space]');
  if (archBtn) return setArchiveSpace(archBtn.dataset.archiveSpace);
  const tabBtn = e.target.closest('[data-tab]');
  if (tabBtn) {
    // A section inside a page (Lavoro's Altro): the page reads it on init.
    state.section = tabBtn.dataset.section || '';
    return showTab(tabBtn.dataset.tab);
  }
  const userBtn = e.target.closest('[data-user]');
  if (userBtn) return setUser(userBtn.dataset.user);
  if (e.target.closest('#btn-more')) return toggleMoreSheet();
  if (e.target.id === 'sheet-backdrop') return toggleMoreSheet(false);
});

// Cmd/Ctrl+K → ricerca universale (da qualsiasi tab)
// Cmd/Ctrl+J → dock ERI
document.addEventListener('keydown', e => {
  if ((e.metaKey || e.ctrlKey) && (e.key === 'k' || e.key === 'K')) {
    e.preventDefault();
    import('./search-palette.js').then(m => m.openSearchPalette());
  }
  if ((e.metaKey || e.ctrlKey) && (e.key === 'j' || e.key === 'J')) {
    e.preventDefault();
    import('./dock.js').then(m => m.toggleDock());
  }
  if (e.key === 'Escape' && document.getElementById('sheet-more')?.classList.contains('open')) {
    toggleMoreSheet(false);
    document.getElementById('btn-more')?.focus();
    return;
  }
  // Esc chiude il dock, ma solo se non c'è altro sopra: la palette e il modale
  // vocale hanno i loro gestori e sono più "in primo piano". Senza questo
  // controllo, uscire dalla palette con Esc chiuderebbe anche il dock dietro.
  if (e.key === 'Escape'
      && !document.getElementById('sp-box')
      && !document.getElementById('vc-overlay')
      && document.documentElement.dataset.dock === 'open') {
    import('./dock.js').then(m => m.toggleDock(false));
  }
});

// L'avvio NON usa top-level await, ed è essenziale.
//
// showTab() importa la scheda in modo dinamico, e quasi tutte le schede
// importano staticamente questo modulo (`state`, `setUser`…). Con un
// `await showTab(...)` qui, app.js resta in valutazione mentre la scheda
// aspetta che app.js finisca: nessuno dei due prosegue e #main resta vuoto.
// Si vedeva solo la navigazione, e funzionavano soltanto le tre schede che
// non importano app.js (calendario, task, agentmem) — le uniche fuori dal ciclo.
//
// Concludendo la valutazione del modulo *prima* di avviare le schede, il ciclo
// non si forma: quando la scheda importa app.js, app.js è già pronto.
//
// i18n.js invece HA un top-level await, ed è sicuro proprio per la ragione
// opposta: non importa nulla, quindi la sua attesa dipende solo da fetch() e si
// risolve sempre. Quando questa riga viene eseguita le traduzioni sono già in
// memoria e `t()` è sincrona ovunque. Se un giorno i18n.js dovesse importare
// app.js (o una scheda), lo stallo tornerebbe: non farlo.
applyStatic();                                   // etichette statiche di index.html
// SPEC §89: back from GitHub («Connetti GitHub»): open Impostazioni → I miei
// collegamenti, whose GitHub card finishes it with the person's session.
if (takeGithubReturn() || takeGoogleReturn() || takeSettingsLink()) state.tab = 'sistema';
else if (takeMcpOauthReturn() || takeStudioLink()) state.tab = 'chat';
else if (takeBoardLink()) state.tab = 'lavagna-agente';     // SPEC §434: /?space=<ws>&board=<agent>
else if (SM.tabFromSearch(location.search)) {
  // `/?tab=note|task`: land there once; the parameter is not kept, so a reload does not force the section again.
  state.tab = SM.tabFromSearch(location.search);
  try {
    const q = new URLSearchParams(location.search); q.delete('tab');
    history.replaceState(null, '', location.pathname + (q.toString() ? '?' + q : '') + location.hash);
  } catch { /* ok */ }
}
// Il tema è già applicato da theme-boot.js prima del paint; qui si scrive solo
// l'etichetta del bottone, che altrimenti resterebbe il glifo nudo di
// index.html. Non è applyTheme(): quella riscriverebbe localStorage a ogni
// caricamento, trasformando un ripiego su prefers-color-scheme in una scelta
// esplicita dell'utente — e da quel momento il tema non seguirebbe più il
// sistema operativo.
renderThemeToggle();
renderNavs();
// Ripristina lo stato del dock (chiuso per default) senza costruirne il
// contenuto: `initDock` scrive solo `--dock-w` e l'attributo su <html>, così la
// griglia parte con la forma giusta e non c'è un salto di layout. Il markup e la
// fetch del modello arrivano alla prima apertura. L'import è dinamico perché il
// dock non deve pesare sull'avvio di chi non lo apre mai.
import('./dock.js').then(m => m.initDock()).catch(e => console.error('dock:', e));
// Il nome sul bottone del dock: lo decide il server, non il markup.
import('./assistant.js').then(m => m.assistantName()).then(name => {
  const el = document.getElementById('dock-btn-name');
  if (el) el.textContent = name;
}).catch(() => {});
/**
 * «Modalità Lavoro» at start (SPEC §131): the device's choice, else the
 * person's `work_mode` chat preference (web-first default, Impostazioni →
 * Chat). A deep link to a work project turns it on for this visit only.
 */
async function startLens(linked) {
  const hw = SS.hasWorkSpaces();
  const stored = SS.readLens();
  let pref = false;
  if (hw && stored === null) {
    try {
      const [{ assist }, { normalizePrefs }] = await Promise.all([import('./chat/client.js'), import('./tabs/chat-prefs-model.js')]);
      pref = normalizePrefs(await assist('/v1/app/chat/prefs')).workMode;
    } catch { /* no preference: off */ }
  }
  SS.setLens(SS.lensOn(stored, pref, hw) || !!(linked && hw));
  defaultArchive();
  renderSpaces();
}

let linkedProject = false;
// «Configure as» (SPEC 321): the banner is drawn before anything else, from the server's word.
import('./impersonation.js').then(m => m.initImpersonation()).catch(() => {});
loadUsers()
  // Gli spazi prima della prima scheda: «Modalità Lavoro» decide le voci del
  // menu. Con gli spazi spenti non cambia nulla (SPEC §56).
  .then(() => {
    // Il link a un progetto (`?space=…&project=…`, da ERI Chat) si legge prima
    // di initSpaces, che consuma `space`: si apre Progetti su quel progetto.
    const link = M.projectLink(location.search);
    if (link) {
      try {
        localStorage.setItem('sb-work-project', JSON.stringify({ sid: link.sid, pid: link.pid, tab: 'panoramica' }));
        linkedProject = true;
        state.tab = 'progetti';
        localStorage.setItem('sb-tab', 'progetti');
        // Rimuovi il parametro project dall'URL, tieni space per initSpaces
        const url = new URL(location);
        url.searchParams.delete('project');
        window.history.replaceState(null, '', url);
      } catch { /* private mode */ }
    }
  })
  .then(() => initSpaces(() => onLensChange()))
  .then(linked => startLens(linkedProject ? linked : null))
  .then(() => { renderNavs(); return showTab(state.tab || SM.landing(SS.workMode())); })
  .then(() => updateBadges())
  // Le due fetch condivise, dopo loadUsers perché /v1/stats è per utente. Sono
  // agganciate qui e non dentro showTab per la scheda che si apre per prima:
  // showTab le forza solo su Oggi, e la pill deve esserci anche per chi riapre
  // la dashboard su Impostazioni. Entrambe silenziose in caso di errore — la
  // topbar non è il posto dove si comunica un guasto (la pill si nasconde).
  .then(() => {
    brainStats().then(() => renderTopbar(state.tab)).catch(() => { /* sottotitolo nudo */ });
    brainHealth().then(renderStatusPill).catch(hideStatusPill);
  })
  .catch(e => {
    console.error('avvio fallito:', e);
    const m = document.getElementById('main');
    if (m) m.innerHTML = `<div class="empty">${escHtml(
      t('app.boot_failed', { message: e.message }))}</div>`;
  });
// Service worker intentionally NOT registered here: sw.js is now a kill-switch
// that removes any previously-installed SW. Registering it would re-install the
// kill-switch on every load. The browser still picks up sw.js via the existing
// registration on stuck clients and cleans itself up. See sw.js.
