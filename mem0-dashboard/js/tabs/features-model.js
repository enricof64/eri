// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Impostazioni → Funzioni («From core to full»): la parte pura
 * (testata in tests/features.test.mjs). I dati sono quelli di
 * GET /assist/v1/app/features (SPEC §245).
 */

export const STATES = ['ready', 'partial', 'missing', 'unknown'];
const STATE_SET = new Set(STATES);

/** An unknown server value doesn't break the page: it counts as «unknown». */
export const stateOf = r => (STATE_SET.has(r?.state) ? r.state : 'unknown');

/** Ready on one side, to do on the other (in the order the server gives them). */
export function partition(rows) {
  const ready = [];
  const todo = [];
  for (const r of rows || []) (stateOf(r) === 'ready' ? ready : todo).push(r);
  return { ready, todo };
}

/** Percentage of ready features (0-100), for the bar. */
export function progress(summary) {
  const total = Number(summary?.total) || 0;
  if (!total) return 0;
  return Math.round((100 * (Number(summary.ready) || 0)) / total);
}

/** The compose profiles missing from `rows` among those of «full», without duplicates. */
export function missingFullProfiles(rows, fullProfiles) {
  const full = new Set(fullProfiles || []);
  const out = [];
  for (const r of rows || []) {
    const a = r?.action;
    if (r?.full && stateOf(r) !== 'ready' && a?.kind === 'profile' && full.has(a.profile) && !out.includes(a.profile)) {
      out.push(a.profile);
    }
  }
  return out;
}

/** `COMPOSE_PROFILES=a,b` to add to those already on (the installer merges them, it doesn't overwrite). */
export const profilesLine = profiles => `COMPOSE_PROFILES=${[...new Set(profiles || [])].join(',')}`;

/** The `.env` lines that a profile action additionally asks for, sorted by name. */
export function envLines(action) {
  const e = action?.env;
  if (Array.isArray(e)) return e.map(String);
  return Object.entries(e || {}).sort(([a], [b]) => a.localeCompare(b)).map(([k, v]) => `${k}=${v}`);
}

/**
 * Where an action's button leads: a Settings page (link
 * `/?settings=…`) or nothing (profiles and variables are shown, not
 * opened). Local paths only: the server cannot send elsewhere.
 */
export function actionHref(action) {
  if (action?.kind !== 'settings') return '';
  const section = String(action.section || '').replace(/[^a-z0-9_-]/gi, '');
  if (!section) return '';
  const focus = String(action.focus || '');
  return `/?settings=${section}${focus ? `&focus=${encodeURIComponent(focus)}` : ''}`;
}
