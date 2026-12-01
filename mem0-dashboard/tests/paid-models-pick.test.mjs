// SPDX-License-Identifier: AGPL-3.0-only
// The model picker of the «Modelli API» card (SPEC §194): grouping, filters, what «Salva» will do. Fictional data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as P from '../js/tabs/paid-models-model.js';

const R = [
  { upstream: 'z-ai/glm-4', label: 'GLM 4', vendor: 'z-ai', created: 1, cost: { input_per_mtok: 1, output_per_mtok: 2 } },
  { upstream: 'z-ai/glm-5', label: 'GLM 5', vendor: 'z-ai', created: 9, recommended: true, tools: true, cost: { input_per_mtok: 1, output_per_mtok: 2 } },
  { upstream: 'deepseek/v4', label: 'DeepSeek V4', vendor: 'deepseek', created: 5, recommended: true, cost: { input_per_mtok: 1, output_per_mtok: 2 } },
  { upstream: 'aaa/zzz', label: 'Zzz', vendor: 'aaa', created: 7, tools: false },
  { upstream: 'noprefix', label: 'NoPrefix' },
];

test('recommendedSet: the rows the server marked', () => {
  assert.deepEqual([...P.recommendedSet(R)].sort(), ['deepseek/v4', 'z-ai/glm-5']);
  assert.equal(P.recommendedSet(null).size, 0);
});

test('pickGroups: vendors with suggestions first, then A–Z; inside, suggested first then newest', () => {
  const g = P.pickGroups(R);
  assert.deepEqual(g.map(x => x.vendor), ['deepseek', 'z-ai', '', 'aaa']);
  assert.deepEqual(g.find(x => x.vendor === 'z-ai').rows.map(r => r.upstream), ['z-ai/glm-5', 'z-ai/glm-4']);
});

test('pickGroups: search and the Suggested / Selected filters', () => {
  assert.deepEqual(P.pickGroups(R, { q: 'glm' }).flatMap(g => g.rows).map(r => r.upstream), ['z-ai/glm-5', 'z-ai/glm-4']);
  assert.deepEqual(P.pickGroups(R, { q: 'DEEPSEEK' }).flatMap(g => g.rows).map(r => r.upstream), ['deepseek/v4']);
  assert.deepEqual(P.pickGroups(R, { only: 'rec' }).flatMap(g => g.rows).map(r => r.upstream).sort(), ['deepseek/v4', 'z-ai/glm-5']);
  assert.deepEqual(P.pickGroups(R, { only: 'sel', picked: new Set(['aaa/zzz']) }).flatMap(g => g.rows).map(r => r.upstream), ['aaa/zzz']);
  assert.deepEqual(P.pickGroups(R, { q: 'nothing like this' }), []);
  assert.deepEqual(P.pickGroups(null), []);
});

test('pickSummary: what Save adds and removes', () => {
  const initial = new Set(['a', 'b']);
  assert.deepEqual(P.pickSummary(new Set(['a', 'b']), initial), { add: 0, remove: 0, total: 2, changed: false });
  assert.deepEqual(P.pickSummary(new Set(['a', 'c', 'd']), initial), { add: 2, remove: 1, total: 3, changed: true });
  assert.deepEqual(P.pickSummary(new Set(), initial), { add: 0, remove: 2, total: 0, changed: true });
});

test('rowFacts and fmtCtx', () => {
  assert.deepEqual(P.rowFacts(R[3]), { priced: false, chatOnly: true, free: false, ctx: 0 });
  assert.equal(P.rowFacts({ cost: {}, free: true, context_window: 8 }).free, true);
  assert.equal(P.fmtCtx(128000), '128k');
  assert.equal(P.fmtCtx(1000000), '1M');
  assert.equal(P.fmtCtx(1500000), '1.5M');
  assert.equal(P.fmtCtx(0), '');
});
