// SPDX-License-Identifier: AGPL-3.0-only
/** Impostazioni → Modelli → «Modelli locali»: pure helpers (no DOM), unit-tested in tests/local-models-model.test.mjs. */

export const SURFACES = ['chat', 'code', 'queri'];
export const MODES = ['plain', 'think'];
export const PARAMS = ['temperature', 'top_p', 'top_k', 'min_p', 'presence_penalty', 'repeat_penalty'];

/** GET /v1/models/local → what the page draws; tolerant of a partial or missing document. */
export function normalize(raw) {
  const d = raw && typeof raw === 'object' ? raw : {};
  const models = (Array.isArray(d.models) ? d.models : []).filter(m => m && m.id).map(m => ({
    id: String(m.id),
    label: String(m.label || m.id),
    vision: !!m.vision,
    size: m.size || '',
    context: Number.isFinite(m.context) ? m.context : 0,
    inRegistry: !!m.in_registry,
    surfaces: Object.fromEntries(SURFACES.map(s => [s, !!(m.surfaces && m.surfaces[s])])),
    users: Array.isArray(m.users) ? m.users.map(String) : [],
    // SPEC §828: what the model supports and the default reasoning the owner saved
    reasoningOptions: Array.isArray(m.reasoning_options) ? m.reasoning_options.map(String) : [],
    reasoningDetail: Array.isArray(m.reasoning_options_detail) ? m.reasoning_options_detail : [],   // the server's own wording (SPEC §839)
    reasoningDefault: String(m.default_reasoning_level || ''),
    reasoningEffective: String(m.effective_reasoning_level || ''),
    sampling: m.sampling && typeof m.sampling === 'object' ? m.sampling : null,     // SPEC §842: the model's temperature record
  }));
  const samplingRaw = d.sampling && typeof d.sampling === 'object' ? d.sampling : {};
  const sampling = Object.fromEntries(SURFACES.map(s => [s, Object.fromEntries(MODES.map(m => {
    const cell = (samplingRaw[s] || {})[m] || {};
    return [m, { effective: cell.effective || {}, defaults: cell.default || {}, stored: cell.stored || {} }];
  }))]));
  const ranges = d.ranges && typeof d.ranges === 'object' ? d.ranges : {};
  return { models, defaults: d.defaults || {}, sampling, ranges, problem: d.problem || null };
}

/** The people field: «enrico, chiara» → ['enrico','chiara'], empty = everybody (the household default). */
export function parseUsers(text) {
  return [...new Set(String(text || '').split(/[\s,;]+/).map(x => x.trim().toLowerCase()).filter(Boolean))];
}

/** One input's text → a number clamped to the server's range, or null (empty = «use the default»), or NaN when not a number. */
export function parseParam(text, range) {
  const s = String(text ?? '').trim().replace(',', '.');
  if (s === '') return null;
  const n = Number(s);
  if (!Number.isFinite(n)) return NaN;
  const r = range || {};
  const lo = typeof r.min === 'number' ? r.min : -Infinity;
  const hi = typeof r.max === 'number' ? r.max : Infinity;
  const x = Math.min(Math.max(n, lo), hi);
  return r.integer ? Math.round(x) : x;
}

/** The PUT body of one surface from its inputs: `{plain: {...}, think: {...}}`; empty inputs are left out (= default). */
export function samplingBody(values, ranges) {
  const out = {};
  for (const mode of MODES) {
    out[mode] = {};
    for (const k of PARAMS) {
      const v = parseParam((values[mode] || {})[k], ranges[k]);
      if (Number.isNaN(v)) throw new Error(k);
      if (v !== null) out[mode][k] = v;
    }
  }
  return out;
}

/** PATCH body of a model row from its name, switches and people field. */
export function modelPatch(switches, usersText, label = null, reasoning = null) {
  const body = {};
  if (reasoning !== null && reasoning !== undefined) body.default_reasoning_level = String(reasoning);   // null = unchanged, '' = the class default
  if (label !== null && label !== undefined) body.label = String(label).trim();   // null = unchanged, '' = back to the default name
  for (const s of SURFACES) body[s] = !!switches[s];
  body.users = parseUsers(usersText);
  return body;
}

// ── the «People» cell: pick existing people instead of typing ids ───────────

/** Active people from GET /v1/users/?active=true → [{id (lowercase, as the server stores it), name}], sorted by name. */
export function peopleList(raw) {
  const rows = Array.isArray(raw) ? raw : (raw && raw.results) || [];
  const seen = new Set();
  const out = [];
  for (const u of rows) {
    if (!u || !u.user_id || u.active === false) continue;
    const id = String(u.user_id).trim().toLowerCase();
    if (!id || seen.has(id)) continue;
    seen.add(id);
    out.push({ id, name: String(u.display_name || u.user_id) });
  }
  return out.sort((a, b) => a.name.localeCompare(b.name));
}

/** Two letters for the avatar circle. */
export function initials(name) {
  const w = String(name || '').trim().split(/\s+/).filter(Boolean);
  if (!w.length) return '?';
  return ((w[0][0] || '') + (w.length > 1 ? w[w.length - 1][0] : '')).toUpperCase();
}

/**
 * The chips of a stored value (array of ids, or the old free text): a known person shows its name; an id the server
 * does not list (a legacy free-text value, an inactive person) stays as a muted chip. Nothing is dropped.
 */
export function peopleChips(stored, people) {
  const ids = Array.isArray(stored) ? stored.map(x => String(x).trim().toLowerCase()).filter(Boolean) : parseUsers(stored);
  const by = new Map((people || []).map(p => [p.id, p]));
  return [...new Set(ids)].map(id => by.has(id) ? { id, label: by.get(id).name, known: true } : { id, label: id, known: false });
}

/** Ticks or unticks one person; the other ids (unknown ones included) and their order are kept. */
export function togglePerson(ids, id) {
  const cur = parseUsers((ids || []).join(','));
  const k = String(id).trim().toLowerCase();
  return cur.includes(k) ? cur.filter(x => x !== k) : [...cur, k];
}

/** The text the save path sends (parseUsers reads it back): «alice, bob»; '' = everybody. */
export function serializePeople(ids) {
  return parseUsers((ids || []).join(',')).join(', ');
}

/** The picker's list for a search text (name or id); the whole list when empty. */
export function filterPeople(people, query) {
  const q = String(query || '').trim().toLowerCase();
  return (people || []).filter(p => !q || p.name.toLowerCase().includes(q) || p.id.includes(q));
}

/** A search box only when the list is long. */
export const needsSearch = people => (people || []).length > 8;
