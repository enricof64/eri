// SPDX-License-Identifier: AGPL-3.0-only
/** Pure helpers for the «Modelli API a pagamento» card (no DOM: unit-tested under node).
 *
 * Server: brain-assist `/v1/models/paid` (P3 contract §5). The API key is sent
 * once and never comes back: a provider shows only `key_hint` (last 4 chars).
 * Writes are web-only (the dashboard identity), like the forge tokens.
 */
import { fmtMoney } from '../chat/models.js';

export const KINDS = ['anthropic', 'openai', 'gemini', 'mistral', 'openrouter'];
export const CURRENCIES = ['USD', 'EUR'];
export const USES = ['chat', 'code'];

const num = v => (v === null || v === undefined || String(v).trim() === '' ? null : Number(String(v).replace(',', '.')));
const finite = v => v !== null && Number.isFinite(v);

/** Error codes of the card → translation key (unknown: the server's message). */
export const ERROR_KEYS = {
  'models.key_invalid': 'tab.sistema.paid.err.key_invalid',
  'models.litellm': 'tab.sistema.paid.err.litellm',
  'models.litellm_admin': 'tab.sistema.paid.err.litellm_admin',
  'models.cost_required': 'tab.sistema.paid.err.cost_required',
  'models.web_only': 'tab.sistema.paid.err.web_only',
  'models.forbidden': 'tab.sistema.paid.err.forbidden',
  'models.budget_exceeded': 'tab.sistema.paid.err.budget_exceeded',
  'models.space_manager': 'tab.sistema.paid.err.space_manager',
  'models.too_many': 'tab.sistema.paid.err.limit',
  'models.share_admin_only': 'tab.sistema.paid.share.err.admin_only',
  'models.share_unknown_person': 'tab.sistema.paid.share.err.person',
  'models.share_personal_only': 'tab.sistema.paid.share.err.personal_only',
  'models.all_projects_admin_only': 'tab.sistema.paid.allproj.err.admin_only',
  'models.all_projects_personal_only': 'tab.sistema.paid.allproj.err.personal_only',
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

/**
 * What the owner sees of a model's price (SPEC §373): where it comes from, when a source last confirmed it, the
 * cache prices, a change held back by the sanity check, and the source's figure beside a manual price.
 * `{sourceKey, when (epoch s or null), cache: {read, write} | null, manual, pending, seen}`; money is formatted by
 * the caller (it knows the language). Sources: openrouter | litellm-file | manual | null (typed when added).
 */
export function priceInfo(m) {
  const pr = (m && m.price) || {};
  const c = (m && m.cost) || {};
  const known = ['openrouter', 'litellm-file', 'manual', 'confirmed'];
  const src = known.includes(pr.source) ? pr.source : 'typed';
  const cache = c.cache_read_per_mtok != null || c.cache_write_per_mtok != null
    ? { read: c.cache_read_per_mtok ?? null, write: c.cache_write_per_mtok ?? null } : null;
  return { sourceKey: `tab.sistema.paid.price.src_${src.replace('-', '_')}`, when: pr.updated || null, cache,
    manual: !!pr.manual, pending: pr.pending || null, seen: pr.seen || null };
}

/** The state chip of a model: error > disabled > not synced > ok. */
export function modelState(m) {
  if (m && m.last_error) return { key: 'tab.sistema.paid.state.error', tone: 'bad' };
  if (m && m.enabled === false) return { key: 'tab.sistema.paid.state.disabled', tone: 'idle' };
  if (m && m.synced === false) return { key: 'tab.sistema.paid.state.unsynced', tone: 'warn' };
  return { key: 'tab.sistema.paid.state.ok', tone: 'ok' };
}

/**
 * One model's row of `GET /v1/models/paid/health` as `{key, tone, vars}` (a short, translatable
 * line), or null when nothing is known (LiteLLM unreachable, or the model is disabled).
 */
export function healthLine(h) {
  if (!h || h.enabled === false) return null;
  if (h.registered === null && h.key_allowed === null) return { key: 'tab.sistema.paid.health.unreachable', tone: 'idle', vars: {} };
  if (h.registered === false) return { key: 'tab.sistema.paid.health.not_registered', tone: 'bad', vars: {} };
  if (h.key_allowed === false) return { key: 'tab.sistema.paid.health.key_denied', tone: 'bad', vars: {} };
  if (h.key_allowed === null || h.key_allowed === undefined) return { key: 'tab.sistema.paid.health.unreachable', tone: 'idle', vars: {} };
  const c = h.last_call_error;
  if (c && c.status) return { key: 'tab.sistema.paid.health.refused', tone: 'warn', vars: { status: c.status } };
  return { key: 'tab.sistema.paid.health.all_good', tone: 'ok', vars: {} };
}

/** Index a health payload by model id. */
export function healthById(data) {
  const out = {};
  for (const m of (data && data.models) || []) out[m.id] = m;
  return out;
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

// ── the model picker (SPEC §194) ─────────────────────────────────────────────

/** Catalog rows marked `recommended` by the server. */
export function recommendedSet(results) {
  return new Set((results || []).filter(r => r && r.recommended).map(r => r.upstream));
}

/**
 * The picker's rows: filtered by the search text and by `only` (`all` | `rec` | `sel`), grouped by vendor —
 * vendors with recommended models first, then A–Z; inside a vendor recommended first, then newest.
 */
export function pickGroups(results, { q = '', only = 'all', picked = new Set() } = {}) {
  const needle = String(q || '').trim().toLowerCase();
  let rows = (results || []).filter(r => r && r.upstream
    && (!needle || `${r.label || ''} ${r.upstream}`.toLowerCase().includes(needle)));
  if (only === 'rec') rows = rows.filter(r => r.recommended);
  if (only === 'sel') rows = rows.filter(r => picked.has(r.upstream));
  const by = new Map();
  for (const r of rows) {
    const v = r.vendor || (r.upstream.includes('/') ? r.upstream.split('/')[0] : '');
    if (!by.has(v)) by.set(v, []);
    by.get(v).push(r);
  }
  const groups = [...by.entries()].map(([vendor, list]) => ({
    vendor,
    rec: list.filter(r => r.recommended).length,
    rows: list.slice().sort((a, b) => (b.recommended ? 1 : 0) - (a.recommended ? 1 : 0)
      || (b.created || 0) - (a.created || 0) || a.upstream.localeCompare(b.upstream)),
  }));
  groups.sort((a, b) => b.rec - a.rec || a.vendor.localeCompare(b.vendor));
  return groups;
}

/** What «Salva» will do: models to add, models to take away, the total ticked. */
export function pickSummary(picked, initial) {
  let add = 0;
  let remove = 0;
  for (const u of picked) if (!initial.has(u)) add++;
  for (const u of initial) if (!picked.has(u)) remove++;
  return { add, remove, total: picked.size, changed: add + remove > 0 };
}

/** What a row says about itself: can it be registered (a price), chat only (no tools), free, context. */
export function rowFacts(r) {
  return { priced: !!(r && r.cost), chatOnly: !!r && r.tools === false, free: !!r && r.free === true,
    ctx: r && r.context_window ? r.context_window : 0 };
}

/** `128000` → `128k`, `1000000` → `1M`. */
export function fmtCtx(n) {
  const v = Number(n) || 0;
  if (v >= 1e6) return `${Math.round(v / 1e5) / 10}M`.replace('.0M', 'M');
  return v >= 1000 ? `${Math.round(v / 1000)}k` : String(v || '');
}

// ── sharing a key (SPEC §200) ────────────────────────────────────────────────

/** `private` | `all` | `people` from a provider row's `shared_with` (null/[] / "all" / a list). */
export function shareMode(p) {
  const v = p && p.shared_with;
  if (v === 'all') return 'all';
  return Array.isArray(v) && v.length ? 'people' : 'private';
}

/**
 * Body of `PUT /v1/models/paid/providers/{id}/sharing`, or `{error: key}`.
 * `form`: `{mode: private|all|people, people: [ids], per_user: '12,5'}`. An empty per-person budget means no
 * per-person cap (the key's own monthly budget still binds everybody).
 */
export function sharingBody(form) {
  const mode = String((form && form.mode) || 'private');
  if (!['private', 'all', 'people'].includes(mode)) return { error: 'tab.sistema.paid.share.err.mode' };
  if (mode === 'private') return { body: { shared_with: null, per_user_monthly_budget: null } };
  const people = [...new Set((form.people || []).map(x => String(x).trim().toLowerCase()).filter(Boolean))];
  if (mode === 'people' && !people.length) return { error: 'tab.sistema.paid.share.err.nobody' };
  const raw = form.per_user;
  const cap = num(raw);
  if (cap !== null && (!finite(cap) || cap <= 0)) return { error: 'tab.sistema.paid.share.err.budget' };
  return { body: { shared_with: mode === 'all' ? 'all' : people, per_user_monthly_budget: cap } };
}

/** A person's month on a key against the per-person budget: `{spent, budget, pct, over}` (budget '' = none). */
export function personLine(spent, budget, currency, lang) {
  const b = Number(budget) || 0;
  const s = Number(spent) || 0;
  return { spent: fmtMoney(s, currency || 'USD', lang), budget: b > 0 ? fmtMoney(b, currency || 'USD', lang) : '',
    pct: b > 0 ? Math.min(100, Math.round((s / b) * 100)) : null, over: b > 0 && s >= b };
}

/** Display name of a person id from the `people` list (the id when unknown). */
export function personName(people, id) {
  const x = (people || []).find(r => r && r.id === id);
  return (x && x.name) || id;
}

// ── «Usa in tutti i progetti» (SPEC §73.9) ─────────────────────────────────────────────────────────

/** How many of the Personal keys are extended to every project: `none` | `some` | `all` (`none` when there are no keys). */
export function allProjectsState(providers) {
  const mine = (providers || []).filter(p => p && !p.space_id);
  const on = mine.filter(p => p.all_projects).length;
  return !mine.length || !on ? 'none' : on === mine.length ? 'all' : 'some';
}
