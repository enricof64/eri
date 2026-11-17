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
