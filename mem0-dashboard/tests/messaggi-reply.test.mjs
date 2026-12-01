// SPDX-License-Identifier: AGPL-3.0-only
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { replyable, newClientId, sendErrorKey, canReply } from '../js/tabs/messaggi-model.js';

test('only a 9-digit key is replyable', () => {
  assert.equal(replyable('612345678'), true);
  for (const k of ['s:38656', 'a:LA POSTE', '12345', '', null, '6123456789']) assert.equal(replyable(k), false);
});
test('client ids are valid for the server and differ', () => {
  const a = newClientId(); const b = newClientId();
  assert.match(a, /^[A-Za-z0-9_-]{8,64}$/);
  assert.notEqual(a, b);
});
test('error keys: known codes map, unknown never leak', () => {
  assert.equal(sendErrorKey('sms.bridge_disconnected'), 'tab.messaggi.err.bridge_disconnected');
  assert.equal(sendErrorKey('something else'), 'tab.messaggi.err.generic');
  assert.equal(sendErrorKey(''), 'tab.messaggi.err.generic');
});
test('canReply needs a person key and an available server', () => {
  assert.equal(canReply('612345678', { available: true }), true);
  assert.equal(canReply('612345678', { available: false }), false);
  assert.equal(canReply('s:1', { available: true }), false);
  assert.equal(canReply('612345678', null), false);
});
