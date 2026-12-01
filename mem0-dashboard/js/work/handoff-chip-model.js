// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Hand-off chip and board links (SPEC §434) — pure functions, no imports, no DOM. Tested in
 * tests/handoff-chip.test.mjs. The chip tells, on a Work ticket row, which agent the ticket was handed to (the W7
 * hand-off record, §427); tapping it opens THAT agent's board («Lavagna agente»). The record is the server's:
 * nothing here decides a status, and a ticket without a record has no chip at all.
 */

/** The dashboard section of the board. */
export const BOARD_TAB = 'lavagna-agente';
export const STATUSES = ['queued', 'running', 'blocked', 'done', 'failed'];
export const TONES = { queued: 'ink', running: 'aqua', blocked: 'rose', failed: 'rose', done: 'lilac' }   // the .sbadge tones;
const LIVE = ['queued', 'running', 'blocked'];
const ID = /^[A-Za-z0-9_-]{1,64}$/;

/** The server's switch: `autonomy.handoff_record` of `GET /v1/agents/tools` (a client never probes a route). */
export const chipsOn = caps => !!(caps && caps.handoff_record);

/** The hand-off a row shows: a live one first (newest), else the newest finished one; cancelled ones never. */
export function pick(rows) {
  const ok = (Array.isArray(rows) ? rows : []).filter(r => r && r.assignee && r.status !== 'cancelled');
  if (!ok.length) return null;
  const live = ok.filter(r => LIVE.includes(r.status));
  const at = r => String(r.updated_at || r.created_at || '');
  return (live.length ? live : ok).reduce((a, b) => (at(b) > at(a) ? b : a));
}

/** `GET …/assignments` rows → ticket id → the hand-off to show. */
export function indexByTicket(rows) {
  const by = {};
  for (const r of Array.isArray(rows) ? rows : []) {
    if (r && r.ticket_id) (by[r.ticket_id] = by[r.ticket_id] || []).push(r);
  }
  return Object.fromEntries(Object.entries(by).map(([k, v]) => [k, pick(v)]).filter(([, v]) => v));
}

/** One chip: the assignee's id and name (null when the person may not see that agent), the status, the mode. */
export function chipOf(a, names) {
  if (!a || !a.assignee) return null;
  return { agent: String(a.assignee), name: (names && names[a.assignee]) || '',
    status: STATUSES.includes(a.status) ? a.status : 'queued', mode: String(a.mode || 'work') };
}

/** Where an agent's board is on the web, from the dashboard itself: remembered, then the section opens. */
export const boardKey = (sid, agent) => (ID.test(String(sid)) && ID.test(String(agent)) ? { sid: String(sid), agent: String(agent) } : null);

/** A link to the board from outside the page (`/?space=<ws>&board=<agent>`); null on anything not plain. */
export function boardPath(sid, agent) {
  const k = boardKey(sid, agent);
  return k ? `/?space=${encodeURIComponent(k.sid)}&board=${encodeURIComponent(k.agent)}` : null;
}

/** The reverse link, board → agent: the Studio's Agents tab on that agent. */
export const agentPath = agent => (ID.test(String(agent)) ? `/?studio=agents&focus=${encodeURIComponent(String(agent))}` : null);

/** `/?board=<agent>` (+ `space`) from a search string → `{sid, agent}`, else null. The space is required: a board is per space. */
export function parseBoardLink(search) {
  const p = new URLSearchParams(search);
  return boardKey(p.get('space') || '', p.get('board') || '');
}
