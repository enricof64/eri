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
export const SECTIONS = ['archive', 'browse', 'shared', 'review', 'deadlines', 'trash'];
/** The "Organisation" and "To tidy" sections (SPEC §999) exist only where the filing assistant is on (its settings route answers). The "Server" section exists only where the owner's read-only helper answers (spec 992). */
/** The "Admin" section exists only for the administrator of the Files server (its stats route answers). */
export const sectionsFor = (
  hostro, links = false, organisation = false, tidy = false,
  admin = false,
) => [...SECTIONS, ...(links ? ['links'] : []), ...(organisation ? ['organisation'] : []), ...(tidy ? ['tidy'] : []), ...(hostro ? ['server'] : []), ...(admin ? ['admin'] : [])];

// ---- the read-only server view (host-ro, spec 992): its own helper, its own URL prefix ------------------------

export const HOSTRO = '/host-ro-api';

/** `/host-ro-api/v1/ro/<tail>?<params>`; empty or null params are left out. */
export function roUrl(tail, params = {}) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && String(v) !== '' && v !== false) q.set(k, v === true ? '1' : String(v));
  const s = q.toString();
  return `${HOSTRO}/v1/ro/${tail}${s ? `?${s}` : ''}`;
}

/** What a preview of a host file may be, from the response's own type (the helper decides, the page never guesses). */
export function roPreviewKind(contentType) {
  const c = String(contentType || '').toLowerCase();
  // only the raster types the helper itself recognises by their first bytes; never SVG, never anything it did not sniff
  if (/^image\/(png|jpeg|gif|webp)\s*(;|$)/.test(c)) return 'image';
  if (c.startsWith('text/plain')) return 'text';
  return 'none';
}

/** The path of a child entry inside a directory path (both relative, no leading slash). */
export function roJoin(dir, name) {
  return dir ? `${dir}/${name}` : String(name);
}

/** The breadcrumb parent of a path: 'a/b/c' -> 'a/b', 'a' -> ''. */
export function roParent(path) {
  const i = String(path).lastIndexOf('/');
  return i < 0 ? '' : String(path).slice(0, i);
}

// ---- browsing (F2): instant name search, folder pages, thumbnails, preview ---------------------------

export const PAGE_SIZE = 200;
export const ROW_H = 48;
/** Thumbnails in flight at once (the server also bounds decoding; this keeps the browser from opening 200 requests). */
export const THUMB_CONCURRENCY = 4;
export const THUMB_EDGE = 128;

export function searchUrl(q, { space = '', limit = 50 } = {}) {
  const p = new URLSearchParams({ q: String(q), limit: String(limit) });
  if (space) p.set('space', space);
  return `${BASE}/search?${p}`;
}

/** One page of a folder: `parent` is the folder id (empty = the space root), `after` the name the last page ended with. */
export function treeUrl(space, parent, after, limit = PAGE_SIZE) {
  return url(space, 'tree', { parent, after, limit });
}

export const thumbUrl = (space, id, size = THUMB_EDGE) => url(space, `items/${encodeURIComponent(id)}/thumb`, { size });
export const previewUrl = (space, id) => url(space, `items/${encodeURIComponent(id)}/preview`);
export const contentUrl = (space, id) => url(space, `items/${encodeURIComponent(id)}/content`);

// ---- editing office documents (the server's WOPI host; docs/dev/eri-files-wopi.md) ----
/** The kinds the editor opens, by extension. The server decides for real (415 otherwise); this only hides a button that would fail. */
export const EDITABLE = ['docx', 'xlsx', 'pptx', 'odt', 'ods', 'odp', 'csv', 'txt'];
export const isEditable = name => EDITABLE.includes(String(name || '').includes('.') ? String(name).split('.').pop().toLowerCase() : '');
export const editSessionUrl = (space, id) => url(space, `items/${encodeURIComponent(id)}/edit-session`);

/** 'edit' for a writer, 'view' for a reader, null when the server has no editor or the file is not an editable kind. */
export function editOffer(editOffice, space, name) {
  if (editOffice !== true || !isEditable(name)) return null;
  return space?.writable === true ? 'edit' : 'view';
}

/** What to submit to open the editor: the form of the answer (the token stays in a request body, out of the address and the editor's access log), else the plain address. Null when there is no http(s) address. */
export function editorTarget(session) {
  const ok = u => typeof u === 'string' && /^https?:\/\//i.test(u);
  const f = session?.form;
  if (f && ok(f.action) && String(f.method || 'POST').toUpperCase() === 'POST') {
    const fields = {};
    for (const [k, v] of Object.entries(f.fields || {})) fields[k] = String(v);
    if (!fields.access_token && session.access_token) fields.access_token = String(session.access_token);
    return { action: f.action, method: 'POST', fields };
  }
  return ok(session?.editor_url) ? { action: session.editor_url, method: 'GET', fields: {} } : null;
}

/** The message key for a refused edit session, by the server's status. */
export function editErrorKey(status) {
  if (status === 415) return 'tab.files.office_err_unsupported';
  if (status === 413) return 'tab.files.office_err_too_large';
  if (status === 403) return 'tab.files.office_err_forbidden';
  if (status === 503) return 'tab.files.office_err_unavailable';
  if (status === 429) return 'tab.files.office_err_busy';
  return 'tab.files.office_err_generic';
}

/** What a preview of a file can be, by its name: the same table as the server (which decides for real). */
export function previewKind(name) {
  const ext = String(name || '').includes('.') ? String(name).split('.').pop().toLowerCase() : '';
  if (['png', 'jpg', 'jpeg', 'webp', 'gif', 'tif', 'tiff', 'bmp'].includes(ext)) return 'image';
  if (['docx', 'docm', 'xlsx', 'xlsm', 'pptx', 'pptm', 'odt', 'ods', 'odp'].includes(ext)) return 'office';
  if (['md', 'markdown'].includes(ext)) return 'markdown';
  if (ext === 'pdf') return 'pdf';
  if (['txt', 'log', 'csv', 'tsv', 'json', 'xml', 'yaml', 'yml', 'toml', 'ini', 'conf', 'cfg', 'rs', 'py', 'js', 'ts', 'css',
    'html', 'htm', 'sh', 'sql', 'ics', 'vcf', 'tex', 'go', 'c', 'h', 'java', 'kt', 'swift'].includes(ext)) return 'text';
  return 'none';
}

/**
 * Which rows of a fixed-height list to draw. `count` rows of `rowH` px, a viewport of `viewport` px scrolled by
 * `scrollTop`: draws `[start, end)` plus `overscan` rows each side, and the spacer heights above and below.
 */
export function windowRange({ scrollTop, viewport, rowH = ROW_H, count, overscan = 6 }) {
  const n = Math.max(0, count | 0);
  const first = Math.floor(Math.max(0, scrollTop) / rowH);
  const visible = Math.ceil(Math.max(0, viewport) / rowH) + 1;
  const start = Math.min(n, Math.max(0, first - overscan));
  const end = Math.min(n, first + visible + overscan);
  return { start, end, top: start * rowH, total: n * rowH };
}

/**
 * Answers that arrive late must not win: `const id = gate.next()` before a request, `gate.current(id)` when its
 * answer comes back. A slow "ab" never overwrites the answer to "abc".
 */
export function makeGate() {
  let n = 0;
  return { next: () => ++n, current: id => id === n, bump: () => ++n };
}

/**
 * Runs `load(url, signal)` for at most `max` keys at a time. `cancel(key)` drops a queued key or aborts a running
 * one (a row that scrolled away); `cancelAll()` does that for everything (navigation). A cancelled key never
 * calls `load` if it had not started, and its promise settles with `undefined`.
 */
/**
 * Whether a visible row still needs a thumbnail request: not if it already has one, and not if the last try FAILED
 * (an unsupported or broken file would otherwise be asked for again at every redraw: each key press and scroll tick).
 */
export const thumbWanted = (id, blobs, failed) => !blobs.has(id) && !failed.has(id);

export class FetchQueue {
  constructor(max, load) { this.max = max; this.load = load; this.queue = []; this.running = new Map(); }
  get inFlight() { return this.running.size; }
  get queued() { return this.queue.length; }
  enqueue(key, url) {
    if (this.running.has(key)) return this.running.get(key).promise;
    const hit = this.queue.find(j => j.key === key);
    if (hit) return hit.promise;
    const job = { key, url };
    job.promise = new Promise(resolve => { job.resolve = resolve; });
    this.queue.push(job);
    this.#pump();
    return job.promise;
  }
  #pump() {
    while (this.running.size < this.max && this.queue.length) {
      const job = this.queue.shift();
      const ctrl = new AbortController();
      job.ctrl = ctrl;
      this.running.set(job.key, job);
      Promise.resolve().then(() => this.load(job.url, ctrl.signal)).then(
        v => job.resolve(ctrl.signal.aborted ? undefined : v),
        () => job.resolve(undefined),
      ).finally(() => { this.running.delete(job.key); this.#pump(); });
    }
  }
  cancel(key) {
    const i = this.queue.findIndex(j => j.key === key);
    if (i >= 0) { const [j] = this.queue.splice(i, 1); j.resolve(undefined); return; }
    this.running.get(key)?.ctrl.abort();
  }
  cancelAll() {
    for (const j of this.queue.splice(0)) j.resolve(undefined);
    for (const j of this.running.values()) j.ctrl.abort();
  }
}
