// SPDX-License-Identifier: AGPL-3.0-only
// SPEC 221.9-221.10: the Live Brain layer on the 3D scene (shared pure model), the shared feed, and the Home card's model
import test from 'node:test';
import assert from 'node:assert/strict';
import * as M from '../js/tabs/live-brain-model.js';
import * as Mini from '../js/tabs/live-mini-model.js';
import { createFeed } from '../js/tabs/live-brain-feed.js';

const nodes = [
  { id: 'a', label: 'A', x: 10, y: 20, z: 30, cluster: 1 }, { id: 'b', label: 'B', x: 50, y: 60, z: -10, cluster: 1 },
  { id: 'c', label: 'C', x: 0, y: 0, z: 0, cluster: 2 },
];
const links = [{ source: 'a', target: 'b', weight: 2 }, { source: { id: 'b' }, target: { id: 'c' } }];

test('hostView 2D: the d3 zoom transform maps node x/y to pixels', () => {
  const g = { drawn: nodes, all: nodes, links, transform: { x: 100, y: 50, k: 2 }, radius: () => 5 };
  const v = M.hostView(g, M.buildLookup(g), { w: 800, h: 600 });
  assert.deepEqual(v.pos('a'), { x: 120, y: 90, r: 10 });
  assert.equal(v.pos('nope'), null);
  assert.equal(v.linked('a', 'b'), true); assert.equal(v.linked('b', 'a'), true); assert.equal(v.linked('a', 'c'), false);
  assert.deepEqual(v.hub, { x: 400, y: 300 });
});

test('hostView 3D: the host projector decides, a node behind the camera is simply not placed', () => {
  const seen = [];
  const project = p => { seen.push(p); return p.x > 40 ? null : { x: p.x * 3, y: p.y * 3, r: 4 }; };
  const g = { drawn: nodes, all: nodes, links, project };
  const v = M.hostView(g, M.buildLookup(g), { w: 800, h: 600 });
  assert.deepEqual(v.pos('a'), { x: 30, y: 60, r: 4 });
  assert.equal(v.pos('b'), null);                                                   // projected to null: not drawn, never invented
});

test('hostView 3D: a cluster centroid is projected as a 3D point', () => {
  let got = null;
  const g = { drawn: nodes, all: nodes, links, project: p => { got = p; return { x: 1, y: 2, r: 3 }; } };
  const v = M.hostView(g, M.buildLookup(g), { w: 10, h: 10 });
  assert.deepEqual(v.clusterPos(1), { x: 1, y: 2, r: 8 });
  assert.deepEqual(got, { x: 30, y: 40, z: 10 });
  assert.equal(v.clusterPos(99), null);
});

test('the same live event lights the same node in 2D and in 3D (one model)', () => {
  const run = g => {
    const s = M.createState();
    M.apply(s, { v: 1, k: 'mem.hit', items: [{ m: 'mem-1', s: 0.9 }] }, 0);
    const items = M.takePending(s);
    const lookup = M.buildLookup(g);
    M.resolvePending(s, items, new Map([['mem-1', ['a']]]), lookup.index, 0);
    return M.scene(s, 100, M.hostView(g, lookup, { w: 800, h: 600 }), {});
  };
  const flat = run({ drawn: nodes, all: nodes, links, transform: { x: 0, y: 0, k: 1 } });
  const deep = run({ drawn: nodes, all: nodes, links, project: p => ({ x: p.x, y: p.y, r: 5 }) });
  assert.equal(flat.nodes.length, 1); assert.equal(deep.nodes.length, 1);
  assert.equal(flat.nodes[0].key, 'a'); assert.equal(deep.nodes[0].key, 'a');
  assert.equal(flat.nodes[0].level, deep.nodes[0].level);
});

// ── the feed ──────────────────────────────────────────────────────────────────
function harness(status) {
  const made = [], timers = [];
  class FakeES {
    constructor(url, opt) { this.url = url; this.opt = opt; this.l = {}; this.readyState = 1; made.push(this); }
    addEventListener(k, f) { this.l[k] = f; }
    close() { this.readyState = 2; this.closed = true; }
  }
  FakeES.CLOSED = 2;
  const st = [], ev = [];
  const feed = createFeed({ assist: async () => { if (status instanceof Error) throw status; return status; }, onEvent: e => ev.push(e),
    onStatus: k => st.push(k), EventSource: FakeES, wanted: () => true,
    timers: { set: (f, ms) => { timers.push({ f, ms }); return timers.length; }, clear: () => {} } });
  return { feed, made, timers, st, ev };
}

test('feed: bus off → no stream at all', async () => {
  const h = harness({ enabled: false });
  await h.feed.start();
  assert.equal(h.made.length, 0); assert.equal(h.st.at(-1), 'live.status_off'); assert.equal(h.timers.length, 0);
});
test('feed: bus on → one stream with credentials, events are parsed, junk is dropped', async () => {
  const h = harness({ enabled: true });
  await h.feed.start();
  assert.equal(h.made.length, 1); assert.equal(h.made[0].url, '/assist/v1/brain/live'); assert.deepEqual(h.made[0].opt, { withCredentials: true });
  h.made[0].l.brain({ data: '{"k":"voice","state":"thinking"}' });
  h.made[0].l.brain({ data: '{not json' });
  assert.deepEqual(h.ev, [{ k: 'voice', state: 'thinking' }]);
  h.made[0].l.open(); assert.equal(h.st.at(-1), 'live.status_live');
  h.feed.stop(); assert.equal(h.made[0].closed, true);
});
test('feed: unreachable → backs off (1 s, 2 s, ...); a 429/404 close reconnects by hand; stop cancels', async () => {
  const h = harness(new Error('down'));
  await h.feed.start();
  assert.equal(h.st.at(-1), 'live.status_unreachable'); assert.equal(h.timers[0].ms, 1000);
  const g = harness({ enabled: true });
  await g.feed.start();
  g.made[0].readyState = 2; g.made[0].l.error();
  assert.equal(g.st.at(-1), 'live.status_reconnecting'); assert.equal(g.timers.length, 1); assert.equal(g.made[0].closed, true);
});
test('feed: stop() while the status call is in flight opens nothing', async () => {
  const h = harness({ enabled: true });
  const p = h.feed.start();
  h.feed.stop();
  await p;
  assert.equal(h.made.length, 0);
});

// ── the Home card ─────────────────────────────────────────────────────────────
test('mini: a memory id always lights the same dot, «other» stays dark, no name is involved', () => {
  assert.equal(Mini.slotOf('mem-123'), Mini.slotOf('mem-123'));
  assert.match(Mini.slotOf('x'), /^s\d+$/);
  const r = Mini.resolveSlots([{ m: 'a', u: 'owner', s: 1 }, { m: 'b', u: 'other', s: 1 }]);
  assert.equal(r.has('a'), true); assert.equal(r.has('b'), false);
  const dots = Mini.layout();
  assert.equal(dots.length, Mini.SLOTS);
  assert.ok(dots.every(d => d.x > 0 && d.x < Mini.BOX.w && d.y > 0 && d.y < Mini.BOX.h));
  assert.deepEqual(Mini.layout(), dots);                                              // deterministic: it sits still
});
test('mini: the card lights a dot from a live event with the shared reducer, then goes quiet', () => {
  const s = M.createState();
  M.apply(s, { v: 1, k: 'mem.hit', items: [{ m: 'mem-9', s: 0.8 }] }, 0);
  const items = M.takePending(s);
  M.resolvePending(s, items, Mini.resolveSlots(items), Mini.slotIndex, 0);
  const f = Mini.frame(s, 100);
  assert.equal(f.lit.length, 1); assert.equal(f.lit[0].id, Mini.slotOf('mem-9')); assert.ok(f.lit[0].level > 0.5); assert.equal(f.active, true);
  M.prune(s, 60000);
  const later = Mini.frame(s, 60000);
  assert.equal(later.lit.length, 0); assert.equal(later.active, false);               // the loop can sleep
});
