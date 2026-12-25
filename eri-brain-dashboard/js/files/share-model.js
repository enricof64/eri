// SPDX-License-Identifier: MPL-2.0
/**
 * Public links ("Share with link"), pure part: no DOM, no fetch, so `node --test` covers it.
 * The routes are the Files server's `/v1/share-links` (docs/dev/eri-files-share-links.md); the code of the server is the contract where
 * the page differs: `url_path` is `/files/<id>` and the scan state is `scan` (`clean` | `unscanned`).
 */

export const SHARE_BASE = '/files-api/v1/share-links';
export const DAY = 86400;
export const DEFAULT_DAYS = 7;
export const MIN_DAYS = 1;
export const MAX_DAYS = 90;      // the server's ceiling (ERI_FILES_SHARE_MAX_LIFE_DAYS can only lower it: a lower one answers 400)
export const MIN_PASSWORD = 12;
export const MAX_NOTE = 500;
export const MAX_ITEMS = 50;

/** Whole days left, rounded up; 0 when over. `expires` and `now` are Unix seconds. */
export function daysLeft(expires, now) {
  const e = Number(expires), n = Number(now);
  if (!Number.isFinite(e) || !Number.isFinite(n) || e <= n) return 0;
  return Math.ceil((e - n) / DAY);
}

/** The state to show: an active link past its date is expired even if the list was loaded a moment ago. */
export function stateOf(link, now) {
  const s = String(link?.state || '');
  if (s === 'active' && Number(link?.expires) <= Number(now)) return 'expired';
  return s === 'active' || s === 'revoked' ? s : 'expired';
}

/**
 * The server sets the expiry to now + n days, so a value below the days left would SHORTEN the link: the least offered is the days left
 * plus one. Above MAX_DAYS there is nothing to offer.
 */
export function minExtendDays(link, now) {
  return Math.max(MIN_DAYS, daysLeft(link?.expires, now) + 1);
}

export function canExtend(link, now) {
  return stateOf(link, now) === 'active' && minExtendDays(link, now) <= MAX_DAYS;
}

/** The first problem with what a person typed, as a code (`tab.files.link_bad_<code>`), or null. */
export function problem({ items, days, password, note }) {
  if (!Array.isArray(items) || items.length === 0) return 'items';
  if (items.length > MAX_ITEMS) return 'toomany';
  if (!Number.isInteger(days) || days < MIN_DAYS || days > MAX_DAYS) return 'days';
  if (password != null && String(password).length < MIN_PASSWORD) return 'password';
  if (String(note || '').length > MAX_NOTE) return 'note';
  return null;
}

/** The body of `POST /v1/share-links`: a field without a value is left out (a missing password is "generate one"). */
export function createBody({ space, items, days = DEFAULT_DAYS, password = null, note = '', viewOnly = false, title = '' }) {
  const b = { space, items, days, mode: viewOnly ? 'view' : 'download' };
  if (password != null && password !== '') b.password = password;
  if (note) b.note = note;
  if (String(title).trim()) b.title = String(title).trim();
  return b;
}

/** A public base is a scheme and a host, nothing else: never a path, a query, credentials. Null when it is not. */
export function cleanBase(raw) {
  const s = String(raw ?? '').trim().replace(/\/+$/, '');
  const m = /^(https?):\/\/([^\s/?#@]+)$/i.exec(s);
  return m ? `${m[1].toLowerCase()}://${m[2]}` : null;
}

/** The public host paired with this page's own: `files.<domain>` -> `share.<domain>`. Any other shape is not guessed. */
export function deriveBase(loc) {
  const host = String(loc?.hostname || '');
  if (!host.startsWith('files.')) return null;
  return cleanBase(`${loc.protocol || 'https:'}//share.${host.slice(6)}${loc.port ? `:${loc.port}` : ''}`);
}

/** The address people outside open: base + `/<producer>/<id>`. Null without a valid base. */
export function linkUrl(base, link) {
  const b = cleanBase(link?.share_base) || cleanBase(base);
  if (!b || !link?.id) return null;
  return `${b}/${encodeURIComponent(link.producer || 'files')}/${encodeURIComponent(link.id)}`;
}

/** Which note the extend dialog shows: the server says whether the caller made the link (`mine`); an older server does not. */
export function extendNoteKey(link) {
  if (link?.mine === true) return 'tab.files.link_extend_note_untold';
  if (link?.mine === false) return 'tab.files.link_extend_note_told';
  return 'tab.files.link_extend_note';
}

/** The address of a just-created link (the server returns `url_path`). */
export function createdUrl(base, created) {
  const b = cleanBase(created?.share_base) || cleanBase(base);
  const p = String(created?.url_path || '');
  return b && /^\/[A-Za-z0-9_-]+\/[A-Za-z0-9_-]+$/.test(p) ? b + p : null;
}

/**
 * The text key of a failed call. `status` 0 is "no answer" (offline, the server down). 403 and 404 mean what the rules of the feature say
 * (only a person who manages the space creates; a folder-only person sees nothing), and `quota` here is the LINKS quota, not the storage one.
 */
export function errorKey(status, code) {
  if (!status) return 'tab.files.link_err_network';
  if (code === 'lifetime_cap') return 'tab.files.link_err_lifetime_cap';
  if (code === 'not_active') return 'tab.files.link_err_not_active';
  if (code === 'quota') return 'tab.files.link_err_quota';
  if (code === 'changed') return 'tab.files.link_err_changed';
  if (code === 'blocked') return 'tab.files.link_err_blocked';
  if (code === 'scan_unavailable') return 'tab.files.link_err_scan_unavailable';
  if (code === 'unscanned') return 'tab.files.link_err_unscanned';
  if (code === 'bad_name') return 'tab.files.link_err_bad_name';
  if (code === 'too_large' || code === 'too_many_files') return 'tab.files.link_err_too_big';
  if (status === 401) return 'tab.files.denied';
  if (status === 403) return 'tab.files.link_err_forbidden';
  if (status === 404) return 'tab.files.link_err_not_found';
  if (status === 507) return 'tab.files.link_err_no_space';
  if (status === 408 || status === 502 || status === 503 || status === 504) return 'tab.files.link_err_network';
  return 'tab.files.link_err_unknown';
}

/** The stats line of a row. */
export function statsOf(link) {
  return { downloads: Number(link?.downloads) || 0, failed: Number(link?.failed_attempts) || 0, entries: Number(link?.entries) || 0, bytes: Number(link?.bytes) || 0 };
}

/** `YYYY-MM-DD` (UTC) of a Unix-seconds date: the same everywhere, so a test does not depend on the locale. */
export function dateOf(sec) {
  const n = Number(sec);
  return Number.isFinite(n) && n > 0 ? new Date(n * 1000).toISOString().slice(0, 10) : '';
}
