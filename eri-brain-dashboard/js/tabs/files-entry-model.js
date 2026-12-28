// SPDX-License-Identifier: MPL-2.0
/**
 * The «File» section of the dashboard menu, pure part (no DOM, no fetch, so `node --test` covers it).
 * ERI Files has a page of its own (files.html); the section is the door to it, with what the server says about the spaces.
 */

/** Same-origin address of the Files page (the nginx short address `/files` redirects to it too). */
export const FILES_PAGE = 'files.html';

/** The probe: the spaces the signed-in person can see. */
export const SPACES_URL = '/files-api/v1/files/spaces';

/**
 * What the section shows, from the HTTP status and the body of the spaces call.
 * 'ready' (with the space names), 'empty' (the server answers but the person has no space), 'denied' (401/403: not signed in for Files),
 * 'unavailable' (anything else: no Files server on this install, or it is down).
 */
export function entryState(status, body) {
  if (status === 401 || status === 403) return { kind: 'denied', names: [] };
  if (status !== 200) return { kind: 'unavailable', names: [] };
  const list = Array.isArray(body?.spaces) ? body.spaces : [];
  const names = list.map(s => (s && typeof s.name === 'string' ? s.name : '')).filter(Boolean);
  return names.length ? { kind: 'ready', names } : { kind: 'empty', names: [] };
}
