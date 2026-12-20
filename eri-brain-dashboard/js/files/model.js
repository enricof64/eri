// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Files page, pure part: no DOM, no fetch, so `node --test` covers it.
 * The API is the eri-files server's native one (`/v1/files/<space>/...`) behind `/files-api/`.
 */

export const BASE = '/files-api/v1/files';
export const STATUSES = ['review', 'done', 'duplicate', 'processing', 'empty', 'unsupported', 'needs_ocr', 'failed'];

/** `/files-api/v1/files/<space>/<tail>?<params>`; empty or null params are left out. */
export function url(space, tail, params = {}) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && String(v) !== '') q.set(k, String(v));
  const s = q.toString();
  return `${BASE}/${encodeURIComponent(space)}/${tail}${s ? `?${s}` : ''}`;
}

/** Human size: 1536 -> "1.5 KB". */
export function fmtSize(n) {
  const v = Number(n);
  if (!Number.isFinite(v) || v < 0) return '';
  if (v < 1024) return `${v} B`;
  const u = ['KB', 'MB', 'GB', 'TB'];
  let x = v / 1024, i = 0;
  while (x >= 1024 && i < u.length - 1) { x /= 1024; i++; }
  return `${x >= 10 ? Math.round(x) : Math.round(x * 10) / 10} ${u[i]}`;
}

/** Whole days from `today` to `due` (both `YYYY-MM-DD`): negative when overdue; null if either is malformed. */
export function daysUntil(due, today) {
  const p = s => { const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(s || '')); return m ? Date.UTC(+m[1], +m[2] - 1, +m[3]) / 86400000 : null; };
  const a = p(due), b = p(today);
  return a === null || b === null ? null : a - b;
}

/** 'overdue' | 'soon' (within a week) | 'later' | '' for a deadline. */
export function dueClass(due, today) {
  const n = daysUntil(due, today);
  if (n === null) return '';
  return n < 0 ? 'overdue' : n <= 7 ? 'soon' : 'later';
}

/** The row the list shows, from an API item (never trusts a field to exist). */
export function rowOf(item) {
  const doc = (item && item.doc) || {};
  return {
    id: String(item?.id || ''),
    name: String(item?.name || ''),
    path: String(item?.path || ''),
    size: item?.size,
    type: doc.doc_type || '',
    correspondent: doc.correspondent || '',
    title: doc.title || '',
    date: doc.doc_date || '',
    status: doc.status || '',
    confidence: typeof doc.confidence === 'number' ? doc.confidence : null,
    tags: Array.isArray(doc.tags) ? doc.tags : [],
    deadlines: Array.isArray(doc.deadlines) ? doc.deadlines : [],
  };
}

/** Only the fields a person actually changed, trimmed; `{}` when nothing changed. */
export function changedFields(before, after) {
  const out = {};
  for (const k of ['doc_type', 'correspondent', 'title', 'doc_date']) {
    const b = String(before?.[k] ?? '').trim(), a = String(after?.[k] ?? '').trim();
    if (a !== b) out[k] = a;
  }
  return out;
}

/** The sections of the page, in order. `id` keys the label `tab.files.<id>`. */
export const SECTIONS = ['archive', 'review', 'deadlines', 'trash'];
