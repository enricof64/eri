// SPDX-License-Identifier: AGPL-3.0-only
// Memory provenance and review (SPEC §166): js/tabs/memory-review-model.js
import test from 'node:test';
import assert from 'node:assert/strict';
import * as MR from '../js/tabs/memory-review-model.js';

const DOC = { id: 'm1', user_id: 'alice', memory: 'La cauzione è di 1.800 €',
  provenance: { kind: 'document', doc_id: '/dav/a/Contratto%20affitto.pdf', title: 'Contratto%20affitto.pdf',
    page: 4, confidence: 0.93, conflicts: [], status: 'unconfirmed' } };
const CHAT = { id: 'm2', memory: 'Il mutuo dura 180 mesi', updated_at: '2026-11-05',
  provenance: { kind: 'conversation', conversation_id: 'c-9', said_by: null, conflicts: [] } };
const CONFLICT = { id: 'm3', memory: 'La cauzione è di 1.800 €', updated_at: '2026-10-01',
  provenance: { kind: 'conversation', conflicts: [{ doc_id: 'd1', title: 'Contratto', page: 4,
    memory_value: '1.800 €', document_value: 'euro 1.500,00', snippet: 'deposito…' }] } };

test('source chip: a document opens at its page, a chat opens the conversation', () => {
  const c = MR.sourceChip(DOC);
  assert.equal(c.key, 'tab.memorie.prov.document_page');
  assert.deepEqual(c.params, { title: 'Contratto affitto.pdf', page: 4 });
  assert.deepEqual(c.open.doc, { docId: '/dav/a/Contratto%20affitto.pdf', title: 'Contratto affitto.pdf',
    page: 4, quote: '', source: '', userId: 'alice' });
  const h = MR.sourceChip(CHAT);
  assert.equal(h.key, 'tab.memorie.prov.chat_unknown');
  assert.deepEqual(h.open, { conversation: 'c-9' });
  assert.equal(MR.sourceChip({ ...CHAT, provenance: { kind: 'conversation', said_by: 'assistant' } }).key,
    'tab.memorie.prov.chat_assistant');
  assert.deepEqual(MR.sourceChip({ memory: 'x' }), { key: 'tab.memorie.prov.unknown', params: {}, kind: 'unknown', open: null });
  assert.equal(MR.sourceChip({ provenance: { kind: 'document', title: 'Busta paga' } }).open, null);   // known by name only
});

test('badge, confidence and actions', () => {
  assert.equal(MR.badge(DOC), '');
  assert.equal(MR.badge(CHAT), 'unconfirmed');
  assert.equal(MR.badge(CONFLICT), 'conflict');
  assert.equal(MR.badge({ provenance: { kind: 'conversation', said_by: 'person' } }), '');
  assert.equal(MR.badge(MR.afterConfirm(CONFLICT)), 'confirmed');
  assert.equal(MR.confidencePct(DOC), 93);
  assert.equal(MR.confidencePct(CHAT), '');
  assert.deepEqual(MR.actions(CONFLICT), { confirm: true, useDocument: true, outdated: false });
  assert.deepEqual(MR.actions(MR.afterConfirm(DOC)), { confirm: false, useDocument: false, outdated: false });
});

test('conflict line and review order', () => {
  assert.deepEqual(MR.conflictInfo(CONFLICT), { title: 'Contratto', page: 4, mine: '1.800 €',
    theirs: 'euro 1.500,00', docId: 'd1', snippet: 'deposito…' });
  assert.equal(MR.conflictInfo(CHAT), null);
  assert.deepEqual(MR.sortReview([CHAT, DOC, CONFLICT]).map(m => m.id), ['m3', 'm2', 'm1']);
  assert.deepEqual(MR.sortReview(null), []);
});
