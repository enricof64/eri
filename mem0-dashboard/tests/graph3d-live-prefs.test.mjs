// SPDX-License-Identifier: AGPL-3.0-only
// SPEC 808.9-808.11: the node limit («All»), the saved 3D layout, the 2D/3D choice and its fallbacks (js/tabs/graph3d-model.js)
import test from 'node:test';
import assert from 'node:assert/strict';
import * as M from '../js/tabs/graph3d-model.js';

const desk = { phone: false }, phone = { phone: true };

test('limit: «All» lifts the cap to the snapshot, a number may raise the budget, the guard stays a ceiling', () => {
  assert.equal(M.budgetFor(desk, {}, 5108), 3000);
  assert.equal(M.budgetFor(desk, { allNodes: true }, 5108), 5108);
  assert.equal(M.budgetFor(desk, { allNodes: true }, 120), M.MIN_BUDGET);            // never below the floor
  assert.equal(M.budgetFor(desk, { maxNodes: 8000 }, 5108), 8000);
  assert.equal(M.budgetFor(desk, { maxNodes: 1000 }, 5108), 1000);
  assert.equal(M.budgetFor(desk, { allNodes: true, guardCut: 900 }, 5108), 900);      // slow GPU: protected even on «All»
  assert.equal(M.budgetFor(desk, { maxNodes: 8000, guardCut: 2000 }, 5108), 2000);
  assert.equal(M.budgetFor(phone, { allNodes: true }, 5108), M.NODE_BUDGET.phone);   // a phone keeps its own budget
  assert.equal(M.budgetFor(phone, { maxNodes: 400 }, 5108), 400);
});

test('limit: select value <-> settings, and an old saved cap stays valid', () => {
  assert.equal(M.limitChoice({}), 'auto');
  assert.equal(M.limitChoice({ allNodes: true }), 'all');
  assert.equal(M.limitChoice({ maxNodes: 5000 }), '5000');
  assert.deepEqual(M.limitPatch('all'), { allNodes: true, maxNodes: 0, guardCut: 0 });
  assert.deepEqual(M.limitPatch('5000'), { allNodes: false, maxNodes: 5000, guardCut: 0 });
  assert.deepEqual(M.limitPatch('auto'), { allNodes: false, maxNodes: 0, guardCut: 0 });
  assert.deepEqual(M.limitPatch('nonsense'), { allNodes: false, maxNodes: 0, guardCut: 0 });
  const old = M.normalizeSettings({ maxNodes: 1800 });             // what the previous guard wrote
  assert.equal(old.maxNodes, 1800); assert.equal(old.allNodes, false); assert.equal(old.guardCut, 0);
  const s = M.normalizeSettings({ allNodes: 'yes', guardCut: 5, topN: 99999999 });
  assert.equal(s.allNodes, false); assert.equal(s.guardCut, M.MIN_BUDGET); assert.equal(s.topN, M.MAX_NODES);
});

test('guard: its cut is separate from the person\'s choice, «try more» gives the choice back', () => {
  const chose = M.normalizeSettings({ allNodes: true });
  const cut = M.withGuardCut(chose, M.guardedBudget(100, 5108));       // 10 fps with 5,108 nodes
  assert.equal(cut.allNodes, true); assert.equal(cut.guardCut, 3064);
  assert.equal(M.budgetFor(desk, cut, 5108), 3064);
  const more = M.withoutGuardCut(cut);
  assert.equal(M.budgetFor(desk, more, 5108), 5108);
});

test('filter at 5,108 nodes: «All» draws all of them, the default budget keeps the best connected 3000', () => {
  const nodes = [], links = [];
  for (let i = 0; i < 5108; i++) { nodes.push({ id: `n${i}`, label: `N${i}`, type: 'Entity', count: 1 }); if (i) links.push({ source: `n${i}`, target: `n${i % 97}` }); }
  const all = M.filterGraph(nodes, links, { kinds: { entity: true } }, null, M.budgetFor(desk, { allNodes: true }, nodes.length));
  assert.equal(all.shown, 5108); assert.equal(all.overBudget, false);
  const dflt = M.filterGraph(nodes, links, { kinds: { entity: true } }, null, M.budgetFor(desk, {}, nodes.length));
  assert.equal(dflt.shown, 3000); assert.equal(dflt.overBudget, true);
  const raised = M.filterGraph(nodes, links, { kinds: { entity: true } }, null, M.budgetFor(desk, { maxNodes: 5000 }, nodes.length));
  assert.equal(raised.shown, 5000);
});

// ── positions ─────────────────────────────────────────────────────────────────
const placed = n => Array.from({ length: n }, (_, i) => ({ id: `n${i}`, x: i + 0.123, y: -i, z: i / 2 }));

test('positions: pack rounds, drops non-finite, and is bounded', () => {
  const p = M.packPositions([...placed(5), { id: 'bad', x: NaN, y: 0, z: 0 }], 'h1', 'normal|0');
  assert.equal(p.v, 1); assert.equal(p.n, 5); assert.equal('bad' in p.p, false);
  assert.deepEqual(p.p.n1, [1.1, -1, 0.5]);
  const deg = new Map(placed(50).map((n, i) => [n.id, i]));
  const big = M.packPositions(placed(50), 'h1', 's', { max: 10, degree: deg });
  assert.equal(Object.keys(big.p).length, 10); assert.ok('n49' in big.p); assert.ok(!('n0' in big.p));   // the best connected stay
});

test('positions: prev keeps the nodes a filter hides; the ones on screen win', () => {
  const prev = M.packPositions(placed(6), 'h1', 's');
  const now = M.packPositions([{ id: 'n0', x: 9, y: 9, z: 9 }], 'h1', 's', { prev });
  assert.equal(now.n, 6); assert.deepEqual(now.p.n0, [9, 9, 9]); assert.ok('n5' in now.p);
  const other = M.packPositions([{ id: 'n0', x: 9, y: 9, z: 9 }], 'h2', 's', { prev });   // another snapshot: nothing inherited
  assert.equal(other.n, 1);
});

test('positions: restore is versioned by snapshot and layout, and says how much of the graph it can place', () => {
  const nodes = placed(100);
  const pay = M.packPositions(nodes, 'h1', 'normal|0');
  assert.equal(M.restorePlan(pay, 'h1', 'normal|0', nodes).mode, 'static');
  assert.equal(M.restorePlan(pay, 'h2', 'normal|0', nodes).mode, 'none');           // snapshot changed: invalidated
  assert.equal(M.restorePlan(pay, 'h1', 'airy|0', nodes).mode, 'none');              // spacing changed
  assert.equal(M.restorePlan({ ...pay, v: 2 }, 'h1', 'normal|0', nodes).mode, 'none');
  assert.equal(M.restorePlan(null, 'h1', 'normal|0', nodes).mode, 'none');
  const more = [...nodes, ...placed(130).slice(100).map(n => ({ ...n, id: `new${n.id}` }))];
  const part = M.restorePlan(pay, 'h1', 'normal|0', more);                          // 100 of 130 known
  assert.equal(part.mode, 'seed'); assert.equal(part.pos.size, 100); assert.ok(part.coverage > 0.76 && part.coverage < 0.78);
  const tiny = M.restorePlan(pay, 'h1', 'normal|0', placed(400).map(n => ({ ...n, id: `z${n.id}` })));
  assert.equal(tiny.mode, 'none');
  const junk = { v: 1, hash: 'h1', sig: 'normal|0', p: { n0: [1, 2], n1: ['a', 1, 2], n2: [1, 2, 3] } };
  assert.equal(M.restorePlan(junk, 'h1', 'normal|0', placed(3)).mode, 'none');       // malformed entries do not count as placed
  assert.equal(M.restorePlan(junk, 'h1', 'normal|0', [{ id: 'n2' }]).pos.size, 1);
});

test('positions: storage round trip keeps ONE snapshot per device, survives garbage and a full disk', () => {
  const mem = new Map();
  const storage = { get length() { return mem.size; }, key: i => [...mem.keys()][i], getItem: k => (mem.has(k) ? mem.get(k) : null),
    setItem: (k, v) => { mem.set(k, v); }, removeItem: k => { mem.delete(k); } };
  mem.set('graphpos:alice:abc', '{}');                                              // the flat view's key is not ours to delete
  const k1 = M.posKey('alice', 'h1'), k2 = M.posKey('alice', 'h2');
  assert.ok(M.savePositions(storage, k1, M.packPositions(placed(3), 'h1', 's')));
  assert.ok(M.savePositions(storage, k2, M.packPositions(placed(3), 'h2', 's')));   // a new snapshot drops the old layout
  assert.equal(mem.has(k1), false); assert.equal(mem.has(k2), true); assert.equal(mem.has('graphpos:alice:abc'), true);
  assert.equal(M.loadPositions(storage, k2).n, 3);
  mem.set(k2, '{broken'); assert.equal(M.loadPositions(storage, k2), null);
  assert.equal(M.savePositions({ length: 0, key: () => null, setItem() { throw new Error('quota'); }, removeItem() {} }, k1, { v: 1 }), false);
  assert.equal(M.savePositions(null, k1, {}), false);
});

// ── 2D / 3D choice ────────────────────────────────────────────────────────────────
const good = { webgl: true, reducedMotion: false, phone: false, nodeCount: 5108 };

test('view: 2D until the person picks 3D, and the saved key stays compatible', () => {
  assert.equal(M.normalizeSettings(null).enabled, false);
  assert.equal(M.normalizeSettings(JSON.parse('{"enabled":true,"spread":"airy"}')).enabled, true);   // a v1 value from before this change
  assert.deepEqual(M.viewDecision({ enabled: false }, good), { view: '2d', wanted: '2d', reason: '', note: false });
  assert.deepEqual(M.viewDecision({ enabled: true }, good), { view: '3d', wanted: '3d', reason: '', note: false });
});

test('view: every reason 3D cannot run falls back to 2D with a visible note, and the choice is kept', () => {
  const d = (env, blocked) => M.viewDecision({ enabled: true }, { ...good, ...env }, blocked);
  assert.deepEqual([d({ webgl: false }).view, d({ webgl: false }).reason, d({ webgl: false }).note], ['2d', 'no-webgl', true]);
  assert.equal(d({ reducedMotion: true }).reason, 'reduced-motion');
  assert.equal(d({ phone: true }).reason, 'phone-budget');                           // 5,108 > the phone budget
  assert.equal(d({ phone: true, nodeCount: 300 }).view, '3d');
  assert.equal(d({}, 'context-lost').reason, 'context-lost');
  assert.equal(d({}, 'load-error').view, '2d');
  assert.equal(d({}, 'load-error').wanted, '3d');                                    // the saved choice is not overwritten by a failure
  assert.equal(M.viewDecision({ enabled: false }, { ...good, webgl: false }).note, false);   // nobody asked for 3D: no note
});

// ── the live pulse in 3D ──────────────────────────────────────────────────────────
test('live 3D: glow is the resting look at level 0 and grows with the level; reduced motion pulses less', () => {
  assert.deepEqual(M.glowStyle(0), { scale: 1, emissive: 0 });
  assert.deepEqual(M.glowStyle(-3), { scale: 1, emissive: 0 });
  const a = M.glowStyle(0.5, 0.5), b = M.glowStyle(1, 1), r = M.glowStyle(1, 1, true);
  assert.ok(a.scale > 1 && b.scale > a.scale && b.emissive === 1);
  assert.ok(r.scale < b.scale && r.scale > 1);
  assert.equal(M.glowStyle(NaN).scale, 1);
});

test('live 3D: perspective radius shrinks with distance and never vanishes', () => {
  const near = M.screenRadius(6, 100, 50, 800), far = M.screenRadius(6, 400, 50, 800);
  assert.ok(near > far && far >= 1);
  assert.equal(M.screenRadius(6, 0, 50, 800), 6);                                    // no camera distance: the world radius
});
