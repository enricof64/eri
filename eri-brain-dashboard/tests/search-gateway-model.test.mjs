// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import { buildChange, rows, validKeyName } from '../js/settings/search-gateway-model.js';

const view = { effective: { providers: [
  { name: 'brave', enabled: true, class: 'quota', needs_key: true, key_env: 'BRAVE_API_KEY', key_present: true, daily_cap: 0, monthly_cap: 0, cost_per_call: 0.005 },
  { name: 'searxng', enabled: true, class: 'free', needs_key: false, key_env: '' },
  { name: 'exa', enabled: false, needs_key: true, key_env: 'EXA_API_KEY' }] } };

test('rows flag a quota provider with no cap and show a key by name only', () => {
  const r = rows(view);
  assert.equal(r[0].uncapped, true);
  assert.equal(r[0].keyEnv, 'BRAVE_API_KEY');
  assert.equal(r[1].uncapped, false);
  assert.equal(r[2].enabled, false);
});

test('key names are capital names ending in _KEY, never a value', () => {
  assert.equal(validKeyName('BRAVE_API_KEY'), true);
  for (const bad of ['brave', 'sk-live-123', 'DATABASE_URL', 'KEY', '', null]) assert.equal(validKeyName(bad), false, String(bad));
});

test('a change carries only what was filled in', () => {
  const r = buildChange({ policy: 'free_first', providers: { brave: { enabled: true, daily: '30', monthly: '', cost: '0,01' } }, ceiling: '5', cacheEntries: '' });
  assert.deepEqual(r.change, { routing: { policy: 'free_first' }, providers: { brave: { enabled: true, daily_cap: 30, cost_per_call: 0.01 } }, budget: { monthly_ceiling: 5 } });
});

test('the first invalid field stops the whole change', () => {
  assert.deepEqual(buildChange({ providers: { brave: { daily: '-1' } } }), { error: 'brave.daily' });
  assert.deepEqual(buildChange({ providers: { brave: { cost: 'abc' } } }), { error: 'brave.cost' });
  assert.deepEqual(buildChange({ policy: 'sideways' }), { error: 'policy' });
  assert.deepEqual(buildChange({ providers: { brave: { keyEnv: 'sk-live-123' } } }), { error: 'brave.key' });
  assert.deepEqual(buildChange({ ceiling: 'x' }), { error: 'ceiling' });
});
