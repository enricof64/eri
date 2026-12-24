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

const HINTS = {
  links_off: 'tab.chat.artifacts.share_off_links_off',
  not_configured: 'tab.chat.artifacts.share_off_not_configured',
};

/** The settings hint when the action is hidden: an i18n key, or '' when there is nothing to say (the person is not allowed: no hint). */
export function hintKey(cfg) {
  if (!cfg || cfg.enabled) return '';
  return HINTS[cfg.reason] || '';
}

/** The text of a problem found by `problem()`. */
export const PROBLEM_KEYS = {
  days: 'tab.chat.artifacts.share_bad_days',
  password: 'tab.chat.artifacts.share_bad_password',
  downloads: 'tab.chat.artifacts.share_bad_downloads',
};

/** The first problem with what a person typed, as a code (a key of PROBLEM_KEYS), or null. */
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

/** Share errors a person can act on: the server's stable code (`share.<code>`) -> an i18n key. Anything else is the generic one. */
const ERRORS = {
  'share.scan_unavailable': 'tab.chat.artifacts.share_err_scan_unavailable',
  'share.unscanned': 'tab.chat.artifacts.share_err_unscanned',
  'share.blocked': 'tab.chat.artifacts.share_err_blocked',
  'share.quota': 'tab.chat.artifacts.share_err_quota',
  'share.too_large': 'tab.chat.artifacts.share_err_too_large',
  'share.disabled': 'tab.chat.artifacts.share_err_disabled',
  'share.not_allowed': 'tab.chat.artifacts.share_err_not_allowed',
  'share.not_configured': 'tab.chat.artifacts.share_err_not_configured',
  'share.days': 'tab.chat.artifacts.share_err_days',
  'share.password': 'tab.chat.artifacts.share_err_password',
  'share.ephemeral': 'tab.chat.artifacts.share_err_ephemeral',
  'share.not_shareable': 'tab.chat.artifacts.share_err_not_shareable',
  'share.no_space': 'tab.chat.artifacts.share_err_no_space',
  'share.no_space_of_yours': 'tab.chat.artifacts.share_err_no_space_of_yours',
  'share.name_taken': 'tab.chat.artifacts.share_err_name_taken',
  'share.files_unreachable': 'tab.chat.artifacts.share_err_files_unreachable',
  'share.empty': 'tab.chat.artifacts.share_err_empty',
};
export function errorKey(code) {
  return ERRORS[String(code || '')] || 'tab.chat.artifacts.share_err_generic';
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
