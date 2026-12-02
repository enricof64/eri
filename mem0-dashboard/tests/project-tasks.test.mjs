// SPDX-License-Identifier: AGPL-3.0-only
// The «Tasks» card of a project page: the query it asks and how it reads a row (js/work/project-tasks-model.js).
import test from 'node:test';
import assert from 'node:assert/strict';
import * as PT from '../js/work/project-tasks-model.js';

test('the card asks for the caller\'s open tasks of THIS project', () => {
  assert.equal(PT.listQuery('pr_a', 'enrico'), 'type=task&project=pr_a&status=open&user_id=enrico');
  assert.match(PT.listQuery('pr a/b', 'x y'), /project=pr%20a%2Fb&status=open&user_id=x%20y$/);
});

test('a row: ref from the item or from its id, due day only, tickets never tickable', () => {
  assert.equal(PT.refOf({ id: 'task:ab12cd', ref: 'ab12cd' }), 'ab12cd');
  assert.equal(PT.refOf({ id: 'task:zz9999' }), 'zz9999');
  assert.equal(PT.dueDay({ due: '2026-12-03T10:00:00+01:00' }), '2026-12-03');
  assert.equal(PT.dueDay({ due: null }), '');
  assert.deepEqual(PT.tasksOnly([{ type: 'task', id: 'a' }, { type: 'ticket', id: 'b' }, null]).map(i => i.id), ['a']);
});
