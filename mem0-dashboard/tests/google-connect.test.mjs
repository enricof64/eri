// SPDX-License-Identifier: AGPL-3.0-only
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { RETURN_KEY, STATE_PREFIX, accountState, bareName, calendarStatus, choicesBody, cleanReturn, errorSlug, returnFrom }
  from '../js/tabs/google-connect-model.js';

test('returnFrom claims only gg1. states', () => {
  assert.deepEqual(returnFrom('?code=4%2Fabc&state=gg1.xyz&scope=email&authuser=0&prompt=consent'),
    { kind: 'callback', code: '4/abc', state: 'gg1.xyz' });
  assert.deepEqual(returnFrom('?error=access_denied&state=gg1.xyz'), { kind: 'error', error: 'access_denied', state: 'gg1.xyz' });
  assert.equal(returnFrom('?code=c&state=gh1.abc'), null);            // GitHub's
  assert.equal(returnFrom('?code=c&state=mo1.abc'), null);            // an MCP source's
  assert.equal(returnFrom('?code=c'), null);
  assert.equal(returnFrom('?state=gg1.only'), null);
  assert.equal(returnFrom('?code=c&state=' + STATE_PREFIX + 'x'.repeat(250)), null);
  assert.equal(returnFrom(''), null);
});

test('cleanReturn strips every Google parameter and keeps the rest', () => {
  const out = cleanReturn('https://eri.example.test/?code=c&state=gg1.s&scope=a&authuser=0&prompt=consent&hd=x&error=e&keep=1#h');
  assert.equal(out, 'https://eri.example.test/?keep=1#h');
});

test('accountState', () => {
  assert.deepEqual(accountState({ needs_reauth: true, calendars: [] }), { key: 'tab.sistema.google.state_reauth', attention: true });
  assert.equal(accountState({ calendars: [{ selected: false }] }).key, 'tab.sistema.google.state_none_picked');
  assert.equal(accountState({ calendars: [{ selected: true, last_sync: null }] }).key, 'tab.sistema.google.state_waiting');
  assert.equal(accountState({ calendars: [{ selected: true, last_sync: 'x', last_error: 'google.forbidden' }] }).attention, true);
  assert.equal(accountState({ calendars: [{ selected: true, last_sync: 'x', last_error: 'dav.partial' }] }).key, 'tab.sistema.google.state_ok');
  assert.equal(accountState({ calendars: [{ selected: true, last_sync: 'x' }] }).key, 'tab.sistema.google.state_ok');
});

test('calendarStatus never shows a raw code', () => {
  assert.equal(calendarStatus({ selected: true, last_error: 'google.forbidden' }).key, 'tab.sistema.google.err.google_forbidden');
  assert.equal(calendarStatus({ selected: true, last_error: 'something.new' }).key, 'tab.sistema.google.err.other');
  assert.equal(calendarStatus({ selected: false }).key, 'tab.sistema.google.cal_off');
  assert.equal(calendarStatus({ selected: true, last_sync: '2026-11-17T10:00:00Z' }).when, '2026-11-17T10:00:00Z');
  assert.equal(calendarStatus({ removing: true }).key, 'tab.sistema.google.cal_removing');
  assert.equal(errorSlug('nextcloud.shared_account'), 'nextcloud_shared_account');
});

test('choicesBody trims, caps and only names selected calendars', () => {
  const b = choicesBody([{ id: 'a', selected: true, name: '  Work  ' }, { id: 'b', selected: false, name: 'x' },
    { id: 'c', selected: true, name: 'n'.repeat(200) }]);
  assert.deepEqual(b.calendars[0], { id: 'a', selected: true, name: 'Work' });
  assert.deepEqual(b.calendars[1], { id: 'b', selected: false });
  assert.equal(b.calendars[2].name.length, 80);
});

test('bareName drops the «Google – » prefix the server adds', () => {
  assert.equal(bareName({ name: 'Google – Work' }), 'Work');
  assert.equal(bareName({ summary: 'Holidays' }), 'Holidays');
  assert.equal(RETURN_KEY, 'sb-google-return');
});

import { canChoose, conflictCounts, conflictSlug, pairView, planParams, selectedMode, twowayStatus }
  from '../js/tabs/google-connect-model.js';
import { readFileSync } from 'node:fs';

test('twowayStatus: the account is read-only until the permission is really granted', () => {
  assert.equal(twowayStatus({}), 'off');
  assert.equal(twowayStatus({ twoway: { allowed: false, enabled: false, global: true } }), 'off');
  assert.equal(twowayStatus({ twoway: { allowed: false, enabled: true, global: true } }), 'missing');
  assert.equal(twowayStatus({ twoway: { allowed: true, enabled: true, global: true } }), 'allowed');
  assert.equal(twowayStatus({ twoway: { allowed: true, enabled: true, global: false } }), 'global_off');
});

test('canChoose: only a mirrored, editable calendar of an allowed account', () => {
  const acc = { twoway: { allowed: true, enabled: true, global: true } };
  assert.equal(canChoose(acc, { selected: true, access_role: 'owner' }), true);
  assert.equal(canChoose(acc, { selected: true, access_role: 'writer' }), true);
  assert.equal(canChoose(acc, { selected: true, access_role: 'reader' }), false);
  assert.equal(canChoose(acc, { selected: false, access_role: 'owner' }), false);
  assert.equal(canChoose({ twoway: { allowed: false, enabled: false, global: true } }, { selected: true, access_role: 'owner' }), false);
});

test('selectedMode follows sync_mode and write_enabled', () => {
  assert.equal(selectedMode({ sync_mode: 'twoway', write_enabled: true }), 'twoway');
  assert.equal(selectedMode({ sync_mode: 'twoway', write_enabled: false }), 'readonly');
  assert.equal(selectedMode({ sync_mode: 'readonly', write_enabled: true }), 'readonly');
});

test('planParams: integers only, a missing key is 0, nothing negative', () => {
  assert.deepEqual(planParams({ create_g: 3, update_g: '2', delete_g: -1, create_n: 'x' }), { cg: 3, ug: 2, dg: 0, cn: 0, un: 0, dn: 0 });
  assert.deepEqual(planParams(null), { cg: 0, ug: 0, dg: 0, cn: 0, un: 0, dn: 0 });
});

test('pairView: preview shows the plan, review offers «Apply anyway», paused says why', () => {
  const acc = { twoway: { allowed: true, enabled: true, global: true } };
  const prev = pairView(acc, { pair: 'preview', last_plan: { create_g: 3, write: 'on' }, can_apply: true });
  assert.equal(prev.showPlan, true);
  assert.equal(prev.canApply, true);
  assert.equal(prev.applyKey, 'tab.sistema.google.apply');
  const rev = pairView(acc, { pair: 'needs_review', last_plan: { delete_n: 12 }, can_apply: true });
  assert.equal(rev.applyKey, 'tab.sistema.google.apply_anyway');
  assert.equal(rev.showPlan, false);
  assert.equal(pairView(acc, { pair: 'paused', last_plan: { write: 'scope_missing' } }).pausedKey, 'tab.sistema.google.paused_scope_missing');
  assert.equal(pairView(acc, { pair: 'paused', last_plan: { write: '<script>' } }).pausedKey, 'tab.sistema.google.paused_generic');
  assert.equal(pairView(acc, { pair: 'weird' }).stateKey, 'tab.sistema.google.pair.readonly');
  assert.equal(pairView(acc, { pair: 'twoway', last_stats: { not_editable: '4', pending: 2 }, conflicts: 3 }).notEditable, 4);
});

test('conflict summary never shows an unknown kind raw', () => {
  assert.deepEqual(conflictCounts([{ kind: 'not_editable' }, { kind: 'not_editable' }, { kind: 1 }]), { not_editable: 2, other: 1 });
  assert.equal(conflictSlug('conflict_nc_won'), 'conflict_nc_won');
  assert.equal(conflictSlug('<img>'), 'other');
  assert.equal(errorSlug('google.scope_missing'), 'google_scope_missing');
  assert.equal(errorSlug('sync.partial'), 'sync_partial');
});

test('every key the two-way card can ask for exists in both languages', () => {
  const en = JSON.parse(readFileSync(new URL('../locales/en.json', import.meta.url), 'utf8'));
  const it = JSON.parse(readFileSync(new URL('../locales/it.json', import.meta.url), 'utf8'));
  const dig = (o, path) => path.split('.').reduce((a, k) => (a == null ? a : a[k]), o);
  const slugs = ['readonly', 'preview', 'needs_review', 'paused', 'twoway'];
  const keys = [
    ...slugs.map(s => `pair.${s}`),
    ...['kill_switch', 'not_allowed', 'scope_missing', 'pair_readonly', 'calendar_readonly', 'generic'].map(s => `paused_${s}`),
    ...['conflict_google_won', 'conflict_nc_won', 'not_editable', 'delete_reverted', 'delete_vs_edit', 'adopt_google_won',
      'loop_quarantined', 'refused_quarantined', 'other'].map(s => `conflict.${s}`),
    ...['sync_partial', 'google_scope_missing', 'google_not_editable', 'google_bad_request', 'google_precondition'].map(s => `err.${s}`),
    'changes_allow', 'changes_stop', 'changes_on', 'changes_off', 'changes_missing', 'changes_global_off', 'changes_stopped',
    'mode_label', 'mode_readonly', 'mode_twoway', 'plan_google', 'plan_nextcloud', 'plan_hint', 'apply', 'apply_anyway',
    'review_note', 'not_editable_note', 'pending_note', 'conflicts_note', 'show_conflicts',
  ];
  for (const k of keys) {
    for (const [lang, cat] of [['en', en], ['it', it]]) {
      assert.equal(typeof dig(cat, `tab.sistema.google.${k}`), 'string', `${lang}: ${k}`);
    }
  }
});
