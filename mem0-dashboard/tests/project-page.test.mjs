// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of js/chat/project-page-model.js — node --test, no DOM.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { INSTRUCTIONS_MAX, slugOf, memoriesOf, filterProjects, splitPinned } from '../js/chat/project-page-model.js';

test('instructions limit is the server one', () => assert.equal(INSTRUCTIONS_MAX, 8000));

test('slugOf makes the slug a memory is filed under', () => {
  assert.equal(slugOf('  Casa & Giardino '), 'casa-giardino');
  assert.equal(slugOf(''), '');
});

test('memoriesOf keeps the memories filed under the project by id, brain id or name slug', () => {
  const p = { id: 'p1', name: 'Casa Mia', brain_project_id: 'b9' };
  const list = [
    { id: 1, metadata: { project: 'p1' } }, { id: 2, metadata: { project: 'B9' } },
    { id: 3, metadata: { project: 'casa-mia' } }, { id: 4, metadata: { project: 'other' } },
    { id: 5, metadata: null }, { id: 6 },
  ];
  assert.deepEqual(memoriesOf(p, list).map(m => m.id), [1, 2, 3]);
  assert.deepEqual(memoriesOf(p, null), []);
});

test('search matches name or description; pinned come first', () => {
  const l = [{ id: 1, name: 'Casa', description: 'bollette', pinned: true }, { id: 2, name: 'Work', description: 'Casa nuova' }, { id: 3, name: 'Altro' }];
  assert.deepEqual(filterProjects(l, ' CASA ').map(p => p.id), [1, 2]);
  assert.equal(filterProjects(l, '').length, 3);
  const { pinned, rest } = splitPinned(l);
  assert.deepEqual([pinned.map(p => p.id), rest.map(p => p.id)], [[1], [2, 3]]);
});
