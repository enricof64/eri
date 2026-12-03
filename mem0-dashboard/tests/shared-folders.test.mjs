// SPDX-License-Identifier: AGPL-3.0-only
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  canShare, chipNames, candidatesUrl, matchPeople, senderName, canWrite, hasRoom, errorKey, sharesUrl, answerUrl, isSharedChat, isOwner,
  parseProjectsLink, inviteState,
} from '../js/chat/shared-folders.js';

test('only the owner of a plain own folder can share it, and only with the flag', () => {
  const p = { id: 'p1', knowledge_folders: [] };
  assert.equal(canShare(p, true), true);
  assert.equal(canShare(p, false), false);
  assert.equal(canShare({ ...p, sharing: { role: 'writer' } }, true), false);
  assert.equal(canShare({ ...p, sharing: { role: 'owner', members: ['bob'] } }, true), true);
  assert.equal(canShare({ ...p, managed: true }, true), false);
  // a work project is shared through its project members, even though it is managed and linked
  const work = { id: 'w1', space_id: 'ws_1', brain_project_id: 'pr_1', managed: true, knowledge_folders: [{ path: '/x' }] };
  assert.equal(canShare(work, true), true);
  assert.equal(canShare(work, false), false);
  assert.equal(canShare({ ...work, system: true }, true), false);
  assert.equal(canShare({ ...p, space_id: 'ws_1' }, true), false);
  assert.equal(canShare({ ...p, knowledge_folders: [{ path: '/x' }] }, true), false);
  assert.equal(canShare({ ...p, default_agent_id: 'a' }, true), false);
});

test('the chip names the members, nothing for a private folder', () => {
  assert.deepEqual(chipNames({ id: 'p' }), []);
  assert.deepEqual(chipNames({ sharing: { role: 'owner', members: ['bob', 'cy'] } }, { bob: 'Bob' }), ['Bob', 'cy']);
});

test('sender is an object (shared folder) or a plain string', () => {
  assert.equal(senderName({ id: 'bob', name: 'Bob' }), 'Bob');
  assert.equal(senderName({ id: 'bob' }), 'bob');
  assert.equal(senderName('Alice'), 'Alice');
  assert.equal(senderName(null), '');
});

test('roles, room and errors', () => {
  assert.equal(canWrite('viewer'), false);
  assert.equal(canWrite('writer') && canWrite('owner'), true);
  assert.equal(isOwner({ id: 'p' }), true);
  assert.equal(hasRoom({ members: [{ status: 'active' }, { status: 'invited' }], limits: { max_members: 3 } }), false);
  assert.equal(hasRoom({ members: [{ status: 'active' }], limits: { max_members: 3 } }), true);
  assert.equal(hasRoom({ members: [{ status: 'revoked' }] }), true);
  assert.equal(errorKey('shared.no_common_scope'), 'tab.chat.shared.err.no_group');
  assert.equal(errorKey('anything.else'), 'tab.chat.shared.err.generic');
  assert.equal(isSharedChat({ shared_folder: true }), true);
  assert.equal(isSharedChat({}), false);
});

test('urls are encoded', () => {
  assert.equal(sharesUrl('a b'), '/v1/history/projects/a%20b/shares');
  assert.equal(sharesUrl('p', 'u/1'), '/v1/history/projects/p/shares/u%2F1');
  assert.equal(answerUrl('p', 'accept'), '/v1/history/shared-invitations/p/accept');
});

test('the invitee picker searches name and user name', () => {
  assert.equal(candidatesUrl('a b'), '/v1/history/projects/a%20b/share-candidates');
  const all = [{ user_id: 'bob', name: 'Roberto Bianchi' }, { user_id: 'carol', name: 'Carolina' }, { user_id: 'dave' }];
  assert.deepEqual(matchPeople(all, '  '), all);
  assert.deepEqual(matchPeople(all, 'BIANCHI').map(p => p.user_id), ['bob']);
  assert.deepEqual(matchPeople(all, 'av').map(p => p.user_id), ['dave']);
  assert.deepEqual(matchPeople(all, 'zzz'), []);
  assert.deepEqual(matchPeople(null, 'x'), []);
});

import { initials, stepIndex } from '../js/chat/shared-folders.js';
test('avatar initials', () => {
  assert.equal(initials({ name: 'Alice Rossi' }), 'AR');
  assert.equal(initials({ user_id: 'bob' }), 'B');
  assert.equal(initials({ name: 'mary-jane_x' }), 'MX');
  assert.equal(initials(null), '?');
});
test('list keyboard stepping', () => {
  assert.equal(stepIndex(-1, 3, 'ArrowDown'), 0);
  assert.equal(stepIndex(0, 3, 'ArrowDown'), 1);
  assert.equal(stepIndex(2, 3, 'ArrowDown'), 2);
  assert.equal(stepIndex(0, 3, 'ArrowUp'), 0);
  assert.equal(stepIndex(1, 3, 'End'), 2);
  assert.equal(stepIndex(1, 3, 'Home'), 0);
  assert.equal(stepIndex(1, 3, 'x'), null);
  assert.equal(stepIndex(0, 0, 'ArrowDown'), null);
});

test('an invitation link opens the Projects page on the invitations (SPEC §832)', () => {
  assert.deepEqual(parseProjectsLink('?projects=invites&folder=pr_1'), { invites: true, folder: 'pr_1' });
  assert.deepEqual(parseProjectsLink('?projects=1&folder=pr_1'), { invites: false, folder: 'pr_1' });
  assert.deepEqual(parseProjectsLink('?projects=invites'), { invites: true, folder: null });
  // a malformed id is dropped, never passed on; anything else is no such link
  assert.deepEqual(parseProjectsLink('?projects=invites&folder=../x'), { invites: true, folder: null });
  assert.equal(parseProjectsLink('?c=abc'), null);
  assert.equal(parseProjectsLink('?projects=evil'), null);
  assert.equal(parseProjectsLink(''), null);
});

test('the invitation state: pending, already answered, count', () => {
  const list = [{ folder_id: 'a' }, { folder_id: 'b' }];
  assert.deepEqual(inviteState(list, 'a'), { count: 2, pending: true });
  assert.deepEqual(inviteState(list, 'gone'), { count: 2, pending: false });
  assert.deepEqual(inviteState([], 'a'), { count: 0, pending: false });
  assert.deepEqual(inviteState(null, null), { count: 0, pending: false });
});
