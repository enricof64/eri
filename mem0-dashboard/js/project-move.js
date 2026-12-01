// SPDX-License-Identifier: AGPL-3.0-only
/**
 * «Sposta in…» — moving a project to another space (SPEC §57): pure logic,
 * no DOM, no fetch. The rules are the server's (an owner or admin of BOTH
 * spaces, fail-closed blockers); these helpers only decide what the dialog
 * offers and how it reads the dry run.
 */

const MOVERS = ['owner', 'admin'];

/** May the person move projects out of / into this space? Personal: its owner. */
export function canMoveIn(space) {
  if (!space) return false;
  if (space.kind === 'personal') return true;
  return space.kind === 'work' && MOVERS.includes(space.role) && space.project_scope !== 'selected';
}

/** The spaces a project of `sourceId` can be moved to: every other space the person administers. */
export function moveTargets(spaces, sourceId) {
  return (spaces || []).filter(s => s && s.id !== sourceId && canMoveIn(s));
}

/** «Sposta in…» is offered when the source is the person's to administer and there is somewhere to go. */
export function canMove(spaces, sourceId) {
  const src = (spaces || []).find(s => s && s.id === sourceId);
  return canMoveIn(src) && moveTargets(spaces, sourceId).length > 0;
}

/** The request body: a preview, or the confirmed run with the preview's plan id. */
export function moveBody({ target, dryRun = true, share = false, planId = '', closeIdle = false }) {
  const body = { target_space_id: String(target || ''), dry_run: !!dryRun, share_chats: !!share };
  if (!dryRun && planId) body.plan_id = String(planId);
  if (!dryRun && closeIdle) body.close_idle = true;
  return body;
}

/** The order the preview lists what moves; zero counts are left out. */
export const COUNT_KEYS = ['memories', 'journal', 'coding_journal', 'labels', 'chat_folders', 'chats',
  'code_sessions', 'artifacts', 'schedules', 'followups', 'repo_links', 'links', 'project_members',
  'agent_memory_sessions', 'left_behind'];

/**
 * [key, n] rows of the preview. `agent_memory_sessions` is null when
 * agentmemory is not reachable (not shown) and is never moved (its own label
 * says so); `left_behind` counts what stays (a household's or an agent's memories).
 */
export function countRows(preview) {
  const c = (preview && preview.counts) || {};
  return COUNT_KEYS.filter(k => Number.isFinite(c[k]) && c[k] > 0).map(k => [k, c[k]]);
}

export const BLOCKER_KEYS = ['foreign_content', 'code_open', 'running_turns', 'pending_approvals',
  'active_followups', 'running_schedules', 'busy_memory'];

export function blockerRows(preview) {
  const b = (preview && preview.blockers) || {};
  return BLOCKER_KEYS.filter(k => b[k] > 0).map(k => [k, b[k]]);
}

/** The private/shared choice matters only for personal chats going to a work space. */
export function asksShare(source, target) {
  return !!source && !!target && source.kind === 'personal' && target.kind === 'work';
}

/** The code-session statuses the preview may show (`tab.sistema.spazi.move.status.<key>`). */
export const STATUS_KEYS = ['idle', 'error', 'queued', 'running', 'waiting_approval', 'pending_approval'];

/** SPEC §129: the ERI Code sessions blocking the move, [] when none. */
export function codeOpenSessions(preview) {
  const s = preview && preview.code_open_sessions;
  return Array.isArray(s) ? s : [];
}

/** Statuses `close_idle` may close on the person's behalf: `idle` (nobody is
 * working in it) and `error` (stuck, not running). A `queued`/`running`/
 * `waiting_approval`/`pending_approval` session still has to be dealt with
 * by hand. */
export function allCloseable(sessions) {
  return sessions.length > 0 && sessions.every(s => s && s.closeable);
}

/** Error codes the dialog explains in the person's language (others: the server's message). */
export const ERROR_CODES = ['move.forbidden', 'move.in_progress', 'move.blocked', 'move.plan_changed',
  'move.same_space', 'project.slug_taken', 'project.key_taken', 'space.not_found', 'spaces.disabled'];

/** The suffix of an error's words (`tab.sistema.spazi.move.err.<suffix>`), '' for an unknown code. */
export function errorKey(code) {
  return ERROR_CODES.includes(code) ? code.replace('.', '_') : '';
}
