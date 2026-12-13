// SPDX-License-Identifier: AGPL-3.0-only
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { sankeyLayout, sankey } from '../js/finance/charts.js';

const golden = JSON.parse(readFileSync(new URL('../../integrations/wealthfolio/contract/finance-read-v1/golden_vectors.json', import.meta.url), 'utf8')).vectors.sankey;
/** The contract's nodes from the vector's expected links (ids carry the kind). */
function fromLinks(links) {
  const ids = [...new Set(links.flatMap(l => [l[0], l[1]]))];
  const kind = id => (id === 'hub' ? 'hub' : id === 'deficit' ? 'deficit' : id === 'invested' ? 'invested' : id === 'savings' ? 'savings' : id.startsWith('in:') ? 'income' : 'expense');
  return { nodes: ids.map(id => ({ id, label: id.replace(/^(in|out):/, ''), kind: kind(id) })), links: links.map(([source, target, value]) => ({ source, target, value })) };
}
const clean = s => assert.ok(!/NaN|undefined|Infinity/.test(s), 'no NaN: ' + s.slice(0, 160));

test('golden vectors: the layout puts income → hub → destinations in three columns and every ribbon is as wide as its value', () => {
  for (const v of golden) {
    const { nodes, links } = fromLinks(v.expected.links);
    const g = sankeyLayout(nodes, links, { width: 400, height: 250 });
    assert.equal(g.depth, 2, v.name);
    const col = id => g.nodes.find(n => n.id === id).col;
    for (const l of links) assert.equal(col(l.target) - col(l.source), 1, `${v.name}: ${l.source}→${l.target}`);
    assert.equal(g.links.length, links.length);
    const k = g.nodes.find(n => n.id === 'hub').h / g.nodes.find(n => n.id === 'hub').value;
    for (const l of g.links) assert.ok(Math.abs(l.w - l.value * k) < 1e-9, v.name);
  }
});

test('conservation: the hub is as tall as what enters it and what leaves it, which are equal (the deficit node balances a gap)', () => {
  for (const v of golden) {
    const { nodes, links } = fromLinks(v.expected.links);
    const into = links.filter(l => l.target === 'hub').reduce((s, l) => s + l.value, 0), out = links.filter(l => l.source === 'hub').reduce((s, l) => s + l.value, 0);
    assert.ok(Math.abs(into - out) < 1e-9, `${v.name}: ${into} vs ${out}`);
    const g = sankeyLayout(nodes, links);
    const hub = g.nodes.find(n => n.id === 'hub');
    assert.ok(Math.abs(hub.value - into) < 1e-9);
  }
});

test('nothing overlaps: nodes of a column are stacked with a gap and stay inside the box', () => {
  for (const v of golden) {
    const { nodes, links } = fromLinks(v.expected.links);
    const g = sankeyLayout(nodes, links, { width: 400, height: 250, pad: 10 });
    for (let c = 0; c <= g.depth; c++) {
      const col = g.nodes.filter(n => n.col === c).sort((a, b) => a.y - b.y);
      col.forEach((n, i) => { assert.ok(n.y >= 0 && n.y + n.h <= 250 + 1e-6, `${v.name}: ${n.id} inside`); if (i) assert.ok(n.y >= col[i - 1].y + col[i - 1].h + 9.99, `${v.name}: gap before ${n.id}`); });
    }
  }
});

test('bad data does not break it: non-positive values, unknown ends, self links, a cycle, no links at all', () => {
  const nodes = [{ id: 'a', label: 'A', kind: 'income' }, { id: 'b', label: 'B', kind: 'hub' }, { id: 'c', label: 'C', kind: 'expense' }];
  const g = sankeyLayout(nodes, [{ source: 'a', target: 'b', value: 5 }, { source: 'b', target: 'c', value: 5 }, { source: 'a', target: 'zz', value: 3 }, { source: 'b', target: 'b', value: 2 }, { source: 'a', target: 'c', value: -1 }, { source: 'a', target: 'c', value: 0 }]);
  assert.equal(g.links.length, 2); assert.equal(g.nodes.length, 3);
  assert.deepEqual(sankeyLayout(nodes, []), { nodes: [], links: [], depth: 0 });
  assert.deepEqual(sankeyLayout(null, null), { nodes: [], links: [], depth: 0 });
  const cyc = sankeyLayout([{ id: 'x', label: 'X', kind: 'hub' }, { id: 'y', label: 'Y', kind: 'hub' }], [{ source: 'x', target: 'y', value: 1 }, { source: 'y', target: 'x', value: 1 }]);
  assert.ok(Array.isArray(cyc.nodes));                    // terminates
});

test('the SVG: an image with a label, ribbons, nodes, labels at the two outer columns only, no NaN, text escaped', () => {
  const { nodes, links } = fromLinks(golden[0].expected.links);
  nodes.find(n => n.id === 'in:Salary').label = '<Salary>';
  const s = sankey(nodes, links, { label: 'Flow <x>', labelOf: n => `${n.label} ${n.value}` });
  assert.match(s, /^<svg [^>]*role="img"[^>]*aria-label="Flow &lt;x&gt;"/);
  assert.equal((s.match(/<path /g) || []).length, links.length);
  assert.match(s, /&lt;Salary&gt; 3000/); assert.match(s, /Rent 1200/);
  assert.ok(!/>hub \d/.test(s));                          // the hub has no label of its own
  clean(s);
  assert.equal(sankey([], []), '');
});

test('labels of one column are spread: two tiny neighbours do not print on the same line', () => {
  const nodes = [{ id: 'in', label: 'In', kind: 'income' }, { id: 'hub', label: 'hub', kind: 'hub' }, { id: 'o1', label: 'One', kind: 'expense' }, { id: 'o2', label: 'Two', kind: 'expense' }, { id: 'o3', label: 'Three', kind: 'expense' }];
  const links = [{ source: 'in', target: 'hub', value: 1000 }, { source: 'hub', target: 'o1', value: 1 }, { source: 'hub', target: 'o2', value: 1 }, { source: 'hub', target: 'o3', value: 998 }];
  const s = sankey(nodes, links);
  const ys = [...s.matchAll(/<text x="[\d.]+" y="([\d.]+)" class="fx-slab">(One|Two)</g)].map(m => Number(m[1]));
  assert.equal(ys.length, 2);
  assert.ok(Math.abs(ys[1] - ys[0]) >= 12.9, `labels ${ys}`);
});
