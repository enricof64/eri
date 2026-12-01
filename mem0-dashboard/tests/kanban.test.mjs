// SPDX-License-Identifier: AGPL-3.0-only
// ERI Board on the web: the pure model against the SHARED golden file (SPEC §778.2) — the same file
// the Python and Kotlin suites read.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as K from '../js/kanban/model.js';

const golden = readFileSync(new URL('../../shared/board-golden/board.jsonl', import.meta.url), 'utf8')
  .split('\n').filter(Boolean).map(l => JSON.parse(l));

function run(c) {
  switch (c.fn) {
    case 'rank_between': return K.rankBetween(c.lo, c.hi);
    case 'spread': return K.spread(c.n);
    case 'chain_front': { let hi = c.start; const seq = []; for (let i = 0; i < c.steps; i++) { hi = K.rankBetween(null, hi); seq.push(hi); } return seq; }
    case 'display_order': return K.displayOrder(c.cards).map(x => x.id);
    case 'plan_move': return K.planMove(c.column, c.moving, c.before, c.after);
    case 'reduce_delta': {
      const held = Object.fromEntries(c.cards.map(x => [x.id, x]));
      const { cards, resync } = K.reduceDelta(held, c.delta);
      const ids = Object.keys(cards).sort();
      return { ids, ranks: Object.fromEntries(ids.map(k => [k, cards[k].rank])), resync };
    }
    case 'columns': return K.columns(c.statuses);
    default: throw new Error(c.fn);
  }
}

test('the golden file has every function the contract names', () => {
  const fns = new Set(golden.map(c => c.fn));
  for (const f of ['rank_between', 'spread', 'chain_front', 'display_order', 'plan_move', 'reduce_delta', 'columns']) assert.ok(fns.has(f), f);
});

golden.forEach((c, i) => test(`golden ${i} ${c.fn}${c.name ? ' ' + c.name : ''}`, () => {
  if (c.error) assert.throws(() => run(c), K.BoardError);
  else assert.deepEqual(run(c), c.out);
}));

test('ranks stay ordered under random insertion', () => {
  let seed = 7; const rnd = () => (seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff;
  const col = [];
  for (let n = 0; n < 300; n++) {
    const i = Math.floor(rnd() * (col.length + 1));
    const r = K.rankBetween(i ? col[i - 1] : null, i < col.length ? col[i] : null);
    assert.ok(!r.endsWith('0'));
    col.splice(i, 0, r);
  }
  assert.deepEqual(col, [...col].sort());
});

test('drop at an index maps to the neighbour above which the card lands', () => {
  const cards = [{ id: 'a' }, { id: 'b' }, { id: 'c' }];
  assert.deepEqual(K.neighboursAt(cards, 'b', 0), { before: 'a', after: null });
  assert.deepEqual(K.neighboursAt(cards, 'a', 1), { before: 'c', after: null });
  assert.deepEqual(K.neighboursAt(cards, 'a', 9), { before: null, after: null });
});

test('an optimistic move rewrites the neighbours and the card', () => {
  const by = { a: { id: 'a', column: 'todo', rank: null }, b: { id: 'b', column: 'todo', rank: null } };
  const plan = K.planMove(Object.values(by), 'a', null, null);
  const out = K.applyLocalMove(by, 'a', 'doing', plan, '2026-11-30T10:00:00Z');
  assert.equal(out.a.column, 'doing'); assert.equal(out.a.rank, plan.rank); assert.equal(out.b.rank, plan.rewrites.b);
});

test('progress, blockers, executor chip', () => {
  assert.deepEqual(K.progress({ progress: { done: 5, total: 8 } }), { done: 5, total: 8, pct: 63 });
  assert.deepEqual(K.openBlockers({ blocked_by: [{ ref: 'ACME-1', open: true }, { ref: 'ACME-2', open: false }] }), ['ACME-1']);
  assert.equal(K.executorChip({}), null);
  assert.equal(K.executorChip({ executor: { state: 'linked', label: 'ERI' } }).key, 'kanban.executor.linked');
});
