// SPDX-License-Identifier: MPL-2.0
// ERI Booking (SPEC 952.10): the pure part of the dashboard view.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { parseWindows, formatWindows, weeklyFromText, weeklyToText, typeBody, calKey, calFromKey, statusTone, whenText, weeklySummary } from '../js/tabs/booking-model.js';

test('hours text round-trips and rejects what the server would', () => {
  assert.deepEqual(parseWindows('9:00-12:00, 14:00–17:30'), [['09:00', '12:00'], ['14:00', '17:30']]);
  assert.equal(formatWindows(parseWindows('09:00-12:00,14:00-17:00')), '09:00-12:00, 14:00-17:00');
  assert.deepEqual(parseWindows(''), []);
  assert.deepEqual(parseWindows('22:00-00:00'), [['22:00', '00:00']]);              // an end at midnight is the end of the day
  for (const bad of ['12:00-09:00', '09:00', '09:00-25:00', '09:00-12:00, 11:00-13:00', 'nine to five', '09:00-12:00,', '9:00-9:00']) assert.equal(parseWindows(bad), null, bad);
  assert.equal(parseWindows('00:00-01:00, 01:00-02:00, 02:00-03:00, 03:00-04:00, 04:00-05:00, 05:00-06:00, 06:00-07:00'), null);   // at most six
});

test('a week of text becomes the API body, or names the faulty day', () => {
  const ok = weeklyFromText({ mon: '09:00-12:00', fri: '09:00-12:00' });
  assert.deepEqual(ok.weekly.mon, [['09:00', '12:00']]);
  assert.deepEqual(ok.weekly.sat, []);
  assert.equal(weeklyFromText({ mon: '09:00-12:00', wed: 'x' }).error, 'wed');
  assert.equal(weeklyToText(ok.weekly).mon, '09:00-12:00');
  assert.equal(weeklySummary(ok.weekly), 'mon 09:00-12:00; fri 09:00-12:00');
  assert.equal(weeklySummary(weeklyFromText({ mon: '09:00-12:00', tue: '09:00-12:00', wed: '09:00-12:00' }).weekly), 'mon-wed 09:00-12:00');
});

test('a new type is manual, public and mail-less unless chosen otherwise', () => {
  const { body } = typeBody({ title: ' Intro call ', duration_min: '30' });
  assert.equal(body.title, 'Intro call');
  assert.equal(body.confirm_mode, 'manual');
  assert.equal(body.visibility, 'public');
  assert.equal(body.sender_account, '');
  assert.equal(body.duration_min, 30);
  assert.equal('buffer_before' in body, false);                  // left empty: the server's default applies
  assert.equal(typeBody({ title: 'x', confirm_mode: 'auto' }).body.confirm_mode, 'auto');
  assert.equal(typeBody({ title: 'x', confirm_mode: '<script>' }).body.confirm_mode, 'manual');
});

test('type form errors name the field', () => {
  assert.equal(typeBody({ title: '' }).error, 'title');
  assert.equal(typeBody({ title: 'x', duration_min: '2' }).error, 'duration_min');
  assert.equal(typeBody({ title: 'x', buffer_after: 'abc' }).error, 'buffer_after');
  assert.equal(typeBody({ title: 'x', slug: 'Bad Slug' }).error, 'slug');
  assert.equal(typeBody({ title: 'x', questions: Array.from({ length: 6 }, (_, i) => ({ label: `q${i}` })) }).error, 'questions');
});

test('no calendar ticked means the default set, never «nothing blocks»', () => {
  assert.equal(typeBody({ title: 'x', busy_calendars: [] }).body.busy_calendars, null);
  assert.deepEqual(typeBody({ title: 'x', busy_calendars: [{ owner: 'erin', name: 'Work' }] }).body.busy_calendars, [{ owner: 'erin', name: 'Work' }]);
  assert.equal('busy_calendars' in typeBody({ title: 'x' }).body, false);
});

test('calendars are keyed by owner and name', () => {
  assert.deepEqual(calFromKey(calKey({ owner: 'erin', name: 'A|B' })), { owner: 'erin', name: 'A|B' });
  assert.notEqual(calKey({ owner: 'erin', name: 'Work' }), calKey({ owner: 'family', name: 'Work' }));
});

test('small formatters', () => {
  assert.equal(statusTone('confirmed'), 'ok');
  assert.equal(statusTone('weird'), 'off');
  assert.equal(whenText(1798700400, 'Europe/Paris'), 'Thu 2026-12-31 08:00');
  assert.match(whenText(0, 'Not/AZone'), /1970-01-01/);
});
