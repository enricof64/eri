/**
 * The active space of this browser (SPEC §56, design spaces-and-work §7.1).
 *
 * A LEAF module, like i18n.js: api.js and chat/client.js read the header from
 * here, and js/spaces.js (the switcher) imports api.js — anything imported
 * here would close that circle.
 *
 * Rules:
 * - Nothing changes unless the server says spaces are on (`GET /v1/spaces` →
 *   `enabled: true`) AND the person has more than one space. Otherwise the
 *   active space is the personal one and no request carries `X-Brain-Space`:
 *   the dashboard is byte-for-byte today's.
 * - The choice is per browser (localStorage `sb-space`), and a stored space the
 *   person no longer has falls back to Personal.
 * - `X-Brain-Space` is a SELECTOR the server verifies against the person's
 *   memberships (SPEC §50.1); nothing here grants anything.
 * - A tab that is not space-aware (Sistema: install and personal settings)
 *   suspends the header, so its calls stay personal — the administrator is an
 *   administrator only outside work spaces (SPEC §50.2).
 */

const KEY = 'sb-space';
const WORK_ID = /^ws_[0-9A-HJKMNP-TV-Z]{26}$/;
const PERSONAL_ID = /^personal:[a-z][a-z0-9_-]{0,63}$/;
const COLOR = /^#[0-9a-fA-F]{6}$/;

let list = [];          // the person's spaces, as GET /v1/spaces lists them
let enabled = false;
let active = null;      // the active WORK space, or null (= personal)
let suspended = false;

export const isWorkId = id => WORK_ID.test(String(id || ''));
export const isSpaceId = id => isWorkId(id) || PERSONAL_ID.test(String(id || ''));
/** A server colour, only when it is a plain #rrggbb (it goes into a style). */
export const safeColor = c => (COLOR.test(String(c || '')) ? String(c) : '');

/** Is the switcher shown? Spaces on, and more than one space. */
export function switcherVisible(d) {
  return !!(d && d.enabled === true && Array.isArray(d.spaces) && d.spaces.length > 1);
}

/**
 * Are there work spaces? Spaces on, and at least two spaces (personal + work).
 * Used to determine if the Progetti group should appear in Personal and if
 * projects are the entry point to work spaces (SPEC §95.7).
 */
export function hasWorkSpaces() {
  return enabled && list.length > 1 && list.some(s => s && s.kind === 'work');
}

/**
 * Which space is active, given the server's list, the stored choice and a
 * deep link (`?space=`). Returns a work space of the list, or null (Personal).
 * A link wins over the stored choice; neither may name a space not listed.
 */
export function pickActive(d, stored, link) {
  if (!switcherVisible(d)) return null;
  const byId = id => d.spaces.find(s => s && s.id === id && s.kind === 'work') || null;
  if (link && isSpaceId(link)) return isWorkId(link) ? byId(link) : null;
  return stored && isWorkId(stored) ? byId(stored) : null;
}

/** The link asked for a space the person does not have (or spaces are off). */
export function linkRefused(d, link) {
  if (!link || !isSpaceId(link)) return false;
  if (!isWorkId(link)) return false;
  return !pickActive(d, null, link);
}

export function readStored() {
  try { return localStorage.getItem(KEY) || ''; } catch { return ''; }
}

function writeStored(id) {
  try {
    if (id) localStorage.setItem(KEY, id); else localStorage.removeItem(KEY);
  } catch { /* private mode: the choice lasts the page */ }
}

/** Takes the server's answer and the chosen space (null = Personal). */
export function setSpaces(d, chosen) {
  list = Array.isArray(d && d.spaces) ? d.spaces.slice() : [];
  enabled = !!(d && d.enabled === true);
  active = chosen && chosen.kind === 'work' ? chosen : null;
  // Spaces off: the stored choice is kept (it comes back when they are on),
  // but nothing uses it. Spaces on: what is active is what is stored.
  if (switcherVisible(d)) writeStored(active ? active.id : '');
}

export function spaces() { return list; }
export function spacesEnabled() { return enabled; }
/** The active work space, or null when the person is in Personal. */
export function workSpace() { return active; }
export function personalSpace() { return list.find(s => s && s.kind === 'personal') || null; }

/** While on (a tab that is not space-aware), the header is not sent. */
export function suspendSpace(on) { suspended = !!on; }

/**
 * `{'X-Brain-Space': id}` while a work space is active, else `{}`.
 * `always`: also while suspended (the dock and the voice chat follow the
 * active space whatever tab is open).
 */
export function spaceHeaders({ always = false } = {}) {
  if (!active || (suspended && !always)) return {};
  return { 'X-Brain-Space': active.id };
}

/** For the WebSocket `hello` (a browser cannot set headers there). */
export function helloSpaceId() {
  return active && !suspended ? active.id : '';
}

/** The memory scope the data routes default to in the active work space. */
export function workScope() {
  return active && typeof active.scope_id === 'string' ? active.scope_id : '';
}
