/**
 * Pure helpers of the standalone chat page (chat.html, js/chat-page.js,
 * SPEC §202). No DOM, no imports: node-testable.
 */

/** Name of the window the dashboard opens in, so a second click reuses it. */
export const DASHBOARD_WINDOW = 'eri-dashboard';

/**
 * Where does a click on a link go?
 *  - 'dashboard': a same-origin link into the dashboard shell (`/`,
 *    `/?settings=…`, `/?space=…&project=…`, `/index.html`): the chat page has
 *    no dashboard around it, so it opens in the named dashboard window;
 *  - 'default': everything else (files, `/assist/…` downloads, other pages,
 *    other origins, links that already ask for a window or a download).
 * `link` is `{href, target, download}`; `origin` the page's origin.
 */
export function linkTarget(link, origin) {
  if (!link || link.download || link.target) return 'default';
  // A bare fragment is this page's own anchor, whatever the base resolves to.
  if (String(link.href || '').startsWith('#')) return 'default';
  let u;
  try { u = new URL(String(link.href || ''), origin); } catch { return 'default'; }
  if (u.origin !== origin) return 'default';
  return u.pathname === '/' || u.pathname === '/index.html' ? 'dashboard' : 'default';
}

/** Dashboard URL for a link already known to be 'dashboard' (path + query only). */
export function dashboardHref(href, origin) {
  const u = new URL(String(href), origin);
  return u.pathname + u.search + u.hash;
}

/**
 * Origin of the dashboard for a chat page served at `chat.<domain>`: the dashboard is `brain.<domain>`
 * there (the chat host rewrites `/` to the chat page). Anywhere else the dashboard is the page's own origin.
 */
export function dashboardOrigin(origin) {
  try {
    const u = new URL(origin);
    if (u.hostname.startsWith('chat.')) { u.hostname = 'brain.' + u.hostname.slice(5); return u.origin; }
  } catch { /* not a URL: keep it */ }
  return origin;
}
