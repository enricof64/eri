// SPDX-License-Identifier: AGPL-3.0-only
/**
 * A Material Symbols Rounded icon (the self-hosted subset, css/fonts.css).
 *
 * A leaf module with no imports, so the pure modules and node tests can use
 * it; js/ui.js re-exports it. Decorative: aria-hidden, so the control that
 * carries it needs its own label. `name` must be listed in
 * fonts/material-symbols.txt (tests/icons.test.mjs checks every literal
 * `icon('…')`); anything that is not a plain icon name becomes «help».
 */
const esc = s => String(s).replace(/[&<>"']/g, c =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

export function icon(name, { fill = false, size = 0, cls = '' } = {}) {
  const n = /^[a-z0-9_]+$/.test(String(name)) ? String(name) : 'help';
  const px = Number(size) > 0 ? Number(size) : 0;
  const style = px ? ` style="font-size:${px}px"` : '';
  return `<span class="ms${fill ? ' ms--fill' : ''}${cls ? ` ${esc(cls)}` : ''}" aria-hidden="true"${style}>${n}</span>`;
}
