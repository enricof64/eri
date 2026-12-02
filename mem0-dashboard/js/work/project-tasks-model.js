// SPDX-License-Identifier: AGPL-3.0-only
// Pure rules of the project page's «Tasks» card (no DOM, no network): js/work/project-tasks.js draws and calls.
const enc = encodeURIComponent;

/** The caller's open tasks of ONE project (`GET /v1/items`; tasks are personal, the server reads only the caller's store). */
export const listQuery = (pid, user) => `type=task&project=${enc(pid)}&status=open&user_id=${enc(user || '')}`;

/** The 6-hex ref the native task route takes: the item says it, else it is the id after `task:`. */
export const refOf = item => String((item && item.ref) || String((item && item.id) || '').replace(/^task:/, ''));

/** The day of a due value (a date or a date-time), or ''. */
export const dueDay = item => (item && item.due ? String(item.due).slice(0, 10) : '');

/** Only task rows: a `type=task` query never returns tickets, but a sloppy proxy must not make a ticket tickable here. */
export const tasksOnly = items => (items || []).filter(i => i && i.type === 'task');
