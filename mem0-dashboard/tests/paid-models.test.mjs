// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of the «Modelli API a pagamento» card helpers (js/tabs/paid-models-model.js). Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as P from '../js/tabs/paid-models-model.js';

const DATA = {
  providers: [
    { id: 'p1', kind: 'anthropic', label: 'Work', key_hint: 'ab12', monthly_budget: 20, currency: 'USD', spent_month: 5 },
    { id: 'p2', kind: 'openrouter', label: '', key_hint: 'cd34', monthly_budget: 10, currency: 'USD', spent_month: 12 },
  ],
  models: [
    { id: 'anthropic/model-x', provider_id: 'p1', label: 'Model X', uses: ['chat'], enabled: true, synced: true },
    { id: 'openrouter/vendor/m', provider_id: 'p2', uses: ['code'], enabled: false, synced: true },
    { id: 'openai/old', provider_id: 'gone', uses: ['chat'], enabled: true, synced: false },
  ],
};

test('models grouped under their provider, orphans last', () => {
  const g = P.groupModels(DATA);
  assert.deepEqual(g.map(x => x.provider && x.provider.id), ['p1', 'p2', null]);
  assert.deepEqual(g[0].models.map(m => m.id), ['anthropic/model-x']);
  assert.deepEqual(g[2].models.map(m => m.id), ['openai/old']);
  assert.deepEqual(P.groupModels({}), []);
});

test('budget line and over-budget flag', () => {
  const a = P.budgetLine(DATA.providers[0], 'en');
  assert.equal(a.pct, 25);
  assert.equal(a.over, false);
  assert.equal(a.spent, '$5.00');
  assert.equal(a.budget, '$20.00');
  const b = P.budgetLine(DATA.providers[1], 'en');
  assert.equal(b.pct, 100);
  assert.equal(b.over, true);
  assert.equal(P.budgetLine({ spent_month: 1 }, 'en').pct, null);
});

test('model state: error > disabled > not synced > ok', () => {
  assert.equal(P.modelState({ last_error: 'x', enabled: false }).key, 'tab.sistema.paid.state.error');
  assert.equal(P.modelState({ enabled: false }).key, 'tab.sistema.paid.state.disabled');
  assert.equal(P.modelState({ synced: false }).key, 'tab.sistema.paid.state.unsynced');
  assert.equal(P.modelState({ enabled: true, synced: true }).key, 'tab.sistema.paid.state.ok');
});

test('provider body validation', () => {
  assert.equal(P.providerBody({ kind: 'other', api_key: 'k', monthly_budget: '5' }).error, 'tab.sistema.paid.err.kind');
  assert.equal(P.providerBody({ kind: 'openai', api_key: '  ', monthly_budget: '5' }).error, 'tab.sistema.paid.err.key_missing');
  assert.equal(P.providerBody({ kind: 'openai', api_key: 'k', monthly_budget: '0' }).error, 'tab.sistema.paid.err.budget');
  assert.equal(P.providerBody({ kind: 'openai', api_key: 'k', monthly_budget: 'abc' }).error, 'tab.sistema.paid.err.budget');
  assert.deepEqual(P.providerBody({ kind: 'openai', api_key: ' sk-test ', monthly_budget: '12,5', currency: 'EUR', label: ' Mine ' }).body,
    { kind: 'openai', api_key: 'sk-test', monthly_budget: 12.5, currency: 'EUR', label: 'Mine' });
  assert.equal(P.providerBody({ kind: 'openai', api_key: 'k', monthly_budget: '5', currency: 'XXX' }).body.currency, 'USD');
});

test('catalog prefill and model body', () => {
  const priced = { upstream: 'vendor/m', label: 'M', context_window: 128000, cost: { input_per_mtok: 1, output_per_mtok: 2 } };
  assert.deepEqual(P.prefillCost(priced), { input: '1', output: '2', known: true });
  assert.deepEqual(P.prefillCost({ upstream: 'x' }), { input: '', output: '', known: false });
  // no price → required
  assert.equal(P.modelBody('p1', { upstream: 'x' }, { uses: ['chat'] }).error, 'tab.sistema.paid.err.cost_required');
  assert.equal(P.modelBody('p1', null, { uses: ['chat'] }).error, 'tab.sistema.paid.err.upstream');
  assert.equal(P.modelBody('', priced, {}).error, 'tab.sistema.paid.err.provider');
  assert.equal(P.modelBody('p1', priced, { uses: [], input_per_mtok: '1', output_per_mtok: '2' }).error, 'tab.sistema.paid.err.uses');
  const r = P.modelBody('p2', priced, { uses: ['chat', 'code'], code_roles: [], input_per_mtok: '1', output_per_mtok: '2,5', label: '' });
  assert.deepEqual(r.body, { provider_id: 'p2', upstream: 'vendor/m', uses: ['chat', 'code'],
    cost: { input_per_mtok: 1, output_per_mtok: 2.5 }, label: 'M', code_roles: ['executor'], context_window: 128000 });
  const chatOnly = P.modelBody('p2', priced, { uses: ['chat'], input_per_mtok: '0', output_per_mtok: '0' });
  assert.equal(chatOnly.body.code_roles, undefined);
});

test('catalog search and error keys', () => {
  const list = [{ upstream: 'vendor/alpha', label: 'Alpha' }, { upstream: 'vendor/beta' }, { label: 'no id' }];
  assert.deepEqual(P.filterCatalog(list, 'ALP').map(r => r.upstream), ['vendor/alpha']);
  assert.equal(P.filterCatalog(list, '').length, 2);
  assert.equal(P.errorKey('models.key_invalid'), 'tab.sistema.paid.err.key_invalid');
  assert.equal(P.errorKey('models.web_only'), 'tab.sistema.paid.err.web_only');
  assert.equal(P.errorKey('nope'), null);
});

// SPEC §73: whose keys the page shows — Personal, then the spaces the person manages
test('keyScopes: Personal first, then only the work spaces the person manages', () => {
  const spaces = [
    { id: 'personal:alice', kind: 'personal', role: 'owner', name: 'Personale' },
    { id: 'ws_A', kind: 'work', role: 'owner', name: 'Acme' },
    { id: 'ws_B', kind: 'work', role: 'member', name: 'Beta' },
    { id: 'ws_C', kind: 'work', role: 'admin', name: '' },
  ];
  assert.deepEqual(P.keyScopes(spaces, true), [
    { id: '', name: '', personal: true },
    { id: 'ws_A', name: 'Acme', personal: false },
    { id: 'ws_C', name: 'ws_C', personal: false },
  ]);
  assert.deepEqual(P.keyScopes(spaces, false), [{ id: '', name: '', personal: true }]);
  assert.deepEqual(P.keyScopes(null, true), [{ id: '', name: '', personal: true }]);
});

test('Gemini is a provider kind, and the new error codes are translated', () => {
  assert.ok(P.KINDS.includes('gemini'));
  assert.ok(P.KINDS.includes('mistral'));
  assert.equal(P.errorKey('models.space_manager'), 'tab.sistema.paid.err.space_manager');
  assert.equal(P.errorKey('models.too_many'), 'tab.sistema.paid.err.limit');
});

// ── sharing a key (SPEC §200) ───────────────────────────────────────────────

test('share mode from a provider row', () => {
  assert.equal(P.shareMode({ shared_with: [] }), 'private');
  assert.equal(P.shareMode({}), 'private');
  assert.equal(P.shareMode({ shared_with: 'all' }), 'all');
  assert.equal(P.shareMode({ shared_with: ['bob'] }), 'people');
});

test('sharing body: private clears the budget, people need one person, the budget is optional but positive', () => {
  assert.deepEqual(P.sharingBody({ mode: 'private', per_user: '5' }).body, { shared_with: null, per_user_monthly_budget: null });
  assert.equal(P.sharingBody({ mode: 'people', people: [] }).error, 'tab.sistema.paid.share.err.nobody');
  assert.equal(P.sharingBody({ mode: 'nope' }).error, 'tab.sistema.paid.share.err.mode');
  assert.equal(P.sharingBody({ mode: 'all', per_user: '0' }).error, 'tab.sistema.paid.share.err.budget');
  assert.equal(P.sharingBody({ mode: 'all', per_user: 'abc' }).error, 'tab.sistema.paid.share.err.budget');
  assert.deepEqual(P.sharingBody({ mode: 'all', per_user: '' }).body, { shared_with: 'all', per_user_monthly_budget: null });
  assert.deepEqual(P.sharingBody({ mode: 'all', per_user: '7,5' }).body, { shared_with: 'all', per_user_monthly_budget: 7.5 });
  assert.deepEqual(P.sharingBody({ mode: 'people', people: ['Bob', 'bob', ' cleo '], per_user: '3' }).body,
    { shared_with: ['bob', 'cleo'], per_user_monthly_budget: 3 });
});

test('a person\'s line against the per-person budget', () => {
  const a = P.personLine(1.5, 3, 'USD', 'en');
  assert.deepEqual([a.spent, a.budget, a.pct, a.over], ['$1.50', '$3.00', 50, false]);
  assert.equal(P.personLine(3, 3, 'USD', 'en').over, true);
  assert.equal(P.personLine(4, null, 'USD', 'en').pct, null);
  assert.equal(P.personLine(4, null, 'USD', 'en').budget, '');
});

test('person names fall back to the id; sharing errors have translations', () => {
  assert.equal(P.personName([{ id: 'bob', name: 'Bob' }], 'bob'), 'Bob');
  assert.equal(P.personName([], 'cleo'), 'cleo');
  assert.equal(P.errorKey('models.share_admin_only'), 'tab.sistema.paid.share.err.admin_only');
});

test('health line: denied key, unregistered, refused at the last try, ready, nothing known', () => {
  assert.equal(P.healthLine({ id: 'a', enabled: true, registered: true, key_allowed: false }).key, 'tab.sistema.paid.health.key_denied');
  assert.equal(P.healthLine({ id: 'a', enabled: true, registered: false, key_allowed: false }).key, 'tab.sistema.paid.health.not_registered');
  const r = P.healthLine({ id: 'a', enabled: true, registered: true, key_allowed: true, last_call_error: { status: 403 } });
  assert.deepEqual([r.key, r.vars.status], ['tab.sistema.paid.health.refused', 403]);
  assert.equal(P.healthLine({ id: 'a', enabled: true, registered: true, key_allowed: true }).tone, 'ok');
  assert.equal(P.healthLine({ id: 'a', enabled: true, registered: true, key_allowed: null }).tone, 'idle');
  assert.equal(P.healthLine({ id: 'a', enabled: true, registered: null, key_allowed: null }).tone, 'idle');
  assert.equal(P.healthLine({ id: 'a', enabled: false, registered: true, key_allowed: false }), null);
  assert.equal(P.healthLine(undefined), null);
  assert.deepEqual(Object.keys(P.healthById({ models: [{ id: 'x' }, { id: 'y' }] })), ['x', 'y']);
  assert.equal(P.errorKey('models.litellm_admin'), 'tab.sistema.paid.err.litellm_admin');
});

test('price info: source, cache prices, held-back change, manual lock (SPEC 372)', () => {
  const live = P.priceInfo({ cost: { input_per_mtok: 1, output_per_mtok: 2, cache_read_per_mtok: 0.1, cache_write_per_mtok: 1.25 },
    price: { source: 'openrouter', updated: 1700000000, manual: false, pending: null } });
  assert.equal(live.sourceKey, 'tab.sistema.paid.price.src_openrouter');
  assert.deepEqual(live.cache, { read: 0.1, write: 1.25 });
  assert.equal(live.when, 1700000000);
  assert.equal(P.priceInfo({ cost: { input_per_mtok: 1, output_per_mtok: 2 }, price: { source: 'litellm-file' } }).sourceKey,
    'tab.sistema.paid.price.src_litellm_file');
  const typed = P.priceInfo({ cost: { input_per_mtok: 1, output_per_mtok: 2 }, price: { source: null } });
  assert.equal(typed.sourceKey, 'tab.sistema.paid.price.src_typed');
  assert.equal(typed.cache, null);
  const held = P.priceInfo({ cost: {}, price: { source: 'manual', manual: true,
    pending: { price: { input_per_mtok: 40, output_per_mtok: 2 } }, seen: { price: { input_per_mtok: 3 } } } });
  assert.ok(held.manual && held.pending.price.input_per_mtok === 40 && held.seen.price.input_per_mtok === 3);
  assert.equal(P.priceInfo({}).sourceKey, 'tab.sistema.paid.price.src_typed');          // an old server: no `price`
});

test('OpenRouter privacy switches and the ZDR warning are rendered (SPEC §374)', async () => {
  const src = (await import('node:fs')).readFileSync(new URL('../js/tabs/paid-models.js', import.meta.url), 'utf8');
  assert.match(src, /data-paid-privacy="\$\{escHtml\(key\)\}"/);
  assert.match(src, /\/privacy`/);
  assert.match(src, /m\.zdr_blocked/);
  const en = JSON.parse((await import('node:fs')).readFileSync(new URL('../locales/en.json', import.meta.url), 'utf8'));
  const it = JSON.parse((await import('node:fs')).readFileSync(new URL('../locales/it.json', import.meta.url), 'utf8'));
  for (const k of ['deny', 'deny_hint', 'zdr', 'zdr_hint', 'saved', 'zdr_blocked']) {
    assert.ok(en.tab.sistema.paid.orprivacy[k] && it.tab.sistema.paid.orprivacy[k], k);
  }
});

// ── «Usa in tutti i progetti» (SPEC §73.9) ──────────────────────────────────
test('all-projects state: none / some / all of the personal keys', () => {
  assert.equal(P.allProjectsState([]), 'none');
  assert.equal(P.allProjectsState([{ id: 'a' }, { id: 'b' }]), 'none');
  assert.equal(P.allProjectsState([{ id: 'a', all_projects: true }, { id: 'b' }]), 'some');
  assert.equal(P.allProjectsState([{ id: 'a', all_projects: true }, { id: 'b', all_projects: true }]), 'all');
  assert.equal(P.allProjectsState([{ id: 's', space_id: 'ws_x' }]), 'none');
});
