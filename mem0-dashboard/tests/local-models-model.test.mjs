// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of the «Local models» settings helpers (js/settings/local-models-model.js). Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as LM from '../js/settings/local-models-model.js';

const DOC = {
  models: [
    { id: 'local-a', label: 'A', vision: true, size: '27B', mtp: true, loaded: true, in_registry: true,
      surfaces: { chat: true, code: true, queri: false }, users: ['enrico'] },
    { id: 'local-b', loaded: false, surfaces: {} },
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
  assert.equal(d.models[1].loaded, false);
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

test('nickname convention and the thinking line', () => {
  for (const ok of ['local', 'local-nothink', 'local-uncensored']) assert.ok(LM.NICKNAME_RX.test(ok), ok);
  for (const bad of ['eri-nothink', 'locale-1-high', 'Local', 'qwen38-27b']) assert.ok(!LM.NICKNAME_RX.test(bad), bad);
  const label = { on: 'on', off: 'off', effort: 'effort' };
  assert.equal(LM.thinkingLine({ enable_thinking: false }, label), 'off');
  assert.equal(LM.thinkingLine({ enable_thinking: true, reasoning_effort: 'low' }, label), 'on · effort low');
  assert.equal(LM.thinkingLine(null, label), '');
  const d = LM.normalize({ models: [{ id: 'local', model: 'qwen38-27b', thinking: { enable_thinking: false } }], swap_models: ['a', 'b'] });
  assert.deepEqual(d.swapModels, ['a', 'b']);
  assert.equal(d.models[0].model, 'qwen38-27b');
});
