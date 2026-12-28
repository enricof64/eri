// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import { duplicateCandidates, looksLikePlaceholder, phoneKey, compareDetails, duplicateIdSet } from '../js/people/duplicates.js';

const row = (id, name, extra = {}) => ({ id, name, complete_name: name, first_name: name.split(' ')[0], last_name: name.split(' ').slice(1).join(' ') || null, ...extra });

test('a phone number is compared on its last digits, whatever the prefix', () => {
  assert.equal(phoneKey('+1 555 010 0123'), phoneKey('001 555 010 0123'));
  assert.equal(phoneKey('555 010 0123'), phoneKey('+1 555 010 0123'));
  assert.equal(phoneKey('123'), '');
});

test('the same words in another order, case or accent are the same name', () => {
  const g = duplicateCandidates([row(1, 'Nova Example'), row(2, 'example nova'), row(3, 'Luna Example')]);
  assert.equal(g.length, 1);
  assert.deepEqual(g[0].reasons, ['same_name']);
  assert.deepEqual(g[0].ids.sort(), [1, 2]);
});

test('a shared phone makes a group, and says why; two phones of one card do not make a duplicate', () => {
  const people = [row(1, 'Nova Example'), row(2, 'Nova E.'), row(3, 'Luna Example')];
  const g = duplicateCandidates(people, [{ contact_id: 1, phone: '+1 555 010 0111' }, { contact_id: 1, phone: '+1 555 010 0122' },
    { contact_id: 2, phone: '555 010 0111' }, { contact_id: 3, phone: '+1 555 010 0199' }]);
  assert.equal(g.length, 1);
  assert.deepEqual(g[0].reasons, ['same_phone']);
});

test('a one-word card named like another card\'s nickname is a candidate; a one-word card alone is not', () => {
  const g = duplicateCandidates([row(1, 'Nova', { nickname: 'Nova' }), row(2, 'Nova Example', { nickname: 'Nova', last_name: 'Example' }), row(3, 'Luna')]);
  assert.equal(g.length, 1);
  assert.ok(g[0].reasons.includes('nickname_name'));
  assert.equal(g[0].members[0].id, 2, 'the card that says more is the default survivor');
  assert.deepEqual([...duplicateIdSet(g)].sort(), ['1', '2']);
});

test('groups grow by union and the strongest reason comes first', () => {
  const people = [row(1, 'Nova Example'), row(2, 'Nova Example'), row(3, 'Nova X'), row(4, 'Ada Example'), row(5, 'Ada Y')];
  const g = duplicateCandidates(people, [{ contact_id: 2, phone: '555 010 0111' }, { contact_id: 3, phone: '+1 555 010 0111' }, { contact_id: 4, phone: '555 010 0144' }, { contact_id: 5, phone: '555 010 0144' }]);
  assert.equal(g.length, 2);
  assert.equal(g[0].reasons[0], 'same_phone');
  assert.equal(g.find((x) => x.ids.includes(1)).members.length, 3);
});

test('test and placeholder cards are hinted, real ones are not', () => {
  assert.equal(looksLikePlaceholder({ name: 'Test Nova' }), true);
  assert.equal(looksLikePlaceholder({ name: 'Prova' }), true);
  assert.equal(looksLikePlaceholder({ name: 'Nova Example' }), false);
  assert.equal(looksLikePlaceholder({ name: 'Contestable Example' }), false);
  assert.equal(looksLikePlaceholder(null), false);
});

test('the side by side flags what differs, and counts what a merge would keep', () => {
  const a = { contact: { complete_name: 'Nova Example (Nova)', nickname: 'Nova', information: { dates: { birthdate: { date: '1990-04-02T00:00:00Z' } } } },
    fields: [{ type: 'phone', value: '+1 555 010 0111' }, { type: 'email', value: 'nova@example.org' }], addresses: [], notes: [{}, {}], tags: ['family'] };
  const b = { contact: { complete_name: 'Nova', nickname: 'Nova' }, fields: [], addresses: [], notes: [], tags: [] };
  const rows = Object.fromEntries(compareDetails(a, b).map((r) => [r.key, r]));
  assert.equal(rows.name.same, false);
  assert.equal(rows.nickname.same, true);
  assert.deepEqual(rows.phones.keep, ['+1 555 010 0111']);
  assert.equal(rows.notes.keep, 2);
  assert.equal(rows.birthday.keep, '1990-04-02');
});
