// SPDX-License-Identifier: AGPL-3.0-only
// «Add to project» picker: which folders a chat may be filed in, the search, the date, «No project».
// `node --test mem0-dashboard/tests/`
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { movableProjects, filterProjects, dateLabel, showNone } from '../js/chat/project-picker-model.js';
import { errorKind } from '../js/chat/errors-model.js';

const P = [
  { id: 'a', name: 'Android', owner: 'enrico', icon: '💡' },
  { id: 'w', name: 'Chiara Micro Entreprise', owner: 'w-1', space_id: 'ws_1', managed: true },
  { id: 's', name: 'Sys', owner: 'enrico', system: true },
  { id: 'z', name: 'Old', owner: 'enrico', archived: true },
  { id: 'o', name: 'Open WebUI', owner: 'enrico', description: 'chat ui' },
];

test('a personal chat is offered only personal folders of its owner (never a work folder)', () => {
  assert.deepEqual(movableProjects(P, { owner: 'enrico' }).map(p => p.id), ['a', 'o']);
});

test('a work chat is offered the folders of its own space', () => {
  assert.deepEqual(movableProjects(P, { owner: 'w-1', space_id: 'ws_1' }).map(p => p.id), ['w']);
});

test('search matches name or description, case-insensitively', () => {
  assert.deepEqual(filterProjects(P, ' ANDR ').map(p => p.id), ['a']);
  assert.deepEqual(filterProjects(P, 'chat ui').map(p => p.id), ['o']);
  assert.equal(filterProjects(P, '').length, P.length);
});

test('date label is day month year, empty when unknown', () => {
  assert.match(dateLabel(Date.UTC(2026, 10, 2, 12) / 1000, 'en'), /2.*Nov.*2026|Nov.*2.*2026/);
  assert.equal(dateLabel(null, 'en'), '');
  assert.equal(dateLabel(0, 'en'), '');
});

test('«No project» is the first row only for a chat in a project, and not while searching', () => {
  assert.equal(showNone({ project_id: 'a' }, ''), true);
  assert.equal(showNone({ project_id: null }, ''), false);
  assert.equal(showNone({ project_id: 'a' }, 'x'), false);
});

test('the server refusals of a move say what failed, not «deleted»', () => {
  assert.equal(errorKind({ status: 404, code: 'history.project_not_found' }), 'project_unavailable');
  assert.equal(errorKind({ status: 409, code: 'history.project_other_space' }), 'project_unavailable');
  assert.equal(errorKind({ status: 404, code: '' }), 'not_found');
});
