// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of js/settings/retention-model.js (SPEC §822). Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as M from '../js/settings/retention-model.js';

test('parseDays: whole days, 0 = forever, nothing else', () => {
  assert.equal(M.parseDays('90'), 90);
  assert.equal(M.parseDays(' 0 '), 0);
  assert.equal(M.parseDays('3650'), 3650);
  for (const bad of ['', '-1', '1.5', '3651', 'abc', '9'.repeat(6), null, undefined]) assert.equal(M.parseDays(bad), null, String(bad));
});

test('normalizeRetention: order, defaults, tolerance', () => {
  const m = M.normalizeRetention({ mode: 'weird', classes: [
    { id: 'sms', days: 0, default_days: 0 }, { id: 'new_class', days: 5 }, { id: 'calls', days: 30, custom: true },
    { id: 'journal_audio', days: 90, preview: { eligible: 2, undistilled: 1, kept: 0 } }, null, { nope: 1 }] });
  assert.equal(m.mode, 'dry_run');
  assert.deepEqual(m.classes.map(c => c.id), ['calls', 'journal_audio', 'sms', 'new_class']);
  assert.equal(m.classes[0].custom, true);
  assert.deepEqual(m.classes[1].preview, { eligible: 2, undistilled: 1, kept: 0 });
  assert.deepEqual(M.normalizeRetention(null), { mode: 'dry_run', classes: [] });
});

test('withCallsPreview folds counts into the calls row only', () => {
  const m = M.normalizeRetention({ classes: [{ id: 'calls', days: 90 }, { id: 'sms', days: 0 }] });
  const out = M.withCallsPreview(m, { days: 90, preview: { eligible: 4, undistilled: 1, kept: 2 } });
  assert.deepEqual(out.classes[0].preview, { eligible: 4, undistilled: 1, kept: 2 });
  assert.equal(out.classes[1].preview, null);
  assert.equal(M.withCallsPreview(m, null), m);
});
