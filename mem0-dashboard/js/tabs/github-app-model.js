// SPDX-License-Identifier: AGPL-3.0-only
/** Pure helpers for «Collega GitHub», the install's GitHub App (SPEC §72, §88).
 * No DOM: unit-tested under node.
 *
 * Server: brain-assist `GET /v1/code/github-app` →
 * `{configured, app: {slug, install_url, permissions_url}, permissions_ok,
 *   installations: [{id, account, repository_selection, repos, html_url, permissions_ok}], error}`.
 */

export const STATE_KEY = 'sb-ghapp-state';

/** Where the App is: a translation key + params. */
export function appState(st) {
  if (!st || !st.configured) return { step: 'none', key: 'tab.sistema.ghapp.state_none', params: {} };
  const inst = Array.isArray(st.installations) ? st.installations : [];
  if (!inst.length) {
    return st.error
      ? { step: 'created', key: 'tab.sistema.ghapp.state_unknown', params: {} }
      : { step: 'created', key: 'tab.sistema.ghapp.state_created', params: {} };
  }
  if (inst.some(i => i && i.repository_selection === 'all')) {
    return { step: 'installed', key: 'tab.sistema.ghapp.state_all', params: {} };
  }
  const n = inst.reduce((a, i) => a + (Number.isInteger(i && i.repos) ? i.repos : 0), 0);
  return { step: 'installed', key: 'tab.sistema.ghapp.state_installed', params: { n } };
}

/** What still needs the owner on GitHub for ERI Code to push (new permissions). */
export function pendingPermissions(st) {
  if (!st || !st.configured) return { app: false, installs: [] };
  return {
    app: st.permissions_ok === false,
    installs: (st.installations || []).filter(i => i && i.permissions_ok === false),
  };
}

/** GitHub's redirect back (`?code=…&state=…`) for the setup THIS browser started, else null. */
export function returnParams(search, saved) {
  const q = new URLSearchParams(search || '');
  const code = q.get('code') || '';
  const state = q.get('state') || '';
  if (!code || !state || !saved || state !== saved) return null;
  return { code, state };
}

/** `href` without GitHub's `code` and `state` (the one-time code must not stay in the address bar). */
export function cleanUrl(href) {
  const u = new URL(href);
  u.searchParams.delete('code');
  u.searchParams.delete('state');
  return u.toString();
}

/** Where GitHub sends the browser back: this page, without query or hash. */
export function redirectUrl(loc) {
  return `${loc.origin}${loc.pathname}`;
}
