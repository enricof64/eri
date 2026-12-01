// SPDX-License-Identifier: AGPL-3.0-only
// Grafo: the ego ring's rules (js/tabs/graph-ring.js).
import test from 'node:test';
import assert from 'node:assert/strict';
import * as R from '../js/tabs/graph-ring.js';

const SNAP = {
  nodes: [
    { id: 'alice', label: 'Alice', type: 'Person', count: 40 },
    { id: 'bob', label: 'Bob', type: 'Person', count: 12 },
    { id: 'acme', label: 'Acme', type: 'Organization', count: 20 },
    { id: 'lyon', label: 'Lyon', type: 'Place', count: 5 },
    { id: 'edf', label: 'EDF', type: 'Organization', count: 3 },
  ],
  links: [
    { source: 'alice', target: 'bob', weight: 2 },
    { source: 'acme', target: 'alice', weight: 5 },
    { source: 'alice', target: 'lyon', weight: 2 },
    { source: { id: 'alice' }, target: { id: 'bob' }, weight: 1 },   // after D3: objects, and a duplicate
    { source: 'bob', target: 'edf', weight: 9 },                     // not alice's
  ],
};

test('top entity: the most mentioned', () => {
  assert.equal(R.topEntity(SNAP.nodes).id, 'alice');
  assert.equal(R.topEntity([]), null);
});

test('type counts, most frequent first', () => {
  assert.deepEqual(R.typeCounts(SNAP.nodes), [['Organization', 2], ['Person', 2], ['Place', 1]]);
});

test('neighbours: strongest first, each once, both link shapes', () => {
  const r = R.neighbours(SNAP, 'alice');
  assert.deepEqual(r.shown.map(x => [x.node.id, x.weight]), [['acme', 5], ['bob', 2], ['lyon', 2]]);
  assert.equal(r.total, 3);
});

test('neighbours: max and type filter, total kept honest', () => {
  const r = R.neighbours(SNAP, 'alice', { max: 1 });
  assert.equal(r.shown.length, 1);
  assert.equal(r.total, 3);
  assert.deepEqual(R.neighbours(SNAP, 'alice', { type: 'Person' }).shown.map(x => x.node.id), ['bob']);
  assert.equal(R.neighbours(SNAP, 'nobody').total, 0);
});

test('ring points: from the top, clockwise, inside the box', () => {
  const p = R.ringPoints(4, 40);
  assert.deepEqual(p[0], { x: 50, y: 10 });
  assert.deepEqual(p[1], { x: 90, y: 50 });
  assert.deepEqual(p[2], { x: 50, y: 90 });
  assert.equal(R.ringPoints(0).length, 0);
});
