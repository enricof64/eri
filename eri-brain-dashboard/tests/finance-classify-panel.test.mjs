// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import { classifyModel, classifyCardHtml, booksWrite } from '../js/finance-app/view-classify.js';
import { settings } from '../js/finance-app/view-settings.js';
import { makeApp } from './_finance-app-h.mjs';

const READ = {
  rules_on: true, learning: { on: true, auto: true, threshold: 0.95 },
  queue: [{ tx_id: 'aaaaaaaaaaaa', category: 'Groceries', confidence: 0.75, rationale: '3 of 3 earlier corrections', by: 'learned', day: '2026-12-09', merchant: 'Nova Market', cents: -1999 }],
  auto_applied: [{ tx_id: 'bbbbbbbbbbbb', category: 'Eating out', confidence: 0.97, reason: '5 of 5', at: '2026-12-10', day: '2026-12-08', merchant: 'Luna Cafe', cents: -450 }],
};

test('classifyModel: nothing to show while the rules are off or the read is malformed', () => {
  assert.equal(classifyModel(null), null);
  assert.equal(classifyModel({ rules_on: false, queue: [] }), null);
  const m = classifyModel(READ);
  assert.equal(m.queue.length, 1); assert.equal(m.auto.length, 1); assert.equal(m.learning, true);
  assert.equal(classifyModel({ rules_on: true }).queue.length, 0);
});

for (const lang of ['en', 'it']) {
  test(`the card lists the queue and the applied-by-itself rows with their buttons (${lang})`, () => {
    const html = classifyCardHtml(makeApp(lang), classifyModel(READ), null);
    for (const needle of ['data-cls-run', 'data-cls-accept="aaaaaaaaaaaa"', 'data-cls-dismiss="aaaaaaaaaaaa"', 'data-cls-keep="bbbbbbbbbbbb"', 'data-cls-undo="bbbbbbbbbbbb"', 'Nova Market', 'Luna Cafe']) {
      assert.ok(html.includes(needle), needle);
    }
    assert.ok(!html.includes("\\'"));
  });
}

test('booksWrite: prepare then write with the frozen revision; a manual category goes through the plan routes; unknown ops are refused', async () => {
  const calls = [];
  const client = { post: async (name, body) => { calls.push([name, body.operation, body.args.rev]); return { rev: 'r1' }; } };
  assert.deepEqual(await booksWrite(client, 'auto_undo', { tx_id: 'bbbbbbbbbbbb' }), { ok: true });
  assert.deepEqual(calls, [['books/prepare', 'auto_undo', undefined], ['books/write', 'auto_undo', 'r1']]);
  calls.length = 0;
  await booksWrite(client, 'category_set', { tx_id: 'aaaaaaaaaaaa', category: 'Gifts', always: false });
  assert.deepEqual(calls.map(c => c[0]), ['plan/prepare', 'plan/write']);
  assert.deepEqual(await booksWrite(client, 'rule_delete', {}), { ok: false, failure: 'invalid' });
  const stale = { post: async () => { throw Object.assign(new Error('x'), { status: 409 }); } };
  assert.deepEqual(await booksWrite(stale, 'auto_keep', { tx_id: 'bbbbbbbbbbbb' }), { ok: false, failure: 'stale' });
});

test('the settings page shows the panel only when the books answer', async () => {
  const h = makeApp('en');
  const mk = read => ({ get: async name => { if (name === 'native/plan/setting') return { available: false }; if (read) return read; throw Object.assign(new Error('off'), { kind: 'disabled', status: 404 }); } });
  const prefs = { hidden: false, person: 'me', range: '1Y' };
  const on = await settings.load({ client: mk(READ), prefs });
  assert.ok(settings.render(on, { h }).includes('id="fa-cls"'));
  const off = await settings.load({ client: mk(null), prefs });
  assert.ok(!settings.render(off, { h }).includes('id="fa-cls"'));
});
