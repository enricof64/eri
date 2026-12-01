// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The «Agents» category of the chat list (SPEC §438, replaces the multi-select of §432): a fifth tab next to
 * All / Chat / Voice / Code that lists only the chats held with an agent (any agent). While it is the active
 * category a row of chips can narrow the list to one agent. Pure helpers, no DOM.
 *
 * The server's `agent` parameter takes agent ids (comma-separated): the tab sends every id of the roster, so no
 * server change is needed. The roster is the person's own space's agents, as for §432.
 */

/** The value of `S.category` while the Agents tab is active (never sent as `category=`). */
export const TAB = 'agents';
/** Where the one narrowed agent is kept on the device. */
export const STORAGE_KEY = 'sb-chat-agent-filter';
const MAX_ID = 64;

/** The saved narrowing: at most one id (an older multi-select saved an array; its first agent is kept). */
export function parse(raw) {
  let v;
  try { v = JSON.parse(raw || '[]'); } catch { return []; }
  if (!Array.isArray(v)) return [];
  const id = v.find(x => typeof x === 'string' && x.trim() && x.length <= MAX_ID && x !== 'none');
  return id ? [id] : [];
}

export const serialize = selected => JSON.stringify(selected || []);

/** Tapping the chip of `id`: narrow to it, or back to every agent when it already is the one. */
export const narrow = (selected, id) => (!id || (selected || []).includes(id) ? [] : [id]);

/** Every roster id (archived agents too: their old chats are still chats with an agent). */
export const rosterIds = agents => (agents || []).filter(a => a && a.id && String(a.id).length <= MAX_ID).map(a => String(a.id));

/**
 * The agent ids the list is cut to: [] outside the Agents tab (no filter); inside, the narrowed agent, else the whole
 * roster. An empty roster inside the tab gives [] too: the caller checks `noAgents` and shows an empty list.
 */
export function effective(category, narrowed, agents) {
  if (category !== TAB) return [];
  const ids = rosterIds(agents);
  const one = (narrowed || []).filter(id => ids.includes(id));
  return one.length ? one : ids;
}

/** The Agents tab is on but there is no agent to list: nothing to ask the server for. */
export const noAgents = (category, agents) => category === TAB && !rosterIds(agents).length;

/** The `agent` query value, or '' for none (the parameter is then left out). */
export const param = ids => (ids || []).filter(Boolean).join(',');

/** The chips: agents by name; archived ones only while narrowed to them (so the narrowing can be undone). */
export function chips(agents, narrowed, glyph) {
  const sel = new Set(narrowed || []);
  return (agents || [])
    .filter(a => a && a.id && (!a.archived || sel.has(a.id)))
    .slice().sort((x, y) => (x.archived ? 1 : 0) - (y.archived ? 1 : 0) || String(x.name).localeCompare(String(y.name)))
    .map(a => ({ id: a.id, name: a.name || a.id, glyph: glyph(a), color: a.color || '', archived: !!a.archived }));
}

/** A narrowed agent that left the roster (deleted, or another profile's) is dropped. */
export function prune(selected, agents) {
  const known = new Set(rosterIds(agents));
  return (selected || []).filter(id => known.has(id));
}

/** Whether a conversation row is a chat held with one of `ids` (a server before §432 ignores `agent=`). */
export function matches(conv, ids) {
  if (!ids || !ids.length) return true;
  const a = conv && conv.agent_id ? String(conv.agent_id) : '';
  return !!a && ids.includes(a);
}

/** Whether a conversation row is a chat held with an agent (bound to a non-blank agent id): the row gets the robot icon (SPEC §443). */
export const isAgentChat = conv => !!(conv && conv.agent_id && String(conv.agent_id).trim());

/** The i18n key of the empty list in the Agents tab ('' outside it: the usual texts). */
export function emptyKey(category, narrowed, searching) {
  if (category !== TAB) return '';
  if ((narrowed || []).length) return searching ? 'tab.chat.agent_filter.empty_search' : 'tab.chat.agent_filter.empty';
  return searching ? 'tab.chat.agent_filter.empty_any_search' : 'tab.chat.agent_filter.empty_any';
}
