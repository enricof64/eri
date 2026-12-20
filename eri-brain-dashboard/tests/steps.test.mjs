// SPDX-License-Identifier: MPL-2.0
// Unit tests of the step timeline (SPEC §23): `node --test eri-brain-dashboard/tests/`
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { applyStep, groupSteps, thoughtSeconds, fmtMs, prettyTool } from '../js/chat/steps.js';
import { TurnState } from '../js/chat/stream.js';

const tool = (id, name, status = 'ok', extra = {}) => ({ id, kind: 'tool', name, status, ...extra });

test('applyStep upserts by id and ignores unknown kinds', () => {
  let l = applyStep([], tool('s1', 'task_list', 'running'));
  l = applyStep(l, tool('s1', 'task_list', 'ok', { ms: 120 }));
  assert.equal(l.length, 1);
  assert.equal(l[0].status, 'ok');
  assert.equal(applyStep(l, { kind: 'weird' }), l);
  assert.equal(applyStep(l, null), l);
});

test('consecutive calls of the same tool are grouped, in order of occurrence', () => {
  const rows = groupSteps([
    { id: 'r1', kind: 'reasoning', ms: 2600, text: 'Plan.' },
    tool('a', 'update_task'), tool('b', 'update_task', 'error', { error: 'timeout' }),
    { id: 't2', kind: 'text', text: 'Almost done.' },
    tool('c', 'update_task'), tool('d', 'task_list'),
    { id: 'loop-update_task', kind: 'loop_detected', tool: 'update_task', count: 3 },
  ]);
  assert.deepEqual(rows.map(r => r.type), ['reasoning', 'tool', 'text', 'tool', 'tool', 'loop']);
  assert.equal(rows[1].count, 2);
  assert.equal(rows[1].error, true);
  assert.equal(rows[3].count, 1);
  assert.equal(rows[5].tool, 'update_task');
  assert.equal(rows[5].count, 3);
});

test('a running tool keeps its row running; blank texts are dropped', () => {
  const rows = groupSteps([tool('a', 'web_search'), tool('b', 'web_search', 'running'),
                           { id: 'x', kind: 'text', text: '  ' }]);
  assert.equal(rows.length, 1);
  assert.equal(rows[0].running, true);
});

test('formatting helpers', () => {
  assert.equal(thoughtSeconds(200), 1);
  assert.equal(thoughtSeconds(3400), 3);
  assert.equal(fmtMs(350), '350 ms');
  assert.equal(fmtMs(1234), '1.2 s');
  assert.equal(fmtMs(undefined), '');
  assert.equal(prettyTool('update_task'), 'update task');
});

test('TurnState: steps arrive live; an interim text leaves the bubble unless replayed', () => {
  const s = new TurnState('t1');
  s.apply({ type: 'text_delta', turn_id: 't1', delta: 'Checking.' });
  assert.ok(s.apply({ type: 'step', turn_id: 't1', step: { id: 't1', kind: 'text', text: 'Checking.' } }));
  assert.equal(s.text, '');
  s.apply({ type: 'step', turn_id: 't1', step: tool('s1', 'task_list', 'running') });
  s.apply({ type: 'step', turn_id: 't1', step: tool('s1', 'task_list', 'ok') });
  assert.deepEqual(s.steps.map(x => x.status || x.kind), ['text', 'ok']);
  s.apply({ type: 'text_delta', turn_id: 't1', delta: 'Done.' });
  s.apply({ type: 'step', turn_id: 't1', replay: true, step: { id: 't1', kind: 'text', text: 'Checking.' } });
  assert.equal(s.text, 'Done.');
  assert.equal(s.apply({ type: 'step', turn_id: 'other', step: tool('z', 'x') }), false);
});

test('net_access steps (SPEC §138)', () => {
  const rows = groupSteps([{ id: 'n1', kind: 'net_access', state: 'on' }, { id: 'n2', kind: 'net_access', state: 'off' }]);
  assert.deepEqual(rows, [{ type: 'net', key: 'n1', state: 'on' }, { type: 'net', key: 'n2', state: 'off' }]);
});

// ── turn timeline (SPEC §312.5) ──────────────────────────────────────────────
import { timelineModel } from '../js/chat/steps.js';

test('timeline: interim text inline in order, reasoning in one toggle, tools behind one row', () => {
  const steps = [
    { id: 'r1', kind: 'reasoning', status: 'ok', ms: 34000, text: 'hmm' },
    { id: 't0', kind: 'text', text: 'Found 14 of 15.\n1. A\n2. B', phase: 'interim', seg: 0 },
    ...Array.from({ length: 16 }, (_, i) => ({ id: `c${i}`, kind: 'tool', name: 'search_book', status: 'ok', ms: 100 })),
    { id: 'r2', kind: 'reasoning', status: 'ok', ms: 6000 },
    { id: 't1', kind: 'text', text: 'Retrying the last one.', phase: 'interim', seg: 1 },
    { id: 'c99', kind: 'tool', name: 'request_book', status: 'running', args: 'query=Harbor Lights' },
  ];
  const m = timelineModel(steps, { totalMs: 607000 });
  assert.deepEqual(m.texts.map(x => x.text), ['Found 14 of 15.\n1. A\n2. B', 'Retrying the last one.']);
  assert.equal(m.thinking.count, 2);
  assert.equal(m.thinking.ms, 40000);
  assert.equal(m.work.count, 17);
  assert.equal(m.work.ms, 607000);
  assert.equal(m.work.running, true);
  assert.deepEqual(m.work.current, { tool: 'request_book', detail: 'Harbor Lights' });
  assert.deepEqual(m.work.rows.map(r => [r.name, r.count]), [['search_book', 16], ['request_book', 1]]);   // «(16)»
  assert.deepEqual(m.progress, []);
});

test('timeline: only text = no work row; a progress_list stays visible; cards stay out of the fold', () => {
  const only = timelineModel([{ id: 't', kind: 'text', text: 'Hi' }]);
  assert.equal(only.work, null);
  assert.equal(only.thinking, null);
  const m = timelineModel([
    { id: 'c1', kind: 'tool', name: 'x', status: 'ok', display: { type: 'progress_list', items: [] } },
    { id: 's', kind: 'shared_file', file_id: 'a'.repeat(12), name: 'f.txt', session: 's1' },
  ]);
  assert.equal(m.progress.length, 1);
  assert.equal(m.cards.length, 1);
  assert.equal(m.work.count, 1);
  assert.deepEqual(timelineModel(undefined), { texts: [], thinking: null, work: null, progress: [], consults: [], cards: [] });
});
