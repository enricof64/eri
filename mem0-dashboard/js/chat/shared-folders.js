// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Shared chat folders in the web chat and the desktop app (docs/brain-assist/SPEC.md §805) — the pure
 * part: roles, who may do what, the sentence for a server error, the author of a message. No DOM here,
 * so that `node --test` covers it (tests/shared-folders.test.mjs); the DOM is in shared-folders-ui.js.
 * The desktop app (Tauri) loads this same page: one implementation for both.
 */

export const ROLES = ['writer', 'viewer'];

/** The folder's `sharing` object from `GET /v1/history/projects` (absent = private). */
export const isShared = project => !!(project && project.sharing && project.sharing.role);
export const isOwner = project => !project || !project.sharing || project.sharing.role === 'owner';

/** The chat folder of a work project (ERI Work project behind it): shared through the project's members. */
export const isWorkProject = project => !!(project && project.space_id && project.brain_project_id);

/**
 * «Share…»: a WORK project is shared with a person through the project's members (the server says who may manage
 * it: a non-manager gets the member list only); an own plain folder only when it is the owner's own and links no
 * document folder or default agent (the server refuses work-less system folders).
 */
export function canShare(project, enabled) {
  if (enabled && isWorkProject(project)) return !project.system;
  return !!enabled && !!project && !project.system && !project.managed && !project.space_id
    && (!project.sharing || project.sharing.role === 'owner')
    && !((project.knowledge_folders || []).length) && !project.default_agent_id;
}

/** Names for the «Shared with …» chip, from the member ids (`names` maps id -> display name). */
export function chipNames(project, names = {}) {
  if (!isShared(project)) return [];
  return (project.sharing.members || []).map(id => names[id] || id);
}

/** A chat started in a shared folder (`shared_folder` on the conversation). */
export const isSharedChat = conv => !!(conv && conv.shared_folder);

/** Display name of a message's sender: the object of a shared folder or WhatsApp, or a plain string. */
export function senderName(sender) {
  if (!sender) return '';
  if (typeof sender === 'string') return sender;
  return String(sender.name || sender.id || '');
}

/** May the person write in this folder/chat? A viewer reads only. */
export const canWrite = role => role === 'owner' || role === 'writer';

/** Room for one more person (the owner counts as a member). */
export function hasRoom(shares) {
  const open = (shares?.members || []).filter(m => m.status === 'active' || m.status === 'invited').length;
  return open + 1 < (shares?.limits?.max_members || 5);
}

/** i18n key of the sentence for a server error code of the sharing routes. */
export function errorKey(code) {
  switch (code) {
    case 'shared.no_common_scope': return 'tab.chat.shared.err.no_group';
    case 'shared.limit': return 'tab.chat.shared.err.full';
    case 'shared.folder_has_sources': return 'tab.chat.shared.err.has_sources';
    case 'shared.folder_not_shareable': return 'tab.chat.shared.err.not_shareable';
    case 'shared.invalid_user': return 'tab.chat.shared.err.invalid_user';
    case 'shared.already': return 'tab.chat.shared.err.already';
    case 'shared.move_in_refused': return 'tab.chat.shared.err.move_in';
    case 'shared.read_only_role': return 'tab.chat.shared.err.read_only';
    default: return 'tab.chat.shared.err.generic';
  }
}

const enc = encodeURIComponent;
export const sharesUrl = (folderId, userId) =>
  `/v1/history/projects/${enc(folderId)}/shares${userId ? '/' + enc(userId) : ''}`;
export const answerUrl = (folderId, verb) => `/v1/history/shared-invitations/${enc(folderId)}/${verb}`;
export const candidatesUrl = folderId => `/v1/history/projects/${enc(folderId)}/share-candidates`;

/** The invitee picker's search: the query matches the display name or the user name, any case, anywhere in them. */
export function matchPeople(people, query) {
  const q = String(query || '').trim().toLowerCase();
  const list = Array.isArray(people) ? people : [];
  if (!q) return list;
  return list.filter(p => String(p.name || '').toLowerCase().includes(q) || String(p.user_id || '').toLowerCase().includes(q));
}
