// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The agent gallery of the web chat (docs/brain-assist/SPEC.md §17.6) — the
 * pure part: search, the «Recenti» / «Tutti» / «Nascosti» sections, the
 * actions a card offers. No DOM here, so that `node --test` can cover it
 * (tests/gallery.test.mjs).
 *
 * `hidden`, `last_used_at` and `last_conversation_id` are the SIGNED-IN
 * person's own view of an agent (server: `agent_prefs`), never the owner's.
 */
import { pickerAgents } from './agents.js';

export const RECENT_MAX = 6;
/** The plain assistant's card: always first in «Tutti». */
export const ERI = 'eri';

/** Lower case, without accents: «Città» matches «citta». */
export function fold(s) {
  return String(s || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase().trim();
}

/** Every word of the query in the name or the description. */
export function agentMatches(a, query) {
  const words = fold(query).split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const hay = fold((a?.name || '') + ' ' + (a?.description || ''));
  return words.every(w => hay.includes(w));
}

/**
 * The gallery's sections. `recent`: the person's last used agents, newest
 * first (none while searching: the results are one list); `all`: every
 * visible agent, own first then shared then public, by name; `hidden`: the
 * agents the person hid; `eri`: whether the assistant's card matches.
 */
export function gallerySections(agents, { query = '', userId = '', assistantName = '', recentMax = RECENT_MAX } = {}) {
  const usable = pickerAgents(agents, userId).filter(a => agentMatches(a, query));
  const shown = usable.filter(a => !a.hidden);
  const recent = fold(query) ? [] : shown.filter(a => a.last_used_at)
    .sort((x, y) => (y.last_used_at || 0) - (x.last_used_at || 0)).slice(0, recentMax);
  return {
    eri: agentMatches({ name: assistantName }, query),
    recent,
    all: shown,
    hidden: usable.filter(a => a.hidden),
  };
}

/**
 * What the ⋯ menu of a card offers. Editing needs `editable`; deleting the
 * server's `deletable` (owner, member of the owning shared account, or an
 * admin for a public agent); anyone may duplicate or hide what they see.
 */
export function cardActions(a) {
  if (!a) return [];
  const out = [];
  if (a.editable) out.push('edit');
  out.push('duplicate');
  out.push(a.hidden ? 'show' : 'hide');
  if (a.deletable ?? a.editable) out.push('delete');
  return out;
}

/**
 * Tapping a card: a new chat with the agent, or — when the person prefers
 * it — its most recent conversation, if there is one.
 */
export function pickTarget(a, resume) {
  if (resume && a && a.last_conversation_id) return { open: a.last_conversation_id };
  return { agentId: a ? a.id : '' };
}

/** The local list after a hide/show or a use, without waiting for a reload. */
export function withPrefs(list, id, patch) {
  return (list || []).map(a => (a.id === id ? { ...a, ...patch } : a));
}
