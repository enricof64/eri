// Unit tests of ERI Code session modes in the web chat (§25.16): js/chat/code.js + steps.js. Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as C from '../js/chat/code.js';
import { applyStep, groupSteps } from '../js/chat/steps.js';

const PLAN = {
  state: 'applying', change: 'add-csv-export', revision: 2, current: '1.3', error: null, verify: null, validation: null,
  archived_as: null, light: false, init: false, done: 2, total: 5,
  tasks: [
    { id: '1.1', text: 'Add the export route', done: true, section: '1. Backend' },
    { id: '1.2', text: 'Stream rows as CSV', done: true, section: '1. Backend' },
    { id: '1.3', text: 'Escape separators', done: false, section: '1. Backend' },
    { id: '2.1', text: 'Add the Export button', done: false, section: '2. UI' },
    { id: '2.2', text: 'Test the empty table', done: false, section: '2. UI' },
  ],
};

test('only strictly stricter modes are offered', () => {
  assert.deepEqual(C.allowedModeTargets('auto'), ['classic', 'plan', 'task']);
  assert.deepEqual(C.allowedModeTargets('classic'), ['plan']);
  assert.deepEqual(C.allowedModeTargets('task'), ['plan']);
  assert.deepEqual(C.allowedModeTargets('plan'), []);
  assert.deepEqual(C.allowedModeTargets(undefined), ['plan']);   // no session_mode = classic
  assert.equal(C.modeBody('classic', 'auto'), null);
  assert.equal(C.modeBody('task', 'classic'), null);
  assert.deepEqual(C.modeBody('auto', 'task', false), { session_mode: 'task' });
  assert.deepEqual(C.modeBody('classic', 'plan', true), { session_mode: 'plan', openspec_init: true });
});

test('plan and task need a git workspace and OpenSpec consent', () => {
  assert.equal(C.modeAvailable('plan', 'direct'), false);
  assert.equal(C.modeAvailable('task', 'direct'), false);
  assert.equal(C.modeAvailable('auto', 'direct'), true);
  assert.equal(C.modeAvailable('plan', 'worktree'), true);
  const withSpec = { path: 'demo-app', git: true, openspec: true, openspec_specs: 3 };
  const without = { path: 'demo-app', git: true, openspec: false, openspec_specs: 0 };
  assert.equal(C.openspecConsentNeeded('plan', 'worktree', withSpec), false);
  assert.equal(C.openspecConsentNeeded('plan', 'worktree', without), true);
  assert.equal(C.openspecConsentNeeded('task', 'new', null), true);         // always for a new project
  assert.equal(C.openspecConsentNeeded('classic', 'worktree', without), false);
  assert.equal(C.openspecConsentNeeded('auto', 'new', null), false);
  assert.deepEqual(C.openspecNote('plan', 'worktree', withSpec), { specs: 3 });
  assert.equal(C.openspecNote('plan', 'worktree', without), null);
  assert.equal(C.openspecNote('classic', 'worktree', withSpec), null);
});

test('the new-session body carries the mode fields', () => {
  const p = { path: 'demo-app', git: true, openspec: false };
  const f = { mode: 'worktree', sessionMode: 'plan', openspecInit: false };
  assert.equal(C.modeReady(f, p), false);                                 // consent missing
  assert.equal(C.modeReady({ ...f, openspecInit: true }, p), true);
  assert.equal(C.modeReady({ ...f, mode: 'direct', openspecInit: true }, p), false);
  assert.deepEqual(C.modeFields({ ...f, openspecInit: true }, p, false), { session_mode: 'plan', openspec_init: true });
  assert.deepEqual(C.modeFields({ mode: 'worktree', sessionMode: 'classic', openspecInit: true }, p, false), { session_mode: 'classic' });
  // Auto: auto_confirmed only after the confirm step
  const a = { mode: 'worktree', sessionMode: 'auto' };
  assert.deepEqual(C.modeFields(a, p, false), { session_mode: 'auto', auto_confirmed: false });
  assert.deepEqual(C.modeFields(a, p, true), { session_mode: 'auto', auto_confirmed: true });
  assert.equal(C.modeReady(a, p), true);
  assert.deepEqual(C.modeFields({ mode: 'new', sessionMode: 'bogus' }, null, false), { session_mode: 'classic' });
});

test('review bodies: revise needs feedback', () => {
  assert.deepEqual(C.reviewBody('approve'), { action: 'approve', feedback: '' });
  assert.equal(C.reviewBody('revise', '   '), null);
  assert.deepEqual(C.reviewBody('revise', ' keep the old route '), { action: 'revise', feedback: 'keep the old route' });
  assert.deepEqual(C.reviewBody('reject', ''), { action: 'reject', feedback: '' });
  assert.equal(C.reviewBody('merge', 'x'), null);
  assert.equal(C.canReview('plan', { state: 'proposed' }), true);
  assert.equal(C.canReview('task', { state: 'proposed' }), false);
  assert.equal(C.canReview('plan', { state: 'applying' }), false);
  assert.equal(C.canReview('plan', null), false);
});

test('plan state labels, progress and sections', () => {
  for (const st of C.PLAN_STATES) assert.equal(C.planStateKey(st), `tab.chat.code.plan.state.${st}`);
  assert.equal(C.planStateKey('weird'), 'tab.chat.code.plan.state.none');
  assert.equal(C.planStateTone('failed'), 'bad');
  assert.equal(C.planStateTone('proposed'), 'wait');
  assert.equal(C.planStateTone('archived'), 'done');
  assert.deepEqual(C.planProgress(PLAN), { done: 2, total: 5, pct: 40 });
  assert.deepEqual(C.planProgress({ tasks: PLAN.tasks }), { done: 2, total: 5, pct: 40 });   // counted from the tasks
  assert.deepEqual(C.planProgress(null), { done: 0, total: 0, pct: 0 });
  assert.deepEqual(C.planProgress({ done: 0, total: 0 }), { done: 0, total: 0, pct: 0 });
  const secs = C.planSections(PLAN);
  assert.deepEqual(secs.map(g => [g.section, g.tasks.length]), [['1. Backend', 3], ['2. UI', 2]]);
  assert.deepEqual(secs[0].tasks.map(x => [x.id, x.done, x.current]), [['1.1', true, false], ['1.2', true, false], ['1.3', false, true]]);
});

test('verify rows and plan documents', () => {
  const rows = C.verifyRows({ verify: { check: { ok: true, rc: 0, output: '12 passed' }, validate: { ok: false, output: 'missing scenario' },
    review: { ok: null, text: 'Looks fine.' } } });
  assert.deepEqual(rows.map(r => [r.kind, r.ok]), [['check', true], ['validate', false], ['review', null]]);
  assert.deepEqual(C.verifyRows({ verify: null }), []);
  const docs = C.planDocs({ proposal: '## Why\nUsers want CSV.', design: null, tasks: '- [ ] 1.1 Add', specs: [
    { path: 'specs/export/spec.md', text: '### Requirement: CSV' }, { path: 'empty.md', text: '' }] });
  assert.deepEqual(docs.map(d => d.key), ['proposal', 'tasks', 'specs']);
  assert.deepEqual(docs[2].specs.map(s => s.path), ['specs/export/spec.md']);
  assert.deepEqual(C.planDocs(null), []);
});

test('plan, mode, checkpoint and done events update the live state', () => {
  let s = C.reduceAll(C.newLive(), [
    { seq: 1, type: 'user_message', text: 'Add CSV export', delivery: 'prompt' },
    { seq: 2, type: 'plan', plan: { ...PLAN, state: 'proposed', current: null, done: 0 } },
  ]);
  assert.equal(s.plan.state, 'proposed');
  assert.equal(C.planOf({ plan: null }, s).tasks.length, 5);
  s = C.reduce(s, { seq: 3, type: 'plan_review', action: 'approve', feedback: '' });
  assert.equal(s.review.action, 'approve');
  s = C.reduce(s, { seq: 4, type: 'step', step: { id: 'task-1.1', kind: 'task', name: '1.1', text: 'Add the export route', status: 'running' } });
  s = C.reduce(s, { seq: 5, type: 'step', step: { id: 'task-1.1', kind: 'task', name: '1.1', text: 'Add the export route', status: 'ok', ms: 4200 } });
  s = C.reduce(s, { seq: 6, type: 'checkpoint', task: '1.1', commit: 'abc1234def' });
  assert.equal(s.turns[0].steps.length, 1);
  assert.equal(s.turns[0].steps[0].status, 'ok');
  assert.deepEqual(s.turns[0].checkpoints, [{ task: '1.1', commit: 'abc1234def', error: null }]);
  assert.equal(C.checkpointText(s.checkpoints[0]), '1.1 · abc1234');
  // a summary without tasks keeps the tasks known
  s = C.reduce(s, { seq: 7, type: 'done', status: 'cap', error_code: 'auto.cap_calls',
    plan: { state: 'blocked', change: 'add-csv-export', done: 1, total: 5 },
    auto: { caps: { wall_s: 3600, llm_calls: 200, failures: 3 }, used: { wall_s: 900, llm_calls: 200, failures: 1, auto_approved: 4 } } });
  assert.equal(s.turns[0].outcome, 'cap');
  assert.equal(C.errorKey(s.turns[0].errorCode), 'tab.chat.code.err.cap_calls');
  assert.equal(C.planOf({}, s).state, 'blocked');
  assert.equal(C.planOf({}, s).tasks.length, 5);
  assert.equal(C.planProgress(C.planOf({}, s)).done, 1);
  const av = C.autoView({}, s);
  assert.deepEqual([av.calls, av.maxCalls, av.min, av.maxMin, av.failures, av.maxFailures, av.approved, av.pct],
    [200, 200, 15, 60, 1, 3, 4, 100]);
  // mode switch
  assert.equal(C.sessionModeOf({ session_mode: 'auto' }, s), 'auto');
  s = C.reduce(s, { seq: 8, type: 'mode', from: 'auto', to: 'plan' });
  assert.equal(C.sessionModeOf({ session_mode: 'auto' }, s), 'plan');
  assert.equal(C.reduce(s, { seq: 9, type: 'mode', from: 'plan', to: 'nonsense' }).sessionMode, 'plan');
});

test('the session object is the fallback for plan, mode and Auto caps', () => {
  const session = { session_mode: 'task', plan: { state: 'verifying', tasks: [], done: 3, total: 3 },
    auto: { caps: { wall_s: 1800, llm_calls: 100, failures: 3 }, used: { wall_s: 60, llm_calls: 10, failures: 0 } } };
  assert.equal(C.sessionModeOf(session, C.newLive()), 'task');
  assert.equal(C.planOf(session, C.newLive()).state, 'verifying');
  assert.equal(C.autoView(session, C.newLive()).pct, 10);
  assert.equal(C.autoView({}, C.newLive()), null);
  assert.equal(C.sessionModeOf({}, null), 'classic');
});

test('cap and mode error codes are localized', () => {
  for (const [code, key] of [['auto.cap_wall', 'cap_wall'], ['auto.cap_calls', 'cap_calls'], ['auto.cap_failures', 'cap_failures'],
    ['code.openspec_consent', 'openspec_consent'], ['code.mode_not_stricter', 'mode_not_stricter'], ['code.plan_feedback', 'plan_feedback'],
    ['code.auto_confirm', 'auto_confirm'], ['code.mode_workspace', 'mode_workspace']]) {
    assert.equal(C.errorKey(code), `tab.chat.code.err.${key}`);
  }
});

test('task and auto_approved steps make their own timeline rows', () => {
  let l = applyStep([], { id: 'task-1.2', kind: 'task', name: '1.2', text: 'Stream rows', status: 'running' });
  l = applyStep(l, { id: 'task-1.2', kind: 'task', name: '1.2', text: 'Stream rows', status: 'error', ms: 900, error: 'tests fail' });
  l = applyStep(l, { id: 'auto-1', kind: 'auto_approved', name: 'bash', args: 'npm test', text: 'runs the tests', status: 'ok' });
  assert.equal(l.length, 2);
  const rows = groupSteps(l);
  assert.deepEqual(rows[0], { type: 'task', key: 'task-1.2', task: '1.2', text: 'Stream rows', status: 'error', ms: 900, error: 'tests fail' });
  assert.deepEqual(rows[1], { type: 'auto', key: 'auto-1', tool: 'bash', args: 'npm test', reason: 'runs the tests' });
});

// ── permission modes (§25.17) ────────────────────────────────────────────────

test('the permission mode: live event, session, older auto spelling', () => {
  assert.equal(C.permOf({}, C.newLive()), 'ask');
  assert.equal(C.permOf({ session_mode: 'auto' }, C.newLive()), 'auto');
  assert.equal(C.permOf({ permission_mode: 'plan' }, C.newLive()), 'plan');
  const live = C.reduce(C.newLive(), { seq: 4, type: 'permission_mode', from: 'ask', to: 'auto' });
  assert.equal(C.permOf({ permission_mode: 'ask' }, live), 'auto');
  assert.equal(C.reduce(C.newLive(), { seq: 5, type: 'permission_mode', to: 'yolo' }).permissionMode, null);
});

test('options, cycle and switch bodies', () => {
  assert.deepEqual(C.permOptions({}), ['ask', 'auto', 'plan']);
  assert.deepEqual(C.permOptions({ permission_modes: ['ask', 'auto', 'plan', 'bypass', 'x'] }), ['ask', 'auto', 'plan', 'bypass']);
  assert.equal(C.nextPerm('ask'), 'auto');
  assert.equal(C.nextPerm('auto'), 'plan');
  assert.equal(C.nextPerm('plan'), 'ask');
  assert.equal(C.nextPerm('bypass', ['ask', 'auto', 'plan', 'bypass']), 'ask');   // never cycles into bypass
  // looser Auto / Bypass need the confirmation; stricter or Ask do not
  assert.equal(C.permNeedsConfirm('ask', 'auto'), true);
  assert.equal(C.permNeedsConfirm('auto', 'bypass'), true);
  assert.equal(C.permNeedsConfirm('bypass', 'auto'), false);
  assert.equal(C.permNeedsConfirm('plan', 'ask'), false);
  assert.equal(C.permBody('ask', 'auto', null, false), null);
  assert.deepEqual(C.permBody('ask', 'auto', null, true), { permission_mode: 'auto', confirmed: true });
  assert.deepEqual(C.permBody('auto', 'plan', null), { permission_mode: 'plan' });
  assert.equal(C.permBody('ask', 'bypass', ['ask', 'auto', 'plan'], true), null);     // not offered here
  assert.equal(C.permBody('ask', 'ask', null), null);
});

test('read-only auto approvals and mode switches in the timeline', () => {
  let steps = applyStep([], { id: 'auto-1', kind: 'auto_approved', name: 'host_exec', args: 'grep -ri x /etc/caddy',
    text: 'read-only', readonly: true, status: 'ok' });
  steps = applyStep(steps, { id: 'perm-1', kind: 'permission_mode', mode: 'plan', text: 'Plan', status: 'ok' });
  const rows = groupSteps(steps);
  assert.deepEqual(rows.map(r => r.type), ['auto', 'perm']);
  assert.equal(rows[0].readonly, true);
  assert.equal(rows[1].mode, 'plan');
});
