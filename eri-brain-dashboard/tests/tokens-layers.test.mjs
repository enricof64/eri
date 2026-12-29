// SPDX-License-Identifier: MPL-2.0
// The canonical token layers (css/tokens.css section 4): every token the shared
// CSS reads exists, and base.css stacks only with the z-index scale.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const read = f => readFileSync(new URL(`../css/${f}`, import.meta.url), 'utf8');
const tokens = read('tokens.css');
const base = read('base.css');
const defined = new Set([...tokens.matchAll(/(--[a-z0-9-]+)\s*:/gi)].map(m => m[1]));

test('every --token read by base.css is defined in tokens.css or set at runtime', () => {
  const runtime = new Set(['--accent', '--on-accent', '--nav-h', '--cyan', '--violet', '--red', '--text', '--bg', '--bg-2']);
  const used = [...base.matchAll(/var\((--[a-z0-9-]+)/gi)].map(m => m[1]);
  for (const u of used) assert.ok(defined.has(u) || runtime.has(u), `${u} is read by base.css but defined nowhere`);
});

test('base.css has no bare z-index number', () => {
  for (const m of base.matchAll(/z-index:\s*([^;}]+)/g)) assert.match(m[1].trim(), /^var\(--z-/, `z-index: ${m[1]}`);
});

test('the z-index scale is strictly ordered', () => {
  const z = n => Number(tokens.match(new RegExp(`--z-${n}:\\s*(\\d+)`))[1]);
  const order = ['base', 'raised', 'sticky', 'overlay', 'sheet', 'toast', 'top'].map(z);
  assert.deepEqual(order, [...order].sort((a, b) => a - b));
  assert.equal(new Set(order).size, order.length);
});

test('card and button variants exist', () => {
  for (const c of ['.card--subtle', '.card--panel', '.card--raised', '.btn--primary', '.btn--secondary', '.btn--ghost', '.btn--danger'])
    assert.ok(base.includes(c), c);
});

test('touch target token is 48px', () => assert.match(tokens, /--hit-min:\s*48px/));
