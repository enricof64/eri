// SPDX-License-Identifier: MPL-2.0
/**
 * Instance settings editor: the pure part (tested in tests/instance-fields.test.mjs).
 *
 * The server describes every field (kind, choices, bounds, page, group, apply, guard, pinned_by); this module decides
 * where a field is drawn, whether it is locked, what is valid, what to PATCH and how a guarded answer (HTTP 409) is
 * handled. Nothing here touches the DOM.
 */

// The fields that existed before the server carried `page`/`group`: they keep their place on the Instance card.
export const LEGACY = {
  assistant_name: 'identity', timezone: 'identity',
  model_default: 'models', model_deep: 'models',
  stt_model: 'voice', stt_hints: 'voice', stt_vocabulary: 'voice', stt_prompt: 'voice', tts_model: 'voice', tts_voice: 'voice',
  image_model: 'images', image_models: 'images', image_models_paid: 'images', image_gen_max_per_hour: 'images',
};
export const GROUP_ORDER = ['identity', 'language', 'features', 'models', 'voice', 'images', 'cloud',
  'modes', 'assistant', 'windows'];
const BOOL = new Set(['stt_hints']);
const LEGACY_KEYS = Object.keys(LEGACY);

export const pageOfField = (key, f) => (f && f.page) || (LEGACY[key] ? 'istanza' : '');
export const groupOfField = (key, f) => (f && f.group) || LEGACY[key] || '';

/** `[{id, keys}]` of the fields drawn on `page` (optionally one `group`), in a stable order. */
export function groupsFor(fields, { page, group = '' } = {}) {
  const keys = Object.keys(fields || {}).filter(k => pageOfField(k, fields[k]) === page
    && (!group || groupOfField(k, fields[k]) === group) && fields[k].kind !== 'toggles');
  const rank = k => { const i = LEGACY_KEYS.indexOf(k); return i < 0 ? 1e6 + Object.keys(fields).indexOf(k) : i; };
  keys.sort((a, b) => rank(a) - rank(b));
  const by = new Map();
  for (const k of keys) { const g = groupOfField(k, fields[k]); if (!by.has(g)) by.set(g, []); by.get(g).push(k); }
  const ids = [...by.keys()].sort((a, b) => {
    const ia = GROUP_ORDER.indexOf(a), ib = GROUP_ORDER.indexOf(b);
    return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib);
  });
  return ids.map(id => ({ id, keys: by.get(id) }));
}

export const isBool = (key, f) => (f && f.kind === 'bool') || BOOL.has(key);

/** Locked = the environment (this service's or another one's) pins it: shown, never edited. */
export function lockInfo(f) {
  if (!f) return null;
  if (f.source === 'env') return { var: f.env_var || '', service: '' };
  const by = f.pinned_by || {};
  const svc = Object.keys(by)[0];
  if (svc) return { var: by[svc].env_var || '', service: svc };
  return f.locked ? { var: f.env_var || '', service: '' } : null;
}
export const isLocked = f => !!lockInfo(f);

/**
 * Client-side check mirroring the server's metadata. Returns '' or `{key, params}` (an i18n key under
 * tab.sistema.instance.invalid.*): the server still has the last word, this only avoids a round trip.
 */
export function validate(f, raw) {
  const v = String(raw ?? '').trim();
  if (!f || v === '') return null;
  if (f.kind === 'int') {
    if (!/^-?\d+$/.test(v)) return { key: 'int', params: {} };
    const n = Number(v);
    if (n < f.lo || n > f.hi) return { key: 'range', params: { lo: f.lo, hi: f.hi } };
  } else if (f.kind === 'choice') {
    if (!(f.choices || []).includes(v.toLowerCase())) return { key: 'choice', params: { list: (f.choices || []).join(', ') } };
  } else if (f.kind === 'names') {
    if (!v.split(',').every(x => /^[a-z0-9][a-z0-9._-]{0,63}$/i.test(x.trim()) || !x.trim())) return { key: 'names', params: {} };
  } else if (f.kind === 'aliases' || f.kind === 'alias') {
    if (!v.split(',').every(x => /^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,119}$/.test(x.trim()) || !x.trim())) return { key: 'alias', params: {} };
  }
  if (f.max_len && v.length > f.max_len && f.kind !== 'int') return { key: 'long', params: { max: f.max_len } };
  return null;
}

/**
 * What to PATCH: only fields that changed, never a locked one. An emptied text field forgets the saved value (null).
 * Booleans and choices compare with the effective value, so leaving a select untouched saves nothing.
 *
 * @param {Record<string, object>} fields  GET /v1/admin/instance -> fields
 * @param {{key:string, value:string}[]} inputs  what the form holds
 */
export function collectChanges(fields, inputs) {
  const out = {};
  for (const { key, value } of inputs) {
    const f = fields[key];
    if (!f || isLocked(f)) continue;
    if (isBool(key, f)) {
      const v = value === 'true';
      if (v !== f.value) out[key] = v;
      continue;
    }
    if (f.kind === 'choice') {
      if (String(value) !== String(f.value)) out[key] = String(value);
      continue;
    }
    const v = String(value ?? '').trim();
    const before = f.stored == null ? '' : String(f.stored);
    if (v === before) continue;
    out[key] = v === '' ? null : v;
  }
  return out;
}

/** CSV (or array) of checked names -> canonical CSV: the form of the `names` kind. */
export const csvOf = list => [...new Set((list || []).map(x => String(x).trim().toLowerCase()).filter(Boolean))].sort().join(',');
export const splitCsv = s => String(s || '').split(',').map(x => x.trim().toLowerCase()).filter(Boolean);

/** A guarded refusal: `{token, word, changes, expired}` or null for any other error. */
export function guardInfo(err) {
  const b = err && err.status === 409 && err.body;
  if (!b || (b.error !== 'instance.confirm_required' && b.error !== 'instance.confirm_expired')) return null;
  return { token: b.token, word: b.word, changes: b.changes || [], expired: b.error === 'instance.confirm_expired' };
}

export const wordMatches = (typed, word) => String(typed || '').trim().toLowerCase() === String(word || '').toLowerCase() && !!word;

/**
 * PATCH with the guarded flow. `send(body)` performs the request; `ask(info)` shows the confirmation and resolves to the
 * typed text or null (cancelled). A stale token restarts the flow once with the new one.
 * Resolves to `{status:'saved'|'cancelled', result}`; other errors propagate.
 */
export async function guardedPatch(values, { send, ask }) {
  let body = { values };
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      return { status: 'saved', result: await send(body) };
    } catch (e) {
      const g = guardInfo(e);
      if (!g) throw e;
      const typed = await ask(g);
      if (typed == null) return { status: 'cancelled', result: null };
      body = { values, confirm_token: g.token, confirm_text: typed };
    }
  }
  throw new Error('confirmation did not complete');
}

// ── the Modules card ─────────────────────────────────────────────────────────────────────────────────────────────────
export const PRESENTATION_ONLY = ['health', 'crm', 'map', 'news', 'work', 'tasks', 'tarot', 'ops'];

/**
 * One row per toggleable module. `caps` is GET /v1/capabilities ({modules, sources}), `data` the admin answer.
 * `on` = the saved toggle when there is one, otherwise what the install resolves today.
 */
export function moduleRows(data, caps) {
  const saved = (data && data.fields && data.fields.modules && data.fields.modules.value) || {};
  const pins = (data && data.module_pins) || {};
  const mods = (caps && caps.modules) || {};
  const src = (caps && caps.sources) || {};
  return ((data && data.toggleable_modules) || []).map(name => {
    const pin = pins[name] ? Object.entries(pins[name])[0] : null;
    const listed = src[name] === 'env' || src[name] === 'addon';
    return {
      name,
      on: typeof saved[name] === 'boolean' ? saved[name] : (name in mods ? !!mods[name] : true),
      source: src[name] || (typeof saved[name] === 'boolean' ? 'stored' : 'default'),
      saved: typeof saved[name] === 'boolean',
      locked: !!pin || listed,
      pin: pin ? { service: pin[0], var: pin[1].env_var } : null,
      presentationOnly: PRESENTATION_ONLY.includes(name),
    };
  });
}

/** The whole map to PATCH (the server replaces it): the saved toggles with `changes` applied. Empty map -> null (forget). */
export function toggleMap(data, changes) {
  const saved = (data && data.fields && data.fields.modules && data.fields.modules.value) || {};
  const next = { ...saved, ...changes };
  return Object.keys(next).length ? next : null;
}
