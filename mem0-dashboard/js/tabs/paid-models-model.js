/** Pure helpers for the «Modelli API a pagamento» card (no DOM: unit-tested under node).
 *
 * Server: brain-assist `/v1/models/paid` (P3 contract §5). The API key is sent
 * once and never comes back: a provider shows only `key_hint` (last 4 chars).
 * Writes are web-only (the dashboard identity), like the forge tokens.
 */
import { fmtMoney } from '../chat/models.js';

export const KINDS = ['anthropic', 'openai', 'gemini', 'openrouter'];
export const CURRENCIES = ['USD', 'EUR'];
export const USES = ['chat', 'code'];

const num = v => (v === null || v === undefined || String(v).trim() === '' ? null : Number(String(v).replace(',', '.')));
const finite = v => v !== null && Number.isFinite(v);

/** Error codes of the card → translation key (unknown: the server's message). */
export const ERROR_KEYS = {
  'models.key_invalid': 'tab.sistema.paid.err.key_invalid',
  'models.litellm': 'tab.sistema.paid.err.litellm',
  'models.cost_required': 'tab.sistema.paid.err.cost_required',
  'models.web_only': 'tab.sistema.paid.err.web_only',
  'models.forbidden': 'tab.sistema.paid.err.forbidden',
  'models.budget_exceeded': 'tab.sistema.paid.err.budget_exceeded',
  'models.space_manager': 'tab.sistema.paid.err.space_manager',
  'models.too_many': 'tab.sistema.paid.err.limit',
};

/**
 * Whose keys the page shows (SPEC §73): Personal first, then the work spaces
 * the person manages (owner/admin). `[{id: '' | ws id, name, personal}]`.
 */
export function keyScopes(spaces, enabled) {
  const out = [{ id: '', name: '', personal: true }];
  if (!enabled) return out;
  for (const s of spaces || []) {
    if (s && s.kind === 'work' && (s.role === 'owner' || s.role === 'admin') && s.id) {
      out.push({ id: String(s.id), name: s.name || String(s.id), personal: false });
    }
  }
  return out;
}

export function errorKey(code) {
  return Object.prototype.hasOwnProperty.call(ERROR_KEYS, code) ? ERROR_KEYS[code] : null;
}

/** Spent / budget of a provider: `{spent, budget, pct, over}` with formatted amounts. */
export function budgetLine(p, lang) {
  const budget = Number(p && p.monthly_budget) || 0;
  const spent = Number(p && p.spent_month) || 0;
  const cur = (p && p.currency) || 'USD';
  const pct = budget > 0 ? Math.min(100, Math.round((spent / budget) * 100)) : null;
  return { spent: fmtMoney(spent, cur, lang), budget: budget > 0 ? fmtMoney(budget, cur, lang) : '', pct,
    over: budget > 0 && spent >= budget };
}

/** Models grouped under their provider, in the providers' order; orphans last. */
export function groupModels(data) {
  const providers = (data && data.providers) || [];
  const models = (data && data.models) || [];
  const ids = new Set(providers.map(p => p.id));
  const out = providers.map(p => ({ provider: p, models: models.filter(m => m.provider_id === p.id) }));
  const orphans = models.filter(m => !ids.has(m.provider_id));
  if (orphans.length) out.push({ provider: null, models: orphans });
  return out;
}

/** The state chip of a model: error > disabled > not synced > ok. */
export function modelState(m) {
  if (m && m.last_error) return { key: 'tab.sistema.paid.state.error', tone: 'bad' };
  if (m && m.enabled === false) return { key: 'tab.sistema.paid.state.disabled', tone: 'idle' };
  if (m && m.synced === false) return { key: 'tab.sistema.paid.state.unsynced', tone: 'warn' };
  return { key: 'tab.sistema.paid.state.ok', tone: 'ok' };
}

/**
 * Validated body of `POST /v1/models/paid/providers`, or `{error: key}`.
 * The key is trimmed but never logged or echoed.
 */
export function providerBody(form) {
  const kind = String(form.kind || '');
  if (!KINDS.includes(kind)) return { error: 'tab.sistema.paid.err.kind' };
  const key = String(form.api_key || '').trim();
  if (!key) return { error: 'tab.sistema.paid.err.key_missing' };
  const budget = num(form.monthly_budget);
  if (!finite(budget) || budget <= 0) return { error: 'tab.sistema.paid.err.budget' };
  const currency = CURRENCIES.includes(form.currency) ? form.currency : 'USD';
  const body = { kind, api_key: key, monthly_budget: budget, currency };
  const label = String(form.label || '').trim();
  if (label) body.label = label.slice(0, 60);
  return { body };
}

/** The cost fields prefilled from a catalog entry (OpenRouter has prices, the others do not). */
export function prefillCost(entry) {
  const c = entry && entry.cost;
  const i = c ? num(c.input_per_mtok) : null;
  const o = c ? num(c.output_per_mtok) : null;
  return { input: finite(i) ? String(i) : '', output: finite(o) ? String(o) : '', known: finite(i) && finite(o) };
}

/**
 * Validated body of `POST /v1/models/paid/models`, or `{error: key}`.
 * `entry` is the chosen catalog row (`{upstream, label, context_window?, cost?}`).
 */
export function modelBody(providerId, entry, form) {
  if (!providerId) return { error: 'tab.sistema.paid.err.provider' };
  const upstream = String((entry && entry.upstream) || form.upstream || '').trim();
  if (!upstream) return { error: 'tab.sistema.paid.err.upstream' };
  const uses = USES.filter(u => (form.uses || []).includes(u));
  if (!uses.length) return { error: 'tab.sistema.paid.err.uses' };
  const i = num(form.input_per_mtok);
  const o = num(form.output_per_mtok);
  if (!finite(i) || !finite(o) || i < 0 || o < 0) return { error: 'tab.sistema.paid.err.cost_required' };
  const body = { provider_id: providerId, upstream, uses, cost: { input_per_mtok: i, output_per_mtok: o } };
  const label = String(form.label || (entry && entry.label) || '').trim();
  if (label) body.label = label.slice(0, 80);
  if (uses.includes('code')) {
    const roles = ['executor', 'planner'].filter(r => (form.code_roles || []).includes(r));
    body.code_roles = roles.length ? roles : ['executor'];
  }
  const ctx = num(entry && entry.context_window);
  if (finite(ctx) && ctx > 0) body.context_window = ctx;
  const note = String(form.note || '').trim();
  if (note) body.note = note.slice(0, 200);
  return { body };
}

/** Catalog rows filtered by a search string (label or upstream id), at most `max`. */
export function filterCatalog(results, q, max = 200) {
  const s = String(q || '').trim().toLowerCase();
  const list = (results || []).filter(r => r && r.upstream);
  return (s ? list.filter(r => `${r.upstream} ${r.label || ''}`.toLowerCase().includes(s)) : list).slice(0, max);
}
