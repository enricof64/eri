// SPDX-License-Identifier: MPL-2.0
/**
 * What the shell shows: the sidebar groups, the mobile bottom bar and the
 * «Altro» sheet, for the active space. A pure module with no imports, so the
 * node tests can pin the personal shell down.
 *
 * `id` is an identifier, not text: it keys localStorage (`sb-tab`), the lazy
 * import (`./tabs/<id>.js`) and the label `nav.tab.<id>`. It stays Italian on
 * purpose — renaming it would break stored state and every translation.
 * `icon` is a Material Symbols name (fonts/material-symbols.txt).
 *
 * The order of the groups and items is the design's (DESIGN.md §4), and
 * follows the day of whoever uses it, not the alphabet.
 */
import { filterGroups, filterNeeds, needsOk } from './capabilities-model.js';

export const NAV = [
  { group: 'giornata', items: [
    { id: 'oggi',       icon: 'wb_sunny' },
    // The assistant's chat (brain-assist, SPEC §16).
    { id: 'chat',       icon: 'forum', space: true },
    { id: 'calendario', icon: 'calendar_month' },
    { id: 'task',       icon: 'task_alt' },
    // ERI's own notes (ERI Note's, via brain-assist), not the wiki (SPEC §214).
    { id: 'note',       icon: 'edit_note' },
    { id: 'news',       icon: 'inbox', needs: ['news'] },
    { id: 'journal',    icon: 'menu_book', space: true },
    { id: 'timeline',   icon: 'timeline' },
  ]},
  { group: 'conoscenza', items: [
    { id: 'cerca',      icon: 'search', space: true },
    { id: 'memorie',    icon: 'neurology', space: true },
    { id: 'rag',        icon: 'description', space: true },
    // The door to ERI Files, the archive of documents (its own page: files.html).
    { id: 'files',      icon: 'folder_open' },
    { id: 'wiki',       icon: 'article', needs: ['wiki'] },
    { id: 'grafo',      icon: 'hub' },
    { id: 'sessioni',   icon: 'terminal', space: true },
  ]},
  { group: 'persone', items: [
    { id: 'crm',        icon: 'group', needs: ['crm'] },
    // The SMS an ERI Messaggi app copied from its phone (SPEC §360.7).
    { id: 'messaggi',   icon: 'chat' },
    { id: 'mappa',      icon: 'map', needs: ['map'] },
  ]},
  // Finanza and Salute say what they miss (a connector) instead of appearing
  // months later: an item that explains itself is an invitation.
  { group: 'vita', items: [
    { id: 'finanza',    icon: 'account_balance_wallet', needs: ['finance'], beta: true },
    { id: 'salute',     icon: 'favorite', needs: ['health'], beta: true },
  ]},
  // «Accessi alle memorie» and «Gestisci utenti» are sub-sections of
  // Impostazioni since the redesign (DESIGN.md §4: «move them out of the main
  // nav»); their old ids are aliases below.
  { group: 'sistema', items: [
    { id: 'sistema',    icon: 'settings' },
  ]},
];

/**
 * The project sections: Progetti (with the project page), the overview, Ticket
 * and the project administration (members, forges, accounts, folders, agents,
 * settings). They exist only for a person who has a project space
 * (`work: true`) and sit in the normal sidebar as one group, «Progetti»: there is
 * no separate «Lavoro» world or switch (SPEC §834). The ids stay what they were
 * (they key `sb-tab`, `./tabs/<id>.js` and `nav.tab.<id>`).
 */
export const PROJECTS_GROUP = { group: 'progetti', items: [
  { id: 'progetti', icon: 'folder', space: true, work: true, needs: ['work'] },
  // every open ticket across the projects
  { id: 'ticket',   icon: 'task_alt', space: true, work: true, needs: ['work'] },
  // what the agents are working on (SPEC §427); also reached by a board link, so it stays in HIDDEN_TABS (always allowed)
  { id: 'lavagna-agente', icon: 'view_kanban', space: true, work: true, needs: ['work'] },
  // the day across projects, until it becomes a widget of the customizable Today (follow-up, SPEC §834)
  { id: 'lavoro',   icon: 'wb_sunny', space: true, work: true, needs: ['work'] },
  { id: 'altro',    icon: 'grid_view', space: true, work: true, needs: ['work'] },
] };

/** Flat list, for everything that reasons on «the sections» (personal). */
export const TABS = NAV.flatMap(g => g.items);
const WORK_TABS = PROJECTS_GROUP.items;

/**
 * Sections that are not in the menus: «eri» is the mobile conversation (the
 * raised orb of the bottom bar opens it), the dock's job on desktop.
 */
export const HIDDEN_TABS = [
  { id: 'eri', icon: 'auto_awesome', space: true, mobileOnly: true },
  // SPEC §427: one agent's board of hand-offs; reached by its address while AGENT_HANDOFF_RECORD is a server-side choice
  { id: 'lavagna-agente', icon: 'view_kanban', space: true, work: true },
  // The three optional sections: reachable always, LISTED in the menus only while the server has the module
  // (`optional`, `after`: the item they follow). `needs` is the module of GET /v1/capabilities (SPEC §950); with an older
  // server the shell probes them instead (app.js) and feeds the same `modules` map.
  // «Serve a te» (SPEC §421), right after Oggi.
  { id: 'serve-a-te', icon: 'notifications', space: false, needs: ['needs_you'], optional: true, after: 'oggi' },
  // Crews (SPEC §854), right after the assistant's chat.
  { id: 'crews', icon: 'account_tree', space: false, needs: ['crews'], optional: true, after: 'chat' },
  // Agents («who is doing what», «waits for you»): one page over the roster, crews, consults and code sessions.
  { id: 'agenti', icon: 'smart_toy', space: false, needs: ['agents_activity'], optional: true, after: 'chat' },
  // Posta, the native mail client (SPEC §941), in the people group after Messaggi.
  { id: 'posta', icon: 'mail', space: false, needs: ['mail'], optional: true, after: 'messaggi', beta: true },
];

/** The optional entries (`serve-a-te`, `crews`, `posta`) the menus add when their module is on. */
export const OPTIONAL_ITEMS = HIDDEN_TABS.filter(x => x.optional);

/**
 * THE filter of the shell (replaces withNeedsYou / withCrews / withPosta): the groups without the items whose module is
 * off, plus the optional entries whose module is on, each right after the item it follows. `modules` is
 * `{finance: false, crews: true, ...}` from GET /v1/capabilities, or null when unknown (nothing hidden, nothing added).
 * The same array comes back when nothing changes: an install that has everything is today's shell, item for item.
 */
export function withModules(groups, modules) {
  const base = filterGroups(groups, modules);
  const add = OPTIONAL_ITEMS.filter(x => needsOk(x, modules));
  if (!add.length) return base;
  return base.map(g => {
    const items = g.items.flatMap(x => [x, ...add.filter(o => o.after === x.id && !g.items.some(y => y.id === o.id))]);
    return items.length === g.items.length ? g : { ...g, items };
  });
}
export const tabDef = id => TABS.find(x => x.id === id) || WORK_TABS.find(x => x.id === id)
  || HIDDEN_TABS.find(x => x.id === id) || null;

/**
 * Sections that always speak as the signed-in person: the conversation with
 * the assistant (brain-assist authenticates the session itself, it never sees
 * the admin's user switch). On them the switch would only lie, so it is hidden.
 */
export const OWN_IDENTITY_TABS = ['chat', 'eri', 'note'];

/**
 * Is the header's user switch shown? Only with more than one choice and
 * outside the sections that ignore it.
 */
export function userSwitchShown(choices, tab) {
  return choices > 1 && !OWN_IDENTITY_TABS.includes(tab);
}

/**
 * The only sections where a shared scope («Family») is offered as a toggle:
 * the ones that show shared data. A person's profile is never a chip: nobody
 * switches to another person with one click (2026-11-18); an administrator who
 * needs to see as somebody else uses «Configure as» in Gestisci utenti.
 */
export const SHARED_SCOPE_TABS = ['memorie', 'rag', 'cerca'];

/**
 * The scopes the header toggle offers: the signed-in person, plus the shared
 * scopes (kind `shared`) in the sections that show shared data. Other people
 * and agents are never listed; agents are admin diagnostics only (Impostazioni).
 */
export function scopeChoices(users, selfId, tab) {
  const list = users || [];
  const mine = list.filter(u => u.user_id === selfId);
  if (!SHARED_SCOPE_TABS.includes(tab)) return mine;
  return [...mine, ...list.filter(u => u.kind === 'shared')];
}

/**
 * The archive to use from a remembered value (`sb-user`): the person herself
 * or a shared scope; anything else (another person, an agent, a stale name)
 * falls back to the person.
 */
export function allowedScopeUser(stored, users, selfId) {
  const u = (users || []).find(x => x.user_id === stored);
  return u && (u.user_id === selfId || u.kind === 'shared') ? stored : selfId;
}

/**
 * The sections that can read a work space's archive instead of the person's
 * (SPEC §56.2): there the archive chips also offer the work spaces, an
 * explicit choice inside the section (SPEC §131).
 */
export const ARCHIVE_TABS = ['cerca', 'memorie', 'rag', 'journal', 'sessioni'];

/**
 * Sections merged into others by the redesign: an old link or a stored
 * `sb-tab` still lands on the right page. «Voce» is the recorder at the top
 * of Journal now; «Accessi» and «Gestisci utenti» are sub-sections of
 * Impostazioni (DESIGN.md §4).
 */
export const ALIASES = { agentmem: 'sistema', voce: 'journal', accessi: 'sistema', gestisci: 'sistema' };

/** The Impostazioni sub-section an old section id opens (js/tabs/sistema.js). */
export const SETTINGS_ALIASES = { accessi: 'memaccess', gestisci: 'gestisci' };

/**
 * The sidebar groups. A person who has a project space gets the «Progetti»
 * group first, as the entry point (SPEC §95.7); everyone else the personal
 * navigation only. There is no lens: nothing is hidden or reordered by a mode.
 */
export function navGroups(hasWork = false, modules = null) {
  return withModules(hasWork ? [PROJECTS_GROUP, ...NAV] : NAV, modules);
}

/**
 * Is a section reachable? Every personal one always; the project sections
 * (Progetti, Panoramica, Ticket, Gestione) whenever the person has a project
 * space — a link from a project page must not bounce.
 */
export function tabAllowed(id, hasWork = false) {
  if (HIDDEN_TABS.some(x => x.id === id)) return true;
  if (TABS.some(x => x.id === id)) return true;
  return hasWork && WORK_TABS.some(x => x.id === id);
}

/** Where a section that does not exist lands (handoff §5): Oggi. */
export function landing() {
  return 'oggi';
}

/**
 * The mobile bottom bar (PWA): two sections, the raised ERI orb, two more.
 * `eri` and `more` are actions, not sections.
 */
export const BOTTOM_PERSONAL = [
  { id: 'oggi', icon: 'wb_sunny' },
  { id: 'cerca', icon: 'search' },
  { action: 'eri' },
  { id: 'memorie', icon: 'neurology' },
  { action: 'more', icon: 'grid_view' },
];
/**
 * The mobile bottom bar. With a project space, Progetti replaces Cerca (entry
 * point to projects); the sheet has Cerca instead.
 */
export function bottomItems(hasWork = false) {
  if (hasWork)
    return [
      { id: 'oggi', icon: 'wb_sunny' },
      { id: 'progetti', icon: 'folder' },
      { action: 'eri' },
      { id: 'memorie', icon: 'neurology' },
      { action: 'more', icon: 'grid_view' },
    ];
  return BOTTOM_PERSONAL;
}

/**
 * The administration sections of the project area (desktop page sections of
 * `altro`, mobile sheet tiles): members and invitations, GitHub/Forgejo,
 * linked accounts, linked folders, agents and approvals, settings.
 * `section` keys js/tabs/altro.js.
 */
export const WORK_MORE = [
  { section: 'members',  icon: 'group' },
  { section: 'forges',   icon: 'code' },
  { section: 'accounts', icon: 'link' },
  { section: 'folders',  icon: 'folder_shared' },
  { section: 'agents',   icon: 'smart_toy' },
  { section: 'settings', icon: 'settings' },
];

/**
 * The «Altro» sheet: every section that is not in the bar; with a project
 * space also the overview, Ticket and the project administration tiles (the
 * bar has Progetti instead of Cerca, so Cerca moves here too).
 */
export function sheetItems(hasWork = false, modules = null) {
  const inBar = new Set(bottomItems(hasWork).map(x => x.id).filter(Boolean));
  const ny = OPTIONAL_ITEMS.filter(x => needsOk(x, modules));
  const projects = hasWork
    ? [...WORK_TABS.filter(x => !inBar.has(x.id) && x.id !== 'altro'), ...WORK_MORE.map(x => ({ id: 'altro', ...x }))]
    : [];
  return [...ny, ...filterNeeds(TABS.filter(x => !inBar.has(x.id)), modules), ...filterNeeds(projects, modules)];
}

/** Sections an address may open directly (`/?tab=note`, ERI Note / ERI Task shortcuts, `/?tab=finanza` from a bank card). Anything else: ''. */
export const URL_TABS = ['note', 'task', 'finanza'];
export function tabFromSearch(search) {
  try { const v = new URLSearchParams(String(search || '')).get('tab'); return URL_TABS.includes(v) ? v : ''; } catch { return ''; }
}
