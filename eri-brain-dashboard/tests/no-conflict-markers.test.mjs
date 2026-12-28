// SPDX-License-Identifier: MPL-2.0
// A merge-conflict marker committed by mistake is a syntax error in the browser: the whole page goes blank and the unit tests,
// which import single modules, do not notice. This scans the shipped sources (js, css, html, json) for the three marker lines.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, extname } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(fileURLToPath(new URL('.', import.meta.url)), '..');
const SKIP = new Set(['node_modules', 'vendor', 'tests', '.git']);
const EXT = new Set(['.js', '.mjs', '.css', '.html', '.json']);
const MARKER = /^(<{7}( |$)|={7}$|>{7}( |$))/m;

function* files(dir) {
  for (const name of readdirSync(dir)) {
    if (SKIP.has(name)) continue;
    const p = join(dir, name);
    const st = statSync(p);
    if (st.isDirectory()) yield* files(p);
    else if (EXT.has(extname(p))) yield p;
  }
}

test('no merge-conflict marker in the shipped dashboard sources', () => {
  const bad = [];
  for (const f of files(root)) if (MARKER.test(readFileSync(f, 'utf8'))) bad.push(f.slice(root.length + 1));
  assert.deepEqual(bad, [], `conflict markers in: ${bad.join(', ')}`);
});
