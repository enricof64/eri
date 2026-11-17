/** Pure helpers for «Connect Google» (SPEC §310). No DOM: unit-tested under node.
 *
 * Server (mem0-api, the signed-in person's own session only):
 *   GET  /v1/users/<me>/google → {available, key_ready, features, accounts: [{id, email, features, scopes,
 *        needs_reauth, reauth_reason, calendars: [{id, summary, name, selected, primary, mirrored, last_sync,
 *        next_sync, last_error, event_count, sync_requested, removing}]}]}
 *   POST …/google/connect {account_id?} → {url, state};  POST …/google/callback {code, state} | {error, state}
 */

/** sessionStorage: Google's return, kept across the boot until the card finishes it. */
export const RETURN_KEY = 'sb-google-return';
/** sessionStorage: the state of the sign-in THIS tab started (a return for another state is refused). */
export const PENDING_KEY = 'sb-google-pending';
/** The prefix of the states mem0-api makes for «Connect Google». */
export const STATE_PREFIX = 'gg1.';
/** What Google appends to the return address; all of it is removed from the address bar. */
const RETURN_PARAMS = ['code', 'state', 'scope', 'authuser', 'prompt', 'error', 'error_description', 'error_subtype', 'hd'];

/** Google sent the browser back here: `code` + our `state`, or `error` (e.g. access_denied) + our `state`.
 * Anything without OUR prefix (GitHub's `gh1.`, an MCP source's `mo1.`) is not ours: null. */
export function returnFrom(search) {
  const q = new URLSearchParams(search || '');
  const state = q.get('state') || '';
  if (!state.startsWith(STATE_PREFIX) || state.length > 200) return null;
  const code = q.get('code') || '';
  const error = q.get('error') || '';
  if (code) return { kind: 'callback', code, state };
  if (error) return { kind: 'error', error: error.slice(0, 60), state };
  return null;
}

/** `href` without Google's parameters (the one-time code must not stay in the address bar or the history). */
export function cleanReturn(href) {
  const u = new URL(href);
  for (const k of RETURN_PARAMS) u.searchParams.delete(k);
  return u.toString();
}

/** One account's headline: a translation key + whether the person must act. */
export function accountState(acc) {
  if (!acc) return { key: '', attention: false };
  if (acc.needs_reauth) return { key: 'tab.sistema.google.state_reauth', attention: true };
  const cals = Array.isArray(acc.calendars) ? acc.calendars : [];
  const picked = cals.filter(c => c && c.selected);
  if (!picked.length) return { key: 'tab.sistema.google.state_none_picked', attention: false };
  if (picked.some(c => c.last_error && c.last_error !== 'dav.partial')) return { key: 'tab.sistema.google.state_errors', attention: true };
  if (picked.every(c => !c.last_sync)) return { key: 'tab.sistema.google.state_waiting', attention: false };
  return { key: 'tab.sistema.google.state_ok', attention: false };
}

/** A calendar row's status: a key, and `when` for the relative time (null when it never ran). */
export function calendarStatus(c) {
  if (!c) return { key: '', when: null };
  if (c.removing) return { key: 'tab.sistema.google.cal_removing', when: null };
  if (c.last_error) return { key: `tab.sistema.google.err.${errorSlug(c.last_error)}`, when: c.last_sync || null };
  if (!c.selected) return { key: 'tab.sistema.google.cal_off', when: null };
  if (!c.last_sync) return { key: 'tab.sistema.google.cal_waiting', when: null };
  return { key: 'tab.sistema.google.cal_synced', when: c.last_sync };
}

const KNOWN = new Set(['google.needs_reauth', 'google.rate_limited', 'google.forbidden', 'google.not_found', 'google.unreachable',
  'google.unavailable', 'nextcloud.not_linked', 'nextcloud.shared_account', 'dav.partial', 'dav.mkcalendar', 'dav.put',
  'dav.calendar_missing', 'internal']);
/** Stable server codes → a translation slug; an unknown code degrades to `other`, never to a raw string. */
export function errorSlug(code) {
  return KNOWN.has(code) ? code.replace(/\./g, '_') : 'other';
}

/** The calendar choices the form holds → the body of PUT …/calendars. Names are trimmed and capped. */
export function choicesBody(rows) {
  return {
    calendars: (rows || []).map(r => {
      const c = { id: String(r.id), selected: !!r.selected };
      const n = String(r.name == null ? '' : r.name).trim().slice(0, 80);
      if (r.selected && n) c.name = n;
      return c;
    }),
  };
}

/** The name the person edits: Nextcloud shows «Google – <name>»; the form edits only <name>. */
export function bareName(c) {
  const full = String((c && (c.name || c.summary)) || '');
  return full.replace(/^Google\s*[–-]\s*/, '');
}
