// SPDX-License-Identifier: AGPL-3.0-only
import test from 'node:test';
import assert from 'node:assert/strict';
import { projectsListPath, projectSpaceId } from '../js/chat/space-chat.js';

test('with a work space the list is the all-spaces one, whatever the scope', () => {
  assert.equal(projectsListPath(true, 'mine'), '/v1/history/spaces/projects?archived=false');
  assert.equal(projectsListPath(true), projectsListPath(true, 'all'));
});
test('without a work space the personal list is kept', () => {
  assert.equal(projectsListPath(false, 'all'), '/v1/history/projects?scope=all&archived=false');
});
test('work marker: only rows with a space', () => {
  assert.equal(projectSpaceId({ id: 'a' }), '');
  assert.equal(projectSpaceId({ space: { id: 'ws_X' } }), 'ws_X');
  assert.equal(projectSpaceId({ space_id: 'ws_Y' }), 'ws_Y');
  assert.equal(projectSpaceId(null), '');
});
