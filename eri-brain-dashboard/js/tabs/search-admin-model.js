// SPDX-License-Identifier: MPL-2.0
/**
 * Impostazioni → Ricerca web: the pure part (tests/search-admin.test.mjs). The data is the state of the web search gateway's
 * admin API (GET /assist/v1/app/search-admin/state): never a key value, only «configured» and the NAME of the secret.
 *
 * Every save sends the WHOLE set of editable settings as the overrides of the next version, so a version is always a complete,
 * readable snapshot and a rollback is exact.
 */

export const POLICIES = ['api_first', 'free_first'];
export const TYPES = ['news', 'code', 'local', 'encyclopedic', 'general'];
export const PROFILES = ['general', 'news', 'deep', 'academic', 'code', 'local', 'reference'];

/** `a, b  c` → ['a','b','c'] (lowercase, no empty items, no duplicates). */
export function parseList(s) {
  const out = [];
  for (const x of String(s ?? '').split(/[\s,;]+/)) {
    const v = x.trim().toLowerCase();
    if (v && !out.includes(v)) out.push(v);
  }
  return out;
}

/** A non-negative number, or null when the text is empty or not a number. */
export function num(s) {
  if (s === '' || s == null) return null;
  const n = Number(s);
  return Number.isFinite(n) && n >= 0 ? n : NaN;
}

/** One row per provider this build knows, enabled or not, with its key state. */
export function providerRows(state) {
  const on = new Map((state?.providers || []).map(p => [p.name, p]));
  return (state?.available_providers || []).map(name => {
    const p = on.get(name);
    return {
      name,
      enabled: !!p,
      cls: p?.class || '',
      keyEnv: p?.key?.env || '',
      hasKeySlot: !!p?.key,
      keyConfigured: !!p?.key?.configured,
      daily: p?.daily_cap ?? 0,
      monthly: p?.monthly_cap ?? 0,
      cost: p?.cost_per_call ?? 0,
      allowOver: !!p?.allow_over_cap,
    };
  });
}

/**
 * The overrides to save, from the state in force and the form values.
 * `f` = { policy, minEngines, ceiling, alertAt, loopMax, loopWindow, rate, budget,
 *         providers: {name: {enabled, keyEnv, daily, monthly, cost, allowOver}},
 *         profiles: {name: {ttl, count, order}}, types: {type: 'a, b'}, words: {news, code, local, lookup} }
 * Returns { overlay } or { error: 'field' } for the first invalid number.
 */
export function buildOverlay(state, f) {
  const bad = [];
  const n = (label, v, dflt = 0) => {
    const x = num(v);
    if (Number.isNaN(x)) { bad.push(label); return dflt; }
    return x ?? dflt;
  };
  const o = {
    routing: { policy: POLICIES.includes(f.policy) ? f.policy : state.routing.policy, min_engines: Math.round(n('minEngines', f.minEngines, state.routing.min_engines)) },
    providers: {},
    profiles: {},
    budget: { monthly_ceiling: n('ceiling', f.ceiling), alert_at: n('alertAt', f.alertAt, 0.8) },
    loop_guard: { max_repeats: Math.round(n('loopMax', f.loopMax, 4)), window_secs: Math.round(n('loopWindow', f.loopWindow, 60)) },
    clients: { default_rate_per_min: Math.round(n('rate', f.rate, 60)), default_monthly_budget: Math.round(n('budget', f.budget)) },
  };
  const types = {};
  for (const t of TYPES) {
    const l = parseList(f.types?.[t]);
    if (l.length) types[t] = { order: l };
  }
  if (Object.keys(types).length) o.routing.types = types;
  const cls = {};
  for (const [k, v] of Object.entries(f.words || {})) {
    const l = parseList(v);
    if (l.length) cls[k === 'lookup' ? 'lookup_phrases' : `${k}_words`] = l;
  }
  if (Object.keys(cls).length) o.routing.classifier = cls;
  for (const [name, p] of Object.entries(f.providers || {})) {
    const row = { enabled: !!p.enabled };
    if (p.enabled) {
      row.daily_cap = Math.round(n(`${name}.daily`, p.daily));
      row.monthly_cap = Math.round(n(`${name}.monthly`, p.monthly));
      row.cost_per_call = n(`${name}.cost`, p.cost);
      row.allow_over_cap = !!p.allowOver;
      if (p.keyEnv && /^[A-Z][A-Z0-9_]{2,63}$/.test(p.keyEnv)) row.key_env = p.keyEnv;
      else if (p.keyEnv) bad.push(`${name}.keyEnv`);
    }
    o.providers[name] = row;
  }
  for (const [name, p] of Object.entries(f.profiles || {})) {
    const row = {};
    const ttl = num(p.ttl);
    if (Number.isNaN(ttl)) bad.push(`${name}.ttl`); else if (ttl) row.ttl_secs = Math.round(ttl);
    const c = num(p.count);
    if (Number.isNaN(c)) bad.push(`${name}.count`); else if (c) row.count = Math.round(c);
    const l = parseList(p.order);
    if (l.length) row.order = l;
    if (Object.keys(row).length) o.profiles[name] = row;
  }
  if (bad.length) return { error: bad[0] };
  return { overlay: o };
}

/** The form values that reproduce the state in force (what the page shows before an edit). */
export function formFromState(state) {
  const providers = {};
  for (const r of providerRows(state)) {
    providers[r.name] = { enabled: r.enabled, keyEnv: r.keyEnv, daily: String(r.daily), monthly: String(r.monthly), cost: String(r.cost), allowOver: r.allowOver };
  }
  const profiles = {};
  for (const [name, p] of Object.entries(state?.profiles || {})) {
    profiles[name] = { ttl: String(p.ttl_secs ?? ''), count: p.count ? String(p.count) : '', order: (p.order || []).join(', ') };
  }
  const types = {};
  for (const t of TYPES) types[t] = ((state?.routing?.types || {})[t] || []).join(', ');
  return {
    policy: state?.routing?.policy || 'api_first',
    minEngines: String(state?.routing?.min_engines ?? 2),
    ceiling: String(state?.budget?.monthly_ceiling ?? 0),
    alertAt: String(state?.budget?.alert_at ?? 0.8),
    loopMax: String(state?.loop_guard?.max_repeats ?? 4),
    loopWindow: String(state?.loop_guard?.window_secs ?? 60),
    rate: String(state?.clients?.default_rate_per_min ?? 60),
    budget: String(state?.clients?.default_monthly_budget ?? 0),
    providers, profiles, types, words: { news: '', code: '', local: '', lookup: '' },
  };
}

/** Tone of a provider state, for the badge. */
export function stateTone(s) {
  return s === 'ok' ? 'ok' : (s === 'alert' || s === 'thin' || s === 'open') ? 'warn' : s === 'capped' || s === 'no_key' || s === 'no_cap' ? 'bad' : '';
}

/** `used / cap` or just `used` when there is no cap. */
export function usedOf(u, cap) {
  return cap > 0 ? `${u} / ${cap}` : String(u ?? 0);
}

/** A server error as one short sentence (the gateway's message is already plain English). */
export function errorText(e) {
  const m = e?.message || e?.data?.message || e?.data?.error?.message;
  return String(m || 'error').slice(0, 300);
}
