// SPDX-License-Identifier: MPL-2.0
// First-run welcome (#381): the pure rules of js/welcome-model.js.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { welcomeState, coreState, isLinked, shouldShow, CORE } from '../js/welcome-model.js';

// What a fresh minimal install answers: the 7 core containers are up, the
// optional services of the health list are not there.
const MINIMAL_HEALTH = { services: [
  { name: 'eri-brain-api', ok: true }, { name: 'eri-rag-api', ok: true },
  { name: 'postgres', ok: true }, { name: 'brain-assist', ok: true },
  { name: 'siyuan', ok: false },
  { name: 'monica', ok: false }, { name: 'reranker', ok: false },
] };
const NOTHING_LINKED = { services: {
  nextcloud: { configured: false, missing: ['url', 'user', 'password'] },
  caldav: { configured: false, missing: [] },
  tasks: { configured: false, missing: [] },
} };

test('fresh minimal install: core works, tasks/calendar/files not connected', () => {
  const st = welcomeState({ health: MINIMAL_HEALTH, services: NOTHING_LINKED });
  assert.deepEqual(st.core.map(f => [f.id, f.state]),
    [['chat', 'ok'], ['memory', 'ok'], ['search', 'ok']]);
  assert.deepEqual(st.provided.map(p => [p.id, p.state, p.connect]),
    [['tasks', 'missing', 'tasks'], ['calendar', 'missing', 'caldav'], ['files', 'missing', 'nextcloud']]);
  assert.equal(st.allLinked, false);
});

test('optional services being down do not mark the core as down', () => {
  for (const f of CORE) assert.equal(coreState(f, MINIMAL_HEALTH), 'ok', f.id);
});

test('a core service down shows that feature as down, the others stay ok', () => {
  const health = { services: MINIMAL_HEALTH.services.map(s =>
    s.name === 'brain-assist' ? { ...s, ok: false } : s) };
  const st = welcomeState({ health, services: NOTHING_LINKED });
  assert.deepEqual(st.core.map(f => f.state), ['down', 'ok', 'ok']);
});

test('postgres down takes memory and search down', () => {
  const health = { services: MINIMAL_HEALTH.services.map(s =>
    s.name === 'postgres' ? { ...s, ok: false } : s) };
  assert.deepEqual(welcomeState({ health }).core.map(f => f.state), ['ok', 'down', 'down']);
});

test('no health answer: unknown, never ok', () => {
  const st = welcomeState({ health: null, services: NOTHING_LINKED });
  assert.ok(st.core.every(f => f.state === 'unknown'));
  // a service missing from the list is unknown too
  assert.equal(coreState({ id: 'x', needs: ['brain-assist'] }, { services: [] }), 'unknown');
});

test('no services answer: provided rows unknown, not missing', () => {
  const st = welcomeState({ health: MINIMAL_HEALTH, services: null });
  assert.ok(st.provided.every(p => p.state === 'unknown'));
  assert.equal(st.allLinked, false);
});

test('Nextcloud alone links tasks, calendar and files', () => {
  const services = { services: { ...NOTHING_LINKED.services,
    nextcloud: { configured: true, missing: [] } } };
  const st = welcomeState({ health: MINIMAL_HEALTH, services });
  assert.ok(st.provided.every(p => p.state === 'linked'));
  assert.equal(st.allLinked, true);
});

test('a CalDAV server links the calendar only', () => {
  const services = { services: { ...NOTHING_LINKED.services,
    caldav: { configured: true, missing: [] } } };
  assert.deepEqual(welcomeState({ services }).provided.map(p => p.state),
    ['missing', 'linked', 'missing']);
});

test('isLinked: incomplete is not linked, from the environment is', () => {
  assert.equal(isLinked(undefined), false);
  assert.equal(isLinked({ configured: true, missing: ['password'] }), false);
  assert.equal(isLinked({ configured: true, missing: [] }), true);
  assert.equal(isLinked({ configured: false, elsewhere: true }), true);
});

test('shouldShow only on an explicit «not dismissed» from the server', () => {
  assert.equal(shouldShow({ dismissed: false, dismissed_at: null }), true);
  assert.equal(shouldShow({ dismissed: true, dismissed_at: '2026-10-22T08:00:00+00:00' }), false);
  assert.equal(shouldShow(null), false);        // 404 (older eri-brain-api) or network error
  assert.equal(shouldShow({}), false);
});
