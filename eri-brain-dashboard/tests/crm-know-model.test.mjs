// SPDX-License-Identifier: MPL-2.0
// «What the brain knows»: only memories really about the contact. Invented data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as M from '../js/tabs/crm-know-model.js';

const mem = (text, extra = {}) => ({ memory: text, ...extra });
const CITY_MEMS = [
  mem('Nova owns a house in Springfield'), mem('Mortgage insurance for the flat in Springfield'),
  mem('The company is registered at an address in Springfield'), mem('Billing address: Springfield'),
  mem('Smart-home note: kitchen in Springfield'),
];
const PLUMBER = { first_name: '24/7 Artisan plombier Springfield', complete_name: '24/7 Artisan plombier Springfield' };

test('a business named after a trade and a city does not match the city memories', () => {
  assert.equal(M.isOrganisation(PLUMBER), true);
  assert.deepEqual(M.relevantMemories(PLUMBER, CITY_MEMS), []);
});

test('the exact whole name phrase matches, case and accent blind, with word boundaries', () => {
  const rows = M.relevantMemories(PLUMBER, [...CITY_MEMS, mem('Called 24/7 ARTISAN Plombier Springfield about the leak')]);
  assert.equal(rows.length, 1);
  assert.match(rows[0].text, /leak/);
  assert.deepEqual(M.relevantMemories({ first_name: 'Luna', last_name: 'Rossi' }, [mem('Lunatic Rossini party')]), []);
});

test('a person: full name in either order matches, a lone first or last name does not', () => {
  const c = { first_name: 'Nova', last_name: 'Bianchi', complete_name: 'Nova Bianchi' };
  const rows = M.relevantMemories(c, [mem('Bianchi, Nova prefers email'), mem('Nova likes tea'), mem('Dr Bianchi is a dentist')]);
  assert.deepEqual(rows.map(r => r.text), ['Bianchi, Nova prefers email']);
});

test('accents are ignored', () => {
  const c = { first_name: 'Zoé', last_name: 'Müller', complete_name: 'Zoé Müller' };
  assert.equal(M.relevantMemories(c, [mem('zoe muller moved to Lyon')]).length, 1);
});

test('alias (nickname) matches as a whole word', () => {
  const c = { first_name: 'Alessandro', last_name: 'Verdi', nickname: 'Sandro' };
  assert.equal(M.relevantMemories(c, [mem('Sandro called on Monday'), mem('Sandrone is a different person')]).length, 1);
});

test('stop words, numbers and generic words never count on their own', () => {
  const c = { first_name: 'Garage des Lilas', complete_name: 'Garage des Lilas' };
  assert.deepEqual(M.nameProfile(c).tokens, ['lilas']);
  assert.deepEqual(M.relevantMemories(c, [mem('The garage is closed'), mem('Lilas bloom in May')]), []);
});

test('the contact\'s own address city is not a distinctive token', () => {
  const c = { first_name: 'Mario', last_name: 'Springfield', addresses: [{ city: 'Springfield' }] };
  assert.deepEqual(M.nameProfile(c).tokens, ['mario']);
});

test('a token found in more than the limit of candidates is ignored', () => {
  const c = { first_name: 'Ada', last_name: 'Quill', complete_name: 'Ada Quill' };
  const many = Array.from({ length: 6 }, (_, i) => mem(`Ada Quill note ${i} with Quill and Ada`));
  assert.equal(M.relevantMemories(c, many, { commonLimit: 3 }).length, 6); // the phrase still matches
  const lone = { first_name: 'Ada' };
  const adas = Array.from({ length: 6 }, (_, i) => mem(`Ada did thing ${i}`));
  assert.equal(M.relevantMemories(lone, adas, { commonLimit: 3 }).length, 0);
  assert.equal(M.relevantMemories(lone, adas, { commonLimit: 10 }).length, 6);
});

test('a single-token organisation never matches by its word alone', () => {
  assert.deepEqual(M.relevantMemories({ first_name: 'Acme 24' }, [mem('Acme sells anvils')]), []);
});

test('linked memories come first and need no text match', () => {
  const c = { first_name: 'Luna', last_name: 'Rossi', complete_name: 'Luna Rossi' };
  const rows = M.relevantMemories(c, [mem('Luna Rossi likes jazz'), mem('Prefers tea in the afternoon', { metadata: { contact_id: 7 } }),
    mem('Tagged note', { tags: ['contact:7'] })], { id: 7 });
  assert.deepEqual(rows.map(r => r.linked), [true, true, false]);
  assert.equal(M.relevantMemories(c, [mem('Prefers tea', { metadata: { contact_id: 8 } })], { id: 7 }).length, 0);
});

test('ranking: longer phrase before token match; cap and show more', () => {
  const c = { first_name: 'Nova', last_name: 'Bianchi', complete_name: 'Nova Bianchi' };
  const rows = M.relevantMemories(c, [mem('Bianchi and Nova met'), mem('Nova Bianchi birthday is in May')]);
  assert.equal(rows[0].text, 'Nova Bianchi birthday is in May');
  const six = Array.from({ length: 8 }, (_, i) => ({ text: String(i) }));
  assert.deepEqual([M.capList(six).shown.length, M.capList(six).more], [5, 3]);
  assert.equal(M.capList(six, 5, true).shown.length, 8);
});

test('no match gives an empty list and roleLine joins job and company', () => {
  assert.deepEqual(M.relevantMemories({ first_name: 'Nova', last_name: 'Bianchi' }, []), []);
  assert.equal(M.roleLine({ information: { career: { job: 'Plumber', company: 'Acme' } } }), 'Plumber @ Acme');
  assert.equal(M.roleLine({}), '');
});
