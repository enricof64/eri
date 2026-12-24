// SPDX-License-Identifier: MPL-2.0
/** Pure helpers for «Calendar sync» (docs/dev/eri-pim-twoway-sync.md). No DOM: unit-tested under node.
 *
 * Server (eri-brain-api passes `/v1/pim/sync/links...` through to eri-pim, PERSON only; `/v1/pim/sync/runner/...` is not reachable here):
 *   GET    /v1/pim/sync/links → {links: [{id, kind: 'google'|'caldav', calendar_id, owner, remote_ref, account_ref, base_url, enabled,
 *          direction: 'read'|'write'|'both', notify, invited, window_back_days, max_writes_per_run, interval_secs, dry_run}]}
 *   POST   /v1/pim/sync/links {kind, remote_ref, account_ref?, base_url?, calendar?} → the link (always off, read, in preview)
 *   GET    /v1/pim/sync/links/<id> → {link, state: {first_sync_done, objects, not_before, failures}|null, runs: [{at, mode, report, error}]
 *          newest first, conflict_copies: [{uid, of}]}
 *   PATCH  /v1/pim/sync/links/<id> {enabled?, direction?, dry_run?}; a write or a real run needs a preview first (409 pim.sync.dry_run_first)
 *   DELETE /v1/pim/sync/links/<id>
 * Everything is off by default: while the feature is off the server answers 404 (`pim.api_off`, `pim.sync_disabled`, `pim.disabled`) and the
 * card does not show at all. A report carries counts and opaque ids, never a title, a place or an address: neither does this card.
 */

/** The answers that mean «the feature is off here»: the card stays hidden, it is not an error. */
const OFF = new Set(['pim.api_off', 'pim.sync_disabled', 'pim.disabled']);
export function featureOff(err) {
  return !!err && (err.status === 404 && (OFF.has(String(err.message || '')) || OFF.has(err.code || '') || err.message === '404'));
}

export const DIRECTIONS = ['read', 'write', 'both'];
export const KINDS = ['google', 'caldav'];

/** A direction that is one of the three, else `read` (the safe one). */
export function directionOf(v) {
  return DIRECTIONS.includes(v) ? v : 'read';
}

const n = (x) => Math.max(0, parseInt(x, 10) || 0);

/** What a run says it did (or, in a preview, would do), as numbers a person can read. */
export function planOf(report) {
  const r = report || {};
  return {
    create: n(r.created), update: n(r.updated), delete: n(r.deleted),
    pullNew: n(r.pulled_new), pullUpdated: n(r.pulled_updated), pullDeleted: n(r.pulled_deleted),
    held: n(r.held_invited) + n(r.held_brake) + n(r.held_capped),
    conflicts: n(r.conflicts) + n(r.delete_vs_edit),
  };
}

/** The newest run of each kind, from the list the server gave (newest first; sorted again by time to be safe). */
export function latestRuns(runs) {
  const list = (Array.isArray(runs) ? runs : []).filter(r => r && typeof r === 'object')
    .slice().sort((a, b) => String(b.at || '').localeCompare(String(a.at || '')));
  return { last: list[0] || null, dry: list.find(r => r.mode === 'dry_run') || null, apply: list.find(r => r.mode === 'apply') || null };
}

/** The mode a link is in, in words a person acts on: `off`, `read` (ERI brings the other calendar's events in, nothing is sent: a
 *  read link in preview also keeps the plan of what two-way would do), `preview` (a link set to send or two-way that is still in
 *  preview: the run computes the plan and touches nothing, on either side), `write` (sends ERI's changes only), `both`. */
export function modeOf(link) {
  if (!link || !link.enabled) return 'off';
  const d = directionOf(link.direction);
  if (d === 'read') return 'read';
  return link.dry_run ? 'preview' : d;
}

const DENIED = new Set(['kill_switch', 'global_flag_off', 'link_disabled', 'direction_read', 'first_sync', 'dry_run']);
/** Why the last run did not write, as a translation slug (an unknown code degrades to `other`, never to a raw string). */
export function deniedSlug(code) {
  if (!code) return '';
  return DENIED.has(code) ? code : 'other';
}

const ERRORS = new Set(['auth', 'rate_limited', 'transient', 'server_error', 'tls', 'forbidden', 'not_found', 'sync_token_invalid',
  'origin_mismatch', 'calendar_not_found', 'read_only_calendar', 'read_only_event', 'recurrence_unmappable', 'precondition_failed',
  'remote_kind_not_wired', 'stopped', 'no_calendar_home', 'start_not_found', 'off_origin', 'bad_url']);
/** A run's error code as a translation slug. */
export function errorSlug(code) {
  if (!code) return '';
  return ERRORS.has(code) ? code : 'other';
}

/** The answer of the server to a refused change, as a slug (the refusals a person can act on). */
const REFUSALS = new Set(['pim.sync.dry_run_first', 'pim.sync.exists', 'pim.sync.bad_remote', 'pim.sync.bad_kind',
  'pim.sync.calendar_not_writable', 'pim.sync.no_calendar', 'pim.sync.person_only', 'pim.not_found', 'pim.scope_not_allowed']);
export function refusalSlug(err) {
  const m = String((err && err.message) || '');
  return REFUSALS.has(m) ? m.replace(/^pim\./, '').replace(/\./g, '_') : 'other';
}

/**
 * One link's headline for the list: its mode, the preview numbers, what is waiting, whether it looks paused.
 * `detail` is `GET …/links/<id>`; `nowMs` is injected so it is testable.
 */
export function linkView(link, detail, nowMs) {
  const runs = latestRuns(detail && detail.runs);
  const mode = modeOf(link);
  const st = (detail && detail.state) || null;
  const plan = planOf((runs.dry || runs.last || {}).report);
  const lastReport = (runs.last && runs.last.report) || {};
  const interval = Math.max(60, n(link && link.interval_secs) || 900);
  const lastMs = runs.last ? Date.parse(String(runs.last.at)) : NaN;
  // A link that is on and has not run for three intervals (and is not backing off on purpose) is paused: the administrator's kill
  // switch, or the sync service is not running. The server does not tell the browser which; the card says both.
  const backoff = st && st.not_before ? Date.parse(st.not_before) > nowMs : false;
  const stale = !!(link && link.enabled) && !backoff && Number.isFinite(lastMs) && nowMs - lastMs > Math.max(900, 3 * interval) * 1000;
  return {
    mode,
    when: runs.last ? runs.last.at : null,
    never: !!(link && link.enabled) && !runs.last,
    error: errorSlug((runs.last && runs.last.error) || lastReport.error),
    denied: deniedSlug(lastReport.write_denied),
    plan, hasPreview: !!runs.dry, previewAt: runs.dry ? runs.dry.at : null,
    backoff, stale,
    conflictCopies: Array.isArray(detail && detail.conflict_copies) ? detail.conflict_copies.length : 0,
    // «Turn on for real» is for a link set to send or two-way that is still in preview, and needs a preview to have run (the server enforces it too)
    canGoLive: !!(link && link.enabled) && !!runs.dry && !!link.dry_run && directionOf(link.direction) !== 'read',
  };
}

/** The label of a link in the list: the kind and the calendar's last path segment or id; never a full URL. */
export function linkName(link) {
  const ref = String((link && link.remote_ref) || '').replace(/\/+$/, '');
  let last = ref.split('/').pop() || ref;
  try { last = decodeURIComponent(last); } catch { /* keep as is */ }
  return last.slice(0, 60);
}

/** The body of «add a link»; null when the form is not complete. A new link is always off, read only and in preview (the server says so). */
export function createBody(form) {
  const f = form || {};
  if (!KINDS.includes(f.kind)) return null;
  const calendar = String(f.calendar || 'calendar').trim().toLowerCase();
  if (!/^[a-z0-9][a-z0-9._~-]{0,63}$/.test(calendar)) return null;
  const remote = String(f.remote_ref || '').trim();
  if (!remote) return null;
  if (f.kind === 'google') {
    const acc = String(f.account_ref || '').trim();
    return acc ? { kind: 'google', remote_ref: remote, account_ref: acc, calendar } : null;
  }
  const base = String(f.base_url || '').trim();
  if (!/^https?:\/\/[^/\s]+$/.test(base)) return null;
  return { kind: 'caldav', remote_ref: remote, account_ref: 'caldav', base_url: base, calendar };
}

/** What «Save» sends for a row: only what changed. */
export function patchBody(link, form) {
  const out = {};
  const f = form || {};
  if (typeof f.enabled === 'boolean' && f.enabled !== !!link.enabled) out.enabled = f.enabled;
  if (f.direction && DIRECTIONS.includes(f.direction) && f.direction !== link.direction) out.direction = f.direction;
  return out;
}

/** The Google calendars a person can pick for a new link: from the Google card's own account list (ids and names only). */
export function googleChoices(state) {
  const out = [];
  for (const acc of (state && Array.isArray(state.accounts) ? state.accounts : [])) {
    if (!acc || acc.needs_reauth || acc.calendar_on === false) continue;
    for (const c of (Array.isArray(acc.calendars) ? acc.calendars : [])) {
      if (!c || !c.id) continue;
      out.push({ account: String(acc.id), email: String(acc.email || ''), id: String(c.id), name: String(c.summary || c.id),
        writable: c.access_role === 'owner' || c.access_role === 'writer' });
    }
  }
  return out;
}

/** Every translation key the card builds from a word, written out (so the key checks can see them). */
export const KEY = {
  state: { off: 'tab.sistema.calsync.state.off', read: 'tab.sistema.calsync.state.read', preview: 'tab.sistema.calsync.state.preview',
    write: 'tab.sistema.calsync.state.write', both: 'tab.sistema.calsync.state.both' },
  kind: { google: 'tab.sistema.calsync.kind.google', caldav: 'tab.sistema.calsync.kind.caldav' },
  direction: { read: 'tab.sistema.calsync.direction.read', write: 'tab.sistema.calsync.direction.write', both: 'tab.sistema.calsync.direction.both' },
  denied: { kill_switch: 'tab.sistema.calsync.denied.kill_switch', global_flag_off: 'tab.sistema.calsync.denied.global_flag_off',
    link_disabled: 'tab.sistema.calsync.denied.link_disabled', direction_read: 'tab.sistema.calsync.denied.direction_read',
    first_sync: 'tab.sistema.calsync.denied.first_sync', dry_run: 'tab.sistema.calsync.denied.dry_run', other: 'tab.sistema.calsync.denied.other' },
  err: { auth: 'tab.sistema.calsync.err.auth', rate_limited: 'tab.sistema.calsync.err.rate_limited', transient: 'tab.sistema.calsync.err.transient',
    server_error: 'tab.sistema.calsync.err.server_error', tls: 'tab.sistema.calsync.err.tls', forbidden: 'tab.sistema.calsync.err.forbidden',
    not_found: 'tab.sistema.calsync.err.not_found', sync_token_invalid: 'tab.sistema.calsync.err.sync_token_invalid',
    origin_mismatch: 'tab.sistema.calsync.err.origin_mismatch', calendar_not_found: 'tab.sistema.calsync.err.calendar_not_found',
    read_only_calendar: 'tab.sistema.calsync.err.read_only_calendar', read_only_event: 'tab.sistema.calsync.err.read_only_event',
    recurrence_unmappable: 'tab.sistema.calsync.err.recurrence_unmappable', precondition_failed: 'tab.sistema.calsync.err.precondition_failed',
    remote_kind_not_wired: 'tab.sistema.calsync.err.remote_kind_not_wired', stopped: 'tab.sistema.calsync.err.stopped',
    no_calendar_home: 'tab.sistema.calsync.err.no_calendar_home', start_not_found: 'tab.sistema.calsync.err.start_not_found',
    off_origin: 'tab.sistema.calsync.err.off_origin', bad_url: 'tab.sistema.calsync.err.bad_url', other: 'tab.sistema.calsync.err.other' },
  refused: { sync_dry_run_first: 'tab.sistema.calsync.refused.sync_dry_run_first', sync_exists: 'tab.sistema.calsync.refused.sync_exists',
    sync_bad_remote: 'tab.sistema.calsync.refused.sync_bad_remote', sync_bad_kind: 'tab.sistema.calsync.refused.sync_bad_kind',
    sync_calendar_not_writable: 'tab.sistema.calsync.refused.sync_calendar_not_writable', sync_no_calendar: 'tab.sistema.calsync.refused.sync_no_calendar',
    sync_person_only: 'tab.sistema.calsync.refused.sync_person_only', not_found: 'tab.sistema.calsync.refused.not_found',
    scope_not_allowed: 'tab.sistema.calsync.refused.scope_not_allowed', other: 'tab.sistema.calsync.refused.other' },
};
