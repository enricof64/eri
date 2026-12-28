// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Files page, "Admin" section, pure part: no DOM, no fetch, so `node --test` covers it.
 * Routes (behind `/files-api/`): `GET /v1/files/stats` (the administrator only: a 403 for anybody else is how the page knows not to show
 * the section), `GET /v1/files/{space}/anomalies` and `POST .../anomalies/{id}/accept`, `POST .../docs/{uid}/reprocess`, and the
 * administrator's public-link settings `GET|PATCH|DELETE /v1/share-links/settings`.
 */
import { BASE } from './model.js';

export const STATS_URL = `${BASE}/stats`;
export const LINK_SETTINGS_URL = '/files-api/v1/share-links/settings';
export const anomaliesUrl = space => `${BASE}/${encodeURIComponent(space)}/anomalies`;
export const acceptUrl = (space, id) => `${BASE}/${encodeURIComponent(space)}/anomalies/${encodeURIComponent(String(id))}/accept`;
export const reprocessUrl = (space, uid) => `${BASE}/${encodeURIComponent(space)}/docs/${encodeURIComponent(uid)}/reprocess`;

const list = v => (Array.isArray(v) ? v : []);
const str = v => (typeof v === 'string' ? v : '');

/** `GET /v1/files/stats`: the counters (whole numbers only) and the job table (`[stage, state, count]`). */
export function readStats(body) {
  const counters = Object.entries(body?.stats && typeof body.stats === 'object' ? body.stats : {})
    .filter(([, v]) => Number.isFinite(Number(v))).map(([k, v]) => ({ key: k, value: Number(v) })).sort((a, b) => a.key.localeCompare(b.key));
  const jobs = list(body?.jobs).filter(r => Array.isArray(r) && r.length >= 3).map(r => ({ stage: str(r[0]), state: str(r[1]), count: Number(r[2]) || 0 }));
  return { counters, jobs };
}

/** `GET .../anomalies`, newest first. */
export function readAnomalies(body) {
  return list(body?.anomalies).map(a => ({ id: Number(a?.id), kind: str(a?.kind), path: str(a?.path), detail: str(a?.detail), ts: Number(a?.ts) || 0 }))
    .filter(a => Number.isInteger(a.id) && a.id > 0).sort((a, b) => b.ts - a.ts || b.id - a.id);
}

/** `YYYY-MM-DD HH:MM` (UTC); the time may come in seconds or milliseconds (the server's own clock unit is not part of this contract). */
export function stamp(ts) {
  let n = Number(ts);
  if (!Number.isFinite(n) || n <= 0) return '';
  if (n > 1e12) n = Math.floor(n / 1000);
  return new Date(n * 1000).toISOString().slice(0, 16).replace('T', ' ');
}

// ---- the public-link settings --------------------------------------------------------------------------------------------

/** The fields of the form, in order: `kind` is how it is drawn, `unit` its suffix. */
export const FIELDS = [
  { key: 'default_days', kind: 'int', unit: 'days' },
  { key: 'max_days', kind: 'int', unit: 'days' },
  { key: 'max_mb', kind: 'int', unit: 'mb' },
  { key: 'max_active', kind: 'int', unit: '' },
  { key: 'quota_mb', kind: 'int', unit: 'mb' },
  { key: 'scan', kind: 'scan', unit: '' },
  { key: 'over_limit', kind: 'choice', unit: '', choices: ['allow_unscanned', 'block'] },
  { key: 'scan_max_mb', kind: 'int', unit: 'mb' },
];

/** `GET /v1/share-links/settings`: what runs now (`effective`), what the environment says, what the administrator stored, the ceilings. */
export function readSettings(body) {
  const obj = v => (v && typeof v === 'object' && !Array.isArray(v) ? v : {});
  return { stored: obj(body?.stored), environment: obj(body?.environment), effective: obj(body?.effective), ceilings: obj(body?.ceilings) };
}

/** The allowed range of a numeric field: `[lo, hi]`, from the server's own ceilings. */
export function rangeOf(key, ceilings) {
  const c = ceilings || {};
  const hi = n => (Number.isInteger(n) && n > 0 ? n : Number.MAX_SAFE_INTEGER);
  switch (key) {
    case 'default_days': case 'max_days': return [1, hi(c.max_days)];
    case 'max_mb': case 'quota_mb': return [0, hi(c.max_mb)];
    case 'max_active': return [0, hi(c.max_active)];
    case 'scan_max_mb': return [1, hi(c.scan_max_mb)];
    default: return [0, 0];
  }
}

/**
 * What changed in the form, as a patch the server accepts: only the fields that differ from what runs now. `form` is `{key: value}`
 * (numbers as typed, `scan` as a boolean, `over_limit` as a string). The `scan` field can only be switched ON here (the server refuses
 * the other way: switching the scan off is a decision of its environment), and a field left untouched is not sent.
 */
export function buildPatch(form, view) {
  const patch = {};
  for (const f of FIELDS) {
    if (!(f.key in form)) continue;
    const now = view.effective[f.key];
    if (f.kind === 'int') {
      const v = Number(form[f.key]);
      if (String(form[f.key]).trim() !== '' && v !== Number(now)) patch[f.key] = v;
    } else if (f.kind === 'scan') {
      if (form.scan === true && now !== true) patch.scan = true;
    } else if (form[f.key] && form[f.key] !== now) patch[f.key] = form[f.key];
  }
  return patch;
}

/** The first problem with a patch, as `{ field, code }` (`code`: `whole` | `range` | `order`), or null. The server checks again. */
export function problem(patch, view) {
  for (const f of FIELDS) {
    if (f.kind !== 'int' || !(f.key in patch)) continue;
    const v = patch[f.key];
    if (!Number.isInteger(v)) return { field: f.key, code: 'whole' };
    const [lo, hi] = rangeOf(f.key, view.ceilings);
    if (v < lo || v > hi) return { field: f.key, code: 'range' };
  }
  const max = 'max_days' in patch ? patch.max_days : Number(view.effective.max_days);
  const def = 'default_days' in patch ? patch.default_days : Number(view.effective.default_days);
  if (Number.isFinite(max) && Number.isFinite(def) && def > max) return { field: 'default_days', code: 'order' };
  return null;
}

/** A stored field can be given back to the environment (`null` in a patch). */
export const hasStored = (view, key) => Object.prototype.hasOwnProperty.call(view.stored, key);

/** The text key of a failed call. */
export function errorKey(status) {
  if (!status) return 'tab.files.ad_err_network';
  if (status === 401) return 'tab.files.denied';
  if (status === 403) return 'tab.files.ad_err_forbidden';
  if (status === 404) return 'tab.files.ad_err_not_found';
  if (status === 400) return 'tab.files.ad_err_bad';
  if (status === 408 || status === 502 || status === 503 || status === 504) return 'tab.files.ad_err_network';
  return 'tab.files.ad_err_unknown';
}
