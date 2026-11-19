// Unit tests of the outcome-check badge (SPEC §420): `node --test mem0-dashboard/tests/`. Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { badge, cleanCheck } from '../js/chat/outcome-badge.js';
import { outcomeRow } from '../js/chat/approvals.js';

test('three verdicts, three levels', () => {
  assert.equal(badge({ verdict: 'match' }).level, 'ok');
  assert.equal(badge({ verdict: 'unknown' }).level, 'warn');
  const bad = badge({ verdict: 'mismatch', expected: 'Film A', found: 'Film B', field: 'x.titolo' });
  assert.equal(bad.level, 'bad');
  assert.equal(bad.key, 'tab.chat.approval.outcome.check.mismatch');
  assert.deepEqual(bad.params, { expected: 'Film A', found: 'Film B' });
});

test('absent, skipped or unknown verdicts show nothing (old servers, old apps)', () => {
  for (const c of [undefined, null, 'x', {}, { verdict: 'skipped' }, { verdict: 'weird' }, []]) assert.equal(badge(c), null);
  assert.equal(cleanCheck({ verdict: 'match', extra: 1 }).extra, undefined);
});

test('strings are clipped and typed', () => {
  assert.equal(cleanCheck({ verdict: 'mismatch', expected: 'a'.repeat(500), found: 7 }).expected.length, 120);
  assert.equal(cleanCheck({ verdict: 'mismatch', found: 7 }).found, '7');
});

test('the outcome row carries the badge only when the server sent a verdict', () => {
  const base = { approval_id: 'x', status: 'executed', title: 'T', summary: 'S' };
  assert.equal(outcomeRow(base).check, null);
  assert.equal(outcomeRow({ ...base, outcome_check: { verdict: 'mismatch', expected: 'A', found: 'B' } }).check.level, 'bad');
});
