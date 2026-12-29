// SPDX-License-Identifier: MPL-2.0
// ERI Finance web, «Costs and return» of a property (SPEC 922.13): the section, the missing facts, the args of the two writes. Invented data, no DOM.
import test from 'node:test';
import assert from 'node:assert/strict';
import { makeH } from './_finance-h.mjs';
import { returnCard, purchaseLinesArgs, datedLineArgs } from '../js/finance/property-return.js';

const h = makeH('en');
const hi = makeH('it');
const meta = { provider: 'eri', as_of: '2026-12-29', currency: 'EUR', capabilities: {}, warnings: ['acquisition cost incomplete, still to add: furniture'] };
const basis = { includes: ['2 typed line(s)'], excludes: ['tax'], source: 'ERI asset', as_of: '2026-12-29', note: '' };
const asset = { id: 'ast_1', scope: 'person:alice', name: 'Seaside flat', category: 'real_estate', currency: 'EUR' };
const ret = { meta, asset_id: 'ast_1', currency: 'EUR', has_loan: true,
  acquisition: { price: 100000, fees: null, lines: [{ kind: 'notary', amount: 3000 }, { kind: 'furniture', amount: null }], lines_total: 3000, total: 103000, complete: false, missing: ['furniture'] },
  years_held: 3, income: 20400, income_by_kind: { rent: 16800, rent_short: 3600 }, operating_costs: 2400, costs_by_kind: { condominium: 2400 }, noi: 18000,
  avg_gross_yield: 6.6, avg_net_yield: 5.8, avg_net_yield_after_interest: null, cash_on_cash: null, payback_progress: null, payback_years_remaining: null,
  missing: ['property_tax', 'insurance'], monthly_running_cost: 100, yearly_running_cost: 1200,
  by_year: [{ year: 2025, months: 12, partial: false, income: 8400, operating_costs: 1200, interest: null, gross_yield: 8.2, net_yield: 7.0 }, { year: 2024, months: 6, partial: true, income: 4200, operating_costs: 600, interest: null, gross_yield: 4.1, net_yield: 3.5 }],
  lines: [{ id: 5, section: 'income', kind: 'rent_short', amount: 300, date: '2023-01-10', every: 'month', until: '2023-12-31', note: 'platform' }], basis };

test('the section shows the breakdown, what is still to add, missing figures as dashes and missing cost kinds by name', () => {
  const html = returnCard(ret, asset, h);
  assert.doesNotMatch(html, /NaN|undefined|\[object|>null<|Infinity/);
  for (const t of ['Costs and return', 'Total acquisition cost', 'Notary', 'Furniture and fit-out', 'to add', 'Some costs are not priced yet', 'Running costs', 'Income since the purchase',
    'Gross yield per year', 'Net yield after loan interest', 'Year by year', '(part of the year)', 'not recorded', 'property tax', 'data-fx-rt-pl-add', 'data-fx-rt-ln-add', 'data-fx-rt-pl-set="1"', 'data-fx-rt-ln-del="5"']) {
    assert.ok(html.toLowerCase().includes(t.toLowerCase()), t);
  }
  assert.match(html, /Cash-on-cash per year[\s\S]{0,120}—/);                     // unknown is a dash, never 0
  assert.doesNotMatch(html, /Recovered of the cash/);                          // no progress known: the row is absent
  assert.match(returnCard(ret, asset, hi), /Costi e rendimento/);
});

test('no price: no total, only a sentence; a read-only asset has no editing controls; no answer draws nothing', () => {
  const bare = { ...ret, acquisition: { price: null, lines: [], total: null, complete: false, missing: [] } };
  const html = returnCard(bare, { ...asset, scope: null }, h);
  assert.match(html, /No purchase price yet/);
  assert.doesNotMatch(html, /data-fx-rt-pl-add|data-fx-rt-ln-add|Total acquisition cost/);
  assert.equal(returnCard(null, asset, h), '');
});

test('purchase lines are written back with the rest of the purchase; an empty amount is «to add», never 0', () => {
  const purchase = { price: 100000, date: '2020-03-01', fees: 500, down_payment: 20000, lines: [{ kind: 'notary', amount: 3000 }, { kind: 'furniture', amount: null }] };
  const added = purchaseLinesArgs('ast_1', purchase, { add: { kind: 'agency', amount: '', date: '' } });
  assert.deepEqual(added.purchase.lines[2], { kind: 'agency', amount: null });
  assert.equal(added.purchase.price, 100000); assert.equal(added.purchase.fees, 500); assert.equal(added.purchase.down_payment, 20000); assert.equal(added.purchase.date, '2020-03-01');
  assert.equal(purchaseLinesArgs('ast_1', purchase, { price: 1, amount: '1800' }).purchase.lines[1].amount, '1800');
  assert.equal(purchaseLinesArgs('ast_1', purchase, { remove: 0 }).purchase.lines.length, 1);
  assert.equal('lines' in purchaseLinesArgs('ast_1', { price: 5, lines: [{ kind: 'tax', amount: 1 }] }, { remove: 0 }).purchase, false);
  assert.deepEqual(purchaseLinesArgs('ast_1', null, { add: { kind: 'notary', amount: '900', date: '2020-03-02' } }).purchase.lines, [{ kind: 'notary', amount: '900', date: '2020-03-02' }]);
});

test('a dated line leaves out the empty optional fields', () => {
  assert.deepEqual(datedLineArgs('a', { section: 'cost', kind: 'insurance', amount: '240', date: '2026-01-15', every: '', until: '2026-12-01', note: '' }),
    { asset: 'a', section: 'cost', kind: 'insurance', amount: '240', date: '2026-01-15' });
  assert.deepEqual(datedLineArgs('a', { section: 'income', kind: 'rent', amount: '700', date: '2025-07-05', every: 'month', until: '', note: 'lease' }),
    { asset: 'a', section: 'income', kind: 'rent', amount: '700', date: '2025-07-05', every: 'month', note: 'lease' });
});
