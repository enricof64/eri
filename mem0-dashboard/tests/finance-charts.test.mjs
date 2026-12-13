// SPDX-License-Identifier: AGPL-3.0-only
import test from 'node:test';
import assert from 'node:assert/strict';
import { lineArea, sparkline, donut, bars, dataTable, colorAt, PALETTE } from '../js/finance/charts.js';

const pts = (...v) => v.map((value, i) => ({ date: `2026-01-${String(i + 1).padStart(2, '0')}`, value }));
const clean = s => assert.ok(!/NaN|undefined|Infinity/.test(s), 'no NaN/undefined in: ' + s.slice(0, 200));

test('lineArea: an svg that is an image with a label, two axis labels, a path; no NaN', () => {
  const s = lineArea(pts(10, 12, 11, 15), { fmt: v => 'E' + v, label: 'History <x>' });
  assert.match(s, /^<svg [^>]*role="img"/);
  assert.match(s, /aria-label="History &lt;x&gt;"/);
  assert.match(s, /E15/); assert.match(s, /E10/);
  assert.equal((s.match(/<path /g) || []).length, 2);
  clean(s);
});

test('lineArea: a flat series and a single point do not break; fewer than two points is no chart', () => {
  clean(lineArea(pts(5, 5, 5)));
  assert.equal(lineArea(pts(5)), '');
  assert.equal(lineArea([]), '');
  assert.equal(lineArea(null), '');
  assert.equal(lineArea([{ date: 'x', value: NaN }, { date: 'y', value: 3 }]), '');   // NaN points are dropped
});

test('donut: arcs proportional to the values; non-positive slices dropped; empty is no chart', () => {
  const s = donut([{ label: 'A', value: 60 }, { label: 'B', value: 40 }, { label: 'C', value: 0 }, { label: 'D', value: -3 }], { label: 'Alloc', center: ['Total', '100'] });
  assert.equal((s.match(/<circle /g) || []).length, 2);
  const c = 2 * Math.PI * 54;
  assert.ok(s.includes(`stroke-dasharray="${(c * 0.6).toFixed(2)} ${(c * 0.4).toFixed(2)}"`));
  assert.match(s, /role="img"/); assert.match(s, />Total</); assert.match(s, />100</);
  clean(s);
  assert.equal(donut([]), '');
  assert.equal(donut([{ label: 'A', value: 0 }]), '');
});

test('donut: a selected slice is thicker and the others dim', () => {
  const s = donut([{ label: 'A', value: 1 }, { label: 'B', value: 1 }], { selected: 'A' });
  assert.match(s, /stroke-width="24"/); assert.match(s, /opacity="0\.35"/);
});

test('bars: income next to expenses per month; labels escaped; no NaN', () => {
  const s = bars([{ label: 'Nov', income: 3000, expenses: 1500 }, { label: '<b>', income: 0, expenses: 0 }], { fmt: v => '#' + v, label: 'Flows' });
  assert.equal((s.match(/<rect /g) || []).length, 4);
  assert.match(s, /&lt;b&gt;/); assert.match(s, /#3000/);
  clean(s);
  assert.equal(bars([]), '');
  assert.equal(bars([{ label: 'x', income: 'a', expenses: 1 }]), '');
});

test('sparkline: needs two numbers', () => {
  assert.match(sparkline([1, 2, 3]), /<svg /);
  assert.equal(sparkline([1]), '');
  clean(sparkline([2, 2]));
});

test('dataTable: the same numbers for a screen reader, cells escaped, row header first', () => {
  const t = dataTable({ caption: 'Cap', columns: ['Name', 'Share'], rows: [['<A>', '60%'], ['B', '40%']] });
  assert.match(t, /class="fx-sr"/); assert.match(t, /<caption>Cap<\/caption>/);
  assert.match(t, /<th scope="row">&lt;A&gt;<\/th><td>60%<\/td>/);
});

test('palette: cyclic and total', () => {
  assert.equal(colorAt(0), PALETTE[0]); assert.equal(colorAt(PALETTE.length), PALETTE[0]); assert.equal(colorAt(-1), PALETTE.at(-1));
});
