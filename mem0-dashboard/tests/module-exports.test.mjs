// SPDX-License-Identifier: AGPL-3.0-only
// Every `import { name } from './relative.js'` of the dashboard must name something the target really exports.
// A merge that moves an `export` keyword (or drops it) breaks the page only in the browser: a unit test that
// imports another module never sees it, but the Settings page then shows «Could not load» and nothing else.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, statSync, existsSync } from 'node:fs';
import { join, dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..', 'js');
const files = dir => readdirSync(dir).flatMap(n => {
  const p = join(dir, n);
  return statSync(p).isDirectory() ? files(p) : p.endsWith('.js') ? [p] : [];
});
const strip = s => s.replace(/\/\*[\s\S]*?\*\//g, ' ').replace(/(^|[^:])\/\/[^\n]*/g, '$1');

function exportsOf(src) {
  const s = strip(src);
  const out = new Set();
  for (const m of s.matchAll(/export\s+(?:async\s+)?(?:function\*?|class|const|let|var)\s+([A-Za-z_$][\w$]*)/g)) out.add(m[1]);
  for (const m of s.matchAll(/export\s*\{([^}]*)\}/g)) {
    for (const part of m[1].split(',')) {
      const p = part.trim();
      if (!p) continue;
      const as = p.split(/\s+as\s+/);
      out.add((as[1] || as[0]).trim());
    }
  }
  if (/export\s+default\b/.test(s)) out.add('default');
  const star = [...s.matchAll(/export\s*\*\s*from\s*['"]([^'"]+)['"]/g)].map(m => m[1]);
  return { names: out, star };
}

test('every named import from a relative module is exported by it', () => {
  const cache = new Map();
  const get = p => {
    if (!cache.has(p)) cache.set(p, exportsOf(readFileSync(p, 'utf8')));
    return cache.get(p);
  };
  const has = (p, name, seen = new Set()) => {
    if (seen.has(p)) return false;
    seen.add(p);
    const e = get(p);
    if (e.names.has(name)) return true;
    return e.star.some(rel => {
      const t = resolve(dirname(p), rel);
      return existsSync(t) && has(t, name, seen);
    });
  };
  const bad = [];
  for (const f of files(root)) {
    const s = strip(readFileSync(f, 'utf8'));
    for (const m of s.matchAll(/import\s*\{([^}]*)\}\s*from\s*['"](\.[^'"]+)['"]/g)) {
      const target = resolve(dirname(f), m[2]);
      if (!existsSync(target) || !target.endsWith('.js')) continue;
      for (const part of m[1].split(',')) {
        const name = part.trim().split(/\s+as\s+/)[0].trim();
        if (name && !has(target, name)) bad.push(`${f.slice(root.length + 1)}: ${name} is not exported by ${m[2]}`);
      }
    }
  }
  assert.deepEqual(bad, []);
});
