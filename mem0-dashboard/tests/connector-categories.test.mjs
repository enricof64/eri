// SPDX-License-Identifier: AGPL-3.0-only
// Settings › Connectors: each card shows its category. The ids come from the
// backend (packages/brain_core/connectors/*.py, Italian slugs) and the label
// from tab.sistema.cat.kind.<id>; these tests keep the three in step.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

import { settingsSource } from './_settings-src.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..', '..');
const en = JSON.parse(readFileSync(join(here, '..', 'locales', 'en.json'), 'utf8')).tab.sistema.cat.kind || {};
const it = JSON.parse(readFileSync(join(here, '..', 'locales', 'it.json'), 'utf8')).tab.sistema.cat.kind || {};

const connDir = join(root, 'packages', 'brain_core', 'connectors');
const backend = [...new Set(readdirSync(connDir)
  .filter(f => f.endsWith('.py') && !f.startsWith('test_'))
  .flatMap(f => [...readFileSync(join(connDir, f), 'utf8').matchAll(/^\s+category = "([^"]+)"/gm)].map(m => m[1])))].sort();

const sistema = settingsSource();
const toneKeys = [...(sistema.match(/const CAT_TONE = \{([^}]+)\}/)?.[1] || '').matchAll(/(\w+):/g)].map(m => m[1]);

const label = (cat, k) => assert.ok(typeof cat[k] === 'string' && cat[k].trim(), k);

test('the backend declares categories', () => {
  assert.ok(backend.length > 0, 'no category found in packages/brain_core/connectors');
});

test('every backend category has a label in both languages', () => {
  for (const k of backend) { label(en, k); label(it, k); }
});

test('every coloured category (CAT_TONE) has a label too', () => {
  assert.ok(toneKeys.length > 0, 'CAT_TONE not found');
  for (const k of toneKeys) { label(en, k); label(it, k); }
});

test('English and Italian list the same categories', () => {
  assert.deepEqual(Object.keys(en).sort(), Object.keys(it).sort());
});

test('the card renders the label, not the raw id', () => {
  assert.match(sistema, /t\(`tab\.sistema\.cat\.kind\.\$\{c\.category\}`, null, c\.category\)/);
});
