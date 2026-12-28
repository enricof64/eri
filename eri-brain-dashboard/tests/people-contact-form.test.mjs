// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { formValues, readForm, patchBody, createBody, problem } from '../js/people/contact-form.js';

const nova = { id: 5, first_name: 'Nova', last_name: 'Example', nickname: 'Auntie', description: 'Met at the lake',
  information: { dates: { birthdate: { date: '1990-04-02T00:00:00Z' } } } };

test('the form starts from every field of the contact, nickname and birthday included', () => {
  assert.deepEqual(formValues(nova), { first: 'Nova', last: 'Example', nickname: 'Auntie', birthdate: '1990-04-02', description: 'Met at the lake' });
});

test('a contact with only a composed name is split, without the nickname the service appends', () => {
  assert.deepEqual(formValues({ complete_name: 'Luna Van Example (Lu)' }), { first: 'Luna', last: 'Van Example', nickname: '', birthdate: '', description: '' });
  assert.deepEqual(formValues(null), { first: '', last: '', nickname: '', birthdate: '', description: '' });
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
