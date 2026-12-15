// SPDX-License-Identifier: MPL-2.0
/** Pure helpers for «Connect Google» (SPEC §310). No DOM: unit-tested under node.
 *
 * Server (eri-brain-api, the signed-in person's own session only):
 *   GET  /v1/users/<me>/google → {available, key_ready, features, accounts: [{id, email, features, scopes,
 *        needs_reauth, reauth_reason, calendars: [{id, summary, name, selected, primary, mirrored, last_sync,
 *        next_sync, last_error, event_count, sync_requested, removing}]}]}
 *   POST …/google/connect {account_id?, features?} → {url, state};  POST …/google/callback {code, state} | {error, state}
 *   Two-way (second version): account.twoway = {allowed, enabled, granted, global}; calendar.{pair, sync_mode,
 *   write_enabled, dry_run, review_state, last_plan, last_stats, conflicts, can_apply, access_role}.
 *   POST …/connect {account_id, features:['calendar_twoway']} = «Allow changes from ERI» (consent screen);
 *   DELETE …/accounts/<id>/changes; PUT …/calendars/<gcal>/mode {mode}; POST …/calendars/<gcal>/apply;
 *   GET …/calendars/<gcal>/conflicts → {conflicts: [{id, kind, at}]} (ids and kinds, never text).
 */

/** sessionStorage: Google's return, kept across the boot until the card finishes it. */
export const RETURN_KEY = 'sb-google-return';
/** sessionStorage: the state of the sign-in THIS tab started (a return for another state is refused). */
export const PENDING_KEY = 'sb-google-pending';
/** The prefix of the states eri-brain-api makes for «Connect Google». */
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

const KNOWN = new Set(['sync.partial', 'google.scope_missing', 'google.not_editable', 'google.bad_request',
  'google.precondition', 'google.needs_reauth', 'google.rate_limited', 'google.forbidden', 'google.not_found', 'google.unreachable',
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

/** Is the account allowed to change Google? `off` (never asked / stopped), `allowed`, `missing` (asked but Google
 * did not grant the scope, or the grant was withdrawn), `global_off` (the install switched writing off). */
export function twowayStatus(acc) {
  const tw = (acc && acc.twoway) || {};
  if (tw.global === false) return 'global_off';
  if (tw.allowed) return 'allowed';
  if (tw.enabled) return 'missing';
  return 'off';
}

/** May this calendar be set to Two-way right now? A read-only Google calendar never can. */
export function canChoose(acc, c) {
  return twowayStatus(acc) === 'allowed' && !!c && !!c.selected && (c.access_role === 'owner' || c.access_role === 'writer')
    && !c.removing;
}

/** The mode shown in the select: `twoway` while the pair is two-way and writing is on, else `readonly`. */
export function selectedMode(c) {
  return c && c.sync_mode === 'twoway' && c.write_enabled ? 'twoway' : 'readonly';
}

/** The numbers of a plan, always integers (a missing key is 0): «would create 3, update 2, delete 0». */
export function planParams(plan) {
  const n = k => Math.max(0, parseInt(plan && plan[k], 10) || 0);
  return { cg: n('create_g'), ug: n('update_g'), dg: n('delete_g'), cn: n('create_n'), un: n('update_n'), dn: n('delete_n') };
}

/** Counts per conflict kind, for the small log the person can open. */
export function conflictCounts(list) {
  const out = {};
  for (const x of Array.isArray(list) ? list : []) {
    const k = x && typeof x.kind === 'string' ? x.kind : 'other';
    out[k] = (out[k] || 0) + 1;
  }
  return out;
}

const KINDS = new Set(['conflict_google_won', 'conflict_nc_won', 'not_editable', 'delete_reverted', 'delete_vs_edit',
  'adopt_google_won', 'loop_quarantined', 'refused_quarantined']);
export function conflictSlug(kind) {
  return KINDS.has(kind) ? kind : 'other';
}

const PAUSED = new Set(['kill_switch', 'not_allowed', 'scope_missing', 'pair_readonly', 'calendar_readonly']);

/** What a calendar row shows about its two-way state: a translation key, its params and what may be done. */
export function pairView(acc, c) {
  const pair = (c && c.pair) || 'readonly';
  const plan = planParams(c && c.last_plan);
  const stats = (c && c.last_stats) || {};
  const why = c && c.last_plan && c.last_plan.write;
  return {
    pair,
    stateKey: `tab.sistema.google.pair.${['readonly', 'preview', 'needs_review', 'paused', 'twoway'].includes(pair) ? pair : 'readonly'}`,
    plan,
    showPlan: pair === 'preview' && !!(c && c.last_plan && Object.keys(c.last_plan).length),
    canApply: !!(c && c.can_apply),
    applyKey: pair === 'needs_review' ? 'tab.sistema.google.apply_anyway' : 'tab.sistema.google.apply',
    // why a two-way pair is not writing right now (the engine's own reason, never raw text)
    pausedKey: pair === 'paused' ? `tab.sistema.google.paused_${PAUSED.has(why) ? why : 'generic'}` : '',
    notEditable: Math.max(0, parseInt(stats.not_editable, 10) || 0),
    pending: Math.max(0, parseInt(stats.pending, 10) || 0),
    conflicts: Math.max(0, parseInt(c && c.conflicts, 10) || 0),
  };
}
