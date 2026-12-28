// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import { groupServices, normalize, summary } from '../js/health-model.js';

const H = { services: [
  { id: 'a-core', label: 'Core A', group: 'core', status: 'up', critical: true, ms: 3 },
  { id: 'b-data', label: 'Data B', group: 'data', status: 'degraded', code: 'slow' },
  { id: 'c-int', label: 'Nova', group: 'integrations', status: 'down', code: 'timeout' },
  { id: 'd-off', label: 'Luna', group: 'integrations', status: 'off' },
] };

test('off is not counted as down and not in the total', () => {
  const s = summary(H);
  assert.equal(s.total, 3); assert.equal(s.off, 1); assert.equal(s.down, 1); assert.equal(s.degraded, 1);
  assert.equal(s.tone, 'partial');
});

test('a critical service down turns the tone down', () => {
  const s = summary({ services: [{ id: 'x', group: 'core', status: 'down', critical: true }, { id: 'y', group: 'data', status: 'up' }] });
  assert.equal(s.tone, 'down');
});

test('groups follow the fixed order and empty groups are dropped', () => {
  assert.deepEqual(groupServices(H).map(g => g.id), ['core', 'data', 'integrations']);
  assert.equal(groupServices(H)[2].off, 1);
});

test('an old backend payload without status still renders', () => {
  assert.equal(normalize({ name: 'rag', ok: true, ms: 4 }).status, 'up');
  assert.equal(normalize({ name: 'rag', ok: false }).status, 'down');
});
