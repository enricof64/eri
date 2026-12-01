// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Live Brain View — the demo (SPEC §221): a SYNTHETIC graph and a hand-authored,
 * deterministic event script in the server's schema v1.
 *
 * Nothing here is real data and nothing here is ever recorded from a live
 * stream: the people are «Person N», the topics «Topic N», the memory ids are
 * fixed fake UUIDs that resolve to them through a literal table. The positions
 * are computed once from a fixed seed (no force layout at demo time), and every
 * visual is a pure function of the script time, so a 15 s recording is
 * repeatable frame for frame. No clock and no random source is used.
 */
import { LOOP_MS, createState, apply, resolvePending, graphIndex, scene, prune } from './live-brain-model.js';

export { LOOP_MS };

// ── the synthetic graph ──────────────────────────────────────────────────────
function lcg(seed) {
  let x = seed >>> 0;
  return () => { x = (Math.imul(x, 1664525) + 1013904223) >>> 0; return x / 4294967296; };
}

/** 15 people and 45 topics at fixed positions in the unit square, fixed links. */
export function demoGraph() {
  const rnd = lcg(7);
  const nodes = [];
  for (let i = 0; i < 60; i++) {
    const a = rnd() * Math.PI * 2, r = Math.sqrt(rnd()) * 0.42;
    nodes.push({
      id: i < 15 ? `p${i + 1}` : `t${i - 14}`, label: i < 15 ? `Person ${i + 1}` : `Topic ${i - 14}`,
      type: i < 15 ? 'Person' : 'Topic', cluster: i < 15 ? i % 5 : (i - 15) % 5, count: i < 15 ? 12 : 4,
      x: Math.round((0.5 + Math.cos(a) * r * 1.15) * 1e4) / 1e4, y: Math.round((0.5 + Math.sin(a) * r * 0.8) * 1e4) / 1e4,
      r: i < 15 ? 4.5 : 2.6,
    });
  }
  const links = [];
  for (let i = 15; i < 60; i++) {
    links.push({ source: nodes[i].id, target: nodes[Math.floor(rnd() * 15)].id, weight: 1 + Math.floor(rnd() * 3) });
    if (rnd() < 0.4) links.push({ source: nodes[i].id, target: nodes[15 + Math.floor(rnd() * 30)].id, weight: 1 });
  }
  return { nodes, links };
}

// ── fake memory ids -> synthetic nodes ───────────────────────────────────────
const mid = n => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`;
export const DEMO_RESOLVE = Object.freeze({
  [mid(1)]: ['p2'], [mid(2)]: ['t2', 'p2'], [mid(3)]: ['t8'], [mid(4)]: ['p4'],
  [mid(5)]: ['p9', 't23'], [mid(6)]: ['t31'], [mid(7)]: ['t40'],
  [mid(8)]: ['p6'], [mid(9)]: ['t12'],
  [mid(10)]: ['no-such-node'],                                   // unresolvable: counted «elsewhere», never invented
});

// ── the script: [ms, event] ──────────────────────────────────────────────────
const T1 = 'demo-turn-1', T2 = 'demo-turn-2';
export const DEMO_SCRIPT = Object.freeze([
  [0, { k: 'turn.start', turn: T1, surface: 'voice', space: 'personal' }],
  [200, { k: 'voice', turn: T1, state: 'listening' }],
  [800, { k: 'route', turn: T1, packs: ['agenda'], profile: 'chat', lane: 'local', model_label: 'local-27b' }],
  [900, { k: 'pack', turn: T1, id: 'agenda', on: true, by: 'router', tools_tokens: 812 }],
  [1200, { k: 'voice', turn: T1, state: 'thinking' }],
  [1400, { k: 'mem.hit', turn: T1, lane: 'fast', n: 4, items: [
    { m: mid(1), s: 0.91, u: 'own' }, { m: mid(2), s: 0.74, u: 'own' }, { m: mid(3), s: 0.6, u: 'own' }, { m: mid(4), s: 0.55, u: 'family' }] }],
  [1500, { k: 'cache', turn: T1, step: 1, prompt_tokens: 4388, cached_tokens: 3720, prefix_stable: true, ttft_ms: 210 }],
  [2300, { k: 'tool', turn: T1, id: 'c1', name: 'calendar_search', phase: 'start' }],
  [2900, { k: 'tool', turn: T1, id: 'c1', name: 'calendar_search', phase: 'end', ok: true, ms: 610, results: 2 }],
  [3100, { k: 'agent', turn: T1, id: 'c2', name: 'Planner', phase: 'start', sub_tools: 0 }],
  [3500, { k: 'mem.hit', turn: T1, lane: 'fast', n: 3, items: [
    { m: mid(5), s: 0.8, u: 'own' }, { m: mid(6), s: 0.7, u: 'own' }, { m: mid(7), s: 0.5, u: 'own' }] }],
  [4400, { k: 'agent', turn: T1, id: 'c2', name: 'Planner', phase: 'end', sub_tools: 2 }],
  [4600, { k: 'voice', turn: T1, state: 'speaking' }],
  [4700, { k: 'cache', turn: T1, step: 2, prompt_tokens: 4501, cached_tokens: 4290, prefix_stable: true, ttft_ms: 180 }],
  [6200, { k: 'turn.end', turn: T1, ms: 6000, steps: 2, status: 'ok' }],
  [6400, { k: 'voice', turn: T1, state: 'idle' }],

  // second turn: the prefix changed (cold cache), a failing tool, other people's memories only counted
  [8000, { k: 'turn.start', turn: T2, surface: 'chat', space: 'personal' }],
  [8300, { k: 'route', turn: T2, packs: ['home'], profile: 'chat', lane: 'local', model_label: 'local-27b' }],
  [8400, { k: 'pack', turn: T2, id: 'home', on: true, by: 'router', tools_tokens: 640 }],
  [8500, { k: 'mem.hit', turn: T2, lane: 'fast', n: 6, elsewhere: 3, items: [
    { m: mid(8), s: 0.85, u: 'own' }, { m: mid(9), s: 0.65, u: 'own' }, { m: mid(10), s: 0.5, u: 'own' }] }],
  [8900, { k: 'cache', turn: T2, step: 1, prompt_tokens: 4410, cached_tokens: 380, prefix_stable: false, ttft_ms: 1450 }],
  [9600, { k: 'tool', turn: T2, id: 'c1', name: 'web_search', phase: 'start' }],
  [10600, { k: 'tool', turn: T2, id: 'c1', name: 'web_search', phase: 'end', ok: false, ms: 1000, results: 0 }],
  [11200, { k: 'cache', turn: T2, step: 2, prompt_tokens: 4520, cached_tokens: 4380, prefix_stable: true, ttft_ms: 240 }],
  [12000, { k: 'turn.end', turn: T2, ms: 4000, steps: 2, status: 'ok' }],
  [12500, { k: 'gap', turn: T2, lost: 3 }],
]);

/** Replays a script into an `onEvent(ev, t)` callback; `advanceTo` is idempotent per time. */
export function createReplayer(script, onEvent) {
  let i = 0;
  return {
    advanceTo(t) { while (i < script.length && script[i][0] <= t) { onEvent(script[i][1], script[i][0]); i++; } return i; },
    reset() { i = 0; },
    get index() { return i; },
  };
}

/**
 * The model state at script time `t` (ms), from scratch: same input, same state.
 * Memory hits are resolved on the spot through the literal table.
 */
export function stateAt(t, graph = demoGraph()) {
  const s = createState();
  const index = graphIndex(graph.nodes, graph.links);
  const rp = createReplayer(DEMO_SCRIPT, (ev, at) => {
    apply(s, ev, at);
    if (s.pending.length) { const items = s.pending; s.pending = []; resolvePending(s, items, DEMO_RESOLVE, index, at); }
  });
  rp.advanceTo(t);
  prune(s, t);
  return s;
}

/** The demo's mapping to pixels for a stage of `w` x `h` (no browser needed). */
export function demoView(graph, w, h) {
  const byId = new Map(graph.nodes.map(n => [n.id, n]));
  const linked = new Set();
  for (const l of graph.links) { linked.add(`${l.source}|${l.target}`); linked.add(`${l.target}|${l.source}`); }
  return {
    pos: id => { const n = byId.get(id); return n ? { x: n.x * w, y: n.y * h, r: n.r } : null; },
    clusterPos: c => {
      const m = graph.nodes.filter(n => n.cluster === c);
      return m.length ? { x: m.reduce((a, n) => a + n.x, 0) / m.length * w, y: m.reduce((a, n) => a + n.y, 0) / m.length * h, r: 6 } : null;
    },
    linked: (a, b) => linked.has(`${a}|${b}`),
    hub: { x: w / 2, y: h / 2 }, dock: { x: w / 2, y: h - 70 }, size: { w, h },
  };
}

/** One demo frame as plain data: what the UI draws, and what the tests compare. */
export function demoFrame(t, w = 1280, h = 720, opts = {}) {
  const g = demoGraph();
  const tt = ((t % LOOP_MS) + LOOP_MS) % LOOP_MS;
  return scene(stateAt(tt, g), tt, demoView(g, w, h), opts);
}
