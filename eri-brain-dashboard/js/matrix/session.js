// SPDX-License-Identifier: MPL-2.0
/**
 * The Matrix session of ONE browser tab. Policy: the access token is kept in sessionStorage only (it dies with the
 * tab; never persistent storage, never a cookie), the password is never kept anywhere, message text is never stored.
 * Sign-out calls /logout (the device disappears from the account) and clears this. Every access is guarded: a
 * private window or blocked storage just means "sign in again".
 */
const KEY = 'eri.mx.session';

export function loadSession(store = globalThis.sessionStorage) {
  try {
    const j = JSON.parse(store.getItem(KEY) || 'null');
    if (j && typeof j.token === 'string' && typeof j.userId === 'string' && typeof j.homeserver === 'string') return j;
  } catch { /* none */ }
  return null;
}
export function saveSession(s, store = globalThis.sessionStorage) {
  try { store.setItem(KEY, JSON.stringify({ homeserver: s.homeserver, userId: s.userId, deviceId: s.deviceId, token: s.token })); } catch { /* memory only */ }
}
export function clearSession(store = globalThis.sessionStorage) { try { store.removeItem(KEY); } catch { /* nothing */ } }

/** A stored session is only valid for the homeserver the dashboard is configured with right now. */
export function sessionFor(homeserver, store) {
  const s = loadSession(store);
  return s && s.homeserver === homeserver ? s : null;
}

/**
 * The one-time `loginToken` the homeserver appends to the return URL after single sign-on. It is taken out of the
 * address bar and the history entry at once (so it is never bookmarked, shared or left in a back-stack), and the
 * clean address (no token, no hash) is what the next redirect should come back to. Returns '' when there is none.
 */
export function takeLoginToken(loc = globalThis.location, hist = globalThis.history) {
  try {
    const u = new URL(loc.href);
    const tok = u.searchParams.get('loginToken') || '';
    if (!tok) return '';
    u.searchParams.delete('loginToken');
    if (hist && typeof hist.replaceState === 'function') hist.replaceState(hist.state, '', u.pathname + u.search + u.hash);
    return tok;
  } catch { return ''; }
}

/** Where single sign-on should return to: this page, without a stale token or hash. */
export function returnUrl(loc = globalThis.location) {
  try { const u = new URL(loc.href); u.searchParams.delete('loginToken'); u.hash = ''; return u.toString(); } catch { return ''; }
}
