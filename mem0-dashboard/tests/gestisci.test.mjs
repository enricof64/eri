// SPDX-License-Identifier: AGPL-3.0-only
// «Gestisci utenti» and the header scope toggle (2026-11-18): the panel opens on
// the signed-in person and never loads anybody else; other people are never chips.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import * as G from '../js/tabs/gestisci-model.js';
import { settingsSource } from './_settings-src.mjs';
import * as SM from '../js/shell-model.js';

const USERS = [
  { user_id: 'enrico', kind: 'human', is_admin: true, active: true },
  { user_id: 'chiara', kind: 'human', is_admin: false, active: true },
  { user_id: 'luca', kind: 'human', is_admin: true, active: true },
  { user_id: 'family', kind: 'shared', active: true },
  { user_id: 'jarvis', kind: 'agent', active: true },
];
const ME = { user_id: 'enrico', is_admin: true };

test('the panel opens on the signed-in person, never on somebody else', () => {
  assert.equal(G.defaultTarget(ME), 'enrico');
  assert.equal(G.defaultTarget(null), '');
});

test('only active humans other than self can be entered (no agent, no shared scope)', () => {
  assert.deepEqual(G.enterableUsers(USERS, ME).map(u => u.user_id), ['chiara', 'luca']);
  assert.deepEqual(G.enterableUsers([{ user_id: 'x', kind: 'human', active: false }], ME), []);
});

test('entering another administrator needs confirmation', () => {
  assert.equal(G.needsConfirm(USERS[2]), true);
  assert.equal(G.needsConfirm(USERS[1]), false);
});

test('no chips for other people or agents; the shared scope only where shared data shows', () => {
  const ids = tab => SM.scopeChoices(USERS, 'enrico', tab).map(u => u.user_id);
  assert.deepEqual(ids('oggi'), ['enrico']);
  assert.deepEqual(ids('task'), ['enrico']);
  assert.deepEqual(ids('memorie'), ['enrico', 'family']);
  assert.deepEqual(ids('rag'), ['enrico', 'family']);
  for (const tab of ['oggi', 'memorie', 'rag', 'cerca', 'sistema']) {
    assert.ok(!ids(tab).includes('chiara') && !ids(tab).includes('jarvis'), tab);
  }
  // a single choice is not a switch
  assert.equal(SM.userSwitchShown(SM.scopeChoices(USERS, 'enrico', 'oggi').length, 'oggi'), false);
  assert.equal(SM.userSwitchShown(SM.scopeChoices(USERS, 'enrico', 'memorie').length, 'memorie'), true);
});

test('a remembered profile of another person or an agent is discarded', () => {
  assert.equal(SM.allowedScopeUser('chiara', USERS, 'enrico'), 'enrico');
  assert.equal(SM.allowedScopeUser('jarvis', USERS, 'enrico'), 'enrico');
  assert.equal(SM.allowedScopeUser('ghost', USERS, 'enrico'), 'enrico');
  assert.equal(SM.allowedScopeUser('family', USERS, 'enrico'), 'family');
  assert.equal(SM.allowedScopeUser('enrico', USERS, 'enrico'), 'enrico');
});

test('the settings code never follows the header user nor preselects another person', () => {
  const src = settingsSource();
  assert.ok(!/who\.is_admin && state\.user/.test(src), 'Collegamenti must not follow state.user');
  assert.ok(!/find\(u => u\.user_id !== who\.user_id\)/.test(src), 'no preselection of another person');
  assert.ok(/data-action="mg-enter"/.test(src));
});

test('the household is its own entry, never a person to configure as', () => {
  assert.deepEqual(G.sharedSpaces(USERS).map(u => u.user_id), ['family']);
  assert.ok(!G.enterableUsers(USERS, ME).some(u => u.user_id === 'family'));
});
