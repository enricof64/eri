// SPDX-License-Identifier: AGPL-3.0-only
/** Pure helpers for the ERI Code forge cards (no DOM: unit-tested under node).
 *
 * Server: brain-assist `/v1/code/connections` (SPEC §25.13). The token never
 * comes back from the API: a connection shows its login, a short prefix and
 * the result of the last test.
 */

export const PROVIDERS = ['github', 'forgejo'];

/** Connections grouped by provider, in a stable order. */
export function byProvider(list) {
  const out = { github: [], forgejo: [] };
  for (const c of list || []) if (c && out[c.provider]) out[c.provider].push(c);
  return out;
}

/**
 * Find duplicate connections (same provider and same label, case-insensitive).
 * Returns an object mapping normalized keys to arrays of connections with count > 1.
 */
export function duplicates(connections) {
  const groups = {};
  for (const c of connections || []) {
    if (!c) continue;
    const key = `${c.provider}:${(c.label || c.login || '').toLowerCase()}`;
    if (!groups[key]) groups[key] = [];
    groups[key].push(c);
  }
  const result = {};
  for (const [key, conns] of Object.entries(groups)) {
    if (conns.length > 1) result[key] = conns;
  }
  return result;
}

/**
 * The status line of a connection as a translation key + params:
 * ok (as login, optional expiry) or failed (with the server's reason).
 */
export function checkStatus(c) {
  const ch = (c && c.check) || {};
  if (!ch.ok) return { key: 'tab.sistema.code.status_failed', params: { error: ch.error || '?' }, ok: false };
  if (ch.expires) {
    return { key: 'tab.sistema.code.status_ok_expires',
      params: { login: ch.login || c.login || '?', date: String(ch.expires).slice(0, 10) }, ok: true };
  }
  return { key: 'tab.sistema.code.status_ok', params: { login: ch.login || c.login || '?' }, ok: true };
}

/** Client-side sanity check of a Forgejo URL (the server does the real SSRF guard). */
export function looksLikeUrl(v, { optional = false } = {}) {
  const s = (v || '').trim();
  if (!s) return optional;
  return /^https?:\/\/[^\s/?#@]+(\/[^\s?#]*)?$/i.test(s);
}

/** Where the person creates a Forgejo token: `<public url>/user/settings/applications`. */
export function forgejoTokenPage(publicUrl, baseUrl) {
  const u = (publicUrl || baseUrl || '').trim().replace(/\/+$/, '');
  return looksLikeUrl(u) ? `${u}/user/settings/applications` : '';
}

/** The body of POST /v1/code/connections from the form values. */
export function connectionBody(provider, form) {
  const body = { provider, token: (form.token || '').trim(), label: (form.label || '').trim() };
  if (provider === 'forgejo') {
    body.base_url = (form.base_url || '').trim().replace(/\/+$/, '');
    body.public_url = (form.public_url || '').trim().replace(/\/+$/, '');
  }
  return body;
}
