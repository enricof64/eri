// SPDX-License-Identifier: MPL-2.0
/**
 * «Share with a link» for an artifact, pure part (no DOM, no fetch: `node --test` covers it).
 * The routes are brain-assist's `/v1/artifact-share/config` and `/v1/artifacts/{id}/share-links` (docs/dev/share-sources.md).
 */

export const DEFAULT_DAYS = 7;
export const MIN_DAYS = 1;
export const MAX_DAYS = 90;
export const MIN_PASSWORD = 12;
export const MAX_DOWNLOADS = 100000;
export const DAY = 86400;

/** Types the server refuses to share (a card, a map): the action is not offered on them. */
export const NOT_SHAREABLE = ['ui', 'map'];

export function configPath() { return '/v1/artifact-share/config'; }
export function linksPath(id, shareId = '') {
  return `/v1/artifacts/${encodeURIComponent(id)}/share-links` + (shareId ? '/' + encodeURIComponent(shareId) : '');
}

/** Is the action offered? The server says (`enabled`); a card or a map is never shareable. */
export function offered(cfg, artifact) {
  return !!cfg && cfg.enabled === true && !!artifact && !NOT_SHAREABLE.includes(artifact.type);
}

/** The settings hint when the action is hidden: an i18n key, or '' when there is nothing to say (the person is not allowed: no hint). */
export function hintKey(cfg) {
  if (!cfg || cfg.enabled) return '';
  return cfg.reason === 'links_off' || cfg.reason === 'not_configured' ? 'tab.chat.artifacts.share_off_' + cfg.reason : '';
}

/** The first problem with what a person typed, as a code (`tab.chat.artifacts.share_bad_<code>`), or null. */
export function problem({ days, ownPassword, password, maxDownloads }, cfg = {}) {
  const top = Math.min(MAX_DAYS, Number(cfg.max_days) || MAX_DAYS);
  if (!Number.isInteger(days) || days < MIN_DAYS || days > top) return 'days';
  if (ownPassword && String(password || '').length < (Number(cfg.password_min) || MIN_PASSWORD)) return 'password';
  if (maxDownloads != null && maxDownloads !== '' && (!Number.isInteger(maxDownloads) || maxDownloads < 1 || maxDownloads > MAX_DOWNLOADS)) return 'downloads';
  return null;
}

/** The body of `POST …/share-links`: a field without a value is left out (no password = «generate one»). */
export function createBody({ version, days = DEFAULT_DAYS, ownPassword = false, password = '', maxDownloads = null }) {
  const b = { days };
  if (version) b.version = version;
  if (ownPassword && password) b.password = password;
  if (maxDownloads) b.max_downloads = maxDownloads;
  return b;
}

/** Share errors a person can act on: the server's stable code -> an i18n key. Anything else is the generic one. */
const ERRORS = ['scan_unavailable', 'unscanned', 'blocked', 'quota', 'too_large', 'disabled', 'not_allowed', 'not_configured',
  'days', 'password', 'ephemeral', 'not_shareable', 'no_space', 'no_space_of_yours', 'name_taken', 'files_unreachable', 'empty'];
export function errorKey(code) {
  const c = String(code || '');
  return c.startsWith('share.') && ERRORS.includes(c.slice(6)) ? 'tab.chat.artifacts.share_err_' + c.slice(6) : 'tab.chat.artifacts.share_err_generic';
}

/** Whole days left, rounded up; 0 when over. */
export function daysLeft(expires, now) {
  const e = Number(expires), n = Number(now);
  return Number.isFinite(e) && Number.isFinite(n) && e > n ? Math.ceil((e - n) / DAY) : 0;
}

/** What the sheet shows for one existing link. */
export function linkRow(l, now) {
  return { id: String(l.id), url: String(l.url || ''), days: daysLeft(l.expires, now),
    downloads: Number.isFinite(Number(l.downloads)) ? Number(l.downloads) : null,
    limit: Number.isFinite(Number(l.max_downloads)) && Number(l.max_downloads) > 0 ? Number(l.max_downloads) : null,
    version: Number(l.version) || null };
}
