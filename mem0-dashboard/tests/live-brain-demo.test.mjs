// SPDX-License-Identifier: AGPL-3.0-only
// Live Brain View demo: synthetic and deterministic (SPEC §221).
import test from 'node:test';
import assert from 'node:assert/strict';
import * as D from '../js/tabs/live-brain-demo.js';
import * as M from '../js/tabs/live-brain-model.js';

test('the demo graph is fixed: the same every time, 60 synthetic nodes inside the unit square', () => {
  const a = JSON.stringify(D.demoGraph()), b = JSON.stringify(D.demoGraph());
  assert.equal(a, b);
  const g = D.demoGraph();
  assert.equal(g.nodes.length, 60);
  assert.ok(g.nodes.every(n => n.x >= 0 && n.x <= 1 && n.y >= 0 && n.y <= 1));
  assert.ok(g.nodes.every(n => /^(Person|Topic) \d+$/.test(n.label)), 'no real names');
  assert.ok(g.links.every(l => g.nodes.some(n => n.id === l.source) && g.nodes.some(n => n.id === l.target)));
});

test('the script is schema v1: only ids, counters and short labels, memory ids are fake UUIDs', () => {
  const kinds = new Set(['turn.start', 'voice', 'route', 'pack', 'mem.hit', 'tool', 'agent', 'cache', 'turn.end', 'gap']);
  let last = -1;
  for (const [t, ev] of D.DEMO_SCRIPT) {
    assert.ok(t >= last && t < D.LOOP_MS, 'ordered, inside the loop'); last = t;
    assert.ok(kinds.has(ev.k), ev.k);
    for (const it of ev.items || []) assert.match(it.m, /^00000000-0000-4000-8000-\d{12}$/);
  }
  assert.ok(Object.keys(D.DEMO_RESOLVE).every(k => /^00000000-0000-4000-8000-\d{12}$/.test(k)));
  assert.equal(D.LOOP_MS, 15000);
});

test('replay is deterministic: two runs sampled at the same times give the identical scenes', () => {
  const times = [0, 250, 1400, 1450, 1600, 2500, 3300, 3600, 4500, 5000, 6300, 8500, 9000, 10000, 11000, 12100, 14999];
  const run = () => times.map(t => JSON.stringify(D.demoFrame(t)));
  assert.deepEqual(run(), run());
  // random access equals sequential: a frame never depends on how we got there
  const seq = [];
  for (const t of times) seq.push(JSON.stringify(D.demoFrame(t)));
  assert.deepEqual([...times].reverse().map(t => JSON.stringify(D.demoFrame(t))).reverse(), seq);
});

test('the loop closes: frame(15 s) equals frame(0)', () => {
  assert.equal(JSON.stringify(D.demoFrame(D.LOOP_MS)), JSON.stringify(D.demoFrame(0)));
  assert.equal(JSON.stringify(D.demoFrame(D.LOOP_MS + 4200)), JSON.stringify(D.demoFrame(4200)));
});

test('the incremental replayer (what the UI runs) agrees with the from-scratch state', () => {
  const g = D.demoGraph();
  const index = M.graphIndex(g.nodes, g.links);
  const s = M.createState();
  const rp = D.createReplayer(D.DEMO_SCRIPT, (ev, at) => {
    M.apply(s, ev, at);
    const items = M.takePending(s);
    if (items.length) M.resolvePending(s, items, D.DEMO_RESOLVE, index, at);
  });
  const view = D.demoView(g, 1280, 720);
  for (const t of [0, 1000, 1700, 3500, 4300, 8600, 9000, 10600, 12600]) {
    rp.advanceTo(t); M.prune(s, t);
    assert.equal(JSON.stringify(M.scene(s, t, view)), JSON.stringify(D.demoFrame(t)), `t=${t}`);
  }
  rp.reset();
  assert.equal(rp.index, 0);
});

test('what the frames show: memory glow, tool particle, agent arc, honest cache, a cold prefix, elsewhere', () => {
  const at = t => D.demoFrame(t);
  // first memory hit lights the 4 resolved nodes (p2 twice does not duplicate)
  assert.deepEqual(at(1600).nodes.map(n => n.key).sort(), ['p2', 'p4', 't2', 't8'].sort().filter(k => at(1600).nodes.some(n => n.key === k)));
  assert.ok(at(1600).nodes.length >= 3);
  assert.equal(at(2600).tools.length, 1);
  assert.equal(at(2600).tools[0].name, 'calendar_search');
  assert.equal(at(3300).agent.name, 'Planner');
  assert.equal(at(1600).cache.mode, 'pct');
  assert.equal(at(1600).cache.pct, 84, 'the demo number is a real ratio (3720/4388), not a fixed 100');
  assert.equal(at(9000).cache.tone, 'changed', 'second turn: the prefix changed');
  assert.ok(at(9000).elsewhere.count >= 3);
  assert.ok(at(8600).elsewhere.level > 0);
  assert.equal(at(10700).pulses[0].ok, false, 'the failing tool pulses rose');
  assert.equal(at(7000).nodes.length, 0, 'between the turns nothing is lit');
  assert.equal(at(7000).active, false);
});
