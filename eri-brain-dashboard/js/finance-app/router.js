// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (new web UI), the hash router. Pure: it maps `#/accounts/c1` to a route object and back.
 * Nothing sensitive is ever put in the hash: only the section and an opaque account id or a ticker symbol.
 * Search text and filters live in memory, never in the URL.
 */

export const SECTIONS = ['overview', 'accounts', 'holdings', 'flows', 'roles', 'activity', 'settings', 'goals', 'analysis', 'legacy'];
/** The sections the nav shows, in order. `holdings` is a tab of the accounts section, not a nav item of its own. */
export const NAV = [
  { id: 'overview', icon: 'dashboard' },
  { id: 'accounts', icon: 'account_balance_wallet', also: ['holdings'] },
  { id: 'flows', icon: 'swap_horiz' },
  { id: 'goals', icon: 'flag' },
  { id: 'analysis', icon: 'auto_awesome' },
  { id: 'legacy', icon: 'history' },
  { id: 'settings', icon: 'settings' },
];

const SAFE = /^[\w.\-:]{1,80}$/;
/** The tabs of «Budget e cassa» (the third, «Flussi», is the classic history view under `#/legacy`). */
export const BUDGET_TABS = ['month', 'cash'];

/** `parseRoute('#/accounts/c1')` → `{ name: 'accounts', id: 'c1' }`. Anything unknown is the overview (never a blank page). */
export function parseRoute(hash) {
  const raw = String(hash || '').replace(/^#\/?/, '').split('?')[0];
  const [name, ...rest] = raw.split('/').filter(Boolean);
  if (!SECTIONS.includes(name)) return { name: 'overview', id: '' };
  let id = '';
  if (rest.length) {
    try { id = decodeURIComponent(rest[0]); } catch { id = ''; }
    if (!SAFE.test(id)) id = '';
  }
  if (name === 'flows') return { name, id: BUDGET_TABS.includes(id) ? id : '' };
  return { name, id: name === 'accounts' || name === 'holdings' || (name === 'activity' && /^\d{1,9}$/.test(id)) ? id : '' };
}

/** The hash of a route: `routeHref('accounts', 'c1')` → `#/accounts/c1`. */
export function routeHref(name, id = '') {
  const n = SECTIONS.includes(name) ? name : 'overview';
  return '#/' + n + (id && SAFE.test(String(id)) ? '/' + encodeURIComponent(id) : '');
}

/** The nav item a route lights up (`holdings` belongs to `accounts`, «Conti e ruoli» to «Budget e cassa»; «Impostazioni» has its own entry). */
export function navFor(route) {
  if (route && (route.name === 'roles' || route.name === 'activity')) return 'flows';
  const item = NAV.find(n => n.id === route.name || (n.also || []).includes(route.name));
  return item ? item.id : 'overview';
}
