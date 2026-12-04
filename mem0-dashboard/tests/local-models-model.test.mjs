// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of the «Local models» settings helpers (js/settings/local-models-model.js). Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as LM from '../js/settings/local-models-model.js';

const DOC = {
  models: [
    { id: 'local-a', label: 'A', vision: true, size: '27B', in_registry: true,
      surfaces: { chat: true, code: true, queri: false }, users: ['enrico'] },
    { id: 'local-b', surfaces: {} },
    null, {},
  ],
  defaults: { code: 'local-a' },
  sampling: { chat: { think: { effective: { temperature: 0.8 }, default: { temperature: 0.8 }, stored: {} } } },
  ranges: { temperature: { min: 0, max: 2, integer: false }, top_k: { min: 0, max: 200, integer: true } },
};

test('normalize: rows, switches per surface, defaults for every surface and mode', () => {
  const d = LM.normalize(DOC);
  assert.equal(d.models.length, 2);
  assert.deepEqual(d.models[0].surfaces, { chat: true, code: true, queri: false });
  assert.deepEqual(d.models[1].surfaces, { chat: false, code: false, queri: false });
  assert.equal(d.models[1].label, 'local-b');
  assert.equal(d.sampling.chat.think.defaults.temperature, 0.8);
  assert.deepEqual(d.sampling.queri.plain, { effective: {}, defaults: {}, stored: {} });
  assert.deepEqual(LM.normalize(null).models, []);
});

test('parseUsers: empty means everybody; ids are lowercased and de-duplicated', () => {
  assert.deepEqual(LM.parseUsers(''), []);
  assert.deepEqual(LM.parseUsers('Enrico, chiara;  enrico'), ['enrico', 'chiara']);
});

test('parseParam: clamps to the range, rounds integers, empty is null, junk is NaN', () => {
  const r = DOC.ranges;
  assert.equal(LM.parseParam('', r.temperature), null);
  assert.equal(LM.parseParam('0,8', r.temperature), 0.8);
  assert.equal(LM.parseParam('9', r.temperature), 2);
  assert.equal(LM.parseParam('-3', r.temperature), 0);
  assert.equal(LM.parseParam('20.6', r.top_k), 21);
  assert.equal(LM.parseParam('9999', r.top_k), 200);
  assert.ok(Number.isNaN(LM.parseParam('hot', r.temperature)));
});

test('samplingBody: only filled inputs go, both modes present; a bad number names the parameter', () => {
  const body = LM.samplingBody({ think: { temperature: '0.8', top_k: '' }, plain: {} }, DOC.ranges);
  assert.deepEqual(body, { plain: {}, think: { temperature: 0.8 } });
  assert.throws(() => LM.samplingBody({ plain: { top_p: 'x' } }, {}), /top_p/);
});

test('modelPatch: the three switches and the people list', () => {
  assert.deepEqual(LM.modelPatch({ chat: true, code: false, queri: true }, 'a, b'),
    { chat: true, code: false, queri: true, users: ['a', 'b'] });
  assert.deepEqual(LM.modelPatch({}, ''), { chat: false, code: false, queri: false, users: [] });
});

test('modelPatch: the label is sent only when it changed; empty clears it', () => {
  assert.deepEqual(LM.modelPatch({ chat: true }, '', null), { chat: true, code: false, queri: false, users: [] });
  assert.equal(LM.modelPatch({}, '', '  Fast  ').label, 'Fast');
  assert.equal(LM.modelPatch({}, '', '').label, '');
});

test('normalize: only the standard /v1/models facts are needed', () => {
  const d = LM.normalize({ models: [{ id: 'x', context: 32768 }, { id: 'y', context: 'big' }] });
  assert.equal(d.models[0].context, 32768);
  assert.equal(d.models[1].context, 0);
  assert.equal(d.models[0].label, 'x');
});

test('SPEC 828: the default reasoning of a model travels with its row and its patch', async () => {
  const LM = await import('../js/settings/local-models-model.js');
  const d = LM.normalize({ models: [{ id: 'a', reasoning_options: ['off', 'low', 'high'], default_reasoning_level: 'low', effective_reasoning_level: 'low' }, { id: 'b' }] });
  assert.deepEqual(d.models[0].reasoningOptions, ['off', 'low', 'high']);
  assert.equal(d.models[0].reasoningDefault, 'low');
  assert.deepEqual(d.models[1].reasoningOptions, []);
  assert.equal(LM.modelPatch({}, '', null, 'high').default_reasoning_level, 'high');
  assert.equal(LM.modelPatch({}, '', null, '').default_reasoning_level, '', 'back to the class default');
  assert.equal('default_reasoning_level' in LM.modelPatch({}, '', null), false, 'untouched = not sent');
});

test('people picker: stored value -> chips -> serialised, legacy values kept, empty = everybody', () => {
  const people = LM.peopleList({ results: [
    { user_id: 'Bob', display_name: 'Bob Example', active: true }, { user_id: 'alice', display_name: 'Alice Example' },
    { user_id: 'gone', display_name: 'Gone', active: false }, { user_id: 'alice' }, null] });
  assert.deepEqual(people.map(p => p.id), ['alice', 'bob'], 'active only, lowercase ids, sorted by name, no repeats');
  const chips = LM.peopleChips(['alice', 'old-free-text', 'gone'], people);
  assert.deepEqual(chips.map(c => [c.id, c.known]), [['alice', true], ['old-free-text', false], ['gone', false]]);
  assert.equal(chips[0].label, 'Alice Example');
  assert.deepEqual(LM.peopleChips('alice, Bob;carol', people).map(c => c.id), ['alice', 'bob', 'carol'], 'the old text format loads');
  assert.deepEqual(LM.peopleChips([], people), [], 'empty = everybody: no chips');
  let ids = LM.togglePerson(['old-free-text'], 'bob');
  assert.deepEqual(ids, ['old-free-text', 'bob'], 'an unknown id survives a tick');
  ids = LM.togglePerson(ids, 'old-free-text');
  assert.deepEqual(ids, ['bob']);
  assert.equal(LM.serializePeople(['Bob', 'alice', 'bob']), 'bob, alice');
  assert.deepEqual(LM.parseUsers(LM.serializePeople(['bob', 'x'])), ['bob', 'x'], 'the server value round-trips');
  assert.equal(LM.serializePeople([]), '');
});

test('people picker: search and initials', () => {
  const people = LM.peopleList([{ user_id: 'a1', display_name: 'Alice Example' }, { user_id: 'b2', display_name: 'Bob' }]);
  assert.deepEqual(LM.filterPeople(people, 'ali').map(p => p.id), ['a1']);
  assert.deepEqual(LM.filterPeople(people, 'B2').map(p => p.id), ['b2']);
  assert.equal(LM.filterPeople(people, '').length, 2);
  assert.equal(LM.needsSearch(people), false);
  assert.equal(LM.needsSearch(Array.from({ length: 9 }, (_, i) => ({ id: 'u' + i, name: 'U' + i }))), true);
  assert.equal(LM.initials('Alice Example'), 'AE');
  assert.equal(LM.initials('Bob'), 'B');
  assert.equal(LM.initials(''), '?');
});

test('normalize keeps the server wording of the reasoning options', () => {
  const d = LM.normalize({ models: [{ id: 'a', reasoning_options: ['off', 'fast'],
    reasoning_options_detail: [{ id: 'fast', label: { en: 'Quick' } }] }, { id: 'b' }] });
  assert.deepEqual(d.models[0].reasoningDetail, [{ id: 'fast', label: { en: 'Quick' } }]);
  assert.deepEqual(d.models[1].reasoningDetail, []);
});
