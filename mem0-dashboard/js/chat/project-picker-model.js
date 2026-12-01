// SPDX-License-Identifier: AGPL-3.0-only
// «Add to project» (chat menu → Move to project): which folders a chat may be filed in, the search and the date under
// each name. Pure (no DOM, no i18n import) so node:test can run it. The Kotlin twin is `ProjectPickerRules` +
// `ChatSpaceRules.movableFor` (core/chatui).

/** The chat's space id, '' for a personal one. */
const spaceOf = x => String((x && x.space_id) || (x && x.space && x.space.id) || '');

/** The space a project row belongs to ('' = personal), from `space_id` or the nested `space`. */
export const projectSpace = p => spaceOf(p);

/**
 * Folders `conv` can be filed in: any space the person belongs to (a chat moves across spaces by being filed).
 * Not the system ones, not archived; a personal folder only when it is the person's own (`me`).
 */
export function movableProjects(projects, conv, me) {
  if (!conv) return [];
  return (projects || []).filter(p => p && !p.system && !p.archived
    && (spaceOf(p) !== '' || !me || p.owner === me));
}

/**
 * Movable folders grouped by space: Personal first, then the work spaces in the order of `spaces` (the spaces API
 * list), the unknown ones last. Empty groups are left out. `name` of a work group: the space's own name.
 * @returns {{id:string, kind:'personal'|'work', name:string, projects:object[]}[]}
 */
export function groupProjects(projects, spaces) {
  const names = new Map();
  const order = [];
  for (const s of spaces || []) {
    if (s && s.kind === 'work' && s.id) { names.set(s.id, s.name || ''); order.push(s.id); }
  }
  const by = new Map();
  for (const p of projects || []) {
    const id = spaceOf(p);
    if (!by.has(id)) by.set(id, []);
    by.get(id).push(p);
    if (id && !names.has(id)) names.set(id, (p.space && p.space.name) || '');
    if (id && !order.includes(id)) order.push(id);
  }
  const out = [];
  if (by.has('')) out.push({ id: '', kind: 'personal', name: '', projects: by.get('') });
  for (const id of order) if (by.has(id)) out.push({ id, kind: 'work', name: names.get(id) || '', projects: by.get(id) });
  return out;
}

/** Groups after a search: only the rows that match, and only the groups that still have rows. */
export function filterGroups(groups, query) {
  return (groups || [])
    .map(g => ({ ...g, projects: filterProjects(g.projects, query) }))
    .filter(g => g.projects.length > 0);
}

/**
 * Does moving a chat from `fromSpaceId` to `toSpaceId` ('' = Personal) need a «Move?» confirmation?
 * Only across spaces, and only when someone else is involved: the chat is visible to others of its work space
 * (`sourceShared`), or the destination has other members than the person. `destOtherMembers` unknown
 * (null/undefined/NaN) fails safe: ask.
 */
export function moveNeedsConfirmation({ fromSpaceId, toSpaceId, destOtherMembers, sourceShared } = {}) {
  const from = String(fromSpaceId || ''), to = String(toSpaceId || '');
  if (from === to) return false;
  if (sourceShared && from) return true;
  if (!to) return false;                       // into Personal: nobody else there
  const n = Number(destOtherMembers);
  return destOtherMembers == null || !Number.isFinite(n) || n > 0;
}

/** Which sentence the confirmation shows: 'leave' (no longer visible to the old space) wins over 'enter'; null = none. */
export function confirmationKind(args) {
  if (!moveNeedsConfirmation(args)) return null;
  return args.sourceShared && String(args.fromSpaceId || '') ? 'leave' : 'enter';
}

/** Other people in a `GET /v1/spaces/{id}/members` list (the person excluded); null when the list is unknown. */
export function otherMembers(members, me) {
  if (!Array.isArray(members)) return null;
  return members.filter(m => m && m.user_id && m.user_id !== me).length;
}

/** The chat is visible to others of its work space (a Personal chat never is). */
export function isSourceShared(conv) {
  return !!(conv && (conv.space_id || (conv.space && conv.space.id)) && conv.visibility !== 'private');
}

/**
 * What to remember to undo a move: the chat's project BEFORE it (null = none: the server then takes a moved chat
 * back to its origin space) and the space the chat is in AFTER it (the header of the undo call).
 */
export function undoRecord(before, after) {
  return { convId: before && before.id, projectId: (before && before.project_id) || null, spaceId: spaceOf(after) };
}

/** The toast key and variables of a successful move. */
export function movedToast(projectId, projectName) {
  return projectId ? { key: 'tab.chat.move_picker.moved', vars: { project: projectName || '' } }
    : { key: 'tab.chat.move_picker.unfiled', vars: {} };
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

/** «No project» first, and only when the chat is in one or was moved across spaces (taking it out, or back home). */
export function showNone(conv, query) {
  return !!(conv && (conv.project_id || (conv.origin && typeof conv.origin === 'object'))) && !String(query || '').trim();
}
