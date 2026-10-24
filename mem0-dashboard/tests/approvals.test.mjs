// Unit tests of the in-chat approval cards (SPEC §26.3):
// `node --test mem0-dashboard/tests/`. Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { cleanCard, applyCard, actionable, countdown, stateKey, details } from '../js/chat/approvals.js';

const ID = 'a'.repeat(32);
const NONCE = 'b'.repeat(32);
const NOW = 1_000_000;

test('cleanCard refuses bad ids and keeps the nonce only when valid', () => {
  assert.equal(cleanCard({ id: 'nope' }), null);
  assert.equal(cleanCard(null), null);
  const web = cleanCard({ id: ID, can_approve: false, title: 'ERI vuole fare una prova' });
  assert.equal(web.canApprove, false);
  assert.equal(web.nonce, null);
  const phone = cleanCard({ id: ID, can_approve: true, nonce: NONCE });
  assert.equal(phone.canApprove, true);
  assert.equal(cleanCard({ id: ID, can_approve: true, nonce: 'x' }).canApprove, false);
});

test('updates merge into the same card and never revive the nonce', () => {
  let cards = applyCard([], { id: ID, title: 'T', params_text: 'film: 4', status: 'pending',
    expires: NOW + 90, can_approve: true, nonce: NONCE });
  assert.equal(cards.length, 1);
  assert.ok(actionable(cards[0], NOW));
  assert.equal(countdown(cards[0], NOW), '1:30');
  cards = applyCard(cards, { id: ID, status: 'executed', summary: 'Importati: 4' });
  assert.equal(cards.length, 1);
  assert.equal(cards[0].title, 'T');
  assert.equal(cards[0].paramsText, 'film: 4');
  assert.equal(cards[0].nonce, null);
  assert.equal(actionable(cards[0], NOW), false);
  assert.equal(stateKey(cards[0], NOW), 'executed');
  assert.equal(applyCard(cards, { id: 'bad' }), cards);
});

test('state of a card the web cannot approve is «approve on the phone»', () => {
  const c = cleanCard({ id: ID, status: 'pending', expires: NOW + 10 });
  assert.equal(stateKey(c, NOW), 'phone');
  assert.equal(stateKey(c, NOW + 20), 'expired');
});

test('technical details are pretty JSON, plain text as is', () => {
  assert.equal(details('{"a":1}'), '{\n  "a": 1\n}');
  assert.equal(details('[Libreria · importa]\n{"a":1}'), '{\n  "a": 1\n}');
  assert.equal(details('fatto'), 'fatto');
  assert.equal(details(''), '');
});
