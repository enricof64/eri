// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Import chat exports (SPEC §234): the pure part of the page. No DOM, no fetch:
 * tests/import-chats.test.mjs runs it.
 *
 * The server parses the file (locally, streaming, size-capped) and runs the local model in the background;
 * this module decides what the page SHOWS and SENDS: which source needs which file, whether a file may be
 * sent, which job buttons are live, the progress, and the commit body (the person's choices only, never
 * an item). The review cards and choices are the ones of «Importa da un altro assistente».
 */
import { CHOICES, canConfirm, choicesFor, cards, decisionsBody, tally } from './import-ai-model.js';

export { CHOICES, canConfirm, choicesFor, cards, decisionsBody, tally };
export const SOURCES = ['chatgpt', 'claude', 'takeout', 'ics'];
export const UPLOAD_MAX = 60 * 1024 * 1024;
export const POLL_MS = 3000;

/** May this file be sent for this source? `{ok}` or `{ok:false, key}` (an i18n key). */
export function checkFile(file, source) {
  if (!SOURCES.includes(source)) return { ok: false, key: 'tab.sistema.importchats.error.source' };
  if (!file || !Number.isFinite(file.size) || file.size <= 0) return { ok: false, key: 'tab.sistema.importchats.error.empty' };
  if (file.size > UPLOAD_MAX) return { ok: false, key: 'tab.sistema.importchats.error.too_big' };
  const name = String(file.name || '').toLowerCase();
  const ok = source === 'ics' ? name.endsWith('.ics') || name.endsWith('.zip')
    : name.endsWith('.zip') || name.endsWith('.json');
  return ok ? { ok: true } : { ok: false, key: 'tab.sistema.importchats.error.type' };
}

export function uploadPath(source) {
  return `/v1/onboarding/import/export?source=${encodeURIComponent(SOURCES.includes(source) ? source : 'chatgpt')}`;
}

/** Which job buttons are live. */
export function actions(job) {
  const st = job && job.status;
  return {
    start: st === 'ready' || st === 'paused',
    pause: st === 'running',
    abort: !!st && ['ready', 'running', 'paused'].includes(st),
    review: !!job && (job.candidates || 0) > 0 && st !== 'aborted',
    poll: st === 'running',
  };
}

/** 0-100 for the progress bar. */
export function percent(job) {
  const total = Number(job?.units_total) || 0;
  if (!total) return job && job.status === 'done' ? 100 : 0;
  return Math.max(0, Math.min(100, Math.round(100 * (Number(job.units_done) || 0) / total)));
}

export const PAUSE_REASONS = ['user', 'budget_calls', 'budget_chars', 'budget_time', 'model_error', 'restart', 'cancelled', 'internal'];

/** i18n key + params of the status line. */
export function statusMessage(job) {
  if (!job) return null;
  const st = ['ready', 'running', 'paused', 'done', 'aborted'].includes(job.status) ? job.status : 'ready';
  const reason = PAUSE_REASONS.includes(job.reason) ? job.reason : '';
  return { key: `tab.sistema.importchats.status.${st}${st === 'paused' && reason ? '_' + reason : ''}`,
    params: { done: job.units_done || 0, total: job.units_total || 0, calls: job.calls || 0,
      found: job.candidates || 0, minutes: job.budget?.spent_minutes ?? 0 } };
}

export function startBody(maxCalls, maxMinutes) {
  const n = v => (Number.isInteger(v) && v > 0 ? v : 0);
  return { max_calls: n(maxCalls), max_minutes: n(maxMinutes) };
}

export function commitBody(candidates, decisions) {
  return { decisions: decisionsBody(candidates, decisions) };
}

/** Server error code -> i18n key. */
export function errorKey(err) {
  const code = String(err?.code || '');
  const known = ['import.too_large', 'import.export_too_large', 'import.bad_zip', 'import.too_many_members', 'import.not_a_list',
    'import.not_a_list_of_objects', 'import.truncated', 'import.too_deep', 'import.item_too_large', 'import.too_many_items',
    'import.nothing_found', 'import.encrypted', 'import.bad_source', 'import.already_running', 'import.no_job',
    'import.not_startable', 'onboarding.model_not_local', 'onboarding.shared_account', 'onboarding.personal_only'];
  return known.includes(code) ? `tab.sistema.importchats.error.${code.replace('.', '_')}` : 'tab.sistema.importchats.error.generic';
}
