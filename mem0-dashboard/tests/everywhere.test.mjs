// SPDX-License-Identifier: AGPL-3.0-only
// «Recenti» lists every space together (SPEC §191.5): the path of the person's own view, never per space.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as SC from '../js/chat/space-chat.js';

test('everywherePath: archived + limit, category and cursor only when asked', () => {
  assert.equal(SC.everywherePath({}), '/v1/history/spaces/conversations?archived=false&limit=50');
  assert.equal(SC.everywherePath({ archived: true, limit: 30, category: 'code', before: 1731600000.5 }),
    '/v1/history/spaces/conversations?archived=true&limit=30&category=code&before=1731600000.5');
});

test('a work row carries its space chip; a personal row nothing', () => {
  assert.equal(SC.convSpaceMeta({ id: 'a' }), null);
  assert.equal(SC.convSpaceMeta({ id: 'b', space_id: 'ws_X', project: { name: 'Scan' }, visibility: 'private' }).project, 'Scan');
});
