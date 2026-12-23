// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import { niceTicks, scale, nearest, lineArea, sparkline, donut, foldSlices, bars, legendHtml, tableHtml } from '../js/finance-app/chart.js';

const pts = (...v) => v.map((value, i) => ({ date: `2026-01-${String(i + 1).padStart(2, '0')}`, value }));
const clean = s => assert.ok(!/NaN|undefined|Infinity|\[object/.test(s), 'no NaN/undefined in: ' + s.slice(0, 160));

test('niceTicks: round values inside the span; flat and bad input do not break', () => {
  assert.deepEqual(niceTicks(0, 100, 4), [0, 25, 50, 75, 100]);
  assert.deepEqual(niceTicks(0, 10, 5), [0, 2, 4, 6, 8, 10]);
  assert.ok(niceTicks(5, 5).length >= 1);
  assert.deepEqual(niceTicks(NaN, 3), []);
  const t = niceTicks(1234, 9876, 4);
  assert.ok(t.every(v => v >= 1234 - 1e-6 && v <= 9876 + 1e-6));
});

test('scale and nearest', () => {
  const s = scale(0, 10, 100, 200);
  assert.equal(s(0), 100); assert.equal(s(10), 200); assert.equal(s(5), 150);
  assert.equal(scale(3, 3, 0, 10)(3), 5, 'a flat domain maps to the middle');
  assert.equal(nearest([0, 10, 20, 30], 14), 1);
  assert.equal(nearest([0, 10, 20, 30], 16), 2);
  assert.equal(nearest([0, 10, 20, 30], 99), 3);
  assert.equal(nearest([], 5), -1);
});

test('lineArea: an svg image with a label, a gradient, geometry for the crosshair, axis labels from the caller; no NaN', () => {
  const { html, geom } = lineArea(pts(10, 12, 11, 15), { label: 'History <x>', fmtY: v => 'E' + v, fmtX: d => d.slice(5), gid: 'g1' });
  assert.match(html, /^<svg [^>]*role="img"/);
  assert.match(html, /aria-label="History &lt;x&gt;"/);
  assert.match(html, /id="g1"/); assert.match(html, /url\(#g1\)/);
  assert.match(html, />E1[0-9]</);
  assert.match(html, /01-01/);
  assert.equal(geom.xs.length, 4); assert.equal(geom.ys.length, 4);
  assert.ok(geom.xs.every((x, i, a) => i === 0 || x > a[i - 1]), 'x ascending');
  assert.ok(geom.ys[3] < geom.ys[0], 'a higher value is higher on the screen');
  clean(html);
});

test('lineArea: no colour literal in the markup; hidden axis labels leave no text value', () => {
  const { html } = lineArea(pts(1000, 2000, 3000), { fmtY: () => '' });
  assert.ok(!/#[0-9a-fA-F]{3,8}\b|rgb|var\(/.test(html), 'colours are classes');
  assert.ok(!/>\s*\d[\d.,]*\s*</.test(html.replace(/<text class="fa-axis"[^>]*>[^<]*(?:01|02|03)[^<]*<\/text>/g, '')), 'no amount text on the axis');
});

test('lineArea: a flat series and fewer than two usable points', () => {
  clean(lineArea(pts(5, 5, 5)).html);
  assert.equal(lineArea(pts(5)).html, '');
  assert.equal(lineArea([]).html, '');
  assert.equal(lineArea(null).geom, null);
  assert.equal(lineArea([{ date: 'x', value: NaN }, { date: 'y', value: 3 }]).html, '');
});

test('donut: arcs for positive slices only, classes by position, one slice is a full ring, empty is nothing', () => {
  const s = donut([{ key: 'a', label: 'A', value: 60 }, { key: 'b', label: 'B', value: 40 }, { key: 'c', label: 'C', value: 0 }, { key: 'd', label: 'D', value: -3 }], { label: 'Alloc', center: ['Total', '100'] });
  assert.equal((s.match(/<path /g) || []).length, 2);
  assert.match(s, /fa-s1/); assert.match(s, /fa-s2/);
  assert.match(s, /role="img"/); assert.match(s, />Total</);
  clean(s);
  const ring = donut([{ key: 'a', label: 'A', value: 5 }]);
  assert.equal((ring.match(/<path /g) || []).length, 1);
  assert.equal((ring.match(/M/g) || []).length, 2, 'two half arcs make the full ring');
  assert.equal(donut([]), ''); assert.equal(donut([{ key: 'a', value: 0 }]), '');
});

test('foldSlices: keeps the largest, folds the rest, never loses value', () => {
  const sl = [3, 9, 1, 7, 5, 2, 4].map((v, i) => ({ key: 'k' + i, label: 'L' + i, value: v, ratio: v / 31 }));
  const out = foldSlices(sl, 5, 'Other');
  assert.equal(out.length, 5);
  assert.equal(out[4].label, 'Other');
  assert.equal(out.reduce((a, x) => a + x.value, 0), 31);
  assert.equal(foldSlices(sl.slice(0, 3), 5, 'Other').length, 3);
});

test('bars: a rounded bar per positive value, none for zero or missing; month labels from the caller; no NaN', () => {
  const s = bars([{ label: 'Jan', values: [100, 50] }, { label: 'Feb', values: [0, null] }, { label: 'Mar', values: [80, 120] }], { label: 'Cash', fmtY: v => 'E' + v });
  assert.equal((s.match(/class="fa-bar /g) || []).length, 4);
  assert.match(s, />Jan</); assert.match(s, />Mar</); assert.match(s, />E[0-9]+</);
  clean(s);
  assert.equal(bars([]), ''); assert.equal(bars([{ label: 'x', values: [0, 0] }]), '');
  assert.ok(!/>E\d/.test(bars([{ label: 'Jan', values: [100, 50] }], { fmtY: () => '' })), 'hidden: no axis amount');
});

test('legend and table fallback: escaped, with a row header and a caption', () => {
  assert.match(legendHtml([{ label: 'In <b>' }, { label: 'Out' }]), /fa-b1[\s\S]*In &lt;b&gt;[\s\S]*fa-b2/);
  const t = tableHtml({ summary: 'Show', caption: 'Cap', columns: ['Date', 'Value'], rows: [['1 Jan', '10'], ['2 Jan', '<i>']] });
  assert.match(t, /<details class="fa-tbl"><summary>Show<\/summary>/);
  assert.match(t, /<th scope="row">1 Jan<\/th><td class="fa-num">10<\/td>/);
  assert.match(t, /&lt;i&gt;/);
  assert.match(sparkline([1, 3, 2], { dir: 'up' }), /fa-spark-up/);
  assert.equal(sparkline([1]), '');
});
