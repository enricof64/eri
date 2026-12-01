// SPDX-License-Identifier: AGPL-3.0-only
// The self-hosted Material Symbols font holds ONLY the icons listed in
// fonts/material-symbols.txt (scripts/fetch-dashboard-fonts.mjs). An icon the
// code uses but the font lacks renders as its name in letters («search»), so
// every literal icon name in js/ and index.html must be in the list.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

import { icon } from '../js/icons.js';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');

const listed = new Set(readFileSync(join(ROOT, 'fonts', 'material-symbols.txt'), 'utf8')
  .split(/\r?\n/).map(l => l.replace(/#.*/, '').trim()).filter(Boolean));

function files(dir) {
  return readdirSync(dir).flatMap(n => {
    const p = join(dir, n);
    return statSync(p).isDirectory() ? files(p) : (p.endsWith('.js') ? [p] : []);
  });
}

// The forms the code uses: icon('name'…), `icon: 'name'` in tables (NAV,
// LAYERS…), an `ICONS`/`icons` array entry is written as icon: too, and
// <span class="ms…">name</span> in markup.
const PATTERNS = [
  /\bicon\(\s*'([a-z0-9_]+)'/g,
  /\bicon:\s*'([a-z0-9_]+)'/g,
  /class="ms(?: [^"]*)?"[^>]*>([a-z0-9_]+)</g,
];

export function usedIcons(text) {
  const out = new Set();
  for (const re of PATTERNS) for (const m of text.matchAll(re)) out.add(m[1]);
  return out;
}

test('every icon used in the code is in the font subset', () => {
  const sources = [...files(join(ROOT, 'js')), join(ROOT, 'index.html')];
  const missing = [];
  let seen = 0;
  for (const f of sources) {
    for (const name of usedIcons(readFileSync(f, 'utf8'))) {
      seen++;
      if (!listed.has(name)) missing.push(`${name} (${f.slice(ROOT.length + 1)})`);
    }
  }
  assert.ok(seen > 20, 'the scan found the icons');
  assert.deepEqual(missing, [], 'add these to fonts/material-symbols.txt and run scripts/fetch-dashboard-fonts.mjs icons');
});

test('icon() is decorative markup and never injects', () => {
  assert.equal(icon('search'), '<span class="ms" aria-hidden="true">search</span>');
  assert.match(icon('neurology', { fill: true, size: 19, cls: 'nav-icon' }),
    /^<span class="ms ms--fill nav-icon" aria-hidden="true" style="font-size:19px">neurology<\/span>$/);
  assert.equal(icon('<img src=x>'), '<span class="ms" aria-hidden="true">help</span>');
  assert.match(icon('x', { cls: '"><b>' }), /&quot;&gt;&lt;b&gt;/);
});

test('the font files are where css/fonts.css looks for them', () => {
  const css = readFileSync(join(ROOT, 'css', 'fonts.css'), 'utf8');
  for (const m of css.matchAll(/url\('\.\.\/fonts\/([^']+)'\)/g)) {
    assert.ok(statSync(join(ROOT, 'fonts', m[1])).size > 1000, m[1]);
  }
  assert.ok(listed.has('help'), 'icon() falls back to «help»');
});
