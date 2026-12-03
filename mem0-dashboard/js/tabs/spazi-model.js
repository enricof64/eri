// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Sistema → Spazi (SPEC §56): pure logic of the page, no DOM, no fetch.
 * The rules themselves are the server's (SPEC §49, §55.7); these helpers only
 * decide what the page offers, so a control is not shown that would answer 403.
 */

export const WORK_ROLES = ['owner', 'admin', 'member'];
export const SKILL_SCOPES = ['personal', 'work', 'everywhere'];

/** Owners and admins manage members, projects and the space's tools. */
export const canManage = s => !!s && s.kind === 'work' && (s.role === 'owner' || s.role === 'admin');
export const isOwner = s => !!s && s.kind === 'work' && s.role === 'owner';

/** Roles the caller may give: only an owner names owners (SPEC §49.2). */
export function roleOptions(space) {
  if (isOwner(space)) return WORK_ROLES.slice();
  if (canManage(space)) return ['admin', 'member'];
  return [];
}

/** Work spaces first by name, Personal on top. */
export function sortSpaces(list) {
  const rank = s => (s && s.kind === 'personal' ? 0 : 1);
  return (list || []).slice().sort((a, b) => rank(a) - rank(b)
    || String(a.name || '').localeCompare(String(b.name || '')));
}

/**
 * The body of an invitation. `projects` only with `selected`; owners/admins
 * have ERI Code by role, so `code` is sent for members only.
 */
export function inviteBody({ userId, role, scope, projects, code, history }) {
  const body = { user_id: String(userId || '').trim(), role: WORK_ROLES.includes(role) ? role : 'member',
    project_scope: scope === 'selected' ? 'selected' : 'all' };
  if (body.project_scope === 'selected') body.projects = Array.from(new Set(projects || []));
  if (body.role === 'member' && code) body.code = true;
  if (history) body.share_history = true;        // SPEC §53.7: absent = only what comes after
  return body;
}

/** A valid invitation: a person, and at least one project when «selected». */
export function inviteValid(body) {
  if (!body.user_id) return false;
  return body.project_scope !== 'selected' || (body.projects || []).length > 0;
}

/**
 * The PATCH of a member: only what changed. `projects` is sent with
 * `selected` (and the server drops them when widening to `all`).
 */
export function memberPatch(before, after) {
  const out = {};
  if (after.role && after.role !== before.role) out.role = after.role;
  const scope = after.scope === 'selected' ? 'selected' : 'all';
  if (scope !== (before.project_scope || 'all')) out.project_scope = scope;
  if (scope === 'selected') {
    const a = Array.from(new Set(after.projects || [])).sort();
    const b = Object.keys(before.projects || {}).sort();
    if (out.project_scope || a.join(',') !== b.join(',')) out.projects = a;
  }
  const role = out.role || before.role;
  if (role === 'member' && typeof after.code === 'boolean' && after.code !== !!before.code) out.code = after.code;
  return out;
}

/**
 * The caller's saved forge connections that the space does not use yet
 * (a link shows the same provider and login; no id of the source is exposed).
 */
export function linkable(own, spaceConns) {
  const used = new Set((spaceConns || []).map(c => `${c.provider}:${c.login || ''}:${c.web_url || ''}`));
  return (own || []).filter(c => c && !used.has(`${c.provider}:${c.login || ''}:${c.web_url || ''}`));
}

/** Space names: trimmed, not empty, at most 80 characters. */
export function cleanName(v) {
  const s = String(v || '').replace(/\s+/g, ' ').trim();
  return s ? s.slice(0, 80) : '';
}
