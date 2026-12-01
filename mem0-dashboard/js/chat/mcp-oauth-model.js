// SPDX-License-Identifier: AGPL-3.0-only
/** Pure helpers for «Connect» on an OAuth tool source (SPEC §247). No DOM: unit-tested under node.
 *
 * Server: `GET /v1/mcp/servers/{id}` → `auth_type` (`none|header|oauth`) and, for OAuth,
 * `oauth: {status: pending|connected|needs_reauth, connected, account, expires_at, scope,
 * issuer_host, client_source, client_configured, last_error}`. No token ever reaches the browser.
 */

/** sessionStorage key: the provider's return, kept across the boot until the Studio finishes it. */
export const RETURN_KEY = 'sb-mcp-oauth-return';
/** The prefix of the states brain-assist makes for this flow (GitHub's is `gh1.`). */
export const STATE_PREFIX = 'mo1.';
const RETURN_PARAMS = ['code', 'state', 'iss', 'error', 'error_description', 'error_uri'];
export const AUTH_TYPES = ['none', 'header', 'oauth'];

/** The provider sent the browser back here with our `state`. Anything else → null. */
export function returnFrom(search) {
  const q = new URLSearchParams(search || '');
  const state = q.get('state') || '';
  if (!state.startsWith(STATE_PREFIX) || state.length > 200) return null;
  const code = q.get('code') || '';
  const error = q.get('error') || '';
  if (!code && !error) return null;
  const ret = { state };
  if (code) ret.code = code.slice(0, 4096);
  if (q.get('iss')) ret.iss = q.get('iss').slice(0, 2048);
  // the description is the provider's text: never kept, never shown
  if (error) ret.error = error.slice(0, 64);
  return ret;
}

/** `href` without the provider's parameters (the one-time code must not stay in the address bar). */
export function cleanReturn(href) {
  const u = new URL(href);
  for (const k of RETURN_PARAMS) u.searchParams.delete(k);
  return u.toString();
}

/** The body of `POST /v1/mcp/oauth/callback` from a stored return (only the fields the server reads). */
export function callbackBody(ret) {
  const b = { state: String((ret && ret.state) || '') };
  if (ret && ret.code) b.code = ret.code;
  if (ret && ret.iss) b.iss = ret.iss;
  if (ret && ret.error) b.error = ret.error;
  return b;
}

/** A server's authentication at a glance: `{ type, key, tone }` (key under tab.chat.mcp.oauth.state). */
export function authState(s) {
  const type = s && AUTH_TYPES.includes(s.auth_type) ? s.auth_type : (s && s.auth && s.auth.configured ? 'header' : 'none');
  if (type !== 'oauth') return { type, key: type === 'header' ? 'token' : 'open', tone: type === 'header' ? 'ok' : 'idle' };
  const o = (s && s.oauth) || {};
  if (o.status === 'connected') return { type, key: 'connected', tone: 'ok' };
  if (o.status === 'needs_reauth') return { type, key: 'needs_reauth', tone: 'err' };
  return { type, key: 'pending', tone: 'warn' };
}

/** Which buttons the OAuth block draws. */
export function oauthActions(s, manage) {
  const a = authState(s);
  if (a.type !== 'oauth' || !manage) return { connect: false, disconnect: false, connectKey: '' };
  return {
    connect: true,
    disconnect: a.key !== 'pending' || !!(s.oauth && s.oauth.client_configured && s.oauth.connected),
    connectKey: a.key === 'connected' ? 'reconnect' : a.key === 'needs_reauth' ? 'reconnect' : 'connect',
  };
}

/** «scadenza» for the access token (seconds since epoch) or null. */
export function expiresAt(s) {
  const e = s && s.oauth && s.oauth.expires_at;
  return typeof e === 'number' && e > 0 ? e : null;
}

/** An API error code → translation key (null: show the server's own text). */
export function errorKey(code) {
  const known = ['client_required', 'no_public_url', 'issuer_changed', 'insecure', 'blocked', 'no_pkce',
    'issuer_mismatch', 'resource_mismatch', 'bad_state', 'denied', 'token_failed', 'registration_failed',
    'not_connected', 'needs_reauth', 'personal_only', 'no_metadata', 'no_as_metadata', 'web_only', 'no_key'];
  const m = /^mcp_oauth\.(.+)$/.exec(String(code || ''));
  return m && known.includes(m[1]) ? `tab.chat.mcp.oauth.err.${m[1]}` : null;
}

/** The body to save for the OAuth part of a custom source form (empty fields are left out). */
export function oauthBody(raw) {
  const scopes = String((raw && raw.scopes) || '').split(/[\s,]+/).filter(Boolean).slice(0, 30);
  const o = {};
  if (scopes.length) o.scopes = scopes;
  const id = String((raw && raw.client_id) || '').trim();
  if (id) {
    o.client_id = id;
    const sec = String((raw && raw.client_secret) || '');
    if (sec.trim()) o.client_secret = sec;
  }
  return o;
}

/** The `oauth` part of a PATCH from the «Permissions and client» form: the scopes always, the client only
 * when it changes. An empty ID with a manual client saved means «remove it» (`client_id: ""`). */
export function oauthPatch(raw, server) {
  const o = oauthBody(raw);
  const out = { scopes: o.scopes || [] };
  const had = !!(server && server.oauth && server.oauth.client_source === 'manual');
  if (o.client_id !== undefined) {
    out.client_id = o.client_id;
    if (o.client_secret) out.client_secret = o.client_secret;
  } else if (had) out.client_id = '';
  return out;
}
