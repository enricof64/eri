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
export const MAX_DAYS = 90;      // the hard ceiling of every server; THIS server's own range comes from `GET /v1/share-links/config` (see readConfig)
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

export function canExtend(link, now, maxDays = MAX_DAYS) {
  return stateOf(link, now) === 'active' && minExtendDays(link, now) <= maxDays;
}

const whole = (v, lo, hi) => Number.isInteger(v) && v >= lo && v <= hi;
const limit = v => (Number.isInteger(v) && v > 0 ? v : null);

/**
 * What this server accepts, from `GET /v1/share-links/config`. An answer that is missing or does not make sense (an older server, a network
 * failure) gives the built-in range, so the dialog always works; the server still has the last word and answers 400 to a day it does not accept.
 * `limits` are the person's own (null = none): a size, a number of active links, the room all active links may take.
 */
export function readConfig(raw) {
  const r = raw && typeof raw === 'object' ? raw : {};
  const max = whole(r.max_days, MIN_DAYS, MAX_DAYS) ? r.max_days : MAX_DAYS;
  const def = whole(r.default_days, MIN_DAYS, max) ? r.default_days : Math.min(DEFAULT_DAYS, max);
  const l = r.limits && typeof r.limits === 'object' ? r.limits : {};
  return {
    minDays: MIN_DAYS, defaultDays: def, maxDays: max,
    maxBytes: limit(l.max_bytes), maxActive: limit(l.max_active), quotaBytes: limit(l.quota_bytes),
    blocksUnscanned: r.over_limit === 'block',
    known: whole(r.max_days, MIN_DAYS, MAX_DAYS),
  };
}

/** The limits worth saying before a person picks files, as `[i18n key, vars]` pairs (empty when there is none). */
export function limitNotes(cfg, usage) {
  const out = [];
  if (cfg?.maxBytes) out.push(['tab.files.link_limit_size', { size: humanBytes(cfg.maxBytes) }]);
  if (cfg?.maxActive) out.push(['tab.files.link_limit_active', { count: cfg.maxActive, n: cfg.maxActive, used: Number(usage?.active) || 0 }]);
  if (cfg?.quotaBytes) out.push(['tab.files.link_limit_quota', { size: humanBytes(cfg.quotaBytes) }]);
  return out;
}

export function humanBytes(n) {
  const u = ['B', 'KB', 'MB', 'GB', 'TB'];
  let v = Number(n) || 0, i = 0;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return `${i === 0 || v >= 10 ? Math.round(v) : Math.round(v * 10) / 10} ${u[i]}`;
}

/** The first problem with what a person typed, as a code (`tab.files.link_bad_<code>`), or null. */
export function problem({ items, days, password, note }, maxDays = MAX_DAYS) {
  if (!Array.isArray(items) || items.length === 0) return 'items';
  if (items.length > MAX_ITEMS) return 'toomany';
  if (!Number.isInteger(days) || days < MIN_DAYS || days > maxDays) return 'days';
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

// ---- held links and the access report ------------------------------------------------------------------------------------

export const reportUrl = id => `${SHARE_BASE}/${encodeURIComponent(id)}/report`;
export const releaseUrl = id => `${SHARE_BASE}/${encodeURIComponent(id)}/release`;

/** A link someone reported through the public page: the gateway holds it until its owner releases it (or revokes it). */
export const isHeld = (link, now) => link?.held === true && stateOf(link, now) === 'active';

/**
 * `GET /v1/share-links/{id}/report`, defensively. Times are Unix seconds. `available` is false when the server keeps no access log;
 * the events are the 200 most recent, newest first; `client` is a network prefix, not an address.
 */
export function readReport(body) {
  const list = v => (Array.isArray(v) ? v : []);
  const str = v => (typeof v === 'string' ? v : '');
  const num = v => (Number.isFinite(Number(v)) && Number(v) > 0 ? Number(v) : 0);
  return {
    available: body?.available === true,
    first: num(body?.first_access), last: num(body?.last_access), reportedAt: num(body?.reported_at), held: body?.held === true,
    downloads: Number(body?.downloads) || 0, zips: Number(body?.zip_downloads) || 0, failed: Number(body?.failed_attempts) || 0,
    events: list(body?.events).map(e => ({ ts: num(e?.ts), kind: str(e?.kind), entry: Number.isInteger(e?.entry) ? e.entry : null, client: str(e?.client) }))
      .filter(e => e.ts).sort((a, b) => b.ts - a.ts),
    audit: list(body?.audit).map(a => ({ ts: num(a?.ts), actor: str(a?.actor), op: str(a?.op), detail: str(a?.detail) }))
      .filter(a => a.ts).sort((a, b) => b.ts - a.ts),
  };
}

/** `YYYY-MM-DD HH:MM` (UTC) of a Unix-seconds time. */
export function stampOf(sec) {
  const n = Number(sec);
  return Number.isFinite(n) && n > 0 ? new Date(n * 1000).toISOString().slice(0, 16).replace('T', ' ') : '';
}
