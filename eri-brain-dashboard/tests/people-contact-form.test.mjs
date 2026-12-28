// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { formValues, readForm, patchBody, createBody, problem, fieldValues, addressLine, parseAddress } from '../js/people/contact-form.js';

const nova = { id: 5, first_name: 'Nova', last_name: 'Example', nickname: 'Auntie', description: 'Met at the lake',
  information: { dates: { birthdate: { date: '1990-04-02T00:00:00Z' } } } };

test('the form starts from every field of the contact, nickname and birthday included', () => {
  assert.deepEqual(formValues(nova), { first: 'Nova', last: 'Example', nickname: 'Auntie', birthdate: '1990-04-02', description: 'Met at the lake', org: '', title: '', phones: [], emails: [], addresses: [] });
});

test('a contact with only a composed name is split, without the nickname the service appends', () => {
  assert.deepEqual(formValues({ complete_name: 'Luna Van Example (Lu)' }), { first: 'Luna', last: 'Van Example', nickname: '', birthdate: '', description: '', org: '', title: '', phones: [], emails: [], addresses: [] });
  assert.deepEqual(formValues(null), { first: '', last: '', nickname: '', birthdate: '', description: '', org: '', title: '', phones: [], emails: [], addresses: [] });
});

test('an edit sends only what changed, and an emptied field as an empty string', () => {
  const before = formValues(nova);
  assert.deepEqual(patchBody(before, readForm({ ...before })), {});
  assert.deepEqual(patchBody(before, readForm({ ...before, nickname: ' Nova ' })), { nickname: 'Nova' });
  assert.deepEqual(patchBody(before, readForm({ ...before, nickname: '', birthdate: '' })), { nickname: '', birthdate: '' });
});

test('a name is required, before anything is sent', () => {
  assert.equal(problem(readForm({ first: '  ' })), 'name_required');
  assert.equal(problem(readForm({ first: 'Nova' })), '');
});

test('a new contact sends the filled fields only', () => {
  assert.deepEqual(createBody(readForm({ first: 'Nova', nickname: 'Auntie' }), { email: ' nova@example.org ', phone: '' }), { first_name: 'Nova', nickname: 'Auntie', email: 'nova@example.org' });
});

test('the page never reads the names the form used to leave undefined', () => {
  const src = readFileSync(new URL('../js/tabs/crm.js', import.meta.url), 'utf8');
  assert.doesNotMatch(src, /\bfirst0\b/);
  assert.match(src, /formValues\(/);
});

const detail = { contact: { ...nova, information: { career: { job: 'Nurse', company: 'Acme Care' }, dates: nova.information.dates } },
  fields: [{ type: 'phone', value: '+1 555 010 0111' }, { type: 'email', value: 'nova@example.org' }, { type: 'phone', value: '+1 555 010 0122' }],
  addresses: [{ street: '1 Example Street', city: 'Exampleville', postal_code: '00000', country: { name: 'Exampleland' } }] };
const extra = { phones: fieldValues(detail, 'phone'), emails: fieldValues(detail, 'email'), addresses: detail.addresses };

test('organisation, title, phones, e-mails and addresses come from the detail', () => {
  const v = formValues(detail.contact, extra);
  assert.deepEqual([v.org, v.title], ['Acme Care', 'Nurse']);
  assert.deepEqual(v.phones, ['+1 555 010 0111', '+1 555 010 0122']);
  assert.deepEqual(v.emails, ['nova@example.org']);
  assert.deepEqual(v.addresses, ['1 Example Street; Exampleville; 00000; Exampleland']);
});

test('a list is sent whole, only when it changed; an emptied list clears', () => {
  const before = formValues(detail.contact, extra);
  assert.deepEqual(patchBody(before, readForm({ ...before, phones: before.phones.join('\n') })), {}, 'typed back as the same lines: nothing to send');
  const p = patchBody(before, readForm({ ...before, phones: '+1 555 010 0111\n\n  +1 555 010 0199 ', emails: '', org: '' }));
  assert.deepEqual(p, { phones: ['+1 555 010 0111', '+1 555 010 0199'], emails: [], organisation: '' });
});

test('an address line goes back as the four parts the service takes', () => {
  assert.deepEqual(parseAddress('2 Sample Road; Sampletown; 11111; Exampleland'), { street: '2 Sample Road', city: 'Sampletown', postal_code: '11111', country: 'Exampleland' });
  assert.equal(addressLine({ street: '', city: '' }), '');
  const before = formValues(detail.contact, extra);
  assert.deepEqual(patchBody(before, readForm({ ...before, addresses: '2 Sample Road; Sampletown' })).addresses, [{ street: '2 Sample Road', city: 'Sampletown', postal_code: '', country: '' }]);
});
