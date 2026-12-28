// SPDX-License-Identifier: MPL-2.0
/**
 * Pure helpers of Impostazioni → Collegamenti → «Accessi salvati del browser» (GET /v1/browser/logins, DELETE
 * /v1/browser/logins/{site}): the sites where ERI's browser keeps you signed in. Only site names and dates; the
 * cookies never reach the page. No DOM, no network.
 */

/** A host name as the server accepts it for a path (browser/state.py SITE_RX, at most 253 characters). */
const SITE = /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/;
export const isSite = s => typeof s === 'string' && s.length <= 253 && SITE.test(s);

/** The answer made safe to draw: valid sites only, most recently saved first, dates in ms or null. */
export function normalizeLogins(data) {
  const d = data && typeof data === 'object' ? data : {};
  const rows = (Array.isArray(d.results) ? d.results : [])
    .filter(x => x && isSite(x.site))
    .map(x => ({ site: x.site, savedAt: Number.isFinite(x.saved_at) && x.saved_at > 0 ? x.saved_at * 1000 : null }))
    .sort((a, b) => (b.savedAt || 0) - (a.savedAt || 0) || a.site.localeCompare(b.site));
  return { enabled: d.enabled !== false, rows };
}
