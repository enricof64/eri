// SPDX-License-Identifier: AGPL-3.0-only
import test from 'node:test';
import assert from 'node:assert/strict';
import { createLoads, READING, READY, FAILED } from '../js/chat/attachment-load.js';

const file = (name, n = 4) => ({ name, size: n });
const gate = () => { let ok, no; const p = new Promise((a, b) => { ok = a; no = b; }); return { p, ok, no }; };
const tick = () => new Promise(r => setTimeout(r, 0));

test('a new file reads at once: reading, then ready, and the host hears about it', async () => {
  const g = gate(); let changes = 0;
  const loads = createLoads({ read: () => g.p });
  loads.configure({ onChange: () => changes++ });
  const a = file('a.pdf');
  loads.sync([a]);
  assert.equal(loads.state(a), READING);
  assert.equal(loads.allReady([a]), false);
  g.ok(new Uint8Array(4)); await tick();
  assert.equal(loads.state(a), READY);
  assert.equal(loads.allReady([a]), true);
  assert.ok(changes >= 2);
});

test('an unreadable file fails once, stays failed and holds the send', async () => {
  const failed = [];
  const loads = createLoads({ read: () => Promise.reject(new Error('gone')) });
  loads.configure({ onFailed: f => failed.push(f.name) });
  const a = file('a.pdf'), b = file('b.txt');
  loads.sync([a]); await tick();
  assert.equal(loads.state(a), FAILED);
  loads.sync([a, b]); await tick();            // the second sync does not read `a` again
  assert.deepEqual(failed, ['a.pdf', 'b.txt']);
  assert.equal(loads.allReady([a]), false);
  loads.sync([]);                              // the X removes it: the send is free again
  assert.equal(loads.allReady([]), true);
});

test('a file that is not followed counts as ready', () => {
  assert.equal(createLoads().allReady([file('x')]), true);
});

test('a file removed while it is being read is forgotten, its late bytes dropped', async () => {
  const g = gate();
  const loads = createLoads({ read: () => g.p });
  const a = file('a.pdf');
  loads.sync([a]);
  loads.sync([]);
  g.ok(new Uint8Array(4)); await tick();
  assert.equal(loads.state(a), undefined);
  assert.equal(loads.take(a), null);
});

test('the bytes read at the pick are handed over once; the cache has a ceiling', async () => {
  const loads = createLoads({ read: async f => new Uint8Array(f.size), cacheBytes: 10 });
  const a = file('a', 6), b = file('b', 6);
  loads.sync([a, b]); await tick();
  assert.equal(loads.allReady([a, b]), true);
  assert.equal(loads.take(a)?.length, 6);
  assert.equal(loads.take(a), null);           // once
  assert.equal(loads.take(b), null);           // would have passed the ceiling: the send reads it itself
});

test('the same File is read once however often the list is synced', async () => {
  let reads = 0;
  const loads = createLoads({ read: async () => { reads++; return new Uint8Array(1); } });
  const a = file('a');
  loads.sync([a]); loads.sync([a]); await tick(); loads.sync([a]);
  assert.equal(reads, 1);
});
