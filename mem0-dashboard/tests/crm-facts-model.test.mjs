// SPDX-License-Identifier: AGPL-3.0-only
// SPEC §190.4: the fact cards of the Contacts tab. Fictional data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as M from '../js/tabs/crm-facts-model.js';

const NOTES = [
  { id: 1, body: 'ordinaria' },
  { id: 2, fact: { fact_id: 'aaaaaaaaaaaa', tags: ['sensibile', 'salute'], source: 'whatsapp-1:1', date: '2026-11-04', manual: false, text: 'Mi ha detto che x' } },
  { id: 3, fact: { fact_id: 'bbbbbbbbbbbb', tags: [], source: 'whatsapp-1:1', date: '2026-11-09', manual: true, text: 'Mi ha detto che y' } },
];

test('splitNotes separates fact cards from plain notes, newest fact first', () => {
  const { facts, plain } = M.splitNotes(NOTES);
  assert.deepEqual(plain.map(n => n.id), [1]);
  assert.deepEqual(facts.map(f => f.noteId), [3, 2]);
  assert.equal(facts[1].sensitive, true);
  assert.equal(facts[0].manual, true);
  assert.deepEqual(M.splitNotes(null), { facts: [], plain: [] });
});

test('the «sensibili» filter keeps only tagged facts', () => {
  const { facts } = M.splitNotes(NOTES);
  assert.deepEqual(M.filterFacts(facts, 'sensitive').map(f => f.noteId), [2]);
  assert.equal(M.filterFacts(facts, 'all').length, 2);
});

test('parseTags is strict and bounded', () => {
  assert.deepEqual(M.parseTags('#Sensibile salute, salute x <b>'), ['sensibile', 'salute']);
  assert.deepEqual(M.parseTags(''), []);
});

test('auditLeft lists the layers that still hold the fact', () => {
  assert.deepEqual(M.auditLeft({ hits: { monica_note: 0, rag_monica_doc: 1, memories: 2 } }), ['rag_monica_doc', 'memories']);
  assert.deepEqual(M.auditLeft(null), []);
});
