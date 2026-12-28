// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import { entryState, FILES_PAGE, SPACES_URL } from '../js/tabs/files-entry-model.js';
import * as SM from '../js/shell-model.js';

test('the section is in the menu, in the knowledge group, and reachable', () => {
  const g = SM.navGroups(false).find(x => x.group === 'conoscenza');
  assert.ok(g.items.some(x => x.id === 'files'));
  assert.equal(SM.tabAllowed('files'), true);
  assert.ok(SM.sheetItems(false).some(x => x.id === 'files'), 'on a phone it is in the sheet');
  assert.match(SM.tabDef('files').icon, /^[a-z0-9_]+$/);
});

test('the door goes to the same-origin page through the authenticated prefix', () => {
  assert.equal(FILES_PAGE, 'files.html');
  assert.ok(SPACES_URL.startsWith('/files-api/'));
});

test('entryState: ready, empty, denied, unavailable', () => {
  assert.deepEqual(entryState(200, { spaces: [{ name: 'nova' }, { name: 'luna' }, {}] }), { kind: 'ready', names: ['nova', 'luna'] });
  assert.equal(entryState(200, { spaces: [] }).kind, 'empty');
  assert.equal(entryState(200, null).kind, 'empty');
  assert.equal(entryState(401, null).kind, 'denied');
  assert.equal(entryState(403, null).kind, 'denied');
  assert.equal(entryState(404, null).kind, 'unavailable');
  assert.equal(entryState(0, null).kind, 'unavailable');
});
