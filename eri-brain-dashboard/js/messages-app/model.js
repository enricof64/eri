// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Messages (messages.html), pure helpers: routes, the address of the app, the dashboard link, keyboard moves.
 * No DOM, no imports, no storage: node-testable. The page navigates with the URL hash, like mail.html and finance.html:
 *   #/                 the list of conversations
 *   #/room/<id>        one conversation (the Matrix room id, percent-encoded: it holds `!` and `:`)
 *   #/call/<id>        placeholder for the video-call feature (a room id too); today a page that says so and links back
 */

const ID_MAX = 300;
const ID_OK = /^[^\s/#?]+$/;

/** hash -> {name:'list'} | {name:'room', id} | {name:'call', id}; anything else is the list. */
export function parseRoute(hash) {
  const h = String(hash || '').replace(/^#\/?/, '');
  const m = /^(room|call)\/([^/]+)\/?$/.exec(h);
  if (!m) return { name: 'list' };
  let id = '';
  try { id = decodeURIComponent(m[2]); } catch { return { name: 'list' }; }
  if (!id || id.length > ID_MAX || !ID_OK.test(id)) return { name: 'list' };
  return { name: m[1], id };
}

/** route -> hash (the inverse of parseRoute). */
export function routeHash(route) {
  if (route && (route.name === 'room' || route.name === 'call') && route.id) return `#/${route.name}/${encodeURIComponent(route.id)}`;
  return '#/';
}

/** The configured address of this app (`messagesUrl` of config.js): one http(s) origin, no credentials, no path; else ''. */
export function messagesUrlFromConfig(cfg) {
  const raw = cfg && typeof cfg.messagesUrl === 'string' ? cfg.messagesUrl.trim() : '';
  if (!raw) return '';
  try {
    const u = new URL(raw);
    if ((u.protocol !== 'https:' && u.protocol !== 'http:') || u.username || u.password) return '';
    if ((u.pathname !== '/' && u.pathname !== '') || u.search || u.hash) return '';
    return u.origin;
  } catch { return ''; }
}

/** The link the dashboard's Messages tab shows to open the dedicated app ('' = no link). `room` opens that conversation. */
export function messagesAppHref(cfg, room = '') {
  const base = messagesUrlFromConfig(cfg);
  if (!base) return '';
  return base + '/messages.html' + (room ? routeHash({ name: 'room', id: room }) : '');
}

/**
 * Origin of the dashboard seen from a Messages page at `messages.<domain>`: the dashboard is `brain.<domain>` there
 * (same convention as chat.<domain>, js/chat-page-model.js). Anywhere else it is the page's own origin.
 */
export function dashboardOriginFor(origin) {
  try {
    const u = new URL(origin);
    if (u.hostname.startsWith('messages.')) { u.hostname = 'brain.' + u.hostname.slice('messages.'.length); return u.origin; }
  } catch { /* not a URL: keep it */ }
  return origin;
}

/** Next/previous index in a list of `n` rows for the j / k keys; clamps, never wraps. -1 = nothing selected yet. */
export function stepIndex(current, n, dir) {
  if (!n) return -1;
  if (current < 0) return dir > 0 ? 0 : n - 1;
  return Math.max(0, Math.min(n - 1, current + (dir > 0 ? 1 : -1)));
}

/** What a key does on the page, or '' (never while typing in a field, never with Ctrl/Cmd/Alt). `singleKeys` false turns j / k off (WCAG 2.1.4); `?` stays. */
export function shortcutFor(e, typing, singleKeys = true) {
  if (!e || e.ctrlKey || e.metaKey || e.altKey) return '';
  if (typing) return '';
  switch (e.key) {
    case '?': return 'help';
    case 'j': return singleKeys ? 'next' : '';
    case 'k': return singleKeys ? 'prev' : '';
    default: return '';
  }
}

/** The shortcuts the help sheet lists: [key label, i18n key]. `/` and Esc live in the Matrix view itself. */
export const SHORTCUTS = Object.freeze([
  ['/', 'messagesapp.key_search'], ['j / k', 'messagesapp.key_move'], ['Esc', 'messagesapp.key_back'], ['?', 'messagesapp.key_help'],
]);
