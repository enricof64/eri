// SPDX-License-Identifier: MPL-2.0
// 19/12: ERI Code approvals show on the computer that asked (view=1, cards with the nonce), and an embedded
// session never stays on «Opening the ERI Code session…» (js/chat/code.js). Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as C from '../js/chat/code.js';
import { cleanCard } from '../js/chat/approvals.js';

const A1 = 'a'.repeat(32);
const A2 = 'b'.repeat(32);
const NONCE = 'c'.repeat(32);

test('the event stream says «on screen» only while the page is visible', () => {
  assert.equal(C.eventsUrl('/assist', 's1', 7, true), '/assist/v1/code/sessions/s1/events?after=7&view=1');
  assert.equal(C.eventsUrl('/assist', 's1', 7, false), '/assist/v1/code/sessions/s1/events?after=7');
  assert.equal(C.eventsUrl('/assist', '../x', undefined, true), '/assist/v1/code/sessions/..%2Fx/events?after=0&view=1');
});

test('a card with the nonce for this login is approvable here; without it, it waits on the phone', () => {
  const now = 1000 * 1000;
  const mine = cleanCard({ id: A1, kind: 'code', status: 'pending', can_approve: true, nonce: NONCE, expires: 2000 });
  assert.equal(C.approvalView(A1, null, now, mine).state, 'approvable');
  assert.equal(C.approvalView(A1, null, now, mine).card.nonce, NONCE);
  const theirs = cleanCard({ id: A1, kind: 'code', status: 'pending', can_approve: false, expires: 2000 });
  assert.deepEqual(C.approvalView(A1, null, now, theirs), { state: 'waiting', id: A1 });
  const expired = cleanCard({ id: A1, kind: 'code', status: 'pending', can_approve: true, nonce: NONCE, expires: 500 });
  assert.notEqual(C.approvalView(A1, null, now, expired).state, 'approvable');
  // another request's card never decides this one
  assert.notEqual(C.approvalView(A2, null, now, mine).state, 'approvable');
  assert.deepEqual(C.approvalView(null, null, now, mine), { state: 'preparing' });
});

test('the cards of the conversation: linked ones by key, the session\'s others (Full-auto…) as extra', () => {
  const session = { approvals: { start: A1, full_auto: A2, old: 'd'.repeat(32) } };
  const cards = [
    cleanCard({ id: A1, status: 'pending', can_approve: true, nonce: NONCE }),
    cleanCard({ id: A2, status: 'pending', can_approve: true, nonce: NONCE }),
    cleanCard({ id: 'e'.repeat(32), status: 'pending' }),             // another session of the chat: not here
    cleanCard({ id: 'd'.repeat(32), status: 'executed' }),            // decided: not shown
  ];
  const m = C.matchCards(cards, session, [C.START]);
  assert.deepEqual(Object.keys(m.byKey), [C.START]);
  assert.equal(m.byKey[C.START].id, A1);
  assert.deepEqual(m.extra.map(c => c.id), [A2]);
  assert.deepEqual(C.matchCards([], session, [C.START]), { byKey: {}, extra: [] });
  assert.deepEqual(C.matchCards(null, null, null), { byKey: {}, extra: [] });
});
