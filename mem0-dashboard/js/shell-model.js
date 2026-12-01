// SPDX-License-Identifier: AGPL-3.0-only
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
export const NAV = [
  { group: 'giornata', items: [
    { id: 'oggi',       icon: 'wb_sunny' },
    // The assistant's chat (brain-assist, SPEC §16).
    { id: 'chat',       icon: 'forum', space: true },
    { id: 'calendario', icon: 'calendar_month' },
    { id: 'task',       icon: 'task_alt' },
    // ERI's own notes (ERI Note's, via brain-assist), not the wiki (SPEC §214).
    { id: 'note',       icon: 'edit_note' },
    { id: 'news',       icon: 'inbox' },
    { id: 'journal',    icon: 'menu_book', space: true },
    { id: 'timeline',   icon: 'timeline' },
  ]},
  { group: 'conoscenza', items: [
    { id: 'cerca',      icon: 'search', space: true },
    { id: 'memorie',    icon: 'neurology', space: true },
    { id: 'rag',        icon: 'description', space: true },
    { id: 'wiki',       icon: 'article' },
    { id: 'grafo',      icon: 'hub' },
    { id: 'sessioni',   icon: 'terminal', space: true },
  ]},
  { group: 'persone', items: [
    { id: 'crm',        icon: 'group' },
    // The SMS an ERI Messaggi app copied from its phone (SPEC §360.7).
    { id: 'messaggi',   icon: 'chat' },
    { id: 'mappa',      icon: 'map' },
  ]},
  // Finanza and Salute say what they miss (a connector) instead of appearing
  // months later: an item that explains itself is an invitation.
  { group: 'vita', items: [
    { id: 'finanza',    icon: 'account_balance_wallet', beta: true },
    { id: 'salute',     icon: 'favorite', beta: true },
  ]},
  // «Accessi alle memorie» and «Gestisci utenti» are sub-sections of
  // Impostazioni since the redesign (DESIGN.md §4: «move them out of the main
  // nav»); their old ids are aliases below.
  { group: 'sistema', items: [
    { id: 'sistema',    icon: 'settings' },
  ]},
];

/**
 * The «Lavoro» shell (work spaces, Phase 2 web): Oggi Lavoro, Progetti (with
 * the project page), Ticket, Chat, Altro — the approved information
 * architecture — then the sections that can read a work space's archive.
 * `work: true` marks the sections that exist only with work spaces.
 * «Modalità Lavoro» puts it first (SPEC §131); it never hides the rest.
 */
export const WORK_NAV = [
  { group: 'lavoro', items: [
    { id: 'lavoro',   icon: 'wb_sunny', space: true, work: true },
    { id: 'progetti', icon: 'folder', space: true, work: true },
    { id: 'ticket',   icon: 'task_alt', space: true, work: true },
    { id: 'chat',     icon: 'forum', space: true },
    { id: 'altro',    icon: 'grid_view', space: true, work: true },
  ]},
  { group: 'conoscenza', items: [
    { id: 'cerca',    icon: 'search', space: true },
    { id: 'memorie',  icon: 'neurology', space: true },
    { id: 'rag',      icon: 'description', space: true },
    { id: 'journal',  icon: 'menu_book', space: true },
    { id: 'sessioni', icon: 'terminal', space: true },
  ]},
];

/** Flat list, for everything that reasons on «the sections» (personal). */
export const TABS = NAV.flatMap(g => g.items);
const WORK_TABS = WORK_NAV.flatMap(g => g.items);

/**
 * Sections that are not in the menus: «eri» is the mobile conversation (the
 * raised orb of the bottom bar opens it), the dock's job on desktop.
 */
export const HIDDEN_TABS = [
  { id: 'eri', icon: 'auto_awesome', space: true, mobileOnly: true },
  // SPEC §427: one agent's board of hand-offs; reached by its address while AGENT_HANDOFF_RECORD is a server-side choice
  { id: 'lavagna-agente', icon: 'view_kanban', space: true, work: true },
  // «Serve a te» (SPEC §421): reachable always, listed in the menus only while the server has it on (`withNeedsYou`).
  { id: 'serve-a-te', icon: 'notifications', space: false },
];

/** The «Serve a te» entry, offered by the menus only when the server answered the probe (NEEDS_YOU_ENABLED). */
export const NEEDS_YOU_ITEM = HIDDEN_TABS.find(x => x.id === 'serve-a-te');
/** `groups` with «Serve a te» right after Oggi when `on`; the same array otherwise (flag off = today's shell). */
export function withNeedsYou(groups, on) {
  if (!on) return groups;
  return groups.map(g => (g.items.some(x => x.id === 'oggi') && !g.items.some(x => x.id === NEEDS_YOU_ITEM.id))
    ? { ...g, items: g.items.flatMap(x => (x.id === 'oggi' ? [x, NEEDS_YOU_ITEM] : [x])) } : g);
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
export const ARCHIVE_TABS = WORK_NAV.find(g => g.group === 'conoscenza').items.map(x => x.id);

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
 * The sidebar groups. `lens` = «Modalità Lavoro» (SPEC §131): the work
 * navigation first, then every personal group without the sections it
 * already shows — nothing disappears. Without the lens and with work spaces,
 * projects come first as the entry point (SPEC §95.7).
 */
export function navGroups(lens, hasWork = false, needsYou = false) {
  if (lens && hasWork) return [...WORK_NAV, ...personalRest()];
  return withNeedsYou(hasWork ? [PROJECTS_GROUP, ...NAV] : NAV, needsYou);
}

/** The personal groups minus the sections of the work navigation. */
function personalRest() {
  const shown = new Set(WORK_TABS.map(x => x.id));
  return NAV.map(g => ({ group: g.group, items: g.items.filter(x => !shown.has(x.id)) }))
    .filter(g => g.items.length);
}

/**
 * Is a section reachable? Every personal one always; the work sections
 * (Oggi Lavoro, Progetti, Ticket, Altro) whenever the person has a work space,
 * with or without the lens — a link from a project page must not bounce.
 */
export function tabAllowed(id, hasWork = false) {
  if (HIDDEN_TABS.some(x => x.id === id)) return true;
  if (TABS.some(x => x.id === id)) return true;
  return hasWork && WORK_TABS.some(x => x.id === id);
}

/**
 * A Progetti group that appears in Personal when there are work spaces.
 * Entry point to work spaces (SPEC §95.7).
 */
export const PROJECTS_GROUP = { group: 'progetti', items: [{ id: 'progetti', icon: 'folder', space: true, work: true }] };

/**
 * Where a section that does not exist lands (handoff §5): Oggi Lavoro with
 * «Modalità Lavoro», Oggi otherwise.
 */
export function landing(lens) {
  return lens ? 'lavoro' : 'oggi';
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
export const BOTTOM_WORK = [
  { id: 'lavoro', icon: 'wb_sunny' },
  { id: 'progetti', icon: 'folder' },
  { action: 'eri' },
  { id: 'ticket', icon: 'task_alt' },
  { action: 'more', icon: 'grid_view' },
];

/**
 * The mobile bottom bar. With «Modalità Lavoro», the work bar. Without it and
 * with work spaces, Progetti replaces Cerca (entry point to projects); the
 * sheet has Cerca instead.
 */
export function bottomItems(lens, hasWork = false) {
  if (lens && hasWork) return BOTTOM_WORK;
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
 * Lavoro's «Altro» (desktop page sections, mobile sheet tiles): members and
 * invitations, GitHub/Forgejo, linked accounts, linked folders, agents and
 * approvals, Lavoro settings. `section` keys js/tabs/altro.js.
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
 * The «Altro» sheet: every section that is not in the bar, then — with work
 * spaces — the «Modalità Lavoro» toggle. With the lens: Lavoro's Altro
 * sections, the other work sections, then every personal section (SPEC §131:
 * nothing disappears). Without it and with work spaces, the bar has Progetti
 * instead of Cerca, so Cerca moves to the sheet.
 */
export function sheetItems(lens, hasWork = false, needsYou = false) {
  const inBar = new Set(bottomItems(lens, hasWork).map(x => x.id).filter(Boolean));
  const toggle = hasWork ? [{ action: 'work-mode', icon: 'work' }] : [];
  const ny = needsYou ? [NEEDS_YOU_ITEM] : [];
  if (!(lens && hasWork)) return [...ny, ...TABS.filter(x => !inBar.has(x.id)), ...toggle];
  const work = WORK_TABS.filter(x => !inBar.has(x.id) && x.id !== 'altro');
  const listed = new Set([...inBar, ...work.map(x => x.id)]);
  return [
    ...ny,
    ...WORK_MORE.map(x => ({ id: 'altro', ...x })),
    ...work,
    ...TABS.filter(x => !listed.has(x.id)),
    ...toggle,
  ];
}

/** Sections an address may open directly (`/?tab=note`, ERI Note / ERI Task shortcuts). Anything else: ''. */
export const URL_TABS = ['note', 'task'];
export function tabFromSearch(search) {
  try { const v = new URLSearchParams(String(search || '')).get('tab'); return URL_TABS.includes(v) ? v : ''; } catch { return ''; }
}
