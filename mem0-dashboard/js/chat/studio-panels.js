// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Agent Studio panel registry (docs/brain-assist/SPEC.md §423). A panel is an extra tab of the Studio that lives
 * in its own module: studio-ui.js keeps ONE place that asks this registry for tabs, bodies and clicks, so a new
 * panel (proposals, per-agent notes, autonomy…) adds one `registerPanel` call and touches nothing else.
 *
 * A panel is `{ id, labelKey, visible(), configure({assist, render, errorText}), load(), reset(),
 * html(), onClick(event) -> boolean, setCaps(caps) }`. Everything but `id`, `labelKey` and `html` is optional. A panel whose
 * `visible()` is false has no tab (feature flag off on the server): the Studio looks exactly as before.
 * `setCaps(autonomy)` receives the catalogue's flags; a panel never infers a flag by calling its own route.
 */
const PANELS = new Map();
/** Edit-screen sections (SPEC §425): `{ id, visible(), configure(c), setCaps(caps), html(agent, editable), mount(el, agent, editable) }`.
 * A section lives INSIDE an agent's edit screen (the alarm clock and limits), not in a tab. */
const SECTIONS = new Map();
const everyone = () => [...PANELS.values(), ...SECTIONS.values()];

/** Registers (or replaces) a panel. Returns it. */
export function registerPanel(panel) {
  if (!panel || !/^[a-z][a-z0-9-]{1,23}$/.test(panel.id || '') || typeof panel.html !== 'function') {
    throw new Error('studio panel: an id (a-z, 0-9, -) and html() are required');
  }
  PANELS.set(panel.id, panel);
  return panel;
}

export const getPanel = id => PANELS.get(id) || null;
export const isPanel = id => PANELS.has(id);
/** The panels that currently show a tab, in registration order. */
export const visiblePanels = () => [...PANELS.values()].filter(p => !p.visible || p.visible());

export function configureAll(c) { for (const p of everyone()) if (p.configure) p.configure(c); }
export function resetAll() { for (const p of everyone()) if (p.reset) p.reset(); }
/** Hands every panel the server's capability block (`autonomy` of GET /v1/agents/tools): flags come from the
 * server, never from probing a route. Never throws. */
export async function setCapsAll(caps) {
  await Promise.all(everyone().map(async p => { try { if (p.setCaps) await p.setCaps(caps || {}); } catch (_) { /* stays hidden */ } }));
}
/** Lets the panel of `sub` handle a click; true when it did. */
export function onClick(sub, e) { const p = PANELS.get(sub); return !!(p && p.onClick && p.onClick(e)); }

/** Registers an edit-screen section (replaces one with the same id). */
export function registerSection(sec) {
  if (!sec || !/^[a-z][a-z0-9-]{1,23}$/.test(sec.id || '') || typeof sec.html !== 'function') {
    throw new Error('studio section: an id (a-z, 0-9, -) and html() are required');
  }
  SECTIONS.set(sec.id, sec);
  return sec;
}
/** Section ids are `[a-z0-9-]` (checked at registration), so this only restates it for the linter. */
const escSec = id => String(id).replace(/[^a-z0-9-]/g, '');
const shown = sec => !sec.visible || sec.visible();
/** True when at least one edit-screen section is on for this server. */
export const hasSections = () => [...SECTIONS.values()].some(shown);
/** The markup of every visible section for a SAVED agent (nothing for a new one: it has no id yet). */
export function sectionsHtml(agent, editable) {
  if (!agent || !agent.id) return '';
  return [...SECTIONS.values()].filter(shown).map(sec => `<div class="st-section" data-st-section="${String(escSec(sec.id))}">`
    + sec.html(agent, editable) + '</div>').join('');
}
/** After the builder was drawn: lets each visible section wire itself to its element. */
export function mountSections(root, agent, editable) {
  if (!root || !agent || !agent.id) return;
  for (const sec of SECTIONS.values()) {
    if (!shown(sec) || !sec.mount) continue;
    const el = root.querySelector(`[data-st-section="${escSec(sec.id)}"]`);
    if (el) sec.mount(el, agent, editable);
  }
}
