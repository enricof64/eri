// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { demoGet, TOTALS, ledger } from '../js/finance/demo.js';
import { PERIODS, ALLOC_DIMS } from '../js/finance/contract.js';

const schema = JSON.parse(readFileSync(new URL('../../integrations/portfolio-tracker/contract/finance-read-v1/schema.json', import.meta.url), 'utf8'));

/** A small JSON-Schema validator for what pydantic emits: $ref, anyOf, type, properties/required/additionalProperties, items, enum, format date. */
function validate(value, sch, path = '$', errors = []) {
  if (sch.$ref) { const name = sch.$ref.split('/').pop(); return validate(value, schema.$defs[name], path, errors); }
  if (sch.anyOf) {
    const attempts = sch.anyOf.map(s => validate(value, s, path, []));
    if (!attempts.some(e => e.length === 0)) errors.push(`${path}: matches no alternative (${JSON.stringify(value)?.slice(0, 60)})`);
    return errors;
  }
  if (sch.enum && !sch.enum.includes(value)) errors.push(`${path}: ${JSON.stringify(value)} not in enum`);
  if (sch.const !== undefined && value !== sch.const) errors.push(`${path}: not the constant`);
  const types = Array.isArray(sch.type) ? sch.type : sch.type ? [sch.type] : [];
  if (types.length) {
    const ok = types.some(t => (t === 'null' && value === null) || (t === 'string' && typeof value === 'string') || (t === 'number' && typeof value === 'number' && Number.isFinite(value))
      || (t === 'integer' && Number.isInteger(value)) || (t === 'boolean' && typeof value === 'boolean') || (t === 'array' && Array.isArray(value))
      || (t === 'object' && value && typeof value === 'object' && !Array.isArray(value)));
    if (!ok) { errors.push(`${path}: type ${JSON.stringify(value)?.slice(0, 40)} is not ${types}`); return errors; }
  }
  if (sch.format === 'date' && !/^\d{4}-\d{2}-\d{2}$/.test(String(value))) errors.push(`${path}: not a date`);
  if (Array.isArray(value) && sch.items) value.forEach((v, i) => validate(v, sch.items, `${path}[${i}]`, errors));
  if (value && typeof value === 'object' && !Array.isArray(value)) {
    const props = sch.properties || {};
    for (const r of sch.required || []) if (!(r in value)) errors.push(`${path}: missing required ${r}`);
    for (const [k, v] of Object.entries(value)) {
      if (k in props) validate(v, props[k], `${path}.${k}`, errors);
      else if (sch.additionalProperties === false) errors.push(`${path}: unexpected field ${k}`);
      else if (sch.additionalProperties && typeof sch.additionalProperties === 'object') validate(v, sch.additionalProperties, `${path}.${k}`, errors);
    }
  }
  return errors;
}

const R = schema.responses;
const CASES = [
  ['overview', 'Overview', {}], ['net-worth', 'NetWorth', {}], ['accounts', 'Accounts', {}], ['movers', 'Movers', {}], ['goals', 'Goals', {}],
  ['attention', 'Attention', {}], ['accounts/i1/investment', 'InvestmentAccount', {}], ['accounts/c1/bank', 'BankAccount', {}], ['accounts/c2/bank', 'BankAccount', {}],
  ...PERIODS.map(p => ['net-worth', 'NetWorth', { period: p }]),
  ...ALLOC_DIMS.map(d => ['allocation', 'Allocation', { dimension: d }]),
  ['cashflow', 'Cashflow', {}], ['cashflow', 'Cashflow', { dal: '2026-10-01', al: '2026-12-31' }], ['categories', 'Categories', {}], ['categories', 'Categories', { dal: '2026-09-01', al: '2026-09-30' }],
  ['household', 'Household', {}], ['household/split', 'HouseholdSplit', {}], ['sankey', 'Sankey', {}], ['sankey', 'Sankey', { dal: '2026-08-01', al: '2026-08-31' }], ['recurring', 'Recurring', {}], ['budget', 'Budget', {}], ['budget', 'Budget', { month: '2026-09' }],
  ['accounts/c1/bank', 'BankAccount', { q: 'super', direction: 'out' }],
  ['accounts/c1/bank', 'BankAccount', { q: 'zzzz-nothing' }],
];

for (const [name, resp, params] of CASES) {
  test(`demo ${name} ${JSON.stringify(params)} is exactly the ${resp} of the contract`, () => {
    const errors = validate(demoGet(name, params), R[resp]);
    assert.deepEqual(errors, []);
  });
}

test('the demo is deterministic: the same call, the same numbers', () => {
  assert.deepEqual(demoGet('overview', { period: '1Y' }), demoGet('overview', { period: '1Y' }));
});

test('the three views are what their basis says: net = total - debts, financial < total', () => {
  const nw = demoGet('net-worth', {});
  const by = Object.fromEntries(nw.totals.map(t => [t.view, t.value]));
  assert.equal(by.total, TOTALS.total);
  assert.equal(by.net, TOTALS.total - 112500);
  assert.ok(by.financial < by.total);
  const last = nw.history.at(-1);
  assert.equal(last.assets, by.total);                    // the history ends on today's total
  assert.equal(nw.history[0].date < last.date, true);
});

test('every bank movement is invented and the day totals add up', () => {
  const b = demoGet('accounts/c1/bank', {});
  for (const g of b.days) assert.ok(Math.abs(g.total - g.items.reduce((s, t) => s + t.amount, 0)) < 0.005);
  assert.equal(b.matched, b.count);
  assert.ok(ledger().every(t => /^2026-12-\d{2}$/.test(t.date)));
  const out = demoGet('accounts/c1/bank', { direction: 'out' });
  assert.ok(out.days.every(g => g.items.every(t => t.amount < 0)));
  const none = demoGet('accounts/c1/bank', { q: 'zzzz-nothing' });
  assert.equal(none.matched, 0); assert.deepEqual(none.days, []);
});

test('the demo has no real data: generic names only, a demo provider, lots honestly unavailable', () => {
  const all = JSON.stringify([demoGet('accounts', {}), demoGet('accounts/i1/investment', {}), demoGet('accounts/c1/bank', {})]);
  assert.ok(!/@|iban|FR76|IT\d\d|https?:/i.test(all));
  const inv = demoGet('accounts/i1/investment', {});
  assert.equal(inv.meta.provider, 'demo');
  assert.equal(inv.meta.capabilities.lots, false);
  assert.deepEqual(inv.lots, []);
});

test('an unknown demo path fails like a missing route', () => {
  assert.throws(() => demoGet('nope'), e => e.status === 404 && e.code === 'finance.not_found');
});

test('the Budget demo adds up: income - expenses = savings, the categories sum to the expenses, the Sankey balances at the hub', () => {
  for (const month of ['2026-07', '2026-09', '2026-12']) {
    const b = demoGet('budget', { month });
    assert.ok(Math.abs(b.money_in - b.money_out - b.savings) < 0.005, month);
    assert.ok(Math.abs(b.categories.reduce((s, c) => s + c.amount, 0) - b.money_out) < 0.005, month);
    assert.ok(Math.abs(b.categories.reduce((s, c) => s + c.ratio, 0) - 1) < 1e-9, month);
    const [dal, al] = [`${month}-01`, `${month}-28`];
    const sk = demoGet('sankey', { dal, al });
    const into = sk.links.filter(l => l.target === 'hub').reduce((s, l) => s + l.value, 0), out = sk.links.filter(l => l.source === 'hub').reduce((s, l) => s + l.value, 0);
    assert.ok(Math.abs(into - out) < 0.01, `hub ${month}: ${into} vs ${out}`);
    const ids = new Set(sk.nodes.map(n => n.id));
    assert.ok(sk.links.every(l => ids.has(l.source) && ids.has(l.target)));
  }
  const cf = demoGet('cashflow', {});
  assert.equal(cf.months.length, 6);
  assert.ok(cf.months.every(m => Math.abs(m.income - m.expenses - m.net) < 0.005));
  assert.equal(demoGet('budget', {}).envelopes.length, 0);          // the demo provider has no envelopes, and says so
});
