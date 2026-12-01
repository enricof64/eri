// SPDX-License-Identifier: AGPL-3.0-only
// SPEC §91: ERI Code in ERI Chat's view (js/chat/code.js). Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as C from '../js/chat/code.js';

test('a Code conversation is recognised by its session', () => {
  assert.equal(C.sessionOfConversation({ id: 'c1', category: 'code', code: { session_id: 's1', path: 'demo-app' } }), 's1');
  assert.equal(C.sessionOfConversation({ id: 'c2', category: 'chat' }), null);
  assert.equal(C.sessionOfConversation({ id: 'c3', category: 'code' }), null);
  // never a path or a URL from the list as an id
  assert.equal(C.sessionOfConversation({ id: 'c4', category: 'code', code: { session_id: '../x' } }), null);
  assert.equal(C.sessionOfConversation(null), null);
});

test('the turns become the chat messages', () => {
  const turns = [
    { user: 'Add slugify', steps: [{ id: 't1', kind: 'tool', name: 'bash', status: 'ok' }], text: 'Done.', outcome: 'ok' },
    { user: 'Run the tests', steps: [], text: '', outcome: 'timeout' },
    { user: 'Thanks', steps: [], text: '', outcome: 'ok' },
    { user: 'Now the docs', steps: [], text: '', outcome: null },
  ];
  const m = C.chatMessages('s1', turns, true);
  assert.deepEqual(m.map(x => x.role), ['user', 'assistant', 'user', 'assistant', 'user', 'user', 'assistant']);
  assert.equal(m[1].content, 'Done.');
  assert.equal(m[1].steps.length, 1);
  assert.equal(m[m.length - 1].streaming, true);
  assert.equal(m[1].streaming, false);
  assert.deepEqual(m.filter(x => x.role === 'assistant').map(x => C.turnOf(x.id)), [0, 1, 3]);
  assert.equal(C.turnOf(m[0].id), null);
  // a stopped session: nothing streams, no answer is invented for the last turn
  assert.equal(C.chatMessages('s1', turns, false).at(-1).role, 'user');
});

test('outcomes worth a line', () => {
  assert.equal(C.outcomeShown(null), false);
  assert.equal(C.outcomeShown('ok'), false);
  assert.equal(C.outcomeShown(C.CONTINUED), false);
  assert.equal(C.outcomeShown('error'), true);
});
