// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The person's spaces and «Modalità Lavoro» (SPEC §56, §128, §131).
 *
 * A LEAF module, like i18n.js: api.js and chat/client.js read from here, and
 * js/spaces.js imports api.js — anything imported here would close that circle.
 *
 * Rules:
 * - Nothing changes unless the server says spaces are on (`GET /v1/spaces` →
 *   `enabled: true`) AND the person has a work space. Otherwise the dashboard
 *   is byte-for-byte the personal one and no request carries `X-Brain-Space`.
 * - There is NO active space (SPEC §131): no client «enters» a space. The space
 *   of a request comes from what it is about — the open conversation, the
 *   project, the ticket, the archive a section reads (`scopeHeaders`) — or the
 *   server derives it (SPEC §128).
 * - «Modalità Lavoro» is a lens on the shell, per device (localStorage
 *   `sb-work-mode`): on, the work navigation comes first; off, the personal
 *   one. A device with no choice yet follows the person's `work_mode` chat
 *   preference (set on the web, Impostazioni → Chat).
 * - `X-Brain-Space` is a SELECTOR the server verifies against the person's
 *   memberships (SPEC §50.1); nothing here grants anything.
 */

const LENS_KEY = 'sb-work-mode';
const WORK_ID = /^ws_[0-9A-HJKMNP-TV-Z]{26}$/;
const PERSONAL_ID = /^personal:[a-z][a-z0-9_-]{0,63}$/;
const COLOR = /^#[0-9a-fA-F]{6}$/;

let list = [];          // the person's spaces, as GET /v1/spaces lists them
let enabled = false;
let lens = false;       // «Modalità Lavoro» on this device, for this visit

export const isWorkId = id => WORK_ID.test(String(id || ''));
export const isSpaceId = id => isWorkId(id) || PERSONAL_ID.test(String(id || ''));
/** A server colour, only when it is a plain #rrggbb (it goes into a style). */
export const safeColor = c => (COLOR.test(String(c || '')) ? String(c) : '');

/** Spaces on, and more than one space (personal + work). */
export function switcherVisible(d) {
  return !!(d && d.enabled === true && Array.isArray(d.spaces) && d.spaces.length > 1);
}

/** The work spaces of a `GET /v1/spaces` answer (none with spaces off). */
export function workSpacesOf(d) {
  if (!switcherVisible(d)) return [];
  return d.spaces.filter(s => s && s.kind === 'work' && isWorkId(s.id));
}

/**
 * Are there work spaces? Spaces on, and at least one work space. Decides
 * whether Progetti and «Modalità Lavoro» exist at all (SPEC §95.7, §131).
 */
export function hasWorkSpaces() {
  return enabled && list.length > 1 && list.some(s => s && s.kind === 'work');
}

/**
 * The work space a deep link (`?space=`) names, if the person has it; null
 * otherwise. A link opens something IN that space; it never makes it active.
 */
export function linkSpace(d, link) {
  if (!link || !isWorkId(link)) return null;
  return workSpacesOf(d).find(s => s.id === link) || null;
}

/** The link asked for a space the person does not have (or spaces are off). */
export function linkRefused(d, link) {
  return !!link && isWorkId(link) && !linkSpace(d, link);
}

/** Takes the server's answer. */
export function setSpaces(d) {
  list = Array.isArray(d && d.spaces) ? d.spaces.slice() : [];
  enabled = !!(d && d.enabled === true);
}

export function spaces() { return list; }
export function spacesEnabled() { return enabled; }
export function personalSpace() { return list.find(s => s && s.kind === 'personal') || null; }
/** The person's work spaces, in the server's order. */
export function workSpaces() { return enabled ? list.filter(s => s && s.kind === 'work' && isWorkId(s.id)) : []; }
/** A work space of the person by id, or null. */
export function spaceById(id) { return (isWorkId(id) && workSpaces().find(s => s.id === id)) || null; }

/**
 * The work space whose memory scope is `scope` (SPEC §50.2: its data routes
 * read `user_id = scope_id`), or null for the person's own archives.
 */
export function scopeSpace(scope) {
  if (!scope) return null;
  return workSpaces().find(s => typeof s.scope_id === 'string' && s.scope_id === scope) || null;
}

/**
 * `{'X-Brain-Space': id}` for a request that reads or writes the archive of a
 * work space (`user_id` = its scope), else `{}`: the space comes from what
 * the request is about, never from a remembered choice.
 */
export function scopeHeaders(scope) {
  const sp = scopeSpace(scope);
  return sp ? { 'X-Brain-Space': sp.id } : {};
}

/** The archive a request names: `user_id` in its query, else in its body. */
export function requestArchive(path, body) {
  const q = String(path || '').split('?')[1] || '';
  const fromQuery = new URLSearchParams(q.split('#')[0]).get('user_id');
  if (fromQuery) return fromQuery;
  return body && typeof body === 'object' && typeof body.user_id === 'string' ? body.user_id : '';
}

/** A work space's id as a per-request header (`{}` for '' or Personal). */
export function spaceHeader(id) {
  return isWorkId(id) ? { 'X-Brain-Space': id } : {};
}

// ── the space the person is looking at (SPEC §131) ──────────────────────────
// Not an active space: the page on screen says which space it shows (a
// project's page, a work conversation, Altro of a space), and the shell
// clears it at every section change. Nothing is stored. The dock, the voice
// chat and the ⌘K palette follow it.

let pageSpace = '';

/** The page on screen shows this work space ('' = none, or several). */
export function setPageSpace(id) { pageSpace = isWorkId(id) ? id : ''; }

/**
 * The work space the person is looking at, pure: the page's space when it is
 * one of theirs; else, with «Modalità Lavoro», the first (or only) work
 * space; else null (personal).
 */
export function lookingAt({ page = '', lens = false, works = [] } = {}) {
  const list = (works || []).filter(s => s && s.kind === 'work' && isWorkId(s.id));
  return list.find(s => s.id === page) || (lens ? list[0] || null : null);
}

/** `lookingAt` with the dashboard's state right now. */
export function lookingAtNow() {
  return lookingAt({ page: pageSpace, lens: workMode(), works: workSpaces() });
}

// ── «Modalità Lavoro» (SPEC §131) ───────────────────────────────────────────

/** The device's own choice: true, false, or null (none yet). */
export function readLens() {
  try {
    const v = localStorage.getItem(LENS_KEY);
    return v === '1' ? true : v === '0' ? false : null;
  } catch { return null; }
}

/**
 * Is the lens on? Only with a work space; the device's choice wins, else the
 * person's `work_mode` preference (off by default).
 */
export function lensOn(stored, pref, hasWork) {
  if (!hasWork) return false;
  return stored === null || stored === undefined ? pref === true : stored === true;
}

/** Applies the lens for this visit; `remember` also stores it on the device. */
export function setLens(on, { remember = false } = {}) {
  lens = !!on;
  if (remember) {
    try { localStorage.setItem(LENS_KEY, lens ? '1' : '0'); } catch { /* private mode: lasts the page */ }
  }
}

/** «Modalità Lavoro» right now (never without a work space). */
export function workMode() { return lens && hasWorkSpaces(); }
