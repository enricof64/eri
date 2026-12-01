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
    mtp: !!m.mtp,
    model: String(m.model || ''),
    modelLabel: String(m.model_label || m.model || ''),
    thinking: m.thinking && typeof m.thinking === 'object' ? m.thinking : {},
    loaded: m.loaded === true ? true : m.loaded === false ? false : null,
    inRegistry: !!m.in_registry,
    surfaces: Object.fromEntries(SURFACES.map(s => [s, !!(m.surfaces && m.surfaces[s])])),
    users: Array.isArray(m.users) ? m.users.map(String) : [],
  }));
  const samplingRaw = d.sampling && typeof d.sampling === 'object' ? d.sampling : {};
  const sampling = Object.fromEntries(SURFACES.map(s => [s, Object.fromEntries(MODES.map(m => {
    const cell = (samplingRaw[s] || {})[m] || {};
    return [m, { effective: cell.effective || {}, defaults: cell.default || {}, stored: cell.stored || {} }];
  }))]));
  const ranges = d.ranges && typeof d.ranges === 'object' ? d.ranges : {};
  const swapModels = (Array.isArray(d.swap_models) ? d.swap_models : []).map(String);
  return { models, swapModels, defaults: d.defaults || {}, sampling, ranges, problem: d.problem || null };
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

/** PATCH body of a model row from its switches and people field. */
export function modelPatch(switches, usersText) {
  const body = {};
  for (const s of SURFACES) body[s] = !!switches[s];
  body.users = parseUsers(usersText);
  return body;
}

/** `local` or `local-<role>`: the nickname convention (eri-* is reserved for Brain API models). */
export const NICKNAME_RX = /^local(-[a-z0-9][a-z0-9-]{0,30})?$/;

/** A nickname's own thinking defaults as one short line: «thinking off · effort low» ('' when it sets none). */
export function thinkingLine(thinking, label) {
  const t = thinking || {};
  const parts = [];
  if (t.enable_thinking === false) parts.push(label.off);
  else if (t.enable_thinking === true) parts.push(label.on);
  if (t.reasoning_effort) parts.push(`${label.effort} ${t.reasoning_effort}`);
  return parts.join(' · ');
}
