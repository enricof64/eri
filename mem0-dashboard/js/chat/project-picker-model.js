// SPDX-License-Identifier: AGPL-3.0-only
// «Add to project» (chat menu → Move to project): which folders a chat may be filed in, the search and the date under
// each name. Pure (no DOM, no i18n import) so node:test can run it. The Kotlin twin is `ProjectPickerRules` +
// `ChatSpaceRules.movableFor` (core/chatui).

/** The chat's space id, '' for a personal one. */
const spaceOf = x => String((x && x.space_id) || (x && x.space && x.space.id) || '');

/**
 * Folders `conv` can be moved to: not the system ones, not archived, of the chat's owner and of the chat's OWN space
 * (a chat never changes space by being filed: the server answers `history.project_other_space`).
 */
export function movableProjects(projects, conv) {
  if (!conv) return [];
  return (projects || []).filter(p => p && !p.system && !p.archived && p.owner === conv.owner && spaceOf(p) === spaceOf(conv));
}

/** Rows after a search (name or description, case-insensitive); a blank query keeps all, order kept. */
export function filterProjects(projects, query) {
  const q = String(query || '').trim().toLowerCase();
  if (!q) return projects || [];
  return (projects || []).filter(p => String(p.name || '').toLowerCase().includes(q)
    || String(p.description || '').toLowerCase().includes(q));
}

/** «2 nov 2026» from `updated_at` (epoch seconds), in `locale`; '' when unknown. */
export function dateLabel(updatedAt, locale) {
  const s = Number(updatedAt);
  if (!Number.isFinite(s) || s <= 0) return '';
  try {
    return new Intl.DateTimeFormat(locale || undefined, { day: 'numeric', month: 'short', year: 'numeric' }).format(new Date(s * 1000));
  } catch { return ''; }
}

/** «No project» first, and only when the chat is in one (taking it out is the only move to nothing). */
export function showNone(conv, query) {
  return !!(conv && conv.project_id) && !String(query || '').trim();
}
