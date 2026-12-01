// SPDX-License-Identifier: AGPL-3.0-only
// The web chat never draws a message twice (same bug class as the ERI Chat duplicate-key crash).
import test from 'node:test';
import assert from 'node:assert/strict';
import { uniqueById, mergeOlder } from '../js/chat/stream.js';

test('uniqueById keeps each id once, the last copy winning', () => {
  const out = uniqueById([{ id: 'a', v: 1 }, { id: 'b' }, { id: 'a', v: 2 }]);
  assert.deepEqual(out.map(m => m.id), ['b', 'a']);
  assert.equal(out[1].v, 2);
  const clean = [{ id: 'x' }, { id: 'y' }];
  assert.equal(uniqueById(clean), clean);
  assert.deepEqual(uniqueById(null), []);
});

test('the same older page merged twice adds it once, shown copies stay', () => {
  const shown = [{ id: 'm3', content: 'new' }, { id: 'm4' }];
  const page = [{ id: 'm1' }, { id: 'm2' }, { id: 'm3', content: 'old' }];
  const once = mergeOlder(page, shown);
  const twice = mergeOlder(page, once);
  assert.deepEqual(twice.map(m => m.id), ['m1', 'm2', 'm3', 'm4']);
  assert.equal(twice[2].content, 'new');
});
