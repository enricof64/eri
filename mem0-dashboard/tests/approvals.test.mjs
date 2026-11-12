// Unit tests of the in-chat approval cards (SPEC §26.3):
// `node --test mem0-dashboard/tests/`. Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  cleanCard, applyCard, actionable, countdown, stateKey, details, pinned, outcomeEvents, outcomeIcon,
  confirmCopy,
} from '../js/chat/approvals.js';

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

test('a final outcome leaves the fixed area (SPEC §26.5): pending and approved stay, the rest drop', () => {
  assert.equal(pinned(null), false);
  assert.equal(pinned({ status: 'pending' }), true);
  assert.equal(pinned({ status: 'approved' }), true);      // approved, still running
  for (const status of ['executed', 'failed', 'denied', 'expired', 'cancelled']) {
    assert.equal(pinned({ status }), false);
  }
  // the exact bug: an `executed` update used to pile up in the fixed area forever
  let cards = applyCard([], { id: ID, title: 'T', status: 'pending', expires: NOW + 90,
    can_approve: true, nonce: NONCE });
  cards = applyCard(cards, { id: ID, status: 'executed', summary: 'Importati: 4' });
  assert.deepEqual(cards.filter(pinned), []);
});

test('outcomeEvents: a debounced batch lists every outcome, else the single event', () => {
  assert.deepEqual(outcomeEvents(null), []);
  assert.deepEqual(outcomeEvents({}), []);
  assert.deepEqual(outcomeEvents({ event: 'not an object' }), []);
  const ev = { status: 'executed', title: 'Fatto: x' };
  assert.deepEqual(outcomeEvents({ event: ev }), [ev]);
  const batch = [ev, { status: 'failed' }];
  assert.deepEqual(outcomeEvents({ event: ev, approvals: batch }), batch);   // approvals wins
  assert.deepEqual(outcomeEvents({ event: ev, approvals: [] }), [ev]);       // empty list: fall back
});

test('outcomeIcon: a check mark unless the outcome failed', () => {
  assert.equal(outcomeIcon('executed'), 'task_alt');
  assert.equal(outcomeIcon(undefined), 'task_alt');
  assert.equal(outcomeIcon('failed'), 'error');
  assert.equal(outcomeIcon('denied'), 'block');
  assert.equal(outcomeIcon('expired'), 'schedule');
  assert.equal(outcomeIcon('cancelled'), 'cancel');
});

test('confirmCopy: the modal text comes from the server fields, only while actionable', () => {
  assert.equal(confirmCopy(null), null);
  assert.equal(confirmCopy({ id: ID, status: 'pending', expires: NOW + 10 }), null);      // web cannot approve
  assert.equal(confirmCopy({ id: ID, status: 'pending', expires: NOW + 10, canApprove: true, nonce: 'x' }), null);
  assert.equal(confirmCopy({ id: ID, status: 'executed', canApprove: true, nonce: NONCE }), null);  // already decided
  assert.equal(confirmCopy({ id: ID, status: 'pending', expires: NOW - 1, canApprove: true, nonce: NONCE }), null); // expired
  const c = { id: ID, status: 'pending', expires: NOW + 60, canApprove: true, nonce: NONCE,
              title: 'ERI vuole riavviare litellm', paramsText: 'container: litellm' };
  assert.deepEqual(confirmCopy(c, NOW), { action: 'ERI vuole riavviare litellm', params: 'container: litellm' });
  // no title: the parameters alone are enough to state the action
  assert.deepEqual(confirmCopy({ ...c, title: '' }, NOW), { action: 'container: litellm', params: 'container: litellm' });
});

test('technical details are pretty JSON, plain text as is', () => {
  assert.equal(details('{"a":1}'), '{\n  "a": 1\n}');
  assert.equal(details('[Libreria · importa]\n{"a":1}'), '{\n  "a": 1\n}');
  assert.equal(details('fatto'), 'fatto');
  assert.equal(details(''), '');
});
