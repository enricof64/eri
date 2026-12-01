// SPDX-License-Identifier: AGPL-3.0-only
// Memory proposals (B3): js/tabs/memory-proposals-model.js
import test from 'node:test';
import assert from 'node:assert/strict';
import * as MP from '../js/tabs/memory-proposals-model.js';

const Q = {
  budget: { daily: 5, decided_today: 2, remaining: 3 }, pending: { documents: 4, proposals: 6 },
  documents: [
    { doc_id: '/dav/a/Appunti%20casa.md', title: 'Appunti%20casa.md', proposals: [{ id: 'p1', subject: 'owner', reason: 'sensitive_category' }, { id: 'p2', subject: 'owner', reason: 'sensitive_category' }] },
    { doc_id: 'd2', title: '', proposals: [{ id: 'p3', subject: 'third', subject_ref: 'Teo Prova', reason: 'third_party_fact' }] },
    { doc_id: 'd3', proposals: [] },
  ],
};

test('the queue is normalised: empty documents leave, titles are readable, the budget is carried', () => {
  const q = MP.normalizeQueue(Q);
  assert.deepEqual(q.documents.map(d => d.title), ['Appunti casa.md', 'd2']);
  assert.deepEqual([q.remaining, q.daily, q.decidedToday, q.pendingDocuments, q.pendingProposals], [3, 5, 2, 4, 6]);
});

test('an old or odd answer never throws', () => {
  for (const bad of [null, {}, { documents: 'x' }, { documents: [null, 3] }]) {
    const q = MP.normalizeQueue(bad);
    assert.deepEqual(q.documents, []);
    assert.equal(q.remaining, 0);
  }
});

test('who a proposal is about, and why it waits', () => {
  assert.equal(MP.aboutOf({ subject: 'third', subject_ref: ' Teo Prova ' }), 'Teo Prova');
  assert.equal(MP.aboutOf({ subject: 'owner' }), '');
  assert.equal(MP.reasonKey('household_member'), 'tab.memorie.proposals.reason.household_member');
  assert.equal(MP.reasonKey('anything-new'), 'tab.memorie.proposals.reason.propose_document');
});

test('after a decision the proposals leave, and a document with none left disappears', () => {
  const q = MP.normalizeQueue(Q);
  const a = MP.withoutProposals(q, ['p1']);
  assert.equal(a.documents.length, 2);
  assert.equal(a.documents[0].proposals.length, 1);
  assert.equal(a.pendingProposals, 5);
  const b = MP.withoutProposals(a, ['p2', 'p3']);
  assert.equal(b.documents.length, 0);
  assert.equal(b.pendingProposals, 3);
});

test('the «still true» answer is normalised and never throws', () => {
  assert.deepEqual(MP.normalizeStale({ pending: 3, results: [{ id: 'a', memory: 'x' }, { id: '', memory: 'y' }, null] }), { cards: [{ id: 'a', memory: 'x' }], pending: 3 });
  assert.deepEqual(MP.normalizeStale(null), { cards: [], pending: 0 });
});
