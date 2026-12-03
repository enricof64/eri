// SPDX-License-Identifier: AGPL-3.0-only
/** The theme's colours for the Live Brain layer, read from the CSS tokens (no colour literal in JS). Shared by the Graph overlay and the Home card. */
export function readPalette(el) {
  const cs = getComputedStyle(el);
  const v = (name, fb) => cs.getPropertyValue(name).trim() || fb;
  const text = cs.color;
  return {
    mem: v('--aqua', text), tool: v('--amber', text), agent: v('--lilac', text), bad: v('--rose', text),
    ok: v('--green', text), text: v('--t1', text), dim: v('--t3', text), line: v('--line2', text),
    node: v('--t3', text),
  };
}
export const reducedMotion = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
