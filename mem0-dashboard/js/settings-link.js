/**
 * Deep link to dashboard settings sections and studio tabs.
 * Pattern of js/github-return.js: parse URL params, store in sessionStorage, clean history.
 *
 * Handles /?settings=<section>&focus=<id> to open Impostazioni and scroll to a card.
 * Handles /?studio=<tab>&focus=<id> to open Studio on a specific tab with optional focus.
 */

export const LINK_SECTIONS = ['collegamenti', 'servizi', 'connettori', 'modelli', 'sorgenti', 'spazi'];
export const SECTION_ALIASES = { connettori: 'servizi', sorgenti: 'servizi' };

const SECTION_KEY = 'sb-set-section';
const FOCUS_KEY = 'sb-set-focus';

/**
 * Parse /?settings=<section>&focus=<id> from search string.
 * @param {string} search - location.search
 * @returns {{section: string, focus?: string} | null}
 *          Only sections in LINK_SECTIONS (or aliased); focus optional, max 80 chars
 */
export function parseSettingsLink(search) {
  const params = new URLSearchParams(search);
  let section = params.get('settings');

  if (!section) return null;
  // Apply section alias if one exists
  section = Object.hasOwn(SECTION_ALIASES, section) ? SECTION_ALIASES[section] : section;
  if (!LINK_SECTIONS.includes(section)) return null;

  const focus = params.get('focus');
  // Reject if focus exists but is too long
  if (focus && focus.length > 80) return null;
  // Only include focus in result if it's non-empty
  const safeFocus = focus && focus.length > 0 ? focus : undefined;

  return safeFocus ? { section, focus: safeFocus } : { section };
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
  } catch {
    // Private window: ignore storage errors
  }

  history.replaceState(null, '', cleanSettingsLink(location.href));
  return true;
}
