// SPDX-License-Identifier: AGPL-3.0-only
/** Pure helpers for the «Google Drive» block of «Connect Google» (SPEC §862). No DOM: unit-tested under node.
 *
 * Server (mem0-api, the signed-in person's own session only), per Google account:
 *   account.drive = {enabled, granted, allowed}; account.drive_folders = [{folder_id, name, project, state, error,
 *   files, indexed, last_sync}]
 *   POST …/google/connect {account_id, features:['drive_readonly']} → the consent screen (only the new scope)
 *   GET  …/accounts/<id>/drive/folders?parent=root|<id> → {parent, folders: [{id, name}], more}   (the picker)
 *   POST …/accounts/<id>/drive/folders {folder: <link or id>, project?}   DELETE …/drive/folders/<folder_id>
 *   DELETE …/accounts/<id>/drive → «Stop Drive access»
 */

/** What the block shows for an account: `off` (not asked yet), `on`, `reconnect` (the grant needs the person). */
export function driveMode(acc) {
  if (!acc || acc.needs_reauth) return 'reconnect';
  return acc.drive && acc.drive.allowed ? 'on' : 'off';
}

/** Locale key (under tab.sistema.google.drive.status.) and tone of one linked folder's sync state. */
export function folderStatus(f) {
  const s = f && f.state;
  if (s === 'ok') return { key: 'ok', tone: 'ok' };
  if (s === 'needs_reauth') return { key: 'needs_reauth', tone: 'warn' };
  if (s === 'error') return { key: 'error', tone: 'warn' };
  return { key: 'never', tone: '' };
}

/** A pasted Drive folder link or id, trimmed; '' when it cannot be one (the server checks it again). */
export function folderRef(text) {
  const t = String(text || '').trim();
  if (/^[A-Za-z0-9_-]{10,128}$/.test(t)) return t;
  if (/^https:\/\/(drive|docs)\.google\.com\/[^\s]*$/.test(t) && /(\/folders\/|[?&]id=)[A-Za-z0-9_-]{10,}/.test(t)) return t;
  return '';
}

/** The project slug the server accepts, from what the person typed ('' = none; null = not valid). */
export function projectSlug(text) {
  const t = String(text || '').trim().toLowerCase();
  if (!t) return '';
  return /^[a-z0-9][a-z0-9_-]{0,63}$/.test(t) ? t : null;
}
