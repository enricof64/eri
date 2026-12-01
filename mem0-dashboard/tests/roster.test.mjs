// SPDX-License-Identifier: AGPL-3.0-only
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as R from '../js/chat/roster.js';

test('state: known, unknown falls back to idle, tones', () => {
  assert.equal(R.stateOf('working'), 'working');
  assert.equal(R.stateOf('from-the-future'), 'idle');
  assert.equal(R.stateOf(undefined), 'idle');
  assert.deepEqual(['working', 'waiting_for_you', 'idle', 'paused'].map(R.tone), ['busy', 'warn', 'ok', 'idle']);
});

test('sort: working, waiting, idle, paused, then by name; input untouched', () => {
  const rows = [{ id: '1', name: 'b', state: 'paused' }, { id: '2', name: 'z', state: 'idle' }, { id: '3', name: 'a', state: 'idle' },
    { id: '4', name: 'm', state: 'waiting_for_you' }, { id: '5', name: 'q', state: 'working' }, null, { name: 'noid' }];
  const copy = JSON.stringify(rows);
  assert.deepEqual(R.sortRoster(rows).map(r => r.id), ['5', '4', '3', '2', '1']);
  assert.equal(JSON.stringify(rows), copy);
  assert.equal(R.waitingCount(rows), 1);
  assert.deepEqual(R.sortRoster(null), []);
});

test('pending counts default to zero', () => {
  assert.deepEqual(R.pendingOf({ pending: { approvals: 2, proposals: -4 } }), { approvals: 2, proposals: 0 });
  assert.deepEqual(R.pendingOf({}), { approvals: 0, proposals: 0 });
});

test('meter: percentages, no cap = null, tone is the server\'s', () => {
  assert.equal(R.pct(3, 6), 50);
  assert.equal(R.pct(9, 6), 100);
  assert.equal(R.pct(1, null), null);
  assert.equal(R.pct(1, 0), null);
  const m = R.meters({ runs_today: 3, cap_runs: 24, month_tokens: 120000, cap_tokens: 500000 });
  assert.deepEqual(m.map(x => [x.kind, x.pct]), [['runs', 12], ['tokens', 24]]);
  assert.equal(R.meters(null)[0].cap, null);
  assert.equal(R.meterTone({ blocked: true, warn: true }), 'err');
  assert.equal(R.meterTone({ warn: true }), 'warn');
  assert.equal(R.meterTone({}), 'ok');
  assert.equal(R.meterTone(null), 'ok');
});

test('compact numbers', () => {
  assert.deepEqual([999, 12500, 120000, 1200000, 15000000].map(R.compact), ['999', '12.5k', '120k', '1.2M', '15M']);
});

test('alarm clock presets in plain words, and back', () => {
  assert.deepEqual(R.specOf('daily', '08:00'), { spec: { kind: 'daily', time: '08:00' } });
  assert.deepEqual(R.specOf('weekdays', '07:30'), { spec: { kind: 'cron', cron: '30 7 * * 1-5' } });
  assert.deepEqual(R.specOf('monday', '09:05'), { spec: { kind: 'weekly', days: ['mon'], time: '09:05' } });
  assert.deepEqual(R.specOf('hourly4', ''), { spec: { kind: 'hourly', every_hours: 4, minute: 0 } });
  assert.deepEqual(R.specOf('daily', '8:00'), { error: 'time' });
  assert.deepEqual(R.specOf('daily', '25:00'), { error: 'time' });
  assert.deepEqual(R.specOf('yearly', '08:00'), { error: 'preset' });
  for (const [p, t] of [['daily', '08:00'], ['weekdays', '07:30'], ['monday', '09:05'], ['hourly4', '']]) {
    assert.equal(R.presetOf(R.specOf(p, t).spec).id, p);
  }
  assert.deepEqual(R.presetOf({ kind: 'cron', cron: '5 7 * * 1-5' }), { id: 'weekdays', time: '07:05' });
  assert.equal(R.presetOf({ kind: 'cron', cron: '0 8 1 * *' }).id, 'custom');
  assert.equal(R.presetOf(null).id, 'custom');
});

test('only the agent\'s own schedules', () => {
  const l = [{ id: 'a', agent_id: 'x' }, { id: 'b', agent_id: 'y' }, { id: 'c', agent_id: 'eri' }, null];
  assert.deepEqual(R.ownSchedules(l, 'x').map(s => s.id), ['a']);
  assert.deepEqual(R.ownSchedules(null, 'x'), []);
});

test('checked line only when the server returns the checks fields', () => {
  assert.equal(R.checkedLine({ id: 's' }), null);
  assert.equal(R.checkedLine({ checks: [], last_checked_at: 5 }), null);
  assert.equal(R.checkedLine({ checks: [{ id: 'mail_since' }], last_checked_at: null }), null);
  assert.deepEqual(R.checkedLine({ checks: [{ id: 'mail_since' }], last_checked_at: 99, quiet_streak: 14 }),
    { key: 'tab.chat.alarm.checked_quiet', at: 99 });
  assert.deepEqual(R.checkedLine({ checks: [{ id: 'mail_since' }], last_checked_at: 99, quiet_streak: 0 }),
    { key: 'tab.chat.alarm.checked', at: 99 });
});

test('new alarm clock body', () => {
  assert.deepEqual(R.newScheduleBody({ agentId: 'ag', name: '', prompt: '  ', preset: 'daily', time: '08:00' }), { error: 'prompt' });
  assert.deepEqual(R.newScheduleBody({ agentId: 'ag', prompt: 'x', preset: 'daily', time: '' }), { error: 'time' });
  const r = R.newScheduleBody({ agentId: 'ag', name: 'Report', prompt: ' Weekly numbers ', preset: 'monday', time: '08:00' });
  assert.deepEqual(r.body, { name: 'Report', prompt: 'Weekly numbers', schedule: { kind: 'weekly', days: ['mon'], time: '08:00' },
    agent_id: 'ag', notify: 'failure' });
});

test('limits form: clears with empty, rejects junk, unattended only, never touches the money cap', () => {
  assert.deepEqual(R.capsBody({ daily_runs: '6', monthly_tokens: '500000', monthly_amount: '4,5' }).caps,
    { stops: 'unattended', daily_runs: 6, monthly_tokens: 500000 });
  assert.deepEqual(R.capsBody({ daily_runs: '', monthly_tokens: '' }).caps,
    { stops: 'unattended', daily_runs: null, monthly_tokens: null });
  assert.equal('monthly_amount' in R.capsBody({ daily_runs: '1' }).caps, false);   // «Save limits» cannot clear the budget
  assert.deepEqual(R.capsBody({ daily_runs: '0' }), { error: 'daily_runs' });
  assert.deepEqual(R.capsBody({ daily_runs: '1.5' }), { error: 'daily_runs' });
  assert.deepEqual(R.capsBody({ monthly_tokens: 'abc' }), { error: 'monthly_tokens' });
  assert.deepEqual(R.capsForm({ caps: { daily_runs: 6 } }), { daily_runs: 6, monthly_tokens: '' });
  assert.deepEqual(R.capsForm({}), { daily_runs: '', monthly_tokens: '' });
  assert.equal(R.moneyCap({ budget: { monthly: 4.5 } }), 4.5);
  assert.equal(R.moneyCap({ budget: null }), null);
  assert.equal(R.moneyCap({}), null);
  assert.equal(R.capsErrorKey({ code: 'agents.caps_off' }), 'off');
  assert.equal(R.capsErrorKey({ code: 'x' }), '');
});

test('section flags come from the catalogue only', () => {
  assert.equal(R.sectionFlags({}).any, false);
  assert.equal(R.sectionFlags(undefined).any, false);
  assert.deepEqual(R.sectionFlags({ roster: true }), { home: false, alarm: true, limits: false, enforced: false, any: true });
  assert.deepEqual(R.sectionFlags({ home_channel: true, caps: true, caps_enforced: true }),
    { home: true, alarm: true, limits: true, enforced: true, any: true });
});

test('studio panels: edit-screen sections appear only for a saved agent and only when visible', async () => {
  const P = await import('../js/chat/studio-panels.js');
  let on = false;
  const mounted = [];
  P.registerSection({ id: 'demo', visible: () => on, html: (a, ed) => `<i>${a.id}:${ed}</i>`, mount: (el, a, ed) => mounted.push([el, a.id, ed]) });
  assert.equal(P.hasSections(), false);
  assert.equal(P.sectionsHtml({ id: 'a1' }, true), '');                 // flag off: the Studio is as before
  on = true;
  assert.equal(P.hasSections(), true);
  assert.equal(P.sectionsHtml(null, true), '');                         // a new agent has no id yet
  assert.equal(P.sectionsHtml({ id: 'a1' }, false), '<div class="st-section" data-st-section="demo"><i>a1:false</i></div>');
  const el = {};
  const root = { querySelector: sel => (sel === '[data-st-section="demo"]' ? el : null) };
  P.mountSections(root, { id: 'a1' }, true);
  P.mountSections(root, null, true);
  assert.deepEqual(mounted, [[el, 'a1', true]]);
  assert.throws(() => P.registerSection({ id: 'Bad Id', html: () => '' }));
  // setCaps / configure / reset reach sections too
  let got = null;
  P.registerSection({ id: 'caps-demo', setCaps: c => { got = c; }, html: () => '' });
  await P.setCapsAll({ roster: true });
  assert.deepEqual(got, { roster: true });
});
