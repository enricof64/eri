// SPDX-License-Identifier: AGPL-3.0-only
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

/**
 * The «apps» control of the chat page (ERI Brain, ERI Note, ERI Task). Each entry is a plain link into the dashboard:
 * on the web it opens the named dashboard window on the right section (`?tab=` is the dashboard's, shell-model.js);
 * in the desktop shell the same link is routed to the sibling app when installed (SPEC §289.5). `win` doubles as the
 * product key the shell reads from the window name, so keep them in step with apps/eri-desktop/src-tauri/src/product.rs.
 */
export const APPS = [
  { id: 'brain', win: DASHBOARD_WINDOW, tab: '',     icon: 'neurology',  label: 'chatpage.app_brain' },
  { id: 'note',  win: 'eri-note',       tab: 'note', icon: 'edit_note',  label: 'chatpage.app_note' },
  { id: 'task',  win: 'eri-task',       tab: 'task', icon: 'task_alt',   label: 'chatpage.app_task' },
];

/** href of an app's link: the dashboard's origin plus `/` or `/?tab=<id>`. */
export function appHref(app, origin) {
  return dashboardOrigin(origin) + (app.tab ? '/?tab=' + app.tab : '/');
}
