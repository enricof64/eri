// SPDX-License-Identifier: MPL-2.0
// Usage page model (js/settings/usage-model.js). Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as M from '../js/settings/usage-model.js';

const row = (key, o = {}) => ({ key, label: key, messages: 0, local_in: 0, local_out: 0, paid_in: 0, paid_out: 0, measured: 0, unmeasured: 0, paid_cost: {}, ...o });
const NOW = Date.parse('2026-12-29T10:00:00Z') / 1000;

test('tokens add local and paid; answers are the messages', () => {
  const r = row('d', { messages: 3, local_in: 10, local_out: 5, paid_in: 100, paid_out: 7 });
  assert.equal(M.tokensOf(r), 122);
  assert.equal(M.valueOf(r, 'answers'), 3);
  assert.equal(M.valueOf(r, 'tokens'), 122);
});

test('a number nobody measured is never read as zero', () => {
  assert.equal(M.hasTokens(row('t', { messages: 4, unmeasured: 4 })), false);
  assert.equal(M.hasTokens(row('t', { measured: 1 })), true);
  assert.equal(M.hasTokens(row('t', { paid_in: 5 })), true);
  assert.equal(M.coverage(row('t', { measured: 1, unmeasured: 3 })), 0.25);
  assert.equal(M.coverage(row('t')), 1);
  assert.equal(M.summary({ days: 7, total: row('t', { messages: 4, unmeasured: 4 }) }).key, 'usage.sum.answers');
  assert.equal(M.summary({ days: 7, total: row('t') }).key, 'usage.sum.none');
  const withMoney = M.summary({ days: 7, total: row('t', { messages: 2, measured: 2, local_in: 9, paid_cost: { USD: 1.5 } }) });
  assert.equal(withMoney.key, 'usage.sum.tokens_paid');
  assert.equal(withMoney.params.cost, '1.50 USD');
});

test('costText joins currencies and drops zero', () => {
  assert.equal(M.costText({ USD: 1.2, EUR: 0.5, GBP: 0 }, 'en'), '1.20 USD · 0.50 EUR');
  assert.equal(M.costText({}), '');
  assert.equal(M.costText(null), '');
});

test('compact short numbers', () => {
  assert.equal(M.compact(1234, 'en'), '1.2K');
  assert.equal(M.compact(12, 'en'), '12');
  assert.equal(M.compact(undefined, 'en'), '0');
});

test('fillDays gives every day oldest first, today last, in the server zone', () => {
  const rows = [row('2026-12-28', { messages: 2 }), row('2026-12-29', { messages: 1 })];
  const f = M.fillDays(rows, 4, NOW, 0);
  assert.deepEqual(f.map(r => r.key), ['2026-12-26', '2026-12-27', '2026-12-28', '2026-12-29']);
  assert.equal(f[0].messages, 0);
  assert.equal(f[2].messages, 2);
  // 23:30 UTC at +2h is already tomorrow
  assert.equal(M.todayKey(Date.parse('2026-12-29T23:30:00Z') / 1000, 7200), '2026-12-30');
});

test('bars: tallest is the peak, a small day is still visible, an empty day has no bar', () => {
  const rows = [row('a', { messages: 100 }), row('b', { messages: 1 }), row('c')];
  const b = M.bars(rows, 'answers', 300, 100);
  assert.equal(b[0].h, 100);
  assert.equal(b[0].peak, true);
  assert.ok(b[1].h >= 2);
  assert.equal(b[2].h, 0);
  assert.equal(b[2].peak, false);
  assert.ok(b.every(x => x.x >= 0 && x.x + x.w <= 300));
  assert.deepEqual(M.bars([], 'tokens'), []);
});

test('listRows drops empty rows and scales to the biggest', () => {
  const rows = [row('big', { messages: 4, local_in: 80, local_out: 20 }), row('small', { messages: 1, local_in: 20, local_out: 5 }), row('none')];
  const l = M.listRows(rows, 'tokens');
  assert.deepEqual(l.map(r => [r.key, r.pct]), [['big', 100], ['small', 25]]);
});

test('agentName: the assistant, a paid source, an agent', () => {
  const t = (k, _v, fb) => ({ 'usage.agent.eri': 'ERI', 'usage.source.code': 'Code' }[k] ?? fb ?? k);
  assert.equal(M.agentName(row('eri'), t), 'ERI');
  assert.equal(M.agentName(row('source:code'), t), 'Code');
  assert.equal(M.agentName(row('source:other'), t), 'other');
  assert.equal(M.agentName(row('ag_1', { label: 'Chef Luna' }), t), 'Chef Luna');
  assert.equal(M.agentName(row('ag_2'), t), 'ag_2');
});
