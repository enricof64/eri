// SPDX-License-Identifier: AGPL-3.0-only
// Project faces, the pure part of the project Home (js/work/faces-model.js). Fictional data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as F from '../js/work/faces-model.js';

test('toggle adds and removes a face, keeps the canonical order and drops unknown names', () => {
  assert.deepEqual(F.toggle([], 'launch'), ['launch']);
  assert.deepEqual(F.toggle(['launch'], 'code'), ['code', 'launch']);
  assert.deepEqual(F.toggle(['code', 'launch'], 'code'), ['launch']);
  assert.deepEqual(F.toggle(['launch', 'wizard'], 'comms'), ['launch', 'comms']);
  assert.deepEqual(F.toggle(['launch'], 'wizard'), ['launch']);
  assert.deepEqual(F.toggle(null, 'event'), ['event']);
});

test('faceNames follows the server catalogue and falls back to the built-in list', () => {
  assert.deepEqual(F.faceNames({ faces: [{ face: 'code' }, { face: 'launch' }] }), ['code', 'launch']);
  assert.deepEqual(F.faceNames(null), F.FACES);
  assert.deepEqual(F.faceNames({ faces: [] }), F.FACES);
  assert.deepEqual(F.toggle(['code'], 'launch', ['code', 'launch']), ['code', 'launch']);
});

test('canChange needs the server to say can_write', () => {
  assert.equal(F.canChange({ can_write: true }), true);
  assert.equal(F.canChange({ can_write: false }), false);
  assert.equal(F.canChange({}), false);
  assert.equal(F.canChange(null), false);
});

test('appliedCounts adds up documents and goals of every face applied now', () => {
  assert.deepEqual(F.appliedCounts({}), { docs: 0, goals: 0 });
  assert.deepEqual(F.appliedCounts(undefined), { docs: 0, goals: 0 });
  assert.deepEqual(F.appliedCounts({ code: { docs: [], goals: [] }, launch: { docs: ['a', 'b', 'c', 'd'], goals: ['g1', 'g2'] } }),
    { docs: 4, goals: 2 });
});

test('suggestionRows keeps milestones with dates, routines and link kinds; empty answers are empty', () => {
  const rows = F.suggestionRows({ milestones: [{ key: 'kickoff', title: 'Kickoff', date: '2026-12-06' }],
    routines: [{ key: 'weekly', title: 'Weekly review', cron: '0 9 * * 1' }], links: ['calendar', 'url'] });
  assert.deepEqual(rows.milestones, [{ key: 'kickoff', title: 'Kickoff', date: '2026-12-06' }]);
  assert.deepEqual(rows.routines, [{ key: 'weekly', title: 'Weekly review' }]);
  assert.deepEqual(rows.links, ['calendar', 'url']);
  assert.equal(F.hasSuggestions(rows), true);
  assert.equal(F.hasSuggestions(F.suggestionRows(null)), false);
});
