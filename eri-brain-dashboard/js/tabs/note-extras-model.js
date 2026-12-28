// SPDX-License-Identifier: MPL-2.0
/**
 * Tab Note, the other half — the pure part (no DOM, no imports): the trash, the export / import of a vault, and sharing (SPEC §74,
 * §784.2b, §1001). What brain-assist answers:
 *   GET /v1/notes/trash         `{available, retention_days, items: [{id, title, category, deleted_at, purge_after, size}]}`
 *   GET /v1/notes/shared        `{notes: [{uid, owner, role, readonly, title, category, content, favorite, modified}]}`
 *   GET /v1/notes/<id>/shares   `{note, members: [{member, role}], inherited: [{member, role, from}]}`
 *   POST /v1/notes/import       `{apply, notes, created, already_there, files, files_skipped[], skipped[], errors[]}`
 * Times are epoch SECONDS.
 */

const num = v => { const x = Number(v); return Number.isFinite(x) ? x : 0; };
const arr = v => (Array.isArray(v) ? v : []);

/** `{available, days, items}`, newest deletion first. `available: false` = the store has no trash (deletes are permanent). */
export function normalizeTrash(raw) {
  const r = raw && typeof raw === 'object' ? raw : {};
  const items = arr(r.items).filter(i => i && typeof i === 'object' && i.id).map(i => ({
    id: String(i.id), title: String(i.title || ''), category: String(i.category || ''),
    deletedAt: num(i.deleted_at), purgeAfter: num(i.purge_after) || 0, size: Math.max(0, num(i.size)),
  })).sort((a, b) => b.deletedAt - a.deletedAt || a.id.localeCompare(b.id));
  return { available: r.available !== false, days: num(r.retention_days) || 30, items };
}

/** Whole days left before a trashed note is deleted for good (0 = today); null when there is no deadline. `now` in seconds. */
export function daysLeft(purgeAfter, now = Date.now() / 1000) {
  const p = num(purgeAfter);
  if (!p) return null;
  return Math.max(0, Math.ceil((p - now) / 86400));
}

/** A readable size: «1 KB», «2.3 MB». */
export function sizeText(bytes) {
  const b = Math.max(0, num(bytes));
  if (b < 1024) return `${b} B`;
  if (b < 1048576) return `${Math.round(b / 1024)} KB`;
  return `${(b / 1048576).toFixed(1)} MB`;
}

/** Notes other people shared with me: read-only, newest first, each addressed by its `uid`. */
export function normalizeShared(raw) {
  const r = raw && typeof raw === 'object' ? raw : {};
  return arr(r.notes).filter(n => n && typeof n === 'object' && n.uid).map(n => ({
    uid: String(n.uid), owner: String(n.owner || ''), role: n.role === 'write' ? 'write' : 'read', title: String(n.title || ''),
    category: String(n.category || ''), content: String(n.content || ''), modified: num(n.modified),
  })).sort((a, b) => b.modified - a.modified || a.uid.localeCompare(b.uid));
}

/** The first line of the text when a shared note has no title. */
export function sharedTitle(n, fallback) {
  const t = String(n.title || '').trim();
  if (t) return t;
  const line = String(n.content || '').split('\n').find(l => l.trim());
  return line ? line.replace(/^#+\s*/, '').trim().slice(0, 80) : fallback;
}

export function normalizeShares(raw) {
  const r = raw && typeof raw === 'object' ? raw : {};
  const m = x => ({ member: String(x.member || ''), role: x.role === 'write' ? 'write' : 'read' });
  return { members: arr(r.members).filter(x => x && x.member).map(m),
    inherited: arr(r.inherited).filter(x => x && x.member).map(x => ({ ...m(x), from: String(x.from || '') })) };
}

/** A scope to share with: a person or `family`, the server's shape (never `..`, a slash or an empty name). */
export const MEMBER = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;
export const memberOk = s => MEMBER.test(String(s || '').trim());

/** The body of a share: the scope lower-cased, the role read or write. */
export const shareBody = (member, role) => ({ member: String(member).trim().toLowerCase(), role: role === 'write' ? 'write' : 'read' });

/** Export and import work on ERI's own store; Nextcloud Notes already keeps Markdown files, ERI Files keeps them too. */
export const canExport = st => !!st && st.backend === 'internal';
/** Sharing one note is a file grant: only on the ERI Files store. */
export const canShare = st => !!st && st.backend === 'files' && st.read_only !== true;

/** A file the person picked for import: a non-empty .zip within the proxy's size. */
export const MAX_IMPORT_BYTES = 60 * 1024 * 1024;
export function importProblem(file) {
  if (!file || !file.name || !/\.zip$/i.test(file.name)) return 'not_zip';
  if (!file.size) return 'empty';
  if (file.size > MAX_IMPORT_BYTES) return 'too_big';
  return '';
}

/** The import report as the numbers to show, tolerant of a missing field. */
export function importSummary(raw) {
  const r = raw && typeof raw === 'object' ? raw : {};
  return { apply: r.apply === true, notes: num(r.notes), created: num(r.created), already: num(r.already_there), files: num(r.files),
    skipped: arr(r.skipped).length, filesSkipped: arr(r.files_skipped).length, errors: arr(r.errors).length };
}

/** An export file name is the server's `Content-Disposition` one; this is the fallback. */
export const exportName = (now = new Date()) => `eri-notes-${now.getUTCFullYear()}${String(now.getUTCMonth() + 1).padStart(2, '0')}${String(now.getUTCDate()).padStart(2, '0')}.zip`;
