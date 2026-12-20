// SPDX-License-Identifier: MPL-2.0
/**
 * Model choice in the web chat (SPEC §25.4, P3 §6) — the pure part: registry
 * rows → menu options, paid confirmation once per conversation, the cost of
 * a paid turn. No DOM: unit-tested in tests/models.test.mjs.
 *
 * «Automatico» = no `model` field on the turn: the server routes. Paid models
 * are listed only for the people allowed to use them (the server decides);
 * the client only shows the badge, the cost and asks before the first paid
 * turn of each conversation.
 */

import { reasoningCaps } from './reasoning.js';
import { styleCaps } from './style.js';

export const AUTO = '';
export const MAX_CONFIRMED = 200;

/**
 * Where a model answers from — the picker's compact tag, the same rule as
 * the Android apps' `ModelLocation` (core/model/ModelLocation.kt): any cloud
 * or paid model is an `api`, everything else runs on the owner's own
 * `server`. `local` (on-device) is not derived from a registry row — the web
 * client has no on-device models today.
 */
export const LOCATION = { SERVER: 'server', LOCAL: 'local', API: 'api' };

export function modelLocation(cloud, paid) {
  return (cloud || paid) ? LOCATION.API : LOCATION.SERVER;
}

/**
 * The picker's one line of a model, the same in ERI Chat, ERI Code and the phone apps:
 * «Qwen 3.8 27B - locale», «Claude Opus 5.5 - API». The server names the model with where it runs;
 * `tag` (the location's word) completes a name that came without it (an older server).
 */
const SUFFIXED = /\s[-\u2013\u00b7]\s*(locale|local|api|telefono|phone|server)$/i;
export function pickerText(label, tag) {
  const l = String(label || '');
  return !tag || SUFFIXED.test(l) ? l : `${l} - ${tag}`;
}

const num = v => (v === null || v === undefined || v === '' || !Number.isFinite(Number(v)) ? null : Number(v));

/**
 * A money amount: `0.0123, 'USD', 'it'` → `0,012 $`. Small amounts keep three
 * decimals (a chat turn costs fractions of a cent), larger ones two.
 */
export function fmtMoney(amount, currency, lang) {
  const a = Number(amount) || 0;
  const cur = /^[A-Z]{3}$/.test(String(currency || '')) ? currency : 'USD';
  const digits = a !== 0 && Math.abs(a) < 1 ? 3 : 2;
  try {
    return new Intl.NumberFormat(lang || 'en', {
      style: 'currency', currency: cur, currencyDisplay: 'narrowSymbol',
      minimumFractionDigits: 2, maximumFractionDigits: digits,
    }).format(a);
  } catch {
    return `${a.toFixed(digits)} ${cur}`;
  }
}

/**
 * A per-million-token price: whole amounts without decimals («2 $»), others with at least two and at most four
 * («0,10 $», «0,075 $»). `display`: `narrowSymbol` (the line) or `name` (the spoken form for screen readers).
 */
export function fmtPrice(amount, currency, lang, display = 'narrowSymbol') {
  const a = Number(amount) || 0;
  const cur = /^[A-Z]{3}$/.test(String(currency || '')) ? currency : 'USD';
  const whole = Number.isInteger(a);
  try {
    return new Intl.NumberFormat(lang || 'en', {
      style: 'currency', currency: cur, currencyDisplay: display,
      minimumFractionDigits: whole ? 0 : 2, maximumFractionDigits: whole ? 0 : 4,
    }).format(a);
  } catch {
    return `${a} ${cur}`;
  }
}

/**
 * What a picker row says about the cost of a model, from the registry row the server sent (the price it applies):
 * `{text, aria, title}` or null. An API model with a known price: «$2 / $10 per M» (input / output); the cache
 * read price only in `title` (the detail). A local model: «free». Unknown price (or zero both ways): null, never «0».
 * `t` is the page's translator.
 */
export function priceLine(o, lang, t) {
  if (!o) return null;
  if (!(o.paid || o.cloud)) return o.location === LOCATION.API ? null : { text: t('tab.chat.models.price_free'), aria: t('tab.chat.models.price_free'), title: '' };
  const c = o.cost;
  const i = c ? num(c.input_per_mtok) : null;
  const out = c ? num(c.output_per_mtok) : null;
  if (i === null || out === null || (i === 0 && out === 0) || i < 0 || out < 0) return null;
  const cur = c.currency;
  const text = t('tab.chat.models.price', { input: fmtPrice(i, cur, lang), output: fmtPrice(out, cur, lang) });
  const aria = t('tab.chat.models.price_aria', {
    input: fmtPrice(i, cur, lang, 'name'), output: fmtPrice(out, cur, lang, 'name') });
  const rd = num(c.cache_read_per_mtok);
  const title = aria + (rd !== null && rd >= 0 ? ` (${t('tab.chat.models.price_cache', { price: fmtPrice(rd, cur, lang) })})` : '');
  return { text, aria, title };
}

/** `{input_per_mtok, output_per_mtok, currency}` → `{input, output}` formatted, or null. */
export function costPerMtok(cost, lang) {
  if (!cost) return null;
  const i = num(cost.input_per_mtok);
  const o = num(cost.output_per_mtok);
  if (i === null && o === null) return null;
  return { input: fmtMoney(i || 0, cost.currency, lang), output: fmtMoney(o || 0, cost.currency, lang) };
}

/**
 * ONE registry row → ONE picker option, for every surface (ERI Chat's menu and ERI Code's choices are both built from this: the
 * catalog has one row schema, `surface` says what each surface does with it). `key` = `id`.
 */
export function rowOption(r) {
  const cloud = r.cloud === true || r.paid === true;
  return { key: String(r.id), auto: false, label: r.label || r.id, paid: r.paid === true,
    available: r.available !== false, reason: r.reason || '', cost: r.cost || null, costNote: r.cost_note || '',
    // SPEC §73: a cloud model (the turn leaves this server) and whose key it is
    cloud, vendor: r.vendor || '', spaceKey: r.key === 'space', description: r.description || null,
    // the picker's tag (SERVER/LOCAL/API) — LOCAL is never set from a registry row
    location: modelLocation(cloud, r.paid === true), thinking: reasoningCaps(r), style: styleCaps(r), capsKnown: typeof r.supports_thinking === 'boolean' };
}

/** What each surface does with the catalog when the server sent no `surface` (an older one): the same defaults as the apps'. */
export const SURFACE_DEFAULTS = {
  chat: { name: 'chat', sliders: { reasoning: true, style: true }, default_row: true, pins: true, on_device: true, roles: [] },
  code: { name: 'code', sliders: { reasoning: true, style: false }, default_row: false, pins: true, on_device: false, roles: ['executor', 'planner'] },
};

/** The catalog's `surface` block for `use` (`chat` | `code`), or the defaults of that surface. */
export function catalogSurface(registry, use) {
  const d = SURFACE_DEFAULTS[use] || SURFACE_DEFAULTS.chat;
  const s = registry && !Array.isArray(registry) && registry.surface;
  if (!s || typeof s !== 'object') return { ...d, sliders: { ...d.sliders }, roles: [...d.roles] };
  return { ...d, ...s, sliders: { ...d.sliders, ...(s.sliders || {}) }, roles: Array.isArray(s.roles) ? s.roles : [...d.roles] };
}

/**
 * `GET /v1/models/registry?use=chat` → the menu: «Automatico» first, then the
 * chat models in the server's order. Rows: `{key, label, paid, available,
 * reason, cost, costNote}`.
 */
export function chatModelOptions(registry) {
  const rows = Array.isArray(registry) ? registry : (registry && (registry.results || registry.models)) || [];
  // SPEC §123: each option carries its reasoning caps (null = no reasoning selector)
  const autoCaps = registry && !Array.isArray(registry) ? reasoningCaps(registry.default_model || registry.auto) : null;
  // «Automatico» is the default model, named: «Qwen 3.8 27B - locale» (an older server: no name, «Automatico»)
  const autoName = registry && !Array.isArray(registry) && registry.default_model ? registry.default_model.label || '' : '';
  const out = [{ key: AUTO, auto: true, label: autoName, paid: false, available: true, reason: '', cost: null, costNote: '',
    thinking: autoCaps,
    style: registry && !Array.isArray(registry) ? styleCaps(registry.default_model || registry.auto) : null, capsKnown: !!(registry && !Array.isArray(registry) && (registry.default_model || registry.auto)) }];
  const seen = new Set();
  for (const r of rows) {
    if (!r || !r.id || seen.has(r.id)) continue;
    seen.add(r.id);
    out.push(rowOption(r));
  }
  return out;
}

/** The option of `key` (unknown or unavailable → «Automatico»). */
export function pickOption(options, key) {
  const o = (options || []).find(x => x.key === key);
  return o && o.available ? o : (options || [])[0] || null;
}

/**
 * The `model` field of a turn: an explicit choice wins; otherwise the «Ragiona»
 * toggle picks the reasoning model; otherwise none (the server routes).
 */
export function turnModel(choice, reason, reasoningModel) {
  if (choice) return choice;
  return reason && reasoningModel ? reasoningModel : '';
}

/** A paid model needs the confirmation before the first paid turn of this conversation. */
export function needsPaidConfirm(option, convId, confirmed) {
  if (!option || !option.paid) return false;
  return !(confirmed || []).includes(convId || '');
}

export function parseConfirmed(raw) {
  try {
    const v = JSON.parse(raw || '[]');
    return Array.isArray(v) ? v.filter(x => typeof x === 'string' && x).slice(-MAX_CONFIRMED) : [];
  } catch { return []; }
}

export function rememberConfirmed(list, convId) {
  if (!convId) return list || [];
  return (list || []).filter(x => x !== convId).concat([convId]).slice(-MAX_CONFIRMED);
}

/** `timings.paid` of a `done` message (or of a stored message) → `{model, amount, currency}` or null. */
export function paidCost(timings) {
  const p = timings && timings.paid;
  if (!p || typeof p !== 'object') return null;
  const amount = num(p.cost);
  if (amount === null) return null;
  return { model: p.model || '', amount, currency: p.currency || 'USD', input: num(p.input) || 0, output: num(p.output) || 0 };
}

/** `GET /v1/models/paid/usage?ref=…` → the conversation total `{amount, currency}` or null. */
export function usageTotal(u) {
  const tot = u && u.total;
  const amount = tot ? num(tot.amount) : null;
  return amount === null ? null : { amount, currency: tot.currency || 'USD' };
}
