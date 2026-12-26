// SPDX-License-Identifier: MPL-2.0
/**
 * The wiki "Share" sheet, pure part (SPEC 1001.8, slice W3). No DOM, no fetch: the view (`share.js`) calls these.
 * The server writes the sentence as a key plus parameters; this file turns them into catalogue keys. No jargon on
 * screen: never "grant", "ACL" or "scope".
 */

export const UNDO_MS = 30000;
export const ROLES = ['read', 'write'];
export const MEMBER_RE = /^[a-z][a-z0-9_-]{1,30}$/;

const SENTENCE = {
  'wiki.share.vault': 'nwiki.share_vault',
  'wiki.share.only_you': 'nwiki.share_only_you',
  'wiki.share.people': 'nwiki.share_people',
  'wiki.share.project': 'nwiki.share_project',
  'wiki.share.preview_add': 'nwiki.share_preview_add',
  'wiki.share.preview_remove': 'nwiki.share_preview_remove',
};

/** `{key, params}` of the server -> `{key, params}` of the catalogue (a list of names becomes a text). */
export function sentenceOf(s, join = (a) => a.join(', ')) {
  const p = { ...(s && s.params) };
  if (Array.isArray(p.names)) p.names = join(p.names);
  let key = SENTENCE[s && s.key] || '';
  if (key === 'nwiki.share_preview_add') key += p.role === 'write' ? '_write' : '_read';
  return { key, params: p };
}

/** One line per person: the role in words and where it comes from. */
export function rowOf(p) {
  const via = { project: 'nwiki.share_via_project', folder: 'nwiki.share_via_folder', space: 'nwiki.share_via_space' }[p.via] || '';
  return { member: p.member, roleKey: p.role === 'write' ? 'nwiki.share_role_write' : 'nwiki.share_role_read',
    viaKey: via, viaName: p.from || '', removable: p.via === 'direct' };
}

/** What the sheet offers: nothing for a wiki outside Files, nothing to change for a project wiki or a non-owner. */
export function mode(view) {
  if (!view || view.store !== 'files') return 'unavailable';
  if (view.managed_by_project) return 'project';
  return view.can_manage ? 'manage' : 'readonly';
}

export function validMember(m) { return MEMBER_RE.test(String(m || '').trim().toLowerCase()); }

export function doneKey(action, role) {
  return action === 'remove' ? 'nwiki.share_done_remove' : role === 'write' ? 'nwiki.share_done_write' : 'nwiki.share_done_read';
}

/** The inverse of a change, for the 30 s "Undo": adding undoes by removing; removing by adding back the old role. */
export function inverse(action, member, role, previous) {
  if (action === 'add') return previous ? { action: 'add', member, role: previous } : { action: 'remove', member };
  return previous ? { action: 'add', member, role: previous } : null;
}

export function errorKey(code) {
  return {
    'wiki.share_not_owner': 'nwiki.share_err_not_owner', 'wiki.bad_member': 'nwiki.share_err_bad_member',
    'wiki.not_in_files': 'nwiki.share_err_not_in_files', 'wiki.share_managed': 'nwiki.share_managed',
    'wiki.not_found': 'nwiki.err_not_found',
  }[code] || 'nwiki.share_err_generic';
}
