// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import { demoGet } from '../js/finance/demo.js';
import {
  lastMonthsRange, headline, allocationRows, cashflowModel, whatChanged, accountGroups, accountKind, holdingsFrom, concentration, sortBy, flattenLedger, familyModel,
} from '../js/finance-app/model.js';

test('lastMonthsRange: six months ending at the month of the date, across a year end', () => {
  assert.deepEqual(lastMonthsRange('2026-12-11', 6), { dal: '2026-07-01', al: '2026-12-31', month: '2026-12' });
  assert.deepEqual(lastMonthsRange('2026-02-03', 3), { dal: '2025-12-01', al: '2026-02-28', month: '2026-02' });
  assert.equal(lastMonthsRange('', 6), null);
});

test('headline: value, series, change and composition of the demo net worth, per view', () => {
  const nw = demoGet('net-worth', { period: '1Y' });
  const t = headline(nw, 'total'), n = headline(nw, 'net'), f = headline(nw, 'financial');
  assert.ok(t.value > n.value && n.value > f.value, 'total > net > financial');
  assert.ok(t.points.length > 10);
  assert.equal(t.change.abs, t.points.at(-1).value - t.points[0].value);
  assert.equal(n.hasLiabilities, true);
  assert.ok(t.manualShare > 0 && t.manualShare < 1);
  assert.equal(headline(nw, 'bogus').view, 'total', 'an unknown view falls back to the total');
  assert.equal(headline({ totals: [] }, 'total'), null);
  assert.equal(headline(null), null);
});

test('allocationRows: at most N slices, the rest folded; value is conserved; a missing response is null', () => {
  const a = allocationRows(demoGet('allocation', { dimension: 'asset' }), 4, 'Other');
  assert.equal(a.rows.length, 4); assert.equal(a.rows.at(-1).label, 'Other');
  assert.ok(Math.abs(a.rows.reduce((s, r) => s + r.value, 0) - a.total) < 0.01);
  assert.ok(Math.abs(a.rows.reduce((s, r) => s + r.ratio, 0) - 1) < 1e-6);
  assert.equal(allocationRows(null, 4, 'x'), null);
});

test('cashflowModel: last N months, derived savings rate, averages; empty is null', () => {
  const cf = cashflowModel(demoGet('cashflow', { dal: '2026-07-01', al: '2026-12-31' }), 6);
  assert.equal(cf.months.length, 6);
  assert.ok(cf.months.every(m => m.rate === null || (m.rate <= 1 && m.rate > -5)));
  assert.ok(cf.averageRate !== null);
  const derived = cashflowModel({ months: [{ month: '2026-01', income: 100, expenses: 80 }] });
  assert.equal(derived.months[0].rate, 0.2, 'the rate is derived when the provider omits it');
  assert.equal(cashflowModel({ months: [] }), null); assert.equal(cashflowModel(null), null);
});

test('whatChanged: cards from the data the server returned, each with a tone and numbers; nothing invented', () => {
  const nw = demoGet('net-worth', { period: '1M' });
  const head = headline(nw, 'total');
  const cash = cashflowModel(demoGet('cashflow', { dal: '2026-07-01', al: '2026-12-31' }));
  const categories = demoGet('categories', { dal: '2026-12-01', al: '2026-12-31' });
  const attention = demoGet('attention').cards;
  const cards = whatChanged({ head, cash, categories, movers: demoGet('movers'), attention, periodMsg: 'finance.period.1M' });
  const ids = cards.map(c => c.id);
  for (const id of ['networth', 'saving', 'best', 'worst']) assert.ok(ids.includes(id), id);
  assert.ok(!ids.includes('stale'), 'the server attention card about stale prices already says it');
  assert.ok(whatChanged({ head: { change: null, stale: [{ days: 3 }] } }).some(c => c.id === 'stale'), 'without it we say it ourselves');
  assert.ok(ids.filter(i => i.startsWith('att-')).length === 3);
  const nwc = cards.find(c => c.id === 'networth');
  assert.equal(nwc.tone, head.change.abs > 0 ? 'up' : 'dn');
  assert.equal(whatChanged({}).length, 0, 'no input, no card');
  const flat = whatChanged({ head: { change: { abs: 0, ratio: 0 }, from: 'a', to: 'b', stale: [] } });
  assert.equal(flat[0].tone, 'flat');
});

test('accounts: groups with totals, kinds', () => {
  const g = accountGroups(demoGet('accounts'));
  assert.ok(g.length >= 3);
  assert.equal(g.reduce((s, x) => s + x.total, 0), demoGet('accounts').accounts.reduce((s, a) => s + a.value, 0));
  assert.equal(accountKind({ kind: 'investment' }), 'investment'); assert.equal(accountKind({ kind: 'savings' }), 'bank'); assert.equal(accountKind({ kind: 'other' }), 'other');
});

test('holdingsFrom: one holding per symbol across accounts, weights over the total, cost null when any is unknown', () => {
  const inv = demoGet('accounts/i1/investment', {});
  const second = { account: { id: 'i2', name: 'Second' }, positions: [{ symbol: 'ETFG', name: 'ETF azionario globale A', quantity: 10, value: 1000, cost: 900, currency: 'EUR', as_of: '2026-12-11' }, { symbol: 'NEW', name: 'New', quantity: 1, value: 50, cost: null }] };
  const list = holdingsFrom([inv, second]);
  const etfg = list.find(h => h.symbol === 'ETFG');
  assert.equal(etfg.accounts.length, 2);
  assert.equal(etfg.quantity, inv.positions.find(p => p.symbol === 'ETFG').quantity + 10);
  assert.ok(Math.abs(list.reduce((s, h) => s + h.weight, 0) - 1) < 1e-9);
  assert.equal(list.find(h => h.symbol === 'NEW').gain, null);
  assert.equal(list.find(h => h.symbol === 'NEW').cost, null);
  assert.ok(list[0].value >= list[1].value, 'largest first');
  assert.deepEqual(holdingsFrom([]), []); assert.deepEqual(holdingsFrom(null), []);
  const c = concentration(list);
  assert.ok(c.top1 > 0 && c.top3 >= c.top1 && c.top3 <= 1);
  assert.equal(concentration([]), null);
});

test('sortBy: nulls last in both directions, strings by locale', () => {
  const rows = [{ k: 2 }, { k: null }, { k: 5 }, { k: 1 }];
  assert.deepEqual(sortBy(rows, 'k', 'desc').map(r => r.k), [5, 2, 1, null]);
  assert.deepEqual(sortBy(rows, 'k', 'asc').map(r => r.k), [1, 2, 5, null]);
  assert.deepEqual(sortBy([{ n: 'b' }, { n: 'a' }], 'n', 'asc').map(r => r.n), ['a', 'b']);
});

test('flattenLedger keeps the day; familyModel keeps a non-sharing member as null totals, never zero', () => {
  const rows = flattenLedger(demoGet('accounts/c1/bank', {}));
  assert.ok(rows.length > 5 && rows.every(r => r.day && r.id));
  assert.deepEqual(flattenLedger(null), []);
  const fam = familyModel(demoGet('household'));
  const me = fam.members.find(m => m.isMe);
  assert.equal(me.shared, false); assert.equal(me.total, null);
  assert.equal(fam.members.find(m => !m.isMe).shared, true);
  assert.equal(familyModel(null), null);
});

test('accounts: groups by institution, biggest group and biggest account first, no institution last', () => {
  const g = accountGroups({ accounts: [
    { id: 'a', name: 'A', kind: 'bank', value: 100, group: 'Example Bank' }, { id: 'b', name: 'B', kind: 'investment', value: 900, group: 'Sample Credit' },
    { id: 'c', name: 'C', kind: 'bank', value: 5000, group: '' }, { id: 'd', name: 'D', kind: 'bank', value: 300, group: 'Example Bank' } ] });
  assert.deepEqual(g.map(x => x.group), ['Sample Credit', 'Example Bank', '']);
  assert.deepEqual(g[1].accounts.map(a => a.id), ['d', 'a']);
});
