// SPDX-License-Identifier: AGPL-3.0-only
// Graph layout: forceParams, bounds, fitTransform, labelIds (js/tabs/graph-layout.js)
import test from 'node:test';
import assert from 'node:assert/strict';
import * as GL from '../js/tabs/graph-layout.js';

// ── forceParams ──────────────────────────────────────────────────────────────
test('forceParams: charge/distance grow with the node count', () => {
  const p0 = GL.forceParams(0);
  const p1 = GL.forceParams(1);
  const p10 = GL.forceParams(10);
  const p100 = GL.forceParams(100);
  const p1000 = GL.forceParams(1000);

  // Repulsion (more negative = stronger) grows or stays as n grows
  assert(Math.abs(p1000.charge) >= Math.abs(p100.charge), 'charge magnitude increases');
  assert(Math.abs(p100.charge) >= Math.abs(p10.charge), 'charge magnitude increases');
  assert(Math.abs(p10.charge) >= Math.abs(p1.charge), 'charge magnitude increases');

  // Link distance grows as n grows
  assert(p1000.distance >= p100.distance, 'distance increases with more nodes');
  assert(p100.distance >= p10.distance, 'distance increases with more nodes');
  assert.deepEqual(GL.forceParams(0), GL.forceParams(1));

  // Always within clamps
  assert(p0.charge >= -450 && p0.charge <= -200, 'charge within clamp');
  assert(p1000.charge >= -450 && p1000.charge <= -200, 'charge within clamp');
  assert(p0.distance >= 70 && p0.distance <= 130, 'distance within clamp');
  assert(p1000.distance >= 70 && p1000.distance <= 130, 'distance within clamp');

  // Collide is always 22
  assert.equal(p0.collide, 22);
  assert.equal(p1000.collide, 22);
});

// ── bounds ───────────────────────────────────────────────────────────────────
test('bounds: single node with radius and pad', () => {
  const nodes = [{ x: 100, y: 50, r: 10 }];
  const b = GL.bounds(nodes, 5);
  assert.deepEqual(b, { x0: 85, y0: 35, x1: 115, y1: 65 });
});

test('bounds: multiple nodes, no pad', () => {
  const nodes = [
    { x: 0, y: 0, r: 5 },
    { x: 100, y: 100, r: 10 },
  ];
  const b = GL.bounds(nodes);
  assert.deepEqual(b, { x0: -5, y0: -5, x1: 110, y1: 110 });
});

test('bounds: skips NaN/infinite coordinates', () => {
  const nodes = [
    { x: 10, y: 10, r: 0 },
    { x: NaN, y: 20, r: 0 },
    { x: 50, y: Infinity, r: 0 },
    { x: 100, y: 100, r: 0 },
  ];
  const b = GL.bounds(nodes);
  assert.deepEqual(b, { x0: 10, y0: 10, x1: 100, y1: 100 });
});

test('bounds: returns null for empty/no-finite nodes', () => {
  assert.equal(GL.bounds([]), null);
  assert.equal(GL.bounds([{ x: NaN, y: NaN }]), null);
  assert.equal(GL.bounds(null), null);
});

test('bounds: node without r defaults to 0', () => {
  const b = GL.bounds([{ x: 10, y: 20 }]);
  assert.deepEqual(b, { x0: 10, y0: 20, x1: 10, y1: 20 });
});

// ── fitTransform ────────────────────────────────────────────────────────────
test('fitTransform: centres box in viewport', () => {
  const b = { x0: 0, y0: 0, x1: 100, y1: 100 };
  const f = GL.fitTransform(b, 1000, 1000);
  // k = clamp(min(800/100, 800/100), 0.1, 1.6) = clamp(8, 0.1, 1.6) = 1.6
  // x = 500 - 1.6 * (0+100)/2 = 500 - 80 = 420
  // y = 500 - 1.6 * (0+100)/2 = 500 - 80 = 420
  assert.equal(f.k, 1.6);
  assert.equal(f.x, 420);
  assert.equal(f.y, 420);
});

test('fitTransform: respects margins', () => {
  const b = { x0: 0, y0: 0, x1: 100, y1: 100 };
  const f = GL.fitTransform(b, 200, 200, { margin: 20 });
  // k = clamp(min(160/100, 160/100), 0.1, 1.6) = clamp(1.6, 0.1, 1.6) = 1.6
  assert.equal(f.k, 1.6);
});

test('fitTransform: clamps to minK for huge box', () => {
  const b = { x0: 0, y0: 0, x1: 10000, y1: 10000 };
  const f = GL.fitTransform(b, 200, 200, { margin: 10, minK: 0.05 });
  // k = clamp(min(180/10000, 180/10000), 0.05, 1.6) = clamp(0.018, 0.05, 1.6) = 0.05
  assert.equal(f.k, 0.05);
});

test('fitTransform: clamps to maxK for tiny box', () => {
  const b = { x0: 0, y0: 0, x1: 1, y1: 1 };
  const f = GL.fitTransform(b, 1000, 1000, { margin: 10, maxK: 2 });
  // k = clamp(min(980/1, 980/1), 0.1, 2) = clamp(980, 0.1, 2) = 2
  assert.equal(f.k, 2);
});

test('fitTransform: identity for null box', () => {
  assert.deepEqual(GL.fitTransform(null, 1000, 1000), { k: 1, x: 0, y: 0 });
});

test('fitTransform: identity for invalid viewport', () => {
  const b = { x0: 0, y0: 0, x1: 100, y1: 100 };
  assert.deepEqual(GL.fitTransform(b, 0, 1000), { k: 1, x: 0, y: 0 });
  assert.deepEqual(GL.fitTransform(b, 1000, -1), { k: 1, x: 0, y: 0 });
});

// ── labelIds ─────────────────────────────────────────────────────────────────
test('labelIds: returns all IDs if count <= allBelow', () => {
  const nodes = [
    { id: 'a' }, { id: 'b' }, { id: 'c' },
  ];
  const links = [];
  const result = GL.labelIds(nodes, links, { allBelow: 10 });
  assert.deepEqual(result, new Set(['a', 'b', 'c']));
});

test('labelIds: returns top-degree nodes above threshold', () => {
  // Hub with 5 neighbours, leaf with 1, etc.
  const nodes = [
    { id: 'hub' }, { id: 'a' }, { id: 'b' }, { id: 'c' },
    { id: 'd' }, { id: 'e' }, { id: 'f' }, { id: 'iso' },
  ];
  const links = [
    { source: 'hub', target: 'a' },
    { source: 'hub', target: 'b' },
    { source: 'hub', target: 'c' },
    { source: 'hub', target: 'd' },
    { source: 'hub', target: 'e' },
    { source: 'a', target: 'f' },
  ];
  const result = GL.labelIds(nodes, links, { allBelow: 5, share: 0.5, min: 2 });
  // 8 nodes > 5, so take top ceil(8*0.5)=4, min 2
  // degree: hub=5, a=2, f=1, b/c/d/e=1, iso=0
  // sorted by degree desc, then label asc: hub(5), a(2), b(1), c(1), d(1), e(1), f(1), iso(0)
  // top 4: hub, a, b, c
  assert(result.has('hub'));
  assert(result.has('a'));
  assert.equal(result.size, 4);
});

test('labelIds: ties broken by label (alphabetic)', () => {
  const nodes = [
    { id: 'x1' }, { id: 'x2' }, { id: 'x3' }, { id: 'x4' },
    { id: 'x5' }, { id: 'x6' }, { id: 'x7' }, { id: 'x8' },
  ];
  const links = [
    // All have degree 1: only alphabetic tiebreak
    { source: 'x1', target: 'a' },
    { source: 'x2', target: 'b' },
    { source: 'x3', target: 'c' },
    { source: 'x4', target: 'd' },
    { source: 'x5', target: 'e' },
    { source: 'x6', target: 'f' },
    { source: 'x7', target: 'g' },
    { source: 'x8', target: 'h' },
  ];
  const result = GL.labelIds(nodes, links, { allBelow: 5, share: 0.5, min: 2 });
  // 8 nodes > 5, take ceil(8*0.5)=4, min 2 → 4 labels
  // All x* have same degree, sort by label asc: x1, x2, x3, x4
  assert.deepEqual(result, new Set(['x1', 'x2', 'x3', 'x4']));
});

test('labelIds: accepts object endpoints (D3-style links)', () => {
  const nodes = [{ id: 'a' }, { id: 'b' }, { id: 'c' }];
  const links = [
    { source: { id: 'a' }, target: { id: 'b' } },
    { source: { id: 'b' }, target: { id: 'c' } },
  ];
  const result = GL.labelIds(nodes, links, { allBelow: 2 });
  // Below threshold, all returned
  assert.deepEqual(result, new Set(['a', 'b', 'c']));
});

test('labelIds: handles empty/null gracefully', () => {
  assert.deepEqual(GL.labelIds([], []), new Set());
  assert.deepEqual(GL.labelIds(null, null), new Set());
  const nodes = [{ id: 'a' }];
  assert.deepEqual(GL.labelIds(nodes, null), new Set(['a']));
});

// ── LABEL_ZOOM ───────────────────────────────────────────────────────────────
test('LABEL_ZOOM constant exists and is a number', () => {
  assert.equal(typeof GL.LABEL_ZOOM, 'number');
  assert.equal(GL.LABEL_ZOOM, 1.4);
});
