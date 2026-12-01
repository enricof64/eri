// SPDX-License-Identifier: AGPL-3.0-only
// A connector card that says «Fornito dal server» must not also say «Mancano: …» (js/tabs/sistema.js).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { settingsSource } from './_settings-src.mjs';

const src = settingsSource();

test('connectorCard: missing fields are not reported when the server provides the service', () => {
  assert.match(src, /const serverProvided = !!\(it && it\.state === 'provided_by_server'\);/);
  assert.match(src, /const missing = serverProvided \? \[\] : \(st\?\.missing \|\| \[\]\);/);
});
