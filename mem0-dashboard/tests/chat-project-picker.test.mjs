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

test('a chat is offered the folders of every space (not system, not archived), personal ones only the person\'s own', () => {
  assert.deepEqual(movableProjects(P, { owner: 'enrico' }, 'enrico').map(p => p.id), ['a', 'w', 'o']);
  assert.deepEqual(movableProjects(P, { owner: 'w-1', space_id: 'ws_1' }, 'enrico').map(p => p.id), ['a', 'w', 'o']);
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

// ── moving a chat into a project of ANOTHER space ──────────────────────────
import { groupProjects, filterGroups, moveNeedsConfirmation, confirmationKind, otherMembers, isSourceShared, undoRecord, movedToast } from '../js/chat/project-picker-model.js';
import { describeChatError } from '../js/chat/errors-model.js';

const SPACES = [{ id: 'personal:enrico', kind: 'personal' }, { id: 'ws_B', kind: 'work', name: 'Beta' }, { id: 'ws_A', kind: 'work', name: 'Acme' }];
const PX = [
  { id: 'a', name: 'Android', owner: 'enrico' },
  { id: 'f', name: 'Family', owner: 'chiara' },                       // someone else's personal folder: never offered
  { id: 'wa', name: 'Care', owner: 'w-a', space_id: 'ws_A', description: 'patients' },
  { id: 'wb', name: 'Android port', owner: 'w-b', space: { id: 'ws_B' } },
  { id: 'wz', name: 'Gone', owner: 'w-b', space_id: 'ws_B', archived: true },
];

test('every space of the person is offered, grouped Personal first then work spaces in spaces order', () => {
  const g = groupProjects(movableProjects(PX, { owner: 'enrico', space_id: '' }, 'enrico'), SPACES);
  assert.deepEqual(g.map(x => [x.kind, x.id, x.name, x.projects.map(p => p.id)]),
    [['personal', '', '', ['a']], ['work', 'ws_B', 'Beta', ['wb']], ['work', 'ws_A', 'Acme', ['wa']]]);
});

test('search keeps only the groups that still have rows', () => {
  const g = groupProjects(movableProjects(PX, { owner: 'enrico' }, 'enrico'), SPACES);
  assert.deepEqual(filterGroups(g, 'android').map(x => x.id), ['', 'ws_B']);
  assert.deepEqual(filterGroups(g, 'PATIENTS').map(x => x.id), ['ws_A']);
  assert.deepEqual(filterGroups(g, 'zzz'), []);
  assert.equal(filterGroups(g, '').length, 3);
});

test('«No project» also shows for a chat moved across spaces (back to its origin)', () => {
  assert.equal(showNone({ project_id: null, origin: { space_id: '', project_id: null } }, ''), true);
  assert.equal(showNone({ project_id: null, origin: null }, ''), false);
});

const R = (o) => moveNeedsConfirmation({ fromSpaceId: '', toSpaceId: '', destOtherMembers: 0, sourceShared: false, ...o });

test('confirmation: same space is immediate', () => {
  assert.equal(R({ fromSpaceId: 'ws_A', toSpaceId: 'ws_A', destOtherMembers: 5, sourceShared: true }), false);
  assert.equal(R({}), false);
});
test('confirmation: personal -> work with other members asks, alone does not', () => {
  assert.equal(R({ toSpaceId: 'ws_A', destOtherMembers: 3 }), true);
  assert.equal(confirmationKind({ fromSpaceId: '', toSpaceId: 'ws_A', destOtherMembers: 3 }), 'enter');
  assert.equal(R({ toSpaceId: 'ws_A', destOtherMembers: 0 }), false);
});
test('confirmation: work shared -> personal asks (leave), work private -> personal does not', () => {
  assert.equal(R({ fromSpaceId: 'ws_A', toSpaceId: '', sourceShared: true }), true);
  assert.equal(confirmationKind({ fromSpaceId: 'ws_A', toSpaceId: '', sourceShared: true }), 'leave');
  assert.equal(R({ fromSpaceId: 'ws_A', toSpaceId: '', sourceShared: false }), false);
});
test('confirmation: work -> work asks when shared or the destination has others', () => {
  assert.equal(R({ fromSpaceId: 'ws_A', toSpaceId: 'ws_B', sourceShared: false, destOtherMembers: 0 }), false);
  assert.equal(R({ fromSpaceId: 'ws_A', toSpaceId: 'ws_B', sourceShared: false, destOtherMembers: 2 }), true);
  assert.equal(confirmationKind({ fromSpaceId: 'ws_A', toSpaceId: 'ws_B', sourceShared: true, destOtherMembers: 2 }), 'leave');
});
test('confirmation: unknown member count fails safe (asks)', () => {
  assert.equal(R({ toSpaceId: 'ws_A', destOtherMembers: null }), true);
  assert.equal(R({ toSpaceId: 'ws_A', destOtherMembers: undefined }), true);
  assert.equal(R({ toSpaceId: 'ws_A', destOtherMembers: NaN }), true);
});

test('members: the person is not counted, an unreadable list is null', () => {
  assert.equal(otherMembers([{ user_id: 'enrico' }, { user_id: 'chiara' }], 'enrico'), 1);
  assert.equal(otherMembers([{ user_id: 'enrico' }], 'enrico'), 0);
  assert.equal(otherMembers(undefined, 'enrico'), null);
  assert.equal(isSourceShared({ space_id: 'ws_A', visibility: 'project' }), true);
  assert.equal(isSourceShared({ space_id: 'ws_A', visibility: 'private' }), false);
  assert.equal(isSourceShared({ space_id: '' }), false);
});

test('undo record: previous project, and the chat\'s space AFTER the move', () => {
  const before = { id: 'c1', project_id: 'a', space_id: '' };
  assert.deepEqual(undoRecord(before, { space_id: 'ws_A' }), { convId: 'c1', projectId: 'a', spaceId: 'ws_A' });
  assert.deepEqual(undoRecord({ id: 'c2', project_id: null }, { space: { id: 'ws_B' } }), { convId: 'c2', projectId: null, spaceId: 'ws_B' });
});

test('moved toast: project name, or «taken out» for No project', () => {
  assert.deepEqual(movedToast('p', 'Care'), { key: 'tab.chat.move_picker.moved', vars: { project: 'Care' } });
  assert.equal(movedToast(null, '').key, 'tab.chat.move_picker.unfiled');
});

test('error kinds of a cross-space move, with a sentence each; the old code keeps its mapping', () => {
  const kinds = { 'history.space_forbidden': 'space_forbidden', 'history.turn_running': 'turn_running',
    'history.move_blocked': 'move_blocked', 'history.move_unsupported': 'move_unsupported',
    'history.project_other_space': 'project_unavailable' };
  for (const [code, kind] of Object.entries(kinds)) {
    assert.equal(errorKind({ status: 409, code }), kind);
    const d = describeChatError({ status: 409, code }, { t: k => k });
    assert.equal(d.kind, kind);
  }
});
