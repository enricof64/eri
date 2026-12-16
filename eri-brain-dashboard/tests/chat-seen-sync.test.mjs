// SPDX-License-Identifier: MPL-2.0
// Seen cursor shared by a person's devices (SPEC §16.10): `node --test eri-brain-dashboard/tests/`. Fictional data.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { parseSeen, markSeen, isUnread, mergeServerSeen, queueSeen, parseSeenQueue } from '../js/chat/layout.js';

test('server cursor wins over the first-run baseline', () => {
  const seen = parseSeen('', 1000);                       // brand-new device, baseline 1000
  assert.equal(isUnread({ id: 'a', updated_at: 900 }, seen), false);                     // no cursor: baseline
  assert.equal(isUnread({ id: 'a', updated_at: 1500 }, seen), true);
  assert.equal(isUnread({ id: 'a', updated_at: 1500, seen_at: 1600 }, seen), false);     // opened elsewhere
  assert.equal(isUnread({ id: 'a', updated_at: 900, seen_at: 500 }, seen), true);        // server says unread
});

test('unread = updated more than 1 s after max(local, server)', () => {
  const seen = parseSeen('', 0);
  markSeen(seen, 'a', 2000);
  assert.equal(isUnread({ id: 'a', updated_at: 2000.5, seen_at: 1000 }, seen), false);   // local newer
  assert.equal(isUnread({ id: 'a', updated_at: 2002, seen_at: 1000 }, seen), true);
  assert.equal(isUnread({ id: 'a', updated_at: 3000, seen_at: 3000 }, seen), false);      // server newer
  assert.equal(isUnread({ id: 'a', updated_at: 3002, seen_at: 3000 }, seen), true);
  assert.equal(isUnread({ id: 'a', updated_at: 9000, seen_at: 1 }, seen, 'a'), false);    // the open one
});

test('an older server without seen_at behaves as before', () => {
  const seen = parseSeen('', 1000);
  assert.equal(isUnread({ id: 'a', updated_at: 1500 }, seen), true);
  assert.equal(isUnread({ id: 'a', updated_at: 1500, seen_at: null }, seen), true);
  assert.equal(isUnread({ id: 'a', updated_at: 1500, seen_at: 'x' }, seen), true);
});

test('own message on device A: seen there, unread on B only if something newer arrives', () => {
  // A sends at t=100: the conversation updates at 100, A marks it seen (cursor 100) and posts it
  const rowAfterSend = { id: 'a', updated_at: 100, seen_at: 100 };
  const deviceB = parseSeen('', 50);
  assert.equal(isUnread(rowAfterSend, deviceB), false);
  assert.equal(isUnread({ ...rowAfterSend, updated_at: 160 }, deviceB), true);            // a reply lands later
});

test('merging a list never lowers and reports changes; nothing is posted by it', () => {
  const seen = parseSeen('', 0);
  markSeen(seen, 'a', 500);
  assert.equal(mergeServerSeen(seen, [{ id: 'a', seen_at: 400 }, { id: 'b', seen_at: 700 }, { id: 'c' }]), true);
  assert.equal(seen.m.a, 500);
  assert.equal(seen.m.b, 700);
  assert.equal('c' in seen.m, false);
  assert.equal(mergeServerSeen(seen, [{ id: 'b', seen_at: 700 }]), false);
  assert.equal(mergeServerSeen(seen, undefined), false);
});

test('the pending queue keeps only the newest mark and survives bad storage', () => {
  const q = {};
  queueSeen(q, 'a', 10); queueSeen(q, 'a', 5); queueSeen(q, 'b', 7); queueSeen(q, '', 9);
  assert.deepEqual(q, { a: 10, b: 7 });
  assert.deepEqual(parseSeenQueue(JSON.stringify(q)), q);
  assert.deepEqual(parseSeenQueue('{bad'), {});
  assert.deepEqual(parseSeenQueue('[1]'), {});
  assert.deepEqual(parseSeenQueue(JSON.stringify({ a: 'x', b: 3 })), { b: 3 });
});
