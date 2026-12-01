// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of the ERI Agenda panel's pure helpers: `node --test mem0-dashboard/tests/`
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { SECTIONS, formFromPrefs, bodyFromForm, phoneStatus } from '../js/chat/agenda.js';

const WIN = { from: '06:00', to: '11:00' };

test('server prefs become form values and back', () => {
  const p = { enabled: true, time: '07:15', days: [0, 1, 2, 3, 4], sections: ['mail', 'events'], phone_calendar: true };
  const f = formFromPrefs(p);
  assert.deepEqual(f.days, ['mon', 'tue', 'wed', 'thu', 'fri']);
  assert.deepEqual(f.sections, ['events', 'mail']);             // server order
  assert.deepEqual(bodyFromForm(f, WIN).body,
    { enabled: true, time: '07:15', days: [0, 1, 2, 3, 4], sections: ['events', 'mail'], phone_calendar: true });
});

test('defaults: every day, every section, brief off', () => {
  const f = formFromPrefs(null);
  assert.equal(f.enabled, false);
  assert.equal(f.days.length, 7);
  assert.deepEqual(f.sections, SECTIONS);
});

test('invalid forms name the faulty field', () => {
  const ok = formFromPrefs({ enabled: true, time: '08:00' });
  assert.equal(bodyFromForm({ ...ok, time: '25:00' }, WIN).error, 'time');
  assert.equal(bodyFromForm({ ...ok, time: '05:30' }, WIN).error, 'time');   // before the job's window
  assert.equal(bodyFromForm({ ...ok, days: [] }, WIN).error, 'days');
  assert.equal(bodyFromForm({ ...ok, sections: [] }, WIN).error, 'sections');
  // turned off: an empty choice is fine
  assert.ok(bodyFromForm({ ...ok, enabled: false, days: [] }, WIN).body);
});

test('phone status never needs the events', () => {
  assert.equal(phoneStatus(null).key, 'tab.chat.agenda.phone_none');
  const s = phoneStatus({ present: true, count: 3, expires_at: 10 }, ts => `T${ts}`);
  assert.deepEqual(s, { key: 'tab.chat.agenda.phone_held', vars: { n: 3, until: 'T10' } });
});
