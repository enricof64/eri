// SPDX-License-Identifier: MPL-2.0
// ERI Finance web, Assets of SPEC 922 (the ERI store): list with debt/equity, one asset's page, estimate banner, household block, paths, actions.
// Invented data; the actions run against a fake client, no DOM.
import test from 'node:test';
import assert from 'node:assert/strict';
import { makeH } from './_finance-h.mjs';
import { viewPath } from '../js/finance/contract.js';
import { isRich, renderList, renderDetail, renderHouseholdAssets, createAssetsTab } from '../js/finance/assets-tab.js';

const h = makeH('en');
const hi = makeH('it');
const meta = { provider: 'eri', as_of: '2026-10-12', currency: 'EUR', capabilities: { assets: true, asset_valuations: true } };
const basis = { includes: ['Seaside flat (2026-10-01)'], excludes: ['liabilities'], source: 'ERI assets', as_of: '2026-10-01', note: '' };
const flat = { scope: 'person:alice', id: 'ast_1', name: 'Seaside flat', category: 'real_estate', subtype: 'rental', currency: 'EUR', status: 'held', value: 150000, value_total: 300000, value_as_of: '2026-10-01',
  value_kind: 'declared', stale: false, my_share_percent: 50, debt: 80000, equity: 70000, ltv: 53.33,
  pending_estimate: { id: 7, date: '2026-10-10', amount: 160000, currency: 'EUR', source: 'provider:x', kind: 'estimate', accepted: false, low: 150000, high: 170000 } };
const watch = { id: 'ast_2', name: 'Dive watch', category: 'watch', currency: 'CHF', status: 'held', value: null, value_as_of: null, stale: true };
const assets = { meta, assets: [flat, watch], totals: [{ currency: 'EUR', value: 150000, count: 1 }], basis };
const debts = { meta, liabilities: [{ id: 'l1', name: 'Mortgage Alpha', currency: 'EUR', principal_residual: 80000, rate_annual: 3.5, rate_kind: 'fixed', instalment: 700, instalment_every: 'month', asset_ids: ['ast_1'] }], totals: [], basis };

test('the rich screens apply only when the server declares the valuation history', () => {
  assert.equal(isRich(assets), true);
  assert.equal(isRich({ meta: { capabilities: { assets: true } } }), false);
  assert.equal(isRich(null), false);
});

test('the list: debt, equity and LTV on the row, a pending estimate chip, no value is a word, never a zero', () => {
  const html = renderList({ assets, liabilities: debts }, {}, h);
  assert.doesNotMatch(html, /NaN|undefined|\[object|>null<|Infinity/);
  for (const t of ['Seaside flat', 'Dive watch', 'Mortgage Alpha', 'Estimate waiting', '50% yours', 'Equity', 'LTV', 'No valuation', 'data-fx-as-open="ast_1"', 'data-fx-as-add']) assert.ok(html.includes(t), t);
  assert.match(html, /3\.5% fixed/);
  assert.match(renderList({ assets: { meta, assets: [], totals: [], basis }, liabilities: null }, { as: { form: true } }, h), /No assets yet[\s\S]*fx-as-name/);
  assert.match(renderList({ assets, liabilities: debts }, {}, hi), /Immobile/);
});

test('one asset: value, estimate banner with approve and ignore, debt block, rental figures with nulls as dashes, unconfirmed movements', () => {
  const d = { asset: flat, valuations: { meta, asset_id: 'ast_1', valuations: [{ id: 7, date: '2026-10-10', amount: 160000, currency: 'EUR', source: 'provider:x', kind: 'estimate', accepted: false },
    { id: 1, date: '2026-10-01', amount: 300000, currency: 'EUR', source: 'manual', kind: 'declared', accepted: true }], basis },
  profitability: { meta: { ...meta, warnings: ['no down payment and no positive equity: cash-on-cash is not computed'] }, asset_id: 'ast_1', date_from: '2026-01-01', date_to: '2026-12-31', currency: 'EUR',
    rent_received: 9000, noi: 8000, gross_yield: 6, net_yield: null, cash_on_cash: null, versus_expected: 0.05, vacancy_months: ['2026-02'], n_confirmed: 9, n_unconfirmed: 2, basis },
  transactions: { meta, asset_id: 'ast_1', n_confirmed: 1, n_unconfirmed: 1, transactions: [{ id: 't1', link_id: 1, day: '2026-03-05', amount: 900, description: 'RENT', cost_kind: 'rent', origin: 'rule', confirmed: false }] },
  documents: { meta, asset_id: 'ast_1', documents: [{ id: 'paperless:1', role: 'invoice', available: true, title: 'Plumber invoice', amount: 80, state: 'unpaid' }, { id: 'paperless:2', role: 'deed', available: false }] },
  reconciliation: { pairs: [{ document_id: 'paperless:1', transaction_id: 't9', amount: 80, score: 0.9 }] } };
  const html = renderDetail(d, {}, h);
  assert.doesNotMatch(html, /NaN|undefined|\[object|>null<|Infinity/);
  for (const t of ['Seaside flat', 'data-fx-as-accept="7"', 'data-fx-as-ignore="7"', 'Debt', '53.3%', 'Rent received', 'Net yield', 'Cash on cash', 'No rent received in: 2026-02', '2 waiting for confirmation',
    'data-fx-as-confirm', 'To confirm', 'Unpaid', 'data-fx-as-pay="paperless:1|t9"', 'A linked document is unavailable', 'data-fx-as-setvalue']) assert.ok(html.includes(t), t);
  assert.match(html, /—/);
  assert.doesNotMatch(renderDetail({ asset: { ...flat, subtype: 'residence_primary', pending_estimate: null, debt: null }, valuations: null }, {}, h), /Rent received|Debt|data-fx-as-accept/);
  // a Wealthfolio asset without ERI details (no scope): nothing that writes is offered
  assert.doesNotMatch(renderDetail({ asset: { ...flat, scope: undefined }, valuations: null }, {}, h), /data-fx-as-setvalue|data-fx-as-accept/);
});

test('the household block: owners who did not agree have no figure', () => {
  const rows = [{ id: 'ast_9', name: 'Family flat', category: 'real_estate', currency: 'EUR', counted: 120000, owners: [
    { person: 'carol', share_percent: 60, shared: true, value: 120000 }, { person: 'dave', share_percent: null, shared: false, value: null }] }];
  const html = renderHouseholdAssets(rows, h);
  assert.match(html, /Shared assets/); assert.match(html, /not shared/); assert.match(html, /carol/); assert.doesNotMatch(html, /NaN|null/);
  assert.equal(renderHouseholdAssets([], h), ''); assert.equal(renderHouseholdAssets(undefined, h), '');
  assert.match(renderHouseholdAssets(rows, hi), /Beni in comune/);
});

test('paths: the reads of one asset, the reconciliation and the two writes; nothing else', () => {
  assert.equal(viewPath('assets/ast_1/valuations'), '/v1/finance/view/assets/ast_1/valuations');
  assert.equal(viewPath('assets/ast_1/profitability', { from: '2026-01-01', to: '2026-12-31', junk: 1 }), '/v1/finance/view/assets/ast_1/profitability?from=2026-01-01&to=2026-12-31');
  assert.equal(viewPath('assets/ast_1/transactions', { confirmed: false }), '/v1/finance/view/assets/ast_1/transactions?confirmed=false');
  assert.equal(viewPath('assets/reconciliation', { asset: 'ast_1' }), '/v1/finance/view/assets/reconciliation?asset=ast_1');
  assert.equal(viewPath('assets/household'), '/v1/finance/view/assets/household');
  assert.equal(viewPath('assets/write'), '/v1/finance/view/assets/write');
  assert.equal(viewPath('assets/prepare'), '/v1/finance/view/assets/prepare');
  assert.throws(() => viewPath('assets/a/b/c'));
  assert.throws(() => viewPath('assets/a/delete'));
});

test('the actions: one assets/write each, a 409 says the data moved, and the screen reloads', async () => {
  const sent = []; let reloads = 0; const st = {};
  const mk = fail => createAssetsTab({ st, h, get: async () => ({}), reload: async () => { reloads++; },
    client: { post: async (name, body) => { sent.push([name, body]); if (fail) throw Object.assign(new Error('x'), { status: 409 }); return { message: 'Value recorded.' }; } } });
  const tab = mk(false);
  st.as = { open: 'ast_1' };
  await tab.write('asset_accept_estimate', { asset: 'ast_1', valuation_id: 7 });
  assert.deepEqual(sent[0], ['assets/write', { operation: 'asset_accept_estimate', args: { asset: 'ast_1', valuation_id: 7 } }]);
  assert.equal(st.as.msg, 'Value recorded.'); assert.equal(reloads, 1);
  await mk(true).write('asset_set_value', { asset: 'ast_1', amount: '5' });
  assert.match(st.as.msg, /changed meanwhile/); assert.equal(reloads, 2);
  assert.equal(tab.handle({ target: { closest: () => null } }), false);
});

test('a Wealthfolio asset without ERI details offers to attach them, and nothing that writes before', () => {
  const wf = { id: 'p1', name: 'City garage', category: 'real_estate', currency: 'EUR', value: 18000, value_as_of: '2026-10-01', stale: false };
  const html = renderDetail({ asset: wf }, {}, h);
  for (const t of ['Add your own details', 'data-fx-as-attach="p1"', 'data-fx-as-aname="City garage"', 'Main home']) assert.ok(html.includes(t), t);
  assert.doesNotMatch(html, /data-fx-as-setvalue/);
  assert.doesNotMatch(renderDetail({ asset: { ...wf, category: 'watch' } }, {}, h), /Main home/);                // a subtype is for property only
  assert.doesNotMatch(renderDetail({ asset: flat }, {}, h), /data-fx-as-attach/);
});

test('the attach action creates the sidecar from the asset shown, with its Wealthfolio id', async () => {
  const sent = []; const st = { as: { open: 'p1' } };
  const tab = createAssetsTab({ st, h, get: async () => ({}), reload: async () => {}, client: { post: async (n, b) => { sent.push([n, b]); return {}; } } });
  const btn = { dataset: { fxAsAttach: 'p1', fxAsAname: 'City garage', fxAsAcat: 'real_estate', fxAsAccy: 'EUR' } };
  assert.equal(tab.handle({ target: { closest: sel => (sel === '[data-fx-as-attach]' ? btn : null) } }), true);
  await new Promise(r => setTimeout(r, 0));
  assert.deepEqual(sent[0], ['assets/write', { operation: 'asset_create', args: { name: 'City garage', category: 'real_estate', currency: 'EUR', provider_asset_id: 'p1' } }]);
});

test('estimates: only when the server has providers on; suggested, health, per-asset turn on and off, ask now', () => {
  const prov = { enabled: true, providers: [{ id: 'metals', categories: ['precious_metal'], needs: ['metal', 'weight_g'], suggested: true, on: true, health: { state: 'error', last_error: 'RateLimited' } },
    { id: 'other', categories: ['precious_metal'], needs: [], suggested: false, on: false, health: null }] };
  const html = renderDetail({ asset: flat, providers: prov }, {}, h);
  for (const t of ['Estimates', 'Suggested', 'Not answering', 'data-fx-as-est="metals|off"', 'data-fx-as-est="other|on"', 'data-fx-as-refresh', 'needs: metal, weight_g']) assert.ok(html.includes(t), t);
  assert.doesNotMatch(renderDetail({ asset: flat, providers: { enabled: false, providers: prov.providers } }, {}, h), /data-fx-as-refresh/);
  assert.doesNotMatch(renderDetail({ asset: flat, providers: { enabled: true, providers: [{ ...prov.providers[1] }] } }, {}, h), /data-fx-as-refresh/);
  assert.equal(viewPath('assets/providers', { category: 'watch', asset: 'a 1' }), '/v1/finance/view/assets/providers?category=watch&asset=a%201');
});

test('the project block: refs of the finance_asset links, names for the own, a neutral line for the rest', async () => {
  const { assetRefs, renderProjectAssets, mountProjectAssets } = await import('../js/finance/project-assets.js');
  const t = (k) => h.t(k);
  const project = { links: [{ kind: 'repo', ref: 'x' }, { kind: 'finance_asset', ref: 'ast_1' }, { kind: 'finance_asset', ref: 'ast_1' }, { kind: 'finance_asset', ref: 'ast_2' }] };
  assert.deepEqual(assetRefs(project), ['ast_1', 'ast_2']); assert.deepEqual(assetRefs({}), []);
  const html = renderProjectAssets(['ast_1', 'ast_2'], { ast_1: { available: true, name: 'Seaside flat', category: 'real_estate' }, ast_2: { available: false } }, t);
  assert.ok(html.includes('Seaside flat') && html.includes('Property') && html.includes('A linked asset you cannot see'));
  assert.doesNotMatch(html, /ast_2|NaN|undefined/);
  assert.equal(renderProjectAssets([], {}, t), '');
  let asked; const el = { innerHTML: '', closest: () => ({}) };
  await mountProjectAssets(el, project, { t, assist: async p => { asked = p; return { assets: { ast_1: { available: true, name: 'Seaside flat', category: 'real_estate' } } }; } });
  assert.equal(asked, '/v1/finance/view/assets/resolve?ids=ast_1%2Cast_2'); assert.match(el.innerHTML, /Seaside flat/);
  const card = { hidden: false }; await mountProjectAssets({ innerHTML: '', closest: () => card }, project, { t, assist: async () => { throw new Error('404'); } });
  assert.equal(card.hidden, true);                                                                           // no assets on this server: the block hides
});

test('the list is drawn in the server sections with a subtotal per currency; no sections = the flat list; a row no section names is still drawn', () => {
  const grouped = { ...assets, groups: [
    { key: 'investment_property', asset_ids: ['ast_1'], totals: [{ currency: 'EUR', value: 150000, count: 1 }], count_no_value: 0 },
    { key: 'valuables', asset_ids: ['ast_2'], totals: [], count_no_value: 1 }] };
  const html = renderList({ assets: grouped, liabilities: null }, {}, h);
  assert.doesNotMatch(html, /NaN|undefined|\[object|>null<|Infinity/);
  assert.ok(html.indexOf('data-fx-as-group="investment_property"') < html.indexOf('data-fx-as-open="ast_1"'));
  assert.ok(html.indexOf('data-fx-as-open="ast_1"') < html.indexOf('data-fx-as-group="valuables"'));
  for (const t of ['Investment property', 'Valuables', 'Subtotal (1 valued)', '1 without a value yet']) assert.ok(html.includes(t), t);
  assert.match(renderList({ assets: grouped, liabilities: null }, {}, hi), /Investimenti immobiliari[\s\S]*Oggetti di valore/);
  assert.doesNotMatch(renderList({ assets, liabilities: null }, {}, h), /data-fx-as-group/);
  const partial = renderList({ assets: { ...assets, groups: [{ key: 'valuables', asset_ids: ['ast_2'], totals: [], count_no_value: 1 }] }, liabilities: null }, {}, h);
  assert.ok(partial.includes('data-fx-as-open="ast_1"') && partial.includes('data-fx-as-open="ast_2"'));
});

test('the property sheet: purchase, gain, owners and the rest, the mortgage with its rate, the value chart, notes; nothing invented', () => {
  const home = { ...flat, owners: [{ person: 'alice', share_percent: 50 }], purchase: { price: 200000, date: '2020-05-04', fees: 14000, down_payment: 40000 }, gain: 50000, gain_percent: 50,
    attributes: { area_m2: 64 }, notes: 'Second floor, no lift' };
  const d = { asset: home, valuations: { meta, asset_id: 'ast_1', basis, valuations: [
    { id: 1, date: '2022-10-01', amount: 250000, currency: 'EUR', source: 'manual', kind: 'declared', accepted: true },
    { id: 2, date: '2026-10-01', amount: 300000, currency: 'EUR', source: 'manual', kind: 'declared', accepted: true }] },
  liabilities: { meta, liabilities: [{ id: 'l1', name: 'Mortgage Alpha', currency: 'EUR', principal_residual: 80000, principal_initial: 160000, rate_annual: 3.5, rate_kind: 'fixed', instalment: 700, instalment_every: 'month', maturity_date: '2040-01-05', asset_ids: ['ast_1'] },
    { id: 'l2', name: 'Other loan', currency: 'EUR', principal_residual: 5, asset_ids: ['ast_9'] }], totals: [], basis } };
  const html = renderDetail(d, {}, h);
  assert.doesNotMatch(html, /NaN|undefined|\[object|>null<|Infinity/);
  for (const t of ['Property sheet', 'Bought for', 'Purchase costs', 'Down payment', 'Gain on purchase', 'Ownership', 'Others', 'Mortgage: Mortgage Alpha', 'Interest rate', '3.5% fixed', 'Ends on', 'Second floor, no lift', 'area m2', '<svg']) assert.ok(html.includes(t), t);
  assert.ok(!html.includes('Other loan'));
  const bare = renderDetail({ asset: { ...flat, category: 'vehicle', subtype: null }, valuations: null }, {}, h);
  assert.ok(!bare.includes('Property sheet'));
  const none = renderDetail({ asset: { ...flat, purchase: null, owners: [], attributes: {}, gain: null }, valuations: null }, {}, h);
  assert.doesNotMatch(none, /NaN|undefined|Gain on purchase|Bought for/);
});

test('registering a let property: the block first, then the keyword rules, then the account; a plain use clears the block', async () => {
  const { registerOps } = await import('../js/finance/assets-tab.js');
  const ops = registerOps('ast_1', { use: 'rental', mode: 'mixed', since: '2024-03-01', rent: '700', day: '5', account: 'acc-lmnp', keywords: 'Booking Payout, air host ,' });
  assert.deepEqual(ops.map(o => o[0]), ['asset_update', 'asset_rule_set', 'asset_rule_set', 'asset_account_default']);
  assert.deepEqual(ops[0][1].rental, { mode: 'mixed', lease_start: '2024-03-01', rent_expected_monthly: '700', rent_day: '5', rent_account: 'acc-lmnp', income_keywords: ['booking payout', 'air host'] });
  assert.equal(ops[1][1].cost_kind, 'rent_short'); assert.equal(ops[1][1].contains, 'booking payout'); assert.equal(ops[3][1].cost_kind, 'rent');
  assert.equal(registerOps('a', { use: 'rental', mode: 'short_term', account: 'x', keywords: '' }).at(-1)[1].cost_kind, 'rent_short');
  assert.deepEqual(registerOps('a', { use: 'rental', mode: 'fixed', account: 'x', keywords: 'abc' }).map(o => o[0]), ['asset_update', 'asset_account_default']);
  assert.deepEqual(registerOps('a', { use: 'rental', mode: 'fixed', account: '', keywords: '' }).map(o => o[0]), ['asset_update']);
  assert.deepEqual(registerOps('a', { use: 'for_sale' }), [['asset_update', { asset: 'a', subtype: 'for_sale', rental: null }]]);
});

test('the use form is on a real-estate asset of the ERI store only; the movement list can mark each movement and a rule can be added', () => {
  const home = { ...flat, rental: { mode: 'short_term', income_keywords: ['air host'], lease_start: '2024-03-01', rent_account: 'acc-lmnp' } };
  const d = { asset: home, valuations: null, accounts: { accounts: [{ id: 'acc-lmnp', name: 'Rental account' }, { id: 'acc-2', name: 'Main' }] },
    transactions: { meta, asset_id: 'ast_1', n_confirmed: 0, n_unconfirmed: 1, transactions: [{ id: 'tx1', link_id: 1, day: '2026-03-04', amount: -90, description: 'Condo fee', cost_kind: 'condominium', origin: 'rule', confirmed: false }] } };
  const html = renderDetail(d, {}, h);
  assert.doesNotMatch(html, /NaN|undefined|\[object|>null<|Infinity/);
  for (const t of ['Use of the property', 'For sale', 'Short-term stays', 'value="air host"', '<option value="acc-lmnp" selected>', 'data-fx-as-reg="let"', 'data-fx-as-mark="tx1"', 'data-fx-as-rule', 'Recognise movements by their text']) assert.ok(html.includes(t), t);
  assert.ok(!renderDetail({ asset: { ...flat, scope: undefined }, valuations: null }, {}, h).includes('Use of the property'));
  assert.ok(!renderDetail({ asset: { ...flat, category: 'watch' }, valuations: null }, {}, h).includes('Use of the property'));
  assert.match(renderDetail(d, {}, hi), /Uso dell(&#39;|')immobile/);
});

test('marking, adding a rule and registering go through assets/write in order', async () => {
  const calls = [];
  const client = { post: async (n, b) => { calls.push([n, b.operation, b.args]); return { message: 'ok' }; } };
  const st = { as: { open: 'ast_1' } };
  const tab = createAssetsTab({ client, st, h, get: async () => ({}), reload: async () => {} });
  await tab.writeMany([['asset_update', { asset: 'ast_1' }], ['asset_rule_set', { asset: 'ast_1', contains: 'abc' }]], 'done');
  assert.deepEqual(calls.map(c => c[1]), ['asset_update', 'asset_rule_set']);
  assert.equal(st.as.msg, 'done');
  const bad = { post: async () => { const e = new Error('nope'); e.status = 422; throw e; } };
  const st2 = { as: {} };
  await createAssetsTab({ client: bad, st: st2, h, get: async () => ({}), reload: async () => {} }).writeMany([['asset_update', {}], ['asset_rule_set', {}]]);
  assert.equal(st2.as.msg, 'nope');
});

test('the rental analysis: income by source, costs by kind, average net, the loan, yields on the purchase price, the months, and dashes where the server has no figure', () => {
  const profit = { meta, asset_id: 'ast_1', date_from: '2024-03-01', date_to: '2026-12-29', currency: 'EUR', rent_received: 1500, noi: 1355, gross_yield: 1.5, net_yield: 1.4,
    gross_yield_purchase: 1.7, net_yield_purchase: 1.5, cash_on_cash: null, versus_expected: null, vacancy_months: [], n_confirmed: 7, n_unconfirmed: 0,
    costs_by_kind: { agency_fee: 45, condominium: 100, mortgage_interest: 400 }, income_by_kind: { rent: 1200, rent_short: 300 }, months: 3, months_with_income: 2, financing: 700,
    cash_flow: 655, monthly_avg_noi: 451.67, monthly: [{ month: '2026-01', income: 600, costs: 0, net: 600 }, { month: '2026-02', income: 900, costs: 45, net: 855 }, { month: '2026-03', income: 0, costs: 100, net: -100 }], basis };
  const html = renderDetail({ asset: { ...flat, subtype: 'rental' }, valuations: null, profitability: profit }, {}, h);
  assert.doesNotMatch(html, /NaN|undefined|\[object|>null<|Infinity/);
  for (const t of ['Income by source', 'Short-term stays (platform payouts)', 'Rent (fixed lease)', 'Costs by kind', 'Average net per month', 'Loan paid in the period', 'After the loan', 'Gross yield on the purchase price', '2 of 3', 'Month by month', '<svg', '<table', 'cannot be known']) assert.ok(html.includes(t), t);
  const sparse = renderDetail({ asset: { ...flat, subtype: 'rental' }, valuations: null, profitability: { ...profit, income_by_kind: {}, monthly: [], months: null, months_with_income: null, financing: null, cash_flow: null, monthly_avg_noi: null, costs_by_kind: {}, gross_yield_purchase: null, net_yield_purchase: null } }, {}, h);
  assert.doesNotMatch(sparse, /NaN|undefined|Average net|Income by source|Month by month/);
});

test('the market indicator is shown only when the server sent one, beside the declared value, and the attributes keep the others', async () => {
  const { indicatorAttributes } = await import('../js/finance/assets-tab.js');
  const mi = { amount: 180000, per_m2: 3000, area_m2: 60, currency: 'EUR', source: 'open sales data', as_of: '2026-10-12', versus_declared_percent: 20 };
  const html = renderDetail({ asset: { ...flat, market_indicator: mi, attributes: { floor: 2 } }, valuations: null }, {}, h);
  assert.doesNotMatch(html, /NaN|undefined|\[object|>null<|Infinity/);
  for (const t of ['Market indicator (optional)', 'Area x reference price', 'open sales data', 'not an appraisal', 'data-fx-as-mi="clear"']) assert.ok(html.includes(t), t);
  const none = renderDetail({ asset: { ...flat, market_indicator: null }, valuations: null }, {}, h);
  assert.ok(none.includes('data-fx-as-mi="save"') && !none.includes('Area x reference price') && !none.includes('data-fx-as-mi="clear"'));
  assert.deepEqual(indicatorAttributes({ floor: 2, ref_price_m2: 1, ref_price_date: 'x' }, { area: '60', price: '3000', source: 'src', today: '2026-12-29' }, false),
    { floor: 2, area_m2: 60, ref_price_m2: 3000, ref_price_source: 'src', ref_price_date: '2026-12-29' });
  assert.deepEqual(indicatorAttributes({ floor: 2, area_m2: 60, ref_price_m2: 3000, ref_price_source: 's' }, {}, true), { floor: 2, area_m2: 60 });
});
