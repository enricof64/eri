// SPDX-License-Identifier: MPL-2.0
/** ERI Search settings: pure helpers between the gateway's view and the change the page sends (no DOM, no network). */

export const POLICIES = ['api_first', 'free_first'];
const KEY_NAME = /^[A-Z][A-Z0-9_]{1,62}_KEY$/;

export function validKeyName(n) { return typeof n === 'string' && KEY_NAME.test(n); }

/** A non-negative whole number from a field, or null (empty means "no cap"= 0 is explicit; blank is null). */
export function wholeOrNull(v) {
  const s = String(v ?? '').trim();
  if (s === '') return null;
  const x = Number(s);
  return Number.isInteger(x) && x >= 0 ? x : NaN;
}

export function moneyOrNull(v) {
  const s = String(v ?? '').trim().replace(',', '.');
  if (s === '') return null;
  const x = Number(s);
  return Number.isFinite(x) && x >= 0 ? x : NaN;
}

/**
 * The rows of the page, from `GET .../gateway`. A hosted provider with no cap is "not asked" by the gateway, which the page says.
 */
export function rows(view) {
  const eff = (view && view.effective) || {};
  return (eff.providers || []).map(p => ({
    name: p.name,
    enabled: !!p.enabled,
    needsKey: !!p.needs_key,
    keyEnv: p.key_env || '',
    keyPresent: !!p.key_present,
    daily: p.daily_cap ?? 0,
    monthly: p.monthly_cap ?? 0,
    cost: p.cost_per_call ?? 0,
    quota: p.class === 'quota',
    uncapped: !!p.enabled && p.class === 'quota' && !p.daily_cap && !p.monthly_cap && !p.allow_over_cap,
  }));
}

/**
 * The change to send, from the form values: `{policy, providers: {name: {enabled, daily, monthly, cost, keyEnv}}, ceiling, cacheEntries}`.
 * Returns `{error: field}` for the first invalid field, never a partial change.
 */
export function buildChange(form) {
  const out = { routing: {}, providers: {}, cache: {}, budget: {} };
  if (form.policy) {
    if (!POLICIES.includes(form.policy)) return { error: 'policy' };
    out.routing.policy = form.policy;
  }
  for (const [name, f] of Object.entries(form.providers || {})) {
    const p = {};
    if (typeof f.enabled === 'boolean') p.enabled = f.enabled;
    const d = wholeOrNull(f.daily), m = wholeOrNull(f.monthly), c = moneyOrNull(f.cost);
    if (Number.isNaN(d)) return { error: `${name}.daily` };
    if (Number.isNaN(m)) return { error: `${name}.monthly` };
    if (Number.isNaN(c)) return { error: `${name}.cost` };
    if (d !== null) p.daily_cap = d;
    if (m !== null) p.monthly_cap = m;
    if (c !== null) p.cost_per_call = c;
    if (f.keyEnv) {
      if (!validKeyName(f.keyEnv)) return { error: `${name}.key` };
      p.key_env = f.keyEnv;
    }
    out.providers[name] = p;
  }
  const ceil = moneyOrNull(form.ceiling);
  if (Number.isNaN(ceil)) return { error: 'ceiling' };
  if (ceil !== null) out.budget.monthly_ceiling = ceil;
  const ce = wholeOrNull(form.cacheEntries);
  if (Number.isNaN(ce)) return { error: 'cache' };
  if (ce !== null) out.cache.max_entries = ce;
  for (const k of ['routing', 'cache', 'budget']) if (!Object.keys(out[k]).length) delete out[k];
  if (!Object.keys(out.providers).length) delete out.providers;
  return { change: out };
}
