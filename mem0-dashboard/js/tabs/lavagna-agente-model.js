// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Lavagna agente (SPEC §427) — pure functions for one agent's board of hand-offs. No imports, no DOM.
 * Tested in tests/lavagna-agente.test.mjs. The server decides the column; this only shapes it for the page.
 * «Done» is a ticket a person has closed; a finished hand-off on an open ticket waits «In review» (§423).
 */

export const COLUMNS = ['todo', 'in_progress', 'in_review', 'blocked', 'done'];
export const TONES = { todo: 'neutral', in_progress: 'info', in_review: 'warn', blocked: 'danger', done: 'ok' };
export const MODES = ['work', 'consult', 'notify'];
export const ORIGINS = ['person', 'routine', 'outside'];

/** The server says the feature is off: a precise code, never a guess from «not found». */
export const isOff = e => !!e && e.code === 'tickets.handoff_off';

/** GET …/agents/{id}/board → the five columns in order, whatever the server sent (unknown ones are ignored). */
export function normalizeBoard(raw) {
  const cols = (raw && raw.columns) || {};
  return {
    agent: String((raw && raw.agent) || ''),
    columns: COLUMNS.map(id => ({
      id,
      tone: TONES[id],
      cards: (Array.isArray(cols[id]) ? cols[id] : []).filter(c => c && typeof c.id === 'string').map(card),
    })),
  };
}

const clip = (s, n) => { const x = String(s || '').replace(/\s+/g, ' ').trim(); return x.length > n ? x.slice(0, n - 1) + '…' : x; };

export function card(c) {
  return {
    id: c.id,
    ticket: String(c.ticket || ''),
    requester: String(c.requester || ''),
    assignee: String(c.assignee || ''),
    mode: MODES.includes(c.mode) ? c.mode : 'work',
    origin: ORIGINS.includes(c.origin) ? c.origin : 'routine',
    status: String(c.status || ''),
    depth: Number.isInteger(c.depth) ? c.depth : 1,
    restarts: Number.isInteger(c.restarts) ? c.restarts : 0,
    doneWhen: clip(c.done_when, 160),
    excerpt: clip(c.result, 160),
    reason: clip(c.outcome, 160),
    proposedDone: !!c.proposed_done,
  };
}

/** Agents with work on the board, from the flat list of assignments: id → open count, busiest first. */
export function agentsOf(rows) {
  const by = new Map();
  for (const r of Array.isArray(rows) ? rows : []) {
    if (!r || !r.assignee) continue;
    const e = by.get(r.assignee) || { id: r.assignee, open: 0, total: 0 };
    e.total += 1;
    if (!['done', 'failed', 'cancelled'].includes(r.status)) e.open += 1;
    by.set(r.assignee, e);
  }
  return [...by.values()].sort((a, b) => b.open - a.open || b.total - a.total || a.id.localeCompare(b.id));
}

/** Total cards on a normalized board. */
export const total = b => b.columns.reduce((n, c) => n + c.cards.length, 0);

/**
 * The Studio entry of the board (SPEC §428): offered only when the catalogue says `autonomy.handoff_record`
 * (AGENT_HANDOFF_RECORD on the server). A client never guesses it from a 404.
 */
export const boardOn = caps => !!(caps && caps.handoff_record);

/** Where the Studio's «Open the board» goes: the dashboard section, remembered as the tab to open. */
export const BOARD_TAB = 'lavagna-agente';

/** The list of agents with a link's agent in it: a known agent (by name) with no hand-off yet gets an empty entry. */
export function withAgent(agents, id, names) {
  if (!id || agents.some(a => a.id === id) || !(names && names[id])) return agents;
  return [...agents, { id, open: 0, total: 0 }];
}
