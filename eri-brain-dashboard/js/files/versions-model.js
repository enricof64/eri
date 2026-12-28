// SPDX-License-Identifier: MPL-2.0
/**
 * File versions in ERI Files, pure part: no DOM, no fetch, so `node --test` covers it.
 * `GET /v1/files/{space}/items/{uid}/versions` lists what a write replaced (`{id, rev, size, ts}`, `ts` in Unix seconds);
 * `POST /v1/files/{space}/versions/{id}/restore` makes that content the file's current one again (the server keeps the content it
 * replaces as a new version, so a restore never loses anything).
 */
import { BASE } from './model.js';

export const versionsUrl = (space, item) => `${BASE}/${encodeURIComponent(space)}/items/${encodeURIComponent(item)}/versions`;
export const restoreUrl = (space, versionId) => `${BASE}/${encodeURIComponent(space)}/versions/${encodeURIComponent(String(versionId))}/restore`;

/** The versions of an answer, newest first; a row without a usable id is dropped. */
export function readVersions(body) {
  const list = Array.isArray(body?.versions) ? body.versions : [];
  return list.map(v => ({ id: Number(v?.id), rev: Number(v?.rev) || 0, size: Number(v?.size) || 0, ts: Number(v?.ts) || 0 }))
    .filter(v => Number.isInteger(v.id) && v.id > 0)
    .sort((a, b) => b.ts - a.ts || b.rev - a.rev || b.id - a.id);
}

/** `YYYY-MM-DD HH:MM` (UTC) of a Unix-seconds time: the same everywhere, so a test does not depend on the locale. */
export function stamp(sec) {
  const n = Number(sec);
  return Number.isFinite(n) && n > 0 ? new Date(n * 1000).toISOString().slice(0, 16).replace('T', ' ') : '';
}

/** Restoring changes the file, so it needs write on the space (the server decides anyway: it answers 403 to a reader). */
export const canRestore = space => space?.writable === true;

/** The text key of a failed call. `status` 0 is "no answer". */
export function errorKey(status, code) {
  if (!status) return 'tab.files.ver_err_network';
  if (status === 401) return 'tab.files.denied';
  if (status === 403) return 'tab.files.ver_err_forbidden';
  if (status === 404) return 'tab.files.ver_err_gone';
  if (status === 409 || code === 'conflict') return 'tab.files.ver_err_changed';
  if (status === 507 || code === 'quota') return 'tab.files.ver_err_quota';
  if (status === 408 || status === 502 || status === 503 || status === 504) return 'tab.files.ver_err_network';
  return 'tab.files.ver_err_unknown';
}
