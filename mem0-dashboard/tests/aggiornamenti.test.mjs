// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of Sistema → Aggiornamenti helpers (js/tabs/aggiornamenti-model.js). Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as M from '../js/tabs/aggiornamenti-model.js';

const ROWS = [
  { name: 'web', project: 'shop', image: 'nginx:latest', status: 'aggiornato' },
  { name: 'db', project: 'shop', image: 'postgres:16', status: 'aggiornamento_disponibile', reason: 'digest_cambiato', tag: '16' },
  { name: 'app', project: 'closet', image: 'ghcr.io/x/closet:0.6.0', tag: '0.6.0', status: 'fissata_nuova_versione',
    reason: 'nuova_versione', versions: { line_latest: '0.6.2', latest: '0.7.1', major_only: false } },
  { name: 'recipes', project: 'food', image: 'ghcr.io/x/recipes:nightly', status: 'nightly', stable_latest: 'v3.2.0' },
  { name: 'tool', project: null, image: 'tool:local', status: 'locale' },
  { name: 'api', project: 'brain', image: 'ghcr.io/x/brain/api:sha-abc1234', tag: 'sha-abc1234',
    status: 'fissata_nuova_versione', reason: 'nuova_build', commits_behind: 7, local_newer: false },
  { name: 'cache', project: 'brain', image: 'redis:7', status: 'fissata_aggiornata' },
];

test('only-updates filter keeps pinned-with-news, drops nightly', () => {
  const r = M.filterRows(ROWS, { onlyUpdates: true });
  assert.deepEqual(r.map(x => x.name).sort(), ['api', 'app', 'db']);
});

test('search matches name, project and image, case-insensitive', () => {
  assert.deepEqual(M.filterRows(ROWS, { q: 'SHOP' }).map(x => x.name), ['web', 'db']);
  assert.deepEqual(M.filterRows(ROWS, { q: 'closet' }).map(x => x.name), ['app']);
  assert.deepEqual(M.filterRows(ROWS, { q: 'postgres', onlyUpdates: true }).map(x => x.name), ['db']);
  assert.equal(M.filterRows(ROWS, { q: '  ' }).length, ROWS.length);
});

test('groups: projects with updates first, outside-compose last, attention first inside', () => {
  const g = M.groupByProject(ROWS);
  assert.deepEqual(g.map(x => x.project), ['brain', 'closet', 'shop', 'food', null]);
  assert.deepEqual(g[2].items.map(x => x.name), ['db', 'web']);
  assert.equal(g[0].updates, 1);
});

test('counts exclude nightly from updates', () => {
  const c = M.counts(ROWS);
  assert.equal(c.updates, 3);
  assert.equal(c.pinned, 3);
  assert.equal(c.pinnedUpdates, 2);
  assert.equal(c.nightly, 1);
  assert.equal(c.local, 1);
  assert.equal(c.current, 1);
});

test('details say what is new', () => {
  assert.deepEqual(M.details(ROWS[2]), [['version_line_and_latest', { from: '0.6.0', to: '0.6.2', latest: '0.7.1' }]]);
  assert.deepEqual(M.details(ROWS[5]), [['build_commits', { count: 7 }]]);
  assert.deepEqual(M.details(ROWS[3]), [['stable_latest', { tag: 'v3.2.0' }]]);
  assert.deepEqual(M.details({ ...ROWS[1], local_newer: true }), [['new_digest', { tag: '16' }], ['pulled', {}]]);
  assert.deepEqual(M.details({ status: 'fissata_nuova_versione', reason: 'nuova_major', tag: '7.4',
    versions: { latest: '8.2', major_only: true } }), [['version_major', { from: '7.4', to: '8.2' }]]);
  assert.deepEqual(M.details(ROWS[0]), []);
});

test('status meta: pinned rows get the dashed chip, unknown is neutral', () => {
  assert.deepEqual(M.statusMeta('fissata_nuova_versione'), { tone: 'warn', pinned: true });
  assert.deepEqual(M.statusMeta('aggiornato'), { tone: 'ok', pinned: false });
  assert.deepEqual(M.statusMeta('whatever'), { tone: '', pinned: false });
});

test('age in days', () => {
  const now = Date.parse('2026-10-12T12:00:00Z');
  assert.equal(M.ageDays('2026-10-02T11:00:00Z', now), 10);
  assert.equal(M.ageDays(null, now), null);
  assert.equal(M.ageDays('2027-01-01T00:00:00Z', now), null);
});
