// SPDX-License-Identifier: MPL-2.0
// The emergency-stop panel: the view tolerates an empty answer, and both languages carry every string it uses. Invented data only.
import './_i18n-stub.mjs';
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import { view } from '../js/tabs/unattended-stop.js';

test('view: an empty or odd answer means off', () => {
  assert.deepEqual(view({}), { active: false, since: 0 });
  assert.deepEqual(view(null), { active: false, since: 0 });
  assert.deepEqual(view({ active: 'yes', since: 'x' }), { active: false, since: 0 });
  assert.deepEqual(view({ active: true, since: 1767000000 }), { active: true, since: 1767000000 });
});

test('both languages have every string of the panel', () => {
  const src = readFileSync(new URL('../js/tabs/unattended-stop.js', import.meta.url), 'utf8');
  const keys = [...new Set([...src.matchAll(/tab\.sistema\.unattended\.([a-z_]+)/g)].map(m => m[1]))];
  assert.ok(keys.length >= 8);
  for (const l of ['en', 'it']) {
    const u = JSON.parse(readFileSync(new URL(`../locales/${l}.json`, import.meta.url), 'utf8')).tab.sistema.unattended;
    for (const k of keys) assert.ok(typeof u[k] === 'string' && u[k], `${l}: ${k}`);
  }
});
