// SPDX-License-Identifier: MPL-2.0
/** Pure helpers for «Connetti GitHub» (SPEC §89). No DOM: unit-tested under node.
 *
 * Server: brain-assist `GET /v1/github` →
 * `{available, connected, login, broken, installations: [{id, account, account_type,
 *   repository_selection, manage_url}], install_url, app, can_connect, error}`.
 */

/** sessionStorage key: GitHub's return, kept across the boot until the card finishes it. */
export const RETURN_KEY = 'sb-gh-return';
/** The prefix of the states brain-assist makes for «Connetti GitHub» (the admin's manifest flow has none). */
export const STATE_PREFIX = 'gh1.';
const RETURN_PARAMS = ['code', 'state', 'installation_id', 'setup_action'];

/** GitHub sent the browser back here: after the sign-in (`code` + our `state`) or after
 * choosing repositories (`installation_id` + `setup_action`). Anything else → null
 * (the admin's manifest return is left to its own card). The ids are never trusted:
 * the server re-reads the installations with the person's token. */
export function returnFrom(search) {
  const q = new URLSearchParams(search || '');
  const code = q.get('code') || '';
  const state = q.get('state') || '';
  if (code && state.startsWith(STATE_PREFIX)) return { kind: 'callback', code, state };
  if (q.get('installation_id') && q.get('setup_action')) return { kind: 'sync' };
  return null;
}

/** `href` without GitHub's parameters (the one-time code must not stay in the address bar). */
export function cleanReturn(href) {
  const u = new URL(href);
  for (const k of RETURN_PARAMS) u.searchParams.delete(k);
  return u.toString();
}

/** What the card says: a translation key + params, and which buttons it draws. */
export function cardState(st) {
  if (!st || !st.available) return { step: 'off', key: '', params: {} };
  if (st.broken) return { step: 'broken', key: 'tab.sistema.github.state_broken', params: { login: st.login || '' } };
  if (!st.connected) return { step: 'none', key: 'tab.sistema.github.state_none', params: {} };
  const inst = Array.isArray(st.installations) ? st.installations : [];
  if (!inst.length) return { step: 'no_repos', key: 'tab.sistema.github.state_no_repos', params: { login: st.login || '' } };
  return { step: 'connected', key: 'tab.sistema.github.state_connected', params: { login: st.login || '' } };
}

/** «acme · tutti i repo» / «acme · repo scelti». */
export function installLabel(i) {
  return {
    account: (i && i.account) || '?',
    key: i && i.repository_selection === 'all' ? 'tab.sistema.github.repos_all' : 'tab.sistema.github.repos_some',
  };
}

/** A work space's GitHub block (`GET /v1/github/spaces/{id}`): rows to unlink, rows to link. */
export function spaceRows(d) {
  return {
    linked: (d && Array.isArray(d.installations) ? d.installations : []).filter(i => i && i.installation_id),
    available: (d && Array.isArray(d.available) ? d.available : []).filter(i => i && i.id),
    manage: !!(d && d.can_manage),
  };
}

/** ERI Code's connections: the person's «Connetti GitHub» is not a pasted token (no remove). */
export const isApp = c => !!(c && c.app);

/** An avatar the page may draw: the server sends a small `data:` image (the CSP allows no third-party host). */
export const safeAvatar = u => (/^data:image\/(png|jpeg);base64,[A-Za-z0-9+/=]+$/.test(u || '') ? u : '');

/** What the device-flow dialog says for one server answer (`POST /v1/github/device/…`):
 * `{step, key, params, code?, login?, name?, avatar?}`. Pure: unit-tested under node. */
export function deviceView(d, status) {
  const state = (d && d.state) || 'error';
  if (state === 'pending') {
    return { step: 'waiting', key: 'tab.sistema.github.dialog.waiting', params: {}, code: d.user_code || '' };
  }
  if (state === 'done') {
    const s = status || (d && d.status) || {};
    return { step: 'done', key: 'tab.sistema.github.dialog.done', params: { login: s.login || '' },
      login: s.login || '', name: s.name || '', avatar: safeAvatar(s.avatar_url) };
  }
  if (state === 'denied') return { step: 'denied', key: 'tab.sistema.github.dialog.denied', params: {} };
  if (state === 'expired') return { step: 'expired', key: 'tab.sistema.github.dialog.expired', params: {} };
  if (state === 'cancelled') return { step: 'cancelled', key: 'tab.sistema.github.dialog.cancelled', params: {} };
  const code = (d && d.error) || '';
  if (code === 'github.device_disabled') return { step: 'error', key: 'tab.sistema.github.dialog.disabled', params: {} };
  if (code === 'github.rate_limited') return { step: 'error', key: 'tab.sistema.github.dialog.rate_limited', params: {} };
  return { step: 'error', key: 'tab.sistema.github.dialog.error', params: { message: code } };
}

/** The sign-in method the card uses: GitHub's web redirect when the install has it, else the device flow. */
export function connectMethod(st) {
  const m = (st && st.methods) || {};
  return m.web ? 'web' : m.device ? 'device' : 'web';
}
