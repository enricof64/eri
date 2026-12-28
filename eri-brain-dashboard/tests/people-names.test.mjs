// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import { labels, matches, realName, readPref, writePref, PREF_KEY } from '../js/people/names.js';

const nova = { id: 5, first_name: 'Nova', last_name: 'Example', nickname: 'Auntie', name: 'Nova Example (Auntie)' };

test('the real name comes from the fields, else from the composed name without the nickname', () => {
  assert.equal(realName(nova), 'Nova Example');
  assert.equal(realName({ name: 'Luna Example (Lu)' }), 'Luna Example');
  assert.equal(realName({}), '');
});

test('nickname first by default, the real name below; flipped, the other way round', () => {
  assert.deepEqual(labels(nova), { main: 'Auntie', sub: 'Nova Example' });
  assert.deepEqual(labels(nova, false), { main: 'Nova Example', sub: 'Auntie' });
});

test('without a nickname (or the same word) there is one line only', () => {
  assert.deepEqual(labels({ first_name: 'Luna', last_name: 'Example' }), { main: 'Luna Example', sub: '' });
  assert.deepEqual(labels({ first_name: 'Luna', nickname: 'luna' }), { main: 'Luna', sub: '' });
});

test('either name finds the person, accents and case do not matter', () => {
  assert.equal(matches(nova, 'auntie'), true);
  assert.equal(matches(nova, 'NOVA'), true);
  assert.equal(matches({ nickname: 'Uncle Sam' }, 'uncle'), true);
  assert.equal(matches({ first_name: 'Élodie', last_name: 'Example' }, 'elodie'), true);
  assert.equal(matches(nova, 'zzz'), false);
  assert.equal(matches(nova, ''), true);
});

test('the preference defaults to nickname first and survives a broken storage', () => {
  const mem = new Map();
  const st = { getItem: (k) => (mem.has(k) ? mem.get(k) : null), setItem: (k, v) => mem.set(k, v) };
  assert.equal(readPref(st), true);
  writePref(st, false);
  assert.equal(mem.get(PREF_KEY), '0');
  assert.equal(readPref(st), false);
  const broken = { getItem() { throw new Error('blocked'); }, setItem() { throw new Error('blocked'); } };
  assert.equal(readPref(broken), true);
  writePref(broken, false);
});

test('a nickname that only repeats the first name does not print the name twice', () => {
  assert.deepEqual(labels({ first_name: 'Nova', last_name: 'Example', nickname: 'Nova' }), { main: 'Nova Example', sub: '' });
  assert.deepEqual(labels({ first_name: 'Nova', last_name: 'Example', nickname: 'Nova' }, false), { main: 'Nova Example', sub: '' });
});
