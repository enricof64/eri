// SPDX-License-Identifier: AGPL-3.0-only
// Live Brain View: the pure client model (SPEC §221). Synthetic data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as M from '../js/tabs/live-brain-model.js';

const NODES = [
  { id: 'a', cluster: 1 }, { id: 'b', cluster: 1 }, { id: 'c', cluster: 2 }, { id: 'hidden', cluster: 1 },
  { id: 'lonely', cluster: 9 }, { id: 'far', cluster: 3 },
];
const LINKS = [{ source: 'hidden', target: 'a', weight: 1 }, { source: { id: 'hidden' }, target: { id: 'b' }, weight: 5 },
  { source: 'a', target: 'b', weight: 2 }];
const DRAWN = new Set(['a', 'b', 'c']);              // `hidden`, `lonely`, `far` are filtered out
const IDX = M.graphIndex(NODES, LINKS, DRAWN);

// ── reducer ──────────────────────────────────────────────────────────────────
test('turn.start, tools, agent, packs and voice reduce into the state', () => {
  const s = M.createState();
  M.apply(s, { k: 'turn.start', turn: 't1', surface: 'voice', space: 'personal' }, 100);
  M.apply(s, { k: 'route', turn: 't1', packs: ['agenda'], lane: 'local', model_label: 'local-27b' }, 110);
  M.apply(s, { k: 'tool', turn: 't1', id: 'c1', name: 'calendar_search', phase: 'start' }, 200);
  assert.equal(s.tools.get('c1').phase, 'start');
  M.apply(s, { k: 'tool', turn: 't1', id: 'c1', name: 'calendar_search', phase: 'end', ok: false, ms: 610, results: 0 }, 900);
  assert.deepEqual([s.tools.get('c1').phase, s.tools.get('c1').ok, s.tools.get('c1').ms], ['end', false, 610]);
  M.apply(s, { k: 'agent', turn: 't1', id: 'c2', name: 'Planner', phase: 'start' }, 950);
  M.apply(s, { k: 'agent', turn: 't1', id: 'c2', name: 'Planner', phase: 'end', sub_tools: 2 }, 1500);
  assert.equal(s.agent.subTools, 2);
  M.apply(s, { k: 'voice', turn: 't1', state: 'speaking' }, 1600);
  M.apply(s, { k: 'voice', turn: 't1', state: 'nonsense' }, 1601);
  assert.equal(s.voice, 'speaking');
  assert.equal(s.turn.lane, 'local');
  assert.ok(s.packs.get('agenda').on);
  M.apply(s, { k: 'turn.end', turn: 't1', status: 'ok' }, 2000);
  assert.equal(s.packs.get('agenda').on, false, 'the packs go off with the turn');
  assert.deepEqual(s.timeline.map(t => t.kind), ['tool', 'agent']);
});

test('tolerant reducer: unknown kinds and fields ignored, garbage survives, a turn opens implicitly', () => {
  const s = M.createState();
  for (const bad of [null, undefined, 5, 'x', {}, { k: 7 }, { k: 'future.thing', turn: 't9', x: 1 }, { k: 'mem.hit', items: 'no' },
    { k: 'cache', prompt_tokens: 'many' }, { k: 'tool', phase: 'end' }, { k: 'pack' }, { k: 'route', packs: 'x' }]) {
    assert.doesNotThrow(() => M.apply(s, bad, 1));
  }
  const t = M.createState();
  M.apply(t, { k: 'tool', turn: 'rest-1', id: 'c1', name: 'task_list', phase: 'start' }, 5);   // no turn.start (REST turn)
  assert.equal(t.turn.id, 'rest-1');
  assert.equal(t.turn.status, 'running');
  M.apply(t, { k: 'tool', turn: 'rest-2', id: 'c1', name: 'web_search', phase: 'start' }, 50);
  assert.equal(t.turn.id, 'rest-2');
  assert.equal(t.timeline.length, 0, 'a new turn restarts the strip');
});

test('gap events are counted', () => {
  const s = M.createState();
  M.apply(s, { k: 'gap', lost: 5 }, 0); M.apply(s, { k: 'gap', lost: 2 }, 1);
  assert.equal(s.gaps, 7);
});

// ── fade timing ──────────────────────────────────────────────────────────────
test('litLevel: glow in 120 ms, hold 600 ms, smooth fade over 1.6 s, then nothing', () => {
  const e = { t0: 1000 };
  const T = M.TOKENS;
  assert.equal(M.litLevel(e, 999), 0);
  assert.equal(M.litLevel(e, 1000), 0);
  assert.ok(M.litLevel(e, 1000 + T.glowInMs / 2) > 0 && M.litLevel(e, 1000 + T.glowInMs / 2) < 1);
  assert.equal(M.litLevel(e, 1000 + T.glowInMs), 1);
  assert.equal(M.litLevel(e, 1000 + T.glowInMs + T.holdMs), 1);
  const mid = M.litLevel(e, 1000 + T.glowInMs + T.holdMs + T.fadeMs / 2);
  assert.ok(Math.abs(mid - 0.5) < 1e-9, 'smoothstep is symmetric: 0.5 at the middle');
  assert.equal(M.litLevel(e, 1000 + T.glowInMs + T.holdMs + T.fadeMs), 0);
  // monotonic decay
  let prev = 1;
  for (let t = 720; t <= 2320; t += 40) { const v = M.litLevel(e, 1000 + t); assert.ok(v <= prev + 1e-12); prev = v; }
});

test('litLevel under reduced motion: a 300 ms opacity step in, a 300 ms step out, no smooth glow', () => {
  const e = { t0: 0 };
  assert.equal(M.litLevel(e, 150, true), 0.5);
  assert.equal(M.litLevel(e, 300, true), 1);
  assert.equal(M.litLevel(e, 2000, true), 1);
  const total = M.TOKENS.glowInMs + M.TOKENS.holdMs + M.TOKENS.fadeMs;
  assert.equal(M.litLevel(e, total + 150, true), 0.5);
  assert.equal(M.litLevel(e, total + 300, true), 0);
  assert.equal(M.ringProgress(e, 600), 0.5);
  assert.equal(M.ringProgress(e, M.TOKENS.ringMs), null);
});

test('prune drops what is over and keeps what is not', () => {
  const s = M.createState();
  s.lit.set('old', { key: 'old', kind: 'node', t0: 0, score: 1 });
  s.lit.set('new', { key: 'new', kind: 'node', t0: 9000, score: 1 });
  M.prune(s, 10000);
  assert.deepEqual([...s.lit.keys()], ['new']);
});

// ── memory -> node mapping and its fallbacks ─────────────────────────────────
test('mapMemory: the node itself when it is drawn', () => {
  assert.deepEqual(M.mapMemory(['a'], IDX), [{ kind: 'node', id: 'a' }]);
});

test('mapMemory: a filtered-out node falls back to its heaviest DRAWN neighbour', () => {
  assert.deepEqual(M.mapMemory(['hidden'], IDX), [{ kind: 'neighbour', id: 'b' }]);   // b weighs 5, a weighs 1
});

test('mapMemory: no drawn neighbour falls back to the cluster, else nothing (never an invented node)', () => {
  assert.deepEqual(M.mapMemory(['far'], IDX), []);                     // cluster 3 has no drawn node
  assert.deepEqual(M.mapMemory(['lonely'], IDX), []);
  const wide = M.graphIndex([...NODES, { id: 'x', cluster: 3 }], [], new Set(['a', 'b', 'c', 'x']));
  assert.deepEqual(M.mapMemory(['far'], wide), [{ kind: 'cluster', cluster: 3 }]);
  assert.deepEqual(M.mapMemory(['unknown-entity', null, undefined], IDX).length, 0);
  assert.deepEqual(M.mapMemory(null, IDX), []);
});

test('mapMemory: at most three targets, no duplicates', () => {
  const idx = M.graphIndex(['a', 'b', 'c', 'd', 'e'].map(id => ({ id })), [], new Set(['a', 'b', 'c', 'd', 'e']));
  assert.equal(M.mapMemory(['a', 'a', 'b', 'c', 'd', 'e'], idx).length, 3);
});

test('resolvePending lights nodes, counts the rest as elsewhere, and handles a failed resolver', () => {
  const s = M.createState();
  M.apply(s, { k: 'mem.hit', turn: 't', n: 5, elsewhere: 2, items: [
    { m: 'm1', s: 0.9, u: 'own' }, { m: 'm2', s: 0.5, u: 'own' }, { m: 'm3', s: 0.4, u: 'own' }, { m: 'm4', s: 0.4, u: 'other' }] }, 1000);
  assert.equal(s.elsewhere.count, 2);
  const items = M.takePending(s);
  assert.equal(items.length, 4);
  assert.equal(M.takePending(s).length, 0);
  const unmapped = M.resolvePending(s, items, { m1: ['a'], m2: ['hidden'], m3: ['lonely'] }, IDX, 1100);
  assert.equal(unmapped, 2);                                  // m3 unresolvable + the `other` one
  assert.deepEqual([...s.lit.keys()].sort(), ['a', 'b']);
  assert.equal(s.elsewhere.count, 4);
  // resolver down (null): nothing lit, everything counted, no throw
  const t = M.createState();
  M.apply(t, { k: 'mem.hit', turn: 't', items: [{ m: 'm1', s: 1, u: 'own' }] }, 0);
  assert.equal(M.resolvePending(t, M.takePending(t), null, IDX, 0), 1);
  assert.equal(t.lit.size, 0); assert.equal(t.elsewhere.count, 1);
});

test('only a bounded number of things is lit: the oldest goes', () => {
  const s = M.createState();
  const nodes = Array.from({ length: 40 }, (_, i) => ({ id: `n${i}` }));
  const idx = M.graphIndex(nodes, [], new Set(nodes.map(n => n.id)));
  for (let i = 0; i < 40; i++) M.resolvePending(s, [{ m: `m${i}`, s: 1, u: 'own' }], { [`m${i}`]: [`n${i}`] }, idx, i);
  assert.equal(s.lit.size, M.TOKENS.maxLit);
  assert.ok(!s.lit.has('n0') && s.lit.has('n39'));
});

// ── cache indicator ──────────────────────────────────────────────────────────
test('cacheView is honest: n/d when the backend does not report, never a fixed 100 %', () => {
  assert.equal(M.cacheView(null).mode, 'none');
  const nd = M.cacheView({ prompt: 4000, cached: null, stable: true });
  assert.deepEqual([nd.mode, nd.pct, nd.tone], ['nd', null, 'nd']);
  assert.equal(M.cacheView({ prompt: 4000, cached: 0, stable: null }).pct, 0, '0 cached tokens is 0 %, not n/d');
  assert.equal(M.cacheView({ prompt: 4000, cached: 0, stable: null }).tone, 'cold');
  assert.equal(M.cacheView({ prompt: 1000, cached: 996, stable: true }).pct, 99, 'floor: 99.6 % does not read 100 %');
  assert.equal(M.cacheView({ prompt: 1000, cached: 1000, stable: true }).pct, 100);
  assert.equal(M.cacheView({ prompt: 0, cached: 0, stable: null }).mode, 'nd');
});

test('cacheView tones follow the thresholds measured on the stored steps, and a changed prefix is amber', () => {
  const tone = (c, st = true) => M.cacheView({ prompt: 1000, cached: c, stable: st }).tone;
  assert.equal(tone(800), 'warm');         // the median of FIRST steps (80 %) is warm: no flicker
  assert.equal(tone(799), 'partial');
  assert.equal(tone(500), 'partial');
  assert.equal(tone(499), 'cold');
  assert.equal(tone(990, false), 'changed', 'prefix changed wins over a good ratio');
  assert.equal(M.cacheView({ prompt: 1000, cached: null, stable: false }).tone, 'changed');
  assert.equal(M.CACHE.WARM, 0.8);
});

// ── scene ────────────────────────────────────────────────────────────────────
const VIEW = {
  pos: id => ({ a: { x: 10, y: 10, r: 4 }, b: { x: 50, y: 10, r: 4 }, c: { x: 90, y: 90, r: 4 } })[id] || null,
  clusterPos: () => ({ x: 70, y: 70, r: 6 }), linked: (x, y) => [x, y].sort().join() === 'a,b',
  hub: { x: 50, y: 50 }, dock: { x: 50, y: 100 }, size: { w: 100, h: 100 },
};

test('scene: lit nodes, brightened edges between simultaneously lit linked nodes, nothing invented', () => {
  const s = M.createState();
  M.resolvePending(s, [{ m: '1', s: 1, u: 'own' }, { m: '2', s: 1, u: 'own' }, { m: '3', s: 1, u: 'own' }],
    { 1: ['a'], 2: ['b'], 3: ['c'] }, IDX, 1000);
  const sc = M.scene(s, 1300, VIEW);
  assert.deepEqual(sc.nodes.map(n => n.key).sort(), ['a', 'b', 'c']);
  assert.equal(sc.edges.length, 1);                           // only a-b is a link
  assert.equal(sc.active, true);
  const gone = M.scene(s, 1000 + 5000, VIEW);
  assert.equal(gone.nodes.length, 0); assert.equal(gone.active, false, 'idle: the rAF loop may sleep');
  const calm = M.scene(s, 1300, VIEW, { reduced: true });
  assert.ok(calm.nodes.every(n => n.ring === null), 'no rings under reduced motion');
  assert.ok(M.scene(s, 1100, VIEW).nodes.some(n => n.ring !== null));
});

test('scene: a node the view cannot place is skipped, not drawn at a made-up spot', () => {
  const s = M.createState();
  M.resolvePending(s, [{ m: '1', s: 1, u: 'own' }], { 1: ['a'] }, IDX, 0);
  const sc = M.scene(s, 200, { ...VIEW, pos: () => null });
  assert.equal(sc.nodes.length, 0);
});

test('scene: tool particle travels while running, pulses on end; reduced motion draws no particle', () => {
  const s = M.createState();
  M.apply(s, { k: 'tool', turn: 't', id: 'c1', name: 'calendar_search', phase: 'start' }, 0);
  const run = M.scene(s, 300, VIEW);
  assert.equal(run.tools.length, 1); assert.ok(run.tools[0].progress && Number.isFinite(run.tools[0].progress.x));
  assert.equal(M.scene(s, 300, VIEW, { reduced: true }).tools[0].progress, null);
  M.apply(s, { k: 'tool', turn: 't', id: 'c1', name: 'calendar_search', phase: 'end', ok: true, ms: 610, results: 2 }, 800);
  const end = M.scene(s, 900, VIEW);
  assert.equal(end.tools.length, 0); assert.equal(end.pulses.length, 1); assert.equal(end.pulses[0].ok, true);
  assert.equal(M.scene(s, 800 + M.TOKENS.toolPulseMs + 1, VIEW).pulses.length, 0);
});

test('scene: scene() is a pure function of (state, now): same call twice, same answer', () => {
  const s = M.createState();
  M.apply(s, { k: 'agent', turn: 't', id: 'c2', name: 'Planner', phase: 'start' }, 0);
  const a = JSON.stringify(M.scene(s, 777, VIEW)), b = JSON.stringify(M.scene(s, 777, VIEW));
  assert.equal(a, b);
  assert.equal(M.scene(s, 777, VIEW, { reduced: true }).agent.wobble, 0);
  assert.notEqual(M.scene(s, 777, VIEW).agent.wobble, 0);
});

test('scene: pack pills dim over 400 ms after the turn ends', () => {
  const s = M.createState();
  M.apply(s, { k: 'pack', turn: 't', id: 'agenda', on: true, by: 'router' }, 0);
  assert.equal(M.scene(s, 10, VIEW).pills[0].level, 1);
  M.apply(s, { k: 'turn.end', turn: 't', status: 'ok' }, 1000);
  const mid = M.scene(s, 1200, VIEW).pills[0];
  assert.equal(mid.on, false); assert.ok(mid.level > 0 && mid.level < 1);
  assert.equal(M.scene(s, 1000 + M.TOKENS.packOffMs, VIEW).pills[0].level, 0);
});

test('arcPoint starts at the dock and ends at the hub', () => {
  const p0 = M.arcPoint({ x: 0, y: 100 }, { x: 50, y: 50 }, 0, { w: 100, h: 100 });
  const p1 = M.arcPoint({ x: 0, y: 100 }, { x: 50, y: 50 }, 1, { w: 100, h: 100 });
  assert.deepEqual([p0.x, p0.y, p1.x, p1.y], [0, 100, 50, 50]);
});

// ── timeline, aria ───────────────────────────────────────────────────────────
test('timelineWidths: proportional where ms is known, a tick otherwise, and it fits', () => {
  const w = M.timelineWidths([{ kind: 'tool', ms: 600 }, { kind: 'tool', ms: 200 }, { kind: 'memory', ms: null }], 1000);
  assert.equal(w.length, 3);
  assert.deepEqual(w.map(x => x.w), [46, 22, 10]);            // 10 + ms/1000*60
  assert.ok(w[0].w > w[1].w && w[2].w === 10);
  const tight = M.timelineWidths([{ kind: 'tool', ms: 5000 }, { kind: 'tool', ms: 5000 }], 100);
  assert.ok(tight.reduce((a, b) => a + b.w, 0) <= 100, 'scaled down to fit');
  assert.deepEqual(M.timelineWidths([], 500), []);
});

test('ariaSentence names what happened without any content, and the announcer throttles to one per second', () => {
  assert.deepEqual(M.ariaSentence({ k: 'mem.hit', n: 4 }), { key: 'live.aria.mem', params: { count: 4 } });
  assert.deepEqual(M.ariaSentence({ k: 'tool', phase: 'end', ok: true, name: 'calendar_search', results: 2 }),
    { key: 'live.aria.tool_done', params: { name: 'calendar_search', count: 2 } });
  assert.equal(M.ariaSentence({ k: 'tool', phase: 'end', ok: false, name: 'x' }).key, 'live.aria.tool_failed');
  assert.equal(M.ariaSentence({ k: 'cache' }), null);
  assert.equal(M.ariaSentence({ k: 'pack', on: false, id: 'x' }), null);
  const a = M.createAnnouncer(1000);
  assert.deepEqual(a.offer({ key: 'one' }, 0), { key: 'one' });
  assert.equal(a.offer({ key: 'two' }, 400), null);
  assert.equal(a.offer({ key: 'three' }, 700), null);
  assert.equal(a.tick(900), null);
  assert.deepEqual(a.tick(1000), { key: 'three' }, 'the newest waiting one wins');
  assert.equal(a.tick(5000), null);
});

test('engineerNumbers carries raw numbers only from the state', () => {
  const s = M.createState();
  M.apply(s, { k: 'turn.start', turn: 't' }, 100);
  M.apply(s, { k: 'cache', turn: 't', step: 2, prompt_tokens: 4501, cached_tokens: null, prefix_stable: true, ttft_ms: 180 }, 600);
  const n = M.engineerNumbers(s, 700);
  assert.deepEqual([n.t, n.prompt, n.cached, n.ttft, n.step, n.stable], [600, 4501, null, 180, 2, true]);
});
