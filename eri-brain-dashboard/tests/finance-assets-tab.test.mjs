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
