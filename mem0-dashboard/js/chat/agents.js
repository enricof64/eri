// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Custom agents in the web chat (docs/brain-assist/SPEC.md §17) — the pure
 * part: form <-> API body, tool modes, picker order. No DOM here, so that
 * `node --test` can cover it (tests/agents.test.mjs).
 *
 * Tools: `null` = every tool of the person's role, `[]` = none, a list =
 * only those (names or patterns such as `web_*`, `device:*`). The server
 * enforces the list when a tool is CALLED; the tool block offered to the
 * model stays the same for every agent (prompt cache, SPEC §17.3).
 */

export const TOOLS_ALL = 'all';
export const TOOLS_NONE = 'none';
export const TOOLS_CUSTOM = 'custom';
export const MAX_STARTERS = 8;
const COLOR_RE = /^#[0-9a-fA-F]{6}$/;

export function toolsMode(tools) {
  if (tools === null || tools === undefined) return TOOLS_ALL;
  return tools.length ? TOOLS_CUSTOM : TOOLS_NONE;
}

/** Non-empty trimmed lines, at most `max`. */
export function parseLines(text, max = 50) {
  return String(text || '').split('\n').map(s => s.trim()).filter(Boolean).slice(0, max);
}

/** SPEC §154: comma- or line-separated keywords, trimmed, lowercase, no duplicates, at most 30. */
export function parseKeywords(text) {
  const out = [];
  for (const k of String(text || '').split(/[,\n]/)) {
    const w = k.trim().replace(/\s+/g, ' ').toLowerCase();
    if (w.length >= 2 && !out.includes(w)) out.push(w);
  }
  return out.slice(0, 30);
}

/** A knowledge line: `/Folder/sub` = a Nextcloud path, anything else a document id. */
export function parseKnowledge(text) {
  return parseLines(text).map(s => (s.startsWith('/') ? { type: 'nextcloud', path: s }
                                                       : { type: 'document', id: s }));
}

export function knowledgeText(list) {
  return (list || []).map(k => (k.type === 'nextcloud' ? k.path : k.id)).filter(Boolean).join('\n');
}

export function cssColor(c) {
  return COLOR_RE.test(String(c || '')) ? c : '';
}

/** What the form edits, from an agent (or the defaults of a new one). */
export function agentForm(a) {
  const tools = a ? a.tools : null;
  return {
    name: a?.name || '', description: a?.description || '', summary: a?.summary || '',
    keywords: (a?.keywords || []).join(', '), emoji: a?.emoji || '',
    color: cssColor(a?.color), instructions: a?.instructions || '', model: a?.model || '',
    toolsMode: toolsMode(tools), tools: Array.isArray(tools) ? tools.slice() : [],
    starters: (a?.starters || []).join('\n'), knowledge: knowledgeText(a?.knowledge),
    visibility: a?.visibility || 'private',
    // SPEC §447: the persons a `people` agent is shared with (only its editors get the list)
    sharedWith: Array.isArray(a?.shared_with) ? a.shared_with.slice() : [], shareHousehold: [],
    // SPEC §264: autonomy level, @alias, consult opt-ins, monthly budget (text in the form)
    autonomy: a?.autonomy || 'off', alias: a?.alias || '', callable: !!a?.callable, canConsult: !!a?.can_consult,
    consultPerTurn: a?.consult_per_turn ? String(a.consult_per_turn) : '',
    budget: a?.budget?.monthly ? String(a.budget.monthly) : '',
  };
}

/** The API body (`POST`/`PATCH /v1/agents`) from the form's values. */
export function agentBody(f) {
  const mode = f.toolsMode || TOOLS_ALL;
  return {
    name: String(f.name || '').trim(),
    description: String(f.description || '').trim(),
    // SPEC §117: the agent's line in ERI's roster ('' = the description's first sentence)
    summary: String(f.summary || '').trim(),
    // SPEC §154: words that make ERI suggest this agent (comma-separated in the form)
    keywords: parseKeywords(f.keywords),
    emoji: String(f.emoji || '').trim() || null,
    color: cssColor(f.color) || null,
    instructions: String(f.instructions || '').trim(),
    model: String(f.model || '') || null,
    tools: mode === TOOLS_ALL ? null : mode === TOOLS_NONE ? [] : Array.from(new Set(f.tools || [])),
    starters: parseLines(f.starters, MAX_STARTERS),
    knowledge: parseKnowledge(f.knowledge),
    visibility: f.visibility === 'everyone' ? 'everyone' : f.visibility === 'people' ? 'people' : 'private',
    ...shareBody(f),
    ...autonomyBody(f),
  };
}

/** SPEC §447: `shared_with` (only for `people`) and `share_household` (slugs the administrator explicitly confirmed:
 *  the people use THEIR access on them), only when the agent is shared at all. */
export function shareBody(f) {
  const out = {};
  if (f.visibility === 'people') out.shared_with = Array.from(new Set((f.sharedWith || []).map(String)));
  if ((f.visibility === 'people' || f.visibility === 'everyone') && (f.shareHousehold || []).length) {
    out.share_household = Array.from(new Set(f.shareHousehold.map(String)));
  }
  return out;
}

/** SPEC §447: the share dialog's line per tool server: its state, and the action the administrator has.
 *  per_person: shared with the group automatically · household: already marked, shared as it is ·
 *  household_unmarked: needs the explicit «they use MY access» yes · admin_only: never · shared: nothing to do. */
export function serviceRows(plan, household = []) {
  const yes = new Set(household);
  return ((plan && plan.servers) || []).map(s => {
    const action = s.state === 'per_person' ? 'auto' : s.state === 'household' ? 'as_is'
      : s.state === 'household_unmarked' ? (yes.has(s.slug) ? 'confirmed' : 'confirm')
      : s.state === 'admin_only' ? 'none' : 'done';
    return { slug: s.slug, state: s.state, action, can_confirm: s.state === 'household_unmarked' };
  });
}

/** SPEC §447: what the save's `publish` answer says did NOT happen, as locale keys (+ the slugs/ids). */
export function publishReport(pub) {
  const out = [];
  if (!pub) return out;
  if ((pub.not_members || []).length) out.push({ key: 'not_members', items: pub.not_members });
  if ((pub.held || []).length) out.push({ key: 'held', items: pub.held });
  if ((pub.household_pending || []).length) out.push({ key: 'household_pending', items: pub.household_pending });
  if ((pub.pending || []).length) out.push({ key: 'pending', items: pub.pending });
  if ((pub.admin_only || []).length) out.push({ key: 'admin_only', items: pub.admin_only });
  return out;
}

export const AUTONOMY_LEVELS = ['off', 'read', 'propose', 'act'];

/** SPEC §264: the autonomy part of the API body. An unknown level is `off`; the budget is a positive number or null. */
export function autonomyBody(f) {
  const lv = AUTONOMY_LEVELS.includes(f.autonomy) ? f.autonomy : 'off';
  const m = Number(String(f.budget ?? '').replace(',', '.'));
  const alias = String(f.alias || '').trim().replace(/^@/, '').toLowerCase();
  return { autonomy: lv, alias: alias || null, callable: !!f.callable, can_consult: !!f.canConsult,
           consult_per_turn: Math.max(0, Math.min(10, parseInt(String(f.consultPerTurn ?? ''), 10) || 0)) || null,
           budget: Number.isFinite(m) && m > 0 ? { monthly: m } : null };
}

/** The levels the selector offers: `act` only when the server says this person may set it. */
export function autonomyOptions(actAvailable, current) {
  return AUTONOMY_LEVELS.filter(l => l !== 'act' || actAvailable || current === 'act');
}

/** The avatar's glyph: the emoji, else the first letter of the name. */
export function agentGlyph(a) {
  if (a?.emoji) return a.emoji;
  const first = Array.from(String(a?.name || '').trim())[0] || '?';
  return first.toUpperCase();
}

/** Picker order: own agents, then shared accounts', then public ones; by name. */
export function pickerAgents(list, userId) {
  const rank = a => (a.owner === userId ? 0 : a.shared && a.editable ? 1 : 2);
  return (list || []).filter(a => !a.archived)
    .slice().sort((x, y) => rank(x) - rank(y) || String(x.name).localeCompare(String(y.name)));
}

export function findAgent(list, id) {
  return id ? (list || []).find(a => a.id === id) || null : null;
}

/** The tool checklist: catalogue entries plus any pattern/name already in the
 * agent that the catalogue does not list (kept, shown as custom). */
export function checklist(catalogue, selected) {
  const names = new Set((catalogue || []).map(t => t.name));
  const extra = (selected || []).filter(n => !names.has(n))
    .map(n => ({ name: n, description: '', kind: 'pattern' }));
  return (catalogue || []).concat(extra);
}
