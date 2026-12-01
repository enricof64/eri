// SPDX-License-Identifier: AGPL-3.0-only
// #381: on a not-linked connector card, Settings shows «Unlocks: …».
// The English line lives in the backend (Connector.unlocks); the Italian one
// in it.json under connector.<key>.unlocks. These tests keep the two in step.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..', '..');
const en = JSON.parse(readFileSync(join(here, '..', 'locales', 'en.json'), 'utf8'));
const it = JSON.parse(readFileSync(join(here, '..', 'locales', 'it.json'), 'utf8'));

const connDir = join(root, 'packages', 'brain_core', 'connectors');
const backendKeys = readdirSync(connDir)
  .filter(f => f.endsWith('.py') && !f.startsWith('test_'))
  .flatMap(f => [...readFileSync(join(connDir, f), 'utf8').matchAll(/^\s+key = "([^"]+)"/gm)].map(m => m[1]))
  .sort();

test('the label carries the {text} placeholder in both languages', () => {
  assert.match(en.tab.sistema.svc.unlocks, /\{text\}/);
  assert.match(it.tab.sistema.svc.unlocks, /\{text\}/);
});

test('every backend connector has an Italian «unlocks» line, and no stray ones', () => {
  assert.ok(backendKeys.length > 0, 'no connector keys found');
  const translated = Object.entries(it.connector)
    .filter(([, v]) => v && typeof v.unlocks === 'string')
    .map(([k]) => k)
    .sort();
  assert.deepEqual(translated, backendKeys);
});

test('each Italian line is one short sentence', () => {
  for (const key of backendKeys) {
    const line = it.connector[key].unlocks;
    assert.ok(line.trim().length > 0, key);
    assert.ok(!line.includes('\n'), key);
    assert.ok(line.length <= 140, `${key}: ${line.length} chars`);
  }
});
