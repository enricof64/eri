// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of Settings → Features helpers (js/tabs/features-model.js). Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as M from '../js/tabs/features-model.js';

const ROWS = [
  { id: 'chat', state: 'ready', needs: '', action: null, full: false },
  { id: 'web_search', state: 'missing', needs: 'search_service', full: true,
    action: { kind: 'profile', profile: 'search', env: { SEARXNG_URL: 'http://searxng:8080' } } },
  { id: 'calendar', state: 'missing', needs: 'caldav', full: true, action: { kind: 'profile', profile: 'calendar', env: {} } },
  { id: 'tasks', state: 'missing', needs: 'task_store', full: true, action: { kind: 'profile', profile: 'calendar', env: {} } },
  { id: 'files', state: 'missing', needs: 'nextcloud', full: false,
    action: { kind: 'settings', section: 'collegamenti', focus: 'nextcloud' } },
  { id: 'voice', state: 'unknown', needs: 'audio_endpoint', full: false, action: { kind: 'env', env: ['STT_BASE', 'TTS_BASE'] } },
  { id: 'odd', state: 'from-the-future' },
];

test('partition: ready on one side, everything else (even an unknown state) on the other', () => {
  const { ready, todo } = M.partition(ROWS);
  assert.deepEqual(ready.map(r => r.id), ['chat']);
  assert.deepEqual(todo.map(r => r.id), ['web_search', 'calendar', 'tasks', 'files', 'voice', 'odd']);
  assert.equal(M.stateOf(ROWS[6]), 'unknown');
  assert.deepEqual(M.partition(null), { ready: [], todo: [] });
});

test('progress is a rounded percentage and never divides by zero', () => {
  assert.equal(M.progress({ total: 23, ready: 4 }), 17);
  assert.equal(M.progress({ total: 0, ready: 0 }), 0);
  assert.equal(M.progress(undefined), 0);
});

test('the profiles full would add: only full rows, only profiles in the preset, no duplicates', () => {
  assert.deepEqual(M.missingFullProfiles(ROWS, ['search', 'calendar', 'convert']), ['search', 'calendar']);
  assert.deepEqual(M.missingFullProfiles(ROWS, ['search']), ['search']);
  assert.deepEqual(M.missingFullProfiles(ROWS.map(r => ({ ...r, state: 'ready' })), ['search', 'calendar']), []);
});

test('COMPOSE_PROFILES line and env lines (map sorted, array kept)', () => {
  assert.equal(M.profilesLine(['search', 'calendar', 'search']), 'COMPOSE_PROFILES=search,calendar');
  assert.deepEqual(M.envLines(ROWS[1].action), ['SEARXNG_URL=http://searxng:8080']);
  assert.deepEqual(M.envLines(ROWS[5].action), ['STT_BASE', 'TTS_BASE']);
  assert.deepEqual(M.envLines(null), []);
});

test('actionHref: only Settings pages, only a safe section, focus encoded', () => {
  assert.equal(M.actionHref(ROWS[4].action), '/?settings=collegamenti&focus=nextcloud');
  assert.equal(M.actionHref({ kind: 'settings', section: 'a/../b', focus: 'x y' }), '/?settings=ab&focus=x%20y');
  assert.equal(M.actionHref({ kind: 'settings', section: '' }), '');
  assert.equal(M.actionHref(ROWS[1].action), '');
  assert.equal(M.actionHref({ kind: 'settings', section: 'https://evil.example' }), '/?settings=httpsevilexample');
});
