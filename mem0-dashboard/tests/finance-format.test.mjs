// SPDX-License-Identifier: AGPL-3.0-only
import test from 'node:test';
import assert from 'node:assert/strict';
import { fmtMoney, fmtPct, fmtNum, localDay, fmtDay, daysBetween, trend, arrow, initials, hashIndex, clamp01, DASH } from '../js/finance/format.js';

test('a missing number is the dash, never a zero', () => {
  for (const v of [null, undefined, NaN, Infinity, '12', {}]) {
    assert.equal(fmtMoney(v, 'EUR', {}, 'en'), DASH);
    assert.equal(fmtPct(v, {}, 'en'), DASH);
    assert.equal(fmtNum(v, {}, 'en'), DASH);
  }
  assert.notEqual(fmtMoney(0, 'EUR', {}, 'en'), DASH);   // a real zero is a zero
});

test('money: whole euros for big amounts, cents for small fractions, sign on request, compact', () => {
  assert.equal(fmtMoney(1234.5, 'EUR', {}, 'en'), '€1,235');
  assert.equal(fmtMoney(12.5, 'EUR', {}, 'en'), '€12.50');
  assert.equal(fmtMoney(1234.5, 'EUR', { decimals: 2 }, 'en'), '€1,234.50');
  assert.equal(fmtMoney(5, 'EUR', { signed: true }, 'en'), '+€5');
  assert.equal(fmtMoney(-5, 'EUR', { signed: true }, 'en'), '-€5');
  assert.equal(fmtMoney(0, 'EUR', { signed: true }, 'en'), '€0');
  assert.match(fmtMoney(1500000, 'EUR', { compact: true }, 'en'), /1\.5M/);
  assert.equal(fmtMoney(12000, 'EUR', {}, 'it'), '12.000\u00a0€');
  assert.equal(fmtMoney(10, 'not-a-currency', {}, 'en'), '€10');    // a bad code falls back to EUR instead of throwing
});

test('percent: ratios, not percentages', () => {
  assert.equal(fmtPct(0.0536, { digits: 2 }, 'en'), '+5.36%');
  assert.equal(fmtPct(-0.01, { digits: 2 }, 'en'), '-1.00%');
  assert.equal(fmtPct(0.6, { digits: 0, signed: false }, 'en'), '60%');
  assert.equal(fmtPct(0, { digits: 1 }, 'en'), '0.0%');
});

test('golden vectors: the time-weighted answers format as the fractions they are', async () => {
  const g = JSON.parse((await import('node:fs')).readFileSync(new URL('../../integrations/wealthfolio/contract/finance-read-v1/golden_vectors.json', import.meta.url), 'utf8'));
  for (const v of g.vectors.twr.filter(x => x.expected !== null)) {
    assert.equal(fmtPct(v.expected, { digits: 2, signed: false }, 'en'), (Math.round(v.expected * 10000) / 100).toFixed(2) + '%', v.name);
  }
});

test('a day is parsed at LOCAL midnight (the UTC trap)', () => {
  const d = localDay('2026-12-11');
  assert.equal(d.getFullYear(), 2026); assert.equal(d.getMonth(), 11); assert.equal(d.getDate(), 11);
  assert.equal(localDay('nonsense'), null);
  assert.equal(localDay(''), null);
  assert.equal(fmtDay('2026-12-11', 'medium', 'en'), 'Dec 11, 2026');
  assert.equal(fmtDay('2026-12-11', 'short', 'en'), 'Dec 11');
  assert.match(fmtDay('2026-12-11', 'long', 'en'), /Friday, December 11/);
  assert.equal(fmtDay(null, 'medium', 'en'), DASH);
  assert.equal(daysBetween('2026-12-05', '2026-12-11'), 6);
  assert.equal(daysBetween('x', '2026-12-11'), 0);
});

test('direction: class and arrow travel together', () => {
  assert.equal(trend(1), 'up'); assert.equal(trend(-1), 'dn'); assert.equal(trend(0), 'flat'); assert.equal(trend(null), 'flat');
  assert.equal(arrow(1), '▲'); assert.equal(arrow(-1), '▼'); assert.equal(arrow(0), ''); assert.equal(arrow(undefined), '');
});

test('initials and a stable colour index', () => {
  assert.equal(initials('Conto titoli 1'), 'CT');
  assert.equal(initials('  broker  '), 'B');
  assert.equal(initials(''), '?');
  assert.equal(initials('élan vital'), 'ÉV');
  assert.equal(hashIndex('Banca A', 6), hashIndex('Banca A', 6));
  assert.ok(hashIndex('anything', 6) >= 0 && hashIndex('anything', 6) < 6);
  assert.equal(clamp01(2), 1); assert.equal(clamp01(-1), 0); assert.equal(clamp01(0.3), 0.3); assert.equal(clamp01(NaN), 0);
});

test('months: label, short name, shifting across the year, the first and last day', async () => {
  const { monthLabel, monthShort, shiftMonth, monthRange } = await import('../js/finance/format.js');
  assert.equal(monthLabel('2026-12', 'en'), 'December 2026');
  assert.match(monthLabel('2026-12', 'it'), /dicembre 2026/);
  assert.equal(monthShort('2026-03', 'en'), 'Mar');
  assert.equal(monthLabel('2026-13', 'en'), ''); assert.equal(monthLabel('nope', 'en'), ''); assert.equal(monthLabel('', 'en'), '');
  assert.equal(shiftMonth('2026-01', -1), '2025-12'); assert.equal(shiftMonth('2026-12', 1), '2027-01'); assert.equal(shiftMonth('2026-06', -18), '2024-12'); assert.equal(shiftMonth('2026-06', 0), '2026-06');
  assert.equal(shiftMonth('bad', 1), '');
  assert.deepEqual(monthRange('2026-02'), { dal: '2026-02-01', al: '2026-02-28' });
  assert.deepEqual(monthRange('2028-02'), { dal: '2028-02-01', al: '2028-02-29' });
  assert.deepEqual(monthRange('2026-12'), { dal: '2026-12-01', al: '2026-12-31' });
  assert.equal(monthRange('2026-00'), null);
});
