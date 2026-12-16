// SPDX-License-Identifier: MPL-2.0
// ERI Finance web, Assets («Beni», SPEC 922 slice 1): the paths, the tab that exists only on the capability, and the rows. Invented data.
import test from 'node:test';
import assert from 'node:assert/strict';
import { makeH } from './_finance-h.mjs';
import { viewPath, classifyError } from '../js/finance/contract.js';
import { renderAssets, renderShell } from '../js/finance/screens.js';

const h = makeH('en');
const hi = makeH('it');
const meta = { provider: 'wealthfolio', as_of: '2026-10-12', currency: 'EUR', capabilities: { assets: true } };
const basis = { includes: ['City garage (2026-10-01)'], excludes: ['liabilities'], source: 'Wealthfolio', as_of: '2026-10-01', note: '' };
const assets = { meta, assets: [
  { id: 'p2', name: 'City garage', category: 'real_estate', currency: 'EUR', value: 18000.5, value_as_of: '2026-10-01', stale: false, stale_days: 11 },
  { id: 'v1', name: 'Old van', category: 'vehicle', currency: 'EUR', value: 6000, value_as_of: '2026-03-01', stale: true, stale_days: 225 },
  { id: 'n1', name: 'Empty plot', category: 'real_estate', currency: 'EUR', value: null, value_as_of: null, stale: true, stale_days: null }],
  totals: [{ currency: 'EUR', value: 24000.5, count: 2 }], basis };
const debts = { meta, liabilities: [{ id: 'l1', name: 'Mortgage Alpha', currency: 'EUR', principal_residual: 80000, residual_as_of: '2026-10-10', stale: false }], totals: [], basis };

test('paths: the two lists (filters through) and one asset, nothing else', () => {
  assert.equal(viewPath('assets', { category: 'vehicle', junk: 1 }), '/v1/finance/view/assets?category=vehicle');
  assert.equal(viewPath('liabilities'), '/v1/finance/view/liabilities');
  assert.equal(viewPath('assets/p 2'), '/v1/finance/view/assets/p%202');
  assert.throws(() => viewPath('assets/a/b'));
  assert.equal(classifyError({ code: 'finance.asset_disabled' }), 'disabled');
  assert.equal(classifyError({ code: 'finance.asset_not_found' }), 'not_found');
});

test('the tab exists only when the server declares the capability', () => {
  const st = caps => ({ view: 'assets', nw: 'total', period: '1M', caps });
  assert.match(renderShell(st({ assets: true }), { meta }, h), /data-fx-view="assets"/);
  assert.doesNotMatch(renderShell(st({}), { meta }, h), /data-fx-view="assets"/);
  assert.doesNotMatch(renderShell({ ...st(), caps: undefined }, { meta }, h), /data-fx-view="assets"/);
});

test('each asset is a row with its value and date; no value is a word, an old one is flagged; debts apart', () => {
  const html = renderAssets(assets, debts, {}, h);
  assert.doesNotMatch(html, /NaN|undefined|\[object|>null<|Infinity/);
  for (const n of ['City garage', 'Old van', 'Empty plot', 'Mortgage Alpha']) assert.ok(html.includes(n), n);
  assert.match(html, /Property/); assert.match(html, /Vehicle/);
  assert.match(html, /No valuation/); assert.match(html, /Old valuation/);
  assert.match(html, /−€80,000|-€80,000/);
  assert.match(html, /Total \(2 valued\)/);
});

test('no liabilities read, empty list and Italian', () => {
  assert.match(renderAssets({ meta, assets: [], totals: [], basis }, null, {}, h), /No manually valued assets/);
  assert.match(renderAssets(assets, debts, {}, hi), /Immobile/);
});
