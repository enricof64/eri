// SPDX-License-Identifier: AGPL-3.0-only
// Graph v2 (SPEC 808): settings, renderer choice, density filters, local graph, sizes, labels (js/tabs/graph3d-model.js)
import test from 'node:test';
import assert from 'node:assert/strict';
import * as M from '../js/tabs/graph3d-model.js';

const nodes = [
  { id: 'a', label: 'A', type: 'Person', count: 5 },
  { id: 'b', label: 'B', type: 'Place', count: 1 },
  { id: 'c', label: 'C', type: 'Project', count: 3 },
  { id: 'd', label: 'D', type: 'Technology', count: 2 },
  { id: 'e', label: 'E', type: 'Document', kind: 'document', count: 1 },
  { id: 'iso', label: 'Iso', type: 'Place', count: 4 },
];
const links = [
  { source: 'a', target: 'b' }, { source: 'a', target: 'c' }, { source: { id: 'c' }, target: { id: 'd' } },
  { source: 'd', target: 'e' },
];

test('settings: defaults, clamping, garbage in, valid out', () => {
  const d = M.normalizeSettings(null);
  assert.equal(d.enabled, false);               // 2D stays the default
  assert.equal(d.kinds.memory, false);
  const s = M.normalizeSettings({ spread: 'huge', height: 900, sizeScale: -4, labels: 'x', depth: 9, minMentions: 'q',
    kinds: { page: false, bogus: true }, enabled: 'yes' });
  assert.equal(s.spread, 'normal'); assert.equal(s.height, 100); assert.equal(s.sizeScale, 0.3);
  assert.equal(s.labels, 'importance'); assert.equal(s.depth, 3); assert.equal(s.minMentions, 1);
  assert.equal(s.kinds.page, false); assert.equal('bogus' in s.kinds, false); assert.equal(s.enabled, false);
});

test('settings persist through a storage that may throw', () => {
  const mem = new Map();
  const ok = { getItem: k => mem.get(k) ?? null, setItem: (k, v) => mem.set(k, v) };
  assert.equal(M.saveSettings(ok, { ...M.DEFAULTS, height: 40, enabled: true }), true);
  assert.equal(M.loadSettings(ok).height, 40);
  const broken = { getItem() { throw new Error('blocked'); }, setItem() { throw new Error('full'); } };
  assert.equal(M.saveSettings(broken, M.DEFAULTS), false);
  assert.deepEqual(M.loadSettings(broken), M.normalizeSettings(null));
  assert.deepEqual(M.loadSettings(null), M.normalizeSettings(null));
  assert.deepEqual(M.loadSettings({ getItem: () => '{not json' }), M.normalizeSettings(null));
});

test('renderer: 2D whenever 3D would be wrong', () => {
  assert.equal(M.chooseRenderer({ webgl: false }).reason, 'no-webgl');
  assert.equal(M.chooseRenderer({ webgl: true, reducedMotion: true }).reason, 'reduced-motion');
  assert.equal(M.chooseRenderer({ webgl: true, phone: true, nodeCount: 601 }).reason, 'phone-budget');
  assert.equal(M.chooseRenderer({ webgl: true, phone: true, nodeCount: 600 }).renderer, '3d');
  assert.equal(M.chooseRenderer({ webgl: true, nodeCount: 9999 }).renderer, '3d');
  assert.equal(M.chooseRenderer(null).renderer, '2d');
});

test('kindOf uses the snapshot kind, else derives it from the type', () => {
  assert.deepEqual(nodes.map(M.kindOf), ['person', 'entity', 'project', 'entity', 'document', 'entity']);
  assert.equal(M.kindOf({ kind: 'page', type: 'Document' }), 'page');
  assert.deepEqual(M.kindCounts(nodes), { memory: 0, page: 0, entity: 3, person: 1, project: 1, document: 1 });
});

test('filter: kinds, density and the budget run before the layout', () => {
  const all = M.filterGraph(nodes, links, M.DEFAULTS);
  assert.equal(all.shown, 6);
  const noPeople = M.filterGraph(nodes, links, { ...M.DEFAULTS, kinds: { ...M.DEFAULTS.kinds, person: false } });
  assert.ok(!noPeople.nodes.some(n => n.id === 'a') && noPeople.links.every(l => !['a'].includes(l.source)));
  assert.deepEqual(M.filterGraph(nodes, links, { ...M.DEFAULTS, hideIsolated: true }).nodes.map(n => n.id).sort(),
    ['a', 'b', 'c', 'd', 'e']);
  assert.deepEqual(M.filterGraph(nodes, links, { ...M.DEFAULTS, hideLeaves: true }).nodes.map(n => n.id).sort(), ['a', 'c', 'd']);
  assert.deepEqual(M.filterGraph(nodes, links, { ...M.DEFAULTS, minMentions: 3 }).nodes.map(n => n.id).sort(), ['a', 'c', 'iso']);
  const top = M.filterGraph(nodes, links, { ...M.DEFAULTS, topN: 2 });
  assert.equal(top.shown, 2); assert.ok(top.links.every(l => top.nodes.length === 2));
  const forced = M.filterGraph(nodes, links, M.DEFAULTS, null, 3);
  assert.equal(forced.overBudget, true); assert.equal(forced.shown, 3);
});

test('local graph: depth 1-3 around the focus, which a density filter never drops', () => {
  assert.deepEqual([...M.egoNodes('a', links, 1)].sort(), ['a', 'b', 'c']);
  assert.deepEqual([...M.egoNodes('a', links, 2)].sort(), ['a', 'b', 'c', 'd']);
  assert.equal(M.egoNodes('a', links, 3).has('e'), true);
  assert.equal(M.egoNodes('ghost', links, 2).size, 0);
  const f = M.filterGraph(nodes, links, { ...M.DEFAULTS, depth: 1, minMentions: 4 }, 'a');
  assert.ok(f.nodes.some(n => n.id === 'a'));
});

test('height: kinds get layers only when the control is on', () => {
  assert.equal(M.layerY('person', 0), null);
  assert.ok(M.layerY('project', 30) > M.layerY('entity', 30));
  assert.ok(M.layerY('document', 30) < M.layerY('entity', 30));
  assert.equal(M.layerY('weird', 30), 0);
});

test('size and spread', () => {
  assert.equal(M.nodeVal({ count: 9 }, 4, 'uniform', 1), 1);
  assert.ok(M.nodeVal({ count: 9 }, 4, 'degree', 1) > M.nodeVal({ count: 9 }, 0, 'degree', 1));
  assert.ok(M.nodeVal({ count: 9 }, 4, 'mentions', 2) > M.nodeVal({ count: 9 }, 4, 'mentions', 1));
  const c = M.spreadParams('compact', 100), a = M.spreadParams('airy', 100);
  assert.ok(a.distance > c.distance && Math.abs(a.charge) > Math.abs(c.charge));
});

test('labels: none, hover, importance by degree, always capped', () => {
  const deg = M.degreeMap(nodes, links);
  assert.equal(M.labelIds(nodes, deg, 'never').size, 0);
  assert.equal(M.labelIds(nodes, deg, 'hover').size, 0);
  const many = Array.from({ length: 1000 }, (_, i) => ({ id: 'n' + i, label: 'N' + i, count: 1 }));
  const d2 = M.degreeMap(many, []);
  assert.equal(M.labelIds(many, d2, 'always').size, 150);
  const far = M.labelIds(many, d2, 'importance', { zoom: 0 }).size;
  assert.equal(far, M.IMPORTANCE_BASE);          // at 5,000 nodes: ~30 labels, not a wall
  assert.equal(M.labelIds(many, d2, 'importance', { zoom: 1 }).size, M.IMPORTANCE_MAX);
  assert.equal(M.labelIds(nodes, deg, 'importance').size, nodes.length);   // fewer nodes than the base: all of them
});

test('labels: the top ones by degree, in priority order', () => {
  const ns = [{ id: 'x', label: 'X' }, { id: 'y', label: 'Y' }, { id: 'z', label: 'Z' }];
  const deg = new Map([['x', 1], ['y', 5], ['z', 3]]);
  assert.deepEqual([...M.labelIds(ns, deg, 'importance')], ['y', 'z', 'x']);
});

test('placeLabels: overlapping, out-of-stage and non-finite labels are dropped, priority wins', () => {
  const c = (id, x, y, w = 60, h = 14) => ({ id, x, y, w, h });
  const ok = M.placeLabels([c('a', 100, 100), c('b', 120, 104), c('c', 100, 130), c('d', -5, 50), c('e', 780, 50), c('f', NaN, 5)], 800, 600);
  assert.deepEqual(ok, ['a', 'c']);            // b overlaps a, d starts left of the stage, e ends past it, f is garbage
  assert.deepEqual(M.placeLabels(null, 10, 10), []);
});

test('perf guard: slow frames lower the cap, never below the floor, never when fast or small', () => {
  assert.equal(M.guardedBudget(16, 3000), null);               // 62 fps
  assert.equal(M.guardedBudget(100, 3000), 1800);              // 10 fps -> 60%
  assert.equal(M.guardedBudget(100, 400), M.MIN_BUDGET);       // floored
  assert.equal(M.guardedBudget(100, M.MIN_BUDGET), null);      // nothing left to cut
  assert.equal(M.guardedBudget(0, 3000), null);
  assert.equal(M.guardedBudget(NaN, 3000), null);
});

test('budget: the desktop and phone defaults, lowered by the saved device cap', () => {
  assert.equal(M.budgetFor({ phone: false }), M.NODE_BUDGET.desktop);
  assert.equal(M.budgetFor({ phone: true }), M.NODE_BUDGET.phone);
  assert.equal(M.budgetFor({ phone: false }, { maxNodes: 1000 }), 1000);
  assert.equal(M.budgetFor({ phone: false }, { maxNodes: 99999 }), M.MAX_NODES);   // the person's own cap may RAISE the budget now (SPEC 808.9), up to the ceiling
  assert.equal(M.normalizeSettings({ maxNodes: 5 }).maxNodes, M.MIN_BUDGET);
  assert.equal(M.normalizeSettings({}).maxNodes, 0);
  assert.equal(M.normalizeSettings({ perfGuard: false }).perfGuard, false);
});

test('fitIds: the camera frames the bulk, not the far stragglers', () => {
  const pts = Array.from({ length: 100 }, (_, i) => ({ id: 'n' + i, x: i % 10, y: Math.floor(i / 10), z: 0 }));
  pts.push({ id: 'far', x: 9000, y: 9000, z: 9000 }, { id: 'nan', x: NaN, y: 0, z: 0 });
  const ids = M.fitIds(pts, 0.9);
  assert.equal(ids.has('far'), false); assert.equal(ids.has('nan'), false);
  assert.ok(ids.size >= 90 && ids.size <= 95);
  assert.equal(M.fitIds([], 0.9).size, 0); assert.equal(M.fitIds(null).size, 0);
  assert.equal(M.fitIds([{ id: 'a', x: 1, y: 1, z: 1 }]).size, 1);
});
