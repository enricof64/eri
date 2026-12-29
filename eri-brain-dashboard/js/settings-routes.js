// SPDX-License-Identifier: MPL-2.0
/**
 * Settings deep-link resolver (pure, no DOM). Design: docs/design/2026-11-18-settings-information-architecture.md §4.
 *
 * Every id that was ever emitted in `?settings=<id>` (dashboard, server, apps, notifications) keeps working
 * forever: installed APKs do not update by themselves. `legacy` is the section the CURRENT strip of
 * `tabs/sistema.js` understands; `admin` / `member` are the pages of the new structure (6 «Me» pages, 4
 * «Admin» pages) and are used once those pages exist. The table is also committed as
 * `settings-routes.json` (tests keep the two equal) so server-side checks can read the same data.
 */

/** New pages: canonical id → area and the legacy section that shows it today. */
export const PAGES = {
  'me-profile':        { area: 'me',    legacy: 'aspetto' },
  'me-connections':    { area: 'me',    legacy: 'collegamenti' },
  'me-chat':           { area: 'me',    legacy: 'chat' },
  'me-notifications':  { area: 'me',    legacy: 'proattivo' },
  'me-devices':        { area: 'me',    legacy: 'telefono' },
  'me-memory':         { area: 'me',    legacy: 'memaccess' },
  'admin-overview':    { area: 'admin', legacy: 'panoramica' },
  'admin-services':    { area: 'admin', legacy: 'servizi' },
  'admin-models':      { area: 'admin', legacy: 'modelli' },
  'admin-people':      { area: 'admin', legacy: 'utenti' },
};

const m = (page, card) => (card ? { page, card } : { page });
const n = (page, card) => ({ ...m(page, card), notice: 'admin_only' });

/** Old id → where it lands, by role. A restricted target for a member always carries a notice. */
export const ROUTES = {
  panoramica:    { legacy: 'panoramica',   admin: m('admin-overview', 'health'),   member: n('me-profile') },
  aggiornamenti: { legacy: 'aggiornamenti', admin: m('admin-overview', 'updates'), member: n('me-profile') },
  istanza:       { legacy: 'istanza',      admin: m('admin-models', 'instance'),   member: n('me-profile') },
  modelli:       { legacy: 'modelli',      admin: m('admin-models', 'roles'),      member: n('me-chat') },
  servizi:       { legacy: 'servizi',      admin: m('admin-services', 'services'), member: n('me-connections') },
  connettori:    { legacy: 'servizi',      admin: m('admin-services', 'services'), member: n('me-connections') },
  sorgenti:      { legacy: 'servizi',      admin: m('admin-services', 'services'), member: n('me-connections') },
  moduli:        { legacy: 'moduli',        admin: m('admin-services', 'modules'),    member: n('me-profile') },
  automazioni:   { legacy: 'automazioni',  admin: m('admin-services', 'automations'), member: n('me-profile') },
  trasformazioni: { legacy: 'trasformazioni', admin: m('admin-services', 'transformations'), member: n('me-profile') },
  utenti:        { legacy: 'utenti',       admin: m('admin-people', 'people'),     member: n('me-profile') },
  visibilita:    { legacy: 'visibilita',   admin: m('admin-people', 'visibility'), member: n('me-memory') },
  accessi:       { legacy: 'accessi',      admin: m('admin-people', 'grants'),     member: n('me-memory') },
  gestisci:      { legacy: 'gestisci',     admin: m('admin-people', 'actas'),      member: m('me-profile', 'audit') },
  collegamenti:  { legacy: 'collegamenti', admin: m('me-connections', 'connections'), member: m('me-connections', 'connections') },
  funzioni:      { legacy: 'funzioni',     admin: m('me-connections', 'status'),   member: m('me-connections', 'status') },
  setup:         { legacy: 'setup',        admin: m('me-connections', 'setup'),    member: m('me-connections', 'setup') },
  chat:          { legacy: 'chat',         admin: m('me-chat', 'prefs'),           member: m('me-chat', 'prefs') },
  mymodels:      { legacy: 'mymodels',     admin: m('me-chat', 'keys'),            member: m('me-chat', 'keys') },
  usage:         { legacy: 'usage',         admin: m('me-chat', 'usage'),           member: m('me-chat', 'usage') },
  proattivo:     { legacy: 'proattivo',    admin: m('me-notifications', 'proactive'), member: m('me-notifications', 'proactive') },
  sicurezza:     { legacy: 'sicurezza',     admin: m('me-chat', 'safety'),         member: m('me-chat', 'safety') },
  telefono:      { legacy: 'telefono',     admin: m('me-devices', 'appset'),       member: m('me-devices', 'appset') },
  app:           { legacy: 'app',          admin: m('me-devices', 'app'),          member: m('me-devices', 'app') },
  memaccess:     { legacy: 'memaccess',    admin: m('me-memory', 'access'),        member: m('me-memory', 'access') },
  importai:      { legacy: 'importai',     admin: m('me-profile', 'introduction'), member: m('me-profile', 'introduction') },
  importchats:   { legacy: 'importchats',  admin: m('me-profile', 'introduction'), member: m('me-profile', 'introduction') },
  interview:     { legacy: 'interview',    admin: m('me-profile', 'introduction'), member: m('me-profile', 'introduction') },
  spazi:         { legacy: 'spazi',        admin: m('me-memory', 'spaces'),        member: m('me-memory', 'spaces') },
  aspetto:       { legacy: 'aspetto',      admin: m('me-profile', 'appearance'),   member: m('me-profile', 'appearance') },
};

/** Focus values that mean a shared (admin-only) card even when the old id was `collegamenti`. */
// The GitHub App card is rendered by the Connections section (renderCollegamenti, admin only): until it is split out
// it stays in Connections for administrators; a member gets a notice and the same page.
export const FOCUS_ADMIN_PAGE = { 'github-app': { page: 'me-connections', card: 'connections' } };

const hasOwn = (o, k) => Object.hasOwn(o, k);

/**
 * Resolve an old or canonical settings id.
 * @param {{section: string, focus?: string, isAdmin?: boolean}} q  isAdmin undefined = role not known yet (URL parse at boot)
 * @returns {{legacy: string, page: string, card?: string, focus?: string, notice?: string}}
 *   `legacy` is always a section id the current strip renders; an unknown id never fails silently: it lands on the
 *   first «Me» section with `notice: 'unknown'`.
 */
export function resolveSettingsLink({ section, focus, isAdmin } = {}) {
  const id = typeof section === 'string' ? section : '';
  const f = focus ? { focus } : {};
  if (hasOwn(PAGES, id)) {
    return { legacy: PAGES[id].legacy, page: id, ...f };
  }
  if (!hasOwn(ROUTES, id)) {
    return { legacy: 'collegamenti', page: 'me-connections', notice: 'unknown', ...f };
  }
  const r = ROUTES[id];
  // isAdmin undefined (role unknown at boot): the admin row, without a notice; only an explicit `false` is a member.
  let target = isAdmin === false ? r.member : r.admin;
  if (id === 'collegamenti' && hasOwn(FOCUS_ADMIN_PAGE, focus || '')) {
    target = isAdmin !== false ? FOCUS_ADMIN_PAGE[focus] : { page: 'me-connections', card: 'connections', notice: 'admin_only' };
  }
  return { legacy: r.legacy, ...target, ...f };
}

/** Every id the resolver accepts (old, canonical): used by tests and the smoke. */
export const KNOWN_IDS = [...Object.keys(ROUTES), ...Object.keys(PAGES)];
