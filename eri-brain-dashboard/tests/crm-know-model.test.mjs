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

const NOVA = { first_name: 'Nova', last_name: 'Bianchi', complete_name: 'Nova Bianchi' };
const IDM = [
  mem('Residenza di Nova Bianchi'), mem('Data di nascita di Nova Bianchi'), mem('Scadenza carta d\'identità di Nova Bianchi'),
  mem('Residenza di Nova Bianchi: Via Luna 3, Springfield'), mem('Nova Bianchi ha la cittadinanza italiana'),
  mem('Nova Bianchi è la titolare del veicolo Zeta 200'), mem('Nova Bianchi è titolare del veicolo Zeta 200'),
];

test('stubs without a value are dropped', () => {
  assert.equal(M.isStub('Residenza di Nova Bianchi', NOVA), true);
  assert.equal(M.isStub('Nova Bianchi è la titolare del veicolo Zeta 200', NOVA), false);
  const k = M.knowledge(NOVA, IDM);
  assert.ok(!k.about.some(r => /^(Residenza|Data|Scadenza)/.test(r.text) && !r.text.includes(':')));
});

test('label and value are shown together', () => {
  assert.equal(M.labelValue('Residenza di Nova Bianchi: Via Luna 3', NOVA), 'Residenza: Via Luna 3');
  assert.equal(M.labelValue('Nova Bianchi likes tea', NOVA), 'Nova Bianchi likes tea');
});

test('near-duplicates collapse', () => {
  const k = M.knowledge(NOVA, IDM);
  assert.equal(k.about.filter(r => /veicolo/.test(r.text)).length, 1);
});

test('identity data never reaches a third-party card, and sits in its own group for the owner', () => {
  const third = M.knowledge(NOVA, IDM);
  assert.deepEqual(third.identity, []);
  assert.ok(!third.about.some(r => /resident|residenza|cittadinanza|nascita|identit/i.test(r.text)));
  assert.ok(third.identityHidden >= 1);
  const self = M.knowledge({ ...NOVA, is_self: true }, IDM);
  assert.ok(self.identity.some(r => r.text === 'Residenza: Via Luna 3, Springfield'));
  assert.ok(self.identity.some(r => /cittadinanza/.test(r.text)));
  assert.ok(!self.about.some(r => /cittadinanza|Residenza/.test(r.text)));
  assert.equal(self.identity.some(r => r.text === 'Data di nascita di Nova Bianchi'), false);
});

test('a first name shared by two contacts attaches to neither; the full name attaches to one', () => {
  const rossi = { id: 1, first_name: 'Nova', last_name: 'Rossi', complete_name: 'Nova Rossi' };
  const bianchi = { id: 2, first_name: 'Nova', last_name: 'Bianchi', complete_name: 'Nova Bianchi' };
  const index = M.buildNameIndex([rossi, bianchi]);
  const mems = [mem('Nova bought a car'), mem('Nova Rossi lives in Turin'), mem('Rossi called')];
  assert.deepEqual(M.relevantMemories(rossi, mems, { index, id: 1 }).map(r => r.text), ['Nova Rossi lives in Turin']);
  assert.deepEqual(M.relevantMemories(bianchi, mems, { index, id: 2 }), []);
});

test('a nickname equal to another contact\'s first name is ignored; a unique one works', () => {
  const a = { id: 1, first_name: 'Luna', last_name: 'Verdi', nickname: 'Nova', complete_name: 'Luna Verdi' };
  const b = { id: 2, first_name: 'Nova', last_name: 'Bianchi', complete_name: 'Nova Bianchi' };
  const index = M.buildNameIndex([a, b]);
  assert.deepEqual(M.relevantMemories(a, [mem('Nova bought a car')], { index, id: 1 }), []);
  const c = { id: 3, first_name: 'Ada', last_name: 'Quill', nickname: 'Addie', complete_name: 'Ada Quill' };
  assert.equal(M.relevantMemories(c, [mem('Addie called')], { index: M.buildNameIndex([a, b, c]), id: 3 }).length, 1);
});

test('a lone first name of a person matches only when no other contact has it', () => {
  const a = { id: 1, first_name: 'Chiara', complete_name: 'Chiara' };
  const other = { id: 2, first_name: 'Chiara', last_name: 'Neri', complete_name: 'Chiara Neri' };
  assert.equal(M.relevantMemories(a, [mem('Chiara likes jazz')], { index: M.buildNameIndex([a]), id: 1 }).length, 1);
  assert.equal(M.relevantMemories(a, [mem('Chiara likes jazz')], { index: M.buildNameIndex([a, other]), id: 1 }).length, 0);
});
