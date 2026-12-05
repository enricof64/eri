// SPDX-License-Identifier: AGPL-3.0-only
// Map tab on an install without a GPS connector or a filled photo index: an empty state, not "Error: HTTP 502".
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const src = readFileSync(new URL('../js/tabs/mappa.js', import.meta.url), 'utf8');
const loc = l => JSON.parse(readFileSync(new URL(`../locales/${l}.json`, import.meta.url), 'utf8')).tab.mappa;

test('no Dawarich token (503) shows the friendly line, not the raw error', () => {
  assert.match(src, /r\.status === 503 && \/no dawarich\/i\.test\(detail\)/);
  assert.match(src, /t\('tab\.mappa\.no_gps_connector'\)/);
});

test('photo days: 404/502/503 is an empty state', () => {
  assert.match(src, /\[404, 502, 503\]\.includes\(r\.status\)/);
  assert.match(src, /t\('tab\.mappa\.days_unavailable'\)/);
});

test('both new strings exist in en and it', () => {
  for (const l of ['en', 'it']) for (const k of ['no_gps_connector', 'days_unavailable']) assert.ok(loc(l)[k], `${l}.${k}`);
});
