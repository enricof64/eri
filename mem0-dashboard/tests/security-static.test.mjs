// SPDX-License-Identifier: AGPL-3.0-only
// Static guards (security audit V3): CSP-compatible pages and safe links. `node --test mem0-dashboard/tests/`
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const read = p => readFileSync(join(root, p), 'utf8');
function jsFiles(dir) {
  return readdirSync(join(root, dir)).flatMap(n => {
    const rel = join(dir, n);
    return statSync(join(root, rel)).isDirectory() ? jsFiles(rel) : rel.endsWith('.js') ? [rel] : [];
  });
}

test('nginx CSP: script-src is self only (no inline, no eval), objects and framing closed', () => {
  // the page policy is the one that names script-src (the static JSON / config.js locations carry a locked-down default-src 'none')
  const m = read('nginx.conf').match(/add_header Content-Security-Policy "([^"]*script-src[^"]*)"/);
  assert.ok(m, 'CSP header present');
  const scriptSrc = m[1].split(';').map(x => x.trim()).find(x => x.startsWith('script-src'));
  assert.equal(scriptSrc, "script-src 'self'");
  assert.match(m[1], /object-src 'none'/);
  assert.match(m[1], /frame-ancestors 'none'/);
  assert.match(m[1], /base-uri 'none'/);
});

test('HTML pages: no inline script and no inline event handler (they would break under the CSP)', () => {
  for (const f of readdirSync(root).filter(n => n.endsWith('.html'))) {
    const h = read(f);
    for (const tag of h.match(/<script\b[^>]*>/gi) || []) assert.match(tag, /\bsrc=/, `${f}: ${tag}`);
    for (const tag of h.match(/<script\b[^>]*>[\s\S]*?<\/script>/gi) || [])
      if (/\bsrc=/.test(tag.match(/<script\b[^>]*>/i)[0])) assert.equal(tag.replace(/<script\b[^>]*>|<\/script>/gi, '').trim(), '', f);
    assert.ok(!/\son[a-z]+\s*=/i.test(h.replace(/<!--[\s\S]*?-->/g, '')), `${f}: inline handler`);
    assert.ok(!/href=["']javascript:/i.test(h), f);
  }
});

test('no eval, new Function, document.write or string timers anywhere in js/', () => {
  for (const f of jsFiles('js')) {
    const s = read(f);
    assert.ok(!/\beval\s*\(|new Function\s*\(|document\.write\s*\(|set(Timeout|Interval)\s*\(\s*['"`]/.test(s), f);
  }
});

test('every target=_blank link carries noopener', () => {
  for (const f of jsFiles('js')) {
    for (const line of read(f).split('\n')) {
      if (!/target="_blank"/.test(line)) continue;
      assert.match(line, /noopener/, `${f}: ${line.trim().slice(0, 120)}`);
    }
  }
});

test('every artifact frame is sandboxed with allow-scripts only', () => {
  const a = read('js/chat/artifacts.js');
  assert.match(a, /IFRAME_SANDBOX = 'allow-scripts';/);
  const p = read('js/tabs/progetti.js');
  for (const tag of p.match(/<iframe\b[^>]*>/g) || []) assert.match(tag, /sandbox="allow-scripts"/);
});
