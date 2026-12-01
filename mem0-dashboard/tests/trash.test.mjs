// SPDX-License-Identifier: AGPL-3.0-only
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { toMs, daysLeft, chatRows, ticketRows, routes } from '../js/chat/trash.js';

test('days left before the purge, from epoch seconds or ISO', () => {
  const now = Date.UTC(2026, 9, 15, 12);
  assert.equal(daysLeft(now / 1000 + 30 * 86400, now), 30);
  assert.equal(daysLeft(new Date(now + 36 * 3600 * 1000).toISOString(), now), 2);
  assert.equal(daysLeft(now / 1000 - 10, now), 0);
  assert.equal(daysLeft(null, now), null);
  assert.equal(daysLeft('garbage', now), null);
  assert.ok(Number.isNaN(toMs('')));
});

test('rows of the two trash answers, unknown shapes dropped', () => {
  assert.deepEqual(chatRows({ results: [{ id: 'c1', title: 'Orto', purge_after: 5 }, null, { title: 'x' }] }),
    [{ kind: 'chat', id: 'c1', title: 'Orto', purgeAfter: 5, deletedAt: undefined }]);
  assert.deepEqual(chatRows(null), []);
  const rows = ticketRows({ items: [
    { kind: 'ticket', id: 'tk_1', key: 'ACME-3', title: 'Login', purge_after: 'p' },
    { kind: 'comment', id: 'tc_1', ticket_key: 'ACME-3', excerpt: 'ciao' },
    { kind: 'other', id: 'x' }] });
  assert.deepEqual(rows.map(r => [r.kind, r.title]), [['ticket', 'ACME-3 Login'], ['comment', 'ACME-3 · ciao']]);
});

test('routes encode ids and put the space in the path', () => {
  assert.deepEqual(routes({ kind: 'chat', id: 'a/b' }), {
    restore: '/v1/history/trash/a%2Fb/restore', purge: '/v1/history/trash/a%2Fb' });
  assert.deepEqual(routes({ kind: 'ticket', id: 'tk_1' }, 'ws_1'), {
    restore: '/v1/spaces/ws_1/trash/tk_1/restore', purge: '/v1/spaces/ws_1/trash/tk_1' });
});
