// A connector card that says «Fornito dal server» must not also say «Mancano: …» (js/tabs/sistema.js).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const src = readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'js', 'tabs', 'sistema.js'), 'utf8');

test('connectorCard: missing fields are not reported when the server provides the service', () => {
  assert.match(src, /const serverProvided = !!\(it && it\.state === 'provided_by_server'\);/);
  assert.match(src, /const missing = serverProvided \? \[\] : \(st\?\.missing \|\| \[\]\);/);
});
