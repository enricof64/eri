// SPDX-License-Identifier: AGPL-3.0-only
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  TODAY_DEFAULT, TODAY_WIDGETS, checklistRows, cleanWidgets, isDefault, layoutToday, moveWidget, projectRows,
  resolveWidgets, toggleWidget,
} from '../js/tabs/today-widgets-model.js';

test('never customised (null / garbage) is the default set, unchanged', () => {
  assert.deepEqual(resolveWidgets(null), TODAY_DEFAULT);
  assert.deepEqual(resolveWidgets(undefined), TODAY_DEFAULT);
  assert.deepEqual(resolveWidgets('agenda'), TODAY_DEFAULT);
  assert.ok(!TODAY_DEFAULT.includes('projects_overview'));
  assert.ok(TODAY_DEFAULT.every(id => TODAY_WIDGETS.includes(id)));
});

test('the default layout is the arrangement Today always had', () => {
  const l = layoutToday(TODAY_DEFAULT);
  assert.equal(l.kpi, true);
  assert.deepEqual(l.columns, [['brief', 'agenda', ['task', 'people']], ['health', 'ingest', 'journal']]);
});

test('resolve: unknown ids and repeats dropped, order kept, [] means none', () => {
  assert.deepEqual(resolveWidgets(['journal', 'nope', 'agenda', 'journal', 7, null]), ['journal', 'agenda']);
  assert.deepEqual(resolveWidgets([]), []);
  assert.deepEqual(layoutToday([]), { kpi: false, columns: [[], []] });
  assert.deepEqual(cleanWidgets('x'), []);
});

test('layout follows the order; kpi is a band, not a column item', () => {
  const l = layoutToday(['journal', 'kpi', 'projects_overview', 'agenda', 'people']);
  assert.equal(l.kpi, true);
  assert.deepEqual(l.columns, [['journal', 'projects_overview'], ['agenda', 'people']]);
  assert.deepEqual(layoutToday(['people', 'task', 'agenda']).columns, [[['people', 'task']], ['agenda']]);
});

test('task and people pair only when neighbours in the same column', () => {
  assert.deepEqual(layoutToday(['task', 'people']).columns, [['task'], ['people']]);
  assert.deepEqual(layoutToday(['task', 'agenda', 'people', 'journal']).columns, [['task', 'agenda'], ['people', 'journal']]);
  assert.deepEqual(layoutToday(['task', 'people', 'agenda', 'journal']).columns, [[['task', 'people']], ['agenda', 'journal']]);
});

test('checklist: enabled first in the person order, then the rest in registry order', () => {
  const rows = checklistRows(['journal', 'agenda']);
  assert.deepEqual(rows.slice(0, 2), [{ id: 'journal', on: true }, { id: 'agenda', on: true }]);
  assert.deepEqual(rows.slice(2).map(r => r.id), TODAY_WIDGETS.filter(id => id !== 'journal' && id !== 'agenda'));
  assert.ok(rows.slice(2).every(r => !r.on));
  assert.equal(rows.length, TODAY_WIDGETS.length);
});

test('toggle adds at the end and removes; unknown ids change nothing', () => {
  assert.deepEqual(toggleWidget(TODAY_DEFAULT, 'projects_overview'), [...TODAY_DEFAULT, 'projects_overview']);
  assert.deepEqual(toggleWidget(['agenda', 'task'], 'agenda'), ['task']);
  assert.deepEqual(toggleWidget(['agenda'], 'bogus'), ['agenda']);
});

test('move swaps neighbours and stops at the edges', () => {
  assert.deepEqual(moveWidget(['agenda', 'task'], 'task', -1), ['task', 'agenda']);
  assert.deepEqual(moveWidget(['agenda', 'task', 'people'], 'agenda', 1), ['task', 'agenda', 'people']);
  assert.deepEqual(moveWidget(['agenda', 'task'], 'agenda', -1), ['agenda', 'task']);
  assert.deepEqual(moveWidget(['agenda', 'task'], 'task', 1), ['agenda', 'task']);
  assert.deepEqual(moveWidget(['agenda', 'task'], 'journal', 1), ['agenda', 'task']);
});

test('isDefault: only the default set in the default order', () => {
  assert.equal(isDefault(TODAY_DEFAULT), true);
  assert.equal(isDefault([...TODAY_DEFAULT].reverse()), false);
  assert.equal(isDefault([...TODAY_DEFAULT, 'projects_overview']), false);
});

test('projectRows: archived left out, my work first, status kept, capped', () => {
  const spaces = [{ id: 'ws_1', name: 'Acme' }];
  const projects = { ws_1: [
    { id: 'p1', name: 'Quiet', status: 'active', updated_at: '2026-12-01' },
    { id: 'p2', name: 'Busy', status: 'paused', updated_at: '2026-11-01' },
    { id: 'p3', name: 'Old', status: 'archived' },
    { id: 'p4', name: 'Urgent', status: 'active', updated_at: '2026-10-01' },
  ] };
  const work = { spaces: [{ space: { id: 'ws_1' },
    assigned: [{ project: { id: 'p2' }, priority: 'normal' }, { project: { id: 'p4' }, priority: 'urgent' }],
    due_soon: [{ project: { id: 'p2' } }], in_review: [] }] };
  const { rows, truncated } = projectRows(work, projects, spaces);
  assert.deepEqual(rows.map(r => r.name), ['Urgent', 'Busy', 'Quiet']);
  assert.equal(rows[1].status, 'paused');
  assert.equal(rows[1].dueSoon, 1);
  assert.equal(rows[0].urgent, 1);
  assert.equal(truncated, false);
  assert.equal(projectRows(work, projects, spaces, 2).truncated, true);
  assert.deepEqual(projectRows(null, {}, []), { rows: [], truncated: false });
});
