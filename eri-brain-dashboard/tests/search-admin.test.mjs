// SPDX-License-Identifier: MPL-2.0
// Settings → Web search: the pure part (what is saved, what is shown).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as M from '../js/tabs/search-admin-model.js';

const STATE = {
  config_version: 2,
  available_providers: ['kiwix', 'brave', 'tavily', 'exa', 'searxng'],
  providers: [
    { name: 'brave', class: 'quota', key: { env: 'BRAVE_API_KEY', configured: true }, daily_cap: 50, monthly_cap: 1000, cost_per_call: 0.005, allow_over_cap: false },
    { name: 'searxng', class: 'free', key: null, daily_cap: 0, monthly_cap: 0, cost_per_call: 0, allow_over_cap: false },
  ],
  routing: { policy: 'api_first', min_engines: 2, types: { news: ['tavily', 'brave'] } },
  profiles: { general: { ttl_secs: 3600, count: null, order: null }, deep: { ttl_secs: 3600, count: 20, order: null } },
  budget: { monthly_ceiling: 5, alert_at: 0.8 },
  loop_guard: { max_repeats: 4, window_secs: 60 },
  clients: { default_rate_per_min: 60, default_monthly_budget: 0 },
};

test('lists are parsed the way people type them', () => {
  assert.deepEqual(M.parseList('Brave, tavily  exa;brave'), ['brave', 'tavily', 'exa']);
  assert.deepEqual(M.parseList(''), []);
  assert.deepEqual(M.parseList(null), []);
});

test('numbers: empty is none, a bad one is NaN, a negative is refused', () => {
  assert.equal(M.num(''), null);
  assert.equal(M.num('12'), 12);
  assert.ok(Number.isNaN(M.num('abc')) && Number.isNaN(M.num('-1')));
});

test('one row per known provider, with the key state and without any key value', () => {
  const rows = M.providerRows(STATE);
  assert.deepEqual(rows.map(r => r.name), ['kiwix', 'brave', 'tavily', 'exa', 'searxng']);
  const brave = rows.find(r => r.name === 'brave');
  assert.deepEqual([brave.enabled, brave.keyEnv, brave.keyConfigured, brave.monthly], [true, 'BRAVE_API_KEY', true, 1000]);
  assert.equal(rows.find(r => r.name === 'tavily').enabled, false);
  assert.equal(rows.find(r => r.name === 'searxng').hasKeySlot, false);
  assert.ok(!JSON.stringify(rows).includes('secret'));
});

test('saving without an edit reproduces the settings in force', () => {
  const r = M.buildOverlay(STATE, M.formFromState(STATE));
  assert.ok(r.overlay, JSON.stringify(r));
  const o = r.overlay;
  assert.equal(o.routing.policy, 'api_first');
  assert.deepEqual(o.routing.types, { news: { order: ['tavily', 'brave'] } });
  assert.deepEqual(o.providers.brave, { enabled: true, daily_cap: 50, monthly_cap: 1000, cost_per_call: 0.005, allow_over_cap: false, key_env: 'BRAVE_API_KEY' });
  assert.deepEqual(o.providers.tavily, { enabled: false });
  assert.deepEqual(o.profiles.deep, { ttl_secs: 3600, count: 20 });
  assert.deepEqual(o.budget, { monthly_ceiling: 5, alert_at: 0.8 });
  assert.deepEqual(o.clients, { default_rate_per_min: 60, default_monthly_budget: 0 });
});

test('an edit shows up in the overlay, and only valid values leave', () => {
  const f = M.formFromState(STATE);
  f.policy = 'free_first';
  f.providers.brave.monthly = '500';
  f.providers.brave.keyEnv = 'BRAVE_API_KEY_2';
  f.types.code = 'exa, brave';
  f.words.news = 'breaking, urgente';
  const o = M.buildOverlay(STATE, f).overlay;
  assert.equal(o.routing.policy, 'free_first');
  assert.equal(o.providers.brave.monthly_cap, 500);
  assert.equal(o.providers.brave.key_env, 'BRAVE_API_KEY_2');
  assert.deepEqual(o.routing.types.code, { order: ['exa', 'brave'] });
  assert.deepEqual(o.routing.classifier, { news_words: ['breaking', 'urgente'] });
  f.providers.brave.monthly = 'lots';
  assert.equal(M.buildOverlay(STATE, f).error, 'brave.monthly');
  f.providers.brave.monthly = '5';
  f.providers.brave.keyEnv = '/etc/passwd';
  assert.equal(M.buildOverlay(STATE, f).error, 'brave.keyEnv');
});

test('a disabled provider sends only its switch (no stale limits)', () => {
  const f = M.formFromState(STATE);
  f.providers.brave.enabled = false;
  assert.deepEqual(M.buildOverlay(STATE, f).overlay.providers.brave, { enabled: false });
});

test('the overlay never names a URL, an address or a secret value', () => {
  const o = JSON.stringify(M.buildOverlay(STATE, M.formFromState(STATE)).overlay);
  for (const bad of ['base_url', 'listen', 'allow_cidrs', 'http', 'token']) assert.ok(!o.includes(bad), bad);
});

test('badges and counters', () => {
  assert.equal(M.stateTone('ok'), 'ok');
  assert.equal(M.stateTone('alert'), 'warn');
  assert.equal(M.stateTone('capped'), 'bad');
  assert.equal(M.usedOf(3, 10), '3 / 10');
  assert.equal(M.usedOf(3, 0), '3');
});
