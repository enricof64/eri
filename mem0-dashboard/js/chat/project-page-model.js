// SPDX-License-Identifier: AGPL-3.0-only
// Pure rules of the project page (js/chat/project-page.js), testable without a DOM.

/** Max length of a project's instructions: mem0-api rejects more. */
export const INSTRUCTIONS_MAX = 8000;

/** The slug a memory's `project` field may hold for a project named [name]. */
export const slugOf = name => String(name || '').trim().toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');

/** The memories filed under project [p]: `metadata.project` is its id, its Brain project id or its name's slug. */
export function memoriesOf(p, list) {
  const keys = [p.id, p.brain_project_id, slugOf(p.name)].filter(Boolean).map(k => String(k).toLowerCase());
  return (list || []).filter(m => keys.includes(String(m?.metadata?.project || '').toLowerCase()));
}


/** The projects matching [query] (name or description, case-insensitive); a blank query keeps all. */
export function filterProjects(list, query) {
  const q = String(query || '').trim().toLowerCase();
  if (!q) return list || [];
  return (list || []).filter(p => String(p.name || '').toLowerCase().includes(q)
    || String(p.description || '').toLowerCase().includes(q));
}

/** `{ pinned, rest }`: the person's pinned projects first, the others after, each in the given order. */
export function splitPinned(list) {
  return { pinned: (list || []).filter(p => p.pinned), rest: (list || []).filter(p => !p.pinned) };
}
