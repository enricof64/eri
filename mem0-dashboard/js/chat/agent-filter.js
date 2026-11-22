/**
 * The agent filter of the chat list (SPEC §432): pick one or more agents (and the assistant itself, «ERI») and see only
 * the chats held with them. Pure helpers, no DOM; the Android and iOS apps have the same rules in
 * `shared/history/AgentFilter.kt`. The desktop app loads this page, so it has the filter too.
 *
 * The server's `agent` parameter takes agent ids, and `none` for the assistant (a chat bound to no agent).
 */

export const ASSISTANT = 'none';
export const STORAGE_KEY = 'sb-chat-agent-filter';
const MAX_ID = 64;

/** The saved selection (a JSON array of ids) or []: anything unreadable is an empty selection. */
export function parse(raw) {
  let v;
  try { v = JSON.parse(raw || '[]'); } catch { return []; }
  if (!Array.isArray(v)) return [];
  const out = [];
  for (const x of v) {
    if (typeof x === 'string' && x.trim() && x.length <= MAX_ID && !out.includes(x)) out.push(x);
  }
  return out;
}

export const serialize = selected => JSON.stringify(selected || []);

/** `id` flipped in `selected`, in the order the person picked them. */
export function toggle(selected, id) {
  const sel = selected || [];
  if (!id) return sel.slice();
  return sel.includes(id) ? sel.filter(x => x !== id) : [...sel, id];
}

/** The `agent` query value, or '' for none (the parameter is then left out). */
export const param = selected => (selected || []).filter(Boolean).join(',');

/**
 * What the menu offers: the assistant first, then the agents by name. Archived agents are left out unless selected
 * (their old chats still exist, so the person must be able to see and clear them).
 */
export function options(agents, selected, assistantName, glyph) {
  const sel = new Set(selected || []);
  const list = (agents || [])
    .filter(a => a && a.id && (!a.archived || sel.has(a.id)))
    .slice().sort((x, y) => (x.archived ? 1 : 0) - (y.archived ? 1 : 0) || String(x.name).localeCompare(String(y.name)))
    .map(a => ({ id: a.id, name: a.name || a.id, glyph: glyph(a), color: a.color || '', archived: !!a.archived, assistant: false }));
  return [{ id: ASSISTANT, name: assistantName, glyph: glyph({ name: assistantName }), color: '', archived: false, assistant: true }, ...list];
}

/** Ids that are neither the assistant nor in the roster (a deleted agent): they leave the selection. */
export function prune(selected, agents) {
  const known = new Set((agents || []).map(a => a.id));
  return (selected || []).filter(id => id === ASSISTANT || known.has(id));
}

/** Whether a conversation row is a chat held with one of `selected` (a server before §432 ignores `agent=`). */
export function matches(conv, selected) {
  if (!selected || !selected.length) return true;
  const a = conv && conv.agent_id ? String(conv.agent_id) : '';
  return a ? selected.includes(a) : selected.includes(ASSISTANT);
}

/** The names of the selected ones, for a sentence. */
export function names(selected, opts, assistantName) {
  return (selected || []).map(id => (id === ASSISTANT ? assistantName : (opts.find(o => o.id === id) || {}).name || id));
}

/** The i18n key of the empty list: agents with a search, agents alone, or '' (the usual texts). */
export function emptyKey(selected, searching) {
  if (!selected || !selected.length) return '';
  return searching ? 'tab.chat.agent_filter.empty_search' : 'tab.chat.agent_filter.empty';
}
