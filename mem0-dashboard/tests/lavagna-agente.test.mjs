// SPDX-License-Identifier: AGPL-3.0-only
// Lavagna agente (SPEC §427): the board model.
import test from 'node:test';
import assert from 'node:assert/strict';
import { normalizeBoard, agentsOf, card, isOff, total, COLUMNS } from '../js/tabs/lavagna-agente-model.js';

test('the five columns, in order, whatever the server sends', () => {
  const b = normalizeBoard({ agent: 'writer', columns: { done: [{ id: 'as_1', ticket: 'ACME-1' }], bogus: [{ id: 'x' }] } });
  assert.deepEqual(b.columns.map(c => c.id), COLUMNS);
  assert.equal(b.columns.find(c => c.id === 'done').cards[0].ticket, 'ACME-1');
  assert.equal(total(b), 1);
  assert.equal(normalizeBoard(null).columns.length, 5);
});

test('a card clips long text and falls back on unknown modes and origins', () => {
  const c = card({ id: 'as_1', mode: 'shout', origin: 'mars', result: 'x'.repeat(500), outcome: ' needs   the guide ', proposed_done: 1 });
  assert.equal(c.mode, 'work');
  assert.equal(c.origin, 'routine');
  assert.ok(c.excerpt.length <= 160 && c.excerpt.endsWith('…'));
  assert.equal(c.reason, 'needs the guide');
  assert.equal(c.proposedDone, true);
  assert.equal(c.restarts, 0);
});

test('cards without an id are dropped', () => {
  const b = normalizeBoard({ columns: { todo: [null, {}, { id: 'as_2' }] } });
  assert.equal(b.columns[0].cards.length, 1);
});

test('agents of a list: open work first', () => {
  const rows = [{ assignee: 'b', status: 'done' }, { assignee: 'a', status: 'running' }, { assignee: 'a', status: 'queued' },
    { assignee: 'b', status: 'blocked' }, { assignee: '' }, null];
  assert.deepEqual(agentsOf(rows).map(a => [a.id, a.open, a.total]), [['a', 2, 2], ['b', 1, 2]]);
  assert.deepEqual(agentsOf(undefined), []);
});

test('only the precise server code means «off»', () => {
  assert.equal(isOff({ code: 'tickets.handoff_off' }), true);
  assert.equal(isOff({ status: 404, code: 'tickets.not_found' }), false);
  assert.equal(isOff(null), false);
});
