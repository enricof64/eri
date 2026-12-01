// SPDX-License-Identifier: AGPL-3.0-only
/**
 * ERI's browser in the chat (SPEC §157.6): pure helpers, no DOM.
 * Tested in node (mem0-dashboard/tests/browser.test.mjs).
 *
 * The page the browser shows is 1280×800 (the server's viewport): a click on
 * the live picture is scaled back to those coordinates before it is sent.
 */

export const SID = /^[0-9a-f]{32}$/;
export const VIEWPORT = { w: 1280, h: 800 };
// Keys the live view may send (the server accepts the same list)
export const KEYS = ['Enter', 'Tab', 'Escape', 'Backspace', 'ArrowUp', 'ArrowDown', 'PageUp', 'PageDown'];

/** Only what the chip needs, with safe types (null for anything malformed). */
export function cleanSession(s) {
  if (!s || typeof s !== 'object' || !SID.test(String(s.id || s.session || ''))) return null;
  return {
    id: String(s.id || s.session),
    url: typeof s.url === 'string' ? s.url.slice(0, 300) : '',
    title: typeof s.title === 'string' ? s.title.slice(0, 150) : '',
    steps: Number(s.steps) || 0,
  };
}

/** Path of the live picture; `ts` defeats any cache between two frames. */
export function screenPath(id, ts) {
  return SID.test(String(id)) ? `/v1/browser/sessions/${id}/screen?t=${Number(ts) || 0}` : '';
}

/** A click at (clientX, clientY) on a picture drawn in `rect` → page coordinates. */
export function pointFor(clientX, clientY, rect, vp = VIEWPORT) {
  if (!rect || !(rect.width > 0) || !(rect.height > 0)) return null;
  const x = Math.round(((clientX - rect.left) / rect.width) * vp.w);
  const y = Math.round(((clientY - rect.top) / rect.height) * vp.h);
  return { x: Math.max(0, Math.min(vp.w - 1, x)), y: Math.max(0, Math.min(vp.h - 1, y)) };
}

/** The site a saved login belongs to: the host without `www.` (as the server). */
export function siteOf(url) {
  try {
    const h = new URL(String(url)).hostname.toLowerCase();
    return h.startsWith('www.') ? h.slice(4) : h;
  } catch { return ''; }
}

/** A short host for the chip («shop.example»), never the full URL with its query. */
export function hostOf(url) {
  try { return new URL(String(url)).host; } catch { return ''; }
}
