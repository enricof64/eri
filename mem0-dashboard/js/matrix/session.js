// SPDX-License-Identifier: AGPL-3.0-only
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
