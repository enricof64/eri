// SPDX-License-Identifier: MPL-2.0
/**
 * Which optional modules this install has (`GET /v1/capabilities`, SPEC §950), and the ONE rule that turns it into
 * what the shell shows. Pure, no DOM, no imports: tests/capabilities.test.mjs pins it.
 *
 * An item (a tab, a settings card, a welcome row) may carry `needs: ['finance']`. The rule:
 *   - the capabilities are unknown (`modules` is null: an older server, a failed request) -> nothing is hidden by this
 *     rule, exactly the shell as it was;
 *   - a module the server says is OFF (`false`) hides every item that needs it;
 *   - a module the server does not mention (an older API that predates it) does not hide anything.
 * Items that are OFFERED only when a module is on (`optional: true`: «Serve a te», Crews, Posta) need the module
 * to be explicitly `true`: until the server says so they are not listed.
 */

/** The category list when the server does not say (older API): the generic buckets of `ERI_CATEGORIES`' default. */
export const DEFAULT_CATEGORIES = ['personal', 'work', 'health', 'finance', 'travel'];

/** A decoded `/v1/capabilities` body -> `{modules, categories, addons}`, or null when it is not one. */
export function normalize(raw) {
  if (!raw || typeof raw !== 'object' || !raw.modules || typeof raw.modules !== 'object') return null;
  const modules = {};
  for (const [k, v] of Object.entries(raw.modules)) if (typeof v === 'boolean') modules[k] = v;
  const cats = Array.isArray(raw.categories) ? raw.categories.filter(c => typeof c === 'string' && c) : [];
  return {
    modules,
    categories: cats.length ? cats : DEFAULT_CATEGORIES.slice(),
    addons: Array.isArray(raw.addons) ? raw.addons.filter(a => a && typeof a === 'object') : [],
  };
}

/** Is `item` listed for this `modules` map? (`modules` null/undefined = unknown = listed, unless `optional`.) */
export function needsOk(item, modules) {
  const needs = Array.isArray(item && item.needs) ? item.needs : [];
  if (!needs.length) return true;
  if (!modules) return !(item.optional);
  return needs.every(n => (item.optional ? modules[n] === true : modules[n] !== false));
}

/** `items` without the ones whose modules are off. The same array when nothing is filtered (all-present = unchanged). */
export function filterNeeds(items, modules) {
  if (!modules) return items;
  const out = items.filter(x => needsOk(x, modules));
  return out.length === items.length ? items : out;
}

/** Nav groups: every group filtered; a group left empty disappears. Same array when nothing changes. */
export function filterGroups(groups, modules) {
  if (!modules) return groups;
  let changed = false;
  const out = [];
  for (const g of groups) {
    const items = filterNeeds(g.items, modules);
    if (items !== g.items) changed = true;
    if (items.length) out.push(items === g.items ? g : { ...g, items });
    else changed = true;
  }
  return changed ? out : groups;
}

/** The category list a writer is offered, never empty. */
export const categoryList = state => (state && state.categories && state.categories.length ? state.categories : DEFAULT_CATEGORIES);
