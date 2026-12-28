// SPDX-License-Identifier: MPL-2.0
import { api } from './api.js';
import { escHtml, toast, closeSheets, openSheet, agoText, icon, orb } from './ui.js';
import { t, n, has, applyStatic, mountLanguagePicker, setAssistantName } from './i18n.js';
import * as SS from './space-state.js';
import { initSpaces, spaceName, render as renderSpaces } from './spaces.js';
import * as SM from './shell-model.js';
import * as Caps from './capabilities.js';
import * as M from './work/model.js';
import { isWikiSectionHash } from './tabs/wiki-host-model.js';
import { takeGithubReturn } from './github-return.js';
import { takeMcpOauthReturn } from './mcp-oauth-return.js';
import { takeGoogleReturn } from './google-return.js';
import { takeSettingsLink, takeStudioLink, takeBoardLink } from './settings-link.js';
// Registers <eri-orb> (DESIGN.md §3). A side-effect import: no exports.
import './orb.js';

export const state = {
  user: localStorage.getItem('sb-user') || '',
  users: [],
  // `scoped` = true when /v1/users/ has filtered the list down to the caller:
  // we only see ourselves, our groups and the agents granted to us. false =
  // full list (administrator or service token).
  scoped: false,
  // the caller's "own" user according to the API (with a filtered list it is themselves)
  primary: '',
  // A Wiki deep link (`#wiki/<id>`) opens the Wiki, whatever was open last.
  tab: isWikiSectionHash(location.hash) ? 'wiki' : (localStorage.getItem('sb-tab') || null),
  // The section a page should open on (the project administration), set by a tile/link,
  // and the work space it is about (a project page's «Gestisci»): one visit.
  section: '',
  sectionSpace: '',
};

// The sections, the sidebar groups, the mobile bar and the «Altro» sheet live
// in js/shell-model.js (pure, tested). With a project space the sidebar has a
// «Progetti» group first (SPEC §834: no work mode); with spaces off the menu is
// the usual one.
const tabDef = SM.tabDef;
// The archive of a workspace (SPEC §56.2) is chosen INSIDE the sections that
// know how to read it (Memories, Documents, Journal, Sessions, Search: the
// archive chips also offer the spaces). It is not an "active" space: outside
// those sections the archive goes back to the person's own, and nothing is saved.
// `workArchive`: the id of the chosen space ('' = the person's archive);
// `personalUser`: the person's archive while a work one is being read.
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
    // Offline fallback: we assume the most cautious position, i.e. a filtered list
    // with only the current user. That way we don't invent users that don't exist and
    // the selector stays hidden (a single position = no switch).
    const me = state.user || 'owner';
    d = { results: [{ user_id: me, display_name: me, kind: 'human', is_self: true }],
          primary: me, scoped: true };
  }
  state.users  = Array.isArray(d.results) ? d.results : [];
  state.scoped = d.scoped === true;
  // In a filtered list `primary` is the user themselves; in a full list it is the
  // system's main user. Either way it is the safe default to fall back on.
  // `is_self` exists only in filtered lists: fall back to the ordering.
  state.primary = d.primary
                || state.users.find(u => u.is_self)?.user_id
                || state.users[0]?.user_id || 'owner';

  // `sb-user` comes from localStorage and may have been left over from an
  // administrative session: if it points to a user who is no longer visible today, every tab
  // would query the API for that user and get a 403. We fix it
  // right away, before showTab() starts the first load.
  // Someone else's profile or an agent is never a selectable archive (2026-11-18):
  // an `sb-user` left over from an old chip goes back to the person. Only the
  // shared scope (Family) stays valid, and only where shared data is shown.
  // While a section reads a workspace archive, that is the
  // space's scope, which the list of people never includes (SPEC
  // §49.3): it is not a vanished archive.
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

// A person is never a chip (2026-11-18): whoever administers enters another
// person's profile from Settings → Manage users («Configura come»). Here
// only the shared scope remains (`shared`, e.g. family), offered in the sections
// that show shared data and rendered as «Family (condivisa)»: it is an archive,
// not a profile. Agents are not selectable (diagnostics: Settings).
// The label comes from `user.kind_hint.<kind>` — a derived key, not hand-written:
// the linter recognizes it by prefix and a new `kind` on the API side is
// translated by adding a row to the language files, without touching this file.
// `kind_hint` and not `kind`: here we need a tooltip *description* ("memory of
// an AI agent"), while `user.kind.*` is the short name of the type ("AI
// assistant") that the Settings card uses in a dropdown menu and in a label.
// Same word from the API, two different roles, two keys.
// `◈` in place of `🤖` for the agent: it was the last emoji left in the shell, and
// the glyph is the one the spec assigns to non-person archives.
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
  // A selector with a single position is not a selector. If only one selectable
  // user is left we hide it entirely: it is also the correct visual signal in
  // isolated mode — it must not leak that others exist.
  // Chat always speaks as the authenticated person: there the selector would lie.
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
    // The dashed border of the archives used to be an inline `style="border-style:dashed"`.
    // Now it is a class: the border changes color with the theme and with the active
    // state, and a theme-dependent value cannot live inline
    // (UI refactor plan §2.3). The same goes for the separator.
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
    // `.user-switch` has `display:flex` in desktop.css/mobile.css, which beats the
    // display:none of the `hidden` attribute: without this inline style an empty
    // container with its margin would remain. The CSS cannot be modified from here.
    el.style.display = show ? '' : 'none';
  }
}

export async function setUser(u) {
  // Defense: the chips are the only way to get here, but a user outside the visible
  // list would only lead to a burst of 403s. Better to ignore it.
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
  // The /v1/stats counts are per user («772 memorie» belongs to alice, not to
  // bob): switching archive without invalidating the cache would leave the previous
  // user's numbers in the topbar, which is the kind of error nobody notices.
  // The snapshot is reset too, not just the promise: if the new fetch fails
  // the subtitle must go back to bare, not keep telling the previous user's story.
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

// ── /v1/stats and /v1/health/services: one fetch, several readers ─────────────
// Both serve two different places: stats feeds the Today KPIs *and* the topbar
// subtitles, health feeds the «Salute sistema» card *and* the pill above.
// Without a cache that would be four calls per load, and /v1/stats scans
// two large tables (UI refactor plan §7.8). The cache holds a promise and
// not its result: two readers starting together share the same
// request instead of making two.
let statsCache = null;
let healthCache = null;

/** Brain statistics for the active user. `force` redoes the fetch. */
export function brainStats(force) {
  if (force || !statsCache)
    statsCache = api(`/v1/stats?user_id=${encodeURIComponent(state.user)}`)
      .then(s => { statsSnapshot = s; return s; })
      .catch(e => { statsCache = null; throw e; });   // an error is not cached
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

/** Service status. It does not depend on the user: it is the same brain for everyone. */
export function brainHealth(force) {
  if (force || !healthCache)
    healthCache = api('/v1/health/services').catch(e => { healthCache = null; throw e; });
  return healthCache;
}

// An address `#wiki/<id>` (legacy SiYuan) or `#wp/<page>` (native wiki, also its old address inside Note)
// pasted or followed while another section is open.
window.addEventListener('hashchange', () => {
  if (isWikiSectionHash(location.hash) && state.tab !== 'wiki') showTab('wiki');
});

export async function showTab(id) {
  // An old id of a settings page opens Impostazioni on that sub-section.
  if (SM.SETTINGS_ALIASES[id]) { try { localStorage.setItem('sb-set-section', SM.SETTINGS_ALIASES[id]); } catch { /* private mode */ } }
  id = SM.ALIASES[id] || id;
  // A section that does not exist lands on Oggi (handoff §5). The project sections of a
  // person with no project space (an old `sb-tab` of lavoro / ticket / altro) land there too.
  if (!SM.tabAllowed(id, SS.hasWorkSpaces())) id = SM.landing();
  // «eri» is the mobile conversation: on a desktop screen the dock does it.
  if ((tabDef(id) || {}).mobileOnly && matchMedia('(min-width: 900px)').matches) {
    import('./dock.js').then(m => m.toggleDock(true));
    id = state.tab && state.tab !== id ? state.tab : 'oggi';
  }
  state.tab = id; localStorage.setItem('sb-tab', id);
  // The Wiki's address belongs to the Wiki: leaving it must not leave `#wiki/…`
  // behind, or a reload on another section would bounce back.
  if (id !== 'wiki' && isWikiSectionHash(location.hash)) {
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
  // Opening Today is the act of asking «how are things right now»: it is the
  // only moment when it is worth redoing the two shared fetches instead of
  // serving the cache. The refresh is HERE and not in oggi.js because it must happen
  // *before* the module is imported: that way the tab finds the new promise
  // already and doesn't make a third call on its own.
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
  // `sb-rise` on every section entry: 250 ms of opacity and 6px of
  // slide. It sits on the container and not on #main because #main is not
  // recreated, and an animation on a node that stays does not restart. The
  // prefers-reduced-motion block in tokens.css turns it off entirely.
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
  // going back to Today is the natural moment to refresh the proactive badges
  if (id === 'oggi') updateBadges();
}

/** The sections start on the person's own archive; a work space's archive is an explicit chip. */
function defaultArchive() {
  workArchive = '';
}

/** What the menus filter on: the server's capabilities when it has them, else what the three probes found (the old shell). */
function shellModules() {
  return Caps.modules() || { needs_you: needsYouOn, crews: crewsOn, mail: postaOn };
}

function renderNavs() {
  // `x` and not `t` as the map's parameter: `t` would shadow i18n's t().
  const hw = SS.hasWorkSpaces();
  const html = SM.navGroups(hw, shellModules()).map(g => `
    <div class="nav-group">
      <div class="nav-group-label">${escHtml(t(`nav.group.${g.group}`))}</div>
      ${g.items.map(x => `
        <button type="button" data-tab="${escHtml(x.id)}" class="nav-item">
          ${icon(x.icon, { cls: 'nav-icon' })}
          <span class="nav-label">${escHtml(tabLabel(x.id))}</span>
          ${x.beta ? `<span class="nav-beta">${escHtml(t('nav.beta'))}</span>` : ''}
          <span class="nav-badge" data-badge-tab="${escHtml(x.id)}" hidden></span>
        </button>`).join('')}
    </div>`).join('');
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
  el.innerHTML = SM.bottomItems(hasWork).map(x => {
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

// The sheet: the archive chips (they were in the old
// mobile header), a 4-column grid of the other sections, the language.
function renderSheet(hasWork = false) {
  const el = document.getElementById('sheet-more');
  if (!el) return;
  const tilesHtml = SM.sheetItems(hasWork, shellModules()).map(sheetTile).join('');
  el.innerHTML = `
    <div class="sheet-handle" aria-hidden="true"></div>
    <div class="sheet-head">
      <h2 class="sheet-title">${escHtml(t('nav.more'))}</h2>
      <span class="sheet-space">${escHtml(t('app.space.sheet_personal'))}</span>
    </div>
    <div id="user-switch-m" class="user-switch user-switch--sheet" role="group" aria-label="${escHtml(t('app.active_user'))}"></div>
    <div class="sheet-grid">${tilesHtml}</div>
    <div class="sheet-foot" id="lang-switch-m"></div>
    <a class="side-source" href="${escHtml(sourceHref())}" target="_blank" rel="noopener">${escHtml(t('app.source_link'))}</a>`;
  mountLanguagePicker(document.getElementById('lang-switch-m'));
  renderUserSwitch();
}

// Source link (a courtesy under MPL-2.0): the same link as the sidebar's (index.html is the one place that names the repository).
function sourceHref() {
  return document.getElementById('source-link')?.getAttribute('href') || '';
}

// A tile of the sheet: a section, or a section of the project administration.
function sheetTile(x) {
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
// Title and subtitle per section. Keys separate from `nav.tab.<id>` because
// they are not the same thing: nav says "Cerca", while the spec wants
// "Ricerca universale" at the top of the page. A navigation label is a
// reminder, a page title says where you have arrived.
//
// The spec's subtitles contain counts («908 atomi», «14 aperti su
// 4 progetti», «214 persone»). Since 30/07 the ones that /v1/stats can really
// count are there, as a `subtitle_count` variant of the same key; the others
// stay bare. Two variants and not a {count} in the single key, for a precise
// reason: until the fetch has returned — and before the first load it never
// has — the count does NOT exist, and a key with a mandatory {count} would
// show «{count} atomi» or a zero. The bare variant is the correct starting
// state, and the number appears when it is known.
//
// Counts that no route can provide stay out, and the spec won't
// have them until they exist: «214 persone» (no contact count in
// /v1/stats) and «su 4 progetti» for tasks (the API gives open ones, not projects).
const SUB_COUNT = {
  memorie: s => s.memories?.total,
  rag: s => s.documents?.total,
  // `tasks` can be null: it means «I could not count», and in that case
  // the subtitle goes back to bare («Le tue liste») instead of declaring zero open tasks.
  task: s => s.tasks?.open,
  timeline: s => s.history?.days,
};

/** Last resolved /v1/stats. renderTopbar is synchronous and cannot wait. */
let statsSnapshot = null;

function renderTopbar(id) {
  const titleText = t(`topbar.${id}.title`, null, tabLabel(id));
  const count = statsSnapshot && SUB_COUNT[id] ? SUB_COUNT[id](statsSnapshot) : undefined;
  // `has()` on the plural form: a section may have a count without having
  // (yet) the translated variant, and in that case bare is better than a key.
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

// ── Service status pill in the topbar ─────────────────────────────────────────
// «7/8 servizi · ingest 12 min», a colored dot with the spec's halo.
// It was waiting for GET /v1/health/services, which has existed since 29/07 (phase 5).
//
// If the fetch fails the pill stays HIDDEN and does not show «0/0»: zero out of
// zero reads as «everything is down», while the fact is «I don't know» — and the
// dashboard that is answering is proof that at least nginx is up. The
// verdict on the services lives in the «Salute sistema» card in Today, which unlike
// a pill has room to say what is broken.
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
  const degraded = h.degraded_count ?? 0;
  // Three tones and not two: «all ok» and «all down» are the easy cases, but the
  // frequent case is just one down — which is not an emergency and must not look like one.
  const tone = ok === total ? 'ok' : ok === 0 && !degraded ? 'down' : 'partial';
  const parts = [t('topbar.status.services', { count: total, ok: n(ok), value: n(total) })];
  if (h.last_ingest_at) parts.push(t('topbar.status.ingest', { ago: agoText(h.last_ingest_at) }));
  el.innerHTML = `<span class="pill-dot" data-tone="${escHtml(tone)}" aria-hidden="true"></span>`
    + `<span>${escHtml(parts.join(' · '))}</span>`;
  el.title = t('topbar.status.label');
  el.hidden = false;
}

// ── Theme ─────────────────────────────────────────────────────────────────────
// The initial value is set by js/theme-boot.js before the first paint; here there is
// only the toggle. The line on <meta theme-color> is duplicated between the two
// files on purpose: theme-boot cannot import anything (it is a classic script
// that runs before everything) and app.js cannot run before the paint. Two
// identical lines in two places are less bad than a shared module loaded twice
// with two different systems.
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

// ── Proactive badges in nav ────────────────────────────────────────────────────
// Reuses /v1/today to compute counters (overdue tasks, birthdays within 3 days)
// and shows them as numeric badges on the nav buttons (desktop sidebar + bottom-nav).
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

// Crews (SPEC §854): in the menus only while the server answers (CREWS on); a 404 leaves the shell as it was.
let crewsOn = false;
async function probeCrews() {
  try {
    await (await import('./tabs/crews.js')).probe();
    if (!crewsOn) { crewsOn = true; renderNavs(); }
  } catch (e) {
    if (crewsOn && e && (e.status === 404 || e.status === 403)) { crewsOn = false; renderNavs(); }
  }
}

// Posta, the native mail client (SPEC §941): in the menus only while the server answers (MAIL_CLIENT_ENABLED on); a 404 leaves the shell as it was.
let postaOn = false;
async function probePosta() {
  try {
    await (await import('./tabs/posta.js')).probe();
    if (!postaOn) { postaOn = true; renderNavs(); }
  } catch (e) {
    if (postaOn && e && (e.status === 404 || e.status === 403)) { postaOn = false; renderNavs(); }
  }
}

export async function updateBadges() {
  // With the capabilities the menus need no probe; «Serve a te» is still read once for its badge. Without them (an older server) the three probes feed the menus as before.
  const caps = Caps.modules();
  if (!caps) { await probePosta(); await probeCrews(); }   // before: a menu re-render clears every badge
  if (!caps || caps.needs_you === true) await probeNeedsYou();     // first: a menu re-render clears every badge
  let d;
  // The person's own day, also while a section reads a work space's archive.
  try { d = await brainToday(personUser()); }
  catch { return; }
  const overdue = Array.isArray(d.tasks?.overdue) ? d.tasks.overdue.length : 0;
  setBadge('task', overdue);
  // /v1/today.birthdays are today's birthdays (Monica, notify tag); we
  // show them as a badge on the Contacts tab. CRM reminders within 7 days are added
  // to give a counter of "things that need attention about people".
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
  const archBtn = e.target.closest('[data-archive-space]');
  if (archBtn) return setArchiveSpace(archBtn.dataset.archiveSpace);
  const tabBtn = e.target.closest('[data-tab]');
  if (tabBtn) {
    // A section inside a page (the project administration): the page reads it on init.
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
  // Esc closes the dock, but only if there is nothing else on top: the palette and the
  // voice modal have their own handlers and are more "in the foreground". Without this
  // check, leaving the palette with Esc would also close the dock behind it.
  if (e.key === 'Escape'
      && !document.getElementById('sp-box')
      && !document.getElementById('vc-overlay')
      && document.documentElement.dataset.dock === 'open') {
    import('./dock.js').then(m => m.toggleDock(false));
  }
});

// Startup does NOT use top-level await, and that is essential.
//
// showTab() imports the tab dynamically, and almost all tabs
// statically import this module (`state`, `setUser`…). With an
// `await showTab(...)` here, app.js stays under evaluation while the tab
// waits for app.js to finish: neither proceeds and #main stays empty.
// Only the navigation was visible, and only the three tabs that
// don't import app.js (calendario, task, agentmem) worked — the only ones outside the cycle.
//
// By finishing the module's evaluation *before* starting the tabs, the cycle
// doesn't form: when the tab imports app.js, app.js is already ready.
//
// i18n.js on the other hand HAS a top-level await, and is safe for exactly the
// opposite reason: it imports nothing, so its wait depends only on fetch() and
// always resolves. By the time this line runs the translations are already
// in memory and `t()` is synchronous everywhere. If one day i18n.js were to import
// app.js (or a tab), the deadlock would return: don't do it.
applyStatic();                                   // static labels in index.html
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
// The theme is already applied by theme-boot.js before the paint; here we only write
// the button label, which would otherwise stay the bare glyph from
// index.html. This is not applyTheme(): that would rewrite localStorage on every
// load, turning a fallback on prefers-color-scheme into an explicit
// user choice — and from then on the theme would no longer follow the
// operating system.
renderThemeToggle();
renderNavs();
// Restores the dock state (closed by default) without building its
// content: `initDock` writes only `--dock-w` and the attribute on <html>, so the
// grid starts with the right shape and there is no layout jump. The markup and the
// model fetch happen on first open. The import is dynamic because the
// dock must not weigh on startup for people who never open it.
import('./dock.js').then(m => m.initDock()).catch(e => console.error('dock:', e));
// The name on the dock button: the server decides it, not the markup.
import('./assistant.js').then(m => {
  const paint = name => {
    setAssistantName(name); // plain name: setAssistantName isolates it; t() fills `{assistantName}`
    if (name !== 'ERI') { applyStatic(); renderNavs(); } // strings drawn before the name was known
    const el = document.getElementById('dock-btn-name');
    if (el) el.textContent = name === 'ERI' ? name : m.isolateName(name);
  };
  // a rename (here, or seen when the tab comes back) redraws the static strings and the navs without a reload
  m.onAssistantName(name => { paint(name); applyStatic(); renderNavs(); });
  m.refreshOnReturn();
  return m.assistantName().then(paint);
}).catch(() => {});
/**
 * Start-up of the shell for the project spaces. There is no «Modalità Lavoro»
 * any more (SPEC §834): a device's old choice (`sb-work-mode`) is dropped and
 * nothing reads the person's `work_mode` preference, so nobody lands in a mode
 * that no longer exists. A deep link to a project still opens Progetti.
 */
function startSpaces() {
  SS.clearLegacyLens();
  defaultArchive();
  renderSpaces();
}

/** The person's spaces changed (Impostazioni → Spazi): the menus follow, and a project section with no project space is left. */
async function onSpacesChange() {
  defaultArchive();
  renderNavs();
  if (!SM.tabAllowed(state.tab, SS.hasWorkSpaces())) await showTab(SM.landing());
}

// «Configure as» (SPEC 321): the banner is drawn before anything else, from the server's word.
import('./impersonation.js').then(m => m.initImpersonation()).catch(() => {});
loadUsers()
  // The spaces before the first tab: the project spaces decide the menu
  // entries. With spaces turned off nothing changes (SPEC §56).
  .then(() => {
    // The link to a project (`?space=…&project=…`, from ERI Chat) is read before
    // initSpaces, which consumes `space`: Projects opens on that project.
    const link = M.projectLink(location.search);
    if (link) {
      try {
        localStorage.setItem('sb-work-project', JSON.stringify({ sid: link.sid, pid: link.pid, tab: 'panoramica' }));
        state.tab = 'progetti';
        localStorage.setItem('sb-tab', 'progetti');
        // Remove the project parameter from the URL, keep space for initSpaces
        const url = new URL(location);
        url.searchParams.delete('project');
        window.history.replaceState(null, '', url);
      } catch { /* private mode */ }
    }
  })
  .then(() => initSpaces(() => onSpacesChange()))
  .then(() => startSpaces())
  .then(() => Caps.load())
  .then(() => { renderNavs(); return showTab(state.tab || SM.landing()); })
  .then(() => updateBadges())
  // The two shared fetches, after loadUsers because /v1/stats is per user. They are
  // hooked here and not inside showTab for the tab that opens first:
  // showTab forces them only on Today, and the pill must be there even for someone reopening
  // the dashboard on Settings. Both are silent on error — the
  // topbar is not the place to report a failure (the pill hides itself).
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
