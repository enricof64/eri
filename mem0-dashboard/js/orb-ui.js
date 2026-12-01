// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The ERI orb in markup, and ERI's state on every «live» orb.
 *
 * A leaf module (no imports): `<eri-orb>` itself is registered by js/orb.js,
 * which app.js imports once; this file only writes the tag. The placements and
 * sizes are DESIGN.md §3.
 *
 * Live orbs (`live: true`: the brand, the ERI button, the mobile header and
 * bar, the dock header) follow what ERI is doing — `setEriMode('thinking')`
 * while a turn runs, `'speaking'` while the answer streams, `'idle'` after.
 */
const MODES = new Set(['idle', 'listening', 'thinking', 'speaking', 'error']);
let current = 'idle';

export const eriMode = () => current;

export function setEriMode(mode) {
  current = MODES.has(mode) ? mode : 'idle';
  if (typeof document === 'undefined') return;
  document.querySelectorAll('eri-orb[data-live]').forEach(o => o.setAttribute('mode', current));
}

/** `<eri-orb>` markup. Decorative (aria-hidden): label the control around it. */
export function orb(size, { mode = '', nohalo = false, core = 0, interactive = false, rings = false,
  bias = '', live = false } = {}) {
  const px = Math.max(8, Math.min(400, Math.round(Number(size) || 44)));
  // Every value is a number or one of a fixed set, never caller text.
  const attrs = ['size="' + px + '"', 'mode="' + (live ? current : (MODES.has(mode) ? mode : 'idle')) + '"'];
  if (nohalo) attrs.push('nohalo');
  if (Number(core) > 0 && Number(core) <= 1) attrs.push('core="' + Number(core) + '"');
  if (interactive) attrs.push('interactive');
  if (rings) attrs.push('rings');
  if (['amber', 'lilac', 'aqua'].includes(bias)) attrs.push('bias="' + bias + '"');
  if (live) attrs.push('data-live');
  return '<eri-orb ' + attrs.join(' ') + ' aria-hidden="true"></eri-orb>';
}
