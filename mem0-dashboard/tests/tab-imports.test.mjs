// A `render…` function used in a tab file must be imported or defined there: a missing import only fails at run
// time, in the browser, on the page that uses it («renderMailConnect is not defined» broke «I miei collegamenti»).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const dir = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'js', 'tabs');
const files = readdirSync(dir).filter((f) => f.endsWith('.js'));

function stripComments(src) {
  return src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/(^|[^:\\'"`])\/\/.*$/gm, '$1');
}

function declared(src) {
  const out = new Set();
  for (const m of src.matchAll(/\b(?:const|let|var)\s*\{([^}]*)\}\s*=/g)) {
    for (const part of m[1].split(',')) out.add(part.trim().split(/\s*:\s*/).pop().split(/\s*=\s*/)[0].trim());
  }
  for (const m of src.matchAll(/import\s*(?:[\w$]+\s*,\s*)?\{([^}]*)\}\s*from/g)) {
    for (const part of m[1].split(',')) {
      const name = part.trim().split(/\s+as\s+/).pop().trim();
      if (name) out.add(name);
    }
  }
  for (const m of src.matchAll(/import\s+([\w$]+)\s+from/g)) out.add(m[1]);
  for (const m of src.matchAll(/(?:async\s+)?function\s*\*?\s*([\w$]+)/g)) out.add(m[1]);
  for (const m of src.matchAll(/\b(?:const|let|var)\s+([\w$]+)\s*=/g)) out.add(m[1]);
  return out;
}

for (const f of files) {
  test(`${f}: every called render… function is imported or defined`, () => {
    const src = stripComments(readFileSync(path.join(dir, f), 'utf8'));
    const have = declared(src);
    const called = new Set([...src.matchAll(/(?<![.\w$])(render[A-Z][\w$]*)\s*\(/g)].map((m) => m[1]));
    const missing = [...called].filter((n) => !have.has(n));
    assert.deepEqual(missing, [], `not imported or defined in js/tabs/${f}: ${missing.join(', ')}`);
  });
}
