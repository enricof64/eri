// SPDX-License-Identifier: AGPL-3.0-only
// One name per model in every picker (regression, 2026-11-14): «Qwen 3.8 27B - locale»,
// «Claude Opus 5.5 - API»; «Automatico» is the default model, named, never «ERI» next to «Auto».
import test from 'node:test';
import assert from 'node:assert/strict';
import * as M from '../js/chat/models.js';

test('pickerText: the server names where a model runs; the tag only completes an older server', () => {
  assert.equal(M.pickerText('Qwen 3.8 27B - locale', 'locale'), 'Qwen 3.8 27B - locale');
  assert.equal(M.pickerText('Claude Opus 5.5 - API', 'API'), 'Claude Opus 5.5 - API');
  assert.equal(M.pickerText('Qwen 3.8 27B - Local', 'locale'), 'Qwen 3.8 27B - Local');   // case-insensitive
  assert.equal(M.pickerText('Claude Opus 5.5 · API', 'API'), 'Claude Opus 5.5 · API');
  assert.equal(M.pickerText('ERI', 'locale'), 'ERI - locale');                              // an older server
  assert.equal(M.pickerText('ERI', ''), 'ERI');
});

test('«Automatico» carries the default model name', () => {
  const reg = {
    results: [{ id: 'p1/claude-opus-5-5', label: 'Claude Opus 5.5 - API', paid: true, available: true, cloud: true }],
    default_model: { id: 'eri-nothink', label: 'Qwen 3.8 27B - locale' },
  };
  const o = M.chatModelOptions(reg);
  assert.equal(o[0].auto, true);
  assert.equal(o[0].label, 'Qwen 3.8 27B - locale');
  assert.equal(o[1].label, 'Claude Opus 5.5 - API');
  // an older server (no default_model): no name, the UI says «Automatico»
  assert.equal(M.chatModelOptions({ results: [] })[0].label, '');
  assert.equal(M.chatModelOptions([{ id: 'x' }])[0].label, '');
});
