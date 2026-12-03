// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The chat in a work space (SPEC §54.2–§54.3, §56): pure helpers, no DOM.
 *
 * - Every work chat lives in a project (owner decision 3): «+ Nuova chat» asks
 *   for the project, the last one used pre-selected; «Senza progetto» exists
 *   but is not encouraged (the server flags such a chat `needs_project`).
 * - A project chat is shared with the project by default; «Privata» keeps it
 *   to its author (owner decision 9).
 * - A project's chat folder is created on first use: in a work space a folder
 *   belongs to a project (`brain_project_id`), at most one per project.
 */

export const VISIBILITIES = ['project', 'private'];

/**
 * The projects a new work chat can go in: the space's projects (mem0-api,
 * `GET /v1/spaces/{id}/projects`) joined with the chat folders already made
 * for them (`GET /v1/history/projects`, `brain_project_id`). Archived
 * projects are left out. Sorted by name.
 */
export function projectChoices(spaceProjects, folders) {
  const byBrain = new Map();
  for (const f of folders || []) {
    if (f && f.brain_project_id && !f.archived) byBrain.set(f.brain_project_id, f);
  }
  return (spaceProjects || [])
    .filter(p => p && p.id && p.status !== 'archived')
    .map(p => ({ id: p.id, name: p.name || p.slug || p.id, slug: p.slug || '',
                 folderId: byBrain.has(p.id) ? byBrain.get(p.id).id : null }))
    .sort((a, b) => a.name.localeCompare(b.name));
}

/** The pre-selected project: the last one used in this space, if still there. */
export function preselect(choices, lastId) {
  if (lastId && choices.some(c => c.id === lastId)) return lastId;
  return choices.length ? choices[0].id : '';
}

export const lastProjectKey = spaceId => `sb-chat-lastproj:${spaceId}`;

/** `visibility` is sent only for work chats, and only with a valid value. */
export function withVisibility(body, inWork, visibility) {
  if (!inWork || !VISIBILITIES.includes(visibility)) return body;
  return { ...body, visibility };
}

/**
 * What a conversation row shows in a work space: the project label (the
 * «Recenti» chip, SPEC §54.2), the «needs a project» hint, «private».
 * A personal row has none of these fields: nothing is shown.
 */
export function everywherePath({ archived = false, limit = 50, category = '', before = null, agents = [] } = {}) {
  const e = new URLSearchParams({ archived: String(!!archived), limit: String(limit) });
  if (category) e.set('category', category);
  if (agents && agents.length) e.set('agent', agents.join(','));   // SPEC §432
  if (before) e.set('before', String(before));
  return `/v1/history/spaces/conversations?${e}`;
}

export function convSpaceMeta(c) {
  if (!c || !c.space_id) return null;
  return {
    project: (c.project && c.project.name) || '',
    needsProject: c.needs_project === true,
    private: c.visibility === 'private',
    canManage: c.can_manage === true,
  };
}

/**
 * Show space labels only when there are 2+ work spaces. Count distinct non-empty
 * space_id values starting with 'ws_' in the projects array.
 * @param {Array} projects - array of chat folders/projects, each may have `space_id`
 * @returns {boolean} true only when 2+ distinct workspaces exist
 */
export function spaceLabelsShown(projects) {
  if (!Array.isArray(projects)) return false;
  const spaces = new Set();
  for (const p of projects) {
    if (p?.space_id && typeof p.space_id === 'string' && p.space_id.startsWith('ws_')) {
      spaces.add(p.space_id);
    }
  }
  return spaces.size >= 2;
}

/**
 * «Lavoro · Acme Care»: the composer's placeholder names the world (§7.1).
 * @param {string} spaceName - name of the work space
 * @param {string} projectName - name of the project
 * @param {boolean} [showSpace=true] - if false, return only the project name
 * @returns {string} formatted label
 */
export function spaceLabel(spaceName, projectName, showSpace = true) {
  if (!showSpace) return projectName || '';
  return [spaceName, projectName].filter(Boolean).join(' · ');
}

/**
 * The chat's Projects list is ONE list (SPEC §290), as on the phone: with a work space the folders of every
 * space come from `/v1/history/spaces/projects` (no space header, whatever the lens or the open view);
 * otherwise the personal list. There is no mode that changes it (SPEC §834).
 */
export function projectsListPath(hasWork, scope = 'all') {
  return hasWork ? '/v1/history/spaces/projects?archived=false'
    : `/v1/history/projects?scope=${encodeURIComponent(scope)}&archived=false`;
}

/** The work space a project row belongs to ('' = personal): drives the quiet «Work» marker. */
export function projectSpaceId(p) {
  return (p && ((p.space && p.space.id) || p.space_id)) || '';
}
