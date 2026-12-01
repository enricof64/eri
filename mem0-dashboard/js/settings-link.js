// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Deep link to dashboard settings sections and studio tabs.
 * Pattern of js/github-return.js: parse URL params, store in sessionStorage, clean history.
 *
 * Handles /?settings=<section>&focus=<id> to open Impostazioni and scroll to a card.
 * Handles /?studio=<tab>&focus=<id> to open Studio on a specific tab with optional focus.
 */

import { ROUTES, KNOWN_IDS, resolveSettingsLink } from './settings-routes.js';
import { parseBoardLink, BOARD_TAB } from './work/handoff-chip-model.js';

export { parseBoardLink };

// Every id ever emitted is accepted (js/settings-routes.js): before this the list had six entries and the
// «edit on the web» links of ERI Brain to proattivo, mymodels, memaccess and app were dropped in silence.
export const LINK_SECTIONS = KNOWN_IDS;
export const SECTION_ALIASES = Object.fromEntries(
  Object.entries(ROUTES).filter(([id, r]) => r.legacy !== id).map(([id, r]) => [id, r.legacy]));

const SECTION_KEY = 'sb-set-section';
const FOCUS_KEY = 'sb-set-focus';

/**
 * Parse /?settings=<section>&focus=<id> from search string.
 * The role is not known at boot (it comes from /v1/me), so this maps only to the section the current strip
 * understands; a role-restricted section falls back inside the settings page.
 * @param {string} search - location.search
 * @returns {{section: string, focus?: string, notice?: string} | null}
 *          null only when the `settings` param is missing or the focus is longer than 80 chars;
 *          an unknown id resolves to the first section with `notice: 'unknown'`
 */
export function parseSettingsLink(search) {
  const params = new URLSearchParams(search);
  const raw = params.get('settings');
  if (!raw) return null;

  const focus = params.get('focus');
  if (focus && focus.length > 80) return null;
  const safeFocus = focus && focus.length > 0 ? focus : undefined;

  const r = resolveSettingsLink({ section: raw, focus: safeFocus });
  const out = { section: r.legacy };
  if (safeFocus) out.focus = safeFocus;
  if (r.notice) out.notice = r.notice;
  return out;
}

/**
 * Remove `settings` and `focus` params from href, keep the others and the hash.
 */
export function cleanSettingsLink(href) {
  const url = new URL(href);
  url.searchParams.delete('settings');
  url.searchParams.delete('focus');
  return url.toString();
}

/** Studio tabs mapping from URL param to internal sub view name. */
export const STUDIO_TABS = {
  agents: 'agents',
  catalog: 'presets',
  presets: 'presets',
  hub: 'presets',
  tools: 'sources',
  sources: 'sources',
  skills: 'skills',
  proposals: 'proposals',
  // SPEC §428: the Studio's own panels; a tab the server has off simply is not there
  roster: 'roster',
  notes: 'notes',
  triggers: 'triggers',
  board: 'board',
};

/**
 * Parse /?studio=<tab>&focus=<id> from search string.
 * @param {string} search - location.search
 * @returns {{sub: string, focus?: string} | null}
 *          Tab must be a key of STUDIO_TABS; focus optional, max 80 chars
 */
export function parseStudioLink(search) {
  const params = new URLSearchParams(search);
  const tab = params.get('studio');

  if (!tab || !Object.hasOwn(STUDIO_TABS, tab)) return null;

  const focus = params.get('focus');
  // Reject if focus exists but is too long
  if (focus && focus.length > 80) return null;
  // Only include focus in result if it's non-empty
  const safeFocus = focus && focus.length > 0 ? focus : undefined;

  const sub = STUDIO_TABS[tab];
  return safeFocus ? { sub, focus: safeFocus } : { sub };
}

/**
 * Remove `studio` and `focus` params from href, keep the others and the hash.
 */
export function cleanStudioLink(href) {
  const url = new URL(href);
  url.searchParams.delete('studio');
  url.searchParams.delete('focus');
  return url.toString();
}

/**
 * Parse studio link from location.search, store in session storage, clean history.
 * @returns {boolean} true if a studio link was found and processed
 */
export function takeStudioLink() {
  const link = parseStudioLink(location.search);
  if (!link) return false;

  try {
    sessionStorage.setItem('sb-studio-link', JSON.stringify(link));
  } catch {
    // Private window: ignore storage errors
  }

  history.replaceState(null, '', cleanStudioLink(location.href));
  return true;
}

/**
 * Read studio link from session storage, parse, and remove the item.
 * @returns {{sub: string, focus?: string} | null}
 */
export function readStudioLink() {
  try {
    const stored = sessionStorage.getItem('sb-studio-link');
    if (!stored) return null;
    sessionStorage.removeItem('sb-studio-link');
    return JSON.parse(stored);
  } catch {
    return null;
  }
}

/**
 * Parse settings link from location.search, store in session storage, clean history.
 * @returns {boolean} true if a settings link was found and processed
 */
export function takeSettingsLink() {
  const link = parseSettingsLink(location.search);
  if (!link) return false;

  try {
    localStorage.setItem(SECTION_KEY, link.section);
    if (link.focus) {
      sessionStorage.setItem(FOCUS_KEY, link.focus);
    }
    // Read by the settings page (never silent: «link not recognised»).
    if (link.notice) sessionStorage.setItem('sb-set-notice', link.notice);
  } catch {
    // Private window: ignore storage errors
  }

  history.replaceState(null, '', cleanSettingsLink(location.href));
  return true;
}

/**
 * Parse /?space=<ws>&board=<agent> (SPEC §434): the link of an agent's board, from the apps and from other pages.
 * The space is required (a board is per work space). Remembers it as the board to open, drops `board` from the
 * address (the `space` parameter is the space switcher's, it stays) and tells the caller to open that section.
 * @returns {boolean} true if a board link was found and processed
 */
export function takeBoardLink() {
  const link = parseBoardLink(location.search);
  if (!link) return false;
  try {
    localStorage.setItem('sb-agent-board', JSON.stringify(link));
    localStorage.setItem('sb-tab', BOARD_TAB);
  } catch {
    // Private window: the dashboard opens on its landing
  }
  const url = new URL(location.href);
  url.searchParams.delete('board');
  history.replaceState(null, '', url.toString());
  return true;
}
