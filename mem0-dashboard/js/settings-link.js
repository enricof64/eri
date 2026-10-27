/**
 * Deep link to dashboard settings sections.
 * Pattern of js/github-return.js: parse URL params, store in sessionStorage, clean history.
 *
 * Handles /?settings=<section>&focus=<id> to open Impostazioni and scroll to a card.
 */

export const LINK_SECTIONS = ['collegamenti', 'connettori', 'modelli', 'sorgenti', 'spazi'];

const SECTION_KEY = 'sb-set-section';
const FOCUS_KEY = 'sb-set-focus';

/**
 * Parse /?settings=<section>&focus=<id> from search string.
 * @param {string} search - location.search
 * @returns {{section: string, focus?: string} | null}
 *          Only sections in LINK_SECTIONS; focus optional, max 80 chars
 */
export function parseSettingsLink(search) {
  const params = new URLSearchParams(search);
  const section = params.get('settings');

  if (!section || !LINK_SECTIONS.includes(section)) return null;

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
