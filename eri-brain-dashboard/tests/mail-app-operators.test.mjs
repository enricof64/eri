// SPDX-License-Identifier: MPL-2.0
// ERI Mail new web client, the operators `has:invite` and `in:all`: parsed, written back, matched in the demo source, nothing else changes.
import test from 'node:test';
import assert from 'node:assert/strict';
import { parse, serialize, matches, operatorValues } from '../js/mail-app/query.js';

test('has:invite and in:all parse, serialize back and are offered as values', () => {
  const p = parse('has:invite in:all budget');
  assert.deepEqual(p.ops.map(o => `${o.key}:${o.value}`), ['has:invite', 'in:all']);
  assert.deepEqual(p.errors, []);
  assert.equal(serialize(p), 'has:invite in:all budget');
  assert.ok(operatorValues('has').includes('invite') && operatorValues('in').includes('all'));
  assert.equal(parse('has:video').errors[0].why, 'value');
});

test('has:invite matches a conversation with an .ics part and not one with only a photo', () => {
  const invite = { subject: 'Team sync', snippet: '', from: { name: '', addr: 'a@x.example' }, attachments: [{ name: 'Invite.ICS' }], has_att: true, date: '2026-12-01' };
  const photo = { subject: 'Photos', snippet: '', from: { name: '', addr: 'a@x.example' }, attachments: [{ name: 'holiday.jpg' }], has_att: true, date: '2026-12-01' };
  const p = parse('has:invite');
  assert.equal(matches(invite, p), true);
  assert.equal(matches(photo, p), false);
  assert.equal(matches(photo, parse('has:attachment')), true);
  assert.equal(matches(invite, parse('-has:invite')), false);
});
