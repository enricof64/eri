// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Tab Note — the pure part (SPEC §214): grouping, filtering, the attachment
 * images and the conflict rule of the sync model (SPEC §24.3). No DOM, no
 * imports, so the node tests pin it.
 *
 * A note, as brain-assist's `/v1/notes` gives it (SPEC §24.2):
 * `{id, etag, readonly, title, category, content, favorite, modified}` with
 * `modified` in epoch SECONDS (not milliseconds).
 */

const DAY = 86400000;

/** Notes, most recent first (stable: ties keep the server's order). */
export function sortNotes(notes) {
  return (notes || []).map((n, i) => [n, i])
    .sort((a, b) => (b[0].modified || 0) - (a[0].modified || 0) || a[1] - b[1])
    .map(x => x[0]);
}

/**
 * The groups of the list, like the app's: «questa settimana» (the last 7 days,
 * from the start of today minus 6), then one group per month, newest first.
 * `[{key: 'week'|'YYYY-MM', kind, year, month, notes}]`; `month` is 0-11.
 */
export function groupNotes(notes, now = new Date()) {
  const startToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const weekFrom = startToday - 6 * DAY;
  const groups = [];
  const byKey = new Map();
  for (const n of sortNotes(notes)) {
    const ms = (n.modified || 0) * 1000;
    let g;
    if (ms >= weekFrom) {
      g = byKey.get('week');
      if (!g) { g = { key: 'week', kind: 'week', year: 0, month: 0, notes: [] }; byKey.set('week', g); groups.push(g); }
    } else {
      const dt = new Date(ms);
      const key = `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, '0')}`;
      g = byKey.get(key);
      if (!g) { g = { key, kind: 'month', year: dt.getFullYear(), month: dt.getMonth(), notes: [] }; byKey.set(key, g); groups.push(g); }
    }
    g.notes.push(n);
  }
  return groups;
}

/**
 * Filter by words: every word must appear in the title, the folder or the
 * text (case and accents ignored). The server has no notes search endpoint
 * (the RAG copy lags by hours and has no note ids), so the loaded list is
 * filtered here.
 */
export function filterNotes(notes, query) {
  const words = fold(query).split(/\s+/).filter(Boolean);
  if (!words.length) return notes || [];
  return (notes || []).filter(n => {
    const hay = fold(`${n.title || ''}\n${n.category || ''}\n${n.content || ''}`);
    return words.every(w => hay.includes(w));
  });
}

function fold(s) {
  return String(s ?? '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
}

/** The title to show: the note's, else its first non-empty line. */
export function noteTitle(n, fallback = '') {
  const own = String(n?.title || '').trim();
  if (own) return own;
  const line = String(n?.content || '').split('\n').map(l => l.trim()).find(Boolean) || '';
  return line.replace(/^#+\s*/, '').slice(0, 80) || fallback;
}

/** A one-line preview: the text after the title line, markdown marks removed. */
export function snippet(n, max = 110) {
  const lines = String(n?.content || '').split('\n').map(l => l.trim()).filter(Boolean);
  const title = String(n?.title || '').trim();
  const first = (lines[0] || '').replace(/^#+\s*/, '');
  const rest = first === title || first === noteTitle(n) ? lines.slice(1) : lines;
  const s = rest.join(' ').replace(/!\[[^\]]*\]\([^)]*\)/g, '').replace(/[#*_`>~-]+\s*/g, ' ').replace(/\s+/g, ' ').trim();
  return s.length > max ? s.slice(0, max - 1) + '…' : s;
}

const IMG = /^[ \t]*!\[([^\]\n]*)\]\(\s*<?([^)\s>]+)>?(?:\s+"[^"]*")?\s*\)[ \t]*$/gm;
/** Only the note's own attachment folder (`.attachments.<id>/<file>`). */
const ATTACH = /^\.attachments\.\d{1,18}\/[^/\\]{1,200}$/;

/**
 * The renderer has no images: every attachment line of the note
 * (`![alt](.attachments.<id>/<name>)`, the way Nextcloud Notes and the app
 * store them, drawings included) becomes a placeholder paragraph, and the
 * view puts the `<img>` back. Other images (remote URLs) stay as they are.
 * Returns `{md, images: [{alt, path}]}`; the placeholder of image i is
 * `{{NOTE-IMG-i}}`.
 */
export function extractImages(md) {
  const images = [];
  const out = String(md ?? '').replace(IMG, (all, alt, path) => {
    if (!ATTACH.test(path)) return all;
    images.push({ alt, path });
    return `{{NOTE-IMG-${images.length - 1}}}`;
  });
  return { md: out, images };
}

/** The URL of an attachment (the path is re-encoded, never trusted raw). */
export function attachmentUrl(id, path) {
  return `/assist/v1/notes/${encodeURIComponent(String(id))}/attachment?path=${encodeURIComponent(path)}`;
}

/**
 * A note's title, the way ERI Note derives it (NoteTitles.kt): the first
 * non-empty line without its markdown lead (`#`, list, task box, quote,
 * numbering) and emphasis marks, `/` and `\` as `-`, at most 100 characters.
 */
export function titleFromContent(content) {
  const line = String(content ?? '').split(/\r\n|\r|\n/).map(l => l.trim()).find(Boolean);   // Kotlin's lineSequence() also splits a lone CR
  if (!line) return '';
  const t = line.replace(/^\s*(#{1,6}\s+|[-*+]\s+\[[ xX]\]\s+|[-*+]\s+|>\s*|\d+[.)]\s+)/, '')
    .replace(/[*_`~]+/g, '').replace(/[/\\]/g, '-').trim();
  return t.length <= 100 ? t : t.slice(0, 100).trimEnd() + '…';
}

/**
 * What goes to `POST /v1/notes` / `PUT /v1/notes/{id}`: the text and its title
 * (as the app sends them), never `modified` (the server stamps the write,
 * SPEC §24.3). The update carries the etag the edit started from.
 */
export function createBody(content, category) {
  const body = { content: String(content ?? ''), title: titleFromContent(content) };
  if (category) body.category = category;
  return body;
}
export function updateBody(content, etag) {
  return { content: String(content ?? ''), title: titleFromContent(content), etag: String(etag || '') };
}

/**
 * What to do with a 412 (SPEC §24.3). `mine` = the text being saved, `base` =
 * the text the edit started from, `server` = the note as the server has it now.
 * - the server holds my text: take its etag, done (`adopt`);
 * - it still holds the text I started from (only title/folder/star changed
 *   elsewhere): not a conflict, send the same `PUT` again once with its etag
 *   (`retry`);
 * - otherwise the server's version stays and my text becomes a new note
 *   (`copy`): nothing is lost.
 */
export function resolveConflict(mine, base, server) {
  const norm = x => String(x ?? '').trim();
  if (norm(mine) === norm(server?.content)) return { action: 'adopt', note: server };
  if (norm(base) === norm(server?.content)) return { action: 'retry', note: server };
  return { action: 'copy', note: server };
}

/**
 * The person's text as a new note «<title> (conflitto 15 nov 10:30)»: a note's
 * title is its first line, so the suffix goes on that line. `suffix` is
 * already localised, e.g. «(conflitto 15 nov 10:30)».
 */
export function conflictCopy(content, suffix) {
  const lines = String(content ?? '').split('\n');
  const i = lines.findIndex(l => l.trim());
  if (i < 0) return suffix;
  lines[i] = `${lines[i].replace(/\s+$/, '')} ${suffix}`;
  return lines.join('\n');
}

/** A draft is worth saving only with some text. */
export const hasText = content => String(content ?? '').trim().length > 0;

/** Can this person change the note? (`readonly`: shared read-only in Nextcloud.) */
export const canEdit = n => !!n && n.readonly !== true;

/** `configured: false` says why in `reason`: `not_linked` | `shared_account`. */
export function statusReason(st) {
  if (!st || st.configured !== false) return '';
  return st.reason === 'shared_account' ? 'shared_account' : 'not_linked';
}
