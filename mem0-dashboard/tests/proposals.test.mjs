// SPDX-License-Identifier: AGPL-3.0-only
// Proposals inbox model and Studio panel registry (SPEC §423): `node --test mem0-dashboard/tests/`
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  STATES, stateOf, canDecide, groupByAgent, paramLines, ageParts, rowAge, decideErrorKey, badgeCount,
} from '../js/chat/proposals.js';
import { registerPanel, getPanel, isPanel, visiblePanels, onClick, resetAll, setCapsAll } from '../js/chat/studio-panels.js';

test('an unknown state renders as open and cannot be decided', () => {
  assert.deepEqual(STATES, ['pending', 'approved', 'rejected', 'executed', 'failed']);
  assert.equal(stateOf('executed'), 'executed');
  assert.equal(stateOf('proposed_done'), 'open');
  assert.equal(stateOf(undefined), 'open');
  assert.equal(canDecide({ status: 'pending' }), true);
  assert.equal(canDecide({ status: 'executed' }), false);
  assert.equal(canDecide({ status: 'something-new' }), false);
  assert.equal(canDecide(null), false);
});

test('rows group by agent: biggest queue first, oldest first inside', () => {
  const g = groupByAgent([
    { id: 'a', agent_id: 'x', agent_name: 'Zed', created: 20 },
    { id: 'b', agent_id: 'y', agent_name: 'Amy', created: 5 },
    { id: 'c', agent_id: 'x', agent_name: 'Zed', created: 10 },
    { agent_id: 'x' },
  ]);
  assert.deepEqual(g.map(x => x.agent_id), ['x', 'y']);
  assert.deepEqual(g[0].rows.map(r => r.id), ['c', 'a']);
  assert.deepEqual(groupByAgent(null), []);
});

test('the frozen call is readable and bounded', () => {
  const l = paramLines({ text: 'buy milk', n: 3, deep: { a: 1 }, long: 'x'.repeat(500) });
  assert.deepEqual(l.slice(0, 3), [
    { name: 'text', value: 'buy milk' }, { name: 'n', value: '3' }, { name: 'deep', value: '{"a":1}' }]);
  assert.ok(l[3].value.length <= 240);
  assert.deepEqual(paramLines(null), []);
  assert.equal(paramLines(Object.fromEntries(Array.from({ length: 30 }, (_, i) => [`k${i}`, i]))).length, 12);
});

test('ages', () => {
  assert.deepEqual(ageParts(5), { unit: 'm', n: 1 });
  assert.deepEqual(ageParts(7200), { unit: 'h', n: 2 });
  assert.deepEqual(ageParts(3 * 86400 + 5), { unit: 'd', n: 3 });
  assert.equal(rowAge({ age_s: 42 }), 42);
  assert.equal(rowAge({ created: 100 }, 160000), 60);
});

test('decision errors map to friendly keys, others fall through', () => {
  assert.equal(decideErrorKey({ code: 'agents.proposal_decided' }), 'decided');
  assert.equal(decideErrorKey({ code: 'agents.proposal_forbidden' }), 'forbidden');
  assert.equal(decideErrorKey({ code: 'agents.proposal_not_found' }), 'gone');
  assert.equal(decideErrorKey({ code: 'x' }), '');
  assert.equal(badgeCount({ pending: 3 }), 3);
  assert.equal(badgeCount(null), 0);
});

test('panel registry: validation, visibility, click routing', () => {
  assert.throws(() => registerPanel({ id: 'Bad Id', html() { return ''; } }));
  assert.throws(() => registerPanel({ id: 'nohtml' }));
  let clicked = 0;
  let shown = false;
  registerPanel({ id: 'demo-panel', labelKey: 'x', html: () => '<p>x</p>', visible: () => shown, onClick: () => { clicked++; return true; }, reset() { clicked = 0; } });
  assert.ok(isPanel('demo-panel') && getPanel('demo-panel').html() === '<p>x</p>');
  assert.ok(!visiblePanels().some(p => p.id === 'demo-panel'));
  shown = true;
  assert.ok(visiblePanels().some(p => p.id === 'demo-panel'));
  assert.equal(onClick('demo-panel', {}), true);
  assert.equal(onClick('nope', {}), false);
  assert.equal(clicked, 1);
  resetAll();
  assert.equal(clicked, 0);
});

test('capabilities reach the panels and a panel that throws stays hidden', async () => {
  let got = null;
  registerPanel({ id: 'caps-panel', html: () => '', setCaps: c => { got = c; } });
  registerPanel({ id: 'broken-panel', html: () => '', setCaps: () => { throw new Error('boom'); } });
  await assert.doesNotReject(() => setCapsAll({ proposals_inbox: true }));
  assert.deepEqual(got, { proposals_inbox: true });
  await setCapsAll(null);
  assert.deepEqual(got, {});
});
